#!/usr/bin/env python3
"""K6.05 direct HW-I2C5 controls, upstream QEMU qtest and disposable RAM only.
No board image, firmware, Linux, I2C adapter or real disk. The virtual wire
schedule, IRQ and reset rules are model tests, not measurements on the radio.
Run with Python 3.10+ and --exe PATH_TO_K706_QEMU.
"""
import argparse
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import check_boot_chain as bench


BASE = 0x32060000
CTL, STATUS = BASE, BASE + 0x14
DVD0, DVD1, HOLD, RESET = BASE + 0x20, BASE + 0x24, BASE + 0x28, BASE + 0x2C
HW, PRIORITY = BASE + 0x30, BASE + 0x34
WR_CMD, WR_DATA, RD_CMD, RD_DATA = (BASE + off for off in (0x134, 0x138, 0x13C, 0x140))
DBG = BASE + 0x148
GICD_ISPENDR3 = 0x1200020C
INTID_100 = 1 << 4
NOT_READY, PENDING, DONE, NACK, BUSY = 1 << 31, 1 << 6, 4, 2, 1
DIRECT = 'k706,el3=off,gic-version=3'
PROFILE = DIRECT + ',hw-i2c5=on'


def command(address, selector):
    return (address << 10) | (selector << 2)


def configure(m, enabled_irq=True):
    # Exact 26 MHz fallback and 1 MHz request written by i2c-sprd-hw.c.
    for reg, value in [(CTL, 0x100), (DVD0, 0x30005), (DVD1, 0), (HOLD, 20),
                       (CTL, 0x106 if enabled_irq else 0x104), (HW, 0x30), (PRIORITY, 0x64)]:
        m.write(reg, value)


def interrupt(m):
    return bool(m.read(GICD_ISPENDR3) & INTID_100)


def read_id(m, selector=3, address=0x60):
    m.write(RD_CMD, command(address, selector))
    m.step(100_000)
    return m.read(RD_DATA)


