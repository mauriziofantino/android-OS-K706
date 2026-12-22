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

``--adapt`` (k706) adds the A10_EMU adaptation layer of ``Emulation/adaptations.py``; such a run, and every
run from a state saved by it, is configuration A10_EMU (NOT STOCK): receipts go under ``a10emu/<profile>-<ns>/``
and its overlay is ``last-a10emu.qcow2``.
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
from Emulation import kvm_gicv3 as kvm3  # noqa: E402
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
    ('kernel-emmc', 'mmcblk0: mmc0:'),
    ('kernel-gpt', 'mmcblk0: p1'),
    ('android-super-mapped', 'Created logical partition'),
    ('android-first-stage-mount', 'init: Switching root to'),
    ('android-second-stage', 'init: init second stage started!'),
    ('android-zygote', "init: starting service 'zygote'"),
    ('android-boot-action', 'init: processing action (boot)'),
    ('android-surfaceflinger', "init: starting service 'surfaceflinger'"),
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
    if binary[0x40:0x48] != b'K706VSM2':
        raise RuntimeError('VSM parameter block missing')
    return binary, log


VSM_FIELDS = {'entry': 0x48, 'dtb': 0x50, 'uart': 0x58, 'gpio': 0x60, 'gicd': 0x68, 'gicr': 0x70, 'cpu_shift': 0x78}


def patch_vsm(binary, entry, dtb, **platform):
    """Fill the K706VSM2 parameter block; unspecified platform fields keep the QEMU virt defaults."""
    data = bytearray(binary)
    if data[0x40:0x48] != b'K706VSM2':
        raise ValueError('unexpected VSM parameter block')
    for name, value in dict(platform, entry=entry, dtb=dtb).items():
        struct.pack_into('<Q', data, VSM_FIELDS[name], value)
    return bytes(data)


