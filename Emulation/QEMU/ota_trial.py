#!/usr/bin/env python3
"""P3.3: a private, single cold K706 OTA trial. A normal restart is NOT installation proof.

Only the known 2026 stock full package. No adb, physical disks, virtio shares,
network, passthrough, guest debugger or direct installer command. Evidence is
private under Local/tmp; the closed experimental eMMC child is kept for audit.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Emulation.QEMU import boot_chain as chain
from Emulation.QEMU import recovery_ota as ota
from Emulation.QEMU import restore_trials as lab
from Scripts.known_digests import known


class Observer(lab.RecoveryUsbLog):
    def snapshot(self, run):
        records = super().snapshot(run)
        for record in records:
            if re.match(r'^sd \d+:\d+:\d+:\d+: \[sda\] 6291456 512-byte logical blocks:', record.text):
                self.usb.setdefault('capacity_3g', round(record.timestamp_ns / 1e9, 6))
        return records


class Progress:
    """Bounded incremental reads of the existing trace. Requests are not successful writes."""
    def __init__(self, run, disk, report):
        self.run = run
        self.cursor = 0
        self.carry = b''
        self.receipt = report
        self.ranges = [(start, start + size, name) for name, (start, size) in
                       {**disk.areas, **disk.partitions}.items()]
        self.recent = (0, 0, '')
        self.usb = dict(read_bytes_requested=0, highest_lba_requested=0, faults=0)
        self.counts = {}
        self.flags = ''
        report.update(usb_live=self.usb, sd_requested=self.counts)

    def update(self):
        with (self.run.folder / 'qemu.log').open('rb') as stream:
            stream.seek(self.cursor)
            data = self.carry + stream.read(16 << 20)
            self.cursor = stream.tell()
        if not data:
            return
        split = data.rfind(b'\n') + 1
        self.carry = data[split:]
        data = data[:split]
        if b'PERMANENT' in data:
            self.receipt['permanent'] = True
            raise lab.TrialError('permanent-operation alarm')
        if b'PMIC watchdog expired: guest reset ' in data:
            self.flags = 'PMIC watchdog expired: guest reset '
        self.usb['faults'] += sum(data.count(x) for x in (b'sprd-musb: error channel=', b'sprd-musb: invalid DMA',
                                                        b'usb_msd_fatal_error', b'usb_msd_cmd_cancel'))
        for m in re.finditer(rb'scsi_req_parsed target 0 lun 0 tag -?\d+ command 40 dir \d+ length (\d+)', data):
            self.usb['read_bytes_requested'] += int(m[1])
        for m in re.finditer(rb'scsi_req_parsed_lba target 0 lun 0 tag -?\d+ command 40 lba (\d+)', data):
            self.usb['highest_lba_requested'] = max(self.usb['highest_lba_requested'], int(m[1]))
        lo, hi, area = self.recent
        for m in re.finditer(rb'sdcard_write_block addr 0x([0-9a-f]+) size 0x([0-9a-f]+)', data):
            # Controller trace precedes sd_part_offset(); the image also has Boot0/1.
            addr, length = chain.USER_AREA + int(m[1], 16), int(m[2], 16)
            if not lo <= addr < addr + length <= hi:
                lo, hi, area = next(((a, b, n) for a, b, n in self.ranges if a <= addr < addr + length <= b),
                                    (0, 0, 'gap'))
            self.counts[area] = self.counts.get(area, 0) + length
        self.recent = lo, hi, area
        self.receipt['elapsed_s'] = round(time.monotonic() - self.run.started, 1)


def guest(parent, args, root, recovery, receipt, save):
    spl = chain.prepare_spl(parent.read(0, 256 << 10, root))
    kernel = Observer(recovery)
    vm = chain.Run(root / 'guest', args, parent, spl, cpus=8, gpio=lab.KEY, thread='multi',
                   log_emmc=True, recovery_usb=ota.PROFILE)
    observer = Progress(vm, parent, receipt)
    try:
        receipt['status'] = 'booting'
        save()
        start = vm.wait('recovery', 0, kernel, trace_reset=True)
        receipt['reached'] = start['reached']
        lab.require(not start['permanent'] and not chain.check_guest(start['messages'], 'recovery'),
                    'guest did not reach the intact recovery')
        receipt.update(status='in recovery', guest=kernel.usb)
        save()
        vm.qmp('cont')
        latest = start['messages']
        service = time.monotonic()
        last = 0
        while vm.process.poll() is None:
            now = time.monotonic()
            lab.require(now - service < args.limit, 'host observation limit; not a normal restart')
            lab.require(shutil.disk_usage(root).free > 12 << 30, 'private scratch reserve reached')
            observer.update()
            try:
                vm.qmp('stop')
                latest = kernel.messages(vm)
                vm.qmp('cont')
            except (chain.ChainError, OSError):
                if vm.process.wait(timeout=10) != 0:
                    raise
                break
            lab.require(not any('Kernel panic' in line for line in latest), 'guest panic')
            if any('sys.powerctl' in line for _, line in kernel.events):
                receipt['power_control'] = True
            if now - last >= 10:
                save()
                last = now
            time.sleep(0.35 if now - service < 50 else 1.0)
        lab.require(vm.process.wait(timeout=15) == 0, 'abnormal QEMU exit')
        while observer.cursor < (vm.folder / 'qemu.log').stat().st_size:
            observer.update()
        receipt.update(guest=kernel.usb, types=sorted(kernel.boot_types), status='guest exited')
        reset = lab.reset_evidence(vm.console(), observer.flags, latest)
        receipt['reset'] = reset
        receipt['requester'] = lab.recovery_requester(kernel.events, vm.console(), reset, ended=True)
        save()
        # Keep this small, closed upper layer for an independent second readback.
        # A recreated seed must be validated separately, never use a stale path.
        with vm.usb_medium.overlay.open('rb') as top, (root / 'closed-stick.qcow2').open('xb') as target:
            shutil.copyfileobj(top, target)
        receipt['usb_closed'] = vm.usb_medium.inspect()
        save()
    finally:
        if vm.process.poll() is None:
            try:
                vm.qmp('quit')
            except (chain.ChainError, OSError):
                pass
            try:
                vm.process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                vm.process.kill()
                vm.process.wait(timeout=10)
        # The signed OTA is never a target. Retain only the private child,
        # write recorders and diagnostic output, not a mount or live session.
        for src, name in ((vm.folder / 'disk.qcow2', 'after.qcow2'), (vm.emmc_log, 'emmc-writes.bin'),
                          (vm.usb_medium.log, 'usb-writes.bin')):
            if src.is_file():
                lab.require(not (root / name).exists(), 'occupied retention path')
                src.rename(root / name)
        vm.close()
    child = lab.inspect_layer(parent, root / 'after.qcow2', parent)
    child.tool('check', '-q', '-f', 'qcow2', child.path)
    child.verify_partitions(root)
    receipt['child_checked'] = True
    message = child.read(child.partitions['misc'][0], 2048, root)
    receipt['empty_bcb'] = len(message) == 2048 and not any(message[:32] + message[64:832])
    receipt['status'] = 'observed; installation requires independent audit'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--ota', required=True, type=Path)
    parser.add_argument('--openssl', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path, help='New private directory below Local/tmp')
    parser.add_argument('--make-f2fs', type=Path, help='Android platform-tools mkfs for a new synthetic userdata layer')
    parser.add_argument('--limit', type=int, default=10800, help='host observation ceiling after recovery, seconds')
    args = parser.parse_args()
    args.console, args.action, args.quiet, args.seconds = False, 'verify', 100, 380
    args.exe = args.exe.resolve(strict=True)
    args.openssl = args.openssl.resolve(strict=True)
    args.ota = args.ota.resolve(strict=True)
    base = lab.emmc.BASE_IMAGE.resolve(strict=True)
    root = args.output.resolve()
    private = (base.parents[2] / 'tmp').resolve(strict=True)
    lab.require(root.is_relative_to(private) and root.parent.is_dir() and ',' not in str(root), 'private output required')
    lab.require(120 <= args.limit <= 21600 and shutil.disk_usage(private).free >= 35 << 30,
                'check host observation budget and scratch space')
    root.mkdir(exist_ok=False)
    started = time.monotonic()
    receipt = dict(status='preflight', permanent=False, profile=ota.PROFILE, guest='not started',
                   scope='virtual cold same-build trial, not installation proof')

    def save():
        receipt['wall_s'] = round(time.monotonic() - started, 1)
        lab.record(root / 'observation.json', receipt)

    save()
    before = lab.stamp(base)
    source = lab.stamp(args.ota)
    try:
        lab.require(base.is_file() and base.suffix == '.qcow2' and before[0] == known(base.name), 'unknown base')
        lab.require(source[0] == known(ota.RECORD), 'unknown OTA')
        parent = chain.Disk(base, args.exe, lab.emmc.QEMU_IMG)
        lab.inspect_layer(parent, base)
        entries = lab.sources(parent, root)
        receipt['ranges'] = len(entries)
        original, offset, size = entries['recovery']
        recovery = parent.read(offset, size, root)
        lab.require(recovery == original.read_bytes(), 'wrong recovery')
        message = parent.read(parent.partitions['misc'][0], 2048, root)
        lab.require(len(message) == 2048 and not any(message[:32] + message[64:832]), 'nonempty BCB')
        args.package = ota.verify(args.ota, recovery, args.openssl, root)
        receipt.update(status='building verified FAT32', package_verified=True, package_bytes=args.package.size,
                       signed_bytes=args.package.signed_bytes, members=args.package.members)
        save()
        receipt['userdata'] = dict(mode='blank')
        seed_before = None
        if args.make_f2fs:
            parent, receipt['userdata'] = ota.new_userdata(parent, root, args.make_f2fs)
            seed_before = lab.stamp(parent.path)
        try:
            guest(parent, args, root, recovery, receipt, save)
        finally:
            if seed_before:
                receipt['seed_unchanged'] = lab.stamp(parent.path) == seed_before
                lab.require(receipt['seed_unchanged'], 'userdata seed changed')
    except Exception as error:
        receipt.update(status='failed', failure=type(error).__name__)
        raise
    finally:
        receipt['base_unchanged'] = lab.stamp(base) == before
        receipt['ota_unchanged'] = lab.stamp(args.ota) == source
        save()
        lab.require(receipt['base_unchanged'] and receipt['ota_unchanged'], 'private reference changed')
    print('Guest trial recorded, not evidence of installation by itself.')


if __name__ == '__main__':
    main()
