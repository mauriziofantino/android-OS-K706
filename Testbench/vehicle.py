"""Vehicle I/O for one running V08 relay. HTTP never owns or steps the CPU."""
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Emulation.mcu_link import McuRelay
from Automotive.qf import Decoder

# V08 input low -> observed CID/value, classified using the RoCo QF framework.
# Handbrake polarity isn't confirmed physically. Keep its switch explicitly raw.
LINES = {'acc': ('A', 0, 0x24, 0), 'lights': ('B', 2, 0x22, 0),
         'brake': ('B', 10, 0x23, 0), 'reverse': ('F', 1, 0x28, 1)}


class Vehicle:
    def __init__(self, label):
        self.lock = threading.Lock()
        self.label = label
        self.session = secrets.token_hex(16)
        self.revision = 0
        self.pending = None
        self.events = deque(maxlen=24)
        self.last = {}
        self.since = {}
        self.decoder = Decoder('rx')
        self.cursor = 0
        self.updated = 0
        self.view = {'status': 'waiting'}

    def snapshot(self):
        with self.lock:
            state = dict(self.view, session=self.session, revision=self.revision,
                         label=self.label, pending=self.pending is not None,
                         events=list(self.events))
            if state['status'] == 'online' and time.monotonic() - self.updated > 5:
                state['status'] = 'stale'
            return state

    def request(self, data):
        if type(data) is not dict or set(data) != {'session', 'revision', 'line', 'on'}:
            raise ValueError('Formato richiesta non valido')
        key = data['line']
        if (type(key) is not str or key not in LINES or type(data['on']) is not bool
                or type(data['revision']) is not int):
            raise ValueError('Ingresso non valido')
        with self.lock:
            if (self.view['status'] != 'online' or time.monotonic() - self.updated > 5
                    or self.pending or data['session'] != self.session
                    or data['revision'] != self.revision):
                raise RuntimeError('Stato cambiato o collegamento assente. Aggiorna e riprova.')
            if not self.view['lines'][key]['available']:
                raise RuntimeError('Ingresso non disponibile')
            self.revision += 1
            self.pending = (key, data['on'], time.monotonic() + 3)

    def apply(self, vm):
        # MCU thread only; the next published snapshot acknowledges the pin, not Android.
        with self.lock:
            if not self.pending:
                return
            key, active, deadline = self.pending
            self.pending = None
            self.revision += 1
            port, bit, _, _ = LINES[key]
            if time.monotonic() > deadline:
                self.events.appendleft([vm.instructions, key, 'richiesta scaduta'])
                return
            try:
                vm.set_inputs(pin=[port, bit, not active])
            except ValueError:
                self.events.appendleft([vm.instructions, key, 'pin non disponibile'])
                return
            self.since[key] = vm.instructions
            self.events.appendleft([vm.instructions, key, 'pin basso' if active else 'pin alto'])
            self.view = dict(self.view, status='applying')

    def publish(self, vm, delivered):
        uart = vm.uarts[0]
        now = time.monotonic()
        if delivered == self.cursor and now - self.updated < .15 and self.view['status'] == 'online':
            return
        board = vm.board_state()
        with self.lock:
            while self.cursor < delivered:
                end = min(delivered, self.cursor + 4096)
                for packet in self.decoder.push(bytes(uart.tx[self.cursor:end])):
                    body = packet.body
                    if len(body) != 3 or body[0] != 1:
                        continue
                    for key, (_, _, cid, _) in LINES.items():
                        if body[1] == cid:
                            self.last[key] = [vm.instructions, body[2]]
                            self.events.appendleft([vm.instructions, key, 'UART0 · ' + body.hex(' ')])
                self.cursor = end
            lines = {}
            for key, (port, bit, cid, expected) in LINES.items():
                active = not bool(board['inputs'][port] & (1 << bit))
                tick, raw = self.last.get(key, (None, None))
                lines[key] = dict(pin=f'P{port}{bit}', cid=f'{cid:02X}', on=active, raw=raw,
                                  expected=expected if active else 1 - expected,
                                  available=bit in board['digital'].get(port, []),
                                  fresh=tick is not None and tick > self.since.get(key, 0))
            self.view = dict(status='online', lines=lines, visits=vm.instructions,
                             rx=len(uart.read_bytes), tx=delivered, lost=uart.lost,
                             errors=len(self.decoder.errors), adc=list(vm.adc.samples),
                             dsp=board['dsp'], frames=len(uart.frames))
            self.updated = now

    def disconnect(self, error):
        with self.lock:
            self.pending = None
            self.view = dict(self.view, status='fault' if error else 'closed')
            self.revision += 1


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def send(self, status, value):
        html = isinstance(value, bytes)
        payload = value if html else json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', ('text/html' if html else 'application/json') + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def allowed(self):
        host = '127.0.0.1:' + str(self.server.server_port)
        return self.headers.get('Host') == host and self.headers.get('Origin', 'http://' + host) == 'http://' + host

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {})
        if self.path == '/':
            return self.send(200, self.server.html)
        if self.path == '/state':
            return self.send(200, self.server.vehicle.snapshot())
        self.send(404, {})

    def do_POST(self):
        if not self.allowed() or self.headers.get('Content-Type') != 'application/json':
            return self.send(403, {})
        if self.path != '/line':
            return self.send(404, {})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 1 <= size <= 512:
                raise ValueError('Richiesta troppo lunga')
            self.server.vehicle.request(json.loads(self.rfile.read(size)))
        except (ValueError, RecursionError):
            return self.send(422, {'error': 'Richiesta non valida'})
        except RuntimeError as exc:
            return self.send(409, {'error': str(exc)})
        self.send(202, {'accepted': True})


