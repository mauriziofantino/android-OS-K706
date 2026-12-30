"""K706 QF05 original application harness. All IO is local to one Unicorn instance.

F0 compatibility experiment, not a silicon ID. Ticks are guest code-hook visits;
timing uses a synthetic 48 MHz clock and 3 clocks/visit, never host wall time.
No physical port, firmware rewriting, bootloader emulation or response templates.
"""
import argparse
from copy import deepcopy
from collections import Counter, deque
import hashlib
import json
from pathlib import Path
import struct
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from MCU.board_io import Unsupported, WireBus, TefBoot, Bu32107
from MCU.qf05 import Board, FLASH, SRAM, arm, uc, known, LOCAL
from Automotive.qf import Decoder, command, describe

RCC = 0x40021000
ADC = 0x40012400
DMA = 0x40020000
TIM1 = 0x40012c00
TIM3 = 0x40000400
TIM14 = 0x40002000
SERIAL = (0x40013800, 0x40004400)
IRQBASE = 0xe000e000
CORE_CLOCK = 48_000_000
VISIT_CLOCKS = 3
CHANNELS = (1, 4, 5, 6, 7, 8, 9)
FIXTURE = (60, 224, 224, 224, 224, 224, 224)
LABELS = {
    0x08003978: 'reset', 0x08003920: 'ram-ready', 0x0800be44: 'application',
    0x08003e28: 'adc-setup', 0x08003fc2: 'calibration-read',
    0x08005740: 'dma-setup', 0x0800a310: 'tim3-setup', 0x0800b4f8: 'usart1-setup',
    0x08005470: 'usart2-setup', 0x0800bed8: 'unmask', 0x0800beda: 'main',
    0x08009f0c: 'tim3-isr', 0x0800a6fc: 'usart1-isr', 0x0800a7d0: 'usart2-isr',
    0x0800aac8: 'serial-write', 0x0800aac0: 'serial-read', 0x0800ac34: 'protocol-loop',
}


