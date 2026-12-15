"""First-session component regressions. Writes measured results only to the private log."""
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
import zipfile

DEV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEV))
sys.path.insert(0, str(DEV / 'Scripts'))
from Automotive.qf import Frame, Decoder, MemoryWire, SPEC, command, describe
from Testbench.lab import Bench, server
from MCU.qf05 import Board, firmware, analyze, SRAM
from BSP.contract import contract
from firmware import transfer, parse_lp, split_boot
from verify import RAW, LOCAL, digest, layout


class ProtocolTests(unittest.TestCase):
    def test_tx_fixtures(self):
        produced = [command(s) for s in ['boot_complete', 'sleep', 'wake']]
        produced += [command('volume', 12), command('mute', True)]
        for item, actual in zip(SPEC['test_vectors'], produced, strict=True):
            self.assertEqual(item['wire'], actual.encode().hex())
            self.assertEqual(item['body'], actual.body.hex())

    def test_every_split(self):
        for item in SPEC['test_vectors']:
            wire = bytes.fromhex(item['wire'])
            for split in range(len(wire)):
                d = Decoder('tx')
                self.assertEqual([], d.push(wire[:split]))
                self.assertEqual(wire, d.push(wire[split:])[0].encode())

    def test_opaque_rx_and_prefix(self):
        decoder = Decoder('rx')
        fixture = Frame('rx', bytes.fromhex('fffefdff'))
        self.assertEqual([], decoder.push(b'noise\xff'))
        frames = decoder.push(fixture.encode()[1:] + fixture.encode())
        self.assertEqual([fixture, fixture], frames)
        self.assertEqual('unknown', describe(fixture)[0])

    def test_corrupt_then_good(self):
        d = Decoder('tx')
        message = command('wake').encode()
        for ix in (-1, -2, 3):
            bad = bytearray(message)
            bad[ix] = bad[ix] ^ 1 if ix != 3 else 255
            self.assertEqual([command('wake')], d.push(bad + message))
        self.assertTrue({'checksum', 'length', 'trailer'} <= {r['reason'] for r in d.errors})

    def test_timeout(self):
        d = Decoder('tx')
        d.push(command('wake').encode()[:-1])
        d.expire()
        self.assertEqual('timeout', d.errors[-1]['reason'])
        self.assertFalse(d.buffer)

    def test_transport_contract(self):
        wire = MemoryWire()
        wire.write(bytes(4096))
        with self.assertRaises(BufferError):
            wire.write(b'x')
        wire.reset()
        self.assertEqual(b'', wire.read(1))
        with self.assertRaises(ValueError):
            command('heartbeat')


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.lab = Bench()
        self.lab.dispatch('acc', True)

    def test_power_cycles(self):
        for i in range(100):
            self.assertEqual('standby', self.lab.dispatch('acc', False)['power'])
            self.assertEqual('on', self.lab.dispatch('acc', True)['power'])
        self.assertLessEqual(len(self.lab.events), 48)

    def test_steering_and_mute(self):
        self.lab.dispatch('key', 'plus')
        self.assertEqual(1, self.lab.audio.volume)
        self.lab.dispatch('key', 'mute')
        self.assertFalse(self.lab.audio.mute)

    def test_audio(self):
        self.lab.dispatch('route', 'navigation')
        self.lab.dispatch('eq', [-2, 3, 1])
        self.assertEqual([-2, 3, 1], self.lab.audio.eq)
        self.assertEqual('navigation', self.lab.audio.route)
        with self.assertRaises(ValueError):
            self.lab.dispatch('volume', 255)

    def test_fault_model(self):
        for fault in ['truncate', 'corrupt']:
            self.lab.dispatch('volume', 9)
            self.lab.dispatch('fault', fault)
            state = self.lab.dispatch('volume', 20)
            self.assertEqual(9, self.lab.audio.volume)
            self.assertEqual('rejected', state['events'][0]['kind'])
            self.lab.dispatch('volume', 20)
            self.assertEqual(20, self.lab.audio.volume)

    def test_radio(self):
        with self.assertRaises(ValueError):
            self.lab.dispatch('FM', 101700)
        self.lab.dispatch('radio_init', True)
        self.assertEqual(101700, self.lab.dispatch('FM', 101700)['radio']['khz'])
        self.assertEqual(999, self.lab.dispatch('AM', 999)['radio']['khz'])
        with self.assertRaises(ValueError):
            self.lab.dispatch('AM', 1000)

    def test_reverse_request(self):
        self.assertTrue(self.lab.dispatch('reverse', True)['camera'])
        self.assertFalse(self.lab.dispatch('reverse', False)['camera'])

    def test_bus_unknown(self):
        with self.assertRaises(ValueError):
            self.lab.dispatch('raw_i2c', 0)
        self.assertEqual('rejected', self.lab.events[0]['kind'])


