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
import signal
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Emulation import kvm_gicv3 as kvm, stock  # noqa: E402
from Emulation.console_tap import Await  # noqa: E402
from Scripts.known_digests import known  # noqa: E402

LOCAL = ROOT / 'Local'
LOGS = LOCAL / 'cm3588'
# The radio's own identity (Git-ignored; see kvm_gicv3.load_identity). Used when present unless --identity none.
IDENTITY = LOCAL / 'identity' / 'k706-identity.json'
BIN = LOCAL / 'k706-qemu' / kvm.STAGE
QEMU = BIN / 'qemu-k706-system-aarch64'
IMG = BIN / 'qemu-img'
# Host observation windows (maxima): p2..p4 end at MARKER once their last probe has run. From the approved
# disk the first boot checks userdata in full (it was not cleanly unmounted); a clean KVM disk does not.
SECONDS = {'p1': 60, 'p2': 600, 'p3': 1200, 'p4': 3000}
PREVIOUS = {'p1': 'preflight', 'p2': 'p1', 'p3': 'p2', 'p4': 'p3', 'watch': 'p4'}
# Manual session (watch), after a passing p4 with the same settings: the radio's screen and touch over the loopback
# VNC (Scripts/cm3588_viewer.py), only probes that report progress, nothing tapped. It ends with Ctrl+C,
# 'bash Scripts/cm3588.sh stop' (which creates WATCH_STOP) or after WATCH_SECONDS. It writes only its own new run
# overlay, as every run does: the next session starts again from the unchanged state.
WATCH_SECONDS = 14400
WATCH_STOP = LOGS / 'watch.stop'
# After its last probe a watch session keeps on the console only kernel messages up to KERN_WARNING (dmesg -n 5):
# the permissive SELinux audit records (KERN_NOTICE) would otherwise fill it at 15-45 KiB/s for hours. The kernel
# log buffer keeps every message.
WATCH_CONSOLE_LEVEL = 5
MARKER = 'K3_FINISHED'
FINISHED = 'echo "K3_FIN""ISHED"'      # the typed text never contains MARKER, only the output does
# Sequential console (stock.py --console-done): every typed probe ends by printing DONE, and the tap types the next
# one only after it. Typing ahead put the echo of the next probe inside the output of the running one.
DONE = 'K3_DONE'
DONE_SUFFIX = '; dmesg -n 1; echo; echo K3_D""ONE; dmesg -n 8'
WATCH_LAST_SUFFIX = DONE_SUFFIX.removesuffix('dmesg -n 8') + f'dmesg -n {WATCH_CONSOLE_LEVEL}'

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
    r'echo; echo K3_SERVICE $s $(getprop init.svc.$s); done; '
    r'echo; echo K3_PIDS $(pidof surfaceflinger) $(pidof zygote) $(pidof zygote64); '
    r'for p in $(pidof zygote zygote64); do echo; echo K3_ZYGOTE $(readlink /proc/$p/exe); done; '
    r'getprop | grep -E "init.svc.(vendor.audio|gocsdk)|ro.product.cpu.abilist"; '
    r'echo; echo K3_HEAP $(getprop ro.boot.ddrsize.range) $(getprop dalvik.vm.heapsize) $(getprop dalvik.vm.heapgrowthlimit)'
)
FRAMEWORK = (
    r'echo; echo K3_BOOT $(getprop sys.boot_completed); '
    r'echo; echo K3_SYSTEM_SERVER $(pidof system_server); echo; echo K3_SYSUI $(pidof com.android.systemui); '
    r'echo; echo K3_LAUNCHER $(getprop persist.sys.qf.launcher); '
    r'echo; echo K3_HOME $(cmd package resolve-activity --brief -a android.intent.action.MAIN '
    r'-c android.intent.category.HOME | tail -1); '
    r'dumpsys window displays | grep -E "mCurrentFocus|mFocusedApp"; '
    r'dumpsys activity activities | grep -m1 "mResumedActivity"; '
    r'dumpsys SurfaceFlinger --list | head -25; cat /proc/uptime'
)

BOOTANIM = r'echo; echo K3_BOOTANIM $(getprop init.svc.bootanim) nobootanimation=$(getprop debug.sf.nobootanimation)'
# (dalvik.vm.heapsize, dalvik.vm.heapgrowthlimit) that the original /vendor/etc/init/init_expand.rc sets for each
# ro.boot.ddrsize.range (kvm.ddr_bootargs).
ART_HEAPS = {'[0,512)': ('32m', ''), '[512,1024)': ('256m', '128m'), '[1024,2048)': ('256m', '128m'),
             '[2048,)': ('512m', '192m')}
