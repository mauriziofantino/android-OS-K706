"""Where the threads of a running K706 QEMU spend their time - A10_EMU_KVM_GICV3 diagnostics, ARM64 Linux.

Samples every thread of one QEMU process with ptrace (PTRACE_SEIZE, PTRACE_INTERRUPT, the registers and the
frame-pointer chain, PTRACE_CONT): the same user, no root, no packages, Yama ptrace_scope 0 or an ancestor.
Program counters are named from the symbol table of the QEMU binary (nm) and the shared objects (path and
offset). A vCPU thread interrupted inside KVM_RUN shows the ioctl; the guest itself is not sampled. Each
interruption makes one KVM_RUN return EINTR: keep the rate low (default 50 Hz over all threads).

Usage:  python3 Scripts/kvm_profile.py [--pid PID] [--seconds 20] [--hz 50] [--depth 8] [--json OUT]
"""
from __future__ import annotations

import argparse
import bisect
import collections
import ctypes
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

PTRACE_CONT, PTRACE_DETACH = 7, 17
PTRACE_GETREGSET, PTRACE_SEIZE, PTRACE_INTERRUPT = 0x4204, 0x4206, 0x4207
NT_PRSTATUS = 1
WALL = 0x40000000

libc = ctypes.CDLL(None, use_errno=True)
libc.ptrace.restype = ctypes.c_long
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]


class IoVec(ctypes.Structure):
    _fields_ = [('base', ctypes.c_void_p), ('length', ctypes.c_size_t)]


def ptrace(request, tid, address=None, data=None):
    if libc.ptrace(request, tid, address, data) < 0:
        error = ctypes.get_errno()
        raise OSError(error, f'ptrace {request:#x} on {tid}: {os.strerror(error)}')


def wait_stop(tid, timeout=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid, status = os.waitpid(tid, WALL | os.WNOHANG)
        if pid == tid:
            return status
        time.sleep(0.0005)
    raise TimeoutError(f'thread {tid} did not stop')


def registers(tid):
    buffer = (ctypes.c_uint64 * 34)()
    vector = IoVec(ctypes.cast(buffer, ctypes.c_void_p), ctypes.sizeof(buffer))
    ptrace(PTRACE_GETREGSET, tid, NT_PRSTATUS, ctypes.byref(vector))
    return list(buffer)               # x0..x30, sp, pc, pstate


class Symbols:
    def __init__(self, pid):
        self.maps = []
        for line in Path(f'/proc/{pid}/maps').read_text().splitlines():
            fields = line.split(None, 5)
            if len(fields) == 6 and 'x' in fields[1] and fields[5].startswith('/'):
                low, high = (int(x, 16) for x in fields[0].split('-'))
                self.maps.append((low, high, int(fields[2], 16), fields[5]))
        self.exe = os.path.realpath(f'/proc/{pid}/exe')
        self.base = min(low - offset for low, _, offset, path in self.maps if path == self.exe)
        table = subprocess.run(['nm', '-n', '--defined-only', self.exe], capture_output=True, text=True).stdout
        self.addresses, self.names = [], []
        for line in table.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] in 'tTwW':
                self.addresses.append(int(parts[0], 16))
                self.names.append(parts[2])

    def name(self, pc):
        for low, high, offset, path in self.maps:
            if low <= pc < high:
                if path == self.exe:
                    index = bisect.bisect_right(self.addresses, pc - self.base) - 1
                    return self.names[index] if index >= 0 else hex(pc - self.base)
                return f'{os.path.basename(path)}+{pc - low + offset:#x}'
        return hex(pc)


def frames(memory, fp, depth):
    """Return addresses from the AArch64 frame records (x29 chain)."""
    chain = []
    for _ in range(depth):
        if not fp or fp & 7:
            break
        try:
            memory.seek(fp)
            next_fp, lr = struct.unpack('<QQ', memory.read(16))
        except (OSError, struct.error, ValueError):
            break
        chain.append(lr)
        if next_fp <= fp:
            break
        fp = next_fp
    return chain


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pid', type=int)
    parser.add_argument('--seconds', type=float, default=20)
    parser.add_argument('--hz', type=float, default=50)
    parser.add_argument('--depth', type=int, default=8)
    parser.add_argument('--json')
    args = parser.parse_args(argv)
    pid = args.pid or int(subprocess.run(['pgrep', '-f', 'qemu-k706-system-aarch64'], capture_output=True,
                                         text=True).stdout.split()[0])
    symbols = Symbols(pid)
    names = {int(t): Path(f'/proc/{pid}/task/{t}/comm').read_text().strip() for t in os.listdir(f'/proc/{pid}/task')}
    seized = []
    for tid in names:
        try:
            ptrace(PTRACE_SEIZE, tid)
            seized.append(tid)
        except OSError as exc:
            print('skip', tid, names[tid], exc, file=sys.stderr)
    leaf = collections.defaultdict(collections.Counter)
    stacks = collections.defaultdict(collections.Counter)
    samples = collections.Counter()
    period = 1.0 / args.hz
    started = time.monotonic()
    memory = open(f'/proc/{pid}/mem', 'rb', buffering=0)
    try:
        index = 0
        while time.monotonic() - started < args.seconds:
            tid = seized[index % len(seized)]
            index += 1
            try:
                ptrace(PTRACE_INTERRUPT, tid)
                wait_stop(tid)
                regs = registers(tid)
                chain = [regs[32], regs[30]] + frames(memory, regs[29], args.depth)
                ptrace(PTRACE_CONT, tid)
            except (OSError, TimeoutError):
                continue
            named = [symbols.name(pc) for pc in chain]
            thread = names.get(tid, str(tid))
            samples[thread] += 1
            leaf[thread][named[0]] += 1
            stacks[thread][' < '.join(dict.fromkeys(named[:args.depth]))] += 1
            time.sleep(period)
    finally:
        for tid in seized:
            try:
                ptrace(PTRACE_INTERRUPT, tid)
                wait_stop(tid)
                ptrace(PTRACE_DETACH, tid)
            except (OSError, TimeoutError):
                pass
        memory.close()
    report = {'pid': pid, 'seconds': round(time.monotonic() - started, 1), 'samples': dict(samples),
              'leaf': {t: c.most_common(12) for t, c in leaf.items()},
              'stacks': {t: c.most_common(8) for t, c in stacks.items()}}
    for thread in sorted(samples, key=samples.get, reverse=True):
        print(f'== {thread}: {samples[thread]} samples')
        for stack, count in stacks[thread].most_common(6):
            print(f'  {count:4d}  {stack[:260]}')
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
