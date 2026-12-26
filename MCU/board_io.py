"""Pin-level PB6/PB7 experiment. No host peripherals, fabricated radio stations or RF.

TEF668X User Manual (February 2015), sections 5.1, 5.3-5.6, 6.1-6.2.
The TEF is an optional hypothesis, NOT a board identification. It only models
presence and the power-on status, never accepts a patch or claims tune success.
"""
from collections import deque


class Unsupported(RuntimeError):
    """A peripheral precondition failed; stop rather than invent a result."""


class TefBoot:
    def __init__(self, address=0x64):
        if address not in (0x64, 0x65):
            raise ValueError('TEF668x address strap')
        self.address = address
        self.power(0)

    def power(self, tick):
        # tick=None disconnects. 16M visits/s; 5ms conservative settling fixture.
        self.ready = None if tick is None else tick + 80000
        self.request = bytearray()
        self.read_at = None

    def select(self, address, read, tick):
        if address != self.address or self.ready is None or tick < self.ready:
            return False
        if read:
            if self.read_at is None or tick < self.read_at:
                raise Unsupported('TEF read without supported query or before 50 us setup')
            self.read_at = None
        else:
            self.request.clear()
            self.read_at = None
        return True

    def write(self, byte, tick):
        self.request.append(byte)
        if not bytes.fromhex('408001').startswith(self.request):
            raise Unsupported('unmodeled TEF command: ' + self.request.hex())
        if len(self.request) == 3:
            self.read_at = tick + 800
        return True

    def read(self, index):
        if index >= 2:
            raise Unsupported('TEF read beyond operation status')
        return 0  # APPL_Get_Operation_Status: boot, 16-bit big endian


class Bu32107:
    """ROHM Rev.001 p.60 bus subset. Shadow of writes, NOT an audio engine.

    Model an externally powered, reset-released device. Never supply default
    read data for unknown registers. Select read pointer via D000 first.
    """
    address = 0x40

    def __init__(self):
        self.registers = {}
        self.transactions = deque(maxlen=128)
        self.pointer = None
        self.pending = None
        self.count = 0

    def select(self, address, read, tick):
        if address != self.address:
            return False
        if read and self.pointer is None:
            raise Unsupported('DSP read without D000 selector')
        self.pending = None if read else bytearray()
        return True

    def write(self, byte, tick):
        group = self.pending
        if len(group) >= 1026:
            raise Unsupported('DSP transaction exceeds bench bound')
        group.append(byte)
        if len(group) <= 2:
            return True
        start = int.from_bytes(group[:2], 'big')
        if start == 0xd000:
            if len(group) > 4:
                raise Unsupported('DSP D000 selector too long')
            if len(group) == 4:
                self.pointer = int.from_bytes(group[2:], 'big')
            return True
        pos = start + len(group) - 3
        if pos >= 0x10000 or pos == 0xd000:
            raise Unsupported('invalid DSP increment')
        self.registers[pos] = byte
        self.count += 1
        return True

    def status(self):
        # Rev.001 p.93: codes 0x01..3f are prohibited, not positive gain.
        levels = {}
        for offset, name in enumerate(('FL', 'FR', 'RL', 'RR', 'SL', 'SR')):
            code = self.registers.get(0x0900 + offset)
            if code is not None:
                levels[name] = ('mute' if not code else 'reserved' if code < 64
                                else (64 - code) / 2)
        return dict(writes=self.count, levels=levels, transactions=list(self.transactions)[-10:])

    def finish(self, tick):
        if self.pending is not None:
            self.transactions.append([tick, self.pending.hex()])
            if self.pending[:2] == b'\xd0\x00' and len(self.pending) != 4:
                raise Unsupported('incomplete D000 selector')
            self.pending = None

    def read(self, index):
        addr = self.pointer + index
        if addr not in self.registers:
            raise Unsupported(f'DSP unknown read at {addr:#x}')
        return self.registers[addr]


class WireBus:
    """Single open-drain master, optional slave. Changes SDA only with SCL low.

    Pre-configuration GPIO writes remain tentative latch observations. In the
    absence of a bootloader pin capture they cannot select a physical device.
    """
    SCL, SDA = 0x40, 0x80

    def __init__(self, device=None):
        self.device = device
        self.dsp = None
        self.selected = None
        self.master = 0xc0
        self.pull_low = False
        self.active = False
        self.history = deque(maxlen=256)
        self.events = deque(maxlen=128)
        self.configured = False
        self.external = 0xc0
        self.eligible = False

    @property
    def transfers(self):
        return list(self.history)

    @property
    def port(self):
        return self.master & self.external & (0x40 if self.pull_low else 0xc0)

    def update(self, address, value, tick):
        if address == 0x48000418:
            master = (self.master & ~(value >> 16)) | value
        elif address == 0x48000428:
            master = self.master & ~value
        elif address == 0x48000414:
            master = value
        else:
            return
        old = self.port
        self.master = master & 0xc0
        self.edge(old, tick)

    def inputs(self, levels, tick):
        old = self.port
        self.external = levels & 0xc0
        self.edge(old, tick)

    def edge(self, old, tick):
        new = self.port
        if old == new:
            return
        if old & new & self.SCL:
            if self.selected is not None and self.selected is self.dsp:
                self.dsp.finish(tick)
            self.selected = None
            if new & self.SDA:
                if self.active:
                    self.events.append([tick, 'STOP'])
                self.active = self.pull_low = False
            else:
                self.events.append([tick, 'Sr' if self.active else 'START'])
                self.active = True
                self.eligible = self.configured
                self.phase = 'address'
                self.bits = self.byte = self.index = 0
                self.reading = self.ack = False
            return
        if not self.active:
            return
        self.eligible &= self.configured
        if new & self.SCL and not old & self.SCL:
            if self.bits < 8:
                self.byte = (self.byte << 1) | int(bool(new & self.SDA))
            else:
                self.ack = not bool(new & self.SDA)
                self.history.append(dict(tick=tick, byte=hex(self.byte), ninth=int(not self.ack),
                                         type=self.phase if self.eligible else 'pre-config latch only'))
            self.bits += 1
        elif old & self.SCL and not new & self.SCL:
            self.falling(tick)

    def falling(self, tick):
        self.pull_low = False
        if self.bits == 8:
            if self.eligible:
                if self.phase == 'address':
                    self.reading = bool(self.byte & 1)
                    for node in (self.device, self.dsp):
                        if node and node.select(self.byte >> 1, self.reading, tick):
                            self.selected = node
                            self.pull_low = True
                            break
                elif self.phase == 'write' and self.selected:
                    self.pull_low = self.selected.write(self.byte, tick)
            self.slave_ack = self.pull_low
            return
        if self.bits == 9:
            if not self.ack or (self.phase != 'read' and not self.slave_ack):
                self.phase = 'ignored'
            elif self.phase == 'address':
                self.phase = 'read' if self.reading else 'write'
            elif self.phase == 'read':
                self.index += 1
            self.bits = self.byte = 0
        if self.phase == 'read':
            if self.bits == 0:
                self.out = self.selected.read(self.index)
            self.pull_low = not bool(self.out & (0x80 >> self.bits))
