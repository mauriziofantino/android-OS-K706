#!/usr/bin/env python3
"""P3.5: create a private p42 observer from the matching Windows QEMU build.

Only two scratch translation units are compiled. Never publish the result or
its generated matching header: they depend on the local 4.14 acquisition.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import ota_audit as audit
from Emulation.QEMU import ota_interruption as cut
from Kernel.kallsyms import Kallsyms


# Offsets from local functions rather than absolute PCs. Confirm call targets,
# the clock layout and the two stores before generating the opcode matches.
SITES = {
    'ext4_fill_super': {'setup_call': 0x2270, 'setup_ret': 0x2274,
                        'rec_call': 0x2760, 'rec_ret': 0x2764,
                        'mount_call': 0x284c, 'mount_ret': 0x2850},
    'ext4_setup_super': {'m_call': 0x124, 'm_store': 0x128, 'm_done': 0x12c,
                         'commit_ret': 0x15c},
    'ext4_commit_super': {'w_call': 0x8c, 'w_store': 0x90, 'w_done': 0x94,
                          'sync_call': 0x204, 'sync_ret': 0x208},
    'get_seconds': {'load': 4, 'loaded': 8},
    'log_store': {'log_call': 0x1a8, 'log_value': 0x1ac},
    'ktime_get_mono_fast_ns': {'log_count': 0x3c},
    'ktime_get_boot_fast_ns': {'log_mono': 0x14},
}
EXTRA = ['m_read', 'm_value', 'w_read', 'w_value', 'io_begin', 'io_end']
SYMBOLS = {'cd': 'cd', 'tk': 'tk_core', 'arch': 'arch_timer_read_counter',
           'print': 'printk_get_ts', 'base': 'kimage_voffset', 'cs': 'clocksource_counter',
           'fast': 'tk_fast_mono'}


def check(condition, reason):
    if not condition:
        raise ValueError('p42 observer: ' + reason)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def header(image):
    symbols = Kallsyms.from_image(image)
    check(symbols.relative and not symbols.lookup('_text'), 'unexpected text base')
    sites = {name: symbols.lookup(function) + delta
             for function, group in SITES.items() for name, delta in group.items()}

    def word(offset):
        return struct.unpack_from('<I', image, offset)[0]

    calls = {'m_call': 'get_seconds', 'w_call': 'get_seconds', 'sync_call': '__sync_dirty_buffer',
             'setup_call': 'ext4_setup_super', 'rec_call': '__ext4_msg', 'mount_call': '__ext4_msg'}
    for name, target in calls.items():
        delta = symbols.lookup(target) - sites[name]
        check(delta % 4 == 0 and word(sites[name]) == (0x94000000 | ((delta // 4) & 0x3ffffff)),
              'different call in ' + name)
    for name, reg, offset in (('m_store', 21, 44), ('w_store', 23, 48)):
        check(word(sites[name]) == 0xb9000000 | (offset // 4 << 10) | (reg << 5), 'unexpected STR')
    # Decode get_seconds: ADRP X8; LDR X0,[X8,#imm]; RET. Only accept the
    # cached tk_core seconds word of the original 4.14 build.
    load = word(sites['load'])
    page = word(sites['load'] - 4)
    high = (((page >> 5) & 0x7ffff) << 2) | ((page >> 29) & 3)
    high -= (high >> 20) << 21
    address = ((sites['load'] - 4) & ~4095) + (high << 12) + ((load >> 10) & 4095) * 8
    check(page & 0x9f00001f == 0x90000008 and load & 0xffc003ff == 0xf9400100
          and address == symbols.lookup('tk_core') + 120, 'different get_seconds source')
    check(len({pc & 65535 for pc in sites.values()}) == len(sites), 'probe collision')
    names = ['off', *sites, *EXTRA]
    out = ['enum { ' + ', '.join('P42_' + name.upper() for name in names) + ' };',
           'static const char *const p42_name[] = { ' + ', '.join(map(json.dumps, names)) + ' };']
    for key, name in SYMBOLS.items():
        index = symbols.lookup(name)
        check(0 < index < len(image) + (16 << 20), 'invalid RAM location')
        out.append(f'#define P42_{key.upper()} UINT64_C({cut.chain.KERNEL_AT + index})')
    for prefix in ('m', 'w'):
        out.append(f'#define P42_{prefix.upper()}LR {sites[prefix + "_store"] & 65535}')
    out.extend(['static unsigned p42_site(uint64_t pc, uint32_t insn)', '{',
                '    if ((pc >> 48) != 65535) { return 0; }', '    switch ((uint16_t)pc) {'])
    for name, pc in sites.items():
        out.append(f'    case {pc & 65535}: return insn == UINT32_C({word(pc)}) ? P42_{name.upper()} : 0;')
    return '\n'.join(out + ['    default: return 0;', '    }', '}', ''])


def replace_one(source, anchor, body):
    check(source.count(anchor) == 1, 'unexpected QEMU source revision')
    return source.replace(anchor, body, 1)


def instrument(file, location):
    source = file.read_text(encoding='utf-8')
    if file.name == 'translate-a64.c':
        key = 'static void aarch64_tr_translate_insn(DisasContextBase *dcbase, CPUState *cpu)'
        source = replace_one(source, key, '#include "ext4_clock_probe.c.inc"\n\n' + key)
        key = '    insn = translator_ldl_end(env, &s->base, pc, MO_LE);'
        return replace_one(source, key, key + '\n    p42_instrument(pc, insn);')
    key = 'static void sd_blk_write(SDState *sd, uint64_t addr, uint32_t len)'
    source = replace_one(source, key, '#include "qemu/timer.h"\n'
                         'void p42_sector(unsigned done, int64_t when, uint64_t pair);\n\n' + key)
    key = '    if (!sd->blk || blk_pwrite(sd->blk, addr, len, sd->data, 0) < 0) {'
    before = f"""    bool p42 = addr == UINT64_C({location}) && len == 512 && lduw_le_p(sd->data + 56) == 0xef53;
    uint64_t pair = p42 ? ldq_le_p(sd->data + 44) : 0;
    if (p42) {{
        p42_sector(0, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), pair);
    }}
