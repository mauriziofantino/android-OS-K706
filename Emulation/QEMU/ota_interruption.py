#!/usr/bin/env python3
"""P3.4: controlled loss of the running guest during a signed stock reinstall.

The only fault is a host pause and exit without guest shutdown. QEMU can drain
I/O on close. This does NOT model an eMMC power rail, volatile controller cache,
sector tearing or BootROM. No physical paths, command edits, altered package,
snapshot resume, saved RAM or automatic host-side repair are supported.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
import io
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import boot_chain as chain
from Emulation.QEMU import ota_audit as audit
from Emulation.QEMU import ota_trial as trial
from Emulation.QEMU import recovery_ota as ota
from Emulation.QEMU import restore_trials as lab
from Scripts.known_digests import known

SECTOR = 512
PAGE = 1 << 20
TRIGGER = 8 << 20
MAX_PREFIX = 32 << 20
MAX_PAGES = 192
NO_DRIVE = 'after-cut-no-drive'
CLOCK_POLICY = 'p42-ext4-get-seconds-v1'
EARLY = set(ota.DIRECT) - {'boot'}
LATE = {'boot', 'socko', 'userdata', 'great'}
HOUSEKEEPING = {'uboot_log', 'cache', 'misc'}


def check(ok, message):
    if not ok:
        raise ValueError('P3.4: ' + message)


def control_passed(obs, result):
    """Never use the interrupted overnight disk, the blank case or a partial control."""
    if not (obs.get('profile') == ota.PROFILE and obs.get('ranges') == 49 and
            obs.get('userdata', {}).get('mode') == 'synthetic-f2fs' and obs.get('seed_unchanged') is True and
            obs.get('child_checked') is True and result.get('observed') is True):
        return False
    boot = result.get('post_boot', {})
    if not all(name in boot.get('reached_s', {}) for name, _ in chain.STAGES):
        return False
    if not (boot.get('mode') == 'normal' and boot.get('expected') == 'init' and
            boot.get('permanent') is False and 'init' in boot.get('reached_s', {})):
        return False
    try:
        gates = audit.installation_evidence(obs, result)
    except (AttributeError, KeyError, TypeError):
        return False
    return result.get('gates') == gates and all(gates.values())


def command_state(message):
    """Classify, never set a BCB field. Refuse unknown, package or wipe requests before any boot."""
    check(len(message) == 2048, 'short bootloader message')
    command = message[:32]
    args = message[64:832]
    if not any(message):
        return 'clear'
    if (command != b'boot-recovery'.ljust(32, b'\0') or any(message[32:64]) or any(message[832:])):
        return 'other'
    if args == b'recovery\n'.ljust(len(args), b'\0'):
        return 'recovery-only'
    if args == b'recovery\n/system/bin/recovery\n--retry_count=1\n'.ljust(len(args), b'\0'):
        return 'recovery-retry-one'
    return 'other'


def read_command(disk, scratch):
    return command_state(disk.read(disk.partitions['misc'][0], 2048, scratch))


def trigger(counts):
    check(not any(counts.get(name, 0) for name in LATE), 'missed selected early window')
    amount = counts.get('super', 0)
    check(amount < MAX_PREFIX, 'controller observation lag')
    if amount < TRIGGER:
        return False
    check(all(counts.get(name, 0) for name in EARLY), 'unexpected order before super')
    return True


def allocated_pages(mapping, size):
    """Every guest byte must be inherited or checked; include zero clusters at depth 0."""
    cursor = 0
    pages = set()
    for item in mapping:
        stop = cursor + item['length']
        check(item['start'] == cursor < stop <= size and item['depth'] >= 0, 'incomplete allocation map')
        if item['depth'] == 0:
            check(item['length'] <= PAGE * MAX_PAGES, 'excessive top allocation')
            pages.update(range(cursor // PAGE, (stop - 1) // PAGE + 1))
            check(len(pages) <= MAX_PAGES, 'excessive allocation coverage')
        cursor = stop
    check(cursor == size, 'truncated allocation map')
    return pages


def read_page(disk, page, scratch):
    offset = page * PAGE
    size = min(PAGE, disk.size - offset)
    unit = math.gcd(size, PAGE)
    check(0 < size <= PAGE and unit >= SECTOR, 'page outside disk')
    dest = scratch / 'page.raw'
    check(not dest.exists() and not dest.is_symlink(), 'occupied scratch page')
    # This QEMU counts skipped blocks in the dd limit; verify the result length.
    disk.tool('dd', '-f', 'qcow2', '-O', 'raw', f'bs={unit}', f'skip={offset // unit}',
              f'count={(offset + size) // unit}', f'if={disk.path}', f'of={dest}')
    data = dest.read_bytes()
    dest.unlink()
    check(len(data) == size, 'short top-level readback')
    return data


def replay(records, areas, pages, before, after):
    """Last-write-wins across overlapping operations. Check also unchanged neighbours."""
    seen = {}
    ranges = sorted((p, p + n, name) for name, (p, n) in areas.items())
    lo, hi, label = 0, 0, ''
    for lba, buf in records:
        check(len(buf) and not len(buf) % SECTOR, 'bad recorder payload')
        for i in range(0, len(buf), SECTOR):
            pos = lba * SECTOR + i
            if not lo <= pos < pos + SECTOR <= hi:
                lo, hi, label = next((r for r in ranges if r[0] <= pos < pos + SECTOR <= r[1]), (0, 0, ''))
                check(label, 'request outside acquired geometry')
            page, rel = divmod(pos, PAGE)
            seen.setdefault(page, {})[rel] = (label, buf[i:i + SECTOR])
        check(len(seen) <= MAX_PAGES, 'oversized capture')
    wanted = pages | set(seen)
    check(seen and len(wanted) <= MAX_PAGES, 'empty or oversized replay')
    unique, different = Counter(), Counter()
    for page in sorted(wanted):
        data = bytearray(before(page))
        for rel, (name, new) in seen.get(page, {}).items():
            check(rel + SECTOR <= len(data), 'short baseline')
            unique[name] += 1
            if data[rel:rel + SECTOR] != new:
                different[name] += 1
            data[rel:rel + SECTOR] = new
        check(data == after(page), 'closed layer does not match exact sector replay')
    return dict(readback=True, pages=len(wanted), unique_sectors=unique, changed_sectors=different)


def readback(root, parent, child, stats, scratch):
    mapping = json.loads(child.tool('map', '--output=json', '-f', 'qcow2', child.path))
    pages = allocated_pages(mapping, child.size)
    repeated = Counter()
    with (root / 'emmc-writes.bin').open('rb', buffering=PAGE) as stream:
        result = replay(audit.recorded(stream, child.size, repeated), {**child.areas, **child.partitions}, pages,
                        lambda n: read_page(parent, n, scratch), lambda n: read_page(child, n, scratch))
    check(repeated == stats['recorder'], 'recorder changed')
    return result


@contextmanager
def machine(folder, parent, opts, *, install, retained=None):
    """One disposable VM. Cold cases must use normal GPIOs, even with a retained stick."""
    check(not (install and retained is not None), 'no forced entry with retained media')
    route = ota.PROFILE if install else NO_DRIVE
    if retained is not None:
        route = 'after-cut-retained'
    folder.mkdir(exist_ok=False)
    spl = chain.prepare_spl(parent.read(0, 256 << 10, folder))
    vm = chain.Run(folder / 'guest', opts, parent, spl, cpus=8, thread='multi', log_emmc=True,
                   gpio=lab.KEY if install else chain.GPIO_LEVELS,
                   recovery_usb=route, retained=retained)
    try:
        yield vm
    finally:
        if vm.process.poll() is None:
            try:
                vm.qmp('quit')
            except (OSError, chain.ChainError):
                pass
            vm.process.wait(timeout=35)
        keep = [(vm.folder / 'disk.qcow2', 'after.qcow2'), (vm.emmc_log, 'emmc-writes.bin')]
        if vm.usb_medium is not None:
            keep.extend([(vm.usb_medium.log, 'usb-writes.bin'), (vm.usb_medium.overlay, 'closed-stick.qcow2')])
        for source, target in keep:
            check(source.is_file() and not (folder / target).exists(), 'missing or occupied evidence')
            source.rename(folder / target)
        vm.close()
        check(vm.process.returncode == 0, 'abnormal QEMU termination')


def stop_guest(vm):
    """Exit a paused emulator, NOT via Android reboot, host signals or an in-guest reset."""
    state = vm.qmp('query-status')
    check(not state['running'] and state['status'] == 'paused', 'guest is not paused')
    vm.qmp('quit')
    check(vm.process.wait(timeout=35) == 0, 'QEMU did not drain cleanly')


def drain(observer):
    path = observer.run.folder / 'qemu.log'
    while observer.cursor < path.stat().st_size:
        prior = observer.cursor
        observer.update()
        check(observer.cursor > prior, 'stalled trace reader')


def cut_guest(folder, parent, opts, recovery, result, save):
    kernel = trial.Observer(recovery)
    with machine(folder, parent, opts, install=True) as vm:
        progress = trial.Progress(vm, parent, result)
        start = vm.wait('recovery', 0, kernel, trace_reset=True)
        check(not start['permanent'] and all(name in start['reached'] for name, _ in chain.STAGES) and
                  not chain.check_guest(start['messages'], 'recovery'), 'no intact recovery')
        result.update(reached=start['reached'], phase='recovery reading the verified medium')
        save()
        service = previous = saved = time.monotonic()
        vm.qmp('cont')
        while vm.process.poll() is None:
            now = time.monotonic()
            check(now - service < 3600 and shutil.disk_usage(folder).free >= 12 << 30,
                      'limit before planned interruption')
            progress.update()
            wanted = trigger(progress.counts)
            if wanted or now - previous >= 1:
                vm.qmp('stop')
                latest = kernel.messages(vm)
                check(not any('Kernel panic' in s for s in latest) and not progress.flags and
                          not any('sys.powerctl' in s for _, s in kernel.events), 'unexpected guest shutdown')
                if wanted:
                    result.update(trigger_observed=True, paused_s=round(time.monotonic() - vm.started, 2),
                                  phase='host pause, then exit without guest shutdown')
                    stop_guest(vm)
                    break
                vm.qmp('cont')
                previous = now
            if now - saved >= 10:
                saved = now
                save()
            time.sleep(0.1 if 'super' in progress.counts else 0.5)
        check(result.get('trigger_observed'), 'guest exited before planned interruption')
        drain(progress)
        check(trigger(progress.counts) and not vm.permanent_changes() and not progress.flags and
                  'reboot: Restarting system' not in vm.console(), 'not a controlled cut')
        result.update(guest=kernel.usb, types=sorted(kernel.boot_types), closed_usb=vm.usb_medium.inspect(),
                      phase='cut closed, not audited')
    save()


def closed_disk(root, parent, scratch):
    child = lab.inspect_layer(parent, root / 'after.qcow2', parent)
    child.tool('check', '-q', '-f', 'qcow2', child.path)
    child.verify_partitions(scratch)
    check(child.partitions == parent.partitions, 'GPT geometry changed')
    return child


def check_cut(root, parent, opts, result, scratch, *, retain_usb=False):
    child = closed_disk(root, parent, scratch)
    trace, maps, _ = audit.reconcile(root, child, opts.package.size)
    result.update(trace)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        result['closed'] = audit.closed_stick(opts.package.path, root / 'closed-stick.qcow2', Path(tmp), child.tool)
        if retain_usb:
            # Preserve the full guest-visible view including the dirty FAT, not the clean seed.
            target = scratch / 'retained-0.raw'
            check(not target.exists() and not target.is_symlink(), 'occupied retained USB view')
            (Path(tmp) / 'readback.raw').rename(target)
    check(all(result['closed_usb'].get(k) == v for k, v in result['closed'].items()),
              'independent USB readback mismatch')
    storage, usb, stick = trace['emmc'], trace['transport'], trace['stick']
    touched = set(storage['written_sectors']) | set(storage['erased_sectors'])
    guest = result['guest']
    events = ('host', 'storage', 'writable', 'capacity_3g', 'sda1_only', 'vfat_utf8')
    check(result['types'] == ['2'] and all(k in guest for k in events)
              and not any(k in guest for k in ('error', 'fat_error', 'unwanted_reset')), 'guest USB path')
    check(stick['all_read'] and not usb['faults'] and not usb['unfinished'] and
              usb['writes'] == stick['recorder']['records'] and usb['capacity'] and usb['sector_zero'],
              'USB transactions incomplete')
    check(result['closed_usb']['stock_package_unchanged'] and result['closed_usb']['seed_unchanged'] and
              all(result['closed_usb'][k] == stick[k] for k in ('accessed_at_epoch', 'final_dirty')),
              'USB replay and closed view differ')
    check(touched <= EARLY | HOUSEKEEPING | {'super'} and storage['untouched_protected'] and
              trigger({k: n * SECTOR for k, n in storage['written_sectors'].items()}), 'unexpected cut footprint')
    result['sectors'] = readback(root, parent, child, storage, scratch)
    result['bcb'] = read_command(child, scratch)
    check(result['bcb'] in ('clear', 'recovery-only', 'recovery-retry-one'), 'unrecognised restart command')
    with zipfile.ZipFile(opts.package.path) as package:
        result['verified_prefixes'] = []
        for part in sorted(EARLY):
            payload = package.read(ota.DIRECT[part])
            count = (len(payload) + SECTOR - 1) // SECTOR
            check(maps[part].count(1, 0, count) == count and
                      child.read(child.partitions[part][0], len(payload), scratch) == payload,
                      'early destination missing or incomplete')
            result['verified_prefixes'].append(part)
    result['super_unique_written'] = maps['super'].count(1) * SECTOR
    check(0 < result['super_unique_written'] < MAX_PREFIX and not any(maps['boot']) and not any(maps['socko']),
              'not an early partial installation')
    result['net_target_changes'] = {key: n for key, n in result['sectors']['changed_sectors'].items()
                                    if key in audit.TARGETS}
    result['phase'] = 'cut verified on closed media'
    return child


def restart_guest(folder, parent, opts, image, result, save, *, retained=None):
    """Cold boot the previous closed state. Never prescribe which partition must execute."""
    kernel = trial.Observer(image) if retained is not None else lab.RecoveryUsbLog(image)
    with machine(folder, parent, opts, install=False, retained=retained) as vm:
        progress = trial.Progress(vm, parent, result)
        if retained is not None:
            result['usb_at_start'] = retained.attachment(vm)
            save()
        start = vm.wait('init', 0, kernel, trace_reset=True)
        if retained is not None and vm.process.poll() is None:
            result['usb_at_init'] = retained.attachment(vm)
        latest = start['messages']
        reached = start['reached']
        result.update(phase='measuring cold route', reached=reached, metadata_events=metadata_events(latest))
        save()
        check(not start['permanent'] and all(name in reached for name, _ in chain.STAGES)
                  and 'init' in reached, 'cold chain incomplete')
        normal = chain.check_guest(latest, 'init') is None
        recovery = chain.check_guest(latest, 'recovery') is None
        if normal:
            # Do not let a missing recovery request, by itself, count as Android.
            section = latest[latest.index(chain.FIRST_INIT) + 1:latest.index(chain.SECOND_INIT)]
            result['mounts'] = sorted(chain.mounted_volumes(section))
            # The host probe emits its buffered trace only on clean QEMU exit.
            # Keep the five ring times even when the messages cross a second.
            result['clock'] = mount_clock(kernel.snapshot(vm))
            save()
            stop_guest(vm)
        else:
            # The service may start after the first observed second-stage init.
            since = saved = time.monotonic()
            if vm.process.poll() is None:
                vm.qmp('cont')
            while vm.process.poll() is None:
                progress.update()
                limit = 180
                if retained is not None:
                    # Do not turn a real install into a spurious three-minute timeout.
                    active = progress.usb['read_bytes_requested'] >= PAGE or audit.TARGETS.intersection(progress.counts)
                    limit = 10800 if active else 360
                    check(shutil.disk_usage(folder).free >= 12 << 30, 'scratch space guard')
                    if time.monotonic() - saved >= 10:
                        saved = time.monotonic()
                        save()
                check(time.monotonic() - since < limit, 'no resolved boot or restart in observation window')
                try:
                    vm.qmp('stop')
                    latest = kernel.messages(vm)
                    vm.qmp('cont')
                except (OSError, chain.ChainError) as error:
                    if not vm.completed_guest_reset(error):
                        raise
                    break
                check(not any('Kernel panic' in line for line in latest), 'panic after cut')
                if not recovery and chain.check_guest(latest, 'recovery') is None:
                    recovery = True
                    reached['recovery'] = round(time.monotonic() - vm.started, 1)
                time.sleep(1.0 if limit > 360 else 0.25)
        check(vm.process.wait(timeout=20) == 0, 'cold VM exit')
        drain(progress)
        console = vm.console()
        reset = lab.reset_evidence(console, progress.flags, latest)
        result.update(reset=reset, guest=kernel.usb, types=sorted(kernel.boot_types),
                      permanent=bool(vm.permanent_changes()), wall_s=round(time.monotonic() - vm.started, 1))
        check(not result['permanent'] and not reset['kernel_panic'], 'unsafe restart')
        if normal:
            check(not reset['kernel_restart'] and not reset['pmic_reset'] and not kernel.events,
                      'contradictory normal route')
            result['route'] = 'normal-init'
        else:
            requester = lab.recovery_requester(kernel.events, console, reset, ended=True)
            result['requester'] = requester
            check(recovery and requester['source'] == 'recovery', 'unattributed reset')
            result['route'] = 'recovery-reboot'
        result['phase'] = 'closed, not audited'
    save()


def prodnv_effect(root, parent, child, scratch):
    """Describe, but never exempt, an unexpected p1 touch during a cold start."""
    start, length = parent.partitions['prodnv']
    before, after = (disk.read(start, length, scratch) for disk in (parent, child))
    errors = (root / 'guest/messages.txt').read_text(encoding='utf-8', errors='replace')
    trace = (root / 'guest/qemu.log').read_text(encoding='utf-8', errors='replace')
    with (root / 'emmc-writes.bin').open('rb', buffering=PAGE) as stream:
        summary = audit.sd.analyse(before, after, start, child.size, stream, trace, errors)
    keep = ('strict_equal', 'requests', 'different_bytes', 'fields', 'unclassified_bytes',
            'unchanged_file_manifest', 'temporary_bytes', 'replay_matches_closed_child')
    return {key: summary[key] for key in keep}


def metadata_events(messages):
    """Aggregate host observations only; do not export kernel lines or identifiers."""
    ext4 = [s for s in messages if s.startswith('EXT4-fs (mmcblk0p42):')]
    return dict(recovery_complete=any('recovery complete' in s for s in ext4),
                mounted=any('mounted filesystem' in s for s in ext4),
                mount_return=any(s.startswith('init: [libfs_mgr]__mount(') and ',target=/metadata,' in s
                                 and ')=0: Success' in s for s in messages))


def mount_clock(records):
    """Collect this boot's p42 chronology; a log message is not an ext4 store."""
    events = {}
    for record in records:
        line = record.text.rstrip()
        if line == chain.FIRST_INIT:
            key = 'first_init'
        elif line == chain.SECOND_INIT:
            key = 'second_init'
        elif line.startswith('EXT4-fs (mmcblk0p42): recovery complete'):
            key = 'recovered'
        elif line.startswith('EXT4-fs (mmcblk0p42): mounted filesystem'):
            key = 'mounted'
        elif (line.startswith('init: [libfs_mgr]__mount(') and ',target=/metadata,' in line
              and ')=0: Success' in line):
            key = 'returned'
        else:
            continue
        check(key not in events, 'ambiguous p42 clock sample')
        events[key] = record.timestamp_ns
    check_clock_events(events)
    return dict(source=CLOCK_POLICY, guest_ns=events)


