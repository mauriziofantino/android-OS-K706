"""Read-only post-mortem view of a STOCK run's /data from its qcow2 overlay chain (K706 NEXT).

A k706 run writes only to its own overlay (Local/k706-qemu/runs/last-stock.qcow2), stacked on the synthetic
userdata layer and the verified base image. After the run this module resolves guest offsets through that
chain (a minimal qcow2 reader: standard and zero clusters, no compression, encryption, external data files
or extended L2 entries) and walks the ext4 file system the original Android wrote into userdata, using the
bounded extent walker of Scripts/inventory.py. Nothing is mounted and no image is modified.

Typical evidence: /data/system/packages.xml (PackageManagerService finished a scan), /data/tombstones,
/data/anr, /data/system/dropbox and the UNISOC ylog files.
"""
from __future__ import annotations

import json
import stat
import struct
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / 'Scripts'))
from inventory import Ext4, u16, u32  # noqa: E402

QCOW2_MAGIC = 0x514649FB
OFFSET_MASK = 0x00FFFFFFFFFFFE00


class Qcow2:
    """Guest-offset reads through a qcow2 image and its backing chain (read-only)."""

    def __init__(self, path):
        self.path = Path(path)
        self.file = open(self.path, 'rb')
        header = self.file.read(112)
        magic, version, backing_offset, backing_size, cluster_bits, self.size = struct.unpack('>IIQIIQ', header[:32])
        crypt, l1_size, l1_offset = struct.unpack('>IIQ', header[32:48])
        if magic != QCOW2_MAGIC or version not in (2, 3) or crypt:
            raise ValueError(f'{self.path.name}: unsupported qcow2 image')
        if version == 3:
            incompatible = struct.unpack('>Q', header[72:80])[0]
            if incompatible & ~0x1:                 # only the "dirty" bit is acceptable
                raise ValueError(f'{self.path.name}: unsupported qcow2 incompatible features {incompatible:#x}')
        self.cluster_bits = cluster_bits
        self.cluster = 1 << cluster_bits
        self.l2_bits = cluster_bits - 3
        self.file.seek(l1_offset)
        self.l1 = struct.unpack(f'>{l1_size}Q', self.file.read(8 * l1_size))
        self.l2_cache = {}
        self.backing = None
        if backing_offset:
            self.file.seek(backing_offset)
            name = self.file.read(backing_size).decode('utf-8')
            backing = Path(name)
            if not backing.is_absolute():
                backing = self.path.parent / backing
            self.backing = Qcow2(backing)

    def chain(self):
        image, names = self, []
        while image is not None:
            names.append(image.path.name)
            image = image.backing
        return names

    def _l2(self, offset):
        if offset not in self.l2_cache:
            self.file.seek(offset)
            self.l2_cache[offset] = struct.unpack(f'>{1 << self.l2_bits}Q', self.file.read(self.cluster))
        return self.l2_cache[offset]

    def _cluster(self, guest):
        """(kind, host offset) for the cluster containing `guest`: 'data', 'zero' or 'backing'."""
        l1_index = guest >> (self.cluster_bits + self.l2_bits)
        if l1_index >= len(self.l1) or not self.l1[l1_index] & OFFSET_MASK:
            return 'backing', 0
        entry = self._l2(self.l1[l1_index] & OFFSET_MASK)[(guest >> self.cluster_bits) & ((1 << self.l2_bits) - 1)]
        if entry & (1 << 62):
            raise ValueError(f'{self.path.name}: compressed clusters are not supported')
        if entry & 1:
            return 'zero', 0
        if entry & OFFSET_MASK:
            return 'data', entry & OFFSET_MASK
        return 'backing', 0

    def read(self, offset, length):
        out = bytearray()
        while length > 0:
            within = offset & (self.cluster - 1)
            count = min(length, self.cluster - within)
            kind, host = self._cluster(offset)
            if kind == 'data':
                self.file.seek(host + within)
                out += self.file.read(count)
            elif kind == 'backing' and self.backing is not None and offset < self.backing.size:
                out += self.backing.read(offset, min(count, self.backing.size - offset)).ljust(count, b'\0')
            else:
                out += bytes(count)
            offset += count
            length -= count
        return bytes(out)

    def close(self):
        image = self
        while image is not None:
            image.file.close()
            image = image.backing


