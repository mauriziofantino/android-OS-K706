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
from Emulation.console_tap import Await  # noqa: E402

LOCAL = ROOT / 'Local'
LOGS = LOCAL / 'cm3588'
BIN = LOCAL / 'k706-qemu' / kvm.STAGE
QEMU = BIN / 'qemu-k706-system-aarch64'
IMG = BIN / 'qemu-img'
# Host observation windows (maxima): p2..p4 end at MARKER once their last probe has run. From the approved
# disk the first boot checks userdata in full (it was not cleanly unmounted); a clean KVM disk does not.
SECONDS = {'p1': 60, 'p2': 600, 'p3': 1200, 'p4': 3000}
PREVIOUS = {'p1': 'preflight', 'p2': 'p1', 'p3': 'p2', 'p4': 'p3'}
MARKER = 'K3_FINISHED'
FINISHED = 'echo "K3_FIN""ISHED"'      # the typed text never contains MARKER, only the output does

# Each line is sent to the original Android serial shell. Never use a string
# merely echoed back by the terminal as proof of execution. No adb or network.
# Kernel messages (permissive SELinux audit records above all) used to break evidence lines in the middle:
# a probe lowers the console log level only while it prints (dmesg -n 1) and restores loglevel=8 after.
# The kernel log buffer keeps every message; only their console copy for those seconds is not printed.
QUIET, LOUD = 'dmesg -n 1; ', '; dmesg -n 8'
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
# Which activities answer HOME, which one the package manager prefers and where a default would come from
# (preferred-apps files of the original partitions, QF properties); once per run, after boot_completed.
HOMES = (r'echo K3_HOMES begin; cmd package query-activities --brief -a android.intent.action.MAIN '
         r'-c android.intent.category.HOME; ls /system/etc/preferred-apps /product/etc/preferred-apps '
         r'/vendor/etc/preferred-apps 2>&1; dumpsys package preferred-xml 2>&1 | head -40; '
         r'getprop | grep -iE "launcher|home|theme|qf.sf" | head -30; '
         r'logcat -d -v brief | grep -iE "ResolverActivity|preferred|launcher" | tail -30; echo K3_HOMES end')
# Raw eMMC read rate (userdata partition, page cache dropped) and the busiest guest processes.
EMMC_READ = (r'echo 3 > /proc/sys/vm/drop_caches; a=$(cut -d" " -f1 /proc/uptime); '
             r'dd if=/dev/block/mmcblk0p46 of=/dev/null bs=1048576 count=64 2>/dev/null; '
             r'b=$(cut -d" " -f1 /proc/uptime); dmesg -n 1; echo K3_DD 64 $a $b; dmesg -n 8')
TOP = r'echo K3_TOP $(cut -d" " -f1,2 /proc/uptime); top -b -n 1 -m 15 2>/dev/null | head -24'
# system_server must follow zygote (the original system_rescue.sh restarts the radio after 2 minutes without
# it). If it does not come within 240 s, the zygote threads and the recent framework log are recorded.
SYSTEM_SERVER = (
    r'n=0; until [ -n "$(pidof system_server)" ] || [ $n -ge 240 ]; do sleep 1; n=$((n+1)); done; '
    r'dmesg -n 1; echo K3_SS_WAIT $n $(cut -d" " -f1 /proc/uptime) $(pidof system_server); dmesg -n 8; '
    r'if [ -z "$(pidof system_server)" ]; then z=$(pidof zygote64); echo K3_ZDIAG begin $z; '
    r'for t in /proc/$z/task/*; do echo K3_ZT $(cut -d" " -f3 $t/stat) $(cut -d" " -f1 $t/syscall) '
    r'$(cat $t/wchan) $(cat $t/comm); done; '
    r'logcat -d -v threadtime --pid=$z | tail -150; logcat -d -v threadtime -b crash | tail -40; '
    r'timeout 60 debuggerd -b $z | head -250; echo K3_ZDIAG end; fi'
)
BOOTED = (r'until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 1; done; '
          r'dmesg -n 1; echo K3_BOOTDONE $(cut -d" " -f1 /proc/uptime) $(getprop sys.boot.reason); dmesg -n 8')
