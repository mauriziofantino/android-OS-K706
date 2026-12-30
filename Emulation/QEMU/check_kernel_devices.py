#!/usr/bin/env python3
"""Register-level checks of the blocks that the original kernel needs on the way to its partitions.

Same method and same limits as check_boot_chain.py: QEMU runs with -accel qtest, so no guest instruction is
executed, and no firmware is read. The expected values come from the way the public Linux drivers use the
registers and from the documented rules of the models. A pass says that the models follow those rules, not that
the radio's hardware does. What needs a running CPU (idle power-down, tuning, the drivers themselves) is checked
by "boot_chain.py verify" with the private original images.

    python Emulation/QEMU/check_kernel_devices.py --exe PATH_TO_QEMU
"""
import argparse
import functools
import re
import socket
import sys
import unittest
from pathlib import Path

import check_boot_chain as bench
from check_boot_chain import AON_APB, AP_APB, CLEAR, PMU, RAM, SET

DMA, MAILBOX, LOCKS = 0x20000000, 0x320A0000, 0x327F0000
WATCHDOG, GPIO, PWM = 0x322F0000, 0x32070000, 0x32260000
THERMAL = (0x32200000, 0x32210000, 0x32220000)
EIC = (0x32020000, 0x32030000, 0x32230000, 0x32270000)
TOUCH_PORT, HW_I2C5 = 0x70600000, 0x32060000            # I2C3 and the always-on I2C5
ALL_MESSAGES = ('-d', 'guest_errors,unimp')


@functools.lru_cache(None)
def device_paths():
    """Path of every device by its type, read once from the monitor; it is the same at every start."""
    with socket.create_server(('127.0.0.1', 0)) as server:
        server.settimeout(30)
        with bench.Machine('-monitor', f'tcp:127.0.0.1:{server.getsockname()[1]}'):
            link, _ = server.accept()
            with link:
                link.settimeout(30)
                link.sendall(b'info qom-tree\n')
                text = b''
                while text.count(b'(qemu)') < 2:
                    text += link.recv(65536)
    found = re.findall(r'^    /(device\[\d+\]) \(([\w.-]+)\)', text.decode(errors='replace'), re.M)
    return {kind: f'/machine/unattached/{name}' for name, kind in reversed(found)}


class Board(bench.Machine):
    """The qtest machine, with the interrupt lines of one device made visible."""

    def __init__(self, *extra, **settings):
        self.lines = set()
        super().__init__(*extra, **settings)

    def ask(self, line):
        self.link.sendall((line + '\n').encode())
        for reply in self.replies:
            if reply.startswith(b'IRQ '):
                _, change, number = reply.split()
                (self.lines.add if change == b'raise' else self.lines.discard)(int(number))
            elif reply.startswith(b'OK'):
                return reply.split()[1:]
            elif reply.startswith((b'FAIL', b'ERR')):
                raise RuntimeError(reply)
        raise RuntimeError('QEMU closed: ' + self.errors()[-800:])

    def watch(self, kind, output='sysbus-irq'):
        self.ask(f'irq_intercept_out {device_paths()[kind]} {output}')

    def program(self, base, *pairs):
        for register, value in pairs:
            self.write(base + register, value)


