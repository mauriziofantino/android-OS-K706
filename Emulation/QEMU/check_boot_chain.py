#!/usr/bin/env python3
"""Register-level checks of K706 boot-chain devices and the opt-in direct clock bench.

No firmware is needed and none is read: QEMU runs with -accel qtest, so no guest instruction is executed,
and every expected value comes from a public standard, from Python's own library or from the model's
documented rules. A pass says that the models follow those rules, not that the radio's hardware does.

    python Emulation/QEMU/check_boot_chain.py --exe PATH_TO_QEMU
"""
import argparse
import hashlib
import hmac
import os
import random
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAM = 0x90000000
AON_APB = 0x327D0000
AP_APB = 0x71000000
AON_SEC = 0x32880000
FIREWALL = 0x32800000
SEC_TIMER = 0x32840000
AON_TIMER = 0x32050000
EFUSE = 0x32240000
PMU = 0x327E0000
CE = 0x71600000
DSI = 0x20400000
ADI = 0x32100000
SDHC = 0x71400000
SET, CLEAR = 0x1000, 0x2000

UNIQUE_KEY = bytes(range(0x40, 0x60))
EXE = None


class Machine:
    """One QEMU with the qtest accelerator; it connects back to this process over a local socket."""

    def __init__(self, *extra, cpus=2, blocks=None, machine='k706,el3=on,chain=on,kernel-entry=0x5700'):
        fuses = {1: 0xFFFF0000}
        fuses.update({24 + index: word for index, word in enumerate(struct.unpack('>8I', UNIQUE_KEY))})
        fuses.update(blocks or {})
        self.log = tempfile.TemporaryFile()
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(30)
            port = server.getsockname()[1]
            argv = [str(EXE), '-machine', machine, '-accel', 'qtest',
                    '-cpu', 'cortex-a55', '-smp', str(cpus), '-m', '2048', '-nodefaults', '-no-user-config',
                    '-display', 'none', '-nic', 'none', '-qtest', f'tcp:127.0.0.1:{port}', '-qtest-log', os.devnull,
                    '-d', 'guest_errors', '-global',
                    'sprd-sec-efuse.blocks=' + ':'.join(f'{block}={word:#x}' for block, word in fuses.items()),
                    *map(str, extra)]
            self.process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log)
            try:
                self.link, _ = server.accept()
            except TimeoutError:
                self.process.kill()
                raise RuntimeError('QEMU did not start: ' + self.errors()) from None
        self.link.settimeout(30)
        self.replies = self.link.makefile('rb')

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.link.close()
        self.process.terminate()
        self.process.wait(timeout=20)
        self.log.close()

    def errors(self):
        self.log.seek(0)
        return self.log.read().decode(errors='replace')

    def ask(self, line):
        self.link.sendall((line + '\n').encode())
        for reply in self.replies:
            if reply.startswith(b'OK'):
                return reply.split()[1:]
            if reply.startswith((b'FAIL', b'ERR')):
                raise RuntimeError(reply)
        raise RuntimeError('QEMU closed: ' + self.errors()[-800:])

    def read(self, address, size='l'):
        return int(self.ask(f'read{size} {address:#x}')[0], 16)

    def write(self, address, value, size='l'):
        self.ask(f'write{size} {address:#x} {value:#x}')

    def load(self, address, length):
        return bytes.fromhex(self.ask(f'read {address:#x} {length:#x}')[0].decode()[2:])

    def store(self, address, data):
        self.ask(f'write {address:#x} {len(data):#x} 0x{data.hex()}')

    def step(self, nanoseconds):
        self.ask(f'clock_step {nanoseconds}')

    # ------------------------------------------------ cryptographic engine
    def engine_on(self):
        self.write(AP_APB + SET, 1 << 30)

    def engine(self, unit, *words):
        """Queue one command and return (finished commands, interrupt status), then clear the status."""
        for word in words:
            self.write(CE + 0x500 + 0x100 * unit, word)
        finished = self.read(CE + 0x514 + 0x100 * unit)
        status = self.read(CE + 0x20)
        self.write(CE + 0x24, 0xFFFFFFFF)
        return finished, status

    def engine_data(self, source, target, length):
        for register, value in ((0x48, length), (0x4C, length), (0x50, source), (0x54, target)):
            self.write(CE + register, value)

    def engine_words(self, register, data):
        for index, (word,) in enumerate(struct.iter_unpack('>I', data)):
            self.write(CE + register + 4 * index, word)

    def digest(self, mode, message, parts=1):
        """Hash one message, in one command or in two that pass their state through memory."""
        length = {2: 20, 3: 28, 4: 32, 5: 48, 6: 64}[mode]
        split = 128 if parts == 2 else 0
        self.store(RAM, message or b'\0')
        self.store(RAM + 0x20000, b'\xEE' * 80)
        if split:
            self.engine_data(RAM, RAM + 0x20000, split)
            result = self.engine(0, 0x20200000, 1 | mode << 4, 0x00300002, 0, RAM + 0x21000)
            assert result == (1, 1), result
        self.engine_data(RAM + split, RAM + 0x20000, len(message) - split)
        config = 0x00300014 | (0 if split else 2)
        result = self.engine(0, 0x20200000, 1 | mode << 4, config, RAM + 0x21000, 0)
        assert result == (1, 1), result
        output = self.load(RAM + 0x20000, length + 4)
        assert output[length:] == b'\xEE' * 4, 'written past the digest'
        return output[:length]

    def cipher(self, mode, data, key=None, iv=b'', key2=b'', decrypt=False, output=None):
        """One AES command. Without a key the engine takes the unique key from the fuses."""
        size = {16: 0, 24: 1, 32: 2}[len(key) if key else 32]
        self.store(RAM, data or b'\0')
        self.engine_data(RAM, RAM + 0x20000, len(data))
        self.engine_words(0x70, iv)
        self.engine_words(0x80, key or b'')
        self.engine_words(0xA0, key2)
        config = 0x00300016
        if not key:
            self.write(CE + 0x340, 32 << 21 | 4 * 24 << 1)
            config |= 1 << 9
        result = self.engine(0, 0x20000000, 1 | decrypt << 4 | mode << 8 | size << 12, config, 0, 0)
        assert result[0] == 1, result
        return result[1], self.load(RAM + 0x20000, output or len(data))


