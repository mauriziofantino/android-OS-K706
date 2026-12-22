"""Bare-metal KVM check of QEMU patch 0008 (NISV load/store pairs to MMIO) - A10_EMU_KVM_GICV3 testbench.

Builds Tests/kvm_nisv/k706_nisv_test.c with the native toolchain of an ARM64 Linux host (cc and objcopy), or
with clang, ld.lld and llvm-objcopy from --llvm DIR (a compile check elsewhere), runs it on one vCPU of the
bin-kvm3 QEMU stage under KVM (-machine k706,el3=off,pmic-reset=on, no disk, no network, no Android) and
checks the UART1 transcript and the QEMU log: every case PASS, the emulated kinds logged by patch 0008 and
the three refusals logged as external aborts, in order. Writes Local/cm3588/<ns>-nisv/report.json.

Usage (CM3588):  python3 Tests/kvm_nisv.py [--host-cpus 4-7]
Compile check:   python3 Tests/kvm_nisv.py --build-only --llvm "C:/Program Files/.../Llvm/x64/bin"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Tests' / 'kvm_nisv' / 'k706_nisv_test.c'
SCRIPT = ROOT / 'Tests' / 'kvm_nisv' / 'k706_nisv_test.ld'
QEMU = ROOT / 'Local' / 'k706-qemu' / 'bin-kvm3' / 'qemu-k706-system-aarch64'
ENTRY = 0x80080000
CASES = 17
FLAGS = ['-O2', '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-fno-pic', '-fno-asynchronous-unwind-tables',
         '-mgeneral-regs-only', '-mstrict-align', '-ffixed-x25', '-ffixed-x26', '-ffixed-x27', '-ffixed-x28',
         '-Wall', '-Werror']
EMULATED = {'STP 2x32', 'LDP 2x32', 'STP 2x64', 'LDP 2x64', 'LDPSW 2x32'}
REFUSED = ['MMIO access failed', 'pair crosses a page or does not match the fault', 'not a pair']


def run(argv, **kw):
    done = subprocess.run(argv, capture_output=True, text=True, timeout=kw.pop('timeout', 120), **kw)
    if done.returncode:
        raise RuntimeError(f'{Path(argv[0]).name} failed ({done.returncode}): {(done.stderr or done.stdout)[-2000:]}')
    return done


def build(folder, llvm=None):
    """(binary path, toolchain description) of the test image linked at the k706 kernel entry."""
    elf, image = folder / 'k706-nisv-test.elf', folder / 'k706-nisv-test.bin'
    if llvm:
        bin_dir = Path(llvm)
        suffix = '.exe' if os.name == 'nt' else ''
        clang, lld, objcopy = (str(bin_dir / f'{n}{suffix}') for n in ('clang', 'ld.lld', 'llvm-objcopy'))
        obj = folder / 'k706-nisv-test.o'
        run([clang, '--target=aarch64-none-elf', *FLAGS, '-c', str(SOURCE), '-o', str(obj)])
        run([lld, '-T', str(SCRIPT), '--build-id=none', '-static', '-nostdlib', str(obj), '-o', str(elf)])
        version = run([clang, '--version']).stdout.splitlines()[0]
    else:
        cc, objcopy = shutil.which('cc') or shutil.which('gcc'), shutil.which('objcopy')
        if not cc or not objcopy:
            raise RuntimeError('no native cc and objcopy: use --llvm DIR')
        run([cc, *FLAGS, '-static', '-nostdlib', '-no-pie', '-Wl,-T,' + str(SCRIPT), '-Wl,--build-id=none',
             str(SOURCE), '-o', str(elf)])
        version = run([cc, '--version']).stdout.splitlines()[0]
    run([objcopy, '-O', 'binary', str(elf), str(image)])
    data = image.read_bytes()
    if len(data) < 2048 or len(data) > 1 << 20:
        raise RuntimeError(f'unexpected image size {len(data)}')
    return image, {'compiler': version, 'flags': FLAGS, 'bytes': len(data),
                   'sha256': hashlib.sha256(data).hexdigest(),
                   'source_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest()}


def evaluate(uart, log):
    """Checks on the UART1 transcript and the QEMU log (-d guest_errors)."""
    lines = uart.replace('\r', '').splitlines()
    cases = {m[1]: m[2] for m in (re.match(r'^(T\d\d) .* (PASS|FAIL)\b', line) for line in lines) if m}
    nisv = [line for line in log.splitlines() if 'arm-kvm: NISV' in line]
    emulated = {m[1] for m in (re.search(r' emulated ((?:STP|LDP|LDPSW) 2x(?:32|64))$', line) for line in nisv) if m}
    refused = [m[1] for m in (re.search(r'insn=0x[0-9a-f]{8} (.*): external abort$', line) for line in nisv) if m]
    checks = {
        'EL1 start': any(line.startswith('K706-NISV-TEST start: EL1') for line in lines),
        f'{CASES} cases PASS': len(cases) == CASES and set(cases.values()) == {'PASS'},
        'summary PASS': f'K706-NISV-TEST PASS {CASES}/{CASES}' in lines,
        'no unexpected exception': 'unexpected exception' not in uart,
        'emulated kinds logged by patch 0008': emulated == EMULATED,
        'refusals logged as external aborts, in order': refused == REFUSED,
    }
    return {'status': 'PASS' if all(checks.values()) else 'FAIL', 'checks': checks, 'cases': cases,
            'emulated_kinds': sorted(emulated), 'refused': refused, 'nisv_lines': len(nisv)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--llvm', help='folder with clang, ld.lld and llvm-objcopy (else native cc and objcopy)')
    parser.add_argument('--build-only', action='store_true')
    parser.add_argument('--host-cpus', default='4-7')
    parser.add_argument('--timeout', type=int, default=60)
    args = parser.parse_args(argv)
    if args.build_only:
        with tempfile.TemporaryDirectory() as tmp:
            print(json.dumps(build(Path(tmp), args.llvm)[1], indent=1))
        return 0
    folder = ROOT / 'Local' / 'cm3588' / f'{time.time_ns()}-nisv'
    folder.mkdir(parents=True)
    image, toolchain = build(folder, args.llvm)
    uart, log = folder / 'uart1.log', folder / 'mmio.log'
    argv_qemu = ['taskset', '-c', args.host_cpus, str(QEMU), '-machine', 'k706,el3=off,pmic-reset=on',
                 '-accel', 'kvm,kernel-irqchip=on', '-cpu', 'host,pmu=off', '-smp', '1', '-m', '1024',
                 '-nodefaults', '-display', 'none', '-nic', 'none', '-monitor', 'none',
                 '-serial', 'null', '-serial', f'file:{uart}', '-d', 'guest_errors', '-D', str(log),
                 '-device', f'loader,file={image},addr={ENTRY:#x},force-raw=on']
    started = time.monotonic()
    try:
        done = subprocess.run(argv_qemu, capture_output=True, text=True, timeout=args.timeout)
        exit_code, stderr = done.returncode, done.stderr
    except subprocess.TimeoutExpired as exc:
        exit_code, stderr = 'timeout', (exc.stderr or b'').decode('utf-8', 'replace')
    report = evaluate(uart.read_text('utf-8', 'replace') if uart.exists() else '',
                      log.read_text('utf-8', 'replace') if log.exists() else '')
    if exit_code != 0:
        report['status'] = 'FAIL'
        report['checks']['QEMU exited after PSCI SYSTEM_OFF'] = False
    else:
        report['checks']['QEMU exited after PSCI SYSTEM_OFF'] = True
    report.update(qemu=str(QEMU), qemu_sha256=hashlib.sha256(QEMU.read_bytes()).hexdigest(), argv=argv_qemu,
                  exit_code=exit_code, stderr=stderr[-4000:], seconds=round(time.monotonic() - started, 2),
                  toolchain=toolchain)
    (folder / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print((folder / 'uart1.log').read_text('utf-8', 'replace') if uart.exists() else '(no UART output)')
    print(json.dumps({key: report[key] for key in ('status', 'checks', 'emulated_kinds', 'refused')}, indent=2))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
