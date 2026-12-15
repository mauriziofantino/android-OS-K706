"""Reconstruct K706 images without mounting or executing the input.

Supported: Android 10 LP v10 (one super device); boot header v2;
full block OTA v4 new/zero/erase only. Unknown opcodes fail closed.
"""
import collections
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Local/py'))
import brotli
from verify import RAW, OTAS, LOCAL, require, digest

BLOCK = 4096
CHUNK = 4 * 1024 * 1024
OTAHASH = {
    '2023': '8dbfc68ebe478f04fa67d8d66c8216ed0289aaa40ef3641089a0a506c896a7b9',
    '2026': 'd101a80f7fa77720f903581870ea4863047507142ebb0d98659d8b7bd7196fdc',
}


def sha(data):
    return hashlib.sha256(data).digest()


def parse_lp(image):
    image.seek(4096)
    geom = image.read(4096)
    require(geom == image.read(4096), 'geometry mirror')
    magic, size, checksum, maximum, count, block = struct.unpack_from('<II32sIII', geom)
    require(magic == 0x616c4467 and size == 52 and block == 4096, 'geometry')
    require(checksum == sha(geom[:8] + bytes(32) + geom[40:size]), 'geometry hash')
    require(0 < count <= 4 and 4096 <= maximum <= 1048576, 'slot bounds')
    slots = [image.read(maximum) for i in range(2 * count)]
    require(slots[:count] == slots[count:], 'metadata mirrors')
    image.seek(0, 2)
    end = image.tell()
    parsed = []
    for slot in slots[:count]:
        magic, major, minor, headsize, headsha, tablesize, tablesha = struct.unpack_from('<IHHI32sI32s', slot)
        require(magic == 0x414c5030 and major == 10 and headsize in (128, 256), 'LP header')
        require(sha(slot[:12] + bytes(32) + slot[44:headsize]) == headsha, 'LP checksum')
        table = slot[headsize:headsize + tablesize]
        require(len(table) == tablesize and sha(table) == tablesha, 'table checksum')

        def records(index, fmt):
            offset, n, width = struct.unpack_from('<III', slot, 80 + 12 * index)
            require(width == struct.calcsize(fmt) and offset + n * width <= tablesize, 'LP table')
            return [struct.unpack_from(fmt, table, offset + k * width) for k in range(n)]

        partitions = records(0, '<36sIIII')
        extents = records(1, '<QIQI')
        groups = records(2, '<36sIQ')
        devices = records(3, '<QIIQ36sI')
        require(len(devices) == 1 and devices[0][3] == end, 'super size/devices')
        mapping = {}
        used = []
        for rawname, attr, first, n, group in partitions:
            name = rawname.rstrip(b'\0').decode('ascii')
            require(name in ('product', 'system', 'vendor') and name not in mapping, 'LP name')
            require(group < len(groups) and first + n <= len(extents), 'LP extent index')
            mapping[name] = []
            for length, kind, sector, device in extents[first:first + n]:
                require(device == 0 and kind in (0, 1), 'extent type')
                if kind == 0:
                    require(sector >= devices[0][0] and (sector + length) * 512 <= end, 'extent bounds')
                    used.append((sector, sector + length))
                mapping[name].append((sector * 512 if kind == 0 else None, length * 512))
        used.sort()
        require(all(a[1] <= b[0] for a, b in zip(used, used[1:])), 'LP overlap')
        parsed.append(mapping)
    return parsed


def export_lp(image, layout, folder):
    for name, ranges in layout.items():
        with (folder / name).open('xb') as out:
            for offset, size in ranges:
                if offset is not None:
                    image.seek(offset)
                while size:
                    n = min(CHUNK, size)
                    part = image.read(n) if offset is not None else bytes(n)
                    require(len(part) == n, 'short extent')
                    out.write(part)
                    size -= n


def newc(data):
    pos = 0
    catalog = []
    while pos < len(data):
        require(data[pos:pos + 6] in (b'070701', b'070702'), 'cpio magic')
        fields = [int(data[pos + 6 + j * 8:pos + 14 + j * 8], 16) for j in range(13)]
        length, namelen = fields[6], fields[11]
        pos += 110
        name = data[pos:pos + namelen - 1].decode('utf-8', 'replace')
        pos = (pos + namelen + 3) & ~3
        if name == 'TRAILER!!!':
            return catalog
        require(pos + length <= len(data), 'truncated cpio member')
        catalog.append([name, fields[1], pos, length, sha(data[pos:pos + length]).hex()])
        pos = (pos + length + 3) & ~3
    raise ValueError('missing trailer')


