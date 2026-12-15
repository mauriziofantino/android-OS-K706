"""Firmware-free introspection of ARM64 Linux ``Image`` files and their printk ring.

Nothing here embeds kernel bytes: callers pass an Image (for example the private stock
4.14.133 kernel extracted under ``Local/``) at run time.  The module supports the
compressed kallsyms layout emitted by ``scripts/kallsyms.c`` in Linux 4.x/5.x with
``CONFIG_KALLSYMS_BASE_RELATIVE`` (u64 or u32 markers, 8- or 256-byte table alignment,
offsets relative to ``_text`` when the stored base was left to boot-time RELA
relocation) and the variable-length ``struct printk_log`` ring used before 5.10.
"""
from __future__ import annotations

import bisect
import re
import struct
from dataclasses import dataclass

DIGITS = b'0\x001\x002\x003\x004\x005\x006\x007\x008\x009\x00'
TEXT_TYPES = frozenset('tTwW')
ARM64_KIMAGE_BASE = {39: 0xFFFFFF8008080000 - 0x80000, 48: 0xFFFF000008080000 - 0x80000}


@dataclass(frozen=True)
class ImageHeader:
    text_offset: int
    image_size: int
    flags: int

    @property
    def big_endian(self):
        return bool(self.flags & 1)

    @property
    def page_size(self):
        return {1: 4096, 2: 16384, 3: 65536}.get((self.flags >> 1) & 3)

    @property
    def placement_anywhere(self):
        return bool((self.flags >> 3) & 1)


def image_header(data):
    """Return the arm64 boot protocol header (Documentation/arm64/booting.txt)."""
    if len(data) < 64 or data[56:60] != b'ARM\x64':
        raise ValueError('not an ARM64 Image (missing ARM\\x64 magic)')
    _, _, text_offset, image_size, flags = struct.unpack_from('<IIQQQ', data, 0)
    return ImageHeader(text_offset, image_size, flags)