# V08 uses a different scatter layout, ISR vector table and main loop.
CAROS_LABELS = {
    0x08003978: 'reset', 0x08003920: 'ram-ready', 0x0800bb68: 'application',
    0x08003e28: 'adc-setup', 0x08003fc2: 'calibration-read',
    0x0800573c: 'dma-setup', 0x0800a368: 'tim3-setup', 0x0800b45c: 'usart1-setup',
    0x0800546c: 'usart2-setup', 0x0800bbfc: 'unmask', 0x0800bbfe: 'main',
    0x08009f64: 'tim3-isr', 0x0800a660: 'usart1-isr', 0x0800a734: 'usart2-isr',
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_samples(data):
    if not isinstance(data, (list, tuple)) or len(data) != 7:
        raise ValueError('expected ADC channels 1,4,5,6,7,8,9')
    if any(type(v) is not int or not 0 <= v <= 255 for v in data):
        raise ValueError('ADC values are unsigned 8-bit samples')
    return tuple(data)


BOOT_VISITS = {'roco': 3600000, 'caros': 5000000}


class VirtualSerial:
    def __init__(self, base):
        self.base = base
        self.cr = [0, 0, 0]
        self.brr = 0
        self.rx = None
        self.overrun = False
        self.lost = 0
        self.queued = deque()
        self.next_rx = 0
        self.tx_until = 0
        self.pending_tx = None
        self.tx = bytearray()
        self.read_bytes = bytearray()
        self.tx_writes = []
        self.read_log = []
        self.frames = []
        self.decoder = Decoder('rx') if base == SERIAL[0] else None
        self.input_packets = []
        self.pclk = 0

    def spacing(self):
        if self.brr < 16 or not self.pclk:
            raise Unsupported('UART divider or clock not configured')
        if self.cr[0] & ((1 << 15) | (1 << 12) | (1 << 10)) or self.cr[1] & 0x3000:
            raise Unsupported('unmodeled UART line format')
        return max(1, round(10 * self.brr * CORE_CLOCK / self.pclk / VISIT_CLOCKS))

    def inject(self, packet, tick, *, stream=False):
        if self.cr[0] & 5 != 5:
            raise Unsupported('unready receiver')
        if not stream and (self.queued or self.rx is not None):
            raise Unsupported('previous request still in progress')
        if len(self.queued) + len(packet) > 65536:
            raise Unsupported('host UART queue overflow')
        if not self.queued:
            self.next_rx = tick + self.spacing()
        self.queued.extend(packet)
        self.input_packets.append([tick, packet.hex()])

    def update(self, tick):
        if self.pending_tx is not None and tick >= self.tx_until:
            self.tx.append(self.pending_tx)
            if self.decoder:
                for frame in self.decoder.push(bytes([self.pending_tx])):
                    self.frames.append({'tick': tick, 'wire': frame.encode().hex(),
                                        'body': frame.body.hex(), 'source': 'firmware USART1'})
            self.pending_tx = None
        while self.queued and tick >= self.next_rx:
            incoming = self.queued.popleft()
            if self.rx is None:
                self.rx = incoming
            else:
                self.overrun = True
                self.lost += 1
            self.next_rx += self.spacing()

    def status(self):
        enabled = self.cr[0] & 1
        sending = enabled and self.cr[0] & 8
        listening = enabled and self.cr[0] & 4
        idle = self.pending_tx is None
        return (int(self.overrun) << 3 | int(self.rx is not None) << 5 |
                (0xc0 if idle else 0) | (1 << 21 if sending else 0) |
                (1 << 22 if listening else 0))

    def pending(self):
        ctrl = self.cr[0]
        if not (ctrl & 1):
            return False
        rx = ctrl & 4 and ctrl & 32 and (self.rx is not None or self.overrun)
        tx = ctrl & 8 and ctrl & 0xc0 and self.pending_tx is None
        return bool(rx or tx)

    def io(self, offset, value, write, tick, pc, irq):
        self.update(tick)
        if offset in (0, 4, 8):
            if write:
                self.cr[offset // 4] = value
            return self.cr[offset // 4]
        if offset == 12:
            if write:
                self.brr = value & 65535
            return self.brr
        if offset == 0x1c and not write:
            return self.status()
        if offset == 0x20 and write:
            if value & 8:
                self.overrun = False
            if value & ~0x6f:
                raise Unsupported('USART ICR mask')
            return value
        if offset == 0x24 and not write:
            if self.rx is None:
                raise Unsupported('empty UART read')
            data = self.rx
            self.read_bytes.append(data)
            self.read_log.append([tick, hex(pc), data, irq])
            self.rx = None
            return data
        if offset == 0x28 and write:
            if self.cr[0] & 9 != 9 or self.pending_tx is not None or value > 255:
                raise Unsupported('UART TX before ready')
            self.tx_until = tick + self.spacing()
            self.pending_tx = value
            self.tx_writes.append([tick, hex(pc), value, irq])
            return value
        raise Unsupported('unmodeled UART register or direction')

    def report(self):
        return {'base': hex(self.base), 'control': list(self.cr), 'divider': self.brr,
                'pclk': self.pclk, 'baud_estimate': round(self.pclk / self.brr) if self.brr else None,
                'tx': self.tx.hex(), 'tx_writes': self.tx_writes, 'rx_consumed': self.read_bytes.hex(),
                'rx_reads': self.read_log, 'overrun': self.overrun, 'lost': self.lost, 'frames': self.frames,
                'rx_fixture': self.input_packets, 'tx_pending': self.pending_tx,
                'incomplete': self.decoder.buffer.hex() if self.decoder else '',
                'decode_errors': self.decoder.errors if self.decoder else []}


class Converter:
    """Observed F0 ADC/DMA1 channel 1. Supports only the measured transfer format."""
    def __init__(self, samples, factor, destination=SRAM + 0x36c):
        self.destination = destination
        self.samples = check_samples(samples)
        if type(factor) is not int or not 0 <= factor < 128:
            raise ValueError('calibration fixture must be 7-bit')
        self.factor = factor
        self.state = {k: 0 for k in (0, 4, 8, 12, 16, 20, 32, 40)}
        self.dma = {k: 0 for k in (0, 4, 8, 12, 16, 20)}
        self.cal_done = 0
        self.enabled_at = 0
        self.sample_due = 0
        self.cal_read = False
        self.cal_valid = False
        self.batches = 0
        self.last = None
        self.events = []

    def update(self, tick, cpu):
        if self.cal_done and tick >= self.cal_done:
            self.cal_done = 0
            self.cal_valid = True
            self.state[8] &= ~0x80000000
            self.events.append([tick, 'calibration completed'])
        if self.enabled_at and tick >= self.enabled_at:
            self.enabled_at = 0
            self.state[0] |= 1
            self.events.append([tick, 'ready'])
        if not self.sample_due or self.sample_due > tick:
            return
        if not (self.state[8] & 4 and self.state[0] & 1):
            raise Unsupported('conversion without ADSTART/ready')
        if self.state[40] != 0x3f2 or self.state[12] & 0x18 != 0x10:
            raise Unsupported('unmodeled ADC channel order or resolution')
        self.last = self.samples[-1]
        self.state[0] |= 0x0c
        if self.dma[8] & 1 and self.state[12] & 1:
            if (self.dma[8] & 0xfff, self.dma[12], self.dma[16], self.dma[20]) != (
                    0x5a1, 7, ADC + 0x40, self.destination):
                raise Unsupported('DMA mapping or width: expected seven ADC halfwords')
            cpu.mem_write(self.destination, struct.pack('<7H', *self.samples))
            self.state[0] &= ~4
            self.dma[0] |= 7
            self.batches += 1
            if self.batches == 1:
                self.events.append([tick, 'first circular DMA scan', self.samples])
        self.sample_due = tick + 512 if self.state[12] & (1 << 13) else 0

    def access(self, addr, value, write, tick, cpu):
        self.update(tick, cpu)
        if addr >= DMA:
            off = addr - DMA
            if off not in self.dma or (off == 0 and write):
                raise Unsupported('unmodeled DMA register')
            if off == 4:
                if write:
                    if value & ~15:
                        raise Unsupported('DMA channel not in fixture')
                    self.dma[0] &= ~(15 if value & 1 else value)
                return 0  # write-only IFCR, read during driver read-modify-write
            if write:
                self.dma[off] = value
            return self.dma[off]
        off = addr - ADC
        if off == 0x40 and not write:
            if self.cal_valid and not self.cal_read and not self.sample_due:
                self.cal_read = True
                self.events.append([tick, 'DR calibration read', self.factor])
                return self.factor
            if self.last is not None and self.state[0] & 4:
                self.state[0] &= ~4
                return self.last
            raise Unsupported('no calibrated result or unread ADC sample')
        if off not in self.state:
            raise Unsupported('unknown ADC offset')
        if not write:
            return self.state[off]
        if off == 0:
            self.state[0] &= ~value
        elif off == 8:
            if value & (1 << 31):
                if self.state[8] & 1:
                    raise Unsupported('calibration while enabled')
                self.cal_valid = self.cal_read = False
                self.cal_done = tick + 24
                self.events.append([tick, 'calibration requested'])
            if value & 2:
                self.state[0] &= ~1
                self.enabled_at = self.sample_due = 0
                value = 0
            if value & 1 and not self.state[8] & 1:
                if not self.cal_valid:
                    raise Unsupported('enable requested before calibration')
                self.enabled_at = tick + 12
            if value & 4 and not self.state[8] & 4:
                if not self.state[0] & 1:
                    raise Unsupported('ADSTART before ready')
                self.sample_due = tick + 512
            self.state[off] = value
        else:
            self.state[off] = value
        return self.state[off]


class Timer:
    def __init__(self, name, irq):
        self.name = name
        self.irq = irq
        self.reg = {n: 0 for n in (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 52, 56, 60, 64)}
        self.reg[44] = 65535
        # V08 uses a generic timer main-output enable sequence on TIM14/TIM3.
        # BDTR is reserved on some F0s. Retain only the observed bit as a
        # diagnostic latch; no physical PWM output or part identity implied.
        if name == 'TIM1':
            self.reg[0x30] = self.reg[0x44] = 0
        if name in ('TIM14', 'TIM3'):
            self.reg[0x44] = 0
        self.start = None
        self.period = None
        self.updates = 0

    def update(self, tick):
        if self.start is None:
            return
        elapsed = (tick - self.start) // self.period
        if elapsed:
            self.start += elapsed * self.period
            self.updates += elapsed
            if not self.reg[0] & 2:
                self.reg[16] |= 1

    def io(self, offset, value, write, tick, pclk, divided):
        if offset not in self.reg:
            raise Unsupported('unknown timer register')
        if offset == 0x44 and write and value & ~0x8000:
            raise Unsupported(self.name + ' unmodeled output control')
        self.update(tick)
        if not write:
            if offset == 36 and self.start is not None:
                return (tick - self.start) * (self.reg[44] + 1) // self.period
            return self.reg[offset]
        if offset == 16:
            self.reg[16] &= value
        elif offset == 20:
            if value & 1:
                self.reg[36] = 0
                if not self.reg[0] & 6:
                    self.reg[16] |= 1
        else:
            self.reg[offset] = value
        if offset in (0, 20, 36, 40, 44):
            if self.reg[0] & 1:
                clk = pclk * (2 if divided else 1)
                n = (self.reg[40] + 1) * (self.reg[44] + 1)
                self.period = max(1, round(n * CORE_CLOCK / clk / VISIT_CLOCKS))
                self.start = tick
            else:
                self.start = None
        return self.reg[offset]

    def pending(self):
        return bool(self.reg[16] & self.reg[12] & 1)

    def status(self):
        return dict(psc=self.reg[40], arr=self.reg[44], ticks=self.updates, period=self.period,
                    running=self.start is not None, irq_enabled=bool(self.reg[12] & 1))


class Machine(Board):
    """Non-nesting exception model: one active handler, priority arbitration at polling boundaries."""
    STACK = [arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_R3,
             arm.UC_ARM_REG_R12, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC, arm.UC_ARM_REG_XPSR]

    def __init__(self, samples=FIXTURE, factor=31, ports=None, *, profile='roco'):
        super().__init__('adc', profile=profile)
        self.wires = WireBus()
        self.pin_log = deque(maxlen=256)
        self.input_log = deque(maxlen=256)
        self.labels = CAROS_LABELS if profile == 'caros' else LABELS
        destination = SRAM + (0x304 if profile == 'caros' else 0x36c)
        self.adc = Converter(samples, factor, destination)
        self.uarts = [VirtualSerial(base) for base in SERIAL]
        self.timers = {TIM1: Timer('TIM1', 13), TIM3: Timer('TIM3', 16), TIM14: Timer('TIM14', 19)}
        self.ports = {name: 0xffff for name in 'ABCDF'} if ports is None else dict(ports)
        if any(k not in 'ABCDF' or type(v) is not int or not 0 <= v <= 65535
               for k, v in self.ports.items()):
            raise ValueError('GPIO input fixture')
        self.wires.external = self.ports.get('B', 0xffff) & 0xc0
        self.odr = Counter()
        self.enabled = 0
        self.pending_bits = 0
        self.irq = None
        self.irq_counts = Counter()
        self.irq_events = deque(maxlen=192)
        self.next_irq = None
        self.returning = False
        self.main = False
        self.timeline = {}
        self.latest_pc = self.reset & ~1
        self.reason = None
        self.end = 'cold'
        self.total_mmio = 0
        self.io_examples = {}
        self.events = deque(maxlen=2048)
        self.limit = 0
        self.gpio_reads = Counter()
        self.mmio_histogram = Counter()
        self.boot = False
        self.host_stalls = []                # [{'instructions', 'stall_s'}]: host suspended or starved (W-45)

    def mark(self, name):
        self.timeline.setdefault(name, self.instructions)

    def fail(self, message):
        self.end = 'unsupported'
        self.reason = message
        self.uc.emu_stop()

    def fault(self, addr, size, value, write, reason):
        self.unknown.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                             hex(addr), size, hex(value)])
        self.fail(str(reason))

    def clocks(self):
        cfgr = self.bus_state.get(RCC + 4, 0)
        if cfgr & 12 != 8 or not self.bus_state.get(RCC, 0) & (1 << 25):
            raise Unsupported('clock mux not on ready PLL')
        if (cfgr & 0x18000) or (cfgr & 0xf0) or ((cfgr >> 18) & 15) != 10:
            raise Unsupported('unmodeled PLL source, ratio or AHB clock')
        scale = (1, 1, 1, 1, 2, 4, 8, 16)[(cfgr >> 8) & 7]
        return CORE_CLOCK // scale, scale > 1

    def gate(self, reg, mask):
        if not self.bus_state.get(RCC + reg, 0) & mask:
            raise Unsupported(f'peripheral clock off: reg={reg:#x}, mask={mask:#x}')

    def reset_apb(self, addr, value):
        # APB peripheral reset is distinct from clock gating. Preserve external
        # levels, DMA, wire history and host diagnostics, not register contents.
        rising = value & ~self.bus_state.get(addr, 0)
        if addr == RCC + 0x0c and rising & 0x200:
            adc = self.adc
            new = Converter(adc.samples, adc.factor, adc.destination)
            new.dma, new.batches, new.events = adc.dma, adc.batches, adc.events
            if adc.sample_due or adc.cal_valid:
                new.events.append([self.instructions, 'APB2 ADC reset'])
            self.adc = new
        if addr == RCC + 0x0c and rising & 0x800:
            self.timers[TIM1] = Timer('TIM1', 13)
        for base, mask in ((TIM3, 2), (TIM14, 0x100)):
            if addr == RCC + 0x10 and rising & mask:
                old = self.timers[base]
                self.timers[base] = Timer(old.name, old.irq)
        for index, (reg, mask) in enumerate(((0x0c, 0x4000), (0x10, 0x20000))):
            if addr == RCC + reg and rising & mask:
                uart = self.uarts[index]
                uart.cr = [0, 0, 0]
                uart.brr = 0
                uart.lost += int(uart.rx is not None) + len(uart.queued)
                uart.queued.clear()
                uart.rx = uart.pending_tx = None
                uart.overrun = False
                if uart.decoder:
                    uart.decoder.expire()

    def access(self, addr, size, write, value):
        tick = self.instructions
        if size not in (1, 2, 4) or addr % size:
            raise Unsupported('unaligned or wide peripheral access')
        if write and (addr & ~3) in (RCC + 0x0c, RCC + 0x10):
            self.reset_apb(addr & ~3, value << (8 * (addr & 3)))
        if ADC <= addr < ADC + 0x100 and self.bus_state.get(RCC + 0x0c, 0) & 0x200:
            raise Unsupported('ADC held in APB reset')
        if ADC <= addr < ADC + 0x100 or DMA <= addr < DMA + 0x400:
            if addr < DMA:
                self.gate(0x18, 0x200)
            else:
                self.gate(0x14, 1)
            if size != 4:
                raise Unsupported('expected 32-bit ADC or DMA')
            return self.adc.access(addr, value, write, tick, self.uc), 'ADC + DMA1'
        for base, timer in self.timers.items():
            if base <= addr < base + 0x50:
                if not self.bus_state.get(RCC + 0x1c, 0) & 2 and base == TIM3 and not timer.reg[0] & 1:
                    if addr - base not in (0, 12) or (write and value):
                        raise Unsupported('initial timer disable only')
                    return 0, 'TIM3 pre-clock quiescence'
                if base == TIM1:
                    self.gate(0x18, 0x800)
                else:
                    self.gate(0x1c, 2 if base == TIM3 else 0x100)
                return timer.io(addr - base, value, write, tick, *self.clocks()), timer.name
        for uart in self.uarts:
            if uart.base <= addr < uart.base + 0x400:
                if uart.base == SERIAL[0]:
                    self.gate(0x18, 0x4000)
                    source = self.bus_state.get(RCC + 0x30, 0) & 3
                else:
                    # The firmware explicitly clears UE and IRQs before enabling APB1.
                    if (not self.bus_state.get(RCC + 0x1c, 0) & 0x20000
                            and addr == uart.base and not any(uart.cr) and not value):
                        return 0, 'USART2 pre-clock quiescence'
                    self.gate(0x1c, 0x20000)
                    source = (self.bus_state.get(RCC + 0x30, 0) >> 16) & 3
                uart.pclk = (self.clocks()[0], CORE_CLOCK, 32768, 8000000)[source]
                return uart.io(addr - uart.base, value, write, tick, self.pc(), self.irq), 'UART'
        if 0x48000000 <= addr < 0x48001800:
            group = (addr - 0x48000000) // 1024
            port = chr(ord('A') + group)
            off = addr % 1024
            if off in (0x18, 0x28, 0x14) and write:
                before = self.odr[group]
                if off == 0x18:
                    self.odr[group] = ((before & ~(value >> 16)) | value) & 65535
                elif off == 0x28:
                    self.odr[group] &= ~value
                else:
                    self.odr[group] = value & 65535
                if group == 1:
                    self.wires.configured = bool(self.bus_state.get(RCC + 0x14, 0) & (1 << 18)
                        and self.bus_state.get(0x48000400, 0) & 0xf000 == 0x5000
                        and self.bus_state.get(0x48000404, 0) & 0xc0 == 0xc0)
                    self.wires.update(addr, value, tick)
                if before != self.odr[group]:
                    self.pin_log.append([tick, port, before ^ self.odr[group], self.odr[group]])
                return value, 'GPIO output latch'
            elif off == 0x14 and not write:
                return self.odr[group], 'GPIO output latch'
            elif off == 0x10 and not write:
                if port not in self.ports:
                    raise Unsupported('GPIO input fixture missing')
                self.gpio_reads[port] += 1
                bits = self.ports[port]
                for pin in range(16):
                    mask = 1 << pin
                    if (self.bus_state.get(addr - 16, 0) >> (pin * 2)) & 3 == 1:
                        if not self.bus_state.get(addr - 12, 0) & mask:
                            bits = (bits & ~mask) | (self.odr[group] & mask)
                        elif not self.odr[group] & mask:
                            bits &= ~mask
                if group == 1:
                    bits = (bits & ~0xc0) | (self.wires.port & bits & 0xc0)
                return bits, 'GPIO input fixture'
        if IRQBASE <= addr < IRQBASE + 0x1000:
            off = addr - IRQBASE
            if off in (0x100, 0x180, 0x200, 0x280) and size == 4:
                if write:
                    if off == 0x100:
                        self.enabled |= value
                    elif off == 0x180:
                        self.enabled &= ~value
                    elif off == 0x200:
                        self.pending_bits |= value
                    else:
                        self.pending_bits &= ~value
                data = self.enabled if off < 0x200 else self.pending_bits
                return data, 'NVIC set/clear'
            if off == 0xd0c and write and value & 4:
                raise Unsupported('guest requested system reset; manual reset required')
        return None

    def peripheral(self, cpu, addr, size, value, write):
        self.total_mmio += 1
        self.mmio_histogram[hex(addr)] += 1
        key = ('W' if write else 'R') + hex(addr)
        try:
            result = self.access(addr, size, write, value)
            if result is None:
                super().peripheral(cpu, addr, size, value, write)
                if self.unknown:
                    self.reason = 'unsupported in inherited model'
                    return
            else:
                data, name = result
                if not write:
                    cpu.mem_write(addr, (data & ((1 << (8 * size)) - 1)).to_bytes(size, 'little'))
                self.events.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                                    hex(addr), size, hex(value if write else data), name])
            if self.events:
                self.io_examples.setdefault(key, self.events[-1])
        except Unsupported as error:
            self.fault(addr, size, value, write, error)

    def priority(self, line):
        reg = self.bus_state.get(0xe000e400 + (line & ~3), 0)
        return (reg >> (8 * (line & 3) + 6)) & 3, line

    def service(self):
        now = self.instructions
        self.adc.update(now, self.uc)
        for timer in self.timers.values():
            timer.update(now)
            if self.irq != timer.irq and timer.pending():
                self.pending_bits |= 1 << timer.irq
        for i, uart in enumerate(self.uarts):
            uart.update(now)
            line = 27 + i
            if self.irq != line and uart.pending():
                self.pending_bits |= 1 << line
        ready = self.pending_bits & self.enabled
        if ready and self.irq is None and not self.uc.reg_read(arm.UC_ARM_REG_PRIMASK):
            lines = [line for line in range(32) if ready & (1 << line)]
            self.next_irq = min(lines, key=self.priority)
            self.uc.emu_stop()

    def enter(self, line):
        cpu = self.uc
        if line not in (13, 16, 19, 27, 28):
            raise Unsupported('unmodeled NVIC line ' + str(line))
        if self.bus_state.get(0x40010000, 0) & 3 != 3:
            raise Unsupported('no SRAM vector remap established by guest')
        vector = struct.unpack('<I', cpu.mem_read(SRAM + 4 * (16 + line), 4))[0]
        if not vector & 1 or not FLASH <= vector < FLASH + len(self.data):
            raise Unsupported('invalid relocated handler')
        if cpu.reg_read(arm.UC_ARM_REG_CONTROL) & 2:
            raise Unsupported('PSP stacking is not implemented')
        frame = [cpu.reg_read(k) for k in self.STACK]
        old = cpu.reg_read(arm.UC_ARM_REG_SP)
        sp = (old - 32) & ~7
        if not SRAM <= sp < old <= SRAM + 8192:
            raise Unsupported('MSP out of bounds')
        if old & 4:
            frame[7] |= 1 << 9
        cpu.mem_write(sp, struct.pack('<8I', *frame))
        cpu.reg_write(arm.UC_ARM_REG_SP, sp)
        cpu.reg_write(arm.UC_ARM_REG_LR, 0xfffffff9)
        cpu.reg_write(arm.UC_ARM_REG_XPSR, (frame[7] & 0xf8000000) | (1 << 24) | (16 + line))
        self.irq = line
        self.irq_counts[line] += 1
        self.pending_bits &= ~(1 << line)
        self.irq_events.append([self.instructions, 'in', line, hex(vector), hex(frame[6])])
        return vector

    def leave(self):
        cpu = self.uc
        sp = cpu.reg_read(arm.UC_ARM_REG_SP)
        if not SRAM <= sp <= SRAM + 8192 - 32:
            raise Unsupported('invalid exception return stack')
        frame = struct.unpack('<8I', cpu.mem_read(sp, 32))
        if not frame[7] & (1 << 24) or not FLASH <= frame[6] < FLASH + len(self.data):
            raise Unsupported('invalid return address or Thumb flag')
        for reg, value in zip(self.STACK[:6], frame[:6]):
            cpu.reg_write(reg, value)
        cpu.reg_write(arm.UC_ARM_REG_SP, sp + 32 + ((frame[7] >> 9) & 1) * 4)
        cpu.reg_write(arm.UC_ARM_REG_XPSR, frame[7] & ~(1 << 9))
        self.irq_events.append([self.instructions, 'out', self.irq, hex(frame[6])])
        self.irq = None
        return frame[6] | 1

    def interrupt(self, cpu, number, user):
        if number == 8 and self.irq is not None and self.pc() == 0xfffffff8:
            self.returning = True
            cpu.emu_stop()
        else:
            self.fail('unexpected CPU exception ' + str(number))

    def step(self, cpu, addr, size, user):
        if self.instructions >= self.limit:
            self.end = 'budget'
            cpu.emu_stop()
            return
        if not FLASH <= addr <= FLASH + len(self.data) - size:
            self.fail('outside payload')
            return
        if addr in self.labels:
            self.mark(self.labels[addr])
            if self.labels[addr] == 'main':
                self.main = True
        if self.main and self.instructions % 32 == 0:
            try:
                self.service()
            except Unsupported as error:
                self.fail(str(error))
                return
            if self.next_irq is not None:
                return
        self.instructions += 1
        if self.instructions > 3349000 or addr in self.labels:
            self.executed[addr] += 1
            self.breadcrumbs.append(hex(addr))
        self.latest_pc = addr

    CPU_BUDGET_S = 60.0       # CPU time of the calling thread per advance(); a suspended host uses none
    HOST_STALL_S = 5.0        # wall time beyond thread CPU time in one slice that is recorded as a host stall

    def advance(self, visits):
        """Run `visits` more instructions (W-45, KNOWN_ISSUES 59).

        A call is bounded by the CPU time of the calling thread, not by wall time, so a host that is suspended
        or starved only pauses the emulation; such a pause is recorded in host_stalls. Unicorn gets no timeout
        either: an asynchronous stop can land after an instruction was counted by step() but before it ran,
        which would shift the instruction count that drives the timer and UART models. The instruction budget
        in step() bounds every slice."""
        if self.unknown or self.reason:
            return
        self.limit = self.instructions + visits
        pc = self.pc() | 1 if self.boot else self.reset
        self.boot = True
        budget = time.thread_time() + self.CPU_BUDGET_S
        self.end = 'running'
        while self.end == 'running':
            if time.thread_time() > budget:
                self.end = 'cpu budget'
                return
            self.next_irq = None
            self.returning = False
            wall, cpu = time.monotonic(), time.thread_time()
            try:
                self.uc.emu_start(pc, 0)
                stall = (time.monotonic() - wall) - (time.thread_time() - cpu)
                if stall > self.HOST_STALL_S:
                    self.host_stalls.append({'instructions': self.instructions, 'stall_s': round(stall, 1)})
                if self.unknown or self.end != 'running':
                    break
                if self.returning:
                    pc = self.leave()
                elif self.next_irq is not None:
                    pc = self.enter(self.next_irq)
                else:
                    self.end = 'unexpected return'
            except (Unsupported, uc.UcError) as error:
                if not self.unknown:
                    self.end = 'unsupported'
                    self.reason = str(error)
                return

    def set_inputs(self, samples=None, pin=None):
        """Change external levels between slices. Never modify firmware variables."""
        if self.end != 'budget' or not self.main:
            raise ValueError('not at an active slice boundary')
        if (samples is None) == (pin is None):
            raise ValueError('one stimulus per event')
        if samples is not None:
            self.adc.samples = check_samples(samples)
            self.input_log.append([self.instructions, 'adc', list(samples)])
            return
        if not isinstance(pin, (list, tuple)) or len(pin) != 3:
            raise ValueError('expected [port, bit, bool]')
        port, bit, high = pin
        if (type(port) is not str or port not in self.ports or type(bit) is not int
                or not 0 <= bit <= 15 or type(high) is not bool):
            raise ValueError('invalid digital input')
        base = 0x48000000 + (ord(port) - ord('A')) * 1024
        mode = (self.bus_state.get(base, 0) >> (bit * 2)) & 3
        if mode != 0 or bit not in self.board_state()['digital'].get(port, []):
            raise ValueError('not configured as a digital input')
        self.ports[port] = (self.ports[port] & ~(1 << bit)) | (int(high) << bit)
        if port == 'B':
            self.wires.inputs(self.ports[port], self.instructions)
        self.input_log.append([self.instructions, 'pin', list(pin)])

    def board_state(self):
        digital = {}
        for port in self.ports:
            group = ord(port) - ord('A')
            mode = self.bus_state.get(0x48000000 + 1024 * group, 0)
            if self.bus_state.get(RCC + 0x14, 0) & (1 << (17 + group)):
                digital[port] = [n for n in range(16) if not mode & (3 << (2 * n))]
        return dict(digital=digital, odr={p: self.odr[ord(p) - 65] for p in self.ports},
                    inputs=self.ports.copy(), changes=list(self.pin_log)[-16:],
                    stimuli=list(self.input_log)[-16:],
                    wire_events=list(self.wires.events)[-12:],
                    tef=self.wires.device is not None,
                    dsp=self.wires.dsp.status() if self.wires.dsp else None,
                    nvm_writes=self.saved_bytes, nvm_busy=self.finish_at > self.instructions,
                    nvm_digest=digest(bytes(self.uc.mem_read(0x0800f000, 4096))))

    def send_fixture(self, name, value=None, damaged=False):
        # Limited to the reviewed commands; this is not an arbitrary command API.
        if name not in ('boot_complete', 'wake', 'sleep', 'mute', 'volume'):
            raise ValueError('unknown input')
        if not self.main or self.unknown or self.reason:
            raise ValueError('not ready')
        packet = bytearray(command(name, value).encode())
        if damaged:
            packet[-2] ^= 1
        self.uarts[0].inject(packet, self.instructions)

    def report(self):
        # A checkpoint must not keep references to FIFOs, IRQ counts or mutable events.
        return deepcopy(self._snapshot())

    def _snapshot(self):
        return {
            'target': 'A / SIL', 'profile': self.profile, 'kernel': None, 'mcu': 'Unicorn M0 F0 compatibility model',
            'version': uc.__version__, 'firmware_sha256': digest(bytes(self.uc.mem_read(FLASH, len(self.data)))),
            'source_sha256': digest(Path(__file__).read_bytes()), 'patches': 0,
            'limits': 'synthetic ADC, clocks, ID, guest NVM, no IRQ nesting, optional TEF boot subset, no physical ports',
            'stop': self.end, 'reason': self.reason, 'visits': self.instructions,
            'pc': hex(self.pc()), 'checkpoints': dict(self.timeline), 'unsupported': self.unknown,
            'recent': list(self.breadcrumbs), 'hot': [(hex(a), c) for a, c in self.executed.most_common(8)],
            'mmio': self.total_mmio, 'examples': self.io_examples, 'events': list(self.events),
            'mmio_counts': self.mmio_histogram, 'irq': self.irq_counts, 'irq_events': list(self.irq_events),
            'enabled': hex(self.enabled), 'pending': hex(self.pending_bits), 'active': self.irq,
            'board': self.board_state(), 'gpio': self.ports, 'gpio_reads': self.gpio_reads, 'i2c': self.wires.transfers,
            'adc': {'factor': self.adc.factor, 'samples': self.adc.samples, 'events': self.adc.events,
                    'batches': self.adc.batches, 'data': list(struct.unpack('<7H', self.uc.mem_read(self.adc.destination, 14)))},
            'timers': {t.name: t.status() for t in self.timers.values()},
            'uart': [uart.report() for uart in self.uarts],
            'registers': {name: hex(self.uc.reg_read(getattr(arm, 'UC_ARM_REG_' + name)))
                          for name in ('R0', 'R1', 'R2', 'R3', 'SP', 'LR', 'PC', 'XPSR', 'PRIMASK')},
        }



