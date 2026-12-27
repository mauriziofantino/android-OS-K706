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
import uuid
import zlib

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
parser.add_argument('--auto-gate0', choices=['off', 'on'],
                    help='Select AUTO_GATE_CTRL0 build with or without the register')
parser.add_argument('--gate0-initial', type=lambda word: int(word, 0), default=0,
                    help='Synthetic 32-bit initial word (decimal or hex)')
parser.add_argument('--auto-gate1', choices=['off', 'on'],
                    help='Select the CTRL1 lab binary and control register availability')
parser.add_argument('--gate1-initial', type=lambda word: int(word, 0), default=0,
                    help='Synthetic CTRL1 initial word: only bits 5:2 are supported')
parser.add_argument('--auto-gate3', choices=['off', 'on'],
                    help='Use the CTRL3 build with or without the new register')
parser.add_argument('--gate3-initial', type=lambda word: int(word, 0), default=0,
                    help='Synthetic initial CTRL3 enable bits 13:0')
parser.add_argument('--rc100m', choices=['off', 'on'],
                    help='Select the RC100M configuration build, control or enabled')
parser.add_argument('--rc-initial', type=lambda word: int(word, 0), default=0,
                    help='Synthetic RC100M configuration: bits 28:7 and 1:0 only')
parser.add_argument('--v3-stage', type=int, choices=range(17),
                    help='Number of V3 windows in boot order (0 control, first 3 clock gates)')
parser.add_argument('--dvfs-initial', type=int, choices=range(8), default=0,
                    help='Synthetic initial bits (bit 2 applies to TOP only)')
parser.add_argument('--i2c4', choices=('on', 'off'),
                    help='I2C4 lab build, with empty bus or disabled controller')
parser.add_argument('--v3gpio', choices=('on', 'off'), help='V3GPIO lab build')
parser.add_argument('--emmc', choices=('absent', 'blank', 'gpt'),
                    help='Synthetic RAM-backed eMMC, never a firmware image; uses the SDHC lab build')
parser.add_argument('--gpio-inputs', help='External levels, e.g. 88=1:124=1:125=1; requires --emmc')
parser.add_argument('--v3pwm', choices=('on', 'off'), help='PWM lab build; requires --gpio-inputs')
options = parser.parse_args()
if options.v3pwm and not options.gpio_inputs:
    parser.error('--v3pwm requires --gpio-inputs')
if options.gpio_inputs and options.emmc not in ('blank', 'gpt'):
    parser.error('--gpio-inputs requires a synthetic eMMC')
if options.emmc and (options.v3gpio != 'on' or options.v3_stage != 16):
    parser.error('--emmc requires --v3gpio on and --v3-stage 16')
if options.v3gpio and (options.i2c4 != 'on' or options.v3_stage != 16):
    parser.error('--v3gpio needs --v3-stage 16 --i2c4 on')
if options.i2c4 and options.v3_stage is None:
    parser.error('--i2c4 requires --v3-stage')
if options.v3_stage is not None and options.rc100m != 'on':
    parser.error('--v3-stage requires --rc100m on')
if options.dvfs_initial and not options.v3_stage:
    parser.error('--dvfs-initial requires enabled DVFS registers')
if options.rc100m and options.auto_gate3 != 'on':
    parser.error('--rc100m requires --auto-gate3 on')
if options.rc_initial & ~0x1fffff83:
    parser.error('--rc-initial contains unsupported or calibration command bits')
if options.rc_initial and options.rc100m != 'on':
    parser.error('--rc-initial requires --rc100m on')
if options.auto_gate3 and options.auto_gate1 != 'on':
    parser.error('--auto-gate3 requires --auto-gate1 on')
if options.gate3_initial & ~0x3fff:
    parser.error('--gate3-initial must fit in 14 bits')
if options.gate3_initial and options.auto_gate3 != 'on':
    parser.error('--gate3-initial requires --auto-gate3 on')
if options.auto_gate1 and options.auto_gate0 != 'on':
    parser.error('--auto-gate1 requires --auto-gate0 on')