class Mailbox(unittest.TestCase):
    """Inbox of processor 0, where Linux runs, and the outbox of processor 2, the modem, which never runs."""
    TARGET, LOW, HIGH, ACT, FORGET, STATUS, MASK, DEPTH, VERSION = 0, 4, 8, 0xC, 0x10, 0x14, 0x1C, 0x24, 0x28
    MODEM = MAILBOX + 0xA000

    def send(self, machine, target, message):
        machine.program(MAILBOX, (self.TARGET, target), (self.LOW, message & 0xFFFFFFFF),
                        (self.HIGH, message >> 32), (self.ACT, 1))

    def test_messages_wait_for_a_processor_that_does_not_run(self):
        delivered, blocked, overflow = 1 << 18, 1 << 2, 1 << 10
        with Board() as machine:
            machine.watch('sprd-mailbox')
            machine.write(MAILBOX + self.MASK, 0xFFFFFFFA)              # blocked and delivered may interrupt
            for number in range(64):
                self.send(machine, 2, number << 32 | 0xA5)
            self.assertEqual({0}, machine.lines)
            self.assertEqual(delivered, machine.read(MAILBOX + self.STATUS))
            self.assertEqual(5, machine.read(self.MODEM + self.STATUS) & 7)     # full, not empty
            self.assertEqual((63, 3), (machine.read(self.MODEM + self.DEPTH), machine.read(self.MODEM + self.VERSION)))
            self.send(machine, 2, 64 << 32)
            self.assertEqual(delivered | blocked, machine.read(MAILBOX + self.STATUS))
            self.send(machine, 2, 65 << 32)
            self.assertEqual(delivered | blocked | overflow, machine.read(MAILBOX + self.STATUS))
            machine.write(self.MODEM + self.ACT, 1)                     # the receiver would take the oldest
            self.assertEqual((0, 0xA5, 1), tuple(machine.read(self.MODEM + register)
                                                 for register in (self.TARGET, self.LOW, self.HIGH)))
            self.assertEqual(delivered | overflow, machine.read(MAILBOX + self.STATUS))
            machine.write(MAILBOX + self.FORGET, 0xFFFFFF00)
            self.assertEqual(0, machine.read(MAILBOX + self.STATUS))
            self.assertEqual(set(), machine.lines)
            for box in (0, 1, 3, 4, 5, 6):                              # nobody else got anything, and nobody answers
                self.assertEqual(2, machine.read(MAILBOX + 0x8000 + 0x1000 * box + self.STATUS) & 7)

    def test_a_message_to_linux_interrupts_it(self):
        with Board() as machine:
            machine.watch('sprd-mailbox')
            machine.write(MAILBOX + 0x8000 + self.MASK, 0xFFFFFFFE)
            self.send(machine, 0, 0x1122334455667788)
            self.assertEqual({1}, machine.lines)
            self.assertEqual((0x55667788, 0x11223344), (machine.read(MAILBOX + 0x8000 + self.LOW),
                                                        machine.read(MAILBOX + 0x8000 + self.HIGH)))
            machine.write(MAILBOX + 0x8000 + self.ACT, 1)
            self.assertEqual(set(), machine.lines)

    def test_a_lock_is_taken_by_reading_it(self):
        token = LOCKS + 0x800 + 4 * 12
        with Board() as machine:
            self.assertEqual([0, 1, 1], [machine.read(token) for _ in range(3)])
            machine.write(token, 1)
            self.assertIn('does not free a lock', machine.errors())
            self.assertEqual(1, machine.read(token))
            machine.write(token, 0x55AA10C5)
            self.assertEqual([0, 0], [machine.read(token), machine.read(token + 4)])


