"""Exercise the isolated AON APB QEMU device. No disk, no guest firmware."""
import argparse
import json
import socket
import subprocess
from pathlib import Path

MASKS = {
    0x000: 0x001bdafd, 0x004: 0x001e1f7f, 0x008: 0xffc3ff8f,
    0x018: 0x0003ffff, 0x138: 0x0007ff00, 0x13c: 0x0004c3ff,
    0x14c: 0x00000001,
}
BASE = 0x327d0000
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--ts0', action='store_true', help='Check APCPUTS0 and AON in the TS0 build')
parser.add_argument('--ap-apb', action='store_true', help='Include AP APB EB/RST and UART tests')
parser.add_argument('--i2c0', action='store_true', help='I2C0 virtual-clock suite with RAM-only EEPROM')
parser.add_argument('--tmr2', action='store_true', help='Use the R4P0 build; alone for timer QTest')
parser.add_argument('--efuse', action='store_true',
                    help='Use SC2730 build; run alone for virtual-clock eFuse and timer tests')
parser.add_argument('--aon-id', choices=['on', 'off'],
                    help='Exercise read-only AON ID registers and disabled control')
parser.add_argument('--pin-trace', action='store_true',
                    help='Observe V3 pin writes only, no electrical behavior or readback')
parser.add_argument('--pwr-prot', choices=['on', 'off'],
                    help='Select SC2730 power write handshake build (off: storage control)')
parser.add_argument('--aon-freq', choices=['off', 'ctrl', 'pair'],
                    help='AON frequency control: disabled, control only or with LP selector')
parser.add_argument('--master-busy', type=int, choices=range(64), default=0, metavar='0..63',
                    help='Fixed six-bit MASTER_BUSY lab input, not a hardware observation')
parser.add_argument('--cluster-lpc', choices=['off', 'atb', 'all'],
                    help='Use cluster LPC build with no registers, ATB only or all four')
parser.add_argument('--lp-num', type=int, default=0, metavar='0..65535',
                    help='Synthetic 16-bit cluster LP_NUM reset field')
parser.add_argument('--debug-lpc', choices=['off', 'power', 'group'],
                    help='Disable, enable DEBUG_PWR alone or include the next three controls')
parser.add_argument('--top-mtx', choices=['off', 'on'],
                    help='APCPU TOP matrix register or disabled control')
parser.add_argument('--mtx-num', type=int, default=0, metavar='0..65535',
                    help='Independent synthetic reset value for matrix LP_NUM')
parser.add_argument('--aon-matrix', choices=['off', 'm0', 'all'],
                    help='AON matrix: disabled control, M0 alone or all 18 ports')
parser.add_argument('--aon-num', type=int, default=0, metavar='0..65535',
                    help='Independent synthetic AON matrix LP_NUM reset input')
options = parser.parse_args()
if options.aon_matrix and options.top_mtx != 'on':
    parser.error('--aon-matrix requires --top-mtx on')
if not 0 <= options.aon_num <= 65535:
    parser.error('--aon-num must fit in 16 bits')
if options.aon_num and options.aon_matrix not in ('m0', 'all'):
    parser.error('--aon-num requires an enabled AON matrix')
if options.top_mtx and options.debug_lpc != 'group':
    parser.error('--top-mtx requires --debug-lpc group')
if not 0 <= options.mtx_num <= 65535:
    parser.error('--mtx-num must fit in 16 bits')
if options.mtx_num and options.top_mtx != 'on':
    parser.error('--mtx-num requires --top-mtx on')
if options.debug_lpc and options.cluster_lpc != 'all':
    parser.error('--debug-lpc requires --cluster-lpc all')
lpc_targets = [0x28c, 0x290, 0x294, 0x320, 0x284, 0x288, 0x298, 0x324]
lpc_count = {None: 0, 'off': 0, 'atb': 1, 'all': 4}[options.cluster_lpc]
lpc_count += {None: 0, 'off': 0, 'power': 1, 'group': 4}[options.debug_lpc]
if options.cluster_lpc and options.aon_freq != 'pair':
    parser.error('--cluster-lpc requires --aon-freq pair')
if not 0 <= options.lp_num <= 65535:
    parser.error('--lp-num must be a 16-bit unsigned integer')
if options.lp_num and options.cluster_lpc not in ('atb', 'all'):
    parser.error('--lp-num requires active cluster LPC registers')
if options.aon_freq and options.pwr_prot != 'on':
    parser.error('--aon-freq requires --pwr-prot on')
if options.master_busy and options.aon_freq not in ('ctrl', 'pair'):
    parser.error('--master-busy requires an active frequency model')