def load_runtime_dtb(firmware=FIRMWARE):
    with zipfile.ZipFile(firmware) as archive:
        return archive.read('boot/runtime.dtb')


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
                 bootargs=DEFAULT_ARGS, samples=(3.0, 10.0), firmware=FIRMWARE, vault=VAULT, icount=False,
                 mcu='none', userdata='ext4', mttcg=False, console_commands=(), console_trigger='console:/', console_done=None,
                 display='dpu', graphics='mali', screendumps=(), from_state=None, save_state=None, adapt=(),
                 adapt_settings=None, demo_snapshot=None, demo_snapshot_at=None, run_overlay=None,
                 accel='tcg', el3=True, stop_marker=None, dpu_refresh_hz=0, host_cpus=None, vnc=None,
                 kvm_bootanimation=True, kvm_guest_reset='reboot', kvm_identity=None, stop_file=None):
        self.kvm3 = profile == kvm3.PROFILE
        # The radio's identity (serial number, DT serial-number) only from an explicit local file, KVM only.
        if kvm_identity is not None and not self.kvm3:
            raise ValueError('--kvm-identity applies only to A10_EMU_KVM_GICV3')
        self.identity = kvm3.load_identity(kvm_identity) if kvm_identity is not None else None
        # KVM manual sessions (Scripts/cm3588.py watch): the run ends, evidence collected, once this file exists.
        if stop_file is not None and not self.kvm3:
            raise ValueError('--stop-file applies only to A10_EMU_KVM_GICV3')
        self.stop_file = Path(stop_file) if stop_file is not None else None
        self.kvm_bootanimation = bool(kvm_bootanimation)
        if not self.kvm3 and not self.kvm_bootanimation:
            raise ValueError('--kvm-bootanimation off applies only to A10_EMU_KVM_GICV3')
        # KVM: 'reboot' lets a guest restart (PMIC watchdog of the ADI model) reset the machine as the radio
        # does; 'stop' keeps -no-reboot, so a guest restart stops the run cleanly (a disk state is saved only
        # then). Other profiles keep -no-reboot unchanged.
        if kvm_guest_reset not in ('reboot', 'stop') or (not self.kvm3 and kvm_guest_reset != 'reboot'):
            raise ValueError('--kvm-guest-reset reboot|stop applies only to A10_EMU_KVM_GICV3')
        self.guest_reset = kvm_guest_reset if self.kvm3 else None
        if self.kvm3 and save_state and kvm_guest_reset != 'stop':
            raise ValueError('a KVM disk state is saved only after the guest stops itself: --kvm-guest-reset stop')
        if self.kvm3:
            if accel != 'kvm' or icount or mttcg or demo_snapshot or demo_snapshot_at or adapt or not from_state:
                raise ValueError('A10_EMU_KVM_GICV3 requires KVM and an approved disk: no TCG, demo or new layer')
            if mcu != 'firmware' or not (1 <= smp <= 8) or not (0 <= dpu_refresh_hz <= 120):
                raise ValueError('KVM requires QF05 firmware, 1..8 CPUs and a supported DPU rate')
            self.host_cpus = host_cpus or kvm3.MASK
            if len(kvm3.cpuset(self.host_cpus)) < smp:
                raise ValueError('too few host CPUs for the requested vCPUs')
            kvm3.memory_bytes(mem)
            if vnc is not None and (not re.fullmatch(r'127\.0\.0\.1:\d{1,2}', vnc) or display == 'none'):
                raise ValueError('VNC requires DPU and loopback 127.0.0.1:N')
            self.vnc = vnc
            profile = 'k706'
        elif host_cpus or vnc:
            raise ValueError('CPU pinning and VNC here require A10_EMU_KVM_GICV3')
        if profile not in ('vsm', 'no-monitor', 'k706'):
            raise ValueError(profile)
        if accel not in ACCELERATORS:
            raise ValueError(f'accelerator {accel}: choose from {ACCELERATORS}')
        if accel != 'tcg':           # HVF and KVM run no EL3 and no instruction counting; the CPU is the host's
            if profile != 'k706':
                raise ValueError('hardware acceleration needs --profile k706')
            if icount:
                raise ValueError('-icount needs TCG')
            if accel == 'kvm' and not self.kvm3:
                raise ValueError('use the explicit A10_EMU_KVM_GICV3 disk profile for KVM')
            el3, cpu = False, kvm3.CPU if self.kvm3 else 'host'
        if not el3 and profile != 'k706':
            raise ValueError('el3=off needs --profile k706')
        self.accel, self.el3 = accel, bool(el3)
        if stop_marker is not None and demo_snapshot:
            raise ValueError('--stop-marker and --demo-snapshot both end the run at a console marker; choose one')
        self.stop_marker = stop_marker                  # ends the run when the console prints it (benchmarks)
        self.dpu_refresh_hz = int(dpu_refresh_hz or 0)  # A10_EMU only: fixed DPU VSYNC rate (0 = panel timing)
        if mttcg and icount:
            raise ValueError('multi-threaded TCG cannot be combined with -icount (deterministic runs are single-thread)')
        if (from_state or save_state) and profile != 'k706':
            raise ValueError('device states need --profile k706')
        if demo_snapshot and not save_state:
            raise ValueError('--demo-snapshot needs --save-state (the disk of the snapshot is that state)')
        if demo_snapshot and (DEMO / demo_snapshot).exists():
            raise ValueError(f'demo snapshot {demo_snapshot} already exists in {DEMO}')
        self.demo_snapshot = demo_snapshot
        self.demo_snapshot_at = demo_snapshot_at        # seconds: time trigger instead of the console marker
        self.run_started = None
        if run_overlay is not None and not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.qcow2', run_overlay):
            raise ValueError('--run-overlay must be a file name like run-name.qcow2')
        if self.kvm3:
            run_overlay = run_overlay or f'kvm3-{time.time_ns()}.qcow2'
            if not run_overlay.startswith('kvm3-'):
                raise ValueError('independent kvm3- overlay required')
            if firmware != FIRMWARE:
                raise ValueError('KVM requires the verified portable firmware')
            self.bundle = kvm3.verify_bundle(BASE, full=False)  # load_state hashes the portable chain below
        self.run_overlay = run_overlay                  # another overlay name, e.g. while a run uses the default
        self.from_state, self.save_state, self.state = from_state, save_state, None
        state_adaptations = ()
        if from_state:                       # warm boot: the state fixes the userdata and graphics layers below it
            from Emulation import emmc
            _, self.state = emmc.load_state(from_state)
            userdata, graphics = self.state['userdata'], self.state['graphics']
            # an A10_EMU state carries its adaptation layer below it: the run is A10_EMU whatever is requested
            state_adaptations = tuple(emmc.infer_adaptations(emmc.backing_chain(self.state['image'])))
        adapt = tuple(adapt)
        if adapt:
            if profile != 'k706' or graphics != 'swiftshader':
                raise ValueError('A10_EMU adaptations need --profile k706 and the STOCK_SWIFTSHADER vendor '
                                 '(--graphics swiftshader or a state above it)')
            if state_adaptations and set(adapt) != set(state_adaptations):
                raise ValueError(f'state {from_state} already carries the adaptations {list(state_adaptations)}')
        self.adapt = adapt if not state_adaptations else ()           # layer still to be built for this run
        self.adaptations = tuple(sorted(set(adapt) | set(state_adaptations)))
        self.configuration = 'A10_EMU' if self.adaptations else 'STOCK'
        if self.kvm3:
            from Emulation import kvm_timing
            if self.adaptations != kvm3.ADAPTATIONS:
                raise ValueError('KVM requires the approved A10_EMU adaptations, never STOCK')
            self.inherited = kvm3.inherited_policy(self.state)
            adapt_settings = kvm_timing.policy(adapt_settings)
            if vault == VAULT:
                vault = K706_RUNS / Path(run_overlay).with_suffix('.zip')
        if self.dpu_refresh_hz and not self.adaptations:
            raise ValueError('--dpu-refresh-hz is an A10_EMU bench setting; STOCK keeps the panel timing')
        self.mttcg = mttcg
        self.console_commands, self.console_trigger, self.console_tap = tuple(console_commands), console_trigger, None
        self.console_done = console_done            # sequential console tap (KVM probes); None keeps the type-ahead
        self.profile, self.seconds, self.smp, self.mem, self.cpu = profile, seconds, smp, mem, cpu
        self.bootargs, self.samples, self.vault, self.icount = bootargs, samples, vault, icount
        if mcu not in ('none', 'firmware'):
            raise ValueError(mcu)
        if userdata not in ('ext4', 'ext4-logcat', 'ext4-gfxtest', 'ext4-silent', 'blank'):
            raise ValueError(userdata)
        self.userdata = userdata
        if display not in ('dpu', 'dpu-reset', 'none'):
            raise ValueError(display)
        self.display = display
        if graphics not in ('mali', 'swiftshader'):
            raise ValueError(graphics)
        if graphics != 'mali' and (profile != 'k706' or userdata == 'blank'):
            raise ValueError('graphics profiles need --profile k706 and a synthetic userdata layer')
        self.graphics = graphics
        self.screendumps = tuple(sorted({float(t) for t in screendumps if 0 < float(t) < seconds}))
        self.mcu, self.relay = mcu, None
        self.image, self.ramdisk = load_stock(firmware)
        # A10_EMU init-sockbuf (W-39 C) also changes the boot files: a second ramdisk archive with the rdinit
        # shim and its boot argument (Emulation/adaptations.py); the original ramdisk bytes stay first, unchanged.
        self.adapt_settings = dict(adapt_settings or {})
        self.extra_bootargs, self.ramdisk_record = (), None
        if 'init-sockbuf' in self.adaptations:
            from Emulation import adaptations
            self.ramdisk, self.ramdisk_record = adaptations.ramdisk_with_sockbuf(self.ramdisk, portable=self.kvm3)
            self.extra_bootargs = (adaptations.SOCKBUF_BOOTARG,)
        self.entropy_record = None
        if self.kvm3:
            # KVM: k706-entropy runs first, credits host random bytes of the entropy UART, then executes
            # /k706-sockbuf (which executes /init): one rdinit argument, the chain is in the programs.
            from Emulation.guest import build as guest_build
            binary, stamp = guest_build.portable_program(kvm3.ENTROPY_PROGRAM)
            self.ramdisk, self.entropy_record = kvm3.ramdisk_with_entropy(self.ramdisk, binary, stamp)
            # The bootloader's RAM size arguments select the ART heap (init_expand.rc); KVM profile only.
            self.extra_bootargs = (kvm3.ENTROPY_BOOTARG, *kvm3.ddr_bootargs(self.mem),
                                   *(kvm3.identity_bootargs(self.identity) if self.identity else ()))
        # W-46 touch-bridge: the testbench input UART of the machine and its device-tree node come with it
        self.touch_bridge = 'touch-bridge' in self.adaptations
        self.symbols = Kallsyms.from_image(self.image)
        self.phys_text = {'vsm': KERNEL_ADDR, 'no-monitor': 0x40080000, 'k706': K706_KERNEL}[profile]
        self.firmware = firmware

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
        if self.accel == 'tcg':
            accel = 'tcg,thread=multi' if self.mttcg else 'tcg,thread=single'
        else:
            accel = kvm3.ACCEL if self.kvm3 else self.accel
        reboot = [] if self.kvm3 and self.guest_reset == 'reboot' else ['-no-reboot']
        common = [*timing, '-cpu', self.cpu, '-smp', str(self.smp), '-m', str(self.mem), '-accel', accel,
                  '-display', 'none', *reboot, '-no-shutdown', '-nodefaults', '-nic', 'none',
                  '-monitor', 'none', '-S', '-qmp', 'stdio', '-d', 'guest_errors,unimp,invalid_mem', '-D', 'mmio.log']
        if self.profile == 'no-monitor':
            return [QEMU, '-machine', PLAIN_MACHINE, *common, '-kernel', 'Image', '-initrd', 'rd.gz',
                    '-append', self.bootargs, '-serial', 'file:ns-uart.log']
        if self.profile == 'k706':
            # dpu: the DPU model leaves reset running, as the original U-Boot hands the display over
            # (the derived DT keeps the original DPU node without sprd,initial-stop-state).
            handoff = ['-global', 'sprd-dpu-r4p0.boot-running=on'] if self.display == 'dpu' else []
            if self.dpu_refresh_hz:
                handoff += ['-global', f'sprd-dpu-r4p0.refresh-hz={self.dpu_refresh_hz}']
            machine = 'k706,touch-bridge=on' if self.touch_bridge else 'k706'
            firmware = ['-bios', 'vsm.bin']
            if not self.el3:
                machine += f',el3=off,kernel-entry={K706_KERNEL:#x},dtb-addr={K706_DTB:#x}'
                firmware = []
            if self.kvm3:
                machine += ',' + kvm3.MACHINE_OPTIONS
            pin = ['taskset', '-c', self.host_cpus] if self.kvm3 else []
            if self.kvm3:
                handoff += list(kvm3.DEVICE_GLOBALS)
            # -L: the staged keymaps/en-us (a build without xkbcommon has no other keymap source). The console shows the
            # 720x1280 panel turned to the 1280x720 logical display (QF composes with persist.sys.qf.sf.hwrotation=90),
            # so a VNC pointer position is the display coordinate the touch bridge reports (as Emulation/demo.py).
            remote = (['-L', str(K706_QEMU.parent), '-vnc', self.vnc, '-global', KVM_CONSOLE_ROTATION]
                      if self.kvm3 and self.vnc else [])
            return [*pin, K706_QEMU, '-machine', machine, *common, *firmware,
                    *handoff, *remote,
                    '-device', f'loader,file=Image,addr={K706_KERNEL:#x},force-raw=on',
                    '-device', f'loader,file=rd.gz,addr={K706_INITRD:#x},force-raw=on',
                    '-device', f'loader,file=board.dtb,addr={K706_DTB:#x},force-raw=on',
                    '-drive', f'if=sd,index=0,format=qcow2,file={self.overlay}',
                    '-serial', self.relay.endpoint if self.relay else 'file:ttyS0.log',
                    '-serial', self.console_tap.endpoint if self.console_tap else 'file:console.log',
                    '-serial', 'file:vsm.log']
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

    # ------------------------------------------------------------ demo snapshot (W-46)
    def demo_ready(self):
        """True once the console shell printed DEMO_MARKER (after the commands that prepare the demo), or, with
        demo_snapshot_at, once that many seconds of the run have passed (mechanism checks)."""
        if self.demo_snapshot_at is not None and self.run_started is not None:
            return time.monotonic() - self.run_started >= self.demo_snapshot_at
        tap = self.console_tap
        if tap is None or tap.input_offset is None:
            return False
        return DEMO_MARKER.encode() in bytes(tap.data[tap.input_offset:])

    def stop_ready(self):
        tap = self.console_tap
        if self.stop_marker is None or tap is None or tap.input_offset is None:
            return False
        return self.stop_marker.encode() in bytes(tap.data[tap.input_offset:])

    def stop_requested(self):
        return self.stop_file is not None and self.stop_file.exists()

    def marker_ready(self):
        return self.demo_ready() if self.demo_snapshot is not None else self.stop_ready() or self.stop_requested()

    KVM_STATS = ('exits', 'mmio_exit_user', 'mmio_exit_kernel', 'wfi_exit_stat', 'wfe_exit_stat', 'irq_exits',
                 'signal_exits', 'hvc_exit_stat', 'halt_successful_poll', 'halt_attempted_poll', 'halt_wakeup',
                 'halt_poll_success_ns', 'halt_poll_fail_ns', 'halt_wait_ns')

    def kvm_stats(self, vm):
        """Cumulative KVM counters of each vCPU (QMP query-stats; read-only, KVM runs only)."""
        rows = []
        for record in vm.request('query-stats', target='vcpu'):
            rows.append({item['name']: item['value'] for item in record.get('stats', [])
                         if item['name'] in self.KVM_STATS and isinstance(item['value'], int)})
        return rows

    def take_demo_snapshot(self, vm, folder, started):
        """Stop the guest and keep its RAM and device state in DEMO/<name>/ram.vmstate (QEMU migration stream,
        Emulation/vmstate_file.py) with the boot files it was started from; the disk becomes --save-state."""
        import shutil
        from Emulation import vmstate_file
        target = DEMO / self.demo_snapshot
        target.mkdir(parents=True, exist_ok=False)
        marker_at = round(time.monotonic() - started, 1)
        vm.request('stop')
        saver = vmstate_file.Saver(target / 'ram.vmstate', timeout=1800)
        saver.start()
        began = time.monotonic()
        vm.request('migrate', uri=saver.uri)
        info = {}
        while time.monotonic() < began + 1800:
            info = vm.request('query-migrate')
            if info.get('status') in ('completed', 'failed', 'cancelled'):
                break
            time.sleep(1.0)
        saved = saver.finish(timeout=300)
        boot = {}
        for name in ('Image', 'rd.gz', 'board.dtb', 'vsm.bin'):
            shutil.copyfile(Path(folder) / name, target / name)
            boot[name] = sha256((target / name).read_bytes())
        return {'name': self.demo_snapshot, 'folder': str(target), 'marker_seconds': marker_at,
                'status': info.get('status'), 'error': info.get('error-desc'),
                'migration_seconds': round(time.monotonic() - began, 1), 'total_time_ms': info.get('total-time'),
                'ram': info.get('ram'), 'ram_state': saved, 'boot_files': boot}

    def write_demo_descriptor(self, result):
        """DEMO/<name>/demo.json: everything a demo session needs to resume this snapshot exactly."""
        snapshot, saved = result.get('demo_snapshot') or {}, result.get('saved_state') or {}
        ok = snapshot.get('status') == 'completed' and not snapshot['ram_state'].get('error') and \
            'sha256' in saved
        # The settings the layer was built with (defaults filled in), not the raw command-line values.
        settings = (result.get('adaptations') or {}).get('settings', self.adapt_settings)
        descriptor = {
            'name': self.demo_snapshot, 'valid': ok, 'configuration': self.configuration,
            'adaptations': list(self.adaptations), 'adaptation_settings': settings,
            'disk_state': saved.get('name'), 'disk_state_sha256': saved.get('sha256'),
            'ram_state': snapshot.get('ram_state'), 'boot_files': snapshot.get('boot_files'),
            'qemu': result.get('qemu'),
            'machine': {'profile': self.profile, 'smp': self.smp, 'mem_mib': self.mem, 'cpu': self.cpu,
                        'mttcg': self.mttcg, 'display': self.display, 'touch_bridge': self.touch_bridge,
                        'dpu_refresh_hz': self.dpu_refresh_hz,
                        'mcu': self.mcu},
            'source': {'token': result.get('token'), 'from_state': self.from_state,
                       'marker_seconds': snapshot.get('marker_seconds'),
                       'migration_seconds': snapshot.get('migration_seconds')},
            'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        path = DEMO / self.demo_snapshot / 'demo.json'
        path.write_text(json.dumps(descriptor, indent=1) + '\n', encoding='utf-8')
        return {'path': str(path), 'valid': ok}

    # ------------------------------------------------------------ run
    def run(self):
        # A10_EMU runs (any adaptation in the chain) are kept apart from STOCK: own receipt prefix and run overlay
        prefix, overlay_name = ('a10emu', 'last-a10emu.qcow2') if self.adaptations else ('stock', 'last-stock.qcow2')
        overlay_name = self.run_overlay or overlay_name
        if self.kvm3:
            prefix = 'a10emu-kvm-gicv3'
            kvm3.check_host(self.host_cpus, self.smp, self.mem)
            if (K706_RUNS / overlay_name).exists() or (self.vault and Path(self.vault).exists()):
                raise FileExistsError('KVM run already exists; choose a fresh overlay/receipt')
        token = f'{prefix}/{self.profile}-{time.time_ns()}/'
        result = {'test': 'T-A10EMU-BOOT' if self.adaptations else 'T-STOCK-A', 'configuration': self.configuration,
                  'strategy': 'A (original kernel binary)' + (' with A10_EMU adaptations: not STOCK'
                                                              if self.adaptations else ''),
                  'profile': self.profile, 'token': token, 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  'target': 'QEMU virt (generic ARMv8.2 + GICv3), not UMS512', 'smp': self.smp, 'mem_mib': self.mem,
                  'cpu': self.cpu, 'bootargs': self.bootargs, 'icount': self.icount, 'mttcg': self.mttcg,
                  'seconds': self.seconds, 'samples': [], 'error': None,
                  'host_keep_awake': getattr(self, 'keep_awake', False)}
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
            folder = Path(folder)
            (folder / 'Image').write_bytes(self.image)
            (folder / 'rd.gz').write_bytes(self.ramdisk)
            if self.profile == 'k706':
                from Emulation import emmc
                result['accel'] = self.accel
                if self.kvm3:
                    result.update(profile_variant=kvm3.PROFILE, bundle=self.bundle, host_cpus=self.host_cpus,
                                  gic_version=3, dpu_refresh_hz=self.dpu_refresh_hz)
                    result['el3'] = 'none: CPU 0 at EL1, KVM PSCI via HVC, no VSM'
                elif self.el3:
                    result['el3'] = 'authored VSM (EL3) provides PSCI'
                    binary, result['vsm_build'] = build_vsm(folder)
                    (folder / 'vsm.bin').write_bytes(patch_vsm(binary, K706_KERNEL, K706_DTB, **K706_PLATFORM))
                else:
                    result['el3'] = ('none (-machine k706,el3=off): PSCI from QEMU or the hypervisor on the SMC '
                                     'conduit; CPU 0 enters the kernel at EL1')
                original = load_runtime_dtb(self.firmware)
                size = kvm3.memory_bytes(self.mem) if self.kvm3 else self.mem << 20
                dtb, result['dtb_edits'] = derive_k706_dtb(original, size,
                                                           self.smp, len(self.ramdisk), self.display,
                                                           extra_args=self.extra_bootargs,
                                                           touch_bridge=self.touch_bridge, kvm=self.kvm3,
                                                           serial_number=self.identity['serial_number']
                                                           if self.identity else None)
                if self.identity:
                    result['kvm_identity'] = kvm3.identity_record(self.identity)
                if self.kvm3:
                    result['dtb_contract'] = kvm3.validate_tree(dtb, original, self.smp, self.mem)
                result['display'] = self.display
                if self.ramdisk_record:
                    result['ramdisk'] = self.ramdisk_record
                if self.entropy_record:
                    result['kvm_entropy'] = self.entropy_record
                if self.kvm3:
                    result['guest_reset'] = self.guest_reset
                (folder / 'board.dtb').write_bytes(dtb)
                K706_RUNS.mkdir(parents=True, exist_ok=True)
                adaptation_layer = None
                if self.adapt:
                    from Emulation import adaptations
                    if self.from_state:
                        adaptation_layer = adaptations.layer_on_state(self.adapt, self.from_state,
                                                                      settings=self.adapt_settings)
                    else:
                        adaptation_layer = adaptations.layer_cold(self.adapt, self.userdata,
                                                                  settings=self.adapt_settings)
                    self.overlay = emmc.overlay_on(K706_RUNS / overlay_name, adaptation_layer['layer'])
                    result['adaptations'] = adaptations.summary(adaptation_layer)
                elif self.kvm3:
                    from Emulation import kvm_timing
                    # load_state already verified all backing layers. Never re-use a writable overlay.
                    self.overlay = K706_RUNS / overlay_name
                    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', self.state['image'], self.overlay)
                    from Emulation.guest import build as guest_build
                    result['kvm_timing'] = kvm_timing.apply(
                        self.overlay, self.adapt_settings, self.inherited, root=K706_RUNS,
                        bootanimation=self.kvm_bootanimation,
                        keymaster=guest_build.portable_program(kvm_timing.KEYMASTER_PROGRAM))
                    result['adaptations'] = {'configuration': self.configuration,
                                             'adaptations': list(self.adaptations), 'via_state': self.state['name']}
                elif self.from_state:
                    self.overlay, self.state = emmc.state_overlay(K706_RUNS / overlay_name, self.from_state)
                    if self.adaptations:
                        result['adaptations'] = {'configuration': self.configuration,
                                                 'adaptations': list(self.adaptations),
                                                 'via_state': self.state['name']}
                else:
                    self.overlay = emmc.overlay(K706_RUNS / overlay_name, userdata=self.userdata,
                                                graphics=self.graphics)
                result['configuration'] = emmc.configuration_of(emmc.backing_chain(self.overlay))
                if result['configuration'] != self.configuration:
                    raise RuntimeError(f"run overlay chain is {result['configuration']}, expected {self.configuration}")
                result['emmc'] = {'base': str(emmc.BASE_IMAGE), 'overlay': str(self.overlay),
                                  'userdata': self.userdata}
                if self.state:
                    result['emmc']['state'] = {key: self.state[key] for key in
                                               ('name', 'sha256', 'bytes', 'backing', 'source', 'utc')}
                if self.userdata != 'blank':
                    from Emulation import userdata as synthetic
                    result['emmc']['userdata_layer'] = synthetic.verify(self.userdata)
                if self.state and self.state['source'].get('graphics'):
                    # never rebuild a layer below a state: load_state() verified it, the record travels with it
                    result['graphics'] = dict(self.state['source']['graphics'], via_state=self.state['name'])
                else:
                    from Emulation.graphics import profiles as graphics_profiles
                    if self.state:
                        if self.graphics != 'mali':
                            raise ValueError('state without a graphics record above a profile layer')
                        layer = {}
                    else:
                        layer = graphics_profiles.build(self.graphics, self.userdata)
                    result['graphics'] = {'profile': graphics_profiles.PROFILES[self.graphics]['id'],
                                          'modified': graphics_profiles.PROFILES[self.graphics]['modified'],
                                          'layer': layer.get('layer'), 'content_sha256': layer.get('content_sha256'),
                                          'changes_sha256': hashlib.sha256(json.dumps(
                                              layer.get('changes'), sort_keys=True).encode()).hexdigest()
                                          if layer.get('changes') else None}
                from Emulation.console_tap import ConsoleTap
                mirror = K706_RUNS / (Path(self.overlay).stem + '.console.log')       # followed while the run goes
                mirror.write_bytes(b'')
                self.console_tap = ConsoleTap(self.console_commands, self.console_trigger, mirror=mirror,
                                              done=self.console_done)
                self.console_tap.start()
                result['console_mirror'] = str(mirror)
                if self.mcu == 'firmware':
                    from Emulation.mcu_link import McuRelay
                    self.relay = McuRelay()
                    self.relay.start()
                    result['mcu'] = 'original QF05 firmware (Unicorn) via raw relay on ttyS0'
            if self.profile == 'vsm':
                binary, result['vsm_build'] = build_vsm(folder)
                vsm = patch_vsm(binary, KERNEL_ADDR, DTB_ADDR)
                dtb, result['dtb_edits'] = self.derived_dtb(folder, vsm)
                (folder / 'board.dtb').write_bytes(dtb)
                (folder / 'vsm.bin').write_bytes(vsm)
            result['inputs'] = {name: sha256((folder / name).read_bytes()) for name in
                                ('Image', 'rd.gz', 'board.dtb', 'vsm.bin') if (folder / name).exists()}
            qemu = K706_QEMU if self.profile == 'k706' else QEMU
            result['qemu'] = {'path': str(qemu), 'sha256': sha256(qemu.read_bytes())}
            if self.profile == 'k706':
                result['target'] = 'custom QEMU k706 machine: UMS512 addresses for GICv3, SPRD UART, SDHC r11p1, DRAM'
            argv = self.argv()
            result['argv'] = [str(a) for a in argv]
            vm = Qmp(argv, folder)
            try:
                vm.receive()
                vm.request('qmp_capabilities')
                if self.kvm3:
                    result['kvm_prestart'] = kvm3.check_paused(vm, self.smp, self.host_cpus)
                vm.request('cont')
                start = time.monotonic()
                self.run_started = start
                info = ''
                displayed = self.profile == 'k706' and self.display in ('dpu', 'dpu-reset')
                guest_stopped = None
                next_stats = start if self.kvm3 else None
                for boundary in sorted(set([*self.samples, *self.screendumps, self.seconds])):
                    watching = self.demo_snapshot is not None or self.stop_marker is not None or \
                        self.stop_file is not None
                    while time.monotonic() < start + boundary and not (watching and self.marker_ready()):
                        remaining = start + boundary - time.monotonic()
                        if self.kvm3 and vm.proc.poll() is not None:
                            raise RuntimeError(f'KVM process exited early (rc={vm.proc.returncode})')
                        if next_stats is not None and time.monotonic() >= next_stats:
                            next_stats += 30
                            try:
                                result.setdefault('kvm_stats', []).append(
                                    {'t': round(time.monotonic() - start, 1), 'vcpus': self.kvm_stats(vm)})
                            except Exception as exc:          # diagnostics never end a run
                                result['kvm_stats_error'] = repr(exc)
                                next_stats = None
                        if self.kvm3 and self.guest_reset == 'stop':
                            status = vm.request('query-status')
                            if not status['running'] and status.get('status') == 'shutdown':
                                guest_stopped = {'status': status['status'],
                                                 'seconds': round(time.monotonic() - start, 1)}
                                break
                        time.sleep(max(0.0, min(1.0, remaining) if watching or self.kvm3 else remaining))
                    if guest_stopped:
                        # -no-reboot: the guest's own restart (or power-off) stopped the machine; end the run.
                        result['guest_stopped'] = guest_stopped
                        info = vm.hmp('info registers')
                        break
                    if watching and self.marker_ready():
                        if self.demo_snapshot is not None:
                            result['demo_snapshot'] = self.take_demo_snapshot(vm, folder, start)
                        elif self.stop_ready():
                            vm.request('stop')
                            result['stopped_on_marker'] = {'marker': self.stop_marker,
                                                           'seconds': round(time.monotonic() - start, 1)}
                        else:
                            vm.request('stop')
                            result['stopped_on_request'] = {'file': str(self.stop_file),
                                                            'seconds': round(time.monotonic() - start, 1)}
                        info = vm.hmp('info registers')            # the guest stays stopped from here on
                        break
                    if self.kvm3:
                        status = vm.request('query-status')
                        if not status['running']:
                            raise RuntimeError(f'KVM stopped before checkpoint: {status}')
                    vm.request('stop')
                    info = vm.hmp('info registers')
                    regs = registers(info)
                    result['samples'].append({'t': round(time.monotonic() - start, 3), 'pc': hex(regs.get('PC', 0)),
                                              'symbol': self.symbol(regs.get('PC', 0)), 'el': regs.get('EL')})
                    if displayed and boundary in self.screendumps:
                        try:                   # DPU scan-out while the guest is stopped
                            vm.request('screendump', filename=f'screen-{int(boundary):05d}.ppm')
                        except Exception as exc:
                            result.setdefault('screendump_errors', []).append([boundary, repr(exc)])
                    if boundary < self.seconds:
                        vm.request('cont')
                result['registers'] = info
                if displayed:
                    try:                       # scan-out of the DPU model at the end of the run
                        vm.request('screendump', filename='screen.ppm')
                    except Exception as exc:
                        result['screendump_error'] = repr(exc)
                result['frames'] = self.frame_chain(vm, folder, registers(info).get('X29'))
                result['printk_state'], records = self.printk(vm, folder)
                result['dmesg'] = [r.line() for r in records]
            except Exception as exc:
                result['error'] = repr(exc)
            finally:
                vm.close()
                result['stderr'] = b''.join(vm.errors).decode('utf-8', 'replace')[-1500:]
                if self.relay is not None:
                    result['mcu_link'] = self.relay.stop()
                if self.console_tap is not None:
                    result['console_tap'] = self.console_tap.stop()
            logs = {name: (folder / name).read_bytes() for name in
                    ('vsm.log', 'ns-uart.log', 'console.log', 'ttyS0.log', 'mmio.log', 'ring.bin', 'board.dtb',
                     'screen.ppm')
                    if (folder / name).exists()}
            for dump in sorted(folder.glob('screen-*.ppm')):
                logs[dump.name] = dump.read_bytes()
            if self.console_tap is not None:
                logs['console.log'] = bytes(self.console_tap.data)
            if self.kvm3:
                logs['qemu.stderr'] = b''.join(vm.errors)
                result['nisv'], result['nisv_emulated'] = kvm_nisv(logs.get('mmio.log', b''))
                result['guest_resets'] = kvm_guest_resets(logs.get('mmio.log', b''))
                if result['nisv'] and not result['error']:
                    result['error'] = 'KVM MMIO without valid syndrome, see nisv/mmio.log'
        if self.profile == 'k706' and self.userdata != 'blank':
            try:                                   # read-only, after QEMU has exited
                from Emulation import datafs
                summary, files = datafs.collect(self.overlay)
                result['data'] = {'entries': summary['entries'], 'chain': summary['chain'],
                                  'top': sorted(e['path'] for e in summary['listing'] if e['path'].count('/') == 1),
                                  'packages_xml': any(e['path'] == '/system/packages.xml' for e in summary['listing']),
                                  'files': {name: len(data) for name, data in files.items()}}
                logs['data-listing.json'] = json.dumps(summary['listing'], indent=1).encode('utf-8')
                for name, data in files.items():
                    logs['data' + name] = data
            except Exception as exc:               # evidence collection must not hide the run result
                result['data'] = {'error': repr(exc)}
        result['vsm_log'] = logs.get('vsm.log', b'').decode('utf-8', 'replace').splitlines()
        console = passive_console(logs.get('console.log', b''), result.get('console_tap'))
        result.update(classify(result['dmesg'] if 'dmesg' in result else [], result['vsm_log'], result['frames']
                               if 'frames' in result else [], console))
        overlay = getattr(self, 'overlay', None)
        if self.kvm3 and self.save_state and not result.get('guest_stopped') and result.get('error') is None:
            result['error'] = 'KVM disk state not saved: the guest did not stop itself (no clean shutdown seen)'
        if self.save_state and result.get('error') is None and overlay is not None:
            from Emulation import emmc            # after QEMU has exited and the evidence was read
            source = {'token': token, 'stage': result.get('stage'), 'seconds': self.seconds,
                      'graphics': result.get('graphics'), 'from_state': self.from_state,
                      'packages_xml': result.get('data', {}).get('packages_xml'),
                      'configuration': self.configuration, 'adaptations': result.get('adaptations')}
            if self.kvm3:
                source.update(profile_variant=kvm3.PROFILE, kvm_timing=result['kvm_timing'])
            try:
                saved = emmc.save_state(self.save_state, overlay, source)
                result['saved_state'] = {key: saved[key] for key in ('name', 'image', 'sha256', 'bytes', 'utc')}
            except Exception as exc:              # a failed save must not hide the run result
                result['saved_state'] = {'error': repr(exc)}
        if self.demo_snapshot and result.get('demo_snapshot'):
            result['demo_descriptor'] = self.write_demo_descriptor(result)
        if self.vault:
            entries, result['long_logs'] = vault_logs(logs)
            with zipfile.ZipFile(self.vault, 'a', zipfile.ZIP_DEFLATED) as out:
                for name, data in entries:
                    out.writestr(token + name, data)
                out.writestr(token + 'dmesg.txt', '\n'.join(result.get('dmesg', [])))
                out.writestr(token + 'result.json', json.dumps(result, indent=1))
        return result


# ---------------------------------------------------------------- K706 machine profile (custom QEMU)
K706_QEMU = LOCAL / 'k706-qemu' / 'bin' / ('qemu-k706-system-aarch64' + ('.exe' if os.name == 'nt' else ''))
ACCELERATORS = ('tcg', 'hvf', 'kvm')   # hvf: macOS Apple Silicon; kvm: Linux ARM64 (both need el3=off)
K706_RUNS = LOCAL / 'k706-qemu' / 'runs'
K706_KERNEL = 0x80080000          # original DRAM base + text_offset
K706_DTB = 0x83000000             # below the first reserved region (audio-mem 0x87400000)
K706_INITRD = 0x84000000
KVM_CONSOLE_ROTATION = 'sprd-dpu-r4p0.console-rotation=90'      # VNC console of KVM runs only (not the guest)
K706_TOUCH_UART = '/soc/ap-apb/serial@70f00000'   # testbench input UART (W-46 touch-bridge), not in the original DT
DEMO = LOCAL / 'k706-qemu' / 'demo'
DEMO_MARKER = 'K706-DEMO-READY-42'               # the shell prints it for "echo K706-DEMO-READY-$((40+2))"
K706_PLATFORM = {'uart': 0x0F000000, 'gpio': 0x0F010000, 'gicd': 0x12000000, 'gicr': 0x12040000, 'cpu_shift': 8}
K706_KEEP = ('/soc/ap-apb/serial@70000000', '/soc/ap-apb/serial@70100000', '/soc/ap-apb/sdio@71400000',
             '/interrupt-controller@12000000', '/timer', '/psci', '/firmware/android', '/firmware/android/vbmeta',
             '/soc/aon/timer@32040000', '/soc/aon/timer@322e0000',
             '/soc/syscon@327e0000', '/soc/syscon@62200000', '/soc/mm/mm_domain', '/ion')
# Display path kept with --display dpu: DPU (+MMU, GSP), DSI host, D-PHY and panel, the DRM master, backlight and
# VCOM PWM users, the AON PWM and the AP AHB syscon with the DPU/DSI resets.
K706_DISPLAY_KEEP = ('/soc/syscon@20100000', '/soc/ap-ahb/dpu@20300000', '/soc/ap-ahb/gsp@20300000',
                     '/soc/ap-ahb/iommu@20300000', '/soc/ap-ahb/dsi@20400000', '/soc/ap-ahb/dsi@20400000/panel',
                     '/soc/ap-ahb/dphy', '/display-subsystem', '/sprd-gsp', '/backlight', '/vcom-pwm',
                     '/soc/aon/pwm@32260000')
# Fixed clocks standing in for the AP clock tree on the display path: the DPU source clocks at their nominal
# rates, the DPU core at the rate dpu_clk_init selects (384 MHz) and the DPI clock at the original panel's
# pixel clock (lcds/<lcd_name>/display-timings/timing0, requested by the driver with clk_set_rate).
K706_DISPLAY_CLOCKS = (('k706-clk-96m', 96000000), ('k706-clk-128m', 128000000), ('k706-clk-153m6', 153600000),
                       ('k706-clk-192m', 192000000), ('k706-clk-256m', 256000000), ('k706-clk-307m2', 307200000),
                       ('k706-clk-384m', 384000000), ('k706-clk-dpi', 76800000))
# Nodes deleted (not just disabled) because their vendor code initialises the hardware from an initcall that
# ignores status = "disabled"; each entry records the evidence that required it.
K706_REMOVE = {
    '/soc/aon/mailbox@320a0000': 'mbox_init (initcall) looks the node up with of_find_compatible_node and writes '
                                 'AON APB 0x327d1004 even when disabled (SEA, receipt stock/k706-1797419482280160900);'
                                 ' the testbench has no remote modem/CM4/AGDSP cores; without the node mbox_init '
                                 'returns at mbox_init+0x44',
}
# Original boot arguments that carry function, not identity. Everything else is dropped.
K706_BOOTARGS = ('earlycon', 'console', 'init', 'root', 'rw', 'androidboot.hardware', 'androidboot.dtbo_idx',
                 'printk.devkmsg', 'androidboot.boot_devices', 'swiotlb', 'androidboot.verifiedbootstate',
                 'androidboot.flash.locked', 'androidboot.vbmeta.device', 'androidboot.vbmeta.avb_version',
                 'androidboot.vbmeta.device_state', 'androidboot.vbmeta.hash_alg', 'androidboot.vbmeta.size',
                 'androidboot.vbmeta.digest', 'androidboot.vbmeta.invalidate_on_error', 'androidboot.veritymode',
                 'lcd_name')


def k706_bootargs(original, extra=()):
    kept = [arg for arg in original.split() if arg.split('=', 1)[0] in K706_BOOTARGS]
    return ' '.join(kept + ['loglevel=8'] + list(extra))


def kvm_nisv(mmio_log):
    """(aborted NISV lines, emulated pair lines) from mmio.log; patch 0008 logs the first 16 emulated pairs."""
    lines = [line.decode('ascii', 'replace') for line in mmio_log.splitlines() if b'arm-kvm: NISV' in line]
    emulated = [line for line in lines if re.search(r' emulated (STP|LDP|LDPSW) 2x(32|64)$', line)]
    return [line for line in lines if line not in emulated][:64], emulated[:16]


def kvm_guest_resets(mmio_log):
    """Guest restarts through the PMIC watchdog of the ADI model (hw/misc/sprd_adi.c), in order."""
    return [line.decode('ascii', 'replace') for line in mmio_log.splitlines()
            if line.startswith(b'sprd-adi: PMIC watchdog expired: ')][:64]


def derive_k706_dtb(original, ram_bytes, smp, initrd_size, display='dpu', extra_args=(), touch_bridge=False,
                    *, kvm=False, serial_number=None):
    """Original runtime DT adapted to the k706 machine; returns (blob, edits). Private: stays under Local/."""
    tree = fdt.Tree.parse(original)
    edits = []
    root = tree.root
    if root.delete('serial-number'):
        edits.append('/: serial-number removed (device identifier)')
    if serial_number is not None:
        if not kvm:
            raise ValueError('a DT serial-number is set only for A10_EMU_KVM_GICV3 (--kvm-identity)')
        root.set('serial-number', serial_number)
        edits.append('/: serial-number set from the local identity file (KVM; value not recorded)')
    chosen = tree.find('/chosen')
    original_args = chosen.text('bootargs') or ''
    for prop in [k for k, _ in chosen.props]:
        chosen.delete(prop)
    chosen.set('bootargs', k706_bootargs(original_args, extra_args))
    chosen.set('linux,initrd-start', struct.pack('>Q', K706_INITRD))
    chosen.set('linux,initrd-end', struct.pack('>Q', K706_INITRD + initrd_size))
    edits.append('/chosen: rebuilt; bootargs = allowlisted original keys + loglevel=8; initrd at %#x' % K706_INITRD)
    if extra_args:
        edits.append('/chosen: A10_EMU boot arguments appended: ' + ' '.join(kvm3.recorded_bootargs(extra_args)))
    tree.find('/memory').set('reg', [0, 0x80000000, ram_bytes >> 32, ram_bytes & 0xFFFFFFFF])
    edits.append('/memory: reg = 0x80000000 + %#x (guest RAM; original 0x17ffff000)' % ram_bytes)
    cpus = tree.find('/cpus')
    keep_cpus = {'cpu@%x' % (n << 8) for n in range(smp)}
    removed = [c.name for c in cpus.children if c.name not in keep_cpus]
    cpus.children = [c for c in cpus.children if c.name in keep_cpus]
    for cpu in cpus.children:
        if cpu.delete('cpu-idle-states'):
            edits.append(f'/cpus/{cpu.name}: cpu-idle-states removed (PSCI CPU_SUSPEND not modelled)')
    edits.append('/cpus: kept %s, removed %s (incl. cpu-map)' % (sorted(keep_cpus), removed))
    phandles = [struct.unpack('>I', n.get('phandle'))[0] for _, n in root.walk() if n.has('phandle')]
    clock = root.child('k706-clk26m', create=True)
    clock.set('compatible', 'fixed-clock')
    clock.set('#clock-cells', 0)
    clock.set('clock-frequency', 26000000)
    clock.set('clock-output-names', 'k706_ext_26m')
    clock.set('phandle', max(phandles) + 1)
    edits.append('/k706-clk26m: fixed 26 MHz clock added (no UMS512 clock-controller model)')
    for path in ('/soc/ap-apb/serial@70000000', '/soc/ap-apb/serial@70100000'):
        tree.find(path).set('clocks', [max(phandles) + 1] * 3)
        edits.append(f'{path}: clocks enable/uart/source -> k706-clk26m')
    if touch_bridge:
        source = tree.find('/soc/ap-apb/serial@70100000')
        node = tree.find('/soc/ap-apb').child(K706_TOUCH_UART.rsplit('/', 1)[1], create=True)
        for key, value in source.props:
            node.set(key, value)
        node.set('reg', [0, 0x70F00000, 0, 0x100])
        node.set('interrupts', [0, 9, 4])
        node.set('status', 'okay')
        tree.find('/aliases').set('serial3', K706_TOUCH_UART)
        edits.append(f'{K706_TOUCH_UART}: TESTBENCH node added (A10_EMU touch-bridge, W-46): a copy of serial@70100000 '
                     'at 0x70f00000, GIC SPI 9, alias serial3 (ttyS3); the original DT has no such UART')
    sdio = tree.find('/soc/ap-apb/sdio@71400000')
    sdio.set('clocks', [max(phandles) + 1] * 3)
    edits.append('/soc/ap-apb/sdio@71400000: clocks sdio_clk/sdio_clk_source/sdio_ahb_enable -> k706-clk26m '
                 '(original ap-clk 0x15, pll1 0, apapb-gate 0x19 have no model; base clock becomes 26 MHz)')
    clk26m = max(phandles) + 1
    mux_children = {}
    for offset, name in enumerate(('k706-clk-mm-ahb', 'k706-clk-mm-mtx'), start=1):
        node = root.child(name, create=True)
        node.set('compatible', 'fixed-factor-clock')
        node.set('#clock-cells', 0)
        node.set('clocks', [clk26m])
        node.set('clock-div', 1)
        node.set('clock-mult', 1)
        node.set('clock-output-names', name.replace('-', '_'))
        node.set('phandle', clk26m + offset)
        mux_children[name] = clk26m + offset
    domain = tree.find('/soc/mm/mm_domain')
    # clock-names: clk_mm_eb, clk_mm_ahb_eb, clk_mm_ahb, clk_mm_ahb_parent, clk_mm_mtx, clk_mm_mtx_parent, clk_isppll
    domain.set('clocks', [clk26m, clk26m, mux_children['k706-clk-mm-ahb'], clk26m, mux_children['k706-clk-mm-mtx'],
                          clk26m, clk26m])
    edits.append('/soc/mm/mm_domain: kept enabled with its original syscons (PMU APB and MM AHB are modelled); '
                 'clk_mm_ahb and clk_mm_mtx -> fixed-factor x1 children of k706-clk26m (sprd_campw_probe gives up '
                 'silently when clk_get_parent() is NULL, receipt stock/k706-1797431869345758300), the other 5 clocks '
                 '-> k706-clk26m (aon/mm gates, mm clock controller and pll2 have no model). The vendor sprd_sensor '
                 'module calls sprd_cam_pw_on, which dereferences the domain state before checking it (NULL oops '
                 'without this driver, receipt stock/k706-1797425392496727100)')
    if sdio.delete('vmmc-supply'):
        edits.append('/soc/ap-apb/sdio@71400000: vmmc-supply removed (no SC2730 PMIC model)')
    for path, reason in K706_REMOVE.items():
        parent_path, _, name = path.rpartition('/')
        parent = tree.find(parent_path or '/')
        before = len(parent.children)
        parent.children = [child for child in parent.children if child.name != name]
        if len(parent.children) != before:
            edits.append(f'{path}: node removed ({reason})')
    keep = set(K706_KEEP) | {'/k706-clk26m', '/k706-clk-mm-ahb', '/k706-clk-mm-mtx'}
    if touch_bridge:
        keep.add(K706_TOUCH_UART)
    edits.append('/ion: kept enabled (software ION allocator; its carveouts are in the original reserved memory)')
    if display in ('dpu', 'dpu-reset'):
        keep |= derive_k706_display(tree, clk26m, edits, stop_state=display == 'dpu-reset')
    ancestors = {'/'.join(p.split('/')[:i]) or '/' for p in keep for i in range(1, p.count('/') + 1)}
    disabled = 0
    for path, node in root.walk():
        if path in keep or path in ancestors or path.startswith(('/cpus', '/reserved-memory', '/memory', '/chosen',
                                                                  '/aliases')):
            continue
        if node.has('compatible') and node.text('status') != 'disabled':
            node.set('status', 'disabled')
            disabled += 1
    edits.append(f'{disabled} other compatible nodes set status = "disabled" (no model)')
    if kvm:
        kvm3.adapt_tree(tree, smp, edits)
    return tree.serialize(), edits


def derive_k706_display(tree, clk26m, edits, stop_state=False):
    """Display path for the custom k706 machine (sprd-dpu-r4p0, sprd-dsi-r3p1, sprd-glb AP AHB and PWM).

    stop_state=False (display 'dpu'): the original DPU node is kept as it is; the DPU model leaves reset running,
    which is the state the original U-Boot hands over. stop_state=True (display 'dpu-reset', the earlier 3f
    configuration, kept as a control): sprd,initial-stop-state is added and the DPU model starts stopped; the
    original driver then never starts the DPU in DPI mode, so no vsync reaches the HWC (E-S3-VSYNC-STALL).
    """
    root = tree.root
    phandle = max(struct.unpack('>I', n.get('phandle'))[0] for _, n in root.walk() if n.has('phandle'))
    clocks = {}
    for name, rate in K706_DISPLAY_CLOCKS:
        phandle += 1
        node = root.child(name, create=True)
        node.set('compatible', 'fixed-clock')
        node.set('#clock-cells', 0)
        node.set('clock-frequency', rate)
        node.set('clock-output-names', name.replace('-', '_'))
        node.set('phandle', phandle)
        clocks[name] = phandle
    sources = [clocks[name] for name, _ in K706_DISPLAY_CLOCKS[:7]]
    dpu = tree.find('/soc/ap-ahb/dpu@20300000')
    # clk_src_96m ... clk_src_384m, clk_dpu_core, clk_dpu_dpi, clk_ap_ahb_disp_eb
    dpu.set('clocks', sources + [clocks['k706-clk-384m'], clocks['k706-clk-dpi'], clk26m])
    if stop_state:
        dpu.set('sprd,initial-stop-state', b'')
    tree.find('/soc/ap-ahb/gsp@20300000').set('clocks', [clocks['k706-clk-384m'], clocks['k706-clk-384m'], clk26m])
    tree.find('/soc/ap-ahb/dsi@20400000').set('clocks', [clk26m])
    pwm = tree.find('/soc/aon/pwm@32260000')
    pwm.set('clocks', [clk26m] * len(pwm.strings('clock-names')))
    edits.append('display: kept ' + ', '.join(K706_DISPLAY_KEEP) + ' (sprd-dpu-r4p0, sprd-dsi-r3p1, sprd-glb models)')
    edits.append('display: fixed clocks ' + ', '.join(f'{n}={r}' for n, r in K706_DISPLAY_CLOCKS) +
                 ' for the DPU sources/core/DPI and the GSP core; AHB gates (disp_eb, dsi_eb) and the 9 PWM clocks '
                 '-> k706-clk26m (ap-clk, pll2, apahb-gate and aon gates have no model; clk_set_parent fails with a '
                 'warning, clk_set_rate(dpi) matches the fixed 76.8 MHz)')
    if stop_state:
        edits.append('/soc/ap-ahb/dpu@20300000: sprd,initial-stop-state added (control configuration dpu-reset: '
                     'DPU model starts stopped; the original driver never starts it in DPI mode, no vsync)')
    else:
        edits.append('/soc/ap-ahb/dpu@20300000: original node kept (no sprd,initial-stop-state); the DPU model '
                     'leaves reset running (boot-running), the state the original U-Boot hands over')
    return set(K706_DISPLAY_KEEP) | {'/' + name for name, _ in K706_DISPLAY_CLOCKS}


class KeepAwake:
    """Windows power request for the length of a run (`--keep-awake`).

    Idle standby suspends QEMU, the console tap and the MCU relay together; the relay's Unicorn slice then ends on
    its wall-clock timeout (KNOWN_ISSUES 59). SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) on the
    calling thread asks Windows not to enter idle standby until the run ends; the request is cleared on exit. No
    setting is changed, the display may still turn off, and a user-initiated sleep or a closed lid still win.
    Elsewhere it does nothing."""
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001

    def __init__(self, enabled=True):
        self.enabled = bool(enabled) and sys.platform in ('win32', 'darwin')
        self.active = False
        self.caffeinate = None

    def __enter__(self):
        if self.enabled and sys.platform == 'win32':
            import ctypes
            flags = self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED
            self.active = bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
        elif self.enabled:          # macOS: caffeinate holds an idle-sleep assertion while this process lives
            try:
                self.caffeinate = subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())])
                self.active = True
            except OSError:
                self.active = False
        return self

    def __exit__(self, *exc):
        if self.active and sys.platform == 'win32':
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)
        if self.caffeinate is not None:
            self.caffeinate.terminate()
            self.caffeinate = None
        self.active = False
        return False