class Monitors(unittest.TestCase):
    LOAD_LOW, LOAD_HIGH, CTRL, CLEAR_INT, RAW, MASKED, COUNT_LOW, COUNT_HIGH, LOCK = range(0, 0x24, 4)
    IRQ_LOW, IRQ_HIGH = 0x2C, 0x30

    def test_every_temperature_is_the_same_constant(self):
        with Board(*ALL_MESSAGES) as machine:
            for base in THERMAL:
                self.assertEqual([406] * 8, [machine.read(base + 0x5C + 4 * number) for number in range(8)])
                machine.write(base, 0x3001)
                self.assertEqual(1, machine.read(base))                 # both ready flags end at once
            machine.write(THERMAL[0] + 0x2C, 500 << 10 | 450)
            self.assertNotIn('alarm is not modelled', machine.errors())
            machine.write(THERMAL[0] + 0x30, 500 << 10 | 400)
            self.assertIn('alarm is not modelled', machine.errors())

    def test_the_watchdog_warns_and_then_resets_the_chip(self):
        with Board() as machine:
            machine.watch('sprd-wdt')
            machine.write(WATCHDOG + self.LOAD_HIGH, 1)
            self.assertIn('while locked', machine.errors())
            machine.program(WATCHDOG, (self.LOCK, 0xE551), (self.LOAD_HIGH, 1), (self.LOAD_LOW, 0),
                            (self.IRQ_HIGH, 0), (self.IRQ_LOW, 0x8000), (self.CTRL, 0b1011))
            machine.step(999_000_000)                                   # two seconds, warning after one
            self.assertEqual(set(), machine.lines)
            machine.step(2_000_000)
            self.assertEqual(({0}, 1), (machine.lines, machine.read(WATCHDOG + self.MASKED)))
            machine.program(WATCHDOG, (self.LOAD_LOW, 0), (self.CLEAR_INT, 1))       # the driver feeds it
            self.assertEqual(set(), machine.lines)
            self.assertEqual((1, 0), (machine.read(WATCHDOG + self.COUNT_HIGH), machine.read(WATCHDOG + self.COUNT_LOW)))
            machine.step(1_900_000_000)
            self.assertNotIn('guest reset', machine.errors())
            machine.step(200_000_000)
            self.assertIn('application watchdog expired: guest reset', machine.errors())
            self.assertEqual(0, machine.read(WATCHDOG + self.CTRL))


class Dma(unittest.TestCase):
    PAUSE, REQUEST, CONFIG, INTERRUPT, SOURCE, TARGET, WIDTHS, BLOCK, LENGTH, STEPS = range(0, 0x28, 4)
    DONE = 1 << 2

    def channel(self, machine, number, source, target, length, source_step, target_step, line=0, config=1):
        """Prepare a channel that moves words; line: request number of the device tree."""
        base = DMA + 0x1000 + 0x40 * number
        if line:
            machine.write(DMA + 0x2000 + 4 * (line - 1), number + 1)
        machine.program(base, (self.SOURCE, source), (self.TARGET, target), (self.WIDTHS, 2 << 30 | 2 << 28),
                        (self.LENGTH, length), (self.STEPS, target_step << 16 | source_step),
                        (self.INTERRUPT, self.DONE), (self.CONFIG, config))
        machine.step(1)
        return base

    def test_software_request_copies_memory(self):
        data = bytes(range(256))
        with Board() as machine:
            machine.watch('sprd-dma')
            machine.store(RAM, data)
            base = self.channel(machine, 5, RAM, RAM + 0x1000, len(data), 4, 4)
            self.assertEqual(bytes(256), machine.load(RAM + 0x1000, 256))       # not before the request
            machine.write(base + self.REQUEST, 1)
            machine.step(1)
            self.assertEqual(data, machine.load(RAM + 0x1000, 256))
            self.assertEqual(({0}, 1 << 5), (machine.lines, machine.read(DMA + 0x14)))
            self.assertEqual(self.DONE | self.DONE << 16, machine.read(base + self.INTERRUPT))
            machine.write(base + self.INTERRUPT, self.DONE | self.DONE << 24)
            self.assertEqual((set(), 0), (machine.lines, machine.read(DMA + 0x14)))

    def test_devices_are_served_and_never_send(self):
        with Board() as machine:
            machine.watch('sprd-dma')
            machine.store(RAM, bytes(range(16)))
            self.channel(machine, 1, RAM, RAM + 0x2000, 16, 4, 0, line=3)
            self.assertEqual({0}, machine.lines)
            self.assertEqual(bytes([12, 13, 14, 15, 0, 0, 0, 0]), machine.load(RAM + 0x2000, 8))    # one register
            machine.write(DMA + 0x1040 + self.INTERRUPT, self.DONE | self.DONE << 24)
            base = self.channel(machine, 2, RAM, RAM + 0x3000, 16, 0, 4, line=4)
            machine.step(1_000_000_000)
            self.assertEqual((set(), 1), (machine.lines, machine.read(base + self.CONFIG)))         # still waiting
            self.assertEqual(bytes(16), machine.load(RAM + 0x3000, 16))

    def test_a_transfer_without_a_model_is_never_reported_as_done(self):
        with Board(*ALL_MESSAGES) as machine:
            machine.watch('sprd-dma')
            base = self.channel(machine, 0, RAM, RAM + 0x1000, 16, 4, 4, config=1 | 1 << 4)         # link list
            machine.write(base + self.REQUEST, 1)
            machine.step(1)
            self.assertIn('no model for this transfer', machine.errors())
            self.assertEqual((set(), self.DONE), (machine.lines, machine.read(base + self.INTERRUPT)))