if options.gate1_initial & ~0x3c:
    parser.error('--gate1-initial uses unsupported bits')
if options.gate1_initial and options.auto_gate1 != 'on':
    parser.error('--gate1-initial requires --auto-gate1 on')
if options.auto_gate0 and options.aon_matrix != 'all':
    parser.error('--auto-gate0 requires --aon-matrix all')
if not 0 <= options.gate0_initial <= 0xffffffff:
    parser.error('--gate0-initial must be an unsigned 32-bit word')
if options.gate0_initial and options.auto_gate0 != 'on':
    parser.error('--gate0-initial requires --auto-gate0 on')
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
            if options.auto_gate0:
                program = 'autogate0/qemu-autogate0'
            if options.auto_gate1:
                program = 'autogate1/qemu-autogate1'
            if options.auto_gate3:
                program = 'autogate3/qemu-autogate3'
            if options.rc100m:
                program = 'rc100m/qemu-rc100m'
            if options.v3_stage is not None:
                program = 'i2c4lab/qemu-i2c4lab' if options.i2c4 else 'v3regs/qemu-v3regs'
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
print('Payload SHA256:', hashlib.sha256(payload).hexdigest())
fds = [os.memfd_create(name) for name in ('uboot','uart0','uart1')]
with os.fdopen(os.dup(fds[0]), 'wb') as target:
    target.write(payload)
os.lseek(fds[0], 0, 0)
rom, uart0, uart1 = [f'/proc/self/fd/{fd}' for fd in fds]
if options.v3gpio:
    program = 'gpiolab/qemu-gpiolab'
if options.emmc:
    program = 'keylab/qemu-keylab' if options.gpio_inputs else 'sdhclab/qemu-sdhclab'
if options.v3pwm:
    program = 'pwmlab/qemu-pwmlab'
print('QEMU SHA256:', hashlib.sha256(Path(program).read_bytes()).hexdigest())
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
if options.v3gpio == 'on':
    args[args.index('-machine') + 1] += ',v3gpio=on'
if options.gpio_inputs:
    args.extend(['-global', 'k706-aon-gates.gpio-inputs=' + options.gpio_inputs])
if options.v3pwm == 'on':
    args[args.index('-machine') + 1] += ',v3pwm=on'
if options.i2c4 == 'on':
    args[args.index('-machine') + 1] += ',i2c4=on'
if options.v3_stage is not None:
    args[args.index('-machine') + 1] += ',v3-regs=on'
    args.extend(['-global', f'k706-v3-regs.stage={options.v3_stage}',
                 '-global', f'k706-v3-regs.initial={options.dvfs_initial}'])
if options.rc100m == 'on':
    args.extend(['-global', 'k706-aon-gates.rc100m-lab=on',
                 '-global', f'k706-aon-gates.rc100m-initial={options.rc_initial:#x}'])
if options.auto_gate3 == 'on':
    args.extend(['-global', 'k706-aon-gates.auto-gate3-lab=on',
                 '-global', f'k706-aon-gates.auto-gate3-initial={options.gate3_initial:#x}'])
if options.auto_gate1 == 'on':
    args.extend(['-global', 'k706-aon-gates.auto-gate1-lab=on',
                 '-global', f'k706-aon-gates.auto-gate1-initial={options.gate1_initial:#x}'])
if options.auto_gate0 == 'on':
    args.extend(['-global', 'k706-aon-gates.auto-gate0-lab=on',
                 '-global', f'k706-aon-gates.auto-gate0-initial={options.gate0_initial:#x}'])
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


EMMC_BOOT = 4 * 1024 * 1024
EMMC_USER = 4 * 1024 * 1024 * 1024
SYSDUMP_START = 2048


