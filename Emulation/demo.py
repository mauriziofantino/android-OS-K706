"""K706 NEXT interactive demo: resume a saved A10_EMU snapshot in a QEMU window (testbench, NOT the product).

A demo snapshot is made by a boot run (Emulation/stock.py --demo-snapshot NAME --save-state STATE) once
Android shows the QF launcher: the guest is stopped, QEMU's own migration stream of its RAM and device
state is kept in Local/k706-qemu/demo/NAME/ram.vmstate, the boot files next to it, and the disk becomes
the read-only device state STATE. A session resumes exactly that moment in a few tens of seconds instead
of the hour a boot takes under TCG:

    demo.py start [NAME]      verify the snapshot, start the original QF05 MCU firmware (Unicorn) and QEMU
                              with an SDL window of 1280x720 (the 720x1280 panel turned to landscape), load
                              the snapshot and resume; returns when the demo is usable, with the times
    demo.py stop              close the session (as closing the window does)
    demo.py restore [NAME]    stop, then start again from the snapshot: whatever the session changed is gone
    demo.py status            state of the session
    demo.py list              snapshots available
    demo.py screenshot PNG    console picture of the running session
    demo.py tap X Y           click at display pixel X,Y (1280x720) through the touch bridge, as the mouse does
    demo.py key NAME          press and release a key (QEMU key name: esc, f1, f2, pgup, pgdn, ...)
    demo.py console "CMD"     type CMD into the console shell (ttyS1) and print what comes back

Every session writes to a fresh copy-on-write overlay above the state (Local/k706-qemu/demo/session); the
snapshot itself is never modified, so restore always returns to the same picture. What the demo is: the
original Android 10 and Linux 4.14.133 binaries with the documented A10_EMU adaptations (gralloc-linear,
quiet-services, watchdog-scale, init-sockbuf, touch-bridge) on the K706 QEMU machine with SwiftShader
rendering; see Documentation/A10_EMU.md. The mouse reaches Android through the testbench touch bridge
(right button = Back; Esc = Back, F1 = Home, F2 = recent apps, PageUp/PageDown = volume), not through the
original touch controller. The MCU firmware restarts with each session (its state is not part of the
snapshot), as after an MCU reset.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from Emulation import emmc, vmstate_file  # noqa: E402
from Emulation.stock import DEMO, K706_DTB, K706_INITRD, K706_KERNEL, K706_QEMU, sha256  # noqa: E402

SESSION = DEMO / 'session'
SESSION_FILE = SESSION / 'session.json'
WINDOW_TITLE = 'ROCO K706 NEXT demo - A10_EMU testbench - original Android 10 - not the product'
DISPLAY = (1280, 720)
READY_TIMEOUT = 1200


def require(condition, message):
    if not condition:
        raise SystemExit(f'demo: {message}')


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


# ---------------------------------------------------------------- helpers
def alive(pid):
    """True while process `pid` runs (no signal is sent)."""
    if not pid:
        return False
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return code.value == 259                                    # STILL_ACTIVE


def free_ports(count):
    probes = []
    for _ in range(count):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        probes.append(probe)
    ports = [probe.getsockname()[1] for probe in probes]
    for probe in probes:
        probe.close()
    return ports


class Qmp:
    """Minimal QMP client over loopback TCP; asynchronous events are skipped."""

    def __init__(self, port, timeout=60):
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.link = socket.create_connection(('127.0.0.1', port), timeout=timeout)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        self.stream = self.link.makefile('rw', encoding='utf-8', newline='\n')
        self.stream.readline()
        self.execute('qmp_capabilities')

    def execute(self, command, **arguments):
        message = {'execute': command}
        if arguments:
            message['arguments'] = arguments
        self.stream.write(json.dumps(message) + '\n')
        self.stream.flush()
        while True:
            line = self.stream.readline()
            if not line:
                raise RuntimeError(f'QMP closed after {command}')
            reply = json.loads(line)
            if 'return' in reply:
                return reply['return']
            if 'error' in reply:
                raise RuntimeError(f"QMP {command}: {reply['error']}")

    def close(self):
        try:
            self.stream.close()
            self.link.close()
        except OSError:
            pass


def read_session():
    if not SESSION_FILE.is_file():
        return {}
    try:
        return json.loads(SESSION_FILE.read_text(encoding='utf-8'))
    except ValueError:
        return {}


def write_session(state):
    SESSION.mkdir(parents=True, exist_ok=True)
    partial = SESSION_FILE.with_suffix('.partial')
    partial.write_text(json.dumps(state, indent=1) + '\n', encoding='utf-8')
    partial.replace(SESSION_FILE)


def snapshots():
    found = []
    for path in sorted(DEMO.glob('*/demo.json')):
        try:
            found.append(json.loads(path.read_text(encoding='utf-8')))
        except ValueError:
            continue
    return found


def descriptor(name):
    items = [item for item in snapshots() if item.get('valid')]
    require(items, f'no demo snapshot in {DEMO}; make one with Emulation/stock.py --demo-snapshot')
    if not name:
        return sorted(items, key=lambda item: item['utc'])[-1]
    match = [item for item in items if item['name'] == name]
    require(match, f'demo snapshot {name} not found or not valid; available: {[i["name"] for i in items]}')
    return match[0]


def write_png(path, width, height, rgb):
    """RGB bytes as a PNG file (standard library only)."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b''.join(b'\0' + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))