class RecoveryUsb(unittest.TestCase):
    """P3.1/P3.2: real USB packets and BOT commands without loading any firmware."""
    MACHINE = 'k706,el3=on,chain=on,kernel-entry=0x5700,recovery-usb=on'
    USB = 0x5fff0000
    LL = RAM + 0x8000
    DATA = RAM + 0x10000

    def machine(self, medium='blank'):
        if __package__:
            from . import boot_chain
        else:
            import boot_chain
        self.m = self.enterContext(Machine(*boot_chain.recovery_usb_args(medium), machine=self.MACHINE))
        return self.m

    def rd(self, reg, size='b'):
        return self.m.read(self.USB + reg, size)

    def wr(self, reg, value, size='b'):
        self.m.write(self.USB + reg, value, size)

    def host(self, present=True):
        self.assertEqual(0x80, self.rd(0x60))
        self.assertTrue(self.rd(0x1f) & 4)
        self.wr(0x0b, 0xf7)
        self.wr(6, 0xffff, 'w')
        self.wr(8, 0xfffe, 'w')
        self.wr(1, 0x20)
        self.wr(0x60, 1)
        self.m.step(20_000_000)
        self.assertEqual(0, self.rd(10))  # no connection without host force
        self.wr(0x34b, 0x41)
        self.m.step(20_000_000)
        self.assertEqual(0x10 if present else 0, self.rd(10))
        self.assertEqual(0, self.rd(10))
        self.assertEqual(0x5d if present else 0x1d, self.rd(0x60))
        self.wr(1, 0x28)
        self.m.step(50_000_000)
        self.wr(1, 0x20)
        self.assertEqual(0x30 if present else 0x20, self.rd(1))

    def ep0(self, command, expected):
        self.wr(0x12, command, 'w')
        self.m.step(250_000)
        self.assertEqual(1, self.rd(2, 'w'))
        self.assertEqual(0, self.rd(2, 'w'))
        self.assertEqual(expected, self.rd(0x102, 'w'))  # same register through flat view

    def control(self, kind, request, value, length=0):
        setup = struct.pack('<BBHHH', kind, request, value, 0, length)
        for word in struct.unpack('<II', setup):
            self.wr(0x20, word, 'l')
        self.ep0(0x0a, 0)
        if length:
            self.ep0(0x20, 1)
            count = self.rd(0x18, 'w')
            self.assertLessEqual(count, length)
            result = bytes(self.rd(0x20) for _ in range(count))
            self.ep0(0x42, 0)
            return result
        self.ep0(0x60, 1)

    def enumerate(self):
        self.host()
        self.assertEqual(b'\x12\x01', self.control(0x80, 6, 0x100, 18)[:2])
        self.control(0, 5, 3)
        self.wr(0x80, 3)
        descriptor = self.control(0x80, 6, 0x200, 32)
        self.assertEqual((32, 8, 6, 0x50), (len(descriptor), *descriptor[14:17]))
        self.control(0, 9, 1)
        self.wr(0x0e, 1)
        self.wr(0x10, 512, 'w')
        self.wr(0x14, 512, 'w')
        self.wr(0x1a, 0x62)  # local TX1 -> device bulk OUT2
        self.wr(0x1c, 0x61)  # local RX1 <- device bulk IN1
        self.wr(0x88, 3)
        self.wr(0x8c, 3)
        self.wr(0x0e, 0)
        self.assertEqual(0x62, self.rd(0x11a))

    def dma(self, length, out=None, split=0):
        rx = out is None
        channel = 16 if rx else 1
        base = 0x1c00 + 32 * (channel - 1)
        self.m.store(self.DATA - 4, b'left' + (b'?' * length if rx else out) + b'end!')
        nodes = [(self.DATA, length, 5)]
        if split:
            nodes = [(self.DATA, split, 0), (self.DATA + split, length - split, 5)]
        self.m.store(self.LL, b''.join(struct.pack('<IHHII', addr, 32, size, flags, 0)
                                       for addr, size, flags in nodes))
        self.wr(base + 8, 0x34, 'l')
        self.wr(base + 20, self.LL, 'l')
        self.wr(base + 4, 1, 'l')
        for _ in range(100):
            self.m.step(250_000)
            if self.rd(0x100c, 'l'):
                break
        self.assertEqual(1 << (channel - 1), self.rd(0x100c, 'l'), self.m.errors()[-300:])
        self.assertEqual(0, self.rd(2, 'w') | self.rd(4, 'w'))
        self.assertEqual(0x40000, self.rd(base + 8, 'l') & 0x40000)
        residual = self.rd(base + 16, 'l') >> 16
        self.wr(base + 8, 0x14000034, 'l')
        self.assertEqual(0, self.rd(0x100c, 'l') | self.rd(0x1008, 'l'))
        data = self.m.load(self.DATA - 4, length + 8)
        self.assertEqual(b'leftend!', data[:4] + data[-4:])
        self.assertLessEqual(residual, length)
        return data[4:4 + length - residual]

    def scsi(self, cdb, length, split=0, status=0):
        # USB Mass Storage Bulk-Only Transport, CBW + optional data + CSW.
        cbw = struct.pack('<4sIIBBB16s', b'USBC', 706, length, 0x80, 0, len(cdb), cdb)
        self.assertEqual(cbw, self.dma(31, cbw))
        data = self.dma(length, split=split) if length else b''
        csw = self.dma(13)
        self.assertEqual((b'USBS', 706, 0, status), struct.unpack('<4sIIB', csw))
        return data

    def test_opt_in_only(self):
        with Machine() as m:
            self.assertEqual(0, m.read(self.USB + 0x60, 'b'))
            self.assertEqual(0, m.read(self.USB + 0x1f, 'b'))
        reject = subprocess.run([str(EXE), '-machine', 'k706,recovery-usb=on', '-accel', 'qtest',
                                 '-nodefaults', '-display', 'none', '-S'], capture_output=True, timeout=15)
        self.assertNotEqual(0, reject.returncode)
        self.assertIn(b'recovery-usb requires chain=on', reject.stderr)

    def test_no_connect_without_device(self):
        self.machine('absent')
        self.host(False)

    def test_drop_and_restore_session(self):
        self.machine()
        self.enumerate()
        self.wr(0x60, 0)
        self.assertEqual(0x20, self.rd(10))
        self.assertEqual(0x80, self.rd(0x60))
        self.wr(0x34b, 0)
        self.host()
        self.wr(0x80, 0)
        self.assertEqual(18, len(self.control(0x80, 6, 0x100, 18)))

    def ready_storage(self, *, sectors=131072):
        self.enumerate()
        inquiry = self.scsi(bytes.fromhex('120000002400'), 36)
        self.assertEqual(0, inquiry[0] & 31)
        self.assertIn(b'QEMU', inquiry)
        # The SCSI disk reports power-on/reset unit attention once. Handle
        # it through the real BOT status and REQUEST SENSE, not a retry loop.
        self.scsi(bytes(6), 0, status=1)
        sense = self.scsi(bytes.fromhex('030000001200'), 18)
        self.assertEqual((6, 0x29, 0), (sense[2] & 15, *sense[12:14]))
        self.scsi(bytes(6), 0)
        capacity = self.scsi(bytes.fromhex('25000000000000000000'), 8)
        self.assertEqual((sectors - 1, 512), struct.unpack('>II', capacity))

    def test_real_bulk_only_storage(self):
        self.machine()
        self.ready_storage()
        first_two = self.scsi(bytes.fromhex('28000000000000000200'), 1024, split=76)
        self.assertEqual(bytes(1024), first_two)

    def test_partitioned_fat32_through_usb(self):
        if __package__:
            from . import recovery_fat
        else:
            import recovery_fat
        folder = self.enterContext(tempfile.TemporaryDirectory())
        stick = recovery_fat.Medium(folder, 'fat32-ro', None)
        self.m = self.enterContext(Machine(*stick.args(), machine=self.MACHINE))
        self.ready_storage()
        expected = recovery_fat.empty_image()
        for lba in (0, 2048, 2049, 2054, 2080, 3073, 4066):
            read10 = struct.pack('>BBIBHB', 0x28, 0, lba, 0, 1, 0)
            data = self.scsi(read10, 512)
            self.assertEqual(expected[lba * 512:(lba + 1) * 512], data, lba)

    def test_sprd_global_pause_for_ep0_fifo(self):
        # MUSB_DMA_PAUSE is separate from the per-channel abort register.
        self.machine()
        self.host()
        self.assertEqual(0, self.rd(0x1000, 'l'))
        self.wr(0x1000, 0x10000, 'l')  # cannot set ACK from software
        self.assertEqual(0, self.rd(0x1000, 'l'))
        self.wr(0x1000, 1, 'l')
        self.assertEqual(0x10001, self.rd(0x1000, 'l'))
        self.wr(0x1002, 0, 'w')  # cannot drop the grant this way either
        self.assertEqual(1, self.rd(0x1002, 'w'))
        self.assertEqual(b'\x12\x01', self.control(0x80, 6, 0x100, 18)[:2])
        self.wr(0x1000, 0, 'l')
        self.assertEqual(0, self.rd(0x1000, 'l'))
        self.wr(0x1000, 1)
        self.wr(0x60, 0)
        self.assertEqual(0, self.rd(0x1000, 'l'))

    def test_global_pause_parks_and_resumes_same_list(self):
        self.machine()
        self.ready_storage()
        cdb = bytes.fromhex('28000000000000000200')
        cbw = struct.pack('<4sIIBBB16s', b'USBC', 707, 1024, 0x80, 0, len(cdb), cdb)
        self.dma(31, cbw)
        base = 0x1de0  # RX channel 16
        self.m.store(self.DATA - 4, b'left' + b'?' * 1024 + b'end!')
        self.wr(0x1000, 1, 'l')
        self.m.store(self.LL, bytes(16))  # no descriptor fetch while paused
        self.wr(base + 8, 0x34, 'l')
        self.wr(base + 20, self.LL, 'l')
        self.wr(base + 4, 1, 'l')
        self.m.step(5_000_000)
        self.assertEqual(1, self.rd(base + 4, 'l') & 1)
        self.assertEqual(0, self.rd(0x1008, 'l') | self.rd(4, 'w'))
        self.assertEqual(b'?' * 1024, self.m.load(self.DATA, 1024))
        self.m.store(self.LL, struct.pack('<IHHII', self.DATA, 32, 1024, 5, 0))
        self.wr(0x1000, 0, 'l')
        for _ in range(100):
            self.m.step(125_000)
            if self.m.load(self.DATA, 1) == b'\0':
                break
        self.wr(0x1000, 1, 'l')
        self.assertEqual(0x10001, self.rd(0x1000, 'l'))
        self.m.step(5_000_000)
        self.assertEqual(bytes(512) + b'?' * 512, self.m.load(self.DATA, 1024))
        self.assertEqual(0, self.rd(0x100c, 'l'))
        self.wr(0x1000, 0, 'l')
        self.wr(0x1000, 0, 'l')  # releasing twice cannot duplicate a packet
        self.m.step(500_000)
        self.assertEqual(1 << 15, self.rd(0x100c, 'l'))
        self.wr(base + 8, 0x14000034, 'l')
        self.assertEqual(b'left' + bytes(1024) + b'end!', self.m.load(self.DATA - 4, 1032))
        self.assertEqual((b'USBS', 707, 0, 0), struct.unpack('<4sIIB', self.dma(13)))
        self.assertEqual(0, self.rd(0x1008, 'l'))

    def test_clearing_parked_channel_cancels_resume(self):
        self.machine()
        self.enumerate()
        self.wr(0x1000, 1, 'l')
        self.wr(0x1c14, self.USB, 'l')  # invalid descriptor; a fetch would signal TX error
        self.wr(0x1c04, 1, 'l')
        self.wr(0x1c00, 0x8000, 'l')
        self.assertEqual(0, self.rd(0x1c04, 'l') & 1)
        self.wr(0x1c00, 0, 'l')
        self.wr(0x1000, 0, 'l')
        self.m.step(5_000_000)
        self.assertEqual(0, self.rd(2, 'w') | self.rd(4, 'w') | self.rd(0x1008, 'l'))

    def test_large_recovery_read_across_two_frame_bursts(self):
        if __package__:
            from . import recovery_fat
        else:
            import recovery_fat
        folder = self.enterContext(tempfile.TemporaryDirectory())
        stick = recovery_fat.Medium(folder, 'fat32-ro', None)
        self.m = self.enterContext(Machine(*stick.args(), '-global', 'sprd-musb.hs-burst=on', machine=self.MACHINE))
        self.ready_storage()
        image = recovery_fat.empty_image()
        # Two frames with an unaligned list split, placing non-zero BPB
        # data in the second frame on the first READ and first on the next.
        for lba in (1940, 2048, 3960):
            cdb = struct.pack('>BBIBHB', 0x28, 0, lba, 0, 120, 0)
            self.assertEqual(image[lba * 512:(lba + 120) * 512], self.scsi(cdb, 61440, split=23457))

    def test_invalid_dma_does_not_complete_or_touch_mmio(self):
        self.machine()
        self.enumerate()
        for addr in (0x94000000, 0x93fffff0, self.USB, 0xfffffff0):
            self.m.store(self.LL, struct.pack('<IHHII', addr, 32, 31, 5, 0))
            self.wr(0x1c14, self.LL, 'l')
            self.wr(0x1c04, 1, 'l')
            self.m.step(250_000)
            self.assertEqual(0, self.rd(0x100c, 'l'))
            self.assertEqual(0, self.rd(0x1c04, 'l') & 1)
            self.assertEqual(2, self.rd(2, 'w'))
            self.assertEqual(4, self.rd(0x112, 'w') & 4)
            self.wr(0x112, 0, 'w')
            self.assertEqual(0x5d, self.rd(0x60))