# reboot only sets sys.powerctl and returns: the shell must not take further probes before init stops it.
# The console tap types one probe ahead, so after a restart it pauses until the next kernel's banner
# (NEW_KERNEL): a probe typed into the old kernel's terminal would be lost or run during the shutdown.
REBOOT = r'sleep 5; echo K3_REBOOT $(cut -d" " -f1 /proc/uptime); reboot; sleep 3600'
NEW_KERNEL = Await('Booting Linux on physical CPU')
# DMA path of the eMMC model (dma-coherent under KVM): 64 MiB written, read back from the device after the
# page cache is dropped, and again after every guest restart; /system and /vendor are covered by dm-verity.
DMA_FILE = '/data/local/tmp/k3-dma.bin'
DMA_WRITE = (f'dd if=/dev/urandom of={DMA_FILE} bs=1048576 count=64 2>/dev/null; sync; '
             f'a=$(sha256sum {DMA_FILE} | cut -d" " -f1); echo 3 > /proc/sys/vm/drop_caches; '
             f'b=$(sha256sum {DMA_FILE} | cut -d" " -f1); dmesg -n 1; echo K3_DMA write $a $b; dmesg -n 8')
DMA_READ = (f'echo 3 > /proc/sys/vm/drop_caches; d=$(sha256sum {DMA_FILE} | cut -d" " -f1); '
            f'dmesg -n 1; echo K3_DMA reboot $d; dmesg -n 8')


def quiet(probe):
    """The probe's output part with the console kept free of kernel messages."""
    return QUIET + probe + LOUD


def commands(phase, reboots=0, final_reboot=False):
    """Console probes in order. p4 repeats boot_completed and framework probes after each of `reboots` guest
    restarts (the original 'reboot' command, PMIC watchdog of the ADI model); `final_reboot` restarts the guest
    once more at the end, which stops a --guest-reset stop run with a cleanly unmounted disk."""
    probes = [quiet(IRQ + '; sleep 3; ' + IRQ)]
    if phase != 'p1':
        probes += [quiet(ELF32), quiet('cat /proc/mounts | grep -E "dm-|mmcblk0"; ' + SERVICES),
                   quiet(TOP) + '; ' + EMMC_READ]
    if phase in ('p3', 'p4'):
        probes.append('until [ "$(getprop init.svc.surfaceflinger)" = running ]; do sleep 2; done; '
                      'sleep 5; ' + quiet(SERVICES + '; ' + BOOTANIM + '; ' + IRQ))
        probes.append('sleep 10; ' + quiet(SERVICES + '; ' + BOOTANIM + '; dumpsys SurfaceFlinger --list | head -25'))
        probes.append(SYSTEM_SERVER)
        probes.append(quiet(TOP))
    if phase == 'p4':
        for boot in range(reboots + 1):
            if boot:
                probes.append(quiet(IRQ + '; sleep 3; ' + IRQ))     # timer ticks of the new kernel
                probes.append(SYSTEM_SERVER)
            probes.append(BOOTED + '; ' + quiet(FRAMEWORK))
            if not boot:
                probes.append(quiet(HOMES))
            probes.append('sleep 10; ' + quiet(FRAMEWORK))
            if reboots:
                probes.append(DMA_READ if boot else DMA_WRITE)
            if boot < reboots or final_reboot:
                probes.append(REBOOT)
            if boot < reboots:
                probes.append(NEW_KERNEL)
    if phase != 'p1' and not final_reboot:
        probes.append(quiet(IRQ))                 # timer ticks of every vCPU over the whole probe sequence
        probes.append(FINISHED)
    return probes


