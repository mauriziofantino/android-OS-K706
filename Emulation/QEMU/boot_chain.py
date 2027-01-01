#!/usr/bin/env python3
"""Run the original K706 boot chain in QEMU: SPL, SML, TrustOS, U-Boot and the original kernel.

Only the SPL is put in memory, at the address the mask ROM uses, from the boot partition of the eMMC image.
It then loads and verifies everything else itself from that image. One part of it cannot run here: the DRAM
training talks to a memory PHY that has no model. Its function is replaced, in the RAM copy only, by a stub
that states the two ranks of the radio (2 GiB + 4 GiB), says so on the console and calls the original code
that hands the DRAM table over. No image on disk is changed: every run uses a throw-away overlay.

    python Emulation/QEMU/boot_chain.py run    --exe QEMU --disk EMMC_IMAGE --output FOLDER
    python Emulation/QEMU/boot_chain.py verify --exe QEMU --disk EMMC_IMAGE --output FOLDER

"run" stops at the first message of the kernel. --until goes on to the partitions of the eMMC, to the second stage
of Android's init, which runs from the original system partition, or to the program of the recovery system. A
register that no model has is a bus error, as on the bus of a real chip, so a stage is reached without any answer
made up for an unknown block; the GPU is declared as missing.

"verify" adds the controls: altered images must be refused by the original code, and nothing may depend on the
laboratory levels of the unknown GPIO lines. The disk image and the output are private (firmware, serial
numbers); without --console this program prints stages, times and program counters only.

"run" can also compare this start with the radio: --compare uses the U-Boot text that the radio keeps in its
uboot_log partition, --kernel-log a kernel log saved by the radio (last_kmsg of its cache partition; those logs
are recovery starts, so add --recovery).
"""
import argparse
import concurrent.futures
import difflib
import json
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from . import recovery_fat
else:
    # Standalone script, qtest helper or file-spec import from another cwd.
    # File-spec loaders do not put the script directory on sys.path.
    project = str(Path(__file__).resolve().parents[2])
    if project not in sys.path:
        sys.path.insert(0, project)
    from Emulation.QEMU import recovery_fat

SECTOR = 512
USER_AREA = 8 * 1024 * 1024                 # the image starts with the two 4 MiB boot partitions
RPMB_BYTES = 4 * 1024 * 1024 + SECTOR       # partition plus the sector with key and counter (patch 0009)
ERASE_STEP = 1 << 30                        # one monitor command cannot erase 2 GiB
MEMORY = '6291452K'                         # end of the original memory node
SPARSE = ',reserve=off' if sys.platform == 'linux' else ''     # hosts with less memory, such as a Pi 4

SPL_BASE, SPL_ENTRY = 0x5500, 0x5700        # image header, first instruction
SPL_TRAILER = 0x400                         # certificate that follows the payload
TRAINING, TRAINING_END, TRAINING_CALL = 0x8818, 0x8928, 0x6138
PRINT, RELEASE_DRAM, WRITE_DRAM_TABLE = 0x6330, 0x7FAC, 0xD0B8
RANK_STATE = 0x153F4                        # rank count, then the sizes at +4 and +12
RANKS = (2 << 30, 4 << 30)
NOTE = b'\r\nK706 LAB: DRAM training not run, 2 GiB + 4 GiB assumed\r\n\0'

# Laboratory inputs. The unique key and the fuses of the real part are in no backup.
UNIQUE_KEY = b'K706-LAB-HUK-NOT-A-DEVICE-KEY-01'
# Neutral calibration of the 12 temperature sensors: 0x80 in each of their bytes. The device tree gives their place
# in the copy that the SPL makes of the fuse blocks 72 to 95 at 0x15c04.
THERMAL_FUSES = {72 + 10: 0x80008080, 72 + 11: 0x80800000, 72 + 14: 0x00008000, 72 + 15: 0x80008000,
                 72 + 16: 0x80808080}
# Lines 8 (reverse gear), 134 and 135 (side cameras) raise an active-high interrupt in the original kernel, so
# they idle low, like line 24 from the wireless chip, which has no power yet. Lines 144 and 145 are the interrupt
# and the reset of the touch controller, both active low. Nothing is known about lines 16, 32 and 55.
GPIO_LEVELS = {88: 1, 124: 1, 125: 1, 50: 0, 86: 0, 46: 0, 28: 0, 54: 0,
               8: 0, 134: 0, 135: 0, 24: 0, 144: 1, 145: 1, 16: 0, 32: 0, 55: 0}
UNKNOWN_GPIO = (50, 86, 46, 28, 16, 32, 55)
OLD_CONTENTS = 64 << 20                     # real DRAM is not zero when the SPL starts: noise put there on request
OLD_CONTENTS_AT = (*range(0x80000000, 0xA0000000, OLD_CONTENTS), 0xFC000000)    # loaders, display, kernel log

KERNEL_AT = 0x80080000                      # U-Boot puts the kernel there and does not randomise it

STAGES = (('SPL', 'chip id :'), ('SML', 'BL31: v'), ('U-Boot', 'U-Boot 2015.07'),
          ('verified boot', 'set_root_of_trust succeeded'), ('kernel', 'Booting Linux on physical CPU'))
