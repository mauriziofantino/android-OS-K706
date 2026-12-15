"""Offline component regressions and explicitly named receipt checks. Writes measured results only to the private log."""
import argparse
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
from BSP.contract import contract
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
        from MCU.qf05 import Board
        r = Board('strict').run()
        self.assertEqual('0x4', r['unsupported'][0][3])
        self.assertEqual(4, r['executed'])

    def test_application_base(self):
        from MCU.qf05 import firmware, analyze
        profile = analyze(firmware())
        self.assertEqual(['0x8003800'], profile['candidate_maps'])
        self.assertEqual('0x20001518', profile['sp'])

    def test_ram_initialization(self):
        from MCU.qf05 import Board
        vm = Board('alias')
        vm.breakpoints.add(0x08003920)
        r = vm.run()
        self.assertEqual('breakpoint', r['stop'])
        self.assertEqual(5208, sum(v['equal'] for v in r['data_check']))
        self.assertEqual(5208, sum(v['touched'] for v in r['data_check']))

    def test_repeated_reset(self):
        from MCU.qf05 import Board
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
        from firmware import parse_lp
        with (RAW / 'super.img').open('rb') as stream:
            parts = parse_lp(stream)
        self.assertEqual(2, len(parts))
        self.assertNotEqual(parts[0], parts[1])
        self.assertEqual(2756743168, sum(v for a, v in parts[0]['system']))

    def test_ota_semantics(self):
        from firmware import transfer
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



class FirmwareTests(unittest.TestCase):
    """Run the original payload, as well as inspecting prior run receipts."""
    @classmethod
    def setUpClass(cls):
        from MCU.runtime import FirmwareLink
        link = FirmwareLink()
        cls.cold = link.vm.report()
        link.write(command('boot_complete').encode())
        link.advance(330000)
        cls.boot = link.read(256)
        link.write(command('volume', 12).encode())
        link.advance(330000)
        cls.volume = link.read(256)
        cls.finished = link.vm.report()
        link.reset()
        cls.reset_state = link.vm.report()
        link.fault = 'corrupt'
        link.write(command('boot_complete').encode())
        link.advance(330000)
        cls.bad = link.vm.report()
        cls.rejected = link.read(256)
        cls.link = link

    def test_silent_initial_window(self):
        self.assertEqual(3600000, self.cold['visits'])
        self.assertEqual('', self.cold['uart'][0]['tx'])
        self.assertFalse(self.cold['unsupported'])
        self.assertEqual(3351853, self.cold['checkpoints']['main'])

    def test_calibration_is_not_sample(self):
        from MCU.runtime import Converter, Unsupported, FIXTURE, ADC
        adc = Converter(FIXTURE, 19)
        with self.assertRaises(Unsupported):
            adc.access(ADC + 64, 0, False, 0, None)
        adc.access(ADC + 8, 1 << 31, True, 1, None)
        with self.assertRaises(Unsupported):
            adc.access(ADC + 64, 0, False, 10, None)
        self.assertEqual(19, adc.access(ADC + 64, 0, False, 25, None))
        with self.assertRaises(Unsupported):
            adc.access(ADC + 64, 0, False, 26, None)
        self.assertEqual([3349534, 'DR calibration read', 31], self.cold['adc']['events'][2])

    def test_dma_samples_and_clock(self):
        self.assertEqual([60, 224, 224, 224, 224, 224, 224], self.finished['adc']['data'])
        self.assertEqual(1774, self.finished['adc']['batches'])
        self.assertEqual(56, self.finished['timers']['TIM3']['ticks'])
        self.assertEqual(56, self.finished['irq'][16])
        self.assertEqual(16000, self.finished['timers']['TIM3']['period'])

    def test_fixture_bounds(self):
        from MCU.runtime import Converter, FIXTURE, check_samples
        for value in ([5] * 6, [256] * 7, [-1] * 7, [True] * 7):
            with self.assertRaises(ValueError):
                check_samples(value)
        with self.assertRaises(ValueError):
            Converter(FIXTURE, 128)

    def test_isr_provenance(self):
        from MCU.qf05 import EXPECTED
        report = self.finished
        self.assertEqual(EXPECTED, report['firmware_sha256'])
        self.assertEqual(0, report['patches'])
        self.assertEqual(91, report['irq'][27])
        uart = report['uart'][0]
        self.assertEqual((104, 12000000), (uart['divider'], uart['pclk']))
        self.assertEqual(71, len(uart['tx_writes']))
        self.assertEqual(18, len(uart['rx_reads']))
        self.assertTrue(all(pc == '0x800aacc' and irq == 27 for tick, pc, b, irq in uart['tx_writes']))
        self.assertTrue(all(pc == '0x800aac0' and irq == 27 for tick, pc, b, irq in uart['rx_reads']))
        self.assertEqual(self.boot + self.volume, bytes(item[2] for item in uart['tx_writes']))
        self.assertFalse(uart['overrun'])
        self.assertFalse(uart['decode_errors'])

    def test_boot_version_and_volume(self):
        frames = Decoder('rx').push(self.boot)
        self.assertEqual(4, len(frames))
        self.assertEqual('021000', frames[0].body.hex())
        self.assertEqual('QF05.V02.13.20251124.004121', frames[1].body[2:].decode('ascii'))
        self.assertEqual('fffefd0302830c8dff', self.volume.hex())

    def test_damaged_boot_no_tx(self):
        self.assertEqual('fffdfe0301100010ff', self.bad['uart'][0]['rx_consumed'])
        self.assertEqual(9, self.bad['irq'][27])
        self.assertEqual(b'', self.rejected)
        self.assertFalse(self.bad['unsupported'])

    def test_repeat_reset_full_boot(self):
        for field in ['checkpoints', 'adc', 'timers', 'irq', 'gpio_reads', 'uart', 'registers']:
            self.assertEqual(self.cold[field], self.reset_state[field])

    def test_inaccessible_operations(self):
        with self.assertRaises(ValueError):
            self.link.write(command('volume', 255).encode())
        with self.assertRaises(ValueError):
            self.link.write(command('wake').encode() + b'x')
        with self.assertRaises(ValueError):
            self.link.advance(20000000)

    def test_bus_preconditions(self):
        from MCU.runtime import VirtualSerial, Unsupported, SERIAL
        serial = VirtualSerial(SERIAL[0])
        with self.assertRaises(Unsupported):
            serial.inject(b'x', 0)
        with self.assertRaises(Unsupported):
            serial.io(0x24, 0, False, 0, 0, None)
        with self.assertRaises(Unsupported):
            serial.io(0x28, 0, True, 0, 0, None)
        with self.assertRaises(Unsupported):
            serial.io(0x80, 0, False, 0, 0, None)

    def test_unmapped_access_stops(self):
        from MCU.runtime import Machine, ADC
        machine = Machine()
        machine.peripheral(machine.uc, ADC + 0x44, 4, 0, False)
        self.assertEqual('unsupported', machine.end)
        self.assertEqual('0x40012444', machine.unknown[-1][3])
        self.assertIn('clock off', machine.reason)


