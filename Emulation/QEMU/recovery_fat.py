"""P3.2: deterministic empty MBR/FAT32 media for the recovery-only USB bench.

No import of an arbitrary image, no mount on the PC, no package parameter.
The seed is never writable by QEMU. Only the positive control gets an extra
throw-away QCOW2 layer and a dedicated block recorder, separate from eMMC.
"""
import json
import struct
from pathlib import Path

SECTOR = 512
SECTORS = 131072
SIZE = SECTOR * SECTORS
START = 2048
LENGTH = SECTORS - START
RESERVED = 32
# One sector per cluster. FAT32 needs two reserved entries and two tables;
# each sector of each table holds 128 entries and uses one volume sector.
FAT_SECTORS = (LENGTH - RESERVED + 2 + 129) // 130
FAT1 = START + RESERVED
FAT2 = FAT1 + FAT_SECTORS
ROOT = FAT2 + FAT_SECTORS
CLUSTERS = SECTORS - ROOT
DIRTY_BYTE = START * SECTOR + 65
MODES = ('fat32-ro', 'fat32-cow')


def check(ok, reason):
    if not ok:
        raise ValueError('recovery FAT32: ' + reason)


def chs(lba):
    cylinder, rem = divmod(lba, 255 * 63)
    head, sector = divmod(rem, 63)
    return bytes((head, (sector + 1) | ((cylinder >> 2) & 0xc0), cylinder & 0xff))


def empty_image():
    """Build one non-bootable LBA FAT32 partition, including backup BPB and FSInfo."""
    image = bytearray(SIZE)
    struct.pack_into('<B3sB3sII', image, 446, 0, chs(START), 0x0c, chs(SECTORS - 1), START, LENGTH)
    image[510:512] = b'\x55\xaa'
    bpb = bytearray(SECTOR)
    bpb[:11] = b'\xeb\x58\x90K706LAB '
    struct.pack_into('<HBHBHHBHHHII', bpb, 11, SECTOR, 1, RESERVED, 2, 0, 0, 0xf8, 0, 63, 255, START, LENGTH)
    struct.pack_into('<IHHIHH', bpb, 36, FAT_SECTORS, 0, 0, 2, 1, 6)
    # Synthetic volume ID, not a device identifier. No root volume-label entry.
    struct.pack_into('<BBBI11s8s', bpb, 64, 0x80, 0, 0x29, 0x0320fa32, b'NO NAME    ', b'FAT32   ')
    bpb[510:512] = b'\x55\xaa'
    info = bytearray(SECTOR)
    struct.pack_into('<I', info, 0, 0x41615252)
    struct.pack_into('<III', info, 484, 0x61417272, CLUSTERS - 1, 3)
    struct.pack_into('<I', info, 508, 0xaa550000)
    for relative in (0, 6):
        offset = (START + relative) * SECTOR
        image[offset:offset + SECTOR] = bpb
        image[offset + SECTOR:offset + 2 * SECTOR] = info
    for lba in (FAT1, FAT2):
        struct.pack_into('<III', image, lba * SECTOR, 0x0ffffff8, 0x0fffffff, 0x0fffffff)
    return image


