"""Read a known K706 V3 U-Boot dump on stdin. Run on the Pi in the lab directory.
With --chipram (except empty), append the known 4 MiB V3 boot0 dump to stdin.
Both dumps are checked against a private digest file; without it nothing starts.
Only two SPL helpers and the final three call-site instructions run before U-Boot.
No guest disk, network, persistent log, or connection to hardware. English output.
"""
import hashlib
import json
import os
from pathlib import Path
import argparse
import re
import struct
import subprocess
import sys
import threading
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--digests', type=Path, default=Path('Local/firmware-digests.json'),
                    help='Private JSON file: {"uboot": SHA-256, "boot0": SHA-256} of the V3 dumps')
parser.add_argument('--cpus', type=int, choices=[1, 4], default=4)
parser.add_argument('--aon-gates', action='store_true',
                    help='Use the isolated AON clock-gate build with synthetic initial state')
parser.add_argument('--ts0', choices=['off', 'on'],
                    help='Model APCPUTS0 with an explicit synthetic EB1 bit 17 at handoff')
parser.add_argument('--ap-apb', action='store_true', help='Wire AP EB/RST to UART0-2 (requires --ts0)')
parser.add_argument('--i2c0', action='store_true', help='Enable AP APB and empty I2C0 bus')
parser.add_argument('--chipram', choices=['empty', '2+4', '4+2', '3+3', '6'],
                    help='SPL lab only: no handoff or synthetic rank sizes in GiB; requires --ts0')
parser.add_argument('--tmr2', action='store_true', help='Enable the AON R4P0 polling timer in the SPL lab')
parser.add_argument('--adi-trace', action='store_true',
                    help='Monitor SC2730 read-handshake traffic in the timer lab')
parser.add_argument('--efuse', choices=['synthetic', 'off', 'no-standby', 'no-data'],
                    help='Use isolated SC2730 build with ADI tracing; off is a control')
parser.add_argument('--aon-id', choices=['off', 'test-a', 'test-b'],
                    help='Diskless ID experiment; requires --efuse synthetic')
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
if options.pwr_prot and not options.pin_trace:
    parser.error('--pwr-prot requires --pin-trace')
if options.pin_trace and options.aon_id not in ('test-a', 'test-b'):
    parser.error('--pin-trace requires an enabled AON ID fixture')
if options.aon_id and options.efuse != 'synthetic':
    parser.error('--aon-id requires --efuse synthetic')
if options.efuse:
    options.tmr2 = True
    options.adi_trace = True
if options.adi_trace and not options.tmr2:
    parser.error('--adi-trace requires --tmr2')
if options.tmr2 and not options.chipram:
    parser.error('--tmr2 requires --chipram')
if options.chipram:
    options.i2c0 = True
if options.i2c0:
    options.ap_apb = True
if options.ap_apb and not options.ts0:
    parser.error('Select --ts0 off or --ts0 on explicitly')
if options.ts0 and options.aon_gates:
    parser.error('--ts0 already includes AON gates')
if list(Path('.').glob('*/vm.pid')):
    sys.exit('Another VM or stale PID file in the bench directory')


def known_digest(name):
    """Return the recorded SHA-256 of a private dump. Never continue without it."""
    try:
        digest = json.loads(options.digests.read_text(encoding='utf-8'))[name]
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f'Cannot check the {name} dump: no usable digest in {options.digests} ({error!r})')
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
        sys.exit(f'Cannot check the {name} dump: invalid digest in {options.digests}')
    return digest


run_spl = options.chipram and options.chipram != 'empty'
expected_uboot = known_digest('uboot')
image = sys.stdin.buffer.read(1048576 if run_spl else 1048577)
if hashlib.sha256(image).hexdigest() != expected_uboot:
    sys.exit('Not the known V3 U-Boot dump')
length = struct.unpack_from('<I', image, 48)[0]
entry = struct.unpack_from('<Q', image, 520)[0]
payload = image[512:512 + length]
if entry != 0x9f000000 or len(payload) != 0x9c9c0:
    sys.exit('Unexpected layout')