# Which activities answer HOME, which one the package manager prefers and where a default would come from
# (preferred-apps files of the original partitions, QF properties); once per run, after boot_completed.
HOMES = (r'echo; echo K3_HOMES begin; cmd package query-activities --brief -a android.intent.action.MAIN '
         r'-c android.intent.category.HOME; ls /system/etc/preferred-apps /product/etc/preferred-apps '
         r'/vendor/etc/preferred-apps 2>&1; dumpsys package preferred-xml 2>&1 | head -40; '
         r'getprop | grep -iE "launcher|home|theme|qf.sf" | head -30; '
         r'logcat -d -v brief | grep -iE "ResolverActivity|preferred|launcher" | tail -30; echo; echo K3_HOMES end')
# Input as a person at the radio: QEMU's VNC pointer -> touch bridge (testbench UART) -> k706-touchd (uinput).
# Each probe announces that it waits (the typed text never contains the marker, only the output does);
# run_phase() then taps TAP on the launcher, later the back arrow of the status bar, through the loopback VNC.
TAP = (370, 594)        # 'Music' tile of the QF City launcher, 1280x720 display, first-run layout (p4 1797941865063200741)
RESUMED = 'dumpsys activity activities | grep -m1 mResumedActivity'
TOUCH = (r'L=$(getprop persist.sys.qf.launcher); E=; for d in /sys/class/input/event*; do '
         r'[ "$(cat $d/device/name)" = k706-testbench-touch ] && E=/dev/input/${d##*/}; done; dmesg -n 1; '
         r'echo; echo K3_TOUCH_""READY $(cut -d" " -f1 /proc/uptime) $E $(pidof k706-touchd); '
         r'timeout 20 getevent -lt -c 6 $E | sed "s/^/K3_GETEVENT /"; '
         r'n=0; while ' + RESUMED + r' | grep -q " $L/" && [ $n -lt 30 ]; do sleep 1; n=$((n+1)); done; '
         r'echo; echo K3_TOUCHED $n $(' + RESUMED + r' | grep -o "u0 [^ ]*" | cut -d" " -f2); '
         r'dumpsys input > /data/local/tmp/k706-input.txt; '
         r'sync; awk "/RecentQueue/{n=12; next} n-->0" /data/local/tmp/k706-input.txt | grep MotionEvent | '
         r'cut -c1-300 | sed "s/^ */K3_RECENT /"; '
         r'grep -E "InputFilterEnabled|DispatchEnabled|DispatchFrozen|FocusedWindow|RecentQueue" '
         r'/data/local/tmp/k706-input.txt | head -8 | sed "s/^ */K3_DISPATCH /"; '
         r'grep -h "^ *3:" /proc/tty/driver/* | sed "s/^/K3_TTY /"; dmesg -n 8')
# The radio has no HOME or BACK key here: the vendor Generic.kl maps HOME and BACK to 604 and 606 and comments
# out 172 and 158. The way back is the back arrow of the QF status bar, tapped like the tile.
BACK_ARROW = (1232, 32)
BACKTAP = (r'L=$(getprop persist.sys.qf.launcher); dmesg -n 1; echo; echo K3_BACK_""READY $(cut -d" " -f1 /proc/uptime); '
           r'n=0; until ' + RESUMED + r' | grep -q " $L/" || [ $n -ge 30 ]; do sleep 1; n=$((n+1)); done; '
           r'echo; echo K3_BACKED $n $(' + RESUMED + r' | grep -o "u0 [^ ]*" | cut -d" " -f2); '
           r'grep -h "^ *3:" /proc/tty/driver/* | sed "s/^/K3_TTY /"; dmesg -n 8')
INPUT_MARKERS = ('K3_TOUCH_READY', 'K3_BACK_READY')
# ro.serialno and ro.qf.cpu.id as sha256 prefixes of the getprop output, never the values themselves.
IDENTITY_PROBE = (r'echo; echo K3_IDENTITY $(getprop ro.serialno | sha256sum | cut -c1-16) '
                  r'$(getprop ro.qf.cpu.id | sha256sum | cut -c1-16)')
# Guest uptime at which the QF launcher is the resumed activity (polled each second, up to 240 s after boot_completed).
LAUNCHED = (r'L=$(getprop persist.sys.qf.launcher); n=0; until ' + RESUMED + r' | grep -q " $L/" || [ $n -ge 240 ]; '
            r'do sleep 1; n=$((n+1)); done; dmesg -n 1; echo; echo K3_LAUNCHED $n $(cut -d" " -f1 /proc/uptime); dmesg -n 8')