if options.pwr_prot and not options.aon_id:
    parser.error('--pwr-prot requires --aon-id on or off')
if options.pin_trace and options.aon_id != 'on':
    parser.error('--pin-trace requires an enabled AON ID fixture')
if options.pin_trace and (options.ts0 or options.ap_apb or options.i2c0):
    parser.error('Run pin trace tests separately')
if options.aon_id:
    options.efuse = True
if options.efuse:
    options.tmr2 = True
if options.ap_apb:
    options.ts0 = True
if not __debug__ or list(Path('.').glob('*/vm.pid')):
    raise SystemExit('Use assertions and an idle lab')
import os
server = socket.socket(socket.AF_UNIX)
address = f'aon-check-{os.getpid()}'
server.bind('\0' + address)
server.listen(1)
server.settimeout(3)
args = ['timeout','-k','1','15','aon-apb/qemu-aon',
        '-machine','k706,el3=off,aon-gates=on','-smp','1','-cpu','cortex-a55',
        '-accel','tcg','-m','1024','-nodefaults','-display','none','-nic','none',
        '-S','-qmp','stdio','-qtest',f'unix:{address},abstract=on',
        '-qtest-log','/dev/null','-d','guest_errors']
if options.ts0:
    args[args.index('aon-apb/qemu-aon')] = 'ts0/qemu-ts0'
    args[args.index('-machine') + 1] += ',apcputs0=on'
if options.ap_apb:
    args[args.index('ts0/qemu-ts0')] = 'ap-apb/qemu-ap'
    args[args.index('-machine') + 1] += ',ap-apb=on'
if options.i2c0:
    if options.ts0 or options.ap_apb:
        parser.error('I2C0 QTest needs its own virtual clock. Run other tests separately.')
    args[args.index('aon-apb/qemu-aon')] = 'i2c0/qemu-i2c0'
    args[args.index('-machine') + 1] += ',ap-apb=on,i2c0=on'
    args[args.index('tcg')] = 'qtest'
    args.extend(['-device', 'at24c-eeprom,bus=k706-i2c0,address=0x50,rom-size=256'])
timer_clock = options.tmr2 and not (options.ts0 or options.i2c0)
if options.tmr2:
    args[4] = 'tmr2/qemu-tmr2'
    args[args.index('-machine') + 1] += ',aon-tmr2=on'
    if timer_clock:
        args[args.index('tcg')] = 'qtest'
if options.efuse:
    args[4] = 'efuse/qemu-efuse'
    args[args.index('-machine') + 1] += ',pmic-reset=on'
    args.extend(['-global', 'sprd-adi.efs-lab=on'])
if options.aon_id:
    args[4] = 'pinlab/qemu-pinlab'
    id_values = {0xe0: 0x11223344, 0xe4: 0x55667788, 0xf8: 0xaabbccdd}
    if options.aon_id == 'on':
        args.extend(['-global', 'k706-aon-gates.id-lab=on'])
    for field, number in zip(('low', 'high', 'version'), id_values.values()):
        args.extend(['-global', f'k706-aon-gates.id-{field}={number:#x}'])
if options.pin_trace:
    args[args.index('-machine') + 1] += ',pin-trace=on'
    args[args.index('guest_errors')] = 'guest_errors,unimp'
if options.pwr_prot:
    args[4] = 'wrprot/qemu-wrprot'
    if options.pwr_prot == 'on':
        args.extend(['-global', 'sprd-adi.pwr-prot-lab=on'])
if options.aon_freq:
    args[4] = 'aonfreq/qemu-aonfreq'
if options.cluster_lpc:
    args[4] = 'clusterlpc/qemu-clusterlpc'
if options.debug_lpc:
    args[4] = 'debuglpc/qemu-debuglpc'
if options.top_mtx:
    args[4] = 'topmtx/qemu-topmtx'
if options.aon_matrix:
    args[4] = 'aonmtx/qemu-aonmtx'
if options.aon_matrix in ('m0', 'all'):
    args.extend(['-global', 'k706-aon-gates.aon-m0-lab=on',
                 '-global', f'k706-aon-gates.aon-matrix-num={options.aon_num}'])
    if options.aon_matrix == 'all':
        args.extend(['-global', 'k706-aon-gates.aon-matrix-lab=on'])
if options.top_mtx == 'on':
    args.extend(['-global', 'k706-aon-gates.top-mtx-lab=on',
                 '-global', f'k706-aon-gates.top-mtx-num={options.mtx_num}'])