def synthetic_gpt():
    """Return primary and backup GPT data with one empty sysdumpdb partition."""
    sectors = EMMC_USER // 512
    # Fixed test identifiers, not values from a radio.
    entry_data = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le
    entry_data += uuid.UUID(int=0x4b373036).bytes_le
    entry_data += struct.pack('<QQQ', SYSDUMP_START, SYSDUMP_START + 20479, 0)
    entry_data += 'sysdumpdb'.encode('utf-16-le').ljust(72, b'\0')
    table = entry_data.ljust(128 * 128, b'\0')

    def header(current, backup, table_lba):
        fields = [b'EFI PART', 0x10000, 92, 0, 0, current, backup, 34, sectors - 34,
                  uuid.UUID(int=0x4b373037).bytes_le, table_lba, 128, 128, zlib.crc32(table)]
        raw = struct.pack('<8sIIIIQQQQ16sQIII', *fields)
        fields[3] = zlib.crc32(raw)
        return struct.pack('<8sIIIIQQQQ16sQIII', *fields).ljust(512, b'\0')

    mbr = bytearray(512)
    mbr[446:462] = struct.pack('<B3sB3sII', 0, b'\0\2\0', 0xee, b'\xff' * 3, 1, sectors - 1)
    mbr[510:512] = b'\x55\xaa'
    primary = bytes(mbr) + header(1, sectors - 1, 2) + table
    backup = table + header(sectors - 1, 1, sectors - 33)
    return primary, (sectors - 33) * 512, backup


card_fd = None
if options.emmc in ('blank', 'gpt'):
    card_fd = os.memfd_create('emmc')
    fds.append(card_fd)
    # Layout used by the QEMU eMMC model: boot0, boot1, then the user area.
    os.ftruncate(card_fd, 2 * EMMC_BOOT + EMMC_USER)
    if options.emmc == 'gpt':
        primary, backup_offset, backup = synthetic_gpt()
        os.pwrite(card_fd, primary, 2 * EMMC_BOOT)
        os.pwrite(card_fd, backup, 2 * EMMC_BOOT + backup_offset)
    args.extend(['-drive', f'if=sd,index=0,format=raw,file=/proc/self/fd/{card_fd}'])


def card_digest():
    """Hash the allocated parts of the sparse card and their positions."""
    digest = hashlib.sha256()
    size = os.fstat(card_fd).st_size
    offset = 0
    while offset < size:
        try:
            start = os.lseek(card_fd, offset, os.SEEK_DATA)
        except OSError:
            break
        offset = os.lseek(card_fd, start, os.SEEK_HOLE)
        data = os.pread(card_fd, offset - start, start)
        if any(data):
            digest.update(start.to_bytes(8, 'little') + data)
    return digest.digest()


if card_fd is not None:
    card_before = card_digest()
if options.emmc:
    print('Synthetic eMMC:', options.emmc, '(RAM only)')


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
auto_gate_events = []
gate1_events = []
gate3_events = []
rc_events = []
v3_events = []
i2c4_events = []
v3gpio_events = []
pwm_events = []
storage_only = {}
pin_records = bytearray()

