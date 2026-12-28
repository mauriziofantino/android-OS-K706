"""Offline AArch64 cross-build and two-UART GKI ↔ original MCU acceptance test.

Only the second guest PL011 connects to the local firmware engine by a loopback
serial channel. First UART logs to a file. No physical IO, guest NIC or external host.
"""
import argparse
import ctypes
import gzip
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from Emulation.arm64 import IMAGE_HASH
from Automotive.qf import command, Decoder
from MCU.runtime import FirmwareLink, known

LOCAL = BASE / 'Local'
RUNS = LOCAL / 'S2.zip'
DT = BASE.parent / 'ROCO_K706_Backup_V3/Kernel/device-tree'
QEMU_HASH = '399ac9b06da6f18c88759b8bd7cb92e25af2f10f65cea6be2e9856f361726de4'
FDT_HASH = '964095b4d3cdfb457394da652092c8e0a3a7bedfb05df3035343b722538678ce'
VERSION = 'QF05.V02.13.20251124.004121'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def contract_inputs():
    # Retain only properties used by the board validator. No chosen/bootargs,
    # calibration or identifiers. Read-only on original DT, writes only to RAM.
    result = {}
    for key in ['compatible', 'psci/compatible', 'psci/method', 'timer/compatible', 'timer/interrupts',
                'memory/reg', 'aliases/serial0', 'aliases/serial1', 'sound@0/compatible',
                'audio-sipc/compatible', 'soc/agcp/vbc@33480000/compatible']:
        result[key] = (DT / key).read_bytes()

    def add(node, *keys):
        for key in keys:
            field = node + '/' + key
            result[field] = (DT / field).read_bytes()

    for index in range(8):
        add('cpus/cpu@' + format(index << 8, 'x'), 'compatible', 'reg')
    add('interrupt-controller@12000000', 'compatible', 'reg')
    for address in ['70000000', '70100000']:
        add('soc/ap-apb/serial@' + address, 'compatible', 'reg', 'interrupts', 'clock-names', 'status')
    for address in ['20200000', '32080000']:
        add('soc/clock-controller@' + address, 'compatible')
    add('soc/pmu-gate', 'compatible')
    add('soc/ap-apb/sdio@71400000', 'compatible', 'reg', 'bus-width', 'non-removable', 'vmmc-supply')
    adi = 'soc/aon/spi@32100000'
    pmic = adi + '/pmic@0'
    regulators = pmic + '/power-controller@1800'
    for group in [adi, pmic, regulators, pmic + '/hw_reset@1bc0']:
        add(group, 'compatible')
    for name in ['DCDC_GPU', 'LDO_VDDEMMCCORE']:
        add(regulators + '/' + name, 'phandle')
    add('soc/mm/gpu@60000000', 'compatible', 'gpu-supply')
    add('soc/ap-ahb/dpu@20300000', 'sprd,ip', 'iommus')
    add('soc/ap-ahb/iommu@20300000', 'compatible', 'iova-base', 'iova-size', 'phandle')
    add('soc/ap-ahb/dsi@20400000', 'sprd,ip')
    panel = 'lcds/hx8279_sl101pm32d1720_b06_wuxga'
    add(panel, 'sprd,dsi-lane-number', 'sprd,initial-command',
        'sprd,sleep-in-command', 'sprd,sleep-out-command')
    add(panel + '/display-timings/timing0', 'hactive', 'vactive', 'clock-frequency')
    return result