class FirmwareLink:
    """Packet-scoped adapter for the bench. No host device or arbitrary write surface.

    write accepts one command from the reviewed application subset. read returns
    only bytes that completed a firmware TDR transmission. advance supplies ticks.
    Reset clears CPU, SRAM and FIFO. A power cycle may retain guest settings.
    """
    def __init__(self, samples=FIXTURE, factor=31, *, profile='roco'):
        self.profile = profile
        self.samples = check_samples(samples)
        self.factor = factor
        self.reset()

    def reset(self, *, retain=False, tef=False, dsp=False):
        old = self.vm if retain else None
        if old and old.finish_at > old.instructions:
            raise Unsupported('cannot determine flash contents during a program/erase')
        vm = Machine(old.adc.samples if old else self.samples, self.factor,
                     old.ports if old else None, profile=self.profile)
        if old:
            vm.uc.mem_write(0x0800f000, bytes(old.uc.mem_read(0x0800f000, 4096)))
        if tef:
            vm.wires.device = TefBoot()
        if dsp:
            vm.wires.dsp = Bu32107()
        vm.advance(BOOT_VISITS[self.profile])
        if vm.end != 'budget' or not vm.main:
            raise Unsupported(f'firmware boot stopped at {vm.pc():#x}: {vm.reason or vm.end}')
        self.vm = vm
        self.cursor = 0
        self.fault = 'none'

    def write(self, packet):
        if not self.vm.main or self.vm.end != 'budget':
            raise ValueError('emulator halted; reset required')
        frames = Decoder('tx').push(packet)
        if len(frames) != 1 or frames[0].encode() != packet:
            raise ValueError('only one intact reviewed command at a time')
        kind, value = describe(frames[0])
        if (kind not in ('boot_complete', 'sleep', 'wake', 'volume', 'mute')
                or (kind == 'volume' and value > 40)):
            raise ValueError('unreviewed command or request out of range')
        actual = bytearray(packet)
        if self.fault == 'corrupt':
            actual[-2] ^= 1
        elif self.fault == 'truncate':
            del actual[-2:]
        elif self.fault != 'none':
            raise ValueError('unknown fault')
        self.vm.uarts[0].inject(actual, self.vm.instructions)
        self.fault = 'none'

    def advance(self, visits):
        if type(visits) is not int or not 1 <= visits <= 1500000:
            raise ValueError('invalid step count')
        if self.vm.end != 'budget':
            raise ValueError('firmware is stopped; reset required')
        if self.vm.instructions + visits > 48000000:
            raise ValueError('session instruction limit; reset required')
        self.vm.advance(visits)

    def read(self, limit):
        if type(limit) is not int or not 1 <= limit <= 4096:
            raise ValueError('invalid link read')
        fifo = self.vm.uarts[0].tx
        end = min(self.cursor + limit, len(fifo))
        data = bytes(fifo[self.cursor:end])
        self.cursor = end
        return data


