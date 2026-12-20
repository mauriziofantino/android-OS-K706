"""ABI inventory of the original Android 10 system and vendor partitions (read-only).

Answers one question for hardware-accelerated hosts: which programs of the original firmware need AArch32 at EL0.
Apple Silicon cores (M1-M4) have no AArch32 support, so under HVF a 32-bit process cannot run at all; many
Linux ARM64 servers (Neoverse N1: Ampere Altra, Graviton2) still execute AArch32 at EL0 under KVM.

For every init service (system and vendor .rc files) the ELF class of its executable; for every APK under
/system and /vendor (and /product when present) the native ABIs it ships (lib/<abi>/ inside the APK, or the
extracted lib/arm and lib/arm64 folders next to it); the zygote configuration.

usage: py -3.11 -B Scripts/abi_inventory.py [--json OUT]
"""
import argparse
import io
import json
import re
import stat
import struct
import sys
import zipfile
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEV))
from Emulation.graphics import ext4edit, swiftshader  # noqa: E402

FIRMWARE = DEV / 'Local' / 'Firmware.zip'
PARTITIONS = {'system': 'raw/system.img', 'vendor': 'raw/vendor.img', 'product': 'raw/product.img'}
ABI_FOLDERS = {'arm': 'armeabi-v7a', 'arm64': 'arm64-v8a'}


def open_partition(member):
    start, length = swiftshader.stored_member(FIRMWARE, member)
    return ext4edit.Ext4(ext4edit.FileBlocks([(FIRMWARE, start, length)]))


def elf_class(data):
    if data[:4] != b'\x7fELF':
        return 'script' if data[:2] == b'#!' else 'other'
    machine, = struct.unpack_from('<H', data, 18)
    return {1: 'elf32', 2: 'elf64'}.get(data[4], 'elf?') + {40: '-arm', 183: '-aarch64'}.get(machine, f'-m{machine}')


def services_of(text):
    """[(name, executable, classes, disabled)] of the service blocks of an .rc file."""
    result, current = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        words = line.split()
        if words[0] in ('service', 'on', 'import'):
            if current:
                result.append(current)
            current = {'name': words[1], 'exec': words[2], 'classes': [], 'disabled': False} \
                if words[0] == 'service' and len(words) > 2 else None
        elif current is not None:
            if words[0] == 'class':
                current['classes'] = words[1:]
            elif words[0] == 'disabled':
                current['disabled'] = True
    if current:
        result.append(current)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--json', type=Path)
    options = parser.parse_args(argv)
    filesystems = {}
    for name, member in PARTITIONS.items():
        try:
            filesystems[name] = open_partition(member)
        except Exception as error:  # noqa: BLE001 - a partition missing from the archive is reported
            print(f'{name}: not read ({error})')
    report = {'services': [], 'apks': [], 'props': {}}
    try:
        files = {}
        for name, fs in filesystems.items():
            prefix = '' if name == 'system' else '/' + name
            for path, number, inode in fs.walk():
                mode = struct.unpack_from('<H', inode, 0)[0]
                if stat.S_ISREG(mode):
                    files[prefix + path] = (fs, inode)

        def read(path):
            fs, inode = files[path]
            return fs.read(inode)

        def resolve(path):
            for candidate in (path, '/system' + path if not path.startswith('/system/') else path):
                if candidate in files:
                    return candidate
            if path.startswith('/vendor/') and path in files:
                return path
            return None

        for path in sorted(files):
            if path.endswith('.rc') and '/init' in path:
                text = read(path).decode('utf-8', 'replace')
                for service in services_of(text):
                    target = resolve(service['exec'])
                    kind = elf_class(read(target)[:64]) if target else 'missing'
                    report['services'].append(dict(service, rc=path, elf=kind))
            if path.endswith('build.prop'):
                for line in read(path).decode('utf-8', 'replace').splitlines():
                    if re.match(r'ro\.(zygote|product\.cpu\.abilist|vendor\.product\.cpu\.abilist)', line):
                        report['props'][line.split('=', 1)[0] + ' @' + path] = line.split('=', 1)[1]
        for path in sorted(files):
            if not path.endswith('.apk'):
                continue
            folder = path.rsplit('/', 1)[0]
            abis = set()
            try:
                with zipfile.ZipFile(io.BytesIO(read(path))) as apk:
                    for member in apk.namelist():
                        match = re.match(r'lib/([^/]+)/[^/]+\.so$', member)
                        if match:
                            abis.add(match.group(1))
            except zipfile.BadZipFile:
                abis.add('unreadable')
            for folder_name, abi in ABI_FOLDERS.items():
                if any(other.startswith(f'{folder}/lib/{folder_name}/') for other in files):
                    abis.add(abi)
            report['apks'].append({'apk': path, 'abis': sorted(abis)})
    finally:
        for fs in filesystems.values():
            fs.source.close()
    services = report['services']
    started = [s for s in services if not s['disabled']]
    summary = {
        'services': len(services),
        'services_elf32': sorted(f"{s['name']} ({s['exec']})" for s in services if s['elf'].startswith('elf32')),
        'services_elf32_not_disabled': sorted(s['name'] for s in started if s['elf'].startswith('elf32')),
        'apks': len(report['apks']),
        'apks_32bit_only': sorted(a['apk'] for a in report['apks']
                                  if a['abis'] and all(abi.startswith('armeabi') for abi in a['abis'])),
        'apks_with_64bit': sum(1 for a in report['apks'] if 'arm64-v8a' in a['abis']),
        'apks_without_native_code': sum(1 for a in report['apks'] if not a['abis']),
        'qf_apks': {a['apk']: a['abis'] for a in report['apks'] if '/QF' in a['apk']},
        'props': report['props'],
    }
    report['summary'] = summary
    if options.json:
        options.json.write_text(json.dumps(report, indent=1), encoding='utf-8')
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