class ExternalInterrupts(unittest.TestCase):
    def test_the_card_slot_is_empty(self):
        enable, masked, level_mode, polarity, data = 0xC0, 0xC8, 0xD0, 0xD8, 0xDC
        with Board() as machine:
            machine.watch('sprd-eic')
            self.assertEqual([0, 0, 8, 0], [machine.read(bank + data) for bank in EIC])     # line 19 idles high
            machine.program(EIC[2], (level_mode, 8), (enable, 8))
            self.assertEqual(set(), machine.lines)                      # a card would pull it low
            machine.write(EIC[2] + polarity, 8)
            self.assertEqual(({0}, 8), (machine.lines, machine.read(EIC[2] + masked)))

    def test_a_debounced_line_interrupts_once_per_trigger(self):
        level, enable, masked, clear, trigger = 0x14, 0x18, 0x20, 0x24, 0x28
        with Board() as machine:
            machine.watch('sprd-eic')
            machine.program(EIC[0], (level, 0), (enable, 1))
            self.assertEqual(set(), machine.lines)
            for _ in range(2):
                machine.write(EIC[0] + trigger, 1)
                self.assertEqual(({0}, 1), (machine.lines, machine.read(EIC[0] + masked)))
                machine.write(EIC[0] + clear, 1)
                self.assertEqual((set(), 0), (machine.lines, machine.read(EIC[0] + masked)))


class Lines(unittest.TestCase):
    DATA, MASK, OUTPUT, LEVEL, BOTH, HIGH, ENABLE, RAW, MASKED, FORGET, INPUT = range(0, 0x2C, 4)

    def test_level_interrupts_follow_the_declared_lines(self):
        with Board('-global', 'k706-aon-gates.gpio-inputs=8=1:9=0') as machine:
            machine.write(AON_APB + SET + 4, 1 << 1)                    # clock of the block
            machine.watch('k706-aon-gates', 'gpio-irq')
            machine.write(GPIO + self.MASK, 0x300)
            self.assertEqual(0x100, machine.read(GPIO + self.DATA))
            machine.program(GPIO, (self.LEVEL, 0x300), (self.HIGH, 0x300), (self.ENABLE, 0x200))
            self.assertEqual(set(), machine.lines)
            machine.write(GPIO + self.ENABLE, 0x300)
            self.assertEqual({0}, machine.lines)
            self.assertEqual((0x100, 0x100), (machine.read(GPIO + self.RAW), machine.read(GPIO + self.MASKED)))
            machine.write(GPIO + self.HIGH, 0x200)                      # line 8 now waits for a low level
            self.assertEqual(set(), machine.lines)

    def test_an_unknown_level_is_not_made_up(self):
        with Board() as machine:
            machine.write(AON_APB + SET + 4, 1 << 1)
            machine.program(GPIO, (self.MASK, 0x400), (self.LEVEL, 0x400), (self.ENABLE, 0x400))
            self.assertEqual(0, machine.read(GPIO + self.RAW))
            machine.read(GPIO + self.DATA)
            self.assertIn('unknown inputs', machine.errors())
            machine.program(GPIO, (self.OUTPUT, 0x400), (self.DATA, 0x400))
            self.assertEqual(0x400, machine.read(GPIO + self.DATA))     # an output is known