def annotate(body):
    """Semantic annotations are limited to the measured exchanges, not a general ACK rule."""
    if len(body) == 29 and body[:4] == b'\x01\x25QF':
        return 'version ' + body[2:].decode('ascii', 'replace')
    if body == b'\x02\x10\0':
        return 'boot-complete reply'
    if len(body) == 3 and body[:2] in (b'\x02\x83', b'\x02\x82'):
        return ('volume' if body[1] == 0x83 else 'mute') + ' reply ' + str(body[-1])
    return 'opaque ' + body.hex(' ')


def replay_trace():
    """Re-validate a complete saved guest exchange; no addressable file selector."""
    with zipfile.ZipFile(LOCAL / 'S2.zip') as z:
        for name in reversed(z.namelist()):
            if not (name.startswith('bridge/') and name.endswith('/result.json')):
                continue
            record = json.loads(z.read(name))
            if not record.get('passed') or record.get('compile_only'):
                continue
            trace = json.loads(z.read(name.removesuffix('result.json') + 'mcu.json'))
            port = trace['uart'][0]
            writes = bytes(item[2] for item in port['tx_writes'])
            entered = bytes(item[2] for item in port['rx_reads'])
            if not (trace.get('firmware_sha256') == known('mcu.bin') and trace.get('patches') == 0
                    and all(row[3] == 27 for row in port['tx_writes'] + port['rx_reads'])
                    and writes.hex() == port['tx'] == ''.join(item['guest_rx'] for item in record['wire'])
                    and entered.hex() == port['rx_consumed'] == record['guest_stream']):
                raise ValueError('inconsistent firmware trace')
            return name, trace
    raise ValueError('no successful bridge trace')