if options.debug_lpc in ('power', 'group'):
    args.extend(['-global', 'k706-aon-gates.debug-pwr-lab=on'])
    if options.debug_lpc == 'group':
        args.extend(['-global', 'k706-aon-gates.debug-group-lab=on'])
if options.cluster_lpc in ('atb', 'all'):
    args.extend(['-global', 'k706-aon-gates.atb-lab=on',
                 '-global', f'k706-aon-gates.lpc-initial-num={options.lp_num}'])
    if options.cluster_lpc == 'all':
        args.extend(['-global', 'k706-aon-gates.cluster-lab=on'])
if options.aon_freq in ('ctrl', 'pair'):
    args.extend(['-global', 'k706-aon-gates.freq-lab=on',
                 '-global', f'k706-aon-gates.master-busy-lab={options.master_busy}'])
    if options.aon_freq == 'pair':
        args.extend(['-global', 'k706-aon-gates.lp-sel-lab=on'])
proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
try:
    client, _ = server.accept()
    client.settimeout(4)
except TimeoutError:
    proc.terminate()
    print(proc.communicate(timeout=4)[1])
    raise
server.close()
stream = client.makefile('rb')

def qmp(cmd, **params):
    proc.stdin.write((json.dumps({'execute':cmd, 'arguments':params})+'\n').encode())
    proc.stdin.flush()
    for line in proc.stdout:
        result = json.loads(line)
        if 'error' in result:
            raise RuntimeError(result)
        if 'return' in result:
            return result['return']
    raise RuntimeError('Missing QMP response')

def access(offset, value=None):
    address = BASE + offset
    line = f'readl {address:#x}' if value is None else f'writel {address:#x} {value:#x}'
    client.sendall((line+'\n').encode())
    reply = stream.readline().split()
    assert reply and reply[0]==b'OK', (line, reply)
    if value is None:
        return int(reply[1], 0)


def test_aon_matrix():
    target = 0x388
    initial = options.aon_num << 1
    if options.aon_matrix == 'off':
        access(target, 1)
        assert access(target) == 0
        return
    offsets = list(range(0x384, 0x3cc, 4))
    active = offsets if options.aon_matrix == 'all' else [target]
    assert access(target) == initial
    access(target, access(target) | 1)
    assert access(target) == (initial | 1)
    for bit in range(17):
        access(target, 1 << bit)
        assert access(target) == (1 << bit)
    access(target, 0x1ffff)
    for bit in range(17, 32):
        access(target, (1 << bit) | 1)
        assert access(target) == 0x1ffff
    for alias in [0x1388, 0x2388]:
        access(alias, 1)
        assert access(alias) == 0
    assert access(target) == 0x1ffff
    for offset in offsets:
        if offset not in active:
            assert access(offset) == 0
            continue
        if offset != target:
            assert access(offset) == initial
        access(offset, (offset << 1) | 1)
    for offset in active:
        assert access(offset) == ((offset << 1) | 1)
    assert access(0x300) == 0x1ffffff
    assert access(0x380) == access(0x3cc) == 0


def test_top_mtx():
    reg = 0x300
    initial = options.mtx_num << 9
    assert access(reg) == initial
    if options.top_mtx == 'off':
        access(reg, 1)
        assert access(reg) == 0
        return
    previous = [access(addr) for addr in lpc_targets]
    access(reg, access(reg) | 0x1ff)
    assert access(reg) == (initial | 0x1ff)
    for bit in range(25):
        access(reg, 1 << bit)
        assert access(reg) == (1 << bit)
    for value in [0, 0x1ff, 0x200, 0x1fffe00, 0x1ffffff]:
        access(reg, value)
        assert access(reg) == value
    for bit in range(25, 32):
        access(reg, (1 << bit) | 1)
        assert access(reg) == 0x1ffffff
    for alias in [0x1300, 0x2300]:
        access(alias, 1)
        assert access(alias) == 0
    assert access(reg) == 0x1ffffff
    if options.aon_matrix:
        test_aon_matrix()
    else:
        assert access(0x388) == 0
    assert previous == [access(addr) for addr in lpc_targets]
    qmp('system_reset')
    assert access(reg) == initial
    if options.aon_matrix in ('m0', 'all'):
        reset_ports = [0x388] if options.aon_matrix == 'm0' else range(0x384, 0x3cc, 4)
        for offset in reset_ports:
            assert access(offset) == options.aon_num << 1