class OriginalTests(unittest.TestCase):
    def test_unmapped_alias(self):
        r = Board('strict').run()
        self.assertEqual('0x4', r['unsupported'][0][3])
        self.assertEqual(4, r['executed'])

    def test_application_base(self):
        profile = analyze(firmware())
        self.assertEqual(['0x8003800'], profile['candidate_maps'])
        self.assertEqual('0x20001518', profile['sp'])

    def test_ram_initialization(self):
        vm = Board('alias')
        vm.breakpoints.add(0x08003920)
        r = vm.run()
        self.assertEqual('breakpoint', r['stop'])
        self.assertEqual(5208, sum(v['equal'] for v in r['data_check']))
        self.assertEqual(5208, sum(v['touched'] for v in r['data_check']))

    def test_repeated_reset(self):
        a, b = (Board('alias').run() for i in range(2))
        self.assertEqual('0x1ffff7e8', a['unsupported'][0][3])
        self.assertTrue(a['relocated_vectors'])
        for field in ['registers', 'executed', 'first_visits', 'events']:
            self.assertEqual(a[field], b[field])

    def test_passive_replay(self):
        archive = LOCAL / 'Session.zip'
        with zipfile.ZipFile(archive) as log:
            name = next(k for k in reversed(log.namelist()) if 'passive/trace.json' in k)
            result = json.loads(log.read(name))
        self.assertEqual(0, result['patches'])
        self.assertTrue(result['relocated_vectors'])
        first = result['wire_octets'][0]
        self.assertEqual(('0xc8', 1), (first['byte'], first['ninth']))
        self.assertEqual('0x4001240c', result['unsupported'][0][3])
        # This checks the saved experiment, not a real ACK or a new UART execution.


class ImageTests(unittest.TestCase):
    def test_gpt(self):
        count, rows = layout()
        self.assertEqual(244252672, count)
        self.assertEqual(46, len(rows))
        self.assertIn((10039296, 244252638, 'userdata'), rows)

    def test_lp(self):
        with (RAW / 'super.img').open('rb') as stream:
            parts = parse_lp(stream)
        self.assertEqual(2, len(parts))
        self.assertNotEqual(parts[0], parts[1])
        self.assertEqual(2756743168, sum(v for a, v in parts[0]['system']))

    def test_ota_semantics(self):
        commands = '4\n2\n0\n0\nnew 2,0,1\nzero 2,1,2\nerase 2,2,3'
        ranges, flags = transfer(commands, 4 * 4096)
        self.assertEqual([1, 2, 3, 0], list(flags))
        with self.assertRaises(ValueError):
            transfer(commands + '\nnew 2,1,2', 4 * 4096)

    def test_defined_blocks(self):
        with zipfile.ZipFile(LOCAL / 'Firmware.zip') as z:
            summary = json.loads(z.read('report.json'))
        current = summary['ota']['2026']
        counts = [item[tag] for item in current.values() for tag in ('new', 'zero')]
        self.assertEqual(1059205, sum(row['same'] for row in counts))
        self.assertEqual(0, sum(row['different'] + row['no_raw'] for row in counts))

    def test_panel_contract(self):
        dt = contract()
        self.assertTrue(dt['panel_selected'])
        self.assertEqual(720, dt['panel']['timing']['hactive'])
        self.assertEqual(1280, dt['panel']['timing']['vactive'])
        self.assertEqual(4, dt['panel']['lanes'])
        self.assertTrue(dt['aliases']['serial0'].endswith('70000000'))

    def test_catalog(self):
        with zipfile.ZipFile(LOCAL / 'Inventory.zip') as z:
            catalog = json.loads(z.read('catalog.json'))
        self.assertFalse(catalog['errors'])
        self.assertEqual(210, len(catalog['apk']))
        self.assertEqual(17, len(catalog['modules']))
        self.assertIn('com.qf.framework', [r['package'] for r in catalog['apk'].values()])


class ApiTests(unittest.TestCase):
    def test_loopback(self):
        with server(0) as service:
            task = threading.Thread(target=service.serve_forever, daemon=True)
            task.start()
            port = service.server_port
            try:
                def call(method, path, op=None, value=None):
                    client = http.client.HTTPConnection('127.0.0.1', port, timeout=7)
                    try:
                        body = json.dumps({'op': op, 'value': value}) if op else None
                        client.request(method, path, body, {'Content-Type': 'application/json'})
                        response = client.getresponse()
                        raw = response.read()
                        self.assertEqual(200, response.status, raw[:80])
                        return json.loads(raw) if path != '/' else raw
                    finally:
                        client.close()
                self.assertIn(b'/v1/action', call('GET', '/'))
                self.assertEqual('off', call('GET', '/v1/state')['power'])
                self.assertEqual('on', call('POST', '/v1/action', 'acc', True)['power'])
                self.assertEqual(18, call('POST', '/v1/action', 'volume', 18)['audio']['volume'])
                self.assertEqual(4960, call('POST', '/v1/action', 'mcu_reset', 'alias')['mcu']['executed'])
                self.assertEqual('off', call('POST', '/v1/action', 'reset')['power'])
            finally:
                service.shutdown()
                task.join(timeout=2)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    log = io.StringIO()
    start = time.monotonic()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    report = {
        'test': 'T-REG', 'target': 'A / component SIL and offline records',
        'software': 'NEXT 0.1 / Python ' + sys.version.split()[0],
        'hardware': 'virtual, static or absent', 'kernel': 'none in test process',
        'mcu': 'Unicorn M0 + isolated behavioral model, profile named in tests',
        'limitations': 'No HAL, full Android, physical devices, bus timing or RF',
        'summary': dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                        skipped=len(result.skipped), elapsed_s=round(time.monotonic() - start, 3)),
        'hashes': {str(p.relative_to(DEV)): digest(p) for folder in (
            'Automotive', 'BSP', 'MCU', 'Testbench', 'Tests', 'Scripts', 'Emulation')
            for p in sorted((DEV / folder).glob('*')) if p.is_file()},
    }
    tag = 'test/' + str(time.time_ns()) + '/'
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(tag + 'tests.log', log.getvalue())
        out.writestr(tag + 'results.json', json.dumps(report, indent=2))
    print(log.getvalue())
    print(tag, report['summary'])
    raise SystemExit(not result.wasSuccessful())
