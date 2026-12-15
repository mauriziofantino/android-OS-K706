"""Minimal, dependency-free Flattened Device Tree (DTB) reader/writer.

Used by the K706 stock bench to derive run-specific DTBs (for example QEMU ``virt`` with the
PSCI conduit switched to SMC, or adapted copies of the original UMS512 tree) without dtc.
Every edit is applied to an in-memory tree and recorded by the caller; source blobs are
never modified in place.
"""
from __future__ import annotations

import struct

MAGIC = 0xD00DFEED
BEGIN_NODE, END_NODE, PROP, NOP, END = 1, 2, 3, 4, 9


class Node:
    def __init__(self, name='', props=None, children=None):
        self.name = name
        self.props = props if props is not None else []      # [(name, bytes)] in file order
        self.children = children if children is not None else []

    # ------------------------------------------------------------ lookup
    def child(self, name, create=False):
        for node in self.children:
            if node.name == name:
                return node
        if create:
            node = Node(name)
            self.children.append(node)
            return node
        return None

    def find(self, path, create=False):
        node = self
        for part in [p for p in path.split('/') if p]:
            nxt = node.child(part, create)
            if nxt is None:
                matches = [c for c in node.children if c.name.split('@')[0] == part]
                if len(matches) != 1:
                    return None
                nxt = matches[0]
            node = nxt
        return node

    def walk(self, prefix=''):
        path = prefix + '/' + self.name if self.name else (prefix or '/')
        yield path.replace('//', '/'), self
        for node in self.children:
            yield from node.walk(path if self.name else '')

    # ------------------------------------------------------------ properties
    def get(self, name, default=None):
        for key, value in self.props:
            if key == name:
                return value
        return default

    def has(self, name):
        return any(key == name for key, _ in self.props)

    def set(self, name, value):
        data = encode(value)
        for index, (key, _) in enumerate(self.props):
            if key == name:
                self.props[index] = (name, data)
                return
        self.props.append((name, data))

    def delete(self, name):
        before = len(self.props)
        self.props = [(k, v) for k, v in self.props if k != name]
        return before != len(self.props)

    def text(self, name):
        value = self.get(name)
        return None if value is None else value.rstrip(b'\x00').decode('latin-1')

    def strings(self, name):
        value = self.get(name)
        return [] if value is None else [s.decode('latin-1') for s in value.rstrip(b'\x00').split(b'\x00')]

    def cells(self, name):
        value = self.get(name)
        if value is None:
            return None
        return list(struct.unpack(f'>{len(value) // 4}I', value[:len(value) // 4 * 4]))


def encode(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode('latin-1') + b'\x00'
    if isinstance(value, int):
        return struct.pack('>I', value)
    if isinstance(value, (list, tuple)):
        if all(isinstance(v, str) for v in value):
            return b''.join(v.encode('latin-1') + b'\x00' for v in value)
        return struct.pack(f'>{len(value)}I', *value)
    raise TypeError(f'cannot encode {type(value).__name__}')


class Tree:
    def __init__(self, root, reservations=(), boot_cpuid=0):
        self.root = root
        self.reservations = list(reservations)
        self.boot_cpuid = boot_cpuid

    def find(self, path, create=False):
        return self.root.find(path, create)

    @classmethod
    def parse(cls, blob):
        magic, total, off_struct, off_strings, off_rsv, version, _, boot, size_strings, size_struct = \
            struct.unpack_from('>10I', blob, 0)
        if magic != MAGIC:
            raise ValueError('not a flattened device tree')
        if version < 16:
            raise ValueError(f'unsupported FDT version {version}')
        reservations, at = [], off_rsv
        while True:
            address, size = struct.unpack_from('>QQ', blob, at)
            at += 16
            if address == 0 and size == 0:
                break
            reservations.append((address, size))
        strings = blob[off_strings:off_strings + size_strings]
        at, end = off_struct, off_struct + size_struct
        stack, root = [], None
        while at < end:
            token = struct.unpack_from('>I', blob, at)[0]
            at += 4
            if token == BEGIN_NODE:
                stop = blob.index(b'\x00', at)
                node = Node(blob[at:stop].decode('latin-1'))
                at = (stop + 4) & ~3
                if stack:
                    stack[-1].children.append(node)
                else:
                    root = node
                stack.append(node)
            elif token == END_NODE:
                stack.pop()
            elif token == PROP:
                length, name_off = struct.unpack_from('>II', blob, at)
                at += 8
                name = strings[name_off:strings.index(b'\x00', name_off)].decode('latin-1')
                stack[-1].props.append((name, bytes(blob[at:at + length])))
                at = (at + length + 3) & ~3
            elif token == NOP:
                continue
            elif token == END:
                break
            else:
                raise ValueError(f'bad FDT token {token:#x} at {at - 4:#x}')
        if root is None or stack:
            raise ValueError('unbalanced FDT structure')
        return cls(root, reservations, boot)

    def serialize(self):
        strings, offsets = bytearray(), {}

        def name_offset(name):
            if name not in offsets:
                offsets[name] = len(strings)
                strings.extend(name.encode('latin-1') + b'\x00')
            return offsets[name]

        body = bytearray()

        def emit(node):
            body.extend(struct.pack('>I', BEGIN_NODE))
            body.extend(node.name.encode('latin-1') + b'\x00')
            while len(body) % 4:
                body.append(0)
            for key, value in node.props:
                body.extend(struct.pack('>III', PROP, len(value), name_offset(key)))
                body.extend(value)
                while len(body) % 4:
                    body.append(0)
            for child in node.children:
                emit(child)
            body.extend(struct.pack('>I', END_NODE))

        emit(self.root)
        body.extend(struct.pack('>I', END))
        rsv = b''.join(struct.pack('>QQ', a, s) for a, s in self.reservations) + bytes(16)
        off_rsv = 40
        off_struct = off_rsv + len(rsv)
        off_strings = off_struct + len(body)
        total = off_strings + len(strings)
        header = struct.pack('>10I', MAGIC, total, off_struct, off_strings, off_rsv, 17, 16,
                             self.boot_cpuid, len(strings), len(body))
        return header + rsv + bytes(body) + bytes(strings)
