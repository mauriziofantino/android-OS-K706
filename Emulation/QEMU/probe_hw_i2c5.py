#!/usr/bin/env python3
"""Run K6.05 from a trusted local K6.04C probe folder (no board disk inputs).

Reuses its verified kernel, dtb handling, cpio, QMP and test rules. Adds only
an opt-in machine and observable bus fault(s) plus a host observation limit.
--stream prints filtered NDJSON for pi4/watch-k605 --receive; save --report
locally for the machine-readable verdict. Never send raw captures to a terminal.
"""
import argparse
import contextlib
import hashlib
import importlib
import io
import json
import re
import sys
import threading
import time
from pathlib import Path


BUS = '/soc/aon/i2c@32060000'
FAULTS = {'observed': None, 'absent': 'k706-i2c5-id.respond=off',
          'hold': 'k706-hw-i2c5.hold-bus=on'}
CONFIG_WORDS = [(0, 0x100), (0x20, 0x30005), (0x24, 0), (0x28, 0x14),
                (0, 0x106), (0x30, 0x30), (0x34, 0x64)]
ID_READS = ['K706 I2C5 read addr=60 reg=03 phase=4 ACK data=0000000e',
            'K706 I2C5 read addr=60 reg=04 phase=4 ACK data=00000001']
REPLY = re.compile(r'^K706 I2C5 (?:read|write) addr=[0-9a-f]{2} reg=[0-9a-f]{2} '
                   r'phase=[0-5] N?ACK data=[0-9a-f]{8}$', re.M)
WRITES = re.compile(r'^K706 I2C5 \+0x([0-9a-f]{3}) <- ([0-9a-f]{8})$', re.M)
# Only these fields of UART lines can appear on the optional remote viewer.
SELECT = re.compile(
    r'Linux version 6\.12\.58-k706-604c-integrated|SMP: Total of [0-9]+ processors activated\.|'
    r'mbox: failed to map mailbox_gpr|Run /init as init process|reboot: Power down|'
    r"i2c5 can't get the (?:i2c|source|enable|clk_hw) clock|"
    r'i2c i2c-5: (?:no ack error!|Timed out for reading data=0x[0-9a-f]+)|'
    r'FAN53555 Option\[[0-9]+\] Rev\[[0-9]+\] Detected!|Chip ID [0-9]+ not supported!|'
    r'5-0060: probe with driver fan53555-regulator failed with error -[0-9]+|'
    r'mmc0: new high speed MMC card at address [0-9a-f]{4}|'
    r'K6LAB-(?:AARCH64|ARM_EABI32)-PID1-UNAME-OK(?: MODULE-LOAD-OK)?|'
    r'i2c-hw=(?:[./]+bus/platform/drivers/)?(?:sprd-i2c-r9p0|absent)|'
    r'block-test=(?:three-reads-ok|mismatch|not-open)|'
    r'WARNING: CPU: [0-9]+ PID: [0-9]+ at device_links_driver_bound|'
    r'Kernel panic - not syncing')


def check_dt(tree):
    node = tree.find(BUS)
    if (tree.find('/aliases').text('i2c5') != BUS or
            node.text('compatible') != 'sprd,sharkl5pro-hw-i2c' or
            node.text('status') != 'okay' or node.cells('reg') != [0, 0x32060000, 0, 0x1000] or
            node.cells('interrupts') != [0, 68, 4] or node.cells('clock-frequency') != [1000000] or
            node.has('clocks') or node.strings('clock-names') != ['source', 'enable', 'i2c', 'clk_hw_i2c'] or
            tree.find(BUS + '/regulator@60').cells('reg') != [0x60] or
            tree.find(BUS + '/regulator@60').text('compatible') != 'fcs,fan53555' or
            tree.find(BUS + '/cpudvfs-dcdc-cpu1@62').cells('reg') != [0x62]):
        raise ValueError('Unexpected K706 I2C5 profile')