class SessionTwoTests(unittest.TestCase):
    def test_local_replay_without_transmission(self):
        panel = Bench()
        state = panel.dispatch('mode', 'replay')
        self.assertEqual(0, state['runtime']['frame_cursor'])
        self.assertEqual('', state['runtime']['uart_tx'])
        self.assertIsNone(panel.provider)
        for op in ('volume', 'boot_complete', 'fault', 'mcu_reset'):
            with self.assertRaises(ValueError):
                panel.dispatch(op, 1)
        self.assertEqual(1, panel.dispatch('next')['runtime']['frame_cursor'])
        self.assertEqual(0, panel.dispatch('reset')['runtime']['frame_cursor'])

    def test_physical_mode_unavailable(self):
        panel = Bench()
        with self.assertRaises(ValueError):
            panel.dispatch('mode', 'physical')
        self.assertFalse(panel.snapshot()['physical'])
        self.assertEqual('behavioral', panel.snapshot()['mode'])

    def test_panel_packet_validation(self):
        from BSP.audit import panel_table
        valid = bytes((0x23, 0, 0, 2, 1, 2))
        self.assertEqual(1, panel_table(valid)['count'])
        for invalid in (valid[:-1], valid + bytes(2), bytes((0x23, 0, 0xff, 0xff)), b''):
            with self.assertRaises(ValueError):
                panel_table(invalid, True)

    def test_static_source_filter(self):
        from BSP.audit import body_report, module_declarations
        fixture = 'ddk_module(name="demo", srcs=["driver.c"], deps=select({}))'
        decl = module_declarations(fixture)['demo']
        self.assertIn('deps', decl['dynamic'])
        self.assertEqual(['driver.c'], decl['srcs'])
        self.assertFalse(body_report(b'/* unavailable */')['functions'])
        self.assertIn('test', body_report(b'int test(void) { return 0; }')['functions'])

    def test_captured_bridge_ledger(self):
        from MCU.runtime import replay_trace
        name, trace = replay_trace()
        with zipfile.ZipFile(LOCAL / 'S2.zip') as archive:
            report = json.loads(archive.read(name))
            console = archive.read(name.replace('result.json', 'console.log'))
        self.assertTrue(report['passed'])
        self.assertFalse(report['compile_only'])
        self.assertEqual(69, report['tree_fields'])
        self.assertEqual(4260000, trace['visits'])
        self.assertIn(b'K706:BADPANEL-MASK=00002000', console)
        self.assertIn(b'K706:SWAPPED-MASK=00000008', console)
        self.assertIn(b'K706:SERIAL-EXCHANGE-OK', console)

    def test_audit_receipt(self):
        with zipfile.ZipFile(LOCAL / 'S2.zip') as z:
            name = next(s for s in reversed(z.namelist()) if s.startswith('bsp/') and s.endswith('audit.json'))
            result = json.loads(z.read(name))
        self.assertEqual(58, len(result['drivers']))
        self.assertEqual(205, result['panel']['initial']['count'])
        self.assertEqual(17, len(result['module_review']['modules']))
        self.assertEqual(655, result['module_review']['unique_imports'])
        self.assertEqual(239, result['module_review']['not_seen_in_guest_btf'])
        self.assertEqual(digest(DEV / 'BSP/ums512-k706.patch'), result['patch']['sha256'])

    def test_jvm_live_receipt(self):
        with zipfile.ZipFile(LOCAL / 'S2.zip') as z:
            results = [json.loads(z.read(name)) for name in z.namelist()
                       if name.startswith('android/') and name.endswith('result.json')]
            report = next(r for r in reversed(results) if r['test'] == 'T-JVM-MCU')
        self.assertTrue(report['passed'])
        self.assertEqual(3, len(report['runs'][-1][2]))
        self.assertEqual('fffefd0302820181ff', report['runs'][-1][2][-1]['firmware'])

    def test_ack_controls_recorded(self):
        with zipfile.ZipFile(LOCAL / 'S2.zip') as z:
            def read_group(label):
                name = next(s for s in reversed(z.namelist()) if s.startswith(label + '/') and s.endswith('/run.json'))
                return json.loads(z.read(name))
            baseline, control = read_group('extended'), read_group('ack')
        self.assertFalse(baseline['unsupported'] or control['unsupported'])
        self.assertEqual(9060000, control['visits'])
        for cid in ('0125', '0123', '0122'):
            def copies(record):
                return sum(obj['body'].startswith(cid) and obj['tick'] <= control['visits']
                           for obj in record['uart'][0]['frames'])
            self.assertEqual(2, copies(baseline))
            self.assertEqual(1, copies(control))
        self.assertEqual(15460000, baseline['visits'])
        self.assertEqual(13, len(baseline['uart'][0]['frames']))

    def test_browser_receipts(self):
        with zipfile.ZipFile(LOCAL / 'S2.zip') as archive:
            confirmed = set()
            for item in archive.namelist():
                if item.startswith('browser/') and item.endswith('/result.json'):
                    result = json.loads(archive.read(item))
                    if result['passed'] and result['panel_sha'] == digest(DEV / 'Testbench/index.html'):
                        screenshot = archive.read(item.replace('result.json', 'panel.png'))
                        self.assertEqual(result['sha256'], hashlib.sha256(screenshot).hexdigest())
                        confirmed.add(result['target'])
            self.assertEqual({'firmware', 'replay'}, confirmed)



