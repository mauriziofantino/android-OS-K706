#!/usr/bin/env python3
"""P3.5: retain the exact in-use USB state across cold boots without a clean unmount.

One side is a verified P3.4 no-medium pair. The other starts at its exact same
closed cut. No user-supplied device, recovery command, forced key, direct payload
execution, guest modification or RAM state. This is not a power-rail experiment.
"""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import boot_chain as chain
from Emulation.QEMU import ota_audit as audit
from Emulation.QEMU import ota_interruption as cut
from Emulation.QEMU import recovery_ota as ota
from Emulation.QEMU import restore_trials as lab
from Scripts.known_digests import known


SECTOR = ota.SECTOR
ROLE_WRITE = re.compile(rb'sprd-musb: write offset=(060|34b) value=([0-9a-f]{2})\b')


def check(ok, reason):
    if not ok:
        raise ValueError('P3.5: ' + reason)


def role_evidence(lines):
    """Session alone does not enable this model's host port. Record requests in order."""
    session = forced = both = False
    counts = Counter()
    for line in lines:
        if b'sprd-musb:' not in line:
            continue
        counts['trace'] += 1
        counts['connect'] += int(b'sprd-musb: connect mask=' in line)
        counts['disconnect'] += int(b'sprd-musb: disconnect' in line)
        match = ROLE_WRITE.search(line)
        if match:
            high = bool(int(match[2], 16) & 1)
            if match[1] == b'060':
                session = high
                counts['session'] += int(high)
            else:
                forced = high
                counts['force_host'] += int(high)
            both |= session and forced
    return dict(trace_lines=counts['trace'], session_requests=counts['session'], force_requests=counts['force_host'],
                both_requested=both, connect_events=counts['connect'], disconnect_events=counts['disconnect'])


def media_activity(transfers, size):
    """Coverage is of completed reads, not bytes of the package demonstrably consumed by an updater."""
    check(0 < size <= ota.SIZE - ota.FILE_LBA * SECTOR, 'package extent')
    total = (size + SECTOR - 1) // SECTOR
    spans = []
    commands = []
    regions = set()
    landmark = {'mbr': 0, 'bpb': ota.START, 'fat1': ota.FAT1, 'fat2': ota.FAT2, 'directory': ota.ROOT}
    reads = 0
    for kind, lba, length in transfers:
        stop = lba + length
        check(kind in ('read', 'write') and 0 <= lba < stop <= ota.SECTORS, 'USB transfer bounds')
        if kind == 'write':
            commands.append((lba, length))
            continue
        reads += 1
        regions.update(name for name, index in landmark.items() if lba <= index < stop)
        lo, hi = max(lba - ota.FILE_LBA, 0), min(stop - ota.FILE_LBA, total)
        if lo < hi:
            spans.append((lo, hi))
    covered = end = 0
    for lo, hi in sorted(spans):
        covered += max(0, hi - max(end, lo))
        end = max(end, hi)
    return dict(reads=reads, read_regions=sorted(regions), archive_sectors=covered, total_sectors=total,
                all_archive_sectors=covered == total), commands


def replay_usb(stream, commands, size, first, last, *, unchanged, allocated):
    """Do not reset the FAT mount bit or the short-name access date on a cold start."""
    first_state = ota.check_header(first, size, mounted=True)
    last_state = ota.check_header(last, size, mounted=True)
    image = bytearray(first)
    history = [int(first_state['final_dirty'])]
    counts = Counter()
    length = stream.seek(0, 2)
    stream.seek(0)
    # blklogwrites on this QEMU can leave a genuinely empty log before any request.
    # An empty log on its own is NOT accepted as absence of writes.
    records = audit.recorded(stream, ota.SIZE, counts) if length else ()
    n = 0
    for lba, data in records:
        check(n < len(commands) and commands[n] == (lba, 1) and len(data) == SECTOR, 'USB recorder mismatch')
        check(lba in (ota.START, ota.ROOT), 'unexpected USB destination')
        image[lba * SECTOR:(lba + 1) * SECTOR] = data
        state = ota.check_header(image, size, mounted=True)
        history.append(int(state['final_dirty']))
        n += 1
    check(n == len(commands) and image == last, 'USB write replay does not reproduce the closed view')
    if not n:
        check(unchanged and not allocated, 'missing USB writer or unrecorded allocation')
    return dict(initial=first_state, final=last_state, dirty_history=history, writes=n, flushes=counts['flushes'],
                empty_log=not length, data_allocated=allocated, full_view_equal=unchanged, replay_matches=True)


