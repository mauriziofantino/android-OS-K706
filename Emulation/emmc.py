"""Disposable virtual eMMC for the STOCK configuration, built from working copies of original partitions.

Layout expected by QEMU's eMMC model: [BOOT0 4 MiB][BOOT1 4 MiB][user area]. The user area reproduces
the original GPT geometry: the original primary and secondary GPT sectors, then a copy of every acquired
partition image at its GPT offset. ``userdata`` was never acquired and stays zero (synthetic, sparse).
RPMB is not modelled. Original files are opened read-only and never modified; every copy is verified
with ``qemu-img compare`` against its source. The base image lives in Local/k706-qemu/emmc/ and every
run uses its own copy-on-write overlay (``overlay()``), so runs cannot alter the base or each other.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'Scripts'))
from verify import RAW, LOCAL, layout, require  # noqa: E402

QEMU_IMG = LOCAL / 'qemu' / 'qemu-img.exe'
STORE = LOCAL / 'k706-qemu' / 'emmc'
BASE_IMAGE = STORE / 'stock-base.qcow2'
BOOT_PART = 4 * 1024 * 1024
GPT_HEAD = RAW / 'GPT' / 'emmc_first_sectors_clean.img'
GPT_TAIL = RAW / 'GPT' / 'emmc_last_sectors_clean.img'


def qemu_img(*args, timeout=3600):
    child = subprocess.run([str(QEMU_IMG), *map(str, args)], capture_output=True, text=True, timeout=timeout)
    require(child.returncode == 0, f'qemu-img {args[0]} failed: {child.stderr[-600:]}')
    return child.stdout


def region(image, offset, size):
    return (f'driver=raw,offset={offset},size={size},file.driver=qcow2,'
            f'file.file.driver=file,file.file.filename={image}')


def plan():
    """(name, source, offset in the eMMC image, size) for every region written."""
    total_sectors, geometry = layout()
    user = 2 * BOOT_PART
    items = [('mmcblk0boot0', RAW / 'mmcblk0boot0.img', 0, BOOT_PART),
             ('mmcblk0boot1', RAW / 'mmcblk0boot1.img', BOOT_PART, BOOT_PART),
             ('gpt-primary', GPT_HEAD, user, GPT_HEAD.stat().st_size),
             ('gpt-secondary', GPT_TAIL, user + total_sectors * 512 - GPT_TAIL.stat().st_size,
              GPT_TAIL.stat().st_size)]
    for first, last, name in geometry:
        if name == 'userdata':
            continue
        source = RAW / f'{name}.img'
        size = (last - first + 1) * 512
        require(source.is_file() and source.stat().st_size == size, f'{name}: image missing or size differs')
        items.append((name, source, user + first * 512, size))
    return total_sectors, user + total_sectors * 512, items


def build(force=False):
    total_sectors, image_size, items = plan()
    STORE.mkdir(parents=True, exist_ok=True)
    if BASE_IMAGE.exists():
        if not force:
            return verify()
        BASE_IMAGE.unlink()
    started = time.monotonic()
    qemu_img('create', '-f', 'qcow2', BASE_IMAGE, image_size)
    for name, source, offset, size in items:
        qemu_img('convert', '-n', '-f', 'raw', source, '--target-image-opts', region(BASE_IMAGE, offset, size))
    result = verify()
    result['build_s'] = round(time.monotonic() - started, 1)
    return result


def verify():
    """Byte-compare every written region with its original source; userdata must read as zero."""
    total_sectors, image_size, items = plan()
    info = json.loads(qemu_img('info', '--output=json', BASE_IMAGE))
    require(info['virtual-size'] == image_size, 'virtual size differs from the GPT geometry')
    qemu_img('check', BASE_IMAGE)
    compared = []
    for name, source, offset, size in items:
        child = subprocess.run([str(QEMU_IMG), 'compare', '--image-opts',
                                f'driver=raw,file.driver=file,file.filename={source}',
                                region(BASE_IMAGE, offset, size)], capture_output=True, text=True, timeout=3600)
        require(child.returncode == 0, f'{name}: copy differs from the original ({child.stdout.strip()})')
        compared.append(name)
    return {'image': str(BASE_IMAGE), 'virtual_size': image_size, 'user_sectors': total_sectors,
            'regions_verified': len(compared), 'allocated_bytes': info.get('actual-size'),
            'synthetic': ['userdata (zero)', 'RPMB absent']}


def overlay(target, userdata='blank', graphics='mali'):
    """Fresh copy-on-write overlay for one run; the base stays unchanged.

    userdata='blank' stacks the overlay directly on the base (userdata all zero, the negative control);
    userdata='ext4' (or the diagnostic 'ext4-logcat') stacks it on a synthetic userdata layer built by
    Emulation/userdata.py.
    graphics='mali' keeps the original graphics stack; graphics='swiftshader' inserts the STOCK_SWIFTSHADER
    layer of Emulation/graphics/profiles.py (built on demand above the userdata layer) under the run overlay.
    """
    target = Path(target)
    if target.exists():
        target.unlink()
    from Emulation import userdata as synthetic
    if userdata == 'blank':
        backing = BASE_IMAGE
    elif userdata in synthetic.FIXTURES:
        synthetic.build(userdata)
        backing = synthetic.layer_path(userdata)
    else:
        raise ValueError(userdata)
    if graphics != 'mali':
        from Emulation.graphics import profiles
        backing = Path(profiles.build(graphics, userdata)['layer'])
    qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, target)
    return target


def receipt(result, prefix='emmc'):
    import zipfile
    result = dict(result, utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  qemu_img=qemu_img('--version').splitlines()[0])
    with zipfile.ZipFile(LOCAL / 'S3.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(f'{prefix}/{time.time_ns()}/result.json', json.dumps(result, indent=1))
    return result


if __name__ == '__main__':
    print(json.dumps(receipt(build('--force' in sys.argv)), indent=1))