# The kernel says little on the console: these are looked up in its message buffer, every few seconds.
KERNEL_STAGES = ('partitions', 'init', 'recovery')
KERNEL_LOOK = 4
PARTITIONS = tuple(f'p{index}' for index in range(1, 47))
REFUSED_SUPER = 'super-rejected'             # internal verify control, never a successful Android start
FIRST_INIT = 'init: init first stage started!'
SECOND_INIT = 'init: init second stage started!'
BAD_GEOMETRY = 'init: [liblp]Logical partition metadata has invalid geometry magic signature.'
OWNERS = (('SPL', 0x5500, 0x1D000), ('SML', 0x94000000, 0x94020000), ('U-Boot', 0x9F000000, 0xA0000000),
          ('TrustOS', 0xFFFFFFFFE0000000, 0xFFFFFFFFF0000000), ('kernel', 0xFFFFFF8000000000, 0xFFFFFFC000000000))


class ChainError(Exception):
    """The inputs are not the ones this program was written for."""


def kernel_stages(messages):
    """Ordered observations in one printk snapshot, not loose prefixes from different boots."""
    tables = [(index, line.split()) for index, line in enumerate(messages)
              if line.lstrip().startswith('mmcblk0: p')]
    if len(tables) != 1 or tables[0][1] != ['mmcblk0:', *PARTITIONS]:
        return ()
    stages = ('partitions',)
    if messages.count(FIRST_INIT) != 1 or messages.index(FIRST_INIT) <= tables[0][0]:
        return stages
    first = messages.index(FIRST_INIT)
    if SECOND_INIT in messages:
        second = messages.index(SECOND_INIT)
        if second <= first or BAD_GEOMETRY in messages:
            return stages
        stages += ('init',)
        if any(line.startswith("init: starting service 'recovery'") for line in messages[second + 1:]):
            stages += ('recovery',)
        return stages

    # An unrelated reset, a timeout or a single unreadable copy is not the expected failure.
    # Both geometry reads fail before init names the missing metadata and gives up the mount.
    try:
        primary = messages.index(BAD_GEOMETRY, first + 1)
        backup = messages.index(BAD_GEOMETRY, primary + 1)
        failure = messages.index('init: Failed to mount required partitions early ...', backup + 1)
        messages.index('init: Reboot ending, jumping to kernel', failure + 1)
    except ValueError:
        return stages
    if any(re.fullmatch(r'init: Could not read logical partition metadata from /dev/block/\S*/by-name/super', line)
           for line in messages[backup + 1:failure]):
        stages += (REFUSED_SUPER,)
    return stages


def mounted_volumes(messages):
    """Tie each successful mount to the mapper actually created for this volume; dm numbers may change."""
    created, mounted = {}, set()
    for line in messages:
        mapping = re.fullmatch(r'init: \[libfs_mgr\]Created logical partition (\w+) on device (/dev/block/dm-\d+)', line)
        if mapping:
            created[mapping[1]] = mapping[2]
        mount = re.fullmatch(r'init: \[libfs_mgr\]__mount\(source=(/dev/block/dm-\d+),target=/(\w+),'
                             r'type=ext4\)=0: Success', line)
        if mount and created.get(mount[2]) == mount[1]:
            mounted.add(mount[2])
    return mounted


def check_guest(messages, expected):
    """Extra checks for P2 verify, never used to change what the guest sees or how it boots."""
    stages = kernel_stages(messages)
    if not stages or stages[-1] != expected or any('Kernel panic' in line for line in messages):
        return 'missing or contradictory guest evidence for ' + expected
    memory = [re.match(r'Memory: (\d+)K/(\d+)K available .*? (\d+)K reserved, (\d+)K cma-reserved\)', line)
              for line in messages if line.startswith('Memory: ')]
    if len(memory) != 1 or not memory[0]:
        return 'missing memory accounting'
    available, total, reserved, cma = map(int, memory[0].groups())
    if f'{total}K' != MEMORY or not available or not reserved or available + reserved != total or cma:
        return 'wrong memory accounting'
    if expected == REFUSED_SUPER:
        return 'unexpected successful volume mount' if mounted_volumes(messages) else None
    first_stage = messages[messages.index(FIRST_INIT) + 1:messages.index(SECOND_INIT)]
    if not any('SELinux: Loaded policy from ' in line for line in first_stage):
        return 'no SELinux policy load before second stage'
    if expected == 'init':
        missing = {'system', 'vendor', 'product'} - mounted_volumes(first_stage)
        if missing:
            return 'missing logical mount: ' + ', '.join(sorted(missing))
    return None


def branch_link(site, target):
    """AArch64 BL instruction."""
    return 0x94000000 | (target - site) >> 2 & 0x03FFFFFF