class TouchPort(unittest.TestCase):
    """I2C3, driven as Linux does, with the touch controller behind it."""
    CTL, ADDRESS, COUNT, RECEIVE, TRANSMIT, STATUS = range(0, 0x18, 4)
    START, INTERRUPT, ENABLE, READ, EMPTY_EVENT, FULL_EVENT, HOLD = (1 << bit for bit in (0, 1, 2, 3, 9, 10, 20))
    BUSY, REFUSED, DONE = 1, 2, 4

    def begin(self, machine, count, *data, control=0, address=0x5D):
        control |= self.ENABLE | self.INTERRUPT
        machine.program(TOUCH_PORT, (self.STATUS, 0), (self.CTL, control), (self.ADDRESS, address << 1), (self.COUNT, count))
        for byte in data:
            machine.write(TOUCH_PORT + self.TRANSMIT, byte, 'b')
        machine.write(TOUCH_PORT + self.CTL, control | self.START)
        machine.step(1_000_000)
        return machine.read(TOUCH_PORT + self.STATUS) & 7

    def take(self, machine, count):
        return bytes(machine.read(TOUCH_PORT + self.RECEIVE, 'b') for _ in range(count))

    def test_identity_of_the_touch_controller(self):
        with Board() as machine:
            machine.write(AP_APB + SET, 1 << 12)
            machine.watch('k706-i2c3')
            self.assertEqual(self.DONE, self.begin(machine, 2, 0x81, 0x40, control=self.HOLD))
            self.assertEqual({0}, machine.lines)
            self.assertEqual(self.DONE, self.begin(machine, 6, control=self.READ))
            self.assertEqual(b'911\0\x60\x10', self.take(machine, 6))
            machine.write(TOUCH_PORT + self.STATUS, 0)
            self.assertEqual(set(), machine.lines)
            self.assertEqual(self.DONE | self.REFUSED, self.begin(machine, 1, 0, address=0x29))     # nobody there

    def test_messages_longer_than_the_queue(self):
        data = bytes(range(0x30, 0x42))
        filling = self.EMPTY_EVENT | 4 << 12
        draining = self.READ | self.FULL_EVENT | 12 << 16
        with Board() as machine:
            machine.write(AP_APB + SET, 1 << 12)
            machine.watch('k706-i2c3')
            self.assertEqual(self.BUSY, self.begin(machine, 20, 0x80, 0x47, *data[:14], control=filling))
            self.assertEqual({0}, machine.lines)                        # asks for the last four
            for byte in data[14:]:
                machine.write(TOUCH_PORT + self.TRANSMIT, byte, 'b')
            machine.step(1_000_000)
            self.assertEqual(self.DONE, machine.read(TOUCH_PORT + self.STATUS) & 7)
            self.assertEqual(self.DONE, self.begin(machine, 2, 0x80, 0x47, control=self.HOLD))
            self.assertEqual(self.BUSY, self.begin(machine, len(data), control=draining))
            self.assertEqual({0}, machine.lines)                        # the queue is full: 16 of 18
            first = self.take(machine, 16)
            machine.step(1_000_000)
            self.assertEqual(self.DONE, machine.read(TOUCH_PORT + self.STATUS) & 7)
            self.assertEqual(data, first + self.take(machine, 2))

    def test_no_port_works_without_its_clock(self):
        with Board() as machine:
            for port in range(5):
                machine.read(0x70300000 + 0x100000 * port)
                self.assertIn(f'I2C{port} blocked', machine.errors())
                machine.write(AP_APB + SET, 1 << 9 + port)
                machine.write(0x70300020 + 0x100000 * port, 0x100020 + port)
                self.assertEqual(0x100020 + port, machine.read(0x70300020 + 0x100000 * port))


