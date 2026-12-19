"""Minimal OAT reader for Android 10 (OAT version 170): where the AOT code of a class's methods lies.

An Android 10 .odex is an ELF file whose `oatdata` region starts with the OatHeader ('oat\\n' '170\\0'), its
key-value store, then one OatDexFile record per dex file (location, checksum, dex offset and six table offsets).
The class offsets table gives, per class definition, an OatClass (status, type, optional bitmap of compiled
methods, then one code offset per compiled method, in class_data order: direct methods, then virtual ones).
Every compiled method is preceded by an 8-byte OatQuickMethodHeader whose second word is the code size.

Used by Emulation/adaptations.py (W-43) to prove that the instructions it patches lie inside the named methods.
Standard library only; the dex files come from the jar the .odex was compiled from (Scripts/dexinfo.py).

Usage:
    oatinfo.py header FILE.odex
    oatinfo.py class FILE.odex FILE.jar CLASS_DESCRIPTOR
"""
import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dexinfo  # noqa: E402

OAT_MAGIC = b'oat\n170\x00'
HEADER_FIELDS = ('magic', 'version', 'checksum', 'isa', 'isa_features', 'dex_file_count', 'oat_dex_files_offset',
                 'executable_offset', 'jni_dlsym_lookup', 'generic_jni_trampoline', 'imt_conflict_trampoline',
                 'resolution_trampoline', 'to_interpreter_bridge', 'key_value_store_size')
HEADER_SIZE = 56
KIND_ALL, KIND_SOME, KIND_NONE = 0, 1, 2


class OatError(ValueError):
    pass