def training_stub(base=TRAINING):
    """Body of the replacement function: say it, state the ranks, call the original hand-off code."""
    program = [
        0xA9BF7BFD, 0x910003FD,             # stp x29, x30, [sp, #-16]!; mov x29, sp
        ('note', 0), ('call', PRINT),       # adr x0, NOTE; bl
        ('load', 0, RANK_STATE),            # ldr x0, =RANK_STATE
        0x52800041, 0xB9000001,             # mov w1, #2; str w1, [x0]
        ('load', 1, RANKS[0]), 0xF8004001,  # ldr x1, =size; stur x1, [x0, #4]
        ('load', 1, RANKS[1]), 0xF800C001,  # ldr x1, =size; stur x1, [x0, #12]
        ('call', WRITE_DRAM_TABLE), ('call', RELEASE_DRAM),
        0xA8C17BFD, 0xD65F03C0, 0xD503201F,  # ldp x29, x30, [sp], #16; ret; nop
    ]
    pool = [item[2] for item in program if isinstance(item, tuple) and item[0] == 'load']
    pool_at = 4 * len(program)
    note_at = pool_at + 8 * len(pool)
    words = []
    for index, item in enumerate(program):
        here = 4 * index
        if isinstance(item, int):
            word = item
        elif item[0] == 'call':
            word = branch_link(base + here, item[1])
        elif item[0] == 'note':
            word = 0x10000000 | (note_at - here & 3) << 29 | (note_at - here >> 2) << 5 | item[1]
        else:
            word = 0x58000000 | (pool_at + 8 * pool.index(item[2]) - here >> 2) << 5 | item[1]
        words.append(word)
    return struct.pack(f'<{len(words)}I{len(pool)}Q', *words, *pool) + NOTE


def prepare_spl(boot_partition):
    """RAM copy of the original SPL with the DRAM training replaced. Refuses any other SPL."""
    if boot_partition[:4] != b'DHTB':
        raise ChainError('the boot partition does not start with an SPL image')
    size = struct.unpack_from('<I', boot_partition, 0x30)[0]
    image = bytearray(boot_partition[:SECTOR + size + SPL_TRAILER])
    calls = {TRAINING_CALL: TRAINING, TRAINING + 0x14: PRINT, TRAINING + 0xE4: RELEASE_DRAM,
             TRAINING + 0xE8: WRITE_DRAM_TABLE}
    for site, target in calls.items():
        offset = site - SPL_BASE
        if offset + 4 > len(image) or struct.unpack_from('<I', image, offset)[0] != branch_link(site, target):
            raise ChainError(f'unknown SPL: no call to {target:#x} at {site:#x}')
    stub = training_stub()
    if len(stub) > TRAINING_END - TRAINING:
        raise ChainError('the replacement does not fit in the original function')
    image[TRAINING - SPL_BASE:TRAINING - SPL_BASE + len(stub)] = stub
    return bytes(image)