def check_clock_events(events):
    order = ['first_init', 'recovered', 'mounted', 'returned', 'second_init']
    check(isinstance(events, dict) and list(events) == order and
          all(type(v) is int and v > 0 for v in events.values()) and
          sorted(events.values()) == list(events.values()), 'p42 mount chronology')
    check(2_000_000_000 <= events['recovered'] < events['mounted'] < 380_000_000_000,
          'p42 clock domain')


def verify_clock(root, clock, *, archived_v0=False):
    """Bind the independent p42 probes to this boot. Never read the result disk.

    The only v0 caller is the read-only replay of an already accepted P3.4
    no-medium comparison. A missing probe on a new boot never selects v0.
    """
    from Emulation.QEMU import ext4_clock
    check(isinstance(clock, dict), 'missing p42 clock receipt')
    times = clock.get('guest_ns')
    check_clock_events(times)
    trace = root / 'guest/messages.txt'
    check(trace.is_file() and not trace.is_symlink() and trace.resolve().is_relative_to(root.resolve()),
          'missing or external p42 observations')
    if archived_v0:
        tick = times['mounted'] // 1_000_000_000
        check(set(clock) == {'mount_second', 'guest_ns'} and type(clock['mount_second']) is int and
              tick == clock['mount_second'] == times['recovered'] // 1_000_000_000 and
              trace.stat().st_size == 0, 'not a historical no-probe control')
        return clock, (tick, tick)
    check(clock.get('source') == CLOCK_POLICY, 'missing direct p42 clock source')
    measured = ext4_clock.observe(trace, times)
    resolved = dict(source=CLOCK_POLICY, guest_ns=times, ext4=measured)
    check(set(clock) == {'source', 'guest_ns'} or clock == resolved, 'saved p42 observation disagrees with trace')
    return resolved, (measured['s_mtime'], measured['s_wtime'])


