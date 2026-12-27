"""Read a known K706 V3 U-Boot dump on stdin. Run on the Pi in the lab directory.
With --chipram (except empty), append the known 4 MiB V3 boot0 dump to stdin.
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

EXPECTED = '594b97bc28cbbbd511dc0ac6036ca1eb3a42724d7f6e020d8df949d43604ab04'
parser = argparse.ArgumentParser(description=__doc__)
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
options = parser.parse_args()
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
run_spl = options.chipram and options.chipram != 'empty'
image = sys.stdin.buffer.read(1048576 if run_spl else 1048577)
if hashlib.sha256(image).hexdigest() != EXPECTED:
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
        program = 'efuse/qemu-efuse'
if run_spl:
    boot0 = sys.stdin.buffer.read(4194305)
    digest = hashlib.sha256(boot0).hexdigest()
    if digest != '1936c90c9ef2e3eda6a43aa1698556807dad1424891ce1c6c483852e30da286e':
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
            elif addr == 0x3212030c:
                self.index_writes += 1
            elif addr in (0x32121808, 0x32120310) and len(self.events) < 16:
                self.events.append((self.polls, hex(addr), hex(value)))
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
        print('ADI data responses and echo errors:', self.data_replies, self.data_echo_errors)


adi = AdiMonitor()
trace = bytearray()
fault = []
timer_loads = 0

def collect():
    if options.tmr2:
        global timer_loads
        for line in proc.stderr:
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
