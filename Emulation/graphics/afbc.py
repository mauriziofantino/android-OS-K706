"""AFBC policy of the original K706 Mali gralloc, decoded statically (W-33, E-S3-AFBC-POLICY).

The original /vendor/lib64/hw/gralloc.ums512.so (Arm Mali gralloc 1.x, SONAME gralloc.gondul.so)
decides for every allocation whether the buffer is AFBC-compressed. This module reads that binary from
the original vendor image and decodes, without executing anything:

* the IP capability words stored into .bss by the one-time initialiser that the compiler inlined into
  mali_gralloc_get_caps and mali_gralloc_select_format. They are immediates of the build: the library
  imports neither dlopen nor dlsym and reads one system property (ro.product.device), so no runtime
  probe, library or property can change them;
* which bit of the producer/consumer IP mask selects which capability word (TBZ/TBNZ dispatch in
  mali_gralloc_select_format): bit 1 is the GPU, bit 2 the DPU;
* the usage mask that forces a linear layout for CPU-accessible buffers (MOVZ + TST right before the
  "CPU R/W do not support AFBC" message).

The capability bits that gate each AFBC feature were read from the format validation that precedes the
"... Disabling MALI_GRALLOC_INTFMT_AFBC_*" messages (bit 1 basic, bit 2 split block, bit 7 tiled
headers); they are constants below, cross-checked by the regression test against the observed
allocation of the SurfaceFlinger client target (internal_format 0x300000001, usage 0x1a00).

Only a few A64 instruction classes are decoded (ADRP, ADD/LDR/STR/STRB immediate, MOVZ, ORR immediate
from the zero register, register MOV, ANDS shifted register as TST, TBZ/TBNZ, BL). Any other
instruction makes the tracker forget its destination register, so an unknown value is never invented.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Emulation.graphics import ext4edit, swiftshader  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / 'Local'
GRALLOC_PATH = '/lib64/hw/gralloc.ums512.so'          # inside the vendor partition
GET_CAPS = 'mali_gralloc_get_caps'
SELECT_FORMAT = '_Z26mali_gralloc_select_formatm24mali_gralloc_format_typemiPm'
CPU_MESSAGE = b'mali_gralloc_select_format CPU R/W do not support AFBC\0'
LOADER_IMPORTS = ('dlopen', 'dlsym', 'android_dlopen_ext', 'hw_get_module')
PROPERTY_PREFIXES = (b'ro.', b'persist.', b'debug.', b'vendor.', b'sys.')

IP_BITS = {1: 'gpu', 2: 'dpu'}                         # producer/consumer mask bits used below
CAPABILITY_OPTIONS_PRESENT = 1 << 0
CAPABILITY_AFBC_BASIC = 1 << 1
CAPABILITY_AFBC_SPLITBLK = 1 << 2
CAPABILITY_AFBC_TILED_HEADERS = 1 << 7
INTFMT_AFBC_BASIC = 1 << 32
INTFMT_AFBC_SPLITBLK = 1 << 33
HAL_PIXEL_FORMAT_RGBA_8888 = 1


def load_original_gralloc(firmware=LOCAL / 'Firmware.zip'):
    """Bytes of the original 64-bit gralloc, read from the stored vendor image of Firmware.zip."""
    start, length = swiftshader.stored_member(firmware, 'raw/vendor.img')
    vendor = ext4edit.Ext4(ext4edit.FileBlocks([(firmware, start, length)]))
    try:
        return vendor.read(vendor.inode(vendor.lookup(GRALLOC_PATH)))
    finally:
        vendor.source.close()


def dynamic_symbols(elf):
    """{name: (value, size, section index)} of the dynamic symbol table."""
    dynsym = elf.by_type[11]
    strtab = elf.sections[dynsym['link']]['offset']
    result = {}
    for index in range(1, dynsym['size'] // 24):
        name_offset, _, _, shndx, value, size = struct.unpack_from('<IBBHQQ', elf.data,
                                                                    dynsym['offset'] + 24 * index)
        result[elf.cstr(strtab + name_offset)] = (value, size, shndx)
    return result


def file_offset(elf, address):
    for section in elf.sections:
        if section['flags'] & 2 and section['type'] != 8 and \
                section['addr'] <= address < section['addr'] + section['size']:
            return address - section['addr'] + section['offset']
    raise ValueError(f'address {address:#x} is not backed by file data')


def sign_extend(value, bits):
    sign = 1 << (bits - 1)
    return (value & (sign - 1)) - (value & sign)


def decode_bit_masks(n, imms, immr, width):
    """A64 DecodeBitMasks for logical immediates (the wmask)."""
    length = ((n << 6) | (~imms & 0x3F)).bit_length() - 1
    if length < 1:
        return None
    size = 1 << length
    levels = size - 1
    ones = (1 << ((imms & levels) + 1)) - 1
    rotate = immr & levels
    element = ((ones >> rotate) | (ones << (size - rotate))) & ((1 << size) - 1)
    value = 0
    for shift in range(0, width, size):
        value |= element << shift
    return value


def decode(word, pc):
    """(kind, fields) for the decoded instruction classes, None otherwise."""
    rd = word & 0x1F
    rn = (word >> 5) & 0x1F
    if word & 0x9F000000 == 0x90000000:
        offset = sign_extend((((word >> 5) & 0x7FFFF) << 2) | ((word >> 29) & 3), 21) << 12
        return 'const', {'rd': rd, 'value': (pc & ~0xFFF) + offset}                  # ADRP
    if word & 0x7F800000 == 0x52800000:
        return 'const', {'rd': rd, 'value': ((word >> 5) & 0xFFFF) << (16 * ((word >> 21) & 3))}  # MOVZ
    if word & 0x7F800000 == 0x32000000 and rn == 31:                                 # ORR Rd, ZR, #imm
        value = decode_bit_masks((word >> 22) & 1, (word >> 10) & 0x3F, (word >> 16) & 0x3F,
                                 64 if word >> 31 else 32)
        return ('const', {'rd': rd, 'value': value}) if value is not None else None
    if word & 0x7FE0FFE0 == 0x2A0003E0:                                              # MOV Rd, Rm
        return 'move', {'rd': rd, 'rm': (word >> 16) & 0x1F}
    if word & 0x7F800000 == 0x11000000:                                              # ADD (immediate)
        shift = 12 if (word >> 22) & 1 else 0
        return 'add', {'rd': rd, 'rn': rn, 'imm': ((word >> 10) & 0xFFF) << shift}
    if word & 0xFFC00000 == 0xF9400000:                                              # LDR X, [Xn, #imm]
        return 'load', {'rd': rd, 'rn': rn, 'offset': ((word >> 10) & 0xFFF) * 8}
    if word & 0xFFC00000 == 0xF9000000:                                              # STR X, [Xn, #imm]
        return 'store', {'rt': rd, 'rn': rn, 'offset': ((word >> 10) & 0xFFF) * 8, 'size': 8}
    if word & 0xFFC00000 == 0x39000000:                                              # STRB W, [Xn, #imm]
        return 'store', {'rt': rd, 'rn': rn, 'offset': (word >> 10) & 0xFFF, 'size': 1}
    if word & 0xFFE0FC1F == 0xEA00001F:                                              # TST Xn, Xm
        return 'test', {'rn': rn, 'rm': (word >> 16) & 0x1F}
    if word & 0x7E000000 == 0x36000000:                                              # TBZ / TBNZ
        bit = ((word >> 31) << 5) | ((word >> 19) & 0x1F)
        target = pc + (sign_extend((word >> 5) & 0x3FFF, 14) << 2)
        return ('tbnz' if word & 0x01000000 else 'tbz'), {'rt': rd, 'bit': bit, 'target': target}
    if word & 0xFC000000 == 0x94000000:                                              # BL
        return 'call', {}
    return None


class Function:
    def __init__(self, elf, symbols=None, name=None, span=None):
        self.elf = elf
        self.start, self.size = span if span else symbols[name][:2]
        self.offset = file_offset(elf, self.start)

    def words(self, start=None, count=None):
        start = self.start if start is None else start
        end = self.start + self.size if count is None else min(start + 4 * count, self.start + self.size)
        for pc in range(start, end, 4):
            yield pc, struct.unpack_from('<I', self.elf.data, self.offset + pc - self.start)[0]


def trace(function, on_event):
    """Walk the function linearly, tracking registers that hold known constants or arguments."""
    registers = {index: ('argument', index) for index in range(8)}
    for pc, word in function.words():
        decoded = decode(word, pc)
        kind, fields = decoded if decoded else (None, {})
        if kind == 'const':
            registers[fields['rd']] = ('value', fields['value'])
        elif kind == 'move':
            source = registers.get(fields['rm']) if fields['rm'] != 31 else ('value', 0)
            if source is None:
                registers.pop(fields['rd'], None)
            else:
                registers[fields['rd']] = source
        elif kind == 'add':
            base = registers.get(fields['rn'])
            if base and base[0] == 'value':
                registers[fields['rd']] = ('value', base[1] + fields['imm'])
                on_event('address', pc, base[1] + fields['imm'], registers)
            else:
                registers.pop(fields['rd'], None)
        elif kind == 'load':
            base = registers.get(fields['rn'])
            if base and base[0] == 'value':
                registers[fields['rd']] = ('memory', base[1] + fields['offset'])
            else:
                registers.pop(fields['rd'], None)
        elif kind == 'store':
            base = registers.get(fields['rn'])
            value = ('value', 0) if fields['rt'] == 31 else registers.get(fields['rt'])
            if base and base[0] in ('value', 'argument') and value:
                on_event('store', pc, (base, fields['offset'], fields['size'], value), registers)
        elif kind == 'test':
            on_event('test', pc, (registers.get(fields['rn']), registers.get(fields['rm'])), registers)
        elif kind in ('tbz', 'tbnz'):
            on_event(kind, pc, fields, registers)
        elif kind == 'call':
            for index in list(range(19)) + [30]:
                registers.pop(index, None)
        elif word & 0xFFC00000 != 0xA9000000 and word & 0xFFC00000 != 0xA9400000:
            registers.pop(word & 0x1F, None)        # unknown instruction: its destination is unknown


def capability_stores(function):
    """[(address, value)] of 64-bit constant stores into .bss made by the inlined initialiser."""
    stores = []

    def on_event(kind, pc, detail, registers):
        if kind != 'store':
            return
        base, offset, size, value = detail
        if size == 8 and base[0] == 'value' and value[0] == 'value':
            stores.append((base[1] + offset, value[1]))

    trace(function, on_event)
    return stores


def ip_dispatch(function, words):
    """{IP bit: sorted capability word addresses} from TBZ/TBNZ branches into 'ADRP; LDR' blocks."""
    mapping = {}

    def on_event(kind, pc, detail, registers):
        if kind not in ('tbz', 'tbnz'):
            return
        block = detail['target'] if kind == 'tbnz' else pc + 4
        if not function.start <= block < function.start + function.size - 4:
            return
        first, second = [decode(word, address) for address, word in function.words(block, 2)]
        if first and second and first[0] == 'const' and second[0] == 'load' and \
                second[1]['rn'] == first[1]['rd']:
            address = first[1]['value'] + second[1]['offset']
            if address in words:
                mapping.setdefault(detail['bit'], set()).add(address)

    trace(function, on_event)
    return {bit: sorted(addresses) for bit, addresses in sorted(mapping.items())}


def cpu_usage_mask(function, message_address):
    """Value of the TST mask that guards the 'CPU R/W do not support AFBC' message."""
    found = []
    last_test = {}

    def on_event(kind, pc, detail, registers):
        if kind == 'test':
            mask = detail[1]
            last_test.update(pc=pc, value=mask[1] if mask and mask[0] == 'value' else None)
        elif kind == 'address' and detail == message_address and last_test and pc - last_test['pc'] <= 32:
            found.append(last_test['value'])

    trace(function, on_event)
    return found[0] if len(set(found)) == 1 else None


def property_names(data):
    names = []
    for chunk in data.split(b'\0'):
        if chunk.startswith(PROPERTY_PREFIXES) and all(32 < byte < 127 for byte in chunk) and b'.' in chunk[3:]:
            names.append(chunk.decode('ascii'))
    return sorted(set(names))


def analyse(data):
    elf = swiftshader.Elf(data)
    soname, needed = elf.dynamic()
    symbols = dynamic_symbols(elf)
    defined, undefined = elf.symbols()
    get_caps = Function(elf, symbols, GET_CAPS)
    select_format = Function(elf, symbols, SELECT_FORMAT)

    initialiser = capability_stores(get_caps)
    words = dict(initialiser)
    inlined = capability_stores(select_format)
    copies_agree = all(words.get(address) == value for address, value in inlined)
    text_section = next(s for s in elf.sections if s['label'] == '.text')
    everywhere = [(address, value) for address, value in
                  capability_stores(Function(elf, span=(text_section['addr'], text_section['size'])))
                  if address in words]
    copies_agree = copies_agree and all(words[address] == value for address, value in everywhere)
    copies = min(sum(1 for address, _ in everywhere if address == word) for word in words)
    dispatch = ip_dispatch(select_format, words)
    caps = {}
    for bit, name in IP_BITS.items():
        addresses = dispatch.get(bit, [])
        caps[name] = words[addresses[0]] if len(addresses) == 1 else None
    message = data.index(CPU_MESSAGE)
    message_address = next(s['addr'] + message - s['offset'] for s in elf.sections
                           if s['flags'] & 2 and s['offset'] <= message < s['offset'] + s['size'])
    common = (caps['gpu'] or 0) & (caps['dpu'] or 0)
    predicted = HAL_PIXEL_FORMAT_RGBA_8888
    if common & CAPABILITY_AFBC_BASIC:
        predicted |= INTFMT_AFBC_BASIC
        if common & CAPABILITY_AFBC_SPLITBLK:
            predicted |= INTFMT_AFBC_SPLITBLK
    return {
        'sha256': hashlib.sha256(data).hexdigest(),
        'soname': soname,
        'needed': needed,
        'loader_imports': sorted(name for name, *_ in undefined if name in LOADER_IMPORTS),
        'imports_property_get': any(name == 'property_get' for name, *_ in undefined),
        'property_names': property_names(data),
        'capability_words': {f'{address:#x}': value for address, value in sorted(words.items())},
        'initialiser_stores': {'mali_gralloc_get_caps': len(initialiser),
                               'mali_gralloc_select_format': len(inlined)},
        'initialiser_copies': copies,
        'inlined_copies_agree': copies_agree,
        'ip_dispatch': {bit: [f'{address:#x}' for address in addresses] for bit, addresses in dispatch.items()},
        'caps': caps,
        'gpu_dpu_common': {
            'afbc_basic': bool(common & CAPABILITY_AFBC_BASIC),
            'afbc_split_block': bool(common & CAPABILITY_AFBC_SPLITBLK),
            'afbc_tiled_headers': bool(common & CAPABILITY_AFBC_TILED_HEADERS),
        },
        'rgba8888_gpu_to_dpu_internal_format': f'{predicted:#x}',
        'cpu_usage_mask': cpu_usage_mask(select_format, message_address),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--binary', type=Path, help='gralloc ELF to analyse instead of the original vendor copy')
    options = parser.parse_args(argv)
    data = options.binary.read_bytes() if options.binary else load_original_gralloc()
    print(json.dumps(analyse(data), indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
