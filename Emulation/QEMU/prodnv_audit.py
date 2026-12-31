"""Offline P3: attribute writes on the original one-group prodnv filesystem.

Two independent observation points: the K706 SD model's user-area trace, then
QEMU 11.1.4 blklogwrites above the disposable QCOW2 child. Return only offsets,
counts and fixed labels, never field values, block contents, names read from
an image, timestamps, guest logs or hashes. No exemptions from byte equality.
"""
from collections import Counter
import re
import stat
import struct

from Emulation.graphics.ext4edit import BLOCK, Ext4
from Emulation.QEMU.boot_chain import SECTOR, USER_AREA


class AuditError(ValueError):
    """An inconsistent observation cannot be called evidence of no writes."""


def check(condition, reason):
    if not condition:
        raise AuditError(reason)


# K706 fstab + vendor init, not an assumption about inode numbers.
DIRECTORIES = ('/', '/productinfo', '/great', '/sensorhub', '/productinfo/sensor_calibration_data',
               '/enhance', '/battery', '/battery/calibration_data', '/productinfo/otpdata', '/audio')
SUPER = ((0x2C, 4, 's_mtime'), (0x30, 4, 's_wtime'), (0x34, 2, 's_mnt_count'),
         (0x3A, 2, 's_state'), (0x178, 8, 's_kbytes_written'))
CTIME = ((0x0C, 4, 'i_ctime'), (0x84, 4, 'i_ctime_extra'))
MTIME = ((0x10, 4, 'i_mtime'), (0x88, 4, 'i_mtime_extra'))
SENSOR_FILES = {
    '/sensorhub/shub_fw_magnetic_mmc3630': 'MMC3630 profile',
    '/sensorhub/shub_fw_magnetic_mmc3630_cali': 'MMC3630 calibration',
}
DISPLAY_FILES = {
    '/enhance/cms.xml': 'CMS', '/enhance/3d_lut.xml': '3D LUT', '/enhance/abc.xml': 'ABC',
    '/enhance/bld.xml': 'BLD', '/enhance/gamma.xml': 'gamma',
}
MAGIC = 0x6A736677736872
FLUSH = 1


def exact(stream, size):
    data = stream.read(size)
    check(len(data) == size, 'truncated log')
    return data


def controller_requests(text):
    """sd.c logs before sd_part_offset(). Boot0/1 precede the user area, RPMB is separate.

    Compare the ENTIRE sequence, not just a selection. Do not silently accept
    boot-area writes, another card mapping or an unrecognised CMD38 range.
    """
    rows = []
    for line in text.splitlines():
        if 'sdcard_write_block' in line:
            match = re.search(r'\bsdcard_write_block addr (0x[\da-f]+) size (0x[\da-f]+)\s*$', line)
            check(match, 'bad SD write trace')
            offset, size = (int(part, 16) for part in match.groups())
            check(size == SECTOR and not offset % SECTOR, 'not a single SD sector')
            rows.append((USER_AREA + offset, size, False))
        elif 'sdcard_erase' in line:
            match = re.search(r'\bsdcard_erase addr first (0x[\da-f]+) last (0x[\da-f]+)\s*$', line)
            check(match, 'bad SD erase trace')
            first, last = (int(part, 16) for part in match.groups())
            check(first <= last, 'reversed erase')
            rows.append((USER_AREA + first * SECTOR, (last - first + 1) * SECTOR, True))
    check(rows, 'no eMMC trace; cannot establish coverage')
    return rows


