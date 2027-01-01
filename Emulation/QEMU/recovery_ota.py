"""K706 P3.3. Only the privately recorded 2026 stock full OTA is accepted.

The original bytes are never edited, signed or executed on the host. No
physical drive, passthrough, host mount, downgrade or wipe mode is provided.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
from typing import NamedTuple
import zipfile

from Scripts.known_digests import known
from Emulation.QEMU import recovery_fat as fat

RECORD = 'ota/2026/update.zip'
PROFILE = 'stock-ota-2026'
SECTOR = 512
SECTORS = 3 * 1024**3 // SECTOR
CLUSTER = 8
CHUNK = 4 << 20
START = fat.START
SIZE = SECTORS * SECTOR
LENGTH = SECTORS - START
# The tables may be a little larger than the minimum. The cluster count
# is always derived from the actual data area, not from table capacity.
FAT_SECTORS = ((LENGTH - fat.RESERVED) // CLUSTER + 2 + 127) // 128
FAT1 = START + fat.RESERVED
FAT2 = FAT1 + FAT_SECTORS
ROOT = FAT2 + FAT_SECTORS
CLUSTERS = (SECTORS - ROOT) // CLUSTER
FILE_LBA = ROOT + CLUSTER
SHORT = b'UPDATE  ZIP'
LONG = 'update.zip'
DIRECT = {'uboot': 'u-boot.bin', 'sml': 'sml.bin', 'trustos': 'tos.bin', 'teecfg': 'teecfg.bin',
          'vbmeta': 'vbmeta.img', 'vbmeta_system': 'vbmeta_system.img', 'vbmeta_vendor': 'vbmeta_vendor.img',
          'dtbo': 'dtbo.img', 'wcnmodem': 'wcnmodem.bin', 'gnssmodem': 'gnssmodem.bin', 'boot': 'boot.img'}
for _name in ('uboot', 'sml', 'trustos', 'teecfg', 'vbmeta'):
    DIRECT[_name + '_bak'] = DIRECT[_name]
BLOCK = ('product', 'vendor', 'system', 'socko')


class Verified(NamedTuple):
    path: Path
    size: int
    signed_bytes: int
    members: int


def check(ok, message):
    if not ok:
        raise ValueError('P3.3: ' + message)


def copy_range(source, count, target=None):
    """Read exactly count bytes with a fixed memory bound, even for the >2 GiB archive."""
    digest = hashlib.sha256()
    while count:
        data = source.read(min(CHUNK, count))
        check(data, 'short read')
        digest.update(data)
        if target is not None:
            check(target.write(data) == len(data), 'short write')
        count -= len(data)
    return digest.hexdigest()


def eocd_bounds(end, size):
    check(len(end) >= 28 and end.startswith(b'PK\x05\x06') and b'PK\x05\x06' not in end[4:], 'ambiguous ZIP end')
    signature_size, marker, comment = struct.unpack_from('<H2sH', end, len(end) - 6)
    check(marker == b'\xff\xff' and len(end) == comment + 22 and 6 < signature_size <= comment,
          'not an Android whole-file signature')
    check(size >= len(end) and int.from_bytes(end[20:22], 'little') == comment, 'inconsistent EOCD size')
    return size - comment - 2, end[-signature_size:-6]


def script_contract(archive):
    script = archive.read('META-INF/com/google/android/updater-script').decode('utf8')
    items = re.findall(r'package_extract_file\("([^"]+)",\s*"/dev/block/[^"\n]+/by-name/([^"/]+)"\)', script)
    check(len(items) == len(DIRECT) and {part: entry for entry, part in items} == DIRECT,
          'unexpected direct destination list')
    check(script.count('block_image_update(') == len(BLOCK) and all('"' + part + '.transfer.list"' in script
          for part in BLOCK), 'unexpected block update list')
    check('update_dynamic_partitions(' in script and 'format(' not in script and 'wipe_block_device(' not in script,
          'unexpected updater contract')
    for part in BLOCK:
        rows = archive.read(part + '.transfer.list').decode('ascii').splitlines()
        check(rows[0] == '4' and int(rows[1]) > 0 and rows[2:4] == ['0', '0'] and len(rows) > 4 and
              all(row.partition(' ')[0] in ('new', 'zero', 'erase') for row in rows[4:]), 'not a full v4 update')


def verify(archive_path, recovery, openssl, scratch):
    """Verify pinned local input and detached Android CMS using only V3 recovery trust."""
    from Scripts import firmware
    path = Path(archive_path).resolve(strict=True)
    check(path.is_file() and path.name == LONG, 'expected a regular OTA archive')
    size = path.stat().st_size
    check(0 < size <= (CLUSTERS - 1) * CLUSTER * SECTOR, 'package length')
    with path.open('rb') as stream:
        check(copy_range(stream, size) == known(RECORD) and not stream.read(1), 'unrecognised package')
    inv, parts = firmware.split_boot(recovery)
    ram = firmware.gzip.decompress(parts['ramdisk.cpio.gz'])

    def member(name):
        rows = [row for row in inv['cpio'] if row[0] == name]
        check(len(rows) == 1, 'stock recovery component missing')
        offset, length = rows[0][2:4]
        return ram[offset:offset + length]

    props = dict(line.split('=', 1) for line in member('prop.default').decode().splitlines()
                 if '=' in line and not line.startswith('#'))
    with zipfile.ZipFile(io.BytesIO(member('system/etc/security/otacerts.zip'))) as certs:
        check(len(certs.infolist()) == 1, 'expected one stock trust anchor')
        trust = certs.read(certs.infolist()[0])
    with zipfile.ZipFile(path) as package:
        names = package.namelist()
        check(len(names) == len(set(names)) and all(not (info.flag_bits & 1) for info in package.infolist()),
              'duplicate or encrypted entries')
        cert = package.read('META-INF/com/android/otacert')
        metadata = dict(row.split('=', 1) for row in package.read('META-INF/com/android/metadata').decode().splitlines()
                        if '=' in row)
        check(metadata['pre-device'] == props['ro.product.system.device'] == 'K706' and
              metadata['post-timestamp'] == props['ro.build.date.utc'] and
              metadata['post-build-incremental'] == props['ro.build.version.incremental'] and
              metadata['ota-type'] == 'BLOCK' and metadata['post-sdk-level'] == props['ro.build.version.sdk'] == '29' and
              props['ro.qf.platform'] == '7862' and not props.get('ro.qf.board.type') and
              'ota-wipe' not in metadata and 'ota-downgrade' not in metadata, 'not the same-build stock control')
        script_contract(package)
        check(package.testzip() is None, 'bad ZIP member CRC')
        end_len = 22 + len(package.comment)
    with path.open('rb') as source:
        source.seek(size - end_len)
        signed_length, signature = eocd_bounds(source.read(), size)

    def der(pem):
        return subprocess.check_output([str(openssl), 'x509', '-outform', 'DER'], input=pem, timeout=15)

    check(der(cert) == der(trust), 'recovery and OTA certificates differ')
    with tempfile.TemporaryDirectory(dir=scratch, prefix='trust-') as tmp:
        root = Path(tmp)
        anchor, sig, signed = root / 'public.pem', root / 'signature.der', root / 'signed-content'
        anchor.write_bytes(trust)
        sig.write_bytes(signature)
        with signed.open('xb') as out, path.open('rb') as source:
            copy_range(source, signed_length, out)
        cmd = [str(openssl), 'cms', '-verify', '-binary', '-verify_retcode', '-inform', 'DER', '-in', sig,
               '-content', signed, '-nointern', '-certfile', anchor, '-CAfile', anchor, '-no-CApath',
               '-no-CAstore', '-purpose', 'any', '-out', os.devnull]
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=240)
        check(result.returncode == 0, 'whole-file signature not verified with the pinned recovery certificate')
    return Verified(path, size, signed_length, len(names))


def directory_entry(length):
    """One lowercase long name with its matching 8.3 alias; no automatic-update flags."""
    check(0 < length <= (CLUSTERS - 1) * CLUSTER * SECTOR, 'empty or oversized package')
    short = bytearray(32)
    short[:11] = SHORT
    short[11] = 0x20
    stamp = (2026 - 1980) << 9 | 10 << 5 | 16
    for offset in (16, 18, 24):
        struct.pack_into('<H', short, offset, stamp)
    struct.pack_into('<HI', short, 26, 3, length)
    checksum = 0
    for octet in SHORT:
        checksum = (((checksum & 1) << 7) + (checksum >> 1) + octet) & 0xff
    long = bytearray(32)
    long[0], long[11], long[13] = 0x41, 0x0f, checksum
    chars = (LONG + '\0').encode('utf-16le').ljust(26, b'\xff')
    long[1:11], long[14:26], long[28:32] = chars[:10], chars[10:22], chars[22:]
    return bytes(long + short)


def header(length):
    """A single MBR partition, cluster 2 root, contiguous data from cluster 3."""
    entry = directory_entry(length)
    used = (length + CLUSTER * SECTOR - 1) // (CLUSTER * SECTOR)
    image = bytearray(FILE_LBA * SECTOR)
    struct.pack_into('<B3sB3sII', image, 446, 0, fat.chs(START), 0x0c, fat.chs(SECTORS - 1), START, LENGTH)
    image[510:512] = b'\x55\xaa'
    bpb = bytearray(SECTOR)
    bpb[:11] = b'\xeb\x58\x90K706LAB '
    struct.pack_into('<HBHBHHBHHHII', bpb, 11, SECTOR, CLUSTER, fat.RESERVED, 2, 0, 0, 0xf8,
                     0, 63, 255, START, LENGTH)
    struct.pack_into('<IHHIHH', bpb, 36, FAT_SECTORS, 0, 0, 2, 1, 6)
    struct.pack_into('<BBBI11s8s', bpb, 64, 0x80, 0, 0x29, 0x0330fa32, b'NO NAME    ', b'FAT32   ')
    bpb[510:] = b'\x55\xaa'
    info = bytearray(SECTOR)
    struct.pack_into('<I', info, 0, 0x41615252)
    free = CLUSTERS - 1 - used
    struct.pack_into('<III', info, 484, 0x61417272, free, 3 + used if free else 0xffffffff)
    struct.pack_into('<I', info, 508, 0xaa550000)
    for base in (START, START + 6):
        image[base * SECTOR:(base + 2) * SECTOR] = bpb + info
    first = FAT1 * SECTOR
    struct.pack_into('<III', image, first, 0x0ffffff8, 0x0fffffff, 0x0fffffff)
    for cluster in range(3, 2 + used):
        struct.pack_into('<I', image, first + cluster * 4, cluster + 1)
    struct.pack_into('<I', image, first + (2 + used) * 4, 0x0fffffff)
    image[FAT2 * SECTOR:ROOT * SECTOR] = image[first:FAT2 * SECTOR]
    image[ROOT * SECTOR:ROOT * SECTOR + 64] = entry
    return image


# Short-entry DIR_LstAccDate. The virtual clock predates FAT; the stock driver
# clamps access to 1980-01-01. All write timestamps, file bytes and sizes stay strict.
LAST_ACCESS = ROOT * SECTOR + 32 + 18
FAT_EPOCH = b'\x21\x00'


def check_header(content, size, *, mounted=False):
    expected = header(size)
    check(len(content) == len(expected), 'short USB metadata')
    dirty = content[fat.DIRTY_BYTE]
    access = content[LAST_ACCESS:LAST_ACCESS + 2]
    if mounted:
        check(dirty in (0, 1), 'unexpected FAT state')
        expected[fat.DIRTY_BYTE] = dirty
        if access == FAT_EPOCH:
            expected[LAST_ACCESS:LAST_ACCESS + 2] = access
    check(content == expected, 'unexpected directory or volume metadata')
    return dict(final_dirty=bool(dirty), accessed_at_epoch=access == FAT_EPOCH)


def check_volume(file, size, *, dirty_ok=False):
    """Read back all bytes including free space, independently of ZIP parsing."""
    check(file.stat().st_size == SIZE, 'wrong stick size')
    with file.open('rb') as source:
        content = source.read(FILE_LBA * SECTOR)
        state = check_header(content, size, mounted=dirty_ok)
        check(copy_range(source, size) == known(RECORD), 'OTA payload differs')
        while True:
            data = source.read(CHUNK)
            if not data:
                break
            check(not data.strip(b'\x00'), 'unexpected tail data')
    return state


class Medium:
    """Private large-volume counterpart to recovery_fat.Medium; never accept user disk paths."""
    def __init__(self, folder, package, tool):
        check(isinstance(package, Verified), 'run the stock verification gate first')
        self.package = package
        self.folder = Path(folder).resolve(strict=True)
        self.tool = tool
        self.seed = self.folder / 'usb-clean.raw'
        self.overlay = self.folder / 'usb-only.qcow2'
        self.log = self.folder / 'usb-writes.bin'
        self.view = self.folder / 'usb-readback.raw'
        check(not any(p.exists() or p.is_symlink() for p in self.paths()), 'occupied USB scratch location')
        with self.seed.open('xb') as out, package.path.open('rb') as source:
            out.write(header(package.size))
            check(copy_range(source, package.size, out) == known(RECORD) and not source.read(1),
                  'package changed between verification and copy')
            out.truncate(SIZE)
        check_volume(self.seed, package.size)
        self.stat = self.seed.stat().st_mtime_ns
        tool('create', '-q', '-f', 'qcow2', '-F', 'raw', '-b', self.seed, self.overlay)
        self.validate_layer()
        self.log.touch(exist_ok=False)

    def paths(self):
        return (self.view, self.log, self.overlay, self.seed)

    def validate_layer(self):
        info = json.loads(self.tool('info', '-f', 'qcow2', '--output=json', self.overlay))
        check(info['format'] == 'qcow2' and info['virtual-size'] == SIZE and
              info['backing-filename-format'] == 'raw' and
              Path(info['full-backing-filename']).resolve(strict=True) == self.seed, 'unexpected USB backing')

    def args(self):
        node = {'driver': 'blklogwrites', 'node-name': 'ota-stick', 'log-sector-size': SECTOR,
                'file': {'driver': 'qcow2', 'file': {'driver': 'file', 'filename': str(self.overlay)}},
                'log': {'driver': 'file', 'filename': str(self.log)}}
        return ['-global', 'sprd-musb.diagnostics=on', '-global', 'sprd-musb.hs-burst=on',
                '-blockdev', json.dumps(node, separators=(',', ':')),
                '-device', 'usb-storage,bus=usb-bus.0,port=1,drive=ota-stick,removable=on']

    def inspect(self):
        check(self.seed.stat().st_mtime_ns == self.stat, 'USB seed modified')
        self.validate_layer()
        check_volume(self.seed, self.package.size)
        self.tool('check', '-q', '-f', 'qcow2', self.overlay)
        check(not self.view.exists() and not self.view.is_symlink(), 'occupied USB readback location')
        self.tool('convert', '-f', 'qcow2', '-O', 'raw', self.overlay, self.view)
        state = check_volume(self.view, self.package.size, dirty_ok=True)
        return dict(stock_package_unchanged=True, seed_unchanged=True, **state)

    def cleanup(self):
        for path in self.paths():
            path.unlink(missing_ok=True)


class RetainedMedium(Medium):
    """P3.5. Use an exact post-cut USB view, never regenerate a clean FAT state here."""

    def __init__(self, folder, package, source, tool):
        check(isinstance(package, Verified), 'verified package required for a retained stick')
        self.folder = Path(folder).resolve(strict=True)
        check(source.is_file() and not source.is_symlink() and source.stat().st_size == SIZE
              and source.parent.resolve(strict=True) == self.folder and source.name in ('retained-0.raw', 'retained-1.raw'),
              'expected a retained private USB view')
        self.seed = source.resolve(strict=True)
        self.package = package
        self.tool = tool
        self.overlay = self.folder / 'usb-next.qcow2'
        self.log = self.folder / 'usb-next.bin'
        self.view = self.folder / ('retained-1.raw' if self.seed.name == 'retained-0.raw' else 'retained-2.raw')
        check(not any(p.exists() or p.is_symlink() for p in (*self.paths(), self.view)), 'occupied retained scratch')
        self.initial = check_volume(self.seed, package.size, dirty_ok=True)
        if self.seed.name == 'retained-0.raw':
            check(self.initial['final_dirty'] and self.initial['accessed_at_epoch'], 'not the original mounted cut')
        self.stat = self.seed.stat().st_mtime_ns
        tool('create', '-q', '-f', 'qcow2', '-F', 'raw', '-b', self.seed, self.overlay)
        self.validate_layer()
        self.log.touch(exist_ok=False)

    def paths(self):
        # Neither the immutable input nor the materialised output belongs to this VM's cleanup.
        return (self.log, self.overlay)

    def attachment(self, vm):
        """Use device and block state, not a command line or an assumed guest mount."""
        parent = '/machine/peripheral-anon'
        devices = [d['name'] for d in vm.qmp('qom-list', path=parent) if d['type'] == 'child<usb-storage>']
        check(len(devices) == 1, 'expected exactly one USB mass storage device')
        path = parent + '/' + devices[0]
        attached = vm.qmp('qom-get', path=path, property='attached')
        port = vm.qmp('qom-get', path=path, property='port')
        nodes = [d for d in vm.qmp('query-named-block-nodes') if d.get('node-name') == 'ota-stick']
        check(len(nodes) == 1 and nodes[0]['drv'] == 'blklogwrites' and not nodes[0]['ro'],
              'USB recording node missing or not writable')
        listing = vm.qmp('human-monitor-command', **{'command-line': 'info usb'})
        check(attached is True and port == '1' and listing.count(', Port 1,') == 1, 'USB stick not on port one')
        return dict(devices=1, attached=True, port=1, writable_recorder=True)

    def read_closed(self, root):
        """Read the recorded top after QEMU exits, following only this trial's known parent."""
        check(self.seed.stat().st_mtime_ns == self.stat, 'retained USB parent changed')
        check(not self.view.exists() and not self.view.is_symlink(), 'occupied output')
        layer = root / 'closed-stick.qcow2'
        check(layer.is_file() and not layer.is_symlink(), 'missing retained USB layer')
        info = json.loads(self.tool('info', '-f', 'qcow2', '--output=json', layer))
        check(info['format'] == 'qcow2' and info['virtual-size'] == SIZE and
              info['backing-filename-format'] == 'raw' and Path(info['full-backing-filename']).samefile(self.seed),
              'unexpected retained USB parent')
        self.tool('check', '-q', '-f', 'qcow2', layer)
        self.tool('convert', '-f', 'qcow2', '-O', 'raw', layer, self.view)
        return check_volume(self.view, self.package.size, dirty_ok=True)