def audit_media(root, medium, prior, transfers, row):
    """Independently reconstruct the next entire USB view on a fresh temporary path."""
    transport = row['transport']
    check(row.get('usb_at_start') == row.get('usb_at_init') and
          row.get('usb_at_init') == dict(devices=1, attached=True, port=1, writable_recorder=True),
          'missing device presence evidence')
    check(not transport['faults'] and not transport['unfinished'], 'incomplete USB transport')
    activity, commands = media_activity(transfers, medium.package.size)
    check(len(commands) == transport['writes'] and transport['reads'] == activity['reads'], 'USB operation count')
    with (root / 'guest/qemu.log').open('rb') as lines:
        role = role_evidence(lines)
    row.update(role=role, access=activity)
    check(role['trace_lines'] and role['connect_events'] == transport['connects'] and not role['disconnect_events'],
          'missing or discontinuous port evidence')
    check(not transport['connects'] or role['both_requested'], 'unexplained USB link')
    check(not (transport['reads'] or transport['writes'] or transport['capacity']) or transport['connects'],
          'SCSI transfer without an observed link')
    state = medium.read_closed(root)
    mapping = json.loads(medium.tool('map', '--output=json', '-f', 'qcow2', root / 'closed-stick.qcow2'))
    allocated = cut.allocated_pages(mapping, ota.SIZE)
    current = lab.stamp(medium.view)
    check(lab.stamp(medium.seed) == prior, 'USB parent changed')
    with medium.seed.open('rb') as first, medium.view.open('rb') as last, (root / 'usb-writes.bin').open('rb') as log:
        limit = ota.FILE_LBA * SECTOR
        effect = replay_usb(log, commands, medium.package.size, first.read(limit), last.read(limit),
                            unchanged=current[:2] == prior[:2], allocated=bool(allocated))
    check(effect['initial'] == medium.initial and effect['final'] == state, 'FAT and recorder differ')
    row['medium'] = effect
    return current


def frozen_pair(source, control):
    """Validate a completed comparison; a stopped, negative or partial diagnostic is never a boot source."""
    path = source / 'report.json'
    check(not (source / 'STOPPED.json').exists() and path.is_file() and not path.is_symlink()
          and path.stat().st_size < cut.PAGE, 'private frozen report required')
    proof = json.loads(path.read_bytes())
    check(proof.get('observed') is True and proof.get('control') == control and proof.get('ranges') == 49
          and proof.get('package_verified') is True and proof.get('common_kernel') is True,
          'no matching signed control')
    stable = ('base_unchanged', 'ota_unchanged', 'seed_unchanged', 'cut_unchanged', 'normal_control_unchanged')
    check(all(proof.get(f) is True for f in stable), 'unverified ancestors')
    normal = proof['normal_control']
    check(normal['route'] == 'normal-init' and normal['metadata']['clock_prediction_matches'] is True,
          'no clean normal comparison')
    evidence = proof['cut']
    check(evidence['phase'] == 'cut verified on closed media' and evidence['trigger_observed'] is True
          and evidence['bcb'] == 'recovery-retry-one' and not evidence['net_target_changes']
          and evidence['stick']['states'] == [0, 1] and evidence['stick']['all_read'] is True
          and evidence['closed']['final_dirty'] is True and evidence['closed']['accessed_at_epoch'] is True,
          'not the intended dirty USB cut')
    rows = proof['restarts']
    check([r['route'] for r in rows] == ['recovery-reboot', 'normal-init'] and
          all(r['parent_unchanged'] and not r['targets_touched'] and r['bcb'] == 'clear' for r in rows)
          and rows[0]['before_bcb'] == evidence['bcb'] and rows[0]['requester']['source'] == 'recovery',
          'incomplete no-stick comparison')
    # Only an already successful P3.4 source with BOTH old-style clock records
    # can use the historical decoder. A missing new trace never selects it.
    check('clock_policy' not in proof or proof['clock_policy'] == cut.CLOCK_POLICY,
          'unknown P3.4 clock policy')
    for row in (normal, rows[-1]):
        clock = row.get('clock', {})
        if 'clock_policy' in proof:
            check(clock.get('source') == cut.CLOCK_POLICY and 'ext4' in clock, 'incomplete direct control')
        else:
            check(set(clock) == {'guest_ns', 'mount_second'}, 'mixed historical and direct controls')
    return proof


