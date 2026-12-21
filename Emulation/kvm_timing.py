"""KVM-only timing policy for the exported A10_EMU disk, never the original partitions.

Recognise the existing W-43 and W-47 A sites using the original file digests, undo the
TCG-specific MOVZ immediates, then apply the explicitly selected factors in a fresh
run overlay. Only the three verified ext4 blocks may differ; no host LLVM needed.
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


def system_view(disk):
    """Use the actual GPT + both LP slot-0 copies, not Windows paths or offsets from a stamp."""
    _, partitions = emmc.layout()
    first, last = next((i, j) for i, j, name in partitions if name == 'super')
    base = 2 * emmc.BOOT_PART + first * 512
    geometry = lpmeta.read_geometry(disk.read(base, lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE))
    offsets = lpmeta.slot_offsets(geometry)
    head = disk.read(base, offsets[-1] + geometry['metadata_max_size'])
    meta = lpmeta.parse(head, offsets[0])
    require(meta == lpmeta.parse(head, offsets[geometry['metadata_slot_count']]), 'LP copies disagree')
    lpmeta.validate(meta)
    extents = lpmeta.partition_extents(meta, 'system')
    require(extents == [(2983328, 5299128)], 'unexpected A10_EMU system extent')
    sector, count = extents[0]
    require(sector + count <= last - first + 1, 'system outside super')
    origin = base + sector * 512

    def read_block(index):
        require(0 <= index < count // 8, 'system block out of bounds')
        return disk.read(origin + index * a.BLOCK, a.BLOCK)

    return ext4edit.Ext4(read_block), origin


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


def apply(overlay, settings, inherited, *, root):
    """Only write newly created run overlays, never a backing or a reusable state."""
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
    return {'settings': chosen, 'files': files, 'written_blocks': len(writes), 'verified': True}
