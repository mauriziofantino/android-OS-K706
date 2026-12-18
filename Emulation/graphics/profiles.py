"""Selectable graphics profiles of the STOCK configuration and their disposable eMMC layers (K706 NEXT, W-33).

STOCK_MALI         the original graphics stack, byte-identical (negative control: no GPU model, so the Mali
                   user-space driver cannot create a context and SurfaceFlinger aborts).
STOCK_SWIFTSHADER  testbench adaptation. A qcow2 layer above the verified STOCK eMMC (and its synthetic
                   userdata layer) applies exactly this change set, and nothing else:
  * super LP metadata, slot 0 (primary and backup copy; first-stage init of this non-A/B device reads slot 0,
    slot 1 holds an older, stale layout and is left untouched): `system` is trimmed to its file system (its AVB hashtree/FEC/footer
    tail is no longer mapped; the original fstab mounts system/vendor/product without `avb`, so dm-verity
    never reads it, on the device or here) and `vendor` gets a second extent: that tail plus the unallocated
    end of super, 114,344 sectors in one run;
  * vendor ext4 grown inside its last block group over the new space (the vendor AVB tail and the new extent);
    no original file, inode or directory entry changes except those listed next;
  * added /vendor/lib64/egl/libEGL_swiftshader.so, libGLESv1_CM_swiftshader.so, libGLESv2_swiftshader.so
    (SwiftShader 4.1.0.5, 64-bit, from the pinned Android 10 emulator image, label same_process_hal_file);
  * added /vendor/lib/egl/libGLES_swiftshader.so -> libGLES_mali.so: no 32-bit SwiftShader exists in the
    official images, so 32-bit processes keep the original Mali driver exactly as in STOCK_MALI (without this
    alias the Android 10 loader aborts 32-bit processes, zygote32 included, once ro.hardware.egl is set);
  * /vendor/build.prop: two lines appended (a comment and ro.hardware.egl=swiftshader). The original sets
    ro.hardware.egl=mali with `setprop` in /vendor/etc/init/hw/init.common.rc (on early-init); init loads
    build.prop before any action runs, so that read-only property is already set and the original setprop is
    refused and logged by init. init.common.rc itself stays byte-identical.
Kernel, SurfaceFlinger, Mali gralloc, the UNISOC HWC, display drivers, apps and services are untouched.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))
from Emulation import emmc  # noqa: E402
from Emulation.graphics import ext4edit, lpmeta, swiftshader  # noqa: E402

PROFILES = {
    'mali': {'id': 'STOCK_MALI', 'modified': False,
             'summary': 'original graphics stack, unmodified (negative control)'},
    'swiftshader': {'id': 'STOCK_SWIFTSHADER', 'modified': True,
                    'summary': '64-bit SwiftShader 4.1.0.5 EGL/GLES in a grown vendor copy, ro.hardware.egl='
                               'swiftshader; 32-bit processes keep the original Mali driver'},
}
SECTOR = 512
BLOCK = 4096
PROPERTY_LINES = ('# K706 NEXT testbench profile STOCK_SWIFTSHADER (not original firmware): 64-bit software '
                  'EGL/GLES', 'ro.hardware.egl=swiftshader')
ALIAS_32 = ('/lib/egl', 'libGLES_swiftshader.so', 'libGLES_mali.so')
LIBRARY_TEMPLATE = '/lib64/egl/libGLES_mali.so'          # owner, mode and SELinux label to reproduce
ALIAS_TEMPLATE = '/lib/egl/libGLES_mali.so'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def super_region():
    """(original super.img path, byte offset of super inside the eMMC image)."""
    _, _, items = emmc.plan()
    name, source, offset, size = next(item for item in items if item[0] == 'super')
    return Path(source), offset, size


def layer_path(profile, userdata):
    return emmc.STORE / f'stock-gfx-{profile}-{userdata}.qcow2'


def stamp_path(profile, userdata):
    return layer_path(profile, userdata).with_suffix('.json')


def read_metadata(super_path):
    """(geometry, [(slot, primary offset, backup offset)], slot-0 metadata, raw head, all parsed slots)."""
    with open(super_path, 'rb') as handle:
        head = handle.read(lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE)
        geometry = lpmeta.read_geometry(head)
        offsets = lpmeta.slot_offsets(geometry)
        handle.seek(0)
        head = handle.read(offsets[-1] + geometry['metadata_max_size'])
    count = geometry['metadata_slot_count']
    pairs = [(slot, offsets[slot], offsets[count + slot]) for slot in range(count)]
    parsed = {slot: (lpmeta.parse(head, primary), lpmeta.parse(head, backup)) for slot, primary, backup in pairs}
    for slot, (primary, backup) in parsed.items():
        require(primary == backup, f'LP metadata slot {slot}: primary and backup differ')
    return geometry, pairs, parsed[0][0], head, {slot: copies[0] for slot, copies in parsed.items()}


ACTIVE_SLOT = 0              # non-A/B: fs_mgr reads SlotNumberForSlotSuffix("") == 0


def fs_blocks(super_path, start_sector):
    with open(super_path, 'rb') as handle:
        handle.seek(start_sector * SECTOR + 1024)
        sb = handle.read(1024)
    require(struct.unpack_from('<H', sb, 0x38)[0] == 0xEF53, 'no ext4 superblock at the partition start')
    return struct.unpack_from('<I', sb, 4)[0]


def plan_metadata(meta, super_path):
    """New LP metadata: system trimmed to its file system, vendor extended by the freed contiguous tail."""
    (system_start, system_sectors), = lpmeta.partition_extents(meta, 'system')
    system_fs_sectors = fs_blocks(super_path, system_start) * BLOCK // SECTOR
    require(system_fs_sectors < system_sectors, 'system has no tail beyond its file system')
    device_end = meta['block_devices'][0]['size'] // SECTOR
    free = lpmeta.free_ranges(meta)
    require(free == [(system_start + system_sectors, device_end)], f'unexpected super free space {free}')
    tail_start = system_start + system_fs_sectors
    vendor = lpmeta.partition_extents(meta, 'vendor')
    new = lpmeta.with_extents(meta, {'system': [(system_start, system_fs_sectors)],
                                     'vendor': vendor + [(tail_start, device_end - tail_start)]})
    donated = {'system_avb_tail_sectors': system_sectors - system_fs_sectors,
               'unallocated_super_sectors': device_end - (system_start + system_sectors),
               'vendor_new_extent': [tail_start, device_end - tail_start]}
    return new, donated


def vendor_pieces(super_path, meta):
    return [(super_path, start * SECTOR, sectors * SECTOR) for start, sectors in lpmeta.partition_extents(meta, 'vendor')]


def vendor_block_offset(meta, block):
    """Byte offset inside super of vendor logical block `block` under `meta`."""
    sector, cursor = block * BLOCK // SECTOR, 0
    for start, sectors in lpmeta.partition_extents(meta, 'vendor'):
        if sector < cursor + sectors:
            return (start + sector - cursor) * SECTOR
        cursor += sectors
    raise RuntimeError(f'vendor block {block} beyond the partition')


def build_vendor(meta, super_path):
    """Apply the STOCK_SWIFTSHADER change set to a grown vendor copy; returns (editor, change record)."""
    lock = swiftshader.load_lock()
    fs = ext4edit.Ext4(ext4edit.FileBlocks(vendor_pieces(super_path, meta)))
    before = fs.check()
    require(before['ok'], f'original vendor fails the consistency check: {before}')
    old_blocks = fs.blocks_count
    new_blocks = lpmeta.partition_sectors(meta, 'vendor') * SECTOR // BLOCK
    added = fs.grow(new_blocks)
    template = fs.lookup(LIBRARY_TEMPLATE)
    files = []
    for entry in lock['libraries']:
        data = (swiftshader.LIBRARIES / Path(entry['vendor_path']).name).read_bytes()
        require(hashlib.sha256(data).hexdigest() == entry['sha256'], f"{entry['vendor_path']}: SHA-256 differs")
        folder, name = entry['vendor_path'].rsplit('/', 1)
        number, first, blocks = fs.create_file(folder, name, data, template)
        files.append({'path': '/vendor' + entry['vendor_path'], 'inode': number, 'first_block': first,
                      'blocks': blocks, 'bytes': len(data), 'sha256': entry['sha256']})
    folder, name, target = ALIAS_32
    alias = fs.create_symlink(folder, name, target, fs.lookup(ALIAS_TEMPLATE))
    prop_inode = fs.lookup('/build.prop')
    original_prop = fs.read(fs.inode(prop_inode))
    require(original_prop.endswith(b'\n'), 'vendor build.prop does not end with a newline')
    require(b'ro.hardware.egl' not in original_prop, 'vendor build.prop already sets ro.hardware.egl')
    new_prop = original_prop + ''.join(line + '\n' for line in PROPERTY_LINES).encode('ascii')
    fs.rewrite_file('/build.prop', new_prop)
    after = fs.check()
    require(after['ok'], f'edited vendor fails the consistency check: {after}')
    record = {'blocks_before': old_blocks, 'blocks_after': new_blocks, 'blocks_added': added,
              'check_before': before, 'check_after': after, 'files_added': files,
              'symlinks_added': [{'path': f'/vendor{folder}/{name}', 'target': target, 'inode': alias}],
              'files_modified': [{'path': '/vendor/build.prop', 'bytes_before': len(original_prop),
                                  'bytes_after': len(new_prop),
                                  'sha256_before': hashlib.sha256(original_prop).hexdigest(),
                                  'sha256_after': hashlib.sha256(new_prop).hexdigest(),
                                  'appended_lines': list(PROPERTY_LINES)}],
              'properties': {'ro.hardware.egl': 'swiftshader'},
              'overlay_blocks': len(fs.overlay)}
    return fs, record


def plan():
    """Every write of the STOCK_SWIFTSHADER layer as [(eMMC byte offset, bytes)], plus the change record."""
    super_path, super_offset, super_size = super_region()
    geometry, pairs, meta, head, slots = read_metadata(super_path)
    new_meta, donated = plan_metadata(meta, super_path)
    original_blob = lpmeta.serialize(meta, geometry['metadata_max_size'])
    blob = lpmeta.serialize(new_meta, geometry['metadata_max_size'])
    padded = blob.ljust(-(-len(blob) // BLOCK) * BLOCK, b'\0')
    writes = []
    _, primary, backup = pairs[ACTIVE_SLOT]
    for offset in (primary, backup):
        # Round trip: the serializer must reproduce every original slot exactly, followed by zero padding.
        require(head[offset:offset + len(original_blob)] == original_blob,
                'the LP serializer does not reproduce the original metadata slot')
        require(head[offset + len(original_blob):offset + len(padded)] == bytes(len(padded) - len(original_blob)),
                'unexpected bytes after the original LP metadata')
        writes.append((super_offset + offset, padded))
    fs, record = build_vendor(new_meta, super_path)
    for block in sorted(fs.overlay):
        writes.append((super_offset + vendor_block_offset(new_meta, block), fs.overlay[block]))
    fs.source.close()
    record['lp_metadata'] = {
        'rewritten': {'slot': ACTIVE_SLOT, 'primary_offset': primary, 'backup_offset': backup},
        'untouched': [{'slot': slot, 'primary_offset': p, 'backup_offset': b,
                       'layout': {name: lpmeta.partition_extents(slots[slot], name)
                                  for name in ('system', 'vendor', 'product')},
                       'note': 'stale layout not read by this non-A/B device'}
                      for slot, p, b in pairs if slot != ACTIVE_SLOT],
        'before': {name: lpmeta.partition_extents(meta, name) for name in ('product', 'vendor', 'system')},
        'after': {name: lpmeta.partition_extents(new_meta, name) for name in ('product', 'vendor', 'system')},
        'donated': donated, 'sha256_after': hashlib.sha256(blob).hexdigest()}
    record['super'] = {'source': super_path.name, 'emmc_offset': super_offset, 'bytes': super_size}
    return merge(writes), record, new_meta


def merge(writes):
    """Coalesce adjacent writes into runs (chunks joined once, linear time)."""
    runs = []                                    # [first offset, end offset, [chunks]]
    for offset, data in sorted(writes):
        if runs and runs[-1][1] == offset:
            runs[-1][1] += len(data)
            runs[-1][2].append(data)
        else:
            require(not runs or runs[-1][1] < offset, 'overlapping writes')
            runs.append([offset, offset + len(data), [data]])
    return [(first, b''.join(chunks)) for first, _, chunks in runs]


def content_digest(runs):
    value = hashlib.sha256()
    for offset, data in runs:
        value.update(struct.pack('<QQ', offset, len(data)))
        value.update(data)
    return value.hexdigest()


def backing_for(userdata):
    if userdata == 'blank':
        return emmc.BASE_IMAGE, None
    from Emulation import userdata as synthetic
    synthetic.build(userdata)
    stamp = json.loads(synthetic.stamp_path(userdata).read_text(encoding='utf-8'))
    return synthetic.layer_path(userdata), stamp.get('content_sha256')


def build(profile='swiftshader', userdata='ext4', force=False):
    """Create (or reuse) the profile layer above the userdata layer; returns its verified record."""
    require(profile in PROFILES, profile)
    if profile == 'mali':
        return {'profile': PROFILES['mali']['id'], 'layer': None, 'modified': False}
    backing, backing_digest = backing_for(userdata)
    runs, record, new_meta = plan()
    digest = content_digest(runs)
    layer, stamp = layer_path(profile, userdata), stamp_path(profile, userdata)
    identity = {'content_sha256': digest, 'backing': str(backing), 'backing_content_sha256': backing_digest}
    if layer.exists() and not force and stamp.is_file():
        previous = json.loads(stamp.read_text(encoding='utf-8'))
        if all(previous.get(key) == value for key, value in identity.items()):
            return previous
    layer.unlink(missing_ok=True)
    started = time.monotonic()
    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, layer)
    with tempfile.TemporaryDirectory(dir=BASE / 'Local' / 'tmp') as folder:
        for index, (offset, data) in enumerate(runs):
            raw = Path(folder) / f'run{index}.raw'
            raw.write_bytes(data)
            emmc.qemu_img('convert', '-n', '-f', 'raw', raw, '--target-image-opts',
                          emmc.region(layer, offset, len(data)))
    result = dict(identity, profile=PROFILES[profile]['id'], layer=str(layer), userdata=userdata,
                  runs=[[offset, len(data)] for offset, data in runs], changes=record,
                  build_s=round(time.monotonic() - started, 1))
    result['verification'] = verify(layer, runs, new_meta, record)
    require(result['verification']['ok'], f"profile layer verification failed: {result['verification']}")
    stamp.write_bytes((json.dumps(result, indent=1) + '\n').encode('utf-8'))
    return result


def verify(layer, runs, new_meta, record):
    """Independent read-back through the qcow2 chain: allocation map, LP metadata, whole vendor tree."""
    from Emulation import datafs
    problems = []
    mapping = json.loads(emmc.qemu_img('map', '--output=json', layer))
    top = [(item['start'], item['start'] + item['length']) for item in mapping
           if item.get('depth') == 0 and item.get('data')]
    cluster = 65536
    allowed = set()
    for offset, data in runs:
        allowed.update(range(offset // cluster, -(-(offset + len(data)) // cluster)))
    stray = [span for span in top
             if any(index not in allowed for index in range(span[0] // cluster, -(-span[1] // cluster)))]
    if stray:
        problems.append(f'layer allocates outside the planned writes: {stray[:4]}')
    image = datafs.Qcow2(layer)
    try:
        super_path, super_offset, _ = super_region()
        geometry = lpmeta.read_geometry(image.read(super_offset, lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE))
        offsets = lpmeta.slot_offsets(geometry)
        head = image.read(super_offset, offsets[-1] + geometry['metadata_max_size'])
        count = geometry['metadata_slot_count']
        active = [lpmeta.parse(head, offsets[ACTIVE_SLOT]), lpmeta.parse(head, offsets[count + ACTIVE_SLOT])]
        if any(copy != new_meta for copy in active):
            problems.append('LP metadata slot 0 read back differs from the plan')
        with open(super_path, 'rb') as handle:
            original_head = handle.read(len(head))
        for slot in range(count):
            if slot == ACTIVE_SLOT:
                continue
            for offset in (offsets[slot], offsets[count + slot]):
                if head[offset:offset + geometry['metadata_max_size']] != \
                        original_head[offset:offset + geometry['metadata_max_size']]:
                    problems.append(f'LP metadata slot {slot} at {offset} was modified')
        pieces = [(start, sectors) for start, sectors in lpmeta.partition_extents(active[0], 'vendor')]

        def vendor_block(number):
            sector, cursor = number * BLOCK // SECTOR, 0
            for start, sectors in pieces:
                if sector < cursor + sectors:
                    return image.read(super_offset + (start + sector - cursor) * SECTOR, BLOCK)
                cursor += sectors
            raise ext4edit.Ext4Error(f'block {number} beyond vendor')

        edited = ext4edit.Ext4(vendor_block)
        check = edited.check()
        if not check['ok']:
            problems.append(f'vendor check: {check["problems"]}')
        after = edited.manifest()
    finally:
        image.close()
    offset, length = swiftshader.stored_member(swiftshader.FIRMWARE, 'raw/vendor.img')
    original = ext4edit.Ext4(ext4edit.FileBlocks([(swiftshader.FIRMWARE, offset, length)]))
    try:
        before = original.manifest()
    finally:
        original.source.close()
    expected_new = {item['path'][len('/vendor'):] for item in record['files_added']} | \
        {item['path'][len('/vendor'):] for item in record['symlinks_added']}
    changed = sorted(path for path in before if before[path] != after.get(path))
    added = sorted(set(after) - set(before))
    if changed != ['/build.prop']:
        problems.append(f'original entries changed: {changed[:8]}')
    if set(added) != expected_new:
        problems.append(f'unexpected new entries: {added}')
    for item in record['files_added']:
        entry = after.get(item['path'][len('/vendor'):])
        if not entry or entry[4] != item['sha256'] or entry[5] != 'u:object_r:same_process_hal_file:s0':
            problems.append(f"{item['path']}: content or label differs")
    prop = after.get('/build.prop')
    if not prop or prop[4] != record['files_modified'][0]['sha256_after']:
        problems.append('build.prop differs from the plan')
    return {'ok': not problems, 'problems': problems, 'top_layer_ranges': len(top),
            'original_entries': len(before), 'entries_after': len(after), 'changed': changed, 'added': added,
            'vendor_check': check}


def receipt(result):
    import zipfile
    with zipfile.ZipFile(emmc.LOCAL / 'S3.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(f"gfx/{time.time_ns()}/profile.json", json.dumps(result, indent=1))
    return result


if __name__ == '__main__':
    arguments = sys.argv[1:]
    chosen = arguments[0] if arguments else 'swiftshader'
    kind = arguments[1] if len(arguments) > 1 else 'ext4'
    outcome = receipt(build(chosen, kind, force='--force' in arguments))
    summary = {key: outcome.get(key) for key in ('profile', 'layer', 'content_sha256', 'build_s')}
    summary['verification'] = {key: outcome.get('verification', {}).get(key)
                               for key in ('ok', 'problems', 'changed', 'added')}
    print(json.dumps(summary, indent=1))