def split_boot(payload):
    require(payload[:8] == b'ANDROID!', 'boot magic')
    kernel, _, rd, _, second, _, _, page, version, _ = struct.unpack_from('<10I', payload, 8)
    overlay, dtoff, headsize, dtb, addr = struct.unpack_from('<IQIIQ', payload, 1632)
    require(page == 2048 and version == 2 and headsize == 1660 and second == 0, 'boot format')

    def aligned(size):
        return (size + page - 1) // page * page

    rdoff = page + aligned(kernel)
    dtstart = rdoff + aligned(rd)
    if overlay:
        require(dtoff == dtstart, 'recovery dtbo offset')
    tree = dtstart + aligned(overlay)
    require(payload[tree:tree + 4] == bytes.fromhex('d00dfeed'), 'boot DTB')
    require(tree + dtb <= len(payload), 'boot DTB bounds')
    ramdisk = payload[rdoff:rdoff + rd]
    decoded = gzip.decompress(ramdisk)
    result = {'header': version, 'page': page, 'kernel_bytes': kernel, 'dtb_bytes': dtb,
              'ramdisk_bytes': rd, 'dtbo_bytes': overlay, 'cpio': newc(decoded)}
    parts = {'Image': payload[page:page + kernel], 'ramdisk.cpio.gz': ramdisk,
             'board.dtb': payload[tree:tree + dtb]}
    if overlay:
        parts['overlay.img'] = payload[dtoff:dtoff + overlay]
    return result, parts


def transfer(commands, size):
    lines = commands.splitlines()
    require(size % BLOCK == 0 and lines[0] == '4' and lines[2:4] == ['0', '0'], 'OTA type')
    blocks = size // BLOCK
    mark = bytearray(blocks)
    order = []
    for line in lines[4:]:
        verb, arg = line.split()
        code = {'new': 1, 'zero': 2, 'erase': 3}[verb]
        items = list(map(int, arg.split(',')))
        require(items[0] == len(items) - 1 and items[0] % 2 == 0, 'range count')
        for start, stop in zip(items[1::2], items[2::2]):
            require(0 <= start < stop <= blocks and not any(mark[start:stop]), 'OTA overlaps')
            mark[start:stop] = bytes([code]) * (stop - start)
            if code == 1:
                order.append((start * BLOCK, (stop - start) * BLOCK))
    require(mark.count(1) + mark.count(2) == int(lines[1]), 'OTA defined block total')
    return order, mark


def reconstruct(ota, name, size, out):
    commands = ota.read(name + '.transfer.list').decode()
    require(ota.getinfo(name + '.patch.dat').file_size == 0, 'delta OTA unsupported')
    ranges, mark = transfer(commands, size)
    dec = brotli.Decompressor()
    with ota.open(name + '.new.dat.br') as stream, out.open('xb') as dst:
        dst.truncate(size)  # zero representation for all holes. Mark defines semantics.
        data = b''
        for address, count in ranges:
            dst.seek(address)
            while count:
                while not data:
                    compressed = stream.read(65536)
                    require(compressed, 'short brotli')
                    data = dec.process(compressed)
                length = min(count, len(data))
                dst.write(data[:length])
                data = data[length:]
                count -= length
        while not dec.is_finished():
            compressed = stream.read(65536)
            require(compressed and not dec.process(compressed), 'extra brotli output')
        require(not data and not stream.read(1), 'trailing payload')
    return mark