# The actual user's data was not acquired. Do not substitute an existing VM
# state: this is a new, empty filesystem in a *separate* immutable layer.
FS_BLOCK = 4096
FOOTER = 16384


def fs_size(length):
    return (length - FOOTER) // FS_BLOCK * FS_BLOCK


def sparse_userdata(path, size):
    """Only fresh Android sparse v1 from make_f2fs, with zero fills/holes and bounded raw runs."""
    chunks = []
    offset = written = 0
    with path.open('rb') as source:
        magic, major, minor, fh, ch, block, blocks, count, crc = struct.unpack('<I4H4I', source.read(28))
        check((magic, major, minor, fh, ch, block, crc) == (0xed26ff3a, 1, 0, 28, 12, FS_BLOCK, 0) and
              blocks * block == size and 1 <= count <= 4096, 'unexpected sparse size or format')
        for _ in range(count):
            kind, unused, n, total = struct.unpack('<2H2I', source.read(ch))
            length = n * block
            check(0 < length <= size - offset and unused == 0, 'sparse range')
            if kind == 0xcac1:
                written += length
                check(total == ch + length and written <= 32 << 20, 'unexpected RAW extent')
                data = source.read(length)
                check(len(data) == length, 'short RAW extent')
                chunks.append(('userdata', offset, data))
            elif kind == 0xcac2:
                check(total == ch + 4 and source.read(4) == bytes(4), 'non-zero fill')
            else:
                check(kind == 0xcac3 and total == ch, 'unexpected sparse operation')
            offset += length
        check(offset == size and not source.read(1), 'sparse tail')
    check(chunks and chunks[0][1] == 0 and len(chunks[0][2]) >= 8192, 'missing F2FS superblocks')
    first = chunks[0][2]
    sb = first[1024:4096]
    check(sb == first[5120:8192] and struct.unpack_from('<I', sb)[0] == 0xf2f52010, 'F2FS mirrors')
    check(struct.unpack_from('<4I', sb, 8) == (9, 3, 12, 9) and
          struct.unpack_from('<Q', sb, 36)[0] * block == size, 'F2FS sectors or block count')
    check(struct.unpack_from('<I', sb, 2180)[0] == 1, 'expected encryption-capable Android 4.14 feature set')
    return chunks