program = 'aon-apb/qemu-aon' if options.aon_gates else 'uart2/qemu-gl-bt'
if options.ts0:
    program = 'ap-apb/qemu-ap' if options.ap_apb else 'ts0/qemu-ts0'
if options.i2c0:
    program = 'i2c0/qemu-i2c0'
if options.chipram:
    program = 'tmr2/qemu-tmr2' if options.tmr2 else 'chipram/qemu-chipram'
    if options.efuse:
        program = 'pinlab/qemu-pinlab' if options.aon_id else 'efuse/qemu-efuse'
        if options.pwr_prot:
            program = 'aonfreq/qemu-aonfreq' if options.aon_freq else 'wrprot/qemu-wrprot'
            if options.cluster_lpc:
                program = 'clusterlpc/qemu-clusterlpc'
            if options.debug_lpc:
                program = 'debuglpc/qemu-debuglpc'
            if options.top_mtx:
                program = 'topmtx/qemu-topmtx'
            if options.aon_matrix:
                program = 'aonmtx/qemu-aonmtx'
if run_spl:
    boot0 = sys.stdin.buffer.read(4194305)
    digest = hashlib.sha256(boot0).hexdigest()
    if digest != known_digest('boot0'):
        sys.exit('Not the known V3 boot0 dump')
    print('V3 boot0 SHA256:', digest)
    if struct.unpack_from('<I', boot0, 48)[0] != 0xf0b0:
        sys.exit('Unexpected SPL length')
    ranks = [int(part) << 30 for part in options.chipram.split('+')]
    state = struct.pack('<IQQ', len(ranks), ranks[0], ranks[-1] if len(ranks) == 2 else 0)
    # Place the unmodified payload on a page boundary. Only the three inputs
    # in separate BSS are supplied, never the output in DRAM or the mirror.
    base = 0xd000
    shim_pc = 0x81000000
    # A64 harness: set SP, call the DDR writer, set x20 to the test payload,
    # then enter the real MOV W0 / BL env / BLR X20 sequence at SPL+0x9914.
    shim = struct.pack(
        '<8I4Q',
        0x58000109, 0x9100013f,  # ldr x9, +32; mov sp, x9
        0x58000109, 0xd63f0120,  # ldr x9, +32; blr x9
        0x58000114, 0x58000129,  # ldr x20, +32; ldr x9, +36
        0xd61f0120, 0xd503201f,  # br x9; nop
        0x81010000, base + 0x79b8, entry, base + 0x9914,
    )
print('QEMU SHA256:', hashlib.sha256(Path(program).read_bytes()).hexdigest())
print('Payload SHA256:', hashlib.sha256(payload).hexdigest())
fds = [os.memfd_create(name) for name in ('uboot','uart0','uart1')]
with os.fdopen(os.dup(fds[0]), 'wb') as target:
    target.write(payload)
os.lseek(fds[0], 0, 0)
rom, uart0, uart1 = [f'/proc/self/fd/{fd}' for fd in fds]
args = [program, '-machine', f'k706,el3=off,kernel-entry={entry:#x},dtb-addr=0,pmic-reset=on',
        '-accel','tcg,thread=single','-cpu','cortex-a55','-smp',str(options.cpus),'-m','2560',
        '-nodefaults','-no-user-config','-display','none','-nic','none','-no-reboot',
        '-serial','file:'+uart0,'-serial','file:'+uart1,
        '-device',f'loader,file={rom},addr={entry:#x},force-raw=on',
        '-S','-qmp','stdio','-d','in_asm,int,guest_errors,unimp,invalid_mem']
if options.aon_gates:
    args[2] += ',aon-gates=on'
    print('Experimental: AON clock latches only; synthetic all-off baseline')