def collect():
    if options.tmr2:
        global timer_loads
        for line in proc.stderr:
            if line.startswith((b'sprd-glb ', b'sprd-dsi: register', b'sprd-dpu: register')):
                window, _, rest = line.decode(errors='replace').partition(': register ')
                storage_only.setdefault(window.split()[-1], []).append(rest.split()[0])
            if line.startswith(b'PIN trace +') and len(pin_records) < 0xab8:
                offset, data = line.split()[2:4]
                pin_records.extend(int(offset, 16).to_bytes(4, 'little'))
                pin_records.extend(int(data, 16).to_bytes(4, 'little'))
            if line.startswith(b'V3PWM') and len(pwm_events) < 100:
                pwm_events.append(line.strip().decode())
            if line.startswith(b'V3GPIO ') and len(v3gpio_events) < 100:
                v3gpio_events.append(line.strip().decode())
            if line.startswith((b'I2C4', b'AP APB EB ')) and len(i2c4_events) < 80:
                i2c4_events.append(line.strip().decode())
            if line.startswith(b'V3REG ') and len(v3_events) < 128:
                v3_events.append(line.strip().decode())
            if line.startswith(b'RC100M ') and len(rc_events) < 3:
                rc_events.append(line.strip().decode())
            if line.startswith(b'AUTO_GATE3 ') and len(gate3_events) < 3:
                gate3_events.append(line.strip().decode())
            if line.startswith(b'AUTO_GATE1 ') and len(gate1_events) < 3:
                gate1_events.append(line.strip().decode())
            if line.startswith(b'AUTO_GATE0 ') and len(auto_gate_events) < 5:
                auto_gate_events.append(line.strip().decode())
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
    blocks = command('query-block')
    if len(blocks) != (card_fd is not None):
        raise RuntimeError('Unexpected block device')
    if blocks and blocks[0]['inserted']['image']['filename'] != f'/proc/self/fd/{card_fd}':
        raise RuntimeError('Block device is not the synthetic card')
    print('Block devices:', [block['device'] for block in blocks])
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
        for _ in range(24 if options.emmc else 7):
            if not (0x80000000 <= fp <= 0x9ffffff0 and fp % 16 == 0):
                break
            parent, link = read_words(fp, 2)
            callers.append(hex(link))
            if parent <= fp:
                break
            fp = parent
        print('Saved links:', callers)
    if card_fd is not None:
        header_offset = 2 * EMMC_BOOT + SYSDUMP_START * 512
        header = os.pread(card_fd, 512, header_offset)
        os.pwrite(card_fd, b'\0' * 512, header_offset)
        other_changes = card_digest() != card_before
        print('Dump header written by V3:', header.rstrip(b'\0').hex() or 'none')
        print('Other eMMC changes:', other_changes)
    command('quit')
finally:
    if proc.poll() is None and sys.exc_info()[0] is not None:
        proc.terminate()
    proc.stdin.close()
    proc.wait(timeout=11)
    reader.join(timeout=1)
    uart_log = os.pread(fds[2], 65536, 0)
    for fd in fds[1:3]:
        print('UART bytes:',os.fstat(fd).st_size,
              os.pread(fd,8000,0).decode(errors='replace').replace('\r', '') if options.emmc else os.pread(fd,320,0))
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
if options.auto_gate0:
    expected = []
    if options.auto_gate0 == 'on':
        initial = options.gate0_initial
        selected = initial | 0x80000804
        released = selected & 0xffffeffd
        expected = [f'AUTO_GATE0 read {initial:08x}', f'AUTO_GATE0 write {selected:08x}',
                    f'AUTO_GATE0 read {selected:08x}', f'AUTO_GATE0 write {released:08x}']
    print('AUTO_GATE_CTRL0 events:', auto_gate_events)
    if auto_gate_events != expected:
        raise RuntimeError('Unexpected AUTO_GATE_CTRL0 access order or value')
    print('Verified V3 AUTO_GATE_CTRL0:', options.auto_gate0)
if options.auto_gate1:
    expected = []
    if options.auto_gate1 == 'on':
        initial = options.gate1_initial
        final = (initial & 0x30) | 0x08
        expected = [f'AUTO_GATE1 read {initial:08x}', f'AUTO_GATE1 write {final:08x}']
    print('AUTO_GATE_CTRL1 events:', gate1_events)
    if gate1_events != expected:
        raise RuntimeError('Unexpected CTRL1 access sequence or value')
    print('Verified V3 AUTO_GATE_CTRL1:', options.auto_gate1)
if options.auto_gate3:
    expected = []
    if options.auto_gate3 == 'on':
        expected = [f'AUTO_GATE3 read {options.gate3_initial:08x}',
                    'AUTO_GATE3 write 00003fff']
    print('AUTO_GATE_CTRL3 events:', gate3_events)
    if gate3_events != expected:
        raise RuntimeError('Unexpected CTRL3 read/write sequence')
    print('Verified V3 AUTO_GATE_CTRL3:', options.auto_gate3)