# Raw eMMC read rate (userdata partition, page cache dropped) and the busiest guest processes.
EMMC_READ = (r'echo 3 > /proc/sys/vm/drop_caches; a=$(cut -d" " -f1 /proc/uptime); '
             r'dd if=/dev/block/mmcblk0p46 of=/dev/null bs=1048576 count=64 2>/dev/null; '
             r'b=$(cut -d" " -f1 /proc/uptime); dmesg -n 1; echo; echo K3_DD 64 $a $b; dmesg -n 8')
TOP = r'echo; echo K3_TOP $(cut -d" " -f1,2 /proc/uptime); top -b -n 1 -m 15 2>/dev/null | head -24'
# system_server must follow zygote (the original system_rescue.sh restarts the radio after 2 minutes without
# it). If it does not come within 240 s, the zygote threads and the recent framework log are recorded.
SYSTEM_SERVER = (
    r'n=0; until [ -n "$(pidof system_server)" ] || [ $n -ge 240 ]; do sleep 1; n=$((n+1)); done; '
    r'dmesg -n 1; echo; echo K3_SS_WAIT $n $(cut -d" " -f1 /proc/uptime) $(pidof system_server); dmesg -n 8; '
    r'if [ -z "$(pidof system_server)" ]; then z=$(pidof zygote64); echo; echo K3_ZDIAG begin $z; '
    r'for t in /proc/$z/task/*; do echo; echo K3_ZT $(cut -d" " -f3 $t/stat) $(cut -d" " -f1 $t/syscall) '
    r'$(cat $t/wchan) $(cat $t/comm); done; '
    r'logcat -d -v threadtime --pid=$z | tail -150; logcat -d -v threadtime -b crash | tail -40; '
    r'timeout 60 debuggerd -b $z | head -250; echo; echo K3_ZDIAG end; fi'
)
BOOTED = (r'until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 1; done; '
          r'dmesg -n 1; echo; echo K3_BOOTDONE $(cut -d" " -f1 /proc/uptime) $(getprop sys.boot.reason); dmesg -n 8')
# reboot only sets sys.powerctl and returns: the shell must not take further probes before init stops it.
# The console tap types one probe ahead, so after a restart it pauses until the next kernel's banner
# (NEW_KERNEL): a probe typed into the old kernel's terminal would be lost or run during the shutdown.
REBOOT = r'sleep 5; echo; echo K3_REBOOT $(cut -d" " -f1 /proc/uptime); reboot; sleep 3600'
NEW_KERNEL = Await('Booting Linux on physical CPU')
# DMA path of the eMMC model (dma-coherent under KVM): 64 MiB written, read back from the device after the
# page cache is dropped, and again after every guest restart; /system and /vendor are covered by dm-verity.
DMA_FILE = '/data/local/tmp/k3-dma.bin'
DMA_WRITE = (f'dd if=/dev/urandom of={DMA_FILE} bs=1048576 count=64 2>/dev/null; sync; '
             f'a=$(sha256sum {DMA_FILE} | cut -d" " -f1); echo 3 > /proc/sys/vm/drop_caches; '
             f'b=$(sha256sum {DMA_FILE} | cut -d" " -f1); dmesg -n 1; echo; echo K3_DMA write $a $b; dmesg -n 8')
DMA_READ = (f'echo 3 > /proc/sys/vm/drop_caches; d=$(sha256sum {DMA_FILE} | cut -d" " -f1); '
            f'dmesg -n 1; echo; echo K3_DMA reboot $d; dmesg -n 8')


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
            probes.append(BOOTED + '; ' + LAUNCHED + '; ' + quiet(FRAMEWORK))
            if not boot:
                probes.append(quiet(HOMES))
                probes.append(quiet(IDENTITY_PROBE))
            probes.append('sleep 10; ' + quiet(FRAMEWORK))
            if reboots:
                probes.append(DMA_READ if boot else DMA_WRITE)
            if boot < reboots or final_reboot:
                probes.append(REBOOT)
            if boot < reboots:
                probes.append(NEW_KERNEL)
        if not final_reboot:
            probes += [TOUCH, BACKTAP]
    if phase != 'p1' and not final_reboot:
        probes.append(quiet(IRQ))                 # timer ticks of every vCPU over the whole probe sequence
        probes.append(FINISHED)
    return probes