class SecureControl(unittest.TestCase):
    def test_aliases_and_gates(self):
        with Machine() as machine:
            machine.write(AON_SEC + 0x40, 0x10)
            machine.write(AON_SEC + SET + 0x40, 0x03)
            self.assertEqual(0x13, machine.read(AON_SEC + 0x40))
            machine.write(AON_SEC + CLEAR + 0x40, 0x11)
            self.assertEqual(0x02, machine.read(AON_SEC + 0x40))

            # The firewall answers at reset and keeps its words; behind a closed gate it does not answer.
            machine.write(FIREWALL + 0x9000, 0x12345678)
            self.assertEqual(0x12345678, machine.read(FIREWALL + 0x9000))
            machine.write(AON_SEC + CLEAR + 0x10, 1)
            machine.write(FIREWALL + 0x9000, 0)
            machine.read(FIREWALL + 0x9000)
            machine.write(AON_SEC + SET + 0x10, 1)
            self.assertEqual(0x12345678, machine.read(FIREWALL + 0x9000))
            self.assertIn('firewall: write 0x9000 refused, gate=0', machine.errors())

    def test_state_left_by_the_mask_rom(self):
        with Machine() as machine:
            self.assertEqual(1 << 15, machine.read(AP_APB))             # UART1 only
            self.assertEqual(1 << 17, machine.read(AON_APB + 4))        # APCPU_TS0 only

    def test_calibration_ends_only_when_started(self):
        with Machine() as machine:
            machine.write(AON_APB + 0x134, 1)
            self.assertEqual(1, machine.read(AON_APB + 0x134))
            machine.write(AON_APB + 0x134, 0x21)
            self.assertEqual(0x61, machine.read(AON_APB + 0x134))

    def test_cpu_power_state_follows_the_shutdown_bit(self):
        with Machine(cpus=2) as machine:
            self.assertEqual(7 << 16 | 7 << 24, machine.read(PMU + 0x378))
            machine.write(AON_SEC + 0x44, 0x80000000 >> 2)
            machine.write(PMU + 0x008, 1 << 25)
            self.assertEqual(7, machine.read(PMU + 0x378) >> 16 & 0xFF)
            machine.write(PMU + 0x008, 0)
            self.assertEqual(0, machine.read(PMU + 0x378) >> 16 & 0xFF)
            machine.write(PMU + 0x008, 1 << 25)
            self.assertEqual(7, machine.read(PMU + 0x378) >> 16 & 0xFF)

    def test_pmic_model_number_is_read_only(self):
        with Machine() as machine:
            machine.write(ADI + 0x21804, 0)
            machine.write(ADI + 0x28, 0x32121804)
            self.assertEqual(0x2730, machine.read(ADI + 0x2C) & 0xFFFF)


