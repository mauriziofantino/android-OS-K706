"""SwiftShader for the STOCK_SWIFTSHADER testbench profile: fetch, verify, extract, inspect (K706 NEXT, W-33).

Source: the official Android SDK system image system-images;android-29;default;arm64-v8a revision 8
(sdk_phone64_arm64, Android 10, QSR1.211112.002/7910984). Its vendor.img (a GPT disk with one ext4
partition) carries the guest-side SwiftShader EGL/GLES libraries in /lib64/egl; the image is 64-bit only.
Everything is pinned in swiftshader.lock.json (archive SHA-1 from Google's repository manifest, SHA-256 of
every extracted artifact). Downloads and extracted binaries stay in Local/gfx/ and are never committed.

inspect() is the Phase 1 compatibility analysis made reproducible: ELF class/machine, SONAME, NEEDED, build-id,
the namespace each NEEDED library comes from in the original K706 ld.config.29.txt (sphal), and resolution of
every undefined dynamic symbol (with its version) against the original K706 libraries of those namespaces.

Usage: py -3.11 Emulation/graphics/swiftshader.py [fetch|extract|inspect|all] [--download]
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))
from Emulation.graphics import ext4edit  # noqa: E402

LOCK = Path(__file__).with_name('swiftshader.lock.json')
LOCAL = BASE / 'Local'
STORE = LOCAL / 'gfx'
DOWNLOADS = STORE / 'downloads'
EXTRACTED = STORE / 'emulator'
LIBRARIES = EXTRACTED / 'swiftshader'
REPORTS = STORE / 'reports'
FIRMWARE = LOCAL / 'Firmware.zip'


def load_lock():
    return json.loads(LOCK.read_text(encoding='utf-8'))


def digest(path, algorithm='sha256'):
    value = hashlib.new(algorithm)
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            value.update(chunk)
    return value.hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fetch(download=False):
    """Verify (and optionally download) the pinned archive: size, SHA-1 from the manifest, SHA-256."""
    archive = load_lock()['archive']
    path = DOWNLOADS / archive['file']
    if not path.is_file():
        require(download, f'{path} missing; run with --download (about {archive["bytes"] >> 20} MiB)')
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix('.part')
        with urllib.request.urlopen(archive['url'], timeout=60) as response, open(partial, 'wb') as out:
            for chunk in iter(lambda: response.read(1 << 20), b''):
                out.write(chunk)
        partial.replace(path)
    require(path.stat().st_size == archive['bytes'], 'archive size differs from the lock')
    require(digest(path, 'sha1') == archive['sha1'], 'archive SHA-1 differs from the Google manifest')
    require(digest(path) == archive['sha256'], 'archive SHA-256 differs from the lock')
    return {'archive': str(path), 'bytes': archive['bytes'], 'sha1': archive['sha1'], 'sha256': archive['sha256']}


def gpt_partitions(path):
    """[(name, first byte, byte length)] from a GPT disk image (512-byte sectors)."""
    with open(path, 'rb') as handle:
        handle.seek(512)
        header = handle.read(92)
        require(header[:8] == b'EFI PART', 'no GPT header')
        entries_lba, count, entry_size = struct.unpack_from('<QII', header, 72)
        handle.seek(entries_lba * 512)
        table = handle.read(count * entry_size)
    result = []
    for index in range(count):
        raw = table[index * entry_size:(index + 1) * entry_size]
        if raw[:16] == bytes(16):
            continue
        first, last = struct.unpack_from('<QQ', raw, 32)
        name = raw[56:128].decode('utf-16-le').rstrip('\0')
        result.append((name, first * 512, (last - first + 1) * 512))
    return result


def extract():
    """vendor.img out of the archive, then the SwiftShader libraries out of its ext4 partition."""
    lock = load_lock()
    fetch()
    image = lock['vendor_image']
    target = EXTRACTED / 'vendor.img'
    EXTRACTED.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or digest(target) != image['sha256']:
        with zipfile.ZipFile(DOWNLOADS / lock['archive']['file']) as archive, \
                archive.open(image['member']) as source, open(target, 'wb') as out:
            for chunk in iter(lambda: source.read(1 << 20), b''):
                out.write(chunk)
    require(digest(target) == image['sha256'], 'vendor.img SHA-256 differs from the lock')
    partitions = gpt_partitions(target)
    name, offset, length = next(p for p in partitions if p[0] == image['partition'])
    require((offset, length) == (image['partition_offset'], image['partition_bytes']), 'partition geometry')
    fs = ext4edit.Ext4(ext4edit.FileBlocks([(target, offset, length)]))
    LIBRARIES.mkdir(parents=True, exist_ok=True)
    written = []
    try:
        for entry in lock['libraries']:
            data = fs.read(fs.inode(fs.lookup(entry['vendor_path'])))
            require(hashlib.sha256(data).hexdigest() == entry['sha256'], f"{entry['vendor_path']}: SHA-256")
            (LIBRARIES / Path(entry['vendor_path']).name).write_bytes(data)
            written.append({'path': entry['vendor_path'], 'bytes': len(data), 'sha256': entry['sha256']})
        build_prop = fs.read(fs.inode(fs.lookup('/build.prop')))
    finally:
        fs.source.close()
    return {'vendor_image': str(target), 'partitions': partitions, 'libraries': written,
            'vendor_build_prop_sha256': hashlib.sha256(build_prop).hexdigest()}


# ELF64 dynamic-symbol analysis -------------------------------------------------------------------------------
class Elf:
    """ELF64 little-endian: SONAME, NEEDED, build-id, dynamic symbols with their versions."""

    def __init__(self, data):
        require(data[:4] == b'\x7fELF' and data[4] == 2 and data[5] == 1, 'not an ELF64 LSB object')
        self.data = data
        self.machine = struct.unpack_from('<H', data, 18)[0]
        shoff, = struct.unpack_from('<Q', data, 40)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', data, 58)
        self.sections = []
        for index in range(shnum):
            fields = struct.unpack_from('<IIQQQQIIQQ', data, shoff + index * shentsize)
            self.sections.append(dict(zip(('name', 'type', 'flags', 'addr', 'offset', 'size', 'link', 'info',
                                           'align', 'entsize'), fields)))
        names = self.sections[shstrndx]
        for section in self.sections:
            section['label'] = self.cstr(names['offset'] + section['name'])
        self.by_type = {}
        for section in self.sections:
            self.by_type.setdefault(section['type'], section)

    def cstr(self, offset):
        end = self.data.index(b'\0', offset)
        return self.data[offset:end].decode('utf-8', 'replace')

    def dynamic(self):
        section = self.by_type[6]
        strtab = self.sections[section['link']]['offset']
        needed, soname = [], None
        for position in range(section['offset'], section['offset'] + section['size'], 16):
            tag, value = struct.unpack_from('<qQ', self.data, position)
            if tag == 0:
                break
            if tag == 1:
                needed.append(self.cstr(strtab + value))
            elif tag == 14:
                soname = self.cstr(strtab + value)
        return soname, needed

    def build_id(self):
        for section in self.sections:
            if section['type'] == 7 and section['label'] == '.note.gnu.build-id':
                namesz, descsz, kind = struct.unpack_from('<III', self.data, section['offset'])
                start = section['offset'] + 12 + ((namesz + 3) & ~3)
                return self.data[start:start + descsz].hex()
        return None

    def versions(self):
        """{version index: (name, file or None)} from verdef/verneed."""
        result = {}
        verdef = self.by_type.get(0x6FFFFFFD)
        if verdef:
            strtab = self.sections[verdef['link']]['offset']
            position = verdef['offset']
            while True:
                _, flags, index, count, _, aux, following = struct.unpack_from('<HHHHIII', self.data, position)
                name_offset, = struct.unpack_from('<I', self.data, position + aux)
                result[index] = (self.cstr(strtab + name_offset), None)
                if not following:
                    break
                position += following
        verneed = self.by_type.get(0x6FFFFFFE)
        if verneed:
            strtab = self.sections[verneed['link']]['offset']
            position = verneed['offset']
            while True:
                _, count, file_offset, aux, following = struct.unpack_from('<HHIII', self.data, position)
                library = self.cstr(strtab + file_offset)
                entry = position + aux
                for _ in range(count):
                    _, _, other, name_offset, step = struct.unpack_from('<IHHII', self.data, entry)
                    result[other] = (self.cstr(strtab + name_offset), library)
                    if not step:
                        break
                    entry += step
                if not following:
                    break
                position += following
        return result

    def symbols(self):
        """(defined {name: set(versions)}, undefined [(name, version, library, weak)])."""
        dynsym = self.by_type[11]
        strtab = self.sections[dynsym['link']]['offset']
        versym = self.by_type.get(0x6FFFFFFF)
        versions = self.versions()
        defined, undefined = {}, []
        for index in range(1, dynsym['size'] // 24):
            name_offset, info, other, shndx, value, size = struct.unpack_from('<IBBHQQ', self.data,
                                                                              dynsym['offset'] + 24 * index)
            name = self.cstr(strtab + name_offset)
            bind = info >> 4
            version = library = None
            if versym:
                raw = struct.unpack_from('<H', self.data, versym['offset'] + 2 * index)[0] & 0x7FFF
                if raw > 1:
                    version, library = versions.get(raw, (None, None))
            if shndx == 0:
                undefined.append((name, version, library, bind == 2))
            elif bind in (1, 2) and (other & 3) in (0, 3):           # global/weak, default/protected
                defined.setdefault(name, set()).add(version)
        return defined, undefined


def k706_library(fs, path):
    return fs.read(fs.inode(fs.lookup(path)))


# Where the sphal namespace of the original K706 finds each library (system/etc/ld.config.29.txt).
K706_LIBRARY_PATHS = {
    'libc.so': '/system/lib64/bootstrap/libc.so',       # same bionic build as the runtime APEX copy
    'libm.so': '/system/lib64/bootstrap/libm.so',
    'libdl.so': '/system/lib64/bootstrap/libdl.so',
    'liblog.so': '/system/lib64/liblog.so',
    'libnativewindow.so': '/system/lib64/libnativewindow.so',
    'libsync.so': '/system/lib64/libsync.so',
    'libc++.so': '/system/lib64/vndk-sp-29/libc++.so',
    'libcutils.so': '/system/lib64/vndk-sp-29/libcutils.so',
    'libhardware.so': '/system/lib64/vndk-sp-29/libhardware.so',
}


def stored_member(zip_path, member):
    with zipfile.ZipFile(zip_path) as archive:
        info = archive.getinfo(member)
    require(info.compress_type == 0, f'{member} must be a stored member')
    with open(zip_path, 'rb') as handle:
        handle.seek(info.header_offset)
        header = handle.read(30)
    require(header[:4] == b'PK\x03\x04', 'zip local header')
    name_length, extra_length = struct.unpack_from('<HH', header, 26)
    return info.header_offset + 30 + name_length + extra_length, info.file_size


def namespace_lists(ld_config):
    """Library lists the sphal namespace links to in the original ld.config.29.txt (64-bit [vendor] section)."""
    lists = {'default': set(), 'vndk': set()}
    for line in ld_config.splitlines():
        line = line.strip()
        for key in lists:
            prefix = f'namespace.sphal.link.{key}.shared_libs'
            if line.startswith(prefix):
                lists[key].update(part for part in line.split('=', 1)[1].strip().split(':') if part)
    return lists


def inspect():
    """Phase 1 report: ELF facts and symbol resolution against the original K706 namespaces.

    Version rule (bionic linker, find_verdef_version_index): when the providing library defines no symbol
    versions at all, a versioned reference binds to its global symbol. That is the normal LL-NDK case: vendor
    code links against versioned LL-NDK stubs while the platform library (here libsync.so) is unversioned. Such
    bindings are listed separately, together with the original K706 vendor libraries that rely on the same rule.
    """
    lock = load_lock()
    offset, length = stored_member(FIRMWARE, 'raw/system.img')
    system = ext4edit.Ext4(ext4edit.FileBlocks([(FIRMWARE, offset, length)]))
    try:
        ld_config = k706_library(system, '/system/etc/ld.config.29.txt').decode('utf-8')
        namespaces = namespace_lists(ld_config)
        providers = {name: Elf(k706_library(system, path)) for name, path in K706_LIBRARY_PATHS.items()}
    finally:
        system.source.close()
    exported = {name: elf.symbols()[0] for name, elf in providers.items()}
    unversioned = {name for name, elf in providers.items()
                   if not any(library is None for _, library in elf.versions().values())}
    precedent = original_versioned_references(unversioned)
    report = {'lock': lock['package'], 'libraries': []}
    for entry in lock['libraries']:
        data = (LIBRARIES / Path(entry['vendor_path']).name).read_bytes()
        require(hashlib.sha256(data).hexdigest() == entry['sha256'], f"{entry['vendor_path']}: SHA-256")
        elf = Elf(data)
        soname, needed = elf.dynamic()
        defined, undefined = elf.symbols()
        missing, fallback, resolved = [], [], 0
        for name, version, library, weak in undefined:
            candidates = [library] if library in providers else needed
            hit = any(name in exported.get(lib, {}) and (version is None or version in exported[lib][name])
                      for lib in candidates)
            if not hit and version and library in unversioned and None in exported[library].get(name, ()):
                hit = True
                fallback.append(f'{name}@{version} -> unversioned {library}')
            if hit:
                resolved += 1
            elif not weak:
                missing.append(f'{name}@{version or ""} ({library or "?"})')
        namespace = {lib: ('default (LL-NDK)' if lib in namespaces['default'] else
                           'vndk (VNDK-SP)' if lib in namespaces['vndk'] else 'NOT LINKED') for lib in needed}
        strings = [s for s in (b'SwiftShader 4.1.0.5', b'OpenGL ES 3.0 SwiftShader 4.1.0.5', b'gralloc',
                               b'hw_get_module') if s in data]
        report['libraries'].append({
            'path': entry['vendor_path'], 'bytes': len(data), 'sha256': entry['sha256'],
            'elf': 'ELF64 AArch64' if elf.machine == 183 else f'machine {elf.machine}',
            'soname': soname, 'build_id': elf.build_id(), 'needed': needed, 'namespace': namespace,
            'undefined_symbols': len(undefined), 'resolved': resolved, 'unresolved_strong': missing,
            'resolved_by_unversioned_provider': fallback,
            'exported_symbols': len(defined), 'markers': [s.decode() for s in strings]})
    report['unversioned_providers'] = sorted(unversioned)
    report['original_vendor_precedent'] = precedent
    report['ok'] = all(not lib['unresolved_strong'] and 'NOT LINKED' not in lib['namespace'].values()
                       for lib in report['libraries'])
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / 'swiftshader-inspect.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    return report


ORIGINAL_VENDOR_LIBRARIES = ('/lib64/hw/gralloc.ums512.so', '/lib64/hw/hwcomposer.ums512.so',
                             '/lib64/egl/libGLES_mali.so')


def original_versioned_references(unversioned):
    """Versioned references of original K706 vendor libraries to unversioned platform providers."""
    offset, length = stored_member(FIRMWARE, 'raw/vendor.img')
    vendor = ext4edit.Ext4(ext4edit.FileBlocks([(FIRMWARE, offset, length)]))
    result = {}
    try:
        for path in ORIGINAL_VENDOR_LIBRARIES:
            _, undefined = Elf(k706_library(vendor, path)).symbols()
            result[path] = sorted(f'{name}@{version}' for name, version, library, _ in undefined
                                  if version and library in unversioned)
    finally:
        vendor.source.close()
    return result


def main(argv):
    action = argv[1] if len(argv) > 1 else 'all'
    results = {}
    if action in ('fetch', 'all'):
        results['fetch'] = fetch(download='--download' in argv)
    if action in ('extract', 'all'):
        results['extract'] = extract()
    if action in ('inspect', 'all'):
        report = inspect()
        results['inspect'] = {'ok': report['ok'], 'libraries': [
            {key: lib[key] for key in ('path', 'needed', 'undefined_symbols', 'resolved', 'unresolved_strong')}
            for lib in report['libraries']]}
    print(json.dumps(results, indent=1, default=str))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
