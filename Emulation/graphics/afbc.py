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

The 32-bit copy (/vendor/lib/hw/gralloc.ums512.so, ARM Thumb-2) is decoded by analyse_arm32(): there the
initialiser is one local function, called from mali_gralloc_get_caps, mali_gralloc_select_format and three
other local functions, that stores the same build constants with MOVW + STRD; the IP dispatch uses
LSLS + BPL. Only LDR (literal), ADD Rd, PC, MOVS/MOVW, STRD/LDRD (offset), LSLS, BPL and BL are decoded.

gpu_capability_sites() and with_gpu_capability() locate and re-encode the instructions that load the GPU
capability immediate (MOVZ in A64, MOVW in Thumb-2); they are used by the A10_EMU adaptation
'gralloc-linear' (Emulation/adaptations.py, W-37 option A), which re-runs the decoder on the result.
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
GRALLOC32_PATH = '/lib/hw/gralloc.ums512.so'          # 32-bit copy, same build (inside the vendor partition)
SELECT_FORMAT32 = '_Z26mali_gralloc_select_formaty24mali_gralloc_format_typeyiPy'


def load_original_gralloc(firmware=LOCAL / 'Firmware.zip', path=GRALLOC_PATH):
    """Bytes of an original gralloc copy (default the 64-bit one), read from the stored vendor image."""
    start, length = swiftshader.stored_member(firmware, 'raw/vendor.img')
    vendor = ext4edit.Ext4(ext4edit.FileBlocks([(firmware, start, length)]))
    try:
        return vendor.read(vendor.inode(vendor.lookup(path)))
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


def predicted_internal_format(caps):
    """Internal format chosen for an RGBA8888 buffer produced by the GPU and consumed by the DPU."""
    common = (caps.get('gpu') or 0) & (caps.get('dpu') or 0)
    predicted = HAL_PIXEL_FORMAT_RGBA_8888
    if common & CAPABILITY_AFBC_BASIC:
        predicted |= INTFMT_AFBC_BASIC
        if common & CAPABILITY_AFBC_SPLITBLK:
            predicted |= INTFMT_AFBC_SPLITBLK
    return predicted