def test_cluster_lpc():
    offsets = lpc_targets
    count = lpc_count
    active = offsets[:count]
    initial = options.lp_num << 1
    for target in offsets[count:]:
        access(target, 1)
        assert access(target) == 0
    for target in active:
        assert access(target) == initial
        access(target, access(target) | 1)
        assert access(target) == initial | 1
        access(target, initial)
        assert access(target) == initial
        for value in [0, 1, 2, 0x10000, 0x1fffe, 0x1ffff]:
            access(target, value)
            assert access(target) == value
        access(target, 0x20000)
        access(target, 0x80000001)
        access(target + 0x1000, 1)
        access(target + 0x2000, 1)
        assert access(target + 0x1000) == 0
        assert access(target) == 0x1ffff
        access(target, target << 1)
    for target in active:
        assert access(target) == target << 1
    if options.top_mtx:
        test_top_mtx()
    else:
        assert access(0x300) == 0
    assert access(0x400) == options.master_busy << 2
    qmp('system_reset')
    for target in active:
        assert access(target) == initial


def test_aon_frequency():
    ctrl, selector = 0x400, 0x080
    busy = options.master_busy << 2
    assert access(ctrl) == busy
    assert access(selector) == 0
    if options.aon_freq == 'off':
        access(ctrl, 1)
        access(selector, 7)
        assert access(ctrl) == access(selector) == 0
        return
    access(ctrl, access(ctrl) | 1)
    assert access(ctrl) == (busy | 1)
    for state in [0, 1, 2, 3]:
        access(ctrl, state | (busy ^ 0xfc))
        assert access(ctrl) == (busy | state)
    access(ctrl, 0x100)
    access(ctrl, 0x80000000)
    assert access(ctrl) == (busy | 3)
    for offset in [ctrl, selector]:
        access(0x1000 + offset, 7)
        access(0x2000 + offset, 1)
        assert access(0x1000 + offset) == 0
    assert access(ctrl) == (busy | 3)
    assert access(selector) == 0
    for selection in range(8):
        access(selector, selection)
        expected = selection if options.aon_freq == 'pair' else 0
        assert access(selector) == expected
        assert access(ctrl) == (busy | 3)
    if options.aon_freq == 'pair':
        access(selector, 8)
        assert access(selector) == 7
    assert access(0x404) == 0
    qmp('system_reset')
    assert access(ctrl) == busy and access(selector) == 0


def test_power_protection():
    def write(offset, value):
        access(0x32120000 - BASE + offset, value)

    def read(offset):
        access(0x32100028 - BASE, 0x32120000 + offset)
        reply = access(0x3210002c - BASE)
        assert reply >> 16 == offset >> 2, (offset, reply)
        return reply & 0xffff

    control, power = 0x1bd0, 0x181c
    assert read(control) == read(power) == 0
    write(power, 1)
    if options.pwr_prot == 'off':
        assert read(power) == 1
        write(control, 0x6e7f)
        assert read(control) == 0x6e7f
        qmp('system_reset')
        return
    assert read(power) == 0
    write(control, 0x8000)
    assert read(control) == 0
    write(control, 0x6e7e)
    assert read(control) == 0x6e7e
    write(power, 2)
    assert read(power) == 0
    write(0x1bcc, 0x6e7f)
    write(0x1bd4, 0x6e7f)
    assert read(control) == 0x6e7e
    write(control, 0x6e7f)
    assert read(control) == 0xee7f
    assert access(0x32121bd0 - BASE) == 0xee7f
    assert read(0x1bcc) == read(0x1bd4) == 0x6e7f
    write(power, 0x24)
    assert read(power) == 0x24
    write(control, 0)
    write(power, 0x10)
    assert read(control) == 0 and read(power) == 0x24
    write(control, 0x6e7f)
    write(power, 0)
    assert read(power) == 0
    write(control, 0xffff)
    assert read(control) == 0x7fff
    write(power, 0x12)
    assert read(power) == 0
    write(control, 0x6e7f)
    write(power, 0x14)
    assert read(power) == 0x14
    qmp('system_reset')
    assert read(control) == read(power) == 0
    write(power, 0x18)
    assert read(power) == 0


