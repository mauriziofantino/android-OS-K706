"""Project-scoped fetch. Never run an installer. Use CPython 3.11 x64 and 7-Zip."""
import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request

BASE = Path(__file__).resolve().parents[1]
LOCAL = BASE / 'Local'
GKI_COMMIT = '53f5d249d8ca2d350a65cdf8e8131599b1c9f9e0'
GKI_BLOB = '8b38752d711445044c2766afcf960c9f2a6a64d9'
GKI_URL = f'https://android.googlesource.com/kernel/prebuilts/6.12/arm64/+/{GKI_COMMIT}/kernel-6.12-gz?format=TEXT'
QEMU_FILE = 'qemu-w64-setup-20261213.exe'
QEMU_URL = 'https://qemu.weilnetz.de/w64/2026/' + QEMU_FILE
QEMU_SHA512 = 'ab1bfb3038718415ca20fe1243ed5af6cd5aabd9a20884af003a2398361ce57a238e05377b80a1b0e077886bb26d8dbd162f40b9bd582b0c3b0f2b8cbca73bee'


def download(url, max_mib):
    req = urllib.request.Request(url, headers={'User-Agent': 'K706-Next-Engineering/0.1'})
    with urllib.request.urlopen(req, timeout=90) as response:
        payload = response.read(max_mib * 1048576 + 1)
        if len(payload) > max_mib * 1048576:
            raise ValueError('Unexpected size')
        return payload


def kernel():
    target = LOCAL / 'Image'
    if target.exists():
        raise FileExistsError('Refusing to overwrite Image')
    data = base64.b64decode(download(GKI_URL, 80), validate=True)
    git_hash = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
    if git_hash != GKI_BLOB:
        raise ValueError('Android Gitiles blob differs')
    raw = gzip.decompress(data)
    if raw[56:60] != b'ARMd':
        raise ValueError('Not ARM64 Image')
    print('GKI', GKI_URL, git_hash, 'gzip SHA256', hashlib.sha256(data).hexdigest())
    print('Image SHA256', hashlib.sha256(raw).hexdigest(), 'bytes', len(raw))
    offset = raw.find(b'Linux version ')
    print(raw[offset:offset + 240].split(b'\0')[0].decode(errors='replace'))
    with target.open('xb') as output:
        output.write(raw)


def qemu():
    target = LOCAL / 'qemu'
    if target.exists():
        raise FileExistsError('Refusing to overwrite portable qemu')
    seven = Path(os.environ['ProgramFiles']) / '7-Zip' / '7z.exe'
    if not seven.is_file():
        raise RuntimeError('Needs existing 7-Zip reader')
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        bundle = Path(folder) / QEMU_FILE
        payload = download(QEMU_URL, 240)
        if hashlib.sha512(payload).hexdigest() != QEMU_SHA512:
            raise ValueError('QEMU publisher SHA512 differs')
        print('QEMU', QEMU_URL, 'SHA512', QEMU_SHA512, len(payload), flush=True)
        bundle.write_bytes(payload)
        del payload
        subprocess.run([seven, 'x', '-y', '-bd', bundle, '-o' + str(target),
                        'qemu-system-aarch64.exe', 'qemu-img.exe', '*.dll',
                        'share/qemu/*.bin', 'share/*.bin', 'share/edk2-*.fd'], check=True)
    subprocess.run([target / 'qemu-system-aarch64.exe', '--version'], check=True)


def wheels():
    if sys.version_info[:2] != (3, 11) or sys.maxsize < 2**32:
        raise RuntimeError('Use a CPython 3.11 x64 terminal')
    if (LOCAL / 'py').exists():
        raise FileExistsError('Dependencies already staged; do not merge')
    subprocess.run([sys.executable, '-B', '-m', 'pip', '--isolated', 'install',
                    '--no-cache-dir', '--disable-pip-version-check', '--only-binary=:all:',
                    '--no-deps', '--no-compile', '--require-hashes', '--target', LOCAL / 'py',
                    '-r', BASE / 'Scripts' / 'requirements.lock'], check=True)


if __name__ == '__main__':
    os.chdir(BASE)
    scratch = LOCAL / 'tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch),
                      PYTHONDONTWRITEBYTECODE='1', PIP_DISABLE_PIP_VERSION_CHECK='1')
    if shutil.disk_usage(BASE).free < 2 * 1024**3:
        raise RuntimeError('Need 2 GiB free for staging')
    actions = {'kernel': kernel, 'qemu': qemu, 'wheels': wheels}
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=actions)
    actions[parser.parse_args().action]()