class MemoryFirewall(unittest.TestCase):
    """DRAM segment of the firewall. The plain accesses of this test are those of a non-secure master."""

    SML, TRUSTOS, END = 0x94000000, 0x94040000, 0x98000000

    @staticmethod
    def close_dram(machine, first, last, non_secure=0):
        """First and last page from 0x80000000, then masters: secure read, read, secure write, write."""
        segment = FIREWALL + 0xC000
        for index, word in enumerate((first, last, *[0xFFFFFFFF] * 4, *[non_secure] * 4,
                                      *[0xFFFFFFFF] * 4, *[non_secure] * 4)):
            machine.write(segment + 4 * index, word)

    def check_closed(self, machine):
        for address in (self.SML, self.TRUSTOS, self.END - 4):
            machine.write(address, 0xFFFFFFFF)
            self.assertEqual(0, machine.read(address), hex(address))
            self.assertIn(f'non-secure write to protected DRAM {address:#x} refused', machine.errors())
            self.assertIn(f'non-secure read of protected DRAM {address:#x} refused', machine.errors())
        for address in (self.SML - 4, self.END):
            machine.write(address, 0x706)
            self.assertEqual(0x706, machine.read(address), hex(address))

    def test_closed_memory_is_left_to_the_secure_world(self):
        message = bytes(range(256))
        with Machine() as machine:
            machine.engine_on()
            machine.store(self.TRUSTOS, message)
            self.close_dram(machine, 0x14000, 0x1403F)          # first step of the original SPL: SML only
            self.assertEqual(message, machine.load(self.TRUSTOS, 256))
            self.assertEqual(0, machine.read(self.SML))
            self.close_dram(machine, 0x14000, 0x17FFF)          # then TrustOS too
            self.check_closed(machine)
            machine.engine_data(self.TRUSTOS, RAM + 0x20000, 256)
            self.assertEqual((1, 1), machine.engine(0, 0x20200000, 0x41, 0x00300016, 0, 0))
            self.assertEqual(hashlib.sha256(message).digest(), machine.load(RAM + 0x20000, 32))

    def test_a_rule_for_single_masters_is_reported_not_guessed(self):
        with Machine('-d', 'unimp') as machine:
            self.close_dram(machine, 0x14000, 0x17FFF, non_secure=1)
            machine.write(self.TRUSTOS, 5)
            self.assertEqual(5, machine.read(self.TRUSTOS))
            self.assertIn('open to some masters: not enforced', machine.errors())

    def test_register_segments_keep_the_low_address_bits(self):
        """TrustOS takes all ones as free and compares only the low bits of the address that it reads back."""
        with Machine() as machine:
            for address, bits, kept in ((0x4030, 0x4070, 0xFFFF), (0x5058, 0x5098, 0xFFFF), (0x6030, 0x6070, 0x3FFF),
                                        (0x9008, 0x9048, 0xFFFF), (0xA010, 0xA050, 0xFFFF)):
                for segment in (0, 15):
                    words = FIREWALL + address + 4 * segment, FIREWALL + bits + 4 * segment
                    self.assertEqual([kept, 0xFFFFFFFF], [machine.read(word) for word in words])
                    machine.write(words[0], 0x7100C004)
                    machine.write(words[1], 0x40000000)
                    self.assertEqual([0xC004 & kept, 0x40000000], [machine.read(word) for word in words])

    def test_a_direct_start_can_close_the_same_memory(self):
        with Machine(machine='k706,el3=off,tee-guard=on') as machine:
            self.check_closed(machine)
        with Machine(machine='k706,el3=off') as machine:         # the default stays open
            machine.write(self.TRUSTOS, 5)
            self.assertEqual(5, machine.read(self.TRUSTOS))

    def test_the_loaders_and_the_direct_guard_exclude_each_other(self):
        child = subprocess.run([str(EXE), '-machine', 'k706,el3=on,chain=on,kernel-entry=0x5700,tee-guard=on',
                                '-accel', 'qtest', '-cpu', 'cortex-a55', '-m', '2048', '-nodefaults', '-display', 'none'],
                               capture_output=True, text=True, timeout=60)
        self.assertNotEqual(0, child.returncode)
        self.assertIn('no tee-guard', child.stderr)


class Timers(unittest.TestCase):
    def test_one_shot_and_periodic(self):
        with Machine() as machine:
            machine.write(AON_SEC + SET + 0x10, 6)
            machine.write(SEC_TIMER + 0x00, 32768)
            machine.write(SEC_TIMER + 0x04, 0)
            machine.write(SEC_TIMER + 0x14, 1)
            machine.write(SEC_TIMER + 0x10, 2)
            machine.step(500_000_000)
            self.assertAlmostEqual(16384, machine.read(SEC_TIMER + 0x08), delta=1)
            self.assertEqual(1, machine.read(SEC_TIMER + 0x14))
            machine.step(510_000_000)
            self.assertEqual(0, machine.read(SEC_TIMER + 0x08))
            self.assertEqual(7, machine.read(SEC_TIMER + 0x14))         # enabled, raw and masked status
            machine.write(SEC_TIMER + 0x14, 9)
            self.assertEqual(1, machine.read(SEC_TIMER + 0x14))

            machine.write(SEC_TIMER + 0x10, 0)
            machine.write(SEC_TIMER + 0x00, 327)
            machine.write(SEC_TIMER + 0x10, 3)
            for _ in range(3):
                machine.step(11_000_000)
                self.assertEqual(7, machine.read(SEC_TIMER + 0x14))
                machine.write(SEC_TIMER + 0x14, 9)

    def test_64_bit_clock_of_trustos(self):
        with Machine() as machine:
            machine.write(AON_SEC + SET + 0x10, 6)
            machine.write(SEC_TIMER + 0x00, 0)
            machine.write(SEC_TIMER + 0x04, 0xFFFF)
            machine.write(SEC_TIMER + 0x10, 1 << 16 | 3)
            machine.step(2_000_000_000)
            self.assertAlmostEqual(0xFFFF00000000 - 65536, machine.read(SEC_TIMER + 0x08, 'q'), delta=2)

    def test_gates(self):
        with Machine() as machine:
            machine.write(SEC_TIMER, 5)
            machine.write(AON_SEC + SET + 0x10, 6)
            self.assertEqual(0, machine.read(SEC_TIMER))
            machine.write(AON_TIMER, 5)
            machine.write(AON_APB + SET + 0x04, 1 << 6)
            machine.write(AON_APB + SET + 0x18, 1 << 4)
            self.assertEqual(0, machine.read(AON_TIMER))
            machine.write(AON_TIMER + 0x20, 7)
            self.assertEqual(7, machine.read(AON_TIMER + 0x20))
            self.assertEqual(0, machine.read(AON_TIMER))


class Fuses(unittest.TestCase):
    def test_reading_needs_clock_and_power_and_hides_the_unique_key(self):
        with Machine(blocks={7: 0x1234}) as machine:
            machine.read(EFUSE + 0x1000 + 4 * 7)
            machine.write(AON_APB + SET + 0x04, 1)
            self.assertEqual(0, machine.read(EFUSE + 0x1000 + 4 * 7))
            machine.write(EFUSE + 0x20, 1)
            self.assertEqual(0x1234, machine.read(EFUSE + 0x1000 + 4 * 7))
            for block in range(24, 32):
                self.assertEqual(0, machine.read(EFUSE + 0x1000 + 4 * block))
            errors = machine.errors()
            self.assertIn('refused, gates=0/0', errors)
            self.assertIn('read without power', errors)
            self.assertIn('unique key block 31 is not readable', errors)

    def test_programming_must_be_armed_and_only_adds_ones(self):
        with Machine(blocks={7: 0x10}) as machine:
            machine.write(AON_SEC + SET + 0x1C, 1)
            machine.write(EFUSE + 0x40, 1)
            machine.write(EFUSE + 0x1000 + 4 * 7, 0x01)
            self.assertEqual(0x10, machine.read(EFUSE + 0x1000 + 4 * 7))
            machine.write(EFUSE + 0x54, 5)
            machine.write(EFUSE + 0x4C, 0x8810)
            machine.write(EFUSE + 0x1000 + 4 * 7, 0x10)                 # already programmed: no change
            self.assertNotIn('PERMANENT', machine.errors())
            machine.write(EFUSE + 0x1000 + 4 * 7, 0x01)
            self.assertIn('PERMANENT change of block 7', machine.errors())
            machine.write(EFUSE + 0x1000 + 4 * 7, 0x00)
            self.assertEqual(0x11, machine.read(EFUSE + 0x1000 + 4 * 7))


