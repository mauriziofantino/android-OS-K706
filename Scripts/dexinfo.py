"""Minimal DEX reader: classes, methods and the references each method's bytecode makes.

Reads .dex files or the classes*.dex members of a .jar/.apk (standard library only). For a method it
lists, in bytecode order, the invoked methods, referenced fields, types and strings, plus the branch and
monitor instructions, which is enough to follow what an original service waits for without a full
decompiler. Instruction lengths follow the Dalvik format table (dex 035-039); switch and array payloads
are skipped by their own sizes. Quickened (odex/vdex) opcodes are not decoded.

Usage:
    dexinfo.py classes FILE [SUBSTRING]
    dexinfo.py methods FILE CLASS_DESCRIPTOR
    dexinfo.py refs FILE CLASS_DESCRIPTOR [METHOD_NAME]
    dexinfo.py strings FILE SUBSTRING          (classes and methods whose code uses a matching string)
"""
import argparse
import io
import struct
import sys
import zipfile
from pathlib import Path

# Instruction length in 16-bit code units, by opcode (Dalvik formats 10x ... 51l, 45cc, 4rcc).
LENGTHS = [1] * 256
for first, last, units in (
        (0x02, 0x02, 2), (0x03, 0x03, 3), (0x05, 0x05, 2), (0x06, 0x06, 3), (0x08, 0x08, 2), (0x09, 0x09, 3),
        (0x13, 0x13, 2), (0x14, 0x14, 3), (0x15, 0x16, 2), (0x17, 0x17, 3), (0x18, 0x18, 5), (0x19, 0x1a, 2),
        (0x1b, 0x1b, 3), (0x1c, 0x1c, 2), (0x1f, 0x20, 2), (0x22, 0x23, 2), (0x24, 0x26, 3), (0x29, 0x29, 2),
        (0x2a, 0x2c, 3), (0x2d, 0x3d, 2), (0x44, 0x6d, 2), (0x6e, 0x72, 3), (0x74, 0x78, 3), (0x90, 0xaf, 2),
        (0xd0, 0xe2, 2), (0xfa, 0xfb, 4), (0xfc, 0xfd, 3), (0xfe, 0xff, 2)):
    for opcode in range(first, last + 1):
        LENGTHS[opcode] = units

INVOKES = {0x6e: 'invoke-virtual', 0x6f: 'invoke-super', 0x70: 'invoke-direct', 0x71: 'invoke-static',
           0x72: 'invoke-interface', 0x74: 'invoke-virtual/range', 0x75: 'invoke-super/range',
           0x76: 'invoke-direct/range', 0x77: 'invoke-static/range', 0x78: 'invoke-interface/range',
           0xfa: 'invoke-polymorphic', 0xfb: 'invoke-polymorphic/range', 0xfc: 'invoke-custom',
           0xfd: 'invoke-custom/range'}
FIELD_OPS = {**{op: 'iget/iput' for op in range(0x52, 0x60)}, **{op: 'sget/sput' for op in range(0x60, 0x6e)}}
TYPE_OPS = {0x1c: 'const-class', 0x1f: 'check-cast', 0x20: 'instance-of', 0x22: 'new-instance', 0x23: 'new-array',
            0x24: 'filled-new-array', 0x25: 'filled-new-array/range'}
MARKERS = {0x1d: 'monitor-enter', 0x1e: 'monitor-exit', 0x27: 'throw', 0x28: 'goto', 0x29: 'goto/16',
           0x2a: 'goto/32', 0x0e: 'return-void', 0x0f: 'return', 0x10: 'return-wide', 0x11: 'return-object'}