def test_efuse():
    def step(ns):
        client.sendall(f'clock_step {ns}\n'.encode())
        assert stream.readline().startswith(b'OK')

    def write(reg, value):
        access(0x32120000 - BASE + reg, value)

    def read(reg):
        access(0x32100028 - BASE, 0x32120000 + reg)
        value = access(0x3210002c - BASE)
        assert value >> 16 == reg >> 2, (reg, value)
        return value & 0xffff

    power, data, index, mode, status = 0x1808, 0x304, 0x30c, 0x310, 0x314
    write(index, 7)
    write(mode, 2)
    assert read(index) == read(status) == read(data) == 0
    write(power, 0x40)
    write(mode, 4)
    write(mode, 2)
    step(999999)
    assert read(status) == 0
    step(1)
    assert read(status) == 4
    write(index, 32)
    write(status, 0x14)
    write(data, 0xffff)
    write(mode, 1)
    assert read(index) == read(data) == read(mode) == 0
    assert read(status) == 4
    for block in range(32):
        write(index, block)
        write(mode, 2)
        assert read(mode) == 0 and read(status) == 2
        if block == 7:
            write(index, 17)
            write(mode, 4)
            write(mode, 2)
        step(499999)
        assert read(index) == block and read(status) == 2 and read(data) == 0
        step(1)
        assert read(status) == 0x14 and read(data) == (0xa500 | block)
        write(mode, 4)
        assert read(status) == 4

    write(mode, 2)
    step(1000)
    write(power, 0)
    step(500000)
    assert read(status) == read(index) == read(data) == 0
    write(power, 0x40)
    step(1000000)
    write(mode, 2)
    assert read(status) == 2
    qmp('system_reset')
    step(1000000)
    assert read(power) == read(status) == read(index) == read(data) == 0


def test_tmr2():
    def step(ns):
        client.sendall(f'clock_step {ns}\n'.encode())
        assert stream.readline().startswith(b'OK')

    def reg(offset, value=None):
        return access(0x32050040 - BASE + offset, value)

    eb = 1 << 6
    rtc = 1 << 4
    reg(0, 55)
    access(0x1004, eb)
    reg(0, 44)
    access(0x1018, rtc)
    assert reg(0) == 0
    reg(0, 26)
    reg(0x10, 2)
    assert reg(0x18) == 26
    step(38)
    assert reg(8) == 26
    step(1)
    assert reg(8) == reg(0x18) == 25
    step(461)
    assert reg(0x18) == 13
    reg(0x10, 2)
    reg(0, 42)
    assert reg(0) == 26
    step(499)
    assert reg(0x18) == 1
    step(1)
    assert reg(0x18) == 0 and reg(0x10) == 2
    step(1000)
    assert reg(0x18) == 0
    reg(0x10, 0)
    reg(0x10, 3)
    assert reg(0x10) == 0
    reg(0x10, 2)
    step(100)
    reg(0x10, 0)
    step(2000)
    assert reg(8) == 24
    for gate, flag in [(4, eb), (0x18, rtc)]:
        reg(0, 1)
        assert reg(0x18) == 1
        reg(0x10, 2)
        step(20)
        access(0x2000 + gate, flag)
        reg(0x10, 0)
        step(5000)
        access(0x1000 + gate, flag)
        step(18)
        assert reg(0x18) == 1
        step(1)
        assert reg(0x18) == 0
        reg(0x10, 0)
    reg(0, 0xffffffff)
    reg(0x10, 2)
    step(1000)
    assert reg(8) == 0xffffffff - 26
    access(0x1010, eb)
    assert access(0x10) == eb
    reg(0, 99)
    access(0x2010, eb)
    assert reg(0) == reg(0x10) == reg(8) == 0
    reg(4)
    reg(0, 260)
    reg(0x10, 2)
    step(9999)
    assert reg(0x18) == 1
    step(1)
    assert reg(0x18) == 0
    qmp('system_reset')
    assert access(4) == access(0x18) == 0
    access(4, eb)
    access(0x18, rtc)
    assert reg(0) == reg(0x10) == reg(0x18) == 0
    qmp('system_reset')