class Engine(unittest.TestCase):
    def test_clock_and_reset(self):
        with Machine() as machine:
            machine.write(CE + 0x80, 5)
            machine.engine_on()
            self.assertEqual(0, machine.read(CE + 0x80))
            machine.write(CE + 0x80, 5)
            self.assertEqual(5, machine.read(CE + 0x80))
            machine.write(AP_APB + SET + 4, 1 << 20)
            machine.write(AP_APB + CLEAR + 4, 1 << 20)
            self.assertEqual(0, machine.read(CE + 0x80))

    def test_digests_match_hashlib(self):
        rng = random.Random(706)
        with Machine() as machine:
            machine.engine_on()
            for mode, name in ((2, 'sha1'), (3, 'sha224'), (4, 'sha256'), (5, 'sha384'), (6, 'sha512')):
                for length in (0, 3, 55, 56, 64, 111, 112, 128, 1000):
                    message = rng.randbytes(length)
                    self.assertEqual(hashlib.new(name, message).digest(), machine.digest(mode, message), (name, length))
                message = rng.randbytes(700)
                self.assertEqual(hashlib.new(name, message).digest(), machine.digest(mode, message, parts=2), name)

    def test_aes_standard_vectors(self):
        key = bytes.fromhex('2b7e151628aed2a6abf7158809cf4f3c')
        plain = bytes.fromhex('6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51')
        iv = bytes(range(16))
        counter = bytes(range(0xF0, 0x100))
        long_key = bytes.fromhex('603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4')
        # NIST SP 800-38A F.1.1, F.1.5, F.2.1, F.5.1; IEEE 1619-2007 vector 1.
        cases = [
            (0, key, b'', b'', plain, '3ad77bb40d7a3660a89ecaf32466ef97f5d3d58503b9699de785895a96fdbaaf'),
            (0, long_key, b'', b'', plain, 'f3eed1bdb5d2a03c064b5a7e3db181f8591ccb10d410ed26dc5ba74a31362870'),
            (1, key, iv, b'', plain, '7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2'),
            (2, key, counter, b'', plain, '874d6191b620e3261bef6864990db6ce9806f66b7970fdff8617187bb9fffdff'),
            (3, bytes(16), bytes(16), bytes(16), bytes(32),
             '917cf69ebd68b2ec9b9fe9a3eadda692cd43d2f59598ed858c02c2652fbf922e'),
        ]
        with Machine() as machine:
            machine.engine_on()
            for mode, this_key, this_iv, key2, data, expected in cases:
                encrypted = machine.cipher(mode, data, this_key, this_iv, key2)
                self.assertEqual((1, bytes.fromhex(expected)), encrypted, mode)
                restored = machine.cipher(mode, encrypted[1], this_key, this_iv, key2, decrypt=True)
                self.assertEqual((1, data), restored, mode)

    def test_cmac_rfc4493(self):
        key = bytes.fromhex('2b7e151628aed2a6abf7158809cf4f3c')
        message = bytes.fromhex('6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51'
                                '30c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710')
        with Machine() as machine:
            machine.engine_on()
            for length, expected in ((0, 'bb1d6929e95937287fa37d129b756746'), (16, '070a16b46b4d4144f79bdd9dd04a287c'),
                                     (40, 'dfa66747de9ae63030ca32611497c827'), (64, '51f0bebf7e3b9d92fc49741779363cfe')):
                self.assertEqual((1, bytes.fromhex(expected)), machine.cipher(4, message[:length], key, output=16), length)

    def test_unique_key_is_used_but_never_shown(self):
        data = bytes(range(32))
        with Machine() as machine:
            machine.engine_on()
            self.assertEqual(machine.cipher(0, data, UNIQUE_KEY), machine.cipher(0, data))
        with Machine(blocks={block: 0 for block in range(24, 32)}) as machine:
            machine.engine_on()
            self.assertEqual(1 << 10, machine.cipher(0, data)[0])        # no key: an error, not a result

    def test_partial_blocks_are_refused(self):
        with Machine() as machine:
            machine.engine_on()
            self.assertEqual(1 << 4, machine.cipher(1, bytes(20), bytes(16), bytes(16))[0])

    def test_modular_exponentiation_matches_python(self):
        rng = random.Random(1706)

        def command(operation, register, address=0, a=0, b=0):
            return operation << 27 | register << 18 | (1 << 17 | address & 0x1FFFF if address else a << 12 | b << 6)

        with Machine() as machine:
            machine.engine_on()
            for length, exponent in ((32, None), (256, 65537), (512, 65537), (256, None)):
                modulus = rng.getrandbits(8 * length) | 1 | 1 << (8 * length - 1)
                base = rng.getrandbits(8 * length)
                power = exponent or rng.getrandbits(8 * length)
                for index, number in enumerate((modulus, base, power)):
                    machine.store(RAM + 0x400 * index, number.to_bytes(length, 'big'))
                program = [command(0x16, index, RAM + 0x400 * index) for index in range(3)]
                program += [command(0x0B, 4, a=1, b=2), command(0x17, 4, RAM + 0x1000), 0xFFFFFFFF]
                machine.store(RAM + 0x2000, struct.pack(f'<{len(program)}I', *program))
                machine.write(CE + 0xD0, length)
                machine.write(CE + 0x60C, RAM >> 17)
                machine.write(CE + 0x610, RAM >> 17)
                self.assertEqual((1, 1 << 13), machine.engine(1, 0x20500000, 0x03000003, RAM + 0x2000))
                self.assertEqual(pow(base, power, modulus), int.from_bytes(machine.load(RAM + 0x1000, length), 'big'))

    def test_unknown_work_is_never_reported_as_done(self):
        with Machine() as machine:
            machine.engine_on()
            machine.engine_data(RAM, RAM + 0x1000, 64)
            self.assertEqual((0, 0), machine.engine(0, 0x20200000, 1 | 9 << 4, 0x00300016, 0, 0))    # unknown hash
            self.assertEqual((0, 0), machine.engine(0, 0x20300000, 1, 0x00300016, 0, 0))             # unknown algorithm
            self.assertEqual((0, 0), machine.engine(0, 0x20200000, 0x41, 0x00300017, 0, 0))          # link mode


class DisplayLink(unittest.TestCase):
    def phy(self, machine, register, value):
        machine.write(DSI + 0xF4, 1 << 16 | register)
        machine.write(DSI + 0xF0, 2)
        machine.write(DSI + 0xF0, 0)
        machine.write(DSI + 0xF4, value)
        machine.write(DSI + 0xF0, 2)
        machine.write(DSI + 0xF0, 0)

    def test_the_pll_locks_only_when_programmed(self):
        with Machine() as machine:
            self.assertEqual(0x301, machine.read(DSI))
            machine.write(DSI + 0x78, 7)
            self.assertEqual(0, machine.read(DSI + 0x9C) & 2)
            # 26 MHz * 63 = 1638 MHz, low band, output divider 1
            for register, value in ((0x06, 63), (0x08, 0), (0x09, 0), (0x0A, 0), (0x0B, 1)):
                self.phy(machine, register, value)
            self.assertEqual(2, machine.read(DSI + 0x9C) & 2)
            machine.write(DSI + 0x78, 3)
            self.assertEqual(0, machine.read(DSI + 0x9C) & 2)

    def test_no_panel_answers_a_read(self):
        with Machine() as machine:
            machine.write(DSI + 0x6C, 0x05)
            self.assertEqual(0, machine.read(DSI + 0x98) & 1)
            machine.write(DSI + 0x6C, 0x06)
            self.assertEqual(1, machine.read(DSI + 0x98) & 1)


