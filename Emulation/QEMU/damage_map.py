#!/usr/bin/env python3
"""What happens to the K706 when one partition is damaged: normal start, and recovery with the key held.

Every case is a throw-away overlay above the private eMMC image. The original SPL, SML, TrustOS and U-Boot decide
the outcome; nothing is written to the reference image and nothing is ever connected to the radio.

    python Emulation/QEMU/damage_map.py --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER [--only NAME ...]
    ... --update OLD_PACKAGE.zip NEW_PACKAGE.zip

Two kinds of damage for each partition: "erased" (all zero) and "one bit" (one bit flipped in the middle of its
data). Then both copies of the parts that have a backup, the boot partitions of the card and the partition table.
"kernel" means that the original chain verified what it needed and started the kernel; what Android does with a
damaged file system later is outside this test. The SPL itself is put in memory from the reference image, because
the mask ROM that loads it on the radio is not available: a damaged SPL cannot be judged here.

With --update the starting point is the firmware of the first official package, and the second one is installed over
it in the order of its own updater script. For each image there are two cases: the power fails when half of it is
written, and just after it. The images of file systems (product, vendor, system, socko) are not written: the loaders
do not read their contents. The SPL stays the one of the reference image, whatever the packages carry.

The result goes to PRIVATE_FOLDER/damage-map.json, one entry per case and way to start; an interrupted run resumes.
"""
import argparse
import concurrent.futures
import difflib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import boot_chain
from boot_chain import GPIO_LEVELS, SECTOR, STAGES, ChainError, Disk, Run, console_lines, prepare_spl

RECOVERY_KEY = 124                          # held low: U-Boot reports "enter boot mode 3"
WAYS = {'normal': GPIO_LEVELS, 'recovery': {**GPIO_LEVELS, RECOVERY_KEY: 0}}
PAIRS = ('uboot', 'sml', 'trustos', 'teecfg', 'vbmeta')         # each has a second copy, NAME_bak
SCAN = 64 << 20                             # part of a partition searched for data
BLOCK = 4096