LOG_KEEP = 32 << 20                 # bytes of a run log kept as its head, and again as its tail (a 2 h
                                    # A10_EMU console is about 30 MB, so it is kept whole)


def vault_logs(logs, keep=LOG_KEEP):
    """Vault entries for the run logs: (name, bytes) pairs and the layout of every log longer than keep.

    Each log keeps its first keep bytes under its own name. A longer log also keeps its last keep bytes, without
    the part already in the head, as NAME.tail: head + tail is the whole log up to 2 * keep bytes, and beyond that
    only the middle is missing. Late events of long runs (a class_restart after hours) stay in the evidence."""
    entries, layout = [], {}
    for name, data in logs.items():
        entries.append((name, data[:keep]))
        if len(data) > keep:
            offset = max(keep, len(data) - keep)
            entries.append((name + '.tail', data[offset:]))
            layout[name] = {'bytes': len(data), 'head_bytes': keep, 'tail_offset': offset,
                            'missing_bytes': offset - keep}
    return entries, layout


def passive_console(data, tap=None):
    """Serial console bytes written before anything was typed into it (kernel console and init output only).

    With a console tap that typed commands, everything after the first typed byte may contain command output and
    is excluded from stage classification. Older receipts lack input_offset; the tap types only after its trigger
    text, so the end of the first trigger occurrence bounds the passive part."""
    if tap and tap.get('commands_sent'):
        end = tap.get('input_offset')
        if end is None:
            trigger = tap.get('trigger', 'console:/')
            found = data.find(trigger.encode())
            end = len(data) if found < 0 else found + len(trigger)
        data = data[:end]
    return data.decode('utf-8', 'replace')