def audit_bus(summary, uart, trace, mode, windows):
    """Extra checks never turn an underlying K6.04C failure into a pass."""
    errors = []

    def need(ok, label):
        if not ok:
            errors.append(label)

    need(summary['dt_deltas'] == 18 and not summary['additional_disabled_nodes'], 'DT isolation')
    need(summary['boot_payloads_read_back'], 'payloads')
    need(windows == [(0x32060000, 0x32060fff, 'k706-hw-i2c5')], 'unique 4 KiB window')
    need(not summary['i2c5_access_fault'] and 'K706 I2C5 rejected' not in trace, 'MMIO fault')
    need(not summary['kernel_fault'], 'kernel fault')
    writes = [(int(reg, 16), int(word, 16)) for reg, word in WRITES.findall(trace)]
    need(writes[:7] == CONFIG_WORDS, 'controller initialization')
    replies = REPLY.findall(trace)
    commands = [word for reg, word in writes if reg == 0x13c]
    need(not any(reg in (0x134, 0x138) for reg, _ in writes), 'unexpected programming request')
    if summary['observation_complete'] is not None:
        need(summary['driver_links'].get('i2c-hw') == 'sprd-i2c-r9p0', 'ARM channel driver')
    missing = [field for field in ('i2c', 'source', 'enable', 'clk_hw')
               if f"i2c5 can't get the {field} clock" in uart]
    need(len(missing) == 4, 'legacy missing-clock evidence')
    matches = sorted(set(int(v) for v in re.findall(
        r'5-0060: probe with driver fan53555-regulator failed with error (-\d+)', uart)))
    if mode == 'observed':
        need(commands == [0x1800c, 0x18010], 'ID1/ID2 command order')
        need(replies == ID_READS, 'actual I2C target response')
        sequence = ['FAN53555 Option[14] Rev[1] Detected!', 'Chip ID 14 not supported!',
                    '5-0060: probe with driver fan53555-regulator failed with error -22']
        indexes = [uart.find(token) for token in sequence]
        need(0 <= indexes[0] < indexes[1] < indexes[2] and matches == [-22], 'ID and rejection')
        need('i2c i2c-5: no ack' not in uart and 'i2c i2c-5: Timed out' not in uart, 'unexpected I2C error')
        need('injected bus hold' not in trace, 'unexpected injected hold')
    else:
        need(commands == [0x1800c], 'negative must stop at ID1')
        need('5-0060: FAN53555 Option' not in uart, 'unexpected ID')
        need('Failed to get chip ID!' in uart, 'failure not propagated')
        if mode == 'absent':
            need(replies == ['K706 I2C5 read addr=60 reg=03 phase=1 NACK data=80000000'], 'no address NACK')
            need('no ack error!' in uart and matches in ([-5], [-110]), 'missing NACK/error path')
        else:
            need(not replies and 'K706 I2C5 injected bus hold' in trace, 'false completion')
            need('Timed out for reading data=0x80000000' in uart and matches == [-110], 'poll timeout')
    return {'mode': mode, 'init_writes': writes[:7], 'commands': commands, 'transactions': replies,
            'clock_lookups_failed': missing, 'fan_probe_errno': matches, 'errors': errors}


def visible(uart, trace, case, mode, summary=None):
    lines = [f'Linux 6.12 | {case} | I2C5 {mode} | direct guest | no radio attached']
    selected = []
    for line in uart.splitlines():
        stamp = re.match(r'^\[\s*\d{1,6}\.\d{1,9}\]', line)
        for item in SELECT.findall(line):
            item = re.sub(r'i2c-hw=[./]+bus/platform/drivers/', 'i2c-hw=', item)
            if item not in selected:
                selected.append(item)
                lines.append(((stamp[0] + ' ') if stamp else '') + item[:120])
    transactions = REPLY.findall(trace)
    if transactions:
        lines.append('MMIO / QEMU bus:')
        lines.extend(transactions[:5])
    if 'K706 I2C5 injected bus hold' in trace:
        lines.append('Test input: bus held, no completion')
    if summary:
        lines.append('Result: ' + summary['result'] + ' | DT changes: ' + str(summary['dt_deltas']) +
                     ' | I2C5 checks: ' + ('FAILED' if summary['i2c5']['errors'] else 'OK'))
    return lines[:48]


def send(output, args, state, lines):
    if output is not None:
        try:
            print(json.dumps(dict(trial=args.trial, state=state, lines=lines)), file=output, flush=True)
        except (OSError, ValueError):
            # An optional viewer disconnect must not affect the experiment.
            return


def follow(tmp, args, output, stop):
    def text(name):
        try:
            with (tmp / name).open('rb') as src:
                return src.read(4_000_000).decode('latin1').replace('\r', '')
        except OSError:
            return ''

    last = None
    refresh = 0.0
    while not stop.is_set():
        lines = visible(text('uart.log'), text('mmio.log'), args.case, args.bus)
        if lines != last or time.monotonic() >= refresh:
            send(output, args, 'LIVE', lines)
            last = lines
            refresh = time.monotonic() + 5
        stop.wait(0.5)


def load_probe(folder):
    # Require a trusted local kit. Integrity of members is not authentication.
    entries = (folder / 'SHA256SUMS').read_text(encoding='ascii').splitlines()
    seen = set()
    for line in entries:
        expected, name = line.split('  ', 1)
        path = (folder / name).resolve(strict=True)
        if not path.is_relative_to(folder) or name in seen:
            raise ValueError('Unexpected path in fixture manifest')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('K6.04C fixture changed: ' + name)
        seen.add(name)
    if not {'probe.py', 'lab_fdt.py'} <= seen:
        raise ValueError('Incomplete fixture')
    sys.path.insert(0, str(folder))
    try:
        probe = importlib.import_module('probe')
    finally:
        sys.path.pop(0)
    if (Path(probe.__file__).resolve() != folder / 'probe.py' or
            Path(probe.lab_fdt.__file__).resolve() != folder / 'lab_fdt.py'):
        raise ValueError('Unexpected imported probe')
    return probe