class Words(unittest.TestCase):
    """Blocks that only keep what the original code writes, and parts that are declared as missing."""

    def test_set_and_clear_aliases(self):
        with Board() as machine:
            for base in (0x60100000, 0x60110000, 0x32310000, 0x322A0000, 0x32390000):
                machine.program(base, (0, 0xF0), (SET, 0x0F), (CLEAR, 0x3C))
                self.assertEqual(0xC3, machine.read(base), hex(base))
            machine.read(0x60100000 + SET)
            self.assertIn('gpu-apb: read 0x1000 refused', machine.errors())

    def test_pll_words_of_the_kernel_logs(self):
        with Board() as machine:
            for address, value in ((0x323C0000, 3), (0x323C0004, 0x0F000000), (0x323C0008, 0x2000),
                                   (0x323E0004, 0x1D89D89E), (0x323E001C, 0x17A17A18), (0x32390000, 0)):
                self.assertEqual(value, machine.read(address), hex(address))

    def test_usb_registers_take_bytes(self):
        with Board() as machine:
            machine.write(0x5FFF0000, 0x11223344)
            machine.write(0x5FFF0001, 0xAA, 'b')
            self.assertEqual((0x1122AA44, 0x1122), (machine.read(0x5FFF0000), machine.read(0x5FFF0002, 'w')))

    def test_voltage_channels_of_i2c5(self):
        with Board() as machine:
            machine.program(HW_I2C5, (0x60, 0x12345678), (0x130, 0x0BADCAFE))
            self.assertEqual((0x12345678, 0x0BADCAFE), (machine.read(HW_I2C5 + 0x60), machine.read(HW_I2C5 + 0x130)))

    def test_missing_parts_say_so(self):
        with Board(*ALL_MESSAGES) as machine:
            self.assertEqual(0, machine.read(0x60000000))
            self.assertIn('mali-g52: unimplemented device read', machine.errors())
            for slot in (0x71100000, 0x71200000):
                self.assertFalse(machine.read(slot + 0x24) & 1 << 16, 'no card, no radio module')

    def test_length_of_the_delay_lines(self):
        with Board() as machine:
            for base, count in ((0x71400000, 21), (0x71200000, 18), (0x71100000, 0)):
                self.assertEqual(0, machine.read(base + 0x210))
                machine.write(base + 0x200, 1 << 21)
                self.assertEqual(1 << 18 | count, machine.read(base + 0x210))

    def test_trace_components_identify_themselves(self):
        parts = {0x3C002000: 0x908, 0x3C003000: 0x961, 0x3E001000: 0x908, 0x3E002000: 0x961, 0x3E003000: 0x961,
                 0x3E004000: 0x908, 0x3E005000: 0x908}
        parts.update({0x3F040000 + (cpu << 20): 0xD05 if cpu < 6 else 0xD0A for cpu in range(8)})
        with Board() as machine:
            for base, part in parts.items():
                component = [machine.read(base + 0xFF0 + 4 * index) for index in range(4)]
                peripheral = [machine.read(base + offset) for offset in (0xFE0, 0xFE4, 0xFE8, 0xFD0)]
                self.assertEqual([0x0D, 0x90, 0x05, 0xB1], component, hex(base))
                self.assertEqual([part & 0xFF, 0xB0 | part >> 8, 0x0B, 0x04], peripheral, hex(base))
            self.assertEqual(4, machine.read(0x3F040000 + 0x1E4) >> 8 & 0xF)        # ETM v4.2
            machine.read(0x3F040000 + 4)
            self.assertIn('coresight d05: read 0x004 has no model', machine.errors())

    def test_low_power_state_of_a_prepared_cpu(self):
        with Board() as machine:
            machine.program(PMU, (SET + 0x008, 1 << 24), (0x34C, 0))
            self.assertEqual(0, machine.read(PMU + 0x3D8) >> 8 & 0xFF)
            machine.write(PMU + 0x34C, 1)
            self.assertEqual(2, machine.read(PMU + 0x3D8) >> 8 & 0xFF)
            machine.write(PMU + CLEAR + 0x008, 1 << 24)
            self.assertEqual(0, machine.read(PMU + 0x3D8) >> 8 & 0xFF)


