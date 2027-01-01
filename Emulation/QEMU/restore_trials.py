#!/usr/bin/env python3
"""K706 P3: restore from acquired V3 bytes into disposable virtual disks only.

The stock image and the acquisition are inputs, never targets. A fresh report is required.
The host does the copying. Starting the stock recovery service is not proof of self-repair.
"""
import argparse
import concurrent.futures
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation import emmc
from Emulation.QEMU import boot_chain as chain
from Emulation.QEMU import prodnv_audit


class TrialError(Exception):
    """The run did not establish the required facts."""


def require(condition, message):
    if not condition:
        raise TrialError(message)


def stamp(path):
    before = path.stat()
    with path.open('rb') as stream:
        value = hashlib.file_digest(stream, 'sha256').hexdigest()
    after = path.stat()
    require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
            'input changed while it was being read')
    return value, after.st_size, after.st_mtime_ns


def compare(disk, other, *, equal=True):
    """Compare the entire guest-visible address space, including gaps and synthetic userdata."""
    require(disk.size == other.size, 'virtual size changed')
    result = subprocess.run(
        [str(disk.qemu_img), 'compare', '-q', '-f', 'qcow2', '-F', 'qcow2', str(disk.path), str(other.path)],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=600
    )
    require(result.returncode in (0, 1), 'disk comparison failed, not a data mismatch')
    require((result.returncode == 0) == equal, 'unexpected virtual contents')


def sources(disk, scratch):
    disk.verify_partitions(scratch)
    sectors, size, items = emmc.plan()
    require(sectors == 244252672 and disk.size == size, 'reference size')
    areas = {**disk.areas, **disk.partitions}
    del areas['userdata']
    aliases = {'gpt-primary': 'gpt', 'gpt-secondary': 'gpt_backup'}
    entries = {}
    end = 0
    for name, source, offset, length in sorted(items, key=lambda row: row[2]):
        area = aliases.get(name, name)
        require(area in areas and area not in entries, 'unexpected or repeated V3 area')
        start, extent = areas[area]
        require(start == offset and (length == extent or area == 'gpt' and length >= extent),
                'source range does not match reference: ' + area)
        require(end <= offset < offset + length <= size, 'overlapping or out-of-bounds V3 area')
        end = offset + length
        source = source.resolve(strict=True)
        require(source.is_file() and source.stat().st_size == length, 'wrong source size: ' + area)
        require(',' not in str(source), 'comma in input path')
        disk.tool('compare', '-q', '--image-opts', f'driver=raw,file.driver=file,file.filename={source}',
                  emmc.region(disk.path, offset, length))
        entries[area] = (source, offset, length)
    require(entries.keys() == areas.keys() and len(entries) == 49, 'incomplete V3 coverage')
    return entries


def inspect_layer(reference, path, parent=None):
    disk = chain.Disk(path, reference.exe, reference.qemu_img)
    info = json.loads(disk.tool('info', '--output=json', '-f', 'qcow2', path))
    require(disk.format == 'qcow2' and disk.size == reference.size, 'wrong medium')
    if parent is None:
        require('backing-filename' not in info, 'unexpected backing file')
    else:
        require('full-backing-filename' in info and Path(info['full-backing-filename']).samefile(parent.path),
                'not a child of the intended state')
    disk.partitions = reference.partitions.copy()
    return disk


def rebuild(reference, entries, folder):
    """No backing file. Never call emmc.build(), which targets the lab base."""
    target = folder / 'rebuilt.qcow2'
    require(not target.exists() and not target.is_symlink(), 'reused target')
    reference.tool('create', '-q', '-f', 'qcow2', target, reference.size)
    clean = inspect_layer(reference, target)
    for name, (source, offset, length) in entries.items():
        clean.tool('convert', '-n', '-f', 'raw', source, '--target-image-opts',
                   emmc.region(clean.path, offset, length))
    clean.tool('check', '-q', '-f', 'qcow2', clean.path)
    clean.verify_partitions(folder)
    compare(clean, reference)
    return clean


def region_equal(child, parent, offset, length, scratch):
    """Read both complete logical ranges through the top-level QCOW2 drivers.

    A nested raw slice under --image-opts incorrectly disagreed for an empty
    overlay vs. its standalone backing file. Do not infer a change from that.
    A short read on either side is an error, even for two equal short reads.
    """
    require(0 <= offset < offset + length <= min(parent.size, child.size), 'invalid comparison range')
    before = parent.read(offset, length, scratch)
    after = child.read(offset, length, scratch)
    require(len(before) == len(after) == length, 'short guest comparison')
    return before == after


def observed_target(current, donor):
    require(len(current) == len(donor) and donor.strip(b'\0'), 'missing or empty target data')
    if current == donor:
        return 'matches V3'
    if not current.strip(b'\0'):
        return 'still zero'
    return 'changed, not V3'