def compare_metadata(reference, candidate):
    """A raw mismatch stays visible. Never ignore the two independent mount-time predictions."""
    check(len(reference) == len(candidate) == 16 << 20, 'incomplete comparison')
    return dict(same_as_control=reference == candidate,
                identical_outside_times=reference[:1068] == candidate[:1068] and reference[1076:] == candidate[1076:],
                different_clock_bytes=sum(a != b for a, b in zip(reference[1068:1076], candidate[1068:1076])))


def metadata_transaction(before, after, operations, *, mtime, wtime):
    """Recognise one particular pending V3 ext4 transaction, not arbitrary metadata writes.

    See Linux v4.14 fs/jbd2/recovery.c, and the ext4 journal, inode and superblock layouts.
    The journal uses big endian, ext4 little endian. This checker never replays to a disk.
    """
    from Scripts.inventory import u16, u32
    size = 4096
    check(len(before) == len(after) == 16 << 20, 'metadata partition size')
    fs = audit.volume(io.BytesIO(before), 128)
    sb = before[1024:2048]
    check(fs.replay_pending and u32(sb, 224) == 8 and fs.ino_count == fs.ino_per_group == 4096
          and struct.unpack_from('<3I', sb, 92) == (60, 70, 123), 'unexpected metadata filesystem')
    journal = fs.inode(8)
    check(u32(journal, 32) & 0x80000 and fs.inode_tables[0] == 4 and
          list(fs.extents(journal[40:100])) == [(0, 138 * size, 1024 * size)], 'unknown metadata journal')
    offset = 138 * size
    magic = 0xc03b3998
    seq, head = struct.unpack_from('>II', before, offset + 24)
    check(head == 1 and 0 < seq <= 0xfffffffd and
          struct.unpack_from('>II', before, offset) == (magic, 4) and
          struct.unpack_from('>III', before, offset + 12) == (size, 1024, 1) and
          not any(before[offset + 32:offset + 48]), 'not the expected JBD2 v2 geometry')
    desc = offset + head * size
    # One tag, final flag only, no other tags, revoke, escape or checksum format.
    check(struct.unpack_from('>IIIIHH', before, desc) == (magic, 1, seq, 4, 0, 8) and
          not any(before[desc + 20:desc + size]), 'unexpected metadata descriptor')
    check(struct.unpack_from('>III', before, desc + 2 * size) == (magic, 2, seq) and
          struct.unpack_from('>I', before, desc + 3 * size)[0] != magic, 'uncommitted or extra transaction')
    data = before[desc + size:desc + 2 * size]
    table = before[4 * size:5 * size]
    positions = set()
    for number in range(12, 18):
        inode = fs.inode(number)
        check(u16(inode, 0) >> 12 == 4 and not u32(inode, 32) & 0x200000, 'unexpected inode role')
        ctime = (number - 1) * fs.ino_size + 12
        positions.update(range(ctime, ctime + 4))
    check({i for i in range(size) if data[i] != table[i]} == positions, 'unexpected journal payload')

    expected = bytearray(before)
    expected[4 * size:5 * size] = data
    # The scan sees one committed transaction, then the kernel advances the next transaction ID.
    struct.pack_into('>II', expected, offset + 24, seq + 2, 0)
    # Predict both little-endian words BEFORE consulting either on-disk result.
    # Separate get_seconds calls may legitimately see different seconds. No
    # range of alternative bytes is accepted: predict each word exactly once.
    check(type(mtime) is int and type(wtime) is int and
          0 < u32(sb, 44) == u32(sb, 48) < mtime <= wtime < 380, 'not the V3 bench clock domain')
    struct.pack_into('<IIH', expected, 1024 + 44, mtime, wtime, u16(sb, 52) + 1)
    lifetime = struct.unpack_from('<Q', sb, 376)[0]
    struct.pack_into('<Q', expected, 1024 + 376, lifetime + 4)
    check(expected == after, 'unexplained metadata difference')

    # Check every recorded sector against its final contents, not only the net result.
    order = [block * 8 + i for block in (4, 0, 138) for i in range(8)]
    seen = 0
    for sector, payload in operations:
        pos = sector * SECTOR
        check(seen < len(order) and sector == order[seen] and payload == after[pos:pos + SECTOR],
              'unexpected metadata sector or intermediate value')
        seen += 1
    check(seen == len(order), 'incomplete metadata trace')
    changed = sum(a != b for sector in order for a, b in
                  zip(before[sector * SECTOR:(sector + 1) * SECTOR], after[sector * SECTOR:(sector + 1) * SECTOR]))
    return dict(clock_prediction_matches=True, committed_pending_transaction=True,
                journal_payload_equal=True, directory_ctimes=6,
                mount_count_delta=1, lifetime_kib_delta=4, sequence_delta=2, journal_start_after=0,
                needs_recovery_bit_still_set=True, sectors=seen, changed_bytes=changed, unaccounted_bytes=0)