if options.rc100m:
    expected = []
    if options.rc100m == 'on':
        initial = options.rc_initial
        final = (initial & 0x1fffff80) | 1
        expected = [f'RC100M read {initial:08x}', f'RC100M write {final:08x}']
    print('RC100M_CFG events:', rc_events)
    if rc_events != expected:
        raise RuntimeError('Unexpected RC100M_CFG read/write sequence')
    print('Verified V3 RC100M_CFG:', options.rc100m)
if options.v3_stage is not None:
    expected = []
    ports = [(0x322a00a4, 7), (0x322a802c, 3), (0x7170003c, 3)]
    for address, mask in ports[:options.v3_stage]:
        word = options.dvfs_initial & mask
        expected.extend([f'V3REG R {address:08x} {word:08x}',
                         f'V3REG W {address:08x} {(word & 4) | 1:08x}'])
    # Ordered stores and RMW pairs from the V3 instruction stream, not POR data.
    sequence = [
        (0x322a0128, None, 0x924924),
        (0x322a0124, None, 0x924924),
        (0x323c00d8, None, 0x362),
        (0x323c00d4, None, 0x331),
        (0x323c00d0, None, 0x2f1),
        (0x323c00cc, None, 0x2b0),
        (0x323c00c8, None, 0x270),
        (0x322a82cc, 0, 0x0),
        (0x322a00e8, 0, 0x110),
        (0x322a8214, None, 0x2),
        (0x322a8224, None, 0x1),
        (0x327d022c, 0, 0x70),
        (0x20200090, None, 0x3),
    ]
    for address, before, after in sequence[:max(0, options.v3_stage - 3)]:
        if before is not None:
            expected.append(f'V3REG R {address:08x} {before:08x}')
        expected.append(f'V3REG W {address:08x} {after:08x}')
    print('V3 DVFS events:', v3_events)
    if v3_events != expected:
        raise RuntimeError('Unexpected V3 DVFS transactions')
    print('Verified DVFS pairs:', len(ports[:options.v3_stage]))
    print('Verified V3 transactions:', len(expected))

if options.i2c4:
    port_events = []
    for event in i2c4_events:
        if event.startswith('AP APB EB '):
            old, new = (int(event.split()[index], 16) for index in (4, 6))
            if (old ^ new) & (1 << 13):
                port_events.append('enable' if new & (1 << 13) else 'disable')
        else:
            port_events.append(event)
    print('V3GPIO events:', v3gpio_events)
    print('PWM events:', pwm_events)
    # Windows shared with the Android profiles accept any access. Never count
    # these registers as verified behaviour.
    for window, offsets in storage_only.items():
        print(f'Storage only, not verified: {window} {len(offsets)} registers:', ' '.join(offsets))
    print('I2C4 trace:', port_events)
    initialization = [
        'enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c',
        'I2C4 +0x24 <- 00000000', 'I2C4 +0x28 <- 00000068',
        'I2C4 +0x2c <- 00000001', 'I2C4 +0x00 <- 00082006', 'disable',
    ]
    cycles = 3 if options.i2c4 == 'on' else 0
    if options.v3_stage == 16:
        assert port_events == (initialization * cycles if cycles else ['enable'])
        print('Verified I2C4 initializations:', cycles)
    else:
        assert not port_events