# ---------------------------------------------------------------- the session process
def qemu_binary(item, allow_other=False):
    """The QEMU that made the snapshot: its recorded path, else the staged one, either with the same SHA-256."""
    for candidate in (Path(item['qemu']['path']), K706_QEMU):
        if candidate.is_file() and sha256(candidate.read_bytes()) == item['qemu']['sha256']:
            return candidate
    require(allow_other, 'no QEMU binary with the SHA-256 that made the snapshot (--allow-other-qemu to try '
                         'the staged one anyway)')
    return K706_QEMU


def qemu_argv(item, ports, overlay, relay_endpoint, headless, exe):
    machine = item['machine']
    folder = DEMO / item['name']
    accel = 'tcg,thread=multi' if machine['mttcg'] else 'tcg,thread=single'
    argv = [str(exe), '-name', WINDOW_TITLE,
            '-machine', 'k706,touch-bridge=on' if machine['touch_bridge'] else 'k706',
            '-cpu', machine['cpu'], '-smp', str(machine['smp']), '-m', str(machine['mem_mib']), '-accel', accel,
            '-display', 'none' if headless else 'sdl',
            '-global', 'sprd-dpu-r4p0.console-rotation=90', '-global', 'sprd-dpu-r4p0.lazy-redraw=on',
            '-no-reboot', '-no-shutdown', '-nodefaults', '-nic', 'none', '-monitor', 'none', '-S',
            '-qmp', f'tcp:127.0.0.1:{ports["qmp"]},server=on,wait=off',
            '-incoming', f'tcp:127.0.0.1:{ports["incoming"]}',
            '-bios', str(folder / 'vsm.bin')]
    if machine['display'] == 'dpu':
        argv += ['-global', 'sprd-dpu-r4p0.boot-running=on']
    if machine.get('dpu_refresh_hz'):                    # the demo resumes with the VSYNC rate it was saved with
        argv += ['-global', f"sprd-dpu-r4p0.refresh-hz={machine['dpu_refresh_hz']}"]
    argv += ['-device', f'loader,file={folder / "Image"},addr={K706_KERNEL:#x},force-raw=on',
             '-device', f'loader,file={folder / "rd.gz"},addr={K706_INITRD:#x},force-raw=on',
             '-device', f'loader,file={folder / "board.dtb"},addr={K706_DTB:#x},force-raw=on',
             '-drive', f'if=sd,index=0,format=qcow2,file={overlay}',
             '-serial', relay_endpoint or 'null',
             '-serial', f'tcp:127.0.0.1:{ports["console"]},server=on,wait=off',
             '-serial', f'file:{SESSION / "vsm.log"}']
    return argv