# ---------------------------------------------------------------- 32-bit copy (ARM Thumb-2)
class Elf32:
    """ELF32 little-endian: sections and dynamic symbols, as much as the 32-bit analysis needs."""

    def __init__(self, data):
        if data[:4] != b'\x7fELF' or data[4] != 1 or data[5] != 1:
            raise ValueError('not an ELF32 LSB object')
        self.data = data
        self.machine = struct.unpack_from('<H', data, 18)[0]
        shoff = struct.unpack_from('<I', data, 32)[0]
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', data, 46)
        self.sections = []
        for index in range(shnum):
            fields = struct.unpack_from('<10I', data, shoff + index * shentsize)
            self.sections.append(dict(zip(('name', 'type', 'flags', 'addr', 'offset', 'size', 'link', 'info',
                                           'align', 'entsize'), fields)))
        names = self.sections[shstrndx]
        for section in self.sections:
            section['label'] = self.cstr(names['offset'] + section['name'])
        self.by_type = {}
        for section in self.sections:
            self.by_type.setdefault(section['type'], section)

    def cstr(self, offset):
        end = self.data.index(b'\0', offset)
        return self.data[offset:end].decode('utf-8', 'replace')

    def dynamic_symbols(self):
        """{name: (value without the Thumb bit, size, section index)}."""
        dynsym = self.by_type[11]
        strtab = self.sections[dynsym['link']]['offset']
        result = {}
        for index in range(1, dynsym['size'] // 16):
            name_offset, value, size, _, _, shndx = struct.unpack_from('<IIIBBH', self.data,
                                                                     dynsym['offset'] + 16 * index)
            result[self.cstr(strtab + name_offset)] = (value & ~1, size, shndx)
        return result

    def word(self, address):
        return struct.unpack_from('<I', self.data, file_offset(self, address))[0]


def decode_thumb(pc, first, second):
    """(kind, fields) for the decoded Thumb-2 classes, None otherwise; `second` is None for 16-bit."""
    if second is None:
        if first & 0xF800 == 0x4800:                                             # LDR Rt, [PC, #imm8*4]
            return 'literal', {'rd': (first >> 8) & 7, 'address': ((pc + 4) & ~3) + (first & 0xFF) * 4}
        if first & 0xFF78 == 0x4478:                                             # ADD Rdn, PC
            return 'add_pc', {'rd': (first & 7) | ((first >> 4) & 8)}
        if first & 0xF800 == 0x2000:                                             # MOVS Rd, #imm8
            return 'const', {'rd': (first >> 8) & 7, 'value': first & 0xFF}
        if first & 0xF800 == 0x0000 and (first >> 6) & 0x1F:                     # LSLS Rd, Rm, #imm5
            return 'lsls', {'rd': first & 7, 'rm': (first >> 3) & 7, 'shift': (first >> 6) & 0x1F}
        if first & 0xFF00 == 0xD500:                                             # BPL
            return 'bpl', {'target': pc + 4 + (sign_extend(first & 0xFF, 8) << 1)}
        return None
    if first & 0xFBF0 == 0xF240 and not second & 0x8000:                         # MOVW Rd, #imm16
        value = ((first & 0xF) << 12) | (((first >> 10) & 1) << 11) | (((second >> 12) & 7) << 8) | (second & 0xFF)
        return 'const', {'rd': (second >> 8) & 0xF, 'value': value}
    if first & 0xFE40 == 0xE840 and (first >> 8) & 1 and not (first >> 5) & 1:     # STRD/LDRD Rt, Rt2, [Rn, #imm]
        offset = (second & 0xFF) * 4 * (1 if (first >> 7) & 1 else -1)
        return ('ldrd' if (first >> 4) & 1 else 'strd'), {'rn': first & 0xF, 'rt': second >> 12,
                                                          'rt2': (second >> 8) & 0xF, 'offset': offset}
    if first & 0xF800 == 0xF000 and second & 0xD000 == 0xD000:                   # BL
        s = (first >> 10) & 1
        i1 = 1 ^ ((second >> 13) & 1) ^ s
        i2 = 1 ^ ((second >> 11) & 1) ^ s
        offset = (s << 24) | (i1 << 23) | (i2 << 22) | ((first & 0x3FF) << 12) | ((second & 0x7FF) << 1)
        return 'call', {'target': pc + 4 + sign_extend(offset, 25)}
    if first == 0xEA5F and not second & 0x8030:                                  # LSLS.W Rd, Rm, #imm5
        shift = (((second >> 12) & 7) << 2) | ((second >> 6) & 3)
        if shift:
            return 'lsls', {'rd': (second >> 8) & 0xF, 'rm': second & 0xF, 'shift': shift}
    return None


def thumb_sweep(elf, start, end):
    """Linear Thumb-2 sweep of [start, end): yields (address, first halfword, second halfword or None)."""
    base = file_offset(elf, start)
    pc = start
    while pc < end:
        first = struct.unpack_from('<H', elf.data, base + pc - start)[0]
        if first >> 11 in (0b11101, 0b11110, 0b11111):
            yield pc, first, struct.unpack_from('<H', elf.data, base + pc - start + 2)[0]
            pc += 4
        else:
            yield pc, first, None
            pc += 2


def thumb_trace(elf, start, end, on_event):
    """Track registers holding constants or PC-relative addresses through a linear sweep."""
    registers = {}
    for pc, first, second in thumb_sweep(elf, start, end):
        decoded = decode_thumb(pc, first, second)
        kind, fields = decoded if decoded else (None, {})
        if kind == 'literal':
            registers[fields['rd']] = ('literal', elf.word(fields['address']))
        elif kind == 'add_pc':
            held = registers.get(fields['rd'])
            if held and held[0] == 'literal':
                registers[fields['rd']] = ('address', (held[1] + pc + 4) & 0xFFFFFFFF)
                on_event('address', pc, registers[fields['rd']][1], registers)
            else:
                registers.pop(fields['rd'], None)
        elif kind == 'const':
            registers[fields['rd']] = ('value', fields['value'])
            on_event('const', pc, fields, registers)
        elif kind in ('strd', 'ldrd', 'lsls', 'bpl', 'call'):
            on_event(kind, pc, fields, registers)
            if kind == 'ldrd':
                registers.pop(fields['rt'], None)
                registers.pop(fields['rt2'], None)
            elif kind == 'lsls':
                registers.pop(fields['rd'], None)
            elif kind == 'call':
                for index in (0, 1, 2, 3, 12, 14):
                    registers.pop(index, None)
        elif second is None:
            registers.pop(first & 7, None)               # unknown 16-bit: most write Rd in bits 2..0
        else:
            registers.pop((second >> 8) & 0xF, None)     # unknown 32-bit: most write Rd in bits 11..8


def function_ends(elf, symbols):
    """Sorted start addresses of every dynamic function symbol in .text (local code ends at the next)."""
    text_section = next(s for s in elf.sections if s['label'] == '.text')
    starts = {value for value, size, _ in symbols.values()
              if text_section['addr'] <= value < text_section['addr'] + text_section['size']}
    return sorted(starts | {text_section['addr'] + text_section['size']})


def analyse_arm32(data):
    """The AFBC policy of the 32-bit Thumb-2 copy, decoded like analyse() decodes the 64-bit one."""
    elf = Elf32(data)
    symbols = elf.dynamic_symbols()
    starts = function_ends(elf, symbols)
    get_caps = symbols[GET_CAPS]
    select_format = symbols[SELECT_FORMAT32]
    calls = []
    thumb_trace(elf, get_caps[0], get_caps[0] + get_caps[1],
                lambda kind, pc, fields, registers: calls.append(fields['target']) if kind == 'call' else None)
    initialiser = calls[0]
    initialiser_end = next(start for start in starts if start > initialiser)
    stores, sites = [], []

    def on_initialiser(kind, pc, fields, registers):
        if kind == 'const':
            sites.append((pc, fields['rd'], fields['value']))
        elif kind == 'strd':
            base, low, high = (registers.get(fields[name]) for name in ('rn', 'rt', 'rt2'))
            if base and base[0] == 'address' and low and low[0] == 'value' and high and high[0] == 'value':
                stores.append((base[1] + fields['offset'], low[1] | high[1] << 32, pc, fields['rt']))

    thumb_trace(elf, initialiser, initialiser_end, on_initialiser)
    words = {address: value for address, value, _, _ in stores}
    text_section = next(s for s in elf.sections if s['label'] == '.text')
    callers, foreign_stores = [], []

    def on_text(kind, pc, fields, registers):
        if kind == 'call' and fields['target'] == initialiser:
            callers.append(pc)
        elif kind == 'strd' and not initialiser <= pc < initialiser_end:
            base = registers.get(fields['rn'])
            if base and base[0] == 'address' and base[1] + fields['offset'] in words:
                foreign_stores.append(pc)

    thumb_trace(elf, text_section['addr'], text_section['addr'] + text_section['size'], on_text)
    dispatch, state = {}, {}

    def on_select(kind, pc, fields, registers):
        if kind == 'lsls':
            state['shift'] = (pc, fields['shift'])
        elif kind == 'bpl' and state.get('shift') and pc - state['shift'][0] <= 6:
            state['watch'] = (31 - state['shift'][1], fields['target'])
        elif kind == 'address' and state.get('watch') and pc < state['watch'][1]:
            if fields in words:
                dispatch.setdefault(state['watch'][0], set()).add(fields)
            state['watch'] = None

    thumb_trace(elf, select_format[0], select_format[0] + select_format[1], on_select)
    caps = {}
    for bit, name in IP_BITS.items():
        addresses = sorted(dispatch.get(bit, ()))
        caps[name] = words[addresses[0]] if len(addresses) == 1 else None
    common = (caps['gpu'] or 0) & (caps['dpu'] or 0)
    gpu_word = sorted(dispatch.get(1, ()))
    gpu_sites = []
    if len(gpu_word) == 1:
        store = next(item for item in stores if item[0] == gpu_word[0])
        gpu_sites = [pc for pc, rd, value in sites if rd == store[3] and value == store[1] & 0xFFFF and pc < store[2]]
    return {
        'sha256': hashlib.sha256(data).hexdigest(),
        'machine': elf.machine,
        'initialiser': f'{initialiser:#x}',
        'initialiser_callers': [f'{pc:#x}' for pc in callers],
        'capability_words': {f'{address:#x}': value for address, value in sorted(words.items())},
        'stores_outside_initialiser': [f'{pc:#x}' for pc in foreign_stores],
        'ip_dispatch': {bit: [f'{address:#x}' for address in sorted(addresses)]
                        for bit, addresses in sorted(dispatch.items())},
        'caps': caps,
        'gpu_immediate_sites': [f'{pc:#x}' for pc in gpu_sites],
        'gpu_dpu_common': {
            'afbc_basic': bool(common & CAPABILITY_AFBC_BASIC),
            'afbc_split_block': bool(common & CAPABILITY_AFBC_SPLITBLK),
            'afbc_tiled_headers': bool(common & CAPABILITY_AFBC_TILED_HEADERS),
        },
        'rgba8888_gpu_to_dpu_internal_format': f'{predicted_internal_format(caps):#x}',
    }


# ---------------------------------------------------------------- GPU capability immediate (both ISAs)
def encode_movz_w(rd, value):
    """A64 MOVZ Wd, #imm16 (hw 0)."""
    return 0x52800000 | (value & 0xFFFF) << 5 | rd


def encode_movw(rd, value):
    """Thumb-2 MOVW Rd, #imm16 (T3) as its two halfwords, little-endian bytes."""
    imm4, i, imm3, imm8 = value >> 12, (value >> 11) & 1, (value >> 8) & 7, value & 0xFF
    return struct.pack('<HH', 0xF240 | i << 10 | imm4, imm3 << 12 | rd << 8 | imm8)


def gpu_capability_sites(data):
    """[(file offset, length, register)] of every instruction that loads the GPU capability immediate.

    A64: every MOVZ W of that immediate in .text, required to match the number of inlined initialiser copies
    and each followed within 16 instructions by a store of that value into the GPU word. Thumb-2: the MOVW
    whose register the one initialiser stores into the GPU word.
    """
    if data[4] == 2:
        report = analyse(data)
        gpu = report['caps']['gpu']
        elf = swiftshader.Elf(data)
        text_section = next(s for s in elf.sections if s['label'] == '.text')
        gpu_word = int(report['ip_dispatch'][1][0], 16)
        stores = []

        def on_event(kind, pc, detail, registers):
            if kind == 'store':
                base, offset, size, value = detail
                if size == 8 and base[0] == 'value' and base[1] + offset == gpu_word and value == ('value', gpu):
                    stores.append(pc)

        trace(Function(elf, span=(text_section['addr'], text_section['size'])), on_event)
        sites = []
        for index in range(0, text_section['size'], 4):
            word = struct.unpack_from('<I', data, text_section['offset'] + index)[0]
            if word & 0xFFE00000 == 0x52800000 and (word >> 5) & 0xFFFF == gpu:
                pc = text_section['addr'] + index
                if not any(pc < store <= pc + 64 for store in stores):
                    raise ValueError(f'MOVZ #{gpu:#x} at {pc:#x} is not followed by a GPU capability store')
                sites.append((text_section['offset'] + index, 4, word & 0x1F))
        if len(sites) != report['initialiser_copies'] or len(stores) != len(sites):
            raise ValueError(f'{len(sites)} immediates, {len(stores)} GPU stores, '
                             f"{report['initialiser_copies']} initialiser copies")
        return sites, report
    report = analyse_arm32(data)
    elf = Elf32(data)
    sites = []
    for text_pc in report['gpu_immediate_sites']:
        pc = int(text_pc, 16)
        first, second = struct.unpack_from('<HH', data, file_offset(elf, pc))
        kind, fields = decode_thumb(pc, first, second)
        if kind != 'const' or second is None:
            raise ValueError(f'unexpected instruction at {pc:#x}')
        sites.append((file_offset(elf, pc), 4, fields['rd']))
    if len(sites) != 1 or report['stores_outside_initialiser']:
        raise ValueError(f"{len(sites)} MOVW sites, stores elsewhere {report['stores_outside_initialiser']}")
    return sites, report


def with_gpu_capability(data, value):
    """(new bytes, [patch records], analysis before): every GPU capability immediate set to `value`."""
    sites, before = gpu_capability_sites(data)
    patched = bytearray(data)
    records = []
    for offset, length, register in sites:
        old = bytes(data[offset:offset + length])
        new = struct.pack('<I', encode_movz_w(register, value)) if data[4] == 2 else encode_movw(register, value)
        patched[offset:offset + length] = new
        records.append({'file_offset': f'{offset:#x}', 'register': register, 'before': old.hex(), 'after': new.hex()})
    return bytes(patched), records, before


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--binary', type=Path, help='gralloc ELF to analyse instead of the original vendor copy')
    parser.add_argument('--arm32', action='store_true', help='analyse the original 32-bit (Thumb-2) copy')
    options = parser.parse_args(argv)
    if options.binary:
        data = options.binary.read_bytes()
    else:
        data = load_original_gralloc(path=GRALLOC32_PATH if options.arm32 else GRALLOC_PATH)
    print(json.dumps(analyse(data) if data[4] == 2 else analyse_arm32(data), indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
