#!/usr/bin/env python3
"""P3.3: distinguish an unchanged same-build reference from an observed installation.

Never mount images, execute OTA programs, expose captured text or open a physical
medium. Only a finished private trial and its recorded base can be examined.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import boot_chain as chain
from Emulation.QEMU import prodnv_audit as sd
from Emulation.QEMU import recovery_ota as ota
from Emulation.QEMU import restore_trials as lab
from Scripts.known_digests import known

SECTOR = 512
BLOCK = 4096
PROTECTED = ('prodnv', 'persist', 'qfdata', 'qfdata2', 'l_fixnv1', 'l_fixnv2', 'l_runtimenv1', 'l_runtimenv2')
STABLE = PROTECTED + ('recovery', 'mmcblk0boot0', 'mmcblk0boot1', 'gpt', 'gpt_backup')
TARGETS = set(ota.DIRECT) | {'super', 'socko'}


def acquired():
    """Only the fixed acquisition used in emmc.plan, never a caller-supplied raw path."""
    aliases = {'gpt-primary': 'gpt', 'gpt-secondary': 'gpt_backup'}
    return {aliases.get(name, name): p for name, p, start, length in lab.emmc.plan()[2]}


def defined_coverage(mark, codes):
    """Last observed operation per sector: 0 absent, 1 data write, 2 CMD38 erase.

    Every NEW sector requires an explicit write. ZERO also accepts a recorded
    erase *with* a later independent content comparison. ERASE is not payload.
    """
    n = BLOCK // SECTOR
    ota.check(len(codes) == len(mark) * n and max(codes, default=0) <= 2, 'coverage length or code')
    totals = Counter(mark)
    ota.check(set(totals) <= {0, 1, 2, 3}, 'coverage format')
    missing_new = missing_zero = missing_erase = 0
    for i, treatment in enumerate(mark):
        start = i * n
        if treatment == 1:
            missing_new += n - codes.count(1, start, start + n)
        elif treatment == 2:
            missing_zero += codes.count(0, start, start + n)
        elif treatment == 3:
            missing_erase += n - codes.count(2, start, start + n)
    return dict(missing_new_sectors=missing_new, missing_zero_sectors=missing_zero,
                missing_erase_sectors=missing_erase,
                covered=bool(totals[1] + totals[2]) and missing_new == missing_zero == 0)


def compare_payloads(package, sources, images, scratch, writes=None):
    """Repeat the full block lists in ordinary private scratch files, compare defined data only."""
    from Scripts import firmware
    ota.script_contract(package)
    sizes = firmware.sizes(package)
    plan = [line.strip() for line in package.read('dynamic_partitions_op_list').decode().splitlines()
            if line.strip() and not line.startswith('#')]
    dynamic = ota.BLOCK[:-1]
    capacity = images['super'].stat().st_size
    expected = ['remove_all_groups', f'add_group group_unisoc {capacity}']
    expected.extend('add ' + part + ' group_unisoc' for part in dynamic)
    expected.extend(f'resize {part} {sizes[part]}' for part in dynamic)
    ota.check(plan == expected and sum(sizes.values()) <= capacity, 'unexpected dynamic partition plan')
    with images['super'].open('rb') as image:
        layouts = firmware.parse_lp(image)
        layout = layouts[0]
        ota.check(len(layouts) == 2 and set(layout) == set(sizes), 'inactive or unexpected layout')
        ota.check(all(sum(n for _, n in layout[p]) == sizes[p] for p in layout), 'size differs from transfer plan')
        firmware.export_lp(image, layout, scratch)
    # The second LP slot is a separate layout, not the backup copy of slot 0.
    with sources['super'].open('rb') as image:
        original = firmware.parse_lp(image)
    direct, blocks = {}, {}
    for name, member in ota.DIRECT.items():
        payload = package.read(member)
        current = images[name].read_bytes()
        original_data = sources[name].read_bytes()
        length = len(payload)
        ota.check(0 < length <= len(current) == len(original_data), 'direct target length')
        row = dict(bytes=length, matches=current.startswith(payload), tail_same=current[length:] == original_data[length:])
        if writes is not None:
            count = (length + SECTOR - 1) // SECTOR
            row['written'] = writes[name].count(1, 0, count) == count
        direct[name] = row
    sizes['socko'] = images['socko'].stat().st_size
    for name in ota.BLOCK:
        target = scratch / (name + '.expected')
        mark = firmware.reconstruct(package, name, sizes[name], target)
        ota.check(lab.stamp(target)[0] == known('2026/' + name + '.img'), 'unrecognised reconstruction')
        actual = images[name] if name == 'socko' else scratch / name
        ota.check(actual.stat().st_size == sizes[name], 'unexpected comparison length')
        stats = firmware.compare(target, actual, mark)
        row = {kind: dict(total=mark.count(code), same=stats[kind]['same'])
               for code, kind in enumerate(('undefined', 'new', 'zero', 'erase'))}
        row['matches'] = all(row[k]['same'] == row[k]['total'] for k in ('new', 'zero'))
        if writes is not None:
            if name == 'socko':
                codes = writes['socko']
            else:
                codes = bytearray()
                for pos, length in layout[name]:
                    ota.check(pos is not None and pos % SECTOR == length % SECTOR == 0,
                              'nonphysical LP extent, cannot prove writes')
                    codes.extend(writes['super'][pos // SECTOR:(pos + length) // SECTOR])
            row.update(defined_coverage(mark, codes))
        blocks[name] = row
        target.unlink()
    matched = all(r['matches'] for r in [*direct.values(), *blocks.values()])
    return dict(direct=direct, blocks=blocks, matches=matched, slot0_layout_same=layout == original[0],
                slot1_layout_same=layouts[1] == original[1], metadata_mirrors=True,
                covered=writes is not None and all(r['written'] for r in direct.values()) and
                all(r['covered'] for r in blocks.values()))


def recorded(stream, limit, stats):
    """Parse QEMU blklogwrites v1 without retaining millions of records or their contents."""
    magic, version, count, sector = struct.unpack_from('<QQQI', sd.exact(stream, SECTOR))
    ota.check((magic, version, sector) == (sd.MAGIC, 1, SECTOR), 'unknown block recorder')
    length = stream.seek(0, 2)
    ota.check(0 < count < length // SECTOR, 'recorder entry count')
    stream.seek(SECTOR)
    for i in range(count):
        lba, n, flags, extra = struct.unpack_from('<QQQQ', sd.exact(stream, SECTOR))
        ota.check(extra == 0 and flags in (0, sd.FLUSH), 'unrecognised recorder entry')
        if flags:
            ota.check(lba == n == 0, 'bad flush')
            stats['flushes'] += 1
            continue
        ota.check(n > 0 and lba + n <= limit // SECTOR, 'recorder bounds')
        stats['records'] += 1
        while n:
            step = min(n, 8192)
            yield lba, sd.exact(stream, step * SECTOR)
            lba += step
            n -= step
    ota.check(not stream.read(1), 'trailing recorder data')


class Writes:
    """Compare every SD request with the independent log. Do not infer writes from equality."""
    def __init__(self, disk, stream):
        self.log = Counter()
        self.records = recorded(stream, disk.size, self.log)
        areas = {**disk.areas, **disk.partitions}
        self.areas = [(a, a + n, p) for p, (a, n) in areas.items()]
        self.maps = {p: bytearray(areas[p][1] // SECTOR) for p in TARGETS}
        self.written, self.erased = Counter(), Counter()
        self.count = 0
        self.great_blocks = set()
        self.user_end = 0
        self.previous = (0, 0, '')

    def consume(self, rows):
        start, stop, name = self.previous
        for pos, length, erase in sd.controller_requests(b''.join(rows).decode('ascii')):
            if not start <= pos < pos + length <= stop:
                start, stop, name = next((row for row in self.areas if row[0] <= pos < pos + length <= row[1]),
                                         (0, 0, ''))
                ota.check(bool(name), 'operation outside one GPT or boot area')
            self.count += 1
            # Reassemble an erase if the block backend split it. Never combine unrelated requests.
            remaining = length
            while remaining:
                lba, data = next(self.records, (-1, b''))
                ota.check(lba * SECTOR == pos + length - remaining and 0 < len(data) <= remaining,
                          f'controller vs recorder at request {self.count}')
                ota.check(not erase or not data.strip(b'\0'), 'nonzero erase payload')
                remaining -= len(data)
            sectors = length // SECTOR
            counter = self.erased if erase else self.written
            counter[name] += sectors
            if name == 'great':
                self.great_blocks.update(range((pos - start) // BLOCK, (pos - start + length - 1) // BLOCK + 1))
            elif name == 'userdata':
                self.user_end = max(self.user_end, pos - start + length)
            if name in self.maps:
                index = (pos - start) // SECTOR
                if sectors == 1:
                    self.maps[name][index] = 2 if erase else 1
                else:
                    self.maps[name][index:index + sectors] = (b'\2' if erase else b'\1') * sectors
        self.previous = start, stop, name

    def finish(self):
        ota.check(self.count and next(self.records, None) is None, 'missing SD trace or extra record')
        return dict(controller=self.count, recorder=self.log, written_sectors=self.written,
                    userdata_end=self.user_end,
                    erased_sectors=self.erased, untouched_protected=not set(STABLE).intersection(self.written + self.erased))


def usb_trace(stream, writes):
    rows = []
    for line in stream:
        if b'sdcard_write_block' in line or b'sdcard_erase' in line:
            rows.append(line)
            if len(rows) == 8192:
                writes.consume(rows)
                rows.clear()
        elif b'sprd-musb:' in line or b'usb_msd_' in line or b'scsi_req_parsed' in line:
            yield line.rstrip().decode('ascii')
        elif b'PERMANENT' in line or b'error on host side' in line:
            raise ValueError('P3.3: unsafe or failed eMMC request')
    if rows:
        writes.consume(rows)


def usb_readback(transfers, stream, size):
    """Completed SCSI transfers only, including a replay of transient filesystem changes."""
    sectors = (size + SECTOR - 1) // SECTOR
    covered = bytearray(sectors)
    requested = []
    for op, lba, count in transfers:
        if op == 'write':
            requested.append((lba, count))
        else:
            start = max(0, lba - ota.FILE_LBA)
            stop = min(sectors, lba + count - ota.FILE_LBA)
            if start < stop:
                covered[start:stop] = b'\1' * (stop - start)
    image = ota.header(size)
    states, stats = [0], Counter()
    seen = 0
    for lba, data in recorded(stream, ota.SIZE, stats):
        ota.check(seen < len(requested) and requested[seen] == (lba, 1) and len(data) == SECTOR,
                  'USB write vs recorder')
        seen += 1
        ota.check(lba in (ota.START, ota.ROOT), 'unexpected USB write destination')
        image[lba * SECTOR:(lba + 1) * SECTOR] = data
        ota.check_header(image, size, mounted=True)
        if lba == ota.START:
            states.append(image[ota.fat.DIRTY_BYTE])
    ota.check(seen == len(requested), 'missing USB writes')
    return dict(covered_sectors=covered.count(1), total_sectors=sectors, all_read=all(covered),
                states=states, recorder=stats, **ota.check_header(image, size, mounted=True))


def reconcile(root, disk, size):
    with (root / 'emmc-writes.bin').open('rb', buffering=1 << 20) as block, \
            (root / 'guest/qemu.log').open('rb', buffering=1 << 20) as trace:
        writes = Writes(disk, block)
        transfers = []
        counts = lab.usb_transport(usb_trace(trace, writes), transfers=transfers, medium_bytes=ota.SIZE)
        sd_result = writes.finish()
    with (root / 'usb-writes.bin').open('rb') as usb:
        access = usb_readback(transfers, usb, size)
    return dict(emmc=sd_result, transport=counts, stick=access), writes.maps, writes.great_blocks


def read_image(layer, name, scratch):
    """Read the top of the closed chain; qemu-img dd count includes skipped blocks here."""
    offset, size = {**layer.areas, **layer.partitions}[name]
    unit = math.gcd(1 << 20, offset, size)
    ota.check(unit >= SECTOR and size <= 4100 << 20, 'invalid top-level read')
    out = scratch / (name + '.view')
    ota.check(not out.exists() and not out.is_symlink(), 'occupied slice')
    layer.tool('dd', '-f', 'qcow2', '-O', 'raw', f'bs={unit}', f'skip={offset // unit}',
               f'count={(offset + size) // unit}', f'if={layer.path}', f'of={out}')
    ota.check(out.stat().st_size == size, 'short slice')
    with out.open('rb') as f:
        for x in (0, size - SECTOR):
            f.seek(x)
            ota.check(f.read(SECTOR) == layer.read(offset + x, SECTOR, scratch), 'slice alignment')
    return out


def volume(stream, inode_size):
    """K706 cache and great: bounded read-only ext4, no mounts or host journal replay."""
    from Scripts.inventory import Ext4, u16, u32

    class View(Ext4):
        def __init__(self, f):
            self.file = f
            self.start = 0
            self.length = f.seek(0, 2)
            sb = self.read(1024, 1024)
            ota.check(u16(sb, 56) == 0xef53 and u32(sb, 96) in (0x42, 0x46), 'unknown ext4 features')
            self.replay_pending = bool(u32(sb, 96) & 4)
            self.block = 1024 << u32(sb, 24)
            self.ino_per_group = u32(sb, 40)
            self.ino_size = u16(sb, 88)
            self.desc_size = max(32, u16(sb, 254))
            self.ino_count = u32(sb, 0)
            self.inode_tables = {}
            self.seen_dirs = set()
            ota.check(self.block == 4096 and self.ino_size == inode_size and u32(sb, 4) * self.block == self.length,
                      'unexpected ext4 geometry')

        def file_data(self, inode, limit=None):
            # The acquired great also has a legacy, non-extent directory.
            if u32(inode, 32) & 0x80000 or u16(inode, 0) >> 12 == 10:
                return super().file_data(inode, limit)
            size = u32(inode, 4) | u32(inode, 108) << 32
            ota.check(inode_size == 256 and size <= self.block * (12 + self.block // 4), 'legacy ext4 inode')
            pointers = list(struct.unpack_from('<12I', inode, 40))
            if size > self.block * 12:
                indirect = u32(inode, 88)
                ota.check(indirect, 'missing indirect block')
                pointers.extend(struct.unpack('<1024I', self.read(indirect * self.block, self.block)))
            data = b''.join(self.read(n * self.block, self.block) if n else bytes(self.block)
                            for n in pointers[:(size + self.block - 1) // self.block])
            return data[:size][:limit]

    return View(stream)


def reports(image):
    with image.open('rb') as src:
        vol = volume(src, 128)
        data = {name: vol.file_data(inode, 4 << 20) for name, _, inode in vol.paths()
                if re.fullmatch(r'/recovery/(last_install|last_log|last_kmsg|log)(\.\d+)?', name)}
        return data, vol.replay_pending


def great_tree(vol):
    import hashlib
    tree = {}
    for name, ino, inode in vol.paths():
        ota.check(name not in tree and len(tree) < 4096, 'unexpected great directory')
        tree[name] = (ino, inode, hashlib.sha256(vol.file_data(inode)).digest())
    return tree


def great_effect(source, closed, touched):
    """Do not waive writes to great. Check the actual vendor marker and every other object."""
    from Scripts.inventory import u16, u32
    parent = '/protect_dir'
    success = parent + '/first_boot_after_update'
    failure = success + '_fail'
    config = parent + '/car.config'
    with source.open('rb') as first, closed.open('rb') as last:
        old, new = volume(first, 256), volume(last, 256)
        before, after = great_tree(old), great_tree(new)
        added = after.keys() - before.keys()
        marker = success if added == {success} else failure if added == {failure} else None
        result = dict(before=len(before), after=len(after), added=len(added), removed=len(before.keys() - after.keys()),
                      marker='success' if marker == success else 'failure' if marker == failure else 'other',
                      config_same=config in before and before[config] == after.get(config),
                      others_same=all(after.get(p) == row for p, row in before.items() if p != parent),
                      replay_pending=new.replay_pending, touched_blocks=len(touched), verified=False)
        if not marker or parent not in before or parent not in after:
            return result
        ota.check(new.length == old.length == 300 << 20, 'great size')
        sb = new.read(1024, 1024)
        ota.check(u32(sb, 224) == 8 and u32(sb, 32) == 32768 and new.ino_per_group == 25600,
                  'unexpected great geometry')
        # Permit direct touches in the identified metadata and internal journal,
        # but net inode-table changes only in the two identified inode records.
        meta, inode_blocks, journal = {0, 1}, set(), set()
        for group in range(3):
            block_bits, inode_bits, table = struct.unpack('<III', new.read(BLOCK + group * new.desc_size, 12))
            meta.update((block_bits, inode_bits))
            inode_blocks.update(range(table, table + new.ino_per_group * new.ino_size // BLOCK))
        for _, addr, size in new.extents(new.inode(8)[40:100]):
            journal.update(range(addr // BLOCK, (addr + size) // BLOCK))
        allowed_inodes, dir_data = {}, set()
        for path in (parent, marker):
            num, inode, _ = after[path]
            group, off = divmod(num - 1, new.ino_per_group)
            table_byte = new.inode_tables[group] * BLOCK + off * new.ino_size
            block, at = divmod(table_byte, BLOCK)
            allowed_inodes.setdefault(block, []).append(at)
            ota.check(u16(inode, 0) >> 12 == 4 and u32(inode, 4) == BLOCK, 'great marker directory')
            for _, addr, size in new.extents(inode[40:100]):
                ota.check(size == BLOCK, 'unexpected directory allocation')
                dir_data.add(addr // BLOCK)
        exceptional = set()
        different = 0
        for number in range(new.length // BLOCK):
            left, right = old.read(number * BLOCK, BLOCK), new.read(number * BLOCK, BLOCK)
            if left == right:
                continue
            different += 1
            if number not in touched:
                exceptional.add(number)
            if number in meta or number in journal or number in dir_data:
                continue
            buf = bytearray(left)
            for at in allowed_inodes.get(number, []):
                buf[at:at + new.ino_size] = right[at:at + new.ino_size]
            if buf != right:
                exceptional.add(number)
        exceptional.update(touched - meta - journal - inode_blocks - dir_data)
        result.update(differing_blocks=different, unaccounted_blocks=len(exceptional),
                      verified=not exceptional and not new.replay_pending and result['config_same'] and
                      result['others_same'] and not result['removed'] and before[parent][0] == after[parent][0] and
                      len(dir_data) == 2 and dir_data <= touched)
        return result


def guest_result(before, after, build):
    # Never re-use a success from an existing log, even if recovery rotated it.
    original = set(before.values())

    def current(name):
        data = after.get('/recovery/' + name, b'')
        return b'' if data in original else data

    lines = current('last_install').splitlines()
    log = current('last_log').lower()
    kmsg = current('last_kmsg').lower()
    f2fs = [r for r in kmsg.splitlines() if b'f2fs' in r and b'mmcblk0p46' in r]
    status = 'unknown'
    if len(lines) > 1:
        status = {b'1': 'success', b'0': 'failure'}.get(lines[1], 'unknown')
    return dict(new_install=bool(lines), new_log=bool(log), status=status,
                matching_build=b'target_build: ' + build.encode('ascii') in lines,
                verifying=b'verifying update package' in log,
                verified=b'signature verified' in log and b'whole-file signature' in log,
                installing=b'installing update' in log,
                patching=[name for name in ota.BLOCK if b'patching ' + name.encode('ascii') in log],
                verification_error=b'failed to verify' in log or b'verification failed' in log,
                aborted=b'installation aborted' in log or b'install failed' in log,
                data_mount_error=any(b'/data' in row and (b'mount: failed to mount' in row or
                                     b'failed to unmount /data' in row) for row in log.splitlines()),
                data_magic_mismatch=sum(b'magic mismatch' in row for row in f2fs),
                data_mounted=any(b'mounted with checkpoint' in row for row in f2fs),
                script_failed=b'error: 25' in lines and b'script aborted' in log,
                exit_seven=b'status 7)' in log)


def closed_stick(archive, layer, scratch, tool):
    """Read back a conserved top layer against a byte-identical disposable seed.

    Do not change the original backing link. Supply the seed explicitly, never
    resolve embedded paths and never reuse an old writable USB child for boot.
    """
    size = archive.stat().st_size
    seed = scratch / 'seed.raw'
    with seed.open('xb') as out, archive.open('rb') as source:
        out.write(ota.header(size))
        ota.check(ota.copy_range(source, size, out) == known(ota.RECORD), 'USB archive identity')
        out.truncate(ota.SIZE)
    view = scratch / 'readback.raw'
    options = dict(driver='qcow2', file=dict(driver='file', filename=str(layer)),
                   backing=dict(driver='raw', file=dict(driver='file', filename=str(seed))))
    source = 'json:' + json.dumps(options, separators=(',', ':'))
    tool('convert', '-O', 'raw', source, view)
    return dict(stock_package_unchanged=True, **ota.check_volume(view, size, dirty_ok=True))


def installation_evidence(observation, evidence):
    """Independent checks; a normal reboot, a matching baseline or an old cache is never sufficient."""
    result = evidence['guest']
    stick, closed, usb = evidence['stick'], evidence['closed'], evidence['transport']
    guest = observation.get('guest', {})
    storage = evidence['emmc']
    touched = set(storage['written_sectors']) | set(storage['erased_sectors'])
    return dict(
        inputs=all(observation.get(k) is True for k in ('base_unchanged', 'ota_unchanged', 'package_verified')),
        route=observation.get('types') == ['2'] and
              all(k in guest for k in ('host', 'storage', 'writable', 'capacity_3g', 'sda1_only', 'vfat_utf8')) and
              not any(k in guest for k in ('unwanted_reset', 'error', 'fat_error')),
        normal=observation.get('requester', {}).get('source') == 'recovery' and
               observation.get('reset', {}).get('kernel_panic') is False and observation.get('permanent') is False,
        transfer=stick['all_read'] and not usb['faults'] and not usb['unfinished'] and
                 usb['writes'] == stick['recorder']['records'] and usb['sector_zero'] and usb['capacity'] > 0,
        medium=closed.get('stock_package_unchanged') is True and stick['states'] == [0, 1, 0] and
               all(stick[k] == closed.get(k) for k in ('final_dirty', 'accessed_at_epoch')),
        cache=result['new_install'] and result['new_log'] and result['status'] == 'success' and
              result['matching_build'] and result['verifying'] and result['verified'] and result['installing'] and
              result['patching'] == list(ota.BLOCK) and
              not result['verification_error'] and not result['aborted'] and not result['needs_journal_replay'],
        data=evidence['payload']['matches'] and evidence['payload']['covered'],
        erases=evidence['erase_exact'] == {'super': True, 'socko': True},
        protected=storage['untouched_protected'] and set(evidence['stable']) == set(STABLE) and
                  all(evidence['stable'].values()),
        vendor_marker=evidence['great']['verified'] and evidence['great']['marker'] == 'success',
        userdata=evidence['userdata'].get('mode') == 'synthetic-f2fs' and
                 all(evidence['userdata'][k] for k in ('end_in_range', 'superblocks_same', 'footer_same')) and
                 not result['data_mount_error'] and result['data_mounted'] and 'userdata' in touched,
        bounded=touched <= TARGETS | {'uboot_log', 'misc', 'cache', 'great', 'userdata'} and
                not storage['erased_sectors'].get('great') and
                all(row['tail_same'] for row in evidence['payload']['direct'].values()),
        command_cleared=evidence['empty_bcb'])


def first_boot(child, root):
    """Fresh grandchild, no USB or key press. Stop at verified second-stage init, not the launcher."""
    opts = argparse.Namespace(exe=child.exe, console=False, action='verify', quiet=100, seconds=380)
    before = lab.stamp(child.path)
    proof = lab.observe(child, opts, root / 'post-boot', 'normal', 'init')
    ota.check(before == lab.stamp(child.path), 'observed eMMC child changed during post-boot')
    return proof


def evaluate(root, inputs, executable, scratch, observation, report):
    base = lab.emmc.BASE_IMAGE.resolve(strict=True)
    parent = chain.Disk(base, executable, lab.emmc.QEMU_IMG)
    lab.inspect_layer(parent, base)
    parent.verify_partitions(scratch)
    backing = parent
    profile = observation.get('userdata', {'mode': 'blank'})
    if profile['mode'] == 'synthetic-f2fs':
        seed = root / 'user-seed'
        backing = lab.inspect_layer(parent, seed / 'disk.qcow2', parent)
        backing.tool('check', '-q', '-f', 'qcow2', backing.path)
        # Use a private temporary directory for reads; leave all recorded layers intact.
        ota.check(observation.get('seed_unchanged') is True and
                  ota.seed_check(parent, backing, seed, scratch=scratch) == profile, 'userdata seed changed')
    else:
        ota.check(profile['mode'] == 'blank', 'unexpected private layer')
    report['userdata'] = dict(profile)
    child = lab.inspect_layer(parent, root / 'after.qcow2', backing)
    child.tool('check', '-q', '-f', 'qcow2', child.path)
    child.verify_partitions(scratch)
    ota.check(child.partitions == parent.partitions, 'partition layout changed')
    command = child.read(child.partitions['misc'][0], 2048, scratch)
    report['empty_bcb'] = len(command) == 2048 and not any(command[:32] + command[64:832])
    sources = acquired()
    report['stable'] = {name: lab.region_equal(child, parent, *{**child.areas, **child.partitions}[name], scratch)
                        for name in STABLE}
    original, _ = reports(sources['cache'])
    final, journal = reports(read_image(child, 'cache', scratch))
    with zipfile.ZipFile(inputs) as package:
        fields = dict(row.split('=', 1) for row in package.read('META-INF/com/android/metadata').decode().splitlines()
                      if '=' in row)
        report['guest'] = guest_result(original, final, fields['post-build-incremental'])
        report['guest']['needs_journal_replay'] = journal
        print('New guest report:', report['guest']['status'], 'signature event:', report['guest']['verified'], flush=True)
        report['closed'] = closed_stick(inputs, root / 'closed-stick.qcow2', scratch, parent.tool)
        if observation.get('usb_closed'):
            actual = observation['usb_closed']
            ota.check(actual['seed_unchanged'] and all(actual[k] == v for k, v in report['closed'].items()),
                      'independent USB view mismatch')
        trace, maps, great_blocks = reconcile(root, child, inputs.stat().st_size)
        report.update(trace)
        report['great'] = great_effect(sources['great'], read_image(child, 'great', scratch), great_blocks)
        offset, length = child.partitions['userdata']
        size = ota.fs_size(length)
        report['userdata'].update(
            end_in_range=report['emmc']['userdata_end'] <= size,
            superblocks_same=lab.region_equal(child, backing, offset, 8192, scratch),
            footer_same=lab.region_equal(child, parent, offset + size, length - size, scratch))
        print('Reconciled SD operations:', report['emmc']['controller'], 'USB faults:', report['transport']['faults'],
              flush=True)
        images = {name: read_image(child, name, scratch) for name in sorted(TARGETS)}
        report['payload'] = compare_payloads(package, sources, images, scratch, maps)
    # Erased bytes do not contribute to payload equality. Verify address and
    # count independently: no omissions hidden by a repeated or off-list erase.
    blocks = report['payload']['blocks']
    erased = report['emmc']['erased_sectors']
    report['erase_exact'] = {}
    for part, members in [('super', ota.BLOCK[:-1]), ('socko', ('socko',))]:
        wanted = sum(blocks[k]['erase']['total'] for k in members) * (BLOCK // SECTOR)
        missing = sum(blocks[k]['missing_erase_sectors'] for k in members)
        report['erase_exact'][part] = missing == 0 and erased.get(part, 0) == wanted
    report['gates'] = installation_evidence(observation, report)
    if executable and all(report['gates'].values()):
        report['post_boot'] = first_boot(child, root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ota', type=Path, required=True)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--reboot-exe', type=Path, help='optional: use this QEMU for one cold post-check after all gates')
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    base = lab.emmc.BASE_IMAGE.resolve(strict=True)
    private = (base.parents[2] / 'tmp').resolve(strict=True)
    root = args.trial.resolve(strict=True)
    dest = args.report.resolve()
    ota.check(root.is_relative_to(private) and dest.parent == root and dest.suffix == '.json' and
              not dest.exists() and not args.report.is_symlink(), 'use a fresh report in private trial directory')
    obs = json.loads((root / 'observation.json').read_bytes())
    ota.check(obs.get('profile') == ota.PROFILE and obs.get('ranges') == 49 and
              obs.get('package_verified') is True and obs.get('base_unchanged') is True and
              obs.get('ota_unchanged') is True and isinstance(obs.get('reset'), dict), 'no finished observation')
    inputs = args.ota.resolve(strict=True)
    ota.check(inputs.is_file() and inputs.name == ota.LONG and lab.stamp(inputs)[0] == known(ota.RECORD), 'OTA input')
    ota.check(lab.stamp(base)[0] == known(base.name) and shutil.disk_usage(root).free >= 18 << 30, 'space/base')
    report = dict(scope='virtual same-build stock reinstall, not physical or rollback evidence')
    try:
        with tempfile.TemporaryDirectory(dir=private) as tmp:
            exe = args.reboot_exe.resolve(strict=True) if args.reboot_exe else None
            evaluate(root, inputs, exe, Path(tmp), obs, report)
        report['observed'] = all(report['gates'].values())
    finally:
        with dest.open('x', encoding='utf-8') as f:
            json.dump(report, f, indent=2)
            f.write('\n')
    print('Reinstall evidence:', report['gates'])
    if not report['observed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
