"""Isolated carOS 1.39 VM for the K706/CM3588 bench. Use Scripts/caros.sh.

No radio identity, hardware pass-through, external network or RAM snapshot.
Only the private carOS data layer is writable. This is not the A10 watch path.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import zipfile

from Emulation import adaptations as a, datafs, emmc, kvm_gicv3 as kvm, stock
from Emulation.stock import fdt

if __package__:
    from . import caros_build as build
else:
    import caros_build as build

ARCHIVE, HARDWARE, OUTPUT = build.ARCHIVE, build.HARDWARE, build.OUTPUT
ROOT, STORE, require = build.ROOT, build.STORE, build.require
USER = STORE / 'user.qcow2'
PID = STORE / 'session.pid'
SCREEN = STORE / 'console.log'
STOP = STORE / 'stop'
RUNTIME = STORE / 'session.json'
CHAIN = ('boot', 'dtbo', 'recovery', 'socko', 'odmko', 'vbmeta_system', 'vbmeta_vendor',
         'l_modem', 'l_ldsp', 'l_gdsp', 'pm_sys', 'l_agdsp', 'l_cdsp')


def gpt_metadata(disk, name):
    start, end = next((s, e) for s, e, label in emmc.layout()[1] if label == name)
    pos = 2 * emmc.BOOT_PART + start * 512
    room = (end - start + 1) * 512
    block = disk.read(pos, 256)
    if block[:4] != b'AVB0':
        footer = disk.read(pos + (end - start + 1) * 512 - 64, 64)
        if footer[:4] != b'AVBf':
            raise ValueError(name + ' footer')
        offset, size = struct.unpack_from('>QQ', footer, 20)
        require(0 < size <= 1024 * 1024 and offset + size <= room - 64, 'footer bounds')
        room = size
        pos += offset
        block = disk.read(pos, 256)
    if block[:4] != b'AVB0':
        raise ValueError(name + ' magic')
    size = 256 + sum(struct.unpack_from('>QQ', block, 12))
    if size > min(room, 1 << 20):
        raise ValueError(name + ' length')
    return disk.read(pos, size)


def chain_names(meta):
    auth_size = struct.unpack_from('>Q', meta, 12)[0]
    offset, size = struct.unpack_from('>QQ', meta, 96)
    index = 256 + auth_size + offset
    end = index + size
    require(end <= len(meta), 'vbmeta descriptors outside metadata')
    names = []
    while index < end:
        tag, body = struct.unpack_from('>QQ', meta, index)
        require(index + body + 16 <= end, 'vbmeta descriptor length')
        if tag == 4:
            n = struct.unpack_from('>I', meta, index + 20)[0]
            require(n and 76 + n <= body, 'chain name length')
            names.append(meta[index + 92:index + 92 + n].decode('ascii'))
        index += body + 16
    return names


def measurement(disk_path):
    """Use the AVB metadata actually stored on the eMMC in chain order, including footer images."""
    with contextlib.closing(datafs.Qcow2(disk_path)) as disk:
        top = gpt_metadata(disk, 'vbmeta')
        require(tuple(chain_names(top)) == CHAIN, 'unexpected K706 partition chain')
        data = top + b''.join(gpt_metadata(disk, name) for name in CHAIN)
    return str(len(data)), hashlib.sha256(data).hexdigest()


def boot_tree(tree, disk_path):
    # The old size/digest were recorded from the carrier bootloader, not from the new OTA.
    # Validate that reference first. Do not change any verification policy or signed bytes.
    old = measurement(emmc.STORE / 'stock-userdata-ext4-silent.qcow2')
    new = measurement(disk_path)
    require(new == measurement(build.BASE), 'unexpected boot metadata in the VM disk')
    dt = fdt.Tree.parse(tree)
    chosen = dt.find('/chosen')
    args = chosen.text('bootargs').split()
    if 'androidboot.vbmeta.hash_alg=sha256' not in args:
        raise ValueError('unexpected boot measurement type')
    for name, before, after in zip(('size', 'digest'), old, new):
        prefix = 'androidboot.vbmeta.' + name + '='
        index = args.index(prefix + before)
        args[index] = prefix + after
    chosen.set('bootargs', ' '.join(args))
    return dt.serialize()


def boot_files(carrier):
    with zipfile.ZipFile(ARCHIVE) as package:
        boot = package.read('boot.img')
    require(boot[:8] == b'ANDROID!', 'boot magic')
    kernel_size, _, ramdisk_size = struct.unpack_from('<III', boot, 8)
    page, version = struct.unpack_from('<II', boot, 36)
    require((page, version) == (2048, 2), 'boot layout')
    kernel = boot[page:page + kernel_size]
    pos = page + (kernel_size + page - 1) // page * page
    rd = boot[pos:pos + ramdisk_size]
    require(a.sha256(kernel) == '8e0d41973162946053384dcac3ba31980542c3df467acc611b265b35f1660258', 'kernel')
    require(a.sha256(rd) == '3ce187bfbc24d987cec9b5d465c44d36c6a218f9e4b5b9fefa03c0aa70916c42', 'ramdisk')
    rd, _ = a.ramdisk_with_sockbuf(rd, portable=True)
    rd, _ = kvm.ramdisk_with_entropy(rd, *a.guest.portable_program(kvm.ENTROPY_PROGRAM))
    original = stock.load_runtime_dtb()
    args = (kvm.ENTROPY_BOOTARG, *kvm.ddr_bootargs(kvm.RAM_MIB))
    tree, _ = stock.derive_k706_dtb(original, kvm.memory_bytes(kvm.RAM_MIB), kvm.SMP, len(rd), 'dpu',
                                   extra_args=args, touch_bridge=False, kvm=True)
    tree = boot_tree(tree, carrier)
    dt = stock.fdt.Tree.parse(tree)
    require(dt.find(stock.K706_TOUCH_UART) is None, 'UART/USB conflict')
    require(dt.root.cells('#address-cells') == [2] and dt.root.cells('#size-cells') == [2], 'root cell counts')
    for path, node in dt.root.walk():
        if node.has('interrupts') and node.text('status') != 'disabled':
            require(node.cells('interrupts')[:2] != [0, 9], 'USB IRQ conflict: ' + path)
    usb = dt.root.child('usb@70f00000', create=True)
    usb.set('compatible', 'generic-ohci')
    usb.set('reg', [0, 0x70F00000, 0, 0x1000])
    usb.set('interrupts', [0, 9, 4])
    usb.set('dma-coherent', b'')
    usb.set('status', 'okay')
    tree = dt.serialize()
    kvm.validate_tree(tree, original, kvm.SMP, kvm.RAM_MIB)
    return {'Image': kernel, 'rd.gz': rd, 'board.dtb': tree}


def qemu_args(link, tap):
    stock.K706_QEMU = OUTPUT
    cfg = SimpleNamespace(profile='k706', kvm3=True, accel='kvm', icount=False, cpu=kvm.CPU,
                          smp=kvm.SMP, mem=kvm.RAM_MIB, guest_reset='stop', el3=False,
                          display='dpu', touch_bridge=False, dpu_refresh_hz=kvm.DPU_HZ,
                          host_cpus=kvm.MASK, overlay=USER, relay=link, console_tap=tap,
                          vnc='127.0.0.1:0')
    argv = stock.StockRun.argv(cfg)
    return argv + ['-device', 'usb-tablet,port=1', '-device', 'usb-kbd,port=2']


# Fixed probes on the supplied userdebug build's own console. Nothing from
# the user or the guest is evaluated on the host. Keep only health markers.
FIND_HOME = (
    'H=0; if [ "$(getprop sys.boot_completed)" = 1 ]; then '
    'dumpsys window | grep -q "mCurrentFocus=.*dev.breitzke.id8launcher/" && H=1; fi; '
)
PING = ('echo; echo CAROS_""HEALTH ${H:-0} B$(getprop sys.boot_completed) '
        'S$(pidof -s system_server) D$(pidof -s surfaceflinger)')
HEALTH = re.compile(rb'^CAROS_HEALTH ([01]) B([01]?) S([0-9]*) D([0-9]*)\r?$')


class Monitor(threading.Thread):
    """Read ttyS1 markers and ask the Android guest to shut down cleanly."""

    def __init__(self):
        super().__init__(daemon=True)
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.listener.settimeout(0.5)
        self.endpoint = 'tcp:127.0.0.1:%d' % self.listener.getsockname()[1]
        self.stop_requested = threading.Event()
        self.finish = threading.Event()
        self.health = {'android': False, 'id8_seen': False, 'restarts': 0, 'avb': False, 'hid': False}
        self.sent_shutdown = False
        self.error = None

    def observe(self, line):
        if b'Returning avb_handle with status: Success' in line:
            self.health['avb'] = True
        if b'input: QEMU QEMU USB Tablet' in line:
            self.health['hid'] = True
        match = HEALTH.fullmatch(line)
        if not match:
            return
        home, boot, system, display = match.groups()
        previous = self.health.get('system_pid')
        if system and previous and int(system) != previous:
            self.health['restarts'] += 1
            self.health['id8_seen'] = False
        if system:
            self.health['system_pid'] = int(system)
        self.health['android'] = bool(boot == b'1' and system and display)
        if self.health['android'] and home == b'1' and (not previous or int(system) == previous):
            self.health['id8_seen'] = True
        self.health['sample_at'] = int(time.time())

    @staticmethod
    def send(link, command):
        # The physical UART model has a finite RX FIFO.
        for ch in ('\n' + command + '\n').encode('ascii'):
            link.sendall(bytes([ch]))
            time.sleep(0.002)

    def run(self):
        try:
            with self.listener:
                while not self.finish.is_set():
                    try:
                        connection, address = self.listener.accept()
                    except socket.timeout:
                        continue
                    with connection:
                        if address[0] != '127.0.0.1':
                            continue
                        self.listen(connection)
                        break
        except OSError as err:
            self.error = str(err)

    def listen(self, link):
        link.settimeout(0.25)
        pending = b''
        next_probe = None
        quiet = False
        while not self.finish.is_set():
            try:
                data = link.recv(65536)
                if not data:
                    break
                pending += data
                if next_probe is None and b'console:/' in pending:
                    next_probe = time.monotonic() + 1.0
                rows = pending.split(b'\n')
                pending = rows.pop()[-8192:]
                for row in rows:
                    self.observe(row)
            except socket.timeout:
                pass
            if next_probe is None or self.sent_shutdown:
                continue
            if self.stop_requested.is_set():
                self.send(link, 'sync; reboot -p')
                self.sent_shutdown = True
            elif time.monotonic() >= next_probe:
                ready = self.health['id8_seen']
                prefix = '' if quiet else 'dmesg -n 5; '
                self.send(link, prefix + ('' if ready else FIND_HOME) + PING)
                quiet = True
                next_probe = time.monotonic() + (15 if ready else 5)


def status(data):
    temp = RUNTIME.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(RUNTIME)


def check_ready(create=False):
    kvm.check_host(kvm.MASK, kvm.SMP, kvm.RAM_MIB)
    build.verify_install()
    if create and not USER.exists():
        build.make_layer(USER, HARDWARE)
    if USER.exists():
        build.validate_layer(USER, HARDWARE)
    files = boot_files(USER if USER.exists() else HARDWARE)
    if not create:
        print('carOS: dischi e dati di avvio verificati.')
    return files


def run():
    stop_event = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop_event.set())
    STOP.unlink(missing_ok=True)
    SCREEN.write_text('carOS 1.39 / Android 16\n')
    status({'phase': 'verifica'})
    PID.write_text(f'{os.getpid()}\n')
    try:
        files = check_ready(create=True)
        if STOP.exists() or stop_event.is_set():
            return
        with tempfile.TemporaryDirectory(dir=STORE) as work:
            folder = Path(work)
            for name, data in files.items():
                (folder / name).write_bytes(data)
            print('carOS: avvio a freddo in KVM.', flush=True)
            session(folder, stop_event)
        build.validate_layer(USER, HARDWARE)
    finally:
        PID.unlink(missing_ok=True)
        STOP.unlink(missing_ok=True)


def session(folder, stop_event):
    from Emulation.mcu_link import McuRelay
    link, tap = McuRelay(), Monitor()
    tap.start()
    link.start()
    vm = None
    summary = {'phase': 'avvio'}
    try:
        vm = stock.Qmp(qemu_args(link, tap), folder)
        vm.receive()
        vm.request('qmp_capabilities')
        kvm.check_paused(vm, kvm.SMP, kvm.MASK)
        vm.request('cont')
        started = time.monotonic()
        shutdown = None
        last = None
        while True:
            now = time.monotonic()
            state = vm.request('query-status')['status']
            vm.messages.clear()
            # Manual sessions can outlive any of the scripted tests. Bound the relay history.
            if len(link.log) > 4096:
                del link.log[:-1024]
            if state != 'running':
                summary['end'] = state
                break
            if shutdown is None and (stop_event.is_set() or STOP.exists()):
                shutdown = now
                tap.stop_requested.set()
            if shutdown is not None and now - shutdown > 50:
                summary['end'] = 'shutdown-timeout'
                break
            health = tap.health.copy()
            if health.get('sample_at', 0) < time.time() - 45:
                health['android'] = False
            phase = 'Android attivo' if health['android'] else 'in avvio'
            if shutdown is not None:
                phase = 'arresto in corso'
            elapsed = int(now - started)
            summary.update(health, phase=phase, qemu=vm.proc.pid, seconds=elapsed)
            if health['android']:
                summary.setdefault('android_s', elapsed)
            if health['id8_seen']:
                summary.setdefault('launcher_s', elapsed)
            current = (phase, health['id8_seen'], health['restarts'])
            if current != last:
                with SCREEN.open('a') as output:
                    line = f'[{elapsed:6d}.00] carOS: {phase}, ID8={int(current[1])}, restart={current[2]}'
                    print(line, file=output)
                last = current
            status(summary)
            time.sleep(1)
    finally:
        tap.finish.set()
        if vm:
            vm.close()
        tap.join(timeout=3)
        link.stop()
        summary.update(phase='spento', poweroff_requested=tap.sent_shutdown)
        status(summary)
        print('carOS:', summary.get('end', 'sessione terminata'), flush=True)


def show_status():
    info = json.loads(RUNTIME.read_text())
    if not PID.exists():
        print('carOS: spento')
        return
    print(f"carOS: {info['phase']} ({info.get('seconds', 0)} s)")
    if 'android_s' in info:
        print('Android avviato a', info['android_s'], 's')
    if 'launcher_s' in info:
        print('ID8 rilevato a', info['launcher_s'], 's')
    if info.get('restarts'):
        print('Riavvii del framework:', info['restarts'])


if __name__ == '__main__':
    os.umask(0o077)
    actions = {'prepare': build.prepare, 'run': run, 'status': show_status, 'check': check_ready}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        raise SystemExit('Use Scripts/caros.sh')
    actions[sys.argv[1]]()