def metadata_readback(root, parent, child, scratch, comparison, *, mtime, wtime):
    start, length = child.partitions['metadata']
    check(length == 16 << 20, 'metadata extent')
    before = parent.read(start, length, scratch)
    check(before == audit.acquired()['metadata'].read_bytes(), 'metadata differs before normal init')
    after = child.read(start, length, scratch)

    def sectors():
        with (root / 'emmc-writes.bin').open('rb', buffering=PAGE) as stream:
            for lba, payload in audit.recorded(stream, child.size, Counter()):
                relative = lba * SECTOR - start
                if relative + len(payload) > 0 and relative < length:
                    check(0 <= relative and relative + len(payload) <= length, 'request crosses p42')
                    for delta in range(0, len(payload), SECTOR):
                        yield (relative + delta) // SECTOR, payload[delta:delta + SECTOR]

    evidence = metadata_transaction(before, after, sectors(), mtime=mtime, wtime=wtime)
    if comparison is not None:
        evidence.update(compare_metadata(comparison.read(start, length, scratch), after))
    return evidence


def recorded_restart(root, parent, result, scratch, *, transfers=None):
    """Collect cold evidence without yet treating either USB path as checked."""
    child = closed_disk(root, parent, scratch)
    with (root / 'emmc-writes.bin').open('rb', buffering=PAGE) as block, \
            (root / 'guest/qemu.log').open('rb', buffering=PAGE) as trace:
        writes = audit.Writes(child, block)
        usb = lab.usb_transport(audit.usb_trace(trace, writes), transfers=transfers,
                                medium_bytes=ota.SIZE if transfers is not None else chain.USB_BYTES)
        stats = writes.finish()
    touched = set(stats['written_sectors']) | set(stats['erased_sectors'])
    result.update(transport=usb, emmc=stats, bcb=read_command(child, scratch),
                  targets_touched=sorted(touched & audit.TARGETS),
                  outside_housekeeping=sorted(touched - HOUSEKEEPING))
    result['sectors'] = readback(root, parent, child, stats, scratch)
    if 'prodnv' in touched:
        result['prodnv'] = prodnv_effect(root, parent, child, scratch)
    if 'great' in touched:
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            result['great'] = audit.great_effect(audit.acquired()['great'],
                                                 audit.read_image(child, 'great', Path(tmp)), writes.great_blocks)
    return child