class SavedState(unittest.TestCase):
    def test_devices_move_to_a_second_process(self):
        lines = ('-global', 'k706-aon-gates.gpio-inputs=8=1')
        with socket.create_server(('127.0.0.1', 0)) as probe:
            incoming = f'tcp:127.0.0.1:{probe.getsockname()[1]}'
        with socket.create_server(('127.0.0.1', 0)) as server:
            server.settimeout(30)
            monitor = f'tcp:127.0.0.1:{server.getsockname()[1]}'
            with Board('-incoming', incoming, *lines) as target, Board('-monitor', monitor, *lines) as source:
                link, _ = server.accept()
                source.write(AON_APB + SET + 4, 1 << 1)
                source.write(AON_APB + SET + 8, 1 << 25)
                source.write(AP_APB + SET, 1 << 12)
                kept = {
                    MAILBOX + 0: 2, MAILBOX + 4: 0x55667788, MAILBOX + 8: 0x11223344,
                    EIC[2] + 0xD8: 8, EIC[2] + 0xD0: 8, EIC[2] + 0xC0: 8,
                    GPIO + 4: 0x100, GPIO + 0xC: 0x100, GPIO + 0x14: 0x100, GPIO + 0x18: 0x100,
                    PWM + 0x00: 7, PWM + 0x08: 0x41, 0x32080238: 3,
                    THERMAL[1] + 0x2C: 500 << 10 | 450, DMA + 0x1000 + 0x20: 64, DMA + 0x1000 + 0x24: 4 << 16,
                    WATCHDOG + 0x20: 0xE551, WATCHDOG + 0x04: 1, WATCHDOG + 0x30: 0, WATCHDOG + 0x2C: 0x8000,
                    0x60110020: 0x171, 0x5FFF0000: 0x11223344, HW_I2C5 + 0x64: 0x99,
                }
                for address, value in kept.items():
                    source.write(address, value)
                source.write(MAILBOX + 0xC, 1)
                source.program(WATCHDOG, (0x00, 0), (0x08, 0b1011))
                self.assertEqual(0, source.read(LOCKS + 0x800))
                TouchPort().begin(source, 4, 0x80, 0x47, 0xCA, 0xFE)
                with link:
                    link.settimeout(30)
                    link.sendall(f'migrate {incoming}\n'.encode())
                    answer = b''
                    while b'completed' not in answer:
                        self.assertNotIn(b'failed', answer)
                        link.sendall(b'info migrate\n')
                        answer = link.recv(65536)
                for address, value in kept.items():
                    self.assertEqual(value, target.read(address), hex(address))
                self.assertEqual(1, target.read(LOCKS + 0x800))
                self.assertEqual(0x11223344, target.read(Mailbox.MODEM + 8))
                self.assertEqual((0x100, 8), (target.read(GPIO + 0x20), target.read(EIC[2] + 0xC8)))
                port = TouchPort()
                self.assertEqual(port.DONE, port.begin(target, 2, 0x80, 0x47, control=port.HOLD))
                self.assertEqual(port.DONE, port.begin(target, 2, control=port.READ))
                self.assertEqual(b'\xCA\xFE', port.take(target, 2))
                target.step(2_100_000_000)
                self.assertIn('application watchdog expired', target.errors())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--exe', required=True, type=Path, help='qemu-system-aarch64 built with the K706 patches')
    options, rest = parser.parse_known_args()
    bench.EXE = options.exe.resolve()
    unittest.main(argv=[sys.argv[0], *rest])


if __name__ == '__main__':
    main()