class DataFs(Ext4):
    """The ext4 walker of Scripts/inventory.py over a byte range of a qcow2 chain."""

    def __init__(self, image, offset, length):        # noqa: super().__init__ expects a zip member
        self.image, self.start, self.length = image, offset, length
        sb = self.read(1024, 1024)
        if u16(sb, 56) != 0xEF53:
            raise ValueError('no ext4 superblock in userdata')
        self.incompat = u32(sb, 96)
        if self.incompat & ~0x42:
            raise ValueError(f'unsupported ext4 incompat features {self.incompat:#x}')
        self.block = 1024 << u32(sb, 24)
        self.ino_per_group = u32(sb, 40)
        self.ino_size = u16(sb, 88)
        self.desc_size = max(32, u16(sb, 254))
        self.ino_count = u32(sb, 0)
        self.inode_tables = {}
        self.seen_dirs = set()

    def read(self, pos, length):
        if not 0 <= pos <= pos + length <= self.length:
            raise ValueError('read beyond the userdata partition')
        return self.image.read(self.start + pos, length)

    def file_data(self, inode, limit=None):
        """Extent-mapped files via the inventory walker; classic block maps (direct blocks) here."""
        if u32(inode, 32) & 0x80000 or stat.S_ISLNK(u16(inode, 0)):
            return super().file_data(inode, limit)
        size = u32(inode, 4) | (u32(inode, 108) << 32)
        length = min(limit, size) if limit is not None else size
        blocks = [u32(inode, 40 + 4 * index) for index in range(12)]
        if length > 12 * self.block:
            raise ValueError('indirect block maps are not supported')
        data = b''.join(self.read(block * self.block, self.block) if block else bytes(self.block)
                        for block in blocks[:-(-length // self.block)])
        return data[:length]


def open_data(overlay):
    """(qcow2 chain, DataFs) for the userdata partition of a k706 run overlay."""
    from Emulation import userdata
    offset, partition = userdata.userdata_region()
    image = Qcow2(overlay)
    return image, DataFs(image, offset, partition)


def collect(overlay, limit=256 * 1024):
    """Small evidence bundle from /data: directory listing and selected logs (bounded)."""
    image, fs = open_data(overlay)
    try:
        listing, files = [], {}
        interesting = ('/system/packages.xml', '/system/packages.list', '/property/persistent_properties',
                       '/system/uiderrors.txt')
        for path, number, inode in fs.paths():
            mode = u16(inode, 0)
            size = u32(inode, 4) | (u32(inode, 108) << 32)
            listing.append({'path': path, 'dir': stat.S_ISDIR(mode), 'size': size})
            wanted = path in interesting or path.startswith(('/tombstones/', '/anr/', '/system/dropbox/', '/ylog/',
                                                             '/misc/logd/', '/local/tmp/k706-'))
            if wanted and stat.S_ISREG(mode) and len(files) < 64:
                # logcat files (persistent logd ones, or written by a console-tap command to /data/local/tmp/k706-*)
                # are the main evidence: keep up to 8 MiB of each
                large = path.startswith(('/misc/logd/', '/local/tmp/k706-'))
                files[path] = fs.file_data(inode, 8 << 20 if large else limit)
        return {'chain': image.chain(), 'entries': len(listing), 'listing': listing}, files
    finally:
        image.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / 'Local' / 'k706-qemu' / 'runs' / 'last-stock.qcow2'
    summary, files = collect(target)
    print(json.dumps({'chain': summary['chain'], 'entries': summary['entries'],
                      'top': sorted(e['path'] for e in summary['listing'] if e['path'].count('/') == 1),
                      'files': {k: len(v) for k, v in files.items()}}, indent=1))