def watch_commands(identity=False):
    """watch: boot_completed, the launcher in front and, with the radio identity, its digests; nothing more."""
    probes = [BOOTED + '; ' + LAUNCHED + '; ' + quiet(FRAMEWORK)]
    if identity:
        probes.append(quiet(IDENTITY_PROBE))
    return probes


def make_command(args, overlay):
    phase = args.phase
    watch = phase == 'watch'
    seconds = args.seconds if args.seconds is not None else WATCH_SECONDS if watch else SECONDS[phase]
    kvm.require(10 <= seconds <= 14400, 'wall time outside 10..14400 s')
    screen = phase in ('p3', 'p4', 'watch')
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
    probes = watch_commands(bool(identity_file(args))) if watch else commands(phase, args.reboots, final_reboot)
    for index, text in enumerate(probes):
        if isinstance(text, Await):
            cmd.extend(['--console-await', str(text)])
        else:
            last = watch and index == len(probes) - 1
            cmd.extend(['--console-cmd', text + (WATCH_LAST_SUFFIX if last else DONE_SUFFIX)])
    cmd.extend(['--console-done', DONE])
    if watch:
        cmd.extend(['--stop-file', str(WATCH_STOP)])
    elif phase != 'p1' and not final_reboot:
        cmd.extend(['--stop-marker', MARKER])
    if screen and not watch:
        for instant in sorted({seconds // 3, seconds // 2, max(1, seconds - 10)}):
            cmd.extend(['--screendump-at', str(instant)])
    if screen:
        cmd.extend(['--vnc', f'127.0.0.1:{args.vnc_display}'])     # loopback only: Scripts/cm3588_viewer.py
    if identity_file(args):
        cmd.extend(['--kvm-identity', str(identity_file(args))])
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
    info = {'valid': (w, h) in ((720, 1280), (1280, 720)) and len(rgb) == 3 * w * h,
            'width': w, 'height': h, 'sample_colours': len({rgb[i:i+3] for i in range(0, len(rgb), 291)})}
    if info['valid'] and (w, h) == (1280, 720):
        # share of near-white pixels where QF_Authorize draws its activation overlay (x 20-280, y 20-400 of the
        # 1280x720 display): 0.67 with the overlay over the launcher, 0.0 without (p4 1797946022751410871)
        white = total = 0
        for y in range(20, 400, 4):
            row = rgb[3 * (y * w + 20):3 * (y * w + 280)]
            for x in range(0, len(row), 12):
                total += 1
                white += row[x] > 235 and row[x + 1] > 235 and row[x + 2] > 235
        info['overlay_area_white'] = round(white / total, 3)
    return info


ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')     # the shell colours its prompt: ESC [ 0 m before output


def clean(console):
    """Console text without carriage returns and terminal control sequences."""
    return ANSI.sub('', console.replace('\r', ''))


BANNER = r'^[^\n]*?\[\s*0\.0+\]\s+(?:c\d+\s+)?Booting Linux on physical CPU'
FAILURE = re.compile(r'Kernel panic|Unhandled fault|Synchronous External Abort|Unable to handle kernel|'
                     r'SError Interrupt|rcu_sched detected stalls|KVM_EXIT_FAIL_ENTRY|Failed to put registers|'
                     r'KVM unable to emulate|timed out sending r/w cmd|^\s*Err:\s*[1-9]|Reboot failed|'
                     r'Unable to restart system|verity: .* block \d+ is corrupted|EXT4-fs error', re.I)


def failure_lines(result, log):
    """Run errors and the kernel or console lines that mean a failure, whatever the phase."""
    errors = []
    if result.get('error'):
        errors.append(str(result['error']))
    if result.get('nisv'):
        errors.append('KVM_EXIT_ARM_NISV')
    for line in (log + '\n' + result.get('stderr', '')).splitlines():
        if FAILURE.search(line):
            errors.append(line[:220])
    return errors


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
        launched = re.findall(r'^K3_LAUNCHED (\d+) ([\d.]+)\s*$', part, re.M)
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
            'launcher_s': float(launched[0][1]) if launched and int(launched[0][0]) < 240 else None,
            'restart': (restart[-1] or 'reboot') if restart else None,
            'shutdown_command': (re.findall(r"Got shutdown_command '([^']*)'", part) or [None])[-1],
        })
    return rows


