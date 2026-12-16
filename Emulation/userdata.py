"""Synthetic userdata for the STOCK eMMC: a deterministic, empty ext4 file system (K706 NEXT).

The original userdata partition was never acquired (privacy), so the base eMMC image keeps it zero.
The original Android 10 fstab mounts /data as f2fs or, failing that, ext4, without encryption flags
(vendor/etc/fstab.uis7862s_1h10), so an empty ext4 file system is enough for /data to mount.

MSYS2 has no e2fsprogs; this module writes the file system itself. Layout (documented, minimal):
4 KiB blocks, 32768 blocks and 4096 inodes of 256 bytes per group, no flex_bg, sparse_super backups,
no journal, no checksums (no metadata_csum / uninit_bg, so every bitmap and inode table is fully
initialised and the kernel never runs lazy inode-table initialisation). Features: compat ext_attr;
incompat filetype + extents (the same incompat set as the original system/vendor images); ro_compat
sparse_super + large_file + dir_nlink + extra_isize. Only the root directory and lost+found exist.
UUID, hash seed and timestamps are fixed, so the image is byte-for-byte reproducible.

The file system is written into its own qcow2 layer above stock-base.qcow2 (which is not modified);
emmc.overlay(..., userdata='ext4') stacks run overlays on that layer, userdata='blank' keeps the old
all-zero partition as a negative control.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from Emulation import emmc  # noqa: E402

BLOCK = 4096
BLOCKS_PER_GROUP = 32768
INODES_PER_GROUP = 4096
INODE_SIZE = 256
# The file system fills the GPT partition (less the crypto-footer reserve, see filesystem_bytes): Android's
# fs_mgr runs resize2fs on /data when the size differs, which takes minutes under emulation (receipts
# stock/k706-1797423017386234700, stock/k706-1797423574293167000). Unused inode tables stay sparse zeros.
TIMESTAMP = 1_790_000_000                   # fixed (2026-09-21T13:46:40Z) for reproducibility
UUID = bytes.fromhex('4b3730364e4558547573657264617461')   # "K706NEXTuserdata"
HASH_SEED = bytes.fromhex('4b3730364e4558546861736873656564')
LABEL = b'userdata'
ROOT_INO, LPF_INO, FIRST_INO = 2, 11, 11

COMPAT_EXT_ATTR = 0x0008
INCOMPAT_FILETYPE, INCOMPAT_EXTENTS = 0x0002, 0x0040
RO_SPARSE_SUPER, RO_LARGE_FILE, RO_DIR_NLINK, RO_EXTRA_ISIZE = 0x0001, 0x0002, 0x0020, 0x0040

LAYER = emmc.STORE / 'stock-userdata-ext4.qcow2'
STAMP = LAYER.with_suffix('.json')          # summary of the file system the layer was built from


def set_bits(bitmap, first, end):
    """Set bits [first, end) of a little-endian bitmap."""
    while first < end and first & 7:
        bitmap[first >> 3] |= 1 << (first & 7)
        first += 1
    whole = (end - first) >> 3
    bitmap[first >> 3:(first >> 3) + whole] = b'\xff' * whole
    first += whole << 3
    while first < end:
        bitmap[first >> 3] |= 1 << (first & 7)
        first += 1


def has_super(group):
    if group in (0, 1):
        return True
    for base in (3, 5, 7):
        value = base
        while value < group:
            value *= base
        if value == group:
            return True
    return False


def make_ext4(size):
    """Return ({block number: 4096-byte block}, summary) for an empty ext4 file system of `size` bytes."""
    blocks_count = size // BLOCK
    groups = -(-blocks_count // BLOCKS_PER_GROUP)
    gdt_blocks = -(-groups * 32 // BLOCK)
    itable_blocks = INODES_PER_GROUP * INODE_SIZE // BLOCK
    out = {}
    layout = []
    for group in range(groups):
        start = group * BLOCKS_PER_GROUP
        length = min(BLOCKS_PER_GROUP, blocks_count - start)
        meta = start + (1 + gdt_blocks if has_super(group) else 0)
        block_bitmap, inode_bitmap, inode_table = meta, meta + 1, meta + 2
        used = (inode_table + itable_blocks) - start
        if used + (2 if group == 0 else 0) > length:
            raise ValueError('last group too small for its metadata')
        layout.append({'start': start, 'length': length, 'block_bitmap': block_bitmap,
                       'inode_bitmap': inode_bitmap, 'inode_table': inode_table, 'used': used})
    root_block = layout[0]['inode_table'] + itable_blocks
    lpf_block = root_block + 1
    layout[0]['used'] += 2

    # Bitmaps.
    free_blocks_total = 0
    for group, info in enumerate(layout):
        bitmap = bytearray(BLOCK)
        set_bits(bitmap, 0, info['used'])
        set_bits(bitmap, info['length'], BLOCKS_PER_GROUP)       # past the end of the file system
        out[info['block_bitmap']] = bytes(bitmap)
        info['free_blocks'] = info['length'] - info['used']
        free_blocks_total += info['free_blocks']
        inodes = bytearray(BLOCK)
        if group == 0:
            set_bits(inodes, 0, LPF_INO)                           # inodes 1..11 in use
        set_bits(inodes, INODES_PER_GROUP, BLOCK * 8)              # padding past inodes_per_group
        out[info['inode_bitmap']] = bytes(inodes)
        info['free_inodes'] = INODES_PER_GROUP - (LPF_INO if group == 0 else 0)
        info['dirs'] = 2 if group == 0 else 0
    free_inodes_total = sum(info['free_inodes'] for info in layout)

    # Inodes: root (2) and lost+found (11).
    def inode(mode, links, block):
        data = bytearray(INODE_SIZE)
        struct.pack_into('<HHIIIIIHHII', data, 0, mode, 0, BLOCK, TIMESTAMP, TIMESTAMP, TIMESTAMP, 0, 0, links,
                         BLOCK // 512, 0)
        struct.pack_into('<I', data, 0x28, block)                 # i_block[0]: classic block map
        struct.pack_into('<H', data, 0x80, 32)                    # i_extra_isize
        struct.pack_into('<I', data, 0x90, TIMESTAMP)             # i_crtime
        return bytes(data)

    table = bytearray(BLOCK)
    table[(ROOT_INO - 1) * INODE_SIZE:ROOT_INO * INODE_SIZE] = inode(0o040755, 3, root_block)
    table[(LPF_INO - 1) * INODE_SIZE:LPF_INO * INODE_SIZE] = inode(0o040700, 2, lpf_block)
    out[layout[0]['inode_table']] = bytes(table)

    def dirent(ino, rec_len, name):
        return struct.pack('<IHBB', ino, rec_len, len(name), 2) + name + bytes(rec_len - 8 - len(name))

    out[root_block] = dirent(ROOT_INO, 12, b'.') + dirent(ROOT_INO, 12, b'..') + \
        dirent(LPF_INO, BLOCK - 24, b'lost+found')
    out[lpf_block] = dirent(LPF_INO, 12, b'.') + dirent(ROOT_INO, BLOCK - 12, b'..')

    # Group descriptor table (ext2 layout, 32-byte descriptors, no checksums).
    gdt = bytearray(gdt_blocks * BLOCK)
    for group, info in enumerate(layout):
        struct.pack_into('<IIIHHHH', gdt, group * 32, info['block_bitmap'], info['inode_bitmap'],
                         info['inode_table'], info['free_blocks'], info['free_inodes'], info['dirs'], 0)

    def superblock(group):
        sb = bytearray(1024)
        struct.pack_into('<IIIIIIIIIIIIIHhHHHHIIIIHHIHH', sb, 0,
                         groups * INODES_PER_GROUP, blocks_count, 0, free_blocks_total, free_inodes_total,
                         0, 2, 2, BLOCKS_PER_GROUP, BLOCKS_PER_GROUP, INODES_PER_GROUP,
                         0, TIMESTAMP, 0, -1, 0xEF53, 1, 1, 0, TIMESTAMP, 0, 0, 1, 0, 0,
                         FIRST_INO, INODE_SIZE, group)
        struct.pack_into('<III', sb, 0x5C, COMPAT_EXT_ATTR, INCOMPAT_FILETYPE | INCOMPAT_EXTENTS,
                         RO_SPARSE_SUPER | RO_LARGE_FILE | RO_DIR_NLINK | RO_EXTRA_ISIZE)
        sb[0x68:0x78] = UUID
        sb[0x78:0x78 + len(LABEL)] = LABEL
        sb[0xEC:0xFC] = HASH_SEED
        sb[0xFC] = 1                                               # half_md4 default hash
        struct.pack_into('<I', sb, 0x108, TIMESTAMP)               # s_mkfs_time
        struct.pack_into('<HH', sb, 0x15C, 32, 32)                 # s_min/want_extra_isize
        return bytes(sb)

    for group, info in enumerate(layout):
        if not has_super(group):
            continue
        first = bytearray(BLOCK)
        if group == 0:
            first[1024:2048] = superblock(0)
        else:
            first[0:1024] = superblock(group)
        out[info['start']] = bytes(first)
        for index in range(gdt_blocks):
            out[info['start'] + 1 + index] = bytes(gdt[index * BLOCK:(index + 1) * BLOCK])

    image_hash = hashlib.sha256()
    for number in sorted(out):
        image_hash.update(struct.pack('<Q', number) + out[number])
    summary = {'bytes': blocks_count * BLOCK, 'blocks': blocks_count, 'groups': groups,
               'inodes': groups * INODES_PER_GROUP, 'free_blocks': free_blocks_total,
               'free_inodes': free_inodes_total, 'nonzero_blocks': len(out),
               'root_block': root_block, 'lost_found_block': lpf_block,
               'content_sha256': image_hash.hexdigest()}
    return out, summary


def sparse_file(path, size):
    """Create `path` as a sparse file of `size` bytes without writing zeros.

    On Windows the file is flagged sparse (FSCTL_SET_SPARSE) and extended with SetFilePointerEx +
    SetEndOfFile: Python's truncate() goes through the CRT, which extends files by writing zeros.
    """
    handle_file = open(path, 'wb')
    if os.name == 'nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(handle_file.fileno()))
        returned = wintypes.DWORD()
        if not kernel32.DeviceIoControl(handle, 0x000900C4, None, 0, None, 0, ctypes.byref(returned), None):
            handle_file.close()
            raise OSError(ctypes.get_last_error(), 'FSCTL_SET_SPARSE failed')
        kernel32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p,
                                              wintypes.DWORD]
        if not (kernel32.SetFilePointerEx(handle, size, None, 0) and kernel32.SetEndOfFile(handle)):
            handle_file.close()
            raise OSError(ctypes.get_last_error(), 'extending the sparse file failed')
        kernel32.SetFilePointerEx(handle, 0, None, 0)
    else:
        handle_file.truncate(size)
    return handle_file


def allocated_bytes(path):
    """Bytes actually allocated on disk for `path` (sparse-aware on Windows)."""
    if os.name != 'nt':
        return os.stat(path).st_blocks * 512
    import ctypes
    from ctypes import wintypes
    high = wintypes.DWORD()
    low = ctypes.windll.kernel32.GetCompressedFileSizeW(str(path), ctypes.byref(high))
    return (high.value << 32) + low


def userdata_region():
    total_sectors, geometry = emmc.layout()
    first, last = next((f, l) for f, l, name in geometry if name == 'userdata')
    return 2 * emmc.BOOT_PART + first * 512, (last - first + 1) * 512


CRYPT_FOOTER = 16 * 1024                    # kept free at the end of userdata by Android's resize2fs


def filesystem_bytes():
    """Whole 4 KiB blocks of the userdata partition minus the 16 KiB crypto-footer reserve.

    Android 10's fs_mgr runs resize2fs on /data, which sets the maximum length to the partition minus
    16 KiB ("Encryption reserve 16K", receipt stock/k706-1797423574293167000); a file system of exactly
    that length leaves resize2fs nothing to do.
    """
    return (userdata_region()[1] - CRYPT_FOOTER) // BLOCK * BLOCK


def build(force=False):
    """Write the ext4 layer above the verified base image; returns a receipt dictionary.

    An existing layer is reused only when its stamp matches the file system this code generates.
    """
    blocks, summary = make_ext4(filesystem_bytes())
    offset, partition = userdata_region()
    if summary['bytes'] > partition:
        raise ValueError('synthetic file system larger than the userdata partition')
    if LAYER.exists():
        current = json.loads(STAMP.read_text(encoding='utf-8')) if STAMP.is_file() else {}
        if not force and current.get('content_sha256') == summary['content_sha256']:
            return verify(summary)
        LAYER.unlink()
        STAMP.unlink(missing_ok=True)
    started = time.monotonic()
    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', emmc.BASE_IMAGE, LAYER)
    with tempfile.TemporaryDirectory(dir=BASE / 'Local' / 'tmp') as folder:
        raw = Path(folder) / 'userdata-ext4.raw'
        with sparse_file(raw, summary['bytes']) as handle:
            for number in sorted(blocks):
                handle.seek(number * BLOCK)
                handle.write(blocks[number])
            handle.flush()
            allocated = allocated_bytes(raw)
            if allocated > 64 * 1024 ** 2:
                raise RuntimeError(f'temporary image is not sparse ({allocated} bytes allocated)')
        # The base image's userdata region is zero (never written), so zero clusters need no copy.
        emmc.qemu_img('convert', '-n', '--target-is-zero', '-f', 'raw', raw, '--target-image-opts',
                      emmc.region(LAYER, offset, summary['bytes']))
        emmc.qemu_img('compare', '--image-opts', f'driver=raw,file.driver=file,file.filename={raw}',
                      emmc.region(LAYER, offset, summary['bytes']))
    STAMP.write_text(json.dumps(summary, indent=1), encoding='utf-8')
    result = verify(summary)
    result['build_s'] = round(time.monotonic() - started, 1)
    return result


def verify(summary=None):
    summary = summary or make_ext4(filesystem_bytes())[1]
    offset, partition = userdata_region()
    info = json.loads(emmc.qemu_img('info', '--output=json', '--backing-chain', LAYER))
    emmc.qemu_img('check', LAYER)
    backing = info[0].get('backing-filename', '')
    if Path(backing).name != emmc.BASE_IMAGE.name:
        raise ValueError('userdata layer is not stacked on the verified base image')
    stamp = json.loads(STAMP.read_text(encoding='utf-8')) if STAMP.is_file() else {}
    if stamp.get('content_sha256') != summary['content_sha256']:
        raise ValueError('userdata layer was built from a different file system; rebuild it')
    return {'layer': str(LAYER), 'backing': backing, 'partition_offset': offset, 'partition_bytes': partition,
            'filesystem': summary, 'allocated_bytes': info[0].get('actual-size'),
            'synthetic': 'empty ext4 userdata generated by Emulation/userdata.py (not original data)'}


if __name__ == '__main__':
    print(json.dumps(emmc.receipt(build('--force' in sys.argv), prefix='userdata'), indent=1))
