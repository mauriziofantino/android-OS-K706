"""K706 software bench. Only loopback. No ADB, host UART, arbitrary path or command API."""
from collections import deque
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
import argparse
import json
from pathlib import Path
import sys
from typing import Protocol
import zipfile

DEV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEV))
from Automotive.qf import Decoder, MemoryWire, command, describe


class Peripheral(Protocol):
    def reset(self) -> None: ...
    def request(self, op: str, value: object) -> None: ...


@dataclass
class AudioModel:
    volume: int = 0
    mute: bool = True
    route: str = 'media'
    eq: list = field(default_factory=lambda: [0, 0, 0])

    def reset(self):
        self.__init__()

    def request(self, op, value):
        if op == 'volume' and type(value) is int and 0 <= value <= 40:
            self.volume = value
        elif op == 'mute' and type(value) is bool:
            self.mute = value
        elif op == 'route' and value in ('media', 'radio', 'navigation', 'phone'):
            self.route = value
        elif op == 'eq' and type(value) is list and len(value) == 3 and all(
                type(v) is int and -12 <= v <= 12 for v in value):
            self.eq = list(value)
        else:
            raise ValueError('unsupported DSP model request')


@dataclass
class RadioModel:
    band: str = 'FM'
    khz: int = 99500
    ready: bool = False

    def reset(self):
        self.__init__()

    def request(self, op, value):
        if op == 'radio_init' and value is True:
            self.ready = True
            return
        if not self.ready:
            raise ValueError('synthetic tuner offline')
        # Lab profile only, not a declaration of board regional configuration.
        if type(value) is int and ((op == 'FM' and 87500 <= value <= 108000 and value % 100 == 0)
                                   or (op == 'AM' and 531 <= value <= 1602 and value % 9 == 0)):
            self.band = op
            self.khz = value
        else:
            raise ValueError('unsupported lab band or raster')


def evidence():
    result = {}
    archive = DEV / 'Local/Session.zip'
    if not archive.is_file():
        return result
    try:
        with zipfile.ZipFile(archive) as logs:
            for path in reversed(logs.namelist()):
                if path.startswith('arm64/') and path.endswith('/result.json') and 'kernel' not in result:
                    record = json.loads(logs.read(path))
                    fields = ['passed', 'guest', 'host_seconds', 'record']
                    result['kernel'] = {key: record[key] for key in fields}
                    text = logs.read(path.replace('result.json', 'console.log')).decode(errors='replace')
                    result['markers'] = [s for s in text.splitlines() if s.startswith('K706:')]
                if path.startswith('mcu/') and 'passive/trace.json' in path and 'passive' not in result:
                    record = json.loads(logs.read(path))
                    result['passive'] = dict(steps=record['executed'], stop=record['stop'],
                                             events=record['wire_octets'][:12],
                                             unsupported=record['unsupported'][-1:])
                if path.startswith('test/') and path.endswith('results.json') and 'tests' not in result:
                    record = json.loads(logs.read(path))
                    result['tests'] = record.get('summary', {})
    except (OSError, zipfile.BadZipFile, KeyError, ValueError):
        result['status'] = 'trace unavailable; retry after recording stops'
    return result


