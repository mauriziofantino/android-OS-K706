"""A10_EMU_KVM_GICV3 contracts, not a new SoC or a stock hardware description."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import struct
import zipfile

from Kernel import fdt

PROFILE = 'A10_EMU_KVM_GICV3'
STATE = 'a10emu-start-a2d954a5'  # disk only, first-boot scan + seven A10_EMU adaptations
STAGE = 'bin-kvm3'
MASK = '4-7'                  # CM3588 A76 cluster, not a guest MPIDR list
CPU = 'host,pmu=off'
ACCEL = 'kvm,kernel-irqchip=on'
SMP = 4
RAM_MIB = 6143               # avoid the partial last MiB at the end of DRAM
MAX_RAM_MIB = 6144
DPU_HZ = 10
DRAM_BYTES = 0x17ffff000      # exact size of the original /memory node
GIC = '/interrupt-controller@12000000'
GIC_REG = [0, 0x12000000, 0, 0x20000, 0, 0x12040000, 0, 0x100000]
TIMER_PPI = [1, 13, 4, 1, 14, 4, 1, 11, 4, 1, 10, 4]
ADAPTATIONS = ('bootanim-off', 'gralloc-linear', 'init-sockbuf', 'permctrl-timeout', 'quiet-services',
               'touch-bridge', 'watchdog-scale')
BOOT = {
    'boot/Image': '2c944a86efafb124e56d15bf912525f23dacf4acdbbaf51e55877bf9651f0776',
    'boot/ramdisk.cpio.gz': '3ce187bfbc24d987cec9b5d465c44d36c6a218f9e4b5b9fefa03c0aa70916c42',
    'boot/runtime.dtb': '3cef2c55c458edb2e7972c765577fd465660ab9e63e3b98a9f5c45a86c400629',
}
DHCPCD_SHA256 = 'eb38200ff768c79006d7c9c9daf5cfb3b1c4a6ad411419a7d49d99d509781e9a'
# No entropy boot argument: nohz=off (b262533) did not move crng init (222 s vs 221 s). The original
# kernel has no hw_random, rng-seed or trust_cpu, and per-CPU timer interrupts do not feed entropy.
# Instead the machine gets a testbench UART that carries host random bytes and the first process of the
# ramdisk, k706-entropy, credits them (half the bits) before the original init runs.
ENTROPY_UART = '/soc/ap-apb/serial@70e00000'
ENTROPY_UART_REG = [0, 0x70E00000, 0, 0x100]
ENTROPY_SPI = 16                 # unused by the original device tree
ENTROPY_ALIAS = 'serial4'        # ttyS4; the original sprd serial driver has 8 lines
ENTROPY_PROGRAM = 'k706-entropy'
ENTROPY_BOOTARG = 'rdinit=/k706-entropy'    # it executes /k706-sockbuf, which executes /init


def ddr_bootargs(mem_mib):
    """androidboot.ddrsize and androidboot.ddrsize.range for the RAM of this VM, as the original U-Boot passes them
    (the radio: 6144M, [2048,)). /vendor/etc/init/init_expand.rc chooses the ART heap sizes from the range;
    stock.K706_BOOTARGS drops both, which leaves every Java process at ART's 16 MiB default heap (system_server
    died with OutOfMemoryError, growth limit 16777216). The kernel and images are unchanged."""
    ranges = ((512, '[0,512)'), (1024, '[512,1024)'), (2048, '[1024,2048)'))
    window = next((text for limit, text in ranges if mem_mib < limit), '[2048,)')
    return (f'androidboot.ddrsize={mem_mib}M', f'androidboot.ddrsize.range={window}')


# The radio's own identity, read only from a local file that Git ignores (Local/identity/k706-identity.json, built
# from the runtime device tree the radio's U-Boot produced). The original firmware takes Build.SERIAL from
# androidboot.serialno and ro.qf.cpu.id from /proc/cpuinfo 'Serial', which the original kernel copies from the DT
# root serial-number (/system/bin/bootanimation sets the property). stock.derive_k706_dtb removes both otherwise.
IDENTITY_SCHEMA = 'k706-identity/1'


def load_identity(path):
    """{'serialno', 'serial_number', 'file_sha256'} of a local identity file; the values never go to a receipt."""
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    require(isinstance(data, dict) and data.get('schema') == IDENTITY_SCHEMA, 'identity file: unknown schema')
    values = data.get('values') or {}
    serialno = values.get('androidboot.serialno')
    serial_number = values.get('dt_root_serial_number')
    require(isinstance(serialno, str) and re.fullmatch(r'[0-9A-Za-z]{6,32}', serialno) is not None,
            'identity file: androidboot.serialno must be 6-32 letters or digits')
    require(isinstance(serial_number, str) and re.fullmatch(r'[0-9a-fA-F]{32,128}', serial_number) is not None,
            'identity file: dt_root_serial_number must be 32-128 hexadecimal digits')
    return {'serialno': serialno, 'serial_number': serial_number, 'file_sha256': hashlib.sha256(raw).hexdigest()}


def identity_bootargs(identity):
    return (f'androidboot.serialno={identity["serialno"]}',)


def recorded_bootargs(args):
    """Boot arguments as receipts and reports keep them: the identity value replaced by a placeholder."""
    return [arg.split('=', 1)[0] + '=<identity file>' if arg.startswith('androidboot.serialno=') else arg
            for arg in args]


def identity_record(identity):
    """What a run result keeps about the identity: its file fingerprint and what it set, never the values."""
    return {'file_sha256_16': identity['file_sha256'][:16], 'values': 'not recorded',
            'applied': ['kernel command line androidboot.serialno (Build.SERIAL, ro.serialno)',
                        'DT /serial-number (/proc/cpuinfo Serial, ro.qf.cpu.id via the original bootanimation)']}


def identity_digests(identity):
    """sha256 prefixes of 'getprop' output (value plus newline) that the guest probe prints instead of the values."""
    def digest(value):
        return hashlib.sha256((value + '\n').encode()).hexdigest()[:16]
    return {'ro.serialno': digest(identity['serialno']), 'ro.qf.cpu.id': digest(identity['serial_number'])}
# The original kernel restarts only through the ADI controller (sprd_adi_restart_handler programs the
# SC2730 PMIC watchdog; psci_sys_reset is not built). Its node is kept, the PMIC below it stays disabled.
ADI = '/soc/aon/spi@32100000'
MACHINE_OPTIONS = 'pmic-reset=on,entropy-bridge=on'
# Patch 0010: eMMC multi-block transfers move whole blocks (not one byte per call, each with a coroutine for
# blk_is_inserted) and one write transfer reaches the image with one host request (e2fsck of userdata: 368 s).
DEVICE_GLOBALS = ('-global', 'emmc.bulk-io=on')


def require(ok, why):
    if not ok:
        raise ValueError(why)


def ramdisk_with_entropy(ramdisk, binary, stamp):
    """(ramdisk, record): the given ramdisk unchanged, zero padding to 4 bytes, then a gzip cpio holding
    /k706-entropy (0755); ENTROPY_BOOTARG makes it the first process, before /k706-sockbuf and /init."""
    from Emulation import adaptations
    require(ramdisk[:2] == b'\x1f\x8b' and binary[:4] == b'\x7fELF', 'unexpected ramdisk or program')
    archive = adaptations.newc('k706-entropy', binary, 0o100755, 1) + adaptations.newc('TRAILER!!!', b'', 0, 0)
    compressed = gzip.compress(archive, compresslevel=9, mtime=0)
    require(gzip.decompress(compressed) == archive, 'appended archive does not round-trip')
    padding = b'\0' * (-len(ramdisk) % 4)
    result = ramdisk + padding + compressed
    return result, {'appended': '/k706-entropy', 'bootarg': ENTROPY_BOOTARG, 'before_bytes': len(ramdisk),
                    'before_sha256': hashlib.sha256(ramdisk).hexdigest(), 'bytes': len(result),
                    'sha256': hashlib.sha256(result).hexdigest(), 'program_sha256': stamp['sha256'],
                    'program_source_sha256': stamp['source_sha256'], 'compiler': stamp['compiler']}


def cpuset(mask):
    require(isinstance(mask, str) and re.fullmatch(r'\d{1,4}(-\d{1,4})?(,\d{1,4}(-\d{1,4})?)*', mask),
            'invalid taskset CPU list')
    ids = set()
    for interval in mask.split(','):
        limits = list(map(int, interval.split('-')))
        require(limits[0] <= limits[-1], 'invalid CPU interval')
        ids.update(range(limits[0], limits[-1] + 1))
    return ids


def memory_bytes(mib):
    require(isinstance(mib, int) and 1024 <= mib <= MAX_RAM_MIB, 'KVM RAM must be 1024..6144 MiB')
    return min(mib << 20, DRAM_BYTES)


def check_host(mask, smp, mib):
    require(platform.system() == 'Linux' and platform.machine() in ('aarch64', 'arm64'), 'Linux ARM64 required')
    require(os.access('/dev/kvm', os.R_OK | os.W_OK), 'KVM is not accessible')
    ids = cpuset(mask)
    require(ids <= os.sched_getaffinity(0), 'requested CPUs not all available to the process')
    require(1 <= smp <= min(8, len(ids)), 'need one allowed host CPU per vCPU, maximum 8')
    require(memory_bytes(mib) % os.sysconf('SC_PAGE_SIZE') == 0,
            'DRAM window not host-page aligned: try 4096 MiB')


def adapt_tree(tree, smp, edits):
    """KVM uses Aff0 for the first eight vCPUs. Keep original CPU properties/phandles and all SPI/PPI IDs."""
    cpus = tree.find('/cpus')
    require(1 <= smp <= 8 and len(cpus.children) == smp, 'missing or excess K706 CPU nodes')
    for cpu in cpus.children:
        old = cpu.cells('reg')
        require(old and len(old) == 2 and not old[0] and not (old[1] & 255) and
                cpu.name == f'cpu@{old[1]:x}' and (old[1] >> 8) < smp, 'unexpected original CPU address')
        index = old[1] >> 8
        cpu.name = f'cpu@{index:x}'
        cpu.set('reg', [0, index])
    psci = tree.find('/psci')
    require(psci.text('method') == 'smc', 'unexpected original PSCI method')
    psci.set('method', 'hvc')
    soc = tree.find('/soc')
    require(soc is not None, 'missing /soc')
    soc.set('dma-coherent', b'')
    edits.append('/cpus: KVM Aff0 = vCPU index; preserve CPU phandles, compatible and capacity')
    edits.append('/psci: smc -> hvc (KVM, no guest EL2/EL3); vendor SiP instructions unchanged')
    uart = tree.find('/soc/ap-apb/serial@70100000')
    require(uart is not None and tree.find(ENTROPY_UART) is None, 'unexpected original UARTs')
    node = tree.find('/soc/ap-apb').child(ENTROPY_UART.rsplit('/', 1)[1], create=True)
    for key, value in uart.props:
        if key not in ('phandle', 'dmas', 'dma-names'):
            node.set(key, value)
    node.set('reg', ENTROPY_UART_REG)
    node.set('interrupts', [0, ENTROPY_SPI, 4])
    node.set('status', 'okay')
    tree.find('/aliases').set(ENTROPY_ALIAS, ENTROPY_UART)
    adi = tree.find(ADI)
    require(adi is not None and adi.strings('compatible')[0] == 'sprd,sharkl5-adi' and not adi.has('hwlocks'),
            'unexpected original ADI node')
    adi.set('status', 'okay')
    for _, child in adi.walk():
        if child is not adi and child.has('compatible'):
            child.set('status', 'disabled')
    edits.append(f'{ENTROPY_UART}: TESTBENCH node added (KVM): a copy of serial@70100000 without DMA channels or '
                 f'phandle at 0x70e00000, GIC SPI {ENTROPY_SPI}, alias {ENTROPY_ALIAS}; QEMU entropy-bridge feeds it '
                 'host random bytes for k706-entropy (the original kernel has no hardware RNG driver)')
    edits.append(f'{ADI}: original ADI controller kept (KVM, -machine pmic-reset=on): the original kernel restarts '
                 'only through sprd_adi_restart_handler and the SC2730 PMIC watchdog; pmic@0 and its children stay '
                 'disabled (no PMIC model)')
    edits.append('/soc: dma-coherent (KVM): every bus master below /soc is a QEMU model that reads and writes guest '
                 'RAM through a cacheable host mapping, and the A76/A55 host has no FEAT_S2FWB, so a non-cacheable '
                 'guest DMA mapping can see stale lines (eMMC ADMA2 descriptors: no partition table, p1 '
                 '1797866483021437125). Kernel and drivers unchanged; they keep their mappings cacheable')


def validate_tree(blob, original, smp, mib):
    tree = fdt.Tree.parse(blob)
    before = fdt.Tree.parse(original)
    gic = tree.find(GIC)
    require(gic is not None and gic.text('compatible') == 'arm,gic-v3' and gic.cells('reg') == GIC_REG
            and gic.cells('#redistributor-regions') == [1] and gic.cells('redistributor-stride') == [0, 0x20000]
            and gic.cells('interrupts') == [1, 9, 4] and gic.cells('#interrupt-cells') == [3]
            and gic.has('interrupt-controller') and gic.has('phandle') and gic.text('status') != 'disabled'
            and tree.root.cells('interrupt-parent') == gic.cells('phandle')
            and gic.props == before.find(GIC).props, 'GICv3 contract differs from the original')
    timer = tree.find('/timer')
    require(timer.cells('interrupts') == TIMER_PPI and not timer.has('clock-frequency') and
            timer.text('status') != 'disabled', 'architectural timer must use CNTFRQ and original PPIs')
    require(tree.find('/pmu').text('status') == 'disabled', 'DT PMU must be disabled')
    require(tree.find('/soc').has('dma-coherent') and not before.find('/soc').has('dma-coherent'),
            'KVM DMA masters below /soc must be dma-coherent')
    entropy = tree.find(ENTROPY_UART)
    require(before.find(ENTROPY_UART) is None and entropy is not None and entropy.cells('reg') == ENTROPY_UART_REG
            and entropy.cells('interrupts') == [0, ENTROPY_SPI, 4] and entropy.text('status') == 'okay'
            and not entropy.has('phandle') and not entropy.has('dmas')
            and entropy.get('compatible') == before.find('/soc/ap-apb/serial@70100000').get('compatible')
            and tree.find('/aliases').text(ENTROPY_ALIAS) == ENTROPY_UART, 'entropy UART contract')
    adi, original_adi = tree.find(ADI), before.find(ADI)
    require(adi.text('status') == 'okay' and all(adi.get(k) == original_adi.get(k) for k in ('compatible', 'reg'))
            and not adi.has('hwlocks')
            and all(child.text('status') == 'disabled' for _, child in adi.walk() if child is not adi
                    and child.has('compatible')), 'ADI contract: controller kept, PMIC disabled')
    psci = tree.find('/psci')
    require(psci.text('method') == 'hvc' and psci.get('compatible') == before.find('/psci').get('compatible')
            and psci.text('status') != 'disabled', 'expected KVM PSCI via HVC')
    cpus = tree.find('/cpus')
    require(cpus.cells('#address-cells') == [2] and 1 <= smp <= 8 and len(cpus.children) == smp,
            'unexpected CPU topology')
    for i in range(smp):
        cpu = tree.find(f'/cpus/cpu@{i:x}')
        old = before.find(f'/cpus/cpu@{i << 8:x}')
        require(cpu is not None and cpu.cells('reg') == [0, i] and cpu.text('enable-method') == 'psci'
                and cpu.text('status') != 'disabled' and not cpu.has('cpu-idle-states')
                and all(cpu.get(prop) == old.get(prop) for prop in ('phandle', 'compatible', 'capacity-dmips-mhz')),
                f'MPIDR or identity mismatch for vCPU {i}')
    size = memory_bytes(mib)
    require(tree.find('/memory').cells('reg') == [0, 0x80000000, size >> 32, size & 0xffffffff],
            'DRAM window mismatch')
    for path, node in tree.root.walk():
        if path.startswith('/soc/') and node.has('interrupts') and node.text('status') != 'disabled':
            if path == '/soc/ap-apb/serial@70f00000':
                require(node.cells('interrupts') == [0, 9, 4], 'unexpected touch IRQ')
            elif path == ENTROPY_UART:
                require(node.cells('interrupts') == [0, ENTROPY_SPI, 4], 'unexpected entropy IRQ')
            else:
                old = before.find(path)
                require(old and old.get('interrupts') == node.get('interrupts'), f'unexpected IRQ change: {path}')
    users = [path for path, node in tree.root.walk() if node.has('interrupts') and node.text('status') != 'disabled'
             and node.cells('interrupts')[:2] == [0, ENTROPY_SPI]]
    require(users == [ENTROPY_UART], f'GIC SPI {ENTROPY_SPI} must belong to the entropy UART only')
    return {'profile': PROFILE, 'gic_version': 3, 'psci': 'hvc', 'pmu': False, 'dma_coherent': '/soc',
            'entropy_uart': ENTROPY_UART, 'restart': ADI,
            'mpidr': list(range(smp)), 'memory_bytes': size, 'counter': 'CNTFRQ_EL0 (measure on guest)'}


def check_paused(vm, smp, mask, affinity=getattr(os, 'sched_getaffinity', None)):
    """No KVM_RUN here: this is configuration evidence, not CPU execution evidence."""
    require(vm.request('query-kvm').get('enabled') is True, 'KVM not active')
    require(not vm.request('query-status')['running'], 'unexpected vCPU execution before checks')
    require('kvm-arm-gicv3' in vm.hmp('info qom-tree'), 'in-kernel VGICv3 missing')
    observed = []
    for record in vm.request('query-cpus-fast'):
        path = record['qom-path']
        tid = record['thread-id']
        index = record['cpu-index']
        allowed = affinity(tid)
        mpidr = vm.request('qom-get', path=path, property='mp-affinity')
        pmu = vm.request('qom-get', path=path, property='pmu')
        require(mpidr == index and pmu is False, f'wrong MPIDR/PMU state on vCPU {index}')
        require(allowed == cpuset(mask), f'vCPU {index} outside requested taskset mask')
        observed.append({'index': index, 'mpidr': mpidr, 'tid': tid, 'host_cpus': sorted(allowed), 'pmu': pmu})
    require(sorted(row['index'] for row in observed) == list(range(smp)), 'unexpected vCPU count')
    return {'accelerator': 'kvm', 'irqchip': 'kvm-arm-gicv3', 'paused': True, 'cpus': observed}


# Pin the private export by digest rather than shipping it. A different disk
# export must be reviewed before it can be used with the timing transformations.
MANIFEST_SHA256 = 'b43536d2e812b89a5f553860d94bc0fec75b582064099558eee38dbfbb6a443a'
METADATA_SHA256 = '0052ba1d4b850222a5260a32d7040e25892fb2b414448ddea3311974349a2eab'


def file_hash(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def verify_bundle(root, *, full=True):
    """Require exactly the approved disk, no snapshots. emmc.load_state also hashes every portable layer."""
    root = Path(root).resolve()
    manifest = root / 'k706-bundle.json'
    require(file_hash(manifest) == MANIFEST_SHA256, 'unexpected bundle manifest')
    data = json.loads(manifest.read_bytes())
    require(data['state'] == STATE and data['configuration'] == 'A10_EMU' and not data.get('demo')
            and tuple(data['adaptations']) == ADAPTATIONS and data['boot_files'] == BOOT,
            'not the approved A10_EMU disk-only bundle')
    local = root / 'Local'

    def owned(rel):
        path = local / rel
        require(path.resolve() == path and path.resolve().is_relative_to(local) and path.is_file(),
                f'non-local or missing bundle input: {rel}')
        return path

    layers = data['layers']
    stamps = {}
    for i, layer in enumerate(layers):
        path = owned(layer['relpath'])
        require(path.stat().st_size == layer['bytes'], f'{path.name}: size mismatch')
        if full:
            require(file_hash(path) == layer['bundle_sha256'], f'{path.name}: SHA-256 mismatch')
        with path.open('rb') as stream:
            head = stream.read(72)
            require(head[:4] == b'QFI\xfb' and not struct.unpack_from('>I', head, 60)[0],
                    'not qcow2 or includes internal snapshots')
            at, count = struct.unpack_from('>QI', head, 8)
            require(count <= 1023 and bool(at) == bool(count), 'invalid backing field')
            stream.seek(at)
            backing = stream.read(count).decode('utf-8')
        if i + 1 == len(layers):
            require(not backing, 'unlisted backing below base')
        else:
            require(backing and not Path(backing).is_absolute() and '\\' not in backing
                    and (path.parent / backing).resolve() == owned(layers[i + 1]['relpath']),
                    f'{path.name}: backing outside approved chain')
            stamp = Path(layer['relpath']).with_suffix('.json').as_posix()
            stamps[stamp] = file_hash(owned(stamp))
    require(hashlib.sha256(json.dumps(stamps, sort_keys=True).encode()).hexdigest() == METADATA_SHA256,
            'unexpected layer or state metadata')
    for rel, digest in data['gpt_sectors'].items():  # includes the original QF05 archive
        require(file_hash(owned(rel)) == digest, f'{rel}: hash mismatch')
    for name, digest in data['guest_programs'].items():
        require(file_hash(owned('k706-qemu/guest/' + name)) == digest, f'{name}: hash mismatch')
    with zipfile.ZipFile(owned('Firmware.zip')) as archive:
        for name, digest in BOOT.items():
            require(hashlib.sha256(archive.read(name)).hexdigest() == digest, f'{name}: SHA-256 mismatch')
    return {'state': STATE, 'layers': len(layers), 'disk_file_bytes': sum(item['bytes'] for item in layers),
            'manifest': MANIFEST_SHA256, 'hashed_all_layers': full, 'snapshots': 0}


def inherited_policy(state):
    require(state['configuration'] == 'A10_EMU' and state['graphics'] == 'swiftshader' and
            state['userdata'] == 'ext4-silent', 'incompatible persistent state')
    source = state['source']
    if state['name'] == STATE:
        require(source['settings'] == {'watchdog_multiplier': 20, 'permctrl_multiplier': 20},
                'unexpected input TCG policy')
        return source['settings']
    require(source.get('profile_variant') == PROFILE and source.get('kvm_timing', {}).get('verified'),
            'only the approved export or a verified KVM disk may be reused')
    return source['kvm_timing']['settings']