def main():
    if not __debug__:
        raise RuntimeError('Do not disable K6.04C assertions')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--fixture', type=Path, required=True, help='Extracted private K6.04C probe folder')
    cli.add_argument('--qemu', type=Path, required=True)
    cli.add_argument('--qemu-img', type=Path, required=True)
    cli.add_argument('--dll-dir', type=Path)
    cli.add_argument('--image', type=Path, required=True, help='Unchanged K6.04C Image')
    cli.add_argument('--dtb', type=Path, required=True, help='Read-only K706 runtime capture')
    cli.add_argument('--case', default='nominal')
    cli.add_argument('--bus', choices=tuple(FAULTS), default='observed')
    cli.add_argument('--trial', default='E01')
    cli.add_argument('--stream', action='store_true')
    cli.add_argument('--report', type=Path, help='New private result JSON; required for --stream')
    cli.add_argument('--seconds', type=int, default=300, help='Host observation budget only')
    args = cli.parse_args()
    if not 30 <= args.seconds <= 600 or not re.fullmatch('E[0-9]{2,4}', args.trial):
        cli.error('Use a trial such as E07 and a host window from 30 to 600 s')
    if args.stream and not args.report:
        cli.error('--stream needs --report to retain the verdict separately')
    if args.report and (args.report.exists() or not args.report.parent.is_dir()):
        cli.error('Provide a new report path inside an existing directory')
    output = sys.stdout if args.stream else None
    sys.dont_write_bytecode = True
    probe = load_probe(args.fixture.resolve(strict=True))
    if args.case not in probe.CASES or args.case.startswith('bench-'):
        cli.error('Use a direct K6.04C case, never the isolation profile')
    check_dt(probe.lab_fdt.Tree.parse(args.dtb.read_bytes()))
    old = probe.bench_run
    captured = {}

    def direct(*pos, **kw):
        if kw.get('omitted'):
            raise ValueError('No extra DT exclusions allowed')
        check_dt(probe.lab_fdt.Tree.parse(pos[3]))
        other = kw.get('extra')
        stop = threading.Event()
        watchers = []

        def options(tmp):
            flags = ['-machine', 'hw-i2c5=on']
            if FAULTS[args.bus]:
                flags.extend(['-global', FAULTS[args.bus]])
            if output is not None:
                t = threading.Thread(target=follow, args=(tmp, args, output, stop), daemon=True)
                t.start()
                watchers.append(t)
            return flags + (other(tmp) if other else [])

        kw.update(extra=options, seconds=args.seconds, maxquiet=min(args.seconds, 65))
        try:
            data = old(*pos, **kw)
            captured.update(data)
            return data
        finally:
            stop.set()
            for watcher in watchers:
                watcher.join(timeout=3)

    log = io.StringIO()
    oldargv = sys.argv
    probe.bench_run = direct
    try:
        sys.argv = [probe.__file__, '--qemu', str(args.qemu), '--qemu-img', str(args.qemu_img),
                    '--image', str(args.image), '--dtb', str(args.dtb), '--case', args.case]
        if args.dll_dir:
            sys.argv.extend(['--dll-dir', str(args.dll_dir)])
        with contextlib.redirect_stdout(log):
            code = probe.main()
    finally:
        sys.argv = oldargv
        probe.bench_run = old
    result = json.loads(log.getvalue())
    result['trial'] = args.trial
    result['host_observer_limit_seconds'] = args.seconds
    result['profile'] = 'DIRECT-K605'
    uart, trace = captured['uart'], captured['diagnostics']
    windows = [(lo, hi, label) for lo, hi, label in probe.k602_ranges(captured['mapping'])
               if lo <= 0x32060fff and hi >= 0x32060000]
    result['i2c5'] = audit_bus(result, uart, trace, args.bus, windows)
    result['i2c5']['windows'] = windows
    result['probe_exit'] = code
    if result['i2c5']['errors'] or result['errors']:
        code = 1
    elif args.bus != 'observed':
        code = 2  # successful negative control, not working I2C
    result['exit'] = code
    text = json.dumps(result, indent=2) + '\n'
    if args.report:
        with args.report.open('x', encoding='utf-8') as f:
            f.write(text)
    if args.stream:
        mode = 'FINISHED' if code in (0, 2) else 'INCOMPLETE'
        send(output, args, mode, visible(uart, trace, args.case, args.bus, result))
    else:
        print(text, end='')
    return code


if __name__ == '__main__':
    sys.exit(main())