class Oat:
    def __init__(self, data):
        self.data = data
        if data[:4] != b'\x7fELF' or data[4] != 2:
            raise OatError('not a 64-bit ELF file')
        phoff, = struct.unpack_from('<Q', data, 0x20)
        phentsize, phnum = struct.unpack_from('<HH', data, 0x36)
        self.segments = []
        for index in range(phnum):
            kind, _, offset, vaddr, _, filesz, _, _ = struct.unpack_from('<IIQQQQQQ', data, phoff + index * phentsize)
            if kind == 1:
                self.segments.append((offset, vaddr, filesz))
        self.oatdata = data.find(OAT_MAGIC)
        if self.oatdata < 0:
            raise OatError('no OAT 170 header (Android 10)')
        self.header = dict(zip(HEADER_FIELDS, struct.unpack_from('<4s4s12I', data, self.oatdata)))
        store = data[self.oatdata + HEADER_SIZE:self.oatdata + HEADER_SIZE + self.header['key_value_store_size']]
        parts = store.split(b'\x00')
        self.store = {parts[i].decode(): parts[i + 1].decode('utf-8', 'replace') for i in range(0, len(parts) - 1, 2)
                      if parts[i]}
        self.oatdata_vaddr = self.vaddr_of(self.oatdata)
        self.dex_files = []
        position = self.oatdata + self.header['oat_dex_files_offset']
        for _ in range(self.header['dex_file_count']):
            size, = struct.unpack_from('<I', data, position)
            location = data[position + 4:position + 4 + size].decode('utf-8', 'replace')
            position += 4 + size
            values = struct.unpack_from('<8I', data, position)
            position += 32
            self.dex_files.append({'location': location, 'checksum': values[0], 'dex_file_offset': values[1],
                                   'class_offsets_offset': values[2], 'lookup_table_offset': values[3],
                                   'dex_layout_sections_offset': values[4], 'method_bss_mapping_offset': values[5],
                                   'type_bss_mapping_offset': values[6], 'string_bss_mapping_offset': values[7]})

    def vaddr_of(self, file_offset):
        for offset, vaddr, size in self.segments:
            if offset <= file_offset < offset + size:
                return vaddr + file_offset - offset
        raise OatError(f'file offset {file_offset:#x} outside the loaded segments')

    def file_of(self, vaddr):
        for offset, start, size in self.segments:
            if start <= vaddr < start + size:
                return offset + vaddr - start
        raise OatError(f'address {vaddr:#x} outside the loaded segments')

    def oat_class(self, dex_index, class_def_index):
        record = self.dex_files[dex_index]
        offset, = struct.unpack_from('<I', self.data, self.oatdata + record['class_offsets_offset'] + 4 * class_def_index)
        status, kind = struct.unpack_from('<hH', self.data, self.oatdata + offset)
        cursor = self.oatdata + offset + 4
        bitmap = None
        if kind == KIND_SOME:
            size, = struct.unpack_from('<I', self.data, cursor)
            bitmap = self.data[cursor + 4:cursor + 4 + size]
            cursor += 4 + size
        if kind not in (KIND_ALL, KIND_SOME, KIND_NONE):
            raise OatError(f'class {class_def_index}: unknown OatClass type {kind}')
        return status, kind, bitmap, cursor

    def method_code(self, dex_index, class_def_index, method_count):
        """[(code file offset, code size) or None] for the methods of a class, in class_data order."""
        _, kind, bitmap, cursor = self.oat_class(dex_index, class_def_index)
        result, compiled = [], 0
        for method in range(method_count):
            if kind == KIND_NONE or (kind == KIND_SOME and not bitmap[method // 8] >> (method % 8) & 1):
                result.append(None)
                continue
            code_offset, = struct.unpack_from('<I', self.data, cursor + 4 * compiled)
            compiled += 1
            if not code_offset:
                result.append(None)
                continue
            start = self.file_of(self.oatdata_vaddr + code_offset)
            size = struct.unpack_from('<I', self.data, start - 4)[0] & 0x7FFFFFFF
            result.append((start, size))
        return result


def class_methods(odex, jar, descriptor):
    """[{'method', 'code_offset', 'code_size'}] of every method of `descriptor` (code_offset is a file offset).

    `jar` is the path of the jar the .odex was compiled from, or its dex files (dexinfo.Dex list)."""
    oat = Oat(odex)
    dexes = jar if isinstance(jar, list) else dexinfo.load(jar)
    if len(dexes) != len(oat.dex_files):
        raise OatError(f'{len(dexes)} dex files in the jar, {len(oat.dex_files)} in the OAT file')
    for record, dex in zip(oat.dex_files, dexes):
        # ART records the CRC-32 of the zip entry for a dex inside a jar (the adler32 of the header otherwise)
        if record['checksum'] not in (zlib.crc32(dex.data), struct.unpack_from('<I', dex.data, 8)[0]):
            raise OatError(f"{record['location']}: dex checksum differs from the OAT record")
    for dex_index, dex in enumerate(dexes):
        classes = list(dex.classes())
        hits = [index for index, entry in enumerate(classes) if entry['name'] == descriptor]
        if not hits:
            continue
        methods = dex.methods(classes[hits[0]]['class_data'])
        codes = oat.method_code(dex_index, hits[0], len(methods))
        return [{'method': dex.method(index).split('->', 1)[1], 'code_offset': code[0] if code else None,
                 'code_size': code[1] if code else 0} for (index, _, _), code in zip(methods, codes)]
    raise OatError(f'{descriptor} not found')


def movz_sites(data, start, size, imm16, hw=0):
    """[(file offset, word)] of A64 MOVZ (32 or 64 bit) instructions with the given immediate in a code range."""
    sites = []
    for offset in range(start, start + size, 4):
        word, = struct.unpack_from('<I', data, offset)
        if word & 0x7F800000 == 0x52800000 and (word >> 5) & 0xFFFF == imm16 and (word >> 21) & 3 == hw:
            sites.append((offset, word))
    return sites


def main(argv=None):
    parser = argparse.ArgumentParser(description='Minimal Android 10 OAT reader')
    parser.add_argument('command', choices=('header', 'class'))
    parser.add_argument('odex', type=Path)
    parser.add_argument('jar', type=Path, nargs='?')
    parser.add_argument('descriptor', nargs='?')
    options = parser.parse_args(argv)
    data = options.odex.read_bytes()
    if options.command == 'header':
        oat = Oat(data)
        print(json.dumps({'header': {k: (v.decode('latin-1') if isinstance(v, bytes) else v)
                                     for k, v in oat.header.items()},
                          'store': oat.store, 'dex_files': oat.dex_files}, indent=1))
        return 0
    for item in class_methods(data, options.jar, options.descriptor):
        print(f"{item['method']:70s} {item['code_offset'] or 0:#x} {item['code_size']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