def uleb128(data, offset):
    result = shift = 0
    while True:
        byte = data[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, offset
        shift += 7


class Dex:
    def __init__(self, data, label='classes.dex'):
        if data[:4] != b'dex\n':
            raise ValueError(f'{label}: not a DEX file')
        self.data, self.label = data, label
        header = struct.unpack_from('<8I', data, 0x38)
        (self.string_count, self.string_off, self.type_count, self.type_off, self.proto_count, self.proto_off,
         self.field_count, self.field_off) = header
        self.method_count, self.method_off, self.class_count, self.class_off = struct.unpack_from('<4I', data, 0x58)
        self._strings = {}

    def string(self, index):
        if index not in self._strings:
            offset, = struct.unpack_from('<I', self.data, self.string_off + 4 * index)
            _, start = uleb128(self.data, offset)
            end = self.data.index(b'\0', start)
            self._strings[index] = self.data[start:end].decode('utf-8', 'replace')
        return self._strings[index]

    def type_name(self, index):
        descriptor_index, = struct.unpack_from('<I', self.data, self.type_off + 4 * index)
        return self.string(descriptor_index)

    def proto(self, index):
        shorty, return_type, parameters = struct.unpack_from('<3I', self.data, self.proto_off + 12 * index)
        names = []
        if parameters:
            count, = struct.unpack_from('<I', self.data, parameters)
            names = [self.type_name(struct.unpack_from('<H', self.data, parameters + 4 + 2 * i)[0])
                     for i in range(count)]
        return '(' + ''.join(names) + ')' + self.type_name(return_type)

    def method(self, index):
        class_index, proto_index, name_index = struct.unpack_from('<HHI', self.data, self.method_off + 8 * index)
        return f'{self.type_name(class_index)}->{self.string(name_index)}{self.proto(proto_index)}'

    def field(self, index):
        class_index, type_index, name_index = struct.unpack_from('<HHI', self.data, self.field_off + 8 * index)
        return f'{self.type_name(class_index)}->{self.string(name_index)}:{self.type_name(type_index)}'

    def classes(self):
        for index in range(self.class_count):
            fields = struct.unpack_from('<8I', self.data, self.class_off + 32 * index)
            yield {'name': self.type_name(fields[0]), 'access': fields[1],
                   'super': self.type_name(fields[2]) if fields[2] != 0xFFFFFFFF else None,
                   'class_data': fields[6]}

    def methods(self, class_data):
        """[(method index, access flags, code offset)] of the direct and virtual methods of a class."""
        if not class_data:
            return []
        offset = class_data
        sizes = []
        for _ in range(4):
            value, offset = uleb128(self.data, offset)
            sizes.append(value)
        for _ in range(sizes[0] + sizes[1]):                       # static and instance fields
            _, offset = uleb128(self.data, offset)
            _, offset = uleb128(self.data, offset)
        result = []
        for count in sizes[2:]:
            index = 0
            for _ in range(count):
                difference, offset = uleb128(self.data, offset)
                access, offset = uleb128(self.data, offset)
                code, offset = uleb128(self.data, offset)
                index += difference
                result.append((index, access, code))
        return result

    def references(self, code_offset):
        """[(code unit, kind, text)] for the referencing instructions of a method body."""
        if not code_offset:
            return []
        units, = struct.unpack_from('<I', self.data, code_offset + 12)
        start = code_offset + 16
        result = []
        position = 0
        while position < units:
            word, = struct.unpack_from('<H', self.data, start + 2 * position)
            opcode = word & 0xFF
            if opcode == 0x00 and word in (0x0100, 0x0200, 0x0300):    # payload pseudo-instructions
                if word == 0x0100:
                    size, = struct.unpack_from('<H', self.data, start + 2 * position + 2)
                    position += size * 2 + 4
                elif word == 0x0200:
                    size, = struct.unpack_from('<H', self.data, start + 2 * position + 2)
                    position += size * 4 + 2
                else:
                    width, = struct.unpack_from('<H', self.data, start + 2 * position + 2)
                    size, = struct.unpack_from('<I', self.data, start + 2 * position + 4)
                    position += (size * width + 1) // 2 + 4
                continue
            operand = struct.unpack_from('<H', self.data, start + 2 * position + 2)[0] if LENGTHS[opcode] > 1 else 0
            if opcode in INVOKES:
                result.append((position, INVOKES[opcode], self.method(operand)))
            elif opcode == 0x1a:
                result.append((position, 'const-string', repr(self.string(operand))))
            elif opcode == 0x1b:
                index, = struct.unpack_from('<I', self.data, start + 2 * position + 2)
                result.append((position, 'const-string/jumbo', repr(self.string(index))))
            elif opcode in FIELD_OPS:
                result.append((position, FIELD_OPS[opcode], self.field(operand)))
            elif opcode in TYPE_OPS:
                result.append((position, TYPE_OPS[opcode], self.type_name(operand)))
            elif opcode in MARKERS:
                result.append((position, MARKERS[opcode], ''))
            elif 0x32 <= opcode <= 0x3d:
                result.append((position, 'if', f'{word:#06x}'))
            position += LENGTHS[opcode]
        return result


def load(path):
    path = Path(path)
    return from_bytes(path.read_bytes(), path.name)


def from_bytes(data, label='classes.dex'):
    """Dex files of a .dex file or of a jar/apk given as bytes."""
    if data[:4] == b'dex\n':
        return [Dex(data, label)]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = sorted((n for n in archive.namelist() if n.startswith('classes') and n.endswith('.dex')),
                       key=lambda n: (len(n), n))
        return [Dex(archive.read(name), name) for name in names]


def find_class(dexes, descriptor):
    for dex in dexes:
        for entry in dex.classes():
            if entry['name'] == descriptor:
                return dex, entry
    raise KeyError(descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Minimal DEX reader (classes, methods, references)')
    parser.add_argument('command', choices=('classes', 'methods', 'refs', 'strings'))
    parser.add_argument('file')
    parser.add_argument('arguments', nargs='*')
    options = parser.parse_args(argv)
    dexes = load(options.file)
    if options.command == 'classes':
        needle = options.arguments[0] if options.arguments else ''
        for dex in dexes:
            for entry in dex.classes():
                if needle in entry['name']:
                    print(dex.label, entry['name'], 'extends', entry['super'])
    elif options.command == 'methods':
        dex, entry = find_class(dexes, options.arguments[0])
        for index, access, code in dex.methods(entry['class_data']):
            print(f'{access:#06x}', dex.method(index), 'code' if code else 'abstract/native')
    elif options.command == 'refs':
        dex, entry = find_class(dexes, options.arguments[0])
        wanted = options.arguments[1] if len(options.arguments) > 1 else None
        for index, access, code in dex.methods(entry['class_data']):
            name = dex.method(index)
            if wanted and f'->{wanted}(' not in name:
                continue
            print('==', name)
            for position, kind, target in dex.references(code):
                print(f'  {position:5d} {kind:<22} {target}')
    else:
        needle = options.arguments[0]
        for dex in dexes:
            for entry in dex.classes():
                for index, access, code in dex.methods(entry['class_data']):
                    for position, kind, target in dex.references(code):
                        if kind.startswith('const-string') and needle in target:
                            print(dex.label, dex.method(index), position, target)
    return 0


if __name__ == '__main__':
    sys.exit(main())
