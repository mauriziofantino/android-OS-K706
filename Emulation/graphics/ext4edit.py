"""Minimal ext4 reader and editor for disposable testbench file-system copies (K706 NEXT, W-33).

Deliberately narrow; anything else is refused: 4 KiB blocks, 32-byte group descriptors (no 64bit), no flex_bg,
no metadata_csum. That covers the Android-built K706 images (compat ext_attr|resize_inode|dir_index, incompat
filetype|extents, ro_compat sparse_super|large_file|huge_file|gdt_csum|dir_nlink|extra_isize) and the synthetic
images written by Emulation/userdata.py.

Edits live in an overlay {block number: 4096 bytes} above a read-only block source, so a source image is never
written. Supported edits: growing the file system inside its last block group, regular files with contiguous
extents, fast symbolic links, entries in linear (non-htree) directories, and rewriting a file whose new content
still fits its allocated blocks. New inodes copy the in-inode extended attributes (the SELinux label) of a
template inode. check() recounts every bitmap against the group descriptors and the superblock and verifies the
descriptor checksums (gdt_csum).
"""
from __future__ import annotations

import hashlib
import stat
import struct

BLOCK = 4096
EXTENT_MAGIC = 0xF30A
EXTENTS_FL, INDEX_FL = 0x80000, 0x1000
COMPAT_ALLOWED = 0x0008 | 0x0010 | 0x0020                       # ext_attr, resize_inode, dir_index
INCOMPAT_ALLOWED = 0x0002 | 0x0040                              # filetype, extents
RO_COMPAT_ALLOWED = 0x0001 | 0x0002 | 0x0008 | 0x0010 | 0x0020 | 0x0040
RO_SHARED_BLOCKS = 0x4000                                       # e2fsdroid dedup: readable, never edited
RO_GDT_CSUM = 0x0010
FT_REG, FT_DIR, FT_SYMLINK = 1, 2, 7
MAX_EXTENT = 32768


