"""Portable testbench bundle for another host (macOS Apple Silicon, Linux ARM64) - K706 NEXT.

The qcow2 layers record absolute Windows backing paths and the state descriptions identify the layers by those
paths (and the base by its file time), so a copied state cannot be opened or verified elsewhere. `export` copies
one saved device state and every layer below it into OUT/Local/... with the same folder layout, rewrites only the
backing-file field of each copy to a relative path (qemu-img rebase -u: no guest data is touched), proves with
qemu-img compare that the top image of the copy shows exactly the same guest disk as the original, and writes a
portable description of the copied state (each layer by its path below Local/, size and SHA-256), together with
the boot files of the original firmware, the private digest record (Scripts/known_digests.py), the cached guest
programs of the A10_EMU adaptations and a manifest.

`start-state` freezes an empty overlay on an A10_EMU adaptation layer as a state, so that the receiving host
starts from it without rebuilding any layer (it needs neither the full firmware archive nor LLVM).

The bundle holds proprietary firmware of the original head unit: private engineering copy only, never published.
TCG demo snapshots (RAM + device state) are copied on request; they resume only under TCG with the same QEMU
build and are never valid for HVF or KVM (different CPU model, no EL3).

usage:
  py -3.11 -B Scripts/k706_bundle.py start-state --layer LAYER.qcow2 --name NAME
  py -3.11 -B Scripts/k706_bundle.py export --state NAME --out FOLDER [--demo DEMO_NAME] [--no-compare]
  python3 Scripts/k706_bundle.py verify --bundle FOLDER          (on the receiving host)
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEV))
sys.path.insert(0, str(DEV / 'Scripts'))
from Emulation import emmc  # noqa: E402
from known_digests import RECORD  # noqa: E402
from verify import RAW  # noqa: E402

LOCAL = emmc.LOCAL
BOOT_MEMBERS = ('boot/Image', 'boot/ramdisk.cpio.gz', 'boot/runtime.dtb')
GUEST_PROGRAMS = ('k706-sockbuf', 'k706-touchd')
GPT_SECTORS = ('emmc_first_sectors_clean.img', 'emmc_last_sectors_clean.img')
MCU_ARCHIVE = '*QF05.V02.13.20251124.004121.zip'
NOTICE = ('Private K706 NEXT engineering bundle: contains proprietary firmware of the original head unit. '
          'Do not publish or redistribute. No operation on the physical head unit.')


def sha256(path, chunk=8 << 20):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def copy_into(source, bundle_local):
    rel = emmc.local_relative(source)
    if rel is None:
        raise SystemExit(f'{source} is not below {LOCAL}')
    target = bundle_local / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        target.unlink()
    shutil.copyfile(source, target)
    return rel, target


def start_state(layer, name):
    layer = Path(layer)
    if not layer.is_absolute():
        layer = LOCAL / 'k706-qemu' / 'a10emu' / layer
    stamp = json.loads(layer.with_suffix('.json').read_text(encoding='utf-8'))
    below = Path(stamp['backing']).name
    if not (below.startswith('k706-state-') and below.endswith('.qcow2')):
        raise SystemExit(f'{layer.name} does not lie on a saved state ({below})')
    _, state_below = emmc.load_state(below[len('k706-state-'):-len('.qcow2')])
    overlay = LOCAL / 'tmp' / f'{name}-start.qcow2'
    emmc.overlay_on(overlay, layer)
    try:
        description = emmc.save_state(name, overlay, {
            'kind': 'start state (empty overlay on an A10_EMU adaptation layer, Scripts/k706_bundle.py)',
            'layer': layer.name, 'layer_content_sha256': stamp.get('content_sha256'),
            'adaptations': stamp.get('adaptations'), 'settings': stamp.get('settings'),
            'configuration': 'A10_EMU', 'state_below': state_below['name'],
            'graphics': state_below['source'].get('graphics'), 'from_state': state_below['name']})
    finally:
        overlay.unlink(missing_ok=True)
    return description


def export(state, out, demo=None, compare=True):
    out = Path(out).resolve()
    bundle_local = out / 'Local'
    if not (LOCAL / RECORD).is_file():
        raise SystemExit(f'{LOCAL / RECORD} is missing: the other host could not check the firmware files')
    image, description = emmc.load_state(state)                  # verified on this host first
    chain = emmc.backing_chain(image)
    entries, copies = [], {}
    for source in [Path(image)] + [Path(path) for path, _ in chain]:
        rel, target = copy_into(source, bundle_local)
        copies[str(source.resolve())] = (rel, target)
        stamp = source.with_suffix('.json')
        if stamp.is_file() and source.resolve() != Path(image).resolve():
            copy_into(stamp, bundle_local)
        entries.append({'relpath': rel, 'original_sha256': None if source.resolve() == emmc.BASE_IMAGE.resolve()
                        else sha256(source), 'bytes': source.stat().st_size})
    sources = [Path(image)] + [Path(path) for path, _ in chain]
    for upper, lower in zip(sources, sources[1:]):              # relative backing names, header only
        _, upper_copy = copies[str(upper.resolve())]
        _, lower_copy = copies[str(lower.resolve())]
        relative = Path(os.path.relpath(lower_copy, upper_copy.parent)).as_posix()
        emmc.qemu_img('rebase', '-u', '-f', 'qcow2', '-F', 'qcow2', '-b', relative, upper_copy)
    for entry in entries:
        entry['bundle_sha256'] = sha256(bundle_local / entry['relpath'])
        entry['bytes'] = (bundle_local / entry['relpath']).stat().st_size
    top_rel, top_copy = copies[str(Path(image).resolve())]
    comparison = None
    if compare:
        started = time.monotonic()
        child = subprocess.run([str(emmc.QEMU_IMG), 'compare', '-f', 'qcow2', '-F', 'qcow2', str(image),
                                str(top_copy)], capture_output=True, text=True, timeout=7200)
        comparison = {'returncode': child.returncode, 'output': child.stdout.strip()[-400:],
                      'seconds': round(time.monotonic() - started, 1)}
        if child.returncode != 0:
            raise SystemExit(f'qemu-img compare: the copy differs ({child.stdout.strip()} {child.stderr.strip()})')
    layers = [{'relpath': entry['relpath'], 'format': 'qcow2', 'bytes': entry['bytes'],
               'sha256': entry['bundle_sha256']} for entry in entries[1:]]
    portable = dict(description, image=top_rel, sha256=entries[0]['bundle_sha256'], backing=layers[0]['relpath'],
                    layers=layers, portable={'exported_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                             'original_sha256': description['sha256'],
                                             'original_layers': description['layers'],
                                             'backing_rewritten': 'qemu-img rebase -u (relative names)',
                                             'compare': comparison})
    meta = bundle_local / Path(top_rel).with_suffix('.json')
    meta.write_text(json.dumps(portable, indent=1), encoding='utf-8')
    with zipfile.ZipFile(LOCAL / 'Firmware.zip') as archive, \
            zipfile.ZipFile(bundle_local / 'Firmware.zip', 'w', zipfile.ZIP_STORED) as subset:
        boot = {}
        for member in BOOT_MEMBERS:
            data = archive.read(member)
            subset.writestr(member, data)
            boot[member] = hashlib.sha256(data).hexdigest()
        subset.writestr('K706-BUNDLE-README.txt', 'Boot-file subset of the private firmware archive for '
                        'Emulation/stock.py runs on another host. ' + NOTICE + '\n')
    raw = {}
    subset = [RAW / 'GPT' / name for name in GPT_SECTORS]          # the eMMC layout (userdata region) needs them
    subset += sorted((RAW / 'Original_Firmware' / 'MCU').glob(MCU_ARCHIVE))   # the original QF05 firmware
    for source in subset:
        rel = 'raw-subset/' + source.relative_to(RAW).as_posix()
        target = bundle_local / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        raw[rel] = sha256(source)
    guest = {}
    for name in GUEST_PROGRAMS:
        for suffix in ('', '.json'):
            source = LOCAL / 'k706-qemu' / 'guest' / f'{name}{suffix}'
            if source.is_file():
                copy_into(source, bundle_local)
                guest[name + suffix] = sha256(source)
    copy_into(LOCAL / RECORD, bundle_local)                       # private digests, Scripts/known_digests.py
    demo_files = {}
    if demo:
        folder = LOCAL / 'k706-qemu' / 'demo' / demo
        for source in sorted(folder.iterdir()):
            rel, _ = copy_into(source, bundle_local)
            demo_files[rel] = sha256(source)
    manifest = {'notice': NOTICE, 'state': state, 'top': top_rel, 'layers': entries, 'boot_files': boot,
                'gpt_sectors': raw, 'guest_programs': guest, 'demo': demo_files or None, 'compare': comparison,
                'configuration': description.get('configuration'), 'adaptations': description.get('adaptations'),
                'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'use': 'copy the project repository and this Local/ folder side by side, then follow '
                       'Documentation/MACOS_ARM64.md'}
    (out / 'k706-bundle.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    return manifest


def verify(bundle):
    bundle = Path(bundle)
    manifest = json.loads((bundle / 'k706-bundle.json').read_text(encoding='utf-8'))
    problems = []
    for entry in manifest['layers']:
        path = bundle / 'Local' / entry['relpath']
        if not path.is_file() or sha256(path) != entry['bundle_sha256']:
            problems.append(entry['relpath'])
    for rel, digest in manifest.get('gpt_sectors', {}).items():
        if sha256(bundle / 'Local' / rel) != digest:
            problems.append(rel)
    with zipfile.ZipFile(bundle / 'Local' / 'Firmware.zip') as archive:
        for member, digest in manifest['boot_files'].items():
            if hashlib.sha256(archive.read(member)).hexdigest() != digest:
                problems.append(member)
    if not (bundle / 'Local' / RECORD).is_file():                  # bundles exported before 28 December 2026
        problems.append(f'{RECORD}: missing, copy it from Local/ of the lab PC')
    return {'ok': not problems, 'problems': problems, 'files': len(manifest['layers'])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    start = commands.add_parser('start-state')
    start.add_argument('--layer', required=True)
    start.add_argument('--name', required=True)
    out = commands.add_parser('export')
    out.add_argument('--state', required=True)
    out.add_argument('--out', required=True)
    out.add_argument('--demo')
    out.add_argument('--no-compare', action='store_true')
    check = commands.add_parser('verify')
    check.add_argument('--bundle', required=True)
    options = parser.parse_args(argv)
    if options.command == 'start-state':
        result = start_state(options.layer, options.name)
    elif options.command == 'export':
        result = export(options.state, options.out, options.demo, not options.no_compare)
    else:
        result = verify(options.bundle)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
