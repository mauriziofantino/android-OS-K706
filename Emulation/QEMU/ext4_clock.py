#!/usr/bin/env python3
"""P3.4/P3.5: verify the two p42 clock samples on a closed instrumented boot.

Live validation uses the ordinary five kernel markers plus the host probe. The
CLI is read-only and never promotes a failed receipt. Neither workflow infers
the ext4 seconds from a log message or from disk data.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import build_ext4_probe as probe
from Emulation.QEMU import ota_interruption as cut
from Kernel.kallsyms import Kallsyms

NS = 1_000_000_000
LOW = (1 << 32) - 1
MASK64 = (1 << 64) - 1
STEPS = ('setup_call', 'm_call', 'm_read', 'm_value', 'm_store', 'm_done', 'w_call', 'w_read',
         'w_value', 'w_store', 'w_done', 'sync_call', 'io_begin', 'io_end', 'sync_ret', 'commit_ret',
         'setup_ret', 'rec_call', 'rec_ret', 'mount_call', 'mount_ret')


def require(ok, why):
    if not ok:
        raise ValueError('p42 timing: ' + why)


def require_probe(exe):
    """Reject plain or stale builds before starting a new guest or creating media.

    The private builder leaves the match table and probe source next to the
    binary. These are capability checks, not substitutes for per-boot evidence.
    """
    table = exe.with_name('p42-sites.h')
    header = exe.with_name('ext4_clock_probe.c.inc')
    message = 'new normal boots require the complete private build_ext4_probe.py output'
    require(all(p.is_file() and not p.is_symlink() and p.stat().st_size <= 1 << 20
                for p in (table, header)), message)
    require(header.read_bytes() == Path(__file__).with_name('ext4_clock_probe.h').read_bytes(), message)
    image = cut.kernel_bytes(cut.audit.acquired()['boot'].read_bytes())
    require(table.read_text(encoding='utf-8') == probe.header(image), 'probe table does not match this kernel')
    version = subprocess.run([exe, '--version'], stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    require(version.returncode == 0 and b'11.1.4' in version.stdout and
            version.stderr.splitlines().count(b'P42COUNT 0') == 1, message)


@dataclass(frozen=True)
class Event:
    tag: str
    ns: int
    cpu: int
    period: int
    offset: int
    hz: int
    value: int
    bad: int
    data: tuple = ()


def parse(lines):
    events = []
    count = None
    for line in lines:
        fields = line.split()
        if fields[:1] == ['P42COUNT']:
            require(count is None and len(fields) == 2, 'duplicate or invalid header')
            count = int(fields[1])
            require(0 < count <= 1024, 'probe count out of range')
        elif fields[:1] == ['P42']:
            require(count is not None and len(events) < count and len(fields) in (9, 56), 'invalid trace row')
            events.append(Event(fields[1], *map(int, fields[2:9]), tuple(int(s, 16) for s in fields[9:])))
    require(count == len(events) and 0 < count <= 1024, 'missing or truncated observer')
    return events


def select(events):
    # The SD observer is anchored at the GPT p42 start plus the 1 KiB ext4
    # superblock offset. Never assume that p42 was the first ext4 volume.
    hits = [n for n, ev in enumerate(events) if ev.tag == 'io_begin']
    require(len(hits) == 1 and sum(e.tag == 'io_end' for e in events) == 1, 'ambiguous p42 sector')
    pos = hits[0]
    starts = [n for n in range(pos) if events[n].tag == 'setup_call']
    stops = [n for n in range(pos, len(events)) if events[n].tag == 'mount_ret']
    require(starts and stops, 'not enclosed by mount')
    window = events[starts[-1]:stops[0]+1]
    require(all(e.bad == 0 and e.ns >= 0 and 0 <= e.cpu < 8 for e in window), 'invalid event in p42 window')
    main = [ev for ev in window if ev.tag not in ('log_call', 'log_value', 'log_count', 'log_mono')]
    require(tuple(e.tag for e in main) == STEPS, 'missing, duplicated or interleaved operations')
    require(all(a.ns <= b.ns for a, b in zip(main, main[1:])), 'nonmonotonic virtual time')
    point = {ev.tag: ev for ev in main}
    for lead in ('m', 'w'):
        value = point[lead + '_value'].value
        require(1 < value < 380 and value == point[lead + '_store'].value == point[lead + '_done'].value,
                'get_seconds value differs across STR')
        for a, b in (('read', 'value'), ('store', 'done')):
            require(point[lead + '_' + a].cpu == point[lead + '_' + b].cpu, 'unpaired CPU samples')
    pair = point['m_value'].value | (point['w_value'].value << 32)
    require(point['io_begin'].value == pair == point['io_end'].value, 'sector does not carry the sampled words')
    require(all(point[name].value == 0 for name in ('sync_ret', 'commit_ret', 'setup_ret')), 'ext4 error')
    return window, point


def clock_fields(ev):
    require(len(ev.data) == 47 and not ev.bad, 'missing or torn guest clock calibration')
    cd, tk, sources = ev.data[:11], ev.data[11:27], ev.data[27:31]
    fast, boot = ev.data[31:46], ev.data[46]
    index = 1 + (fast[0] & 1) * 7
    require(fast[index:index+6] == tk[1:7], 'fast and primary timekeepers differ')
    index = 1 + (cd[0] & 1) * 5
    epoch, cycle, mask, reader, scale = cd[index:index+5]
    require(not (tk[0] & 1) and 0 < ev.hz <= NS and ev.period == NS // ev.hz, 'clock sequence or timer period')
    base = (sources[2] + cut.chain.KERNEL_AT) & MASK64
    rel = tuple((addr - base) & MASK64 for addr in (reader, sources[0], sources[1], sources[3], tk[1]))
    return (epoch, cycle, mask, scale & LOW, scale >> 32), tk, rel, boot


def sched_ns(counter, fields):
    epoch, cycle, mask, mult, shift = fields
    require(mask and 0 < mult <= LOW and 0 <= shift < 64, 'invalid sched_clock parameters')
    return epoch + ((((counter - cycle) & mask) * mult & MASK64) >> shift)


def real_ns(counter, tk):
    # __getnstimeofday64, not the cached word returned by get_seconds.
    mult, shift = tk[4] & LOW, tk[4] >> 32
    require(tk[2] and 0 < mult <= LOW and 0 <= shift < 64, 'invalid tk_core parameters')
    delta = (counter - tk[3]) & tk[2]
    return tk[15] * NS + (((delta * mult + tk[5]) & MASK64) >> shift)


def mono_ns(counter, tk):
    return real_ns(counter, tk) - tk[15] * NS + tk[6]


def log_sample(window, point, key, stamp, to_linux, tk, boot, period, offset):
    before, after = point[key + '_call'], point[key + '_ret']
    hits = [ev for ev in window if ev.tag == 'log_value' and ev.value == stamp]
    require(len(hits) == 1, 'printk word not identified uniquely')
    last = hits[0]
    active = [e for e in window if e.cpu == last.cpu and e.tag.startswith('log_') and
              before.ns <= e.ns <= last.ns]
    require([e.tag for e in active[-4:]] == ['log_call', 'log_count', 'log_mono', 'log_value'],
            'unpaired printk clock samples')
    first, count, mono, end = active[-4:]
    require(end == last and first.ns <= count.ns <= mono.ns <= last.ns <= after.ns,
            'printk outside the expected ext4 message')
    bounds = [to_linux(first), to_linux(last)]
    require(bounds[0] <= stamp <= bounds[1], 'clock conversion does not enclose actual printk sample')
    require(first.ns // period - offset <= count.value <= count.ns // period - offset,
            'sampled CNTVCT outside call')
    require(mono_ns(count.value, tk) == mono.value and mono.value + boot == stamp,
            'boot clock and printk do not agree exactly')
    return bounds


def straddling_messages(window, point):
    """Only the two observed log_store words. Never synthesize a ring dump.

    The legacy check raises before it saves the printk dictionary if the two
    messages straddle a second. Recover each word only inside the unambiguous
    ext4_fill_super call site. The fast counter is independently checked again
    below. Do not infer either init timestamp or the syscall-return time.
    """
    stamps = {}
    for key, label in [('rec', 'recovered'), ('mount', 'mounted')]:
        begin, end = point[key + '_call'], point[key + '_ret']
        hits = [e for e in window if e.tag == 'log_value' and begin.ns < e.ns < end.ns]
        require(len(hits) == 1 and hits[0].cpu == begin.cpu == end.cpu, 'ambiguous message association')
        stamps[label] = hits[0].value
    require(1 < stamps['recovered'] // NS < stamps['mounted'] // NS < 380,
            'not a measured second boundary')
    return stamps


def timeline(events, printk, syms, *, straddle=False):
    window, point = select(events)
    calibration = [point[k] for k in ('setup_call', 'm_call', 'w_done', 'sync_ret', 'rec_call', 'mount_ret')]
    freq = {(e.period, e.offset, e.hz) for e in window if not e.tag.startswith('io_')}
    require(len(freq) == 1, 'ARM timer configuration changed')
    period, offset, hz = freq.pop()
    snapshots = [clock_fields(event) for event in calibration]
    cd, initial, rel, boot = snapshots[0]
    require(all(fields == cd and ptrs == rel and offs == boot
                for fields, _, ptrs, offs in snapshots), 'timer source changed')
    reader, arch, printk_fn, timer, source = rel
    require(arch == syms.lookup('arch_counter_get_cntvct') and
            reader in (arch, syms.lookup('arch_counter_read')) and
            timer == syms.lookup('arch_counter_read') and source == syms.lookup('clocksource_counter'),
            'not the verified ARM virtual counter')
    require(printk_fn == syms.lookup('ktime_get_boot_fast_ns'), 'not the expected printk clock source')

    def counter(event):
        return event.ns // period - offset

    def guest(event):
        return mono_ns(counter(event), initial) + boot

    marks = {name: guest(event) for name, event in point.items()}
    if straddle:
        require(printk is None, 'postmortem cannot replace a saved clock')
        printk = straddling_messages(window, point)
    else:
        require(printk is not None and printk['first_init'] < marks['setup_call'] and
                printk['mounted'] <= printk['returned'] <= printk['second_init'], 'init chronology')
    bounds = {key: log_sample(window, point, key, printk[label], guest, initial, boot, period, offset)
              for key, label in [('rec', 'recovered'), ('mount', 'mounted')]}
    require(marks['setup_call'] <= marks['m_read'] <= marks['w_done'] <
            marks['io_begin'] <= marks['io_end'] <= marks['sync_ret'] <= marks['setup_ret'] <=
            printk['recovered'] < printk['mounted'],
            'inconsistent mount sequence')
    words = [point['m_value'].value, point['w_value'].value]
    # The cached second, not rounded boottime, is what the LDR sampled.
    # Before the first call and after the last STR this V3 clock is monotonic.
    # Accept a real tick between the loads only if supported by those bounds.
    cached = [tk[15] for _, tk, _, _ in snapshots]
    require(cached == sorted(cached) and cached[1] <= words[0] <= words[1] <= cached[2],
            'ext4 samples disagree with cached clock bounds')
    # Independently record the real-time base and its cached seconds. Never
    # infer a sampled word by rounding the scheduler clock or the final bytes.
    anchors = []
    for event, (_, tk, _, _) in zip(calibration, snapshots):
        wall = real_ns(counter(event), tk)
        require(guest(event) == mono_ns(counter(event), tk) + boot,
                'changed clock conversion during the measurement')
        anchors.append(dict(event=event.tag, boot_ns=guest(event), cached_sec=tk[15],
                            realtime_ns=wall, sched_ns=sched_ns(counter(event), cd)))
    return dict(counter_hz=hz, counter_period_qemu_ns=period, time_source='ARM CNTVCT / ktime_get_boot_fast_ns',
                boot_offset_ns=boot, printk_counter_checks=2,
                observed_seconds=words, kernel_ns=marks, printk_ns=printk,
                printk_call_bounds_ns=bounds, timekeeper=anchors,
                before_mount_ns={key: printk['mounted'] - t for key, t in marks.items()},
                str_bracket_ns=[marks[key + '_done'] - marks[key + '_store'] for key in ('m', 'w')],
                io_span_ns=marks['io_end'] - marks['io_begin'],
                printk_prediction_matches=words == [printk['mounted'] // NS] * 2)


def compact(evidence):
    """Store the timing decision, not kernel addresses, raw headers or payloads."""
    mtime, wtime = evidence['observed_seconds']
    marks = evidence['kernel_ns']
    printk = evidence['printk_ns']
    later = printk['mounted'] // NS
    if printk['recovered'] // NS != later:
        legacy = 'ambiguous mount second'
    elif not evidence['printk_prediction_matches']:
        legacy = 'different clock words'
    else:
        legacy = 'match'
    return dict(s_mtime=mtime, s_wtime=wtime,
                mtime_load_ns=[marks['m_read'], marks['m_value']],
                wtime_load_ns=[marks['w_read'], marks['w_value']],
                mtime_store_ns=[marks['m_store'], marks['m_done']],
                wtime_store_ns=[marks['w_store'], marks['w_done']],
                block_ns=[marks['io_begin'], marks['io_end']],
                block_before_mount_ns=printk['mounted'] - marks['io_end'],
                sync_return_ns=marks['sync_ret'], printk_counter_checks=evidence['printk_counter_checks'],
                legacy_predictor=dict(mount_second=later, verdict=legacy, would_pass=legacy == 'match'))


def observe(trace, times):
    """New boots: match exactly this trace and the five independent kernel messages."""
    cut.check_clock_events(times)
    require(trace.is_file() and not trace.is_symlink() and 0 < trace.stat().st_size <= 2 << 20,
            'missing or oversized p42 trace')
    with trace.open(encoding='utf-8', errors='replace') as stream:
        events = parse(stream)
    kernel = cut.kernel_bytes(cut.audit.acquired()['boot'].read_bytes())
    syms = Kallsyms.from_image(kernel)
    return compact(timeline(events, times, syms))


def verify_disk(root, directory, words):
    mtime, wtime = words
    # The captured words are predictors; never infer one from the closed disk.
    parent = root.parent / 'restart-1/after.qcow2'
    for f in (parent, root / 'after.qcow2', root / 'emmc-writes.bin', root / 'guest/qemu.log'):
        require(f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(root.parent),
                'expected local immutable evidence')
    base = cut.chain.Disk(parent, None, cut.lab.emmc.QEMU_IMG)
    row, usb = {}, []
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        tmp = Path(scratch)
        base.verify_partitions(tmp)
        disk = cut.recorded_restart(root, base, row, tmp, transfers=usb)
        start, size = disk.partitions['metadata']
        require(size == 16 << 20 and cut.read_command(base, tmp) == row['bcb'] == 'clear',
                'metadata geometry or boot request')
        before = base.read(start, size, tmp)
        require(before == cut.audit.acquired()['metadata'].read_bytes(), 'p42 not the original input')
        after = disk.read(start, size, tmp)
    writes = row['emmc']
    require(row['sectors']['readback'] and writes['untouched_protected'] and not row['targets_touched']
            and row['outside_housekeeping'] == ['metadata'] and not writes['erased_sectors'].get('metadata')
            and writes['written_sectors']['metadata'] == 24, 'unexpected storage operations')
    require(not usb and not any(row['transport'][k] for k in ('reads', 'writes', 'faults', 'unfinished')),
            'unexpected USB traffic')
    sectors = []
    with (root / 'emmc-writes.bin').open('rb') as log:
        for lba, data in cut.audit.recorded(log, disk.size, Counter()):
            pos = lba * 512 - start
            if pos + len(data) > 0 and pos < size:
                require(0 <= pos and pos + len(data) <= size, 'request crosses p42')
                for sub in range(0, len(data), 512):
                    sectors.append(((pos + sub) // 512, data[sub:sub+512]))
    check = cut.metadata_transaction(before, after, sectors, mtime=mtime, wtime=wtime)
    check.update(controller_reconciled=True, protected_unchanged=True,
                 usb_transfers=len(usb), ota_targets_written=len(row['targets_touched']))
    return check


def analyze(root, *, straddle=False):
    path = root / 'report.json'
    require(path.is_file() and not path.is_symlink(), 'closed P3.5 receipt required')
    proof = json.loads(path.read_bytes())
    require(all(proof.get(k) is True for k in ('base_unchanged', 'ota_unchanged', 'comparison_unchanged',
                                               'paired_input_verified', 'package_verified', 'common_kernel')),
            'protected inputs not verified')
    require(len(proof['restarts']) == 2 and proof['restarts'][0].get('route') == 'recovery-reboot'
            and proof['restarts'][0]['phase'] == 'closed and verified', 'missing recovery predecessor')
    stage = proof['restarts'][-1]
    require(all(b['parent_unchanged'] and b['usb_parent_unchanged'] for b in proof['restarts'])
            and stage['before_bcb'] == 'clear' and set(stage['mounts']) == {'system', 'vendor', 'product'}
            and 'init' in stage['reached'] and all(stage['metadata_events'][name] for name in
                ('recovery_complete', 'mounted', 'mount_return')), 'incomplete normal observations')
    if straddle:
        require(proof['observed'] is False and proof.get('failure') == 'ValueError' and 'clock' not in stage
                and stage['phase'] == 'measuring cold route', 'not the pre-receipt clock failure')
        stamps = None
    else:
        require(stage.get('route') == 'normal-init' and 'clock' in stage, 'missing normal clock receipt')
        stamps = stage['clock']['guest_ns']
    boot = root / 'restart-2'
    kernel = cut.kernel_bytes(cut.audit.acquired()['boot'].read_bytes())
    syms = Kallsyms.from_image(kernel)
    with (boot / 'guest/messages.txt').open(encoding='utf-8', errors='replace') as lines:
        result = timeline(parse(lines), stamps, syms, straddle=straddle)
    if proof.get('clock_policy') == cut.CLOCK_POLICY:
        require(stage['clock']['source'] == cut.CLOCK_POLICY and compact(result) == stage['clock']['ext4'],
                'probe disagrees with the saved ext4 measurement')
    result['transaction'] = verify_disk(boot, root.parent, result['observed_seconds'])
    result['original_pair_observed'] = proof['observed']
    result['scope'] = ('timing only: strict clock rejection preserved; log_store probes, no ring times inferred'
                       if straddle else 'timing only: matched against recorded printk timestamps')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='closed private P3.5 trial, not an image or a device')
    parser.add_argument('--inspect-straddle', action='store_true',
                        help='postmortem only: log_store must prove a second boundary; never changes a FAIL')
    args = parser.parse_args()
    private = (cut.lab.emmc.BASE_IMAGE.resolve(strict=True).parents[2] / 'tmp').resolve(strict=True)
    root = args.directory.resolve(strict=True)
    require(root != private and root.is_relative_to(private) and root.is_dir(), 'not a private lab directory')
    print(json.dumps(analyze(root, straddle=args.inspect_straddle), indent=2))