def _align_up(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


@dataclass(frozen=True)
class Layout:
    offsets: int
    relative_base_at: int
    relative_base: int
    num_syms_at: int
    names: int
    markers: int
    marker_width: int
    token_table: int
    token_index: int
    alignment: int
    count: int


class Kallsyms:
    """Decoded symbol table. ``value`` is ``_text``-relative when ``relative_base`` is 0."""

    def __init__(self, entries, layout):
        self.entries = entries                      # [(value, type, name)] sorted by value
        self.layout = layout
        self._values = [value for value, _, _ in entries]
        self._names = {}
        for value, kind, name in entries:
            self._names.setdefault(name, []).append((value, kind))
        text = [(v, n) for v, k, n in entries if k in TEXT_TYPES]
        self._text_values = [v for v, _ in text]
        self._text_names = [n for _, n in text]

    @property
    def relative(self):
        return self.layout.relative_base == 0

    def lookup(self, name, kinds=None):
        hits = [(v, k) for v, k in self._names.get(name, []) if kinds is None or k in kinds]
        if len(hits) != 1:
            raise KeyError(f'{name}: {len(hits)} matches')
        return hits[0][0]

    def find(self, name):
        return list(self._names.get(name, []))

    def symbolize(self, value, text_only=True):
        values, names = (self._text_values, self._text_names) if text_only else (
            self._values, [n for _, _, n in self.entries])
        index = bisect.bisect_right(values, value) - 1
        if index < 0:
            return None
        return f'{names[index]}+{value - values[index]:#x}'

    @classmethod
    def from_image(cls, data):
        for anchor in re.finditer(re.escape(DIGITS), data):
            try:
                return cls._decode(data, anchor.start())
            except (ValueError, IndexError, struct.error):
                continue
        raise ValueError('no verifiable kallsyms token table found')

    @classmethod
    def _decode(cls, data, digit_at):
        # Token 0x30 is "0"; walk back over the 48 preceding NUL-terminated tokens.
        start = digit_at
        for _ in range(0x30):
            end = start - 1
            if end <= 0 or data[end] != 0:
                raise ValueError('token walk')
            begin = data.rfind(b'\x00', 0, end) + 1
            if begin >= end:
                raise ValueError('empty token')
            start = begin
        tokens, cursor, positions = [], start, []
        for _ in range(256):
            end = data.index(b'\x00', cursor)
            if end == cursor:
                raise ValueError('empty token')
            positions.append(cursor - start)
            tokens.append(data[cursor:end])
            cursor = end + 1
        index_bytes = struct.pack('<256H', *positions)
        index_at = data.find(index_bytes, cursor, cursor + 0x200 + len(index_bytes))
        if index_at < 0:
            raise ValueError('token index not found')
        # scripts/kallsyms.c emits ".align 8": 256 bytes with ARM GNU as/LLVM (p2align), 8 elsewhere.
        alignments = [a for a in (256, 8) if start % a == 0 and index_at % a == 0]
        if not alignments:
            raise ValueError('unaligned token tables')
        for alignment in alignments:
            for width, fmt in ((8, '<Q'), (4, '<I')):
                try:
                    return cls._tables(data, tokens, start, index_at, alignment, width, fmt)
                except (ValueError, IndexError, struct.error):
                    continue
        raise ValueError('marker table not decodable')

    @classmethod
    def _tables(cls, data, tokens, token_at, index_at, alignment, width, fmt):
        cursor = token_at - width
        while struct.unpack_from(fmt, data, cursor)[0] == 0 and token_at - cursor < alignment + width:
            cursor -= width
        markers = []
        while True:
            value = struct.unpack_from(fmt, data, cursor)[0]
            markers.append(value)
            if value == 0:
                break
            if len(markers) > 1 and value >= markers[-2]:
                raise ValueError('markers not ascending')
            cursor -= width
            if len(markers) > 1 << 16:
                raise ValueError('marker walk')
        markers_at = cursor
        if markers_at % alignment:
            raise ValueError('marker alignment')
        markers.reverse()
        groups = len(markers)
        for num_at in range(markers_at - alignment, max(markers_at - (64 << 20), 0), -alignment):
            count = struct.unpack_from('<I', data, num_at)[0]
            if not (groups - 1) * 256 < count <= groups * 256:
                continue
            names_at = _align_up(num_at + 4, alignment)
            if alignment == 8 and width == 8:
                names_at = num_at + 8
            starts, pos = [], names_at
            for _ in range(count):
                starts.append(pos - names_at)
                pos += 1 + data[pos]
            if _align_up(pos, alignment) != markers_at and pos != markers_at:
                continue
            if any(starts[i << 8] != markers[i] for i in range(groups)):
                continue
            base_at = num_at - (alignment if alignment > 8 else 8)
            relative_base = struct.unpack_from('<Q', data, base_at)[0]
            offsets_at = base_at - _align_up(4 * count, alignment)
            offsets = struct.unpack_from(f'<{count}I', data, offsets_at)
            entries = []
            for i in range(count):
                at = names_at + starts[i]
                expanded = b''.join(tokens[b] for b in data[at + 1:at + 1 + data[at]])
                text = expanded.decode('latin-1')
                entries.append((relative_base + offsets[i], text[0], text[1:]))
            if any(entries[i][0] > entries[i + 1][0] for i in range(count - 1)):
                raise ValueError('symbols not sorted')
            layout = Layout(offsets_at, base_at, relative_base, num_at, names_at, markers_at,
                            width, token_at, index_at, alignment, count)
            return cls(entries, layout)
        raise ValueError('num_syms not found')


@dataclass(frozen=True)
class PrintkRecord:
    sequence: int
    timestamp_ns: int
    level: int
    facility: int
    flags: int
    text: str
    dictionary: str
    extra: bytes = b''

    def line(self):
        stamp = f'{self.timestamp_ns // 1_000_000_000:5d}.{self.timestamp_ns % 1_000_000_000 // 1000:06d}'
        return f'[{stamp}] <{self.level}> {self.text}'


def _walk(buffer, first_index, next_index, header, first_sequence, limit):
    records, index, sequence, wrapped = [], first_index, first_sequence, False
    while index != next_index:
        if len(records) >= limit:
            break
        if index + header > len(buffer):
            if wrapped:
                raise ValueError('second wrap')
            index, wrapped = 0, True
            continue
        ts, length, text_len, dict_len, facility, flags_level = struct.unpack_from('<QHHHBB', buffer, index)
        if length == 0:
            if wrapped:
                raise ValueError('second wrap')
            index, wrapped = 0, True
            continue
        if length < header + text_len + dict_len or index + length > len(buffer) or length % 4:
            raise ValueError(f'corrupt printk record at {index:#x}')
        body = buffer[index + header:index + header + text_len]
        meta = buffer[index + header + text_len:index + header + text_len + dict_len]
        records.append(PrintkRecord(sequence, ts, flags_level >> 5, facility, flags_level & 0x1F,
                                    body.decode('utf-8', 'replace'), meta.decode('utf-8', 'replace'),
                                    bytes(buffer[index + 16:index + header])))
        sequence += 1
        index += length
    return records


def printk_records(buffer, first_index, next_index, first_sequence=0, header=None, limit=200000):
    """Decode a pre-5.10 ``struct printk_log`` ring (``len == 0`` marks the wrap).

    ``header`` is 16 for mainline; vendor kernels append fields (UNISOC 4.14 with
    ``CONFIG_PRINTK_CPUID`` uses 20). When ``header`` is None every candidate size is
    tried and accepted only if the walk lands exactly on ``next_index``.
    """
    candidates = [header] if header else [16, 20, 24, 32]
    failures = {}
    for size in candidates:
        try:
            records = _walk(buffer, first_index, next_index, size, first_sequence, limit)
        except (ValueError, struct.error) as exc:
            failures[size] = str(exc)
            continue
        if records and all(r.text.isprintable() or '\n' in r.text or '\t' in r.text for r in records[:8]):
            return records
        failures[size] = 'non-printable text'
    raise ValueError(f'printk ring not decodable: {failures}')
