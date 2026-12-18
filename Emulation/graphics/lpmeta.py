"""Android dynamic-partition (liblp) metadata of the super partition: read, validate, rewrite (K706 NEXT).

Format: system/core/fs_mgr/liblp (Android 10, metadata version 10.0). Layout inside super:
4 KiB reserved, geometry (4 KiB) and its backup (4 KiB), then metadata_slot_count primary slots of
metadata_max_size bytes, then the same number of backup slots. Each slot holds a 128-byte header (SHA-256 of
the header with its checksum field zeroed, SHA-256 of the tables) followed by the partition, extent, group and
block-device tables. Sectors are 512 bytes.

Only what the testbench needs is supported: version 10.0 headers, linear extents on block device 0, rewriting
the tables with new extents. The original super image is only read.
"""
from __future__ import annotations

import copy
import hashlib
import struct

SECTOR = 512
RESERVED = 4096
GEOMETRY_SIZE = 4096
GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
TARGET_LINEAR, TARGET_ZERO = 0, 1
ATTR_READONLY = 1


class LpError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise LpError(message)


def read_geometry(blob):
    """Geometry at offset 4096; its SHA-256 (with the checksum field zeroed) is verified."""
    raw = blob[RESERVED:RESERVED + 52]
    magic, struct_size = struct.unpack_from('<II', raw, 0)
    require(magic == GEOMETRY_MAGIC and struct_size == 52, 'bad LP geometry')
    zeroed = bytearray(raw)
    zeroed[8:40] = bytes(32)
    require(hashlib.sha256(zeroed).digest() == raw[8:40], 'LP geometry checksum mismatch')
    metadata_max_size, slot_count, logical_block_size = struct.unpack_from('<III', raw, 40)
    return {'metadata_max_size': metadata_max_size, 'metadata_slot_count': slot_count,
            'logical_block_size': logical_block_size}


def slot_offsets(geometry):
    """Byte offsets (inside super) of every primary and backup metadata slot."""
    base = RESERVED + 2 * GEOMETRY_SIZE
    size, count = geometry['metadata_max_size'], geometry['metadata_slot_count']
    primary = [base + slot * size for slot in range(count)]
    backup = [base + (count + slot) * size for slot in range(count)]
    return primary + backup


def parse(blob, offset):
    """One metadata slot as a dictionary; both checksums are verified."""
    magic, major, minor, header_size = struct.unpack_from('<IHHI', blob, offset)
    require(magic == HEADER_MAGIC, f'bad LP header magic at {offset}')
    require((major, minor) == (10, 0) and header_size == 128, f'unsupported LP metadata {major}.{minor}')
    header = bytes(blob[offset:offset + header_size])
    tables_size = struct.unpack_from('<I', header, 44)[0]
    tables = bytes(blob[offset + header_size:offset + header_size + tables_size])
    zeroed = bytearray(header)
    zeroed[12:44] = bytes(32)
    require(hashlib.sha256(zeroed).digest() == header[12:44], 'LP header checksum mismatch')
    require(hashlib.sha256(tables).digest() == header[48:80], 'LP tables checksum mismatch')
    descriptors = [struct.unpack_from('<III', header, 80 + 12 * index) for index in range(4)]
    sizes = (52, 24, 48, 64)
    for (table_offset, count, entry_size), expected in zip(descriptors, sizes):
        require(entry_size == expected and table_offset + count * entry_size <= tables_size, 'LP table bounds')

    def rows(index):
        table_offset, count, entry_size = descriptors[index]
        return [tables[table_offset + row * entry_size:table_offset + (row + 1) * entry_size]
                for row in range(count)]

    def name(raw):
        return raw[:36].split(b'\0')[0].decode('ascii')

    meta = {'header_size': header_size, 'partitions': [], 'extents': [], 'groups': [], 'block_devices': []}
    for raw in rows(0):
        attributes, first_extent, num_extents, group = struct.unpack_from('<IIII', raw, 36)
        meta['partitions'].append({'name': name(raw), 'attributes': attributes, 'first_extent': first_extent,
                                   'num_extents': num_extents, 'group': group})
    for raw in rows(1):
        num_sectors, target_type, target_data, target_source = struct.unpack_from('<QIQI', raw, 0)
        meta['extents'].append({'num_sectors': num_sectors, 'target_type': target_type,
                                'target_data': target_data, 'target_source': target_source})
    for raw in rows(2):
        flags, maximum_size = struct.unpack_from('<IQ', raw, 36)
        meta['groups'].append({'name': name(raw), 'flags': flags, 'maximum_size': maximum_size})
    for raw in rows(3):
        first_logical_sector, alignment, alignment_offset, size = struct.unpack_from('<QIIQ', raw, 0)
        flags = struct.unpack_from('<I', raw, 60)[0]
        meta['block_devices'].append({'first_logical_sector': first_logical_sector, 'alignment': alignment,
                                      'alignment_offset': alignment_offset, 'size': size,
                                      'name': raw[24:60].split(b'\0')[0].decode('ascii'), 'flags': flags})
    validate(meta)
    return meta