class Disk:
    """Read-only reference image, seen through qemu-img and the emulator's own block layer."""

    def __init__(self, path, exe, qemu_img):
        self.path, self.exe, self.qemu_img = Path(path).resolve(), exe, qemu_img
        information = json.loads(self.tool('info', '--output=json', self.path))
        self.format, self.size = information['format'], information['virtual-size']
        # Outside the partition table: both boot partitions, the table itself and its backup at the end.
        self.areas = {'mmcblk0boot0': (0, USER_AREA // 2), 'mmcblk0boot1': (USER_AREA // 2, USER_AREA // 2),
                      'gpt': (USER_AREA, 34 * SECTOR), 'gpt_backup': (self.size - 33 * SECTOR, 33 * SECTOR)}
        self.partitions = {}

    def tool(self, *arguments):
        child = subprocess.run([str(self.qemu_img), *map(str, arguments)], capture_output=True, text=True)
        if child.returncode:
            raise ChainError(f'qemu-img {arguments[0]} failed: {child.stderr.strip()[-300:]}')
        return child.stdout

    def read(self, offset, length, scratch):
        first, last = offset // SECTOR, (offset + length + SECTOR - 1) // SECTOR
        target = scratch / 'read.bin'
        target.unlink(missing_ok=True)
        self.tool('dd', '-f', self.format, '-O', 'raw', f'bs={SECTOR}', f'skip={first}', f'count={last}',
                  f'if={self.path}', f'of={target}')
        data = target.read_bytes()[offset - first * SECTOR:][:length]
        target.unlink()
        return data

    def find_partitions(self, scratch):
        header = self.read(USER_AREA + SECTOR, SECTOR, scratch)
        if header[:8] != b'EFI PART':
            raise ChainError('no partition table 8 MiB into the image: two boot partitions must come first')
        table, count, size = struct.unpack_from('<Q', header, 72)[0], *struct.unpack_from('<II', header, 80)
        entries = self.read(USER_AREA + table * SECTOR, count * size, scratch)
        for index in range(count):
            entry = entries[index * size:(index + 1) * size]
            first, last = struct.unpack_from('<QQ', entry, 32)
            if first:
                name = entry[56:128].decode('utf-16-le').rstrip('\0')
                self.partitions[name] = (USER_AREA + first * SECTOR, (last - first + 1) * SECTOR)

    def verify_partitions(self, scratch):
        """Validate the intact input before any destructive control runs on its own overlay."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from Scripts.verify import gpt_bytes

        try:
            front = gpt_bytes(self.read(*self.areas['gpt'], scratch), True)
            tail = gpt_bytes(self.read(*self.areas['gpt_backup'], scratch), False)
        except (ValueError, struct.error) as error:
            raise ChainError(f'bad reference GPT: {error}') from error
        if front[:2] != tail[1::-1] or front[2:] != tail[2:]:
            raise ChainError('reference GPT and backup disagree')
        if front[:2] != (1, 244252672 - 1) or USER_AREA + (front[1] + 1) * SECTOR != self.size:
            raise ChainError('GPT does not describe the K706 eMMC user area')
        if front[2] < 34 or front[3] >= front[1] - 32:
            raise ChainError('GPT usable range includes reserved sectors')
        ranges = front[-1]
        if len(ranges) != len(PARTITIONS) or not all(name for _, _, name in ranges):
            raise ChainError('expected 46 named K706 partitions')
        self.partitions = {name: (USER_AREA + start * SECTOR, (stop - start + 1) * SECTOR)
                           for start, stop, name in ranges}

    def overlay(self, folder, changes=()):
        """New overlay with changes: (partition, offset) flips one bit, (partition, offset, number) erases that
        many bytes and (partition, offset, bytes) writes them. The reference image is never written."""
        target = folder / 'disk.qcow2'
        self.tool('create', '-q', '-f', 'qcow2', '-F', self.format, '-b', self.path, target)
        commands = ['']                     # the first line only wakes the monitor up
        files = []
        for name, offset, *content in changes:
            start, size = {**self.partitions, **self.areas}.get(name, (0, 0))
            data = content[0] if content else None
            length = data if isinstance(data, int) else len(data) if content else 1
            if not 0 <= offset < offset + length <= size:
                raise ChainError(f'no partition {name} with {length} bytes at {offset:#x}')
            if isinstance(data, int):
                commands += [f'qemu-io disk "write -z {start + offset + step} {min(ERASE_STEP, length - step)}"'
                             for step in range(0, length, ERASE_STEP)]
                continue
            if data is None:
                action = f'-P {self.read(start + offset, 1, folder)[0] ^ 1:#x}'
            else:
                files.append(folder / f'change{len(files)}.bin')
                files[-1].write_bytes(data)
                action = f'-s {files[-1].name}'
            commands.append(f'qemu-io disk "write {action} {start + offset} {length}"')
        if changes:
            child = subprocess.run(
                [str(self.exe), '-M', 'none', '-nodefaults', '-display', 'none', '-S', '-monitor', 'stdio',
                 '-drive', f'if=none,id=disk,format=qcow2,file={target}'],
                input='\n'.join([*commands, 'quit', '']), capture_output=True, text=True, timeout=300, cwd=folder)
            for path in files:
                path.unlink()
            if len(re.findall(r'wrote (\d+)/\1 bytes', child.stdout)) != len(commands) - 1:
                raise ChainError('the overlay could not be altered')
        return target


# P3.1: no filename, host USB redirection, partition table or package input.
# A null-co medium is deterministic only with read-zeroes explicitly enabled.
USB_BYTES = 64 << 20


def recovery_usb_args(mode):
    if mode not in ('absent', 'blank'):
        raise ChainError('only an absent or blank recovery USB device is supported')
    args = ['-global', 'sprd-musb.diagnostics=on']
    if mode == 'blank':
        args += ['-blockdev', f'driver=null-co,node-name=empty-stick,size={USB_BYTES},read-zeroes=on,read-only=on',
                 '-device', 'usb-storage,bus=usb-bus.0,port=1,drive=empty-stick,removable=on']
    return args


class Run:
    """One start of the chain in its own folder."""

    def __init__(self, folder, options, disk, spl, cpus=1, changes=(), unique_key=UNIQUE_KEY, gpio=GPIO_LEVELS,
                 used_memory=False, thread=None, log_emmc=False, recovery_usb=None, retained=None):
        usb_args = []
        if retained is not None and recovery_usb != 'after-cut-retained':
            raise ChainError('retained medium only valid on its own cold path')
        if recovery_usb in ('after-cut-no-drive', 'after-cut-retained'):
            # The persisted message, not a key, must select the boot mode on both branches.
            if (changes or used_memory or cpus != 8 or gpio != GPIO_LEVELS or
                    unique_key != UNIQUE_KEY or not log_emmc):
                raise ChainError('post-cut observation needs ordinary GPIOs, eight CPUs and recorded eMMC')
            if recovery_usb == 'after-cut-retained':
                from Emulation.QEMU import recovery_ota
                if (not isinstance(retained, recovery_ota.RetainedMedium) or
                        retained.package is not getattr(options, 'package', None)):
                    raise ChainError('retained USB requires a validated post-cut medium')
            else:
                usb_args = recovery_usb_args('absent')
        elif recovery_usb is not None:
            if changes or gpio != {**GPIO_LEVELS, 124: 0} or used_memory or cpus != 8:
                raise ChainError('recovery USB requires an intact key-entry control with eight CPUs')
            if recovery_usb == 'stock-ota-2026':
                from Emulation.QEMU import recovery_ota
                if (not log_emmc or unique_key != UNIQUE_KEY or
                        not isinstance(getattr(options, 'package', None), recovery_ota.Verified)):
                    raise ChainError('stock OTA requires verified input and eMMC write accounting')
            elif recovery_usb not in recovery_fat.MODES:
                usb_args = recovery_usb_args(recovery_usb)
        self.usb_medium = None
        if recovery_usb is None:
            shutil.rmtree(folder, ignore_errors=True)
        # USB trials must never reuse or remove a previous guest directory.
        folder.mkdir(parents=True, exist_ok=False)
        if recovery_usb in recovery_fat.MODES:
            self.usb_medium = recovery_fat.Medium(folder, recovery_usb, disk.tool)
        elif recovery_usb == 'stock-ota-2026':
            self.usb_medium = recovery_ota.Medium(folder, options.package, disk.tool)
        elif recovery_usb == 'after-cut-retained':
            self.usb_medium = retained
        if self.usb_medium is not None:
            usb_args = self.usb_medium.args()
        self.folder, self.quiet, self.limit = folder, options.quiet, options.seconds
        self.echo = options.console and options.action == 'run'
        (folder / 'spl.bin').write_bytes(spl)
        (folder / 'rpmb.img').write_bytes(bytes(RPMB_BYTES))
        fuses = {1: 0xFFFF0000, **THERMAL_FUSES}
        fuses.update({24 + index: word for index, word in enumerate(struct.unpack('>8I', unique_key or bytes(32)))})
        listener = socket.create_server(('127.0.0.1', 0))
        listener.settimeout(60)
        settings = [
            'k706-aon-gates.id-lab=on', 'k706-aon-gates.id-low=0x6b4c0000', 'k706-aon-gates.id-high=0x53686172',
            'k706-aon-gates.id-version=3', 'k706-aon-gates.bond-opt0=0x20', 'sprd-adi.clk32kless-status=0x8000',
            'sprd-adi.efs-lab=on', 'sprd-adi.pwr-prot-lab=on', 'emmc.boot-config=8',
            'sprd-sec-efuse.blocks=' + ':'.join(f'{block}={word:#x}' for block, word in fuses.items()),
            'k706-aon-gates.gpio-inputs=' + ':'.join(f'{line}={level}' for line, level in gpio.items()),
        ]
        # Optional host-side recorder on the guest-facing side of the disposable
        # QCOW2 child. No boot, RPMB or reference path is redirected to the log.
        child = disk.overlay(folder, changes)
        medium = f'format=qcow2,file={child}'
        self.emmc_log = None
        diagnostics = 'guest_errors,unimp'
        if usb_args:
            diagnostics += (',trace:scsi_req_parsed,trace:scsi_req_parsed_lba,trace:usb_msd_cmd_complete'
                            ',trace:usb_msd_send_status,trace:usb_msd_cmd_cancel,trace:usb_msd_fatal_error')
        if log_emmc:
            self.emmc_log = folder / 'emmc-writes.bin'
            self.emmc_log.touch(exist_ok=False)
            diagnostics += ',trace:sdcard_write_block,trace:sdcard_erase'
            medium = (f'driver=blklogwrites,file.driver=qcow2,file.file.driver=file,file.file.filename={child},'
                      f'log.driver=file,log.filename={self.emmc_log},log-sector-size={SECTOR}')
        machine = f'k706,el3=on,chain=on,kernel-entry={SPL_ENTRY:#x},memory-backend=ddr'
        if usb_args:
            machine += ',recovery-usb=on'
        self.command = [
            str(options.exe), '-object', f'memory-backend-ram,id=ddr,size={MEMORY}' + SPARSE,
            '-machine', machine,
            '-accel', f'tcg,thread={thread or options.thread}', '-cpu', 'cortex-a55', '-smp', str(cpus),
            '-nodefaults', '-no-user-config', '-display', 'none', '-nic', 'none', '-no-reboot',
            '-serial', 'null', '-serial', f'file:{folder / "uart1.txt"}',
            '-qmp', f'tcp:127.0.0.1:{listener.getsockname()[1]}', '-d', diagnostics, '-D', str(folder / 'qemu.log'),
            '-device', f'loader,file={folder / "spl.bin"},addr={SPL_BASE:#x},force-raw=on',
            '-drive', f'if=sd,index=0,{medium}',
            '-drive', f'if=sd,index=1,format=raw,file={folder / "rpmb.img"}',
        ]
        self.command += usb_args
        for setting in settings:
            self.command += ['-global', setting]
        if used_memory:
            (folder / 'noise.bin').write_bytes(random.Random(706).randbytes(OLD_CONTENTS))
            for address in OLD_CONTENTS_AT:
                self.command += ['-device', f'loader,file={folder / "noise.bin"},addr={address:#x},force-raw=on']
        (folder / 'command.txt').write_text('\n'.join(self.command), encoding='utf-8')
        self.messages = open(folder / 'messages.txt', 'wb')
        self.process = subprocess.Popen(self.command, stdin=subprocess.DEVNULL, stdout=self.messages, stderr=self.messages)
        self.started = time.monotonic()
        try:
            self.link, _ = listener.accept()
        except TimeoutError:
            self.process.kill()
            raise ChainError(f'QEMU did not start, see {folder / "messages.txt"}') from None
        finally:
            listener.close()
        self.stream = self.link.makefile('rw', encoding='utf-8', newline='\n')
        self.stream.readline()
        self.qmp('qmp_capabilities')

    def qmp(self, command, **arguments):
        self.stream.write(json.dumps({'execute': command, 'arguments': arguments}) + '\n')
        self.stream.flush()
        for line in self.stream:
            answer = json.loads(line)
            if 'return' in answer:
                return answer['return']
            if 'error' in answer:
                raise ChainError(answer['error']['desc'])
        raise ChainError('QEMU ended')

    def console(self):
        path = self.folder / 'uart1.txt'
        return path.read_bytes().decode(errors='replace') if path.exists() else ''

    def completed_guest_reset(self, error):
        """A guest reset with -no-reboot can close QMP before Popen.poll sees the exit.

        Do not send a second stop to a closing socket. Never turn a host-side error,
        an unexplained disconnect or a non-zero QEMU exit into an observed reboot.
        """
        if not (isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) or
                isinstance(error, ChainError) and str(error) == 'QEMU ended'):
            return False
        try:
            if self.process.wait(timeout=5) != 0:
                return False
        except subprocess.TimeoutExpired:
            return False
        console = self.console()
        log = (self.folder / 'qemu.log').read_text(encoding='utf-8', errors='replace')
        return (console.count('reboot: Restarting system') == 1 and 'Kernel panic' not in console and
                log.count('PMIC watchdog expired: guest reset ') == 1)

    def wait(self, last_stage='kernel', settle=0, kernel=None, *, trace_reset=False):
        """Follow console and kernel messages up to one stage, or until nothing new is said; then stop the machine."""
        reached, size, changed, final = {}, -1, self.started, None
        messages, look = [], self.started
        fast = last_stage == REFUSED_SUPER
        while self.process.poll() is None:
            now, text = time.monotonic(), self.console()
            if len(text) != size:
                if self.echo:
                    print(text[max(size, 0):].replace('\r', ''), end='', flush=True)
                size, changed = len(text), now
            for name, mark in STAGES:
                if mark in text:
                    reached.setdefault(name, round(now - self.started, 1))
            if kernel and 'kernel' in reached and last_stage not in dict(STAGES) and now >= look:
                try:
                    self.qmp('stop')
                    newest = kernel.messages(self)
                    self.qmp('cont')
                except (ChainError, OSError) as error:
                    if trace_reset and ('recovery' not in reached or not self.completed_guest_reset(error)):
                        raise
                    break
                if newest != messages:
                    messages, changed = newest, now
                for name in kernel_stages(messages):
                    reached.setdefault(name, round(now - self.started, 1))
                # The failure and automatic reboot can both happen between two ordinary log samples.
                # For recovery diagnostics sample faster only after the service starts.
                # No interrupt, input or timeout inside the guest is changed.
                fast = last_stage == REFUSED_SUPER or (trace_reset and 'recovery' in reached)
                look = time.monotonic() + (0.1 if fast else KERNEL_LOOK)
            if last_stage in reached:
                final = final or now
                if now - final >= settle:
                    break
            elif now - changed > self.quiet or now - self.started > self.limit:
                break
            time.sleep(0.1 if fast else 0.25)
        counters = []
        if self.process.poll() is None:
            try:
                self.qmp('stop')
                registers = self.qmp('human-monitor-command', **{'command-line': 'info registers -a'})
                (self.folder / 'registers.txt').write_text(registers, encoding='utf-8')
                counters = [int(value, 16) for value in re.findall(r'PC=([0-9a-f]+)', registers)]
                if kernel and 'kernel' in reached:
                    messages = kernel.messages(self)
            except (ChainError, OSError) as error:
                if not trace_reset or 'recovery' not in reached or not self.completed_guest_reset(error):
                    raise
        return {'reached': reached, 'pc': counters, 'in': owner(counters[0]) if counters else 'QEMU ended',
                'permanent': self.permanent_changes(), 'messages': messages}

    def permanent_changes(self):
        """What this start did to fuses, card settings or RPMB key and could not be undone on the radio."""
        with open(self.folder / 'qemu.log', encoding='utf-8', errors='replace') as log:
            return list(dict.fromkeys(line.split(': it cannot')[0].strip() for line in log if 'PERMANENT' in line))

    def close(self):
        if self.process.poll() is None:
            try:
                self.qmp('quit')
            except (ChainError, OSError):
                pass
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.link.close()
        self.messages.close()
        if self.usb_medium is not None:
            self.usb_medium.cleanup()
        for name in ('disk.qcow2', 'spl.bin', 'noise.bin', 'emmc-writes.bin'):
            (self.folder / name).unlink(missing_ok=True)


def owner(counter):
    for name, first, last in OWNERS:
        if first <= counter < last:
            return name
    return 'unknown'


def controls(eight):
    """name: (settings of the run, last stage expected, code that must hold the CPU when it is refused)."""
    high = {line: 1 if line in UNKNOWN_GPIO else level for line, level in GPIO_LEVELS.items()}
    trustos, trustos_backup = ('trustos', 0x100000), ('trustos_bak', 0x100000)
    android = {'cpus': eight, 'thread': 'multi', 'until': 'init'}
    return {
        'original images': ({}, 'kernel', None),
        'original images, repeated': ({}, 'kernel', None),
        f'original images, {eight} CPUs': ({'cpus': eight}, 'kernel', None),
        'unknown GPIO levels inverted': ({'gpio': high}, 'kernel', None),
        'memory with old contents': ({'used_memory': True}, 'kernel', None),
        'TrustOS altered, backup intact': ({'changes': [trustos]}, 'kernel', None),
        'TrustOS and its backup altered': ({'changes': [trustos, trustos_backup]}, 'SPL', 'SPL'),
        'SML and its backup altered': ({'changes': [('sml', 0x4000), ('sml_bak', 0x4000)]}, 'SPL', 'SPL'),
        'boot image altered': ({'changes': [('boot', 0x200000)]}, 'U-Boot', 'TrustOS'),
        'no unique key in the fuses': ({'unique_key': None}, 'U-Boot', 'TrustOS'),
        f'original Android to its init, {eight} CPUs': (android, 'init', None),
        'the same, unknown GPIO levels inverted': ({**android, 'gpio': high}, 'init', None),
        'original recovery system to its program': ({**android, 'recovery': True, 'until': 'recovery'}, 'recovery', None),
        'table of the logical partitions erased': (
            {**android, 'changes': [('super', 0, 1 << 20)], 'until': REFUSED_SUPER}, REFUSED_SUPER, None),
    }


def comparable(text):
    """Loader text without the times that it measures."""
    return re.sub(r'(time:? ?|consume:)\d+', r'\1-', text.split(STAGES[-1][1])[0])


def console_lines(text):
    """Loader lines without the time stamps and prefixes that differ between the console and the stored copy."""
    text = re.sub(r'\[\d{8}\] ?', '', text[text.find('U-Boot 2015.07'):].split(STAGES[-1][1])[0])
    lines = [re.sub(r'^(I2C|DRAM|In|Out|Err): +', '', line.strip()) for line in text.replace('\r', '').splitlines()]
    return [line for line in lines if line and not re.fullmatch(r'\[ *\d+\.\d+\] c\d+', line)]


def without_numbers(line):
    """Line that can be shown: some numbers and codes identify the radio."""
    return re.sub(r'0x[0-9a-fA-F]+|\b(?=\w*\d)\w{8,}\b|\b[0-9a-fA-F]{8}\b|\d+', '#', line)[:140]


def compare_lines(radio, bench):
    """Number of equal lines and the others, without what the radio printed after the last common line."""
    blocks = difflib.SequenceMatcher(None, radio, bench, autojunk=False).get_opcodes()
    if blocks and blocks[-1][0] == 'delete':
        blocks.pop()
    same = sum(last - first for kind, first, last, _, _ in blocks if kind == 'equal')
    others = [f'     {side} | {without_numbers(line)}' for kind, first, last, start, end in blocks if kind != 'equal'
              for side, lines in (('radio', radio[first:last]), ('bench', bench[start:end])) for line in lines]
    return same, others


def compare_with_radio(disk, scratch, console):
    """The radio keeps the U-Boot text of its last boots in 'uboot_log'."""
    if 'uboot_log' not in disk.partitions:
        return 'the image has no uboot_log partition'
    data = disk.read(*disk.partitions['uboot_log'], scratch).decode('utf-8', errors='replace')
    banner = re.search(r'U-Boot 2015\.07 \([^)]*\)', console)
    stored = [part for part in re.findall(r'U-Boot 2015\.07 [^\0]*', data) if banner and part.startswith(banner[0])]
    if not stored:
        return 'the image holds no boot text of this U-Boot'
    boots = r'on (\d+) times bootup'
    newest = max(stored, key=lambda part: int((re.findall(boots, part) or ['0'])[-1]))
    radio = console_lines(newest)
    same, others = compare_lines(radio, console_lines(console))
    return '\n'.join([f'{same} of the {len(radio)} U-Boot lines stored by the radio are identical here; the others:', *others])


def recovery_request():
    """First bytes of the misc partition when Android asks for the recovery system at the next start."""
    return b'boot-recovery'.ljust(64, b'\0') + b'recovery\n'


class KernelLog:
    """Message buffer of the kernel in one boot image, read from the memory of the stopped machine."""

    def __init__(self, image):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from Kernel.kallsyms import Kallsyms, printk_records
        size, page = struct.unpack_from('<I', image, 8)[0], struct.unpack_from('<I', image, 36)[0]
        self.symbols, self.records = Kallsyms.from_image(image[page:page + size]), printk_records

    def read(self, run, name, length=4):
        target = run.folder / 'memory.bin'
        run.qmp('pmemsave', val=KERNEL_AT + self.symbols.lookup(name), size=length, filename=target.as_posix())
        data = target.read_bytes()
        target.unlink()
        return data if length > 4 else struct.unpack('<I', data)[0]

    def snapshot(self, run):
        ring = self.read(run, '__log_buf', self.read(run, 'log_buf_len'))
        return self.records(ring, self.read(run, 'log_first_idx'), self.read(run, 'log_next_idx'))

    def messages(self, run):
        return [record.text.rstrip() for record in self.snapshot(run)]


def compare_kernel(saved_logs, bench):
    """Kernel messages of this start against logs saved by the radio. Order and numbers are left out: eight CPUs
    never write in the same order, and times, addresses and process numbers differ at every start."""
    radio = []
    for path in saved_logs:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        lines = [re.sub(r'^<\d+>\[ *\d+\.\d+\] (c\d+ ?)?', '', line).strip() for line in lines]
        radio.append(dict.fromkeys(without_numbers(line) for line in lines if line))
    here = [without_numbers(line.strip()) for line in bench if line.strip()]
    only_here = [line for line in here if not any(line in log for log in radio)]
    only_there = [line for line in radio[0] if all(line in log for log in radio) and line not in here]
    return '\n'.join([
        f'{len(here) - len(only_here)} of the {len(here)} kernel messages of this start are in the saved logs too',
        *(f'     only here | {line}' for line in dict.fromkeys(only_here)),
        f'{len(only_there)} messages are in all {len(radio)} saved logs and not here',
        *(f'     radio | {line}' for line in only_there)])


def show(name, result, verdict=''):
    stages = ', '.join(f'{stage} {seconds} s' for stage, seconds in result['reached'].items()) or 'none'
    counter = f'{result["pc"][0]:#x}' if result['pc'] else '-'
    print(f'{verdict:5}{name}\n     stages: {stages}\n     stopped in {result["in"]} at {counter}', flush=True)
    for line in result['permanent']:
        print(f'     {line}: NEVER repeat this start on the radio', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run', 'verify'))
    parser.add_argument('--exe', required=True, type=Path, help='qemu-system-aarch64 built with the K706 patches')
    parser.add_argument('--qemu-img', type=Path, help='default: the qemu-img found in PATH or next to --exe')
    parser.add_argument('--disk', required=True, type=Path, help='private eMMC image, both boot partitions first')
    parser.add_argument('--output', required=True, type=Path, help='private folder for console, log and registers')
    parser.add_argument('--cpus', type=int, default=8, choices=range(1, 9))
    parser.add_argument('--thread', choices=('single', 'multi'), default='single', help='TCG threads')
    parser.add_argument('--seconds', type=float, default=600, help='longest run (host time)')
    parser.add_argument('--quiet', type=float, default=45, help='give up after this many seconds without console output')
    parser.add_argument('--until', choices=('kernel', *KERNEL_STAGES), default='kernel', help='run: last stage')
    parser.add_argument('--settle', type=float, default=0, help='run: seconds to continue after that stage')
    parser.add_argument('--console', action='store_true', help='run: show the console text, which holds private numbers')
    parser.add_argument('--compare', action='store_true', help='run: compare with the U-Boot text stored by the radio')
    parser.add_argument('--recovery', action='store_true', help='run: start the recovery system, as Android asks for it')
    parser.add_argument('--kernel-log', type=Path, nargs='+', metavar='FILE', help='run: compare with saved kernel logs')
    parser.add_argument('--jobs', type=int, default=3, help='verify: runs at the same time')
    options = parser.parse_args()
    options.exe = options.exe.resolve()
    beside = next(options.exe.parent.glob('qemu-img*'), None)
    options.qemu_img = options.qemu_img or shutil.which('qemu-img') or beside
    if not options.qemu_img:
        parser.error('--qemu-img is needed')
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    disk = Disk(options.disk, options.exe, options.qemu_img)
    if options.action == 'verify':
        disk.verify_partitions(output)
        print('Preflight: primary and backup GPT agree, CRCs and 46 partition ranges valid', flush=True)
    else:
        disk.find_partitions(output)
    spl = prepare_spl(disk.read(0, 256 * 1024, output))

    wanted = ('boot', 'recovery') if options.action == 'verify' else ('recovery',) if options.recovery else ('boot',)
    kernels = {name: KernelLog(disk.read(*disk.partitions[name], output)) for name in wanted}

    def one(name, until='kernel', settle=0, recovery=False, **settings):
        if recovery:
            settings['changes'] = [*settings.get('changes', ()), ('misc', 0, recovery_request())]
        run = Run(output / re.sub(r'[^a-z0-9]+', '-', name.lower()), options, disk, spl, **settings)
        try:
            result = run.wait(until, settle, kernels['recovery' if recovery else 'boot'])
            result['console'] = comparable(run.console())
        finally:
            run.close()
        return result

    if options.action == 'run':
        result = one('run', options.until, options.settle, options.recovery, cpus=options.cpus)
        show(f'original boot chain, {options.cpus} CPUs', result)
        if options.compare:
            print(compare_with_radio(disk, output, result['console']))
        if options.kernel_log and 'kernel' in result['reached']:
            print(compare_kernel(options.kernel_log, result['messages']))
        return 0 if options.until in result['reached'] else 1

    failures, results = 0, {}
    cases = controls(options.cpus)
    with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
        jobs = {pool.submit(one, name, **settings): name for name, (settings, _, _) in cases.items()}
        for job in concurrent.futures.as_completed(jobs):
            name = jobs[job]
            _, expected, holder = cases[name]
            result = results[name] = job.result()
            good = list(result['reached'])[-1:] == [expected] and holder in (None, result['in'])
            reason = None
            if expected in ('init', 'recovery', REFUSED_SUPER):
                reason = check_guest(result['messages'], expected)
                if 'verified boot' not in result['reached']:
                    reason = 'verified boot marker missing'
                good = good and not reason
            failures += not good
            show(name, result, 'PASS' if good else 'FAIL')
            if reason:
                print(f'     {reason}', flush=True)
    same = results['original images']['console'] == results['original images, repeated']['console']
    failures += not same
    print(f'{"PASS" if same else "FAIL":5}two runs print the same console text')
    lasting = [name for name, result in results.items()
               if cases[name][1] == cases[name][0].get('until', 'kernel') and result['permanent']]
    failures += bool(lasting)
    print(f'{"FAIL" if lasting else "PASS":5}no good start changes fuses, card settings or RPMB key for ever')
    print(f'{len(cases) + 2 - failures} of {len(cases) + 2} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except ChainError as error:
        sys.exit(f'boot_chain: {error}')