def evidence_files(source, control):
    yield control / 'observation.json'
    yield control / 'audit.json'
    yield source / 'report.json'
    yield source / 'user-seed/disk.qcow2'
    yield source / 'user-seed/userdata.sparse'
    yield source / 'cut/closed-stick.qcow2'
    yield source / 'cut/usb-writes.bin'
    for name in ('no-update', 'restart-1', 'restart-2'):
        yield source / name / 'guest/messages.txt'
    for name in ('cut', 'no-update', 'restart-1', 'restart-2'):
        for entry in ('after.qcow2', 'emmc-writes.bin', 'guest/qemu.log'):
            yield source / name / entry


def paired_inputs(opts, base, scratch, reference, receipt):
    source = opts.interrupted
    image = cut.verified_inputs(base, opts, scratch, receipt)
    seed_folder = source / 'user-seed'
    seed = lab.inspect_layer(base, seed_folder / 'disk.qcow2', base)
    seed.tool('check', '-q', '-f', 'qcow2', seed.path)
    check(ota.seed_check(base, seed, seed_folder, scratch=scratch) == reference['userdata']
          == receipt['control']['userdata'], 'synthetic seed mismatch')
    # check_cut reconstructs the actual private top with an explicit read-only backing chain.
    # Its separately recreated clean seed is destroyed, never attached to a cold guest.
    prior = deepcopy(reference['cut'])
    frozen = cut.check_cut(source / 'cut', seed, opts, prior, scratch, retain_usb=True)
    check(prior == reference['cut'], 'the frozen pair no longer reproduces its receipt')
    with (source / 'cut/guest/qemu.log').open('rb') as lines:
        key_role = role_evidence(lines)
    check(key_role['both_requested'] and key_role['connect_events'] and prior['transport']['reads'],
          'original positive USB path unconfirmed')
    receipt['cut'] = dict(bcb=prior['bcb'], super_bytes=prior['super_unique_written'],
                          early_prefixes=len(prior['verified_prefixes']), dirty=prior['closed']['final_dirty'],
                          trigger_host_s=prior['paused_s'], archive_sectors=prior['stick']['covered_sectors'],
                          role=key_role, original_writes=prior['stick']['recorder']['records'],
                          target_changes=prior['net_target_changes'], emmc_requests=prior['emmc']['controller'])
    normal = deepcopy(reference['normal_control'])
    archived = 'clock_policy' not in reference
    receipt['comparison_clock_policy'] = 'archived-printk-v0' if archived else cut.CLOCK_POLICY
    control = cut.check_restart(source / 'no-update', seed, normal, scratch, baseline=True, archived_v0=archived)
    check(normal == reference['normal_control'], 'different no-update accounting')
    parent = frozen
    for index, old in enumerate(reference['restarts'], 1):
        row = deepcopy(old)
        parent = cut.check_restart(source / f'restart-{index}', parent, row, scratch,
                                   comparison=control, archived_v0=archived)
        check(row == old, 'different no-stick accounting')
    receipt['paired_input_verified'] = True
    return image, frozen, control


def compare_pair(row, old):
    """Compare observations, not just a shared exit status. Differences are results, not edits."""
    cols = ('route', 'types', 'bcb', 'before_bcb', 'targets_touched', 'outside_housekeeping', 'mounts')
    comparisons = {key: row.get(key) == old.get(key) for key in cols}
    comparisons['requester'] = row.get('requester', {}).get('source') == old.get('requester', {}).get('source')
    for key in ('written_sectors', 'erased_sectors'):
        comparisons[key] = row['emmc'][key] == old['emmc'][key]
    return dict(without_usb=old['route'], with_usb=row['route'], same=comparisons,
                without_usb_host_s=old['wall_s'], with_usb_host_s=row['wall_s'])