if options.ts0:
    args[2] += ',aon-gates=on,apcputs0=on'
    args.extend(['-global', 'k706-aon-gates.ts0-handoff=' + options.ts0])
    print('Synthetic TS0 handoff:', options.ts0, '(no CPU counter gating)')
if options.ap_apb:
    args[2] += ',ap-apb=on'
    args[args.index('-d') + 1] = 'int,guest_errors,unimp,invalid_mem'
    print('Experimental AP APB: synthetic EB/RST zero at reset')
if options.i2c0:
    args[2] += ',i2c0=on'
    print('I2C0: no attached peripherals')
if options.chipram:
    args[2] += ',spl-scratch=on'
    if options.tmr2:
        args[2] += ',aon-tmr2=on'
        if options.efuse and options.efuse != 'off':
            args.extend(['-global', 'sprd-adi.efs-lab=on'])
            if options.efuse != 'synthetic':
                args.extend(['-global', 'sprd-adi.efs-' + options.efuse + '=on'])
            print('SC2730 synthetic read-only fixture:', options.efuse)
    pos = args.index('-m')
    del args[pos:pos + 2]
    args[2] += ',memory-backend=ddr'
    args.extend(['-object', 'memory-backend-ram,id=ddr,size=6291452K,reserve=off'])
    print('Synthetic rank hypothesis (GiB):', options.chipram)
if run_spl:
    args[2] = args[2].replace(f'kernel-entry={entry:#x}', f'kernel-entry={shim_pc:#x}')
    for name, addr, data in [
        ('spl', base, boot0[512:512 + 0xf0b0]),
        ('inputs', base + 0xf3e0 + 20, state),
        ('harness', shim_pc, shim),
    ]:
        fd = os.memfd_create(name)
        fds.append(fd)
        with os.fdopen(os.dup(fd), 'wb') as target:
            target.write(data)
        os.lseek(fd, 0, 0)
        args.extend(['-device', f'loader,file=/proc/self/fd/{fd},addr={addr:#x},force-raw=on'])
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
if options.aon_id and options.aon_id != 'off':
    # Contrasting test vectors, NOT inferred physical device values.
    low, high, version = {
        'test-a': (0x6b4c0000, 0x53686172, 1),
        'test-b': (0x54455354, 0x4c414221, 2),
    }[options.aon_id]
    if options.pin_trace:
        if not run_spl or options.ts0 != 'on':
            parser.error('--pin-trace requires a populated handoff and --ts0 on')
        args[2] += ',pin-trace=on'
        if options.pwr_prot == 'on':
            args.extend(['-global', 'sprd-adi.pwr-prot-lab=on'])
    print('Synthetic AON identity:', options.aon_id)
    for field, setting in [('lab', 'on'), ('low', hex(low)),
                           ('high', hex(high)), ('version', hex(version))]:
        args.extend(['-global', f'k706-aon-gates.id-{field}={setting}'])
if options.adi_trace:
    args.extend(['-trace', 'enable=memory_region_ops_*'])