def check_restart(root, parent, result, scratch, *, baseline=False, comparison=None, archived_v0=False):
    """Both the empty USB bus and all recorded eMMC requests must agree with the closed disk."""
    child = recorded_restart(root, parent, result, scratch)
    usb = result['transport']
    check(not any(usb[key] for key in ('reads', 'writes', 'faults', 'unfinished', 'capacity', 'connects'))
          and not set(result['guest']).difference({'controller', 'root_hub', 'host'}), 'unexpected USB activity')
    return check_restart_storage(root, parent, child, result, scratch, baseline=baseline,
                                 comparison=comparison, archived_v0=archived_v0)


def check_restart_storage(root, parent, child, result, scratch, *, baseline=False, comparison=None,
                          archived_v0=False):
    # A surprise is evidence to preserve for review, not an excuse for a further boot.
    stats = result['emmc']
    result['housekeeping_only'] = not result['outside_housekeeping']
    check(stats['untouched_protected'], 'protected data touched')
    if result['route'] == 'normal-init':
        check(baseline == (comparison is None), 'normal boot needs exactly one role')
        check(result['outside_housekeeping'] == ['metadata'] and not stats['erased_sectors'].get('metadata')
              and stats['written_sectors']['metadata'] == 24, 'unexpected normal boot footprint')
        clock, (mtime, wtime) = verify_clock(root, result.get('clock'), archived_v0=archived_v0)
        result['clock'] = clock
        meta = metadata_readback(root, parent, child, scratch, comparison, mtime=mtime, wtime=wtime)
        result['metadata'] = meta
        check(baseline or meta['identical_outside_times'], 'unexpected metadata difference from control')
    else:
        check(not baseline and result['route'] == 'recovery-reboot' and result['housekeeping_only'],
              'unexpected recovery writes or route')
    check(result['bcb'] in ('clear', 'recovery-only', 'recovery-retry-one'), 'unknown follow-up command')
    result['phase'] = 'closed and verified'
    return child


