"""Read-only ext4 extent walker and offline Android inventory; never use OS mounts."""
import collections
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile

from verify import LOCAL, require, digest
sys.path.insert(0, str(LOCAL / 'py'))

IMAGES = LOCAL / 'Firmware.zip'
INVENTORY = LOCAL / 'Inventory.zip'


def u16(buf, pos):
    return struct.unpack_from('<H', buf, pos)[0]


def u32(buf, pos):
    return struct.unpack_from('<I', buf, pos)[0]


class Ext4:
    """Bounded reader for these non-encrypted, non-64bit ext4 images only."""
    def __init__(self, file, info):
        require(info.compress_type == 0, 'must be a stored member')
        file.seek(info.header_offset)
        header = file.read(30)
        require(header[:4] == b'PK\x03\x04', 'local header')
        self.start = file.tell() + u16(header, 26) + u16(header, 28)
        self.length = info.file_size
        self.file = file
        sb = self.read(1024, 1024)
        require(u16(sb, 56) == 0xef53 and u32(sb, 92 + 4) == 0x42, 'unsupported ext4 flags')
        self.block = 1024 << u32(sb, 24)
        self.ino_per_group = u32(sb, 40)
        self.ino_size = u16(sb, 88)
        self.desc_size = max(32, u16(sb, 254))
        self.ino_count = u32(sb, 0)
        require(self.block == 4096 and self.ino_size == 256, 'unexpected geometry')
        self.inode_tables = {}
        self.seen_dirs = set()

    def read(self, pos, length):
        require(0 <= pos <= pos + length <= self.length, 'beyond member')
        self.file.seek(self.start + pos)
        data = self.file.read(length)
        require(len(data) == length, 'short member')
        return data

    def inode(self, number):
        require(1 <= number <= self.ino_count, 'inode outside table')
        group, index = divmod(number - 1, self.ino_per_group)
        if group not in self.inode_tables:
            self.inode_tables[group] = u32(self.read(self.block + group * self.desc_size, 32), 8)
        offset = self.inode_tables[group] * self.block + index * self.ino_size
        return self.read(offset, self.ino_size)

    def extents(self, header, depth=None):
        magic, entries, maximum, level = struct.unpack_from('<HHHH', header)
        require(magic == 0xf30a and entries <= maximum and 12 + 12 * entries <= len(header), 'extent')
        require(level <= 5 and depth in (None, level), 'depth')
        for i in range(entries):
            p = 12 + i * 12
            if level:
                loc = u32(header, p + 4) | (u16(header, p + 8) << 32)
                yield from self.extents(self.read(loc * self.block, self.block), level - 1)
            else:
                logical, count, hi, lo = struct.unpack_from('<IHHI', header, p)
                if count > 32768:  # unwritten extent
                    continue
                yield logical * self.block, ((hi << 32) | lo) * self.block, count * self.block

    def file_data(self, inode, limit=None):
        size = u32(inode, 4) | (u32(inode, 108) << 32)
        length = min(limit, size) if limit is not None else size
        require(length <= 512 * 1024**2, 'unexpectedly large file')
        if not length:
            return b''
        if stat.S_ISLNK(u16(inode, 0)) and size <= 60:
            return inode[40:40 + length]
        require(u32(inode, 32) & 0x80000, 'not extent-backed')
        data = bytearray(length)
        for logical, physical, stored in self.extents(inode[40:100]):
            if logical < length:
                count = min(length - logical, stored)
                data[logical:logical + count] = self.read(physical, count)
        return bytes(data)

    def paths(self, number=2, prefix=''):
        require(number not in self.seen_dirs, 'cycle')
        self.seen_dirs.add(number)
        buf = self.file_data(self.inode(number))
        pos = 0
        while pos < len(buf):
            child, size, namelen, kind = struct.unpack_from('<IHBB', buf, pos)
            require(size >= 8 + namelen and pos + size <= len(buf), 'bad directory')
            name = buf[pos + 8:pos + 8 + namelen].decode('utf-8', 'replace')
            pos += size
            if not child or name in ('.', '..'):
                continue
            require('/' not in name and '\\' not in name, 'unsafe path')
            path = prefix + '/' + name
            inode = self.inode(child)
            yield path, child, inode
            if stat.S_ISDIR(u16(inode, 0)):
                yield from self.paths(child, path)


