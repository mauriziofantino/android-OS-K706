"""Offline smoke boot. No disks, no firmware passthrough, no network, no debug listeners."""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import os
import platform
import shutil
import stat
import struct
import subprocess
import tempfile
import time
import zipfile

BASE = Path(__file__).resolve().parents[1]
LOCAL = BASE / 'Local'
IMAGE_HASH = '77bf0848e2a8d6bf76fadafd8386c608f63f87681adb2c63af41906fa73d7304'


def make_init():
    """Generate a freestanding AArch64 ELF, including a Binder ABI smoke test.

    Uses the Linux arm64 syscall ABI, not a shell or an Android userspace.
    Two page-aligned LOADs: executable code (RX) and literals/scratch (RW).
    """
    base = 0x400000
    data = bytearray()
    code = []
    fixups = []
    labels = {}

    def literal(raw):
        address = base + 0x1000 + len(data)
        data.extend(raw + b'\0')
        data.extend(bytes(-len(data) % 8))
        return address

    def mov(reg, value):
        # movz Wd, imm16 / movk Wd, imm16, lsl #16
        code.append(0x52800000 | ((value & 0xffff) << 5) | reg)
        if value >> 16:
            code.append(0x72a00000 | (((value >> 16) & 0xffff) << 5) | reg)

    def syscall(nr, *args):
        for index, arg in enumerate(args):
            if arg is not None:
                mov(index, arg)
        mov(8, nr)
        code.append(0xd4000001)  # svc #0

    def branch_to(label, opcode):
        fixups.append((len(code), label))
        code.append(opcode)

    def check(label):
        code.append(0xf100001f)  # cmp x0,#0
        branch_to(label, 0x5400000b)  # b.lt

    def say(message):
        raw = ('K706:' + message + '\n').encode('ascii')
        # Copy saved tty fd from w19 to w0
        code.append(0x2a1303e0)
        syscall(64, None, literal(raw), len(raw))

    def open_dev(path):
        syscall(56, 0, literal(path), 2, 0)  # openat: absolute path

    open_dev(b'/dev/ttyAMA0')
    code.append(0x2a0003f3)  # mov w19,w0
    say('INIT-AARCH64')
    fs = literal(b'binder')
    syscall(40, fs, literal(b'/binderfs'), fs, 0, 0)
    check('mount-failed')
    say('BINDERFS-MOUNTED')
    open_dev(b'/binderfs/binder-control')
    check('control-failed')
    # _IOWR('b', 1, struct binderfs_device) = 0xc1086201 (264 bytes)
    device = literal(b'k706bus'.ljust(264, b'\x00'))
    syscall(29, None, 0xc1086201, device)
    check('add-failed')
    open_dev(b'/binderfs/k706bus')
    check('device-failed')
    version = literal(b'\0' * 8)
    syscall(29, None, 0xc0046209, version)
    check('ioctl-failed')
    mov(1, version)
    code.extend([0xb9400020, 0x7100201f])  # ldr w0,[x1]; cmp w0,#8
    branch_to('version-failed', 0x54000001)  # b.ne
    say('BINDER-PROTOCOL-8')
    failures = ('mount-failed', 'control-failed', 'add-failed', 'device-failed',
                'ioctl-failed', 'version-failed')
    for label in ('success', *failures):
        labels[label] = len(code)
        say(label)
        syscall(142, 0xfee1dead, 0x28121969, 0x4321fedc, 0)  # guest power-off
        code.append(0x14000000)  # No fall-through if reboot is unavailable.
    for index, label in fixups:
        code[index] |= (labels[label] - index) << 5
    opcodes = struct.pack('<%dI' % len(code), *code)
    entry = 64 + 2 * 56
    if entry + len(opcodes) > 4096 or len(data) > 4096:
        raise ValueError('Segment overflow')
    ident = b'\x7fELF\x02\x01\x01'.ljust(16, b'\0')
    header = struct.pack('<16sHHIQQQI6H', ident, 2, 183, 1, base + entry, 64, 0, 0,
                         64, 56, 2, 0, 0, 0)
    for addr, length, flags in ((0, entry + len(opcodes), 5), (4096, len(data), 6)):
        header += struct.pack('<II6Q', 1, flags, addr, base + addr, base + addr,
                              length, length, 4096)
    return (header + opcodes).ljust(4096, b'\x00') + data


def ramdisk():
    output = bytearray()
    entries = [
        ('dev', stat.S_IFDIR | 0o755, b'', 0, 0),
        ('dev/console', stat.S_IFCHR | 0o600, b'', 5, 1),
        ('dev/ttyAMA0', stat.S_IFCHR | 0o600, b'', 204, 64),
        ('binderfs', stat.S_IFDIR | 0o755, b'', 0, 0),
        ('init', stat.S_IFREG | 0o755, make_init(), 0, 0),
        ('TRAILER!!!', 0, b'', 0, 0),
    ]
    for inode, (name, mode, payload, major, minor) in enumerate(entries, start=1):
        fields = (inode, mode, 0, 0, 1, 0, len(payload), 0, 0, major, minor, len(name) + 1, 0)
        output += b'070701' + ''.join(f'{f:08x}' for f in fields).encode()
        for raw in (name.encode() + b'\0', payload):
            output += raw
            output += bytes(-len(output) % 4)
    return gzip.compress(output, mtime=0)


