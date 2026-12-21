"""Offline verification and explicit, gated K706 KVM runs on an ARM64 Linux host.

Never connects to a remote computer, installs packages, selects TCG or resumes a VM.
The public tests use only fixture strings; the launcher reads actual console evidence.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Emulation import kvm_gicv3 as kvm, stock  # noqa: E402

LOCAL = ROOT / 'Local'
LOGS = LOCAL / 'cm3588'
BIN = LOCAL / 'k706-qemu' / kvm.STAGE
QEMU = BIN / 'qemu-k706-system-aarch64'
IMG = BIN / 'qemu-img'
SECONDS = {'p1': 60, 'p2': 120, 'p3': 420, 'p4': 1200}
PREVIOUS = {'p1': 'preflight', 'p2': 'p1', 'p3': 'p2', 'p4': 'p3'}

# Each line is sent to the original Android serial shell. Never use a string
# merely echoed back by the terminal as proof of execution. No adb or network.
IRQ = r"printf '\nK3_IRQ\n'; cat /proc/interrupts; cat /sys/devices/system/cpu/online; cat /proc/uptime"
ELF32 = (
    r'h=$(sha256sum /system/bin/dhcpcd | cut -d" " -f1); '
    r'o=$(/system/bin/dhcpcd --version 2>&1); r=$?; '
    "printf '\\nK3_ELF32 %s %s\\n' \"$r\" \"$h\"; echo \"$o\" | head -c 120; echo"
)
SERVICES = (
    r'for s in servicemanager hwservicemanager zygote zygote_secondary surfaceflinger; do '
    r'echo K3_SERVICE $s $(getprop init.svc.$s); done; '
    r'echo K3_PIDS $(pidof surfaceflinger) $(pidof zygote) $(pidof zygote64); '
    r'for p in $(pidof zygote zygote64); do echo K3_ZYGOTE $(readlink /proc/$p/exe); done; '
    r'getprop | grep -E "init.svc.(vendor.audio|gocsdk)|ro.product.cpu.abilist"'
)
FRAMEWORK = (
    r'echo K3_BOOT $(getprop sys.boot_completed); '
    r'echo K3_SYSTEM_SERVER $(pidof system_server); echo K3_SYSUI $(pidof com.android.systemui); '
    r'echo K3_HOME $(cmd package resolve-activity --brief -a android.intent.action.MAIN '
    r'-c android.intent.category.HOME | tail -1); '
    r'dumpsys window windows | grep -E "mCurrentFocus|mFocusedApp"; '
    r'dumpsys activity activities | grep -m1 "mResumedActivity"; '
    r'dumpsys SurfaceFlinger --list | head -25; cat /proc/uptime'
)

BOOTANIM = r'echo K3_BOOTANIM $(getprop init.svc.bootanim) nobootanimation=$(getprop debug.sf.nobootanimation)'


def commands(phase):
    probes = [IRQ + '; sleep 3; ' + IRQ]
    if phase != 'p1':
        probes += [ELF32, 'cat /proc/mounts | grep -E "dm-|mmcblk0"; ' + SERVICES]
    if phase in ('p3', 'p4'):
        probes.append('until [ "$(getprop init.svc.surfaceflinger)" = running ]; do sleep 2; done; '
                      'sleep 5; ' + SERVICES + '; ' + BOOTANIM + '; ' + IRQ)
        probes.append('sleep 10; ' + SERVICES + '; ' + BOOTANIM + '; dumpsys SurfaceFlinger --list | head -25')
    if phase == 'p4':
        probes.append('until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 5; done; ' + FRAMEWORK)
        probes.append('sleep 10; ' + FRAMEWORK)
    return probes


def make_command(args, overlay):
    phase = args.phase
    seconds = args.seconds if args.seconds is not None else SECONDS[phase]
    kvm.require(10 <= seconds <= 14400, 'wall time outside 10..14400 s')
    screen = phase in ('p3', 'p4')
    cmd = [sys.executable, '-B', str(ROOT / 'Emulation/stock.py'), '--profile', kvm.PROFILE,
           '--accel', 'kvm', '--host-cpus', args.host_cpus, '--qemu-stage', kvm.STAGE,
           '--mcu', 'firmware', '--smp', str(args.smp), '--mem', str(args.mem), '--from-state', args.state,
           '--run-overlay', overlay, '--seconds', str(seconds), '--display', 'dpu' if screen else 'none',
           '--dpu-refresh-hz', str(args.hz if screen else 0), '--watchdog-multiplier', str(args.watchdog),
           '--permctrl-multiplier', str(args.permission), '--kvm-bootanimation', args.bootanimation]
    for text in commands(phase):
        cmd.extend(['--console-cmd', text])
    if screen:
        for instant in sorted({seconds // 3, seconds // 2, max(1, seconds - 10)}):
            cmd.extend(['--screendump-at', str(instant)])
    if screen:
        cmd.extend(['--vnc', f'127.0.0.1:{args.vnc_display}'])     # loopback only: Scripts/cm3588_viewer.py
    if args.save_state:
        kvm.require(phase == 'p4' and re.fullmatch('kvm3-[a-z0-9-]{1,40}', args.save_state), 'p4 disk names: kvm3-...')
        cmd.extend(['--save-state', args.save_state])
    return cmd


def irq_samples(text, cpus):
    readings = {}
    for line in text.splitlines():
        match = re.match(r'^\s*\d+:\s+((?:\d+\s+)+)GICv3\s+(\d+)\s+', line)
        if match:
            values = [int(v) for v in match[1].split()]
            if len(values) == cpus:
                readings.setdefault(match[2], []).append(values)
    return readings


def screen_info(data):
    # QEMU P6 screendumps. A changing, nonuniform picture need not be a launcher.
    match = re.match(rb'P6\s+(\d+)\s+(\d+)\s+255\s', data)
    if not match:
        return {'valid': False}
    w, h = map(int, match.groups())
    rgb = data[match.end():]
    return {'valid': (w, h) == (1280, 720) and len(rgb) == 3 * w * h,
            'width': w, 'height': h, 'sample_colours': len({rgb[i:i+3] for i in range(0, len(rgb), 291)})}


def evaluate(phase, smp, result, console, screens):
    """Conservative evidence, not inference from process rc or the highest string seen."""
    transcript = console.replace('\r', '')
    log = transcript + '\n' + '\n'.join(result.get('dmesg', []))
    errors = []
    if result.get('error'):
        errors.append(str(result['error']))
    if result.get('nisv'):
        errors.append('KVM_EXIT_ARM_NISV')
    for line in (log + '\n' + result.get('stderr', '')).splitlines():
        if re.search(r'Kernel panic|Unhandled fault|Synchronous External Abort|Unable to handle kernel|'
                     r'SError Interrupt|rcu_sched detected stalls|KVM_EXIT_FAIL_ENTRY|Failed to put registers|'
                     r'KVM unable to emulate|timed out sending r/w cmd|^\s*Err:\s*[1-9]', line, re.I):
            errors.append(line[:220])
    irqs = irq_samples(transcript, smp)
    timer = re.search(r'arch_timer: .*?running at ([.\d]+)MHz', log)
    redist = {int(cpu): (int(mpidr, 16), int(addr, 16)) for cpu, mpidr, addr in re.findall(
        r'GICv3: CPU(\d+): found redistributor (?:0x)?([a-fA-F0-9]+) region 0:0x([a-fA-F0-9]+)', log)}
    checks = {
        'KVM GICv3 paused check': result.get('profile_variant') == kvm.PROFILE
        and result.get('kvm_prestart', {}).get('irqchip') == 'kvm-arm-gicv3',
        'original Image': result.get('inputs', {}).get('Image') == kvm.BOOT['boot/Image'],
        'timing readback': result.get('kvm_timing', {}).get('verified') is True,
        'kernel': 'Booting Linux on physical CPU' in log,
        'PSCI': 'psci: PSCIv' in log,
        'SMP': f'SMP: Total of {smp} processors activated.' in log and
               all(f'CPU{i}: Booted secondary processor' in log for i in range(1, smp)),
        'GICR affinity': redist == {i: (i, 0x12040000 + i * 0x20000) for i in range(smp)},
        'arch timer': bool(timer and float(timer[1]) > 0),
    }
    if phase != 'p1':
        ticks = irqs.get('27', [])
        checks.update({
            'SPRD console': 'ttyS1' in transcript,
            'eMMC read': 'mmcblk0: mmc0:' in log and 'mmcblk0: p1 ' in log,
            'SDHC INTID 42': any(sum(row) for row in irqs.get('42', [])),
            'timer INTID 27 on each vCPU': len(ticks) > 1 and all(b > a for a, b in zip(ticks[0], ticks[-1])),
            'IPI': smp == 1 or bool(re.search(r'^\s*IPI\d+:\s+(?:0\s+)*[1-9]', transcript, re.M)),
            'logical partitions': all(f'Created logical partition {p} ' in log for p in ['system', 'vendor', 'product']),
            'init': all(t in log for t in ('init first stage started', "Switching root to '/system'", 'init second stage started')),
            'guest ELF32': bool(re.search(r'^K3_ELF32 0 ' + kvm.DHCPCD_SHA256 + r'\s*$', transcript, re.M))
            and bool(re.search(r'^dhcpcd 5\.5\.6\b', transcript, re.M)),
        })
    if phase in ('p3', 'p4'):
        for service in ['servicemanager', 'hwservicemanager', 'zygote', 'zygote_secondary', 'surfaceflinger']:
            checks[service] = len(re.findall(rf'^K3_SERVICE {service} running$', transcript, re.M)) >= 2
        checks['DPU bound'] = 'bound 20300000.dpu' in log
        checks['DPU INTID 59'] = any(sum(row) for row in irqs.get('59', []))
        checks['SurfaceFlinger PID'] = bool(re.search(r'^K3_PIDS [1-9]\d* [1-9]\d* [1-9]\d*$', transcript, re.M))
        checks['32-bit zygote process'] = bool(re.search(r'^K3_ZYGOTE \S*/app_process32$', transcript, re.M))
        boot = (result.get('kvm_timing') or {}).get('bootanimation') or {}
        states = re.findall(r'^K3_BOOTANIM (\w*) nobootanimation=(\S*)\s*$', transcript, re.M)
        checks['bootanimation as configured'] = bool(states) and (
            all(flag == '' for _, flag in states) and any(state == 'running' for state, _ in states)
            if boot.get('enabled') else all(flag == '1' for _, flag in states))
    if phase == 'p4':
        for key in ['SYSTEM_SERVER', 'SYSUI']:
            pids = re.findall(r'^K3_' + key + r' ([1-9]\d*)$', transcript, re.M)
            checks[key] = len(pids) >= 2 and pids[-1] == pids[-2]
        checks['sys.boot_completed'] = len(re.findall('^K3_BOOT 1$', transcript, re.M)) >= 2
        homes = re.findall(r'^K3_HOME ([\w.]+)/[.\w$]+$', transcript, re.M)
        checks['foreground HOME candidate'] = len(homes) >= 2 and homes[-1] == homes[-2] and all(
            re.search(label + r'.*?\b' + re.escape(homes[-1]) + '/', transcript) for label in ('mResumedActivity', 'mCurrentFocus'))
        checks['DPU image candidate'] = any(shot['valid'] and shot['sample_colours'] > 1 for shot in screens.values())
    status = 'FAIL' if errors else 'PASS' if all(checks.values()) else 'INCOMPLETE'
    return {'phase': phase, 'status': status, 'checks': checks, 'errors': errors[:10], 'irqs': irqs,
            'arch_timer_mhz': timer[1] if timer else None, 'screens': screens,
            'visible_interactive_launcher': 'NOT VERIFIED: inspect frames and test live input separately'}



def preflight(args, folder):
    """Cold, paused instantiation probes. No guest program, drive, console socket or network."""
    import fcntl
    with open('/dev/kvm', 'rb+', buffering=0) as handle:
        api = fcntl.ioctl(handle, 0xae00, 0)
        kvm.require(api == 12, 'incompatible KVM API')
        capabilities = {name: fcntl.ioctl(handle, 0xae03, index) for name, index in
                        [('PSCI_0_2', 102), ('VM_IPA_SIZE', 165), ('NISV_TO_USER', 177),
                         ('INJECT_EXT_DABT', 178), ('EL1_32BIT_not_EL0', 93)]}
    kvm.require(capabilities['PSCI_0_2'] > 0, 'no KVM PSCI 0.2')
    bundle = kvm.verify_bundle(ROOT)
    record = json.loads((BIN / 'build-receipt.json').read_bytes())
    kvm.require(record['qemu']['version'] == '11.1.4' and record['qemu_img_sha256'] == kvm.file_hash(IMG)
                and record['exe_sha256'] == kvm.file_hash(QEMU), 'wrong QEMU stage')
    from Emulation import emmc
    from Emulation.guest import build as guest
    emmc.QEMU_IMG = IMG
    for program in guest.PROGRAMS:
        guest.portable_program(program)
    disk, state = emmc.load_state(args.state)
    kvm.inherited_policy(state)
    kvm.require(tuple(emmc.infer_adaptations(emmc.backing_chain(disk))) == kvm.ADAPTATIONS,
                'adaptation set mismatch')
    argv = ['taskset', '-c', args.host_cpus, str(QEMU), '-machine', 'k706,el3=off', '-accel', kvm.ACCEL,
            '-cpu', kvm.CPU, '-smp', str(args.smp), '-m', str(args.mem), '-nodefaults', '-display', 'none',
            '-nic', 'none', '-S', '-monitor', 'none', '-qmp', 'stdio']
    observations = []
    for index in range(args.attempts):
        vm = stock.Qmp(argv, folder)
        try:
            vm.receive()
            vm.request('qmp_capabilities')
            observations.append(kvm.check_paused(vm, args.smp, args.host_cpus))
            if not index:
                for output, command in [('qom.txt', 'info qom-tree'), ('mtree.txt', 'info mtree -f')]:
                    (folder / output).write_text(vm.hmp(command), encoding='utf-8')
        finally:
            vm.close()
            (folder / f'paused-{index:02d}.stderr').write_bytes(b''.join(vm.errors))
        kvm.require(vm.proc.returncode == 0, f'paused instance {index} exited with {vm.proc.returncode}')
        print(f'paused {index+1}/{args.attempts}: VGICv3, MPIDR, PMU and affinity checked', flush=True)
    return {'phase': 'preflight', 'status': 'PASS', 'api': api, 'caps': capabilities, 'paused': observations,
            'bundle': bundle, 'limitations': 'No KVM_RUN, guest kernel or guest ELF executed'}


def sample_host():
    def read(path):
        try:
            return path.read_text().strip()
        except OSError:
            return None

    sysfs = Path('/sys')
    mem = Path('/proc/meminfo').read_text()
    return {
        'wall': time.time(), 'monotonic': time.monotonic(), 'load': os.getloadavg(),
        'cpu_jiffies': Path('/proc/stat').read_text().splitlines()[0],
        'mem_kib': {k: int(v) for k, v in re.findall(r'^(MemAvailable|SwapFree|SwapTotal):\s+(\d+)', mem, re.M)},
        'temperature_mc': {p.parent.name: read(p) for p in sysfs.glob('class/thermal/thermal_zone*/temp')},
        'freq_khz': {p.parents[1].name: read(p) for p in sysfs.glob('devices/system/cpu/cpu*/cpufreq/scaling_cur_freq')},
        'nvme': {p.parent.name: read(p) for p in sysfs.glob('block/nvme*/stat')},
    }


def run_phase(args, folder):
    stem = 'kvm3-' + folder.name
    cmd = make_command(args, stem + '.qcow2')
    started = time.monotonic()
    with (folder / 'launch.log').open('wb') as log, (folder / 'host.jsonl').open('w') as host:
        # Separate process: QEMU is pinned before it initializes any vCPU. MCU relay and logger are not pinned.
        child = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        while child.poll() is None:
            print(json.dumps(sample_host()), file=host, flush=True)
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
    wall = round(time.monotonic() - started, 3)
    path = stock.K706_RUNS / (stem + '.zip')
    if not path.is_file():
        raise RuntimeError(f'no receipt (rc={child.returncode}); inspect {folder / "launch.log"}')
    with zipfile.ZipFile(path) as vault:
        records = [n for n in vault.namelist() if n.endswith('/result.json') and n.startswith('a10emu-kvm-gicv3/')]
        kvm.require(len(records) == 1, 'wrong or mixed receipt')
        result = json.loads(vault.read(records[0]))
        token = result['token']
        console = vault.read(token + 'console.log').decode('utf-8', 'replace')
        screens = {}
        for name in vault.namelist():
            leaf = name.split('/')[-1]
            if leaf in ('mmio.log', 'qemu.stderr', 'dmesg.txt') or leaf.endswith('.ppm'):
                data = vault.read(name)
                (folder / leaf).write_bytes(data)
                if leaf.endswith('.ppm'):
                    screens[leaf] = screen_info(data)
    if child.returncode and not result.get('error'):
        result['error'] = f'launcher exit code {child.returncode}'
    report = evaluate(args.phase, args.smp, result, console, screens)
    report.update(wall_s=wall, receipt=str(path), console=result.get('console_mirror'),
                  kvm_timing=result.get('kvm_timing'), saved_state=result.get('saved_state'),
                  nisv=result.get('nisv'), nisv_emulated=result.get('nisv_emulated'),
                  last_guest_sample=result.get('samples', [])[-1:])
    return report


def parameters(args):
    return {'host_cpus': args.host_cpus, 'smp': args.smp, 'memory_mib': args.mem, 'dpu_hz': args.hz,
            'state': args.state, 'watchdog': args.watchdog, 'permission': args.permission,
            'bootanimation': args.bootanimation,
            'kernel_host': platform.release(), 'qemu': kvm.file_hash(QEMU), 'qemu_img': kvm.file_hash(IMG),
            'commit': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()}


def reports():
    for path in sorted(LOGS.glob('*/report.json')):
        yield path, json.loads(path.read_bytes())


def previous_ok(entries, settings, stage):
    """Last matching attempt of each predecessor must pass; a retry invalidates downstream gates."""
    passed = []
    for _, row in entries:
        if row.get('parameters') != settings:
            continue
        phase = row['phase']
        if phase in passed:
            passed = passed[:passed.index(phase)]
        if row['status'] == 'PASS' and (phase == 'preflight' or PREVIOUS.get(phase) in passed):
            passed.append(phase)
    return PREVIOUS[stage] in passed


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['verify', 'preflight', *SECONDS, 'report'])
    parser.add_argument('--bundle', type=Path, default=ROOT, help='verify only: portable export root')
    parser.add_argument('--host-cpus', default=kvm.MASK)
    parser.add_argument('--smp', type=int, default=kvm.SMP)
    parser.add_argument('--mem', type=int, default=kvm.RAM_MIB)
    parser.add_argument('--hz', type=int, default=kvm.DPU_HZ)
    parser.add_argument('--attempts', type=int, default=10, choices=range(1, 21))
    parser.add_argument('--state', default=kvm.STATE)
    parser.add_argument('--seconds', type=int, help='host observation window, not an Android timeout')
    parser.add_argument('--watchdog', type=float, default=1.0)
    parser.add_argument('--permission', type=float, default=1.0)
    parser.add_argument('--vnc-display', type=int, default=0)
    parser.add_argument('--bootanimation', choices=('on', 'off'), default='on',
                        help='original bootanimation (default) or W-47 B debug.sf.nobootanimation=1')
    parser.add_argument('--save-state', help='optional KVM-only disk, not a RAM snapshot')
    return parser.parse_args(argv)


def main(argv=None):
    args = cli(argv)
    if args.phase == 'verify':
        print(json.dumps(kvm.verify_bundle(args.bundle), indent=2))
        return 0
    if args.phase == 'report':
        for path, row in reports():
            print(path, row['phase'], row['status'], row.get('errors'),
                  [key for key, check in row.get('checks', {}).items() if not check])
        return 0
    from Emulation import kvm_timing
    os.umask(0o077)
    kvm.check_host(args.host_cpus, args.smp, args.mem)
    kvm_timing.policy({'watchdog_multiplier': args.watchdog, 'permctrl_multiplier': args.permission})
    kvm.require(0 <= args.hz <= 120 and 0 <= args.vnc_display <= 99, 'invalid DPU or display selection')
    kvm.require(shutil.disk_usage(ROOT).free > 8 << 30, 'less than 8 GiB free')
    settings = parameters(args)
    folder = LOGS / f'{time.time_ns()}-{args.phase}'
    folder.mkdir(parents=True)
    print(f'{kvm.PROFILE}: {folder}', flush=True)
    if args.phase != 'preflight':
        kvm.require(previous_ok(reports(), settings, args.phase), f'first pass {PREVIOUS[args.phase]} with matching settings')
    try:
        report = preflight(args, folder) if args.phase == 'preflight' else run_phase(args, folder)
    except Exception as exc:
        report = {'phase': args.phase, 'status': 'FAIL', 'errors': [str(exc)]}
    report['parameters'] = settings
    (folder / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({name: report.get(name) for name in ('phase', 'status', 'checks', 'errors', 'receipt',
                                                'console', 'nisv', 'visible_interactive_launcher')}, indent=2))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