def serialize(meta, metadata_max_size):
    """Header + tables for `meta` with fresh checksums (version 10.0, 128-byte header)."""
    validate(meta)

    def name(text, size=36):
        raw = text.encode('ascii')
        require(len(raw) < size, f'LP name too long: {text}')
        return raw.ljust(size, b'\0')

    partitions = b''.join(name(p['name']) + struct.pack('<IIII', p['attributes'], p['first_extent'],
                                                         p['num_extents'], p['group'])
                          for p in meta['partitions'])
    extents = b''.join(struct.pack('<QIQI', e['num_sectors'], e['target_type'], e['target_data'],
                                   e['target_source']) for e in meta['extents'])
    groups = b''.join(name(g['name']) + struct.pack('<IQ', g['flags'], g['maximum_size']) for g in meta['groups'])
    devices = b''.join(struct.pack('<QIIQ', d['first_logical_sector'], d['alignment'], d['alignment_offset'],
                                   d['size']) + name(d['name']) + struct.pack('<I', d['flags'])
                       for d in meta['block_devices'])
    tables = partitions + extents + groups + devices
    descriptors = b''
    offset = 0
    for table, entry_size in ((partitions, 52), (extents, 24), (groups, 48), (devices, 64)):
        descriptors += struct.pack('<III', offset, len(table) // entry_size, entry_size)
        offset += len(table)
    header = bytearray(struct.pack('<IHHI', HEADER_MAGIC, 10, 0, 128) + bytes(32) +
                       struct.pack('<I', len(tables)) + hashlib.sha256(tables).digest() + descriptors)
    header[12:44] = hashlib.sha256(header).digest()
    blob = bytes(header) + tables
    require(len(blob) <= metadata_max_size, 'LP metadata larger than a slot')
    return blob


def validate(meta):
    """Extents inside block device 0 and after its metadata area, no overlaps, group budgets respected."""
    require(len(meta['block_devices']) == 1, 'only single-block-device super images are supported')
    device = meta['block_devices'][0]
    device_sectors = device['size'] // SECTOR
    used = []
    group_sectors = {}
    for partition in meta['partitions']:
        require(partition['group'] < len(meta['groups']), 'partition group out of range')
        require(partition['first_extent'] + partition['num_extents'] <= len(meta['extents']), 'extent range')
        total = 0
        for extent in meta['extents'][partition['first_extent']:partition['first_extent'] + partition['num_extents']]:
            total += extent['num_sectors']
            if extent['target_type'] == TARGET_ZERO:
                continue
            require(extent['target_type'] == TARGET_LINEAR and extent['target_source'] == 0, 'extent type')
            start, end = extent['target_data'], extent['target_data'] + extent['num_sectors']
            require(device['first_logical_sector'] <= start < end <= device_sectors,
                    f"{partition['name']}: extent outside the super device")
            used.append((start, end, partition['name']))
        group_sectors[partition['group']] = group_sectors.get(partition['group'], 0) + total
    used.sort()
    for (_, end, owner), (start, _, other) in zip(used, used[1:]):
        require(end <= start, f'extents of {owner} and {other} overlap')
    for index, sectors in group_sectors.items():
        limit = meta['groups'][index]['maximum_size']
        require(not limit or sectors * SECTOR <= limit, f"group {meta['groups'][index]['name']} over budget")


def partition_extents(meta, name):
    """[(target sector, sectors)] of a partition, in logical order."""
    partition = next(p for p in meta['partitions'] if p['name'] == name)
    chosen = meta['extents'][partition['first_extent']:partition['first_extent'] + partition['num_extents']]
    return [(extent['target_data'], extent['num_sectors']) for extent in chosen]


def partition_sectors(meta, name):
    return sum(sectors for _, sectors in partition_extents(meta, name))


def free_ranges(meta):
    """Unallocated [start, end) sector ranges of the super device."""
    device = meta['block_devices'][0]
    cursor, ranges = device['first_logical_sector'], []
    allocated = sorted((e['target_data'], e['target_data'] + e['num_sectors']) for e in meta['extents']
                       if e['target_type'] == TARGET_LINEAR)
    for start, end in allocated:
        if start > cursor:
            ranges.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < device['size'] // SECTOR:
        ranges.append((cursor, device['size'] // SECTOR))
    return ranges


def with_extents(meta, new_extents):
    """Copy of `meta` whose partitions use `new_extents` {name: [(target sector, sectors)]}; order is kept."""
    result = copy.deepcopy(meta)
    extents = []
    for partition in result['partitions']:
        chosen = new_extents.get(partition['name'], partition_extents(meta, partition['name']))
        partition['first_extent'] = len(extents)
        partition['num_extents'] = len(chosen)
        for start, sectors in chosen:
            extents.append({'num_sectors': sectors, 'target_type': TARGET_LINEAR, 'target_data': start,
                            'target_source': 0})
    result['extents'] = extents
    validate(result)
    return result
