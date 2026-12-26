"""Isolated QF05 application experiment. No host serial, MMIO, ROM patches or passthrough."""
import argparse
import collections
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import time
import zipfile

DEV = Path(__file__).resolve().parents[1]
LOCAL = DEV / 'Local'
sys.path.insert(0, str(LOCAL / 'py'))
import capstone
import unicorn as uc
from unicorn import arm_const as arm

FLASH = 0x08003800
SRAM = 0x20000000
EXPECTED = 'bd013e4465d1188c2e8a13ed9ad14e850f0b5be88f5976c9ce58a3eefaaf14b0'
SOURCE = DEV.parent / 'ROCO_K706_Backup_V3' / 'Original_Firmware' / 'MCU'
if not SOURCE.is_dir() and (LOCAL / 'raw-subset' / 'Original_Firmware' / 'MCU').is_dir():
    SOURCE = LOCAL / 'raw-subset' / 'Original_Firmware' / 'MCU'    # portable bundle (Scripts/k706_bundle.py)


V08 = '16deac63f4c558c565f9ffae8e6a7cbc9539c35a58b8acbf5fb4d006dc7284b5'


def firmware(profile='roco'):
    if profile == 'caros':
        path = os.environ.get('K706_QF05_V08')
        if not path:
            raise ValueError('Select the local V08 payload via K706_QF05_V08')
        binary = Path(path).read_bytes()
        if hashlib.sha256(binary).hexdigest() != V08:
            raise ValueError('Not the pinned QF05.V08.22 payload')
        return binary
    if profile != 'roco':
        raise ValueError('unknown MCU profile')
    directory = Path(os.environ.get('K706_QF05_V02_DIR', SOURCE))
    files = list(directory.glob('*QF05.V02.13.20251124.004121.zip'))
    if len(files) != 1:
        raise ValueError('Expected the single V3 QF05 archive')
    with zipfile.ZipFile(files[0]) as outer:
        with zipfile.ZipFile(io.BytesIO(outer.read(outer.namelist()[0]))) as inner:
            binary = inner.read('QF05.V02.13.20251124.004121/mcu.bin')
    if hashlib.sha256(binary).hexdigest() != EXPECTED:
        raise ValueError('Not the pinned original payload')
    return binary


def analyze(binary):
    table = struct.unpack_from('<46I', binary)
    if not all(not v or (v & 1 and FLASH <= v < FLASH + len(binary)) for v in table[1:]):
        raise ValueError('Not a matching vector map')
    # Keil-style scatter table: position established by startup code at 0x080038c0.
    location = 0xf4
    start, stop = [location + v for v in struct.unpack_from('<II', binary, location)]
    regions = list(struct.iter_unpack('<IIII', binary[start:stop]))
    maps = []
    for base in range(0x08000000, (table[1] & ~0x3ff) + 1, 0x400):
        literal = (table[1] & ~1) - base
        if binary[literal:literal + 6] == bytes.fromhex('0e4880f30888'):
            maps.append(hex(base))
    return dict(bytes=len(binary), sha256=hashlib.sha256(binary).hexdigest(), sp=hex(table[0]), reset=hex(table[1]),
                vectors=[hex(x) for x in table], scatter=regions, candidate_maps=maps)


def expand(source, length):
    """Independent model of the literal/zero/backreference decoder at 0x08003d7c."""
    stream = iter(source)
    out = bytearray()
    while len(out) < length:
        token = next(stream)
        literals = (token & 7) or next(stream)
        run = (token >> 4) or next(stream)
        for _ in range(literals - 1):
            out.append(next(stream))
        if token & 8:
            offset = next(stream)
            if not 0 < offset <= len(out):
                raise ValueError('invalid backreference')
            for _ in range(run + 2):
                out.append(out[-offset])
        else:
            out.extend(bytes(run))
    if len(out) != length:
        raise ValueError('bad scatter length')
    return bytes(out)