def display_trace(trace, frame_limit=None):
    """Only public lab fields, no recorded paths or calibration files."""
    uart = trace['uart'][0]
    count = len(uart['frames']) if frame_limit is None else frame_limit
    packets = uart['frames'][:count]
    visible_wire = ''.join(packet['wire'] for packet in packets)
    decoded = Decoder('rx').push(bytes.fromhex(visible_wire))
    if len(decoded) != len(packets) or any(frame.body.hex() != saved['body']
                                             for frame, saved in zip(decoded, packets)):
        raise ValueError('frame record does not match byte stream')
    limit_tick = packets[-1]['tick'] if packets else 0
    public = {key: trace[key] for key in ('visits', 'stop', 'reason', 'checkpoints', 'unsupported',
              'irq', 'enabled', 'timers', 'adc', 'registers', 'mmio', 'firmware_sha256', 'active')}
    public.update({
        'frames': [dict(item, meaning=annotate(frame.body)) for item, frame in zip(packets, decoded)],
        'uart_tx': uart['tx'] if frame_limit is None else visible_wire,
        'uart_rx': uart['rx_consumed'] if frame_limit is None else bytes(
            event[2] for event in uart['rx_reads'] if event[0] <= limit_tick).hex(),
        'injected': [row for row in uart['rx_fixture'] if frame_limit is None or row[0] <= limit_tick],
        'baud': uart['baud_estimate'], 'divider': uart['divider'], 'total_frames': len(uart['frames']),
        'events': trace['events'][-18:], 'irq_events': trace['irq_events'][-12:],
        'i2c': trace['i2c'][-12:], 'errors': uart['decode_errors'][-6:],
        'frame_cursor': count, 'snapshots': 'final register snapshot' if frame_limit is not None else 'current',
        'board': trace.get('board'), 'lost': uart.get('lost'),
        'dsp': 'BU32107 registers' if trace.get('board', {}).get('dsp') else 'disconnected',
        'tuner': 'TEF boot only' if trace.get('board', {}).get('tef') else 'disconnected',
    })
    return public



