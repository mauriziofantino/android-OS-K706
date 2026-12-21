"""Reproducible K706 testbench benchmark across hosts and accelerators (K706 NEXT).

Same inputs everywhere: a saved device state (verified by SHA-256 with every layer below it), the same machine
size (-smp/-m), the same QF05 firmware relay and the same console script. Only the host and the accelerator
change: Windows x86-64 TCG, macOS ARM64 TCG or HVF, Linux ARM64 KVM (Documentation/MACOS_ARM64.md).

Measured inside the guest (/proc/uptime, 10 ms resolution, written to /data/local/tmp/k706-bench.txt):
  cpu-md5-32MiB   dd 32 MiB from /dev/zero through md5sum (integer CPU, memory)
  cpu-shell-20k   20,000 iterations of a shell arithmetic loop (interpreter, syscalls for none)
  emmc-read-4k    256 reads of 4 KiB at spread offsets of /dev/block/mmcblk0 (SDHC r11p1 model: MMIO, DMA, IRQ)
  emmc-read-16M   one 16 MiB sequential read (throughput of the eMMC model)
  boot milestones init second stage and zygote (kernel log), boot_progress_* events and sys.boot_completed
  framework       service list, dumpsys activity, am start -W of the home activity (after boot completion)
On the host: wall time of the run, CPU time of the QEMU process, receipt token.

usage:
  py -3.11 -B Emulation/bench.py run --state NAME [--accel tcg|hvf|kvm] [--seconds 9000] [--smp 4] [--mem 2048]
                                     [--qemu-stage bin] [--label TEXT]
  py -3.11 -B Emulation/bench.py report [TOKEN ...]          (default: every bench receipt in Local/S3.zip)
"""
import argparse
import json
import platform
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
LOCAL = DEV / 'Local'
VAULT = LOCAL / 'S3.zip'
OUT = LOCAL / 'k706-qemu' / 'bench'
DONE_MARKER = 'K706-BENCH-DONE-42'                  # the shell prints it for "echo K706-BENCH-DONE-$((40+2))"
FILE = '/data/local/tmp/k706-bench.txt'

TIMER = ('tm() { a=$(cut -d\' \' -f1 /proc/uptime); eval "$2" > /dev/null 2>&1; b=$(cut -d\' \' -f1 /proc/uptime); '
         f'echo "K706-BENCH $1 $a $b" >> {FILE}; }}')
MARK = f'bm() {{ echo "K706-BENCH $1 $(cut -d\' \' -f1 /proc/uptime) $2" >> {FILE}; }}'
HELPERS = ('e4() { i=0; while [ $i -lt 256 ]; do dd if=/dev/block/mmcblk0 of=/dev/null bs=4096 count=1 '
           'skip=$((i * 7919 + 100000)) 2>/dev/null; i=$((i+1)); done; }; '
           'sl() { i=0; while [ $i -lt 20000 ]; do i=$((i+1)); done; }')