class TwoWire:
    """PB6=SCL and PB7=SDA hypothesis. Passive, pulled-up; no slave responds."""
    def __init__(self):
        self.port = 0xc0
        self.bits = None
        self.transfers = []

    def update(self, address, value, tick):
        old = self.port
        if address == 0x48000418:
            self.port = (self.port | (value & 0xffff)) & ~(value >> 16)
        elif address == 0x48000428:
            self.port &= ~(value & 0xffff)
        else:
            return
        if self.port & old & 0x40:
            if old & ~self.port & 0x80:
                self.bits = []
            elif self.port & ~old & 0x80:
                self.bits = None
        if self.bits is not None and self.port & ~old & 0x40:
            self.bits.append(int(bool(self.port & 0x80)))
            if len(self.bits) == 9:
                octet = int(''.join(str(bit) for bit in self.bits[:8]), 2)
                self.transfers.append({'tick': tick, 'byte': hex(octet), 'ninth': self.bits[8],
                                       'type': 'pulled-up candidate, no slave'})
                self.bits.clear()


class Board:
    def __init__(self, mode, *, profile='roco'):
        self.profile = profile
        self.wires = TwoWire()
        self.experiment = mode
        self.calibrate = 0
        self.adc_ready = 0
        if mode in ('passive', 'adc'):
            mode = 'nvm'
        self.mode = 'lab' if mode in ('blank', 'nvm') else mode
        self.data = firmware(profile)
        self.index = analyze(self.data)
        self.sp, self.reset = struct.unpack_from('<II', self.data)
        self.uc = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_MCLASS)
        self.uc.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_M0)
        self.decoder = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)
        self.events = []
        self.instructions = 0
        self.executed = collections.Counter()
        self.end = 'budget'
        self.breadcrumbs = collections.deque(maxlen=32)
        self.unknown = []
        self.insn_log = []
        self.bus_state = {}
        self.stable = collections.Counter()
        self.breakpoints = set()
        self.sram_written = set()
        # Map only within this guest. Poison initial SRAM to prove clearing and copying.
        self.uc.mem_map(FLASH & ~4095, 0xc000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.uc.mem_write(FLASH, self.data)
        self.uc.mem_map(SRAM, 8192, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.uc.mem_write(SRAM, b'\xa5' * 8192)
        if mode != 'strict':
            # Hypothesis only: supply the application's vector words at address zero.
            self.uc.mem_map(0, 4096, uc.UC_PROT_READ)
            self.uc.mem_write(0, self.data[:184])
        self.page_status = 0
        self.target_page = 0
        self.control = 128
        self.init_seen = False
        self.finish_at = 0
        self.saved_bytes = 0
        if mode in ('blank', 'nvm'):
            self.uc.mem_map(0x0800f000, 4096, uc.UC_PROT_READ | (uc.UC_PROT_WRITE if mode == 'nvm' else 0))
            self.uc.mem_write(0x0800f000, b'\xff' * 4096)
        self.configure()
        self.uc.reg_write(arm.UC_ARM_REG_MSP, self.sp)
        self.uc.reg_write(arm.UC_ARM_REG_SP, self.sp)
        self.uc.reg_write(arm.UC_ARM_REG_XPSR, 1 << 24)
        self.uc.hook_add(uc.UC_HOOK_MEM_INVALID, self.invalid)
        self.uc.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.memory)
        self.uc.hook_add(uc.UC_HOOK_CODE, self.step)
        self.uc.hook_add(uc.UC_HOOK_INTR, self.interrupt)

    def configure(self):
        if self.mode == 'lab':
            self.uc.mem_map(0x1ffff000, 0x1000, uc.UC_PROT_READ)
            self.uc.mem_write(0x1ffff7e8, b'SIL-TEST-001')  # no real device ID
            for page in (0x40021000, 0x40010000, 0x40022000, 0x48000000, 0x48001000,
                         0x40013000, 0x40004000, 0x40005000, 0x40012000, 0x40014000,
                         0x40000000, 0x40001000, 0x40002000, 0x40003000, 0x40020000,
                         0x40007000, 0x40015000, 0xe000e000):
                self.uc.mem_map(page, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)

    def pc(self):
        return self.uc.reg_read(arm.UC_ARM_REG_PC)

    def interrupt(self, cpu, number, user):
        self.end = 'unsupported-exception-' + str(number)
        cpu.emu_stop()

    def invalid(self, cpu, access, addr, size, value, user):
        self.unknown.append([self.instructions, hex(self.pc()), access, hex(addr), size, hex(value)])
        self.end = 'unmapped-or-protected'
        return False

    def memory(self, cpu, access, addr, size, value, user):
        write = access == uc.UC_MEM_WRITE
        if SRAM <= addr < SRAM + 8192:
            if write:
                self.sram_written.update(range(addr, addr + size))
            return
        if FLASH <= addr and addr + size <= FLASH + len(self.data) and not write:
            return
        if self.mode != 'strict' and 0 <= addr and addr + size <= 184 and not write:
            self.events.append([self.instructions, hex(self.pc()), 'R', hex(addr), size,
                                hex(int.from_bytes(cpu.mem_read(addr, size), 'little')), 'alias hypothesis'])
            return
        if self.experiment == 'blank' and 0x0800f000 <= addr and addr + size <= 0x08010000 and not write:
            self.events.append([self.instructions, hex(self.pc()), 'R', hex(addr), size, None,
                                'erased virtual page; not captured flash'])
            return
        if self.virtual_page(cpu, addr, size, value, write):
            return
        self.peripheral(cpu, addr, size, value, write)

    def virtual_page(self, cpu, addr, size, value, write):
        """NVM experiment, purely volatile guest storage. Stop on unsupported operations."""
        if self.experiment not in ('nvm', 'passive', 'adc'):
            return False
        if 0x0800f000 <= addr and addr + size <= 0x08010000:
            if write:
                previous = int.from_bytes(cpu.mem_read(addr, size), 'little')
                if not (self.control & 1) or size not in (2, 4) or previous & value != value:
                    return False
                self.finish_at = self.instructions + 4
                self.saved_bytes += size
            self.events.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                                hex(addr), size, None, 'synthetic guest NVM only'])
            return True
        if addr not in (0x40022004, 0x4002200c, 0x40022010, 0x40022014) or size != 4:
            return False
        if addr == 0x40022010:
            if write:
                if self.control & 128:
                    return False
                if value & 64:
                    if not (value & 2) or self.target_page not in (0x0800f800, 0x0800fc00):
                        return False
                    cpu.mem_write(self.target_page, bytes([255]) * 1024)
                    self.finish_at = self.instructions + 50
                self.control = value & ~64
            value = self.control
        elif addr == 0x4002200c:
            if write:
                self.page_status &= ~value
            else:
                if 0 < self.finish_at <= self.instructions:
                    self.finish_at = 0
                    self.page_status |= 32
                value = self.page_status | int(self.finish_at > self.instructions)
        elif addr == 0x40022014 and write:
            self.target_page = value
        elif addr == 0x40022004 and write:
            # Model this specific initialization sequence only; values never leave the VM.
            location = 0x5cd4 if self.profile == 'caros' else 0x5cd8
            pattern = struct.unpack_from('<II', self.data, location - 0x3800)
            if not self.init_seen and value == pattern[0]:
                self.init_seen = True
            elif self.init_seen and value == pattern[1]:
                self.control &= ~128
                self.init_seen = False
            else:
                return False
            value = 0
        else:
            return False
        if not write:
            cpu.mem_write(addr, int(value).to_bytes(4, 'little'))
        self.events.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                            hex(addr), size, None, 'guest NVM controller hypothesis'])
        return True

    def peripheral(self, cpu, addr, size, value, write):
        if self.experiment == 'adc' and 0x40012400 <= addr < 0x40012500 and size == 4:
            offset = addr - 0x40012400
            # An enable is not an ADC measurement. There is no sample fixture yet.
            enabled = self.bus_state.get(0x40021018, 0) & 0x200
            if enabled and offset in (0, 4, 8, 12, 16, 20, 32, 40):
                if self.calibrate and self.instructions >= self.calibrate:
                    self.calibrate = 0
                    self.bus_state[0x40012408] &= ~(1 << 31)
                if self.adc_ready and self.instructions >= self.adc_ready:
                    self.bus_state[0x40012400] = self.bus_state.get(0x40012400, 0) | 1
                    self.adc_ready = 0
                if write:
                    if offset == 0:
                        self.bus_state[addr] = self.bus_state.get(addr, 0) & ~value
                    elif offset == 8:
                        self.bus_state[addr] = value
                        if value & 0x80000000 and not (value & 1):
                            self.calibrate = self.instructions + 24
                        if value & 1 and not self.calibrate:
                            self.adc_ready = self.instructions + 12
                    else:
                        self.bus_state[addr] = value
                else:
                    value = self.bus_state.get(addr, 0)
                    cpu.mem_write(addr, value.to_bytes(4, 'little'))
                self.events.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                                    hex(addr), size, hex(value), 'ADC clocked config only'])
                return
        if self.mode == 'lab' and 0x1ffff7e8 <= addr and addr + size <= 0x1ffff7f4 and not write:
            self.events.append([self.instructions, hex(self.pc()), 'R', hex(addr), size, None, 'synthetic ID'])
            return
        if self.mode == 'lab':
            if write:
                self.wires.update(addr, value, self.instructions)
            if (self.experiment in ('passive', 'adc') and not write and addr == 0x48000410
                    and self.pc() == 0x0800604a and size == 2):
                cpu.mem_write(addr, self.wires.port.to_bytes(2, 'little'))
                self.events.append([self.instructions, hex(self.pc()), 'R', hex(addr), size,
                                    hex(self.wires.port), 'PB open-drain passive line'])
                return
            kind = None
            # Only explicit windows. Unknown cells below are fatal, not read-as-zero.
            reg = addr & ~3
            if reg - 0x40021000 in (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52):
                kind = 'RCC-like latch'
            elif reg == 0x40010000:
                kind = 'remap latch'
            elif reg == 0x40022000:
                kind = 'flash wait-state latch'
            elif 0x48000000 <= reg < 0x48001800 and (reg & 1023) in (0, 4, 8, 12, 20, 24, 32, 36, 40):
                kind = 'GPIO configuration latch'
            elif 0x40000400 <= reg < 0x40000450:
                kind = 'TIM3-like configuration latch'
            elif reg == 0x40015804:
                kind = 'debug freeze candidate latch'
            elif reg - 0x40007000 in (0, 4):
                kind = 'power control latch'
            elif reg in (0xe000e100, 0xe000e180, 0xe000e280) or 0xe000e400 <= reg < 0xe000e420:
                kind = 'NVIC configuration latch; no IRQ injection'
            if kind is not None and size in (1, 2, 4) and addr + size <= reg + 4:
                old = self.bus_state.get(reg, 0)
                if not write and reg == 0x40021000:
                    # Candidate CR. Ready follows an enabled oscillator after two reads.
                    # A PLL also needs a ready input. Never set a blanket mask.
                    for bit in (0, 16, 24):
                        active = bool(old & (1 << bit))
                        if bit == 24:
                            active = active and bool(old & 0x20002)
                        self.stable[bit] = self.stable[bit] + 1 if active else 0
                        old &= ~(2 << bit)
                        if self.stable[bit] >= 2:
                            old |= 2 << bit
                    self.bus_state[reg] = old
                    kind = 'RCC oscillator hypothesis'
                if not write and reg == 0x40021004:
                    source = old & 3
                    ready_mask = [2, 1 << 17, 1 << 25, 0][source]
                    if ready_mask & self.bus_state.get(0x40021000, 0):
                        old = (old & ~12) | source << 2
                        self.bus_state[reg] = old
                    kind = 'RCC clock mux hypothesis'
                shift = (addr - reg) * 8
                mask = (1 << (8 * size)) - 1
                if write:
                    new = (old & ~(mask << shift)) | ((value & mask) << shift)
                    self.bus_state[reg] = new
                else:
                    value = (old >> shift) & mask
                    cpu.mem_write(addr, value.to_bytes(size, 'little'))
                self.events.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                                    hex(addr), size, hex(value), kind])
                return
        self.unknown.append([self.instructions, hex(self.pc()), 'W' if write else 'R',
                             hex(addr), size, hex(value)])
        self.end = 'unsupported'
        cpu.emu_stop()

    def step(self, cpu, addr, size, user):
        if addr in self.breakpoints:
            self.end = 'breakpoint'
            cpu.emu_stop()
            return
        if not (FLASH <= addr and addr + size <= FLASH + len(self.data)):
            self.end = 'outside application'
            cpu.emu_stop()
            return
        self.instructions += 1
        self.executed[addr] += 1
        self.breadcrumbs.append(hex(addr))
        if self.executed[addr] == 1:
            insn = next(self.decoder.disasm(bytes(cpu.mem_read(addr, size)), addr), None)
            self.insn_log.append([self.instructions, hex(addr), insn.mnemonic + ' ' + insn.op_str if insn else '?'])

    def run(self, steps=30000):
        try:
            self.uc.emu_start(self.reset, 0, timeout=45000000, count=steps)
        except uc.UcError as exc:
            if not self.unknown:
                self.end = 'engine: ' + str(exc)
        if self.end == 'budget' and self.instructions < steps:
            self.end = 'timeout or early return'
        registers = {name: hex(self.uc.reg_read(getattr(arm, 'UC_ARM_REG_' + name)))
                     for name in [*(f'R{i}' for i in range(13)), 'SP', 'LR', 'PC', 'XPSR']}
        results = []
        for origin, destination, length, routine in self.index['scatter']:
            ref = expand(self.data[origin - FLASH:], length) if routine == 0x08003d7c else bytes(length)
            actual = bytes(self.uc.mem_read(destination, length))
            results.append(dict(at=hex(destination), size=length,
                                touched=sum(i in self.sram_written for i in range(destination, destination + length)),
                                equal=sum(a == b for a, b in zip(actual, ref))))
        return dict(test='T-MCU', target='A / Unicorn M0 candidate', version=uc.__version__,
                    kernel=None, software='QF05 V02.13', fidelity=self.experiment,
                    limitations='No proven die, bootloader, full IRQ model or cycle timing',
                    binary=self.index, patches=0, executed=self.instructions,
                    virtual_nvm_bytes=self.saved_bytes, wire_octets=self.wires.transfers,
                    relocated_vectors=bytes(self.uc.mem_read(SRAM, 192)) == self.data[:192],
                    stop=self.end, registers=registers, data_check=results, events=self.events,
                    unsupported=self.unknown, recent=list(self.breadcrumbs), unique=len(self.executed),
                    hot=[(hex(a), n) for a, n in self.executed.most_common(10)],
                    first_visits=self.insn_log, source_sha=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def experiment(mode, steps, breaks):
    board = Board(mode)
    board.breakpoints.update(breaks)
    result = board.run(steps)
    stem = 'mcu/' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + str(os.getpid()) + '-' + mode
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(stem + '/trace.json', json.dumps(result, indent=1))
        log.writestr(stem + '/sram.bin', bytes(board.uc.mem_read(SRAM, 8192)))
    print(stem, 'instructions', result['executed'], 'unique', result['unique'], 'stop', result['stop'])
    print('data_check', result['data_check'], 'last events', result['events'][-3:])
    print('unsupported', result['unsupported'][-2:], 'pc', result['registers']['PC'])
    print('hot', result['hot'][:3], 'tail', result['first_visits'][-6:])


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['strict', 'alias', 'lab', 'blank', 'nvm', 'passive', 'adc'])
    p.add_argument('--steps', type=int, default=30000)
    p.add_argument('--halt', action='append', type=lambda s: int(s, 0), default=[])
    args = p.parse_args()
    experiment(args.mode, min(max(1, args.steps), 6000000), args.halt)
