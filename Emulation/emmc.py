"""Disposable virtual eMMC for the STOCK configuration, built from working copies of original partitions.

Layout expected by QEMU's eMMC model: [BOOT0 4 MiB][BOOT1 4 MiB][user area]. The user area reproduces
the original GPT geometry: the original primary and secondary GPT sectors, then a copy of every acquired
partition image at its GPT offset. ``userdata`` was never acquired and stays zero (synthetic, sparse).
RPMB is not modelled. Original files are opened read-only and never modified; every copy is verified
with ``qemu-img compare`` against its source. The base image lives in Local/k706-qemu/emmc/ and every
run uses its own copy-on-write overlay (``overlay()``), so runs cannot alter the base or each other.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'Scripts'))
from verify import RAW, LOCAL, layout, require  # noqa: E402

QEMU_IMG = LOCAL / 'qemu' / 'qemu-img.exe'
if os.name != 'nt':                 # macOS/Linux: the qemu-img of the portable k706 build, or K706_QEMU_IMG
    QEMU_IMG = Path(os.environ.get('K706_QEMU_IMG', LOCAL / 'k706-qemu' / 'bin' / 'qemu-img'))
STORE = LOCAL / 'k706-qemu' / 'emmc'
BASE_IMAGE = STORE / 'stock-base.qcow2'
STATES = LOCAL / 'k706-qemu' / 'states'
STATE_PREFIX = 'k706-state-'
STATE_NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,47}')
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


def overlay_on(target, backing):
    """Fresh copy-on-write run overlay on an explicit backing image (an A10_EMU adaptation layer)."""
    target = Path(target)
    if target.exists():
        target.unlink()
    qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, target)
    return target


# ---------------------------------------------------------------- named device states (warm boot)
def file_sha256(path, chunk=8 << 20):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(chunk), b''):
            digest.update(block)
    return digest.hexdigest()


def state_paths(name):
    require(bool(STATE_NAME.fullmatch(name or '')), f'invalid state name {name!r} (use a-z, 0-9 and -)')
    return STATES / f'{STATE_PREFIX}{name}.qcow2', STATES / f'{STATE_PREFIX}{name}.json'


def backing_chain(image):
    """[(path, format)] of every image below ``image``, nearest first, as qemu-img reports it."""
    entries = json.loads(qemu_img('info', '--backing-chain', '--output=json', image))
    return [(entry['filename'], entry.get('format')) for entry in entries[1:]]


def local_relative(path):
    """POSIX path of an image below Local/ (host independent), or None when it lies elsewhere."""
    try:
        return Path(path).resolve().relative_to(LOCAL.resolve()).as_posix()
    except ValueError:
        return None


def describe_layers(chain, portable=False):
    """Identity of the layers below a state: full SHA-256 except the large verified base (size and mtime).

    portable=True (states exported by Scripts/k706_bundle.py for another host): every layer, the base included,
    by its path below Local/, size and SHA-256, so the identity does not depend on the host's absolute paths or
    file times."""
    layers = []
    for path, image_format in chain:
        path = Path(path)
        if portable:
            layers.append({'relpath': local_relative(path), 'format': image_format, 'bytes': path.stat().st_size,
                           'sha256': file_sha256(path)})
            continue
        entry = {'path': str(path), 'format': image_format, 'bytes': path.stat().st_size}
        if path.resolve() == BASE_IMAGE.resolve():
            entry['mtime_ns'] = path.stat().st_mtime_ns            # built and verified by build()
        else:
            entry['sha256'] = file_sha256(path)
        layers.append(entry)
    return layers


def infer_profiles(chain):
    """(userdata kind, graphics profile) of a run overlay from the names of the layers below it."""
    names = [Path(path).name for path, _ in chain]
    userdata = next((name[len('stock-userdata-'):-len('.qcow2')] for name in names
                     if name.startswith('stock-userdata-')), 'blank')
    graphics = 'swiftshader' if any(name.startswith('stock-gfx-swiftshader-') for name in names) else 'mali'
    return userdata, graphics


def infer_adaptations(chain):
    """A10_EMU adaptations recorded by the stamps of the adaptation layers in a backing chain ([] = STOCK).

    A layer named like an adaptation layer without a readable stamp counts as 'unknown', so such a chain can
    never be classified as STOCK."""
    found = []
    for path, _ in chain:
        path = Path(path)
        if path.name.startswith('a10emu-'):
            stamp = path.with_suffix('.json')
            try:
                found.extend(json.loads(stamp.read_text(encoding='utf-8'))['adaptations'])
            except (OSError, ValueError, KeyError):
                found.append('unknown')
    return sorted(set(found))


def configuration_of(chain):
    return 'A10_EMU' if infer_adaptations(chain) else 'STOCK'


def save_state(name, overlay, source):
    """Freeze the overlay of a finished run as a named device state, read-only, for later runs.

    The state is a copy of the run overlay: every guest write of that run (userdata, the QF ``great`` and
    other writable partitions) above its unchanged layers. ``source`` describes the run (token, stage,
    profiles). Nothing below the state is touched; the layers are hashed so a later rebuild is detected.
    """
    image, meta = state_paths(name)
    require(not image.exists() and not meta.exists(), f'state {name} already exists')
    overlay = Path(overlay)
    chain = backing_chain(overlay)
    require(chain, f'{overlay} has no backing file')
    STATES.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(overlay, image)
    os.chmod(image, stat.S_IREAD)
    userdata, graphics = infer_profiles(chain)
    adaptations = infer_adaptations(chain)
    description = {'name': name, 'image': str(image), 'sha256': file_sha256(image), 'bytes': image.stat().st_size,
                   'backing': chain[0][0], 'layers': describe_layers(chain), 'userdata': userdata,
                   'graphics': graphics, 'configuration': 'A10_EMU' if adaptations else 'STOCK',
                   'adaptations': adaptations, 'source': source,
                   'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    meta.write_text(json.dumps(description, indent=1), encoding='utf-8')
    return description


def load_state(name):
    """(image, description) of a saved state after checking it and its layers are unchanged."""
    image, meta = state_paths(name)
    require(image.is_file() and meta.is_file(), f'state {name} not found in {STATES}')
    description = json.loads(meta.read_text(encoding='utf-8'))
    require(file_sha256(image) == description['sha256'], f'state {name} changed since it was saved')
    portable = all('relpath' in layer for layer in description['layers'])
    current = describe_layers(backing_chain(image), portable=portable)
    require(current == description['layers'], f'a layer below state {name} changed since it was saved')
    # the verified image on this host (a portable description records it relative to Local/)
    return image, dict(description, image=str(image))


def state_overlay(target, name):
    """Fresh run overlay on a saved device state (a warm boot of that state); the state stays unchanged."""
    image, description = load_state(name)
    target = Path(target)
    if target.exists():
        target.unlink()
    qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', image, target)
    return target, description


def list_states():
    if not STATES.is_dir():
        return []
    return [json.loads(path.read_text(encoding='utf-8')) for path in sorted(STATES.glob(f'{STATE_PREFIX}*.json'))]


def receipt(result, prefix='emmc'):
    import zipfile
    result = dict(result, utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  qemu_img=qemu_img('--version').splitlines()[0])
    with zipfile.ZipFile(LOCAL / 'S3.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(f'{prefix}/{time.time_ns()}/result.json', json.dumps(result, indent=1))
    return result


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'save-state':
        # emmc.py save-state NAME [OVERLAY]: freeze a finished run overlay (default: the last k706 run)
        overlay_path = Path(sys.argv[3]) if len(sys.argv) > 3 else LOCAL / 'k706-qemu' / 'runs' / 'last-stock.qcow2'
        print(json.dumps(save_state(sys.argv[2], overlay_path, {'manual': True, 'overlay': str(overlay_path)}),
                         indent=1))
    elif len(sys.argv) > 1 and sys.argv[1] == 'states':
        print(json.dumps(list_states(), indent=1))
    else:
        print(json.dumps(receipt(build('--force' in sys.argv)), indent=1))