def compare(new, original, marks):
    kinds = ['undefined', 'new', 'zero', 'erase']
    counts = {key: {'same': 0, 'different': 0, 'no_raw': 0} for key in kinds}
    with new.open('rb') as a, original.open('rb') as b:
        for offset in range(0, len(marks), CHUNK // BLOCK):
            buf1, buf2 = a.read(CHUNK), b.read(CHUNK)
            flags = marks[offset:offset + CHUNK // BLOCK]
            if buf1 == buf2:
                for flag, n in collections.Counter(flags).items():
                    counts[kinds[flag]]['same'] += n
                continue
            for index, flag in enumerate(flags):
                begin = index * BLOCK
                end = begin + BLOCK
                key = 'no_raw' if end > len(buf2) else 'different' if buf1[begin:end] != buf2[begin:end] else 'same'
                counts[kinds[flag]][key] += 1
    counts['raw_only_blocks'] = max(0, original.stat().st_size // BLOCK - len(marks))
    return counts


def sizes(ota):
    plan = ota.read('dynamic_partitions_op_list').decode()
    return {name: int(size) for name, size in re.findall(r'^resize (\w+) (\d+)', plan, re.M)}


def make_bundle():
    destination = LOCAL / 'Firmware.zip'
    require(not destination.exists(), 'preserving earlier output')
    require(shutil.disk_usage(LOCAL).free > 23 * 1024**3, 'requires 23 GiB scratch/free')
    report = dict(sha256={}, boot={}, ota={}, script=digest(Path(__file__)))
    for y, expected in OTAHASH.items():
        require(digest(OTAS / y / 'update.zip') == expected, 'unexpected original ' + y)
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        temp = Path(folder)
        result = temp / 'working.zip'
        with zipfile.ZipFile(result, 'x', allowZip64=True) as bundle:
            def archive(member, content):
                if isinstance(content, bytes):
                    report['sha256'][member] = sha(content).hex()
                    bundle.writestr(member, content)
                else:
                    report['sha256'][member] = digest(content)
                    bundle.write(content, member)

            with (RAW / 'super.img').open('rb') as image:
                slots = parse_lp(image)
                with zipfile.ZipFile(OTAS / '2026/update.zip') as ota:
                    expected = sizes(ota)
                candidates = [i for i, slot in enumerate(slots) if {
                    name: sum(n for pos, n in ranges) for name, ranges in slot.items()} == expected]
                require(len(candidates) == 1, 'ambiguous LP slot')
                report.update(slots=slots, selected=candidates[0])
                export_lp(image, slots[candidates[0]], temp)
            images = {name: temp / name for name in expected}
            images.update({name: RAW / (name + '.img') for name in ('socko', 'odmko')})
            for name, path in images.items():
                archive('raw/' + name + '.img', path)
                print('RAW', name, path.stat().st_size, flush=True)
            for name in ('boot', 'recovery'):
                index, parts = split_boot((RAW / (name + '.img')).read_bytes())
                report['boot'][name] = index
                for part, payload in parts.items():
                    archive(name + '/' + part, payload)
            dtbo = (RAW / 'dtbo.img').read_bytes()
            magic, n, head, stride, total, offset, _, _ = struct.unpack_from('>8I', dtbo)
            require(magic == 0xd7b7ab1e and n <= len(dtbo) and stride == 32, 'dtbo table')
            for i in range(total):
                length, start = struct.unpack_from('>II', dtbo, offset + i * stride)
                require(start + length <= n, 'DT overlay')
                archive(f'dtbo/{i}.dtbo', dtbo[start:start + length])
            archive('boot/runtime.dtb', RAW / 'Kernel/runtime.dtb')
            for year in ('2026', '2023'):
                report['ota'][year] = {}
                with zipfile.ZipFile(OTAS / year / 'update.zip') as ota:
                    geometry = sizes(ota)
                    geometry['socko'] = images['socko'].stat().st_size
                    require(set(geometry) == {'product', 'system', 'vendor', 'socko'}, 'OTA set')
                    for name, length in geometry.items():
                        tmp = temp / 'reconstructed'
                        marks = reconstruct(ota, name, length, tmp)
                        result_counts = compare(tmp, images[name], marks)
                        report['ota'][year][name] = result_counts
                        archive(year + '/' + name + '.img', tmp)
                        archive(year + '/' + name + '.blocks', bytes(marks))
                        tmp.unlink()
                        print(year, name, length, json.dumps(result_counts), flush=True)
            bundle.writestr('report.json', json.dumps(report, indent=2))
        result.rename(destination)
    print('ZIP64 bytes', destination.stat().st_size, 'slot', report['selected'])


if __name__ == '__main__':
    make_bundle()