def load_control(folder):
    check(folder.is_dir() and not (folder / 'STOPPED.json').exists(), 'no completed positive trial')
    files = (folder / 'observation.json', folder / 'audit.json')
    check(all(p.is_file() and not p.is_symlink() and p.stat().st_size < PAGE for p in files),
              'missing or invalid control reports')
    obs, result = (json.loads(p.read_bytes()) for p in files)
    check(control_passed(obs, result), 'control or post-install boot did not pass')
    return dict(accepted=True, profile=obs['profile'], gates=len(result['gates']),
                cold_init=True, userdata=obs['userdata'])


def kernel_bytes(image):
    check(len(image) >= 48 and image[:8] == b'ANDROID!', 'expected Android boot image')
    size = struct.unpack_from('<I', image, 8)[0]
    page = struct.unpack_from('<I', image, 36)[0]
    check(0 < page < page + size <= len(image), 'invalid kernel bounds')
    return image[page:page + size]


def verified_inputs(stock, opts, scratch, report):
    lab.inspect_layer(stock, stock.path)
    entries = lab.sources(stock, scratch)
    report['ranges'] = len(entries)
    origin, offset, size = entries['recovery']
    image = stock.read(offset, size, scratch)
    check(image == origin.read_bytes(), 'recovery acquisition mismatch')
    normal = stock.read(*stock.partitions['boot'], scratch)
    check(kernel_bytes(image) == kernel_bytes(normal), 'cannot share kernel observer')
    report['common_kernel'] = True
    check(read_command(stock, scratch) == 'clear', 'nonempty reference bootloader message')
    opts.package = ota.verify(opts.ota, image, opts.openssl, scratch)
    report.update(package_verified=True, package_bytes=opts.package.size)
    return image