def validate(data, *, allow_dirty=False):
    """Parse the actual bytes; only this empty fixture is accepted, not arbitrary FAT volumes."""
    check(len(data) == SIZE, 'size')
    check(data[510:512] == b'\x55\xaa' and data[446] == 0 and data[450] == 0x0c, 'MBR')
    first, count = struct.unpack_from('<II', data, 454)
    check(first == START and first + count == SECTORS and not any(data[462:510]), 'single partition')
    offset = first * SECTOR
    bpb = bytearray(data[offset:offset + SECTOR])
    check(bpb[510:] == b'\x55\xaa' and bpb[82:90] == b'FAT32   ', 'volume signature')
    bps, spc, reserved, copies = struct.unpack_from('<HBHB', bpb, 11)
    check((bps, spc, reserved, copies) == (512, 1, 32, 2), 'BPB layout')
    check(bpb[17:21] == bytes(4) and bpb[21:24] == b'\xf8\0\0', 'legacy BPB')
    hidden, total, fat_sectors, flags, version, root, fsinfo, backup = struct.unpack_from('<IIIHHIHH', bpb, 28)
    check((hidden, total, flags, version, root, fsinfo, backup) == (first, count, 0, 0, 2, 1, 6), 'FAT32 BPB')
    clusters = (total - reserved - copies * fat_sectors) // spc
    check(65525 <= clusters < 0x0ffffff5 and clusters + 2 <= fat_sectors * bps // 4, 'FAT32 capacity')
    check(fat_sectors == FAT_SECTORS and clusters == CLUSTERS, 'unexpected geometry')
    dirty = bpb[65]
    check(not dirty or (allow_dirty and dirty == 1), 'volume state')
    bpb[65] = 0
    duplicate = offset + backup * bps
    check(bpb == data[duplicate:duplicate + bps], 'backup boot sector')
    info = data[offset + bps:offset + 2 * bps]
    check(info == data[duplicate + bps:duplicate + 2 * bps], 'backup FSInfo')
    check(struct.unpack_from('<I', info, 0)[0] == 0x41615252 and
          struct.unpack_from('<III', info, 484) == (0x61417272, clusters - 1, 3) and
          struct.unpack_from('<I', info, 508)[0] == 0xaa550000, 'FSInfo')
    fat = offset + reserved * bps
    second = fat + fat_sectors * bps
    root_at = second + fat_sectors * bps
    check(struct.unpack_from('<III', data, fat) == (0x0ffffff8, 0x0fffffff, 0x0fffffff), 'root allocation')
    check(data[fat:second] == data[second:root_at] and not any(data[fat + 12:second]), 'FAT copies')
    check(data[root_at:root_at + bps] == bytes(bps), 'nonempty root')
    # This also detects unexpected boot code, orphaned payload or hidden files.
    expected = empty_image()
    expected[DIRTY_BYTE] = dirty
    check(data == expected, 'unexpected content outside volume state byte')
    return dict(bytes=len(data), partition_lba=first, partition_sectors=total, bytes_per_sector=bps,
                sectors_per_cluster=spc, fat_sectors=fat_sectors, clusters=clusters, free=clusters - 1,
                root_lba=root_at // bps, root_entries=0, dirty=bool(dirty))


class Medium:
    """Only private, newly created regular files inside one VM trial directory."""

    def __init__(self, folder, mode, tool):
        check(mode in MODES, 'unsupported mode')
        self.mode = mode
        self.tool = tool
        self.folder = Path(folder).resolve(strict=True)
        self.seed = self.folder / 'usb-clean.raw'
        self.overlay = self.folder / 'usb-only.qcow2'
        self.log = self.folder / 'usb-writes.bin'
        self.view = self.folder / 'usb-readback.raw'
        check(not any(p.exists() or p.is_symlink() for p in self.paths()), 'occupied scratch location')
        with self.seed.open('xb') as out:
            out.write(empty_image())
        self.geometry = validate(self.seed.read_bytes())
        self.stat = self.seed.stat().st_mtime_ns
        if mode == 'fat32-cow':
            tool('create', '-q', '-f', 'qcow2', '-F', 'raw', '-b', self.seed, self.overlay)
            self.validate_layer()
            self.log.touch(exist_ok=False)

    def paths(self):
        return (self.view, self.log, self.overlay, self.seed)

    def validate_layer(self):
        meta = json.loads(self.tool('info', '-f', 'qcow2', '--output=json', self.overlay))
        check(meta['format'] == 'qcow2' and meta['virtual-size'] == SIZE and
              meta['backing-filename-format'] == 'raw' and
              Path(meta['full-backing-filename']).resolve(strict=True) == self.seed, 'unexpected USB backing')

    def args(self):
        if self.mode == 'fat32-ro':
            node = {'driver': 'raw', 'file': {'driver': 'file', 'filename': str(self.seed)}, 'read-only': True}
        else:
            child = {'driver': 'qcow2', 'file': {'driver': 'file', 'filename': str(self.overlay)}}
            node = {'driver': 'blklogwrites', 'file': child, 'log-sector-size': SECTOR,
                    'log': {'driver': 'file', 'filename': str(self.log)}}
        node['node-name'] = 'fat-stick'
        return ['-global', 'sprd-musb.diagnostics=on', '-blockdev', json.dumps(node, separators=(',', ':')),
                '-device', 'usb-storage,bus=usb-bus.0,port=1,drive=fat-stick,removable=on']

    def closed_view(self):
        check(self.seed.stat().st_mtime_ns == self.stat and validate(self.seed.read_bytes()) == self.geometry,
              'seed changed')
        if self.mode == 'fat32-ro':
            return self.seed.read_bytes()
        self.validate_layer()
        self.tool('check', '-q', '-f', 'qcow2', self.overlay)
        check(not self.view.exists() and not self.view.is_symlink(), 'unexpected readback path')
        self.tool('convert', '-f', 'qcow2', '-O', 'raw', self.overlay, self.view)
        return self.view.read_bytes()

    def cleanup(self):
        for path in self.paths():
            path.unlink(missing_ok=True)


def writes_from_log(raw, commands, final):
    """Match a private USB blklogwrites v1 stream to completed WRITE(10)s in order.

    Only the synthetic disk's primary FAT32 volume state byte may change, even
    transiently. Validate the complete closed view independently of the log.
    """
    check(len(raw) >= SECTOR and len(raw) % SECTOR == 0, 'block recorder length')
    magic, version, count, size = struct.unpack_from('<QQQI', raw)
    check((magic, version, size) == (0x6a736677736872, 1, SECTOR), 'block recorder header')
    check(0 <= count <= len(raw) // SECTOR - 1, 'block recorder count')
    pos, flushes, nwrite = SECTOR, 0, 0
    state = empty_image()
    history = [0]
    for _ in range(count):
        check(pos + SECTOR <= len(raw), 'truncated record')
        lba, n, flags, extra = struct.unpack_from('<QQQQ', raw, pos)
        check(extra == 0 and flags in (0, 1), 'unsupported block operation')
        pos += SECTOR
        if flags == 1:
            check(lba == n == 0, 'invalid flush')
            flushes += 1
            continue
        check(nwrite < len(commands) and commands[nwrite] == (lba, n), 'SCSI/block write mismatch')
        nwrite += 1
        check(lba == START and n == 1, 'unexpected write outside primary boot sector')
        check(pos + SECTOR <= len(raw), 'truncated data')
        value = raw[pos + 65]
        check(value in (0, 1), 'unrecognised FAT state change')
        state[DIRTY_BYTE] = value
        data = raw[pos:pos + SECTOR]
        check(state[lba * SECTOR:(lba + 1) * SECTOR] == data, 'unexpected metadata write')
        if value != history[-1]:
            history.append(value)
        pos += SECTOR
    check(pos == len(raw) and nwrite == len(commands), 'incomplete recorder')
    check(state == final, 'replay differs from closed USB image')
    return dict(writes=nwrite, flushes=flushes, state_history=history, replay_matches=True)


def audit(medium, transfers):
    """Reopen the logical USB disk only after exit. Do not touch the eMMC."""
    final = medium.closed_view()
    check(len(final) == SIZE, 'closed USB size')
    geometry = validate(final, allow_dirty=medium.mode == 'fat32-cow')
    summary = dict(mode=medium.mode, seed_unchanged=True, geometry=geometry,
                   final_equal=not geometry['dirty'], read_only=medium.mode == 'fat32-ro')
    writes = [(lba, n) for op, lba, n in transfers if op == 'write']
    if medium.mode == 'fat32-cow':
        summary.update(writes_from_log(medium.log.read_bytes(), writes, final))
    else:
        check(not writes, 'write to protected volume')
        summary.update(writes=0, flushes=0, state_history=[0], replay_matches=None)
    reads = [(lba, lba + n) for op, lba, n in transfers if op == 'read']
    markers = {'mbr': 0, 'bpb': START, 'fsinfo': START + 1, 'fat1': FAT1, 'fat2': FAT2, 'root': ROOT}
    summary['read_regions'] = [name for name, sector in markers.items()
                               if any(lo <= sector < hi for lo, hi in reads)]
    return summary