def seed_check(base, seed, folder, *, scratch=None):
    """Verify zero backing, all seven generated runs, their allocation boundaries and the unused footer."""
    offset, length = base.partitions['userdata']
    size = fs_size(length)
    scratch = folder if scratch is None else scratch
    runs = sparse_userdata(folder / 'userdata.sparse', size)
    # DONT_CARE and zero fills are interchangeable only over verified zero input.
    mapping = json.loads(base.tool('map', '--output=json', '-f', 'qcow2', '--start-offset', offset,
                                   '--max-length', length, base.path))
    pos = offset
    for extent in mapping:
        n = extent['length']
        check(extent['start'] == pos and 0 < n <= offset + length - pos, 'bad userdata mapping')
        if not extent['zero']:
            check(n <= 1 << 20 and base.read(pos, n, scratch) == bytes(n), 'nonblank userdata, stop')
        pos += n
    check(pos == offset + length, 'incomplete zero check')
    actual = json.loads(seed.tool('map', '--output=json', '-f', 'qcow2', seed.path))
    seen = 0
    for extent in actual:
        if extent.get('depth') != 0:
            continue
        start = extent['start'] - offset
        end = start + extent['length']
        check(0 <= start < end <= size and end - start <= 32 << 20, 'allocation outside synthetic filesystem')
        expected = bytearray(end - start)
        for _, at, data in runs:
            left, right = max(at, start), min(at + len(data), end)
            if left < right:
                expected[left - start:right - start] = data[left - at:right - at]
                seen += right - left
        check(seed.read(offset + start, len(expected), scratch) == expected, 'unexpected synthetic sector')
    check(seen == sum(len(data) for _, _, data in runs), 'unaccounted synthetic bytes')
    check(seed.read(offset + size, length - size, scratch) == bytes(length - size), 'nonempty footer reserve')
    return dict(mode='synthetic-f2fs', fs_bytes=size, reserved=length - size, raw_bytes=seen,
                runs=len(runs), encryption_feature=True, other_allocations=0)


def new_userdata(base, root, mkfs):
    """Generate one new private sparse FILE. No path to a target is accepted from the caller."""
    from Emulation.QEMU import restore_trials as lab
    folder = root / 'user-seed'
    folder.mkdir(exist_ok=False)
    path = folder / 'userdata.sparse'
    size = fs_size(base.partitions['userdata'][1])
    tool = Path(mkfs).resolve(strict=True)
    check(tool.is_file() and tool.name.lower() == 'make_f2fs.exe', 'expected Android platform-tools make_f2fs')
    check(not path.exists() and not path.is_symlink(), 'occupied scratch file')
    cmd = [str(tool), '-S', str(size), '-t', '0', '-O', 'encrypt', '-l', 'userdata', path.name]
    result = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=160)
    check(result.returncode == 0 and path.is_file() and not path.is_symlink(), 'make_f2fs failed')
    seed = lab.inspect_layer(base, base.overlay(folder, sparse_userdata(path, size)), base)
    seed.tool('check', '-q', '-f', 'qcow2', seed.path)
    return seed, seed_check(base, seed, folder)