def dashboard(vehicle, port=8707):
    html = Path(__file__).with_name('vehicle.html').read_bytes()
    http = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    http.vehicle = vehicle
    http.html = html
    return http


def arguments(cmd, endpoint):
    if not isinstance(cmd, list) or not all(type(s) is str for s in cmd):
        raise ValueError('Invalid argument vector')
    if not {'carOS-16-K706-KVM', '-serial', '-S', '-vnc', '-qmp', '-nic'} <= set(cmd):
        raise ValueError('Not the paused carOS K706 profile')
    if (cmd[0] != 'taskset' or not cmd[3].endswith('/uart2/qemu-gl-bt')
            or cmd[cmd.index('-nic') + 1] != 'none'
            or cmd[cmd.index('-vnc') + 1].split(',')[0] != '127.0.0.1:2'
            or not cmd[cmd.index('-qmp') + 1].startswith('unix:qmp.sock,')
            or cmd.count('-serial') < 2):
        raise ValueError('Unexpected VM, VNC, QMP or networking')
    result = cmd.copy()
    result[result.index('-serial') + 1] = endpoint
    return result


def launch(folder):
    # Only a new overlay created by uart2/setup.py; never attach to or reset a live VM.
    folder = Path(folder).resolve(strict=True)
    if folder.parent != Path.cwd() or any((folder / name).exists() for name in ('vm.pid', 'qmp.sock', 'mcu.json')):
        raise ValueError('New session required')
    raw = json.loads((folder / 'args.json').read_text())
    vehicle = Vehicle('carOS · K706 / Pi 4')
    os.environ.setdefault('K706_MCU_DEVICES', 'dsp')
    # Accept only the disk layer of this new session, not an older writable base.
    if (not isinstance(raw, list) or raw.count('-drive') != 1
            or raw[raw.index('-drive') + 1] != 'if=sd,index=0,format=qcow2,file=' + str(folder / 'boot.qcow2')):
        raise ValueError('Unexpected session disk')
    with dashboard(vehicle) as http:
        relay = McuRelay(profile='caros', vehicle=vehicle)
        cmd = arguments(raw, relay.endpoint)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        relay.start()
        try:
            with subprocess.Popen(cmd, cwd=folder) as guest:
                while guest.poll() is None:
                    if relay.connected and not relay.error:
                        (folder / 'mcu.json').write_text(json.dumps({'status': 'connected', 'vehicle': True}))
                        break
                    if not relay.is_alive():
                        print('MCU unavailable:', relay.error, flush=True)
                        break
                    time.sleep(.2)
                return guest.wait()
        finally:
            relay.stop()
            http.shutdown()


if __name__ == '__main__':
    raise SystemExit(launch(sys.argv[1]))
