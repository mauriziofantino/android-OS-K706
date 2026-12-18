"""Build the isolated graphics test (Tests/graphics/k706_gfxtest.c) for the original Android 10 guest (K706 NEXT).

No NDK: clang --target=aarch64-linux-android29 (the LLVM shipped with Visual Studio) compiles the freestanding
source, ld.lld links it as a PIE for /system/bin/linker64 directly against the original K706 system libraries,
extracted read-only from Local/Firmware.zip into Local/gfx/sysroot/lib64 (never committed). The bootstrap
copies of libc/libm/libdl are the same bionic build as the runtime APEX copies used at run time.

The binary reaches the guest as a file of the synthetic userdata image (Emulation/userdata.py, fixture
'ext4-gfxtest': /data/k706/gfxtest, mode 0755) and is started from the console shell.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))
from Emulation.graphics import ext4edit, swiftshader  # noqa: E402

SOURCE = BASE / 'Tests' / 'graphics' / 'k706_gfxtest.c'
SYSROOT = BASE / 'Local' / 'gfx' / 'sysroot' / 'lib64'
OUTPUT = BASE / 'Local' / 'gfx' / 'build'
LLVM = Path(r'C:\Program Files\Microsoft Visual Studio\18\Community\VC\Tools\Llvm\x64\bin')
TARGET = 'aarch64-linux-android29'
LINK_LIBRARIES = {
    'libc.so': '/system/lib64/bootstrap/libc.so',
    'libm.so': '/system/lib64/bootstrap/libm.so',
    'libdl.so': '/system/lib64/bootstrap/libdl.so',
    'liblog.so': '/system/lib64/liblog.so',
    'libsync.so': '/system/lib64/libsync.so',
    'libEGL.so': '/system/lib64/libEGL.so',
    'libGLESv2.so': '/system/lib64/libGLESv2.so',
    'libnativewindow.so': '/system/lib64/libnativewindow.so',
    'libmediandk.so': '/system/lib64/libmediandk.so',
}
COMPILE_FLAGS = ['-O2', '-fPIE', '-ffreestanding', '-nostdlibinc', '-fno-stack-protector', '-fno-unwind-tables',
                 '-fno-asynchronous-unwind-tables', '-Wall', '-Wextra', '-Werror', '-ffile-prefix-map=' + str(BASE) + '=.']
LINK_FLAGS = ['-pie', '-z', 'now', '-z', 'relro', '-z', 'noexecstack', '--hash-style=gnu', '--build-id=sha1',
              '--dynamic-linker=/system/bin/linker64', '-z', 'max-page-size=4096']


def tool(name):
    path = LLVM / name
    if not path.is_file():
        raise RuntimeError(f'{path} not found (Visual Studio LLVM toolset)')
    return path


def sysroot():
    """Extract the link libraries from the original system image (read-only source)."""
    SYSROOT.mkdir(parents=True, exist_ok=True)
    offset, length = swiftshader.stored_member(swiftshader.FIRMWARE, 'raw/system.img')
    system = ext4edit.Ext4(ext4edit.FileBlocks([(swiftshader.FIRMWARE, offset, length)]))
    hashes = {}
    try:
        for name, path in LINK_LIBRARIES.items():
            data = system.read(system.inode(system.lookup(path)))
            target = SYSROOT / name
            if not target.is_file() or target.read_bytes() != data:
                target.write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
    finally:
        system.source.close()
    return hashes


def run(argv):
    child = subprocess.run([str(a) for a in argv], capture_output=True, text=True)
    if child.returncode:
        raise RuntimeError(f'{Path(str(argv[0])).name} failed:\n{child.stdout}\n{child.stderr}')
    return child


def build():
    libraries = sysroot()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    obj = OUTPUT / 'k706_gfxtest.o'
    binary = OUTPUT / 'k706-gfxtest'
    run([tool('clang.exe'), f'--target={TARGET}', *COMPILE_FLAGS, '-c', SOURCE, '-o', obj])
    run([tool('ld.lld.exe'), *LINK_FLAGS, '-o', binary, obj, f'-L{SYSROOT}', '-lc', '-ldl', '-llog', '-lsync',
         '-lEGL', '-lGLESv2', '-lnativewindow', '-lmediandk'])
    data = binary.read_bytes()
    elf = swiftshader.Elf(data)
    soname, needed = elf.dynamic()
    return {'binary': str(binary), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            'source_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(), 'needed': needed,
            'build_id': elf.build_id(), 'target': TARGET, 'link_libraries': libraries,
            'clang': run([tool('clang.exe'), '--version']).stdout.splitlines()[0]}


def binary_bytes():
    result = build()
    return Path(result['binary']).read_bytes(), result


if __name__ == '__main__':
    print(json.dumps(build(), indent=1))