class HwI2C5(unittest.TestCase):
    def test_no_implicit_controller_in_direct_boot(self):
        for suffix in ('', ',hw-i2c5=off'):
            with bench.Machine(machine=DIRECT + suffix) as m:
                m.write(DVD0, 0x30005)
                self.assertNotEqual(m.read(DVD0), 0x30005)
                self.assertFalse(interrupt(m))

    def test_chain_latch_not_replaced(self):
        with bench.Machine() as m:
            m.write(DVD0, 0x12345678)
            self.assertEqual(m.read(DVD0), 0x12345678)
            m.write(RD_CMD, command(0x60, 3))
            m.step(100_000)
            self.assertNotEqual(m.read(RD_DATA), 14)
            self.assertFalse(interrupt(m))

    def test_reject_wrong_machine(self):
        for extra in ('el3=on', 'el3=on,chain=on', 'el3=off,gic-version=2',
                      'el3=off,v3-regs=on'):
            with self.subTest(config=extra):
                run = subprocess.run([str(bench.EXE), '-machine', 'k706,hw-i2c5=on,' + extra,
                                      '-accel', 'tcg', '-m', '2048', '-S', '-no-user-config',
                                      '-nodefaults', '-display', 'none'],
                                     capture_output=True, timeout=25, text=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn('hw-i2c5 requires direct TCG/qtest', run.stderr)

    def test_registers_and_real_id_sequence(self):
        with bench.Machine(machine=PROFILE) as m:
            self.assertEqual(m.read(STATUS), 0)
            configure(m)
            self.assertEqual([m.read(reg) for reg in (CTL, DVD0, DVD1, HOLD, HW, PRIORITY)],
                             [0x106, 0x30005, 0, 20, 0x30, 0x64])
            self.assertEqual(read_id(m, 3), 14)
            self.assertEqual(m.read(RD_CMD), 0x1800C)
            self.assertEqual(read_id(m, 4), 1)
            self.assertEqual(m.read(RD_CMD), 0x18010)
            self.assertEqual(m.read(STATUS), DONE)
            self.assertEqual(m.read(DBG), 0)
            self.assertEqual(read_id(m, 3), 14)

    def test_timing_busy_mask_and_gic(self):
        with bench.Machine(machine=PROFILE) as m:
            configure(m)
            m.write(RD_CMD, 0x1800C)
            self.assertEqual(m.read(STATUS), BUSY)
            self.assertEqual(m.read(DBG), PENDING | 1)
            m.write(STATUS, 0)
            self.assertEqual(m.read(STATUS), BUSY)
            m.step(34_001)
            self.assertEqual(m.read(RD_DATA), NOT_READY)
            self.assertFalse(interrupt(m))
            m.step(1)
            self.assertEqual(m.read(RD_DATA), 14)
            self.assertEqual(m.read(STATUS), DONE)
            self.assertTrue(interrupt(m))
            m.write(CTL, 0x104)
            self.assertFalse(interrupt(m))
            self.assertEqual(m.read(STATUS), DONE)
            m.write(CTL, 0x106)
            self.assertTrue(interrupt(m))
            m.write(STATUS, 0)
            self.assertFalse(interrupt(m))
            m.write(STATUS, 7)
            self.assertEqual(m.read(STATUS), 0)

    def test_slow_prescaler_and_no_interrupt(self):
        with bench.Machine(machine=PROFILE) as m:
            configure(m, enabled_irq=False)
            m.write(DVD0, (42 << 16) | 64)
            m.write(HOLD, 104)
            m.write(RD_CMD, command(0x60, 4))
            m.step(363_999)
            self.assertEqual(m.read(RD_DATA), NOT_READY)
            m.step(1)
            self.assertEqual(m.read(RD_DATA), 1)
            self.assertFalse(interrupt(m))
            self.assertEqual(m.read(STATUS), DONE)

    def test_no_unobserved_responder_or_stale_read(self):
        with bench.Machine(machine=PROFILE) as m:
            configure(m)
            for address in (0x62, 0x61, 0, 0x7F):
                self.assertEqual(read_id(m), 14)
                self.assertEqual(read_id(m, address=address), NOT_READY)
                self.assertEqual(m.read(STATUS), DONE | NACK)
                self.assertEqual(m.read(DBG), PENDING | 1)
                m.write(STATUS, DONE)
                self.assertEqual(m.read(STATUS), DONE)
                self.assertTrue(interrupt(m))
                m.write(RESET, 1)
                self.assertEqual(m.read(STATUS), 0)
                self.assertFalse(interrupt(m))
            self.assertEqual(read_id(m, 4), 1)

    def test_no_id_device(self):
        with bench.Machine('-global', 'k706-i2c5-id.respond=off', machine=PROFILE) as m:
            configure(m)
            self.assertEqual(read_id(m), NOT_READY)
            self.assertEqual(m.read(STATUS), NACK | DONE)
            self.assertTrue(interrupt(m))

    def test_selector_and_data_nack_do_not_change_identity(self):
        with bench.Machine(machine=PROFILE) as m:
            configure(m)
            self.assertEqual(read_id(m, 0), NOT_READY)
            self.assertEqual(m.read(STATUS), NACK | DONE)
            m.write(RESET, 1)
            m.write(WR_CMD, command(0x60, 3))
            m.step(200_000)
            self.assertEqual(m.read(STATUS), 0)
            m.write(WR_DATA, 0xAA)
            self.assertEqual(m.read(DBG), PENDING)
            m.step(600_000)
            self.assertEqual(m.read(STATUS), DONE | NACK)
            self.assertEqual(m.read(DBG), PENDING)
            m.write(RESET, 1)
            self.assertEqual(read_id(m), 14)

    def test_write_success_on_explicit_test_slave(self):
        # QEMU TMP105 on a synthetic test bus only. Not a K706 board claim.
        with bench.Machine('-device', 'tmp105,bus=k706-i2c5,address=0x49', machine=PROFILE) as m:
            configure(m)
            m.write(WR_CMD, command(0x49, 1))
            m.write(WR_DATA, 0x1B)
            m.step(25_693)
            self.assertEqual(m.read(STATUS), BUSY)
            m.step(1)
            self.assertEqual(m.read(STATUS), DONE)
            self.assertEqual(m.read(DBG), 0)
            self.assertEqual(read_id(m, 1, 0x49), 0x1B)
            self.assertEqual(read_id(m), 14)

    def test_reset_at_each_byte_and_retry(self):
        with bench.Machine(machine=PROFILE) as m:
            configure(m)
            for delay in (0, 10_000, 19_000, 28_000):
                m.write(RD_CMD, command(0x60, 4))
                if delay:
                    m.step(delay)
                m.write(RESET, 1)
                m.step(1_000_000)
                self.assertEqual(m.read(STATUS), 0)
                self.assertEqual(m.read(RD_DATA), NOT_READY)
                self.assertEqual(m.read(DBG), 0)
                self.assertFalse(interrupt(m))
                self.assertEqual(m.read(DVD0), 0x30005)
                self.assertEqual(read_id(m), 14)

    def test_bus_hold_timeout_is_not_a_success(self):
        with bench.Machine('-global', 'k706-hw-i2c5.hold-bus=on', machine=PROFILE) as m:
            configure(m)
            m.write(RD_CMD, command(0x60, 3))
            m.step(2_000_000)
            self.assertEqual(m.read(RD_DATA), NOT_READY)
            self.assertEqual(m.read(STATUS), BUSY)
            self.assertEqual(m.read(DBG), PENDING | 1)
            self.assertFalse(interrupt(m))
            m.write(RESET, 1)
            m.write(WR_CMD, command(0x60, 4))
            m.write(WR_DATA, 0xAA)
            m.step(600_000)
            self.assertEqual(m.read(DBG), PENDING)
            self.assertEqual(m.read(STATUS), BUSY)
            m.write(CTL, 0)
            self.assertEqual(m.read(STATUS), 0)

    def test_illegal_access_and_inflight_command_do_not_alias(self):
        with bench.Machine(machine=PROFILE) as m:
            m.write(RD_CMD, command(0x60, 4))
            self.assertEqual(m.read(STATUS), 0)
            configure(m)
            m.write(DVD0, 0x12, 'b')
            m.write(DVD0 + 1, 0x789A, 'w')
            self.assertEqual(m.read(DVD0), 0x30005)
            m.write(WR_DATA, 0x55)
            m.write(RD_CMD, (1 << 17) | command(0x60, 4))
            m.write(RD_CMD, command(0x60, 4) | 1)
            self.assertEqual(m.read(STATUS), 0)
            m.write(RD_CMD, command(0x60, 3))
            m.write(RD_CMD, command(0x60, 4))
            m.write(RD_DATA, 0x12)
            m.step(100_000)
            self.assertEqual(m.read(RD_DATA), 14)
            m.read(BASE + 0x100)
            errors = m.errors()
            self.assertIn('I2C5 rejected read +0x100', errors)
            self.assertIn('I2C5 rejected write +0x140', errors)
            self.assertIn('I2C5 rejected write +0x13c', errors)

    def test_migrate_between_index_and_repeated_start(self):
        # Only two matching fresh qtest instances. No VM/disk snapshot files.
        with socket.create_server(('127.0.0.1', 0)) as listener:
            incoming = f'tcp:127.0.0.1:{listener.getsockname()[1]}'
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(30)
            monitor = f'tcp:127.0.0.1:{server.getsockname()[1]}'
            with bench.Machine('-incoming', incoming, machine=PROFILE) as target, \
                    bench.Machine('-monitor', monitor, machine=PROFILE) as source:
                link, _ = server.accept()
                with link:
                    link.settimeout(25)
                    configure(source)
                    source.write(RD_CMD, command(0x60, 3))
                    source.step(19_000)
                    self.assertEqual(source.read(STATUS), BUSY)
                    link.sendall(f'migrate {incoming}\n'.encode())
                    deadline = time.monotonic() + 40
                    answer = b''
                    while time.monotonic() < deadline:
                        link.sendall(b'info migrate\n')
                        packet = link.recv(65536)
                        self.assertTrue(packet, 'migration monitor closed')
                        answer = (answer + packet)[-65536:]
                        self.assertNotIn(b'failed', answer)
                        if b'completed' in answer:
                            break
                        time.sleep(0.01)
                    else:
                        self.fail('migration did not finish')
                self.assertEqual(target.read(STATUS), BUSY)
                target.step(15_001)
                self.assertEqual(target.read(RD_DATA), NOT_READY)
                target.step(1)
                self.assertEqual(target.read(RD_DATA), 14)
                self.assertTrue(interrupt(target))
                self.assertEqual(read_id(target, 4), 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--dll-dir', type=Path)
    args, rest = parser.parse_known_args()
    bench.EXE = args.exe.resolve(strict=True)
    if args.dll_dir:
        os.environ['PATH'] = str(args.dll_dir.resolve(strict=True)) + os.pathsep + os.environ['PATH']
    unittest.main(argv=[sys.argv[0], *rest])