def android_package(apk):
    """Read only the root manifest package attribute, never invoke APK code."""
    doc = apk.read('AndroidManifest.xml')
    pos = u16(doc, 2)
    strings = []
    while pos + 8 <= len(doc):
        tag, header, length = struct.unpack_from('<HHI', doc, pos)
        require(length >= 8 and pos + length <= len(doc), 'AXML chunk')
        if tag == 1:
            count, _, flags, data = struct.unpack_from('<4I', doc, pos + 8)
            require(count <= length // 4, 'string offsets')
            for i in range(count):
                addr = pos + data + u32(doc, pos + header + 4 * i)
                if flags & 256:
                    addr += 2 if doc[addr] & 128 else 1
                    n = doc[addr]
                    addr += 1
                    if n & 128:
                        n = ((n & 127) << 8) | doc[addr]
                        addr += 1
                    strings.append(doc[addr:addr + n].decode('utf-8', 'replace'))
                else:
                    n = u16(doc, addr)
                    addr += 2
                    if n & 32768:
                        n = (n & 32767) << 16 | u16(doc, addr)
                        addr += 2
                    strings.append(doc[addr:addr + n * 2].decode('utf-16-le', 'replace'))
        if tag == 0x0102 and strings[u32(doc, pos + 20)] == 'manifest':
            begin, stride, total = struct.unpack_from('<HHH', doc, pos + 24)
            for i in range(total):
                field = pos + 16 + begin + stride * i
                if strings[u32(doc, field + 4)] == 'package':
                    return strings[u32(doc, field + 16)]
        pos += length
    raise ValueError('package unknown')


def elf_meta(data):
    # Some ART objects have no usable section-name table. Use PT_DYNAMIC only.
    require(data[4] in (1, 2) and data[5] == 1, 'unexpected ELF class or endian')
    wide = data[4] == 2
    bits = 64 if wide else 32
    machine = u16(data, 18)
    arch = {40: 'ARM', 183: 'AArch64', 62: 'x86-64', 3: 'x86'}.get(machine, str(machine))
    phbase = struct.unpack_from('<Q' if wide else '<I', data, 32 if wide else 28)[0]
    stride, count = struct.unpack_from('<HH', data, 54 if wide else 42)
    loads = []
    tags = []
    for i in range(count):
        pos = phbase + i * stride
        if wide:
            typ, _, off, virt, _, size = struct.unpack_from('<IIQQQQ', data, pos)
        else:
            typ, off, virt, _, size = struct.unpack_from('<IIIII', data, pos)
        if typ == 1:
            loads.append((virt, size, off))
        elif typ == 2:
            for tag, value in struct.iter_unpack('<QQ' if wide else '<II', data[off:off + size]):
                if tag == 0:
                    break
                tags.append((tag, value))
    dependencies = []
    soname = None
    if any(t in (1, 14) for t, v in tags):
        address = dict(tags)[5]
        table = next((o + address - v for v, n, o in loads if v <= address < v + n), None)
        require(table is not None, 'missing dynamic string mapping')
        for tag, value in tags:
            if tag in (1, 14):
                start = table + value
                end = data.index(b'\0', start)
                name = data[start:end].decode('ascii', 'replace')
                if tag == 1:
                    dependencies.append(name)
                else:
                    soname = name
    return dict(bits=bits, arch=arch, kind=u16(data, 16), name=soname, needs=dependencies)


def inventory():
    require(not INVENTORY.exists(), 'preserving previous inventory')
    catalog = {'tool': digest(Path(__file__)), 'files': {}, 'elf': {}, 'hal': [], 'apk': {},
               'services': {}, 'modules': {}, 'hits': {}, 'errors': [], 'nodes': {}}
    tags = re.compile(rb'(?i)mcumanagerservice|mcuserialport|/dev/ttyS[0-9]|mcu_service|/dev/goc_serial')
    devnodes = re.compile(rb'/(?:dev|sys|proc)/[\w./:-]{2,90}')
    for family in ('system', 'product', 'vendor', 'socko', 'odmko'):
        prefix = family + ':'
        with zipfile.ZipFile(IMAGES) as bundle, IMAGES.open('rb') as f:
            fs = Ext4(f, bundle.getinfo('raw/' + family + '.img'))
            for path, ino, raw_inode in fs.paths():
                key = prefix + path
                mode = u16(raw_inode, 0)
                meta = dict(inode=ino, mode=oct(mode), size=u32(raw_inode, 4))
                catalog['files'][key] = meta
                if not stat.S_ISREG(mode):
                    continue
                data = fs.file_data(raw_inode)
                meta['sha256'] = hashlib.sha256(data).hexdigest()
                ext = Path(path).suffix
                found = sorted({m.decode() for m in tags.findall(data)})
                try:
                    if data[:4] == b'\x7fELF':
                        catalog['elf'][key] = elf_meta(data)
                    if ext in ('.apk', '.jar'):
                        with zipfile.ZipFile(io.BytesIO(data)) as app:
                            if ext == '.apk':
                                catalog['apk'][key] = {
                                    'package': android_package(app),
                                    'native': [s for s in app.namelist() if s.startswith('lib/') and s.endswith('.so')],
                                }
                            for entry in app.infolist():
                                if re.fullmatch(r'classes\d*\.dex', entry.filename) and entry.file_size < 67108864:
                                    found += [m.decode() for m in tags.findall(app.read(entry))]
                    if found:
                        catalog['hits'][key] = sorted(set(found))
                    if ext == '.ko':
                        fields = re.findall(rb'(?:^|\0)((?:description|depends|vermagic|license|name)=[^\x00]{0,512})', data)
                        catalog['modules'][key] = [s.decode('utf-8', 'replace') for s in fields]
                    if ext == '.rc':
                        services = re.findall(r'^\s*service\s+(\S+)\s+(\S+)', data.decode('utf-8', 'replace'), re.M)
                        if services:
                            catalog['services'][key] = services
                    if ext == '.xml' and 'manifest' in path:
                        root = ET.fromstring(data)
                        for hal in root.findall('hal'):
                            catalog['hal'].append(dict(path=key, name=hal.findtext('name'),
                                version=[v.text for v in hal.findall('version')], format=hal.get('format'),
                                interfaces=[v.text for v in hal.iter('name')][1:],
                                fq=[v.text for v in hal.findall('fqname')]))
                    if ext in ('.rc', '.xml', '.conf', '.te', '.prop') or key in catalog['elf']:
                        nodes = sorted({m.decode() for m in devnodes.findall(data)})
                        if nodes:
                            catalog['nodes'][key] = nodes
                except (ValueError, KeyError, IndexError, zipfile.BadZipFile, ET.ParseError, struct.error) as exc:
                    catalog['errors'].append([key, str(exc)])
                del data
        print(family, sum(p.startswith(prefix) for p in catalog['files']), 'paths', flush=True)
    with zipfile.ZipFile(INVENTORY, 'x', zipfile.ZIP_DEFLATED) as out:
        out.writestr('catalog.json', json.dumps(catalog, indent=1))
    print({key: len(value) for key, value in catalog.items()})
    print(collections.Counter(r['bits'] for r in catalog['elf'].values()))


def getfile(key, catalog):
    family = key.split(':')[0]
    with zipfile.ZipFile(IMAGES) as bundle, IMAGES.open('rb') as f:
        fs = Ext4(f, bundle.getinfo('raw/' + family + '.img'))
        info = catalog['files'][key]
        result = fs.file_data(fs.inode(info['inode']))
        require(hashlib.sha256(result).hexdigest() == info['sha256'], 'member hash mismatch')
        return result


if __name__ == '__main__':
    inventory()