class ProfileGateTests(unittest.TestCase):
    def test_sensor_graph(self):
        from BSP.audit import provider_graph
        graph = provider_graph()
        self.assertEqual(58, len(graph['edges']))
        self.assertEqual('interrupt-controller@12000000', graph['interrupt_parent'])
        self.assertFalse(graph['warnings'])
        uart = [r for r in graph['edges'] if r['consumer'].endswith('serial@70000000')]
        self.assertEqual({'rx': (17,), 'tx': (18,)}, {
            e['name']: e['args'] for e in uart if e['property'] == 'dmas'
        })
        self.assertIn('ext-26m', [e['provider'] for e in uart])
        self.assertTrue(any(e['property'] == 'gpu-supply' and e['provider'].endswith('/DCDC_GPU')
                            for e in graph['edges']))

    def test_sleep_wake_wire_receipt(self):
        with zipfile.ZipFile(LOCAL / 'S2.zip') as z:
            key = next(s for s in reversed(z.namelist()) if s.startswith('power/') and s.endswith('/run.json'))
            report = json.loads(z.read(key))
        self.assertEqual(0, report['patches'])
        self.assertFalse(report['unsupported'])
        uart = report['uart'][0]
        self.assertEqual(['021001', '021002'], [row['body'] for row in uart['frames'][-2:]])
        self.assertTrue(uart['rx_consumed'].endswith(
            (command('sleep').encode() + command('wake').encode()).hex()
        ))

    def test_pi_execution_template(self):
        from Emulation.arm64 import guest_args
        host = guest_args('qemu', 'Image', 'rd', False)
        pi = guest_args('qemu', 'Image', 'rd', True)
        self.assertEqual('kvm', pi[pi.index('-accel') + 1])
        self.assertEqual('host', pi[pi.index('-cpu') + 1])
        self.assertEqual('tcg', host[host.index('-accel') + 1])
        for args in (host, pi):
            self.assertEqual('none', args[args.index('-nic') + 1])
            self.assertNotIn('-drive', args)
            self.assertEqual('Image', args[args.index('-kernel') + 1])
            self.assertEqual('rd', args[args.index('-initrd') + 1])

    def test_android_pair_rejects_mismatch(self):
        import tempfile
        from android import preflight
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as tmp:
            folder = Path(tmp)
            absent = preflight(folder)
            self.assertEqual('BLOCKED', absent['status'])
            self.assertFalse(absent['booted'])
            info = dict(product='aosp_cf_arm64_only_phone', sdk=36, page_size=4096,
                        build_id='123456', host_build_id='654321', host_arch='aarch64')
            (folder / 'provenance.json').write_text(json.dumps(info), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'build IDs differ'):
                preflight(folder)

    def test_android_structural_fixture_is_not_boot(self):
        import tempfile
        import tarfile
        from android import preflight
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as tmp:
            folder = Path(tmp)
            images = folder / 'aosp_cf_arm64_only_phone-img-123456.zip'
            host = folder / 'cvd-host_package.tar.gz'
            with zipfile.ZipFile(images, 'x') as z:
                for key in ['boot', 'init_boot', 'vendor_boot', 'vbmeta', 'super']:
                    z.writestr(key + '.img', b'not a bootable image')
            with tarfile.open(host, 'w:gz') as tar:
                item = tarfile.TarInfo('bin/cvd')
                item.size = 5
                tar.addfile(item, io.BytesIO(b'dummy'))
            manifest = dict(product='aosp_cf_arm64_only_phone', sdk=36, page_size=4096,
                            build_id='123456', host_build_id='123456', host_arch='aarch64',
                            host_sha256=digest(host), device_sha256=digest(images))
            (folder / 'provenance.json').write_text(json.dumps(manifest), encoding='utf-8')
            checked = preflight(folder)
            self.assertEqual('PARTIAL', checked['status'])
            self.assertFalse(checked['booted'])
            images.write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'archive digest differs'):
                preflight(folder)