def pack_tree(properties):
    # Input for read-only tests. Never pass either reduced tree as the machine's DTB.
    strings = bytearray()
    structure = bytearray()
    nodes = {'': {}}
    for name, content in sorted(properties.items()):
        steps = name.split('/')
        subtree = nodes
        for node in steps[:-1]:
            subtree = subtree.setdefault(node, {'': {}})
        subtree[''][steps[-1]] = content

    def emit(value):
        structure.extend(struct.pack('>I', value))

    def align():
        structure.extend(bytes(-len(structure) % 4))

    def write_node(name, node):
        emit(1)
        structure.extend(name.encode() + b'\0')
        align()
        for key, value in node[''].items():
            emit(3)
            emit(len(value))
            emit(len(strings))
            strings.extend(key.encode() + b'\0')
            structure.extend(value)
            align()
        for child, other in node.items():
            if child:
                write_node(child, other)
        emit(2)

    write_node('', nodes)
    emit(9)
    head = struct.pack('>10I', 0xd00dfeed, 56 + len(structure) + len(strings),
                       56, 56 + len(structure), 40, 17, 16, 0, len(strings), len(structure))
    data = head + bytes(16) + structure + strings
    if os.name == 'nt':
        library = LOCAL / 'qemu/libfdt-1.dll'
        ensure(sha(library.read_bytes()) == FDT_HASH, 'libfdt mismatch')
        with os.add_dll_directory(str(library.parent)):
            lib = ctypes.CDLL(str(library))
            verify = lib.fdt_check_full
            verify.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            verify.restype = ctypes.c_int
            ensure(verify(ctypes.create_string_buffer(data), len(data)) == 0, 'invalid test tree')
    return data


def compile_arm(folder, record):
    if os.name == 'nt':
        default = Path(os.environ['ProgramFiles']) / 'Microsoft Visual Studio/18/Community/VC/Tools/Llvm/x64/bin'
        tools = Path(os.environ.get('K706_LLVM', default))
        cc = tools / 'clang.exe'
        ld = tools / 'ld.lld.exe'
    else:
        cc = 'clang'
        ld = 'ld.lld'

    def build(args):
        argv = [str(arg) for arg in args]
        child = subprocess.run(argv, cwd=folder, stdin=subprocess.DEVNULL, timeout=40,
                               text=True, capture_output=True, env=dict(os.environ, TMP=str(folder),
                               TEMP=str(folder), TMPDIR=str(folder)))
        record['build'].append(dict(argv=argv, code=child.returncode, out=child.stdout, err=child.stderr))
        ensure(child.returncode == 0, child.stderr)

    build([cc, '--version'])
    build([ld, '--version'])
    for file, target in [('BSP/k706_board.c', 'k706.o'), ('Emulation/serial_init.c', 'init.o')]:
        record['sources'][file] = sha((BASE / file).read_bytes())
        build([cc, '--target=aarch64-linux-gnu', '-ffreestanding', '-fno-stack-protector',
               '-fno-builtin', '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables',
               '-mgeneral-regs-only', '-march=armv8-a', '-O2', '-Wall', '-Wextra', '-Werror',
               '-c', BASE / file, '-o', target])
        blob = (folder / target).read_bytes()
        ensure(blob[:4] == b'\x7fELF' and struct.unpack_from('<HH', blob, 16) == (1, 183), 'not ARM64 ET_REL')
    build([ld, '-m', 'aarch64elf', '-static', '-e', '_start', '--no-undefined',
           '-z', 'noexecstack', 'init.o', 'k706.o', '-o', 'init'])
    program = (folder / 'init').read_bytes()
    ensure(struct.unpack_from('<HH', program, 16) == (2, 183), 'not ARM64 executable')
    return program


def ramdisk(program, dt, bad, bad_panel):
    output = bytearray()
    entries = [
        ('dev', stat.S_IFDIR | 0o755, b'', 0, 0),
        ('dev/console', stat.S_IFCHR | 0o600, b'', 5, 1),
        ('dev/ttyAMA0', stat.S_IFCHR | 0o600, b'', 204, 64),
        ('dev/ttyAMA1', stat.S_IFCHR | 0o600, b'', 204, 65),
        ('stock.dtb', stat.S_IFREG | 0o400, dt, 0, 0),
        ('swapped.dtb', stat.S_IFREG | 0o400, bad, 0, 0),
        ('badpanel.dtb', stat.S_IFREG | 0o400, bad_panel, 0, 0),
        ('init', stat.S_IFREG | 0o755, program, 0, 0),
        ('TRAILER!!!', 0, b'', 0, 0),
    ]
    for inode, (name, mode, payload, major, minor) in enumerate(entries, 1):
        fields = (inode, mode, 0, 0, 1, 0, len(payload), 0, 0, major, minor, len(name) + 1, 0)
        output += b'070701' + ''.join(f'{field:08x}' for field in fields).encode('ascii')
        for data in (name.encode('ascii') + b'\0', payload):
            output.extend(data)
            output.extend(bytes(-len(output) % 4))
    return gzip.compress(output, mtime=0)


