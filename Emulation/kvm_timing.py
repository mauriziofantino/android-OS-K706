"""KVM-only timing policy for the exported A10_EMU disk, never the original partitions.

Recognise the existing W-43 and W-47 A sites using the original file digests, undo the
TCG-specific MOVZ immediates, then apply the explicitly selected factors in a fresh
run overlay. W-47 B (bootanim-off) was a TCG measure too: with bootanimation on, its
testbench rc line becomes a comment of the same length and the original bootanimation
runs. Only these verified ext4 blocks (at most four) may differ; no host LLVM needed.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile

from Emulation import adaptations as a, datafs, emmc
from Emulation.graphics import ext4edit, lpmeta
from Emulation.kvm_gicv3 import require

# File offsets and original words proven by E-A10-WATCHDOG / W-47 and Tests/run.py.
# Never accept a different build just because a block/word looks similar.
SITES = {
    'watchdog_multiplier': (a.WATCHDOG_ODEX, a.WATCHDOG_ORIGINALS[a.WATCHDOG_ODEX],
                            a.WATCHDOG_DEFAULT_MS, ((22472064, 0xd29d4c15), (22474980, 0xd29d4c03))),
    'permctrl_multiplier': (a.PERMCTRL_OAT, a.PERMCTRL_ORIGINALS[a.PERMCTRL_OAT],
                           a.PERMCTRL_DEFAULT_MS, ((32156512, 0xd28ea600),)),
}


# W-47 B: the rc exists only in the A10_EMU layer. Commenting its one line leaves
# debug.sf.nobootanimation unset, as in the original firmware.
BOOTANIM_PATH = a.BOOTANIM_VENDOR_RC
BOOTANIM_OFF = a.BOOTANIM_RC.encode('ascii')
BOOTANIM_LINE = f'    setprop {a.BOOTANIM_PROPERTY} 1\n'.encode('ascii')
BOOTANIM_ON = BOOTANIM_OFF.replace(BOOTANIM_LINE, b'#' + BOOTANIM_LINE[1:])
require(BOOTANIM_OFF.count(BOOTANIM_LINE) == 1 and len(BOOTANIM_ON) == len(BOOTANIM_OFF), 'unexpected W-47 B rc')


# A10_EMU_KVM_GICV3 software Keymaster 4.0 (Emulation/guest/k706_keymaster.c): the original vendor HAL needs the
# Trusty TEE, which is not modelled (A10_EMU quiet-services keeps it stopped). Without any keymaster, keystore never
# registers android.security.keystore and under KVM system_server dies at boot phase 600 in TrustManagerService.
# Two new vendor files in the run overlay; their mode, owner and SELinux label are those of the original HAL's.
KEYMASTER_PROGRAM = 'k706-keymaster'
KEYMASTER_BINARY = '/bin/hw/k706-keymaster'
KEYMASTER_RC = '/etc/init/k706-kvm-keymaster.rc'
KEYMASTER_TEMPLATES = {
    KEYMASTER_BINARY: ('/bin/hw/android.hardware.keymaster@4.0-unisoc.service', 0o100755, 0, 2000,
                       'u:object_r:hal_keymaster_unisoc_exec:s0'),
    KEYMASTER_RC: ('/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc', 0o100644, 0, 0,
                   'u:object_r:vendor_configs_file:s0'),
}
KEYMASTER_RC_TEXT = (
    '# K706 NEXT A10_EMU_KVM_GICV3: testbench only, not part of the original firmware. The original keymaster\n'
    '# (vendor.unisoc.keymaster-4-0) needs the Trusty TEE, which is not modelled (A10_EMU quiet-services keeps it\n'
    '# stopped). k706-keymaster registers the software Keymaster 4.0 of the original /vendor/lib64/libkeymaster4.so\n'
    '# as android.hardware.keymaster@4.0::IKeymasterDevice/default with SecurityLevel::SOFTWARE: keys are not\n'
    '# hardware-backed.\n'
    'service vendor.k706.keymaster-4-0 /vendor/bin/hw/k706-keymaster\n'
    '    interface android.hardware.keymaster@4.0::IKeymasterDevice default\n'
    '    class early_hal\n'
    '    user system\n'
    '    group system drmrpc\n')


def keymaster_files(binary):
    return ((KEYMASTER_BINARY, binary), (KEYMASTER_RC, KEYMASTER_RC_TEXT.encode('ascii')))


def plan_bootanimation(content, enabled):
    require(content in (BOOTANIM_OFF, BOOTANIM_ON), f'{BOOTANIM_PATH}: not the A10_EMU bootanim-off rc')
    return BOOTANIM_ON if enabled else BOOTANIM_OFF


def policy(settings=None):
    settings = settings or {}
    require(not (settings.keys() - SITES.keys()), 'unexpected KVM timing setting')
    result = {}
    for key in SITES:
        value = settings.get(key)
        value = 1.0 if value is None else float(value)
        require(math.isfinite(value) and 1 <= value <= 60, f'{key} outside 1..60')
        result[key] = value
    return result


def logical_view(disk, name):
    """One logical partition of super from the actual GPT + both LP slot-0 copies, not Windows paths or offsets."""
    _, partitions = emmc.layout()
    first, last = next((i, j) for i, j, label in partitions if label == 'super')
    base = 2 * emmc.BOOT_PART + first * 512
    geometry = lpmeta.read_geometry(disk.read(base, lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE))
    offsets = lpmeta.slot_offsets(geometry)
    head = disk.read(base, offsets[-1] + geometry['metadata_max_size'])
    meta = lpmeta.parse(head, offsets[0])
    require(meta == lpmeta.parse(head, offsets[geometry['metadata_slot_count']]), 'LP copies disagree')
    lpmeta.validate(meta)
    extents = lpmeta.partition_extents(meta, name)
    require(extents and all(start + count <= last - first + 1 and not count % 8 for start, count in extents),
            f'{name} outside super or not in whole 4 KiB blocks')
    blocks = sum(count for _, count in extents) // 8

    def position(index):
        """eMMC image offset of ext4 block `index` across the LP extents."""
        require(0 <= index < blocks, f'{name} block out of bounds')
        sector, cursor = index * 8, 0
        for start, count in extents:
            if sector < cursor + count:
                return base + (start + sector - cursor) * 512
            cursor += count
        raise ValueError(f'{name} block {index} beyond its extents')

    def read_block(index):
        return disk.read(position(index), a.BLOCK)

    return ext4edit.Ext4(read_block), position, extents


def system_view(disk):
    system, position, extents = logical_view(disk, 'system')
    require(extents == [(2983328, 5299128)], 'unexpected A10_EMU system extent')
    return system, position(0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def plan_file(content, key, factor, inherited):
    path, pinned, base, sites = SITES[key]
    restored = bytearray(content)
    source_hw, source_imm, before_ms = a.scaled_timeout(base, inherited, key)
    hw, imm, after_ms = a.scaled_timeout(base, factor, key)
    for offset, original in sites:
        require(struct.unpack_from('<I', content, offset)[0] == a.movz_with(original, source_hw, source_imm),
                f'{path}: unexpected inherited timing at {offset}')
        struct.pack_into('<I', restored, offset, original)
    require(digest(restored) == pinned, f'{path}: original identity mismatch after removing known timing edits')
    for offset, original in sites:
        struct.pack_into('<I', restored, offset, a.movz_with(original, hw, imm))
    return restored, {'path': path, 'inherited_ms': before_ms, 'requested': factor, 'effective_ms': after_ms,
                      'original_sha256': pinned, 'before_sha256': digest(content), 'after_sha256': digest(restored),
                      'offsets': [offset for offset, _ in sites]}


def apply(overlay, settings, inherited, *, root, bootanimation=True, keymaster=None):
    """Only write newly created run overlays, never a backing or a reusable state. `keymaster`: (binary, stamp) of
    k706-keymaster, whose two vendor files are created unless the state already carries exactly them."""
    overlay = Path(overlay).resolve()
    require(overlay.parent == Path(root).resolve() and overlay.name.startswith('kvm3-') and
            overlay.suffix == '.qcow2' and overlay.stat().st_nlink == 1, 'not an isolated KVM run overlay')
    require(not any(row['depth'] == 0 and row.get('data') for row in
                    json.loads(emmc.qemu_img('map', '--output=json', overlay))), 'run overlay is not fresh')
    chosen = policy(settings)
    parent = policy(inherited)
    writes = {}
    files = {}
    with closing(datafs.Qcow2(overlay)) as disk:
        system, origin = system_view(disk)
        for key, factor in chosen.items():
            path = SITES[key][0]
            content = system.read(system.inode(system.lookup(path)))
            tuned, record = plan_file(content, key, factor, parent[key])
            files[key] = record
            for offset in record['offsets']:
                index = a.file_block(system, path, offset)
                pos = origin + index * a.BLOCK
                block = bytearray(system.block(index))
                within = offset % a.BLOCK
                require(pos not in writes and within <= a.BLOCK - 4, 'unexpected AOT block layout')
                block[within:within + 4] = tuned[offset:offset + 4]
                if block != system.block(index):
                    writes[pos] = block
        vendor, vendor_position, _ = logical_view(disk, 'vendor')
        content = vendor.read(vendor.inode(vendor.lookup(BOOTANIM_PATH)))
        wanted = plan_bootanimation(content, bootanimation)
        changed = [i for i in range(len(content)) if content[i] != wanted[i]]
        if changed:
            index = a.file_block(vendor, BOOTANIM_PATH, changed[0])
            require(all(a.file_block(vendor, BOOTANIM_PATH, i) == index for i in changed), 'unexpected rc layout')
            pos = vendor_position(index)
            require(pos not in writes, 'rc block overlaps a timing block')
            block = bytearray(vendor.block(index))
            for i in changed:
                block[i % a.BLOCK] = wanted[i]
            writes[pos] = block
        boot = {'path': '/vendor' + BOOTANIM_PATH, 'enabled': bool(bootanimation),
                'property': f'{a.BOOTANIM_PROPERTY} ' + ('unset (original)' if bootanimation else '= 1 (W-47 B)'),
                'before_sha256': digest(content), 'after_sha256': digest(wanted), 'changed_bytes': len(changed)}
        keys = None
        if keymaster is not None:
            binary, stamp = keymaster
            wanted_files = keymaster_files(binary)
            present = []
            for path, data in wanted_files:
                try:
                    present.append(digest(vendor.read(vendor.inode(vendor.lookup(path)))) == digest(data))
                except ext4edit.Ext4Error:
                    present.append(None)
            if all(present):
                records = [{'path': '/vendor' + path, 'created': False, 'sha256_after': digest(data)}
                           for path, data in wanted_files]
            else:
                require(not any(item is not None for item in present), 'a different k706-keymaster is in the state')
                require(vendor.writable, 'vendor partition of the state is read-only (shared blocks)')
                records = a.create_vendor_files(vendor, wanted_files, KEYMASTER_TEMPLATES)
                check = vendor.check()
                require(check['ok'], f'vendor fails the consistency check after k706-keymaster: {check}')
                for index, block in sorted(vendor.overlay.items()):
                    if block != vendor.source(index):
                        pos = vendor_position(index)
                        require(pos not in writes, 'k706-keymaster block overlaps another change')
                        writes[pos] = bytes(block)
            records[1]['content'] = KEYMASTER_RC_TEXT
            keys = {'files': records, 'program': a.program_record(stamp), 'security_level': 'SOFTWARE',
                    'service': 'vendor.k706.keymaster-4-0',
                    'interface': 'android.hardware.keymaster@4.0::IKeymasterDevice/default'}
    with tempfile.TemporaryDirectory(dir=overlay.parent) as tmp:
        raw = Path(tmp) / 'timing.raw'
        for pos, block in sorted(writes.items()):
            raw.write_bytes(block)
            emmc.qemu_img('convert', '-n', '-f', 'raw', raw, '--target-image-opts',
                          emmc.region(overlay, pos, len(block)))
    with closing(datafs.Qcow2(overlay)) as disk:
        system, _ = system_view(disk)
        for record in files.values():
            actual = system.read(system.inode(system.lookup(record['path'])))
            require(digest(actual) == record['after_sha256'], 'AOT read-back mismatch')
        vendor, _, _ = logical_view(disk, 'vendor')
        require(digest(vendor.read(vendor.inode(vendor.lookup(BOOTANIM_PATH)))) == boot['after_sha256'],
                'bootanimation rc read-back mismatch')
        if keys is not None:
            for record in keys['files']:
                actual = vendor.read(vendor.inode(vendor.lookup(record['path'][len('/vendor'):])))
                require(digest(actual) == record['sha256_after'], f"{record['path']}: read-back mismatch")
        # A partial write may allocate a full qcow2 cluster. Verify every
        # allocated guest byte outside the intended blocks against its parent.
        seen = set()
        for row in json.loads(emmc.qemu_img('map', '--output=json', overlay)):
            if row['depth'] != 0:
                continue
            start, size = row['start'], row['length']
            require(size <= 2 << 20, 'unexpected allocation in timing overlay')
            expected = bytearray(disk.backing.read(start, size))
            for pos, block in writes.items():
                if start <= pos < start + size:
                    expected[pos - start:pos - start + len(block)] = block
                    seen.add(pos)
            require(disk.read(start, size) == expected, 'unexpected change next to timing data')
        require(seen == writes.keys(), 'qemu-img map differs from intended timing changes')
    return {'settings': chosen, 'files': files, 'bootanimation': boot, 'keymaster': keys,
            'written_blocks': len(writes), 'verified': True}