def make_command(args, overlay):
    phase = args.phase
    seconds = args.seconds if args.seconds is not None else SECONDS[phase]
    kvm.require(10 <= seconds <= 14400, 'wall time outside 10..14400 s')
    screen = phase in ('p3', 'p4')
    final_reboot = bool(args.save_state)
    kvm.require(not args.reboots or phase == 'p4', '--reboots applies to p4')
    kvm.require(not args.save_state or args.guest_reset == 'stop',
                '--save-state needs --guest-reset stop: the disk is kept after the guest restarts cleanly')
    cmd = [sys.executable, '-B', str(ROOT / 'Emulation/stock.py'), '--profile', kvm.PROFILE,
           '--accel', 'kvm', '--host-cpus', args.host_cpus, '--qemu-stage', kvm.STAGE,
           '--mcu', 'firmware', '--smp', str(args.smp), '--mem', str(args.mem), '--from-state', args.state,
           '--run-overlay', overlay, '--seconds', str(seconds), '--display', 'dpu' if screen else 'none',
           '--dpu-refresh-hz', str(args.hz if screen else 0), '--watchdog-multiplier', str(args.watchdog),
           '--permctrl-multiplier', str(args.permission), '--kvm-bootanimation', args.bootanimation,
           '--kvm-guest-reset', args.guest_reset]
    kvm.require(args.guest_reset == 'reboot' or not args.reboots, 'guest restarts need --guest-reset reboot')
    for text in commands(phase, args.reboots, final_reboot):
        cmd.extend(['--console-await' if isinstance(text, Await) else '--console-cmd', str(text)])
    if phase != 'p1' and not final_reboot:
        cmd.extend(['--stop-marker', MARKER])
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
    # the 720x1280 panel is mounted turned (QF composes rotated, persist.sys.qf.sf.hwrotation=90)
    return {'valid': (w, h) in ((720, 1280), (1280, 720)) and len(rgb) == 3 * w * h,
            'width': w, 'height': h, 'sample_colours': len({rgb[i:i+3] for i in range(0, len(rgb), 291)})}


ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')     # the shell colours its prompt: ESC [ 0 m before output


def clean(console):
    """Console text without carriage returns and terminal control sequences."""
    return ANSI.sub('', console.replace('\r', ''))


BANNER = r'^[^\n]*?\[\s*0\.0+\]\s+(?:c\d+\s+)?Booting Linux on physical CPU'


def boot_parts(transcript):
    """The console transcript cut at every kernel start (the text before the first banner is dropped)."""
    return [part for part in re.split('(?=' + BANNER + ')', transcript, flags=re.M) if re.match(BANNER, part)]


def boot_table(transcript):
    """One entry per kernel start in the console transcript: entropy credit, CRNG, userdata check, zygote,
    system_server, boot_completed (guest uptime, s) and the restart that ended it."""
    rows = []
    for part in boot_parts(transcript):

        def stamp(pattern):
            match = re.search(r'^\[\s*(\d+\.\d+)\][^\n]*' + pattern, part, re.M)
            return float(match[1]) if match else None

        entropy = re.search(r'k706-entropy \(A10_EMU_KVM_GICV3, testbench\): ttyS4 (-?\d+) bytes, credited (\d+) bits, '
                            r'input pool (-?\d+) -> (-?\d+) bits(.*)$', part, re.M)
        userdata = re.findall(r'e2fsck: userdata: (clean|\d+/\d+ files)', part)
        done = re.findall(r'^K3_BOOTDONE ([\d.]+)', part, re.M)
        waited = re.findall(r'^K3_SS_WAIT (\d+) ([\d.]+) ?(\d*)\s*$', part, re.M)
        restart = re.findall(r"reboot: Restarting system(?: with command '([^']*)')?", part)
        rows.append({
            'entropy': {'bytes': int(entropy[1]), 'credited_bits': int(entropy[2]), 'pool_before': int(entropy[3]),
                        'pool_after': int(entropy[4]), 'failure': entropy[5].strip()} if entropy else None,
            'crng_init_s': stamp('random: crng init done'),
            'userdata_check': None if not userdata else 'clean' if userdata[-1] == 'clean' else 'full',
            'userdata_checked_s': stamp('e2fsck: userdata: '),
            'zygote_start_s': stamp("init: starting service 'zygote'"),
            'system_server_wait': {'polls': int(waited[0][0]), 'uptime_s': float(waited[0][1]),
                                   'pid': waited[0][2] or None} if waited else None,
            'boot_completed_s': float(done[0]) if done else None,
            'restart': (restart[-1] or 'reboot') if restart else None,
            'shutdown_command': (re.findall(r"Got shutdown_command '([^']*)'", part) or [None])[-1],
        })
    return rows