def normal_control(root, seed, opts, image, receipt, save, scratch):
    """A sibling of the planned cut, never the backing file for it."""
    folder = root / 'no-update'
    row = dict(phase='untouched control', before_bcb=read_command(seed, scratch))
    receipt.update(status='recording a normal start without an install', normal_control=row)
    save()
    check(row['before_bcb'] == 'clear', 'control has a command')
    restart_guest(folder, seed, opts, image, row, save)
    control = check_restart(folder, seed, row, scratch, baseline=True)
    check(row['route'] == 'normal-init' and row['bcb'] == 'clear', 'invalid comparison boot')
    return control


def cold_sequence(root, parent, opts, image, receipt, save, scratch, comparison):
    """Bounded sequence, one new layer per observed guest. Retain the original cut unchanged."""
    for n in (1, 2):
        folder = root / f'restart-{n}'
        before = lab.stamp(parent.path)
        row = dict(phase='cold boot', before_bcb=read_command(parent, scratch))
        receipt['restarts'].append(row)
        check(row['before_bcb'] in ('clear', 'recovery-only', 'recovery-retry-one'), 'unknown cold command')
        save()
        try:
            restart_guest(folder, parent, opts, image, row, save)
            child = check_restart(folder, parent, row, scratch, comparison=comparison)
        finally:
            row['parent_unchanged'] = before == lab.stamp(parent.path)
            save()
            check(row['parent_unchanged'], 'cold parent changed')
        if row['route'] == 'normal-init':
            check(row['bcb'] == 'clear', 'command not clear at normal boot')
            return
        parent = child
    raise lab.TrialError('normal init not reached in two cold observations')