if options.v3gpio:
    expected_gpio = [
        'V3GPIO R 384 0000', 'V3GPIO W 384 1000',
        'V3GPIO R 388 0000', 'V3GPIO W 388 0000',
        'V3GPIO R 384 1000', 'V3GPIO W 384 3000',
        'V3GPIO R 388 0000', 'V3GPIO W 388 0000',
        'V3GPIO R 284 0000', 'V3GPIO W 284 0100',
        'V3GPIO R 288 0000', 'V3GPIO W 288 0000',
    ]
    if card_fd is not None and options.v3gpio == 'on':
        # With storage, V3 goes on to scan its keys and reads an undriven input.
        if options.gpio_inputs:
            levels = dict(item.split('=') for item in options.gpio_inputs.split(':'))
            if set(levels) != {'88', '124', '125'}:
                raise RuntimeError('This trace needs lines 88, 124 and 125')
            bank7 = (levels['124'] == '1') << 12 | (levels['125'] == '1') << 13
            bank5 = (levels['88'] == '1') << 8
            scan = ['V3GPIO R 384 3000', f'V3GPIO R 380 {bank7:04x}'] * 2
            scan += ['V3GPIO R 284 0100', f'V3GPIO R 280 {bank5:04x}']
            # V3 repeats the scan up to ten times while no key is pressed.
            expected_gpio += scan * (1 if '0' in levels.values() else 10)
            if options.v3pwm == 'on':
                # Panel power lines 46, 28, 86, 51 and 50; then a DATA read-modify-write
                # of bank 3 while line 50 is still an undriven input.
                expected_gpio += [
                    'V3GPIO R 104 0000', 'V3GPIO W 104 4000', 'V3GPIO R 84 0000', 'V3GPIO W 84 1000',
                    'V3GPIO R 284 0100', 'V3GPIO W 284 0140', 'V3GPIO R 184 0000', 'V3GPIO W 184 0008',
                    'V3GPIO R 184 0008', 'V3GPIO W 184 000c', 'V3GPIO R 188 0000', 'V3GPIO W 188 0008',
                    'V3GPIO unknown inputs +180 0004']
        else:
            expected_gpio += ['V3GPIO R 384 3000', 'V3GPIO unknown inputs +380 3000']
    assert v3gpio_events == (expected_gpio if options.v3gpio == 'on' else [])
    print('Verified GPIO transactions:', len(v3gpio_events))

if options.emmc:
    uart_text = uart_log.decode(errors='replace')
    first_lines = b''.join(fault).decode(errors='replace')
    if options.emmc == 'absent':
        assert 'mmc_init: -17' in uart_text and 'mmc_init: 0' not in uart_text
        assert 'FAR 0x8\n' in first_lines and 'ELR 0x9f029524' in first_lines
    else:
        assert 'mmc_init: 0,' in uart_text and 'mmc_init: -' not in uart_text
        assert ('sysdumpdb: read header from sysdumpdb error' in uart_text) == (options.emmc == 'blank')
        assert ('is_partition_ok : 1' in uart_text) == (options.emmc == 'gpt')
        if options.gpio_inputs:
            # Later keys win in V3: 88 and 124 select recovery over 125.
            recovery = '0' in (levels['88'], levels['124'])
            boot_mode = 3 if recovery else 17 if levels['125'] == '0' else 2
            assert f'\nenter boot mode {boot_mode}\r' in uart_text
            if options.v3pwm == 'on':
                assert 'preset vcom-pwm power on. pwm_index=1  level=170' in uart_text
                assert 'FAR 0x32070180\n' in first_lines and 'ELR 0x9f035538' in first_lines
                assert pwm_events == [
                    'V3PWMCLK R 1 0', 'V3PWMCLK W 1 1',
                    'V3PWM W 20 0003', 'V3PWM W 24 00ff', 'V3PWM W 28 00aa',
                    'V3PWM output 1 enable=0 duty=170/255 prescale=3 clock=26000000 Hz',
                    'V3PWM W 30 ffff', 'V3PWM W 34 ffff', 'V3PWM W 38 0001',
                    'V3PWM output 1 enable=1 duty=170/255 prescale=3 clock=26000000 Hz']
                print('Verified V3 VCOM preset on PWM1: 170/255')
            else:
                assert 'FAR 0x3208023c\n' in first_lines and 'ELR 0x9f0040ac' in first_lines
                assert not pwm_events
            print('Verified V3 boot mode:', boot_mode)
        else:
            assert 'FAR 0x32070380\n' in first_lines and 'ELR 0x9f0356b8' in first_lines
        # V3 stores its default flag (mini dump) when the header is empty.
        flags = b'\0' * 8 + b'\4' if options.emmc == 'gpt' else b''
        assert header == flags.ljust(512, b'\0') and not other_changes
    print('Verified V3 eMMC case:', options.emmc)