def exchange(folder, kernel, record, transport, kvm=False):
    mcu = transport.vm
    if os.name == 'nt':
        qemu = LOCAL / 'qemu/qemu-system-aarch64.exe'
        ensure(sha(qemu.read_bytes()) == QEMU_HASH, 'QEMU mismatch')
        ensure(not kvm, 'KVM target requires Linux ARM64')
    else:
        qemu = 'qemu-system-aarch64'
        if kvm:
            ensure(os.uname().machine == 'aarch64' and os.access('/dev/kvm', os.R_OK | os.W_OK), 'KVM not ready')
    channel = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    channel.bind(('127.0.0.1', 0))
    channel.listen(1)
    channel.settimeout(15)
    endpoint = 'tcp:127.0.0.1:' + str(channel.getsockname()[1])
    board = 'virt,gic-version=host' if kvm else 'virt,gic-version=3'
    argv = [str(qemu), '-machine', board, '-accel', 'kvm' if kvm else 'tcg',
            '-cpu', 'host' if kvm else 'max', '-smp', '2', '-m', '1024', '-display', 'none',
            '-no-reboot', '-nodefaults', '-nic', 'none', '-monitor', 'none',
            '-serial', 'file:console.log', '-serial', endpoint, '-kernel', str(kernel),
            '-initrd', 'initrd.gz', '-append', 'console=ttyAMA0,115200 earlycon=pl011,0x9000000 '
            'loglevel=7 rdinit=/init panic=-1']
    record['argv'] = argv
    record['qemu_version'] = subprocess.check_output([qemu, '--version'], text=True,
                                                     timeout=10).splitlines()[0]
    start = time.monotonic()
    proc = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, bufsize=0,
                            env=dict(os.environ, TEMP=str(folder), TMP=str(folder)))
    output = bytearray()
    link = None
    try:
        link, address = channel.accept()
        channel.close()
        ensure(address[0] == '127.0.0.1', 'loopback only')
        link.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        link.settimeout(55)
        expected = [command('boot_complete').encode(), command('volume', 12).encode()]
        for i, request in enumerate(expected):
            packet = bytearray()
            while len(packet) < len(request):
                chunk = link.recv(len(request) - len(packet))
                ensure(chunk, 'guest stopped before request')
                packet.extend(chunk)
                output.extend(chunk)
            ensure(bytes(packet) == request, 'unexpected guest request')
            transport.write(bytes(packet))
            transport.advance(330000)
            ensure(not mcu.reason and not mcu.unknown, 'trapped firmware')
            data = transport.read(4096)
            frames = Decoder('rx').push(data)
            record['wire'].append({'guest_tx': packet.hex(), 'guest_rx': data.hex(),
                                   'decoded': [frame.body.hex() for frame in frames]})
            ensure(len(frames) == (4 if i == 0 else 1), 'response count differs')
            ensure(b''.join(frame.encode() for frame in frames) == data, 'partial or corrupt TX stream')
            for offset in range(0, len(data), 4):
                link.sendall(data[offset:offset + 4])
                time.sleep(0.003)  # host delivery pacing only, not firmware time
        record['return'] = proc.wait(timeout=25)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        channel.close()
        if link is not None:
            link.close()
        record['stderr'] = proc.stderr.read().decode('utf-8', 'replace')
        record['guest_stream'] = output.hex()
        proc.stderr.close()
        record['elapsed'] = time.monotonic() - start
    text = (folder / 'console.log').read_text(encoding='utf-8', errors='replace')
    markers = ['Linux version 6.12.38-android16-', 'K706:STOCK-MASK=00000000',
               'K706:SWAPPED-MASK=00000008', 'K706:BADPANEL-MASK=00002000',
               'K706:BOARD-CONTRACT-OK', 'K706:PL011-1-READY',
               'K706:MCU-VERSION=' + VERSION, 'K706:BOOT-ACK-OK', 'K706:SERIAL-EXCHANGE-OK']
    ensure(all(k in text for k in markers), 'missing guest verification marker')
    ensure(record['return'] == 0 and 'Kernel panic' not in text, 'guest error')
    ensure(bytes(output) == b''.join(expected), 'serial traffic differs')
    ensure(bytes(mcu.uarts[0].read_bytes) == bytes(output), 'guest requests not read by original handler')
    ensure(all(item[3] == 27 for item in mcu.uarts[0].tx_writes), 'unexpected transmitter')
    ensure(mcu.report()['firmware_sha256'] == known('mcu.bin'), 'firmware changed')