def public_suite():
    """Explicit allowlist: no MCU, reference archives, browser, VM or downloaded tools."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for group in (ProtocolTests, ModelTests):
        suite.addTests(loader.loadTestsFromTestCase(group))
    for name in ('test_physical_mode_unavailable', 'test_panel_packet_validation',
                 'test_static_source_filter'):
        suite.addTest(SessionTwoTests(name))
    suite.addTest(ProfileGateTests('test_pi_execution_template'))
    return suite


if __name__ == '__main__':
    options = argparse.ArgumentParser(description='K706 offline component checks')
    options.add_argument('--public', action='store_true',
                         help='standard-library subset for a clean source checkout')
    if options.parse_args().public:
        profile = unittest.TextTestRunner(verbosity=2).run(public_suite())
        raise SystemExit(not profile.wasSuccessful())
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    log = io.StringIO()
    start = time.monotonic()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    report = {
        'test': 'T-REG', 'target': 'A / component SIL and offline records',
        'software': 'NEXT 0.2 / Python ' + sys.version.split()[0],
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
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(tag + 'tests.log', log.getvalue())
        out.writestr(tag + 'results.json', json.dumps(report, indent=2))
    print(log.getvalue())
    print(tag, report['summary'])
    raise SystemExit(not result.wasSuccessful())
