"""Read-only V3 + GPT verification. Optionally compare the private discovery baseline."""
import csv
from pathlib import Path
import hashlib
import json
import struct
import zipfile
import zlib

DEV = Path(__file__).resolve().parents[1]
ROOT = DEV.parent
RAW = ROOT / 'ROCO_K706_Backup_V3'
TEST = ROOT / 'ROCO_Test'
LOCAL = DEV / 'Local'
if not RAW.is_dir() and (LOCAL / 'raw-subset' / 'GPT').is_dir():
    # A portable bundle (Scripts/k706_bundle.py) on another host: only the two GPT sector images of the archive,
    # which the eMMC layout needs; the archive itself never leaves the lab PC.
    RAW = LOCAL / 'raw-subset'
OTAS = DEV / 'Android' / 'Firmware_History'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(filename):
    with filename.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def gpt(source, primary):
    return gpt_bytes(source.read_bytes(), primary)


def gpt_bytes(data, primary):
    """Check a captured sector range or the same range read from a virtual eMMC."""
    offset = 512 if primary else len(data) - 512
    fields = struct.unpack_from('<8s4I4Q16sQ3I', data, offset)
    magic, rev, size, crc, reserved, cur, alt, first, last, guid, index, count, width, table_crc = fields
    require(magic == b'EFI PART' and 92 <= size <= 512 and reserved == 0, 'GPT header')
    header = bytearray(data[offset:offset + size])
    header[16:20] = bytes(4)
    require(zlib.crc32(header) == crc, 'GPT header CRC')
    begin = offset + (index - cur) * 512
    table = data[begin:begin + count * width]
    require(len(table) == count * width and width >= 128, 'truncated table')
    require(zlib.crc32(table) == table_crc, 'GPT table CRC')
    partitions = []
    for i in range(count):
        entry = table[i * width:(i + 1) * width]
        if entry[:16] == bytes(16):
            continue
        start, stop = struct.unpack_from('<QQ', entry, 32)
        name = entry[56:128].decode('utf-16-le').rstrip('\0')
        require(first <= start <= stop <= last, 'GPT range')
        partitions.append((start, stop, name))
    partitions.sort()
    require(all(a[1] < b[0] for a, b in zip(partitions, partitions[1:])), 'overlap')
    require(len({p[2] for p in partitions}) == len(partitions), 'duplicate names')
    return cur, alt, first, last, guid, table, partitions


def layout():
    first = gpt(RAW / 'GPT/emmc_first_sectors_clean.img', True)
    second = gpt(RAW / 'GPT/emmc_last_sectors_clean.img', False)
    require(first[:2] == second[1::-1] and first[2:] == second[2:], 'GPT mirror')
    require(first[0] == 1 and len(first[-1]) == 46, 'Unexpected geometry')
    return first[1] + 1, first[-1]


def check():
    hashes = {}

    def cached(path):
        if path not in hashes:
            hashes[path] = digest(path)
        return hashes[path]

    total_sectors, geometry = layout()
    sizes = {name: (right - left + 1) * 512 for left, right, name in geometry}
    sizes.pop('userdata')
    sizes.update(mmcblk0boot0=4194304, mmcblk0boot1=4194304)
    with (RAW / 'manifest.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == 47 and {r['Partition'] for r in rows} == set(sizes), 'V3 set')
    require({p.stem for p in RAW.glob('*.img')} == set(sizes), 'root image set')
    for row in rows:
        name = row['Partition']
        path = RAW / (name + '.img')
        require(path.stat().st_size == int(row['Bytes']) == sizes[name], 'size: ' + name)
        require(cached(path) == row['SHA256'].lower() == row['RemoteSHA256'].lower(), 'hash: ' + name)
        require(row['Verified'].lower() == 'true', 'acquisition: ' + name)
    for pair in (('mmcblk0boot0', 'mmcblk0boot1'), ('uboot', 'uboot_bak')):
        require(len({cached(RAW / (n + '.img')) for n in pair}) == 1, 'copies differ')
    entries = (RAW / 'Validation/SHA256SUMS.txt').read_text(encoding='utf-8-sig').splitlines()
    remaps = []
    for line in entries:
        key, name = line[:64], line[66:]
        path = (RAW / name).resolve()
        require(path.is_relative_to(RAW), 'path outside V3')
        if not path.exists() and name == 'Original_Firmware/Android/update.zip':
            path = OTAS / '2026/update.zip'
            remaps.append(name)
        require(cached(path) == key.lower(), 'historic hash: ' + name)
    result = dict(images=47, table_count=len(geometry), sectors=total_sectors,
                  mirrored=True, historic=len(entries), alternate_location=remaps,
                  excluded=['userdata', 'RPMB'], status='VERIFIED')
    archive = LOCAL / 'Session.zip'
    if archive.exists():
        with zipfile.ZipFile(archive) as vault:
            if 'discovery/initial.json' in vault.namelist():
                baseline = json.loads(vault.read('discovery/initial.json'))
                for name, (size, ns, sha) in baseline.items():
                    path = (ROOT / name).resolve()
                    require(path.is_relative_to(ROOT), 'untrusted discovery entry')
                    st = path.stat()
                    require((st.st_size, st.st_mtime_ns, cached(path)) == (size, ns, sha), name)
                for base in (RAW, TEST):
                    observed = {p.relative_to(ROOT).as_posix() for p in base.rglob('*') if p.is_file()}
                    require(observed == {n for n in baseline if n.startswith(base.name + '/')}, 'file set')
                result['original_files_rechecked'] = len(baseline)
    return result


if __name__ == '__main__':
    print(json.dumps(check(), indent=2))