def guest_args(qemu, kernel, rd, kvm=False):
    model = 'virt,gic-version=host' if kvm else 'virt,gic-version=3'
    return [str(qemu), '-machine', model, '-accel', 'kvm' if kvm else 'tcg',
            '-cpu', 'host' if kvm else 'max', '-smp', '2', '-m', '1024', '-display', 'none',
            '-no-reboot', '-nodefaults', '-nic', 'none', '-serial', 'stdio', '-monitor', 'none',
            '-kernel', str(kernel), '-initrd', str(rd), '-append',
            'console=ttyAMA0,115200 earlycon=pl011,0x9000000 loglevel=7 rdinit=/init panic=-1']


def check_accel(kvm):
    if kvm:
        if platform.system() != 'Linux' or platform.machine() != 'aarch64':
            raise RuntimeError('ARM64 KVM needs a native ARM64 Linux host, not x86-64')
        if not os.access('/dev/kvm', os.R_OK | os.W_OK):
            raise RuntimeError('No accessible KVM; stop without altering permissions')
        if os.sysconf('SC_PAGE_SIZE') != 4096:
            raise RuntimeError('The qualified host profile requires 4 KiB pages')
    if os.name == 'nt':
        binary = LOCAL / 'qemu' / 'qemu-system-aarch64.exe'
        expected = '399ac9b06da6f18c88759b8bd7cb92e25af2f10f65cea6be2e9856f361726de4'
        if hashlib.sha256(binary.read_bytes()).hexdigest() != expected:
            raise RuntimeError('Unexpected portable QEMU')
    else:
        path = shutil.which('qemu-system-aarch64')
        if not path:
            raise RuntimeError('Requires an existing ARM64 system QEMU')
        binary = Path(path)
    return binary


def smoke(kvm=False):
    qemu = check_accel(kvm)
    (LOCAL / 'tmp').mkdir(parents=True, exist_ok=True)
    kernel = LOCAL / 'Image'
    raw = kernel.read_bytes()
    if hashlib.sha256(raw).hexdigest() != IMAGE_HASH:
        raise ValueError('Wrong GKI Image')
    config = gzip.decompress(raw.split(b'IKCFG_ST', 1)[1].split(b'IKCFG_ED', 1)[0])
    for option in (b'CONFIG_ANDROID_BINDER_IPC=y', b'CONFIG_ANDROID_BINDERFS=y',
                   b'CONFIG_SECURITY_SELINUX=y', b'CONFIG_SERIAL_AMBA_PL011_CONSOLE=y'):
        if option not in config.splitlines():
            raise ValueError(option)
    initrd = ramdisk()
    expected = 'bdf424c9b0c5428bd2c9fd6310d5ab84780f4f3238c2771745ecb2e73d4a4123'
    # CPython/zlib may vary the gzip OS byte. Check the decompressed CPIO
    # independently so a differing packer is not mistaken for a new program.
    cpio_hash = hashlib.sha256(gzip.decompress(initrd)).hexdigest()
    if cpio_hash != '1d6cab90195a85597e99084d1cecc867ade2d2051658e3c671a1e2402649368d':
        raise ValueError('Different diagnostic payload')
    label = time.strftime('arm64/%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + str(os.getpid())
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as scratch:
        rd = Path(scratch) / 'initrd'
        rd.write_bytes(initrd)
        args = guest_args(qemu, kernel, rd, kvm)
        start = time.monotonic()
        try:
            child = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, cwd=LOCAL, timeout=75,
                                   env=dict(os.environ, TMP=scratch, TEMP=scratch))
            stream = child.stdout
            rc = child.returncode
        except subprocess.TimeoutExpired as exc:
            stream = exc.stdout or b''
            rc = 'timeout'
    required = (b'Linux version 6.12.38-android16-', b'K706:INIT-AARCH64',
                b'K706:BINDERFS-MOUNTED', b'K706:BINDER-PROTOCOL-8', b'K706:success')
    good = rc == 0 and all(s in stream for s in required) and b'Kernel panic' not in stream
    result = {
        'test': 'T-PI' if kvm else 'T-ARM',
        'target': 'B / ARM KVM' if kvm else 'A / QEMU virt ARM64',
        'hardware': 'PL011 + host GIC' if kvm else 'virtual PL011 + GICv3',
        'host': [platform.system(), platform.release(), platform.machine(), platform.python_version()],
        'qemu_version': subprocess.check_output([qemu, '--version'], text=True, timeout=12).splitlines()[0],
        'cpio_sha256': cpio_hash,
        'identical_compressed_stream': hashlib.sha256(initrd).hexdigest() == expected,
        'guest': '6.12.38-android16-5 / custom PID 1', 'mcu': 'absent',
        'limits': 'No Android framework, disk, network, UMS512 or timing claim',
        'cmd': args, 'host_seconds': time.monotonic() - start, 'return': rc,
        'image_hash': IMAGE_HASH, 'ramdisk_hash': hashlib.sha256(initrd).hexdigest(),
        'qemu_hash': hashlib.sha256(qemu.read_bytes()).hexdigest(),
        'script_hash': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'passed': good, 'record': label,
    }
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(label + '/console.log', stream)
        archive.writestr(label + '/guest.config', config)
        archive.writestr(label + '/initrd.gz', initrd)
        archive.writestr(label + '/result.json', json.dumps(result, indent=2))
    print(stream.decode('utf-8', 'replace')[-1700:])
    print(json.dumps(result, indent=2))
    return good


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--kvm', action='store_true', help='native ARM64 Linux host only')
    parser.add_argument('--plan', action='store_true', help='show command template; no VM is opened')
    args = parser.parse_args()
    if args.plan:
        print(json.dumps(guest_args('qemu-system-aarch64', 'Image', '<private scratch>/initrd', args.kvm)))
    else:
        raise SystemExit(0 if smoke(args.kvm) else 1)