class AdiMonitor:
    """Summarize PMIC control/status only. Never log OTP payloads."""

    def __init__(self):
        self.polls = 0
        self.ready = 0
        self.unexpected = 0
        self.done = 0
        self.pending = None
        self.events = []
        self.index_writes = 0
        self.data_reads = 0
        self.data_replies = 0
        self.data_echo_errors = 0
        self.power_polls = 0
        self.power_ready = 0
        self.power_echo_errors = 0
        self.power_events = []

    def observe(self, line):
        if b"name 'sprd-adi'" not in line:
            return
        parts = line.split()
        if len(parts) < 9 or parts[5] != b'addr' or parts[7] != b'value':
            return
        op = parts[0]
        addr = int(parts[6], 16)
        value = int(parts[8], 16)
        if op == b'memory_region_ops_write':
            if addr == 0x32100028:
                self.pending = value
                if value == 0x32120304:
                    self.data_reads += 1
            elif addr in (0x32121bd0, 0x3212181c) and len(self.power_events) < 20:
                self.power_events.append(('write', addr & 0xffff, value & 0xffff))
            elif addr == 0x3212030c:
                self.index_writes += 1
            elif addr in (0x32121808, 0x32120310) and len(self.events) < 16:
                self.events.append((self.polls, hex(addr), hex(value)))
        elif addr == 0x3210002c and self.pending == 0x32121bd0:
            self.power_polls += 1
            self.power_ready += bool(value & 0x8000)
            self.power_echo_errors += (value >> 16) != (0x1bd0 >> 2)
            event = ('read', 0x1bd0, value & 0xffff)
            if len(self.power_events) < 20 and self.power_events[-1:] != [event]:
                self.power_events.append(event)
            self.pending = None
        elif addr == 0x3210002c and self.pending == 0x32120304:
            self.data_replies += 1
            self.data_echo_errors += (value >> 16) != 0xc1
            self.pending = None
        elif addr == 0x3210002c and self.pending == 0x32120314:
            self.polls += 1
            self.ready += bool(value & 4)
            self.done += bool(value & 16)
            self.unexpected += (value >> 16) != 0xc5
            self.pending = None

    def report(self):
        print('ADI writes (poll count, register, value):', self.events)
        print('ADI status polls, standby, done, echo errors:',
              self.polls, self.ready, self.done, self.unexpected)
        print('ADI block selections and data requests:', self.index_writes, self.data_reads)
        print('ADI PMIC +0x1bd0 responses, bit 15 set:', self.power_polls, self.power_ready)
        if options.pwr_prot:
            print('Power echo errors:', self.power_echo_errors)
            print('Power transitions:', [(op, hex(reg), hex(word))
                                         for op, reg, word in self.power_events])
        print('ADI data responses and echo errors:', self.data_replies, self.data_echo_errors)


adi = AdiMonitor()
trace = bytearray()
fault = []
timer_loads = 0
id_reads = []
freq_events = []
lpc_events = []
matrix_events = []
aon_matrix_events = []
pin_records = bytearray()

def collect():
    if options.tmr2:
        global timer_loads
        for line in proc.stderr:
            if line.startswith(b'PIN trace +') and len(pin_records) < 0xab8:
                offset, data = line.split()[2:4]
                pin_records.extend(int(offset, 16).to_bytes(4, 'little'))
                pin_records.extend(int(data, 16).to_bytes(4, 'little'))
            if line.startswith(b'AON MTX ') and len(aon_matrix_events) < 37:
                aon_matrix_events.append(line.strip().decode())
            if line.startswith(b'Top MTX ') and len(matrix_events) < 3:
                matrix_events.append(line.strip().decode())
            if line.startswith(b'Cluster LPC ') and len(lpc_events) < 17:
                lpc_events.append(line.strip().decode())
            if line.startswith(b'AON freq ') and len(freq_events) < 12:
                freq_events.append(line.strip().decode())
            if line.startswith(b'AON ID lab ') and len(id_reads) < 12:
                id_reads.append(line.strip().decode())
            if options.adi_trace and line.startswith(b'memory_region_ops_'):
                adi.observe(line)
                continue
            if line.startswith(b'AON TMR2 +0x00 <-'):
                timer_loads += 1
            if len(trace) < 131072:
                trace.extend(line)
            if len(fault) < 8 and (fault or line.startswith((b'Invalid ', b'Taking exception'))):
                fault.append(line)
        return
    while True:
        data = proc.stderr.read1(32768)
        if not data:
            break
        if len(trace) < 131072:
            trace.extend(data)

def command(name, **params):
    packet = {'execute': name, 'arguments': params}
    proc.stdin.write((json.dumps(packet)+'\n').encode())
    proc.stdin.flush()
    for line in proc.stdout:
        answer = json.loads(line)
        if 'error' in answer:
            raise RuntimeError(answer['error'])
        if 'return' in answer:
            return answer['return']
    raise RuntimeError('QEMU closed the monitor')