def experiment(opts, root, stock, receipt, save, scratch):
    image = verified_inputs(stock, opts, scratch, receipt)
    receipt['status'] = 'separate synthetic F2FS seed'
    save()
    seed, user = ota.new_userdata(stock, root, opts.make_f2fs)
    receipt['userdata'] = user
    check(user == receipt['control']['userdata'], 'different userdata geometry from control')
    initial = lab.stamp(seed.path)
    try:
        control = normal_control(root, seed, opts, image, receipt, save, scratch)
        check(lab.stamp(seed.path) == initial, 'control changed seed')
        control_stamp = lab.stamp(control.path)
        folder = root / 'cut'
        cut = receipt['cut']
        receipt['status'] = 'independent signed reinstall'
        save()
        cut_guest(folder, seed, opts, image, cut, save)
        receipt['status'] = 'closed cut audit'
        save()
        interrupted = check_cut(folder, seed, opts, cut, scratch)
        frozen = lab.stamp(interrupted.path)
        try:
            receipt['status'] = 'cold observation without USB medium'
            save()
            cold_sequence(root, interrupted, opts, image, receipt, save, scratch, control)
        finally:
            receipt['cut_unchanged'] = lab.stamp(interrupted.path) == frozen
            receipt['normal_control_unchanged'] = lab.stamp(control.path) == control_stamp
            check(receipt['cut_unchanged'] and receipt['normal_control_unchanged'], 'cut or control changed')
    finally:
        receipt['seed_unchanged'] = lab.stamp(seed.path) == initial
        check(receipt['seed_unchanged'], 'seed changed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('exe', 'ota', 'openssl', 'make-f2fs', 'control', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    opts = parser.parse_args()
    opts.console, opts.action, opts.quiet, opts.seconds = False, 'verify', 100, 380
    for name in ('exe', 'ota', 'openssl', 'make_f2fs'):
        path = getattr(opts, name).resolve(strict=True)
        check(path.is_file(), 'expected an existing file')
        setattr(opts, name, path)
    base = lab.emmc.BASE_IMAGE.resolve(strict=True)
    private = (base.parents[2] / 'tmp').resolve(strict=True)
    control = opts.control.resolve(strict=True)
    root = opts.output.resolve()
    check(control.is_relative_to(private) and root.is_relative_to(private) and
              not root.is_relative_to(control) and root.parent.is_dir() and ',' not in str(root) and
              not root.exists() and not opts.output.is_symlink(), 'use a new, separate private folder')
    check(shutil.disk_usage(root.parent).free >= 20 << 30, 'insufficient private scratch space')
    from Emulation.QEMU.ext4_clock import require_probe
    require_probe(opts.exe)
    receipt = dict(control=load_control(control), status='preflight', cut={}, restarts=[], clock_policy=CLOCK_POLICY,
                   observed=False, scope='same-build guest interruption with drained I/O, not physical power loss')
    root.mkdir(exist_ok=False)
    started = time.monotonic()

    def save():
        receipt['wall_s'] = round(time.monotonic() - started, 1)
        lab.record(root / 'report.json', receipt)

    save()
    try:
        check(base.is_file() and base.suffix == '.qcow2', 'reference file required')
        before = lab.stamp(base)
        source = lab.stamp(opts.ota)
        check(before[0] == known(base.name) and source[0] == known(ota.RECORD), 'reference mismatch')
        try:
            stock = chain.Disk(base, opts.exe, lab.emmc.QEMU_IMG)
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                experiment(opts, root, stock, receipt, save, Path(tmp))
        finally:
            receipt['base_unchanged'] = lab.stamp(base) == before
            receipt['ota_unchanged'] = lab.stamp(opts.ota) == source
            check(receipt['base_unchanged'] and receipt['ota_unchanged'], 'control source changed')
        receipt.update(status='normal second-stage init observed after interruption', observed=True)
    except Exception as error:
        receipt.update(status='incomplete; review evidence', failure=type(error).__name__)
        raise
    finally:
        save()
    print('Cold routes:', [r['route'] for r in receipt['restarts']])
    print('Not proof of repair, rollback, inter-version safety or physical recovery.')


if __name__ == '__main__':
    main()
