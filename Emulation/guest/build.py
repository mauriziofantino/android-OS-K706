"""Build the A10_EMU guest helper programs (static AArch64 Linux, freestanding C, no C library) with LLVM.

These programs are testbench additions of the A10_EMU configuration (Emulation/adaptations.py); they are not
part of the original firmware and never run on the physical K706. The compiler is clang with ld.lld for the
target aarch64-linux-gnu; it is looked up in K706_LLVM (a folder holding clang and ld.lld), then in the
project-local MSYS2 (Local/msys64/ucrt64/bin), then in the LLVM component of a Visual Studio installation.
The build is deterministic (no build id, no time stamps): the stamp next to each output records the compiler
version, the flags, and the SHA-256 of the source and of the program, and a rebuild with the same inputs is
skipped.

Usage:
    build.py [NAME ...]       build (default: every program) and print the stamps
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
OUTPUT = BASE / 'Local' / 'k706-qemu' / 'guest'
PROGRAMS = {
    'k706-sockbuf': 'k706_sockbuf.c',            # W-39 C: net.core.wmem_default before /init, and its probe
    'k706-touchd': 'k706_touchd.c',              # demo: testbench touch bridge UART -> uinput touch + keys
    'k706-entropy': 'k706_entropy.c',            # KVM: host random bytes (testbench UART) -> RNDADDENTROPY
}
COMPILE_FLAGS = ['--target=aarch64-linux-gnu', '-O2', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
                 '-fno-pic', '-fno-asynchronous-unwind-tables', '-mgeneral-regs-only', '-Wall', '-Werror',
                 '-ffile-prefix-map=' + str(HERE) + '=.']
LINK_FLAGS = ['-m', 'aarch64linux', '-static', '-nostdlib', '-e', '_start', '--build-id=none', '-z', 'noexecstack']


class BuildError(RuntimeError):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def llvm_folders():
    """Candidate folders holding clang and ld.lld, in order of preference."""
    folders = []
    if os.environ.get('K706_LLVM'):
        folders.append(Path(os.environ['K706_LLVM']))
    folders.append(BASE / 'Local' / 'msys64' / 'ucrt64' / 'bin')
    for root in (os.environ.get('ProgramFiles', r'C:\Program Files'),
                 os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')):
        folders += sorted(Path(root).glob('Microsoft Visual Studio/*/*/VC/Tools/Llvm/x64/bin'), reverse=True)
    return folders


def find_llvm():
    suffix = '.exe' if os.name == 'nt' else ''
    for folder in llvm_folders():
        clang, lld = folder / f'clang{suffix}', folder / f'ld.lld{suffix}'
        if clang.is_file() and lld.is_file():
            version = subprocess.run([str(clang), '--version'], capture_output=True, text=True, timeout=60,
                                     check=True).stdout.splitlines()[0].strip()
            return clang, lld, version
    raise BuildError('no clang + ld.lld found (set K706_LLVM to a folder that holds both)')


def build(name, force=False):
    """Build one program; returns its stamp {program, path, sha256, bytes, source_sha256, compiler, ...}."""
    if name not in PROGRAMS:
        raise BuildError(f'unknown program {name}; choose from {sorted(PROGRAMS)}')
    source = HERE / PROGRAMS[name]
    source_digest = sha256(source.read_bytes())
    output, stamp_path = OUTPUT / name, OUTPUT / f'{name}.json'
    try:
        clang, lld, version = find_llvm()
    except BuildError:
        # A host without clang + ld.lld (a macOS bundle, for instance) reuses the program built elsewhere when it
        # was built from this very source and is unchanged: the adaptations then carry the same bytes.
        if output.is_file() and stamp_path.is_file() and not force:
            stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
            if stamp.get('source_sha256') == source_digest and stamp.get('sha256') == sha256(output.read_bytes()):
                return stamp
        raise
    identity = {'program': name, 'source': f'Emulation/guest/{PROGRAMS[name]}', 'source_sha256': source_digest,
                'compiler': version, 'compile_flags': COMPILE_FLAGS[:-1], 'link_flags': LINK_FLAGS}
    if output.is_file() and stamp_path.is_file() and not force:
        stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
        if all(stamp.get(key) == value for key, value in identity.items()) and \
                stamp.get('sha256') == sha256(output.read_bytes()):
            return stamp
    OUTPUT.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    obj = OUTPUT / f'{name}.o'
    for argv in ([str(clang), *COMPILE_FLAGS, '-c', str(source), '-o', str(obj)],
                 [str(lld), *LINK_FLAGS, str(obj), '-o', str(output)]):
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
        if done.returncode:
            raise BuildError(f'{Path(argv[0]).name} failed ({done.returncode}): {done.stderr.strip()[:2000]}')
    obj.unlink()
    data = output.read_bytes()
    if data[:4] != b'\x7fELF' or data[4] != 2 or int.from_bytes(data[18:20], 'little') != 183:
        raise BuildError(f'{output} is not a 64-bit AArch64 ELF program')
    stamp = dict(identity, path=str(output), bytes=len(data), sha256=sha256(data),
                 compiler_path=str(clang), build_s=round(time.monotonic() - started, 2),
                 utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    stamp_path.write_text(json.dumps(stamp, indent=1) + '\n', encoding='utf-8')
    return stamp


def portable_program(name):
    """The path in a Windows build receipt is not a path on the receiving host."""
    if name not in PROGRAMS:
        raise BuildError(f'unknown guest program {name}')
    path = OUTPUT / name
    stamp = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    data = path.read_bytes()
    if (stamp.get('program') != name or stamp.get('source_sha256') != sha256((HERE / PROGRAMS[name]).read_bytes())
            or stamp.get('sha256') != sha256(data) or stamp.get('bytes') != len(data)):
        raise BuildError(f'{name}: exported source or binary differs from receipt')
    return data, dict(stamp, path=str(path))


def program(name):
    """(bytes, stamp) of a built program, building it when needed."""
    stamp = build(name)
    data = (OUTPUT / name).read_bytes()
    if sha256(data) != stamp['sha256']:
        raise BuildError(f'{name}: program changed after its stamp')
    return data, stamp


def main(argv=None):
    names = (argv if argv is not None else sys.argv[1:]) or sorted(PROGRAMS)
    force = '--force' in names
    names = [name for name in names if name != '--force'] or sorted(PROGRAMS)
    for name in names:
        print(json.dumps(build(name, force=force), indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