def test_i2c0():
    def step(ns=100000):
        client.sendall(f'clock_step {ns}\n'.encode())
        assert stream.readline().startswith(b'OK')

    def mmio(reg, data=None):
        return access(0x70300000 - BASE + reg, data)

    eb = 0x71000000 - BASE
    ctl = 0x82006
    gate = 1 << 9
    rst = 1 << 8
    mmio(0x20, 0x11)
    access(eb + 0x1000, gate)
    assert mmio(0x20) == 0
    mmio(0, 0x82002)
    mmio(0x20, 0x33004c)
    mmio(0x24, 0)
    mmio(0x28, 104)
    mmio(0x2c, 1)
    mmio(0x14, 0)
    mmio(0, ctl)
    assert mmio(0) == ctl and mmio(0x28) == 104
    access(eb + 0x2000, gate)
    mmio(0, 0)
    access(eb + 0x1000, gate)
    assert mmio(0) == ctl
    mmio(0, ctl | 0x800)
    assert mmio(0) == ctl
    for chip in [0x08, 0x1c, 0x20]:
        mmio(4, chip << 1)
        mmio(8, 1)
        mmio(0x10, 0x33)
        mmio(0, ctl | 1)
        assert mmio(0x14) & 7 == 1
        step(80000)
        assert mmio(0x14) & 7 == 1
        step(20000)
        assert mmio(0x14) & 7 == 6, hex(mmio(0x14))
        mmio(0x14, mmio(0x14) & ~4)
        assert mmio(0x14) & 7 == 2
        mmio(0x14, 0)
        mmio(0, ctl)
        assert mmio(0x14) & 7 == 0
    mmio(4, 0xa0)
    mmio(8, 4)
    mmio(0x10, 0x31)
    mmio(0, ctl | 1)
    step(250000)
    assert mmio(0x14) & 9 == 9
    for val in [0x42, 0xa5, 0x7b]:
        mmio(0x10, val)
    step(400000)
    assert mmio(0x14) & 7 == 4
    mmio(0, ctl)
    mmio(0x14, 0)
    mmio(8, 1)
    mmio(0x10, 0x31)
    mmio(0, ctl | 0x100001)
    step(250000)
    assert mmio(0x14) & 7 == 4
    mmio(0x14, 0)
    mmio(0, ctl | 8)
    mmio(8, 3)
    mmio(0, ctl | 9)
    step(500000)
    assert mmio(0x14) & 7 == 4
    data = [mmio(0x0c) for _ in range(3)]
    assert data == [0x42, 0xa5, 0x7b], data
    assert mmio(0x14) & 8
    mmio(0, ctl | 8)
    mmio(8, 16)
    mmio(0, ctl | 9)
    step(1800000)
    assert mmio(0x14) & 0x17 == 0x11
    mmio(0x0c)
    step()
    assert mmio(0x14) & 7 == 4
    mmio(0x2c, 1)
    assert mmio(0x14) & 0x1f == 8
    mmio(0, ctl | 9)
    access(eb + 0x2000, gate)
    step()
    access(eb + 0x1000, gate)
    assert mmio(0x14) & 7 == 0
    mmio(0, ctl | 9)
    access(eb + 0x1004, rst)
    mmio(0x20, 0xaa)
    step()
    access(eb + 0x2004, rst)
    assert mmio(0) == mmio(0x20) == mmio(4) == 0
    assert mmio(0x14) & 0x1f == 8
    qmp('system_reset')
    assert access(eb) == 0

def test_ap_apb():
    eb = 0x71000000 - BASE
    rst = eb + 4
    assert access(eb) == access(rst) == 0
    for reg, width in [(eb, 32), (rst, 23)]:
        mask = (1 << width) - 1
        for n in range(width):
            bit = 1 << n
            access(reg + 0x1000, bit)
            assert access(reg) == bit
            access(reg, mask)
            access(reg + 0x2000, bit)
            assert access(reg) == mask ^ bit
            access(reg, 0)
        assert access(eb) == access(rst) == 0
    access(rst, 0x80000001)
    assert access(rst) == 0
    access(eb + 8, 1)
    access(eb + 0x1000)
    access(eb + 0x3004, 1)
    ports = [0x70000000 + i * 0x100000 - BASE for i in range(3)]
    for index, port in enumerate(ports):
        enable = 1 << (14 + index)
        reset = 1 << (13 + index)
        access(eb + 0x1000, enable)
        access(port + 0x18, 0x1c)
        access(port + 0x24, 225 + index)
        assert access(port + 0x18) == 0x1c
        assert access(port + 0x24) == 225 + index
        access(eb + 0x2000, enable)
        access(port + 0x24, 0x55)
        access(eb + 0x1000, enable)
        assert access(port + 0x24) == 225 + index
        access(rst + 0x1000, reset)
        assert access(eb) & enable
        access(port + 0x24, 0x66)
        access(rst + 0x2000, reset)
        assert access(port + 0x18) == access(port + 0x24) == 0
        access(port + 0x24, 123 + index)
    for index, port in enumerate(ports):
        assert access(port + 0x24) == 123 + index
    access(eb, 0)
    access(rst, 1 << 14)
    access(rst, 0)
    access(eb, 0x1c000)
    assert [access(port + 0x24) for port in ports] == [123, 0, 125]
    qmp('system_reset')
    assert access(eb) == access(rst) == 0
    access(eb, 0x1c000)
    assert all(access(port + 0x24) == 0 for port in ports)
    access(eb, 0)