class Bench:
    def __init__(self):
        self.mode = 'behavioral'
        self.provider = None
        self.tape = None
        self.record = None
        self.position = 0
        self.samples = (60, 224, 224, 224, 224, 224, 224)
        self.factor = 31
        self.audio = AudioModel()
        self.radio = RadioModel()
        self.wire = MemoryWire()
        self.decoder = Decoder('tx')
        self.events = deque(maxlen=48)
        self.sequence = 0
        self.fault = 'none'
        self.power = 'off'
        self.inputs = {'acc': False, 'ignition': False, 'reverse': False, 'illumination': False}
        self.mcu = None
        self.archive = evidence()

    def log(self, source, kind, value):
        self.sequence += 1
        self.events.appendleft(dict(seq=self.sequence, source=source, kind=kind, value=value))

    def serial(self, action, value=None):
        packet = bytearray(command(action, value).encode())
        fault, self.fault = self.fault, 'none'
        if fault == 'corrupt':
            packet[-2] ^= 1
        elif fault == 'truncate':
            del packet[-2:]
        self.log('memory TX', action, packet.hex(' '))
        self.wire.write(packet)
        frames = []
        while True:
            chunk = self.wire.read(3)
            if not chunk:
                break
            frames.extend(self.decoder.push(chunk))
        self.decoder.expire()
        if len(frames) != 1:
            self.log('decoder', 'rejected', self.decoder.errors[-3:])
            return False
        op, arg = describe(frames[0])
        self.log('decoded TX', op, arg)
        if op in ('volume', 'mute'):
            self.audio.request(op, arg)
        elif op in ('boot_complete', 'wake'):
            self.power = 'on'
        elif op == 'sleep':
            self.power = 'standby'
        else:
            raise ValueError('unknown frame, no simulated effect')
        return True

    def dispatch(self, op, value=None):
        try:
            self.apply(op, value)
        except (ValueError, TypeError) as error:
            self.log('model', 'rejected', str(error))
            raise ValueError(str(error)) from error
        return self.snapshot()

    def switch(self, mode):
        if mode not in ('behavioral', 'firmware', 'caros', 'replay'):
            raise ValueError('no such target; physical transport unavailable')
        # Build replacement providers before dropping current state.
        replacement = None
        tape = None
        record = None
        if mode != 'behavioral':
            from MCU.runtime import FirmwareLink, replay_trace
            if mode in ('firmware', 'caros'):
                profile = 'caros' if mode == 'caros' else 'roco'
                replacement = FirmwareLink(self.samples, self.factor, profile=profile)
            else:
                record, tape = replay_trace()
        self.mode = mode
        self.provider = replacement
        self.tape = tape
        self.record = record
        self.position = 0
        self.wire.reset()
        self.decoder = Decoder('tx')
        self.audio.reset()
        self.radio.reset()
        self.fault = 'none'
        self.power = 'off'
        self.inputs = {key: False for key in self.inputs}
        self.mcu = None
        self.events.clear()
        self.sequence = 0
        self.log(mode, 'new session', None)

    def run_binary(self, op, value):
        link = self.provider
        if op == 'adc':
            from MCU.runtime import check_samples, FirmwareLink
            if not isinstance(value, dict) or set(value) != {'samples', 'factor'}:
                raise ValueError('exactly seven samples and one factor required')
            samples = check_samples(value['samples'])
            factor = value['factor']
            replacement = FirmwareLink(samples, factor, profile=link.profile)
            self.provider = replacement
            self.samples = samples
            self.factor = factor
            self.events.clear()
            self.fault = 'none'
            self.log('firmware', 'reset with ADC fixture', list(samples))
            return
        if op == 'power_cycle':
            if value not in ('none', 'tef', 'dsp', 'both'):
                raise ValueError('choose a peripheral profile')
            link.reset(retain=True, tef=value in ('tef', 'both'), dsp=value in ('dsp', 'both'))
            self.fault = 'none'
            self.log('firmware', 'power cycle / retained flash / devices', value)
            return
        if op in ('samples', 'pin'):
            if link.vm.instructions + 160000 > 48000000 or link.vm.reason or link.vm.unknown:
                raise ValueError('session halted or out of budget')
            link.vm.set_inputs(**{op: value})
            self.log('external stimulus', op, value)
            link.advance(160000)
        elif op == 'step':
            if type(value) is not int or value not in (32000, 160000, 330000, 1000000):
                raise ValueError('unsupported step budget')
            link.advance(value)
        elif op in ('boot_complete', 'sleep', 'wake', 'volume', 'mute'):
            if link.vm.instructions + 330000 > 48000000:
                raise ValueError('insufficient session budget; reset required')
            packet = command(op, value).encode()
            link.fault = self.fault
            link.write(packet)
            self.log('fixture to firmware', op, link.vm.uarts[0].input_packets[-1][1])
            self.fault = 'none'
            link.advance(330000)
        else:
            raise ValueError('not an evidenced firmware operation')
        data = link.read(4096)
        self.log('firmware USART1', 'out' if data else 'no TX in window', data.hex(' '))
        if link.vm.reason or link.vm.unknown:
            self.log('strict peripheral boundary', 'halted', link.vm.reason or link.vm.end)

    def runtime_state(self):
        if self.mode == 'behavioral':
            return None
        from MCU.runtime import display_trace
        if self.mode == 'replay':
            return display_trace(self.tape, self.position)
        return display_trace(self.provider.vm.report())

    def apply(self, op, value):
        if type(op) is not str:
            raise ValueError('operation required')
        if op == 'mode':
            self.switch(value)
            return
        if op == 'reset':
            self.switch(self.mode)
            self.log(self.mode, 'reset', None)
            return
        if self.mode == 'replay':
            if op != 'next':
                raise ValueError('read-only replay: choose next or reset')
            total = len(self.tape['uart'][0]['frames'])
            if self.position >= total:
                raise ValueError('end of verified recording')
            self.position += 1
            self.log('replay only', 'frame', self.position)
            return
        if op == 'fault' and value in ('none', 'truncate', 'corrupt'):
            self.fault = value
            self.log('bench', 'next TX', value)
        elif self.mode in ('firmware', 'caros'):
            self.run_binary(op, value)
        elif op in self.inputs and type(value) is bool:
            self.inputs[op] = value
            self.log('vehicle fixture', op, value)
            if op == 'acc':
                if value and self.power != 'on':
                    self.serial('wake' if self.power == 'standby' else 'boot_complete')
                elif not value and self.power == 'on':
                    self.serial('sleep')
        elif op == 'mcu_reset' and value in ('strict', 'alias'):
            from MCU.qf05 import Board, SRAM
            board = Board(value)
            r = board.run(10000)
            self.mcu = {key: r[key] for key in ('fidelity', 'executed', 'registers', 'stop',
                        'unsupported', 'recent', 'relocated_vectors', 'data_check')}
            self.mcu['sram_0xc0'] = bytes(board.uc.mem_read(SRAM + 0xc0, 32)).hex(' ')
            self.log('original QF05 / Unicorn', value, r['stop'])
        elif op == 'evidence':
            self.archive = evidence()
        elif op == 'raw_i2c':
            raise ValueError('no register model; no ACK')
        elif self.power != 'on':
            raise ValueError('turn simulated ACC on first')
        elif op in ('volume', 'mute'):
            if op == 'volume' and (type(value) is not int or not 0 <= value <= 40):
                raise ValueError('volume outside lab bounds')
            self.serial(op, value)
        elif op in ('eq', 'route'):
            self.audio.request(op, value)
            self.log('DSP fixture only', op, value)
        elif op in ('FM', 'AM', 'radio_init'):
            self.radio.request(op, value)
            self.log('tuner fixture only', op, value)
        elif op == 'key' and value in ('plus', 'minus', 'mute'):
            self.log('steering fixture', op, value)
            if value == 'mute':
                self.serial('mute', not self.audio.mute)
            else:
                self.serial('volume', max(0, min(40, self.audio.volume + (1 if value == 'plus' else -1))))
        else:
            raise ValueError('unsupported action')

    def snapshot(self):
        labels = {
            'behavioral': 'Simulated controls, no physical effects',
            'firmware': 'RoCo V02 / modeled hardware / no Android',
            'caros': 'carOS V08 TEST / modeled hardware / no Android',
            'replay': 'Stored guest exchange / no execution / final peripheral state',
        }
        return dict(target='A / SIL component bench', mode=self.mode, fidelity=labels[self.mode],
                    runtime=self.runtime_state(), receipt=self.record, physical=False,
                    power=self.power if self.mode == 'behavioral' else None,
                    inputs=dict(self.inputs) if self.mode == 'behavioral' else {},
                    camera=self.inputs['reverse'] and self.power == 'on' if self.mode == 'behavioral' else None,
                    audio=asdict(self.audio) if self.mode == 'behavioral' else None,
                    radio=asdict(self.radio) if self.mode == 'behavioral' else None,
                    next_fault=self.fault, events=list(self.events), mcu=self.mcu, evidence=self.archive)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, data, kind='application/json'):
        payload = data if type(data) is bytes else json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def permitted(self):
        host = '127.0.0.1:' + str(self.server.server_port)
        return self.headers.get('Host') == host and self.headers.get('Origin', 'http://' + host) == 'http://' + host

    def do_GET(self):
        if not self.permitted():
            return self.answer(403, {'error': 'loopback only'})
        if self.path == '/':
            return self.answer(200, Path(__file__).with_name('index.html').read_bytes(), 'text/html')
        if self.path == '/v1/trace':
            bench = self.server.bench
            if bench.mode not in ('caros', 'firmware'):
                return self.answer(409, {'error': 'running firmware required'})
            vm = bench.provider.vm
            trace = vm.report()
            uart = trace['uart'][0]
            return self.answer(200, dict(source='SIL', profile=vm.profile,
                sha256=trace['firmware_sha256'], visits=vm.instructions, end=vm.end,
                timebase='synthetic visits, not clock cycles', board=trace['board'],
                rx_hex=uart['rx_consumed'], tx_hex=uart['tx'],
                uart_rx=uart['rx_reads'], uart_tx=uart['tx_writes'], frames=uart['frames'],
                lost=uart['lost'], i2c=trace['i2c'], unsupported=trace['unsupported'],
                limits='current power cycle; rolling bus and GPIO windows; not physical evidence'))
        if self.path == '/v1/state':
            return self.answer(200, self.server.bench.snapshot())
        self.answer(404, {'error': 'unknown resource'})

    def do_POST(self):
        if not self.permitted() or self.headers.get('Content-Type') != 'application/json':
            return self.answer(403, {'error': 'local JSON only'})
        if self.path != '/v1/action':
            return self.answer(404, {'error': 'unknown resource'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= 1024:
                raise ValueError('action size')
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict) or set(request) - {'op', 'value'}:
                raise ValueError('bad request')
            result = self.server.bench.dispatch(request.get('op'), request.get('value'))
        except (ValueError, TypeError) as err:
            return self.answer(422, {'error': str(err)})
        except (RuntimeError, zipfile.BadZipFile, KeyError) as err:
            return self.answer(503, {'error': 'model or replay failed: ' + type(err).__name__})
        except (FileNotFoundError, ImportError):
            return self.answer(503, {'error': 'original/engine unavailable'})
        self.answer(200, result)


def server(port):
    service = HTTPServer(('127.0.0.1', port), Handler)
    service.bench = Bench()
    return service


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=8706)
    p.add_argument('--profile', choices=['behavioral', 'firmware', 'caros'], default='behavioral')
    args = p.parse_args()
    with server(args.port) as service:
        if args.profile != 'behavioral':
            service.bench.switch(args.profile)
        print('http://127.0.0.1:' + str(service.server_port) + ' / Ctrl+C to stop', flush=True)
        service.serve_forever()