def replay(stream, controller, offset, before, after, disk_bytes):
    """Check log framing and independently replay just the requested range in memory."""
    end = offset + len(before)
    check(0 <= offset < end <= disk_bytes and len(before) == len(after) and
          not (offset % SECTOR or end % SECTOR), 'bad replay range')
    magic, version, count, size = struct.unpack_from('<QQQI', exact(stream, SECTOR))
    check((magic, version, size) == (MAGIC, 1, SECTOR), 'unexpected log format')
    file_size = stream.seek(0, 2)
    check(0 < count <= file_size // size - 1, 'impossible log length')
    stream.seek(size)
    state = bytearray(before)
    writes, changes, flushes, seen = [], set(), 0, 0
    for seq in range(1, count + 1):
        sector, n, flags, extra = struct.unpack_from('<QQQQ', exact(stream, size))
        check(extra == 0 and flags in (0, FLUSH), 'unexpected marker, discard or flags')
        if flags == FLUSH:
            check(sector == n == 0, 'bad flush')
            flushes += 1
            continue
        start = sector * size
        stop = start + n * size
        check(start < stop <= disk_bytes and stream.tell() + n * size <= file_size, 'bad write bounds')
        check(seen < len(controller) and controller[seen][:2] == (start, n * size),
              f'SD and block recorder disagree at request {seen + 1}')
        erased = controller[seen][2]
        seen += 1
        left, right = max(start, offset), min(stop, end)
        if left < right:
            stream.seek(left - start, 1)
            payload = exact(stream, right - left)
            check(not erased or not any(payload), 'nonzero erase payload')
            relative = left - offset
            old = state[relative:right - offset]
            changed = [relative + i for i, (a, b) in enumerate(zip(old, payload)) if a != b]
            entry = {'record': seq, 'offset': relative, 'size': len(payload), 'erase': erased,
                     'changed_bytes': len(changed), 'changed_offsets': changed[:128]}
            if relative <= 1076 and right - offset >= 1084:
                previous = struct.unpack_from('<H', old, 1076 - relative)[0]
                current = struct.unpack_from('<H', payload, 1076 - relative)[0]
                if previous != current:
                    entry['mount_count'] = ('reset' if current == 0 else
                                            'increment' if current == previous + 1 else 'other')
                old_state = struct.unpack_from('<H', old, 1082 - relative)[0]
                new_state = struct.unpack_from('<H', payload, 1082 - relative)[0]
                if old_state != new_state:
                    entry['clean_bit'] = bool(new_state & 1)
                    entry['other_state_bits_changed'] = bool((old_state ^ new_state) & ~1)
            state[relative:right - offset] = payload
            changes.update(changed)
            writes.append(entry)
            stream.seek(stop - right, 1)
        else:
            stream.seek(n * size, 1)
    check(stream.tell() == file_size, 'trailing bytes or uncommitted records')
    check(seen == len(controller), 'incomplete block recorder')
    check(state == after, 'replay differs from closed virtual disk')
    return writes, changes, flushes


def filesystem(data):
    """Validate before interpretation, including descriptor checksum, bitmaps and tail."""
    check(len(data) >= 4 * BLOCK and not len(data) % BLOCK, 'short volume')
    fs = Ext4(lambda n: data[n * BLOCK:(n + 1) * BLOCK])
    check(fs.groups == 1 and fs.blocks_count * BLOCK <= len(data) and
          fs.inodes_count == fs.inodes_per_group and 0 < fs.inodes_count <= 8 * BLOCK,
          'unexpected filesystem geometry')
    desc = fs.descriptor(0)
    first = desc['inode_table']
    last = first + (fs.inodes_count * fs.inode_size + BLOCK - 1) // BLOCK
    check(1 < desc['block_bitmap'] < desc['inode_bitmap'] < first < last <= fs.blocks_count,
          'invalid inode table')
    check(fs.check()['ok'] and all(fs.block_in_use(i) for i in range(last)), 'invalid ext4 allocation')
    return fs


def annotate(data, offsets):
    """Map actual directory entries to inode positions, not fixed V3 offsets.

    Only allowlisted directory/display change times and the two sensor files'
    change and modification times have names. Never treat a byte as expected merely
    because it sits in a table, in the same sector or in a regular file.
    """
    fs = filesystem(data)
    info = fs.descriptor(0)
    bitmap = fs.block(info['inode_bitmap'])
    last_table = info['inode_table'] + (fs.inodes_count * fs.inode_size - 1) // BLOCK
    labels = {1024 + pos: (name, None) for start, length, name in SUPER
              for pos in range(start, start + length)}
    roles, sensors, displays = {}, {}, {}
    payloads, regular = set(), set()
    for path, number, inode in [('/', 2, fs.inode(2)), *fs.walk()]:
        check(fs.bit(bitmap, number - 1), 'unallocated directory entry')
        mode = struct.unpack_from('<H', inode)[0]
        check(stat.S_ISDIR(mode) or stat.S_ISREG(mode), 'unexpected file type')
        occupied = set()
        for _, first, length in fs.extents(inode):
            check(last_table < first and first + length <= fs.blocks_count, 'extent out of bounds')
            occupied.update(range(first, first + length))
        check(all(fs.block_in_use(i) for i in occupied), 'unallocated extent')
        payloads.update(occupied)
        if stat.S_ISREG(mode):
            regular.add(number)
            if path in SENSOR_FILES:
                fields, role, owners = CTIME + MTIME, SENSOR_FILES[path], sensors
            elif path in DISPLAY_FILES:
                fields, role, owners = CTIME, DISPLAY_FILES[path], displays
            else:
                continue
            owners[number] = {'role': role, 'inode': number, 'blocks': sorted(occupied),
                              'file_bytes': fs.size_of(inode)}
        elif path in DIRECTORIES:
            fields, role = CTIME, DIRECTORIES[DIRECTORIES.index(path)]
        else:
            continue
        check(number not in roles, 'ambiguous role')
        roles[number] = role
        block, position = fs.inode_location(number)
        extra = struct.unpack_from('<H', inode, 0x80)[0]
        check(12 <= extra <= fs.inode_size - 128, 'missing extended ctime or mtime')
        for start, length, field in fields:
            for byte in range(start, start + length):
                labels[block * BLOCK + position + byte] = (field, number)
    classified = {byte: labels[byte] for byte in sorted(offsets) if byte in labels}
    owners = sorted({ino for _, ino in classified.values() if ino is not None})
    directories = []
    for number in owners:
        if number in sensors:
            row = sensors[number]
        elif number in displays:
            row = displays[number]
        else:
            row = {'inode': number, 'role': roles[number]}
            directories.append(row)
        for pos, (field, ino) in classified.items():
            if ino == number:
                row.setdefault(field, []).append(pos)
    return fs, payloads, regular, classified, directories, list(sensors.values()), list(displays.values())


def describe(before, changed, net, writes):
    """Attribute net and transient positions using only the verified reference."""
    check(net <= changed, 'unrecorded net change')
    fs, payloads, regular, fields, dirs, files, display = annotate(before, changed)
    unknown = sorted(changed - fields.keys())
    blocks = Counter()
    for item in writes:
        for pos in range(item['offset'], item['offset'] + item['size'], SECTOR):
            blocks[pos // BLOCK] += 1
    for row in files + display:
        row['sectors_written'] = sum(blocks[block] for block in row['blocks'])
        row['data_block_bytes_ever_changed'] = sum(i // BLOCK in row['blocks'] for i in changed)
    return {
        'checked_bytes': len(before), 'filesystem_bytes': fs.blocks_count * BLOCK,
        'initial_clean_bit': bool(before[1082] & 1), 'initial_error_bit': bool(before[1082] & 2),
        'untouched_tail': not any(b >= fs.blocks_count for b in blocks),
        'regular_files': len(regular), 'targeted_payload_blocks': sorted(payloads.intersection(blocks)),
        'requests': len(writes), 'bytes_requested': sum(item['size'] for item in writes),
        'effective_requests': sum(item['changed_bytes'] > 0 for item in writes),
        'sectors_by_block': dict(sorted(blocks.items())), 'different_bytes': len(net),
        'fields': dict(Counter(fields[i][0] for i in sorted(net) if i in fields)),
        'superblock': {field: sorted(i for i, label in fields.items() if label == (field, None))
                       for _, _, field in SUPER if (field, None) in fields.values()},
        'returned_to_baseline': sorted(changed - net)[:128], 'temporary_bytes': len(changed - net),
        'directories': dirs, 'sensor_files': files, 'display_files': display,
        'unclassified_bytes': len(unknown), 'unclassified_offsets': unknown[:128],
    }


def analyse(before, after, offset, disk_bytes, stream, trace, errors=''):
    check('error on host side' not in errors, 'eMMC I/O failed')
    requests = controller_requests(trace)
    writes, changed, flushes = replay(stream, requests, offset, before, after, disk_bytes)
    net = {i for i in changed if before[i] != after[i]}
    report = describe(before, changed, net, writes)
    fs, final = filesystem(before), filesystem(after)
    check(fs.blocks_count == final.blocks_count and fs.inodes_count == final.inodes_count and
          fs.descriptor(0)['inode_table'] == final.descriptor(0)['inode_table'], 'layout changed')
    for name, shift in [('i_ctime', 0x84), ('i_mtime', 0x88)]:
        epoch_changes = 0
        for row in report['directories'] + report['sensor_files'] + report['display_files']:
            if name + '_extra' not in row:
                continue
            old, new = (struct.unpack_from('<I', view.inode(row['inode']), shift)[0] for view in (fs, final))
            check(max(old, new) >> 2 < 1_000_000_000, 'bad ctime or mtime nanoseconds')
            epoch_changes += int((old & 3) != (new & 3))
        report[name[2:] + '_epoch_changes'] = epoch_changes
    report.update(sd_requests_matched=len(requests), flushes=flushes, replay_matches_closed_child=True,
                  unchanged_file_manifest=fs.manifest() == final.manifest(), strict_equal=before == after,
                  writes=writes)
    return report


def signals(messages):
    """Selected printk evidence for the normal K706 mount; export no line contents."""
    return {
        'ext4_mounts_p1': sum('EXT4-fs (mmcblk0p1): mounted filesystem' in s for s in messages),
        'check_mount': any('check_fs(): mount(' in s and 'prodnv,/mnt/vendor,' in s and '=0' in s
                           for s in messages),
        'check_unmount': any('check_fs' in s and ('unmount(/mnt/vendor) succeeded' in s or
                              'umount(/mnt/vendor)=0' in s) for s in messages),
        'fsck_p1': any('Running ' in s and 'e2fsck' in s and re.search(r'\bmmcblk0p1\b', s)
                       for s in messages),
        'normal_mount': any('__mount(' in s and 'prodnv' in s and 'target=/mnt/vendor,' in s
                            and '=0' in s for s in messages),
        'common_post_fs': any('processing action (post-fs)' in s and 'init.common.rc' in s for s in messages),
        'common_post_fs_data': any('processing action (post-fs-data)' in s and 'init.common.rc' in s
                                   for s in messages),
        'ext4_error_p1': any('EXT4-fs error (device mmcblk0p1)' in s for s in messages),
    }


def calibration_probe(data):
    """Locate one disposable bit in a validated, unshared calibration fixture.

    Return a partition-relative offset and expected inode. Never write here.
    No search by byte pattern and no fallback to an arbitrary sensor file.
    """
    fs = filesystem(data)
    check(fs.writable, 'shared blocks are not a safe marker target')
    path = next(name for name, role in SENSOR_FILES.items() if role == 'MMC3630 calibration')
    number = fs.lookup(path)
    inode = fs.inode(number)
    extents = fs.extents(inode)
    check(stat.S_ISREG(struct.unpack_from('<H', inode)[0]) and fs.size_of(inode) == 144 and
          struct.unpack_from('<H', inode, 26)[0] == 1, 'unexpected calibration fixture')
    check(len(extents) == 1 and extents[0][0] == 0 and extents[0][2] == 1, 'not one sensor data block')
    block = extents[0][1]
    owned = annotate(data, set())[5]
    check(any(e['inode'] == number and e['blocks'] == [block] for e in owned), 'wrong sensor extent')
    for other in [2] + [ino for _, ino, _ in fs.walk() if ino != number]:
        check(all(not (first <= block < first + n) for _, first, n in fs.extents(fs.inode(other))),
              'shared sensor extent')
    position = block * BLOCK + fs.size_of(inode) - 1
    check(fs.read(inode) == data[block * BLOCK:position + 1], 'inconsistent extent mapping')
    return position, number