def test_ts0():
    parent = '/machine/unattached'
    devices = qmp('qom-list', path=parent)
    node, = [item['name'] for item in devices if item['type']=='child<k706-aon-gates>']
    def hz():
        return qmp('qom-get', path=parent+'/'+node, property='ts0-output-hz')

    gate = 1 << 17
    ts = 0x32610000 - BASE
    assert hz() == 0
    access(ts, 1)
    access(0x1004, gate)
    assert hz() == 0, 'A rejected write must not arm the clock'
    access(ts, 1)
    assert hz() == 26000000, hz()
    access(0x1004, 0x70)
    access(0x2004, gate)
    assert access(4) == 0x70 and hz() == 0
    access(4, gate | 0x70)
    assert hz() == 26000000
    access(ts, 2)
    access(ts)
    assert hz() == 26000000
    access(ts, 0)
    assert hz() == 0
    access(ts, 1)
    access(0x1010, gate)
    assert access(0x10) == gate and hz() == 0
    access(ts, 1)
    access(0x2010, gate)
    assert access(0x10) == 0 and hz() == 0
    access(ts, 1)
    assert hz() == 26000000
    qmp('system_reset')
    assert access(4) == 0 and access(0x10) == 0 and hz() == 0
    access(4, gate)
    assert hz() == 0
    access(4, 0)

try:
    qmp('qmp_capabilities')
    assert not qmp('query-block')
    if options.aon_id and timer_clock:
        if options.pin_trace:
            pins = 0x32450000 - BASE
            for register in [4, 0x2c4, 0x434, 0x6c4, 0, 0x2c8, 0x430, 0x6c8]:
                access(pins + register, 0x1234)
            access(pins + 4)
        for offset, number in id_values.items():
            expected = number if options.aon_id == 'on' else 0
            assert access(offset) == expected
            for alias in [0, 0x1000, 0x2000]:
                access(offset + alias, 0xffffffff)
                assert access(offset) == expected
            assert access(offset + 0x1000) == 0
        assert access(0xfc) == 0
        qmp('system_reset')
        for offset, number in id_values.items():
            assert access(offset) == (number if options.aon_id == 'on' else 0)
    if timer_clock:
        qmp('cont')
        test_tmr2()
        if options.efuse:
            test_efuse()
        if options.pwr_prot:
            test_power_protection()
        if options.aon_freq:
            test_aon_frequency()
        if options.cluster_lpc:
            test_cluster_lpc()
    if options.i2c0:
        qmp('cont')  # qtest accelerator: virtual clock only, no guest CPU
        test_i2c0()
    if options.ts0:
        test_ts0()
    if options.ap_apb:
        test_ap_apb()
    count = 0
    for offset, mask in MASKS.items():
        assert access(offset)==0
        for bit in range(32):
            flag = 1 << bit
            if not mask & flag:
                continue
            access(offset + 0x1000, flag)
            assert access(offset)==flag
            access(offset, mask)
            access(offset + 0x2000, flag)
            assert access(offset)==mask ^ flag
            access(offset, 0)
            count += 1
        access(offset, mask)
    assert count == 100
    for offset, mask in MASKS.items():
        assert access(offset)==mask
    access(4, 0x80000001)
    assert access(4)==MASKS[4]
    access(0x00c, 1)
    access(0x3004, 1)
    access(0x1004)
    qmp('system_reset')
    for offset in MASKS:
        assert access(offset)==0
finally:
    if proc.poll() is None and proc.stdin.writable():
        qmp('quit')
    stream.close()
    client.close()
    errors = proc.stderr.read().decode()
    print(errors[:900])
    assert proc.wait()==0
for event in ['unknown bits +0x0004','unsupported write +0x000c',
              'unsupported write +0x3004','unsupported read +0x1004']:
    assert event in errors, event
print('PASS: 100 clock bits, SET, CLEAR, replacement, bank isolation, reset, four negative cases')

if options.ts0:
    assert errors.count('APCPUTS0 rejected:') == 3
    assert 'APCPUTS0 readback not established' in errors
    print('PASS: TS0 clock, gate dependency, retained request, invalid accesses, soft and machine reset')

if options.ap_apb:
    assert errors.count('AP UART blocked: gated=1 reset=0') == 3
    assert errors.count('AP UART blocked: gated=0 reset=1') == 3
    for msg in ['reserved RST bits', 'unsupported write +0x0008',
                'unsupported read +0x1000', 'unsupported write +0x3004']:
        assert 'AP APB ' + msg in errors
    print('PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation')

if options.i2c0:
    for msg in ['gate=0 reset=0','gate=1 reset=1','clock lost','unsupported CTL']:
        assert msg in errors
    print('PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback')

