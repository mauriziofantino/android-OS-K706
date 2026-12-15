"""Geometry-only, synthetic GPT/empty eMMC. No identifiers or original sectors copied."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
import zlib

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'Scripts'))
from verify import layout, require, gpt, LOCAL, digest

TOOL = LOCAL / 'qemu' / 'qemu-img.exe'
BASELINE = LOCAL / 'geometry.qcow2'
DELTA = LOCAL / 'work.qcow2'


def identifier(label):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'urn:k706-sil:' + label).bytes_le


def sectors():
    count, partitions = layout()
    last = count - 1
    types = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le
    entries = b''.join(struct.pack('<16s16sQQQ72s', types, identifier(name), left, right, 0,
                                    name.encode('utf-16-le')) for left, right, name in partitions)
    table = entries.ljust(16384, b'\0')
    require(len(table) == 16384, 'GPT entry capacity')

    def header(primary):
        position, alternate, start = (1, last, 2) if primary else (last, 1, last - 32)
        raw = struct.pack('<8s4I4Q16sQ3I', b'EFI PART', 65536, 92, 0, 0, position, alternate,
                          34, last - 33, identifier('disk'), start, 128, 128, zlib.crc32(table))
        return (raw[:16] + struct.pack('<I', zlib.crc32(raw)) + raw[20:]).ljust(512, b'\0')

    mbr = bytearray(512)
    mbr[446:462] = struct.pack('<B3sB3sII', 0, b'\0\x02\0', 0xee, b'\xff' * 3, 1, last)
    mbr[510:] = b'\x55\xaa'
    return count, bytes(mbr) + header(True) + table, table + header(False)



def sparse_seed(stream, size, front, tail):
    """QCOW2 v3 seed. Two mapped clusters, no other guest data and no backing path."""
    bits = 16
    cluster = 1 << bits
    per_l2 = cluster // 8
    last = (size - 1) // cluster
    l1_count = 1 + last // per_l2
    flag = 1 << 63
    require(l1_count > 1 and l1_count * 8 < cluster, 'L1 size')
    require(size - len(tail) >= last * cluster, 'GPT tail spans clusters')
    header = struct.pack('>IIQIIQIIQQIIQQQQII',
                         0x514649fb, 3, 0, 0, bits, size, 0, l1_count, 3 * cluster,
                         cluster, 1, 0, 0, 0, 0, 0, 4, 104)
    stream.write(header)
    stream.seek(cluster)
    stream.write(struct.pack('>Q', 2 * cluster))
    stream.seek(2 * cluster)
    stream.write(struct.pack('>8H', *[1] * 8))
    for i, block in enumerate((0, last)):
        stream.seek(3 * cluster + (block // per_l2) * 8)
        stream.write(struct.pack('>Q', flag | ((4 + i) * cluster)))
        stream.seek((4 + i) * cluster + block % per_l2 * 8)
        stream.write(struct.pack('>Q', flag | ((6 + i) * cluster)))
    stream.seek(6 * cluster)
    stream.write(front)
    stream.seek(7 * cluster + size - last * cluster - len(tail))
    stream.write(tail)
    stream.truncate(8 * cluster)


def build():
    require(not BASELINE.exists() and not DELTA.exists(), 'refuse to touch an existing disk')
    count, front, tail = sectors()
    evidence = []
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as location:
        scratch = Path(location)
        env = dict(os.environ, TMP=location, TEMP=location)

        def qemu(*args):
            proc = subprocess.run([TOOL, *args], cwd=scratch, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=90, env=env)
            evidence.append(dict(command=list(args), exit=proc.returncode,
                                 stdout=proc.stdout, stderr=proc.stderr))
            require(proc.returncode == 0, proc.stderr)
            return proc.stdout

        with (scratch / BASELINE.name).open('xb') as stream:
            sparse_seed(stream, count * 512, front, tail)
        info = json.loads(qemu('info', '-f', 'qcow2', '--output=json', BASELINE.name))
        require(info['virtual-size'] == count * 512, 'virtual size')
        qemu('check', '-f', 'qcow2', BASELINE.name)
        base = scratch / BASELINE.name
        initial = digest(base)
        require(base.stat().st_size < 4 * 1024**2, 'unexpected allocation')
        for generation in (1, 2):
            qemu('create', '-f', 'qcow2', '-F', 'qcow2', '-b', BASELINE.name, DELTA.name)
            qemu('check', '-f', 'qcow2', DELTA.name)
            for off, length, name in [(0, 34, 'head'), (count - 33, 33, 'end')]:
                qemu('dd', '-f', 'qcow2', '-O', 'raw', 'if=' + DELTA.name,
                     'of=' + name, 'bs=512', 'skip=' + str(off),
                     *(['count=' + str(length)] if off == 0 else []))
            head, end = gpt(scratch / 'head', True), gpt(scratch / 'end', False)
            require(head[2:] == end[2:] and head[-1] == layout()[-1], 'overlay GPT')
            if generation == 1:
                qemu('snapshot', '-c', 'unit-baseline', DELTA.name)
                require('unit-baseline' in qemu('snapshot', '-l', DELTA.name), 'snapshot')
                (scratch / DELTA.name).unlink()  # only this disposable test overlay
        require(digest(base) == initial, 'base modified')
        require('unit-baseline' not in qemu('snapshot', '-l', DELTA.name), 'stale state')
        report = dict(test='T-DISK', target='A / file only', kernel=None, mcu=None,
                      hardware='synthetic IDs, GPT geometry; no data or RPMB',
                      software=qemu('--version').splitlines()[0], sectors=count,
                      gpt_mirror=True, reset=True, base_sha256=initial,
                      allocated=base.stat().st_size, commands=evidence)
        base.rename(BASELINE)
        (scratch / DELTA.name).rename(DELTA)
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr('storage/' + str(time.time_ns()) + '.json', json.dumps(report, indent=2))
    print({k: v for k, v in report.items() if k != 'commands'})


if __name__ == '__main__':
    build()