def evaluate(phase, smp, result, console, screens, plan=None):
    """Conservative evidence, not inference from process rc or the highest string seen."""
    plan = dict({'reboots': 0, 'final_reboot': False}, **(plan or {}))
    transcript = clean(console)
    log = transcript + '\n' + '\n'.join(result.get('dmesg', []))
    boots = boot_table(transcript)
    errors = []
    if result.get('error'):
        errors.append(str(result['error']))
    if result.get('nisv'):
        errors.append('KVM_EXIT_ARM_NISV')
    for line in (log + '\n' + result.get('stderr', '')).splitlines():
        if re.search(r'Kernel panic|Unhandled fault|Synchronous External Abort|Unable to handle kernel|'
                     r'SError Interrupt|rcu_sched detected stalls|KVM_EXIT_FAIL_ENTRY|Failed to put registers|'
                     r'KVM unable to emulate|timed out sending r/w cmd|^\s*Err:\s*[1-9]|Reboot failed|'
                     r'Unable to restart system|verity: .* block \d+ is corrupted|EXT4-fs error', line, re.I):
            errors.append(line[:220])
    if result.get('guest_stopped') and not plan['final_reboot']:
        errors.append(f'the guest restarted itself and stopped the run: {result["guest_stopped"]}')
    expected_boots = 1 + (plan['reboots'] if phase == 'p4' else 0)
    if len(boots) > expected_boots:
        errors.append(f'unexpected guest restart: {len(boots)} boots, expected {expected_boots}; restarts '
                      f'{[row["shutdown_command"] or row["restart"] for row in boots[:-1]]}')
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
        # k706-entropy credits 128 host random bytes at 4 bits each before init, at every kernel start
        'entropy credited': bool(boots) and all(
            row['entropy'] and row['entropy']['bytes'] == 128 and row['entropy']['credited_bits'] == 512
            and not row['entropy']['failure'] for row in boots),
        'CRNG ready before 30 s': bool(boots) and all(
            row['crng_init_s'] is not None and row['crng_init_s'] < 30 for row in boots),
    }
    if phase != 'p1':
        # interrupt counters start again at every kernel start: compare the samples of one boot only
        ticks = [samples for samples in (irq_samples(part, smp).get('27', []) for part in boot_parts(transcript))
                 if len(samples) > 1]
        checks.update({
            'SPRD console': 'ttyS1' in transcript,
            'eMMC read': 'mmcblk0: mmc0:' in log and 'mmcblk0: p1 ' in log,
            'SDHC INTID 42': any(sum(row) for row in irqs.get('42', [])),
            'timer INTID 27 on each vCPU': bool(ticks) and all(
                all(b > a for a, b in zip(samples[0], samples[-1])) for samples in ticks),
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
        checks['system_server after zygote'] = bool(boots) and boots[0]['system_server_wait'] is not None and bool(
            boots[0]['system_server_wait']['pid'])
    if phase == 'p4':
        reboots, final = plan['reboots'], plan['final_reboot']
        for key in ['SYSTEM_SERVER', 'SYSUI']:
            pids = re.findall(r'^K3_' + key + r' ([1-9]\d*)$', transcript, re.M)
            checks[key] = len(pids) >= 2 and pids[-1] == pids[-2]
        checks['sys.boot_completed'] = len(re.findall('^K3_BOOT 1$', transcript, re.M)) >= 2 * (reboots + 1)
        checks['boot_completed at each boot'] = len(boots) == reboots + 1 and all(
            row['boot_completed_s'] is not None for row in boots)
        if reboots or final:
            restarts = reboots + int(final)
            checks['guest restarts through the PMIC watchdog'] = (
                len(result.get('guest_resets', [])) == restarts
                and sum(row['restart'] is not None for row in boots) == restarts)
            checks['userdata clean after a guest restart'] = all(row['userdata_check'] == 'clean' for row in boots[1:])
        if reboots:
            written = re.findall(r'^K3_DMA write ([0-9a-f]{64}) ([0-9a-f]{64})\s*$', transcript, re.M)
            again = re.findall(r'^K3_DMA reboot ([0-9a-f]{64})\s*$', transcript, re.M)
            checks['eMMC DMA write, read-back and persistence'] = (
                len(written) == 1 and written[0][0] == written[0][1] and len(again) == reboots
                and all(digest == written[0][0] for digest in again))
        if final:
            checks['guest stopped itself'] = bool(result.get('guest_stopped'))
        # The last two HOME answers must name the same launcher, resumed and focused in the last framework probe.
        # The chooser (android/...ResolverActivity) and Settings' FallbackHome answer HOME too: neither is a launcher.
        homes = list(re.finditer(r'^K3_HOME ([\w.]+)/([.\w$]+)$', transcript, re.M))
        launcher = homes[-1][1] if homes and homes[-1][1] != 'android' and not homes[-1][2].endswith(
            'FallbackHome') else None
        after = transcript[homes[-1].end():] if homes else ''
        checks['foreground HOME candidate'] = (
            launcher is not None and len(homes) >= 2 and homes[-1].groups() == homes[-2].groups()
            and all(re.search(r'^[^\n]*' + label + r'[^\n]*\b' + re.escape(launcher) + '/', after, re.M)
                    for label in ('mResumedActivity', 'mCurrentFocus')))
        checks['DPU image candidate'] = any(shot['valid'] and shot['sample_colours'] > 1 for shot in screens.values())
    status = 'FAIL' if errors else 'PASS' if all(checks.values()) else 'INCOMPLETE'
    return {'phase': phase, 'status': status, 'checks': checks, 'errors': errors[:10], 'irqs': irqs,
            'arch_timer_mhz': timer[1] if timer else None, 'screens': screens, 'boots': boots, 'plan': plan,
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
    argv = ['taskset', '-c', args.host_cpus, str(QEMU), '-machine', 'k706,el3=off,' + kvm.MACHINE_OPTIONS,
            '-accel', kvm.ACCEL,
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
                tree = (folder / 'qom.txt').read_text(encoding='utf-8')
                kvm.require('(sprd-adi)' in tree and tree.count('(sprd-uart)') >= 3,
                            'ADI restart controller or entropy UART missing')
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
    threads = {}
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if not (proc / 'comm').read_text().startswith('qemu-k706'):
                continue
            for task in (proc / 'task').iterdir():
                fields = (task / 'stat').read_text().rsplit(')', 1)[1].split()
                call = (task / 'syscall').read_text().split()
                # utime + stime (clock ticks), the host CPU it last ran on, its state and the system call it is in
                # (29 with 0xae80 = KVM_RUN, 98 = futex, for instance the BQL; 'running' = in QEMU's own code)
                threads[task.name] = [(task / 'comm').read_text().strip(), int(fields[11]) + int(fields[12]),
                                      int(fields[36]), fields[0], ' '.join(call[:1] + call[2:3])]
        except OSError:
            continue
    return {
        'qemu_threads': threads,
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
                child.wait(timeout=2)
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
    plan = {'reboots': args.reboots, 'final_reboot': bool(args.save_state), 'guest_reset': args.guest_reset}
    report = evaluate(args.phase, args.smp, result, console, screens, plan)
    report.update(wall_s=wall, receipt=str(path), console=result.get('console_mirror'),
                  kvm_timing=result.get('kvm_timing'), saved_state=result.get('saved_state'),
                  nisv=result.get('nisv'), nisv_emulated=result.get('nisv_emulated'),
                  guest_resets=result.get('guest_resets'), guest_stopped=result.get('guest_stopped'),
                  stopped_on_marker=result.get('stopped_on_marker'), kvm_entropy=result.get('kvm_entropy'),
                  kvm_stats=result.get('kvm_stats'), kvm_stats_error=result.get('kvm_stats_error'),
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


def approved_state(name, entries):
    """The approved export, or a KVM disk kept by a passing p4 run whose guest restarted and stopped itself."""
    if name == kvm.STATE:
        return True
    return any(row.get('phase') == 'p4' and row.get('status') == 'PASS'
               and (row.get('saved_state') or {}).get('name') == name
               and (row.get('checks') or {}).get('guest stopped itself') for _, row in entries)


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
    parser.add_argument('--save-state', help='p4 with --guest-reset stop: KVM-only disk kept after the guest '
                                             'restarts itself (cleanly unmounted), not a RAM snapshot')
    parser.add_argument('--guest-reset', choices=('reboot', 'stop'), default='reboot',
                        help='a guest restart resets the machine (default) or stops the run')
    parser.add_argument('--reboots', type=int, default=0, choices=range(0, 6),
                        help='p4: restart the guest this many times after boot_completed and check every boot')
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
    kvm.require(approved_state(args.state, reports()), f'{args.state}: neither the approved export nor a disk kept '
                'by a passing p4 run with a clean guest restart')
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
