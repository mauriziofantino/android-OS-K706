"""A10_EMU: documented emulation adaptations above the STOCK device image (K706 NEXT, W-37 A and W-39 B).

A10_EMU is NOT STOCK. It runs the original Android 10 + Linux 4.14.133 binaries of configuration STOCK with
the labelled graphics profile STOCK_SWIFTSHADER and, in one more disposable qcow2 layer, a selectable set of
workarounds for limits of the emulator. The user authorised them on 18 December 2026 on these conditions:
the STOCK baseline stays byte-identical (SHA-256 manifest before and after, see baseline()), every change is
recorded with its technical reason, the adaptations can be switched off one by one, and a boot that uses any
of them is reported apart from STOCK (configuration 'A10_EMU', receipts under 'a10emu/' in Local/S3.zip, never
'stock/').

gralloc-linear (W-37 option A)
    /vendor/lib64/hw/gralloc.ums512.so: the six inlined copies of the GPU capability immediate 0x188f become
    0x188d (A64 MOVZ, one byte each); /vendor/lib/hw/gralloc.ums512.so (Thumb-2): the MOVW of its single
    initialiser likewise (one byte). Only AFBC basic (bit 1) is cleared from the GPU capabilities, so a buffer
    that the GPU produces for the DPU - SurfaceFlinger's client target, usage 0x1a00 - is allocated linear
    (internal format 0x1 instead of 0x300000001). Reason: the bench GPU is SwiftShader, which writes linear
    pixels into that buffer, while the original HWC commits it as AFBC (E-S3-AFBC-FBTARGET); on the device the
    Mali-G52 writes genuine AFBC. Both copies change together because the mapper of every process re-derives
    the format from the buffer descriptor when it imports a buffer. DPU, VPU and camera capabilities, the
    allocation code and every other byte stay original; the result is checked by re-running the static
    decoder of Emulation/graphics/afbc.py on the patched bytes.

quiet-services (W-39 option B)
    Six vendor services whose hardware the bench does not model get `disabled` and `oneshot` options (and a
    comment) in their original .rc files, so `class_start` no longer starts them. Each one exits right after it starts
    (see QUIET_SERVICES) and init restarts it every few seconds; every reap and restart makes init's main
    thread set init.svc.* properties, which drives the deadlock of the original init's property service
    (E-S3-INIT-DEADLOCK, E-S3-RESTART-STORM). None of them declares an `interface`, so hwservicemanager cannot
    start them on demand (init answers "Could not find ... for ctl.interface_start"); the explicit `start`
    commands that remain run only in the factory-test and calibration boot modes and are left unchanged.
    `class_restart` (hwservicemanager's onrestart restarts the hal and early_hal classes) starts every
    service of a class that is not running, disabled or not (E-A10-CLASSRESTART); `oneshot` (W-41) makes such
    a revived service stop for good when it exits instead of looping again. Clients see the same absence as in
    every STOCK run, where none of the six ever came up.

The adaptations are applied to the STOCK_SWIFTSHADER vendor view (Emulation/graphics/profiles.py) rebuilt in
memory; only the 4 KiB blocks that differ from it are written, into a qcow2 layer whose backing is either the
graphics layer (cold boot) or a saved STOCK device state (warm boot: the guest never writes the read-only vendor
partition, and verify() reads the whole vendor tree back through the new chain to prove it). Layers live in
Local/k706-qemu/a10emu/ next to a JSON stamp that names the configuration and every change.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from Emulation import emmc  # noqa: E402
from Emulation.graphics import afbc, ext4edit, lpmeta, profiles  # noqa: E402

CONFIGURATION = 'A10_EMU'
RECEIPT_PREFIX = 'a10emu'
LAYERS = emmc.LOCAL / 'k706-qemu' / 'a10emu'
LAYER_PREFIX = 'a10emu-'
GRAPHICS = 'swiftshader'                 # the vendor view the adaptations apply to (STOCK_SWIFTSHADER)
BLOCK = 4096
CLUSTER = 65536

GPU_CAPS_ORIGINAL = 0x188F
GPU_CAPS_LINEAR = GPU_CAPS_ORIGINAL & ~afbc.CAPABILITY_AFBC_BASIC          # 0x188d
GRALLOC_COPIES = {                      # vendor path -> SHA-256 of the original (STOCK) file
    afbc.GRALLOC_PATH: '9d5ab7d95b67d7b4e363492b00e5988cc634f6349fe35810ce2f2b943be1f706',
    afbc.GRALLOC32_PATH: 'f09b1aeacde6e05cab29632c778ed45b6f8d62d486b6bf0a9833918a237ccaa9',
}

# service -> (vendor .rc file, hardware the bench does not model, failure observed in STOCK warm boot 4,
# Local/S3.zip:stock/k706-1797616021293937900/)
QUIET_SERVICES = {
    'vendor.unisoc.keymaster-4-0': (
        '/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc', 'Trusty TEE (/dev/trusty-ipc-dev0)',
        "'Failed to connect to trusty keymaster -2', abort 'Could not initialize TrustyKeymaster (-2)'"),
    'vendor.vibrator-1-0': (
        '/etc/init/android.hardware.vibrator@1.0-service.rc',
        'vibrator (/sys/class/timed_output/vibrator, /sys/class/leds/vibrator)',
        "'Vibrator device does not exist', 'Could not get passthrough implementation', exit status 1"),
    'vendor.refnotify': (
        '/etc/init/refnotify.rc', 'modem SIPC channel /dev/spipe_lte8',
        "'RefNotify open /dev/spipe_lte8 failed', exit status 1"),
    'vendor.rpmbproxy': (
        '/etc/init/storageproxyd_androidp.rc', 'RPMB partition and Trusty IPC',
        "storageproxyd 'unable (2) to open rpmb device /dev/block/mmcblk0rpmb', exit status 1"),
    'vendor.nsproxy': (
        '/etc/init/storageproxyd_androidp.rc', 'Trusty IPC (/dev/trusty-ipc-dev0)',
        "storageproxyd 'failed (-2) to connect to storage server', exit status 1"),
    'vendor.tsupplicant': (
        '/etc/init/tsupplicant.rc', 'TEE firmware supplicant (Trusty)',
        'exits with status 0 after every start and is restarted (not oneshot)'),
}
QUIET_COMMENT = '    # K706 NEXT A10_EMU quiet-services (W-39 B, testbench only): hardware not modelled, not started'
QUIET_OPTIONS = ('    disabled', '    oneshot')    # oneshot (W-41): a service revived by class_restart stays down
SECTION_WORDS = ('service', 'on', 'import')

ADAPTATIONS = {
    'gralloc-linear': {
        'task': 'W-37', 'option': 'A',
        'summary': 'GPU capability of both original Mali gralloc copies without AFBC basic (0x188f -> 0x188d)',
        'files': sorted('/vendor' + path for path in GRALLOC_COPIES),
        'reason': 'SwiftShader fills the AFBC-allocated client target linearly; the original HWC commits it as '
                  'AFBC and nothing is presented (E-S3-AFBC-FBTARGET). The capabilities are build constants '
                  '(E-S3-AFBC-POLICY) and no property changes them (E-S3-AFBC-PROPS)',
        'effect': 'GPU-to-DPU RGBA8888 buffers become linear (internal format 0x1); on the device they are AFBC',
    },
    'quiet-services': {
        'task': 'W-39', 'option': 'B (W-41: oneshot)',
        'summary': 'six vendor services whose hardware is not modelled are marked disabled and oneshot',
        'files': sorted({'/vendor' + rc for rc, _, _ in QUIET_SERVICES.values()}),
        'services': {name: {'rc': '/vendor' + rc, 'missing_hardware': hardware, 'stock_failure': failure}
                     for name, (rc, hardware, failure) in QUIET_SERVICES.items()},
        'reason': 'their restart loops make init set init.svc.* properties continuously, which drives the '
                  'deadlock of the original init property service (E-S3-INIT-DEADLOCK, E-S3-RESTART-STORM); '
                  'class_restart starts disabled services again, so oneshot keeps a revived one from looping '
                  '(E-A10-CLASSRESTART)',
        'effect': 'the six services are not started by class_start; a class_restart can start each once, after '
                  'which it stays stopped; no STOCK run ever had them working',
    },
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse(selection):
    """Canonical tuple of adaptation names from 'all', '' or a comma-separated list."""
    if not selection:
        return ()
    names = list(ADAPTATIONS) if selection == 'all' else [name.strip() for name in selection.split(',')
                                                          if name.strip()]
    unknown = [name for name in names if name not in ADAPTATIONS]
    require(not unknown, f'unknown adaptation(s) {unknown}; choose from {list(ADAPTATIONS)} or all')
    return tuple(name for name in ADAPTATIONS if name in names)


def tag(selected):
    return '+'.join(selected)


# ---------------------------------------------------------------- the two edits
def service_block(lines, service):
    """(header index, [stripped option lines]) of the one definition of `service` in .rc lines."""
    pattern = re.compile(r'service\s+' + re.escape(service) + r'\s+\S')
    headers = [index for index, line in enumerate(lines) if pattern.match(line.strip())]
    require(len(headers) == 1, f'{service}: {len(headers)} definitions')
    options = []
    for line in lines[headers[0] + 1:]:
        stripped = line.strip()
        if stripped.split(' ', 1)[0] in SECTION_WORDS:
            break
        if stripped and not stripped.startswith('#'):
            options.append(stripped)
    return headers[0], options


def quiet_rc(content, services):
    """(new .rc bytes, insertions): QUIET_COMMENT and QUIET_OPTIONS right after each service header."""
    lines = content.decode('utf-8').split('\n')
    inserted = []
    for service in services:
        header, options = service_block(lines, service)
        require('disabled' not in options, f'{service} is already disabled')
        require(not any(option.startswith('interface ') for option in options),
                f'{service} declares an interface: hwservicemanager could still start it')
        added = [QUIET_COMMENT] + [option for option in QUIET_OPTIONS if option.strip() not in options]
        lines[header + 1:header + 1] = added
        inserted.append({'service': service, 'header_line': header + 1, 'header': lines[header].strip(),
                         'lines_added': [line.strip() for line in added]})
    return '\n'.join(lines).encode('utf-8'), inserted


def quiet_state(content):
    """{service name: (disabled?, oneshot?)} for every service defined in .rc bytes."""
    lines = content.decode('utf-8', 'replace').split('\n')
    result = {}
    for line in lines:
        words = line.strip().split()
        if len(words) >= 3 and words[0] == 'service':
            options = service_block(lines, words[1])[1]
            result[words[1]] = ('disabled' in options, 'oneshot' in options)
    return result


def apply_gralloc_linear(fs):
    records = []
    for path, original in GRALLOC_COPIES.items():
        data = fs.read(fs.inode(fs.lookup(path)))
        require(sha256(data) == original, f'/vendor{path} is not the original gralloc')
        patched, patches, before = afbc.with_gpu_capability(data, GPU_CAPS_LINEAR)
        after = afbc.analyse(patched) if data[4] == 2 else afbc.analyse_arm32(patched)
        require(before['caps']['gpu'] == GPU_CAPS_ORIGINAL, f'/vendor{path}: unexpected GPU capabilities')
        require(after['caps'] == {'gpu': GPU_CAPS_LINEAR, 'dpu': before['caps']['dpu']},
                f'/vendor{path}: capabilities after the patch {after["caps"]}')
        require(after['rgba8888_gpu_to_dpu_internal_format'] == f'{afbc.HAL_PIXEL_FORMAT_RGBA_8888:#x}',
                f'/vendor{path}: GPU-to-DPU RGBA8888 still {after["rgba8888_gpu_to_dpu_internal_format"]}')
        changed_words = {word for word, value in after['capability_words'].items()
                         if before['capability_words'].get(word) != value}
        gpu_word = before['ip_dispatch'][1][0]
        require(changed_words == {gpu_word}, f'/vendor{path}: capability words changed {changed_words}')
        changed_bytes = [index for index in range(len(data)) if data[index] != patched[index]]
        require(len(changed_bytes) == len(patches), f'/vendor{path}: {len(changed_bytes)} bytes changed')
        fs.rewrite_file(path, patched)
        records.append({'path': '/vendor' + path, 'bytes': len(data), 'sha256_before': original,
                        'sha256_after': sha256(patched), 'isa': 'A64' if data[4] == 2 else 'Thumb-2',
                        'instructions_patched': patches, 'bytes_changed': len(changed_bytes),
                        'gpu_capability_word': gpu_word,
                        'gpu_caps': [f'{GPU_CAPS_ORIGINAL:#x}', f'{GPU_CAPS_LINEAR:#x}'],
                        'dpu_caps': f"{before['caps']['dpu']:#x}",
                        'rgba8888_gpu_to_dpu': [before['rgba8888_gpu_to_dpu_internal_format'],
                                                after['rgba8888_gpu_to_dpu_internal_format']]})
    return records


def apply_quiet_services(fs):
    by_file = {}
    for service, (path, _, _) in QUIET_SERVICES.items():
        by_file.setdefault(path, []).append(service)
    records = []
    for path, services in by_file.items():
        before = fs.read(fs.inode(fs.lookup(path)))
        after, inserted = quiet_rc(before, services)
        fs.rewrite_file(path, after)
        records.append({'path': '/vendor' + path, 'services': services, 'bytes_before': len(before),
                        'bytes_after': len(after), 'sha256_before': sha256(before), 'sha256_after': sha256(after),
                        'inserted': inserted})
    return records


APPLY = {'gralloc-linear': apply_gralloc_linear, 'quiet-services': apply_quiet_services}


# ---------------------------------------------------------------- plan, layer, verification
def plan(selected):
    """Writes of the adaptation layer as merged [(eMMC offset, bytes)], the change record and expectations."""
    require(selected, 'no adaptation selected')
    super_path, super_offset, _ = profiles.super_region()
    _, _, meta, _, _ = profiles.read_metadata(super_path)
    new_meta, _ = profiles.plan_metadata(meta, super_path)
    fs, _ = profiles.build_vendor(new_meta, super_path)
    try:
        profile_blocks = dict(fs.overlay)
        expected_before = fs.manifest()                  # the STOCK_SWIFTSHADER vendor tree
        changes = {name: APPLY[name](fs) for name in selected}
        check = fs.check()
        require(check['ok'], f'adapted vendor fails the consistency check: {check}')
        writes = []
        for block in sorted(fs.overlay):
            previous = profile_blocks.get(block)
            if previous is None:
                previous = fs.source(block)
            if fs.overlay[block] != previous:
                writes.append((super_offset + profiles.vendor_block_offset(new_meta, block), fs.overlay[block]))
        expected_after = fs.manifest()
    finally:
        fs.source.close()
    changed = sorted(path for path in expected_after if expected_after[path] != expected_before.get(path))
    record = {'configuration': CONFIGURATION, 'adaptations': list(selected), 'changes': changes,
              'changed_paths': ['/vendor' + path for path in changed], 'blocks_written': len(writes),
              'vendor_check': check, 'base_view': 'STOCK_SWIFTSHADER vendor (Emulation/graphics/profiles.py)'}
    return profiles.merge(writes), record, new_meta, expected_before, expected_after


def layer_paths(selected, backing, content_sha256):
    """Layer and stamp paths; the content digest in the name keeps every earlier layer (and the states saved
    above it) intact when the change set evolves."""
    stem = f'{LAYER_PREFIX}{tag(selected)}-{content_sha256[:8]}-on-{Path(backing).stem}'
    return LAYERS / f'{stem}.qcow2', LAYERS / f'{stem}.json'


def gfx_identity():
    """content_sha256 the current code gives the STOCK_SWIFTSHADER layer (its vendor view is adapted here)."""
    runs, _, _ = profiles.plan()
    return profiles.content_digest(runs)


def build(selected, backing, backing_identity, force=False):
    """Create (or reuse) the adaptation layer above `backing`; returns its verified stamp."""
    selected = parse(','.join(selected)) if not isinstance(selected, str) else parse(selected)
    backing = Path(backing)
    require(backing.is_file(), f'{backing} does not exist')
    runs, record, new_meta, expected_before, expected_after = plan(selected)
    layer, stamp = layer_paths(selected, backing, profiles.content_digest(runs))
    identity = {'configuration': CONFIGURATION, 'adaptations': list(selected),
                'content_sha256': profiles.content_digest(runs), 'backing': str(backing),
                'backing_identity': backing_identity}
    if layer.exists() and stamp.is_file() and not force:
        previous = json.loads(stamp.read_text(encoding='utf-8'))
        if all(previous.get(key) == value for key, value in identity.items()) and \
                previous.get('layer_sha256') == emmc.file_sha256(layer):
            return previous
    LAYERS.mkdir(parents=True, exist_ok=True)
    if layer.exists():
        os.chmod(layer, stat.S_IREAD | stat.S_IWRITE)
        layer.unlink()
    started = time.monotonic()
    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, layer)
    with tempfile.TemporaryDirectory(dir=BASE / 'Local' / 'tmp') as folder:
        for index, (offset, data) in enumerate(runs):
            raw = Path(folder) / f'run{index}.raw'
            raw.write_bytes(data)
            emmc.qemu_img('convert', '-n', '-f', 'raw', raw, '--target-image-opts',
                          emmc.region(layer, offset, len(data)))
    result = dict(identity, layer=str(layer), runs=[[offset, len(data)] for offset, data in runs],
                  record=record, motivation={name: ADAPTATIONS[name] for name in selected},
                  build_s=round(time.monotonic() - started, 1),
                  utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    result['verification'] = verify(layer, runs, new_meta, record, expected_before, expected_after)
    require(result['verification']['ok'], f"adaptation layer verification failed: {result['verification']}")
    os.chmod(layer, stat.S_IREAD)
    result['layer_sha256'] = emmc.file_sha256(layer)
    stamp.write_bytes((json.dumps(result, indent=1) + '\n').encode('utf-8'))
    return result


def verify(layer, runs, new_meta, record, expected_before, expected_after):
    """Independent read-back through the whole qcow2 chain: allocation, LP metadata, the whole vendor tree."""
    from Emulation import datafs
    problems = []
    mapping = json.loads(emmc.qemu_img('map', '--output=json', layer))
    top = [(item['start'], item['start'] + item['length']) for item in mapping
           if item.get('depth') == 0 and item.get('data')]
    allowed = set()
    for offset, data in runs:
        allowed.update(range(offset // CLUSTER, -(-(offset + len(data)) // CLUSTER)))
    stray = [span for span in top
             if any(index not in allowed for index in range(span[0] // CLUSTER, -(-span[1] // CLUSTER)))]
    if stray:
        problems.append(f'layer allocates outside the planned writes: {stray[:4]}')
    image = datafs.Qcow2(layer)
    try:
        super_path, super_offset, _ = profiles.super_region()
        geometry = lpmeta.read_geometry(image.read(super_offset, lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE))
        offsets = lpmeta.slot_offsets(geometry)
        head = image.read(super_offset, offsets[-1] + geometry['metadata_max_size'])
        count = geometry['metadata_slot_count']
        active = [lpmeta.parse(head, offsets[profiles.ACTIVE_SLOT]),
                  lpmeta.parse(head, offsets[count + profiles.ACTIVE_SLOT])]
        if any(copy != new_meta for copy in active):
            problems.append('LP metadata slot 0 differs from the STOCK_SWIFTSHADER layout')
        pieces = lpmeta.partition_extents(active[0], 'vendor')

        def vendor_block(number):
            sector, cursor = number * BLOCK // profiles.SECTOR, 0
            for start, sectors in pieces:
                if sector < cursor + sectors:
                    return image.read(super_offset + (start + sector - cursor) * profiles.SECTOR, BLOCK)
                cursor += sectors
            raise ext4edit.Ext4Error(f'block {number} beyond vendor')

        vendor = ext4edit.Ext4(vendor_block)
        check = vendor.check()
        if not check['ok']:
            problems.append(f'vendor check: {check["problems"]}')
        after = vendor.manifest()
        readback = {}
        for name, items in record['changes'].items():
            for item in items:
                data = vendor.read(vendor.inode(vendor.lookup(item['path'][len('/vendor'):])))
                readback[item['path']] = data
                if sha256(data) != item['sha256_after']:
                    problems.append(f"{item['path']}: read-back content differs from the plan")
    finally:
        image.close()
    if after != expected_after:
        problems.append('vendor tree read back differs from the planned tree')
    changed = sorted('/vendor' + path for path in after if after[path] != expected_before.get(path))
    if changed != record['changed_paths'] or set(after) != set(expected_before):
        problems.append(f'unexpected vendor changes: {changed[:8]}')
    checks = {}
    if 'gralloc-linear' in record['changes']:
        for item in record['changes']['gralloc-linear']:
            data = readback[item['path']]
            report = afbc.analyse(data) if data[4] == 2 else afbc.analyse_arm32(data)
            checks[item['path']] = report['rgba8888_gpu_to_dpu_internal_format']
            if checks[item['path']] != '0x1':
                problems.append(f"{item['path']}: read-back GPU-to-DPU format {checks[item['path']]}")
    if 'quiet-services' in record['changes']:
        for item in record['changes']['quiet-services']:
            state = quiet_state(readback[item['path']])
            checks[item['path']] = state
            if not all(state.get(service) == (True, True) for service in item['services']):
                problems.append(f"{item['path']}: services not disabled and oneshot {state}")
    return {'ok': not problems, 'problems': problems, 'top_layer_ranges': len(top), 'entries': len(after),
            'changed': changed, 'vendor_check': check, 'readback_checks': checks}


# ---------------------------------------------------------------- where the layer goes
def layer_on_state(selected, state_name, force=False):
    """Adaptation layer above a saved STOCK device state (warm boot); the state is verified first."""
    image, description = emmc.load_state(state_name)
    require(not description.get('adaptations'), f'state {state_name} is already {CONFIGURATION}')
    gfx = [layer for layer in description['layers'] if Path(layer['path']).name.startswith('stock-gfx-swiftshader-')]
    require(len(gfx) == 1, f'state {state_name} is not above a STOCK_SWIFTSHADER layer')
    gfx_stamp = json.loads(Path(gfx[0]['path']).with_suffix('.json').read_text(encoding='utf-8'))
    require(gfx_stamp['content_sha256'] == gfx_identity(),
            'the STOCK_SWIFTSHADER layer below the state is not the one this code builds')
    identity = {'state': state_name, 'state_sha256': description['sha256'],
                'gfx_content_sha256': gfx_stamp['content_sha256']}
    return build(selected, image, identity, force=force)


def layer_cold(selected, userdata, force=False):
    """Adaptation layer above the STOCK_SWIFTSHADER layer of a synthetic userdata fixture (cold boot)."""
    gfx = profiles.build(GRAPHICS, userdata)
    identity = {'gfx_layer': gfx['layer'], 'gfx_content_sha256': gfx['content_sha256'],
                'gfx_backing_content_sha256': gfx.get('backing_content_sha256')}
    return build(selected, gfx['layer'], identity, force=force)


def summary(stamp):
    """Short description of a layer stamp for run results."""
    return {'configuration': CONFIGURATION, 'adaptations': stamp['adaptations'], 'layer': stamp['layer'],
            'layer_sha256': stamp.get('layer_sha256'), 'content_sha256': stamp['content_sha256'],
            'backing': stamp['backing'], 'changed_paths': stamp['record']['changed_paths'],
            'changes_sha256': sha256(json.dumps(stamp['record']['changes'], sort_keys=True).encode())}


# ---------------------------------------------------------------- STOCK baseline integrity
def baseline_inputs():
    """Every STOCK input this configuration builds on, with the way its identity is taken."""
    inputs = [('firmware', emmc.LOCAL / 'Firmware.zip'), ('emmc-base', emmc.BASE_IMAGE)]
    inputs += [('emmc-layer', path) for path in sorted(emmc.STORE.glob('stock-*'))]
    inputs += [('state', path) for path in sorted(emmc.STATES.glob(f'{emmc.STATE_PREFIX}*'))]
    return inputs


def baseline():
    """SHA-256 manifest of the STOCK inputs plus the original files the adaptations derive from."""
    from Emulation import stock
    started = time.monotonic()
    files = {}
    for kind, path in baseline_inputs():
        files[str(path.relative_to(BASE))] = {'kind': kind, 'bytes': path.stat().st_size,
                                              'sha256': emmc.file_sha256(path)}
    image, ramdisk = stock.load_stock()
    derived = {'kernel Image (boot.img)': sha256(image), 'ramdisk rd.gz (boot.img)': sha256(ramdisk)}
    start, length = afbc.swiftshader.stored_member(emmc.LOCAL / 'Firmware.zip', 'raw/vendor.img')
    vendor = ext4edit.Ext4(ext4edit.FileBlocks([(emmc.LOCAL / 'Firmware.zip', start, length)]))
    try:
        for path in list(GRALLOC_COPIES) + sorted({rc for rc, _, _ in QUIET_SERVICES.values()}):
            derived['/vendor' + path] = sha256(vendor.read(vendor.inode(vendor.lookup(path))))
    finally:
        vendor.source.close()
    states = {item['name']: item['sha256'] for item in emmc.list_states()}
    return {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'files': files, 'derived': derived,
            'states_recorded': states, 'seconds': round(time.monotonic() - started, 1)}


def compare_baselines(before, after):
    """[differences] between two baseline manifests (files present in both and the derived hashes)."""
    problems = []
    for name, entry in before['files'].items():
        other = after['files'].get(name)
        if other is None:
            problems.append(f'{name}: missing')
        elif (other['bytes'], other['sha256']) != (entry['bytes'], entry['sha256']):
            problems.append(f'{name}: changed')
    for name, value in before['derived'].items():
        if after['derived'].get(name) != value:
            problems.append(f'{name}: changed')
    for name, value in before['states_recorded'].items():
        if after['states_recorded'].get(name) != value:
            problems.append(f'state {name}: record changed')
    return problems


def receipt(kind, payload):
    import zipfile
    name = f'{RECEIPT_PREFIX}/{kind}-{time.time_ns()}/{kind}.json'
    with zipfile.ZipFile(emmc.LOCAL / 'S3.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(name, json.dumps(payload, indent=1))
    return name


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='A10_EMU adaptation layers (not STOCK)')
    commands = parser.add_subparsers(dest='command', required=True)
    describe = commands.add_parser('describe', help='list the adaptations and their reasons')
    describe.add_argument('--json', action='store_true')
    layer = commands.add_parser('build', help='build and verify an adaptation layer')
    layer.add_argument('--adapt', default='all')
    where = layer.add_mutually_exclusive_group(required=True)
    where.add_argument('--state', help='saved STOCK device state to stack on (warm boot)')
    where.add_argument('--userdata', help='synthetic userdata fixture of a cold boot (ext4, ext4-silent, ...)')
    layer.add_argument('--force', action='store_true')
    snapshot = commands.add_parser('baseline', help='SHA-256 manifest of the STOCK inputs')
    snapshot.add_argument('--output', type=Path, required=True)
    snapshot.add_argument('--compare', type=Path, help='earlier manifest to compare with')
    options = parser.parse_args(argv)
    if options.command == 'describe':
        print(json.dumps(ADAPTATIONS, indent=1) if options.json else
              '\n'.join(f"{name}: {item['task']} option {item['option']} - {item['summary']}"
                        for name, item in ADAPTATIONS.items()))
        return 0
    if options.command == 'build':
        selected = parse(options.adapt)
        result = layer_on_state(selected, options.state, options.force) if options.state else \
            layer_cold(selected, options.userdata, options.force)
        receipt('layer', result)
        print(json.dumps({key: result[key] for key in ('layer', 'layer_sha256', 'content_sha256', 'build_s')} |
                         {'changed': result['verification']['changed'],
                          'checks': result['verification']['readback_checks'],
                          'ok': result['verification']['ok']}, indent=1))
        return 0
    manifest = baseline()
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    verdict = {'files': len(manifest['files']), 'seconds': manifest['seconds']}
    if options.compare:
        verdict['differences'] = compare_baselines(json.loads(options.compare.read_text(encoding='utf-8')),
                                                   manifest)
    receipt('baseline', dict(manifest, verdict=verdict))
    print(json.dumps(verdict, indent=1))
    return 1 if verdict.get('differences') else 0


if __name__ == '__main__':
    sys.exit(main())
