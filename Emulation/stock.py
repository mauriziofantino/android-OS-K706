"""STOCK configuration runner (Strategy A): the ORIGINAL Linux 4.14.133 Image and ORIGINAL ramdisk.

Inputs are read at run time from the private ``Local/Firmware.zip`` (``boot/Image``,
``boot/ramdisk.cpio.gz``) and are never modified.  The platform is QEMU ``virt``, NOT a UMS512
model, so the honest fidelity is: original kernel binary + original first-stage userspace on a
generic ARMv8.2 board with GICv3, plus the authored K706 virtual secure monitor (VSM,
``Emulation/k706_vsm.S``) at EL3 answering SMCCC/PSCI over SMC as the original DT expects.

Profiles
  vsm          secure=on, VSM in secure flash, derived DT (virt tree + original-style PSCI node).
  no-monitor   negative reference: virt without EL3; the UNISOC SiP SMC is UNDEFINED.

Evidence (serial logs, VSM SMC log, guest-error log, printk ring, DTB, result.json) is appended to
``Local/S3.zip`` under ``stock/<profile>-<ns>/``.  The kernel log is read from guest RAM through
kallsyms (``Kernel/kallsyms.py``) because the stock kernel has no driver for virt's PL011.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from Kernel import fdt  # noqa: E402
from Kernel.kallsyms import Kallsyms, image_header, printk_records  # noqa: E402

LOCAL = BASE / 'Local'
QEMU = LOCAL / 'qemu' / 'qemu-system-aarch64.exe'
FIRMWARE = LOCAL / 'Firmware.zip'
VAULT = LOCAL / 'S3.zip'
VSM_SOURCE = BASE / 'Emulation' / 'k706_vsm.S'

KIMAGE_TEXT = 0xFFFFFF8008080000            # _text with KASLR off (VA_BITS=39, 4K pages)
KERNEL_ADDR = 0x40280000                    # 2 MiB-aligned base 0x40200000 + text_offset
DTB_ADDR = 0x44000000
INITRD_ADDR = 0x48000000
SECURE_MACHINE = 'virt,gic-version=3,secure=on,virtualization=off,dtb-randomness=off,acpi=off'
PLAIN_MACHINE = 'virt,gic-version=3,dtb-randomness=off,acpi=off'
DEFAULT_ARGS = ('console=ttyS1,115200n8 root=/dev/ram0 init=/init '
                'androidboot.hardware=uis7862s_1h10 loglevel=8 panic=0')

# Ordered kernel/userspace milestones recognised in the original kernel's own printk ring.
STAGES = [
    ('kernel-start', 'Booting Linux on physical CPU'),
    ('kernel-psci', 'psci: PSCIv'),
    ('kernel-smp', 'SMP: Total of'),
    ('kernel-sip', 'sprd_sip: SPRD SIP SVC'),
    ('kernel-initcalls-done', 'Freeing unused kernel memory'),
    ('android-first-stage', 'init: init first stage started!'),
    ('android-first-stage-mount', 'init: Switching root to'),
    ('android-second-stage', 'init: init second stage started!'),
    ('android-boot-completed', 'sys.boot_completed=1'),
]
FAILURE_CLASSES = ('emulator-limitation', 'missing-peripheral-model', 'original-firmware-dependency',
                   'android-platform-incompatibility', 'kernel-api-incompatibility',
                   'driver-incompatibility', 'hal-incompatibility', 'mcu-communication-failure',
                   'unknown')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def llvm_tools():
    default = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / \
        'Microsoft Visual Studio/18/Community/VC/Tools/Llvm/x64/bin'
    tools = Path(os.environ.get('K706_LLVM', default))
    suffix = '.exe' if os.name == 'nt' else ''
    return {name: tools / (name + suffix) for name in ('clang', 'ld.lld', 'llvm-objcopy')}


def build_vsm(folder):
    """Assemble and link the VSM at 0x0 (virt secure flash). Returns (binary, build log)."""
    tools, folder = llvm_tools(), Path(folder)
    steps = [
        [tools['clang'], '--target=aarch64-none-elf', '-march=armv8-a', '-c', VSM_SOURCE, '-o', folder / 'vsm.o'],
        [tools['ld.lld'], '-m', 'aarch64elf', '-static', '-nostdlib', '--image-base=0x0', '-Ttext=0x0',
         '-e', '_start', '--build-id=none', folder / 'vsm.o', '-o', folder / 'vsm.elf'],
        [tools['llvm-objcopy'], '-O', 'binary', folder / 'vsm.elf', folder / 'vsm.bin'],
    ]
    log = []
    for argv in steps:
        child = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=120)
        log.append({'argv': [str(a) for a in argv], 'rc': child.returncode, 'stderr': child.stderr[-2000:]})
        if child.returncode:
            raise RuntimeError(f'VSM build failed: {child.stderr[-800:]}')
    binary = (folder / 'vsm.bin').read_bytes()
    if binary[0x40:0x48] != b'K706VSM1':
        raise RuntimeError('VSM parameter block missing')
    return binary, log


def patch_vsm(binary, entry, dtb):
    data = bytearray(binary)
    struct.pack_into('<QQ', data, 0x48, entry, dtb)
    return bytes(data)


def load_stock(firmware=FIRMWARE):
    with zipfile.ZipFile(firmware) as archive:
        image = archive.read('boot/Image')
        ramdisk = archive.read('boot/ramdisk.cpio.gz')
    header = image_header(image)
    if header.text_offset != 0x80000 or header.page_size != 4096:
        raise ValueError('unexpected stock Image header')
    return image, ramdisk


class Qmp:
    """QMP over stdio; one request at a time."""

    def __init__(self, argv, folder):
        self.proc = subprocess.Popen([str(a) for a in argv], cwd=folder, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self.lines, self.errors, self.messages = queue.Queue(), [], []
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=lambda: self.errors.extend(self.proc.stderr), daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def receive(self):
        line = self.lines.get(timeout=30)
        if line is None:
            raise RuntimeError('QEMU exited: ' + b''.join(self.errors).decode('utf-8', 'replace')[-600:])
        message = json.loads(line)
        self.messages.append(message)
        return message

    def request(self, name, **arguments):
        self.proc.stdin.write((json.dumps({'execute': name, 'arguments': arguments}) + '\n').encode())
        while True:
            message = self.receive()
            if 'error' in message:
                raise RuntimeError(str(message['error']))
            if 'return' in message:
                return message['return']

    def hmp(self, line):
        return self.request('human-monitor-command', **{'command-line': line})

    def close(self):
        if self.proc.poll() is None:
            try:
                self.request('quit')
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=5)
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            pipe.close()


def registers(text):
    found = {}
    for match in re.finditer(r'\b(X\d\d|PC|SP_EL[0-3])=\s*([0-9a-fA-F]+)', text):
        found[match.group(1)] = int(match.group(2), 16)
    level = re.search(r'EL(\d)[th]', text)
    found['EL'] = level.group(0) if level else None
    return found


class StockRun:
    def __init__(self, profile='vsm', seconds=25.0, smp=1, mem=1024, cpu='cortex-a55',
                 bootargs=DEFAULT_ARGS, samples=(3.0, 10.0), firmware=FIRMWARE, vault=VAULT, icount=False):
        if profile not in ('vsm', 'no-monitor'):
            raise ValueError(profile)
        self.profile, self.seconds, self.smp, self.mem, self.cpu = profile, seconds, smp, mem, cpu
        self.bootargs, self.samples, self.vault, self.icount = bootargs, samples, vault, icount
        self.image, self.ramdisk = load_stock(firmware)
        self.symbols = Kallsyms.from_image(self.image)
        self.phys_text = KERNEL_ADDR if profile == 'vsm' else 0x40080000

    # ------------------------------------------------------------ helpers
    def symbol(self, address):
        offset = address - KIMAGE_TEXT
        return self.symbols.symbolize(offset) if 0 <= offset < 0x2000000 else None

    def phys(self, name, kinds=None):
        return self.symbols.lookup(name, kinds) + self.phys_text

    def derived_dtb(self, folder, vsm):
        dump = Path(folder) / 'virt-dump.dtb'
        (Path(folder) / 'vsm.bin').write_bytes(vsm)
        argv = [QEMU, '-machine', SECURE_MACHINE + ',dumpdtb=' + dump.name, '-cpu', self.cpu, '-smp',
                str(self.smp), '-m', str(self.mem), '-nodefaults', '-display', 'none', '-bios', 'vsm.bin']
        subprocess.run([str(a) for a in argv], cwd=folder, capture_output=True, timeout=60, check=True)
        tree = fdt.Tree.parse(dump.read_bytes())
        edits = []
        if tree.find('/psci') is None:
            node = tree.root.child('psci', create=True)
            node.set('compatible', ['arm,psci-0.2'])
            node.set('method', 'smc')
            edits.append('/psci added: compatible "arm,psci-0.2", method "smc" (as the original UMS512 DT)')
        for path, node in tree.root.walk():
            if path.startswith('/cpus/cpu@') and node.text('enable-method') != 'psci':
                node.set('enable-method', 'psci')
                edits.append(path + ': enable-method "psci"')
        chosen = tree.find('/chosen', create=True)
        chosen.set('linux,initrd-start', struct.pack('>Q', INITRD_ADDR))
        chosen.set('linux,initrd-end', struct.pack('>Q', INITRD_ADDR + len(self.ramdisk)))
        chosen.set('bootargs', self.bootargs)
        edits.append('/chosen: bootargs and linux,initrd-start/end')
        return tree.serialize(), edits

    def argv(self):
        timing = ['-icount', 'shift=0,align=off,sleep=off'] if self.icount else []
        common = [*timing, '-cpu', self.cpu, '-smp', str(self.smp), '-m', str(self.mem), '-accel', 'tcg,thread=single',
                  '-display', 'none', '-no-reboot', '-no-shutdown', '-nodefaults', '-nic', 'none',
                  '-monitor', 'none', '-S', '-qmp', 'stdio', '-d', 'guest_errors,unimp', '-D', 'mmio.log']
        if self.profile == 'no-monitor':
            return [QEMU, '-machine', PLAIN_MACHINE, *common, '-kernel', 'Image', '-initrd', 'rd.gz',
                    '-append', self.bootargs, '-serial', 'file:ns-uart.log']
        return [QEMU, '-machine', SECURE_MACHINE, *common, '-bios', 'vsm.bin',
                '-device', f'loader,file=Image,addr={KERNEL_ADDR:#x},force-raw=on',
                '-device', f'loader,file=rd.gz,addr={INITRD_ADDR:#x},force-raw=on',
                '-device', f'loader,file=board.dtb,addr={DTB_ADDR:#x},force-raw=on',
                '-serial', 'file:ns-uart.log', '-serial', 'file:vsm.log']

    def read_phys(self, vm, folder, address, size, name):
        target = Path(folder) / name
        vm.hmp(f'pmemsave {address:#x} {size:#x} {name}')
        return target.read_bytes()

    def frame_chain(self, vm, folder, frame, depth=32):
        chain = []
        for _ in range(depth):
            if not frame or frame & 7:
                break
            vm.hmp(f'memsave {frame:#x} 16 frame.bin')
            data = (Path(folder) / 'frame.bin').read_bytes()
            if len(data) < 16:
                break
            nxt, link = struct.unpack('<QQ', data)
            chain.append({'lr': hex(link), 'symbol': self.symbol(link)})
            if nxt <= frame:
                break
            frame = nxt
        return chain

    def printk(self, vm, folder):
        base = self.phys('log_next_idx')
        block = self.read_phys(vm, folder, base, 0x40, 'idx.bin')
        field = lambda name, fmt: struct.unpack_from(fmt, block, self.phys(name) - base)[0]
        state = {'next_idx': field('log_next_idx', '<I'), 'first_idx': field('log_first_idx', '<I'),
                 'next_seq': field('log_next_seq', '<Q'), 'first_seq': field('log_first_seq', '<Q')}
        ring = self.read_phys(vm, folder, self.phys('__log_buf'), 1 << 20, 'ring.bin')
        try:
            records = printk_records(ring, state['first_idx'], state['next_idx'], state['first_seq'])
        except ValueError as exc:
            state['error'] = str(exc)
            records = []
        return state, records

    # ------------------------------------------------------------ run
    def run(self):
        token = f'stock/{self.profile}-{time.time_ns()}/'
        result = {'test': 'T-STOCK-A', 'configuration': 'STOCK', 'strategy': 'A (original kernel binary)',
                  'profile': self.profile, 'token': token, 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  'target': 'QEMU virt (generic ARMv8.2 + GICv3), not UMS512', 'smp': self.smp, 'mem_mib': self.mem,
                  'cpu': self.cpu, 'bootargs': self.bootargs, 'icount': self.icount, 'samples': [], 'error': None}
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
            folder = Path(folder)
            (folder / 'Image').write_bytes(self.image)
            (folder / 'rd.gz').write_bytes(self.ramdisk)
            if self.profile == 'vsm':
                binary, result['vsm_build'] = build_vsm(folder)
                vsm = patch_vsm(binary, KERNEL_ADDR, DTB_ADDR)
                dtb, result['dtb_edits'] = self.derived_dtb(folder, vsm)
                (folder / 'board.dtb').write_bytes(dtb)
                (folder / 'vsm.bin').write_bytes(vsm)
            result['inputs'] = {name: sha256((folder / name).read_bytes()) for name in
                                ('Image', 'rd.gz', 'board.dtb', 'vsm.bin') if (folder / name).exists()}
            result['qemu'] = {'path': str(QEMU), 'sha256': sha256(QEMU.read_bytes())}
            argv = self.argv()
            result['argv'] = [str(a) for a in argv]
            vm = Qmp(argv, folder)
            try:
                vm.receive()
                vm.request('qmp_capabilities')
                vm.request('cont')
                start = time.monotonic()
                info = ''
                for boundary in sorted(set([*self.samples, self.seconds])):
                    time.sleep(max(0.0, start + boundary - time.monotonic()))
                    vm.request('stop')
                    info = vm.hmp('info registers')
                    regs = registers(info)
                    result['samples'].append({'t': round(time.monotonic() - start, 3), 'pc': hex(regs.get('PC', 0)),
                                              'symbol': self.symbol(regs.get('PC', 0)), 'el': regs.get('EL')})
                    if boundary < self.seconds:
                        vm.request('cont')
                result['registers'] = info
                result['frames'] = self.frame_chain(vm, folder, registers(info).get('X29'))
                result['printk_state'], records = self.printk(vm, folder)
                result['dmesg'] = [r.line() for r in records]
            except Exception as exc:
                result['error'] = repr(exc)
            finally:
                vm.close()
                result['stderr'] = b''.join(vm.errors).decode('utf-8', 'replace')[-1500:]
            logs = {name: (folder / name).read_bytes() for name in
                    ('vsm.log', 'ns-uart.log', 'mmio.log', 'ring.bin', 'board.dtb') if (folder / name).exists()}
        result['vsm_log'] = logs.get('vsm.log', b'').decode('utf-8', 'replace').splitlines()
        result.update(classify(result['dmesg'] if 'dmesg' in result else [], result['vsm_log'], result['frames']
                               if 'frames' in result else []))
        if self.vault:
            with zipfile.ZipFile(self.vault, 'a', zipfile.ZIP_DEFLATED) as out:
                for name, data in logs.items():
                    out.writestr(token + name, data[:8 << 20])
                out.writestr(token + 'dmesg.txt', '\n'.join(result.get('dmesg', [])))
                out.writestr(token + 'result.json', json.dumps(result, indent=1))
        return result


def classify(dmesg, vsm_log, frames):
    """Stage reached plus the blocker class, from evidence only (never from expectations)."""
    text = '\n'.join(dmesg)
    reached = [name for name, marker in STAGES if marker in text]
    stage = reached[-1] if reached else ('no-printk' if not dmesg else 'kernel-early')
    smc = [line for line in vsm_log if line.startswith('VSM smc')]
    unmodelled = sorted({line.split('fid=')[1][:16] for line in smc if 'unmodelled' in line})
    blocker, failure = None, None
    if 'PC is at __arm_smccc_smc' in text:
        blocker = 'SMC executed without EL3 firmware (UNDEFINED); first caller sprd_sip_svc_init'
        failure = 'emulator-limitation'
    elif 'partition(s) not found after polling timeout' in text:
        missing = text.split('partition(s) not found after polling timeout:')[1].splitlines()[0].strip()
        blocker = ('first-stage mount: no block device for ' + missing +
                   ' (stock kernel storage: MMC_SPRD_SDHCR11 or USB EHCI/OHCI platform only)')
        failure = 'missing-peripheral-model'
    elif 'Kernel panic' in text:
        blocker = next(line for line in dmesg if 'Kernel panic' in line)
        failure = 'unknown'
    return {'stage': stage, 'stages': reached, 'blocker': blocker, 'failure_class': failure,
            'smc_calls': len(smc), 'smc_unmodelled_fids': unmodelled,
            'userspace_reboot': any('sys_reboot' in (f.get('symbol') or '') for f in frames)}


def determinism(seconds=20.0, vault=VAULT):
    """Run the VSM profile twice under -icount and compare everything the guest produced."""
    runs = [StockRun('vsm', seconds, vault=vault, icount=True).run() for _ in range(2)]
    first, second = runs
    verdict = {
        'test': 'T-STOCK-DET', 'tokens': [r['token'] for r in runs],
        'inputs_identical': first['inputs'] == second['inputs'],
        'dmesg_identical': first.get('dmesg') == second.get('dmesg'),
        'vsm_log_identical': first['vsm_log'] == second['vsm_log'],
        'records': len(first.get('dmesg', [])), 'stage': [first['stage'], second['stage']],
        'note': 'host wall-clock sample points are not compared; guest output and inputs are',
    }
    verdict['passed'] = all(verdict[k] for k in ('inputs_identical', 'dmesg_identical', 'vsm_log_identical'))
    if vault:
        with zipfile.ZipFile(vault, 'a', zipfile.ZIP_DEFLATED) as out:
            out.writestr(f'stock/determinism-{time.time_ns()}/result.json', json.dumps(verdict, indent=1))
    return verdict


def main():
    parser = argparse.ArgumentParser(description='Run the original K706 kernel + ramdisk (STOCK, Strategy A)')
    parser.add_argument('--profile', choices=('vsm', 'no-monitor'), default='vsm')
    parser.add_argument('--seconds', type=float, default=25.0)
    parser.add_argument('--smp', type=int, default=1)
    parser.add_argument('--mem', type=int, default=1024)
    parser.add_argument('--icount', action='store_true',
                        help='deterministic instruction counting (virtual time, idle skipped)')
    parser.add_argument('--determinism', action='store_true',
                        help='run the VSM profile twice under -icount and compare guest output')
    parser.add_argument('--no-vault', action='store_true', help='do not append evidence to Local/S3.zip')
    options = parser.parse_args()
    vault = None if options.no_vault else VAULT
    if options.determinism:
        verdict = determinism(min(options.seconds, 20.0), vault)
        print(json.dumps(verdict, indent=1))
        return 0 if verdict['passed'] else 1
    run = StockRun(options.profile, options.seconds, options.smp, options.mem, vault=vault, icount=options.icount)
    result = run.run()
    summary = {key: result.get(key) for key in ('token', 'profile', 'icount', 'stage', 'blocker', 'failure_class',
                                                 'smc_calls', 'smc_unmodelled_fids', 'userspace_reboot', 'error')}
    print(json.dumps(summary, indent=1))
    for line in result.get('dmesg', [])[-6:]:
        print(line)
    return 0 if result.get('error') is None else 1


if __name__ == '__main__':
    raise SystemExit(main())