class BinaryPatternInput(unittest.TestCase):
    """The host monitor builds overlays with write -s. Check the bytes, not just the count."""

    def test_write_from_file(self):
        size = 106 * 512
        guard = b'\xa5' * 512
        plain = (b'K706-TEST-OUTPUT-0123456789-abcdefghijklmno' * size)[:size]
        cases = {
            'control': plain,
            'ctrl-z': plain[:137] + b'\x1a' + plain[138:],
            'crlf': plain[:101] + b'\r\n' + plain[103:],
            'all-bytes': bytes(range(256)) * (size // 256),
            'short-pattern': b'A\x1a\r\n',
        }
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'receiver.raw'
            for label, pattern in cases.items():
                with self.subTest(pattern=label):
                    (Path(folder) / 'pattern.bin').write_bytes(pattern)
                    target.write_bytes(guard + bytes(size) + guard)
                    command = f'\nqemu-io disk "write -s pattern.bin {len(guard)} {size}"\nquit\n'
                    result = subprocess.run(
                        [str(EXE), '-M', 'none', '-nodefaults', '-no-user-config', '-display', 'none',
                         '-S', '-monitor', 'stdio', '-drive', 'if=none,id=disk,format=raw,file=receiver.raw'],
                        input=command, cwd=folder, capture_output=True, timeout=30, text=True,
                        encoding='utf-8', errors='replace')
                    self.assertEqual(result.returncode, 0, result.stderr[-500:])
                    self.assertIn(f'wrote {size}/{size} bytes', result.stdout)
                    expected = guard + pattern * (size // len(pattern)) + guard
                    actual = target.read_bytes()
                    self.assertEqual(len(actual), len(expected))
                    mismatch = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), None)
                    self.assertIsNone(mismatch, f'first differing byte at file offset {mismatch}')


class Storage(unittest.TestCase):
    """eMMC paths used by the original loaders: SDMA with a masked status and the replay-protected partition."""

    BLOCKS = 32
    USER = 8 * 1024 * 1024

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.disk = Path(self.folder.name) / 'disk.img'
        self.rpmb = Path(self.folder.name) / 'rpmb.img'
        self.content = b''.join(bytes([block + 1]) * 512 for block in range(self.BLOCKS))
        size = self.USER + (4 << 30)
        if sys.platform == 'win32':                 # there truncate() writes 4 GiB of zeros
            subprocess.run(['fsutil', 'file', 'createnew', str(self.disk), str(size)], check=True, capture_output=True)
        else:
            self.disk.touch()
        with open(self.disk, 'r+b') as stream:
            stream.seek(self.USER)
            stream.write(self.content)
            if sys.platform != 'win32':
                stream.truncate(size)
        self.rpmb.write_bytes(bytes(4 * 1024 * 1024 + 512))

    def tearDown(self):
        self.folder.cleanup()

    def machine(self):
        return Machine('-drive', f'if=sd,index=0,format=raw,file={self.disk}',
                       '-drive', f'if=sd,index=1,format=raw,file={self.rpmb}')

    @staticmethod
    def send(machine, index, argument, flags, transfer=0):
        machine.write(SDHC + 0x30, 0xFFFFFFFF)
        machine.write(SDHC + 0x08, argument)
        machine.write(SDHC + 0x0C, transfer | (index << 8 | flags) << 16)
        return machine.read(SDHC + 0x30)

    def start_card(self, machine):
        machine.write(SDHC + 0x34, 0x02FF003B)
        machine.write(SDHC + 0x29, 0x0B, 'b')
        machine.write(SDHC + 0x2C, 1, 'w')
        machine.write(SDHC + 0x2C, 5, 'w')
        machine.write(SDHC + 0x3C, 1 << 29)
        self.send(machine, 0, 0, 0)
        self.send(machine, 1, 0x40FF8080, 0x02)
        self.assertTrue(machine.read(SDHC + 0x10) & 1 << 31, 'card not ready')
        self.send(machine, 2, 0, 0x09)
        self.send(machine, 3, 0x00010000, 0x1A)
        self.send(machine, 7, 0x00010000, 0x1B)

    def transfer(self, machine, index, address, blocks, mode, argument=0):
        machine.write(SDHC + 0x28, 0, 'b')
        machine.write(SDHC + 0x58, address)
        machine.write(SDHC + 0x5C, 0)
        machine.write(SDHC + 0x04, 7 << 12 | 512, 'w')
        machine.write(SDHC + 0x00, blocks)
        return self.send(machine, index, argument, 0x3A, mode)

    def test_the_next_buffer_waits_for_its_status_bit(self):
        with self.machine() as machine:
            self.start_card(machine)
            machine.write(SDHC + 0x58, RAM)
            machine.write(SDHC + 0x5C, 0)
            machine.write(SDHC + 0x04, 512, 'w')                        # 4 KiB buffers, as in the original SPL
            machine.write(SDHC + 0x00, 24)
            self.send(machine, 18, 0, 0x3A, 0x33)
            for step in (1, 2):
                self.assertEqual(8, machine.read(SDHC + 0x30) & 0x800A)
                enabled = machine.read(SDHC + 0x34)
                machine.write(SDHC + 0x34, enabled & ~8)
                machine.write(SDHC + 0x30, 8)
                machine.write(SDHC + 0x58, RAM + 0x1000 * step)
                machine.write(SDHC + 0x5C, 0)
                self.assertEqual(24 - 8 * step, machine.read(SDHC + 0x00))
                self.assertEqual(0, machine.read(SDHC + 0x30) & 0x800A)
                machine.write(SDHC + 0x34, enabled)
            self.assertEqual(2, machine.read(SDHC + 0x30) & 0x800A)
            self.assertEqual(self.content[:24 * 512], machine.load(RAM, 24 * 512))

    # JEDEC 84-B51, tuning block for eight data lines, as in Linux drivers/mmc/core/mmc_ops.c.
    TUNING_BLOCK = bytes.fromhex(
        'ffff00ffffff0000ffffcccccc33cccccc3333ccccccffffffeeffffffeeeeffffffddffffffddddffffffbbffffffbb'
        'bbffffff77ffffff7777ff77bbddeeffffffff00ffffff0000ffffcccccc33cccccc3333ccccccffffffeeffffffeeee'
        'ffffffddffffffddddffffffbbffffffbbbbffffff77ffffff7777ff77bbddee')

    def switch(self, machine, index, value):
        self.send(machine, 6, 3 << 24 | index << 16 | value << 8 | 1, 0x1B)

    def ext_csd(self, machine):
        self.assertEqual(2, self.transfer(machine, 8, RAM, 1, 0x11) & 0x8002)
        return machine.load(RAM, 512)

    def test_the_card_of_the_radio(self):
        with self.machine() as machine:
            self.start_card(machine)
            registers = self.ext_csd(machine)
            self.assertEqual(8, registers[192])                         # eMMC 5.1
            self.assertEqual(0x57, registers[196])                      # up to HS400 at 1.8 V
            self.assertEqual(1024, int.from_bytes(registers[249:253], 'little'))    # write cache, Kbit
            self.assertEqual(0x1F, registers[167])                      # old data survives an interrupted write
            self.assertEqual(16 << 20, registers[221] * registers[224] * (512 << 10))   # write protection group
            self.assertEqual((0, 0, 1), (registers[171], registers[173], registers[162]))

            machine.write(SDHC + 0x30, 0xFFFFFFFF)                      # no HS200 yet: no tuning block
            self.send(machine, 21, 0, 0x3A, 0x11)
            self.assertTrue(machine.read(SDHC + 0x30) & 0x8000)

    def test_tuning_block_in_hs200(self):
        with self.machine() as machine:
            self.start_card(machine)
            self.switch(machine, 183, 2)
            self.switch(machine, 185, 2)
            machine.write(SDHC + 0x28, 0x20, 'b')
            machine.write(SDHC + 0x58, RAM)
            machine.write(SDHC + 0x5C, 0)
            machine.write(SDHC + 0x04, 7 << 12 | 128, 'w')
            machine.write(SDHC + 0x00, 1)
            self.assertEqual(2, self.send(machine, 21, 0, 0x3A, 0x11) & 0x8002)
            self.assertEqual(self.TUNING_BLOCK, machine.load(RAM, 128))

    def test_permanent_changes_are_reported(self):
        with self.machine() as machine:
            self.start_card(machine)
            self.switch(machine, 179, 0x08)                             # boot partition: can be set back
            self.switch(machine, 32, 1)                                 # cache flush: write only
            self.assertEqual(0, self.ext_csd(machine)[32])
            self.assertNotIn('PERMANENT', machine.errors())
            self.switch(machine, 173, 0x04)                             # permanent protection of the SPL
            self.assertIn('PERMANENT change of EXT_CSD[173] 0x00 -> 0x04', machine.errors())
            self.assertNotIn('RPMB key', machine.errors())
            self.send(machine, 6, 0x03B30300, 0x1B)
            self.rpmb_write(machine, bytes(196) + self.KEY + bytes(282) + struct.pack('>H', 1))
            self.assertIn('PERMANENT change of the RPMB key', machine.errors())

    KEY = bytes(range(1, 33))

    def frame(self, request, data=b'', address=0, counter=0, nonce=b'', key=None):
        body = data.ljust(256, b'\0') + nonce.ljust(16, b'\0') + struct.pack('>IHHHH', counter, address, bool(data), 0, request)
        code = hmac.new(key, body, hashlib.sha256).digest() if key else b''
        return bytes(196) + code.ljust(32, b'\0') + body

    def rpmb_write(self, machine, frame, reliable=True):
        machine.store(RAM, frame)
        self.send(machine, 23, int(reliable) << 31 | 1, 0x1A)
        status = self.transfer(machine, 25, RAM, 1, 0x23)
        self.assertEqual(2, status & 0x8002)

    def rpmb_read(self, machine):
        self.send(machine, 23, 1, 0x1A)
        status = self.transfer(machine, 18, RAM + 0x1000, 1, 0x33)
        self.assertEqual(2, status & 0x8002)
        answer = machine.load(RAM + 0x1000, 512)
        counter, address, _, result, kind = struct.unpack('>IHHHH', answer[500:])
        return {'mac': answer[196:228], 'data': answer[228:484], 'body': answer[228:], 'counter': counter,
                'address': address, 'result': result, 'kind': kind}

    def test_replay_protected_partition_survives_a_restart(self):
        block = b'K706 laboratory block'.ljust(256, b'.')
        with self.machine() as machine:
            self.start_card(machine)
            self.send(machine, 6, 0x03B30300, 0x1B)
            self.rpmb_write(machine, self.frame(2), reliable=False)
            self.assertEqual(7, self.rpmb_read(machine)['result'])      # no key was ever programmed
            programming = bytes(196) + self.KEY + bytes(282) + struct.pack('>H', 1)
            self.rpmb_write(machine, programming)
            self.rpmb_write(machine, self.frame(5), reliable=False)
            answer = self.rpmb_read(machine)
            self.assertEqual((0x0100, 0), (answer['kind'], answer['result']))
            self.rpmb_write(machine, self.frame(3, block, address=9, counter=0, key=self.KEY))
            self.rpmb_write(machine, self.frame(5), reliable=False)
            answer = self.rpmb_read(machine)
            self.assertEqual((0x0300, 0, 1), (answer['kind'], answer['result'], answer['counter']))
        with self.machine() as machine:
            self.start_card(machine)
            self.send(machine, 6, 0x03B30300, 0x1B)
            self.rpmb_write(machine, self.frame(2, nonce=b'restart'), reliable=False)
            answer = self.rpmb_read(machine)
            self.assertEqual((0x0200, 0, 1), (answer['kind'], answer['result'], answer['counter']))
            self.assertEqual(hmac.new(self.KEY, answer['body'], hashlib.sha256).digest(), answer['mac'])
            self.rpmb_write(machine, self.frame(3, block, address=9, counter=0, key=self.KEY))
            self.rpmb_write(machine, self.frame(5), reliable=False)
            self.assertEqual(3, self.rpmb_read(machine)['result'])      # an old counter is a replay
            self.rpmb_write(machine, self.frame(4, address=9), reliable=False)
            self.assertEqual(block, self.rpmb_read(machine)['data'])
        with open(self.disk, 'rb') as stream:
            stream.seek(self.USER)
            self.assertEqual(self.content, stream.read(len(self.content)))