if timer_clock:
    assert errors.count('AON TMR2: write blocked') == 5
    assert 'AON TMR2: unsupported read +0x4' in errors
    assert 'AON TMR2: unsupported write +0x10' in errors
    print('PASS: R4P0 26 MHz timing, 32-bit load, one-shot, gates, resets, invalid accesses')

if options.efuse and timer_clock:
    assert errors.count('SC2730 eFuse: disabled') == 2
    assert errors.count('SC2730 eFuse: rejected write') == 7
    print('PASS: SC2730 32 blocks, ADI echo, deadlines, rejected writes, abort and reset')

if options.aon_id and timer_clock:
    for offset in id_values:
        for alias in [0, 0x1000, 0x2000]:
            assert f'unsupported write +0x{offset + alias:04x}' in errors
        assert f'unsupported read +0x{offset + 0x1000:04x}' in errors
        assert (f'unsupported read +0x{offset:04x}' in errors) == (options.aon_id == 'off')
    assert 'unsupported read +0x00fc' in errors
    print('PASS: AON ID addressing, aliases, read-only, reset, opt-in:', options.aon_id)

if options.pin_trace:
    for register in [4, 0x2c4, 0x434, 0x6c4]:
        assert f'PIN trace +0x{register:04x} 00001234' in errors
    for register in [0, 0x2c8, 0x430, 0x6c8]:
        assert f'PIN trace: rejected write +0x{register:04x}' in errors
    assert 'PIN trace: rejected read +0x0004' in errors
    print('PASS: pin trace write windows, gap, limits and rejected read')

if options.pwr_prot and timer_clock:
    expected_locked = 5 if options.pwr_prot == 'on' else 0
    assert errors.count('SC2730: POWER_PD_SW locked') == expected_locked
    print('PASS: SC2730 power write handshake, mode:', options.pwr_prot)

if options.aon_freq and timer_clock:
    if options.aon_freq == 'off':
        assert 'unsupported read +0x0400' in errors
        assert 'unsupported write +0x0400' in errors
    else:
        assert errors.count('AON freq: reserved bits +0x0400') == 2
        assert 'unsupported read +0x0404' in errors
        for offset in [0x1400, 0x2400, 0x1080, 0x2080]:
            assert f'unsupported write +0x{offset:04x}' in errors
    if options.aon_freq == 'pair':
        assert 'AON freq: reserved bits +0x0080' in errors
    else:
        assert 'unsupported write +0x0080' in errors
    print('PASS: AON frequency mode, busy:', options.aon_freq, options.master_busy)

if options.cluster_lpc and timer_clock:
    registers = lpc_targets
    count = lpc_count
    for target in registers[:count]:
        assert errors.count(f'Cluster LPC: reserved bits +0x{target:04x}') == 2
        for alias in [0x1000, 0x2000]:
            assert f'unsupported write +0x{target + alias:04x}' in errors
    for target in registers[count:]:
        assert f'unsupported read +0x{target:04x}' in errors
        assert f'unsupported write +0x{target:04x}' in errors
    if options.top_mtx == 'on':
        assert errors.count('Top MTX: reserved bits') == 7
        if options.aon_matrix in ('m0', 'all'):
            assert errors.count('AON MTX: reserved bits +0x0388') == 15
            for alias in [0x1388, 0x2388]:
                assert f'unsupported write +0x{alias:04x}' in errors
                assert f'unsupported read +0x{alias:04x}' in errors
            for adjacent in [0x380, 0x3cc]:
                assert f'unsupported read +0x{adjacent:04x}' in errors
            if options.aon_matrix == 'm0':
                assert 'unsupported read +0x038c' in errors
        else:
            assert 'unsupported read +0x0388' in errors
            if options.aon_matrix == 'off':
                assert 'unsupported write +0x0388' in errors
        if options.aon_matrix:
            print('PASS: AON matrix', options.aon_matrix, options.aon_num)
        for alias in [0x1300, 0x2300]:
            assert f'unsupported write +0x{alias:04x}' in errors
            assert f'unsupported read +0x{alias:04x}' in errors
        print('PASS: TOP MTX fields, masks, isolation, reset:', options.mtx_num)
    else:
        assert 'unsupported read +0x0300' in errors
        if options.top_mtx == 'off':
            assert 'unsupported write +0x0300' in errors
            print('PASS: TOP MTX disabled')
    if options.debug_lpc:
        print('PASS: debug low-power controls:', options.debug_lpc)
    print('PASS: cluster LPC mode, LP_NUM:', options.cluster_lpc, options.lp_num)