COMMANDS = [
    f'rm -f /data/local/tmp/k706-*; logcat -v threadtime -b main,system,events,crash '
    f'-f /data/local/tmp/k706-logcat.txt -r 4096 -n 8 &',
    TIMER,
    MARK,
    HELPERS,
    'bm console-ready "ssn=$(getprop sys.system_server.start_count)"; '
    'tm cpu-md5-32MiB "dd if=/dev/zero bs=1048576 count=32 | md5sum"; '
    'tm cpu-shell-20k sl; '
    'tm emmc-read-4k e4; '
    'tm emmc-read-16M "dd if=/dev/block/mmcblk0 of=/dev/null bs=1048576 count=16 skip=2048"; sync',
    # AArch32 at EL0 (KNOWN_ISSUES 64): a harmless 32-bit program of the original firmware, the kernel's view of
    # the CPU, and the state of the boot-started 32-bit services; under HVF on Apple Silicon the exec fails
    'o=$(/system/bin/dhcpcd --version 2>&1); r=$?; bm aarch32-exec "rc=$r out=$(echo $o | head -c 40 | tr \' \' _)"; '
    'bm aarch32-kernel "el0_32=$(dmesg | grep -c \'32-bit EL0 Support\') arch=$(grep -m1 \'CPU architecture\' /proc/cpuinfo | tr -d \' \')"; sync',
    'n=0; while [ "$(getprop sys.boot_completed)" != "1" ] && [ $n -lt 900 ]; do sleep 10; n=$((n+1)); done; '
    'bm boot-completed "bc=$(getprop sys.boot_completed) ssn=$(getprop sys.system_server.start_count)"; '
    'bm services32 "zygote_secondary=$(getprop init.svc.zygote_secondary) audio=$(getprop init.svc.vendor.audio-hal-2-0) '
    'media=$(getprop init.svc.media) camera=$(getprop init.svc.cameraserver) gocsdk=$(getprop init.svc.gocsdk_zj) '
    'wcnd=$(getprop init.svc.vendor.wcnd)"; sync',
    'if [ "$(getprop sys.boot_completed)" = "1" ]; then sleep 60; tm framework-service-list "service list"; '
    'tm framework-dumpsys-activity "dumpsys activity activities"; '
    'a=$(cut -d\' \' -f1 /proc/uptime); am start -W -a android.intent.action.MAIN -c android.intent.category.HOME '
    f'> /data/local/tmp/k706-bench-am.txt 2>&1; b=$(cut -d\' \' -f1 /proc/uptime); '
    f'echo "K706-BENCH framework-am-start-home $a $b" >> {FILE}; '
    'tm cpu-md5-32MiB-after "dd if=/dev/zero bs=1048576 count=32 | md5sum"; fi; sync; '
    'echo K706-BENCH-DONE-$((40+2))',
]
DMESG_MARKS = {'init-second-stage': 'init second stage started', 'zygote-start': "starting service 'zygote'",
               'surfaceflinger-start': "starting service 'surfaceflinger'"}
EVENTS = ('boot_progress_start', 'boot_progress_preload_end', 'boot_progress_system_run', 'boot_progress_pms_ready',
          'boot_progress_ams_ready', 'boot_progress_enable_screen')


def host_identity():
    return {'system': platform.system(), 'machine': platform.machine(), 'processor': platform.processor(),
            'python': platform.python_version(), 'node_hash': hex(abs(hash(platform.node())) % (1 << 32))}


def run(options):
    is_kvm = options.accel == 'kvm'
    profile = 'A10_EMU_KVM_GICV3' if is_kvm else 'k706'
    name = f'kvm3-bench-{time.time_ns()}' if is_kvm else 'bench'
    archive = DEV / 'Local/k706-qemu/runs' / f'{name}.zip' if is_kvm else VAULT
    argv = [sys.executable, '-B', str(DEV / 'Emulation' / 'stock.py'), '--profile', profile,
            '--from-state', options.state, '--mcu', 'firmware', '--seconds', str(options.seconds),
            '--smp', str(options.smp), '--mem', str(options.mem), '--display', 'dpu', '--keep-awake',
            '--accel', options.accel, '--qemu-stage', options.qemu_stage, '--stop-marker', DONE_MARKER,
            '--run-overlay', f'{name}.qcow2']
    if is_kvm:
        argv.extend(['--host-cpus', options.host_cpus])
    if options.accel == 'tcg':
        argv.append('--mttcg')
    if options.no_el3:
        argv.append('--no-el3')
    for command in COMMANDS:
        argv += ['--console-cmd', command]
    started = time.monotonic()
    child = subprocess.run(argv, cwd=DEV, capture_output=True, text=True)
    wall = round(time.monotonic() - started, 1)
    match = re.search(r'"token": "([^"]+)"', child.stdout)
    record = {'label': options.label, 'host': host_identity(), 'accel': options.accel, 'el3': not options.no_el3
              and options.accel == 'tcg', 'state': options.state, 'smp': options.smp, 'mem_mib': options.mem,
              'qemu_stage': options.qemu_stage, 'wall_s': wall, 'returncode': child.returncode,
              'token': match.group(1) if match else None, 'stdout_tail': child.stdout[-1500:],
              'stderr_tail': child.stderr[-1500:]}
    if record['token']:
        record['archive'] = str(archive)
        record['measures'] = measures(record['token'], archive)
    OUT.mkdir(parents=True, exist_ok=True)
    name = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{platform.system().lower()}-{options.accel}.json"
    (OUT / name).write_text(json.dumps(record, indent=1), encoding='utf-8')
    print(json.dumps(record.get('measures', record), indent=1))
    return 0 if child.returncode == 0 else 1