def evaluate(phase, smp, result, console, screens, plan=None, identity=None):
    """Conservative evidence, not inference from process rc or the highest string seen. `identity`: expected
    getprop digests (kvm.identity_digests) when the radio identity was applied; they are not kept in the report."""
    plan = dict({'reboots': 0, 'final_reboot': False}, **(plan or {}))
    transcript = clean(console)
    log = transcript + '\n' + '\n'.join(result.get('dmesg', []))
    boots = boot_table(transcript)
    errors = failure_lines(result, log)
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
        'original Image': result.get('inputs', {}).get('Image') == known('boot/Image'),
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
        heaps = [tuple(row) for row in re.findall(r'^K3_HEAP (\S*) (\S*) (\S*)\s*$', transcript, re.M)]
        window = kvm.ddr_bootargs(plan.get('memory_mib') or kvm.RAM_MIB)[1].split('=', 1)[1]
        expected_heap = (window, *ART_HEAPS[window])
        checks.update({
            'SPRD console': 'ttyS1' in transcript,
            'eMMC read': 'mmcblk0: mmc0:' in log and 'mmcblk0: p1 ' in log,
            'SDHC INTID 42': any(sum(row) for row in irqs.get('42', [])),
            'timer INTID 27 on each vCPU': bool(ticks) and all(
                all(b > a for a, b in zip(samples[0], samples[-1])) for samples in ticks),
            'IPI': smp == 1 or bool(re.search(r'^\s*IPI\d+:\s+(?:0\s+)*[1-9]', transcript, re.M)),
            'logical partitions': all(f'Created logical partition {p} ' in log for p in ['system', 'vendor', 'product']),
            'init': all(t in log for t in ('init first stage started', "Switching root to '/system'", 'init second stage started')),
            'guest ELF32': bool(re.search(r'^K3_ELF32 0 ' + known('/system/bin/dhcpcd') + r'\s*$', transcript, re.M))
            and bool(re.search(r'^dhcpcd 5\.5\.6\b', transcript, re.M)),
            # init_expand.rc sizes the ART heap from the bootloader's DDR range (16 MiB default without it)
            'ART heap from the DDR size': bool(heaps) and all(heap == expected_heap for heap in heaps),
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
        checks['QF launcher at each boot'] = len(boots) == reboots + 1 and all(
            row['launcher_s'] is not None for row in boots)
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
        # QF starts the launcher named by persist.sys.qf.launcher; its PackageManager answers a generic HOME query
        # with the chooser or Settings' FallbackHome, neither of which is a launcher. The last framework probe must
        # show the launcher resumed and focused.
        named = list(re.finditer(r'^K3_LAUNCHER ?([\w.]*)\s*$', transcript, re.M))
        after = transcript[named[-1].end():] if named else ''
        homes = re.findall(r'^K3_HOME ([\w.]+)/([.\w$]+)$', after, re.M)
        launcher = named[-1][1] if named and named[-1][1] else homes[0][0] if homes and homes[0][0] != 'android' \
            and not homes[0][1].endswith('FallbackHome') else None
        checks['launcher in front'] = launcher is not None and all(
            re.search(r'^[^\n]*' + label + r'[^\n]*\b' + re.escape(launcher) + '/', after, re.M)
            for label in ('mResumedActivity', 'mCurrentFocus'))
        if not final:
            # a tap on the launcher (VNC pointer -> touch bridge -> k706-touchd) starts another activity, delivered
            # at the tapped display position; the HOME key brings the launcher back
            tap = plan.get('tap') or TAP
            touched = re.findall(r'^K3_TOUCHED (\d+) (\S*)\s*$', transcript, re.M)
            backed = re.findall(r'^K3_BACKED (\d+) (\S*)\s*$', transcript, re.M)
            # position: the evdev contact of k706-testbench-touch (getevent); the user build's dispatcher prints
            # its recent MotionEvents without coordinates, so it only shows that they were dispatched
            axes = {}
            for axis, value in re.findall(r'^K3_GETEVENT .*?ABS_MT_POSITION_([XY])\s+([0-9a-f]{8})\b', transcript, re.M):
                axes.setdefault(axis, int(value, 16))
            dispatched = len(re.findall(r'^K3_RECENT MotionEvent\b', transcript, re.M))
            checks['tap on the launcher starts an activity'] = (
                launcher is not None and len(touched) == 1 and int(touched[0][0]) < 30
                and bool(touched[0][1]) and not touched[0][1].startswith(launcher + '/')
                and abs(axes.get('X', -99) - tap[0]) <= 2 and abs(axes.get('Y', -99) - tap[1]) <= 2
                and dispatched >= 2)
            checks['back arrow returns to the launcher'] = (
                launcher is not None and len(backed) == 1 and int(backed[0][0]) < 30
                and backed[0][1].startswith(launcher + '/'))
        checks['DPU image candidate'] = any(shot['valid'] and shot['sample_colours'] > 1 for shot in screens.values())
        if identity:
            seen = re.findall(r'^K3_IDENTITY ([0-9a-f]{16}) ([0-9a-f]{16})\s*$', transcript, re.M)
            checks['radio identity: ro.serialno'] = bool(seen) and all(s == identity['ro.serialno'] for s, _ in seen)
            checks['radio identity: ro.qf.cpu.id'] = bool(seen) and all(c == identity['ro.qf.cpu.id'] for _, c in seen)
            final = screens.get('screen.ppm') or {}
            checks['QF activation overlay absent'] = final.get('overlay_area_white') is not None and \
                final['overlay_area_white'] < 0.2
    status = 'FAIL' if errors else 'PASS' if all(checks.values()) else 'INCOMPLETE'
    return {'phase': phase, 'status': status, 'checks': checks, 'errors': errors[:10], 'irqs': irqs,
            'arch_timer_mhz': timer[1] if timer else None, 'screens': screens, 'boots': boots, 'plan': plan,
            'visible_interactive_launcher': 'NOT VERIFIED: inspect frames and test live input separately'}


def watch_report(result, console, screens, identity=None):
    """A manual session is observed, never judged PASS: DONE without a failure line, else FAIL. It keeps the boots
    seen, how the session ended and, with the radio identity, whether the guest reported it (digests compared, not
    kept) and the overlay area of the last scan-out."""
    transcript = clean(console)
    errors = failure_lines(result, transcript + '\n' + '\n'.join(result.get('dmesg', [])))
    seen = re.findall(r'^K3_IDENTITY ([0-9a-f]{16}) ([0-9a-f]{16})\s*$', transcript, re.M)
    final = screens.get('screen.ppm') or {}
    ended = ('stop request' if result.get('stopped_on_request') else 'guest restart (--guest-reset stop)'
             if result.get('guest_stopped') else 'error' if result.get('error') else 'time limit')
    # identity_reported: None when not applied or not printed yet (the session ended before boot_completed)
    return {'phase': 'watch', 'status': 'FAIL' if errors else 'DONE', 'errors': errors[:10], 'ended_by': ended,
            'boots': boot_table(transcript), 'screens': screens,
            'identity_reported': None if identity is None or not seen else all(
                serial == identity['ro.serialno'] and cpu == identity['ro.qf.cpu.id'] for serial, cpu in seen),
            'overlay_area_white': final.get('overlay_area_white')}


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


def vnc_input(port, events, host='127.0.0.1'):
    """Pointer and key events through QEMU's loopback VNC server (RFB 3.8, security None, shared session).
    events: ('pointer', x, y, buttons), ('key', keysym, down) or ('pause', seconds). Returns the console size."""
    import socket
    import struct
    with socket.create_connection((host, port), timeout=5) as link:
        def read(count):
            data = b''
            while len(data) < count:
                chunk = link.recv(count - len(data))
                if not chunk:
                    raise ConnectionError('the VNC server closed the connection')
                data += chunk
            return data

        kvm.require(read(12).startswith(b'RFB 003.'), 'not an RFB server')
        link.sendall(b'RFB 003.008\n')
        kvm.require(1 in read(read(1)[0]), 'VNC server without security type None')
        link.sendall(b'\x01')
        kvm.require(struct.unpack('>I', read(4))[0] == 0, 'VNC security handshake failed')
        link.sendall(b'\x01')                                       # ClientInit: shared with the viewer
        width, height = struct.unpack('>HH', read(4))
        read(16)
        read(struct.unpack('>I', read(4))[0])
        # SetEncodings (Raw): QEMU decides absolute or relative pointer mode only when it receives one; without it
        # the positions become relative motion, which the touch bridge ignores (the tap lands at 0,0).
        link.sendall(struct.pack('>BxHi', 2, 1, 0))
        for kind, *values in events:
            if kind == 'pointer':
                x, y, buttons = values
                kvm.require(0 <= x < width and 0 <= y < height, f'({x}, {y}) outside the {width}x{height} console')
                link.sendall(struct.pack('>BBHH', 5, buttons, x, y))
            elif kind == 'key':
                keysym, down = values
                link.sendall(struct.pack('>BBxxI', 4, int(down), keysym))
            else:
                time.sleep(values[0])
        time.sleep(0.3)                                             # let QEMU take the events before closing
        return width, height


class GuestInput:
    """p4: the tile and the back arrow, each tapped once the guest probe announces it waits for it (console mirror)."""

    def __init__(self, mirror, port, tap, back=BACK_ARROW):
        self.mirror, self.port = Path(mirror), port
        self.offset, self.text = 0, ''
        self.pending = list(zip(INPUT_MARKERS, (tap, back)))
        self.actions = []

    def poll(self, elapsed):
        if not self.pending or not self.mirror.is_file():
            return
        with self.mirror.open('rb') as handle:
            handle.seek(self.offset)
            data = handle.read()
        self.offset += len(data)
        self.text = (self.text + clean(data.decode('utf-8', 'replace')))[-65536:]
        marker, (x, y) = self.pending[0]
        found = re.search(r'^' + marker + r' ', self.text, re.M)
        if not found:
            return
        self.pending.pop(0)
        self.text = self.text[found.end():]
        # 1.5 s: the probe's getevent is reading the touch device by then
        events = [('pause', 1.5), ('pointer', x, y, 0), ('pointer', x, y, 1), ('pause', 0.08), ('pointer', x, y, 0)]
        record = {'marker': marker, 'tap': [x, y], 't': round(elapsed, 1)}
        try:
            record['console'] = vnc_input(self.port, events)
        except (OSError, ValueError) as exc:
            record['error'] = repr(exc)
        self.actions.append(record)


def run_phase(args, folder):
    stem = 'kvm3-' + folder.name
    watch = args.phase == 'watch'
    if watch:
        WATCH_STOP.unlink(missing_ok=True)                      # a stop left from an earlier session
    cmd = make_command(args, stem + '.qcow2')
    plan = {'reboots': args.reboots, 'final_reboot': bool(args.save_state), 'guest_reset': args.guest_reset,
            'memory_mib': args.mem}
    guest_input = None
    if args.phase == 'p4' and not plan['final_reboot']:
        plan['tap'] = args.tap
        guest_input = GuestInput(stock.K706_RUNS / (stem + '.console.log'), 5900 + args.vnc_display, args.tap)
    started = time.monotonic()
    previous = {}
    if watch:
        # Ctrl+C, the end of the terminal or a kill end the session as 'cm3588.sh stop' does: the launcher stops
        # the guest and writes its receipt. It runs in a session of its own, so the terminal's signal reaches
        # only this process.
        print(f'watch: VNC 127.0.0.1:{5900 + args.vnc_display} (python3 Scripts/cm3588_viewer.py --launch); '
              f'Ctrl+C or "bash Scripts/cm3588.sh stop" ends the session', flush=True)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[number] = signal.signal(number, lambda *_: WATCH_STOP.touch())
    with (folder / 'launch.log').open('wb') as log, (folder / 'host.jsonl').open('w') as host:
        # Separate process: QEMU is pinned before it initializes any vCPU. MCU relay and logger are not pinned.
        child = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=watch)
        try:
            sampled = 0.0
            while child.poll() is None:
                now = time.monotonic()
                if now - sampled >= 2:
                    print(json.dumps(sample_host()), file=host, flush=True)
                    sampled = now
                if guest_input:
                    guest_input.poll(now - started)
                try:
                    child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
            if watch:
                WATCH_STOP.unlink(missing_ok=True)              # the request has been answered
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
    identity = kvm.load_identity(identity_file(args)) if identity_file(args) else None
    digests = kvm.identity_digests(identity) if identity else None
    if watch:
        report = watch_report(result, console, screens, digests)
    else:
        report = evaluate(args.phase, args.smp, result, console, screens, plan, digests)
    report['identity'] = result.get('kvm_identity')        # fingerprint and what was set, never the values
    if guest_input:
        report['guest_input'] = guest_input.actions
    report.update(wall_s=wall, receipt=str(path), console=result.get('console_mirror'),
                  kvm_timing=result.get('kvm_timing'), saved_state=result.get('saved_state'),
                  nisv=result.get('nisv'), nisv_emulated=result.get('nisv_emulated'),
                  guest_resets=result.get('guest_resets'), guest_stopped=result.get('guest_stopped'),
                  stopped_on_marker=result.get('stopped_on_marker'),
                  stopped_on_request=result.get('stopped_on_request'), kvm_entropy=result.get('kvm_entropy'),
                  kvm_stats=result.get('kvm_stats'), kvm_stats_error=result.get('kvm_stats_error'),
                  last_guest_sample=result.get('samples', [])[-1:])
    return report


def parameters(args):
    return {'host_cpus': args.host_cpus, 'smp': args.smp, 'memory_mib': args.mem, 'dpu_hz': args.hz,
            'state': args.state, 'watchdog': args.watchdog, 'permission': args.permission,
            'bootanimation': args.bootanimation,
            'identity': kvm.load_identity(identity_file(args))['file_sha256'][:16] if identity_file(args) else None,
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


# Files that cannot change a run: documentation, the read-only viewer (and its tests) and the wrapper that starts
# watch for a person at the monitor (its settings are still checked against the p4 below).
OUTSIDE_THE_RUN = re.compile(r'Documentation/.+|[^/]+\.md|Scripts/cm3588_viewer\.py|Tests/cm3588_viewer\.py|'
                             r'Scripts/radio\.sh')


def changed_files(commit, head):
    """Paths that differ between two commits, or None when Git cannot compare them."""
    done = subprocess.run(['git', '-C', str(ROOT), 'diff', '--name-only', '-z', commit, head, '--'],
                          capture_output=True, text=True)
    return [name for name in done.stdout.split('\0') if name] if done.returncode == 0 else None


def watch_gate(entries, settings):
    """watch: a passing p4 chain with these settings, on this commit or on one that differs from it only in files
    outside the run (OUTSIDE_THE_RUN: a commit that records results or changes the viewer does not ask for the
    chain again)."""
    entries = list(entries)
    commits = {(row.get('parameters') or {}).get('commit') for _, row in entries} - {None}
    for commit in sorted(commits):
        if commit != settings['commit']:
            changed = changed_files(commit, settings['commit'])
            if changed is None or not all(OUTSIDE_THE_RUN.fullmatch(name) for name in changed):
                continue
        if previous_ok(entries, dict(settings, commit=commit), 'watch'):
            return True
    return False


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['verify', 'preflight', *SECONDS, 'watch', 'report'])
    parser.add_argument('--bundle', type=Path, default=ROOT, help='verify only: portable export root')
    parser.add_argument('--host-cpus', default=kvm.MASK)
    parser.add_argument('--smp', type=int, default=kvm.SMP)
    parser.add_argument('--mem', type=int, default=kvm.RAM_MIB)
    parser.add_argument('--hz', type=int, default=kvm.DPU_HZ)
    parser.add_argument('--attempts', type=int, default=10, choices=range(1, 21))
    parser.add_argument('--state', default=kvm.STATE)
    parser.add_argument('--seconds', type=int, help='host observation window, not an Android timeout '
                                                    f'(watch: the session ends after it, default {WATCH_SECONDS})')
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
    parser.add_argument('--identity', choices=('auto', 'none'), default='auto',
                        help='auto: apply the radio identity of Local/identity/k706-identity.json when present '
                             '(androidboot.serialno, DT serial-number); none: the anonymous VM')
    parser.add_argument('--tap', type=tap_position, default=TAP,
                        help='p4: X,Y on the 1280x720 display tapped on the launcher (default: Music tile)')
    return parser.parse_args(argv)


def identity_file(args):
    """The local identity file when it is to be used (--identity auto and present), else None."""
    return IDENTITY if getattr(args, 'identity', 'none') == 'auto' and IDENTITY.is_file() else None


def tap_position(text):
    x, y = (int(value) for value in text.split(','))
    if not (0 <= x < 1280 and 0 <= y < 720):
        raise argparse.ArgumentTypeError('X,Y on the 1280x720 display')
    return x, y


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
    if args.phase == 'watch':
        kvm.require(watch_gate(reports(), settings), 'watch: first pass p4 with the same settings, on this commit '
                    'or one that differs from it only in documentation or the viewer')
    elif args.phase != 'preflight':
        kvm.require(previous_ok(reports(), settings, args.phase), f'first pass {PREVIOUS[args.phase]} with matching settings')
    try:
        report = preflight(args, folder) if args.phase == 'preflight' else run_phase(args, folder)
    except Exception as exc:
        report = {'phase': args.phase, 'status': 'FAIL', 'errors': [str(exc)]}
    report['parameters'] = settings
    (folder / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    shown = ('phase', 'status', 'errors', 'ended_by', 'boots', 'identity_reported', 'overlay_area_white', 'receipt',
             'console') if args.phase == 'watch' else ('phase', 'status', 'checks', 'errors', 'receipt', 'console',
                                                       'nisv', 'visible_interactive_launcher')
    print(json.dumps({name: report.get(name) for name in shown}, indent=2))
    return 0 if report['status'] in ('PASS', 'DONE') else 1


if __name__ == '__main__':
    raise SystemExit(main())