"""
    source = replace_one(source, key, before + key)
    key = '        fprintf(stderr, "sd_blk_write: write error on host side\\n");\n    }'
    return replace_one(source, key, key + ' else if (p42) {\n'
                       '        p42_sector(1, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), pair);\n    }')


def build(build_dir, reference, compiler, out):
    exe = build_dir / 'qemu-system-aarch64.exe'
    initial = sha(exe)
    check(initial == sha(reference), 'build and baseline executable differ')
    settings = json.loads((build_dir / 'compile_commands.json').read_bytes())
    ninja = (build_dir / 'build.ninja').read_text(encoding='utf-8')
    rule = 'build qemu-system-aarch64.exe: c_LINKER_RSP '
    check(ninja.count(rule) == 1 and 'rspfile_content = $ARGS -o $out $in $LINK_ARGS' in ninja,
          'unsupported linker recipe')
    objects, flags = ninja.split(rule, 1)[1].splitlines()[:2]
    objects = objects.split(' | ', 1)[0].split()
    check(flags.startswith(' LINK_ARGS = ') and not any('$' in item for item in objects), 'link arguments')
    kernel = cut.kernel_bytes(audit.acquired()['boot'].read_bytes())
    check(kernel == cut.kernel_bytes(audit.acquired()['recovery'].read_bytes()), 'unmatched recovery kernel')
    plan = audit.lab.emmc.plan()[2]
    (start,) = [off for name, _, off, size in plan if name == 'metadata' and size == 16 << 20]
    out.mkdir(exist_ok=False)
    (out / 'p42-sites.h').write_text(header(kernel), encoding='utf-8')
    shutil.copyfile(Path(__file__).with_name('ext4_clock_probe.h'), out / 'ext4_clock_probe.c.inc')
    env = dict(os.environ, TEMP=str(out), TMP=str(out), PATH=str(compiler.parent) + os.pathsep + os.environ['PATH'])
    for item in ('target/arm/tcg/translate-a64.c', 'hw/sd/sd.c'):
        (recipe,) = [row for row in settings if row['file'].replace('\\', '/').endswith('/' + item)]
        src = (build_dir / recipe['file']).resolve(strict=True)
        check(src.as_posix().endswith('/qemu-11.1.4/' + item), 'not the reference QEMU 11.1.4')
        args = shlex.split(recipe['command'])
        original = args[args.index('-o') + 1]
        index = objects.index(original)
        unit = out / src.name
        obj = unit.with_suffix('.obj')
        unit.write_text(instrument(src, start + 1024), encoding='utf-8')
        cmd = [str(compiler), *args[1:args.index('-MD')], '-iquote', src.parent.as_posix(),
               '-c', unit.as_posix(), '-o', obj.as_posix()]
        print('Private translation unit:', src.name, flush=True)
        subprocess.run(cmd, env=env, cwd=build_dir, check=True)
        objects[index] = '"' + obj.as_posix() + '"'
    result = out / 'qemu-p42.exe'
    response = out / 'link.rsp'
    response.write_text('-o "' + result.as_posix() + '"\n' + '\n'.join(objects) + '\n' +
                        flags.split(' = ', 1)[1].replace('$ ', ' ') + '\n', encoding='utf-8')
    subprocess.run([compiler, '-m64', '@' + response.as_posix()], cwd=build_dir, env=env, check=True)
    for dll in reference.parent.glob('*.dll'):
        shutil.copyfile(dll, out / dll.name)
    check(sha(reference) == initial == sha(exe), 'reference binary changed')
    version = subprocess.run([result, '--version'], capture_output=True, check=True)
    check(b'11.1.4' in version.stdout and b'P42COUNT 0' in version.stderr, 'probe exit hook')
    print('Private timing build ready; reference binary unchanged.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('build', 'exe', 'cc', 'out'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    private = (audit.lab.emmc.BASE_IMAGE.resolve(strict=True).parents[2] / 'tmp').resolve(strict=True)
    check(args.out.resolve().is_relative_to(private) and args.out.parent.is_dir() and not args.out.is_symlink(),
          'use a new private build directory')
    build(args.build.resolve(strict=True), args.exe.resolve(strict=True),
          args.cc.resolve(strict=True), args.out.resolve())