class DirectEmmcClock(unittest.TestCase):
    """Direct K706 lab only. No boot firmware, kernel, card or real storage."""

    PROFILE = 'k706,el3=off,gic-version=3,ap-apb=on,emmc-clocks=on'
    PLL = 0x323C0000
    MUX = 0x20200090
    UART_CFG = 0x20200028
    GATE = 1 << 25
    LOCK = 1 << 18
    CLKCON = SDHC + 0x2C
    SETTLE_NS = 240_000

    def stable(self, m):
        return bool(m.read(self.CLKCON, 'w') & 2)

    def select_rpll(self, m):
        m.write(self.MUX, 4)
        m.write(AP_APB + SET, self.GATE)
        m.write(self.CLKCON, 1, 'w')

    def test_unconnected_preserves_direct_controller(self):
        with Machine(machine='k706,el3=off') as m:
            m.write(self.CLKCON, 1, 'w')
            self.assertTrue(self.stable(m))
            m.write(self.CLKCON, 0, 'w')
            self.assertFalse(self.stable(m))

    def test_defaults_and_read_only_lock(self):
        with Machine(machine=self.PROFILE) as m:
            self.assertEqual(m.read(self.MUX), 3)
            self.assertEqual(m.read(self.PLL + 4), 30 << 23)
            self.assertEqual(m.read(self.PLL + 8), 1 << 13)
            self.assertEqual(m.read(AP_APB), 1 << 15)
            self.select_rpll(m)
            ctrl = m.read(self.PLL)
            self.assertEqual(ctrl & self.LOCK, 0)
            m.write(self.PLL, ctrl | self.LOCK)
            m.write(self.CLKCON, 7, 'w')
            m.step(self.SETTLE_NS - 1)
            self.assertFalse(m.read(self.PLL) & self.LOCK)
            self.assertFalse(self.stable(m))
            m.step(1)
            self.assertTrue(m.read(self.PLL) & self.LOCK)
            self.assertTrue(self.stable(m))

    def test_gate_and_mux_qualify_all_clock_control_widths(self):
        with Machine(machine=self.PROFILE) as m:
            m.step(self.SETTLE_NS)
            for width in ('b', 'w', 'l'):
                with self.subTest(width=width):
                    m.write(self.MUX, 4)
                    m.write(AP_APB + CLEAR, self.GATE)
                    m.write(self.CLKCON, 7, width)
                    self.assertFalse(self.stable(m))
                    m.write(AP_APB + SET, self.GATE)
                    self.assertTrue(self.stable(m))
                    for source in (0, 2, 3, 5):
                        m.write(self.MUX, source)
                        self.assertFalse(self.stable(m))
                    m.write(self.MUX, 1)
                    self.assertTrue(self.stable(m))
                    m.write(self.CLKCON, 0, width)
                    self.assertFalse(self.stable(m))
                    self.assertEqual(m.read(AP_APB), (1 << 15) | self.GATE)

    def test_invalid_feedback_and_reacquisition(self):
        with Machine(machine=self.PROFILE) as m:
            self.select_rpll(m)
            m.step(self.SETTLE_NS)
            self.assertTrue(self.stable(m))
            for n in (0, 28, 62, 127):
                m.write(self.PLL + 4, n << 23)
                m.step(2 * self.SETTLE_NS)
                self.assertFalse(m.read(self.PLL) & self.LOCK)
                self.assertFalse(self.stable(m))
            m.write(self.PLL + 4, 31 << 23)
            m.step(self.SETTLE_NS - 1)
            self.assertFalse(self.stable(m))
            m.write(self.PLL + 4, 30 << 23)
            m.step(1)
            self.assertFalse(self.stable(m))
            m.step(self.SETTLE_NS - 1)
            self.assertTrue(self.stable(m))

    def test_integer_fractional_and_postdivider(self):
        with Machine('-d', 'guest_errors,unimp', machine=self.PROFILE) as m:
            self.select_rpll(m)
            m.step(self.SETTLE_NS)
            m.write(self.PLL + 4, (30 << 23) | (1 << 22))
            m.step(self.SETTLE_NS)
            m.write(self.PLL + 8, 0)
            m.step(self.SETTLE_NS)
            m.write(self.PLL, 4 << 5)
            m.step(self.SETTLE_NS)
            self.assertTrue(self.stable(m))
            logs = m.errors()
            for expected in (390_000_000, 396_500_000, 793_000_000, 1_040_000_000):
                self.assertIn(f'out={expected} Hz', logs)

    def test_unsupported_fields_and_uart_dividers(self):
        with Machine('-d', 'guest_errors,unimp', machine=self.PROFILE) as m:
            self.select_rpll(m)
            m.step(self.SETTLE_NS)
            m.write(self.MUX, 6)
            m.write(self.PLL + 4, 0x80000000)
            self.assertEqual(m.read(self.MUX), 4)
            self.assertEqual(m.read(self.PLL + 4), 30 << 23)
            self.assertTrue(self.stable(m))
            for i, div in enumerate((2, 4, 8)):
                reg = self.UART_CFG + 4 * i
                m.write(reg, (div - 1) << 8)
                m.write(reg, 2)  # TWPLL not implemented, do not alias it to 26 MHz
                self.assertEqual(m.read(reg), (div - 1) << 8)
            self.assertTrue(self.stable(m))
            logs = m.errors()
            self.assertIn('invalid selector', logs)
            self.assertIn('unmodelled field', logs)
            for rate in (13_000_000, 6_500_000, 3_250_000):
                self.assertIn(f'UART: AP clock {rate} Hz', logs)

    def test_move_with_a_pending_lock(self):
        # Only disposable, firmware-free QEMU processes and loopback sockets.
        with socket.create_server(('127.0.0.1', 0)) as probe:
            incoming = f'tcp:127.0.0.1:{probe.getsockname()[1]}'
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(20)
            monitor = f'tcp:127.0.0.1:{server.getsockname()[1]}'
            with Machine('-incoming', incoming, machine=self.PROFILE) as target, \
                    Machine('-monitor', monitor, machine=self.PROFILE) as source:
                link, _ = server.accept()
                with link:
                    self.select_rpll(source)
                    source.step(self.SETTLE_NS)
                    self.assertTrue(self.stable(source))
                    source.write(self.UART_CFG + 4, 0x300)
                    source.write(self.PLL + 4, 31 << 23)
                    source.step(100_000)
                    self.assertFalse(self.stable(source))
                    link.settimeout(20)
                    link.sendall(f'migrate {incoming}\n'.encode())
                    answer = b''
                    for _ in range(1000):
                        link.sendall(b'info migrate\n')
                        packet = link.recv(65536)
                        self.assertTrue(packet, 'monitor closed during migration')
                        answer = (answer + packet)[-65536:]
                        self.assertNotIn(b'failed', answer)
                        if b'completed' in answer:
                            break
                    else:
                        self.fail('migration did not finish')
                self.assertEqual(target.read(self.MUX), 4)
                self.assertEqual(target.read(self.UART_CFG + 4), 0x300)
                self.assertEqual(target.read(self.PLL + 4), 31 << 23)
                self.assertTrue(target.read(AP_APB) & self.GATE)
                self.assertFalse(self.stable(target))
                target.step(self.SETTLE_NS - 100_000 - 1)
                self.assertFalse(target.read(self.PLL) & self.LOCK)
                self.assertFalse(self.stable(target))
                target.step(1)
                self.assertTrue(target.read(self.PLL) & self.LOCK)
                self.assertTrue(self.stable(target))
                target.write(AP_APB + CLEAR, self.GATE)
                self.assertFalse(self.stable(target))

    def test_reject_incompatible_profiles(self):
        for options in ('el3=off', 'el3=on,ap-apb=on,chain=on',
                        'el3=off,ap-apb=on,gic-version=2', 'el3=off,ap-apb=on,v3-regs=on'):
            with self.subTest(options=options):
                p = subprocess.run([str(EXE), '-accel', 'tcg', '-machine',
                                    'k706,emmc-clocks=on,' + options,
                                    '-nodefaults', '-display', 'none', '-S', '-m', '2048'],
                                   timeout=15, capture_output=True, text=True)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn('emmc-clocks requires', p.stderr)