def prodnv_delta(original, child):
    """Attribute changed bytes conservatively; never emit data, IDs or timestamps.

    Linux ext4 on-disk layout: docs.kernel.org/filesystems/ext4/super.html.
    Recognition does not exempt any byte from the separate exact comparison.
    """
    require(len(original) == len(child) and len(original) >= 2048, 'short prodnv sample')
    superblock = 1024
    magic = slice(superblock + 0x38, superblock + 0x3A)
    require(original[magic] == child[magic] == b'\x53\xef', 'unknown prodnv layout')
    fields = ((0x2C, 4, 'mount_time'), (0x30, 4, 'write_time'), (0x34, 2, 'mount_count'),
              (0x3A, 2, 'state'), (0x40, 4, 'last_check'), (0x88, 64, 'last_mount_path'),
              (0x178, 8, 'lifetime_kib'), (0x194, 4, 'error_count'), (0x3FC, 4, 'checksum'))
    labels = {superblock + index: name for offset, length, name in fields
              for index in range(offset, offset + length)}
    counts = {}
    blocks = set()
    for pos in range(0, len(original), 4096):
        a, b = original[pos:pos + 4096], child[pos:pos + 4096]
        if a == b:
            continue
        blocks.add(pos // 4096)
        for i, (old, new) in enumerate(zip(a, b)):
            if old != new:
                name = labels.get(pos + i, 'other')
                counts[name] = counts.get(name, 0) + 1
    return {'changed_bytes': sum(counts.values()), 'fields': counts,
            'blocks_4k': sorted(blocks), 'outside_superblock_equal':
            original[:1024] == child[:1024] and original[2048:] == child[2048:]}


def reset_evidence(console, log, messages):
    """A PMIC expiration alone does not tell us who asked the kernel to reset."""
    reboot = 'reboot: Restarting system' in console
    pmic = 'PMIC watchdog expired: guest reset ' in log
    return {'kernel_restart': reboot, 'pmic_reset': pmic,
            'kernel_and_pmic': reboot and pmic,
            'kernel_panic': 'Kernel panic' in console or any('Kernel panic' in line for line in messages),
            'power_control_seen': any('sys.powerctl' in line for line in messages),
            'recovery_exit_seen': any("Service 'recovery'" in line and 'exited' in line for line in messages)}


class RecoveryLog(chain.KernelLog):
    """Only for recovery-reset. Merge repeated printk snapshots by guest time and event."""

    def __init__(self, image):
        super().__init__(image)
        self.events = set()
        self.boot_types = set()

    def messages(self, run):
        records = self.snapshot(run)
        for record in records:
            line = record.text.rstrip()
            if line.startswith('init: ') and ('sys.powerctl' in line or "'recovery'" in line):
                self.events.add((record.timestamp_ns, line))
            if line.startswith('Kernel command line:'):
                for value in re.findall(r'\bandroidboot\.recovery\.type=(\S+)', line):
                    self.boot_types.add(value if value in ('0', '1', '2') else 'other')
        return [record.text.rstrip() for record in records]


# Only store names and guest times, not kernel lines, serials or USB payloads.
USB_EVENTS = {
    'controller': r'^musb-hdrc .*: MUSB HDRC host driver$',
    'root_hub': r'^hub 1-0:1\.0: USB hub found$',
    'host': r'^musb-sprd 5fff0000\.usb: is running as HOST$',
    'attached': r'^usb 1-1: new high-speed USB device number \d+ using musb-hdrc$',
    'storage': r'^usb-storage 1-1:1\.0: USB Mass Storage device detected$',
    'scsi_host': r'^scsi host\d+: usb-storage 1-1:1\.0$',
    'scsi_disk': r'^scsi \d+:\d+:\d+:\d+: Direct-Access\b',
    'capacity': r'^sd \d+:\d+:\d+:\d+: \[sda\] 131072 512-byte logical blocks:',
    'protected': r'^sd \d+:\d+:\d+:\d+: \[sda\] Write Protect is on$',
    'writable': r'^sd \d+:\d+:\d+:\d+: \[sda\] Write Protect is off$',
    'partition': r'^\s*sda:.*\bsda\d+\b',
    'sda1_only': r'^\s*sda:\s+sda1\s*$',
    'vfat_utf8': r'^FAT-fs \(sda1\): utf8 is not a recommended IO charset',
    'fat_error': r"^FAT-fs \(sda1\): (?:Can't find|Volume was not properly|error|unable to|bogus)",
    'disk': r'^sd \d+:\d+:\d+:\d+: \[sda\] Attached SCSI removable disk',
    'unwanted_reset': r'^usb 1-1: reset high-speed',
    'error': r'^(?:usb 1-1: .*error -|usb 1-1: USB disconnect|sd .*\[sda\].*(?:I/O error|failed))',
}


class RecoveryUsbLog(RecoveryLog):
    """Retain selected guest timestamps, not USB identifiers or raw output."""

    def __init__(self, image):
        super().__init__(image)
        self.usb = {}

    def snapshot(self, run):
        records = list(super().snapshot(run))
        for record in records:
            line = record.text.rstrip()
            if not line.lstrip().startswith(('musb-', 'usb ', 'usb-storage ', 'hub ', 'scsi ', 'sd ', 'sda:', 'FAT-fs ')):
                continue
            for name, pattern in USB_EVENTS.items():
                if name not in self.usb and re.match(pattern, line):
                    self.usb[name] = round(record.timestamp_ns / 1e9, 6)
        return records


def usb_transport(log, *, transfers=None, medium_bytes=chain.USB_BYTES):
    """Join a SCSI request, completion and actual USB status by tag, never by timing alone."""
    counts = dict(connects=0, high_speed_resets=0, ep0=0, bulk_in=0, bulk_out=0,
                  faults=0, capacity=0, reads=0, read_bytes=0, sector_zero=False, writes=0)
    pending = {}
    data_phase = None
    for line in log.splitlines() if isinstance(log, str) else log:
        if 'sprd-musb:' in line:
            msg = line.partition('sprd-musb: ')[2]
            if msg.startswith('connect mask='):
                counts['connects'] += 1
            elif msg == 'port reset high-speed=1':
                counts['high_speed_resets'] += 1
            elif msg.startswith('ep0 '):
                counts['ep0'] += 1
            elif msg.startswith('bulk in '):
                counts['bulk_in'] += 1
                if data_phase is not None and pending[data_phase]['cmd'] != 0x2a:
                    data = re.fullmatch(r'bulk in ep=1 bytes=(\d+) left=0', msg)
                    if data:
                        pending[data_phase]['received'] += int(data[1])
            elif msg.startswith('bulk out '):
                counts['bulk_out'] += 1
                if data_phase is not None and pending[data_phase]['cmd'] == 0x2a:
                    # The 31-byte command wrapper is distinct from its data phase.
                    data = re.fullmatch(r'bulk out ep=2 bytes=(\d+) left=0', msg)
                    if data and int(data[1]) != 31:
                        pending[data_phase]['received'] += int(data[1])
            elif not msg.startswith(('write ', 'bus IRQ=', 'disconnect')):
                counts['faults'] += 1
            continue
        if 'usb_msd_fatal_error' in line or 'usb_msd_cmd_cancel' in line:
            counts['faults'] += 1
        if 'scsi_req_parsed' in line:
            match = re.search(r'\bscsi_req_parsed target 0 lun 0 tag (-?\d+) command (\d+) dir \d+ length (\d+)', line)
            if match:
                tag, cmd, length = map(int, match.groups())
                if cmd in (0x0a, 0x2a, 0x8a, 0xaa, 0x41, 0x42, 0x93):
                    counts['writes'] += 1
                if cmd in (0x25, 0x28, 0x2a):  # READ CAPACITY (10), READ (10), WRITE (10)
                    if data_phase is not None:
                        counts['faults'] += 1
                    data_phase = tag & 0xffffffff
                    pending[data_phase] = dict(cmd=cmd, length=length, lba=None, complete=False, received=0)
                continue
            match = re.search(r'\bscsi_req_parsed_lba target 0 lun 0 tag (-?\d+) command (40|42) lba (\d+)', line)
            if match:
                tag = int(match[1]) & 0xffffffff
                if tag in pending and pending[tag]['cmd'] == int(match[2]):
                    pending[tag]['lba'] = int(match[3])
        if 'usb_msd_' not in line:
            continue
        match = re.search(r'\busb_msd_cmd_complete status (\d+), tag 0x([0-9a-f]+)', line)
        if match:
            tag = int(match[2], 16)
            if tag in pending:
                pending[tag]['complete'] = match[1] == '0'
        match = re.search(r'\busb_msd_send_status status (\d+), tag 0x([0-9a-f]+), len (\d+)', line)
        if match:
            req = pending.pop(int(match[2], 16), None)
            if req is None:
                continue
            data_phase = None
            if (not req['complete'] or match[1] != '0' or int(match[3]) != 13 or
                    req['received'] != req['length']):
                counts['faults'] += 1
            elif req['cmd'] == 0x25 and req['length'] == 8:
                counts['capacity'] += 1
            elif (req['cmd'] in (0x28, 0x2a) and req['lba'] is not None and req['length'] > 0 and
                  req['length'] % 512 == 0 and req['lba'] * 512 + req['length'] <= medium_bytes):
                write = req['cmd'] == 0x2a
                if transfers is not None:
                    transfers.append(('write' if write else 'read', req['lba'], req['length'] // 512))
                if not write:
                    counts['reads'] += 1
                    counts['read_bytes'] += req['length']
                    counts['sector_zero'] |= req['lba'] == 0
            else:
                counts['faults'] += 1
    counts['unfinished'] = len(pending)
    return counts


def usb_timing(log):
    """Optional virtual-clock metrics, not host elapsed time or userspace deadlines."""
    samples = re.findall(r'sprd-musb-time: (\S+) us=(\d+) ch=(\d+) dt=(\d+)', log)
    if not samples:
        return None
    queued, ep0_idle = [], []
    last_ack = None
    pauses = acknowledgements = releases = 0
    state = 'running'
    ordered = True
    for event, when, channel, delta in samples:
        if event == 'pause-request':
            pauses += 1
            ordered &= state == 'running'
            state = 'requested'
        elif event == 'pause-ack':
            # A subsequent status read is not another pause transaction.
            ordered &= state in ('requested', 'acknowledged')
            acknowledgements += int(state == 'requested')
            state = 'acknowledged'
        elif event == 'pause-release':
            releases += 1
            ordered &= state == 'acknowledged'
            state = 'running'
        if event == 'dispatch':
            queued.append(int(delta))
            if channel == '0' and last_ack is not None:
                ep0_idle.append(int(when) - int(delta) - last_ack)
        if event in ('dispatch', 'reset', 'connect'):
            last_ack = None
        elif event == 'end-irq' and channel == '0':
            last_ack = int(when)
    return dict(events=len(samples), dispatches=len(queued), completions=sum(row[0] == 'complete' for row in samples),
                pause_requests=pauses, pause_acks=acknowledgements, pause_releases=releases,
                pause_complete=bool(pauses and ordered and state == 'running' and pauses == acknowledgements == releases),
                queued_total_us=sum(queued), queued_max_us=max(queued, default=0),
                ep0_between_us=sum(ep0_idle), ep0_intervals=len(ep0_idle), bounded=len(samples) >= 2048)


def usb_control_ok(proof, mode):
    """Require block-level evidence and the original reboot path. No mount by inference from sda1."""
    restart = proof['restart_trace']
    trace = proof['prodnv_trace']
    guest = proof['usb']['guest_s']
    host = proof['usb']['transport']
    volume = mode in chain.recovery_fat.MODES
    writable = mode == 'fat32-cow'
    if (mode not in ('absent', 'blank', *chain.recovery_fat.MODES) or proof['permanent'] or proof['still_running'] or
            restart['entry'] != 'key' or restart['boot_types'] != ['2'] or restart['source'] != 'recovery' or
            not restart['bcb_command_empty'] or not restart['bcb_recovery_empty'] or
            proof['child']['target'] != 'matches V3' or proof['child']['protected_differences'] or
            len(proof['child']['protected_checked']) != 8 or not trace['strict_equal'] or trace['writes'] or
            not trace['replay_matches_closed_child'] or host['faults'] or host['unfinished'] or
            (not writable and host['writes']) or (not volume and 'partition' in guest) or
            any(key in guest for key in ('unwanted_reset', 'error', 'fat_error'))):
        return False
    common = ('controller', 'root_hub', 'host')
    access = 'writable' if writable else 'protected'
    device = ('attached', 'storage', 'scsi_host', 'scsi_disk', 'capacity', access)
    device += ('sda1_only', 'disk') if volume else ('disk',)
    required = common if mode == 'absent' else common + device
    if not all(key in guest for key in required):
        return False
    timeline = [guest[key] for key in required] + [restart['request_guest_s']]
    if timeline != sorted(timeline) or not restart['service_guest_s'] <= guest['host'] < restart['request_guest_s']:
        return False
    if mode == 'absent':
        return not any(key in guest for key in (*device, 'writable', 'sda1_only')) and not any(host.values())
    if ('writable' in guest) != writable or ('protected' in guest) == writable:
        return False
    if not (host['connects'] == 1 and host['high_speed_resets'] > 0 and host['ep0'] > 0 and
            host['bulk_in'] > 0 and host['bulk_out'] > 0 and host['capacity'] > 0 and
            host['reads'] > 0 and host['read_bytes'] >= 512 and host['sector_zero'] and
            guest['disk'] < restart['request_guest_s']):
        return False
    if not volume:
        return True
    clock = proof['usb'].get('clock')
    if (not clock or clock['bounded'] or not clock['pause_complete'] or
            not clock['dispatches'] or clock['dispatches'] != clock['completions']):
        return False
    media = proof['usb']['media']
    regions = set(media['read_regions'])
    if (media['mode'] != mode or media['read_only'] == writable or not media['seed_unchanged'] or
            media['geometry']['root_entries'] or media['writes'] != host['writes'] or 'mbr' not in regions or
            'partition' not in guest):
        return False
    history = media['state_history']
    if (not history or media['writes'] < len(history) - 1 or media['geometry']['dirty'] != bool(history[-1]) or
            media['final_equal'] != (history[-1] == 0)):
        return False
    if not writable:
        # Partition recognition is the negative control, not a claim that mount() ran.
        return history == [0] and 'root' not in regions
    return (media['replay_matches'] and history in ([0, 1], [0, 1, 0]) and
            {'bpb', 'fsinfo', 'root'} <= regions)


def recovery_requester(events, console, reset, *, ended):
    """Attribute an *empty-target normal reboot*, not the reason inside recovery.

    The PMIC watchdog implements the final restart. It is not evidence of its initiator.
    Never export task IDs, arbitrary property values, executable paths or raw lines.
    """
    events = sorted(set(events))
    starts = [t for t, line in events if line.startswith("init: starting service 'recovery'")]
    requests = [(t, line) for t, line in events if re.match(r'init: (?:qf\.)?Received sys\.powerctl=', line)]
    restarts = re.findall(r"\[\s*([0-9]+\.[0-9]+)\]\s+(?:c[0-9]+\s+)?reboot: Restarting system with command ''\s*$",
                          console, re.M)
    evidence = {'source': 'unresolved', 'starts': len(starts), 'power_requests': len(requests),
                'normal_kernel_restarts': len(restarts), 'term_after_request': False}
    if len(starts) != 1 or len(requests) != 1:
        return evidence
    when, request = requests[0]
    match = re.fullmatch(r"init: (?:qf\.)?Received sys\.powerctl='reboot,' from pid: (\d+) \(/system/bin/recovery\)",
                         request)
    if not match or when <= starts[0]:
        return evidence
    pid = match[1]
    signal = f"init: Sending signal 15 to service 'recovery' (pid {pid}) process group"
    stopped = [t for t, line in events if line.startswith(signal) or
               (line.startswith("init: Service 'recovery'") and ('exited' in line or 'received signal' in line))]
    evidence.update(service_guest_s=round(starts[0] / 1e9, 6), request_guest_s=round(when / 1e9, 6),
                    service_to_request_guest_s=round((when - starts[0]) / 1e9, 6),
                    term_after_request=any(t > when and line.startswith(signal) for t, line in events))
    if (not ended or not reset['kernel_and_pmic'] or reset['kernel_panic'] or len(restarts) != 1 or
            console.count('reboot: Restarting system') != 1 or any(t <= when for t in stopped)):
        return evidence
    restart = float(restarts[0])
    if restart > when / 1e9:
        evidence.update(source='recovery', kernel_restart_guest_s=restart,
                        request_to_restart_guest_s=round(restart - when / 1e9, 6))
    return evidence


def guest_effect(run, parent, folder, area, donor):
    """Read the actual, closed VM child before Run.close removes it. Never infer from the parent."""
    if run.process.poll() is None:
        run.qmp('quit')
    require(run.process.wait(timeout=20) == 0, 'guest disk did not close cleanly')
    child = inspect_layer(parent, run.folder / 'disk.qcow2', parent)
    child.tool('check', '-q', '-f', 'qcow2', child.path)
    offset, length = parent.partitions[area]
    require(0 < len(donor) <= length, 'invalid observation range')
    current = child.read(offset, len(donor), folder)
    state = observed_target(current, donor)
    protected = ('prodnv', 'persist', 'qfdata', 'qfdata2', 'l_fixnv1', 'l_fixnv2', 'l_runtimenv1', 'l_runtimenv2')
    changed = [part for part in protected if not region_equal(child, parent, *parent.partitions[part], folder)]
    effect = {'area': area, 'bytes': len(donor), 'target': state,
              'protected_checked': list(protected), 'protected_differences': changed}
    if 'prodnv' in changed:
        region = parent.partitions['prodnv']
        effect['prodnv'] = prodnv_delta(parent.read(*region, folder), child.read(*region, folder))
        require(effect['prodnv']['changed_bytes'] > 0, 'inconsistent prodnv readback')
    return effect


def audit_writes(run, parent, folder, log, messages, effect, reference=None):
    """Reconcile two recording layers with independent closed-image reads."""
    child = inspect_layer(parent, run.folder / 'disk.qcow2', parent)
    offset, size = parent.partitions['prodnv']
    before = parent.read(offset, size, folder)
    after = child.read(offset, size, folder)
    require(len(before) == len(after) == size, 'short prodnv readback')
    errors = (run.folder / 'messages.txt').read_text(encoding='utf-8', errors='replace')
    with run.emmc_log.open('rb') as stream:
        results = prodnv_audit.analyse(before, after, offset, parent.size, stream, log, errors)
    require(results['strict_equal'] == ('prodnv' not in effect['protected_differences']),
            'contradiction between replay and protected readback')
    if 'prodnv' in effect:
        summary = effect['prodnv']
        require(results['different_bytes'] == summary['changed_bytes'], 'delta count mismatch')
        # Keep the exact comparison and account for the bytes previously called other.
        for field in ('i_ctime', 'i_ctime_extra', 'i_mtime', 'i_mtime_extra'):
            count = results['fields'].get(field, 0)
            if count:
                require(summary['fields'].get('other', 0) >= count, 'conflicting field labels')
                summary['fields']['other'] -= count
                summary['fields'][field] = count
    if reference is not None:
        index, number = prodnv_audit.calibration_probe(reference)
        final = prodnv_audit.filesystem(after)
        original = prodnv_audit.filesystem(reference)
        calibration = next(path for path, role in prodnv_audit.SENSOR_FILES.items()
                           if role == 'MMC3630 calibration')
        results['sensor_matches_reference'] = (final.read(final.inode(final.lookup(calibration))) ==
                                               original.read(original.inode(number)))
        results['marker_matches_reference'] = after[index] == reference[index]
    # No serial dump. These are observations, not a guessed attribution to an APK or PID.
    results['guest_signals'] = prodnv_audit.signals(messages)
    return results


def observe(disk, args, folder, mode, expected, *, settle=0, key=False, watch=None, trace_writes=False,
            trace_reset=False, recovery_usb=None):
    """Every boot, even a negative control, writes only to its own throw-away grandchild."""
    folder.mkdir()
    recovery = mode == 'recovery'
    spl = chain.prepare_spl(disk.read(0, 256 << 10, folder))
    part = 'recovery' if recovery else 'boot'
    if trace_reset:
        require(recovery and expected == 'recovery' and watch and trace_writes, 'passive recovery only')
    log_class = RecoveryLog if trace_reset else chain.KernelLog
    if recovery_usb is not None:
        require(trace_reset and key and watch[0] == 'recovery', 'key-only USB trial')
        log_class = RecoveryUsbLog
    kernel = log_class(disk.read(*disk.partitions[part], folder))
    request = [('misc', 0, chain.recovery_request())] if recovery and not key else []
    gpio = KEY if recovery and key else chain.GPIO_LEVELS
    run = chain.Run(folder / 'guest', args, disk, spl, cpus=8, changes=request, gpio=gpio,
                    thread='multi', log_emmc=trace_writes, recovery_usb=recovery_usb)
    try:
        result = run.wait(expected, settle, kernel, trace_reset=trace_reset)
        require(not result['permanent'], 'permanent-operation alarm')
        reached = result['reached']
        require(all(name in reached for name, marker in chain.STAGES), 'missing boot milestone')
        require(list(reached)[-1] == expected, 'unexpected final stage')
        error = chain.check_guest(result['messages'], expected)
        require(not error, error)
        proof = {'mode': mode, 'expected': expected, 'reached_s': reached, 'permanent': False}
        if watch is not None:
            proof['observed_s'] = round(time.monotonic() - run.started, 1)
            proof['still_running'] = run.process.poll() is None
            proof['child'] = guest_effect(run, disk, folder, *watch)
            log = (run.folder / 'qemu.log').read_text(encoding='utf-8', errors='replace')
            proof['reset'] = reset_evidence(run.console(), log, result['messages'])
            require(not proof['reset']['kernel_panic'], 'kernel panic while observing the guest')
            if trace_reset:
                detail = recovery_requester(kernel.events, run.console(), proof['reset'],
                                            ended=not proof['still_running'])
                child = inspect_layer(disk, run.folder / 'disk.qcow2', disk)
                message = child.read(disk.partitions['misc'][0], 2048, folder)
                require(len(message) == 2048, 'short bootloader message')
                detail.update(entry='key' if key else 'boot-message', boot_types=sorted(kernel.boot_types),
                              bcb_command_empty=not any(message[:32]), bcb_recovery_empty=not any(message[64:832]))
                proof['restart_trace'] = detail
                if recovery_usb is not None:
                    transfers = []
                    proof['usb'] = {'guest_s': kernel.usb, 'transport': usb_transport(log, transfers=transfers)}
                    if run.usb_medium is not None:
                        proof['usb']['media'] = chain.recovery_fat.audit(run.usb_medium, transfers)
                        proof['usb']['clock'] = usb_timing(log)
            if trace_writes:
                control = watch[1] if watch[0] == 'prodnv' else None
                proof['prodnv_trace'] = audit_writes(run, disk, folder, log, result['messages'],
                                                     proof['child'], control)
        return proof
    finally:
        run.close()


def two_boots(disk, args, folder, *, key=False):
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        normal = pool.submit(observe, disk, args, folder / 'normal', 'normal', 'init')
        recovery = pool.submit(observe, disk, args, folder / 'recovery', 'recovery', 'recovery', key=key)
        return [normal.result(), recovery.result()]


def record(path, receipt):
    stage = path.with_name(path.name + '.partial')
    with stage.open('x', encoding='utf-8') as file:
        json.dump(receipt, file, indent=2)
        file.write('\n')
    stage.replace(path)


def setup():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path, help='new private JSON report')
    parser.add_argument('--jobs', type=int, choices=(1, 2), default=1, help='concurrent boots')
    parser.add_argument('--case', nargs='+', choices=(*CASES, *MEASUREMENTS), default=list(CASES))
    args = parser.parse_args()
    args.exe = args.exe.resolve(strict=True)
    args.report = args.report.absolute()
    args.action, args.console, args.quiet, args.seconds = 'verify', False, 90, 325
    require(args.report.suffix == '.json' and args.report.parent.is_dir(), 'private JSON location required')
    require(len(set(args.case)) == len(args.case), 'duplicate case')
    require(len(args.case) == 1 or not set(args.case).intersection(MEASUREMENTS),
            'run a measurement on its own, with a separate report')
    require(',' not in str(args.report.resolve()) and ',' not in str(emmc.BASE_IMAGE.resolve()),
            'comma in image path')
    return args


# The P2.05 controls used a held recovery key. Unlike a request in misc it
# does not need U-Boot to find the partition table before reading the request.
KEY = {**chain.GPIO_LEVELS, 124: 0}
CRITICAL = ('uboot', 'gpt', 'dtbo', 'l_agdsp')
CASES = ('rebuild', *CRITICAL, 'boot', 'recovery', 'super')


def interrupted_at(data):
    """Cut immediately before the median occupied sector, not in trailing zero padding."""
    require(len(data) % chain.SECTOR == 0, 'unaligned area')
    live = [i for i in range(0, len(data), chain.SECTOR) if data[i:i + chain.SECTOR].strip(b'\0')]
    require(len(live) > 1, 'no distinguishable interrupted state')
    return live[len(live) // 2]


def snapshot(parent, folder, area, start, change):
    """A new child of the preceding state. Never change the preceding state in place."""
    folder.mkdir()
    target = parent.overlay(folder, [(area, start, change)])
    return inspect_layer(parent, target, parent)


def negative_evidence(area, mode, result, console):
    """A wait limit, an exit or any old missing kernel line is not evidence of the P2 fault."""
    stages = list(result['reached'])
    owner = result['in']
    pc = result['pc'][0] if result['pc'] else None
    if result['permanent'] or not pc or not stages:
        return False
    if area == 'uboot':
        return stages == ['SPL'] and owner == 'SPL' and pc == 0xEFE8
    if stages != ['SPL', 'SML', 'U-Boot']:
        return False
    selector = '3' if mode == 'recovery' else '2'
    if 'enter boot mode ' + selector not in console:
        return False
    if area == 'gpt':
        return owner == 'U-Boot' and ('read vbmeta' in console or 'invalid vbmeta header' in console)
    return area in ('dtbo', 'l_agdsp', 'boot', 'recovery') and owner == 'TrustOS' and pc == 0xFFFFFFFFE00352A0


def blocked(disk, args, folder, area, mode):
    folder.mkdir()
    spl = chain.prepare_spl(disk.read(0, 256 << 10, folder))
    gpio = KEY if mode == 'recovery' else chain.GPIO_LEVELS
    run = chain.Run(folder / 'guest', args, disk, spl, cpus=8, gpio=gpio, thread='multi')
    try:
        # Only the observation window changes. Never change a guest timeout.
        run.quiet = 20
        result = run.wait('kernel')
        text = run.console()
        require(not result['permanent'], 'permanent-operation alarm')
        return {'mode': mode, 'expected': 'blocked', 'reached_s': result['reached'],
                'owner': result['in'], 'pc': hex(result['pc'][0]) if result['pc'] else None,
                'matches_fault': negative_evidence(area, mode, result, text), 'permanent': False}
    finally:
        run.close()


def damaged_boots(disk, args, folder, area, original):
    def one(mode):
        if area == 'super' and mode == 'normal':
            return observe(disk, args, folder / mode, mode, chain.REFUSED_SUPER)
        if (area, mode) in (('boot', 'recovery'), ('recovery', 'normal'), ('super', 'recovery')):
            wanted = 'recovery' if mode == 'recovery' else 'init'
            return observe(disk, args, folder / mode, mode, wanted, key=True, settle=15, watch=(area, original))
        return blocked(disk, args, folder / mode, area, mode)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        return list(pool.map(one, ('normal', 'recovery')))


def trial(reference, entries, args, receipt, folder, area):
    source, offset, extent = entries[area]
    position, capacity = {**reference.partitions, **reference.areas}[area]
    length = (1 << 20) if area == 'super' else capacity
    require(offset == position and 0 < length <= min(capacity, extent), 'unsafe range')
    with source.open('rb') as stream:
        original = stream.read(length)
    require(len(original) == length and original == reference.read(offset, length, folder), 'wrong donor')
    cut = interrupted_at(original)
    item = {'bytes': length, 'prefix_bytes': cut}
    receipt['cases'][area] = item
    damaged = snapshot(reference, folder / 'damage', area, 0, length)
    require(damaged.read(offset, length, folder) == bytes(length), 'erasure not observed')
    item['erased'] = True
    record(args.report, receipt)
    item['before'] = damaged_boots(damaged, args, folder, area, original)
    require(damaged.read(offset, length, folder) == bytes(length), 'boot changed damaged parent')
    record(args.report, receipt)

    # A repair interrupted after persisting only the prefix. A successful repair
    # must inherit that prefix, not fall back to the pristine base.
    partial = snapshot(damaged, folder / 'prefix', area, 0, original[:cut])
    midpoint = original[:cut] + bytes(length - cut)
    require(midpoint != original and midpoint != bytes(length), 'ineffective interruption')
    require(partial.read(offset, length, folder) == midpoint, 'wrong partial repair')
    compare(partial, reference, equal=False)
    item['partial_differs'] = True
    record(args.report, receipt)
    restored = snapshot(partial, folder / 'suffix', area, cut, original[cut:])
    require(restored.read(offset, length, folder) == original, 'V3 bytes not restored')
    require(partial.read(offset, length, folder) == midpoint, 'interrupted parent modified')
    restored.tool('check', '-q', '-f', 'qcow2', restored.path)
    restored.verify_partitions(folder)
    compare(restored, reference)
    item.update(all_virtual_bytes_match=True, mirrored_gpt=True)
    record(args.report, receipt)
    after = folder / 'after'
    after.mkdir()
    snapshot_stamp = stamp(restored.path)
    item['boots'] = two_boots(restored, args, after, key=True)
    require(stamp(restored.path) == snapshot_stamp, 'boot changed restored parent')
    require(damaged.read(offset, length, folder) == bytes(length), 'damaged parent changed')
    item['unchanged_after'] = True
    item['controls_confirmed'] = all(test.get('matches_fault', True) for test in item['before'])
    item['protected_unchanged'] = all(not test['child']['protected_differences']
                                      for test in item['before'] if 'child' in test) if area not in CRITICAL else None
    record(args.report, receipt)


def activity(reference, entries, args, receipt, folder):
    """Matched live-write measurements, not an exception to the preservation gate."""
    source, offset, length = entries['recovery']
    data = source.read_bytes()
    require(len(data) == length and data == reference.read(offset, length, folder), 'wrong recovery input')
    damaged = snapshot(reference, folder / 'missing', 'recovery', 0, length)
    require(damaged.read(offset, length, folder) == bytes(length), 'erasure not observed')
    restored = snapshot(damaged, folder / 'repaired', 'recovery', 0, data)
    compare(restored, reference)
    item = {'measurements': {}, 'purpose': 'guest writes only, not a preservation pass'}
    receipt['cases']['activity'] = item
    record(args.report, receipt)

    def one(label, medium):
        return observe(medium, args, folder / label, 'normal', 'init', settle=15, watch=('recovery', data))

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for pair in ((('intact-a', reference), ('erased', damaged)),
                     (('restored', restored), ('intact-b', reference))):
            jobs = {label: pool.submit(one, label, medium) for label, medium in pair}
            for label, job in jobs.items():
                item['measurements'][label] = job.result()
                record(args.report, receipt)
    compare(restored, reference)
    require(damaged.read(offset, length, folder) == bytes(length), 'damaged parent changed')
    values = item['measurements'].values()
    item['strict_preservation'] = all(not entry['child']['protected_differences'] for entry in values)
    item['observation_complete'] = all(entry['still_running'] and
                                       entry['observed_s'] - entry['reached_s']['init'] >= 14.9 for entry in values)
    require(item['observation_complete'], 'short observation window')
    record(args.report, receipt)


def watch_recovery(reference, entries, args, receipt, folder):
    """Observe the same recovery beyond service start, with no install or repair request."""
    item = {'measurements': {}, 'purpose': 'observe service lifetime; never treat a reboot as a repair'}
    name = args.case[0]
    receipt['cases'][name] = item
    record(args.report, receipt)
    boot_length = reference.partitions['boot'][1]
    damaged_boot = snapshot(reference, folder / 'boot-missing', 'boot', 0, boot_length)
    damaged_super = snapshot(reference, folder / 'super-missing', 'super', 0, 1 << 20)
    require(damaged_boot.read(reference.partitions['boot'][0], boot_length, folder) == bytes(boot_length),
            'boot erasure not confirmed')
    require(damaged_super.read(reference.partitions['super'][0], 1 << 20, folder) == bytes(1 << 20),
            'super erasure not confirmed')
    inputs = (('key-intact', reference, 'boot', True), ('key-boot-erased', damaged_boot, 'boot', True),
              ('request-intact', reference, 'boot', False), ('key-super-erased', damaged_super, 'super', True))

    def one(label, disk, target, use_key):
        source, offset, extent = entries[target]
        length = 1 << 20 if target == 'super' else extent
        with source.open('rb') as reader:
            donor = reader.read(length)
        require(len(donor) == length and offset == reference.partitions[target][0], 'wrong reference')
        # This is an upper bound on host observation only. Repeated stops to sample
        # printk add wall time. Never lengthen a guest timeout or suppress its reset.
        settle = 90 if name == 'recovery-reset' else 45
        return observe(disk, args, folder / label, 'recovery', 'recovery', settle=settle,
                       key=use_key, watch=(target, donor), trace_writes=name in ('prodnv-recovery', 'recovery-reset'),
                       trace_reset=name == 'recovery-reset')

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {row[0]: pool.submit(one, *row) for row in inputs}
        for label, job in jobs.items():
            proof = job.result()
            item['measurements'][label] = proof
            record(args.report, receipt)
            require(not proof['reset']['kernel_panic'], 'kernel panic in recovery')
            require(proof['still_running'] or proof['reset']['kernel_and_pmic'],
                    'unexplained exit in recovery')
    item['strict_preservation'] = all(not proof['child']['protected_differences']
                                      for proof in item['measurements'].values())
    record(args.report, receipt)


def watch_mount(reference, entries, args, receipt, folder):
    """Use a longer post-init window to see later writes separately from the host restore."""
    source, offset, length = entries['recovery']
    data = source.read_bytes()
    require(data == reference.read(offset, length, folder), 'wrong recovery control')
    damaged = snapshot(reference, folder / 'missing', 'recovery', 0, length)
    require(damaged.read(offset, length, folder) == bytes(length), 'erasure not confirmed')
    repaired = snapshot(damaged, folder / 'repaired', 'recovery', 0, data)
    compare(repaired, reference)
    item = {'measurements': {}, 'purpose': 'late normal boot writes, not a preservation pass'}
    name = args.case[0]
    trace = name == 'prodnv-writes'
    settle = 110 if trace else 40
    item['post_init_seconds'] = settle
    receipt['cases'][name] = item
    record(args.report, receipt)
    for label, disk in (('intact', reference), ('erased', damaged), ('restored', repaired)):
        proof = observe(disk, args, folder / label, 'normal', 'init', settle=settle,
                        watch=('recovery', data), trace_writes=trace)
        item['measurements'][label] = proof
        record(args.report, receipt)
    compare(repaired, reference)
    item['strict_preservation'] = all(not proof['child']['protected_differences']
                                      for proof in item['measurements'].values())
    item['observation_complete'] = all(proof['still_running'] and
                                       proof['observed_s'] - proof['reached_s']['init'] >= settle - 0.1
                                       for proof in item['measurements'].values())
    record(args.report, receipt)
    require(item['observation_complete'], 'interrupted late-write observation')


def watch_sensor(reference, entries, args, receipt, folder):
    """Distinguish unconditional regeneration from merely replaying the same content.

    The only perturbation is one bit in one data byte of a disposable parent.
    The actual boot writes to its own additional layer. No user-specified data,
    arbitrary address, raw output, original image write or physical I/O.
    """
    source, position, length = entries['prodnv']
    original = source.read_bytes()
    require(original == reference.read(position, length, folder), 'unverified calibration source')
    index, ino = prodnv_audit.calibration_probe(original)
    expected = bytearray(original)
    expected[index] ^= 1
    altered = snapshot(reference, folder / 'marker', 'prodnv', index, bytes(expected[index:index + 1]))
    require(altered.read(position, length, folder) == expected, 'unexpected marker contents')
    compare(altered, reference, equal=False)
    proof = observe(altered, args, folder / 'normal', 'normal', 'init', settle=145,
                    watch=('prodnv', original), trace_writes=True)
    trace = proof['prodnv_trace']
    payload = next(item for item in trace['sensor_files'] if item['inode'] == ino)
    require(proof['still_running'] and proof['observed_s'] - proof['reached_s']['init'] >= 144.9,
            'sensor probe ended early')
    require(altered.read(position, length, folder) == expected, 'guest wrote into its marked parent')
    require(reference.read(position, length, folder) == original, 'stock reference changed')
    item = {'measurements': {'marker': proof}, 'purpose': 'synthetic bit, not recovery or calibration',
            'marker_offset': index, 'marker_inode': ino, 'marked_parent_unchanged': True,
            'strict_preservation': not proof['child']['protected_differences'],
            'observation_complete': True, 'sensor_targeted': payload['sectors_written'] > 0,
            'matches_original_file': trace['sensor_matches_reference']}
    receipt['cases']['prodnv-marker'] = item
    record(args.report, receipt)


def watch_usb(reference, entries, args, receipt, folder):
    """Compare fixed synthetic media on the same machine with identical key and parent."""
    name = args.case[0]
    if name == 'recovery-fat32':
        receipt['readback'] = '49 acquired inputs; recovery and protected ranges; whole synthetic USB and COW replay'
        modes = chain.recovery_fat.MODES
        item = {'measurements': {}, 'purpose': 'empty VFAT volume controls, no package or install',
                'medium_bytes': chain.USB_BYTES, 'filesystem': 'FAT32', 'physical_media': False}
    else:
        modes = ('absent', 'blank')
        item = {'measurements': {}, 'purpose': 'detect an empty device, not mounting, updating or restoring',
                'medium_bytes': chain.USB_BYTES, 'read_only': True, 'filesystem': None}
    receipt['cases'][name] = item
    record(args.report, receipt)
    recovery, offset, length = entries['recovery']
    donor = recovery.read_bytes()
    require(len(donor) == length and donor == reference.read(offset, length, folder), 'wrong recovery control')
    misc = reference.read(reference.partitions['misc'][0], 2048, folder)
    require(len(misc) == 2048 and not any(misc[:32] + misc[64:832]), 'non-empty bootloader command')
    for mode in modes:
        proof = observe(reference, args, folder / mode, 'recovery', 'recovery', key=True, settle=90,
                        watch=('recovery', donor), trace_writes=True, trace_reset=True, recovery_usb=mode)
        item['measurements'][mode] = proof
        record(args.report, receipt)
        require(usb_control_ok(proof, mode), f'USB {mode}: incomplete evidence or unexpected activity')
    item['controls_confirmed'] = True
    record(args.report, receipt)


MEASUREMENTS = {'activity': activity, 'recovery-watch': watch_recovery, 'mount-watch': watch_mount,
                'prodnv-writes': watch_mount, 'prodnv-recovery': watch_recovery,
                'prodnv-marker': watch_sensor, 'recovery-reset': watch_recovery, 'recovery-usb': watch_usb,
                'recovery-fat32': watch_usb}


def main():
    args = setup()
    start = time.monotonic()
    report = args.report
    with report.open('x', encoding='utf-8') as file:
        file.write('{}\n')
    receipt = {'status': 'running', 'cases': {}, 'plan': list(args.case), 'scope': 'virtual host restore only',
               'readback': 'complete logical reads from both QCOW2 disks'}
    base = emmc.BASE_IMAGE.resolve(strict=True)
    require(base.is_file() and base.suffix == '.qcow2', 'expected a regular stock image')
    before = stamp(base)
    try:
        if args.case[0].startswith('prodnv-') or args.case[0] in ('recovery-reset', 'recovery-usb', 'recovery-fat32'):
            from Scripts.known_digests import known
            require(before[0] == known(base.name), 'stock SHA-256 differs from private record')
        with tempfile.TemporaryDirectory(dir=report.parent, prefix='p3-') as work:
            root = Path(work)
            reference = chain.Disk(base, args.exe, emmc.QEMU_IMG)
            inspect_layer(reference, base)
            entries = sources(reference, root)
            receipt.update(ranges=len(entries), acquired_bytes=sum(row[2] for row in entries.values()),
                           virtual_bytes=reference.size, missing=['userdata', 'RPMB'])
            record(report, receipt)
            if 'rebuild' in args.case:
                clean = rebuild(reference, entries, root)
                item = {'standalone': True, 'all_virtual_bytes_match': True, 'mirrored_gpt': True}
                receipt['cases']['rebuild'] = item
                record(report, receipt)
                item['boots'] = two_boots(clean, args, root)
                compare(clean, reference)
                item['unchanged_after'] = True
                record(report, receipt)
            for area in args.case:
                if area == 'rebuild':
                    continue
                with tempfile.TemporaryDirectory(dir=root, prefix=area + '-') as case:
                    if area in MEASUREMENTS:
                        MEASUREMENTS[area](reference, entries, args, receipt, Path(case))
                    else:
                        trial(reference, entries, args, receipt, Path(case), area)
            require(all(item.get('controls_confirmed', True) for item in receipt['cases'].values()),
                    'one or more damaged boots lacked the required P2 signature')
            require(not any(item.get('protected_unchanged') is False for item in receipt['cases'].values()),
                    'protected ranges changed in a running guest')
        receipt['status'] = 'measured' if args.case[0] in MEASUREMENTS else 'pass'
    except Exception as error:
        receipt['status'] = 'failed'
        receipt['failure'] = f'{type(error).__name__}: {error}'[:300]
        raise
    finally:
        receipt['base_unchanged'] = stamp(base) == before
        receipt['seconds'] = round(time.monotonic() - start, 1)
        if not receipt['base_unchanged']:
            receipt['status'] = 'failed'
        record(report, receipt)
        require(receipt['base_unchanged'], 'stock reference changed')
    print('Virtual cases checked:', ', '.join(receipt['cases']))


if __name__ == '__main__':
    main()