def measures(token, vault=VAULT):
    with zipfile.ZipFile(vault) as archive:
        def read(member):
            try:
                return archive.read(token + member).decode('utf-8', 'replace')
            except KeyError:
                return ''
        result = json.loads(read('result.json') or '{}')
        bench = read('data/local/tmp/k706-bench.txt')
        logcat = read('data/local/tmp/k706-logcat.txt')
        am = read('data/local/tmp/k706-bench-am.txt')
    timings, marks = {}, {}
    for line in bench.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == 'K706-BENCH':
            try:
                timings[parts[1]] = round(float(parts[3]) - float(parts[2]), 2)
            except ValueError:
                marks[parts[1]] = {'uptime': float(parts[2]), 'info': ' '.join(parts[3:])}
        elif len(parts) >= 3 and parts[0] == 'K706-BENCH':
            marks[parts[1]] = {'uptime': float(parts[2])}
    if 'emmc-read-4k' in timings:
        timings['emmc-read-4k-per-request-ms'] = round(timings['emmc-read-4k'] * 1000 / 256, 1)
    if 'emmc-read-16M' in timings and timings['emmc-read-16M'] > 0:
        timings['emmc-read-16M-MiB-per-s'] = round(16 / timings['emmc-read-16M'], 2)
    boot = {}
    for name, text in DMESG_MARKS.items():
        for line in result.get('dmesg', []) + read_console_lines(token, text, vault):
            found = re.search(r'\[\s*([0-9.]+)\]', line)
            if text in line and found:
                boot[name] = float(found.group(1))
                break
    for event in EVENTS:
        found = re.search(rf'I {event}: (\d+)', logcat)
        if found:
            boot[event] = int(found.group(1)) / 1000
    total = re.search(r'TotalTime: (\d+)', am)
    return {'token': token, 'timings_s': timings, 'marks': marks, 'boot_s': boot,
            'am_start_home_total_ms': int(total.group(1)) if total else None,
            'stopped_on_marker': result.get('stopped_on_marker'), 'error': result.get('error'),
            'qemu_sha256': (result.get('qemu') or {}).get('sha256'), 'accel': result.get('accel'),
            'el3': result.get('el3')}


def read_console_lines(token, text, vault=VAULT):
    with zipfile.ZipFile(vault) as archive:
        try:
            data = archive.read(token + 'console.log').decode('utf-8', 'replace')
        except KeyError:
            return []
    return [line for line in data.splitlines() if text in line][:1]


def report(tokens):
    rows = []
    for path in sorted(OUT.glob('*.json')):
        record = json.loads(path.read_text(encoding='utf-8'))
        if tokens and record.get('token') not in tokens:
            continue
        m = record.get('measures') or {}
        rows.append({'file': path.name, 'host': f"{record['host']['system']} {record['host']['machine']}",
                     'accel': record['accel'], 'smp': record['smp'], 'wall_s': record['wall_s'],
                     **{f'boot.{k}': v for k, v in (m.get('boot_s') or {}).items()},
                     **{f't.{k}': v for k, v in (m.get('timings_s') or {}).items()},
                     'am_start_ms': m.get('am_start_home_total_ms')})
    print(json.dumps(rows, indent=1))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    go = commands.add_parser('run')
    go.add_argument('--state', required=True)
    go.add_argument('--accel', choices=('tcg', 'hvf', 'kvm'), default='tcg')
    go.add_argument('--no-el3', action='store_true', help='TCG without the EL3 firmware (the HVF/KVM boot path)')
    go.add_argument('--seconds', type=float, default=9000)
    go.add_argument('--smp', type=int, default=4)
    go.add_argument('--mem', type=int)
    go.add_argument('--qemu-stage')
    go.add_argument('--host-cpus', default='4-7', help='KVM taskset CPU list')
    go.add_argument('--label', default='')
    show = commands.add_parser('report')
    show.add_argument('tokens', nargs='*')
    options = parser.parse_args(argv)
    if options.command == 'run':
        is_kvm = options.accel == 'kvm'
        options.qemu_stage = options.qemu_stage or ('bin-kvm3' if is_kvm else 'bin')
        if options.mem is None:
            options.mem = 6144 if is_kvm else 2048
    return run(options) if options.command == 'run' else report(options.tokens)


if __name__ == '__main__':
    sys.exit(main())