class SavedState(unittest.TestCase):
    def test_devices_move_to_a_second_process(self):
        with socket.create_server(('127.0.0.1', 0)) as probe:
            incoming = f'tcp:127.0.0.1:{probe.getsockname()[1]}'
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(30)
            monitor = f'tcp:127.0.0.1:{server.getsockname()[1]}'
            with Machine('-incoming', incoming) as target, Machine('-monitor', monitor) as source:
                link, _ = server.accept()
                source.write(AON_SEC + 0x44, 0x24000000)
                MemoryFirewall.close_dram(source, 0x14000, 0x17FFF)
                source.write(FIREWALL + 0x40, 0xA5A5)
                source.write(AON_APB + 0x134, 0x21)
                source.write(PMU + 0x7E0, 1 << 25)
                source.write(AP_APB + SET, 1 << 30 | 1 << 9)            # engine and I2C0 clocks
                source.write(0x70300020, 0x00100020)                    # I2C0 clock divider
                source.engine_on()
                message = bytes(range(200))
                source.store(RAM, message)
                source.engine_data(RAM, 0, 128)
                self.assertEqual((1, 1), source.engine(0, 0x20200000, 0x41, 0x00300002, 0, RAM + 0x21000))
                source.engine_data(RAM + 128, RAM + 0x20000, 72)
                with link:
                    link.settimeout(30)
                    link.sendall(f'migrate {incoming}\n'.encode())
                    answer = b''
                    while b'completed' not in answer:
                        self.assertNotIn(b'failed', answer)
                        link.sendall(b'info migrate\n')
                        answer = link.recv(65536)
                for address, value in ((AON_SEC + 0x44, 0x24000000), (FIREWALL + 0x40, 0xA5A5), (AON_APB + 0x134, 0x61),
                                       (PMU + 0x7E0, 1 << 25), (0x70300020, 0x00100020)):
                    self.assertEqual(value, target.read(address), hex(address))
                target.read(MemoryFirewall.TRUSTOS)
                self.assertIn('protected DRAM 0x94040000 refused', target.errors())
                self.assertEqual((1, 1), target.engine(0, 0x20200000, 0x41, 0x00300014, RAM + 0x21000, 0))
                self.assertEqual(hashlib.sha256(message).digest(), target.load(RAM + 0x20000, 32))


def main():
    global EXE
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--exe', required=True, type=Path, help='qemu-system-aarch64 built with the K706 patches')
    options, rest = parser.parse_known_args()
    EXE = options.exe.resolve()
    unittest.main(argv=[sys.argv[0], *rest])


if __name__ == '__main__':
    main()