def cold_pair(root, parent, opts, image, reference, comparison, receipt, save, scratch):
    """Retain both exact media, with no command line to choose a guest route or insert a fresh stick."""
    drive = scratch / 'retained-0.raw'
    current = lab.stamp(drive)
    for index in (1, 2):
        folder = root / f'restart-{index}'
        row = dict(phase='preparing cold observation', before_bcb=cut.read_command(parent, scratch))
        receipt['restarts'].append(row)
        if index == 1:
            check(row['before_bcb'] == 'recovery-retry-one', 'unexpected starting command')
        else:
            check(row['before_bcb'] in ('clear', 'recovery-only', 'recovery-retry-one'), 'unsafe restart request')
        check(lab.stamp(drive) == current, 'continuity of the retained USB image lost')
        save()
        medium = ota.RetainedMedium(scratch, opts.package, drive, parent.tool)
        row['initial_stick'] = medium.initial
        row['phase'] = 'cold boot with same USB medium'
        before = lab.stamp(parent.path)
        previous = current
        save()
        try:
            cut.restart_guest(folder, parent, opts, image, row, save, retained=medium)
            transfers = []
            child = cut.recorded_restart(folder, parent, row, scratch, transfers=transfers)
            current = audit_media(folder, medium, previous, transfers, row)
            row['comparison'] = compare_pair(row, reference['restarts'][index - 1])
            save()
            cut.check_restart_storage(folder, parent, child, row, scratch, comparison=comparison)
            check(not row['targets_touched'], 'renewed update activity requires a separate audit')
        finally:
            row['parent_unchanged'] = lab.stamp(parent.path) == before
            row['usb_parent_unchanged'] = lab.stamp(drive) == previous
            save()
            check(row['parent_unchanged'] and row['usb_parent_unchanged'], 'cold ancestor changed')
        if row['route'] == 'normal-init':
            check(row['bcb'] == 'clear', 'command remains at normal init')
            return
        parent, drive = child, medium.view
    raise lab.TrialError('two recovery restarts; no observed normal init')