def data_offset(disk, name, scratch):
    """An offset with data in the middle of the used part of a partition, or None when it is empty."""
    start, size = disk.partitions[name]
    data = disk.read(start, min(size, SCAN), scratch)
    used = [index for index in range(0, len(data), BLOCK)
            if len(set(data[index:index + BLOCK])) > 1]
    if not used:
        return None
    middle = used[len(used) // 2]
    return next(offset for offset in range(middle + BLOCK // 4, middle + BLOCK) if data[offset] not in (0, 255)) \
        if any(value not in (0, 255) for value in data[middle + BLOCK // 4:middle + BLOCK]) \
        else next(offset for offset in range(middle, middle + BLOCK) if data[offset] not in (0, 255))


def cases(disk, scratch):
    """name: changes for Disk.overlay."""
    result = {'nothing': ()}
    for name, (_, size) in disk.partitions.items():
        result[f'{name} erased'] = ((name, 0, size),)
        offset = data_offset(disk, name, scratch)
        if offset is not None:
            result[f'{name} one bit'] = ((name, offset),)
    for name in PAIRS:
        result[f'{name} and {name}_bak erased'] = tuple(
            (part, 0, disk.partitions[part][1]) for part in (name, name + '_bak'))
    for area, (_, size) in disk.areas.items():
        result[f'{area} erased'] = ((area, 0, size),)
    result['gpt and gpt_backup erased'] = tuple((area, 0, disk.areas[area][1]) for area in ('gpt', 'gpt_backup'))
    return result


def package_images(path, disk):
    """(partition, image) in the order in which an official package writes whole images, without the SPL."""
    result = []
    with zipfile.ZipFile(path) as package:
        script = package.read('META-INF/com/google/android/updater-script').decode('utf-8', errors='replace')
        for name, partition in re.findall(r'package_extract_file\("([^"]+)", "/dev/block/[^"]*/by-name/(\w+)"\)', script):
            data = package.read(name)
            data += bytes(-len(data) % SECTOR)
            if partition not in disk.partitions or len(data) > disk.partitions[partition][1]:
                raise ChainError(f'{name} does not fit in a partition {partition}')
            result.append((partition, data))
    if not result:
        raise ChainError(f'no image found in the updater script of {Path(path).name}')
    return result


def update_cases(disk, old_package, new_package):
    """States of the card while the new package is installed over the old firmware."""
    before = dict(package_images(old_package, disk))
    result, done = {'nothing': (), 'old firmware': tuple((name, 0, data) for name, data in before.items())}, {}
    for number, (name, data) in enumerate(package_images(new_package, disk), 1):
        half = len(data) // 2 // SECTOR * SECTOR
        for state, written in ((f'{number:02} {name} half written', data[:half]), (f'{number:02} {name} written', data)):
            result[state] = tuple((part, 0, content) for part, content in {**before, **done}.items()) + ((name, 0, written),)
        done[name] = data
    return result


def masked(line):
    """Loader line without numbers: some of them identify the radio."""
    return re.sub(r'0x[0-9a-fA-F]+|\b[0-9a-fA-F]{8,}\b|\d+', '#', line)[:160]


def describe(result, console):
    """Outcome of one start, without private numbers."""
    reached = list(result['reached'])
    mode = re.findall(r'enter mode (\w+)', console) or re.findall(r'enter boot mode (\d+)', console)
    return {'last stage': reached[-1] if reached else 'none', 'seconds': result['reached'].get(STAGES[-1][0]),
            'mode': mode[-1] if mode else '', 'stopped in': result['in'],
            'counter': f'{result["pc"][0]:#x}' if result['pc'] else '', 'permanent': result['permanent'],
            'lines': [masked(line) for line in console_lines(console)]}


def new_lines(reference, lines, limit=6):
    """Loader lines that the undamaged start does not print."""
    matcher = difflib.SequenceMatcher(None, reference, lines, autojunk=False)
    return [line for kind, _, _, first, last in matcher.get_opcodes() if kind in ('insert', 'replace')
            for line in lines[first:last]][:limit]


def verdict(entry):
    if entry['last stage'] == STAGES[-1][0]:
        return 'kernel' + (f' ({entry["mode"]})' if entry['mode'] else '')
    return f'stops in {entry["stopped in"]} after {entry["last stage"]}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--exe', required=True, type=Path, help='qemu-system-aarch64 built with the K706 patches')
    parser.add_argument('--qemu-img', type=Path, help='default: the qemu-img found in PATH or next to --exe')
    parser.add_argument('--disk', required=True, type=Path, help='private eMMC image, both boot partitions first')
    parser.add_argument('--output', required=True, type=Path, help='private folder')
    parser.add_argument('--only', nargs='+', metavar='NAME', help='cases whose name starts with one of these')
    parser.add_argument('--update', nargs=2, type=Path, metavar=('OLD', 'NEW'), help='interrupted update instead')
    parser.add_argument('--jobs', type=int, default=3, help='starts at the same time')
    parser.add_argument('--seconds', type=float, default=600, help='longest start (host time)')
    parser.add_argument('--quiet', type=float, default=45, help='give up after this many silent seconds')
    options = parser.parse_args()
    options.action, options.console, options.thread = 'verify', False, 'single'
    options.exe = options.exe.resolve()
    options.qemu_img = options.qemu_img or shutil.which('qemu-img') or next(options.exe.parent.glob('qemu-img*'), None)
    if not options.qemu_img:
        parser.error('--qemu-img is needed')
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    disk = Disk(options.disk, options.exe, options.qemu_img)
    disk.find_partitions(output)
    spl = prepare_spl(disk.read(0, 512 * SECTOR, output))
    store = output / ('update-map.json' if options.update else 'damage-map.json')
    results = json.loads(store.read_text(encoding='utf-8')) if store.exists() else {}

    everything = update_cases(disk, *options.update) if options.update else cases(disk, output)
    selected = {name: changes for name, changes in everything.items()
                if not options.only or name == 'nothing' or name.startswith(tuple(options.only))}

    def one(name, way):
        folder = output / re.sub(r'[^a-z0-9]+', '-', f'{name}-{way}'.lower())
        run = Run(folder, options, disk, spl, changes=selected[name], gpio=WAYS[way])
        try:
            result = run.wait()
            entry = describe(result, run.console())
        finally:
            run.close()
        shutil.rmtree(folder, ignore_errors=True)
        return entry

    waiting = [(name, way) for name in selected for way in WAYS if f'{name} | {way}' not in results]
    print(f'{len(selected)} cases, {len(waiting)} starts to do', flush=True)
    with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
        jobs = {pool.submit(one, *item): item for item in waiting}
        for job in concurrent.futures.as_completed(jobs):
            name, way = jobs[job]
            if job.exception():             # keep the other results; the next run tries this one again
                print(f'{name:32} {way:9} NOT DONE: {job.exception()}', flush=True)
                continue
            results[f'{name} | {way}'] = entry = job.result()
            store.write_text(json.dumps(results, indent=1), encoding='utf-8')
            print(f'{name:32} {way:9} {verdict(entry)}', flush=True)

    missing = [name for name in selected for way in WAYS if f'{name} | {way}' not in results]
    if missing:
        raise ChainError(f'{len(missing)} starts not done, run it again: {", ".join(dict.fromkeys(missing))}')
    for way in WAYS:
        if verdict(results[f'nothing | {way}']).split(' ')[0] != 'kernel':
            raise ChainError(f'the undamaged image does not reach the kernel ({way}): no result is valid')
    print(f'\n{"damage":32} {"normal start":38} recovery key held')
    for name in selected:
        entries = {way: results[f'{name} | {way}'] for way in WAYS}
        print(f'{name:32} {verdict(entries["normal"]):38} {verdict(entries["recovery"])}')
        for way, entry in entries.items():
            for line in new_lines(results[f'nothing | {way}']['lines'], entry['lines']) if name != 'nothing' else ():
                print(f'{"":10}{way}: {line}')
            for line in entry.get('permanent', ()):
                print(f'{"":10}{way}: {line}: NEVER repeat this on the radio')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ChainError, boot_chain.ChainError) as error:
        sys.exit(f'damage_map: {error}')