def classify(dmesg, vsm_log, frames, console=''):
    """Stage reached plus the blocker class, from evidence only (never from expectations).

    Stages are recognised in the printk ring dump and in the passive serial console (see passive_console): in long
    runs the 1 MiB ring wraps and loses the early kernel stages, which the console still holds. Blockers come from
    the ring, which always holds the final state."""
    text = '\n'.join(dmesg)
    history = text + '\n' + console
    reached = [name for name, marker in STAGES if marker in history]
    stage = reached[-1] if reached else ('no-printk' if not dmesg else 'kernel-early')
    smc = [line for line in vsm_log if line.startswith('VSM smc')]
    unmodelled = sorted({line.split('fid=')[1][:16] for line in smc if 'unmodelled' in line})
    blocker, failure = None, None
    abort = next((line for line in dmesg if 'Synchronous External Abort' in line), None)
    if abort:
        blocker = 'external abort (unmodelled MMIO): ' + abort.split('> ', 1)[-1]
        failure = 'missing-peripheral-model'
    elif 'PC is at __arm_smccc_smc' in text:
        blocker = 'SMC executed without EL3 firmware (UNDEFINED); first caller sprd_sip_svc_init'
        failure = 'emulator-limitation'
    elif 'partition(s) not found after polling timeout' in text:
        missing = text.split('partition(s) not found after polling timeout:')[1].splitlines()[0].strip()
        if 'mmcblk0' in text:
            blocker = 'first-stage mount: eMMC present but no by-name device for ' + missing
            failure = 'unknown'
        else:
            blocker = ('first-stage mount: no block device for ' + missing +
                       ' (stock kernel storage: MMC_SPRD_SDHCR11 or USB EHCI/OHCI platform only)')
            failure = 'missing-peripheral-model'
    elif 'Kernel panic' in text:
        reason = next((line for line in dmesg if 'Unable to handle kernel' in line or 'Internal error:' in line), None)
        where = next((line for line in dmesg if 'PC is at' in line), None)
        if reason and where:
            blocker = ('kernel oops: ' + reason.split('> ', 1)[-1].strip() + '; ' +
                       where.split('> ', 1)[-1].strip())
        else:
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