def port_control(opts, stock, scratch):
    """Independent positive transport control. QTest does not run a guest CPU or attach an eMMC."""
    from Emulation.QEMU import check_boot_chain as bench
    probe = bench.RecoveryUsb()
    source = scratch / 'retained-0.raw'
    original = lab.stamp(source)
    medium = ota.RetainedMedium(scratch, opts.package, source, stock.tool)
    sectors = (opts.package.size + SECTOR - 1) // SECTOR
    samples = {'mbr': 0, 'bpb': ota.START, 'fsinfo': ota.START + 1, 'backup_bpb': ota.START + 6,
               'fat1': ota.FAT1, 'fat2': ota.FAT2, 'directory': ota.ROOT, 'first': ota.FILE_LBA,
               'middle': ota.FILE_LBA + sectors // 2, 'last': ota.FILE_LBA + sectors - 1}
    previous = bench.EXE
    try:
        bench.EXE = opts.exe
        with bench.Machine(*medium.args(), machine=probe.MACHINE, cpus=8) as probe.m:
            # Existing QTest first waits with only SESSION and requires no connection.
            # It then sets the host bit on this separate, CPU-free controller.
            probe.ready_storage(sectors=ota.SECTORS)
            with source.open('rb') as expected:
                for name, lba in samples.items():
                    cdb = struct.pack('>BBIBHB', 0x28, 0, lba, 0, 1, 0)
                    observed = probe.scsi(cdb, SECTOR)
                    expected.seek(lba * SECTOR)
                    check(len(observed) == SECTOR and observed == expected.read(SECTOR), 'USB sample: ' + name)
    finally:
        bench.EXE = previous
    medium.validate_layer()
    medium.tool('check', '-q', '-f', 'qcow2', medium.overlay)
    mapping = json.loads(medium.tool('map', '--output=json', '-f', 'qcow2', medium.overlay))
    check(not cut.allocated_pages(mapping, ota.SIZE), 'unexpected control allocation')
    check(lab.stamp(source) == original, 'control parent changed')
    return dict(cpu_execution=False, session_alone_no_link=True, host_link=True, enumerated=True,
                capacity_sectors=ota.SECTORS, sector_bytes=SECTOR, samples=list(samples),
                initial=medium.initial, no_data_allocated=True, source_unchanged=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('exe', 'ota', 'openssl', 'control', 'interrupted', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--port-control', action='store_true',
                        help='QTest only: verify the post-cut medium on a separate controller, no guest boot')
    opts = parser.parse_args()
    opts.console, opts.action, opts.quiet, opts.seconds = False, 'verify', 100, 380
    base = lab.emmc.BASE_IMAGE.resolve(strict=True)
    private = (base.parents[2] / 'tmp').resolve(strict=True)
    for name in ('exe', 'ota', 'openssl'):
        path = getattr(opts, name).resolve(strict=True)
        check(path.is_file(), 'existing regular file required')
        setattr(opts, name, path)
    root = opts.output.resolve()
    check(root.is_relative_to(private) and root.parent.is_dir() and ',' not in str(root) and
          not root.exists() and not opts.output.is_symlink(), 'new private directory required')
    for name in ('control', 'interrupted'):
        path = getattr(opts, name).resolve(strict=True)
        check(path.is_dir() and path.is_relative_to(private) and not root.is_relative_to(path),
              'isolated trial evidence required')
        setattr(opts, name, path)
    check(not opts.interrupted.is_relative_to(opts.control) and not opts.control.is_relative_to(opts.interrupted),
          'separate reference trials required')
    check(shutil.disk_usage(private).free >= 35 << 30, 'insufficient scratch for a possible full install')
    if not opts.port_control:
        from Emulation.QEMU.ext4_clock import require_probe
        require_probe(opts.exe)
    control = cut.load_control(opts.control)
    reference = frozen_pair(opts.interrupted, control)
    receipt = dict(status='preflight', control=control, observed=False, restarts=[],
                   scope='same frozen cut, stick retained on both cold starts; not proof of repair')
    if not opts.port_control:
        receipt['clock_policy'] = cut.CLOCK_POLICY
    root.mkdir(exist_ok=False)
    started = time.monotonic()

    def save():
        receipt['wall_s'] = round(time.monotonic() - started, 1)
        lab.record(root / 'report.json', receipt)

    save()
    try:
        files = list(evidence_files(opts.interrupted, opts.control))
        check(all(f.is_file() and not f.is_symlink() and f.resolve(strict=True).is_relative_to(private)
                  for f in files), 'missing private comparison input')
        before = {f: lab.stamp(f) for f in files}
        check(cut.load_control(opts.control) == control and frozen_pair(opts.interrupted, control) == reference,
              'source receipt changed during preflight')
        original = lab.stamp(base)
        source = lab.stamp(opts.ota)
        check(base.suffix == '.qcow2' and original[0] == known(base.name) and source[0] == known(ota.RECORD),
              'unknown reference image or archive')
        try:
            stock = chain.Disk(base, opts.exe, lab.emmc.QEMU_IMG)
            receipt.update(status='checking closed pair', comparison_files=len(before))
            save()
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                scratch = Path(tmp)
                image, frozen, comparison = paired_inputs(opts, stock, scratch, reference, receipt)
                if opts.port_control:
                    receipt.update(status='independent QTest USB control', scope='USB transport only, no boot')
                    save()
                    receipt['port_control'] = port_control(opts, stock, scratch)
                else:
                    receipt['status'] = 'cold start with retained media'
                    save()
                    cold_pair(root, frozen, opts, image, reference, comparison, receipt, save, scratch)
        finally:
            receipt['base_unchanged'] = original == lab.stamp(base)
            receipt['ota_unchanged'] = source == lab.stamp(opts.ota)
            receipt['comparison_unchanged'] = all(lab.stamp(f) == mark for f, mark in before.items())
            check(receipt['base_unchanged'] and receipt['ota_unchanged'] and receipt['comparison_unchanged'],
                  'a source or comparison changed')
        if opts.port_control:
            # Never make a firmware-free control look like another completed cold route.
            receipt.update(port_verified=True, status='independent USB control completed')
        else:
            receipt.update(observed=True, status='cold route observed to second-stage init')
    except Exception as error:
        receipt.update(status='incomplete; review evidence', failure=type(error).__name__)
        raise
    finally:
        save()
    if opts.port_control:
        print('Verified QTest sector samples:', len(receipt['port_control']['samples']))
        return
    print('Observed cold routes with port occupied:', [row['route'] for row in receipt['restarts']])
    print('Unique archive sectors read:', [row['access']['archive_sectors'] for row in receipt['restarts']])
    print('This route is not proof of an installation, rollback or physical recovery.')


if __name__ == '__main__':
    main()