def monitor(text):
    return command('human-monitor-command', **{'command-line':text})

def read_words(address, count):
    reply = monitor(f'xp /{count}gx {address:#x}')
    values = [int(word, 16) for word in re.findall(r'0x[0-9a-fA-F]+', reply)]
    if len(values) != count:
        raise RuntimeError(f'Could not read physical RAM at {address:#x}: {reply}')
    return values


def check_snapshot():
    descriptor = read_words(0x82000000, 8)
    mirror = read_words(0x3000, 1)[0]
    total = read_words(0x9f08c930, 1)[0]
    print('Descriptor:', [hex(word) for word in descriptor])
    print('Raw mirror:', hex(mirror))
    print('U-Boot capacity word:', hex(total))
    expected = [0] * 8
    if run_spl:
        usable = ranks.copy()
        usable[-1] -= 4096
        expected[0] = 0x0000010443454e56
        expected[4] = len(ranks)
        expected[5:5 + len(ranks)] = usable
    if descriptor != expected or mirror != (sum(ranks) if run_spl else 0):
        raise RuntimeError('SPL descriptor or capacity mirror differs from expected output')
    if run_spl and options.ts0 == 'on':
        if total != 0x17ffff000:
            raise RuntimeError('U-Boot did not record the expected DDR sum in this window')
        print('Verified DDR sum, not a full boot')
    print('Verified SPL memory snapshot' if run_spl else 'Verified empty control')


proc = subprocess.Popen(['timeout','-k','1','9',*args], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True,pass_fds=fds)
reader = threading.Thread(target=collect,daemon=True)
reader.start()
try:
    command('qmp_capabilities')
    if command('query-block'):
        raise RuntimeError('Unexpected block device')
    print('Block devices: []')
    print('Entry:',monitor('info registers').splitlines()[:4])
    print('First words:',monitor(f'xp /4wx {entry:#x}'))
    print('CPUs:',len(command('query-cpus-fast')))
    print('GIC:',[s.strip() for s in monitor('info mtree').splitlines() if 'gic' in s.lower()][:4])
    if options.chipram:
        ram = command('query-memory-size-summary')
        print('RAM bytes:', ram)
        if ram['base-memory'] != 0x17ffff000 or ram.get('plugged-memory', 0):
            raise RuntimeError('Unexpected RAM configuration')
        if any(read_words(0x82000000, 8) + read_words(0x3000, 1)):
            raise RuntimeError('Non-empty handoff area before guest execution')
        print('Descriptor and mirror initially zero')
    command('cont')
    if options.tmr2:
        for _ in range(50 if options.adi_trace else 36):
            time.sleep(0.15)
            if fault:
                break
    else:
        time.sleep(0.65 if options.ap_apb else 0.035)
    command('stop')
    if options.chipram:
        check_snapshot()
    if options.ap_apb:
        print('EB/RST:', monitor('xp /2wx 0x71000000'))
        if options.ts0 == 'on':
            print('UART1 LCR:', monitor('xp /1wx 0x70100018'))
            print('UART1 CLKD0:', monitor('xp /1wx 0x70100024'))
    registers = monitor('info registers').splitlines()
    print('CPU sample:', registers[:3])
    if options.tmr2:
        print('Link:', [line for line in registers if 'X30=' in line])
        match = re.search(r'X29=([0-9a-fA-F]+)', ' '.join(registers))
        fp = int(match[1], 16) if match else 0
        callers = []
        for _ in range(7):
            if not (0x80000000 <= fp <= 0x9ffffff0 and fp % 16 == 0):
                break
            parent, link = read_words(fp, 2)
            callers.append(hex(link))
            if parent <= fp:
                break
            fp = parent
        print('Saved links:', callers)
    command('quit')