class Ext4Error(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Ext4Error(message)


def crc16(data, crc=0xFFFF):
    """CRC-16 (polynomial 0x8005, reflected) as used by ext4 group-descriptor checksums."""
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def has_super(group):
    """sparse_super: backups in groups 0, 1 and powers of 3, 5 and 7."""
    if group in (0, 1):
        return True
    for base in (3, 5, 7):
        value = base
        while value < group:
            value *= base
        if value == group:
            return True
    return False


class FileBlocks:
    """Read-only block source over [(file path, byte offset, byte length)] pieces in logical order."""

    def __init__(self, pieces):
        self.pieces = []
        self.handles = {}
        cursor = 0
        for path, offset, length in pieces:
            require(length % BLOCK == 0, 'piece not block aligned')
            self.pieces.append((cursor, cursor + length, str(path), offset))
            cursor += length
        self.length = cursor

    def __call__(self, number):
        position = number * BLOCK
        for start, end, path, offset in self.pieces:
            if start <= position < end:
                handle = self.handles.get(path)
                if handle is None:
                    handle = self.handles[path] = open(path, 'rb')
                handle.seek(offset + position - start)
                data = handle.read(BLOCK)
                require(len(data) == BLOCK, f'short read at block {number}')
                return data
        raise Ext4Error(f'block {number} outside the block source')

    def close(self):
        for handle in self.handles.values():
            handle.close()
        self.handles = {}


class Ext4:
    """Reader/editor; `source(n)` returns block n of the unmodified image.

    Images with shared_blocks (deduplicated by e2fsdroid) can be read but not edited.
    """

    def __init__(self, source):
        self.source = source
        self.overlay = {}
        sb = self.superblock()
        require(struct.unpack_from('<H', sb, 0x38)[0] == 0xEF53, 'not an ext4 file system')
        require(1024 << struct.unpack_from('<I', sb, 0x18)[0] == BLOCK, 'only 4 KiB blocks are supported')
        compat, incompat, ro_compat = struct.unpack_from('<III', sb, 0x5C)
        require(not compat & ~COMPAT_ALLOWED and not incompat & ~INCOMPAT_ALLOWED and
                not ro_compat & ~(RO_COMPAT_ALLOWED | RO_SHARED_BLOCKS),
                f'unsupported features {compat:#x} {incompat:#x} {ro_compat:#x}')
        self.writable = not ro_compat & RO_SHARED_BLOCKS
        require(struct.unpack_from('<I', sb, 0x14)[0] == 0, 'first data block must be 0')
        self.gdt_csum = bool(ro_compat & RO_GDT_CSUM)
        self.blocks_per_group = struct.unpack_from('<I', sb, 0x20)[0]
        self.inodes_per_group = struct.unpack_from('<I', sb, 0x28)[0]
        self.inode_size = struct.unpack_from('<H', sb, 0x58)[0]
        self.uuid = bytes(sb[0x68:0x78])
        self.reserved_gdt = struct.unpack_from('<H', sb, 0xCE)[0]
        require(self.inode_size == 256 and self.blocks_per_group == 8 * BLOCK, 'unexpected geometry')
        self.groups = -(-self.blocks_count // self.blocks_per_group)
        self.gdt_blocks = -(-self.groups * 32 // BLOCK)

    # Raw access -------------------------------------------------------------------------------------------
    def block(self, number):
        data = self.overlay.get(number)
        return data if data is not None else self.source(number)

    def write_block(self, number, data):
        require(self.writable, 'this image uses shared_blocks and is read-only here')
        require(len(data) == BLOCK, 'block size')
        self.overlay[number] = bytes(data)

    def superblock(self):
        return bytearray(self.block(0)[1024:2048])

    def write_superblock(self, sb):
        first = bytearray(self.block(0))
        first[1024:2048] = sb
        self.write_block(0, first)

    def _sb_u32(self, offset):
        return struct.unpack_from('<I', self.superblock(), offset)[0]

    @property
    def blocks_count(self):
        return self._sb_u32(0x04)

    @property
    def inodes_count(self):
        return self._sb_u32(0x00)

    def group_length(self, group):
        return min(self.blocks_per_group, self.blocks_count - group * self.blocks_per_group)

    def descriptor(self, group):
        raw = self.block(1 + group * 32 // BLOCK)[(group * 32) % BLOCK:(group * 32) % BLOCK + 32]
        names = ('block_bitmap', 'inode_bitmap', 'inode_table', 'free_blocks', 'free_inodes', 'used_dirs',
                 'flags', 'exclude_bitmap', 'block_bitmap_csum', 'inode_bitmap_csum', 'itable_unused', 'checksum')
        return dict(zip(names, struct.unpack('<IIIHHHHIHHHH', raw)))

    def descriptor_checksum(self, group, raw):
        return crc16(self.uuid + struct.pack('<I', group) + bytes(raw[:30]))

    def write_descriptor(self, group, values):
        raw = bytearray(struct.pack('<IIIHHHHIHHHH', values['block_bitmap'], values['inode_bitmap'],
                                    values['inode_table'], values['free_blocks'], values['free_inodes'],
                                    values['used_dirs'], values['flags'], values['exclude_bitmap'],
                                    values['block_bitmap_csum'], values['inode_bitmap_csum'],
                                    values['itable_unused'], 0))
        if self.gdt_csum:
            struct.pack_into('<H', raw, 30, self.descriptor_checksum(group, raw))
        number = 1 + group * 32 // BLOCK
        table = bytearray(self.block(number))
        table[(group * 32) % BLOCK:(group * 32) % BLOCK + 32] = raw
        self.write_block(number, table)

    def inode_location(self, number):
        require(1 <= number <= self.inodes_count, f'inode {number} out of range')
        group, index = divmod(number - 1, self.inodes_per_group)
        offset = self.descriptor(group)['inode_table'] * BLOCK + index * self.inode_size
        return divmod(offset, BLOCK)

    def inode(self, number):
        block, offset = self.inode_location(number)
        return bytes(self.block(block)[offset:offset + self.inode_size])

    def write_inode(self, number, data):
        require(len(data) == self.inode_size, 'inode size')
        block, offset = self.inode_location(number)
        table = bytearray(self.block(block))
        table[offset:offset + self.inode_size] = data
        self.write_block(block, table)

    # Reading ----------------------------------------------------------------------------------------------
    @staticmethod
    def size_of(inode):
        return struct.unpack_from('<I', inode, 4)[0] | struct.unpack_from('<I', inode, 0x6C)[0] << 32

    def extents(self, inode):
        """[(logical block, physical block, count)] of an inode: extent tree (index nodes followed) or a classic
        block map limited to its 12 direct pointers (indirect maps are refused)."""
        if not struct.unpack_from('<I', inode, 0x20)[0] & EXTENTS_FL:
            pointers = struct.unpack_from('<15I', inode, 0x28)
            require(not any(pointers[12:]), 'indirect block maps are not supported')
            self.last_tree_blocks = []
            return [(index, pointer, 1) for index, pointer in enumerate(pointers[:12]) if pointer]
        result, tree_blocks = [], []

        def node(raw, expected_depth=None):
            magic, entries, maximum, depth = struct.unpack_from('<HHHH', raw, 0)
            require(magic == EXTENT_MAGIC and entries <= maximum, 'bad extent header')
            require(expected_depth in (None, depth) and depth <= 5, 'bad extent depth')
            for index in range(entries):
                position = 12 + 12 * index
                if depth:
                    leaf = struct.unpack_from('<I', raw, position + 4)[0] | \
                        struct.unpack_from('<H', raw, position + 8)[0] << 32
                    tree_blocks.append(leaf)
                    node(self.block(leaf), depth - 1)
                else:
                    logical, count, high, low = struct.unpack_from('<IHHI', raw, position)
                    require(count <= MAX_EXTENT, 'uninitialised extents are not supported')
                    result.append((logical, high << 32 | low, count))

        node(inode[0x28:0x64])
        self.last_tree_blocks = tree_blocks
        return result

    def read(self, inode):
        mode = struct.unpack_from('<H', inode, 0)[0]
        size = self.size_of(inode)
        if stat.S_ISLNK(mode) and not struct.unpack_from('<I', inode, 0x20)[0] & EXTENTS_FL:
            require(size < 60, 'slow symlinks without extents are not supported')
            return bytes(inode[0x28:0x28 + size])
        data = bytearray(size)
        for logical, physical, count in self.extents(inode):
            for index in range(count):
                position = (logical + index) * BLOCK
                if position >= size:
                    break
                chunk = self.block(physical + index)
                data[position:position + BLOCK] = chunk[:min(BLOCK, size - position)]
        return bytes(data)

    def entries(self, number):
        """[(name, inode, file type, block, offset)] of a directory (linear scan; htree nodes read as empty)."""
        inode = self.inode(number)
        require(stat.S_ISDIR(struct.unpack_from('<H', inode, 0)[0]), f'inode {number} is not a directory')
        result = []
        for logical, physical, count in self.extents(inode):
            for index in range(count):
                block_number = physical + index
                raw = self.block(block_number)
                position = 0
                while position < BLOCK:
                    child, length, name_length, kind = struct.unpack_from('<IHBB', raw, position)
                    require(length >= 8 and position + length <= BLOCK, 'corrupt directory entry')
                    if child:
                        result.append((raw[position + 8:position + 8 + name_length].decode('utf-8', 'replace'),
                                       child, kind, block_number, position))
                    position += length
        return result

    def lookup(self, path):
        number = 2
        for part in [p for p in path.split('/') if p]:
            match = [child for name, child, *_ in self.entries(number) if name == part]
            require(match, f'{path}: not found')
            number = match[0]
        return number

    def walk(self, number=2, prefix=''):
        """Yield (path, inode number, inode bytes) for every entry below directory `number`."""
        for name, child, kind, *_ in self.entries(number):
            if name in ('.', '..'):
                continue
            path = prefix + '/' + name
            inode = self.inode(child)
            yield path, child, inode
            if stat.S_ISDIR(struct.unpack_from('<H', inode, 0)[0]):
                yield from self.walk(child, path)

    # Bitmaps ----------------------------------------------------------------------------------------------
    @staticmethod
    def bit(bitmap, index):
        return bitmap[index >> 3] >> (index & 7) & 1

    @staticmethod
    def set_bit(bitmap, index, value):
        if value:
            bitmap[index >> 3] |= 1 << (index & 7)
        else:
            bitmap[index >> 3] &= ~(1 << (index & 7)) & 0xFF

    # Editing ----------------------------------------------------------------------------------------------
    def grow(self, new_blocks_count):
        """Extend the last block group to `new_blocks_count` blocks (no new groups, no new metadata)."""
        old = self.blocks_count
        last = self.groups - 1
        require(new_blocks_count > old, 'grow() only grows')
        require((new_blocks_count - 1) // self.blocks_per_group == last, 'growth would need a new block group')
        start = last * self.blocks_per_group
        descriptor = self.descriptor(last)
        bitmap = bytearray(self.block(descriptor['block_bitmap']))
        for index in range(old - start, new_blocks_count - start):
            require(self.bit(bitmap, index), 'padding bit beyond the old end is not set')
            self.set_bit(bitmap, index, 0)
        self.write_block(descriptor['block_bitmap'], bitmap)
        added = new_blocks_count - old
        descriptor['free_blocks'] += added
        self.write_descriptor(last, descriptor)
        sb = self.superblock()
        struct.pack_into('<I', sb, 0x04, new_blocks_count)
        struct.pack_into('<I', sb, 0x0C, struct.unpack_from('<I', sb, 0x0C)[0] + added)
        self.write_superblock(sb)
        # Backup superblocks carry the geometry (e2fsck compares it); their free counts stay as written by mkfs.
        for group in range(1, self.groups):
            if has_super(group):
                first = bytearray(self.block(group * self.blocks_per_group))
                struct.pack_into('<I', first, 0x04, new_blocks_count)
                self.write_block(group * self.blocks_per_group, first)
        return added

    def allocate_blocks(self, count):
        """First-fit contiguous run of `count` free blocks; marks them used and returns the first block."""
        for group in range(self.groups):
            descriptor = self.descriptor(group)
            if descriptor['free_blocks'] < count:
                continue
            bitmap = bytearray(self.block(descriptor['block_bitmap']))
            length, run = self.group_length(group), 0
            for index in range(length):
                run = run + 1 if not self.bit(bitmap, index) else 0
                if run == count:
                    first = index - count + 1
                    for used in range(first, index + 1):
                        self.set_bit(bitmap, used, 1)
                    self.write_block(descriptor['block_bitmap'], bitmap)
                    descriptor['free_blocks'] -= count
                    self.write_descriptor(group, descriptor)
                    sb = self.superblock()
                    struct.pack_into('<I', sb, 0x0C, struct.unpack_from('<I', sb, 0x0C)[0] - count)
                    self.write_superblock(sb)
                    return group * self.blocks_per_group + first
        raise Ext4Error(f'no contiguous run of {count} free blocks')

    def allocate_inode(self):
        for group in range(self.groups):
            descriptor = self.descriptor(group)
            if not descriptor['free_inodes']:
                continue
            bitmap = bytearray(self.block(descriptor['inode_bitmap']))
            for index in range(self.inodes_per_group):
                if not self.bit(bitmap, index):
                    self.set_bit(bitmap, index, 1)
                    self.write_block(descriptor['inode_bitmap'], bitmap)
                    descriptor['free_inodes'] -= 1
                    if self.gdt_csum:
                        descriptor['itable_unused'] = min(descriptor['itable_unused'],
                                                          self.inodes_per_group - index - 1)
                        descriptor['flags'] &= ~0x1                      # INODE_UNINIT
                    self.write_descriptor(group, descriptor)
                    sb = self.superblock()
                    struct.pack_into('<I', sb, 0x10, struct.unpack_from('<I', sb, 0x10)[0] - 1)
                    self.write_superblock(sb)
                    return group * self.inodes_per_group + index + 1
        raise Ext4Error('no free inode')

    def add_entry(self, directory, name, number, kind):
        raw_name = name.encode('utf-8')
        require(0 < len(raw_name) < 256 and b'/' not in raw_name, 'bad name')
        inode = self.inode(directory)
        require(not struct.unpack_from('<I', inode, 0x20)[0] & INDEX_FL, 'htree directories are not supported')
        require(all(existing != name for existing, *_ in self.entries(directory)), f'{name} already exists')
        needed = (8 + len(raw_name) + 3) & ~3
        for logical, physical, count in self.extents(inode):
            for index in range(count):
                block_number = physical + index
                raw = bytearray(self.block(block_number))
                position = 0
                while position < BLOCK:
                    child, length, name_length, _ = struct.unpack_from('<IHBB', raw, position)
                    used = (8 + name_length + 3) & ~3 if child else 0
                    if length - used >= needed:
                        if child:
                            struct.pack_into('<H', raw, position + 4, used)
                        start = position + used
                        struct.pack_into('<IHBB', raw, start, number, length - used, len(raw_name), kind)
                        raw[start + 8:start + 8 + len(raw_name)] = raw_name
                        self.write_block(block_number, raw)
                        return block_number
                    position += length
        raise Ext4Error(f'directory {directory} has no room (growing directories is not supported)')

    def _new_inode(self, template, mode, uid, gid, size, links):
        """Inode bytes cloned from `template` (times, extra fields, in-inode xattrs) with new identity fields."""
        data = bytearray(self.inode(template))
        struct.pack_into('<HHI', data, 0, mode, uid, size & 0xFFFFFFFF)
        struct.pack_into('<I', data, 0x14, 0)                                  # dtime
        struct.pack_into('<HH', data, 0x18, gid, links)
        struct.pack_into('<I', data, 0x64, 0)                                  # generation
        struct.pack_into('<I', data, 0x68, 0)                                  # external xattr block: none
        struct.pack_into('<I', data, 0x6C, size >> 32)
        struct.pack_into('<HH', data, 0x74, 0, 0)                              # blocks_hi, file_acl_hi
        require(struct.unpack_from('<I', self.inode(template), 0x68)[0] == 0, 'template uses an xattr block')
        return data

    def create_file(self, directory_path, name, content, template, mode=0o100644, uid=0, gid=0):
        """Regular file with one contiguous allocation; returns (inode number, first block, blocks)."""
        directory = self.lookup(directory_path)
        blocks = -(-len(content) // BLOCK)
        first = self.allocate_blocks(blocks) if blocks else 0
        for index in range(blocks):
            self.write_block(first + index, content[index * BLOCK:(index + 1) * BLOCK].ljust(BLOCK, b'\0'))
        number = self.allocate_inode()
        data = self._new_inode(template, mode, uid, gid, len(content), 1)
        extents = []
        cursor = 0
        while cursor < blocks:
            count = min(MAX_EXTENT, blocks - cursor)
            extents.append((cursor, first + cursor, count))
            cursor += count
        require(len(extents) <= 4, 'file too large for an in-inode extent list')
        tree = bytearray(60)
        struct.pack_into('<HHHHI', tree, 0, EXTENT_MAGIC, len(extents), 4, 0, 0)
        for index, (logical, physical, count) in enumerate(extents):
            struct.pack_into('<IHHI', tree, 12 + 12 * index, logical, count, physical >> 32, physical & 0xFFFFFFFF)
        data[0x28:0x64] = tree
        struct.pack_into('<I', data, 0x1C, blocks * (BLOCK // 512))
        struct.pack_into('<I', data, 0x20, EXTENTS_FL)
        self.write_inode(number, data)
        self.add_entry(directory, name, number, FT_REG)
        return number, first, blocks

    def create_symlink(self, directory_path, name, target, template, mode=0o120644, uid=0, gid=0):
        raw = target.encode('utf-8')
        require(0 < len(raw) < 60, 'only fast symlinks (< 60 bytes) are supported')
        directory = self.lookup(directory_path)
        number = self.allocate_inode()
        data = self._new_inode(template, mode, uid, gid, len(raw), 1)
        data[0x28:0x64] = raw.ljust(60, b'\0')
        struct.pack_into('<I', data, 0x1C, 0)
        struct.pack_into('<I', data, 0x20, 0)
        self.write_inode(number, data)
        self.add_entry(directory, name, number, FT_SYMLINK)
        return number

    def rewrite_file(self, path, content):
        """Replace a file's content in place; it must still fit the blocks already allocated to it.

        Sparse files (holes left by e2fsdroid for all-zero blocks) are supported: a block of the new content
        that falls in a hole between allocated blocks must be all zero and stays a hole. Content beyond the
        last allocated block is refused."""
        number = self.lookup(path)
        inode = bytearray(self.inode(number))
        blocks = list(self.extents(bytes(inode)))
        mapped = {logical + index for logical, _, count in blocks for index in range(count)}
        last = max(mapped, default=-1)
        for logical in range(-(-len(content) // BLOCK)):
            if logical not in mapped:
                require(logical < last and not any(content[logical * BLOCK:(logical + 1) * BLOCK]),
                        f'{path}: new content does not fit the allocated blocks (block {logical})')
        for logical, physical, count in blocks:
            for index in range(count):
                position = (logical + index) * BLOCK
                self.write_block(physical + index, content[position:position + BLOCK].ljust(BLOCK, b'\0'))
        struct.pack_into('<I', inode, 4, len(content) & 0xFFFFFFFF)
        struct.pack_into('<I', inode, 0x6C, len(content) >> 32)
        self.write_inode(number, inode)
        return number

    # Verification -----------------------------------------------------------------------------------------
    def check(self):
        """Recount bitmaps against descriptors and superblock; verify padding and descriptor checksums."""
        sb = self.superblock()
        free_blocks = free_inodes = 0
        problems = []
        for group in range(self.groups):
            descriptor = self.descriptor(group)
            raw = self.block(1 + group * 32 // BLOCK)[(group * 32) % BLOCK:(group * 32) % BLOCK + 32]
            if self.gdt_csum and descriptor['checksum'] != self.descriptor_checksum(group, raw):
                problems.append(f'group {group}: descriptor checksum')
            length = self.group_length(group)
            bitmap = self.block(descriptor['block_bitmap'])
            free = sum(1 for index in range(length) if not self.bit(bitmap, index))
            if any(not self.bit(bitmap, index) for index in range(length, self.blocks_per_group)):
                problems.append(f'group {group}: block bitmap padding not set')
            if free != descriptor['free_blocks']:
                problems.append(f"group {group}: {free} free blocks, descriptor says {descriptor['free_blocks']}")
            inodes = self.block(descriptor['inode_bitmap'])
            free_i = sum(1 for index in range(self.inodes_per_group) if not self.bit(inodes, index))
            if free_i != descriptor['free_inodes']:
                problems.append(f"group {group}: {free_i} free inodes, descriptor says {descriptor['free_inodes']}")
            if self.gdt_csum and descriptor['itable_unused']:
                tail = range(self.inodes_per_group - descriptor['itable_unused'], self.inodes_per_group)
                if any(self.bit(inodes, index) for index in tail):
                    problems.append(f'group {group}: used inode inside itable_unused')
            free_blocks += free
            free_inodes += free_i
        if free_blocks != struct.unpack_from('<I', sb, 0x0C)[0]:
            problems.append(f'superblock free blocks {struct.unpack_from("<I", sb, 0x0C)[0]} != {free_blocks}')
        if free_inodes != struct.unpack_from('<I', sb, 0x10)[0]:
            problems.append(f'superblock free inodes {struct.unpack_from("<I", sb, 0x10)[0]} != {free_inodes}')
        return {'ok': not problems, 'problems': problems, 'blocks': self.blocks_count, 'free_blocks': free_blocks,
                'free_inodes': free_inodes, 'groups': self.groups}

    def block_in_use(self, number):
        group, index = divmod(number, self.blocks_per_group)
        return bool(self.bit(self.block(self.descriptor(group)['block_bitmap']), index))

    def manifest(self):
        """{path: (mode, uid, gid, size, sha256 or symlink target, selinux label)} of the whole tree."""
        result = {}
        for path, number, inode in self.walk():
            mode, uid = struct.unpack_from('<HH', inode, 0)
            gid = struct.unpack_from('<H', inode, 0x18)[0]
            if stat.S_ISREG(mode):
                digest = hashlib.sha256(self.read(inode)).hexdigest()
            elif stat.S_ISLNK(mode):
                digest = '-> ' + self.read(inode).decode('utf-8', 'replace')
            else:
                digest = None
            result[path] = (oct(mode), uid, gid, self.size_of(inode), digest, selinux_label(inode))
        return result


def selinux_label(inode):
    """security.selinux value stored inside the inode (None when absent)."""
    extra = struct.unpack_from('<H', inode, 0x80)[0]
    base = 0x80 + extra
    if base + 4 > len(inode) or struct.unpack_from('<I', inode, base)[0] != 0xEA020000:
        return None
    position = base + 4
    while position + 16 <= len(inode):
        name_length, name_index, value_offset, _, value_size, _ = struct.unpack_from('<BBHIII', inode, position)
        if not name_length and not name_index:
            return None
        if name_index == 6 and inode[position + 16:position + 16 + name_length] == b'selinux':
            value = inode[base + 4 + value_offset:base + 4 + value_offset + value_size]
            return value.rstrip(b'\0').decode('ascii', 'replace')
        position += (16 + name_length + 3) & ~3
    return None