def scenario(profile):
    """Two matched startup windows or a separate sleep/wake probe, never a live port.

    Only inject the static sendAckSuccess format for received, named messages.
    All outputs, including stops before a target deadline, are recorded as such.
    """
    if profile not in ('extended', 'ack', 'power'):
        raise ValueError('unknown scenario')
    link = FirmwareLink()
    uart = link.vm.uarts[0]
    progress = []

    def step(count, label):
        if link.vm.end != 'budget':
            return False
        start = link.vm.instructions
        link.advance(count)
        captured = link.read(4096)
        row = dict(label=label, start=start, end=link.vm.instructions, stop=link.vm.end,
                   firmware=captured.hex(), frames=len(uart.frames), irq=dict(link.vm.irq_counts),
                   dma=link.vm.adc.batches, unsupported=list(link.vm.unknown))
        progress.append(row)
        print(label, row['end'], row['stop'], len(captured), 'TX bytes', flush=True)
        return link.vm.end == 'budget'

    for op, value in [('boot_complete', None), ('volume', 12)]:
        if link.vm.end != 'budget':
            break
        link.write(command(op, value).encode())
        step(330000, op)
    if profile == 'power':
        for op in ('sleep', 'wake'):
            if link.vm.end != 'budget':
                break
            link.write(command(op).encode())
            step(330000, op)
    else:
        from Automotive.qf import Frame
        seen = {bytes.fromhex(packet['body'])[:2] for packet in uart.frames}
        for cid in (0x25, 0x23, 0x22):
            if link.vm.end != 'budget':
                break
            if profile == 'ack':
                if bytes((1, cid)) not in seen:
                    raise ValueError('ACK fixture requires an observed request')
                packet = Frame('tx', bytes((2, cid))).encode()
                uart.inject(packet, link.vm.instructions)
            step(64000, f'{profile} / cid {cid:02x}')
        finish = 9060000 if profile == 'ack' else 15460000
        while link.vm.instructions < finish and link.vm.end == 'budget':
            target = min(finish, 9060000) if link.vm.instructions < 9060000 else finish
            step(min(720000, target - link.vm.instructions), 'observe')
    tag = profile + '/' + str(time.time_ns()) + '/'
    result = link.vm.report()
    result['scenario'] = profile
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(tag + 'run.json', json.dumps(result))
        log.writestr(tag + 'progress.json', json.dumps(progress))
    print(tag, result['stop'], result['reason'], result['unsupported'][-1:])
    if result['firmware_sha256'] != known('mcu.bin') or result['stop'] != 'budget':
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description='Offline original QF05 UART experiment')
    parser.add_argument('--scenario', choices=['ack', 'extended', 'power'])
    parser.add_argument('--steps', type=int, default=3600000)
    parser.add_argument('--adc', type=int, nargs=7, default=FIXTURE)
    parser.add_argument('--factor', type=int, default=31)
    parser.add_argument('--fixture', choices=['boot_complete', 'volume', 'mute', 'wake', 'sleep'])
    parser.add_argument('--damaged', action='store_true')
    parser.add_argument('--after', type=int, default=250000)
    args = parser.parse_args()
    if args.scenario:
        scenario(args.scenario)
        return
    vm = Machine(args.adc, args.factor)
    vm.advance(args.steps)
    if args.fixture and vm.main and not vm.unknown and not vm.reason:
        vm.send_fixture(args.fixture, {'volume': 12, 'mute': True}.get(args.fixture), args.damaged)
        vm.advance(args.after)
    result = vm.report()
    tag = 'firmware/' + str(time.time_ns())
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as z:
        z.writestr(tag + '/run.json', json.dumps(result))
        z.writestr(tag + '/sram.bin', bytes(vm.uc.mem_read(SRAM, 8192)))
    print(tag, result['visits'], result['stop'], result['reason'], result['unsupported'][-1:])
    print('last', list(result['checkpoints'].items())[-6:])
    print('irq', result['irq'], 'active', result['active'], 'PC', result['pc'])
    print('ports', [(row['divider'], row['control'], row['tx'][:88], row['rx_consumed']) for row in result['uart']])
    print('MMIO', result['events'][-3:])
    if result['firmware_sha256'] != known('mcu.bin'):
        raise ValueError('guest application changed')


if __name__ == '__main__':
    main()