finally:
    if proc.poll() is None and sys.exc_info()[0] is not None:
        proc.terminate()
    proc.stdin.close()
    proc.wait(timeout=11)
    reader.join(timeout=1)
    for fd in fds[1:3]:
        print('UART bytes:',os.fstat(fd).st_size,os.pread(fd,320,0))
    if options.tmr2:
        print('TMR2 loads:', timer_loads)
        if options.aon_id:
            print('AON ID reads:', id_reads)
        if options.aon_freq:
            print('Frequency events:', freq_events)
        if options.adi_trace:
            adi.report()
            print('PMIC line-160 warnings:', os.pread(fds[2], 4096, 0).count(b'pmic_efuse.c line 160'))
    for fd in fds:
        os.close(fd)
    print('Trace sample:',len(trace))
    if proc.returncode:
        print(trace[:512].decode(errors='replace'))
    lines = trace.decode(errors='replace').splitlines()
    for msg in [line for line in lines if line.startswith(('AON APB', 'APCPUTS0', 'AP APB', 'AP UART', 'I2C0', 'AON TMR2'))][:40]:
        print(msg)
    if fault:
        lines = b''.join(fault).decode(errors='replace').splitlines()
    for index, line in enumerate(lines):
        if line.startswith(('Invalid ', 'Taking exception')):
            print('First fault:')
            print('\n'.join(lines[index:index + 8]))
            break
    else:
        print('No fault captured in this window. Boot NOT established.')
if proc.returncode:
    sys.exit('QEMU did not exit cleanly')
if options.pin_trace:
    if pin_records != payload[0x74300:0x74db0]:
        raise RuntimeError('Pin trace differs from V3 table')
    print('Verified all 342 V3 pin writes, offsets, values and order')
if options.aon_freq:
    expected = []
    if options.aon_freq != 'off':
        before = options.master_busy << 2
        after = before | 1
        expected = [f'AON freq read +0x0400 {before:08x}',
                    f'AON freq write +0x0400 {after:08x} now {after:08x}']
    if options.aon_freq == 'pair':
        expected.append('AON freq write +0x0080 00000000 now 00000000')
    if freq_events[:len(expected)] != expected or (not expected and freq_events):
        raise RuntimeError('Unexpected AON frequency transaction sequence')
    print('Verified V3 frequency control sequence:', options.aon_freq)
if options.cluster_lpc:
    count = lpc_count
    before = options.lp_num << 1
    expected = []
    for offset in lpc_targets[:count]:
        expected.extend([f'Cluster LPC read +0x{offset:04x} {before:08x}',
                         f'Cluster LPC write +0x{offset:04x} {before | 1:08x}'])
    print('Cluster LPC events:', lpc_events)
    if lpc_events != expected:
        raise RuntimeError('Unexpected V3 cluster LP_NUM or LP_EB sequence')
    print('Verified V3 cluster LPC sequence:', options.cluster_lpc)
if options.top_mtx:
    expected = []
    if options.top_mtx == 'on':
        before = options.mtx_num << 9
        expected = [f'Top MTX read {before:08x}', f'Top MTX write {before | 0x1ff:08x}']
    print('TOP matrix events:', matrix_events)
    if matrix_events != expected:
        raise RuntimeError('Unexpected V3 TOP matrix sequence')
    print('Verified V3 TOP matrix mode:', options.top_mtx)
if options.aon_matrix:
    # V3 accesses M0..6, then MAIN, then S0..9, not sorted address order.
    ports = [*range(0x388, 0x3a4, 4), 0x384, *range(0x3a4, 0x3cc, 4)]
    count = {'off': 0, 'm0': 1, 'all': 18}[options.aon_matrix]
    before = options.aon_num << 1
    expected = []
    for offset in ports[:count]:
        expected.extend([f'AON MTX read +0x{offset:04x} {before:08x}',
                         f'AON MTX write +0x{offset:04x} {before | 1:08x}'])
    print('AON matrix first pair:', aon_matrix_events[:2])
    if aon_matrix_events != expected:
        raise RuntimeError('Unexpected AON matrix order or register value')
    print('Verified V3 AON matrix register pairs:', count)
