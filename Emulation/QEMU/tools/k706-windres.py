#!/usr/bin/env python3
"""Run binutils windres for a QEMU build below a path containing spaces (K706 NEXT).

windres starts its C preprocessor through the Windows command shell. A quoted
preprocessor path is mangled by cmd.exe's quote stripping, and the -I
directories it forwards are only backslash-escaped (sourceware bug 4933), so
neither the directory windres runs from nor any include directory may contain
spaces. Meson resolves the QEMU source and build directories to their long
forms, which do contain spaces in this project.

This wrapper rewrites every existing path argument that contains a space to its
Windows 8.3 short form (forward slashes, which windres does not escape) and
runs the real windres from its short path, so the preprocessor path windres
derives from its own location is space-free as well. Nothing else changes:
the arguments, the preprocessor and the output are those meson asked for.

Usage (k706qemu.py passes it to QEMU's configure through WINDRES):
    python k706-windres.py <windres.exe> [windres arguments...]

SPDX-License-Identifier: GPL-2.0-or-later
"""
import ctypes
import os
import subprocess
import sys

INCLUDE_PREFIXES = ('-I', '--include-dir=', '--preprocessor-arg=-I')


def short(path, separator='/'):
    """8.3 form of an existing path; unchanged if Windows has no short name for it."""
    path = os.path.abspath(path)
    buffer = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer)):
        path = buffer.value
    return path.replace('\\', separator)


def rewrite(argument):
    if ' ' not in argument:
        return argument
    for prefix in INCLUDE_PREFIXES:
        if argument.startswith(prefix) and os.path.exists(argument[len(prefix):]):
            return prefix + short(argument[len(prefix):])
    if os.path.exists(argument):
        return short(argument)
    return argument


def main():
    if len(sys.argv) < 2:
        sys.stderr.write('usage: k706-windres.py <windres.exe> [arguments...]\n')
        return 2
    # argv[0] of windres keeps backslashes: windres derives "<dir>\gcc" from it.
    command = [short(sys.argv[1], separator='\\')] + [rewrite(arg) for arg in sys.argv[2:]]
    remaining = [part for part in command if ' ' in part]
    if remaining:
        sys.stderr.write('k706-windres: arguments still containing spaces: %r\n' % remaining)
    return subprocess.call(command)


if __name__ == '__main__':
    sys.exit(main())