class ConsoleAwait(argparse.Action):
    """--console-await: an Await item at its place among the --console-cmd items (same list, same order)."""

    def __call__(self, parser, namespace, values, option_string=None):
        from Emulation.console_tap import Await
        items = list(getattr(namespace, self.dest) or [])          # never the shared default list
        items.append(Await(values))
        setattr(namespace, self.dest, items)


def main():
    parser = argparse.ArgumentParser(description='Run the original K706 kernel + ramdisk (STOCK, Strategy A)')
    parser.add_argument('--profile', choices=('vsm', 'no-monitor', 'k706', kvm3.PROFILE), default='vsm')
    parser.add_argument('--seconds', type=float, default=25.0)
    parser.add_argument('--smp', type=int)
    parser.add_argument('--mem', type=int)
    parser.add_argument('--host-cpus', help='KVM host taskset CPU list (default 4-7)')
    parser.add_argument('--vnc', help='KVM only: 127.0.0.1:N over an SSH tunnel')
    parser.add_argument('--kvm-guest-reset', choices=('reboot', 'stop'), default='reboot',
                        help='KVM only: reboot (default) resets the machine on a guest restart, as the radio does; '
                             'stop ends the run there (required with --save-state: a clean disk)')
    parser.add_argument('--kvm-identity', metavar='FILE',
                        help='KVM only: the radio identity file (Local/identity/k706-identity.json): '
                             'androidboot.serialno and the DT serial-number; the values never enter a receipt')
    parser.add_argument('--kvm-bootanimation', choices=('on', 'off'), default='on',
                        help='KVM only: on (default) runs the original bootanimation by commenting the W-47 B rc '
                             'line in the fresh run overlay; off keeps debug.sf.nobootanimation=1')
    parser.add_argument('--icount', action='store_true',
                        help='deterministic instruction counting (virtual time, idle skipped)')
    parser.add_argument('--determinism', action='store_true',
                        help='run the VSM profile twice under -icount and compare guest output')
    parser.add_argument('--mcu', choices=('none', 'firmware'),
                        help='k706: connect ttyS0 to the original QF05 firmware through the raw relay')
    parser.add_argument('--userdata', choices=('ext4', 'ext4-logcat', 'ext4-gfxtest', 'ext4-silent', 'blank'),
                        default='ext4',
                        help='k706: synthetic empty ext4 userdata; ext4-logcat adds the diagnostic persistent '
                             'property that starts logcatd; ext4-gfxtest adds the isolated graphics test '
                             '/data/k706/gfxtest to ext4-logcat; ext4-silent adds persist.sys.bootanim.play_sound=0 '
                             'to ext4-logcat (no audio model, E-S3-BOOTANIM-AUDIO); blank = all-zero partition '
                             '(negative control)')
    parser.add_argument('--console-cmd', action='append', default=[],
                        help='k706: type this command into the stock console shell (ttyS1) when the trigger '
                             'text appears; repeatable')
    parser.add_argument('--console-await', dest='console_cmd', action=ConsoleAwait, metavar='TEXT',
                        help='k706: at this point of the --console-cmd sequence, type nothing more until TEXT '
                             'appears on ttyS1 (e.g. the next kernel banner after a guest restart); repeatable')
    parser.add_argument('--console-trigger', default='console:/',
                        help='k706: text that must appear on ttyS1 before each --console-cmd is typed')
    parser.add_argument('--console-done', metavar='TEXT',
                        help='k706: sequential typing: after each --console-cmd wait for TEXT (printed last by the '
                             'command) before the next trigger counts; default: one command typed ahead')
    parser.add_argument('--display', choices=('dpu', 'dpu-reset', 'none'), default='dpu',
                        help='k706: dpu = display path (DPU/DSI models, display nodes kept) with the boot-loader '
                             'handoff (DPU running at kernel entry, original DPU node); dpu-reset = the same with '
                             'sprd,initial-stop-state and a stopped DPU (control: no vsync); none = display nodes '
                             'disabled (negative control: no DRM device)')
    parser.add_argument('--graphics', choices=('mali', 'swiftshader'), default='mali',
                        help='k706: mali = STOCK_MALI, original graphics stack (negative control); swiftshader = '
                             'STOCK_SWIFTSHADER testbench layer (Emulation/graphics/profiles.py)')
    parser.add_argument('--screendump-at', action='append', type=float, default=[],
                        help='k706 display runs: also capture the DPU scan-out at this many seconds; repeatable')
    parser.add_argument('--mttcg', action='store_true',
                        help='multi-threaded TCG (one host thread per vCPU); faster, not deterministic')
    parser.add_argument('--from-state', metavar='NAME',
                        help='k706: boot on a saved device state (warm boot); the state fixes the userdata and '
                             'graphics layers and is verified by SHA-256 together with every layer below it')
    parser.add_argument('--save-state', metavar='NAME',
                        help='k706: after the run, freeze its overlay as the read-only device state NAME')
    parser.add_argument('--adapt', metavar='LIST', default='',
                        help='k706: A10_EMU adaptations (NOT STOCK) in a layer above the STOCK_SWIFTSHADER vendor: '
                             'gralloc-linear (W-37 A), quiet-services (W-39 B), watchdog-scale (W-43), '
                             'init-sockbuf (W-39 C), a comma-separated list or all; receipts go under a10emu/ '
                             '(Emulation/adaptations.py)')
    parser.add_argument('--watchdog-multiplier', type=float, default=None,
                        help='watchdog-scale: Android Watchdog timeout = 60 s x this, rounded up to one MOVZ '
                             '(default 5: 327.68 s)')
    parser.add_argument('--permctrl-multiplier', type=float, default=None,
                        help='permctrl-timeout: PermissionController request timeout = 30 s x this, rounded up to '
                             'one MOVZ (default 20: 655.36 s)')
    parser.add_argument('--accel', choices=ACCELERATORS,
                        help='k706: tcg (any host, default), hvf (macOS on Apple Silicon) or kvm (Linux on ARM64); '
                             'hvf and kvm imply --no-el3 and the host CPU (Documentation/MACOS_ARM64.md)')
    parser.add_argument('--no-el3', action='store_true',
                        help='k706: no EL3 firmware (-machine k706,el3=off): PSCI via HVC on KVM or SMC otherwise, the '
                             'kernel entered at EL1; the path hardware acceleration takes, usable with TCG')
    parser.add_argument('--keep-awake', action='store_true',
                        help='Windows: ask the host not to enter idle standby during the run (a power '
                             'request released at exit; no setting is changed)')
    parser.add_argument('--dpu-refresh-hz', type=int,
                        help='A10_EMU only: fixed VSYNC rate of the DPU model (for example 15) so that the software '
                             'renderer composes fewer frames; 0 (default) keeps the original panel timing (~60 Hz)')
    parser.add_argument('--stop-marker', metavar='TEXT',
                        help='end the run (guest stopped, evidence collected) as soon as the console prints TEXT; '
                             'used by Emulation/bench.py')
    parser.add_argument('--stop-file', metavar='FILE',
                        help='KVM only: end the run (guest stopped, evidence collected) as soon as FILE exists; '
                             'manual sessions of Scripts/cm3588.py watch')
    parser.add_argument('--demo-snapshot-at', metavar='SECONDS', type=float,
                        help='with --demo-snapshot: take it after this many seconds instead of at the console '
                             'marker (checks of the snapshot mechanism)')
    parser.add_argument('--run-overlay', metavar='FILE',
                        help='k706: name of the run overlay under Local/k706-qemu/runs (default last-stock.qcow2 or '
                             'last-a10emu.qcow2); use another one while a run is using the default')
    parser.add_argument('--qemu-stage', metavar='FOLDER',
                        help='k706: staging folder of the custom QEMU under Local/k706-qemu (default bin; e.g. '
                             'bin-next, built with k706qemu.py build --stage bin-next while bin is in use)')
    parser.add_argument('--demo-snapshot', metavar='NAME',
                        help='k706: when the console prints ' + DEMO_MARKER + ', stop the guest, keep its RAM and '
                             'device state in Local/k706-qemu/demo/NAME and end the run; needs --save-state (the '
                             'disk of the snapshot); Emulation/demo.py resumes it')
    parser.add_argument('--no-vault', action='store_true', help='do not append evidence to Local/S3.zip')
    options = parser.parse_args()
    on_kvm = options.profile == kvm3.PROFILE
    options.qemu_stage = options.qemu_stage or (kvm3.STAGE if on_kvm else 'bin')
    options.accel = options.accel or ('kvm' if on_kvm else 'tcg')
    options.mcu = options.mcu or ('firmware' if on_kvm else 'none')
    if options.smp is None:
        options.smp = kvm3.SMP if on_kvm else 1
    if options.mem is None:
        options.mem = kvm3.RAM_MIB if on_kvm else 1024
    if options.dpu_refresh_hz is None:
        options.dpu_refresh_hz = kvm3.DPU_HZ if on_kvm else 0
    if on_kvm:
        if options.determinism or options.no_vault:
            parser.error('KVM cannot use a TCG determinism run or disable its receipt')
        options.from_state = options.from_state or kvm3.STATE
        kvm3.check_host(options.host_cpus or kvm3.MASK, options.smp, options.mem)
    global K706_QEMU
    if not re.fullmatch(r'bin[-\w]*', options.qemu_stage):
        parser.error('--qemu-stage must be bin or start with bin-')
    K706_QEMU = LOCAL / 'k706-qemu' / options.qemu_stage / K706_QEMU.name
    if on_kvm:
        from Emulation import emmc
        emmc.QEMU_IMG = K706_QEMU.with_name('qemu-img')
        (LOCAL / 'tmp').mkdir(exist_ok=True, parents=True)
    if options.from_state:
        explicit = [flag for flag in ('--userdata', '--graphics') if any(a.startswith(flag) for a in sys.argv[1:])]
        if explicit:
            parser.error(f'{", ".join(explicit)} cannot be combined with --from-state (the state fixes them)')
    vault = None if options.no_vault else VAULT
    if options.determinism:
        verdict = determinism(min(options.seconds, 20.0), vault)
        print(json.dumps(verdict, indent=1))
        return 0 if verdict['passed'] else 1
    selected = ()
    if options.adapt:
        from Emulation import adaptations
        selected = adaptations.parse(options.adapt)
    run = StockRun(options.profile, options.seconds, options.smp, options.mem, vault=vault, icount=options.icount,
                   mcu=options.mcu, userdata=options.userdata, mttcg=options.mttcg,
                   console_commands=options.console_cmd, console_trigger=options.console_trigger,
                   console_done=options.console_done,
                   display=options.display, graphics=options.graphics, screendumps=options.screendump_at,
                   from_state=options.from_state, save_state=options.save_state, adapt=selected,
                   adapt_settings={'watchdog_multiplier': options.watchdog_multiplier,
                                   'permctrl_multiplier': options.permctrl_multiplier},
                   demo_snapshot=options.demo_snapshot, demo_snapshot_at=options.demo_snapshot_at,
                   run_overlay=options.run_overlay, accel=options.accel, el3=not options.no_el3,
                   stop_marker=options.stop_marker, dpu_refresh_hz=options.dpu_refresh_hz,
                   host_cpus=options.host_cpus, vnc=options.vnc,
                   kvm_bootanimation=options.kvm_bootanimation == 'on' or not on_kvm,
                   kvm_guest_reset=options.kvm_guest_reset if on_kvm else 'reboot',
                   kvm_identity=options.kvm_identity, stop_file=options.stop_file)
    with KeepAwake(options.keep_awake) as awake:
        run.keep_awake = awake.active
        result = run.run()
    summary = {key: result.get(key) for key in ('token', 'configuration', 'profile', 'icount', 'stage', 'blocker',
                                                 'failure_class', 'smc_calls', 'smc_unmodelled_fids',
                                                 'userspace_reboot', 'error', 'saved_state', 'demo_snapshot',
                                                 'demo_descriptor')}
    if on_kvm:
        summary.update(profile_variant=kvm3.PROFILE, receipt=str(run.vault), nisv=result.get('nisv'))
    print(json.dumps(summary, indent=1))
    for line in result.get('dmesg', [])[-6:]:
        print(line)
    return 0 if result.get('error') is None else 1


if __name__ == '__main__':
    raise SystemExit(main())
