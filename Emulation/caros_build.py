"""CarOS 1.39 (Android 16) on the K706 CM3588 bench. Host-side preparation only.

Read a fixed full OTA into a separate virtual eMMC on the clean, synthetic
userdata carrier. Never flash a device, install an APK or modify any A10 layer.
All generated material, including third-party drivers, stays in Local/caros.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from Emulation import adaptations as a, datafs, emmc, kvm_gicv3 as kvm, kvm_timing as timing
from Emulation.graphics import ext4edit, lpmeta

# Last in the path: only a source-only install next to an older A10 checkout takes the module from here.
sys.path.append(str(Path(__file__).resolve().parents[1] / 'Scripts'))
from known_digests import known  # noqa: E402

ROOT = emmc.LOCAL.parent
STORE = ROOT / 'Local/caros'
ARCHIVE = STORE / 'update.zip'
BASE = STORE / 'caros16-base.qcow2'
BLANK = emmc.STORE / 'stock-userdata-ext4-silent.qcow2'
IMAGES = {'product': 16777216, 'vendor': 312819712, 'system': 3211091968}      # bytes
BOOT_PARTS = ('boot', 'recovery', 'dtbo', 'vbmeta', 'vbmeta_bak', 'vbmeta_system', 'vbmeta_vendor')
MIB = 1 << 20
VENDOR_SIZE = 512 * MIB


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pinned(name):
    """SHA-256 of a private input, from Local/firmware-digests.json of this bench."""
    return known(name, emmc.LOCAL)


def block_ranges(lines, blocks):
    """Validated full OTA v4 stream; no deltas, erased or uncovered data inherited from stock."""
    require(lines[:4] == ['4', str(blocks), '0', '0'], 'unexpected block transfer header')
    used = bytearray(blocks)
    for row in lines[4:]:
        op, _, spec = row.partition(' ')
        require(op in ('new', 'zero', 'erase'), 'not a full block stream')
        count, *bounds = map(int, spec.split(','))
        require(count == len(bounds) and count > 0 and not count % 2, 'invalid ranges')
        for start, end in zip(bounds[::2], bounds[1::2]):
            require(0 <= start < end <= blocks, 'range exceeds partition')
            require(not any(used[start:end]), 'overlapping ranges')
            used[start:end] = b'\x01' * (end - start)
            yield op, start, end
    require(all(used), 'incomplete partition')


def extract_partition(archive, name, target):
    import brotli
    size = IMAGES[name]
    lines = archive.read(f'{name}.transfer.list').decode('ascii').splitlines()
    decoder = brotli.Decompressor()
    buf = bytearray()
    with archive.open(f'{name}.new.dat.br') as stream, target.open('xb') as dst:
        dst.truncate(size)
        for op, start, end in block_ranges(lines, size // a.BLOCK):
            if op != 'new':
                continue  # new sparse file, not a copy of another filesystem
            dst.seek(start * a.BLOCK)
            for i in range(start, end, 256):
                n = min(end - i, 256) * a.BLOCK
                while len(buf) < n:
                    chunk = stream.read(65536)
                    require(chunk, f'short {name} stream')
                    buf.extend(decoder.process(chunk))
                dst.write(buf[:n])
                del buf[:n]
        tail = stream.read()
        if tail:
            buf.extend(decoder.process(tail))
        require(decoder.is_finished() and not buf, 'trailing or incomplete Brotli data')
    require(kvm.file_hash(target) == pinned(f'caros/{name}.img'), 'partition digest ' + name)


def extract_ota():
    require(kvm.file_hash(ARCHIVE) == pinned('caros/update.zip'), 'unexpected carOS archive')
    with zipfile.ZipFile(ARCHIVE) as archive, tempfile.TemporaryDirectory(dir=STORE) as tmp:
        for name, size in IMAGES.items():
            target = STORE / (name + '.img')
            if target.exists():
                require(target.stat().st_size == size and kvm.file_hash(target) == pinned(f'caros/{name}.img'),
                        'old image ' + name)
                continue
            print('Extracting', name, flush=True)
            scratch = Path(tmp) / target.name
            extract_partition(archive, name, scratch)
            scratch.rename(target)


def partition(name):
    first, last = next((first, last) for first, last, label in emmc.layout()[1] if label == name)
    return 2 * emmc.BOOT_PART + first * 512, (last - first + 1) * 512


def make_layer(path, backing):
    require(path.parent.resolve() == STORE and not path.exists() and not path.is_symlink(), 'unsafe target')
    require(path.resolve().parent == STORE and backing.resolve() == backing and backing.is_file(), 'bad disk path')
    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, path)


def write_region(disk, pos, size, source):
    require(source.stat().st_size == size, 'partition image size')
    region = emmc.region(disk, pos, size)
    emmc.qemu_img('convert', '-n', '-S', '0', '-f', 'raw', source, '--target-image-opts', region)
    emmc.qemu_img('compare', '--image-opts', f'driver=raw,file.driver=file,file.filename={source}', region)


def super_layout(head):
    geometry = lpmeta.read_geometry(head)
    slots = lpmeta.slot_offsets(geometry)
    original = lpmeta.parse(head, slots[0])
    lpmeta.validate(original)
    require({row['name'] for row in original['partitions']} == set(IMAGES), 'unexpected super layout')
    offsets = {'product': MIB, 'vendor': MIB + IMAGES['product']}
    offsets['system'] = offsets['vendor'] + VENDOR_SIZE
    extents = {}
    for name, offset in offsets.items():
        length = VENDOR_SIZE if name == 'vendor' else IMAGES[name]
        extents[name] = [(offset // 512, length // 512)]
    updated = lpmeta.with_extents(original, extents)
    size = geometry['metadata_max_size']
    serialized = lpmeta.serialize(updated, size).ljust(size, b'\0')
    result = bytearray(head)
    for start in slots:
        result[start:start + size] = serialized
    for start in slots:
        require(lpmeta.parse(result, start) == updated, 'LP read-back')
    return result, offsets


def build_base():
    os.umask(0o077)
    require(not BASE.exists() and not BASE.is_symlink(), 'base already exists')
    require(kvm.file_hash(ARCHIVE) == pinned('caros/update.zip'), 'unexpected package')
    first, length = partition('super')
    with contextlib.closing(datafs.Qcow2(BLANK)) as original:
        head, offsets = super_layout(original.read(first, MIB))
    scratch = STORE / 'building-base.qcow2'
    make_layer(scratch, BLANK)
    try:
        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            raw = Path(tmp) / 'super.img'
            with raw.open('xb') as target:
                target.truncate(length)
                target.write(head)
                for name, size in IMAGES.items():
                    image = STORE / f'{name}.img'
                    require(image.stat().st_size == size and
                            kvm.file_hash(image) == pinned(f'caros/{name}.img'), name)
                    print(name, size, 'verified', flush=True)
                    target.seek(offsets[name])
                    with image.open('rb') as src:
                        shutil.copyfileobj(src, target, 4 * MIB)
            write_region(scratch, first, length, raw)
            print('super verified', flush=True)
            with zipfile.ZipFile(ARCHIVE) as package:
                for label in BOOT_PARTS:
                    pos, size = partition(label)
                    name = 'vbmeta' if label == 'vbmeta_bak' else label
                    data = package.read(name + '.img')
                    require(len(data) <= size, 'oversize ' + label)
                    image = Path(tmp) / f'{label}.img'
                    image.write_bytes(data.ljust(size, b'\0'))
                    write_region(scratch, pos, size, image)
                    print(label, size, 'verified', flush=True)
        emmc.qemu_img('check', scratch)
        digest = kvm.file_hash(scratch)
        scratch.rename(BASE)
        BASE.with_suffix('.json').write_text(json.dumps({'sha256': digest, 'super': offsets}, indent=2))
        print('CarOS base OK', digest, flush=True)
    finally:
        scratch.unlink(missing_ok=True)


HARDWARE = STORE / 'caros16-pastel.qcow2'


def contents(fs, path):
    return fs.read(fs.inode(fs.lookup(path)))


# Waydroid MAINLINE, both ARM ABIs, Lineage 18.1. Only the pinned graphics drivers are read.
DRIVER_PACKAGE = STORE / 'way-arm6418.zip'
DRIVER_SHA256 = 'e3b81b0c7f86d316350081a5d43622dd5dc2f9e028f10a715422133853ba886c'
VENDOR_SHA256 = 'f9ceafe851532a7cc32aad6ff76bc4ee152a4b011f73353ca19b458627f9b3ec'
DRIVERS = {
    '/lib/egl/libEGL_swiftshader.so': '415b197fada80c3ec9b7d15574a346a476c6cec4bd470363892ff1a2c41275af',
    '/lib/egl/libGLESv1_CM_swiftshader.so': '21956f4b65b56611bb18e5a7d66921ed09377272816a1dd5cd11ad8a0c5b344a',
    '/lib/egl/libGLESv2_swiftshader.so': 'd90be6f3f3f5391bc956bbf15f9620de7d0b26d34093c388562ca304c5a80c17',
    '/lib64/egl/libEGL_swiftshader.so': '8a13c07418a2ff8dc3fbf3e8fb7bfd89960933b1643274140df1e9adc655db2c',
    '/lib64/egl/libGLESv1_CM_swiftshader.so': 'f66b40e2f81e40eb902a79bea8a83bea6acbd56de51542c0b54e3e99549d97c0',
    '/lib64/egl/libGLESv2_swiftshader.so': '426647cb391598c25ec923755866683b6bd172dd462497af97ec31f11f4b65a9',
}


# Waydroid MAINLINE, both ARM ABIs, Lineage 20.0. Only the pinned graphics drivers are read.
VULKAN_PACKAGE = STORE / 'way-arm6420.zip'
VULKAN_SHA256 = '89d5fb9a5c977adcc9fc7755483d3762c397b9c8579524f9d1df052b51c83fb3'
PASTEL_VENDOR_SHA256 = '6dbf79ef655804c3f5d6eebbcac13108fe3bb8c2448bae4c04528a63920ff533'
VULKAN_DRIVERS = {
    '/lib/hw/vulkan.pastel.so': 'a433601ed30b4e497de9ab1a1414d1ea93c13df6a8a40fd6936ca966309b9576',
    '/lib64/hw/vulkan.pastel.so': 'ad5a409f407b17e1300450fe89a029bf8525edf1fd3f75b540c8cfe34bfcd69c',
}


def install_set(fs, package, digest, vendor_digest, libraries):
    require(kvm.file_hash(package) == digest, 'graphics archive')
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        image = Path(tmp) / 'vendor.img'
        with zipfile.ZipFile(package) as archive:
            with archive.open('vendor.img') as handle, image.open('xb') as output:
                shutil.copyfileobj(handle, output, 4 << 20)
        require(kvm.file_hash(image) == vendor_digest, 'Waydroid vendor digest')
        for path, digest in libraries.items():
            data = subprocess.run(['/usr/sbin/debugfs', '-R', 'cat ' + path, image], capture_output=True,
                                  check=True).stdout
            folder, name = path.rsplit('/', 1)
            abi = 'lib64' if path.startswith('/lib64/') else 'lib'
            template = fs.lookup('/' + abi + '/egl/libGLES_mali.so')
            require(data[:4] == b'\x7fELF' and a.sha256(data) == digest, 'EGL/Vulkan library: ' + name)
            fs.create_file(folder, name, data, template)
            require(contents(fs, path) == data, 'EGL/Vulkan read-back: ' + name)


def install_drivers(fs):
    install_set(fs, DRIVER_PACKAGE, DRIVER_SHA256, VENDOR_SHA256, DRIVERS)
    install_set(fs, VULKAN_PACKAGE, VULKAN_SHA256, PASTEL_VENDOR_SHA256, VULKAN_DRIVERS)
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        name = 'android.hardware.graphics.mapper@4.0.so'
        target = Path(tmp) / name
        mapper_src = Path(__file__).parent / 'guest/caros_mapper.c'
        platforms = {
            'lib': ['arm-linux-gnueabihf-gcc', '-march=armv7-a', '-mfloat-abi=soft'],
            'lib64': ['g++', '-x', 'c++', '-fno-exceptions', '-fno-rtti'],
        }
        for abi, compiler in platforms.items():
            subprocess.run([*compiler, '-Os', '-fPIC', '-ffreestanding', '-nostdlib', '-shared', '-s',
                            '-Wl,-soname,' + name, '-Wl,--no-undefined,-z,relro,-z,now,-z,max-page-size=4096',
                            mapper_src, '-o', target], check=True)
            data = target.read_bytes()
            if abi == 'lib':
                fs.create_file('/lib', name, data, fs.lookup('/lib/egl/libGLES_mali.so'))
            else:
                path = '/lib64/' + name
                original = contents(fs, path)
                require(a.sha256(original) == pinned('caros/vendor' + path), 'unknown graphics mapper')
                require(len(data) <= len(original), 'AArch64 graphics mapper too large')
                fs.rewrite_file(path, data.ljust(len(original), b'\0'))


def software_video(fs):
    # Do not claim the real SPRD VPU. Keep the software entries, APEX Codec2 and audio codecs.
    for name in ('/etc/media_codecs.xml', '/etc/media_codecs_performance.xml'):
        original = contents(fs, name)
        root = ET.fromstring(original)
        for parent in root:
            for codec in list(parent.findall('MediaCodec')):
                label = codec.get('name', '')
                if label.startswith('OMX.sprd.') and not label.startswith(('OMX.sprd.soft.', 'OMX.sprd.mp3')):
                    parent.remove(codec)
        changed = ET.tostring(root, encoding='utf-8') + b'\n'
        require(len(changed) <= len(original), name)
        fs.rewrite_file(name, changed.ljust(len(original), b' '))


def graphics(fs):
    install_drivers(fs)
    software_video(fs)
    prop = contents(fs, '/build.prop')
    require(b'ro.hardware.egl=' not in prop, 'unexpected EGL configuration')
    prop = prop.replace(b'ro.hardware.vulkan=r27p0\n', b'ro.hardware.vulkan=pastel\n')
    prop = prop.replace(b'ro.hwui.use_vulkan=\n', b'ro.hwui.use_vulkan=true\n')
    prop += b'\n# K706 KVM: SwiftShader GLES and Vulkan, no Mali\nro.hardware.egl=swiftshader\n'
    prop += b'debug.hwui.renderer=skiavk\ndebug.renderengine.backend=skiagl\n'
    prop += b'service.sf.prime_shader_cache=0\ndebug.renderengine.vulkan=false\nro.surface_flinger.supports_background_blur=0\n'
    fs.rewrite_file('/build.prop', prop)
    for name in ('caros-vulkan', 'caros-mali-r27p0'):
        fs.rewrite_file('/etc/init/' + name + '.rc', b'# No Mali hardware on the virtual bench.\n')
    a.apply_gralloc_linear({'vendor': fs}, {})


def adapt_vendor(image):
    source = ext4edit.FileBlocks([(image, 0, image.stat().st_size)])
    try:
        fs = ext4edit.Ext4(source)
        require(fs.check()['ok'], 'vendor before modifications')
        # The group added by resize2fs may start with INODE_UNINIT. Before its first allocation,
        # initialize the valid range as free and mark all padding bits as unavailable.
        for group in range(fs.groups):
            descriptor = fs.descriptor(group)
            if descriptor['flags'] & 1:
                require(descriptor['free_inodes'] == fs.inodes_per_group, 'partly used INODE_UNINIT')
                require(fs.inodes_per_group % 8 == 0, 'unaligned inode bitmap')
                bitmap = bytes(fs.inodes_per_group // 8).ljust(a.BLOCK, b'\xff')
                fs.write_block(descriptor['inode_bitmap'], bitmap)
        graphics(fs)
        # The USB digitizer reports absolute single-contact coordinates. Do not treat it as a trackpad.
        idc = b'device.internal = 1\ntouch.deviceType = touchScreen\ntouch.orientationAware = 1\n'
        fs.create_file('/usr/idc', 'QEMU_QEMU_USB_Tablet.idc', idc, fs.lookup('/usr/idc/adaptive_ts.idc'))
        # The bench has no Bluetooth radio. Publish the actual feature set.
        absent = ('bluetooth', 'bluetooth_le')
        feature_list = ''.join(f'    <unavailable-feature name="android.hardware.{x}" />\n' for x in absent)
        xml = '<permissions>\n' + feature_list + '</permissions>\n'
        fs.rewrite_file('/etc/permissions/android.hardware.bluetooth_le.xml', xml.encode('ascii'))
        for service in ('bluetooth@1.0', 'bluetooth.audio@2.0'):
            path = '/etc/init/android.hardware.' + service + '-service.unisoc.rc'
            fs.rewrite_file(path, b'# No Bluetooth adapter in this VM.\n')
        a.apply_quiet_services({'vendor': fs}, {})
        fs.rewrite_file('/etc/init/init.leddrv.rc', b'# No physical RGB LED controller in KVM.\n')
        data, _ = a.guest.portable_program(a.SOCKBUF_PROGRAM)
        a.create_vendor_files(fs, [(a.SOCKBUF_VENDOR_BINARY, data), (a.SOCKBUF_VENDOR_RC, a.SOCKBUF_RC.encode('ascii'))],
                              a.SOCKBUF_TEMPLATES)
        data, _ = a.guest.portable_program(timing.KEYMASTER_PROGRAM)
        a.create_vendor_files(fs, timing.keymaster_files(data), timing.KEYMASTER_TEMPLATES)
        check = fs.check()
        require(check['ok'], str(check))
        print('vendor', check, 'changed blocks', len(fs.overlay), flush=True)
    finally:
        source.close()
    with image.open('r+b') as dst:
        for index, block in sorted(fs.overlay.items()):
            dst.seek(index * a.BLOCK)
            dst.write(block)


def build_hardware():
    os.umask(0o077)
    require(not HARDWARE.exists() and not HARDWARE.is_symlink(), 'hardware already built')
    meta = json.loads(BASE.with_suffix('.json').read_bytes())
    source = STORE / 'vendor.img'
    require(kvm.file_hash(source) == pinned('caros/vendor.img'), 'vendor')
    scratch = STORE / 'building-hardware.qcow2'
    with tempfile.TemporaryDirectory(dir=STORE) as work:
        image = Path(work) / 'vendor.img'
        shutil.copyfile(source, image)
        subprocess.run(['/usr/sbin/e2fsck', '-fn', image], check=True)
        subprocess.run(['/usr/sbin/resize2fs', '-f', image, '512M'], check=True)
        adapt_vendor(image)
        subprocess.run(['/usr/sbin/e2fsck', '-fn', image], check=True)
        make_layer(scratch, BASE)
        try:
            first, _ = partition('super')
            write_region(scratch, first + meta['super']['vendor'], VENDOR_SIZE, image)
            emmc.qemu_img('check', scratch)
            digest = kvm.file_hash(scratch)
            scratch.rename(HARDWARE)
            HARDWARE.with_suffix('.json').write_text(json.dumps({'sha256': digest, 'base': meta['sha256']}, indent=2))
            print('CarOS hardware OK', digest)
        finally:
            scratch.unlink(missing_ok=True)


BUILD = ROOT / 'Local/k706-qemu-unix-kvm3/build'
SOURCE = BUILD.parent / 'src/qemu-11.1.4'
DEPLOYED = ROOT / 'Local/k706-qemu/bin-kvm3'
PATCH = Path(__file__).parent / 'QEMU/caros/caros-hardware.patch'
DEVICES = ('hw/arm/k706.c', 'hw/display/sprd_dpu.c', 'hw/usb/dev-hid.c')
OUTPUT = STORE / 'release' / 'qemu-k706-system-aarch64'


def exactly_one(entries):
    value, = list(entries)
    return value


def compile_emulator():
    os.umask(0o077)
    STORE.mkdir(exist_ok=True)
    OUTPUT.parent.mkdir(exist_ok=True)
    (OUTPUT.parent / 'keymaps').mkdir(exist_ok=True)
    shutil.copyfile(DEPLOYED / 'keymaps/en-us', OUTPUT.parent / 'keymaps/en-us')
    compdb = subprocess.check_output(['ninja', '-t', 'compdb', '-x'], cwd=BUILD)
    commands = json.loads(compdb)
    link = exactly_one(row for row in commands if row['output'] == 'qemu-system-aarch64')
    argv = shlex.split(link['command'])
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        work = Path(tmp)
        for name in DEVICES:
            src = SOURCE / name
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if name != 'hw/usb/dev-hid.c' and src.read_bytes() != (ROOT / 'Emulation/QEMU/src' / name).read_bytes():
                raise ValueError('upstream model mismatch ' + name)
            if name == 'hw/usb/dev-hid.c':
                require(kvm.file_hash(src) == '51619a7b99241667c593cc4d5c3c5bce998799a0676dc38af8b9495d4058d168',
                        'unexpected QEMU USB HID source')
            shutil.copyfile(src, dest)
        subprocess.run(['patch', '-p1', '--batch', '--fuzz=0', '-i', PATCH], cwd=work, check=True)
        for name in DEVICES:
            src = SOURCE / name
            row = exactly_one(row for row in commands if row['file'].endswith('/' + name))
            cmd = shlex.split(row['command'])
            obj = work / (src.stem + '.o')
            if cmd.count('-o') != 1 or cmd.count('-MF') != 1 or cmd.count('-c') != 1:
                raise ValueError('unexpected compilation recipe')
            for flag in ('-o', '-MQ', '-MF'):
                cmd[cmd.index(flag) + 1] = str(obj) + ('.d' if flag == '-MF' else '')
            cmd[cmd.index('-c') + 1] = str(work / name)
            cmd.extend(['-iquote', str(src.parent)])
            subprocess.run(cmd, cwd=BUILD, check=True)
            argv[argv.index(row['output'])] = str(obj)
        if argv.count('-o') != 1 or argv[argv.index('-o') + 1] != 'qemu-system-aarch64':
            raise ValueError('unexpected link recipe')
        binary = work / 'qemu-system-aarch64'
        argv[argv.index('-o') + 1] = str(binary)
        subprocess.run(argv, cwd=BUILD, check=True)
        subprocess.run([binary, '--version'], check=True)
        binary.replace(OUTPUT)
        print('CarOS binary', hashlib.sha256(OUTPUT.read_bytes()).hexdigest())


def validate_layer(path, parent):
    """Only allow the fixed local chain, with no RAM state or internal snapshots."""
    require(path.is_file() and path.resolve() == path and parent.resolve() == parent, 'bad layer path')
    info = json.loads(emmc.qemu_img('info', '-f', 'qcow2', '--output=json', path))
    require(info.get('backing-filename-format') == 'qcow2' and not info.get('snapshots'), 'unexpected image')
    require(info.get('full-backing-filename') == str(parent), f'wrong parent of {path.name}')
    emmc.qemu_img('check', '-f', 'qcow2', path)


def validated_base():
    validate_layer(BASE, BLANK)
    record = json.loads(BASE.with_suffix('.json').read_text())
    require(kvm.file_hash(BASE) == record['sha256'], 'carOS eMMC differs from its receipt')
    first, _ = partition('super')
    with contextlib.closing(datafs.Qcow2(BLANK)) as disk:
        expected, offsets = super_layout(disk.read(first, MIB))
    with contextlib.closing(datafs.Qcow2(BASE)) as disk:
        require(disk.read(first, MIB) == expected, 'carOS logical metadata mismatch')
    require(offsets == record['super'], 'unexpected partition starts')
    return record


def verify_install():
    kvm.verify_bundle(ROOT, full=False)
    meta = validated_base()
    validate_layer(HARDWARE, BASE)
    hw = json.loads(HARDWARE.with_suffix('.json').read_text())
    require(meta['sha256'] == hw['base'] and kvm.file_hash(HARDWARE) == hw['sha256'], 'hardware layer')
    require(OUTPUT.is_file() and OUTPUT.resolve() == OUTPUT and os.access(OUTPUT, os.X_OK), 'carOS emulator missing')
    require(OUTPUT.with_suffix('.sha256').read_text().strip() == kvm.file_hash(OUTPUT), 'carOS emulator changed')


def prepare():
    """Expensive one-time preparation. Refuse to overwrite any input, other layer or user disk."""
    require(STORE.resolve() == STORE, 'unexpected carOS directory')
    require(kvm.file_hash(ARCHIVE) == pinned('caros/update.zip'), 'carOS archive digest')
    require(kvm.file_hash(DRIVER_PACKAGE) == DRIVER_SHA256, 'Waydroid archive digest')
    require(kvm.file_hash(VULKAN_PACKAGE) == VULKAN_SHA256, 'Vulkan archive digest')
    print('Verifying K706 inputs...', flush=True)
    kvm.verify_bundle(ROOT)
    if not BASE.exists():
        extract_ota()
        build_base()
    if not HARDWARE.exists():
        validated_base()
        build_hardware()
    compile_emulator()
    OUTPUT.with_suffix('.sha256').write_text(kvm.file_hash(OUTPUT) + '\n')
    verify_install()
    print('carOS: profilo verificato.')