def serve(name, headless=False, allow_other_qemu=False):
    """Long-lived session process: verifies, starts the MCU firmware and QEMU, resumes, supervises."""
    timings, started = {}, time.monotonic()
    state = {'phase': 'verifying', 'pid': os.getpid(), 'started_utc': now(), 'headless': headless}
    write_session(state)
    relay = None
    try:
        item = descriptor(name)
        folder = DEMO / item['name']
        state.update(name=item['name'], configuration=item['configuration'], adaptations=item['adaptations'])
        for file_name, digest in item['boot_files'].items():
            require(sha256((folder / file_name).read_bytes()) == digest, f'{file_name} changed since the snapshot')
        exe = qemu_binary(item, allow_other_qemu)
        SESSION.mkdir(parents=True, exist_ok=True)
        overlay, _ = emmc.state_overlay(SESSION / 'session.qcow2', item['disk_state'])
        ram = folder / 'ram.vmstate'
        require(vmstate_file.file_sha256(ram) == item['ram_state']['sha256'], 'ram.vmstate changed since the snapshot')
        timings['verify_s'] = round(time.monotonic() - started, 1)
        endpoint = None
        if item['machine']['mcu'] == 'firmware':
            state['phase'] = 'mcu-boot'
            write_session(state)
            mark = time.monotonic()
            from Emulation.mcu_link import McuRelay
            relay = McuRelay()
            relay.start()
            endpoint = relay.endpoint
            timings['mcu_boot_s'] = round(time.monotonic() - mark, 1)
        ports = dict(zip(('qmp', 'incoming', 'console'), free_ports(3)))
        argv = qemu_argv(item, ports, overlay, endpoint, headless, exe)
        state.update(phase='loading', ports=ports, argv=argv)
        write_session(state)
        mark = time.monotonic()
        log = open(SESSION / 'qemu.log', 'w', encoding='utf-8')
        child = subprocess.Popen(argv, cwd=SESSION, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        state['qemu_pid'] = child.pid
        write_session(state)
        qmp = Qmp(ports['qmp'])
        loaded = vmstate_file.load(ram, ports['incoming'], timeout=120)
        status = None
        while time.monotonic() < mark + 900:
            status = qmp.execute('query-migrate').get('status')
            if status in ('completed', 'failed', 'cancelled'):
                break
            time.sleep(0.2)
        require(status == 'completed', f'loading the snapshot ended with {status}')
        timings['load_s'] = round(time.monotonic() - mark, 1)
        qmp.execute('cont')
        qmp.close()
        timings['ready_s'] = round(time.monotonic() - started, 1)
        state.update(phase='running', timings=timings, loaded=loaded, running_utc=now())
        write_session(state)
        code = child.wait()
        log.close()
        state.update(phase='stopped', exit_code=code, stopped_utc=now())
    except BaseException as exc:                       # the reason reaches `start` through the session file
        state.update(phase='failed', error=str(exc) or repr(exc))
    finally:
        if relay is not None:
            summary = relay.stop()
            summary['log'] = summary['log'][:200]
            state['mcu'] = summary
        state['timings'] = timings
        write_session(state)


# ---------------------------------------------------------------- commands
def running_session():
    state = read_session()
    return state if state.get('phase') in ('verifying', 'mcu-boot', 'loading', 'running') and \
        alive(state.get('pid')) else None


def start(name=None, headless=False, allow_other_qemu=False):
    require(not running_session(), 'a demo session is already running: use stop or restore')
    descriptor(name)                                    # fail early on an unknown snapshot
    SESSION.mkdir(parents=True, exist_ok=True)
    write_session({'phase': 'spawning', 'started_utc': now()})
    argv = [sys.executable, '-B', str(Path(__file__).resolve()), 'serve', name or '']
    if headless:
        argv.append('--headless')
    if allow_other_qemu:
        argv.append('--allow-other-qemu')
    flags = 0
    if os.name == 'nt':
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    began = time.monotonic()
    with open(SESSION / 'serve.log', 'w', encoding='utf-8') as out:
        subprocess.Popen(argv, cwd=BASE, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=flags)
    while time.monotonic() < began + READY_TIMEOUT:
        state = read_session()
        if state.get('phase') == 'running':
            print(json.dumps({'demo': state['name'], 'ready_seconds': round(time.monotonic() - began, 1),
                              'timings': state.get('timings'), 'console_port': state['ports']['console']},
                             indent=1))
            return 0
        if state.get('phase') in ('failed', 'stopped'):
            print(json.dumps({'demo': state.get('name'), 'phase': state['phase'], 'error': state.get('error')},
                             indent=1))
            return 1
        time.sleep(0.5)
    print('demo: the session did not become ready in time; see', SESSION / 'serve.log')
    return 1


def stop(timeout=60):
    state = read_session()
    if not running_session():
        print('demo: no session is running')
        return 0
    try:
        qmp = Qmp(state['ports']['qmp'], timeout=10)
        qmp.execute('quit')
        qmp.close()
    except (OSError, RuntimeError, KeyError):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and alive(state.get('pid')):
        time.sleep(0.5)
    if alive(state.get('qemu_pid')):
        subprocess.run(['taskkill', '/PID', str(state['qemu_pid']), '/T', '/F'], capture_output=True)
    print(json.dumps({'stopped': state.get('name'), 'phase': read_session().get('phase')}, indent=1))
    return 0


def status():
    state = read_session()
    state['alive'] = alive(state.get('pid'))
    if state.get('phase') == 'running' and state['alive']:
        try:
            qmp = Qmp(state['ports']['qmp'], timeout=5)
            state['vm'] = qmp.execute('query-status')
            qmp.close()
        except (OSError, RuntimeError):
            state['vm'] = 'unreachable'
    state.pop('argv', None)
    print(json.dumps(state, indent=1))
    return 0


def control():
    state = running_session()
    require(state and state.get('phase') == 'running', 'no running demo session')
    return state, Qmp(state['ports']['qmp'], timeout=10)


def screenshot(path):
    state, qmp = control()
    target = SESSION / 'screen.ppm'
    qmp.execute('screendump', filename=str(target))
    qmp.close()
    data = target.read_bytes()
    header = data.split(b'\n', 3)
    width, height = (int(v) for v in header[1].split())
    write_png(path, width, height, header[3][:width * height * 3])
    print(json.dumps({'png': str(path), 'size': [width, height]}))
    return 0


def tap(x, y, hold=0.08):
    state, qmp = control()
    ax, ay = round(x * 32767 / (DISPLAY[0] - 1)), round(y * 32767 / (DISPLAY[1] - 1))
    qmp.execute('input-send-event', events=[{'type': 'abs', 'data': {'axis': 'x', 'value': ax}},
                                            {'type': 'abs', 'data': {'axis': 'y', 'value': ay}}])
    qmp.execute('input-send-event', events=[{'type': 'btn', 'data': {'button': 'left', 'down': True}}])
    time.sleep(hold)
    qmp.execute('input-send-event', events=[{'type': 'btn', 'data': {'button': 'left', 'down': False}}])
    qmp.close()
    return 0


def key(name):
    state, qmp = control()
    for down in (True, False):
        qmp.execute('input-send-event', events=[{'type': 'key', 'data': {'down': down,
                                                                         'key': {'type': 'qcode', 'data': name}}}])
        time.sleep(0.08)
    qmp.close()
    return 0


def console(command, seconds=8.0):
    state = running_session()
    require(state and state.get('phase') == 'running', 'no running demo session')
    with socket.create_connection(('127.0.0.1', state['ports']['console']), timeout=10) as link:
        link.settimeout(0.5)
        link.sendall(b'\n' + command.encode() + b'\n')
        output, deadline = bytearray(), time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                chunk = link.recv(65536)
                if not chunk:
                    break
                output += chunk
            except socket.timeout:
                pass
    sys.stdout.write(output.decode('utf-8', 'replace'))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('start', 'restore', 'serve'):
        item = sub.add_parser(command)
        item.add_argument('name', nargs='?', default='')
        item.add_argument('--headless', action='store_true', help='no window (automated checks)')
        item.add_argument('--allow-other-qemu', action='store_true')
    sub.add_parser('stop')
    sub.add_parser('status')
    sub.add_parser('list')
    shot = sub.add_parser('screenshot')
    shot.add_argument('png', type=Path)
    click = sub.add_parser('tap')
    click.add_argument('x', type=int)
    click.add_argument('y', type=int)
    press = sub.add_parser('key')
    press.add_argument('name')
    shell = sub.add_parser('console')
    shell.add_argument('text')
    shell.add_argument('--seconds', type=float, default=8.0)
    options = parser.parse_args(argv)
    if options.command == 'serve':
        serve(options.name or None, options.headless, options.allow_other_qemu)
        return 0
    if options.command == 'start':
        return start(options.name or None, options.headless, options.allow_other_qemu)
    if options.command == 'restore':
        stop()
        return start(options.name or None, options.headless, options.allow_other_qemu)
    if options.command == 'stop':
        return stop()
    if options.command == 'status':
        return status()
    if options.command == 'list':
        print(json.dumps([{key: item.get(key) for key in ('name', 'valid', 'configuration', 'adaptations',
                                                          'disk_state', 'utc')} for item in snapshots()], indent=1))
        return 0
    if options.command == 'screenshot':
        return screenshot(options.png)
    if options.command == 'tap':
        return tap(options.x, options.y)
    if options.command == 'key':
        return key(options.name)
    return console(options.text, options.seconds)


if __name__ == '__main__':
    sys.exit(main())