def run(only=False, kvm=False):
    record = {'test': 'T-BRIDGE', 'target': 'Pi KVM' if kvm else 'A / QEMU TCG',
              'software': 'Linux ARM64 diagnostic PID1; NOT Android userspace',
              'kernel': '6.12.38 GKI 4K', 'mcu': 'isolated QF05 original via Unicorn',
              'limits': 'profile, not physical. Read-only FDT subset, not kernel driver execution.',
              'build': [], 'generated': {}, 'sources': {}, 'wire': [], 'passed': False}
    for relative in ('MCU/qf05.py', 'MCU/runtime.py', 'Emulation/bridge.py', 'Automotive/qf.py'):
        record['sources'][relative] = sha((BASE / relative).read_bytes())
    tag = 'bridge/' + str(time.time_ns()) + '/'
    vm = None
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as temp:
        folder = Path(temp)
        try:
            elf = compile_arm(folder, record)
            values = contract_inputs()
            record['tree_fields'] = len(values)
            stock = pack_tree(values)
            # Invalid length in an in-memory copy, independent of alias test.
            panel = next(key for key in values if key.endswith('/sprd,initial-command'))
            malformed = dict(values)
            original = values[panel]
            malformed[panel] = original[:2] + bytes([255, 255]) + original[4:]
            bad_panel = pack_tree(malformed)
            values['aliases/serial0'], values['aliases/serial1'] = values['aliases/serial1'], values['aliases/serial0']
            swapped = pack_tree(values)
            (folder / 'initrd.gz').write_bytes(ramdisk(elf, stock, swapped, bad_panel))
            if not only:
                image = LOCAL / 'Image'
                ensure(sha(image.read_bytes()) == IMAGE_HASH, 'unexpected GKI Image')
                transport = FirmwareLink()
                vm = transport.vm
                ensure(vm.main and not vm.reason and not vm.unknown, 'MCU not ready')
                exchange(folder, image, record, transport, kvm)
            record['passed'] = True
        except Exception as exc:
            record['failure'] = repr(exc)
        finally:
            record['compile_only'] = only
            with zipfile.ZipFile(RUNS, 'a', zipfile.ZIP_DEFLATED) as log:
                for path in sorted(folder.iterdir()):
                    if path.name not in ('init', 'k706.o', 'init.o', 'initrd.gz', 'console.log'):
                        continue
                    content = path.read_bytes()
                    record['generated'][path.name] = sha(content)
                    if path.name == 'console.log':
                        lines = content.decode('utf-8', 'replace').splitlines()
                        print('\n'.join(line for line in lines if 'K706:' in line or 'ttyAMA1' in line))
                    log.writestr(tag + path.name, content)
                if vm is not None:
                    log.writestr(tag + 'mcu.json', json.dumps(vm.report()))
                log.writestr(tag + 'result.json', json.dumps(record, indent=2))
    print(tag, 'passed', record['passed'], 'build only', only, 'issue', record.get('failure'))
    if record.get('stderr'):
        print(record['stderr'][-512:])
    return record['passed']


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--compile-only', action='store_true')
    parser.add_argument('--kvm', action='store_true')
    args = parser.parse_args()
    raise SystemExit(not run(args.compile_only, args.kvm))
