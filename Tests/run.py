"""Offline component regressions and explicitly named receipt checks. Writes measured results only to the private log."""
import argparse
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import unittest
import zipfile
import zlib

DEV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEV))
sys.path.insert(0, str(DEV / 'Scripts'))
from Automotive.qf import Frame, Decoder, MemoryWire, SPEC, command, describe
from Testbench.lab import Bench, server
from BSP.contract import contract
from known_digests import RECORD, known
from verify import RAW, LOCAL, digest, layout
import re
import struct
import subprocess
import tempfile
from Kernel import fdt
from Kernel.kallsyms import Kallsyms, printk_records
from Emulation.stock import classify, passive_console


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
        report = self.finished
        self.assertEqual(known('mcu.bin'), report['firmware_sha256'])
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


def kallsyms_blob(symbols, alignment, width):
    """Synthetic scripts/kallsyms.c layout: offsets, base, count, names, markers, tokens, index."""
    tokens = [b'init_' if value == 1 else bytes([value]) if 0x21 <= value <= 0x7e else b'tok%02x' % value
              for value in range(256)]
    blob = bytearray(b'\x5a' * 300 + b'0\x001\x002\x003\x004\x005\x006\x007\x008\x009\x00' + b'\x5a' * 77)

    def pad():
        while len(blob) % alignment:
            blob.append(0)

    pad()
    for value, _, _ in symbols:
        blob.extend(struct.pack('<I', value))
    pad()
    blob.extend(struct.pack('<Q', 0))              # base left to boot-time RELA relocation
    pad()
    blob.extend(struct.pack('<Q' if width == 8 else '<I', len(symbols)))
    pad()
    names_at, starts = len(blob), []
    for _, kind, name in symbols:
        starts.append(len(blob) - names_at)
        encoded = (kind + name).encode().replace(b'init_', b'\x01')
        blob.extend(bytes([len(encoded)]) + encoded)
    pad()
    for index in range(0, len(symbols), 256):
        blob.extend(struct.pack('<Q' if width == 8 else '<I', starts[index]))
    pad()
    table_at, offsets = len(blob), []
    for token in tokens:
        offsets.append(len(blob) - table_at)
        blob.extend(token + b'\x00')
    pad()
    blob.extend(struct.pack('<256H', *offsets))
    return bytes(blob)


class StockToolTests(unittest.TestCase):
    """Session 3, standard library only: kernel introspection, DT editing, EL3 contract, classification."""

    def test_kallsyms_synthetic_layouts(self):
        symbols = [(i * 0x40, 'tT'[i % 2], ('init_call%03d' if i % 3 == 0 else 'helper%03d') % i)
                   for i in range(600)]
        symbols[301] = (301 * 0x40, 'T', 'sprd_sip_svc_init')
        for alignment, width in ((256, 8), (8, 4), (8, 8)):
            table = Kallsyms.from_image(kallsyms_blob(symbols, alignment, width))
            self.assertEqual((alignment, width, 600),
                             (table.layout.alignment, table.layout.marker_width, table.layout.count))
            self.assertTrue(table.relative)
            self.assertEqual(301 * 0x40, table.lookup('sprd_sip_svc_init'))
            self.assertEqual('sprd_sip_svc_init+0x8', table.symbolize(301 * 0x40 + 8))
            self.assertEqual('init_call003', table.entries[3][2])
        with self.assertRaises(ValueError):
            Kallsyms.from_image(b'0\x001\x002\x003\x004\x005\x006\x007\x008\x009\x00' * 4)

    def test_printk_vendor_header_and_wrap(self):
        ring = bytearray(256)

        def put(at, stamp, message):
            body = message.encode()
            length = (20 + len(body) + 3) & ~3
            ring[at:at + 20] = struct.pack('<QHHHBB', stamp, length, len(body), 0, 0, 6 << 5) + bytes(4)
            ring[at + 20:at + 20 + len(body)] = body
            return at + length

        put(160, 1_000_000, 'tail record before wrap')
        cursor = put(0, 2_500_000_000, 'Booting Linux on physical CPU 0x0')
        cursor = put(cursor, 2_600_000_000, 'init: init first stage started!')
        records = printk_records(bytes(ring), 160, cursor)
        self.assertEqual(['tail record before wrap', 'Booting Linux on physical CPU 0x0',
                          'init: init first stage started!'], [r.text for r in records])
        self.assertEqual(bytes(4), records[0].extra)
        self.assertEqual('[    2.500000] <6> Booting Linux on physical CPU 0x0', records[1].line())
        with self.assertRaises(ValueError):
            printk_records(bytes(ring), 160, cursor, header=16)

    def test_fdt_round_trip_and_edits(self):
        root = fdt.Node('', [('#address-cells', fdt.encode(2)),
                             ('compatible', fdt.encode(['sprd,ums512-1h10', 'sprd,ums512']))])
        cpu = root.child('cpus', create=True).child('cpu@0', create=True)
        cpu.set('enable-method', 'psci')
        cpu.set('reg', [0, 0])
        tree = fdt.Tree(root, [(0x80000000, 0x1000)])
        parsed = fdt.Tree.parse(tree.serialize())
        self.assertEqual([(p, n.props) for p, n in tree.root.walk()], [(p, n.props) for p, n in parsed.root.walk()])
        self.assertEqual([(0x80000000, 0x1000)], parsed.reservations)
        self.assertEqual(['sprd,ums512-1h10', 'sprd,ums512'], parsed.root.strings('compatible'))
        self.assertIs(parsed.find('/cpus/cpu'), parsed.find('/cpus/cpu@0'))
        parsed.find('/psci', create=True).set('method', 'smc')
        again = fdt.Tree.parse(parsed.serialize())
        self.assertEqual('smc', again.find('/psci').text('method'))
        self.assertEqual([0, 0], again.find('/cpus/cpu@0').cells('reg'))
        self.assertTrue(again.find('/cpus/cpu@0').delete('enable-method'))
        with self.assertRaises(ValueError):
            fdt.Tree.parse(bytes(64))

    def test_vsm_contract(self):
        source = (DEV / 'Emulation/k706_vsm.S').read_text(encoding='utf-8')
        self.assertIn('.ascii  "K706VSM2"', source)
        for field in ('ns_entry', 'ns_dtb', 'uart_base', 'gpio_base', 'gicd_base', 'gicr_base', 'cpu_shift'):
            self.assertIn(field + ':', source)
        self.assertNotRegex(source, r'\.equ\s+(UART|GPIO|GICD|GICR),')      # platform comes from the block
        self.assertRegex(source, r'\.equ\s+SMC_UNK,\s*-1')
        self.assertRegex(source, r'\.balign 2048\s*\nvectors:')
        dispatch = source[source.index('\ndispatch:'):source.index('\npsci_version:')]
        self.assertRegex(dispatch, r'mov\s+x0,\s*#SMC_UNK')
        self.assertNotRegex(dispatch.lower(), r'=0x82|=0xc2|=0xb|=0xf')     # no SiP/OEM/TOS IDs answered
        table = source[source.index('psci_supported:'):source.index('banner:')]
        ids = [int(v, 16) for v in re.findall(r'0x[0-9a-f]+', table)]
        self.assertEqual({0x84000000, 0x8400000A, 0x84000006, 0x84000008, 0x84000009, 0xC4000003,
                          0x84000003, 0x84000002, 0xC4000004, 0x84000004}, set(ids))
        self.assertEqual('0', table.split(',')[-1].split()[0])
        power = source[source.index('psci_off:'):source.index('gpio_power:')]
        self.assertRegex(power, r'psci_off:\s*\n\s*mov\s+w17, #0x01')        # pin 0: power-off
        self.assertRegex(power, r'psci_reset:\s*\n\s*mov\s+w17, #0x02')      # pin 1: reset

    def test_stage_classifier(self):
        undefined = classify(['[    0.000000] <6> Booting Linux on physical CPU 0x0',
                              '[    0.292000] <4> PC is at __arm_smccc_smc+0x0/0x2c'], [], [])
        self.assertEqual(('kernel-start', 'emulator-limitation'), (undefined['stage'], undefined['failure_class']))
        lines = ['[    0.000000] <6> Booting Linux on physical CPU 0x0',
                 '[    0.867046] <6> Freeing unused kernel memory: 2752K',
                 '[    0.964417] <6> init: init first stage started!',
                 '[   11.400106] <3> init: bool android::init::FirstStageMount::InitRequiredDevices(): '
                 'partition(s) not found after polling timeout: metadata, super']
        smc = ['VSM smc cpu0 fid=0000000082000100 x1=0 x2=0 x3=0 -> ffffffffffffffff sip-unmodelled']
        mount = classify(lines, smc, [{'symbol': 'sys_reboot+0x138'}])
        self.assertEqual(('android-first-stage', 'missing-peripheral-model'), (mount['stage'], mount['failure_class']))
        self.assertIn('metadata, super', mount['blocker'])
        self.assertEqual(['0000000082000100'], mount['smc_unmodelled_fids'])
        self.assertTrue(mount['userspace_reboot'])
        self.assertEqual(('no-printk', None), (classify([], [], [])['stage'], classify([], [], [])['failure_class']))
        oops = classify(['[    0.000000] <6> Booting Linux on physical CPU 0x0',
                         "[  264.877831] <6> init: starting service 'surfaceflinger'...",
                         '[  311.021505] <1> Unable to handle kernel NULL pointer dereference at virtual address 00000008',
                         '[  311.206540] <4> PC is at sprd_cam_pw_on+0x50/0x27c',
                         '[  311.520818] <0> Kernel panic - not syncing: Fatal exception'], [], [])
        self.assertEqual('android-surfaceflinger', oops['stage'])
        self.assertEqual('kernel oops: Unable to handle kernel NULL pointer dereference at virtual address 00000008; '
                         'PC is at sprd_cam_pw_on+0x50/0x27c', oops['blocker'])
        # Long runs wrap the 1 MiB ring: early stages come from the passive console, never from typed-command output
        recording = (b'[    0.000000] Booting Linux on physical CPU 0x0\n'
                     b'[    1.000000] init: init first stage started!\n'
                     b'console:/ $ \n'
                     b'init: processing action (sys.boot_completed=1)\n')
        tap = {'commands_sent': [[1.0, 'getprop']], 'trigger': 'console:/'}
        ring = ["[  600.000000] <6> init: starting service 'surfaceflinger'..."]
        wrapped = classify(ring, [], [], passive_console(recording, tap))
        self.assertEqual(['kernel-start', 'android-first-stage', 'android-surfaceflinger'], wrapped['stages'])
        self.assertEqual('android-surfaceflinger', wrapped['stage'])
        self.assertEqual(recording[:12].decode(), passive_console(recording, dict(tap, input_offset=12)))
        self.assertEqual(recording.decode(), passive_console(recording, None))
        self.assertEqual(recording.decode(), passive_console(recording, {'commands_sent': [], 'trigger': 'x'}))
        self.assertIn('android-boot-completed', classify([], [], [], passive_console(recording))['stages'])

    def test_vault_keeps_head_and_tail_of_long_logs(self):
        from Emulation.stock import LOG_KEEP, vault_logs
        self.assertEqual(32 << 20, LOG_KEEP)
        short = b'0123456789'
        medium = bytes(range(256)) * 60                        # 15,360 bytes: head + tail = whole log
        long = bytes(reversed(range(256))) * 100               # 25,600 bytes: the middle is missing
        entries, layout = vault_logs({'short.log': short, 'console.log': medium, 'mmio.log': long}, keep=10000)
        stored = dict(entries)
        self.assertEqual(['short.log', 'console.log', 'console.log.tail', 'mmio.log', 'mmio.log.tail'],
                         [name for name, _ in entries])
        self.assertEqual(short, stored['short.log'])
        self.assertNotIn('short.log', layout)
        self.assertEqual(medium, stored['console.log'] + stored['console.log.tail'])
        self.assertEqual({'bytes': 15360, 'head_bytes': 10000, 'tail_offset': 10000, 'missing_bytes': 0},
                         layout['console.log'])
        self.assertEqual(long[:10000], stored['mmio.log'])
        self.assertEqual(long[-10000:], stored['mmio.log.tail'])
        self.assertEqual({'bytes': 25600, 'head_bytes': 10000, 'tail_offset': 15600, 'missing_bytes': 5600},
                         layout['mmio.log'])
        exact = bytes(10000)
        self.assertEqual(([('exact.log', exact)], {}), vault_logs({'exact.log': exact}, keep=10000))

    def test_keep_awake_is_a_released_power_request(self):
        """KNOWN_ISSUES 59: --keep-awake only holds a power request during the run; disabled it does nothing."""
        from Emulation import stock
        with stock.KeepAwake(False) as awake:
            self.assertFalse(awake.enabled)
            self.assertFalse(awake.active)
        self.assertEqual((0x80000000, 0x00000001), (stock.KeepAwake.ES_CONTINUOUS, stock.KeepAwake.ES_SYSTEM_REQUIRED))
        source = (DEV / 'Emulation' / 'stock.py').read_text(encoding='utf-8')
        self.assertIn("parser.add_argument('--keep-awake', action='store_true',", source)
        self.assertIn("'host_keep_awake': getattr(self, 'keep_awake', False)}", source)
        self.assertIn('ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)', source)   # released

    def test_k706_bootargs_allowlist(self):
        from Emulation.stock import k706_bootargs
        original = ('earlycon=sprd_serial,0x70100000,115200n8 console=ttyS1,115200n8 loglevel=1 init=/init '
                    'root=/dev/ram0 rw androidboot.hardware=uis7862s_1h10 androidboot.serialno=SECRET123 '
                    'androidboot.auto.chipid=CHIP androidboot.auto.efuse=FUSE lcd_id=ID=0x1 rfboard.id=7 '
                    'androidboot.vbmeta.digest=abc androidboot.vbmeta.device_state=locked '
                    'androidboot.boot_devices=soc/soc:ap-apb/71400000.sdio')
        args = k706_bootargs(original)
        for secret in ('SECRET123', 'CHIP', 'FUSE', 'lcd_id', 'rfboard', 'loglevel=1'):
            self.assertNotIn(secret, args)
        for kept in ('androidboot.vbmeta.digest=abc', 'androidboot.boot_devices=soc/soc:ap-apb/71400000.sdio',
                     'console=ttyS1,115200n8', 'root=/dev/ram0', 'loglevel=8'):
            self.assertIn(kept, args)

    def test_qemu_sources_are_licensed_patches_and_sources(self):
        qemu = DEV / 'Emulation/QEMU'
        lock = json.loads((qemu / 'toolchain.lock.json').read_text(encoding='utf-8'))
        self.assertEqual('11.1.4', lock['qemu']['version'])
        self.assertTrue(lock['qemu']['url'].startswith('https://download.qemu.org/'))
        sources = [p for p in (qemu / 'src').rglob('*') if p.is_file()]
        self.assertTrue(sources)
        for path in sources:
            self.assertIn('SPDX-License-Identifier: GPL-2.0-or-later', path.read_text(encoding='utf-8'), path.name)
        patches = sorted((qemu / 'patches').glob('*.patch'))
        self.assertGreaterEqual(len(patches), 2)
        for patch in patches:
            body = patch.read_text(encoding='utf-8')
            self.assertTrue(body.startswith('From: '), patch.name)
            self.assertIn('diff --git a/', body)
            self.assertIn('SPDX-License-Identifier: GPL-2.0-or-later', body)
        suffixes = {p.suffix for p in qemu.rglob('*') if p.is_file()}
        self.assertFalse(suffixes & {'.exe', '.dll', '.bin', '.qcow2', '.img', '.o'})

    @unittest.skipUnless(shutil.which('git'), 'git applies the patch series')
    def test_a_changed_qemu_patch_is_replaced_under_later_ones(self):
        """Two patches of the series change neighbouring lines; then only the text above the first one changes."""
        sys.path.insert(0, str(DEV / 'Emulation/QEMU'))
        import k706qemu
        head = 'diff --git a/list b/list\n--- a/list\n+++ b/list\n'
        first = head + '@@ -1,3 +1,3 @@\n one\n-two\n+two changed\n three\n'
        second = head + '@@ -1,3 +1,4 @@\n one\n two changed\n+two and a half\n three\n'
        with tempfile.TemporaryDirectory() as folder:
            tree = Path(folder) / 'tree'
            tree.mkdir()
            (tree / 'list').write_text('one\ntwo\nthree\n', encoding='utf-8')
            series = {name: Path(folder) / name for name in ('0001-a.patch', '0002-b.patch')}
            series['0001-a.patch'].write_text(first, encoding='utf-8', newline='\n')
            series['0002-b.patch'].write_text(second, encoding='utf-8', newline='\n')
            state = {'patches': {}}
            both = 'one\ntwo changed\ntwo and a half\nthree\n'
            self.assertEqual(['0001-a.patch', '0002-b.patch'], k706qemu.update_patches(tree, state, series))
            self.assertEqual(both, (tree / 'list').read_text(encoding='utf-8'))
            self.assertEqual([], k706qemu.update_patches(tree, state, series))
            series['0001-a.patch'].write_text('From: someone\n---\n' + first, encoding='utf-8', newline='\n')
            with self.assertRaises(SystemExit):                 # what prepare did until 30 December 2026
                k706qemu.git_apply(tree, tree / '.k706-applied/0001-a.patch', reverse=True)
            self.assertEqual(['0001-a.patch', '0002-b.patch'], k706qemu.update_patches(tree, state, series))
            self.assertEqual(both, (tree / 'list').read_text(encoding='utf-8'))
            del series['0002-b.patch']
            self.assertEqual([], k706qemu.update_patches(tree, state, series))
            self.assertEqual('one\ntwo changed\nthree\n', (tree / 'list').read_text(encoding='utf-8'))

    def test_synthetic_userdata_ext4(self):
        from Emulation.userdata import BLOCK, INODES_PER_GROUP, UUID, has_super, make_ext4
        self.assertEqual([0, 1, 3, 5, 7, 9, 25, 27, 49, 81], [g for g in range(100) if has_super(g)])
        size = 600 * 1024 * 1024 + 1234                   # five groups, the last one partial; tail ignored
        blocks, summary = make_ext4(size)
        self.assertEqual(summary, make_ext4(size)[1])      # byte-for-byte reproducible
        self.assertEqual((153600, 5), (summary['blocks'], summary['groups']))
        sb = blocks[0][1024:2048]
        self.assertEqual((0xEF53, 1), struct.unpack_from('<HH', sb, 0x38))
        inodes, count, reserved, free_blocks, free_inodes = struct.unpack_from('<IIIII', sb, 0)
        self.assertEqual((5 * INODES_PER_GROUP, 153600, 0), (inodes, count, reserved))
        self.assertEqual((0x0008, 0x0042, 0x0063), struct.unpack_from('<III', sb, 0x5C))
        self.assertEqual(UUID, sb[0x68:0x78])
        sums = [0, 0]
        for group in range(5):
            block_bitmap, inode_bitmap, table, group_free, group_inodes, dirs, flags = \
                struct.unpack_from('<IIIHHHH', blocks[1], group * 32)
            self.assertEqual(BLOCK * 8 - group_free, sum(bin(b).count('1') for b in blocks[block_bitmap]))
            self.assertEqual(BLOCK * 8 - group_inodes, sum(bin(b).count('1') for b in blocks[inode_bitmap]))
            sums[0] += group_free
            sums[1] += group_inodes
            if group == 0:
                first_table = table
        self.assertEqual([free_blocks, free_inodes], sums)
        root = blocks[first_table][256:512]
        self.assertEqual((0o040755, 3), (struct.unpack_from('<H', root, 0)[0], struct.unpack_from('<H', root, 0x1A)[0]))
        directory, entries, position = blocks[struct.unpack_from('<I', root, 0x28)[0]], [], 0
        while position < BLOCK:
            ino, rec_len, name_len, kind = struct.unpack_from('<IHBB', directory, position)
            entries.append((ino, directory[position + 8:position + 8 + name_len].decode(), kind))
            position += rec_len
        self.assertEqual([(2, '.', 2), (2, '..', 2), (11, 'lost+found', 2)], entries)
        for group in (1, 3):
            backup = blocks[group * 32768][:1024]
            self.assertEqual(sb[:0x5A], backup[:0x5A])
            self.assertEqual(group, struct.unpack_from('<H', backup, 0x5A)[0])
        # Diagnostic fixture: one legacy persistent property file, nothing else changes
        from Emulation.userdata import FIXTURES
        self.assertEqual({'/property/persist.logd.logpersistd': b'logcatd'}, FIXTURES['ext4-logcat'])
        fixture_blocks, fixture = make_ext4(size, FIXTURES['ext4-logcat'])
        self.assertEqual((summary['free_inodes'] - 2, summary['free_blocks'] - 2),
                         (fixture['free_inodes'], fixture['free_blocks']))

        def entries_of(block):
            found, position = [], 0
            while position < BLOCK:
                ino, rec_len, name_len, kind = struct.unpack_from('<IHBB', block, position)
                found.append((ino, block[position + 8:position + 8 + name_len].decode(), kind))
                position += rec_len
            return found

        fixture_root = entries_of(fixture_blocks[fixture['root_block']])
        self.assertEqual((12, 'property', 2), fixture_root[-1])
        table = fixture_blocks[first_table]
        directory_block = struct.unpack_from('<I', table[11 * 256:12 * 256], 0x28)[0]
        self.assertEqual([(12, '.', 2), (2, '..', 2), (13, 'persist.logd.logpersistd', 1)],
                         entries_of(fixture_blocks[directory_block]))
        file_inode = table[12 * 256:13 * 256]
        self.assertEqual((0o100600, 7), (struct.unpack_from('<H', file_inode, 0)[0],
                                         struct.unpack_from('<I', file_inode, 4)[0]))
        self.assertEqual(b'logcatd', fixture_blocks[struct.unpack_from('<I', file_inode, 0x28)[0]][:7])

    def test_accelerated_k706_argv(self):
        """HVF/KVM path (Documentation/MACOS_ARM64.md): no EL3 firmware, host CPU, machine el3=off with the kernel
        entry and DTB address; TCG can take the same path with --no-el3; -icount stays TCG only."""
        from unittest import mock
        from Emulation import stock
        for name, value in (('load_stock', lambda firmware=None: (b'Image', b'rd.gz')),
                            ('Kallsyms', mock.Mock(from_image=lambda data: None))):
            patcher = mock.patch.object(stock, name, value)  # the private boot files are not needed here
            patcher.start()
            self.addCleanup(patcher.stop)
        run = stock.StockRun('k706', mcu='none', accel='hvf')
        run.overlay, run.relay, run.console_tap = 'run.qcow2', None, None
        argv = [str(item) for item in run.argv()]
        self.assertEqual((False, 'host'), (run.el3, run.cpu))
        self.assertIn('k706,el3=off,kernel-entry=0x80080000,dtb-addr=0x83000000', argv)
        self.assertEqual('hvf', argv[argv.index('-accel') + 1])
        self.assertNotIn('-bios', argv)
        tcg = stock.StockRun('k706', mcu='none', el3=False, mttcg=True)
        tcg.overlay, tcg.relay, tcg.console_tap = 'run.qcow2', None, None
        argv = [str(item) for item in tcg.argv()]
        self.assertEqual(('tcg,thread=multi', 'cortex-a55'), (argv[argv.index('-accel') + 1], tcg.cpu))
        self.assertNotIn('-bios', argv)
        classic = stock.StockRun('k706', mcu='none')
        classic.overlay, classic.relay, classic.console_tap = 'run.qcow2', None, None
        argv = [str(item) for item in classic.argv()]
        self.assertIn('-bios', argv)
        self.assertIn('k706', argv)
        with self.assertRaisesRegex(ValueError, 'icount needs TCG'):
            stock.StockRun('k706', mcu='none', accel='kvm', icount=True)
        with self.assertRaisesRegex(ValueError, 'el3=off needs'):
            stock.StockRun('vsm', el3=False)
        with self.assertRaisesRegex(ValueError, 'choose one'):
            stock.StockRun('k706', mcu='none', stop_marker='X', save_state='s', demo_snapshot='d-unused-name')

    def test_k706_el3_off_contract(self):
        """k706.c: el3=off drops the secure world, uses QEMU PSCI on the SMC conduit, powers secondaries off,
        sets CNTFRQ only under TCG and builds the GIC without security extensions; el3=on stays the default."""
        machine = (DEV / 'Emulation/QEMU/src/hw/arm/k706.c').read_text(encoding='utf-8')
        self.assertIn('kms->el3 = true;', machine)
        self.assertIn('"psci-conduit",\n                                    QEMU_PSCI_CONDUIT_SMC', machine)
        self.assertIn('"start-powered-off", n > 0', machine)
        self.assertRegex(machine, r'if \(tcg_enabled\(\)\) \{\s*object_property_set_int\(cpuobj, "cntfrq"')
        self.assertIn('"has-security-extensions", kms->el3', machine)
        self.assertIn('if (kms->el3) {\n        k706_create_secure_devices', machine)
        self.assertIn('hardware acceleration has no EL3; use el3=off', machine)
        self.assertIn('cpu->env.xregs[0] = kms->dtb_addr;', machine)
        self.assertIn('ARM_CPU_TYPE_NAME("host")', machine)
        script = (DEV / 'Emulation/QEMU/build-unix.sh').read_text(encoding='utf-8')
        self.assertIn('2ec793f6eb71425797906837e05f7539df2ba580810d5bcfcbb06f2dc9b07458', script)
        self.assertIn('--enable-hvf', script)
        self.assertIn('--enable-kvm', script)
        self.assertNotIn('\r', script)

    def test_dpu_refresh_rate_is_an_a10emu_setting(self):
        """W-51: sprd-dpu-r4p0.refresh-hz fixes the VSYNC period (0 = panel timing); stock.py passes it only for
        A10_EMU runs, refuses it for STOCK, records it in the demo descriptor and demo.py resumes with it."""
        from unittest import mock
        from Emulation import stock
        for name, value in (('load_stock', lambda firmware=None: (b'Image', b'rd.gz')),
                            ('Kallsyms', mock.Mock(from_image=lambda data: None))):
            patcher = mock.patch.object(stock, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        run = stock.StockRun('k706', mcu='none', graphics='swiftshader', adapt=('quiet-services',),
                             dpu_refresh_hz=15)
        run.overlay, run.relay, run.console_tap = 'run.qcow2', None, None
        argv = [str(item) for item in run.argv()]
        self.assertEqual('A10_EMU', run.configuration)
        self.assertEqual('-global', argv[argv.index('sprd-dpu-r4p0.refresh-hz=15') - 1])
        plain = stock.StockRun('k706', mcu='none', graphics='swiftshader', adapt=('quiet-services',))
        plain.overlay, plain.relay, plain.console_tap = 'run.qcow2', None, None
        self.assertFalse([item for item in map(str, plain.argv()) if 'refresh-hz' in item])
        with self.assertRaisesRegex(ValueError, 'STOCK keeps the panel timing'):
            stock.StockRun('k706', mcu='none', dpu_refresh_hz=15)
        qemu = DEV / 'Emulation/QEMU/src'
        dpu = (qemu / 'hw/display/sprd_dpu.c').read_text(encoding='utf-8')
        self.assertIn('DEFINE_PROP_UINT32("refresh-hz", SPRDDPUState, refresh_hz, 0)', dpu)
        self.assertRegex(dpu, r'if \(s->refresh_hz\) \{[^}]*return NANOSECONDS_PER_SECOND / s->refresh_hz;')
        self.assertIn('uint32_t refresh_hz;', (qemu / 'include/hw/display/sprd_dpu.h').read_text(encoding='utf-8'))
        source = (DEV / 'Emulation/stock.py').read_text(encoding='utf-8')
        self.assertIn("'dpu_refresh_hz': self.dpu_refresh_hz", source)
        demo = (DEV / 'Emulation/demo.py').read_text(encoding='utf-8')
        self.assertIn("sprd-dpu-r4p0.refresh-hz={machine['dpu_refresh_hz']}", demo)

    def test_bench_and_inventory_helpers(self):
        """Emulation/bench.py ends on a marker its own echo cannot match; Scripts/abi_inventory.py parsers."""
        from Emulation import bench
        script = '\n'.join(bench.COMMANDS)
        self.assertNotIn(bench.DONE_MARKER, script)
        self.assertTrue(bench.COMMANDS[-1].endswith('echo K706-BENCH-DONE-$((40+2))'))
        self.assertLess(script.index('e4() {'), script.index('tm emmc-read-4k e4'))
        # AArch32 probe (KNOWN_ISSUES 64): a 32-bit exec, the kernel's EL0 view and the 32-bit services
        for marker in ('bm aarch32-exec', 'bm aarch32-kernel', '32-bit EL0 Support', 'bm services32',
                       'init.svc.zygote_secondary'):
            self.assertIn(marker, script)
        self.assertLess(script.index('bm aarch32-exec'), script.index('bm boot-completed'))
        sys.path.insert(0, str(DEV / 'Scripts'))
        import abi_inventory
        self.assertEqual('elf32-arm', abi_inventory.elf_class(b'\x7fELF\x01' + b'\0' * 13 + struct.pack('<H', 40)))
        self.assertEqual('elf64-aarch64',
                         abi_inventory.elf_class(b'\x7fELF\x02' + b'\0' * 13 + struct.pack('<H', 183)))
        rc = ('service zygote_secondary /system/bin/app_process32 -Xzygote\n    class main\n'
              'on boot\n    start x\nservice bootanim /system/bin/bootanimation\n    class core animation\n'
              '    disabled\n')
        self.assertEqual([('zygote_secondary', '/system/bin/app_process32', ['main'], False),
                          ('bootanim', '/system/bin/bootanimation', ['core', 'animation'], True)],
                         [(s['name'], s['exec'], s['classes'], s['disabled']) for s in abi_inventory.services_of(rc)])

    def test_k706_qemu_models_contract(self):
        qemu = DEV / 'Emulation/QEMU'
        uart = (qemu / 'src/hw/char/sprd_uart.c').read_text(encoding='utf-8')
        # sprd_putc stores TXD with strb; the AP APB gate check comes first.
        self.assertRegex(uart, r'\.valid = \{\s*\.accepts = sprd_uart_accepts,\s*\.min_access_size = 1,')
        self.assertRegex(uart, r'value = s->lsr \| LSR_TX_OVER;')          # earlycon polls LSR bit 15
        machine = (qemu / 'src/hw/arm/k706.c').read_text(encoding='utf-8')
        for address in ('0x12000000', '0x32040000', '0x322e0000', '0x70000000', '0x70100000', '0x71400000'):
            self.assertIn(address, machine)
        systimer = (qemu / 'src/hw/timer/sprd_systimer.c').read_text(encoding='utf-8')
        self.assertIn('#define R_VALUE_SHDW    0x0c', systimer)
        glb = (qemu / 'src/hw/misc/sprd_glb.c').read_text(encoding='utf-8')
        glb_header = (qemu / 'src/include/hw/misc/sprd_glb.h').read_text(encoding='utf-8')
        self.assertIn('#define SPRD_GLB_SET_ALIAS  0x1000', glb_header)     # sprd_regmap_mmio_update_bits
        self.assertIn('#define SPRD_GLB_CLR_ALIAS  0x2000', glb_header)
        self.assertIn('#define SPRD_GLB_PD_OFF     7', glb_header)          # sprd_cam_pw_off waits for 7 << ctz
        self.assertIn('LOG_UNIMP', glb)                                     # unmodelled registers stay visible
        for token in ('K706_PD_MM_CTRL         0x24', 'K706_PD_MM_FORCE        0x02000000',
                      'K706_PD_MM_STATUS       0x10c', 'K706_PD_MM_STATUS_MASK  0x00ff0000'):
            self.assertIn(token, machine)
        sdhc = (qemu / 'patches/0002-hw-sd-sdhci-unisoc-sdhc-r11p1.patch').read_text(encoding='utf-8')
        for token in ('SDHCI_QUIRK_AUTO_CMD23', 'sdhci_send_auto_cmd23', 'SDHC_TRNS_ACMD23', 'SPRD_SDHC_RST_EMMC',
                      'SDHCI_QUIRK_ADMA2_V4_128BIT', 's->sdmasysad = sp->blkcnt32;'):
            self.assertIn(token, sdhc)
        build = (qemu / 'patches/0001-hw-arm-k706-machine-and-sprd-uart-build.patch').read_text(encoding='utf-8')
        self.assertIn("files('sprd_systimer.c')", build)
        self.assertIn("system_ss.add(when: 'CONFIG_K706', if_true: files('sprd_glb.c', 'sprd_i2c.c'))", build)
        self.assertIn("system_ss.add(when: 'CONFIG_K706', if_true: files('sprd_dpu.c', 'sprd_dsi.c'))", build)
        dpu = (qemu / 'src/hw/display/sprd_dpu.c').read_text(encoding='utf-8')
        dpu_header = (qemu / 'src/include/hw/display/sprd_dpu.h').read_text(encoding='utf-8')
        for token in ('SPRD_DPU_INT_EN         0x1e0', 'SPRD_DPU_INT_CLR        0x1e4',   # struct dpu_reg of dpu_r4p0
                      'SPRD_DPU_INT_STS        0x1e8', 'SPRD_DPU_INT_RAW        0x1ec',
                      'SPRD_DPU_CTRL_UPDATE    (1u << 2)', 'SPRD_DPU_INT_UPDATE     (1u << 4)',
                      'SPRD_DPU_INT_VSYNC      (1u << 5)', 'SPRD_DPU_MMU            0x800',
                      'SPRD_MMU_FIRST_VPN      0x1c', 'SPRD_DPU_GSP            0x1000'):
            self.assertIn(token, dpu_header)
        self.assertIn('LOG_UNIMP', dpu)                                     # unmodelled registers stay visible
        self.assertIn('no completion interrupt', dpu)                       # GSP and write-back never invented
        self.assertIn('LOG_UNIMP', (qemu / 'src/hw/display/sprd_dsi.c').read_text(encoding='utf-8'))
        for token in ('K706_AP_AHB             0x20100000', 'K706_DPU                0x20300000',
                      'K706_DSI                0x20400000', 'K706_AON_PWM            0x32260000',
                      'K706_SPI_GSP            26', 'K706_SPI_DPU            27', 'K706_SPI_DSI0           30',
                      'K706_SPI_DSI1           31', 'K706_DPI_CLOCK_HZ       76800000'):
            self.assertIn(token, machine)
        self.assertIn("'--disable-plugins'", (qemu / 'k706qemu.py').read_text(encoding='utf-8'))
        fallback = (qemu / 'patches/0003-scripts-symlink-install-tree-windows-fallback.patch').read_text(encoding='utf-8')
        self.assertIn('ERROR_PRIVILEGE_NOT_HELD = 1314', fallback)

    def test_console_tap_types_commands_after_trigger(self):
        import socket
        from Emulation.console_tap import ConsoleTap
        tap = ConsoleTap(['getprop ro.debuggable'], trigger='console:/')
        tap.start()
        host, port = tap.endpoint.split(':')[1:]
        typed = bytearray()
        with socket.create_connection((host, int(port)), timeout=10) as guest:
            guest.settimeout(0.2)
            guest.sendall(b'[    1.0] kernel line\r\n')
            time.sleep(0.3)
            self.assertEqual(b'', typed)                                 # nothing typed before the trigger
            guest.sendall(b'console:/ $ ')
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not typed.endswith(b'\n') or len(typed) < 5:
                try:
                    typed.extend(guest.recv(4096))
                except socket.timeout:
                    if time.monotonic() > deadline:
                        break
        summary = tap.stop()
        self.assertEqual(b'\ngetprop ro.debuggable\n', bytes(typed))
        self.assertEqual(b'[    1.0] kernel line\r\nconsole:/ $ ', bytes(tap.data))
        self.assertEqual((True, 0, None), (summary['connected'], summary['commands_pending'], summary['error']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows 8.3 short names')
    def test_dexinfo_tables(self):
        """Scripts/dexinfo.py: LEB128 and Dalvik instruction lengths used to walk original bytecode."""
        sys.path.insert(0, str(DEV / 'Scripts'))
        import dexinfo
        self.assertEqual((0x7F, 1), dexinfo.uleb128(bytes([0x7F]), 0))
        self.assertEqual((0x80, 2), dexinfo.uleb128(bytes([0x80, 0x01]), 0))
        self.assertEqual((624485, 3), dexinfo.uleb128(bytes([0xE5, 0x8E, 0x26]), 0))
        expected = {0x00: 1, 0x0e: 1, 0x12: 1, 0x13: 2, 0x14: 3, 0x18: 5, 0x1a: 2, 0x1b: 3, 0x22: 2, 0x26: 3,
                    0x2b: 3, 0x38: 2, 0x52: 2, 0x60: 2, 0x6e: 3, 0x74: 3, 0x90: 2, 0xb0: 1, 0xd0: 2, 0xd8: 2,
                    0xfa: 4, 0xfc: 3, 0xfe: 2}
        self.assertEqual(expected, {op: dexinfo.LENGTHS[op] for op in expected})
        with self.assertRaises(ValueError):
            dexinfo.Dex(b'not a dex file')

    def test_device_state_names_and_profiles(self):
        """Warm-boot states: validated names, profiles inferred from the layers below a run overlay."""
        from Emulation import emmc
        for bad in ('', 'Upper', 'has space', '-lead', 'x' * 49, '../escape'):
            with self.assertRaises(Exception):
                emmc.state_paths(bad)
        image, meta = emmc.state_paths('first-boot-1')
        self.assertEqual(('k706-state-first-boot-1.qcow2', 'k706-state-first-boot-1.json'), (image.name, meta.name))
        chain = [('x/stock-gfx-swiftshader-ext4-silent.qcow2', 'qcow2'), ('x/stock-userdata-ext4-silent.qcow2', 'qcow2'),
                 ('x/stock-base.qcow2', 'qcow2')]
        self.assertEqual(('ext4-silent', 'swiftshader'), emmc.infer_profiles(chain))
        self.assertEqual(('blank', 'mali'), emmc.infer_profiles([('x/stock-base.qcow2', 'qcow2')]))

    def test_windres_wrapper_rewrites_spaced_paths(self):
        import importlib.util
        import os
        spec = importlib.util.spec_from_file_location('k706_windres', DEV / 'Emulation/QEMU/tools/k706-windres.py')
        wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wrapper)
        self.assertEqual('-Iplain/dir', wrapper.rewrite('-Iplain/dir'))
        with tempfile.TemporaryDirectory(dir=DEV / 'Tests') as folder:
            spaced = Path(folder) / 'with space'
            spaced.mkdir()
            rewritten = wrapper.rewrite('-I' + str(spaced))
            if ' ' in rewritten:
                self.skipTest('8.3 names are disabled on this volume')
            self.assertTrue(rewritten.startswith('-I') and '\\' not in rewritten)
            self.assertTrue(os.path.samefile(rewritten[2:], spaced))

@unittest.skipUnless((LOCAL / 'Firmware.zip').is_file() and (LOCAL / 'S3.zip').is_file(), 'private lab inputs')
class StockBaselineTests(unittest.TestCase):
    """Original 4.14.133 Image and the private Session 3 receipts (Local/S3.zip)."""

    @classmethod
    def setUpClass(cls):
        with zipfile.ZipFile(LOCAL / 'Firmware.zip') as archive:
            cls.image = archive.read('boot/Image')
        cls.receipts = {}
        with zipfile.ZipFile(LOCAL / 'S3.zip') as archive:
            for name in archive.namelist():
                if name.startswith('stock/') and name.endswith('/result.json'):
                    cls.receipts[name] = json.loads(archive.read(name))

    def latest(self, profile, icount=None, count=1):
        runs = [(int(re.search(r'-(\d+)/result\.json$', name).group(1)), r) for name, r in self.receipts.items()
                if r.get('profile') == profile and r.get('error') is None and 'stage' in r
                and (icount is None or r.get('icount') == icount)]
        self.assertGreaterEqual(len(runs), count, profile)
        return [r for _, r in sorted(runs, key=lambda item: item[0])][-count:]

    def test_stock_symbols(self):
        self.assertEqual(known('boot/Image'), hashlib.sha256(self.image).hexdigest())
        table = Kallsyms.from_image(self.image)
        self.assertEqual((89609, 256, 8), (table.layout.count, table.layout.alignment, table.layout.marker_width))
        self.assertEqual('sprd_sip_svc_init+0x48', table.symbolize(table.lookup('sprd_sip_svc_init') + 0x48))
        self.assertEqual(1 << 20, table.lookup('log_next_idx') - table.lookup('__log_buf'))

    def test_vsm_receipt_reaches_first_stage(self):
        run = self.latest('vsm')[0]
        self.assertEqual(('android-first-stage', 'missing-peripheral-model'), (run['stage'], run['failure_class']))
        self.assertIn('metadata, super', run['blocker'])
        self.assertTrue(any('init: init first stage started!' in line for line in run['dmesg']))
        self.assertTrue(any('sprd_sip: SPRD SIP SVC PERF:v-1.0 detected' in line for line in run['dmesg']))
        sip = [line for line in run['vsm_log'] if 'sip-unmodelled' in line]
        self.assertTrue(sip)
        self.assertTrue(all(line.endswith('-> ffffffffffffffff sip-unmodelled') for line in sip))
        self.assertTrue(any('fid=0000000084000000' in line and '-> 0000000000010000 psci' in line
                            for line in run['vsm_log']))

    def test_icount_runs_are_identical(self):
        first, second = self.latest('vsm', icount=True, count=2)
        self.assertEqual(first['inputs'], second['inputs'])
        self.assertEqual(first['dmesg'], second['dmesg'])
        self.assertEqual(first['vsm_log'], second['vsm_log'])
        self.assertGreater(len(first['dmesg']), 300)

    def test_negative_control_without_monitor(self):
        run = self.latest('no-monitor')[0]
        self.assertEqual('emulator-limitation', run['failure_class'])
        self.assertIn('sprd_sip_svc_init', run['blocker'])
        self.assertEqual(0, run['smc_calls'])
        self.assertNotIn('android-first-stage', run['stages'])
        self.assertTrue(any('LR is at sprd_sip_svc_init+0x48' in line for line in run['dmesg']))

    def test_k706_dtb_from_original(self):
        from Emulation.stock import derive_k706_dtb, load_runtime_dtb, K706_KEEP, K706_REMOVE
        blob, edits = derive_k706_dtb(load_runtime_dtb(), 2 << 30, 4, 793786)
        tree = fdt.Tree.parse(blob)
        self.assertFalse(tree.root.has('serial-number'))
        args = tree.find('/chosen').text('bootargs')
        for key in ('androidboot.serialno', 'chipid', 'efuse', 'lcd_id', 'lcd_base', 'lcd_size', 'rfboard',
                    'pmic.chipid'):
            self.assertNotIn(key, args)
        self.assertIn('androidboot.boot_devices=soc/soc:ap-apb/71400000.sdio', args)
        self.assertIn('lcd_name=hx8279_sl101pm32d1720_b06_wuxga', args)      # consumed by the kernel's sprd_panel
        enabled = {p for p, n in tree.root.walk() if n.has('compatible') and n.text('status') != 'disabled'}
        self.assertTrue(set(K706_KEEP) <= enabled)
        self.assertEqual({'cpu@0', 'cpu@100', 'cpu@200', 'cpu@300'}, {c.name for c in tree.find('/cpus').children})
        clock = struct.unpack('>I', tree.find('/k706-clk26m').get('phandle'))[0]
        self.assertEqual([clock] * 3, tree.find('/soc/ap-apb/serial@70000000').cells('clocks'))
        self.assertEqual([clock] * 3, tree.find('/soc/ap-apb/sdio@71400000').cells('clocks'))
        ahb = struct.unpack('>I', tree.find('/k706-clk-mm-ahb').get('phandle'))[0]
        mtx = struct.unpack('>I', tree.find('/k706-clk-mm-mtx').get('phandle'))[0]
        self.assertEqual([clock, clock, ahb, clock, mtx, clock, clock], tree.find('/soc/mm/mm_domain').cells('clocks'))
        for name in ('/k706-clk-mm-ahb', '/k706-clk-mm-mtx'):      # sprd_campw_probe needs a parent
            self.assertEqual('fixed-factor-clock', tree.find(name).text('compatible'))
            self.assertEqual([clock], tree.find(name).cells('clocks'))
        self.assertIn('/soc/mm/mm_domain', enabled)
        self.assertFalse(tree.find('/soc/ap-apb/sdio@71400000').has('vmmc-supply'))
        self.assertEqual('sprd,sdhc-r11p1', tree.find('/soc/ap-apb/sdio@71400000').text('compatible'))
        self.assertEqual(['/soc/aon/mailbox@320a0000'], list(K706_REMOVE))
        self.assertIsNone(tree.find('/soc/aon/mailbox@320a0000'))
        self.assertTrue(any('mbox_init' in e for e in edits))
        self.assertTrue(any('disabled' in e for e in edits))
        # display profile (default dpu): original display nodes kept, fixed clocks, original DPU node (boot-loader
        # handoff emulated by the DPU model); dpu-reset adds sprd,initial-stop-state (control)
        from Emulation.stock import K706_DISPLAY_KEEP, K706_DISPLAY_CLOCKS
        self.assertTrue(set(K706_DISPLAY_KEEP) | {'/ion'} <= enabled)
        dpu = tree.find('/soc/ap-ahb/dpu@20300000')
        self.assertFalse(dpu.has('sprd,initial-stop-state'))
        phandle = {name: struct.unpack('>I', tree.find('/' + name).get('phandle'))[0] for name, _ in K706_DISPLAY_CLOCKS}
        sources = [phandle[name] for name, _ in K706_DISPLAY_CLOCKS[:7]]
        self.assertEqual(sources + [phandle['k706-clk-384m'], phandle['k706-clk-dpi'], clock], dpu.cells('clocks'))
        self.assertEqual([76800000], tree.find('/k706-clk-dpi').cells('clock-frequency'))
        self.assertEqual(['clk_parent'] + [f'clk_pwm{i}{s}' for i in range(4) for s in ('', '_eb')],
                         tree.find('/soc/aon/pwm@32260000').strings('clock-names'))
        self.assertTrue(any('original node kept' in e for e in edits))
        blob_reset, edits_reset = derive_k706_dtb(load_runtime_dtb(), 2 << 30, 4, 793786, display='dpu-reset')
        self.assertTrue(fdt.Tree.parse(blob_reset).find('/soc/ap-ahb/dpu@20300000').has('sprd,initial-stop-state'))
        self.assertTrue(any('initial-stop-state added' in e for e in edits_reset))
        blob_none, _ = derive_k706_dtb(load_runtime_dtb(), 2 << 30, 4, 793786, display='none')
        tree_none = fdt.Tree.parse(blob_none)
        enabled_none = {p for p, n in tree_none.root.walk() if n.has('compatible') and n.text('status') != 'disabled'}
        self.assertFalse(set(K706_DISPLAY_KEEP) & enabled_none)          # negative control: no DRM device
        self.assertIn('/ion', enabled_none)

    def test_k706_display_binds_original_drm(self):
        runs = [r for r in self.k706_runs('ext4') if r.get('display') in ('dpu', 'dpu-reset')
                and any('initial-stop-state added' in e for e in r.get('dtb_edits', []))]
        if not runs:
            self.skipTest('no k706 run with the display profile yet')
        text = self.console(runs[-1])
        for marker in ('[drm] DPU is not initialized before entering kernel', 'bound 20300000.dpu',
                       'bound 20400000.dsi', 'bound sprd-gsp', '[drm] Initialized sprd 1.0.0',
                       '[drm] panel driver probe success', 'vcom_pwm_probe: success probed!'):
            self.assertIn(marker, text)
        self.assertNotIn('Synchronous External Abort', text)

    def test_k706_display_none_negative_control(self):
        runs = [r for r in self.k706_runs('ext4') if r.get('display') == 'none']
        if not runs:
            self.skipTest('no k706 run with --display none yet')
        text = self.console(runs[-1])
        self.assertNotIn('[drm] Initialized sprd', text)                     # display nodes disabled
        self.assertRegex(text, r"vendor\.hwcomposer-2-1' \(pid \d+\) exited with status 1")

    def test_k706_display_hwc_then_mali(self):
        runs = [r for r in self.k706_runs('ext4') if r.get('display') == 'dpu'
                and r.get('graphics', {}).get('profile', 'STOCK_MALI') == 'STOCK_MALI'
                and '/local/tmp/k706-logcat.txt' in r.get('data', {}).get('files', {})]
        if not runs:
            self.skipTest('no display run with a logcat file yet')
        run = runs[-1]
        with zipfile.ZipFile(LOCAL / 'S3.zip') as archive:
            logcat = archive.read(run['token'] + 'data/local/tmp/k706-logcat.txt').decode('utf-8', 'replace')
        text = self.console(run)
        # the original HWC 2.1 now finds the DRM device and stays up ...
        self.assertIn('SprdDrm:: Init success', logcat)
        self.assertNotIn('Init HWComposer failed', logcat)
        self.assertNotRegex(text, r"vendor\.hwcomposer-2-1' \(pid \d+\) exited")
        # ... and the next blocker is the GPU: no Mali kbase device behind the original EGL driver
        self.assertIn('SurfaceFlinger is starting', logcat)
        self.assertIn('loaded /vendor/lib64/egl/libGLES_mali.so', logcat)
        self.assertIn('Failed creating base context during opening of kernel driver', logcat)
        self.assertRegex(text, r"Service 'surfaceflinger' \(pid \d+\) received signal 11")

    def test_emmc_base_receipt(self):
        with zipfile.ZipFile(LOCAL / 'S3.zip') as archive:
            names = sorted(n for n in archive.namelist() if n.startswith('emmc/') and n.endswith('result.json'))
            bases = [json.loads(archive.read(n)) for n in names]
            bases = [r for r in bases if 'regions_verified' in r]     # userdata-layer receipts are separate
            self.assertTrue(bases)
            result = bases[-1]
        sys.path.insert(0, str(DEV / 'Scripts'))
        from Emulation.emmc import plan
        total, size, items = plan()
        self.assertEqual(49, result['regions_verified'])
        self.assertEqual(len(items), result['regions_verified'])
        self.assertEqual(size, result['virtual_size'])
        self.assertEqual(8 * 1024 * 1024 + total * 512, size)
        self.assertIn('userdata (zero)', result['synthetic'])
        self.assertNotIn('userdata', [name for name, _, _, _ in items])

    def test_userdata_layer_matches_generator(self):
        from Emulation import userdata
        if not userdata.LAYER.is_file():
            self.skipTest('userdata layer not built')
        layer = userdata.verify()
        offset, partition = userdata.userdata_region()
        expected = (partition - userdata.CRYPT_FOOTER) // userdata.BLOCK * userdata.BLOCK
        self.assertEqual(expected, layer['filesystem']['bytes'])
        self.assertEqual(offset, layer['partition_offset'])
        self.assertLess(layer['allocated_bytes'], 256 * 1024 ** 2)

    def test_postmortem_data_reader(self):
        from Emulation import datafs
        overlay = LOCAL / 'k706-qemu/runs/last-stock.qcow2'
        if not overlay.is_file():
            self.skipTest('no k706 run overlay')
        if k706_qemu_running():
            self.skipTest('the run overlay is being written by a running k706 QEMU')
        image, fs = datafs.open_data(overlay)
        try:
            chain = image.chain()[1:]
            userdata_layers = [name for name in chain if name.startswith('stock-userdata-')]
            if not userdata_layers:
                self.skipTest('last run used blank userdata')
            # run overlay -> optional device states (W-38) -> optional graphics profile layer (W-33)
            # -> synthetic userdata layer -> verified base
            graphics = [name for name in chain if name.startswith('stock-gfx-')]
            states = [name for name in chain if name.startswith('k706-state-')]       # warm boot (W-38)
            self.assertEqual(states + graphics + userdata_layers + ['stock-base.qcow2'], chain)
            self.assertEqual(1, len(userdata_layers))
            kind = userdata_layers[0][len('stock-userdata-'):-len('.qcow2')]
            self.assertTrue(all(name.endswith(f'-{kind}.qcow2') for name in graphics))
            self.assertEqual(0xEF53, struct.unpack_from('<H', fs.read(1024, 1024), 56)[0])
            names = {path for path, _, _ in fs.paths()}
            self.assertIn('/lost+found', names)
        finally:
            image.close()

    def test_device_state_save_warm_overlay_and_tamper(self):
        """W-38 warm boot: a frozen run overlay becomes a verified, read-only backing for later runs."""
        import os
        import stat as stat_module
        from Emulation import emmc
        if not emmc.QEMU_IMG.is_file():
            self.skipTest('qemu-img not installed')
        original_states, original_base = emmc.STATES, emmc.BASE_IMAGE
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
            folder = Path(folder)
            emmc.STATES, emmc.BASE_IMAGE = folder / 'states', folder / 'stock-base.qcow2'
            try:
                emmc.qemu_img('create', '-f', 'qcow2', emmc.BASE_IMAGE, '1M')
                layer = folder / 'stock-userdata-ext4-silent.qcow2'
                emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', emmc.BASE_IMAGE, layer)
                run_overlay = folder / 'last-stock.qcow2'
                emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', layer, run_overlay)
                saved = emmc.save_state('unit-test', run_overlay, {'token': 'stock/k706-0/'})
                self.assertEqual(('ext4-silent', 'mali'), (saved['userdata'], saved['graphics']))
                self.assertEqual([str(layer), str(emmc.BASE_IMAGE)], [entry['path'] for entry in saved['layers']])
                self.assertIn('sha256', saved['layers'][0])
                self.assertIn('mtime_ns', saved['layers'][1])                     # the base is not re-hashed
                image = Path(saved['image'])
                self.assertFalse(os.access(image, os.W_OK))
                with self.assertRaisesRegex(Exception, 'already exists'):
                    emmc.save_state('unit-test', run_overlay, {})
                child, description = emmc.state_overlay(folder / 'warm.qcow2', 'unit-test')
                self.assertEqual([str(image), str(layer), str(emmc.BASE_IMAGE)],
                                 [path for path, _ in emmc.backing_chain(child)])
                self.assertEqual(['unit-test'], [state['name'] for state in emmc.list_states()])
                emmc.qemu_img('create', '-f', 'qcow2', '-o', 'cluster_size=4096', '-F', 'qcow2', '-b',
                              emmc.BASE_IMAGE, layer)                                # a rebuilt layer below
                with self.assertRaisesRegex(Exception, 'layer below state unit-test changed'):
                    emmc.load_state('unit-test')
                os.chmod(image, stat_module.S_IREAD | stat_module.S_IWRITE)
                with open(image, 'ab') as handle:
                    handle.write(b'\0')
                with self.assertRaisesRegex(Exception, 'state unit-test changed since it was saved'):
                    emmc.load_state('unit-test')
            finally:
                emmc.STATES, emmc.BASE_IMAGE = original_states, original_base
                for path in folder.rglob('*'):
                    os.chmod(path, stat_module.S_IREAD | stat_module.S_IWRITE)

    def test_original_system_server_adds_qf_audio_service(self):
        """E-S3-QF-SYSTEMSERVER: the original SystemServer registers the QF audio service before InputManager."""
        if not (LOCAL / 'Firmware.zip').is_file():
            self.skipTest('original firmware not available')
        sys.path.insert(0, str(DEV / 'Scripts'))
        import dexinfo
        from Emulation.graphics import ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            services = system.read(system.inode(system.lookup('/system/framework/services.jar')))
            framework = system.read(system.inode(system.lookup('/system/framework/framework.jar')))
        finally:
            system.source.close()
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
            (Path(folder) / 'services.jar').write_bytes(services)
            (Path(folder) / 'framework.jar').write_bytes(framework)
            dex, server = dexinfo.find_class(dexinfo.load(Path(folder) / 'services.jar'),
                                             'Lcom/android/server/SystemServer;')
            frameworks = dexinfo.load(Path(folder) / 'framework.jar')
        code = next(code for index, _, code in dex.methods(server['class_data'])
                    if '->startOtherServices()' in dex.method(index))
        refs = [(kind, target) for _, kind, target in dex.references(code)]
        at = refs.index(('const-string', "'StartQFAudioService'"))
        self.assertEqual([('invoke-static', 'Lcom/android/server/SystemServer;->traceBeginAndSlog(Ljava/lang/String;)V'),
                          ('new-instance', 'Landroid/qf/os/QFAudioService;'),
                          ('invoke-direct', 'Landroid/qf/os/QFAudioService;-><init>(Landroid/content/Context;)V'),
                          ('const-string/jumbo', "'qfaudio'"),
                          ('invoke-static', 'Landroid/os/ServiceManager;->addService(Ljava/lang/String;Landroid/os/IBinder;)V'),
                          ('invoke-static', 'Lcom/android/server/SystemServer;->traceEnd()V'),
                          ('const-string', "'StartInputManagerService'")], refs[at + 1:at + 8])
        _, audio = dexinfo.find_class(frameworks, 'Landroid/qf/os/QFAudioService;')
        self.assertEqual('Landroid/qf/os/IQFAudioService$Stub;', audio['super'])

    def test_original_init_routes_main_thread_property_set_through_its_socket(self):
        """E-S3-INIT-DEADLOCK (static): StartPropertyService swaps init's property_set for the socket client."""
        if not (LOCAL / 'Firmware.zip').is_file():
            self.skipTest('original firmware not available')
        import lzma
        from Emulation.graphics import afbc, ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            binary = system.read(system.inode(system.lookup('/system/bin/init')))
        finally:
            system.source.close()
        elf = swiftshader.Elf(binary)
        section = next(s for s in elf.sections if s['label'] == '.gnu_debugdata')
        mini = lzma.decompress(binary[section['offset']:section['offset'] + section['size']])
        mini_elf = swiftshader.Elf(mini)
        symtab = next(s for s in mini_elf.sections if s['type'] == 2)
        names = mini_elf.sections[symtab['link']]['offset']
        symbols = {}
        for position in range(symtab['offset'], symtab['offset'] + symtab['size'], 24):
            name_offset, info, _, _, value, size = struct.unpack_from('<IBBHQQ', mini, position)
            symbols[mini_elf.cstr(names + name_offset)] = value
        self.assertIn(b'init_dedicated_recv_socket', binary)
        self.assertIn('_ZN7android4initL21PropertyServiceThreadEv', symbols)
        start_service = symbols['_ZN7android4init20StartPropertyServiceEPi']
        self.assertEqual(0x601e8, start_service)

        def word(address):
            offset = afbc.file_offset(elf, address)
            return struct.unpack_from('<I', binary, offset)[0]

        # socketpair(AF_UNIX, SOCK_SEQPACKET, 0, ...): created before init.rc raises max_dgram_qlen
        self.assertEqual(('const', {'rd': 0, 'value': 1}), afbc.decode(word(0x6029c), 0x6029c))
        self.assertEqual(('const', {'rd': 1, 'value': 5}), afbc.decode(word(0x602a0), 0x602a0))
        # x23 = &property_set (GOT), then property_set = lambda calling android::base::SetProperty
        self.assertEqual(('const', {'rd': 23, 'value': 0xb0000}), afbc.decode(word(0x60208), 0x60208))
        self.assertEqual(('load', {'rd': 23, 'rn': 23, 'offset': 0x128}), afbc.decode(word(0x6020c), 0x6020c))
        got = struct.unpack_from('<Q', binary, afbc.file_offset(elf, 0xb0128))[0]
        self.assertEqual(symbols['_ZN7android4init12property_setE'], got)
        self.assertEqual(('const', {'rd': 8, 'value': 0x62000}), afbc.decode(word(0x60370), 0x60370))
        self.assertEqual(('add', {'rd': 8, 'rn': 8, 'imm': 0x484}), afbc.decode(word(0x60374), 0x60374))
        self.assertEqual(('store', {'rt': 8, 'rn': 23, 'offset': 0, 'size': 8}), afbc.decode(word(0x60378), 0x60378))
        lambda_name = next(name for name, value in symbols.items() if value == 0x62484 and 'StartPropertyService' in name)
        self.assertIn('invoke', lambda_name)

    def k706_runs(self, userdata):
        runs = [(int(re.search(r'-(\d+)/result\.json$', name).group(1)), r) for name, r in self.receipts.items()
                if r.get('profile') == 'k706' and r.get('error') is None
                and r.get('emmc', {}).get('userdata') == userdata]
        return [r for _, r in sorted(runs, key=lambda item: item[0])]

    def console(self, run):
        with zipfile.ZipFile(LOCAL / 'S3.zip') as archive:
            return archive.read(run['token'] + 'console.log').decode('utf-8', 'replace')

    def test_k706_original_android_reaches_zygote(self):
        runs = [r for r in self.k706_runs('ext4') if max(s['t'] for s in r['samples']) >= 290]
        self.assertTrue(runs)
        run = runs[-1]
        with zipfile.ZipFile(LOCAL / 'S3.zip') as archive:
            recording = archive.read(run['token'] + 'console.log')
        stages = classify(run['dmesg'], run['vsm_log'], run.get('frames', []),
                          passive_console(recording, run.get('console_tap')))['stages']
        for stage in ('kernel-emmc', 'kernel-gpt', 'android-super-mapped', 'android-first-stage-mount',
                      'android-second-stage', 'android-zygote'):
            self.assertIn(stage, stages)
        text = self.console(run)
        for marker in ('mmcblk0: mmc0:0001', 'mmcblk0: p1 ', 'Created logical partition system on device /dev/block/dm-',
                       "Switching root to '/system'", 'init second stage started',
                       'on /data with fs_type=ext4 instead of f2fs', "starting service 'zygote'"):
            self.assertIn(marker, text)
        self.assertNotIn('timed out sending r/w cmd', text)          # Auto CMD23 removed the CMD18 timeouts
        self.assertNotIn('Synchronous External Abort', text)

    def test_k706_blank_userdata_negative_control(self):
        runs = self.k706_runs('blank')
        self.assertTrue(runs)
        text = self.console(runs[-1])
        self.assertIn('Invalid ext4 superblock', text)
        self.assertIn('fs_mgr_mount_all returned an error', text)
        self.assertNotIn("starting service 'zygote'", text)

    def test_vsm_build_reproduces_executed_monitor(self):
        from Emulation.stock import DTB_ADDR, KERNEL_ADDR, build_vsm, llvm_tools, patch_vsm
        if not llvm_tools()['clang'].is_file():
            self.skipTest('LLVM cross toolchain not installed')
        with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as one, tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as two:
            first, _ = build_vsm(one)
            second, _ = build_vsm(two)
        self.assertEqual(first, second)
        self.assertEqual(b'K706VSM2', first[0x40:0x48])
        executed = self.latest('vsm')[0]['inputs']['vsm.bin']
        self.assertEqual(executed, hashlib.sha256(patch_vsm(first, KERNEL_ADDR, DTB_ADDR)).hexdigest())


class McuLinkTests(unittest.TestCase):
    """Raw relay to the ORIGINAL QF05 firmware (Emulation/mcu_link.py), as wired to ttyS0 by --mcu firmware."""

    def test_raw_relay_carries_original_firmware_bytes(self):
        import socket
        from Emulation.mcu_link import McuRelay
        relay = McuRelay()
        relay.start()
        host, port = relay.endpoint.split(':')[1:]
        received, wake = bytearray(), command('wake')
        ack = bytes([0x02]) + wake.body[1:]                     # TYPE 2 "ACK candidate" for the same class/id

        def frames():
            return [f.body for f in Decoder('rx').push(bytes(received))]

        def pump(client, until, condition):
            while time.monotonic() < until and not condition():
                try:
                    chunk = client.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                received.extend(chunk)

        with socket.create_connection((host, int(port)), timeout=30) as client:
            client.settimeout(0.5)
            pump(client, time.monotonic() + 30, lambda: any(b[:2] == b'\x01\xb1' for b in frames()))
            client.sendall(wake.encode())
            pump(client, time.monotonic() + 60, lambda: ack in frames())
        summary = relay.stop()
        bodies = frames()
        self.assertTrue(any(b[:2] == b'\x01\xb1' for b in bodies))  # spontaneous firmware report, CID B1
        self.assertIn(ack, bodies)
        self.assertEqual((len(wake.encode()), len(received)),
                         (summary['guest_to_mcu_bytes'], summary['mcu_to_guest_bytes']))
        self.assertEqual(('budget', None, 0), (summary['firmware_end'], summary['error'],
                                                 summary['unsupported_accesses']))


    @staticmethod
    def stalled_clock(machine, stall_on_call):
        """Simulated host suspension: on the given Unicorn slice the wall clock jumps 120 s, the thread CPU time
        does not (as when Windows suspends the bench process). Returns the patcher of the module clock."""
        from unittest import mock
        from MCU import runtime
        real_monotonic, offset, calls = time.monotonic, [0.0], [0]
        real_start = machine.uc.emu_start

        def emu_start(*args, **kwargs):
            result = real_start(*args, **kwargs)
            calls[0] += 1
            if calls[0] == stall_on_call:
                offset[0] += 120.0
            return result

        machine.uc.emu_start = emu_start
        return mock.patch.object(runtime.time, 'monotonic', lambda: real_monotonic() + offset[0])

    def drive_firmware(self, stall_on_call=None, slices=24, inject_at=4):
        """Original firmware after its boot: a wake frame injected at a fixed instruction count, fixed slices;
        returns the UART transmissions with their instruction counts, the end states and the final state."""
        from MCU import runtime
        machine = runtime.Machine(runtime.FIXTURE, 31)
        machine.advance(3600000)
        self.assertEqual('budget', machine.end)
        uart, log, ends = machine.uarts[0], [], []
        cursor = len(uart.tx)
        patcher = self.stalled_clock(machine, stall_on_call) if stall_on_call else None
        if patcher:
            patcher.start()
        try:
            for index in range(slices):
                if index == inject_at:
                    uart.inject(bytearray(command('wake').encode()), machine.instructions)
                machine.advance(60000)
                ends.append(machine.end)
                if len(uart.tx) > cursor:
                    log.append((machine.instructions, bytes(uart.tx[cursor:]).hex()))
                    cursor = len(uart.tx)
        finally:
            if patcher:
                patcher.stop()
        registers = [machine.uc.reg_read(getattr(runtime.arm, 'UC_ARM_REG_' + name))
                     for name in ('R0', 'R1', 'R2', 'R3', 'R4', 'R5', 'R6', 'R7', 'R12', 'SP', 'LR', 'PC', 'XPSR')]
        sram = hashlib.sha256(bytes(machine.uc.mem_read(runtime.SRAM, 8192))).hexdigest()
        return {'log': log, 'ends': ends, 'instructions': machine.instructions, 'registers': registers,
                'sram': sram, 'stalls': list(getattr(machine, 'host_stalls', []))}

    def test_host_stall_pauses_firmware_without_loss(self):
        """W-45, KI 59: a suspended host only pauses the original firmware: the same bytes at the same instruction
        counts, in the same order, and the same final CPU and SRAM state as without the stall."""
        reference = self.drive_firmware()
        stalled = self.drive_firmware(stall_on_call=60)
        self.assertEqual(['budget'] * len(reference['ends']), stalled['ends'])
        self.assertTrue(reference['log'])                                             # the firmware answered
        self.assertEqual(reference['log'], stalled['log'])
        self.assertEqual((reference['instructions'], reference['registers'], reference['sram']),
                         (stalled['instructions'], stalled['registers'], stalled['sram']))
        # the simulated 120 s stall is recorded; a busy host can add real stalls of its own (> 5 s), which
        # change nothing in the firmware's output either
        simulated = [stall for stall in stalled['stalls'] if stall['stall_s'] >= 100]
        self.assertEqual(1, len(simulated))
        self.assertTrue(all(stall['stall_s'] < 100 for stall in reference['stalls']))

    def test_relay_survives_host_stall(self):
        """W-45: the raw relay keeps the link after a host stall; the wake frame is still acknowledged."""
        import socket
        from Emulation.mcu_link import McuRelay
        relay = McuRelay()
        clock = time.monotonic                                   # the test's own deadlines use the real clock
        patcher = self.stalled_clock(relay.vm, 5)
        patcher.start()
        try:
            relay.start()
            host, port = relay.endpoint.split(':')[1:]
            received, wake = bytearray(), command('wake')
            ack = bytes([0x02]) + wake.body[1:]

            def frames():
                return [f.body for f in Decoder('rx').push(bytes(received))]

            def pump(client, until, condition):
                while clock() < until and not condition():
                    try:
                        chunk = client.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    received.extend(chunk)

            with socket.create_connection((host, int(port)), timeout=30) as client:
                client.settimeout(0.5)
                pump(client, clock() + 30, lambda: any(b[:2] == b'\x01\xb1' for b in frames()))
                client.sendall(wake.encode())
                pump(client, clock() + 60, lambda: ack in frames())
            summary = relay.stop()
        finally:
            patcher.stop()
        self.assertIn(ack, frames())
        self.assertEqual((None, 'budget'), (summary['error'], summary['firmware_end']))
        self.assertGreaterEqual(summary['host_stalls'], 1)


def k706_qemu_running():
    """True while a custom k706 QEMU process exists (its run overlay is then live and must not be read)."""
    import subprocess
    if sys.platform == 'win32':
        listing = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq qemu-k706-system-aarch64.exe', '/FO', 'CSV', '/NH'],
                                 capture_output=True, text=True)
        return 'qemu-k706-system-aarch64.exe' in listing.stdout
    listing = subprocess.run(['pgrep', '-f', 'qemu-k706-system-aarch64'], capture_output=True, text=True)
    return listing.returncode == 0


def ppm_pixels(data):
    """(width, height, RGB bytes) of a binary PPM (P6, maxval 255) as written by QEMU's screendump."""
    fields, position = [], 2
    if data[:2] != b'P6':
        raise ValueError('not a binary PPM')
    while len(fields) < 3:
        while data[position:position + 1].isspace():
            position += 1
        if data[position:position + 1] == b'#':
            position = data.index(b'\n', position) + 1
            continue
        end = position
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(int(data[position:end]))
        position = end
    width, height, maxval = fields
    if maxval != 255:
        raise ValueError('only 8-bit PPM is supported')
    pixels = data[position + 1:position + 1 + width * height * 3]
    if len(pixels) != width * height * 3:
        raise ValueError('truncated PPM')
    return width, height, pixels


def synthetic_lp_metadata(partitions):
    """Geometry + slot-0 metadata blob for a 64 MiB synthetic super with the given [(name, start, sectors)]."""
    from Emulation.graphics import lpmeta
    meta = {'header_size': 128, 'partitions': [], 'extents': [],
            'groups': [{'name': 'default', 'flags': 0, 'maximum_size': 0},
                       {'name': 'group_test', 'flags': 0, 'maximum_size': 64 << 20}],
            'block_devices': [{'first_logical_sector': 2048, 'alignment': 512, 'alignment_offset': 0,
                               'size': 64 << 20, 'name': 'super', 'flags': 0}]}
    for index, (name, start, sectors) in enumerate(partitions):
        meta['partitions'].append({'name': name, 'attributes': 1, 'first_extent': index, 'num_extents': 1,
                                   'group': 1})
        meta['extents'].append({'num_sectors': sectors, 'target_type': 0, 'target_data': start,
                                'target_source': 0})
    return meta, lpmeta.serialize(meta, 65536)


class GraphicsToolTests(unittest.TestCase):
    """W-33 tooling on synthetic inputs only: LP metadata, the ext4 editor, the userdata fixture format."""

    def test_lp_metadata_round_trip_and_rejections(self):
        from Emulation.graphics import lpmeta
        meta, blob = synthetic_lp_metadata([('vendor', 2048, 4096), ('system', 6144, 8192)])
        self.assertEqual(meta['partitions'], lpmeta.parse(blob, 0)['partitions'])
        self.assertEqual(blob, lpmeta.serialize(lpmeta.parse(blob, 0), 65536))       # byte-exact round trip
        self.assertEqual([(14336, 131072)], lpmeta.free_ranges(meta))
        grown = lpmeta.with_extents(meta, {'vendor': [(2048, 4096), (14336, 1024)]})
        self.assertEqual(5120, lpmeta.partition_sectors(grown, 'vendor'))
        corrupt = bytearray(blob)
        corrupt[200] ^= 1                                                             # inside the tables
        with self.assertRaisesRegex(lpmeta.LpError, 'tables checksum'):
            lpmeta.parse(bytes(corrupt), 0)
        with self.assertRaisesRegex(lpmeta.LpError, 'overlap'):
            lpmeta.with_extents(meta, {'vendor': [(2048, 4096), (8000, 64)]})
        with self.assertRaisesRegex(lpmeta.LpError, 'outside'):
            lpmeta.with_extents(meta, {'vendor': [(2048, 4096), (131000, 4096)]})

    def synthetic_fs(self, files=None):
        from Emulation import userdata
        from Emulation.graphics import ext4edit
        blocks, summary = userdata.make_ext4(40 << 20, files or {'/k706/template': b'label donor'})
        return ext4edit.Ext4(lambda n: blocks.get(n, bytes(4096))), summary

    def test_ext4_editor_grow_add_and_check(self):
        from Emulation.graphics import ext4edit
        fs, summary = self.synthetic_fs()
        self.assertTrue(fs.check()['ok'])
        self.assertEqual(10240, fs.grow(20480))
        payload = bytes(range(256)) * 600                                             # 38 blocks
        template = fs.lookup('/k706/template')
        number, first, count = fs.create_file('/k706', 'payload.so', payload, template)
        fs.create_symlink('/k706', 'alias.so', 'payload.so', template)
        fs.rewrite_file('/k706/template', b'label donor, rewritten')
        report = fs.check()
        self.assertTrue(report['ok'], report)
        self.assertEqual((20480, 38), (report['blocks'], count))
        self.assertEqual(payload, fs.read(fs.inode(fs.lookup('/k706/payload.so'))))
        self.assertEqual(b'payload.so', fs.read(fs.inode(fs.lookup('/k706/alias.so'))))
        self.assertTrue(all(fs.block_in_use(first + index) for index in range(count)))
        with self.assertRaisesRegex(ext4edit.Ext4Error, 'already exists'):
            fs.create_symlink('/k706', 'alias.so', 'x', template)
        with self.assertRaisesRegex(ext4edit.Ext4Error, 'new block group'):
            fs.grow(40000)
        with self.assertRaisesRegex(ext4edit.Ext4Error, 'does not fit'):
            fs.rewrite_file('/k706/template', bytes(5000))

    def test_ext4_check_detects_inconsistency(self):
        fs, _ = self.synthetic_fs()
        descriptor = fs.descriptor(0)
        descriptor['free_blocks'] -= 1
        fs.write_descriptor(0, descriptor)                                            # counts no longer match
        report = fs.check()
        self.assertFalse(report['ok'])
        self.assertTrue(any('free blocks' in problem for problem in report['problems']))

    def test_userdata_fixture_formats(self):
        from Emulation.graphics import ext4edit
        binary = bytes(range(251)) * 90                                               # 22,590 bytes, 6 blocks
        fs, summary = self.synthetic_fs({'/k706/tool': (binary, 0o100755), '/k706/one': b'single block'})
        self.assertTrue(fs.check()['ok'])
        tool = fs.inode(fs.lookup('/k706/tool'))
        one = fs.inode(fs.lookup('/k706/one'))
        self.assertEqual(binary, fs.read(tool))
        self.assertEqual(0o100755, struct.unpack_from('<H', tool, 0)[0])
        self.assertTrue(struct.unpack_from('<I', tool, 0x20)[0] & ext4edit.EXTENTS_FL)
        self.assertFalse(struct.unpack_from('<I', one, 0x20)[0] & ext4edit.EXTENTS_FL)   # legacy block map kept
        self.assertEqual(0o040755, struct.unpack_from('<H', fs.inode(fs.lookup('/k706')), 0)[0])

    def test_graphics_profile_contract(self):
        from Emulation.graphics import profiles
        lock = json.loads((DEV / 'Emulation/graphics/swiftshader.lock.json').read_text(encoding='utf-8'))
        self.assertEqual('system-images;android-29;default;arm64-v8a', lock['package']['sdk_path'])
        self.assertTrue(lock['archive']['url'].startswith('https://dl.google.com/android/repository/'))
        self.assertRegex(lock['archive']['sha1'], '^[0-9a-f]{40}$')
        self.assertEqual(['/lib64/egl/libEGL_swiftshader.so', '/lib64/egl/libGLESv1_CM_swiftshader.so',
                          '/lib64/egl/libGLESv2_swiftshader.so'], [lib['vendor_path'] for lib in lock['libraries']])
        self.assertTrue(all(re.fullmatch('[0-9a-f]{64}', lib['sha256']) for lib in lock['libraries']))
        self.assertEqual({'mali': 'STOCK_MALI', 'swiftshader': 'STOCK_SWIFTSHADER'},
                         {key: value['id'] for key, value in profiles.PROFILES.items()})
        self.assertFalse(profiles.PROFILES['mali']['modified'])
        self.assertIn('ro.hardware.egl=swiftshader', profiles.PROPERTY_LINES)
        self.assertEqual(('/lib/egl', 'libGLES_swiftshader.so', 'libGLES_mali.so'), profiles.ALIAS_32)
        source = (DEV / 'Tests/graphics/k706_gfxtest.c').read_text(encoding='utf-8')
        for name in ('gralloc_rgba8888_cpu_round_trip', 'gralloc_rgbx8888_cpu_round_trip', 'egl_pbuffer_render',
                     'egl_image_gralloc_render', 'egl_window_surface_bufferqueue', 'egl_native_fence_sync'):
            self.assertIn(f'"{name}"', source)

    def test_afbc_policy_decoder_a64_subset(self):
        """E-S3-AFBC-POLICY decoder: generic A64 encodings, values as the original gralloc uses them."""
        from Emulation.graphics import afbc
        self.assertEqual(('const', {'rd': 11, 'value': 0x807}), afbc.decode(0x528100EB, 0xD74C))      # movz
        self.assertEqual(('const', {'rd': 8, 'value': 0x15000}), afbc.decode(0x90000048, 0xD790))     # adrp
        self.assertEqual(('const', {'rd': 10, 'value': 1}), afbc.decode(0x320003EA, 0))              # orr wzr
        self.assertEqual(('const', {'rd': 9, 'value': 0xFFFFFFFFFFFFF7FF}), afbc.decode(0xB274FBE9, 0))
        self.assertEqual(('test', {'rn': 21, 'rm': 8}), afbc.decode(0xEA0802BF, 0))                  # tst x, x
        self.assertEqual(('tbnz', {'rt': 11, 'bit': 1, 'target': 0xE6E8}), afbc.decode(0x37080CAB, 0xE554))
        self.assertEqual(('tbz', {'rt': 8, 'bit': 4, 'target': 0xE57C}), afbc.decode(0x362000C8, 0xE564))
        self.assertEqual(('store', {'rt': 11, 'rn': 10, 'offset': 0x880, 'size': 8}), afbc.decode(0xF904414B, 0))
        self.assertEqual(('load', {'rd': 8, 'rn': 8, 'offset': 0x870}), afbc.decode(0xF9443908, 0))
        self.assertIsNone(afbc.decode(0xD503201F, 0))                                                 # nop
        self.assertEqual(0x5555555555555555, afbc.decode_bit_masks(0, 0b111100, 0, 64))


@unittest.skipUnless((LOCAL / 'Firmware.zip').is_file() and (LOCAL / 'gfx' / 'downloads').is_dir(),
                     'private lab inputs and the W-33 download')
class GraphicsLabTests(unittest.TestCase):
    """W-33 Phase 1 and profile layer against the pinned emulator image and the original K706 partitions."""

    def test_swiftshader_artifacts_match_lock(self):
        from Emulation.graphics import swiftshader
        fetched = swiftshader.fetch()
        extracted = swiftshader.extract()
        self.assertEqual(498049256, fetched['bytes'])
        self.assertEqual([('vendor', 1048576, 56623104)], [tuple(p) for p in extracted['partitions']])
        self.assertEqual(3, len(extracted['libraries']))

    def test_swiftshader_abi_against_original_namespaces(self):
        from Emulation.graphics import swiftshader
        report = swiftshader.inspect()
        self.assertTrue(report['ok'])
        for library in report['libraries']:
            self.assertEqual('ELF64 AArch64', library['elf'])
            self.assertEqual(library['undefined_symbols'], library['resolved'])
            self.assertNotIn('NOT LINKED', library['namespace'].values())
            self.assertEqual(['sync_wait@LIBSYNC -> unversioned libsync.so'],
                             library['resolved_by_unversioned_provider'])
        precedent = report['original_vendor_precedent']
        self.assertIn('sync_wait@LIBSYNC', precedent['/lib64/hw/gralloc.ums512.so'])
        self.assertIn('sync_merge@LIBSYNC', precedent['/lib64/hw/hwcomposer.ums512.so'])

    def test_swiftshader_profile_layer(self):
        from Emulation.graphics import profiles
        result = profiles.build('swiftshader', 'ext4')
        verification = result['verification']
        self.assertTrue(verification['ok'], verification['problems'])
        self.assertEqual(['/build.prop'], verification['changed'])
        self.assertEqual(['/lib/egl/libGLES_swiftshader.so', '/lib64/egl/libEGL_swiftshader.so',
                          '/lib64/egl/libGLESv1_CM_swiftshader.so', '/lib64/egl/libGLESv2_swiftshader.so'],
                         verification['added'])
        lp = result['changes']['lp_metadata']
        # lists from a cached stamp (JSON), tuples from a fresh build (e.g. in another work tree): compare as lists
        self.assertEqual([[2983328, 5299128]], [list(extent) for extent in lp['after']['system']])  # = system ext4 size
        self.assertEqual([[2372352, 610976], [8282456, 114344]], [list(extent) for extent in lp['after']['vendor']])
        self.assertEqual(lp['before']['product'], lp['after']['product'])
        self.assertEqual(1, lp['untouched'][0]['slot'])
        self.assertEqual((75147, 90665), (result['changes']['blocks_before'], result['changes']['blocks_after']))

    def test_swiftshader_profile_refuses_unpinned_binary(self):
        from Emulation.graphics import profiles, swiftshader
        original = swiftshader.load_lock
        def tampered():
            lock = original()
            lock['libraries'][0]['sha256'] = '0' * 64
            return lock
        swiftshader.load_lock = tampered
        try:
            with self.assertRaisesRegex(RuntimeError, 'SHA-256 differs'):
                profiles.plan()
        finally:
            swiftshader.load_lock = original

    def test_gfxtest_links_against_original_libraries(self):
        from Emulation.graphics import gfxtest, swiftshader
        result = gfxtest.build()
        data = Path(result['binary']).read_bytes()
        self.assertIn(b'/system/bin/linker64\0', data[:0x400])
        self.assertEqual(3, struct.unpack_from('<H', data, 16)[0])                     # ET_DYN (PIE)
        self.assertEqual(['libc.so', 'libdl.so', 'liblog.so', 'libsync.so', 'libEGL.so', 'libGLESv2.so',
                          'libnativewindow.so', 'libmediandk.so'], result['needed'])
        self.assertEqual(183, swiftshader.Elf(data).machine)

    def test_original_gralloc_afbc_policy_is_a_build_constant(self):
        """E-S3-AFBC-POLICY: IP capabilities are immediates; only CPU usage (mask 0x66) forces linear."""
        from Emulation.graphics import afbc
        result = afbc.analyse(afbc.load_original_gralloc())
        self.assertEqual(known('/vendor' + afbc.GRALLOC_PATH), result['sha256'])
        self.assertEqual('gralloc.gondul.so', result['soname'])
        self.assertEqual([], result['loader_imports'])                          # no dlopen/dlsym probe
        self.assertEqual(['ro.product.device'], result['property_names'])
        self.assertEqual({'0x15870': 0x188F, '0x15878': 0x1803, '0x15880': 0x807, '0x15888': 0, '0x15890': 0},
                         result['capability_words'])
        self.assertEqual({'mali_gralloc_get_caps': 5, 'mali_gralloc_select_format': 10},
                         result['initialiser_stores'])
        self.assertEqual(6, result['initialiser_copies'])                        # inlined initialisers
        self.assertTrue(result['inlined_copies_agree'])
        self.assertEqual(['0x15870'], result['ip_dispatch'][1])                   # IP bit 1: GPU
        self.assertEqual(['0x15880'], result['ip_dispatch'][2])                   # IP bit 2: DPU
        self.assertEqual({'gpu': 0x188F, 'dpu': 0x807}, result['caps'])
        self.assertEqual({'afbc_basic': True, 'afbc_split_block': True, 'afbc_tiled_headers': False},
                         result['gpu_dpu_common'])
        self.assertEqual('0x300000001', result['rgba8888_gpu_to_dpu_internal_format'])
        self.assertEqual(0x66, result['cpu_usage_mask'])


@unittest.skipUnless((LOCAL / 'S3.zip').is_file(), 'private lab receipts')
class GraphicsReceiptTests(unittest.TestCase):
    """W-33 run receipts (Local/S3.zip): STOCK_SWIFTSHADER boots, isolated graphics tests, display handoff."""

    @classmethod
    def setUpClass(cls):
        cls.archive = zipfile.ZipFile(LOCAL / 'S3.zip')
        cls.runs = []
        for name in cls.archive.namelist():
            if name.startswith('stock/k706-') and name.endswith('/result.json'):
                run = json.loads(cls.archive.read(name))
                if run.get('profile') == 'k706' and run.get('error') is None:
                    cls.runs.append((int(re.search(r'-(\d+)/result\.json$', name).group(1)), run))
        cls.runs = [run for _, run in sorted(cls.runs, key=lambda item: item[0])]

    @classmethod
    def tearDownClass(cls):
        cls.archive.close()

    def read(self, run, name):
        try:
            return self.archive.read(run['token'] + name).decode('utf-8', 'replace')
        except KeyError:
            return None

    def swiftshader_runs(self, predicate=lambda run: True):
        return [r for r in self.runs if r.get('graphics', {}).get('profile') == 'STOCK_SWIFTSHADER' and predicate(r)]

    def test_first_swiftshader_boot_reached_display_enable(self):
        runs = self.swiftshader_runs(lambda r: 'size 8' in (self.read(r, 'mmio.log') or ''))
        if not runs:
            self.skipTest('no receipt of the first STOCK_SWIFTSHADER boot')
        run = runs[0]
        console = self.read(run, 'console.log')
        self.assertIn("Invalid write at addr 0x20, size 8, region 'sprd-dpu-r4p0'", self.read(run, 'mmio.log'))
        self.assertIn('sprd_crtc_atomic_enable()', console)
        self.assertIn('external abort', run['blocker'])                                 # fixed by E-S3-DPU-STP
        self.assertIn("Unable to set property 'ro.hardware.egl' to 'mali'", console)    # build.prop value wins
        self.assertNotIn('Failed creating base context', self.read(run, 'data/local/tmp/k706-logcat.txt') or '')

    def test_isolated_graphics_tests_on_swiftshader(self):
        runs = self.swiftshader_runs(lambda r: '/local/tmp/k706-gfxtest.txt' in r.get('data', {}).get('files', {}))
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER run with the isolated graphics test')
        output = self.read(runs[-1], 'data/local/tmp/k706-gfxtest.txt')
        verdicts = dict(re.findall(r'^TEST (\S+) (PASS|FAIL|INFO|SKIP)', output, re.M))
        for name in ('gralloc_rgba8888_cpu_round_trip', 'gralloc_rgbx8888_cpu_round_trip', 'gralloc_rgba8888_720x1280',
                     'egl_initialize', 'egl_pbuffer_render', 'egl_image_gralloc_render',
                     'egl_window_surface_bufferqueue'):
            self.assertEqual('PASS', verdicts.get(name), name)
        self.assertEqual('SKIP', verdicts['egl_native_fence_sync'])            # not exposed by SwiftShader 4.1
        self.assertIn('renderer="Google SwiftShader" version="OpenGL ES 3.0 SwiftShader 4.1.0.5"', output)
        self.assertIn('K706-GFXTEST-DONE pass=7 fail=0 skip=1', output)
        self.assertIn('K706-GFXTEST-EXIT 0', output)

    def test_surfaceflinger_and_system_server_on_swiftshader(self):
        runs = self.swiftshader_runs(lambda r: '/local/tmp/k706-sf-1.txt' in r.get('data', {}).get('files', {}))
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER snapshot yet')
        run = runs[0]
        processes = self.read(run, 'data/local/tmp/k706-ps-1.txt')
        for name in ('surfaceflinger', 'system_server', 'bootanimation', 'android.hardware.graphics.composer@2.1'):
            self.assertIn(name, processes)
        maps = self.read(run, 'data/local/tmp/k706-sfmaps-1.txt')
        self.assertIn('/vendor/lib64/egl/libGLESv2_swiftshader.so', maps)
        self.assertIn('/vendor/lib64/hw/gralloc.ums512.so', maps)
        self.assertNotIn('libGLES_mali.so', maps)
        state = self.read(run, 'data/local/tmp/k706-sf-1.txt')
        self.assertIn('EGL implementation : 1.4 SwiftShader 4.1.0.5', state)
        self.assertIn('powerMode=2', state)
        self.assertIn('transform 0x00000004 (ROT_90 )', state)                           # QF landscape rotation
        self.assertIn('[ro.hardware.egl]: [swiftshader]', self.read(run, 'data/local/tmp/k706-props-1.txt'))

    def test_stop_state_dt_stalls_vsync(self):
        runs = self.swiftshader_runs(lambda r: any('initial-stop-state added' in e for e in r.get('dtb_edits', []))
                                     and '/local/tmp/k706-sf-1.txt' in r.get('data', {}).get('files', {}))
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER run with the stop-state DT')
        run = runs[0]
        state = self.read(run, 'data/local/tmp/k706-sf-1.txt')
        self.assertIn('VSyncState={displayId=0, count=0}', state)                         # no vsync ever
        self.assertIn('flips=0', state)                                                  # nothing composed
        self.assertIn('Event handler timeout', self.read(run, 'data/local/tmp/k706-logcat.txt'))
        width, height, pixels = ppm_pixels(self.archive.read(run['token'] + 'screen.ppm'))
        self.assertEqual((720, 1280), (width, height))
        self.assertFalse(any(pixels))                                                    # black scan-out

    def test_display_handoff_binds_running_dpu(self):
        runs = [r for r in self.runs if r.get('display') == 'dpu' and 'sprd-dpu-r4p0.boot-running=on' in r['argv']]
        if not runs:
            self.skipTest('no run with the boot-loader display handoff')
        console = self.read(runs[0], 'console.log')
        self.assertIn('[drm] Initialized sprd 1.0.0', console)
        self.assertNotIn('DPU is not initialized before entering kernel', console)       # original DT kept
        self.assertNotIn('Synchronous External Abort', console)

    def test_bootanimation_crash_is_the_audio_error_path(self):
        """E-S3-BOOTANIM-AUDIO: the fatal-signal dump maps into audioplay::playClip of the original binary."""
        if not (LOCAL / 'Firmware.zip').is_file():
            self.skipTest('original firmware not available')
        dump = None
        for run in self.swiftshader_runs(lambda r: r.get('display') == 'dpu'):
            console = self.read(run, 'console.log') or ''
            if 'Comm: BootAnimation' in console:
                dump = console[console.index('Comm: BootAnimation'):][:4000]
                break
        if dump is None:
            self.skipTest('no fatal-signal dump of the bootanimation thread')
        pc = int(re.search(r'pc : \[<([0-9a-f]+)>\]', dump).group(1), 16)
        bss = int(re.search(r'x22: ([0-9a-f]+)', dump).group(1), 16)
        offset = pc - (bss - 0x5000)                                    # .bss of /system/bin/bootanimation at 0x5000
        self.assertEqual(0x307c, offset)
        import lzma
        from Emulation.graphics import ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            binary = system.read(system.inode(system.lookup('/system/bin/bootanimation')))
        finally:
            system.source.close()
        section = next(s for s in swiftshader.Elf(binary).sections if s['label'] == '.gnu_debugdata')
        mini = lzma.decompress(binary[section['offset']:section['offset'] + section['size']])
        elf = swiftshader.Elf(mini)
        symtab = next(s for s in elf.sections if s['type'] == 2)
        strings = elf.sections[symtab['link']]['offset']
        names = []
        for position in range(symtab['offset'], symtab['offset'] + symtab['size'], 24):
            name_offset, info, _, _, value, size = struct.unpack_from('<IBBHQQ', mini, position)
            if info & 0xF == 2 and value <= offset < value + size:              # STT_FUNC containing the pc
                names.append(elf.cstr(strings + name_offset))
        self.assertEqual(['_ZN9audioplay8playClipEPKhi'], names)
        self.assertEqual(0xF9400008, struct.unpack_from('<I', binary, offset)[0])  # ldr x8, [x0]: NULL queue

    def silent_runs(self):
        return self.swiftshader_runs(lambda r: r.get('emmc', {}).get('userdata') == 'ext4-silent'
                                     and '/local/tmp/k706-sf-3.txt' in r.get('data', {}).get('files', {}))

    def test_client_target_is_afbc_and_not_drawn(self):
        """E-S3-AFBC-FBTARGET: SwiftShader fills an AFBC client target that the HWC commits as XFBC."""
        runs = self.silent_runs()
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER run with the silent boot animation')
        run = runs[0]
        state = self.read(run, 'data/local/tmp/k706-sf-3.txt')
        self.assertIn('EGL implementation : 1.4 SwiftShader 4.1.0.5', state)
        self.assertIn('composition type=CLIENT (1)', state)                     # the only layer is GLES-composed
        self.assertRegex(state, r'Output:GPU - RGBA8888 \|\s+Y \|\s+720 \|\s+1280 \|')   # HWC: target fbc = Y
        self.assertRegex(state, r'720 \( 720\) x 1280 \|\s+1 \|\s+1 \| 0x1a00 \| FramebufferSurface')
        self.assertRegex(state, r'1280 \(1280\) x  720 \|\s+1 \|\s+2 \| 0x933 \| BootAnimation#0')
        self.assertRegex(state, r'flips=[1-9]\d*')                               # frames were composed
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertRegex(logcat, r'gralloc_register_buffer .*format=1, internal_format=300000001, .*'
                                 r'usage=0x1a00, .*width=720, height=1280')
        self.assertIn('mali_gralloc_select_format CPU R/W do not support AFBC', logcat)
        self.assertIn('sprd-dpu: layer 0 format 8 (YUV or XFBC) not modelled; layer not drawn',
                      self.read(run, 'mmio.log'))
        dumps = [name for name in self.archive.namelist() if name.startswith(run['token'] + 'screen')]
        self.assertGreaterEqual(len(dumps), 10)
        for name in dumps:
            width, height, pixels = ppm_pixels(self.archive.read(name))
            self.assertEqual((720, 1280), (width, height))
            self.assertFalse(any(pixels), name)                                    # black: nothing drawable

    def test_bootanimation_survives_without_boot_sound(self):
        """E-S3-BOOTANIM-AUDIO workaround: play_sound=0 keeps the original bootanimation alive."""
        runs = self.silent_runs()
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER run with the silent boot animation')
        run = runs[0]
        self.assertGreaterEqual(run['seconds'], 1800)
        self.assertIn('[persist.sys.bootanim.play_sound]: [0]', self.read(run, 'data/local/tmp/k706-props-3.txt'))
        processes = self.read(run, 'data/local/tmp/k706-ps-3.txt')
        for name in ('bootanimation', 'surfaceflinger', 'system_server', 'audioserver'):
            self.assertRegex(processes, rf' S<? +\d\d:\d\d:\d\d {re.escape(name)}\n')
        self.assertNotIn('Comm: BootAnimation', self.read(run, 'console.log'))

    def test_first_boot_package_scan_paces_boot_completion(self):
        """S8 status: system_server alive but still in the first-boot package scan after 1800 s."""
        runs = self.silent_runs()
        if not runs:
            self.skipTest('no STOCK_SWIFTSHADER run with the silent boot animation')
        run = runs[0]
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertIn('I boot_progress_preload_end', logcat)
        self.assertGreaterEqual(logcat.count('SPRD : takeAndScanPackageLI'), 40)
        self.assertIn('PackageManagerServiceExUtils: Thread main still waiting for ready...', logcat)
        self.assertNotIn('[sys.boot_completed]: [1]', self.read(run, 'data/local/tmp/k706-props-3.txt'))
        self.assertEqual('android-boot-action', run['stage'])

    def test_first_boot_scan_completes_and_state_is_kept(self):
        """E-S3-W38-FIRSTBOOT: the package scan ends after about 45 min of TCG and packages.xml is written."""
        runs = [r for r in self.swiftshader_runs(lambda r: r.get('seconds', 0) >= 7200 and r.get('mcu'))]
        if not runs:
            self.skipTest('no 7200 s STOCK_SWIFTSHADER run with the firmware relay')
        run = runs[0]
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertIn('I boot_progress_pms_scan_end: 2713507', logcat)
        self.assertIn('PackageManager: Time to scan packages: 1976.781 seconds', logcat)
        self.assertTrue(run['data']['packages_xml'])
        tty = self.read(run, 'data/local/tmp/k706-tty-1.txt')
        self.assertIn('0: uart:SPX mmio:0x70000000 irq:6 tx:0 rx:0', tty)                 # ttyS0 never opened
        self.assertEqual((0, 33), (run['mcu_link']['guest_to_mcu_bytes'], run['mcu_link']['mcu_to_guest_bytes']))
        self.assertEqual(0, run['mcu_link']['unsupported_accesses'])

    def test_warm_boot_from_state_reaches_pms_ready(self):
        """E-S3-W38-WARM1: a warm boot from the saved state passes pms_ready and starts the other services."""
        runs = [r for r in self.runs if (r.get('emmc') or {}).get('state', {}).get('name') == 'first-boot-scan']
        if not runs:
            self.skipTest('no warm boot from the first-boot-scan state')
        run = runs[0]
        self.assertEqual('12683f7e5f8b35d219f45a90af054d3ca3a69c2f058bf3df5e6f63cdcf48f1be', run['emmc']['state']['sha256'])
        self.assertEqual('warm-boot-1', run['saved_state']['name'])
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertIn('I boot_progress_pms_ready: 1714404', logcat)
        self.assertIn('I SystemServer: StartInputManagerService', logcat)
        self.assertIn('unix_wait_for_peer audioserver', self.read(run, 'data/local/tmp/k706-ps-1.txt'))
        self.assertEqual(0, run['mcu_link']['guest_to_mcu_bytes'])

    def test_init_property_service_deadlock_in_warm_boot(self):
        """E-S3-INIT-DEADLOCK: init's main thread awaits its own property reply while its property thread cannot send."""
        runs = [r for r in self.runs if '/local/tmp/k706-init-1.txt' in r.get('data', {}).get('files', {})]
        if not runs:
            self.skipTest('no warm boot with init diagnostics')
        run = runs[0]
        state = self.read(run, 'data/local/tmp/k706-init-1.txt')
        self.assertIn('/proc/1/task/1 init unix_stream_read_generic 207 0x11 ', state)     # recvfrom(fd 17)
        self.assertRegex(state, r'/proc/1/task/\d+ init sock_alloc_send_pskb 206 0x8 0x[0-9a-f]+ 0x18 ')
        self.assertIn('unix_stream_recvmsg', state)
        self.assertIn('debuggerd: failed to dump process 1', self.read(run, 'data/local/tmp/k706-bt-init-1.txt'))
        trace = self.read(run, 'data/anr/trace_00')
        self.assertIn('Cmd line: system_server', trace)                                    # ART SIGQUIT trace works

    def test_isolated_graphics_negative_control_on_original_mali(self):
        """STOCK_MALI negative control: original gralloc CPU paths pass, original Mali EGL cannot open a GPU."""
        runs = [r for r in self.runs if (r.get('graphics') or {}).get('profile') == 'STOCK_MALI'
                and '/local/tmp/k706-gfxtest.txt' in r.get('data', {}).get('files', {})]
        if not runs:
            self.skipTest('no STOCK_MALI run with the isolated graphics test')
        run = runs[-1]
        self.assertFalse(run['graphics']['modified'])
        output = self.read(run, 'data/local/tmp/k706-gfxtest.txt')
        verdicts = dict(re.findall(r'^TEST (\S+) (PASS|FAIL|INFO|SKIP)', output, re.M))
        for name in ('gralloc_rgba8888_cpu_round_trip', 'gralloc_rgbx8888_cpu_round_trip', 'gralloc_rgba8888_720x1280'):
            self.assertEqual('PASS', verdicts.get(name), name)
        self.assertEqual('FAIL', verdicts['egl_initialize'])
        for name in ('egl_pbuffer_render', 'egl_image_gralloc_render', 'egl_window_surface_bufferqueue',
                     'egl_native_fence_sync'):
            self.assertEqual('SKIP', verdicts.get(name), name)
        self.assertIn('Failed creating base context during opening of kernel driver.', output)
        self.assertIn('K706-GFXTEST-DONE pass=3 fail=1 skip=4', output)
        self.assertIn('K706-GFXTEST-EXIT 1', output)
        processes = self.read(run, 'data/local/tmp/k706-ps-1.txt')
        self.assertNotIn('system_server', processes)                              # no SurfaceFlinger, no boot
        self.assertIn('android.hardware.graphics.allocator@2.0-service', processes)


class AdaptationToolTests(unittest.TestCase):
    """A10_EMU tooling (W-37 A, W-39 B) on synthetic inputs: decoders, encoders, .rc edit, classification."""

    def test_thumb2_decoder_subset(self):
        from Emulation.graphics import afbc
        decode = afbc.decode_thumb
        self.assertEqual(('literal', {'rd': 0, 'address': 0xA630}), decode(0xA5DA, 0x4815, None))
        self.assertEqual(('add_pc', {'rd': 0}), decode(0xA5E2, 0x4478, None))
        self.assertEqual(('add_pc', {'rd': 4}), decode(0xA5D0, 0x447C, None))
        self.assertEqual(('const', {'rd': 1, 'value': 0}), decode(0xA5DC, 0x2100, None))
        self.assertEqual(('const', {'rd': 2, 'value': 0x188F}), decode(0xA5DE, 0xF641, 0x028F))      # movw
        self.assertEqual(('strd', {'rn': 0, 'rt': 2, 'rt2': 1, 'offset': 0}), decode(0xA5E4, 0xE9C0, 0x2100))
        self.assertEqual(('ldrd', {'rn': 2, 'rt': 2, 'rt2': 3, 'offset': 0}), decode(0xB056, 0xE9D2, 0x2300))
        self.assertEqual(('call', {'target': 0xA5C4}), decode(0xB014, 0xF7FF, 0xFAD6))               # bl back
        self.assertEqual(('lsls', {'rd': 0, 'rm': 10, 'shift': 30}), decode(0xB040, 0xEA5F, 0x708A))
        self.assertEqual(('lsls', {'rd': 0, 'rm': 0, 'shift': 29}), decode(0xB074, 0x0740, None))
        self.assertEqual(('bpl', {'target': 0xB090}), decode(0xB076, 0xD50B, None))
        self.assertIsNone(decode(0, 0xBF00, None))                                                    # nop
        self.assertIsNone(decode(0, 0x0000, None))                                                    # movs r0, r0

    def test_capability_immediate_encoders(self):
        from Emulation.graphics import afbc
        self.assertEqual(0x528311E8, afbc.encode_movz_w(8, 0x188F))
        self.assertEqual(0x528311A8, afbc.encode_movz_w(8, 0x188D))
        self.assertEqual(('const', {'rd': 8, 'value': 0x188D}), afbc.decode(0x528311A8, 0))
        self.assertEqual(bytes.fromhex('41f68f02'), afbc.encode_movw(2, 0x188F))
        self.assertEqual(bytes.fromhex('41f68d02'), afbc.encode_movw(2, 0x188D))
        for value in (0, 0x807, 0x1803, 0x188D, 0xFFFF):
            first, second = struct.unpack('<HH', afbc.encode_movw(5, value))
            self.assertEqual(('const', {'rd': 5, 'value': value}), afbc.decode_thumb(0, first, second))
        self.assertEqual(0x300000001, afbc.predicted_internal_format({'gpu': 0x188F, 'dpu': 0x807}))
        self.assertEqual(0x1, afbc.predicted_internal_format({'gpu': 0x188D, 'dpu': 0x807}))
        self.assertEqual(0x188D, 0x188F & ~afbc.CAPABILITY_AFBC_BASIC)

    def test_quiet_rc_edit_on_synthetic_file(self):
        from Emulation import adaptations
        original = (b'on property:demo.enabled=1\n    start demo.one\n\n'
                    b'service demo.one /vendor/bin/one -x\n    class core\n    user system\n\n'
                    b'service demo.two /vendor/bin/two\n    class main\n    disabled\n\n'
                    b'service demo.hal /vendor/bin/hal\n    class hal\n    interface a.b@1.0::IC default\n\n'
                    b'service demo.once /vendor/bin/once\n    class hal\n    oneshot\n')
        edited, inserted = adaptations.quiet_rc(original, ['demo.one'])
        self.assertEqual({'demo.one': (True, True), 'demo.two': (True, False), 'demo.hal': (False, False),
                          'demo.once': (False, True)}, adaptations.quiet_state(edited))
        self.assertEqual(4, inserted[0]['header_line'])
        lines = edited.decode().split('\n')
        self.assertEqual([adaptations.QUIET_COMMENT, '    disabled', '    oneshot'], lines[4:7])
        self.assertEqual(original, '\n'.join(lines[:4] + lines[7:]).encode())                 # nothing else moved
        already_oneshot, records = adaptations.quiet_rc(original, ['demo.once'])
        self.assertEqual(['# K706 NEXT A10_EMU quiet-services (W-39 B, testbench only): hardware not modelled, '
                          'not started', 'disabled'], records[0]['lines_added'])                 # no duplicate
        self.assertEqual((True, True), adaptations.quiet_state(already_oneshot)['demo.once'])
        with self.assertRaisesRegex(RuntimeError, 'already disabled'):
            adaptations.quiet_rc(original, ['demo.two'])
        with self.assertRaisesRegex(RuntimeError, 'declares an interface'):
            adaptations.quiet_rc(original, ['demo.hal'])
        with self.assertRaisesRegex(RuntimeError, '0 definitions'):
            adaptations.quiet_rc(original, ['demo.missing'])

    def test_adaptation_selection_and_configuration(self):
        from Emulation import adaptations, emmc
        self.assertEqual(('gralloc-linear', 'quiet-services', 'watchdog-scale', 'init-sockbuf', 'touch-bridge',
                          'permctrl-timeout', 'bootanim-off'), adaptations.parse('all'))
        self.assertEqual(('gralloc-linear', 'quiet-services'), adaptations.parse('quiet-services, gralloc-linear'))
        self.assertEqual((), adaptations.parse(''))
        with self.assertRaisesRegex(RuntimeError, 'unknown adaptation'):
            adaptations.parse('gralloc-linear,afbc-off')
        self.assertEqual({'W-37', 'W-39', 'W-43', 'W-46', 'W-47'},
                         {item['task'] for item in adaptations.ADAPTATIONS.values()})
        self.assertEqual(6, len(adaptations.QUIET_SERVICES))
        self.assertEqual('A10_EMU', adaptations.CONFIGURATION)
        self.assertEqual({}, adaptations.settings_for(('gralloc-linear', 'quiet-services'), {'watchdog_multiplier': 7}))
        self.assertEqual({'watchdog_multiplier': 5.0}, adaptations.settings_for(('watchdog-scale',), {}))
        self.assertEqual({'watchdog_multiplier': 7.0},
                         adaptations.settings_for(('watchdog-scale',), {'watchdog_multiplier': 7}))
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            stock_chain = [(str(folder / 'k706-state-x.qcow2'), 'qcow2'), (str(folder / 'stock-base.qcow2'), 'qcow2')]
            self.assertEqual([], emmc.infer_adaptations(stock_chain))
            self.assertEqual('STOCK', emmc.configuration_of(stock_chain))
            layer = folder / 'a10emu-quiet-services-on-k706-state-x.qcow2'
            layer.with_suffix('.json').write_text(json.dumps({'adaptations': ['quiet-services']}), encoding='utf-8')
            self.assertEqual(['quiet-services'], emmc.infer_adaptations([(str(layer), 'qcow2')] + stock_chain))
            self.assertEqual('A10_EMU', emmc.configuration_of([(str(layer), 'qcow2')] + stock_chain))
            unstamped = [(str(folder / 'a10emu-lost.qcow2'), 'qcow2')]
            self.assertEqual(['unknown'], emmc.infer_adaptations(unstamped))     # never classified as STOCK

    def test_watchdog_timeout_encoding(self):
        """W-43: the scaled timeout is the smallest value >= 60 s x multiplier that one A64 MOVZ can load."""
        from Emulation import adaptations
        self.assertEqual((1, 5, 327680), adaptations.watchdog_timeout(5))          # 5.46 x 60 s
        self.assertEqual((0, 60000, 60000), adaptations.watchdog_timeout(1))
        self.assertEqual((0, 65400, 65400), adaptations.watchdog_timeout(1.09))
        self.assertEqual((1, 2, 131072), adaptations.watchdog_timeout(2))
        self.assertEqual((1, 10, 655360), adaptations.watchdog_timeout(10))
        for bad in (0.5, 61):
            with self.assertRaisesRegex(RuntimeError, 'outside'):
                adaptations.watchdog_timeout(bad)
        self.assertEqual(0xD2A000B5, adaptations.movz_with(0xD29D4C15, 1, 5))          # movz x21, #5, lsl #16
        self.assertEqual(0xD2A000A3, adaptations.movz_with(0xD29D4C03, 1, 5))          # movz x3, #5, lsl #16
        self.assertEqual((1, 1, 5, 21), adaptations.movz_fields(0xD2A000B5))
        self.assertTrue(adaptations.movz_text(0xD29D4C15).startswith('movz x21, #0xea60'))
        with self.assertRaisesRegex(RuntimeError, 'not a MOVZ'):
            adaptations.movz_fields(0xF9001435)
        code = struct.pack('<I', 0xD29D4C15) + struct.pack('<I', 0xF9001435) * 7 + struct.pack('<I', 0xF9001436)
        self.assertEqual(7, adaptations.wait_max_stores(code, 0, len(code), 21))       # str x21, [x1, #40]
        sys.path.insert(0, str(DEV / 'Scripts'))
        import oatinfo
        words = [0xD29D4C15, 0x529D4C02, 0xD2A000B5, 0xD28EA600, 0x52800000]
        sites = oatinfo.movz_sites(b''.join(struct.pack('<I', w) for w in words), 0, 20, 0xEA60)
        self.assertEqual([(0, 0xD29D4C15), (4, 0x529D4C02)], sites)                    # 64- and 32-bit, lsl 0

    def test_sockbuf_and_touch_vendor_files(self):
        """W-39 C / W-46: the vendor rc files and the newc entries appended to the ramdisk."""
        from Emulation import adaptations
        rc = adaptations.SOCKBUF_RC
        self.assertIn('\non early-init\n    write /proc/sys/net/core/wmem_default 229376\n', rc)
        self.assertEqual(229376, adaptations.SOCKBUF_KERNEL_DEFAULT)                     # measured, E-A10-SOCKBUF
        self.assertEqual('rdinit=/k706-sockbuf', adaptations.SOCKBUF_BOOTARG)
        touch = adaptations.TOUCH_RC
        self.assertIn('service vendor.k706-touchd /vendor/bin/k706-touchd /dev/ttyS3 1280 720 0\n', touch)
        for line in ('    user root\n', '    seclabel u:r:shell:s0\n', '    disabled\n',
                     'on property:sys.boot_completed=1\n    start vendor.k706-touchd\n'):
            self.assertIn(line, touch)
        self.assertTrue(rc.isascii() and touch.isascii())
        entry = adaptations.newc('k706-sockbuf', b'\x7fELF' + bytes(5), 0o100755, 1)
        self.assertEqual(b'070701', entry[:6])
        fields = [int(entry[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
        self.assertEqual([1, 0o100755, 0, 0, 1, 0, 9, 0, 0, 0, 0, 13, 0], fields)
        self.assertEqual(b'k706-sockbuf\0', entry[110:123])
        self.assertEqual(0, len(entry) % 4)
        self.assertEqual(b'\x7fELF' + bytes(5), entry[124:133])                         # header + name padded to 4
        trailer = adaptations.newc('TRAILER!!!', b'', 0, 0)
        self.assertEqual(b'TRAILER!!!\0', trailer[110:121])

    def test_touch_bridge_protocol_matches_on_both_sides(self):
        """W-46: the QEMU input bridge and the guest daemon agree on the 8-byte packet format."""
        uart = (DEV / 'Emulation/QEMU/src/hw/char/sprd_uart.c').read_text(encoding='utf-8')
        header = (DEV / 'Emulation/QEMU/src/include/hw/char/sprd_uart.h').read_text(encoding='utf-8')
        daemon = (DEV / 'Emulation/guest/k706_touchd.c').read_text(encoding='utf-8')
        machine = (DEV / 'Emulation/QEMU/src/hw/arm/k706.c').read_text(encoding='utf-8')
        for fragment in ('#define BRIDGE_SYNC     0xa5', '#define BRIDGE_POINTER  1', '#define BRIDGE_KEY      2',
                         '#define BRIDGE_KEY_BACK 158', 'DEFINE_PROP_BOOL("input-bridge"'):
            self.assertIn(fragment, uart)
        self.assertIn('#define SPRD_UART_BRIDGE_PACKET 8', header)
        for fragment in ('byte != 0xa5', 'if (have == 8)', 'p[1] == 1', 'p[1] == 2', '#define KEY_BACK 158',
                         'INPUT_PROP_DIRECT', '"/dev/ttyS3"'):
            self.assertIn(fragment, daemon)
        self.assertIn('#define K706_UART_BRIDGE        0x70f00000', machine)
        self.assertIn('#define K706_SPI_UART_BRIDGE    9', machine)
        from Emulation import stock
        self.assertEqual('/soc/ap-apb/serial@70f00000', stock.K706_TOUCH_UART)
        sockbuf = (DEV / 'Emulation/guest/k706_sockbuf.c').read_text(encoding='utf-8')
        from Emulation import adaptations
        self.assertIn(f'#define K706_WMEM {adaptations.SOCKBUF_WMEM}', sockbuf)
        self.assertEqual('K706-DEMO-READY-42', stock.DEMO_MARKER)
        self.assertEqual('console=ttyS1 init=/init loglevel=8 rdinit=/k706-sockbuf',
                         stock.k706_bootargs('console=ttyS1 init=/init foo=bar', ('rdinit=/k706-sockbuf',)))

    def test_qemu_demo_patches_contract(self):
        """W-46: patch 0006 migrates the SDHC r11p1 vendor state; the k706 devices all have migration state."""
        patch = (DEV / 'Emulation/QEMU/patches/0006-hw-sd-sdhci-r11p1-migration-state.patch').read_text(
            encoding='utf-8')
        added = [line[1:] for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++')]
        self.assertFalse([line for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')])
        self.assertIn('        VMSTATE_STRUCT(parent_obj, SPRDSDHCState, 1, sdhci_vmstate, SDHCIState),', added)
        self.assertIn('    dc->vmsd = &sprd_sdhc_vmstate;', added)
        for name in ('sprd_uart.c', 'sprd_dpu.c', 'sprd_dsi.c', 'sprd_glb.c', 'sprd_systimer.c'):
            source = next((DEV / 'Emulation/QEMU/src').rglob(name)).read_text(encoding='utf-8')
            self.assertIn('dc->vmsd = &vmstate_', source, name)
        dpu = (DEV / 'Emulation/QEMU/src/hw/display/sprd_dpu.c').read_text(encoding='utf-8')
        self.assertIn('DEFINE_PROP_UINT32("console-rotation", SPRDDPUState, console_rotation, 0)', dpu)
        self.assertIn('DEFINE_PROP_BOOL("lazy-redraw", SPRDDPUState, lazy_redraw, false)', dpu)

    def test_vmstate_file_round_trip(self):
        """Migration streams travel over loopback TCP into a file and back unchanged (known issue 60)."""
        import socket
        from Emulation import vmstate_file
        payload = os.urandom(3 << 20)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'ram.vmstate'
            saver = vmstate_file.Saver(target, timeout=30)
            saver.start()
            port = int(saver.uri.rsplit(':', 1)[1])
            sender = socket.create_connection(('127.0.0.1', port))        # like QEMU: data, then stays open
            sender.sendall(payload)
            time.sleep(0.3)
            result = saver.finish(timeout=30)
            sender.close()
            self.assertIsNone(result['error'])
            self.assertEqual(len(payload), result['bytes'])
            self.assertEqual(hashlib.sha256(payload).hexdigest(), result['sha256'])
            self.assertEqual(payload, target.read_bytes())
            server = socket.socket()
            server.bind(('127.0.0.1', 0))
            server.listen(1)
            received = bytearray()

            def accept():
                link, _ = server.accept()
                with link:
                    while True:
                        chunk = link.recv(1 << 20)
                        if not chunk:
                            break
                        received.extend(chunk)

            import threading
            worker = threading.Thread(target=accept)
            worker.start()
            report = vmstate_file.load(target, server.getsockname()[1], expected_sha256=result['sha256'])
            worker.join(timeout=30)
            server.close()
            self.assertEqual(payload, bytes(received))
            self.assertEqual(result['sha256'], report['sha256'])
            with self.assertRaisesRegex(RuntimeError, 'changed since it was saved'):
                vmstate_file.load(target, 1, expected_sha256='0' * 64)                 # refused before connecting

    def test_demo_helpers(self):
        from Emulation import demo
        self.assertTrue(demo.alive(os.getpid()))
        self.assertFalse(demo.alive(0))
        self.assertNotIn(',', demo.WINDOW_TITLE)                                          # QEMU option syntax
        rgb = bytes((index * 7) % 256 for index in range(32 * 24 * 3))                     # 32 x 24 pixels
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'shot.png'
            demo.write_png(path, 32, 24, rgb)
            data = path.read_bytes()
        self.assertEqual(b'\x89PNG\r\n\x1a\n', data[:8])
        self.assertEqual((32, 24, 8, 2), struct.unpack('>IIBB', data[16:26]))
        length = struct.unpack('>I', data[33:37])[0]
        rows = zlib.decompress(data[41:41 + length])
        self.assertEqual(rgb, b''.join(rows[y * 97 + 1:(y + 1) * 97] for y in range(24)))

    def test_runner_refuses_adaptations_outside_swiftshader(self):
        from Emulation.stock import StockRun
        with self.assertRaisesRegex(ValueError, 'STOCK_SWIFTSHADER'):
            StockRun('k706', adapt=('quiet-services',))                          # graphics mali
        with self.assertRaisesRegex(ValueError, 'STOCK_SWIFTSHADER'):
            StockRun('vsm', graphics='swiftshader', adapt=('gralloc-linear',))

    def test_qemu_emmc_erase_patch_contract(self):
        """W-40: patch 0004 zeroes erased ranges of block-addressed eMMC without writing data."""
        patch = (DEV / 'Emulation/QEMU/patches/0004-hw-sd-emmc-erase-write-zeroes.patch').read_text(encoding='utf-8')
        self.assertIn('+++ b/hw/sd/sd.c', patch)
        added = [line[1:] for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++')]
        self.assertIn('    if (sd_is_emmc(sd) && !sdsc) {', added)
        self.assertIn('erase_bytes, BDRV_REQ_MAY_UNMAP) < 0) {', ' '.join(added))
        self.assertFalse([line for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')])
        source = (DEV / 'Emulation/QEMU/k706qemu.py').read_text(encoding='utf-8')
        for command in ('self.command(35, first, 0x1A)', 'self.command(36, last, 0x1A)',
                        'self.command(38, 0, 0x1B)'):
            self.assertIn(command, source)                                            # eMMC erase group commands

    def test_qemu_read_ahead_patch_contract(self):
        """W-44: patch 0005 reads a multi-block transfer with one host request, the window never outlives it."""
        patch = (DEV / 'Emulation/QEMU/patches/0005-hw-sd-multi-block-read-ahead.patch').read_text(encoding='utf-8')
        self.assertIn('+++ b/hw/sd/sd.c', patch)
        added = [line[1:] for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++')]
        removed = [line[1:] for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')]
        # the only replaced line: READ_MULTIPLE_BLOCK of a non-RPMB partition goes through the window
        self.assertEqual(['                sd_blk_read(sd, sd->data_start, blk_len);'], removed)
        self.assertIn('                sd_blk_read_ahead(sd, sd->data_start, blk_len);', added)
        self.assertEqual(3, added.count('    sd->ra_len = 0;'))       # every command, reset, before a refill
        self.assertIn('    /* a command ends the transfer that the read-ahead window belongs to */', added)
        joined = '\n'.join(added)
        for fragment in ('#define SD_RA_MAX   (1 * MiB)', '#define SD_RA_OPEN  (64 * KiB)',
                         'want = sd->multi_blk_cnt ? (uint64_t)sd->multi_blk_cnt * len : SD_RA_OPEN;',
                         'want = addr < limit ? MIN(want, limit - addr) : 0;',
                         'return 0;                       /* RPMB frames are never read ahead */',
                         'sd_blk_read(sd, addr, len);', 'qemu_vfree(sd->ra_buf);'):
            self.assertIn(fragment, joined)
        self.assertNotIn('blk_pwrite', joined)                                        # writes unchanged
        source = (DEV / 'Emulation/QEMU/k706qemu.py').read_text(encoding='utf-8')
        for fragment in ("('user-2100-cmd23', 'read', 0, window_block + 1, 2100, True)",
                         "('boot1-across-end-cmd23', 'read', 1, boot - 4, 8, True)",
                         "('user-after-erase', 'read', 0, window_block + 100, 16, True)",
                         "checks['identical_to_reference'] = not different"):
            self.assertIn(fragment, source)

    def test_ext4_rewrite_keeps_interior_holes(self):
        from Emulation import userdata
        from Emulation.graphics import ext4edit
        blocks, _ = userdata.make_ext4(40 << 20, {'/k706/template': b'label donor'})
        fs = ext4edit.Ext4(lambda n: blocks.get(n, bytes(4096)))
        template = fs.lookup('/k706/template')
        number, first, count = fs.create_file('/k706', 'sparse.so', bytes([7]) * (3 * 4096), template)
        inode = bytearray(fs.inode(number))
        struct.pack_into('<HHHH', inode, 0x28, 0xF30A, 2, 4, 0)                      # two extents, hole at 1
        struct.pack_into('<IHHI', inode, 0x34, 0, 1, 0, first)
        struct.pack_into('<IHHI', inode, 0x40, 2, 1, 0, first + 2)
        fs.write_inode(number, bytes(inode))
        content = bytes([9]) * 4096 + bytes(4096) + bytes([8]) * 4096
        fs.rewrite_file('/k706/sparse.so', content)
        self.assertEqual(content, fs.read(fs.inode(number)))
        self.assertEqual([(0, first, 1), (2, first + 2, 1)], fs.extents(fs.inode(number)))
        with self.assertRaisesRegex(ext4edit.Ext4Error, 'does not fit'):
            fs.rewrite_file('/k706/sparse.so', bytes([1]) * (3 * 4096))              # data in the hole
        with self.assertRaisesRegex(ext4edit.Ext4Error, 'does not fit'):
            fs.rewrite_file('/k706/sparse.so', content + bytes(4096))                 # beyond the last block

    def test_w47_adaptations_contract(self):
        """W-47 A and B: the PermissionController timeout scales like the Watchdog (one MOVZ), bootanim-off is one
        vendor rc; long layer names fall back to short codes below the Windows path limit."""
        from Emulation import adaptations
        self.assertEqual((1, 10, 655360), adaptations.scaled_timeout(30000, 20, 'permctrl'))
        self.assertEqual((0, 30000, 30000), adaptations.scaled_timeout(30000, 1, 'permctrl'))
        self.assertEqual(adaptations.watchdog_timeout(5), adaptations.scaled_timeout(60000, 5, 'watchdog'))
        self.assertEqual(0xD2A00140, adaptations.movz_with(adaptations.PERMCTRL_AOT_WORDS[0], 1, 10))
        self.assertEqual(set(adaptations.ADAPTATIONS), set(adaptations.SHORT_NAMES))
        self.assertEqual(set(adaptations.ADAPTATIONS), set(adaptations.APPLY))
        self.assertEqual(('watchdog-scale', 'permctrl-timeout'), adaptations.SYSTEM_ADAPTATIONS)
        self.assertEqual({'watchdog_multiplier': 5.0, 'permctrl_multiplier': 20.0},
                         adaptations.settings_for(adaptations.parse('all')))
        self.assertEqual({}, adaptations.settings_for(('gralloc-linear',)))          # older layers keep their id
        rc = adaptations.BOOTANIM_RC
        self.assertIn('on early-init\n    setprop debug.sf.nobootanimation 1\n', rc)
        self.assertEqual(['/vendor/etc/init/k706-a10emu-bootanim.rc'], adaptations.ADAPTATIONS['bootanim-off']['files'])
        everything = adaptations.parse('all')
        layer, stamp = adaptations.layer_paths(everything, 'k706-state-first-boot-scan.qcow2', 'a2d954a5' * 8)
        self.assertLessEqual(len(str(layer)), adaptations.MAX_LAYER_PATH)
        self.assertEqual('a10emu-gl+qs+wd+sb+tb+pc+ba-a2d954a5-on-k706-state-first-boot-scan.qcow2', layer.name)
        short, _ = adaptations.layer_paths(('gralloc-linear',), 'x.qcow2', 'c2a0944c' * 8)
        self.assertEqual('a10emu-gralloc-linear-c2a0944c-on-x.qcow2', short.name)    # short paths keep full names


@unittest.skipUnless((LOCAL / 'Firmware.zip').is_file() and (LOCAL / 'gfx' / 'downloads').is_dir(),
                     'private lab inputs and the W-33 download')
class AdaptationLabTests(unittest.TestCase):
    """A10_EMU adaptations against the original vendor partition (W-37 A, W-39 B)."""

    def test_original_32bit_gralloc_has_one_initialiser(self):
        from Emulation.graphics import afbc
        result = afbc.analyse_arm32(afbc.load_original_gralloc(path=afbc.GRALLOC32_PATH))
        self.assertEqual(known('/vendor' + afbc.GRALLOC32_PATH), result['sha256'])
        self.assertEqual(40, result['machine'])                                       # EM_ARM
        self.assertEqual('0xa5c4', result['initialiser'])
        self.assertEqual(['0xa568', '0xa6fa', '0xa79e', '0xad1e', '0xb014'], result['initialiser_callers'])
        self.assertEqual({'0x12868': 0x188F, '0x12870': 0x1803, '0x12878': 0x807, '0x12880': 0, '0x12888': 0},
                         result['capability_words'])
        self.assertEqual([], result['stores_outside_initialiser'])
        self.assertEqual({1: ['0x12868'], 2: ['0x12878'], 3: ['0x12880'], 4: ['0x12870'], 5: ['0x12888']},
                         result['ip_dispatch'])
        self.assertEqual({'gpu': 0x188F, 'dpu': 0x807}, result['caps'])              # same policy as 64-bit
        self.assertEqual(['0xa5de'], result['gpu_immediate_sites'])
        self.assertEqual('0x300000001', result['rgba8888_gpu_to_dpu_internal_format'])

    def test_gralloc_linear_changes_one_byte_per_immediate(self):
        from Emulation.graphics import afbc
        expected = {afbc.GRALLOC_PATH: ['0xd770', '0xd954', '0xda90', '0xdccc', '0xe508', '0xe5c0'],
                    afbc.GRALLOC32_PATH: ['0xa5de']}
        for path, offsets in expected.items():
            original = afbc.load_original_gralloc(path=path)
            patched, records, before = afbc.with_gpu_capability(original, 0x188D)
            self.assertEqual(offsets, [record['file_offset'] for record in records])
            self.assertEqual(len(offsets), sum(1 for a, b in zip(original, patched) if a != b))
            self.assertEqual(known('a10emu/gralloc-linear/vendor' + path), hashlib.sha256(patched).hexdigest())
            after = afbc.analyse(patched) if patched[4] == 2 else afbc.analyse_arm32(patched)
            self.assertEqual({'gpu': 0x188D, 'dpu': 0x807}, after['caps'])
            self.assertEqual('0x1', after['rgba8888_gpu_to_dpu_internal_format'])

    def test_adaptation_plan_changes_only_the_listed_files(self):
        from Emulation import adaptations
        runs, record, _, before, after = adaptations.plan(('gralloc-linear', 'quiet-services'))
        self.assertEqual(['/vendor/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc',
                          '/vendor/etc/init/android.hardware.vibrator@1.0-service.rc',
                          '/vendor/etc/init/refnotify.rc', '/vendor/etc/init/storageproxyd_androidp.rc',
                          '/vendor/etc/init/tsupplicant.rc', '/vendor/lib/hw/gralloc.ums512.so',
                          '/vendor/lib64/hw/gralloc.ums512.so'], record['changed_paths'])
        self.assertEqual(set(before), set(after))                                    # no file added or removed
        self.assertTrue(record['vendor_check']['ok'])
        self.assertLessEqual(record['blocks_written'], 12)
        services = {service for item in record['changes']['quiet-services'] for service in item['services']}
        self.assertEqual(set(adaptations.QUIET_SERVICES), services)
        only_gralloc = adaptations.plan(('gralloc-linear',))[1]
        self.assertEqual(['/vendor/lib/hw/gralloc.ums512.so', '/vendor/lib64/hw/gralloc.ums512.so'],
                         only_gralloc['changed_paths'])                              # each adaptation separable

    def test_six_services_have_no_interface_and_only_factory_starts(self):
        """W-39 B premise: no hwservicemanager start; explicit starts only in factory-test/calibration modes."""
        from Emulation import adaptations
        from Emulation.graphics import ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/vendor.img')
        vendor = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            starts = []
            for path, number, inode in vendor.walk():
                if not path.endswith('.rc'):
                    continue
                content = vendor.read(inode).decode('utf-8', 'replace')
                section = None
                for line in content.split('\n'):
                    words = line.strip().split()
                    if words and words[0] in ('on', 'service', 'import'):
                        section = line.strip()
                    if len(words) == 2 and words[0] in ('start', 'restart') and words[1] in adaptations.QUIET_SERVICES:
                        starts.append((words[1], section))
                for service, (rc, _, _) in adaptations.QUIET_SERVICES.items():
                    if path == rc:
                        options = adaptations.service_block(content.split('\n'), service)[1]
                        self.assertFalse([o for o in options if o.startswith('interface')], service)
                        self.assertNotIn('disabled', options)
        finally:
            vendor.source.close()
        self.assertEqual(sorted([('vendor.nsproxy', 'on property:vendor.sprd.storageproxyd.enabled=1'),
                                 ('vendor.refnotify', 'on cali-start'),
                                 ('vendor.refnotify', 'on factorytest-start'),
                                 ('vendor.rpmbproxy', 'on property:vendor.sprd.storageproxyd.enabled=1'),
                                 ('vendor.tsupplicant', 'on property:vendor.sprd.tsupplicant.enabled=1')]),
                         sorted(starts))

    def test_watchdog_scale_patches_two_aot_sites(self):
        """W-43: exactly the two MOVZ #60000 of Watchdog.<init>() and addThread(Handler) change (6 bytes)."""
        from Emulation import adaptations
        runs, record, _, before, after = adaptations.plan(('watchdog-scale',), {'watchdog_multiplier': 5})
        self.assertEqual(['/system/framework/oat/arm64/services.odex'], record['changed_paths'])
        self.assertEqual([], record['created_paths'])
        self.assertEqual(before, after)                                               # vendor untouched
        item = record['changes']['watchdog-scale'][0]
        self.assertEqual(known(adaptations.WATCHDOG_ODEX), item['sha256_before'])
        self.assertEqual(known('a10emu/watchdog-scale-5' + adaptations.WATCHDOG_ODEX), item['sha256_after'])
        self.assertEqual({'version': '170', 'stored_checksum': item['oat']['stored_checksum'],
                          'compiler_filter': 'speed'}, item['oat'])
        self.assertEqual([60000, 327680], item['timeout_ms'])
        self.assertEqual([30000, 163840], item['waited_half_ms'])
        self.assertEqual(5, item['check_interval_sites_in_run'])                       # CHECK_INTERVAL untouched
        self.assertEqual(6, item['bytes_changed'])
        self.assertEqual([('com.android.server.Watchdog.<init>()V', 0x156E580, '0xd29d4c15', '0xd2a000b5'),
                          ('com.android.server.Watchdog.addThread(Landroid/os/Handler;)V', 0x156F0E4, '0xd29d4c03',
                           '0xd2a000a3')],
                         [(s['method'], s['file_offset'], s['word_before'], s['word_after']) for s in item['sites']])
        self.assertEqual([209596, 209597], record['system']['blocks_written'])
        self.assertTrue(record['system']['check_before']['ok'] and record['system']['check_after']['ok'])
        self.assertEqual([8192], [len(data) for _, data in runs])

    def test_sockbuf_and_touch_files_are_new_vendor_files(self):
        """W-39 C, W-46: two new files each, with the owner, mode and label of their vendor templates."""
        from Emulation import adaptations
        from Emulation.guest import build as guest
        try:
            guest.find_llvm()
        except guest.BuildError as exc:
            self.skipTest(str(exc))
        runs, record, _, before, after = adaptations.plan(('init-sockbuf', 'touch-bridge'))
        created = ['/vendor/bin/k706-sockbuf', '/vendor/bin/k706-touchd', '/vendor/etc/init/k706-a10emu-sockbuf.rc',
                   '/vendor/etc/init/k706-a10emu-touch.rc']
        self.assertEqual(created, record['created_paths'])
        self.assertFalse(set(before) - set(after))                                      # nothing removed
        for path in created:
            mode, uid, gid, _, digest, label = after[path[len('/vendor'):]]
            binary = '/bin/' in path
            self.assertEqual(('0o100755', 0, 2000, 'u:object_r:vendor_file:s0') if binary else
                             ('0o100644', 0, 0, 'u:object_r:vendor_configs_file:s0'), (mode, uid, gid, label))
        changed_existing = [path for path in record['changed_paths'] if path not in created]
        self.assertTrue(all(path in ('/vendor/bin', '/vendor/etc/init') for path in changed_existing),
                        changed_existing)                                              # only their directories

    def test_ramdisk_with_sockbuf_unpacks_like_the_kernel(self):
        """W-39 C: the original gzip cpio stays first and byte-identical; the shim arrives in a second archive."""
        import gzip
        from Emulation import adaptations, stock
        from Emulation.guest import build as guest
        try:
            binary, _ = guest.program(adaptations.SOCKBUF_PROGRAM)
        except guest.BuildError as exc:
            self.skipTest(str(exc))
        _, ramdisk = stock.load_stock()
        extended, record = adaptations.ramdisk_with_sockbuf(ramdisk)
        self.assertEqual(ramdisk, extended[:len(ramdisk)])
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        first = stream.decompress(extended)
        self.assertIn(b'TRAILER!!!', first[-1024:])
        second = gzip.decompress(stream.unused_data.lstrip(b'\0'))
        self.assertEqual(adaptations.newc('k706-sockbuf', binary, 0o100755, 1), second[:len(second) - 124])
        self.assertEqual(len(extended), record['bytes'])
        dtb, edits = stock.derive_k706_dtb(stock.load_runtime_dtb(), 2 << 30, 4, len(extended),
                                           extra_args=(adaptations.SOCKBUF_BOOTARG,), touch_bridge=True)
        tree = fdt.Tree.parse(dtb)
        self.assertTrue(tree.find('/chosen').text('bootargs').endswith(' loglevel=8 rdinit=/k706-sockbuf'))
        end = struct.unpack('>Q', tree.find('/chosen').get('linux,initrd-end'))[0]
        self.assertEqual(stock.K706_INITRD + len(extended), end)
        bridge = tree.find(stock.K706_TOUCH_UART)
        self.assertEqual([0, 0x70F00000, 0, 0x100], bridge.cells('reg'))
        self.assertEqual([0, 9, 4], bridge.cells('interrupts'))
        self.assertEqual('okay', bridge.text('status'))
        self.assertEqual(stock.K706_TOUCH_UART, tree.find('/aliases').text('serial3'))
        plain = fdt.Tree.parse(stock.derive_k706_dtb(stock.load_runtime_dtb(), 2 << 30, 4, len(ramdisk))[0])
        self.assertIsNone(plain.find(stock.K706_TOUCH_UART))                             # STOCK runs unchanged

    def test_original_init_never_sets_the_send_buffer(self):
        """W-39 C premise (E-A10-SOCKBUF-STATIC): the original /system/bin/init calls setsockopt once, with
        SOL_SOCKET/SO_PASSCRED, and creates both of its socket pairs as AF_UNIX SOCK_SEQPACKET|SOCK_CLOEXEC, so a
        socket pair's send buffer is net.core.wmem_default at its creation."""
        from Emulation.graphics import ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            elf = system.read(system.inode(system.lookup('/system/bin/init')))
        finally:
            system.source.close()
        self.assertEqual(known('/system/bin/init'), hashlib.sha256(elf).hexdigest())
        shoff, = struct.unpack_from('<Q', elf, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', elf, 0x3A)
        sections = [struct.unpack_from('<IIQQQQIIQQ', elf, shoff + i * shentsize) for i in range(shnum)]
        names = sections[shstrndx]
        by_name = {elf[names[4] + s[0]:elf.index(b'\0', names[4] + s[0])].decode(): s for s in sections}
        dynsym, dynstr, rela, plt, text = (by_name[n] for n in ('.dynsym', '.dynstr', '.rela.plt', '.plt', '.text'))
        stubs = {}
        for index in range(rela[5] // 24):
            info, = struct.unpack_from('<Q', elf, rela[4] + index * 24 + 8)
            name_offset, = struct.unpack_from('<I', elf, dynsym[4] + (info >> 32) * 24)
            name = elf[dynstr[4] + name_offset:elf.index(b'\0', dynstr[4] + name_offset)].decode()
            stubs[name] = plt[3] + 32 + 16 * index                                       # lld: 32-byte PLT0
        calls = {'setsockopt': [], 'socketpair': []}
        for offset in range(0, text[5], 4):
            word, = struct.unpack_from('<I', elf, text[4] + offset)
            if word & 0xFC000000 != 0x94000000:
                continue
            imm = word & 0x03FFFFFF
            target = text[3] + offset + ((imm - (1 << 26) if imm & (1 << 25) else imm) << 2)
            for name in calls:
                if target == stubs[name]:
                    calls[name].append([struct.unpack_from('<I', elf, text[4] + offset - 4 * k)[0]
                                        for k in range(1, 9)])
        self.assertEqual(1, len(calls['setsockopt']))
        self.assertIn(0x321C03E2, calls['setsockopt'][0])                              # orr w2, wzr, #0x10
        self.assertIn(0x320003E1, calls['setsockopt'][0])                              # orr w1, wzr, #0x1
        self.assertEqual(2, len(calls['socketpair']))
        for before_call in calls['socketpair']:
            self.assertIn(0x320003E0, before_call)                                       # orr w0, wzr, #0x1
            self.assertIn(0x528000A1, before_call)                                       # mov w1, #0x5
            self.assertIn(0x72A00101, before_call)                                       # movk w1, #0x8, lsl #16

    def test_original_permission_controller_request_timeout(self):
        """KNOWN_ISSUES 63 (E-A10-PERMCTRL-TIMEOUT): PermissionControllerManager$RemoteService.
        getRemoteRequestMillis() of the original framework returns 30,000 ms, both in framework.jar
        (const-wide/16 v0, #0x7530; return-wide v0) and in the AOT code of the boot image (movz x0, #0x7530; ret).
        A PermissionPolicyService request that outlasts it crashes system_server by design."""
        from Emulation.graphics import ext4edit, swiftshader
        sys.path.insert(0, str(DEV / 'Scripts'))
        import dexinfo
        import oatinfo
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            jar = system.read(system.inode(system.lookup('/system/framework/framework.jar')))
            boot_oat = system.read(system.inode(system.lookup('/system/framework/arm64/boot-framework.oat')))
        finally:
            system.source.close()
        self.assertEqual(known('/system/framework/framework.jar'), hashlib.sha256(jar).hexdigest())
        self.assertEqual(known('/system/framework/arm64/boot-framework.oat'), hashlib.sha256(boot_oat).hexdigest())
        descriptor = 'Landroid/permission/PermissionControllerManager$RemoteService;'
        dexes = dexinfo.from_bytes(jar, 'framework.jar')
        bytecode = {}
        for dex in dexes:
            for entry in dex.classes():
                if entry['name'] != descriptor:
                    continue
                for index, _, code_offset in dex.methods(entry['class_data']):
                    insns, = struct.unpack_from('<I', dex.data, code_offset + 12)
                    bytecode[dex.method(index).split('->', 1)[1]] = \
                        dex.data[code_offset + 16:code_offset + 16 + 2 * insns].hex()
        self.assertEqual('160030751000', bytecode['getRemoteRequestMillis()J'])     # 30000 ms
        self.assertEqual('160010271000', bytecode['getTimeoutIdleBindMillis()J'])   # 10000 ms
        aot = {item['method']: item for item in oatinfo.class_methods(boot_oat, dexes, descriptor)}
        item = aot['getRemoteRequestMillis()J']
        self.assertEqual(8, item['code_size'])
        self.assertEqual((0xD28EA600, 0xD65F03C0), struct.unpack_from('<II', boot_oat, item['code_offset']))



    def test_permctrl_timeout_patches_one_aot_site(self):
        """W-47 A: only the MOVZ of PermissionControllerManager$RemoteService.getRemoteRequestMillis() in the
        original arm64 boot-framework.oat changes (30000 -> 655360 ms at 20); the dex bytecode is checked too."""
        from Emulation import adaptations
        runs, record, _, before, after = adaptations.plan(('permctrl-timeout',), {'permctrl_multiplier': 20})
        self.assertEqual(['/system/framework/arm64/boot-framework.oat'], record['changed_paths'])
        self.assertEqual(before, after)
        item = record['changes']['permctrl-timeout'][0]
        self.assertEqual(known(adaptations.PERMCTRL_OAT), item['sha256_before'])
        self.assertEqual([30000, 655360], item['timeout_ms'])
        self.assertEqual('160030751000', item['jar']['dex_code'])
        site = item['sites'][0]
        self.assertEqual((32156512, '0xd28ea600', '0xd2a00140'),
                         (site['file_offset'], site['word_before'], site['word_after']))
        self.assertLessEqual(item['bytes_changed'], 4)
        self.assertEqual(1, len(record['system']['blocks_written']))

    def test_bootanim_off_is_one_new_vendor_file(self):
        """W-47 B: one new vendor rc (0644 root:root, vendor_configs_file) and nothing else."""
        from Emulation import adaptations
        runs, record, _, before, after = adaptations.plan(('bootanim-off',))
        self.assertEqual(['/vendor/etc/init/k706-a10emu-bootanim.rc'], record['created_paths'])
        self.assertEqual(['/vendor/etc/init/k706-a10emu-bootanim.rc'], record['changed_paths'])
        item = record['changes']['bootanim-off'][0]
        self.assertEqual(('0o100644', 0, 0, 'u:object_r:vendor_configs_file:s0'),
                         (item['mode'], item['uid'], item['gid'], item['selinux']))
        self.assertEqual(adaptations.BOOTANIM_RC, item['content'])

    def test_original_bootanimation_honours_the_property(self):
        """W-47 B premise: the original /system/bin/bootanimation reads debug.sf.nobootanimation (AOSP: exit at
        once when set) and bootanim is a disabled oneshot service started by SurfaceFlinger."""
        from Emulation.graphics import ext4edit, swiftshader
        start, length = swiftshader.stored_member(LOCAL / 'Firmware.zip', 'raw/system.img')
        system = ext4edit.Ext4(ext4edit.FileBlocks([(LOCAL / 'Firmware.zip', start, length)]))
        try:
            binary = system.read(system.inode(system.lookup('/system/bin/bootanimation')))
            rc = system.read(system.inode(system.lookup('/system/etc/init/bootanim.rc'))).decode()
            zygote32 = system.read(system.inode(system.lookup('/system/bin/app_process32')))[:20]
        finally:
            system.source.close()
        self.assertEqual(known('/system/bin/bootanimation'), hashlib.sha256(binary).hexdigest())
        self.assertIn(b'debug.sf.nobootanimation', binary)
        self.assertIn('    disabled\n    oneshot\n', rc)
        self.assertEqual((1, 40), (zygote32[4], struct.unpack_from('<H', zygote32, 18)[0]))   # AArch32 (HVF: no)

@unittest.skipUnless((LOCAL / 'S3.zip').is_file(), 'private lab receipts')
class A10EmuReceiptTests(unittest.TestCase):
    """A10_EMU run receipts (Local/S3.zip, prefix a10emu/): kept apart from STOCK, what each adaptation changed."""

    @classmethod
    def setUpClass(cls):
        cls.archive = zipfile.ZipFile(LOCAL / 'S3.zip')
        cls.names = cls.archive.namelist()
        cls.runs = []
        for name in cls.names:
            if name.startswith('a10emu/k706-') and name.endswith('/result.json'):
                cls.runs.append(json.loads(cls.archive.read(name)))
        cls.runs.sort(key=lambda run: run['token'])

    @classmethod
    def tearDownClass(cls):
        cls.archive.close()

    def read(self, run, name):
        try:
            return self.archive.read(run['token'] + name).decode('utf-8', 'replace')
        except KeyError:
            return None

    def first_run(self):
        runs = [run for run in self.runs if run['token'] == 'a10emu/k706-1797624085054422400/']
        if not runs:
            self.skipTest('no receipt of the first A10_EMU warm boot')
        return runs[0]

    def test_configurations_never_mix(self):
        """No stock/ receipt claims A10_EMU or carries adaptations; every a10emu/ receipt is A10_EMU."""
        for name in self.names:
            if name.startswith('stock/k706-') and name.endswith('/result.json'):
                run = json.loads(self.archive.read(name))
                self.assertEqual('STOCK', run.get('configuration'), name)
                self.assertNotIn('adaptations', run, name)
        for run in self.runs:
            self.assertEqual('A10_EMU', run['configuration'])
            self.assertEqual('T-A10EMU-BOOT', run['test'])
            self.assertIn('not STOCK', run['strategy'])

    def test_first_run_layer_and_state(self):
        run = self.first_run()
        adaptations = run['adaptations']
        self.assertEqual(['gralloc-linear', 'quiet-services'], adaptations['adaptations'])
        self.assertEqual('4a93ee69293ecfb3c8a1c3f13777eb07d730d3b6d6873f3dfdd0156653bb234f', adaptations['layer_sha256'])
        self.assertEqual(7, len(adaptations['changed_paths']))
        self.assertEqual('first-boot-scan', run['emmc']['state']['name'])
        self.assertEqual('a10emu-boot-1', run['saved_state']['name'])
        self.assertIsNone(run['error'])

    def test_gralloc_linear_presents_the_original_boot_animation(self):
        """W-37 A: the HWC output is RGBA8888 without fbc and the DPU scan-out shows changing frames."""
        run = self.first_run()
        flinger = self.read(run, 'data/local/tmp/k706-sf-2.txt')
        self.assertRegex(flinger, r'Output:GPU - RGBA8888 \|\s+N \|\s+720 \|\s+1280')     # STOCK: fbc Y
        self.assertIn('ANativeWindow=', flinger)
        frames = []
        for moment in ('01500', '02100', '03900'):
            data = self.archive.read(run['token'] + f'screen-{moment}.ppm')
            header, pixels = data.split(b'\n255\n', 1)
            self.assertTrue(header.startswith(b'P6\n720 1280'))
            frames.append(pixels)
            self.assertGreater(sum(1 for value in pixels[::97] if value > 16), 500, moment)     # not black
        self.assertNotEqual(frames[0], frames[1])                                    # the animation advances
        self.assertNotEqual(frames[1], frames[2])

    def test_quiet_services_until_hwservicemanager_restart(self):
        """W-39 B: none of the six starts through class_start; class_restart hal after the
        hwservicemanager death (SIGPIPE) starts disabled HALs again (E-A10-CLASSRESTART)."""
        run = self.first_run()
        console = self.read(run, 'console.log')
        death = re.search(r"\[\s*([\d.]+)\] c\d init: Service 'hwservicemanager' \(pid \d+\) received signal 13", console)
        self.assertIsNotNone(death)
        quiet = ('vendor.rpmbproxy', 'vendor.tsupplicant', 'vendor.vibrator-1-0', 'vendor.unisoc.keymaster-4-0',
                 'vendor.refnotify', 'vendor.nsproxy')
        starts = [(float(time_), name) for time_, name in
                  re.findall(r"\[\s*([\d.]+)\] c\d init: starting service '([^']+)'", console) if name in quiet]
        self.assertTrue(starts)
        self.assertTrue(all(moment > float(death.group(1)) for moment, _ in starts), starts)
        self.assertIn("Command 'class_restart hal' action=onrestart (<Service 'hwservicemanager' onrestart>", console)
        properties = self.read(run, 'data/local/tmp/k706-props-1.txt')
        self.assertNotIn('[init.svc.vendor.vibrator-1-0]', properties)              # never started before
        self.assertIn('[init.svc.bootanim]: [running]', properties)

    def test_emmc_trim_is_the_next_blocker(self):
        """E-A10-FSTRIM: vold trims /data; the eMMC model writes every erased block (48.5 GB of overlay)."""
        run = self.first_run()
        self.assertIn('Starting trim of /data', self.read(run, 'data/local/tmp/k706-logcat.txt'))
        self.assertIn('ext4_trim_fs', self.read(run, 'console.log'))
        self.assertGreater(run['saved_state']['bytes'], 40 << 30)
        init = self.read(run, 'data/local/tmp/k706-init-3.txt')
        self.assertIn('/proc/1/task/1 init unix_stream_read_generic', init)          # deadlock signature again
        self.assertIn('init sock_alloc_send_pskb', init)
        self.assertEqual(0, run['mcu_link']['guest_to_mcu_bytes'])                   # ttyS0 still unopened
        self.assertIn('0: uart:SPX mmio:0x70000000 irq:6 tx:0 rx:0', self.read(run, 'data/local/tmp/k706-tty-3.txt'))

    def test_stock_baseline_unchanged_after_a10emu_runs(self):
        receipts = [name for name in self.names if name.startswith('a10emu/baseline-') and name.endswith('.json')]
        verdicts = [json.loads(self.archive.read(name)).get('verdict', {}) for name in sorted(receipts)]
        compared = [verdict for verdict in verdicts if 'differences' in verdict]
        if not compared:
            self.skipTest('no baseline comparison receipt yet')
        self.assertEqual([], compared[-1]['differences'])
        self.assertGreaterEqual(compared[-1]['files'], 28)

    def test_second_run_quiet_services_trim_and_watchdog(self):
        """E-A10-BOOT2, E-A10-WATCHDOG: W-40 and W-39 B hold in a full boot; S8 fails on the Watchdog (KI 57)."""
        runs = [run for run in self.runs if run['token'] == 'a10emu/k706-1797670055568575300/']
        if not runs:
            self.skipTest('no receipt of the second A10_EMU warm boot')
        run = runs[0]
        console = self.read(run, 'console.log')
        for service in ('vendor.rpmbproxy', 'vendor.tsupplicant', 'vendor.vibrator-1-0',
                        'vendor.unisoc.keymaster-4-0', 'vendor.refnotify', 'vendor.nsproxy'):
            self.assertNotIn(f"starting service '{service}'", console)
        self.assertNotIn("Command 'class_restart", console)
        self.assertLess(run['saved_state']['bytes'], 100 << 20)                       # 45 MB, not 48.5 GB
        listing = json.loads(self.read(run, 'data-listing.json'))
        self.assertEqual(5, sum(1 for entry in listing if entry['path'].startswith('/system/dropbox/storage_trim@')))
        self.assertGreaterEqual(sum(1 for entry in listing
                                    if entry['path'].startswith('/system/dropbox/system_server_watchdog@')), 9)
        for index in range(1, 6):
            init = self.read(run, f'data/local/tmp/k706-init-{index}.txt')
            self.assertNotIn('sock_alloc_send_pskb', init)                             # no init deadlock
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertIn('WATCHDOG KILLING SYSTEM PROCESS: Blocked in handler on main thread (main)', logcat)
        self.assertIn('Cmd send remountUidExternalStorage', logcat)
        self.assertNotIn('[sys.boot_completed]: [1]', self.read(run, 'data/local/tmp/k706-props-5.txt'))
        self.assertEqual(0, run['mcu_link']['guest_to_mcu_bytes'])

    def test_third_run_smp8_slower_and_init_deadlock(self):
        """E-A10-BOOT3: 8 vCPUs slower than 4; the init deadlock (KI 53) returns without the six services."""
        runs = {run['token']: run for run in self.runs}
        second, third = (runs.get('a10emu/k706-1797670055568575300/'), runs.get('a10emu/k706-1797677756987480100/'))
        if not second or not third:
            self.skipTest('receipts of the second and third A10_EMU warm boots needed')
        self.assertEqual((4, 2048, 8, 4096), (second['smp'], second['mem_mib'], third['smp'], third['mem_mib']))

        def stamp(console, pattern):
            match = re.search(r'\[\s*([\d.]+)\][^\n]*' + pattern, console)
            return float(match.group(1))

        consoles = [self.read(run, 'console.log') for run in (second, third)]
        for pattern in (r"Command 'mount_all /vendor/etc/fstab", r"starting service 'zygote'",
                        r"starting service 'bootanim'"):
            fast, slow = (stamp(console, pattern) for console in consoles)
            self.assertGreater(slow, 1.5 * fast, pattern)                             # about 1.7 times slower
        console = consoles[1]
        for service in ('vendor.rpmbproxy', 'vendor.tsupplicant', 'vendor.vibrator-1-0',
                        'vendor.unisoc.keymaster-4-0', 'vendor.refnotify', 'vendor.nsproxy'):
            self.assertNotIn(f"starting service '{service}'", console)
        self.assertEqual(third['console_tap']['bytes'], len(console.encode('utf-8', 'replace')))   # whole console
        init_times = [float(t) for t in re.findall(r'^\[\s*([\d.]+)\][^\n]* init: ', console, re.M)]
        self.assertLess(max(init_times), 2200)                                        # init silent after 2190 s
        self.assertGreater(max(float(t) for t in re.findall(r'^\[\s*([\d.]+)\]', console, re.M)), 7000)
        self.assertIn("init: Service 'zygote' (pid 1914) received signal 9", console)
        init = self.read(third, 'data/local/tmp/k706-init-1.txt')
        self.assertIn('init unix_stream_read_generic', init)                         # E-S3-INIT-DEADLOCK
        self.assertIn('init sock_alloc_send_pskb', init)
        props = self.read(third, 'data/local/tmp/k706-props-1.txt')
        self.assertNotIn('[sys.boot_completed]: [1]', props)
        self.assertNotIn('init.svc.vendor.unisoc.keymaster-4-0', props)
        self.assertEqual('K706-BOOT--150', self.read(third, 'data/local/tmp/k706-boot.txt').strip())
        logcat = self.read(third, 'data/local/tmp/k706-logcat.txt.2')
        self.assertIn('Watchdog: WAITED_HALF', logcat)
        self.assertIn('at com.android.server.pm.PackageManagerServiceEx.<init>', logcat)
        self.assertEqual(0, third['mcu_link']['guest_to_mcu_bytes'])
        self.assertLess(third['saved_state']['bytes'], 100 << 20)

    def test_fourth_run_read_ahead_and_watchdog(self):
        """E-A10-BOOT4: patch 0005 changes the read pattern, the CPU-bound boot is not faster; S8 still fails on the
        Watchdog (KI 57)."""
        runs = {run['token']: run for run in self.runs}
        second, fourth = (runs.get('a10emu/k706-1797670055568575300/'), runs.get('a10emu/k706-1797685433161336500/'))
        if not second or not fourth:
            self.skipTest('receipts of the second and fourth A10_EMU warm boots needed')
        self.assertEqual((4, 2048, 4, 2048), (second['smp'], second['mem_mib'], fourth['smp'], fourth['mem_mib']))
        self.assertEqual('2bbadc2434726a9fbf45bace3b83ce5fe5519c1a66c4cec95cb3373a76db9b4b', fourth['qemu']['sha256'])

        def logcat(run):
            names = sorted(n for n in self.names if n.startswith(run['token'] + 'data/local/tmp/k706-logcat.txt'))
            return ''.join(self.archive.read(n).decode('utf-8', 'replace') for n in names)

        # class preloading of the first zygote of each run (pid 1858 and 1859): about the same, CPU bound; a
        # preload_start/preload_end pairing across zygote instances is not comparable (logd dropped lines)
        self.assertIn('1858 I Zygote  : ...preloaded 7590 classes in 74248ms.', logcat(second))
        self.assertIn('1859 I Zygote  : ...preloaded 7590 classes in 69021ms.', logcat(fourth))
        text = logcat(fourth)
        self.assertIn('WATCHDOG KILLING SYSTEM PROCESS: Blocked in handler on main thread (main)', text)
        self.assertIn('at android.os.IVold$Stub$Proxy.remountUid', text)
        self.assertIn('Pausing HandlerChecker: main thread for reason: dexopt', text)
        progress = self.read(fourth, 'data/local/tmp/k706-progress.txt')
        self.assertIn('ssn=7', progress)                                              # seven system_server starts
        probes = self.read(fourth, 'data/local/tmp/k706-probe.txt').splitlines()
        self.assertTrue(all(' rc=0 ' in line for line in probes[:11]))                # answered until 5509 s
        self.assertIn('K706-SETPROP-w110 rc=137', probes[11])                         # then the init deadlock
        self.assertIn('init sock_alloc_send_pskb', self.read(fourth, 'data/local/tmp/k706-init-1.txt'))
        console = self.read(fourth, 'console.log')
        for service in ('vendor.rpmbproxy', 'vendor.tsupplicant', 'vendor.vibrator-1-0',
                        'vendor.unisoc.keymaster-4-0', 'vendor.refnotify', 'vendor.nsproxy'):
            self.assertNotIn(f"starting service '{service}'", console)
        self.assertNotIn("Received control message 'restart' for 'hwservicemanager'", console)
        self.assertEqual("RuntimeError('firmware stopped: unexpected return or timeout None')",
                         fourth['mcu_link']['error'])                                 # KI 59, host standby
        self.assertEqual(0, fourth['mcu_link']['guest_to_mcu_bytes'])

    def test_w41_forced_class_restart(self):
        """E-A10-W41: oneshot keeps each of the six to one start; the restart wave itself deadlocks init (KI 53)."""
        runs = [run for run in self.runs if run['token'] == 'a10emu/k706-1797693060994160000/']
        if not runs:
            self.skipTest('no receipt of the dedicated W-41 run')
        run = runs[0]
        self.assertTrue(run['host_keep_awake'])
        console = self.read(run, 'console.log')
        self.assertIn("Received control message 'restart' for 'hwservicemanager'", console)
        for command in ('class_restart main', 'class_restart hal', 'class_restart early_hal'):
            self.assertIn(f"Command '{command}' action=onrestart (<Service 'hwservicemanager' onrestart>", console)
        starts = re.findall(r"init: starting service '([^']+)'", console)
        self.assertEqual({'vendor.refnotify': 1, 'vendor.vibrator-1-0': 1, 'vendor.unisoc.keymaster-4-0': 1},
                         {name: starts.count(name) for name in ('vendor.refnotify', 'vendor.vibrator-1-0',
                                                                 'vendor.unisoc.keymaster-4-0')})
        for name in ('vendor.rpmbproxy', 'vendor.nsproxy', 'vendor.tsupplicant'):
            self.assertNotIn(name, starts)
        exit_time = float(re.search(r"\[\s*([\d.]+)\][^\n]*Service 'vendor.refnotify' \(pid \d+\) exited", console).group(1))
        later = [float(t) for t in re.findall(r"^\[\s*([\d.]+)\][^\n]* init: starting service", console, re.M)]
        self.assertGreater(max(later), exit_time + 5)                                # init still starting others
        init_times = [float(t) for t in re.findall(r'^\[\s*([\d.]+)\][^\n]* init: ', console, re.M)]
        self.assertLess(max(init_times), 1530)                                        # silent after the wave
        probes = self.read(run, 'data/local/tmp/k706-probe.txt').splitlines()
        self.assertIn(' rc=0 ', probes[0])
        self.assertTrue(all(' rc=137 ' in line for line in probes[1:]))
        self.assertIn('unix_stream_read_genericsock_alloc_send_pskb',
                      self.read(run, 'data/local/tmp/k706-progress.txt'))
        self.assertIsNone(run['mcu_link']['error'])
        self.assertEqual(33, run['mcu_link']['mcu_to_guest_bytes'])

    def test_sixth_run_watchdog_scale_and_init_sockbuf(self):
        """E-A10-BOOT6 (W-43 at 5x, W-39 C): both adaptations applied in the guest; init answered every setprop
        probe across nine system_server restart waves; the Watchdog still killed system_server at 327 s; the
        vendor rescue daemon finally requested a reboot."""
        runs = [run for run in self.runs if run['token'] == 'a10emu/k706-1797705320366404100/']
        if not runs:
            self.skipTest('no receipt of the sixth A10_EMU run')
        run = runs[0]
        self.assertEqual(['gralloc-linear', 'quiet-services', 'watchdog-scale', 'init-sockbuf'],
                         run['adaptations']['adaptations'])
        self.assertEqual({'watchdog_multiplier': 5.0}, run['adaptations']['settings'])
        self.assertEqual('rdinit=/k706-sockbuf', run['ramdisk']['bootarg'])
        shim = self.read(run, 'data/local/tmp/k706-dmesg-sockbuf.txt')
        self.assertIn('before: wmem_default 229376 SO_SNDBUF 229376 messages128 299; after: wmem_default 8388608 '
                      'SO_SNDBUF 8388608 messages128 10923; applied; exec /init', shim)
        self.assertIn('k706-sockbuf: early-init restored net.core.wmem_default 212992', shim)   # first layer's value
        self.assertIn('wmem_default=1048576', self.read(run, 'data/local/tmp/k706-sockbuf.txt'))  # vendor on boot
        words = self.read(run, 'data/local/tmp/k706-wd.txt').split()
        self.assertEqual(['22472064', 'd2a000b5', '22472068', '22474980', 'd2a000a3', '22474984'], words[:6])
        self.assertIn('rdinit=/k706-sockbuf', self.read(run, 'data/local/tmp/k706-wd.txt'))
        probes = self.read(run, 'data/local/tmp/k706-probe.txt').splitlines()
        self.assertGreaterEqual(len(probes), 29)
        self.assertTrue(all(' rc=0 ' in line for line in probes))                   # init never stopped answering
        samples = self.read(run, 'data/local/tmp/k706-ss.txt')
        self.assertGreaterEqual(len(set(re.findall(r' pid=(\d+) ', samples))), 9)     # nine system_server instances
        mapped = re.findall(r' stat=(\S) [^\n]* odex=(\d+)', samples)
        self.assertTrue(all(int(count) >= 5 for state, count in mapped if state != 'Z'))  # services.odex mapped
        self.assertTrue(all(int(count) == 0 for state, count in mapped if state == 'Z'))  # exiting: no maps
        logcat = ''.join(self.read(run, name) or '' for name in ('data/local/tmp/k706-logcat.txt',
                                                                 'data/local/tmp/k706-logcat.txt.1'))
        self.assertIn('Blocked in handler on main thread (main)', logcat)
        self.assertIn('82% 2347/bootanimation: 82% user', logcat)                      # CPU taken by SwiftShader
        self.assertIn('89% 1970/surfaceflinger: 80% user', logcat)
        console = self.read(run, 'console.log') + (self.read(run, 'console.log.tail') or '')
        self.assertIn("init: qf.Received sys.powerctl='reboot,shell' from pid: 4951 (reboot)", console)
        self.assertTrue(run['userspace_reboot'])
        self.assertIsNone(run['mcu_link']['error'])

    def test_el1_smoke_receipt(self):
        """k706 el3=off under TCG (the HVF/KVM boot path): the original kernel finds PSCI in QEMU, starts the
        second CPU with it and reaches Android second-stage init; no EL3 firmware ran."""
        token = 'stock/k706-1797795692567307200/'
        if token + 'result.json' not in self.names:
            self.skipTest('no receipt of the el3=off smoke run')
        run = json.loads(self.archive.read(token + 'result.json'))
        self.assertIn('k706,el3=off,kernel-entry=0x80080000,dtb-addr=0x83000000', run['argv'])
        self.assertNotIn('-bios', run['argv'])
        self.assertEqual('android-second-stage', run['stage'])
        self.assertEqual(0, run['smc_calls'])
        console = self.read(run, 'console.log')
        self.assertIn('psci: PSCIv1.1 detected in firmware.', console)
        self.assertIn('SMP: Total of 2 processors activated.', console)
        self.assertIn('init second stage started!', console)

    def test_seventh_run_permission_controller_timeout(self):
        """E-A10-BOOT7 (W-43 at 20x): no Watchdog report at all; system_server crashed twice on the 30 s
        PermissionController request timeout (KNOWN_ISSUES 63); init survived the restart waves; the run was
        stopped by hand once the blocker repeated (no saved state, no demo snapshot)."""
        runs = [run for run in self.runs if run['token'] == 'a10emu/k706-1797714514275189100/']
        if not runs:
            self.skipTest('no receipt of the seventh A10_EMU run')
        run = runs[0]
        self.assertEqual(['gralloc-linear', 'quiet-services', 'watchdog-scale', 'init-sockbuf', 'touch-bridge'],
                         run['adaptations']['adaptations'])
        self.assertEqual({'watchdog_multiplier': 20.0}, run['adaptations']['settings'])
        setup = self.read(run, 'data/local/tmp/k706-touch-setup.txt')
        self.assertIn('k706-sockbuf: early-init restored net.core.wmem_default 229376', setup)
        self.assertIn('70f00000.serial: ttyS3 at MMIO 0x70f00000 (irq = 9', setup)
        crashes = sorted(name for name in self.names
                         if name.startswith(run['token'] + 'data/system/dropbox/system_server_crash@'))
        self.assertEqual(2, len(crashes))
        for name in crashes:
            entry = self.archive.read(name).decode('utf-8', 'replace')
            self.assertIn('java.lang.IllegalStateException: Error granting/upgrading runtime permissions', entry)
            self.assertIn('PendingGrantOrUpgradeDefaultRuntimePermissionsRequest.onTimeout', entry)
        self.assertFalse([name for name in self.names
                          if name.startswith(run['token'] + 'data/system/dropbox/system_server_watchdog')])
        logcat = self.read(run, 'data/local/tmp/k706-logcat.txt')
        self.assertNotIn('WATCHDOG KILLING', logcat)
        self.assertNotIn('Blocked in handler', logcat)
        self.assertIn('Slow operation: 28178ms so far, now at startProcess: returned from zygote!', logcat)
        self.assertIn('E PermissionPolicyService: Error granting/upgrading runtime permissions', logcat)
        progress = self.read(run, 'data/local/tmp/k706-progress.txt').splitlines()
        self.assertTrue(progress and all('SyS_epoll_wait' in line or 'io_schedule' in line
                                         for line in progress[1:]))               # init never deadlocked
        self.assertEqual(33, run['mcu_link']['mcu_to_guest_bytes'])
        self.assertEqual(0, run['mcu_link']['guest_to_mcu_bytes'])
        self.assertIsNone(run.get('saved_state'))                                     # stopped by hand
        self.assertIsNone(run.get('demo_snapshot'))


@unittest.skipUnless((LOCAL / 'k706-qemu' / 'receipts').is_dir(), 'custom QEMU build receipts')
class QemuReceiptTests(unittest.TestCase):
    """Receipts of Emulation/QEMU/k706qemu.py (Local/k706-qemu/receipts)."""

    def test_demo_devices_qtest_check(self):
        """T-QEMU-DEMO (W-46): touch bridge packets, console rotation and migration of every k706 device."""
        receipts = [json.loads(path.read_text(encoding='utf-8')) for path in
                    sorted((LOCAL / 'k706-qemu' / 'receipts').glob('*-test-demo.json'))]
        if not receipts:
            self.skipTest('no test-demo receipt')
        latest = receipts[-1]
        self.assertTrue(latest['passed'])
        self.assertTrue(all(latest['touch_bridge']['checks'].values()))
        self.assertEqual([1280, 720], latest['console_rotation']['size'])
        migration = latest['migration']
        self.assertEqual(('completed', 'completed'), (migration['source_status'], migration['destination_status']))
        self.assertEqual(migration['before'], migration['after'])
        self.assertEqual(migration['saved']['sha256'], migration['loaded']['sha256'])

    def test_emmc_erase_qtest_check(self):
        """T-QEMU-EMMC-ERASE (W-40, E-A10-EMMC-ERASE): the latest test receipt with the extended erase suite."""
        receipts = [json.loads(path.read_text(encoding='utf-8')) for path in
                    sorted((LOCAL / 'k706-qemu' / 'receipts').glob('*-test.json'))]
        suites = [receipt['emmc_erase'] for receipt in receipts if 'checks' in receipt.get('emmc_erase', {})]
        if not suites:
            self.skipTest('no test receipt with the extended eMMC erase suite')
        erase = suites[-1]
        self.assertTrue(erase['passed'], erase)
        self.assertEqual({'setup_matches', 'card_high_capacity', 'ext_csd_sector_count',
                          'erased_value_matches_model_ext_csd', 'erased_value_matches_original_ext_csd',
                          'erase_commands_ok', 'card_reads_after_erase', 'card_reads_after_restart',
                          'image_matches_expected', 'adjacent_blocks_intact', 'zero_clusters_cover_aligned_erases',
                          'data_only_in_partial_clusters', 'state_chain_reads_erased',
                          'snapshot_revert_restores_data'}, {name for name, ok in erase['checks'].items() if ok})
        self.assertEqual(['across-backing-and-overlay', 'single-block', 'repeated', 'overlapping', 'unaligned-ends'],
                         [item['name'] for item in erase['erases']])
        self.assertEqual('0x00', erase['ext_csd_model']['ERASED_MEM_CONT'])
        self.assertEqual('0x00', erase['ext_csd_original']['ERASED_MEM_CONT'])          # original K706 part
        self.assertEqual(3 * 65536, erase['overlay_data_bytes'])                         # three partial clusters

    def test_emmc_read_ahead_matches_reference(self):
        """T-QEMU-EMMC-READ (W-44): patched card = unpatched card in data and status, with far fewer requests."""
        folder = LOCAL / 'k706-qemu' / 'receipts'
        compared = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*-test-emmc-read.json'))]
        compared = [receipt for receipt in compared if receipt.get('reference')]
        if not compared:
            self.skipTest('no read-ahead receipt with a reference binary')
        receipt = compared[-1]
        self.assertTrue(receipt['passed'], receipt['checks'])
        self.assertEqual({'reads_match_image', 'window_refills_beyond_1_MiB',
                          'reads_after_write_and_erase_see_new_data', 'commands_without_errors',
                          'erase_without_errors', 'past_end_reports_address_error', 'fewer_host_requests',
                          'identical_to_reference'}, {name for name, ok in receipt['checks'].items() if ok})
        self.assertEqual([], receipt['different_from_reference'])
        patched, reference = receipt['host_requests']['patched'], receipt['host_requests']['reference']
        self.assertEqual(512, reference['largest'])                                   # one request per block
        self.assertEqual(reference['requests'], reference['single_block'])
        self.assertEqual(1 << 20, patched['largest'])
        self.assertLess(patched['requests'] * 100, reference['requests'])
        self.assertNotEqual(receipt['exe']['sha256'], receipt['reference_sha256'])
        for step in receipt['steps'].values():                                       # byte-identical data
            self.assertEqual(step['patched']['sha256'], step['reference']['sha256'])
        tests = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*-test.json'))]
        suites = [test['emmc_read_ahead'] for test in tests if 'emmc_read_ahead' in test]
        if suites:                                                                    # staged binary, full test
            self.assertTrue(suites[-1]['passed'], suites[-1]['checks'])

    def test_power_gpio_fix_with_negative_control(self):
        """T-QEMU-POWER-GPIO (KI 56): before the fix requests were lost; after it no spurious event, requests work."""
        folder = LOCAL / 'k706-qemu' / 'receipts'
        negative = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*-test-power.json'))]
        tests = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*-test.json'))]
        positive = [receipt['power_gpio'] for receipt in tests if 'power_gpio' in receipt]
        if not negative or not positive:
            self.skipTest('power GPIO receipts missing')
        before = negative[0]
        self.assertFalse(before['checks']['power_off_request_shuts_down'])               # request lost, pre-fix
        self.assertEqual([], before['power_off']['events'][1:])
        after = positive[-1]
        self.assertTrue(after['passed'], after['checks'])
        self.assertIn({'event': 'SHUTDOWN', 'data': {'guest': True, 'reason': 'guest-shutdown'}},
                      after['power_off']['events'])
        self.assertIn({'event': 'SHUTDOWN', 'data': {'guest': True, 'reason': 'guest-reset'}},
                      after['reset_no_reboot']['events'])
        probes = {p.name: json.loads(p.read_text(encoding='utf-8')) for p in folder.glob('*-probe-exit-*.json')}
        prefix = [r for name, r in probes.items() if 'prefix' in name]
        postfix = [r for name, r in probes.items() if 'postfix' in name]
        if prefix and postfix:
            self.assertEqual(5, sum(1 for case in prefix[0]['cases'] if case['outcome'].startswith('exited 0')))
            self.assertTrue(all(case['outcome'] == 'running after 4 s' for case in postfix[0]['cases']))


class Pi4GicV2SourceTests(unittest.TestCase):
    """EXPERIMENTAL A10_EMU GICv2 profile for GICv2-only KVM hosts (Raspberry Pi 4), branch
    experimental/pi4-kvm-gicv2. Public: sources and launch arguments only; separate from the STOCK checks."""

    def runner(self, **options):
        from unittest import mock
        from Emulation import stock
        for name, value in (('load_stock', lambda firmware=None: (b'Image', b'rd.gz')),
                            ('Kallsyms', mock.Mock(from_image=lambda data: None))):
            patcher = mock.patch.object(stock, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        run = stock.StockRun('k706', mcu='none', graphics='swiftshader', adapt=('quiet-services',), **options)
        run.overlay, run.relay, run.console_tap = 'run.qcow2', None, None
        return run, [str(item) for item in run.argv()]

    def test_machine_keeps_gicv3_default(self):
        machine = (DEV / 'Emulation/QEMU/src/hw/arm/k706.c').read_text(encoding='utf-8')
        self.assertIn('kms->gic_version = 3;', machine)
        self.assertIn('gicbus = kms->gic_version == 2 ? k706_create_gicv2_device(kms)', machine)
        self.assertIn('kms->gic = qdev_new(gicv3_class_name());', machine)       # default path unchanged
        self.assertIn('sysbus_mmio_map(gicbus, 1, K706_GICR);', machine)
        self.assertIn('kms->gic = qdev_new(gic_class_name());', machine)         # QEMU's GICv2 (TCG or KVM vGIC)
        self.assertIn('#define K706_GICC_V2            0x12010000', machine)
        self.assertIn('"revision", 2', machine)
        self.assertRegex(machine, r'if \(kms->gic_version == 3\) \{\s*/\* GICv3 CPU interface only[^}]*'
                                  r'gicv3-maintenance-interrupt')
        self.assertIn('error_report("k706: gic-version=2 needs el3=off");', machine)
        self.assertIn('supports at most %d CPUs', machine)
        self.assertIn('if (kvm_enabled() && object_property_find(cpuobj, "pmu"))', machine)
        self.assertIn('"gic-version", "uint32"', machine)

    def test_stock_refuses_gicv2_outside_a10emu(self):
        from Emulation import stock
        with self.assertRaisesRegex(ValueError, 'STOCK keeps the original GICv3'):
            stock.StockRun('k706', mcu='none', el3=False, gic_version=2)
        with self.assertRaisesRegex(ValueError, 'needs --profile k706 with --no-el3'):
            stock.StockRun('k706', mcu='none', graphics='swiftshader', adapt=('quiet-services',), gic_version=2)
        with self.assertRaisesRegex(ValueError, 'must be 3'):
            stock.StockRun('k706', mcu='none', gic_version=4)
        with self.assertRaisesRegex(ValueError, 'at most 8 CPUs'):
            stock.StockRun('k706', mcu='none', smp=12, el3=False, gic_version=2)
        with self.assertRaisesRegex(ValueError, 'demo snapshots of the GICv2 profile'):
            stock.StockRun('k706', mcu='none', graphics='swiftshader', adapt=('quiet-services',), el3=False,
                           gic_version=2, save_state='s', demo_snapshot='d-unused-name')
        with self.assertRaisesRegex(ValueError, 'never a public address'):
            stock.StockRun('k706', mcu='none', vnc='0.0.0.0:0')

    def test_launch_arguments(self):
        run, argv = self.runner(accel='kvm', gic_version=2, dpu_refresh_hz=10, vnc='127.0.0.1:0')
        machine = argv[argv.index('-machine') + 1]
        self.assertEqual('k706,gic-version=2,el3=off,kernel-entry=0x80080000,dtb-addr=0x83000000', machine)
        self.assertEqual('kvm', argv[argv.index('-accel') + 1])                  # no silent TCG fallback
        self.assertEqual(1, argv.count('-accel'))
        self.assertEqual(('host', 'A10_EMU_PI4_KVM_GICV2', 'A10_EMU/KVM/GICv2'),
                         (run.cpu, run.profile_variant, run.dtb_profile()))
        self.assertEqual('127.0.0.1:0', argv[argv.index('-vnc') + 1])
        self.assertIn('sprd-dpu-r4p0.refresh-hz=10', argv)
        self.assertNotIn('-bios', argv)
        tcg, argv = self.runner(el3=False, mttcg=True, gic_version=2)
        self.assertEqual(('A10_EMU_GICV2_TCG', 'A10_EMU/TCG/GICv2'), (tcg.profile_variant, tcg.dtb_profile()))
        self.assertIn('gic-version=2', argv[argv.index('-machine') + 1])
        default, argv = self.runner()
        self.assertEqual((3, None, 'A10_EMU/GICv3'), (default.gic_version, default.profile_variant,
                                                      default.dtb_profile()))
        self.assertNotIn('gic-version', ' '.join(argv))
        self.assertNotIn('-vnc', argv)

    def test_unix_build_script(self):
        script = (DEV / 'Emulation/QEMU/build-unix.sh').read_text(encoding='utf-8')
        self.assertIn('K706_VNC', script)
        self.assertIn('--enable-vnc', script)
        self.assertIn('K706_SDL', script)
        self.assertIn('MemTotal', script)                                       # job cap on small hosts
        self.assertNotIn('\r', script)
        launcher = (DEV / 'Scripts/pi4_kvm.sh').read_text(encoding='utf-8')
        self.assertIn('--accel kvm', launcher)
        self.assertIn('--gic-version 2', launcher)
        self.assertNotIn('\r', launcher)

    def test_diskless_probe_requires_kvm_for_both_machines(self):
        from unittest.mock import patch
        from Scripts import pi4_kvm_probe

        for mode, machine in (('host', 'virt,gic-version=2'), ('k706', 'k706,el3=off,gic-version=2')):
            with self.subTest(mode=mode), patch.object(pi4_kvm_probe, 'exchange') as run:
                run.return_value = self.probe_reply()
                pi4_kvm_probe.probe('qemu-test', mode, 4)
                argv = run.call_args.args[0]
                self.assertEqual(machine, argv[argv.index('-machine') + 1])
                self.assertEqual(1, argv.count('-accel'))
                self.assertEqual('kvm', argv[argv.index('-accel') + 1])
                self.assertTrue({'-S', '-nodefaults', '-no-user-config'} <= set(argv))
                self.assertEqual('none', argv[argv.index('-nic') + 1])
                self.assertFalse({'-drive', '-blockdev', '-kernel', '-initrd', '-vnc'} & set(argv))
                self.assertEqual(20, run.call_args.kwargs['timeout'])

    @staticmethod
    def probe_reply(*, enabled=True, status='prelaunch'):
        return {
            'qmp_capabilities': {},
            'query-kvm': {'present': True, 'enabled': enabled},
            'query-status': {'running': status == 'running', 'status': status},
            'quit': {},
        }

    def test_diskless_probe_rejects_false_passes(self):
        from unittest.mock import patch
        from Scripts import pi4_kvm_probe

        for reply, error in ((self.probe_reply(enabled=False), 'KVM was enabled'),
                             (self.probe_reply(status='running'), 'VM was paused')):
            with self.subTest(error=error), patch.object(pi4_kvm_probe, 'exchange', return_value=reply):
                with self.assertRaisesRegex(ValueError, error):
                    pi4_kvm_probe.probe('qemu-test', 'host', 1)

    def test_diskless_probe_qmp_dialogue(self):
        from queue import Empty, Queue
        from Scripts import pi4_kvm_probe

        for truncation in (False, True):
            incoming = Queue()
            incoming.put('{"QMP": {}}')
            incoming.put('{"event": "RESUME"}')
            replies = self.probe_reply()
            if truncation:
                del replies['quit']
            for name, response in replies.items():
                incoming.put(json.dumps({'id': name, 'return': response}))
            incoming.put(None)
            output = io.StringIO()
            if truncation:
                with self.assertRaisesRegex(ValueError, 'incomplete QMP'):
                    pi4_kvm_probe.qmp_dialogue(incoming, output, lambda: 0)
            else:
                self.assertEqual(replies, pi4_kvm_probe.qmp_dialogue(incoming, output, lambda: 0))
            self.assertEqual(list(pi4_kvm_probe.COMMANDS),
                             [json.loads(line)['execute'] for line in output.getvalue().splitlines()])
        with self.assertRaises(Empty):
            pi4_kvm_probe.qmp_dialogue(Queue(), io.StringIO(), lambda: 0)


class Pi4GicV2LabTests(unittest.TestCase):
    """Private: the derived GICv2 DTB from the original runtime DTB, and the staged experimental QEMU under qtest."""

    STAGE = LOCAL / 'k706-qemu' / 'bin-gicv2' / 'qemu-k706-system-aarch64.exe'

    def test_gicv2_dtb_is_derived_and_validated(self):
        from Emulation import stock
        blob = stock.load_runtime_dtb()
        before = hashlib.sha256(blob).hexdigest()
        base = stock.derive_k706_dtb(blob, 2 << 30, 4, 1000)[0]
        self.assertEqual('A10_EMU/GICv3', stock.check_k706_dtb(base, 'A10_EMU/GICv3'))
        v2, edits = stock.derive_k706_dtb(blob, 2 << 30, 4, 1000, gic_version=2, kvm_cpu_ids=True)
        self.assertEqual('A10_EMU/KVM/GICv2', stock.check_k706_dtb(v2, 'A10_EMU/KVM/GICv2'))
        with self.assertRaisesRegex(ValueError, 'compatible is not arm,gic-v3'):
            stock.check_k706_dtb(v2, 'A10_EMU/GICv3', kvm_cpu_ids=True)
        with self.assertRaisesRegex(ValueError, 'arm,gic-400'):
            stock.check_k706_dtb(base, 'A10_EMU/TCG/GICv2')
        tree, original = fdt.Tree.parse(v2), fdt.Tree.parse(base)
        gic = tree.find('/interrupt-controller@12000000')
        self.assertEqual(original.find('/interrupt-controller@12000000').get('phandle'), gic.get('phandle'))
        self.assertEqual(original.find('/timer').get('interrupts'), tree.find('/timer').get('interrupts'))
        self.assertEqual(['cpu@0', 'cpu@1', 'cpu@2', 'cpu@3'],
                         [c.name for c in tree.find('/cpus').children if c.name.startswith('cpu@')])
        self.assertTrue(any('EXPERIMENTAL GICv2' in edit for edit in edits))
        for path, node in original.root.walk():                               # every other interrupt unchanged
            if node.has('interrupts') and path.startswith('/soc'):
                self.assertEqual(node.get('interrupts'), tree.find(path).get('interrupts'), path)
        self.assertEqual(before, hashlib.sha256(stock.load_runtime_dtb()).hexdigest())

    def qtest(self, machine, smp=4):
        sys.path.insert(0, str(DEV / 'Emulation' / 'QEMU'))
        import k706qemu
        if not self.STAGE.is_file():
            self.skipTest('experimental stage bin-gicv2 not built')
        folder = Path(tempfile.mkdtemp(prefix='gicv2-', dir=LOCAL / 'tmp'))
        port = k706qemu.free_ports(1)[0]
        argv = [str(self.STAGE), '-machine', machine, '-smp', str(smp), '-m', '256M', '-accel', 'qtest', '-qtest',
                f'tcp:127.0.0.1:{port},server=on,wait=on', '-qtest-log', 'none', '-display', 'none', '-nodefaults']
        q = k706qemu.Qtest(argv, folder, port)
        self.addCleanup(q.child.wait)
        self.addCleanup(q.child.kill)
        self.addCleanup(q.child.stdout.close)
        self.addCleanup(q.close)
        return q

    def test_staged_qemu_gic_registers(self):
        q = self.qtest('k706,el3=off,gic-version=2')
        typer = int(q('readl 0x12000004'), 16)
        self.assertEqual((288 // 32 - 1, 3), (typer & 0x1f, (typer >> 5) & 7))   # 288 interrupts, 4 CPU interfaces
        self.assertEqual(0x0002043b, int(q('readl 0x120100fc'), 16))            # GICC_IIDR: architecture 2
        q = self.qtest('k706,el3=off')                                            # default: GICv3
        self.assertEqual(3, (int(q('readl 0x1200ffe8'), 16) >> 4) & 0xf)          # GICD_PIDR2.ArchRev

    def test_staged_qemu_refuses_unsupported(self):
        if not self.STAGE.is_file():
            self.skipTest('experimental stage bin-gicv2 not built')
        for machine, message in (('k706,gic-version=2', 'gic-version=2 needs el3=off'),
                                 ('k706,el3=off,gic-version=4', 'gic-version must be 3')):
            done = subprocess.run([str(self.STAGE), '-machine', machine, '-accel', 'tcg', '-display', 'none',
                                   '-nodefaults', '-S'], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(0, done.returncode)
            self.assertIn(message, done.stderr)
        done = subprocess.run([str(self.STAGE), '-machine', 'k706,el3=off,gic-version=2', '-smp', '9',
                               '-accel', 'tcg', '-display', 'none', '-nodefaults', '-S'],
                              capture_output=True, text=True, timeout=60)
        self.assertNotEqual(0, done.returncode)


class BootChainTests(unittest.TestCase):
    """Original boot chain of -machine k706,chain=on. Public: the runner's own code and the sources, no firmware."""

    def setUp(self):
        import importlib.util
        location = DEV / 'Emulation/QEMU/boot_chain.py'
        spec = importlib.util.spec_from_file_location('k706_boot_chain', location)
        self.chain = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.chain)

    def synthetic_spl(self):
        """An SPL-shaped image: header, zero code and the four calls by which the runner knows the original."""
        chain = self.chain
        image = bytearray(0x10000)
        struct.pack_into('<4sI', image, 0, b'DHTB', 1)
        struct.pack_into('<I', image, 0x30, 0xF000)
        for site, target in ((chain.TRAINING_CALL, chain.TRAINING), (chain.TRAINING + 0x14, chain.PRINT),
                             (chain.TRAINING + 0xE4, chain.RELEASE_DRAM), (chain.TRAINING + 0xE8, chain.WRITE_DRAM_TABLE)):
            struct.pack_into('<I', image, site - chain.SPL_BASE, chain.branch_link(site, target))
        return image

    def test_training_stub_calls_the_original_hand_off_code(self):
        chain = self.chain
        stub = chain.training_stub()
        self.assertLessEqual(len(stub), chain.TRAINING_END - chain.TRAINING)
        words = struct.unpack_from('<16I', stub)
        calls = []
        for index, word in enumerate(words):
            if word >> 26 == 0x25:
                distance = (word & 0x03FFFFFF) - (word >> 25 & 1) * 0x04000000
                calls.append(chain.TRAINING + 4 * index + 4 * distance)
        self.assertEqual([chain.PRINT, chain.WRITE_DRAM_TABLE, chain.RELEASE_DRAM], calls)
        self.assertEqual((chain.RANK_STATE, 2 << 30, 4 << 30), struct.unpack_from('<3Q', stub, 64))
        self.assertTrue(stub.endswith(chain.NOTE))
        self.assertIn(b'training not run', stub)                                    # the console says what is missing

    def test_kernel_logs_are_compared_without_order_and_numbers(self):
        logs = []
        with tempfile.TemporaryDirectory() as folder:
            for number, lines in enumerate((['mmc0: 116 GiB', 'psci: CPU3', 'radio only', 'one log only'],
                                            ['radio only', 'psci: CPU5', 'mmc0: 58 GiB'])):
                logs.append(Path(folder) / f'boot{number}.txt')
                logs[-1].write_text('\n'.join(f'<6>[    1.{index}] c{index} {line}' for index, line in enumerate(lines)),
                                    encoding='utf-8')
            report = self.chain.compare_kernel(logs, ['psci: CPU1', 'bench only 0x1234', 'mmc0: 7 GiB', '']).splitlines()
        self.assertEqual(['2 of the 3 kernel messages of this start are in the saved logs too',
                          '     only here | bench only #',
                          '1 messages are in all 2 saved logs and not here', '     radio | radio only'], report)

    def test_only_the_known_spl_is_changed_and_only_in_one_function(self):
        chain = self.chain
        original = self.synthetic_spl()
        prepared = chain.prepare_spl(bytes(original))
        self.assertEqual(0x200 + 0xF000 + chain.SPL_TRAILER, len(prepared))
        changed = [index for index, pair in enumerate(zip(original, prepared)) if pair[0] != pair[1]]
        self.assertGreaterEqual(min(changed), chain.TRAINING - chain.SPL_BASE)
        self.assertLess(max(changed), chain.TRAINING_END - chain.SPL_BASE)
        for damage in (0, chain.TRAINING_CALL - chain.SPL_BASE, chain.TRAINING + 0xE8 - chain.SPL_BASE):
            other = bytearray(original)
            other[damage] ^= 1
            with self.assertRaises(chain.ChainError):
                chain.prepare_spl(bytes(other))

    def kernel_sample(self, recovery=False):
        lines = ['Memory: 5862616K/6291452K available (9918K kernel code, 428836K reserved, 0K cma-reserved)',
                 ' mmcblk0: ' + ' '.join(f'p{i}' for i in range(1, 47)), 'init: init first stage started!']
        if not recovery:
            for volume, mapper in [('product', 6), ('vendor', 3), ('system', 5)]:
                lines.append(f'init: [libfs_mgr]Created logical partition {volume} on device /dev/block/dm-{mapper}')
                lines.append(f'init: [libfs_mgr]__mount(source=/dev/block/dm-{mapper},target=/{volume},type=ext4)=0: Success')
        lines.extend(['selinux: SELinux: Loaded policy from /sepolicy', 'init: init second stage started!'])
        if recovery:
            lines.append("init: starting service 'recovery'...")
        return lines

    def test_k706_needs_every_partition_in_order_on_the_same_device(self):
        chain = self.chain
        lines = self.kernel_sample()
        self.assertEqual(('partitions', 'init'), chain.kernel_stages(lines))
        parts = lines[1].split()
        for number in range(1, 47):
            with self.subTest(missing=number):
                row = ' '.join(parts[:number] + parts[number + 1:])
                self.assertEqual((), chain.kernel_stages([lines[0], row, *lines[2:]]))
        for row in (' mmcblk0: p1 p2 p3 ', lines[1].replace('p4 p5', 'p5 p4'),
                    lines[1].replace('p23 ', 'p24 '), lines[1] + ' p47', lines[1].replace('mmcblk0:', 'mmcblk1:')):
            with self.subTest(row=row):
                self.assertEqual((), chain.kernel_stages([lines[0], row, *lines[2:]]))
        self.assertEqual((), chain.kernel_stages(lines + lines))

    def test_original_init_requires_matching_live_mounts_and_policy(self):
        lines = self.kernel_sample()
        check = self.chain.check_guest
        self.assertIsNone(check(lines, 'init'))
        for index in range(len(lines)):
            with self.subTest(missing=index):
                self.assertIsNotNone(check(lines[:index] + lines[index + 1:], 'init'))
        for before, after in [('target=/vendor', 'target=/mnt/vendor'), ('source=/dev/block/dm-6', 'source=/dev/block/dm-3'),
                              ('=0: Success', '=-1: Error'), ('428836K reserved', '428835K reserved'),
                              ('6291452K', '6291451K'), ('0K cma-', '8K cma-')]:
            with self.subTest(before=before):
                self.assertIsNotNone(check([row.replace(before, after) for row in lines], 'init'))
        self.assertIsNotNone(check(lines + ['Kernel panic - not syncing'], 'init'))
        self.assertIsNotNone(check(lines[:8] + lines[9:] + [lines[8]], 'init'))       # too late

    def test_recovery_is_a_separate_path(self):
        lines = self.kernel_sample(recovery=True)
        check = self.chain.check_guest
        self.assertIsNone(check(lines, 'recovery'))
        self.assertIsNotNone(check(lines, 'init'))
        self.assertIsNotNone(check(lines[:-1], 'recovery'))
        self.assertIsNotNone(check(lines[:-2] + [lines[-1], lines[-2]], 'recovery'))
        self.assertIsNotNone(check(self.kernel_sample(), 'recovery'))

    def test_super_refusal_requires_the_actual_cause_not_an_exit(self):
        chain = self.chain
        lines = self.kernel_sample()[:3]
        lines.extend(['init: [liblp]Logical partition metadata has invalid geometry magic signature.'] * 2)
        lines.extend(['init: Could not read logical partition metadata from /dev/block/test/by-name/super',
                      'init: Failed to mount required partitions early ...', 'init: Reboot ending, jumping to kernel'])
        expected = chain.REFUSED_SUPER
        self.assertIsNone(chain.check_guest(lines, expected))
        for index in range(len(lines)):
            with self.subTest(missing=index):
                self.assertIsNotNone(chain.check_guest(lines[:index] + lines[index + 1:], expected))
        self.assertIsNotNone(chain.check_guest(lines[:3], expected))                   # dead VM or timeout
        self.assertIsNotNone(chain.check_guest(lines[:3] + lines[5:] + lines[3:5], expected))
        self.assertIsNotNone(chain.check_guest([row.replace('/super', '/other') for row in lines], expected))
        self.assertIsNotNone(chain.check_guest(lines + ['init: init second stage started!'], expected))
        self.assertIsNotNone(chain.check_guest(lines + ['Kernel panic'], expected))
        settings, target, _ = chain.controls(8)['table of the logical partitions erased']
        self.assertEqual((target, settings['until']), (expected, expected))
        self.assertEqual(settings['changes'], [('super', 0, 1 << 20)])

    def test_reference_gpt_checks_both_copies_before_overlays(self):
        from unittest.mock import patch
        from Emulation import storage

        chain = self.chain
        sectors = 244252672
        entries = [(34 + i, 34 + i, f'name{i}') for i in range(46)]

        def geometry(rows):
            with patch.object(storage, 'layout', return_value=(sectors, rows)):
                return storage.sectors()[1:]

        def validate(primary, backup):
            disk = chain.Disk.__new__(chain.Disk)
            disk.size = sectors * chain.SECTOR + chain.USER_AREA
            disk.areas = {'gpt': (0, len(primary)), 'gpt_backup': (1, len(backup))}
            with patch.object(disk, 'read', side_effect=[primary, backup]):
                disk.verify_partitions(None)
            return disk.partitions

        front, tail = geometry(entries)
        self.assertEqual(validate(front, tail)['name45'], (chain.USER_AREA + 79 * 512, 512))
        for copy, offset in ((0, 512 + 56), (0, 1024), (1, 0), (1, len(tail) - 512 + 56)):
            with self.subTest(copy=copy, offset=offset):
                damaged = [bytearray(front), bytearray(tail)]
                damaged[copy][offset] ^= 1
                with self.assertRaisesRegex(chain.ChainError, 'CRC'):
                    validate(*damaged)
        with self.assertRaisesRegex(chain.ChainError, 'disagree'):
            validate(front, geometry(entries[:-1] + [(80, 80, 'different')])[1])
        for rows, reason in [(entries[:-1], '46 named'), (entries[1:] + [(35, 35, 'duplicate')], 'overlap'),
                             (entries[1:] + [(33, 33, 'before')], 'GPT range'),
                             (entries[1:] + [(80, 80, 'name1')], 'duplicate names')]:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(chain.ChainError, reason):
                    validate(*geometry(rows))

    def test_report_helpers(self):
        chain = self.chain
        for counter, name in ((0xEF84, 'SPL'), (0x94000100, 'SML'), (0x9F038804, 'U-Boot'), (0xFFFFFFFFE00352A0, 'TrustOS'),
                              (0xFFFFFF8008A0412C, 'kernel'), (0x200, 'unknown')):
            self.assertEqual(name, chain.owner(counter))
        self.assertEqual(chain.comparable('mmc_init: 0, time 52\nlcd init consume:39ms, backlight on time:81ms\n'),
                         chain.comparable('mmc_init: 0, time 114\nlcd init consume:40ms, backlight on time:79ms\n'))
        self.assertNotEqual(chain.comparable('freq=100000'), chain.comparable('freq=400000'))
        cases = chain.controls(8)
        refused = {name for name, (_, last, holder) in cases.items() if holder}
        self.assertEqual({'TrustOS and its backup altered', 'SML and its backup altered', 'boot image altered',
                          'no unique key in the fuses'}, refused)
        self.assertNotIn('kernel', {cases[name][1] for name in refused})

    def test_sources_contract(self):
        qemu = DEV / 'Emulation/QEMU'
        machine = (qemu / 'src/hw/arm/k706.c').read_text(encoding='utf-8')
        self.assertIn('error_report("k706: chain=on needs el3=on, gic-version=3 and no -bios");', machine)
        self.assertIn('error_report("k706: scout needs chain=on");', machine)
        self.assertNotIn('kms->chain = true', machine)                              # never a default
        for name in ('sprd_adi.c', 'sprd_ce.c', 'sprd_i2c.c', 'sprd_secure.c'):
            source = (qemu / 'src/hw/misc' / name).read_text(encoding='utf-8')
            self.assertIn('dc->vmsd = &', source, name)
            self.assertNotIn('unmigratable', source, name)
        scout = (qemu / 'src/hw/misc/k706_scout.c').read_text(encoding='utf-8')
        self.assertIn('.unmigratable = 1', scout)                                   # a survey is never a saved state
        engine = (qemu / 'src/hw/misc/sprd_ce.c').read_text(encoding='utf-8')
        self.assertIn('not supported, command not completed', engine)               # unknown work is never "done"
        build = (qemu / 'patches/0008-hw-misc-adi-and-boot-chain-scout-build.patch').read_text(encoding='utf-8')
        for name in ('k706_scout.c', 'sprd_adi.c', 'sprd_ce.c', 'sprd_secure.c'):
            self.assertIn(f"'{name}'", build)
        rpmb = (qemu / 'patches/0009-hw-sd-emmc-rpmb-image.patch').read_text(encoding='utf-8')
        self.assertIn('+    DEFINE_PROP_DRIVE("rpmb-drive", SDState, rpmb_blk),', rpmb)
        self.assertIn('+    .name = "sd-card/rpmb-state",', rpmb)
        sdma = (qemu / 'patches/0010-hw-sd-sdhci-r11p1-sdma-masked-status.patch').read_text(encoding='utf-8')
        self.assertIn('+    if (sp->sdma_next && (s->norintstsen & SDHC_NISEN_DMA)) {', sdma)


class ProdnvAuditTests(unittest.TestCase):
    """Synthetic, standard library only. No image, USB connection or QEMU needed."""

    @classmethod
    def setUpClass(cls):
        from Emulation import userdata
        from Emulation.QEMU import prodnv_audit
        cls.audit = prodnv_audit
        blocks, info = userdata.make_ext4(2 << 20, {'/audio/private-test': b'private sample text'})
        cls.before = b''.join(blocks.get(i, bytes(4096)) for i in range(info['blocks'] + 1))
        cls.fs = cls.audit.filesystem(cls.before)
        cls.offset = prodnv_audit.USER_AREA + (1 << 20)
        cls.capacity = cls.offset + len(cls.before) + 4096

    def fixture(self, writes):
        """Each row is a byte offset, relative to prodnv, and an XOR mask for one byte."""
        state = bytearray(self.before)
        raw = bytearray(512)
        events = []
        for offset, mask in writes:
            start = offset // 512 * 512
            state[offset] ^= mask
            header = struct.pack('<QQQQ', (self.offset + start) // 512, 1, 0, 0)
            raw.extend(header.ljust(512, b'\0'))
            raw.extend(state[start:start + 512])
            user = self.offset + start - self.audit.USER_AREA
            events.append(f'sdcard_write_block addr {user:#x} size 0x200')
        raw.extend(struct.pack('<QQQQ', 0, 0, 1, 0).ljust(512, b'\0'))
        struct.pack_into('<QQQI', raw, 0, self.audit.MAGIC, 1, len(writes) + 1, 512)
        return bytes(state), bytes(raw), '\n'.join(events)

    def analyse(self, after, log, trace, errors=''):
        return self.audit.analyse(self.before, after, self.offset, self.capacity, io.BytesIO(log), trace, errors)

    def inode_offset(self, path):
        block, pos = self.fs.inode_location(self.fs.lookup(path))
        return block * 4096 + pos

    def test_directory_ctime_is_not_permission_content_or_mtime(self):
        node = self.inode_offset('/audio')
        proof = self.analyse(*self.fixture([(1068, 1), (node + 12, 1), (node + 132, 4)]))
        self.assertEqual({'s_mtime': 1, 'i_ctime': 1, 'i_ctime_extra': 1}, proof['fields'])
        self.assertEqual(0, proof['ctime_epoch_changes'])
        self.assertEqual(1, proof['regular_files'])
        self.assertEqual(0, proof['unclassified_bytes'])
        self.assertEqual([node + 12], proof['directories'][0]['i_ctime'])
        self.assertTrue(proof['unchanged_file_manifest'])
        self.assertFalse(proof['strict_equal'])
        self.assertNotIn('private', json.dumps(proof))
        for pos in (node, node + 16, self.inode_offset('/audio/private-test') + 12):
            proof = self.analyse(*self.fixture([(pos, 1)]))
            self.assertEqual([pos], proof['unclassified_offsets'])
            self.assertFalse(proof['strict_equal'])

    def test_identical_and_transient_writes_are_not_lost(self):
        proof = self.analyse(*self.fixture([(1076, 1), (1076, 0), (1076, 1), (4096, 0)]))
        self.assertEqual(4, proof['requests'])
        self.assertEqual(2, proof['effective_requests'])
        self.assertEqual({0: 3, 1: 1}, proof['sectors_by_block'])
        self.assertEqual([1076], proof['returned_to_baseline'])
        self.assertEqual(0, proof['different_bytes'])
        self.assertTrue(proof['strict_equal'])

    def test_file_and_partition_tail_writes_remain_visible_even_if_undone(self):
        file_inode = self.fs.inode(self.fs.lookup('/audio/private-test'))
        block = self.fs.extents(file_inode)[0][1]
        pos, tail = block * 4096, len(self.before) - 1
        proof = self.analyse(*self.fixture([(pos, 1), (pos, 1), (tail, 4), (tail, 4)]))
        self.assertEqual([block], proof['targeted_payload_blocks'])
        self.assertEqual([pos, tail], proof['unclassified_offsets'])
        self.assertFalse(proof['untouched_tail'])
        self.assertTrue(proof['strict_equal'])
        self.assertNotIn('private', json.dumps(proof))

    def test_replay_needs_exact_disk_and_complete_ordered_controller_evidence(self):
        after, log, events = self.fixture([(1068, 1), (4096, 0)])
        wrong = bytearray(after)
        wrong[-1] ^= 1
        with self.assertRaisesRegex(self.audit.AuditError, 'replay differs'):
            self.analyse(wrong, log, events)
        for bad in ('', events.splitlines()[0], '\n'.join(reversed(events.splitlines())),
                    events + '\n' + events, events.replace('0x100400', '0x900400'),
                    events.replace('size 0x200', 'size 0x100')):
            with self.assertRaises(self.audit.AuditError):
                self.analyse(after, log, bad)
        with self.assertRaisesRegex(self.audit.AuditError, 'I/O failed'):
            self.analyse(after, log, events, 'sd_blk_write: write error on host side')

    def test_reject_incomplete_uncommitted_and_unknown_block_log_records(self):
        after, log, events = self.fixture([(1400, 1)])
        for bad in (log[:11], log[:-1], log + bytes(512)):
            with self.assertRaises(self.audit.AuditError):
                self.analyse(after, bad, events)
        for offset in (0, 8, 16, 25, 512, 520, 528, 536, 1536):
            bad = bytearray(log)
            bad[offset] ^= 4
            with self.assertRaises(self.audit.AuditError):
                self.analyse(after, bad, events)

    def test_sensor_times_and_payload_writes_are_separate(self):
        from Emulation import userdata
        files = {path: b'synthetic' for path in self.audit.SENSOR_FILES}
        blocks, summary = userdata.make_ext4(2 << 20, files)
        self.before = b''.join(blocks.get(i, bytes(4096)) for i in range(summary['blocks']))
        self.fs = self.audit.filesystem(self.before)
        path = next(iter(files))
        node = self.inode_offset(path)
        block = self.fs.extents(self.fs.inode(self.fs.lookup(path)))[0][1]
        sequence = [(node + 12, 1), (node + 16, 1), (node + 132, 4), (node + 136, 4), (block * 4096, 0)]
        proof = self.analyse(*self.fixture(sequence))
        self.assertEqual({'i_ctime': 1, 'i_ctime_extra': 1, 'i_mtime': 1, 'i_mtime_extra': 1}, proof['fields'])
        self.assertEqual([block], proof['targeted_payload_blocks'])
        self.assertEqual(0, proof['unclassified_bytes'])
        self.assertEqual(0, sum(x['data_block_bytes_ever_changed'] for x in proof['sensor_files']))
        self.assertTrue(proof['unchanged_file_manifest'])
        written = self.analyse(*self.fixture(sequence + [(block * 4096, 1)]))
        self.assertFalse(written['unchanged_file_manifest'])
        self.assertEqual([block * 4096], written['unclassified_offsets'])
        self.assertEqual(1, sum(x['data_block_bytes_ever_changed'] for x in written['sensor_files']))

    def test_clean_bit_transitions_and_mount_count_remain_visible(self):
        proof = self.analyse(*self.fixture([(1076, 1), (1082, 1), (1076, 1), (1082, 1)]))
        first, dirty, cleared, clean = proof['writes']
        self.assertEqual('increment', first['mount_count'])
        self.assertFalse(dirty['clean_bit'])
        self.assertEqual('reset', cleared['mount_count'])
        self.assertTrue(clean['clean_bit'])
        self.assertFalse(clean['other_state_bits_changed'])
        self.assertTrue(proof['strict_equal'])
        self.assertEqual(2, proof['temporary_bytes'])

    def test_display_profile_ctime_does_not_excuse_new_payload_or_mtime(self):
        from Emulation import userdata
        profile = next(iter(self.audit.DISPLAY_FILES))
        blocks, summary = userdata.make_ext4(2 << 20, {profile: b'synthetic display'})
        self.before = b''.join(blocks.get(i, bytes(4096)) for i in range(summary['blocks']))
        self.fs = self.audit.filesystem(self.before)
        base = self.inode_offset(profile)
        block = self.fs.extents(self.fs.inode(self.fs.lookup(profile)))[0][1]
        proof = self.analyse(*self.fixture([(base + 12, 1), (base + 132, 4)]))
        self.assertFalse(proof['strict_equal'])
        self.assertEqual(0, proof['unclassified_bytes'])
        self.assertEqual(0, proof['display_files'][0]['sectors_written'])
        self.assertTrue(proof['unchanged_file_manifest'])
        failed = self.analyse(*self.fixture([(base + 16, 1), (block * 4096, 1)]))
        self.assertFalse(failed['unchanged_file_manifest'])
        self.assertEqual([base + 16, block * 4096], failed['unclassified_offsets'])
        self.assertEqual(1, failed['display_files'][0]['sectors_written'])

    def test_marker_requires_the_single_expected_file_and_stays_inside_it(self):
        from Emulation import userdata
        expected = next(p for p, role in self.audit.SENSOR_FILES.items() if role == 'MMC3630 calibration')

        def image(length):
            blocks, summary = userdata.make_ext4(2 << 20, {expected: bytes(length), '/audio/example': b'a'})
            return bytearray(b''.join(blocks.get(i, bytes(4096)) for i in range(summary['blocks'])))

        data = image(144)
        original = bytes(data)
        position, number = self.audit.calibration_probe(data)
        fs = self.audit.filesystem(data)
        self.assertEqual(original, data)
        self.assertEqual(fs.lookup(expected), number)
        self.assertEqual(fs.extents(fs.inode(number))[0][1] * 4096 + 143, position)
        with self.assertRaises(ValueError):
            self.audit.calibration_probe(self.before)
        with self.assertRaises(ValueError):
            self.audit.calibration_probe(image(143))
        block, offset = fs.inode_location(fs.lookup('/audio/example'))
        struct.pack_into('<I', data, block * 4096 + offset + 0x28, position // 4096)
        with self.assertRaisesRegex(ValueError, 'shared sensor extent'):
            self.audit.calibration_probe(data)

    def test_mount_and_fsck_evidence_do_not_infer_a_success_from_another_volume(self):
        logs = ['init: check_fs(): mount(/by-name/prodnv,/mnt/vendor,ext4)=0: Success',
                'init: check_fs(): unmount(/mnt/vendor) succeeded',
                'init: Running /system/bin/e2fsck on /dev/block/mmcblk0p1',
                'init: __mount(source=/by-name/prodnv,target=/mnt/vendor,type=ext4)=0: Success']
        yes = self.audit.signals(logs)
        no = self.audit.signals([s.replace('mmcblk0p1', 'mmcblk0p10').replace('/mnt/vendor', '/mnt/vendor2')
                                 for s in logs])
        for item in ('check_mount', 'check_unmount', 'fsck_p1', 'normal_mount'):
            self.assertTrue(yes[item])
            self.assertFalse(no[item])

    def test_cross_boundary_erase_is_clipped_and_visible(self):
        log = struct.pack('<QQQI', self.audit.MAGIC, 1, 1, 512).ljust(512, b'\0')
        first = self.offset - 512
        log += struct.pack('<QQQQ', first // 512, 2, 0, 0).ljust(512, b'\0') + bytes(1024)
        sector = (first - self.audit.USER_AREA) // 512
        event = f'sdcard_erase addr first {sector:#x} last {sector + 1:#x}'
        proof = self.analyse(self.before, log, event)
        self.assertEqual(512, proof['bytes_requested'])
        self.assertTrue(proof['writes'][0]['erase'])
        with self.assertRaisesRegex(self.audit.AuditError, 'nonzero erase'):
            self.analyse(self.before, log[:-1] + b'a', event)

    def test_no_prodnv_request_is_different_from_no_recorder(self):
        after, log, events = self.fixture([(0, 0)])
        other = (self.offset - 512) // 512
        stream = bytearray(log)
        struct.pack_into('<Q', stream, 512, other)
        proof = self.analyse(after, stream, events.replace('0x100000', '0xffe00'))
        self.assertEqual([], proof['writes'])
        self.assertTrue(proof['strict_equal'])
        self.assertEqual(1, proof['sd_requests_matched'])

    def test_inconsistent_filesystem_can_never_clear_a_write(self):
        for place in (1024 + 0x38, 4096 + 8, 2 * 4096, 3 * 4096, self.inode_offset('/audio') + 128):
            changed = bytearray(self.before)
            changed[place] = 0
            with self.assertRaises(ValueError):
                self.audit.annotate(changed, {1068})


class Ext4ClockTests(unittest.TestCase):
    """Guest timing only. Synthetic events, no firmware, disk access, compiler or VM."""
    def setUp(self):
        from Emulation.QEMU import ext4_clock
        self.c = ext4_clock

    def samples(self, ahead=0):
        from types import SimpleNamespace
        c = self.c
        base = c.cut.chain.KERNEL_AT
        symbols = {'arch_counter_read': 16, 'arch_counter_get_cntvct': 32,
                   'clocksource_counter': 48, 'ktime_get_boot_fast_ns': 64}
        syms = SimpleNamespace(lookup=symbols.__getitem__, find=lambda n: [(symbols[n], 't')])
        cd = [0, 0, 0, c.MASK64, base + 16, 1, 0, 0, 0, 0, 0]
        tk = [0, base + 48, c.MASK64, 13 * c.NS, 1] + [0] * 10 + [13]
        tk[6] = 13 * c.NS
        fast = [0] + tk[1:8] + [0] * 7
        clock = tuple(cd + tk + [base + 32, base + 64, 0, base + 16] + fast + [0])
        tags = list(c.STEPS)
        for name in ('rec_ret', 'mount_ret'):
            index = tags.index(name)
            tags[index:index] = ['log_call', 'log_count', 'log_mono', 'log_value']
        points = []
        logs = {'first_init': 10 * c.NS, 'returned': 15 * c.NS, 'second_init': 16 * c.NS}
        for index, name in enumerate(tags):
            ns = 13 * c.NS + ahead + index * 1_000_000
            value = 0
            if name in ('m_value', 'm_store', 'm_done', 'w_value', 'w_store', 'w_done'):
                value = 13
            elif name.startswith('io_'):
                value = 13 | (13 << 32)
            elif name == 'log_count':
                value = ns - 500
            elif name == 'log_mono':
                value = points[-1].value
            elif name == 'log_value':
                value = points[-1].value
                logs['recovered' if tags[index+1] == 'rec_ret' else 'mounted'] = value
            points.append(c.Event(name, ns, 2, 1, 0, c.NS, value, 0, clock))
        return points, logs, syms

    def direct(self, ahead=0, *, split=False):
        """Synthetic complete trace. Only the private kernel's symbol lookup is stubbed."""
        from dataclasses import replace
        from unittest.mock import patch
        c = self.c
        events, times, syms = self.samples(ahead)
        if split:
            # The tick is between the two real reads. Move tk_core and its
            # active fast bank together without changing the time mapping.
            for i, ev in enumerate(events):
                data = list(ev.data)
                if ev.ns >= 14 * c.NS:
                    data[11+3] = data[11+6] = 14 * c.NS
                    data[11+15] = 14
                    data[32:38] = data[12:18]
                value = ev.value
                if ev.tag in ('w_value', 'w_store', 'w_done'):
                    value = 14
                elif ev.tag.startswith('io_'):
                    value = 13 | (14 << 32)
                events[i] = replace(ev, data=tuple(data), value=value)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'guest').mkdir()
        log = root / 'guest/messages.txt'
        lines = ['P42COUNT ' + str(len(events))]
        for ev in events:
            fields = [ev.tag, ev.ns, ev.cpu, ev.period, ev.offset, ev.hz, ev.value, ev.bad]
            lines.append('P42 ' + ' '.join(map(str, fields)) + ' ' + ' '.join(f'{v:x}' for v in ev.data))
        log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        image = bytearray(2056)
        image[:8] = b'ANDROID!'
        struct.pack_into('<I', image, 8, 8)
        struct.pack_into('<I', image, 36, 2048)
        (root / 'boot').write_bytes(image)
        for ctx in (patch.object(c.cut.audit, 'acquired', return_value={'boot': root / 'boot'}),
                    patch.object(c.Kallsyms, 'from_image', return_value=syms)):
            ctx.start()
            self.addCleanup(ctx.stop)
        from types import SimpleNamespace
        messages = ((c.cut.chain.FIRST_INIT, 'first_init'),
                    ('EXT4-fs (mmcblk0p42): recovery complete', 'recovered'),
                    ('EXT4-fs (mmcblk0p42): mounted filesystem with ordered data mode', 'mounted'),
                    ('init: [libfs_mgr]__mount(source=x,target=/metadata,type=ext4)=0: Success', 'returned'),
                    (c.cut.chain.SECOND_INIT, 'second_init'))
        records = [SimpleNamespace(text=text, timestamp_ns=times[key]) for text, key in messages]
        return root, c.cut.mount_clock(records), log

    def test_direct_timestamps_not_rounded_message_seconds(self):
        for delay, prior in ((0, 'match'), (978_000_000, 'ambiguous mount second'),
                             (990_000_000, 'different clock words')):
            with self.subTest(delay=delay):
                root, pending, _ = self.direct(delay)
                saved, samples = self.c.cut.verify_clock(root, pending)
                self.assertEqual(samples, (13, 13))
                self.assertEqual(saved['ext4']['legacy_predictor']['verdict'], prior)
                self.assertEqual(saved['ext4']['legacy_predictor']['would_pass'], delay == 0)
                self.assertEqual((saved, samples), self.c.cut.verify_clock(root, saved))

    def test_tick_between_ext4_reads_needs_two_different_words(self):
        cut = self.c.cut
        root, pending, _ = self.direct(994_000_000, split=True)
        clock, (m, w) = cut.verify_clock(root, pending)
        self.assertEqual((m, w), (13, 14))
        self.assertFalse(clock['ext4']['legacy_predictor']['would_pass'])
        before, after, ops = InterruptedOtaTests.synthetic_metadata()
        struct.pack_into('<II', before, 1068, 1, 1)
        struct.pack_into('<II', after, 1068, 13, 14)
        sectors = [(n, after[n * 512:(n + 1) * 512]) for n, _ in ops]
        report = cut.metadata_transaction(before, after, sectors, mtime=m, wtime=w)
        self.assertEqual((report['sectors'], report['unaccounted_bytes']), (24, 0))
        for first, second in ((14, 14), (13, 13), (14, 13), (12, 14), (13, 15), (13, 14.0)):
            with self.assertRaises(ValueError):
                cut.metadata_transaction(before, after, sectors, mtime=first, wtime=second)
        for where in (1068, 1072):
            altered = after.copy()
            altered[where] ^= 1
            forged = [(n, altered[n * 512:(n + 1) * 512]) for n, _ in ops]
            with self.assertRaises(ValueError):
                cut.metadata_transaction(before, altered, forged, mtime=m, wtime=w)

    def test_direct_proof_not_replaceable_by_a_receipt_or_unrelated_trace(self):
        root, pending, log = self.direct()
        cut = self.c.cut
        saved, _ = cut.verify_clock(root, pending)
        saved['ext4']['s_wtime'] += 1
        with self.assertRaisesRegex(ValueError, 'disagrees with trace'):
            cut.verify_clock(root, saved)
        wrong = dict(pending, guest_ns=dict(pending['guest_ns']))
        wrong['guest_ns']['mounted'] += 1
        with self.assertRaises(ValueError):
            cut.verify_clock(root, wrong)
        valid = log.read_bytes()
        for raw in (b'', b'P42COUNT 0\n', valid.rsplit(b'\n', 2)[0], valid + valid):
            log.write_bytes(raw)
            with self.assertRaises(ValueError):
                cut.verify_clock(root, pending)
        log.unlink()
        with self.assertRaises(ValueError):
            cut.verify_clock(root, pending)

    def test_legacy_control_is_not_a_new_boot_or_a_fallback(self):
        root, pending, log = self.direct()
        archived = dict(guest_ns=pending['guest_ns'], mount_second=13)
        cut = self.c.cut
        with self.assertRaises(ValueError):
            cut.verify_clock(root, archived, archived_v0=True)
        log.write_bytes(b'')
        self.assertEqual(cut.verify_clock(root, archived, archived_v0=True)[1], (13, 13))
        with self.assertRaises(ValueError):
            cut.verify_clock(root, archived)
        with self.assertRaises(ValueError):
            cut.verify_clock(root, pending, archived_v0=True)
        archived['guest_ns']['recovered'] = 12 * self.c.NS
        with self.assertRaises(ValueError):
            cut.verify_clock(root, archived, archived_v0=True)

    def test_agreeing_trace_words_still_need_plausible_cached_seconds(self):
        from dataclasses import replace
        points, times, syms = self.samples()
        for i, p in enumerate(points):
            if p.tag in ('w_value', 'w_store', 'w_done'):
                points[i] = replace(p, value=14)
            elif p.tag.startswith('io_'):
                points[i] = replace(p, value=13 | (14 << 32))
        with self.assertRaisesRegex(ValueError, 'cached clock bounds'):
            self.c.timeline(points, times, syms)

    def test_old_prediction_can_be_wrong_without_a_wrong_store(self):
        run = self.c.timeline(*self.samples(982_000_000))
        self.assertEqual(run['observed_seconds'], [13, 13])
        self.assertLess(run['kernel_ns']['io_end'], 14 * self.c.NS)
        self.assertGreater(run['printk_ns']['mounted'], 14 * self.c.NS)
        self.assertFalse(run['printk_prediction_matches'])
        self.assertTrue(self.c.timeline(*self.samples())['printk_prediction_matches'])

    def test_mismatched_registers_or_sd_payload_are_not_a_clock_waiver(self):
        from dataclasses import replace
        for tag in ('m_value', 'm_store', 'w_done', 'io_begin', 'io_end', 'sync_ret'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                points, logs, syms = self.samples()
                points = [replace(p, value=p.value + 1) if p.tag == tag else p for p in points]
                self.c.timeline(points, logs, syms)

    def test_no_missing_or_duplicated_pair(self):
        points, logs, syms = self.samples()
        for events in (points[1:], points + points, points[:-1], list(reversed(points))):
            with self.assertRaises(ValueError):
                self.c.timeline(events, logs, syms)
        with self.assertRaises(ValueError):
            self.c.parse(['P42COUNT 2', 'P42 setup_call 0 0 0 0 0 0 0'])

    def test_log_word_must_be_inside_the_calibrated_call(self):
        from dataclasses import replace
        points, logs, syms = self.samples()
        logs['mounted'] = points[-2].ns + 1
        points[-2] = replace(points[-2], value=logs['mounted'])
        with self.assertRaisesRegex(ValueError, 'enclose'):
            self.c.timeline(points, logs, syms)

    def test_reject_torn_time_and_changing_counter(self):
        from dataclasses import replace
        for kw in (dict(bad=1), dict(period=2), dict(offset=3), dict(data=())):
            points, logs, syms = self.samples()
            points[0] = replace(points[0], **kw)
            with self.assertRaises(ValueError):
                self.c.timeline(points, logs, syms)

    def test_printk_counter_cannot_be_inferred_from_the_final_word(self):
        from dataclasses import replace
        for tag in ('log_count', 'log_mono'):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, 'agree exactly'):
                points, logs, syms = self.samples()
                points = [replace(p, value=p.value + 1) if p.tag == tag else p for p in points]
                self.c.timeline(points, logs, syms)

    def test_fast_latch_and_boot_offset_are_checked(self):
        from dataclasses import replace
        for field in (32, 46):
            with self.subTest(field=field), self.assertRaises(ValueError):
                points, logs, syms = self.samples()
                words = list(points[0].data)
                words[field] += 1
                points[0] = replace(points[0], data=tuple(words))
                self.c.timeline(points, logs, syms)

    def test_read_only_boundary_does_not_invent_a_mount_return(self):
        points, logs, syms = self.samples(978_000_000)
        result = self.c.timeline(points, None, syms, straddle=True)
        self.assertEqual(result['printk_ns'], {key: logs[key] for key in ('recovered', 'mounted')})
        self.assertFalse(result['printk_prediction_matches'])
        self.assertEqual(result['observed_seconds'], [13, 13])
        self.assertEqual(result['printk_counter_checks'], 2)
        with self.assertRaisesRegex(ValueError, 'init chronology'):
            self.c.timeline(points, None, syms)

    def test_postmortem_requires_real_straddle_and_no_saved_clock(self):
        points, logs, syms = self.samples(978_000_000)
        with self.assertRaisesRegex(ValueError, 'cannot replace'):
            self.c.timeline(points, logs, syms, straddle=True)
        for offset in (0, 990_000_000):
            points, _, syms = self.samples(offset)
            with self.assertRaisesRegex(ValueError, 'not a measured second boundary'):
                self.c.timeline(points, None, syms, straddle=True)

    def test_duplicate_log_word_is_not_an_unambiguous_observation(self):
        points, _, syms = self.samples(978_000_000)
        points.insert(-1, points[-2])
        with self.assertRaisesRegex(ValueError, 'ambiguous message association'):
            self.c.timeline(points, None, syms, straddle=True)

    def test_clock_mask_and_wrap(self):
        self.assertEqual(self.c.sched_ns(1, (100, 254, 255, 6, 1)), 109)
        tk = [0, 0, 255, 254, 6 | (1 << 32), 2] + [0] * 9 + [3]
        self.assertEqual(self.c.real_ns(1, tk), 3 * self.c.NS + 10)


class RetainedUsbTests(unittest.TestCase):
    """P3.5: entirely synthetic, no firmware, host device or guest process."""
    def setUp(self):
        from Emulation.QEMU import ota_retained
        self.held = ota_retained
        self.ota = ota_retained.ota

    def dirty(self, length=513):
        data = self.ota.header(length)
        data[self.ota.fat.DIRTY_BYTE] = 1
        data[self.ota.LAST_ACCESS:self.ota.LAST_ACCESS + 2] = self.ota.FAT_EPOCH
        return data

    def test_no_external_medium_or_key_mode(self):
        chain = self.held.chain
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'must-not-exist'
            for extra in ({}, dict(gpio=self.held.lab.KEY), dict(changes=[('misc', 0)]), dict(used_memory=True),
                          dict(unique_key=None), dict(retained=object())):
                with self.assertRaises(chain.ChainError):
                    chain.Run(folder, None, None, None, cpus=8, log_emmc=True,
                              recovery_usb='after-cut-retained', **extra)
            for route in (None, 'absent', 'after-cut-no-drive', self.ota.PROFILE):
                with self.assertRaises(chain.ChainError):
                    chain.Run(folder, None, None, None, retained=object(), recovery_usb=route)
            with self.assertRaises(ValueError):
                self.ota.RetainedMedium(folder, None, Path(tmp), None)
            self.assertFalse(folder.exists())

    def test_no_mount_or_archive_read_inferred_from_role(self):
        sample = self.held.role_evidence
        request = b'sprd-musb: write offset=060 value=81'
        off = b'sprd-musb: write offset=060 value=00'
        force = b'sprd-musb: write offset=34b value=41'
        self.assertFalse(sample([request])['both_requested'])
        self.assertFalse(sample([request, off, force])['both_requested'])
        joined = sample([request, force, b'sprd-musb: connect mask=f7', b'sprd-musb: disconnect'])
        self.assertTrue(joined['both_requested'])
        self.assertEqual((1, 1), (joined['connect_events'], joined['disconnect_events']))

    def test_device_must_actually_be_attached_and_writable(self):
        from unittest.mock import Mock
        vm = Mock()
        device = [{'type': 'child<usb-storage>', 'name': 'device[0]'}]
        node = [dict(drv='blklogwrites', ro=False, **{'node-name': 'ota-stick'})]
        medium = self.ota.RetainedMedium
        responses = [device, True, '1', node, 'Device 0.0, Port 1, Speed 480 Mb/s']
        vm.qmp.side_effect = responses
        self.assertTrue(medium.attachment(None, vm)['attached'])
        for pos, bad in ((0, []), (0, device + device), (1, False), (2, '2'),
                         (3, [dict(node[0], ro=True)]), (4, 'No device')):
            wrong = responses.copy()
            wrong[pos] = bad
            vm.qmp.side_effect = wrong
            with self.assertRaises(ValueError):
                medium.attachment(None, vm)

    def test_sector_coverage_is_not_file_consumption(self):
        begin = self.ota.FILE_LBA
        rows = [('read', 0, 1), ('read', self.ota.ROOT, 1)]
        result, commands = self.held.media_activity(rows, 1025)
        self.assertEqual((['directory', 'mbr'], 0, []), (result['read_regions'], result['archive_sectors'], commands))
        rows += [('read', begin - 1, 2), ('read', begin, 2), ('read', begin, 1)]
        info, _ = self.held.media_activity(rows, 1025)
        self.assertEqual(2, info['archive_sectors'])
        self.assertFalse(info['all_archive_sectors'])
        rows += [('read', begin + 2, 5), ('write', self.ota.START, 1)]
        complete, commands = self.held.media_activity(rows, 1025)
        self.assertTrue(complete['all_archive_sectors'])
        self.assertEqual([(self.ota.START, 1)], commands)
        for bad in [('read', -1, 1), ('write', self.ota.SECTORS, 1), ('read', 0, 0), ('other', 0, 1)]:
            with self.assertRaises(ValueError):
                self.held.media_activity([bad], 1025)

    def test_idle_logger_requires_three_independent_checks(self):
        first = self.dirty()
        replay = self.held.replay_usb
        out = replay(io.BytesIO(), [], 513, first, first, unchanged=True, allocated=False)
        self.assertTrue(out['empty_log'] and out['full_view_equal'])
        self.assertEqual([1], out['dirty_history'])
        for unchanged, allocated, writes in ((False, False, []), (True, True, []),
                                             (True, False, [(self.ota.START, 1)])):
            with self.assertRaises(ValueError):
                replay(io.BytesIO(), writes, 513, first, first, unchanged=unchanged, allocated=allocated)
        with self.assertRaises(ValueError):
            replay(io.BytesIO(), [], 513, first, self.ota.header(513), unchanged=True, allocated=False)

    def test_cold_uses_prior_fat_state_not_a_clean_substitute(self):
        before = self.dirty()
        second = bytearray(before)
        second[self.ota.fat.DIRTY_BYTE] = 0
        origin = self.ota.START
        payload = bytes(second[origin * 512:(origin + 1) * 512])
        record = StockOtaTests.recorder
        replay = self.held.replay_usb
        out = replay(record([(origin, payload)]), [(origin, 1)], 513, before, second, unchanged=False, allocated=True)
        self.assertEqual([1, 0], out['dirty_history'])
        self.assertTrue(out['final']['accessed_at_epoch'])
        with self.assertRaises(ValueError):
            replay(record([(origin, payload)]), [(origin, 1)], 513, self.ota.header(513), second,
                   unchanged=False, allocated=True)
        altered = bytes([payload[0] ^ 8]) + payload[1:]
        with self.assertRaises(ValueError):
            replay(record([(origin, altered), (origin, payload)]), [(origin, 1), (origin, 1)], 513,
                   before, second, unchanged=False, allocated=True)
        with self.assertRaises(ValueError):
            replay(record([(self.ota.FILE_LBA, payload)]), [(self.ota.FILE_LBA, 1)], 513,
                   before, second, unchanged=False, allocated=True)

    def test_reject_stale_missing_or_stopped_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            with self.assertRaises(ValueError):
                self.held.frozen_pair(source, {})
            report = source / 'report.json'
            report.write_text('{"observed":false}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'signed control'):
                self.held.frozen_pair(source, {})
            (source / 'STOPPED.json').touch()
            with self.assertRaisesRegex(ValueError, 'frozen report'):
                self.held.frozen_pair(source, {})


class InterruptedOtaTests(unittest.TestCase):
    """P3.4 safety, replay and causality checks. No guest or original input in this suite."""
    def setUp(self):
        from Emulation.QEMU import ota_interruption
        self.cut = ota_interruption

    def test_boot_message_is_classified_not_rewritten(self):
        classify = self.cut.command_state
        self.assertEqual('clear', classify(bytes(2048)))
        header = b'boot-recovery'.ljust(64, b'\0')
        request = b'recovery\n/system/bin/recovery\n--retry_count=1\n'
        command = (header + request).ljust(2048, b'\0')
        self.assertEqual('recovery-only', classify((header + b'recovery\n').ljust(2048, b'\0')))
        self.assertEqual('recovery-retry-one', classify(command))
        for extra in (b'--wipe_data\n', b'--update_package=x\n', b'--retry_count=2\n'):
            self.assertEqual('other', classify((header + request + extra).ljust(2048, b'\0')))
        for index in (0, 31, 63, 831, 832, 2047):
            changed = bytearray(command)
            changed[index] ^= 1
            self.assertEqual('other', classify(changed))
        with self.assertRaises(ValueError):
            classify(command[:-1])

    def test_only_interrupt_inside_the_first_partial_super_window(self):
        cut = self.cut
        counts = dict.fromkeys(cut.EARLY, 512)
        self.assertEqual(15, len(counts))
        self.assertFalse(cut.trigger(counts))
        self.assertFalse(cut.trigger(dict(counts, super=cut.TRIGGER - 512)))
        counts['super'] = cut.TRIGGER
        self.assertTrue(cut.trigger(counts))
        for field in cut.LATE:
            with self.assertRaises(ValueError):
                cut.trigger({**counts, field: 512})
        for bad in (dict(counts, uboot_bak=0), dict(counts, super=cut.MAX_PREFIX)):
            with self.assertRaises(ValueError):
                cut.trigger(bad)

    def test_no_implicit_key_or_change_or_unrecorded_restart(self):
        cut = self.cut
        plain = dict(cpus=8, log_emmc=True, recovery_usb=cut.NO_DRIVE)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'must-not-start'
            for wrong in (dict(changes=[('misc', 0)]), dict(used_memory=True), dict(gpio=cut.lab.KEY),
                          dict(log_emmc=False), dict(unique_key=None), dict(cpus=4)):
                with self.assertRaises(cut.chain.ChainError):
                    cut.chain.Run(path, None, None, None, **{**plain, **wrong})
            self.assertFalse(path.exists())
        self.assertNotIn('-device', cut.chain.recovery_usb_args('absent'))

    def test_allocation_holes_truncation_and_zero_clusters(self):
        find = self.cut.allocated_pages
        size = self.cut.PAGE
        head = dict(start=0, length=size - 512, depth=1)
        body = dict(start=size - 512, length=1024, depth=0, zero=True)
        last = dict(start=size + 512, length=size - 512, depth=2)
        self.assertEqual({0, 1}, find([head, body, last], 2 * size))
        for rows in ([head, last], [head, body], [body, last], [head, body, body, last],
                     [head, dict(body, depth=-1), last], [head, dict(body, length=0), last]):
            with self.assertRaises(ValueError):
                find(rows, 2 * size)
        large = size * (self.cut.MAX_PAGES + 1)
        with self.assertRaises(ValueError):
            find([dict(start=0, length=large, depth=0)], large)

    def test_identical_writes_do_not_prove_repair(self):
        data = bytes(2048)
        proof = self.cut.replay([(1, bytes(512))], {'super': (0, len(data))}, {0},
                                lambda page: data, lambda page: data)
        self.assertEqual({'super': 1}, proof['unique_sectors'])
        self.assertEqual({}, proof['changed_sectors'])

    def test_overlaps_last_write_wins_and_neighbours_must_stay_intact(self):
        old = b'a' * 2048
        new = b'a' * 512 + b'b' * 512 + bytes(512) + b'a' * 512
        records = [(1, b'b' * 1024), (2, bytes(512))]
        areas = {'cache': (0, 2048)}
        evidence = self.cut.replay(records, areas, {0}, lambda n: old, lambda n: new)
        self.assertEqual({'cache': 2}, evidence['changed_sectors'])
        for wrong in (old, new[1:], b'c' + new[1:], new[:-1] + b'c', new[:1024] + b'b' * 512 + new[1536:]):
            with self.assertRaises(ValueError):
                self.cut.replay(records, areas, {0}, lambda n: old, lambda n: wrong)
        for bad in ([], [(4, bytes(512))], [(0, bytes(511))], [(-1, bytes(512))]):
            with self.assertRaises(ValueError):
                self.cut.replay(bad, areas, set(), lambda n: old, lambda n: old)

    def test_replay_includes_pages_not_present_in_recorder(self):
        data = bytes(1024)
        with self.assertRaises(ValueError):
            self.cut.replay([(0, bytes(512))], {'cache': (0, 1024)}, {0, 2},
                            lambda n: data, lambda n: data if n == 0 else b'x' * 1024)

    def test_cut_requires_confirmed_pause_and_zero_exit(self):
        from unittest.mock import Mock
        machine = Mock()
        machine.process.wait.return_value = 0
        for status, running in (('paused', True), ('running', False), ('shutdown', False)):
            machine.qmp.return_value = dict(status=status, running=running)
            with self.assertRaises(ValueError):
                self.cut.stop_guest(machine)
        machine.process.wait.assert_not_called()
        machine.qmp.return_value = dict(status='paused', running=False)
        self.cut.stop_guest(machine)
        machine.qmp.assert_called_with('quit')
        machine.process.wait.return_value = 1
        with self.assertRaises(ValueError):
            self.cut.stop_guest(machine)

    def test_missing_or_stopped_control_is_not_authority_to_boot(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with self.assertRaises(ValueError):
                self.cut.load_control(folder)
            for name in ('observation.json', 'audit.json'):
                (folder / name).write_text('{}', encoding='utf-8')
            with self.assertRaises(ValueError):
                self.cut.load_control(folder)
            (folder / 'STOPPED.json').touch()
            with self.assertRaisesRegex(ValueError, 'no completed'):
                self.cut.load_control(folder)

    def test_successful_control_cannot_be_replaced_by_a_claimed_success(self):
        cut = self.cut
        receipt, evidence = StockOtaTests.successful_control(cut.audit)
        receipt.update(profile=cut.ota.PROFILE, ranges=49, seed_unchanged=True, child_checked=True,
                       userdata=dict(mode='synthetic-f2fs'))
        reached = dict.fromkeys([stage for stage, _ in cut.chain.STAGES] + ['partitions', 'init'], 1.0)
        boot = dict(mode='normal', expected='init', permanent=False, reached_s=reached)
        evidence.update(observed=True, gates=cut.audit.installation_evidence(receipt, evidence), post_boot=boot)
        self.assertTrue(cut.control_passed(receipt, evidence))
        for target, field, wrong in ((receipt, 'seed_unchanged', False), (receipt, 'child_checked', False),
                                     (receipt, 'ranges', 48), (evidence, 'gates', {'inputs': True}),
                                     (boot, 'mode', 'recovery'), (boot, 'reached_s', {'init': 1}),
                                     (evidence['stable'], 'prodnv', False), (evidence['guest'], 'status', 'failure')):
            old = target[field]
            target[field] = wrong
            self.assertFalse(cut.control_passed(receipt, evidence), field)
            target[field] = old

    @staticmethod
    def synthetic_metadata():
        # Small in-memory geometry matching the single-group, 128-byte-inode layout.
        block = 4096
        base = bytearray(16 << 20)
        for offset, value in ((0, 4096), (4, 4096), (24, 2), (40, 4096), (44, 100), (48, 100),
                              (92, 60), (96, 70), (100, 123), (224, 8)):
            struct.pack_into('<I', base, 1024 + offset, value)
        struct.pack_into('<H', base, 1024 + 56, 0xef53)
        struct.pack_into('<H', base, 1024 + 88, 128)
        struct.pack_into('<I', base, block + 8, 4)
        table = 4 * block
        inode = table + 7 * 128
        struct.pack_into('<I', base, inode + 32, 0x80000)
        struct.pack_into('<HHHHI', base, inode + 40, 0xf30a, 1, 4, 0, 0)
        struct.pack_into('<IHHI', base, inode + 52, 0, 1024, 0, 138)
        for number in range(12, 18):
            struct.pack_into('<H', base, table + (number - 1) * 128, 0x4000)
        jbd = 138 * block
        magic = 0xc03b3998
        struct.pack_into('>8I', base, jbd, magic, 4, 0, block, 1024, 1, 9, 1)
        struct.pack_into('>IIIIHH', base, jbd + block, magic, 1, 9, 4, 0, 8)
        base[jbd + 2 * block:jbd + 3 * block] = base[table:table + block]
        for number in range(12, 18):
            struct.pack_into('<I', base, jbd + 2 * block + (number - 1) * 128 + 12, 0x01020304)
        struct.pack_into('>III', base, jbd + 3 * block, magic, 2, 9)
        result = bytearray(base)
        result[table:table + block] = base[jbd + 2 * block:jbd + 3 * block]
        struct.pack_into('<IIH', result, 1024 + 44, 103, 103, 1)
        struct.pack_into('<Q', result, 1024 + 376, 4)
        struct.pack_into('>II', result, jbd + 24, 11, 0)
        ops = [(n, result[n * 512:(n + 1) * 512]) for b in (4, 0, 138) for n in range(8 * b, 8 * b + 8)]
        return base, result, ops

    def test_exact_pending_directory_transaction(self):
        before, after, ops = self.synthetic_metadata()
        info = self.cut.metadata_transaction(before, after, ops, mtime=103, wtime=103)
        self.assertEqual(30, info['changed_bytes'])
        self.assertEqual(24, info['sectors'])
        self.assertTrue(info['journal_payload_equal'] and info['needs_recovery_bit_still_set'])
        self.assertNotIn('same_as_control', info)

    def test_uncommitted_unrelated_or_additional_transaction_refused(self):
        before, after, ops = self.synthetic_metadata()
        for where in (1024 + 96, 138 * 4096 + 43, 139 * 4096 + 15, 139 * 4096 + 19,
                      140 * 4096 + 101, 141 * 4096 + 11):
            before[where] ^= 4
            with self.assertRaises(ValueError):
                self.cut.metadata_transaction(before, after, ops, mtime=103, wtime=103)
            before[where] ^= 4
        struct.pack_into('>I', before, 142 * 4096, 0xc03b3998)
        with self.assertRaises(ValueError):
            self.cut.metadata_transaction(before, after, ops, mtime=103, wtime=103)

    def test_extra_sector_or_extra_change_is_not_an_ext4_mount(self):
        before, after, ops = self.synthetic_metadata()
        for where in (1024 + 52, 1024 + 378, 4 * 4096 + 1412, 138 * 4096 + 24, len(after) - 1):
            after[where] ^= 1
            with self.assertRaises(ValueError):
                self.cut.metadata_transaction(before, after, ops, mtime=103, wtime=103)
            after[where] ^= 1
        for bad in (ops[:-1], ops[::-1], ops + ops[:1], [(32, b'X' * 512)] + ops[1:]):
            with self.assertRaises(ValueError):
                self.cut.metadata_transaction(before, after, bad, mtime=103, wtime=103)

    def test_kernel_recovery_annotation_is_partition_specific(self):
        classify = self.cut.metadata_events
        events = ['EXT4-fs (mmcblk0p43): recovery complete', 'EXT4-fs (mmcblk0p41): mounted filesystem']
        self.assertFalse(any(classify(events).values()))
        events += ['EXT4-fs (mmcblk0p42): recovery complete',
                   'EXT4-fs (mmcblk0p42): mounted filesystem with ordered data mode',
                   'init: [libfs_mgr]__mount(source=x,target=/metadata,type=ext4)=0: Success']
        self.assertTrue(all(classify(events).values()))

    def test_shared_kernel_observation_requires_exact_payload(self):
        header = bytearray(2048)
        header[:8] = b'ANDROID!'
        struct.pack_into('<I', header, 8, 16)
        struct.pack_into('<I', header, 36, len(header))
        payload = b'k' * 16
        self.assertEqual(payload, self.cut.kernel_bytes(header + payload + b'different ramdisk'))
        for short in (header[:12], header[1:] + payload, header, header + payload[:-1]):
            with self.assertRaises(ValueError):
                self.cut.kernel_bytes(short)


    def test_capture_complete_mount_chronology_across_seconds(self):
        from types import SimpleNamespace
        chain = self.cut.chain
        lines = [chain.FIRST_INIT, 'EXT4-fs (mmcblk0p42): recovery complete',
                 'EXT4-fs (mmcblk0p42): mounted filesystem with ordered data mode',
                 'init: [libfs_mgr]__mount(source=x,target=/metadata,type=ext4)=0: Success', chain.SECOND_INIT]
        records = [SimpleNamespace(text=s, timestamp_ns=t * 1_000_000)
                   for s, t in zip(lines, (98810, 103010, 103030, 103040, 112320))]
        sample = self.cut.mount_clock(records)
        self.assertNotIn('mount_second', sample)
        self.assertEqual(self.cut.CLOCK_POLICY, sample['source'])
        self.assertEqual(103030000000, sample['guest_ns']['mounted'])
        for invalid in (records[:3], records + records, records[::-1], records[1:]):
            with self.assertRaises(ValueError):
                self.cut.mount_clock(invalid)
        records[1].timestamp_ns = 102999000000
        crossing = self.cut.mount_clock(records)['guest_ns']
        self.assertEqual((102999000000, 103030000000), (crossing['recovered'], crossing['mounted']))
        for invalid in (0, 103030000000, 104000000000, 103000000000.0, True):
            records[1].timestamp_ns = invalid
            with self.assertRaises(ValueError):
                self.cut.mount_clock(records)

    def test_raw_differences_remain_visible_and_wrong_clocks_refused(self):
        before, after, ops = self.synthetic_metadata()
        for wrong in (0, 102, 104, 100000):
            with self.assertRaises(ValueError):
                self.cut.metadata_transaction(before, after, ops, mtime=wrong, wtime=wrong)
        later = bytearray(after)
        struct.pack_into('<II', later, 1068, 110, 110)
        later_ops = [(n, later[n * 512:n * 512 + 512]) for n, _ in ops]
        with self.assertRaises(ValueError):
            self.cut.metadata_transaction(before, later, later_ops, mtime=103, wtime=103)
        info = self.cut.metadata_transaction(before, later, later_ops, mtime=110, wtime=110)
        self.assertTrue(info['clock_prediction_matches'])
        comparison = self.cut.compare_metadata(after, later)
        self.assertFalse(comparison['same_as_control'])
        self.assertTrue(comparison['identical_outside_times'])
        self.assertEqual(2, comparison['different_clock_bytes'])
        for pos in (1067, 1076, len(after) - 1):
            later[pos] ^= 1
            self.assertFalse(self.cut.compare_metadata(after, later)['identical_outside_times'])
            later[pos] ^= 1
        with self.assertRaises(ValueError):
            self.cut.compare_metadata(after, later[:-1])

class StockOtaTests(unittest.TestCase):
    """P3.3 synthetic inputs; no stock file, trust material or QEMU runtime required."""
    def setUp(self):
        from Emulation.QEMU import ota_audit
        self.audit = ota_audit
        self.ota = ota_audit.ota

    def test_only_verified_profile(self):
        lab = self.audit.lab
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'no-guest'
            for cpus, gpio, logged in ((4, lab.KEY, True), (8, {}, True), (8, lab.KEY, False), (8, lab.KEY, True)):
                with self.assertRaises(lab.chain.ChainError):
                    lab.chain.Run(path, None, None, None, cpus=cpus, gpio=gpio, log_emmc=logged,
                                  recovery_usb=self.ota.PROFILE)
            with self.assertRaises(ValueError):
                self.ota.Medium(path, 'not verified', None)
            self.assertFalse(path.exists())

    def test_whole_file_footer_bounds(self):
        body = b'synthetic'
        signature = b'placeholder'
        size = len(signature) + 6
        end = b'PK\x05\x06' + bytes(16) + struct.pack('<H', size) + signature + struct.pack('<HHH', size, 65535, size)
        length = len(body + end)
        self.assertEqual((len(body) + 20, signature), self.ota.eocd_bounds(end, length))
        for bad in (end[1:], end[:-1], end[:-4] + bytes(4), end[:24] + b'PK\x05\x06' + end[28:]):
            with self.assertRaises(ValueError):
                self.ota.eocd_bounds(bad, length)
        with self.assertRaises(ValueError):
            self.ota.copy_range(io.BytesIO(body), len(body) + 1)

    def test_large_archive_fat_and_lowercase_alias(self):
        ota = self.ota
        length = (2 << 30) + 513
        meta = ota.header(length)
        self.assertEqual((2048, ota.SECTORS - 2048), struct.unpack_from('<II', meta, 454))
        first, second, root = (sector * 512 for sector in (ota.FAT1, ota.FAT2, ota.ROOT))
        self.assertEqual(meta[first:second], meta[second:root])
        end = (length + 4095) // 4096 + 2
        self.assertEqual((end, 0xfffffff, 0), struct.unpack_from('<III', meta, first + (end - 1) * 4))
        entry = meta[root:root + 64]
        self.assertEqual('update.zip', (entry[1:11] + entry[14:26]).decode('utf-16le').split('\0')[0])
        self.assertEqual(b'UPDATE  ZIP', entry[32:43])
        self.assertEqual((3, length), struct.unpack_from('<HI', entry, 58))
        for length in (0, ota.SIZE, 1 << 32):
            with self.assertRaises(ValueError):
                ota.directory_entry(length)

    def test_access_date_is_not_a_content_exception(self):
        ota = self.ota
        meta = ota.header(513)
        meta[ota.fat.DIRTY_BYTE] = 1
        meta[ota.LAST_ACCESS:ota.LAST_ACCESS + 2] = ota.FAT_EPOCH
        self.assertTrue(ota.check_header(meta, 513, mounted=True)['accessed_at_epoch'])
        with self.assertRaises(ValueError):
            ota.check_header(meta, 513)
        for location in (ota.LAST_ACCESS + 1, ota.ROOT * 512, ota.ROOT * 512 + 60, ota.FAT2 * 512 + 12):
            meta[location] ^= 8
            with self.assertRaises(ValueError):
                ota.check_header(meta, 513, mounted=True)
            meta[location] ^= 8

    def test_transport_bigger_than_p32_requires_explicit_opt_in(self):
        lab = self.audit.lab
        lines = ['scsi_req_parsed target 0 lun 0 tag 1 command 40 dir 1 length 4096',
                 'scsi_req_parsed_lba target 0 lun 0 tag 1 command 40 lba 140000',
                 'sprd-musb: bulk in ep=1 bytes=4096 left=0',
                 'usb_msd_cmd_complete status 0, tag 0x1',
                 'usb_msd_send_status status 0, tag 0x1, len 13']
        self.assertEqual(1, lab.usb_transport('\n'.join(lines))['faults'])
        self.assertEqual(4096, lab.usb_transport(iter(lines), medium_bytes=self.ota.SIZE)['read_bytes'])
        self.assertEqual(1, lab.usb_transport(iter(lines[:-1]), medium_bytes=self.ota.SIZE)['unfinished'])

    @staticmethod
    def recorder(records):
        raw = struct.pack('<QQQI', 0x6a736677736872, 1, len(records), 512).ljust(512, b'\0')
        for sector, data in records:
            raw += struct.pack('<QQQQ', sector, len(data) // 512, int(not data), 0).ljust(512, b'\0') + data
        return io.BytesIO(raw)

    def test_independent_write_recorder_and_boot_prefix(self):
        from types import SimpleNamespace
        parts = {p: (self.audit.chain.USER_AREA + k * 512, 512) for k, p in enumerate(sorted(self.audit.TARGETS))}
        disk = SimpleNamespace(areas={}, partitions=parts, size=32 << 20)
        rows = [b'sdcard_write_block addr 0x0 size 0x200\n', b'sdcard_erase addr first 0x1 last 0x1\n']
        first = self.audit.chain.USER_AREA // 512
        log = [(first, b'x' * 512), (0, b''), (first + 1, bytes(512))]
        test = self.audit.Writes(disk, self.recorder(log))
        test.consume(rows)
        self.assertEqual(2, test.finish()['controller'])
        self.assertEqual(1, test.maps[sorted(parts)[0]][0])
        self.assertEqual(2, test.maps[sorted(parts)[1]][0])
        for bad in (log[:-1], [(0, bytes(512))], log + log, log[:-1] + [(first + 1, b'X' * 512)]):
            with self.assertRaises(ValueError):
                audit = self.audit.Writes(disk, self.recorder(bad))
                audit.consume(rows)
                audit.finish()

    def test_transferred_bytes_do_not_prove_unique_sector_coverage(self):
        ota = self.ota
        meta = ota.header(513)
        primary = meta[ota.START * 512:(ota.START + 1) * 512]
        primary[65] = 1
        rows = [('write', ota.START, 1), ('read', ota.FILE_LBA, 1), ('read', ota.FILE_LBA, 1)]
        log = [(ota.START, bytes(primary))]
        self.assertFalse(self.audit.usb_readback(rows, self.recorder(log), 513)['all_read'])
        rows.append(('read', ota.FILE_LBA + 1, 1))
        self.assertTrue(self.audit.usb_readback(rows, self.recorder(log), 513)['all_read'])
        with self.assertRaises(ValueError):
            self.audit.usb_readback(rows, self.recorder([(ota.FILE_LBA, bytes(primary))]), 513)

    def test_defined_write_requires_the_correct_operation(self):
        mark = bytes([1, 2, 3])
        state = bytearray([1] * 8 + [2] * 8 + [0] * 8)
        self.assertTrue(self.audit.defined_coverage(mark, state)['covered'])
        self.assertEqual(8, self.audit.defined_coverage(mark, state)['missing_erase_sectors'])
        state[16:] = bytes([2]) * 8
        self.assertEqual(0, self.audit.defined_coverage(mark, state)['missing_erase_sectors'])
        state[19] = 1
        self.assertEqual(1, self.audit.defined_coverage(mark, state)['missing_erase_sectors'])
        state[7] = 2
        self.assertFalse(self.audit.defined_coverage(mark, state)['covered'])
        state[7] = 1
        state[12] = 0
        self.assertFalse(self.audit.defined_coverage(mark, state)['covered'])
        with self.assertRaises(ValueError):
            self.audit.defined_coverage(mark, state[:-1])

    def test_private_f2fs_only_covers_the_unacquired_range(self):
        ota = self.ota
        size = 32 * 4096
        self.assertEqual(size, ota.fs_size(size + 16384 + 3584))
        sb = bytearray(3072)
        struct.pack_into('<I', sb, 0, 0xf2f52010)
        struct.pack_into('<4I', sb, 8, 9, 3, 12, 9)
        struct.pack_into('<Q', sb, 36, size // 4096)
        struct.pack_into('<I', sb, 2180, 1)
        two = (bytes(1024) + sb) * 2
        blob = (struct.pack('<I4H4I', 0xed26ff3a, 1, 0, 28, 12, 4096, 32, 3, 0) +
                struct.pack('<2H2I', 0xcac1, 0, 2, 8204) + two +
                struct.pack('<2H2I', 0xcac2, 0, 3, 16) + bytes(4) +
                struct.pack('<2H2I', 0xcac3, 0, 27, 12))
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp) / 'fresh.sparse'
            fixture.write_bytes(blob)
            self.assertEqual([('userdata', 0, two)], ota.sparse_userdata(fixture, size))
            with self.assertRaises(ValueError):
                ota.sparse_userdata(fixture, size + 4096)
            for index in (0, 12, 16, 28, 32, 40 + 1024, 40 + 5120, len(blob) - 16, len(blob) - 8):
                wrong = bytearray(blob)
                wrong[index] ^= 2
                fixture.write_bytes(wrong)
                with self.assertRaises(ValueError):
                    ota.sparse_userdata(fixture, size)
            fixture.write_bytes(blob + b'X')
            with self.assertRaises(ValueError):
                ota.sparse_userdata(fixture, size)

    def test_data_requires_fresh_f2fs_mount_evidence_on_partition_46(self):
        baseline = {'/recovery/last_kmsg': b'F2FS-fs (mmcblk0p46): Mounted with checkpoint version = 1'}
        self.assertFalse(self.audit.guest_result(baseline, baseline, '42')['data_mounted'])
        fresh = {'/recovery/last_kmsg': b'F2FS-fs (mmcblk0p45): Mounted with checkpoint version = 2'}
        self.assertFalse(self.audit.guest_result(baseline, fresh, '42')['data_mounted'])
        fresh['/recovery/last_kmsg'] = fresh['/recovery/last_kmsg'].replace(b'p45', b'p46')
        self.assertTrue(self.audit.guest_result(baseline, fresh, '42')['data_mounted'])
        failure = {'/recovery/last_kmsg': b'F2FS-fs (mmcblk0p46): Magic Mismatch',
                   '/recovery/last_install': b'file\n0\nerror: 25\n',
                   '/recovery/last_log': (b'mount: failed to mount userdata at /data: Invalid argument\n'
                                          b'Failed to unmount /data: No such volume\nscript aborted\n(status 7)')}
        result = self.audit.guest_result(baseline, failure, '42')
        self.assertTrue(result['script_failed'] and result['exit_seven'] and result['data_mount_error'])
        self.assertEqual(1, result['data_magic_mismatch'])
        self.assertFalse(result['data_mounted'])

    @staticmethod
    def successful_control(audit):
        guest = {'/recovery/last_install': b'package\n1\ntarget_build: 42\n',
                 '/recovery/last_log': (b'Verifying update package\nwhole-file signature verified\nInstalling update\n'
                                        b'Patching product\nPatching vendor\nPatching system\nPatching socko')}
        receipt = dict(base_unchanged=True, ota_unchanged=True, package_verified=True, permanent=False,
                       types=['2'], requester=dict(source='recovery'), reset=dict(kernel_panic=False),
                       guest={key: 1.0 for key in ('host', 'storage', 'writable', 'capacity_3g', 'sda1_only', 'vfat_utf8')})
        evidence = dict(guest=audit.guest_result({}, guest, '42'), empty_bcb=True,
                        erase_exact={'super': True, 'socko': True},
                        emmc=dict(untouched_protected=True, written_sectors={'super': 8}, erased_sectors={}),
                        stick=dict(all_read=True, recorder=dict(records=3), states=[0, 1, 0],
                                   final_dirty=False, accessed_at_epoch=True),
                        closed=dict(stock_package_unchanged=True, final_dirty=False, accessed_at_epoch=True),
                        stable=dict.fromkeys(audit.STABLE, True),
                        transport=dict(faults=0, unfinished=0, writes=3, sector_zero=True, capacity=1),
                        payload=dict(matches=True, covered=True, direct={'boot': dict(tail_same=True)}))
        evidence['great'] = dict(verified=True, marker='success')
        evidence['userdata'] = dict(mode='synthetic-f2fs', end_in_range=True, superblocks_same=True, footer_same=True)
        evidence['emmc']['written_sectors'].update(userdata=8, great=32)
        evidence['guest'].update(needs_journal_replay=False, data_mounted=True)
        return receipt, evidence

    def test_success_requires_all_independent_gates(self):
        receipt, evidence = self.successful_control(self.audit)
        verdict = self.audit.installation_evidence
        self.assertTrue(all(verdict(receipt, evidence).values()))
        for field, key, bad in ((receipt, 'package_verified', False), (receipt, 'types', ['0']),
                                (receipt['requester'], 'source', 'unresolved'), (evidence['transport'], 'unfinished', 1),
                                (evidence['closed'], 'final_dirty', True), (evidence['guest'], 'status', 'failure'),
                                (evidence['guest'], 'new_log', False), (evidence['guest'], 'matching_build', False),
                                (evidence['payload'], 'covered', False), (evidence['erase_exact'], 'super', False),
                                (evidence['stable'], 'prodnv', False), (evidence['great'], 'marker', 'failure'),
                                (evidence['guest'], 'data_mount_error', True), (evidence['guest'], 'data_mounted', False),
                                (evidence['userdata'], 'footer_same', False),
                                (evidence['emmc'], 'written_sectors', {'persist': 1}), (evidence, 'empty_bcb', False)):
            before = field[key]
            field[key] = bad
            self.assertFalse(all(verdict(receipt, evidence).values()), key)
            field[key] = before

    def test_a_rotated_or_preexisting_report_is_not_evidence(self):
        old = {'/recovery/last_install': b'file\n1\ntarget_build: 12\n',
               '/recovery/last_log.1': b'whole-file signature verified\ninstalling update'}
        same = dict(old, **{'/recovery/last_log': old['/recovery/last_log.1']})
        info = self.audit.guest_result(old, same, '12')
        self.assertEqual('unknown', info['status'])
        self.assertFalse(info['verified'])
        damaged = {'/recovery/last_install': b'file\n0\ntarget_build: 12\n',
                   '/recovery/last_log': b'Verification failed'}
        info = self.audit.guest_result(old, damaged, '12')
        self.assertEqual('failure', info['status'])
        self.assertTrue(info['verification_error'])


class VirtualRestoreTests(unittest.TestCase):
    """Synthetic P3 checks. No V3 images, firmware, QEMU or hardware."""

    def setUp(self):
        from Emulation.QEMU import restore_trials
        self.lab = restore_trials

    def test_fat32_geometry_and_empty_root(self):
        fat = self.lab.chain.recovery_fat
        image = fat.empty_image()
        info = fat.validate(image)
        self.assertEqual((67108864, 2048, 129024, 993, 127006, 127005, 4066, 0, False),
                         tuple(info[key] for key in ('bytes', 'partition_lba', 'partition_sectors', 'fat_sectors',
                                                     'clusters', 'free', 'root_lba', 'root_entries', 'dirty')))
        self.assertEqual(bytes(512), image[4066 * 512:4067 * 512])
        # Reject duplicate partitions, small non-FAT32 layouts, altered BPB, FSInfo,
        # mismatched FATs, a nonempty root, hidden data and a dirty input volume.
        for offset in (462, 454, 510, 2048 * 512 + 13, 2054 * 512 + 11, 2049 * 512 + 488,
                       2055 * 512 + 484, 2080 * 512 + 12, 3073 * 512 + 8, 4066 * 512, -1, fat.DIRTY_BYTE):
            image[offset] ^= 1
            with self.assertRaises(ValueError, msg=offset):
                fat.validate(image)
            image[offset] ^= 1
        with self.assertRaises(ValueError):
            fat.validate(image[:-512])

    def test_fat32_usb_log_keeps_transient_writes_and_rejects_wrong_target(self):
        fat = self.lab.chain.recovery_fat
        image = fat.empty_image()
        raw = bytearray(512)
        struct.pack_into('<QQQI', raw, 0, 0x6a736677736872, 1, 2, 512)
        primary = image[2048 * 512:2049 * 512]
        for value in (1, 0):
            raw += struct.pack('<QQQQ', 2048, 1, 0, 0) + bytes(480)
            primary[65] = value
            raw += primary
        requests = [(2048, 1)] * 2
        self.assertEqual([0, 1, 0], fat.writes_from_log(raw, requests, image)['state_history'])
        for entries in ([], requests[:1], [(2049, 1)] * 2):
            with self.assertRaises(ValueError):
                fat.writes_from_log(raw, entries, image)
        for bad in (raw[:-1], raw + bytes(512)):
            with self.assertRaises(ValueError):
                fat.writes_from_log(bad, requests, image)
        raw[1024 + 71] ^= 1  # an extra metadata modification, overwritten before exit
        with self.assertRaisesRegex(ValueError, 'unexpected metadata'):
            fat.writes_from_log(raw, requests, image)

    def test_fat32_source_is_never_supplied_or_replaced(self):
        fat = self.lab.chain.recovery_fat
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'usb-clean.raw'
            path.write_bytes(b'not part of the test')
            for mode in (*fat.MODES, 'file', 'usb-host'):
                with self.assertRaises(ValueError):
                    fat.Medium(folder, mode, None)
            for mode in fat.MODES:
                with self.assertRaises(FileExistsError):
                    self.lab.chain.Run(Path(folder), None, None, None, cpus=8, gpio=self.lab.KEY, recovery_usb=mode)
            self.assertEqual(b'not part of the test', path.read_bytes())

    def test_usb_scsi_write_requires_matching_out_and_status(self):
        log = '\n'.join(('scsi_req_parsed target 0 lun 0 tag 69 command 42 dir 2 length 512',
                         'scsi_req_parsed_lba target 0 lun 0 tag 69 command 42 lba 2048',
                         'sprd-musb: bulk out ep=2 bytes=31 left=0',
                         'sprd-musb: bulk out ep=2 bytes=512 left=0',
                         'usb_msd_cmd_complete status 0, tag 0x45',
                         'usb_msd_send_status status 0, tag 0x45, len 13'))
        transfers = []
        parsed = self.lab.usb_transport(log, transfers=transfers)
        self.assertEqual([('write', 2048, 1)], transfers)
        self.assertEqual((1, 0, 0), (parsed['writes'], parsed['faults'], parsed['reads']))
        for old, new in (('bytes=512', 'bytes=12'), ('command 42 lba', 'command 40 lba'),
                         ('status 0', 'status 1'), ('ep=2', 'ep=1'), ('lba 2048', 'lba 131072')):
            bad = []
            observed = self.lab.usb_transport(log.replace(old, new), transfers=bad)
            self.assertEqual([], bad)
            self.assertEqual(1, observed['faults'])

    def test_usb_profile_has_no_input_path_and_requires_key_entry(self):
        chain = self.lab.chain
        for other in ('', 'stick.img', 'host', 'usb-host', 1):
            with self.assertRaises(chain.ChainError):
                chain.recovery_usb_args(other)
        args = chain.recovery_usb_args('blank')
        self.assertIn('driver=null-co,node-name=empty-stick,size=67108864,read-zeroes=on,read-only=on', args)
        self.assertIn('usb-storage,bus=usb-bus.0,port=1,drive=empty-stick,removable=on', args)
        self.assertNotIn('-device', chain.recovery_usb_args('absent'))
        # All rejections precede even scratch directory creation.
        for params in ({}, {'cpus': 8}, {'cpus': 8, 'gpio': self.lab.KEY, 'changes': [('misc', 0, b'x')]},
                       {'cpus': 8, 'gpio': self.lab.KEY, 'used_memory': True}):
            with self.assertRaises(chain.ChainError):
                chain.Run(None, None, None, None, recovery_usb='blank', **params)

    def test_usb_scsi_success_requires_tagged_completion_and_data(self):
        # Synthetic trace, no private payload. Tag in decimal vs hexadecimal.
        log = '\n'.join(('scsi_req_parsed target 0 lun 0 tag 29 command 40 dir 1 length 4096',
                         'scsi_req_parsed_lba target 0 lun 0 tag 29 command 40 lba 0',
                         'usb_msd_cmd_complete status 0, tag 0x1d',
                         'sprd-musb: bulk in ep=1 bytes=4096 left=0',
                         'usb_msd_send_status status 0, tag 0x1d, len 13'))
        parsed = self.lab.usb_transport(log)
        self.assertTrue(parsed['sector_zero'])
        self.assertEqual((1, 4096, 0), (parsed['reads'], parsed['read_bytes'], parsed['faults']))
        for old, new in (('lba 0', 'lba 1'), ('bytes=4096', 'bytes=2048'), ('left=0', 'left=1'),
                         ('status 0', 'status 1'), ('0x1d', '0x1e'), ('len 13', 'len 12'),
                         ('cmd_complete', 'missing'), ('send_status', 'missing')):
            self.assertFalse(self.lab.usb_transport(log.replace(old, new))['sector_zero'])
        self.assertEqual(1, self.lab.usb_transport(log.replace('command 40', 'command 42'))['writes'])
        self.assertEqual(1, self.lab.usb_transport('sprd-musb: invalid DMA channel=5')['faults'])

    def test_usb_hub_only_is_not_media_or_a_repair(self):
        from copy import deepcopy
        valid = self.lab.usb_control_ok
        usb = {'guest_s': {'controller': 1, 'root_hub': 2, 'host': 4}, 'transport': self.lab.usb_transport('')}
        proof = {'usb': usb, 'permanent': False, 'still_running': False,
                 'child': {'target': 'matches V3', 'protected_differences': [], 'protected_checked': list(range(8))},
                 'prodnv_trace': {'strict_equal': True, 'writes': [], 'replay_matches_closed_child': True},
                 'restart_trace': {'entry': 'key', 'boot_types': ['2'], 'source': 'recovery',
                                   'bcb_command_empty': True, 'bcb_recovery_empty': True,
                                   'service_guest_s': 3, 'request_guest_s': 15}}
        self.assertTrue(valid(proof, 'absent'))
        self.assertFalse(valid(proof, 'blank'))
        usb['guest_s'].update(attached=5, storage=6, scsi_host=7, scsi_disk=8, capacity=9, protected=10, disk=11)
        self.assertFalse(valid(proof, 'blank'))
        usb['transport'].update(connects=1, high_speed_resets=2, ep0=30, bulk_in=5, bulk_out=3,
                                capacity=1, reads=1, read_bytes=4096, sector_zero=True)
        self.assertTrue(valid(proof, 'blank'))
        self.assertFalse(valid(proof, 'absent'))
        for part, key, val in (('guest_s', 'disk', 16), ('guest_s', 'unwanted_reset', 8),
                               ('guest_s', 'partition', 10), ('transport', 'faults', 1),
                               ('transport', 'sector_zero', False), ('transport', 'writes', 1),
                               ('transport', 'unfinished', 1), ('restart_trace', 'source', 'unresolved'),
                               ('restart_trace', 'boot_types', ['0']), ('prodnv_trace', 'writes', [{}]),
                               ('child', 'protected_differences', ['persist'])):
            trial = deepcopy(proof)
            (trial['usb'] if part in usb else trial)[part][key] = val
            self.assertFalse(valid(trial, 'blank'), (part, key, val))

    def test_usb_clock_is_diagnostic_and_separates_guest_gaps(self):
        timing = self.lab.usb_timing
        self.assertIsNone(timing('sprd-musb: connect mask=24'))
        events = ('connect us=10 ch=0 dt=10', 'dispatch us=500 ch=0 dt=200',
                  'complete us=520 ch=0 dt=220', 'end-irq us=700 ch=0 dt=400',
                  'dispatch us=31000 ch=0 dt=300', 'complete us=31300 ch=0 dt=600',
                  'end-irq us=31500 ch=0 dt=800', 'reset us=90000 ch=0 dt=59300',
                  'dispatch us=91000 ch=0 dt=500', 'complete us=91001 ch=0 dt=501')
        result = timing('\n'.join('sprd-musb-time: ' + event for event in events))
        self.assertEqual((3, 3, 1000, 500, 30000, 1, False), tuple(result[key] for key in
                         ('dispatches', 'completions', 'queued_total_us', 'queued_max_us',
                          'ep0_between_us', 'ep0_intervals', 'bounded')))

    def test_usb_pause_requires_request_acknowledgement_then_release(self):
        def measured(*events):
            log = '\n'.join(f'sprd-musb-time: {name} us={i} ch=0 dt=0' for i, name in enumerate(events))
            return self.lab.usb_timing(log)

        req, ack, release = 'pause-request', 'pause-ack', 'pause-release'
        correct = measured(req, ack, ack, release, req, ack, release)
        self.assertTrue(correct['pause_complete'])
        self.assertEqual((2, 2, 2), tuple(correct[k] for k in ('pause_requests', 'pause_acks', 'pause_releases')))
        for sequence in (('connect',), (req, release), (req, ack), (ack, req, release),
                         (req, req, ack, release), (req, ack, release, release)):
            self.assertFalse(measured(*sequence)['pause_complete'], sequence)

    def test_partition_discovery_is_not_a_fat32_mount(self):
        from copy import deepcopy
        valid = self.lab.usb_control_ok
        usb = {'guest_s': {'controller': 1, 'root_hub': 2, 'host': 4, 'attached': 5, 'storage': 6,
                           'scsi_host': 7, 'scsi_disk': 8, 'capacity': 9, 'protected': 10, 'partition': 11,
                           'sda1_only': 11, 'disk': 12}, 'transport': self.lab.usb_transport(''),
               'clock': {'bounded': False, 'pause_complete': True, 'dispatches': 95, 'completions': 95},
               'media': {'mode': 'fat32-ro', 'read_only': True, 'seed_unchanged': True, 'writes': 0,
                         'geometry': {'root_entries': 0, 'dirty': False}, 'state_history': [0],
                         'final_equal': True, 'replay_matches': None, 'read_regions': ['mbr']}}
        usb['transport'].update(connects=1, high_speed_resets=2, ep0=34, bulk_in=31, bulk_out=19,
                                capacity=1, reads=1, read_bytes=4096, sector_zero=True)
        proof = {'usb': usb, 'permanent': False, 'still_running': False,
                 'child': {'target': 'matches V3', 'protected_differences': [], 'protected_checked': list(range(8))},
                 'prodnv_trace': {'strict_equal': True, 'writes': [], 'replay_matches_closed_child': True},
                 'restart_trace': {'entry': 'key', 'boot_types': ['2'], 'source': 'recovery',
                                   'bcb_command_empty': True, 'bcb_recovery_empty': True,
                                   'service_guest_s': 3, 'request_guest_s': 20}}
        self.assertTrue(valid(proof, 'fat32-ro'))
        self.assertFalse(valid(proof, 'blank'))
        self.assertFalse(valid(proof, 'fat32-cow'))
        usb['guest_s']['writable'] = usb['guest_s'].pop('protected')
        media = usb['media']
        media.update(mode='fat32-cow', read_only=False, replay_matches=True)
        self.assertFalse(valid(proof, 'fat32-cow'))
        usb['transport'].update(reads=4, read_bytes=5632, writes=1)
        media.update(read_regions=['mbr', 'bpb', 'fsinfo', 'root'], writes=1, state_history=[0, 1], final_equal=False)
        media['geometry']['dirty'] = True
        self.assertTrue(valid(proof, 'fat32-cow'))
        media.update(writes=2, state_history=[0, 1, 0], final_equal=True)
        media['geometry']['dirty'] = False
        usb['transport']['writes'] = 2
        self.assertTrue(valid(proof, 'fat32-cow'))
        for key, val in (('read_regions', ['mbr', 'bpb', 'fsinfo']), ('replay_matches', False),
                         ('writes', 1), ('state_history', [0]), ('seed_unchanged', False),
                         ('final_equal', False), ('geometry', {'root_entries': 1, 'dirty': False})):
            invalid = deepcopy(proof)
            invalid['usb']['media'][key] = val
            self.assertFalse(valid(invalid, 'fat32-cow'), key)
        for key, value in (('bounded', True), ('pause_complete', False), ('completions', 94)):
            invalid = deepcopy(proof)
            invalid['usb']['clock'][key] = value
            self.assertFalse(valid(invalid, 'fat32-cow'), key)
        del usb['guest_s']['sda1_only']
        self.assertFalse(valid(proof, 'fat32-cow'))

    def test_interruption_is_in_live_content_not_the_zero_tail(self):
        sector = bytes(512)
        content = b'a' * 512 + sector + b'b' * 512 + sector * 12
        self.assertEqual(1024, self.lab.interrupted_at(content))
        for invalid in (b'', sector * 4, b'a' * 512 + sector, content[:-1]):
            with self.assertRaises(self.lab.TrialError):
                self.lab.interrupted_at(invalid)

    def test_comparison_failure_is_not_a_data_difference(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        left = SimpleNamespace(size=1024, path='left', qemu_img='unused')
        right = SimpleNamespace(size=1024, path='right')
        with patch.object(self.lab.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.lab.compare(left, right)
            run.return_value.returncode = 1
            with self.assertRaisesRegex(self.lab.TrialError, 'unexpected virtual contents'):
                self.lab.compare(left, right)
            self.lab.compare(left, right, equal=False)
            run.return_value.returncode = 2
            with self.assertRaisesRegex(self.lab.TrialError, 'comparison failed'):
                self.lab.compare(left, right, equal=False)
            right.size = 2048
            with self.assertRaisesRegex(self.lab.TrialError, 'virtual size'):
                self.lab.compare(left, right)

    def test_a_fresh_base_is_not_a_resumed_repair(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as scratch:
            first, middle, last = [Path(scratch) / name for name in ('base', 'interrupted', 'restored')]
            for path in (first, middle, last):
                path.touch()
            parent = SimpleNamespace(path=middle, exe=None, qemu_img=None, size=1024, partitions={})
            with patch.object(self.lab.chain, 'Disk') as create:
                image = create.return_value
                image.format = 'qcow2'
                image.size = 1024
                image.tool.return_value = json.dumps({'full-backing-filename': str(first)})
                with self.assertRaisesRegex(self.lab.TrialError, 'not a child'):
                    self.lab.inspect_layer(parent, last, parent)
                image.tool.return_value = json.dumps({'full-backing-filename': str(middle),
                                                      'backing-filename': str(middle)})
                self.assertIs(image, self.lab.inspect_layer(parent, last, parent))
                with self.assertRaisesRegex(self.lab.TrialError, 'unexpected backing'):
                    self.lab.inspect_layer(parent, last)

    def test_a_timeout_exit_wrong_stage_or_alarm_is_not_a_bootloader_refusal(self):
        check = self.lab.negative_evidence
        evidence = {'reached': {'SPL': 1}, 'in': 'SPL', 'pc': [0xEFE8], 'permanent': []}
        self.assertTrue(check('uboot', 'normal', evidence, ''))
        for delta in ({'pc': []}, {'pc': [0xEFE0]}, {'in': 'QEMU ended'}, {'permanent': ['alarm']},
                      {'reached': {}}, {'reached': {'SPL': 1, 'kernel': 20}}):
            self.assertFalse(check('uboot', 'normal', {**evidence, **delta}, ''))

    def test_damage_requires_the_expected_mode_and_specific_evidence(self):
        check = self.lab.negative_evidence
        gpt = {'reached': {'SPL': 1, 'SML': 2, 'U-Boot': 3}, 'in': 'U-Boot',
               'pc': [0x9F065408], 'permanent': []}
        message = 'enter boot mode 2\ninvalid vbmeta header'
        self.assertTrue(check('gpt', 'normal', gpt, message))
        self.assertFalse(check('gpt', 'normal', gpt, 'enter boot mode 2'))
        self.assertFalse(check('gpt', 'recovery', gpt, message))
        secure = {**gpt, 'in': 'TrustOS', 'pc': [0xFFFFFFFFE00352A0]}
        for area in ('dtbo', 'l_agdsp', 'boot'):
            self.assertTrue(check(area, 'normal', secure, 'enter boot mode 2'))
            self.assertFalse(check(area, 'normal', gpt, message))
            self.assertFalse(check(area, 'normal', {**secure, 'pc': [1]}, message))

    def test_guest_child_restored_bytes_must_be_exact(self):
        actual = self.lab.observed_target
        donor = b'\x81' + bytes(511) + b'\x52' + bytes(511)
        self.assertEqual('still zero', actual(bytes(1024), donor))
        self.assertEqual('changed, not V3', actual(donor[:512] + bytes(512), donor))
        self.assertEqual('matches V3', actual(donor, donor))
        with self.assertRaisesRegex(self.lab.TrialError, 'missing'):
            actual(donor[:-1], donor)
        with self.assertRaisesRegex(self.lab.TrialError, 'empty'):
            actual(bytes(1024), bytes(1024))

    def test_guest_child_not_parent_is_checked_after_clean_shutdown(self):
        from unittest.mock import Mock, patch

        run, parent, child = Mock(), Mock(), Mock()
        run.folder = Path('guest')
        run.process.poll.return_value = None
        run.process.wait.return_value = 0
        protected = ('prodnv', 'persist', 'qfdata', 'qfdata2', 'l_fixnv1', 'l_fixnv2',
                     'l_runtimenv1', 'l_runtimenv2')
        parent.partitions = {name: (i * 512, 512) for i, name in enumerate(protected)}
        parent.partitions['boot'] = (4096, 512)
        child.read.return_value = bytes(512)
        donor = bytes([19]) * 512
        with patch.object(self.lab, 'inspect_layer', return_value=child) as layer, \
                patch.object(self.lab, 'region_equal', side_effect=[True, False] + [True] * 6) as equal:
            result = self.lab.guest_effect(run, parent, Path('temp'), 'boot', donor)
            run.qmp.assert_called_once_with('quit')
            layer.assert_called_once_with(parent, run.folder / 'disk.qcow2', parent)
            child.read.assert_called_once_with(4096, 512, Path('temp'))
            parent.read.assert_not_called()
            self.assertEqual('still zero', result['target'])
            self.assertEqual(['persist'], result['protected_differences'])
            self.assertEqual(8, equal.call_count)
            for n, check in enumerate(equal.call_args_list):
                self.assertEqual((child, parent, n * 512, 512, Path('temp')), check.args)
            run.process.wait.return_value = 1
            with self.assertRaisesRegex(self.lab.TrialError, 'did not close'):
                self.lab.guest_effect(run, parent, Path('temp'), 'boot', donor)
            layer.assert_called_once()

    def test_region_comparison_errors_cannot_clear_protected_data(self):
        from unittest.mock import Mock

        child, parent = Mock(size=8192), Mock(size=8192)
        for left, right, expected in ((b'abc', b'abc', True), (b'abc', b'abb', False)):
            child.read.return_value = left
            parent.read.return_value = right
            self.assertIs(self.lab.region_equal(child, parent, 2048, 3, None), expected)
            parent.read.assert_called_with(2048, 3, None)
            child.read.assert_called_with(2048, 3, None)
        for left, right in ((b'', b''), (b'ab', b'ab'), (b'abc', b'ab'), (b'ab', b'abc')):
            child.read.return_value = left
            parent.read.return_value = right
            with self.assertRaisesRegex(self.lab.TrialError, 'short guest'):
                self.lab.region_equal(child, parent, 2048, 3, None)
        for offset, length in ((-1, 1), (8192, 1), (0, 0), (8191, 2)):
            with self.assertRaisesRegex(self.lab.TrialError, 'invalid comparison'):
                self.lab.region_equal(child, parent, offset, length, None)
        child.read.side_effect = OSError('read error')
        with self.assertRaisesRegex(OSError, 'read error'):
            self.lab.region_equal(child, parent, 2048, 3, None)

    def test_superblock_fields_do_not_hide_a_byte_in_a_data_block(self):
        original = bytearray(8192)
        original[1080:1082] = b'\x53\xef'
        changed = original.copy()
        for field in (0x2c, 0x30, 0x34, 0x3a):
            changed[1024 + field] ^= 1
        delta = self.lab.prodnv_delta(original, changed)
        self.assertEqual({'mount_time', 'write_time', 'mount_count', 'state'}, set(delta['fields']))
        self.assertTrue(delta['outside_superblock_equal'])
        self.assertEqual(delta['changed_bytes'], 4)
        changed[1024 + 0x68] ^= 1
        changed[4096 + 7] ^= 1
        delta = self.lab.prodnv_delta(original, changed)
        self.assertEqual(delta['fields']['other'], 2)
        self.assertEqual([0, 1], delta['blocks_4k'])
        self.assertFalse(delta['outside_superblock_equal'])

    def test_unrecognised_or_truncated_prodnv_is_not_classified_as_mount_activity(self):
        with self.assertRaisesRegex(self.lab.TrialError, 'unknown'):
            self.lab.prodnv_delta(bytes(4096), bytes(4096))
        with self.assertRaisesRegex(self.lab.TrialError, 'short'):
            self.lab.prodnv_delta(bytes(4096), bytes(4095))

    def test_kernel_requested_restart_needs_both_guest_and_pmic_evidence(self):
        check = self.lab.reset_evidence
        kernel = "reboot: Restarting system with command ''"
        hardware = 'sprd-adi: PMIC watchdog expired: guest reset 1, reboot mode 0x40'
        for console, log in (('', ''), (kernel, ''), ('', hardware)):
            self.assertFalse(check(console, log, [])['kernel_and_pmic'])
        data = check(kernel, hardware, ["init: Service 'recovery' exited", 'init: sys.powerctl'])
        self.assertTrue(data['kernel_and_pmic'])
        self.assertTrue(data['recovery_exit_seen'])
        self.assertTrue(data['power_control_seen'])
        self.assertFalse(data['kernel_panic'])
        self.assertTrue(check(kernel, hardware, ['Kernel panic'])['kernel_panic'])

    init_start = (2_000_000_000, "init: starting service 'recovery'...")
    request = (7_000_000_000, "init: qf.Received sys.powerctl='reboot,' from pid: 404 (/system/bin/recovery)")
    term = (7_100_000_000, "init: Sending signal 15 to service 'recovery' (pid 404) process group...")
    restart_line = "[    8.250000] c0 reboot: Restarting system with command ''\r\n"

    def requester(self, events, console=restart_line, *, ended=True, pmic=True, panic=False):
        reset = {'kernel_and_pmic': pmic, 'kernel_panic': panic}
        return self.lab.recovery_requester(events, console, reset, ended=ended)

    def test_normal_reboot_source_and_intervals_from_overlapping_samples(self):
        body = [self.init_start, self.request, self.term]
        result = self.requester(body + body)
        self.assertEqual('recovery', result['source'])
        self.assertEqual(5.0, result['service_to_request_guest_s'])
        self.assertEqual(1.25, result['request_to_restart_guest_s'])
        self.assertTrue(result['term_after_request'])
        self.assertNotIn('404', json.dumps(result))
        self.assertNotIn('/system/bin', json.dumps(result))
        self.assertNotIn('powerctl', json.dumps(result))

    def test_reboot_target_or_caller_cannot_be_inferred_from_powerctl(self):
        stamp, row = self.request
        for line in (row.replace('/system/bin/recovery', '/system/bin/init'),
                     row.replace('reboot,', 'reboot,recovery'), row.replace('reboot,', 'shutdown,'),
                     'init: sys.powerctl', row + ' unexpected', row.replace('qf.Received', 'message: Received')):
            proof = self.requester([self.init_start, (stamp, line), self.term])
            self.assertEqual('unresolved', proof['source'])

    def test_inconsistent_or_repeated_chain_is_unresolved(self):
        started = [self.init_start, self.request]
        for events in ([self.request], [self.init_start], started + [(1, self.init_start[1])],
                       [(9_000_000_000, self.init_start[1]), self.request],
                       started + [(6_000_000_000, self.term[1])],
                       started + [(6_000_000_000, "init: Service 'recovery' exited")],
                       started + [(7_500_000_000, self.request[1])]):
            self.assertEqual('unresolved', self.requester(events)['source'])
        for text in ('', self.restart_line * 2, self.restart_line.replace('8.25', '6.25'),
                     self.restart_line.replace("''", "'recovery'")):
            self.assertEqual('unresolved', self.requester(started, text)['source'])

    def test_power_control_needs_guest_reset_not_a_forced_stop_or_a_panic(self):
        for options in ({'pmic': False}, {'ended': False}, {'panic': True}):
            result = self.requester([self.init_start, self.request, self.term], **options)
            self.assertEqual('unresolved', result['source'])

    def test_another_pid_cannot_confirm_signal_order(self):
        signals = [(self.term[0], self.term[1].replace('404', '405'))]
        info = self.requester([self.init_start, self.request] + signals)
        self.assertFalse(info['term_after_request'])

    def test_recovery_qmp_close_requires_clean_exit_and_both_independent_reset_markers(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        done = self.lab.chain.Run.completed_guest_reset
        marker = 'sprd-adi: PMIC watchdog expired: guest reset 1, reboot mode 0x40'
        with tempfile.TemporaryDirectory() as tmp:
            guest = SimpleNamespace(folder=Path(tmp), process=Mock(), console=Mock())
            guest.process.wait.return_value = 0
            guest.console.return_value = self.restart_line
            log = guest.folder / 'qemu.log'
            log.write_text(marker)
            for error in (ConnectionResetError(), BrokenPipeError(), self.lab.chain.ChainError('QEMU ended')):
                self.assertTrue(done(guest, error))
            for bad in ('', marker + marker):
                log.write_text(bad)
                self.assertFalse(done(guest, ConnectionResetError()))
            log.write_text(marker)
            for text in ('', 'Kernel panic' + self.restart_line, self.restart_line * 2):
                guest.console.return_value = text
                self.assertFalse(done(guest, ConnectionResetError()))

    def test_unexpected_qmp_failure_is_not_a_reset(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        guest = SimpleNamespace(process=Mock())
        done = self.lab.chain.Run.completed_guest_reset
        for error in (OSError('short read'), self.lab.chain.ChainError('other QMP error')):
            self.assertFalse(done(guest, error))
        guest.process.wait.assert_not_called()
        guest.process.wait.return_value = 2
        self.assertFalse(done(guest, ConnectionResetError()))
        guest.process.wait.side_effect = subprocess.TimeoutExpired('QEMU', 5)
        self.assertFalse(done(guest, ConnectionResetError()))

    def test_rebuild_refuses_to_overwrite_an_existing_target(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)
            target = folder / 'rebuilt.qcow2'
            target.write_bytes(b'keep')
            with self.assertRaisesRegex(self.lab.TrialError, 'reused target'):
                self.lab.rebuild(None, {}, folder)
            self.assertEqual(b'keep', target.read_bytes())


class DigestRecordTests(unittest.TestCase):
    """The digests of the private firmware come from Local/firmware-digests.json, never from the sources."""

    def test_no_record_no_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / RECORD
            with self.assertRaisesRegex(RuntimeError, 'boot/Image cannot be checked: no digest'):
                known('boot/Image', folder)
            record.write_text('not JSON', encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'no digest'):
                known('boot/Image', folder)
            record.write_text(json.dumps({'boot/Image': 'ab' * 32, 'short': 'ab' * 31, 'upper': 'AB' * 32,
                                          'number': 7}), encoding='utf-8')
            self.assertEqual('ab' * 32, known('boot/Image', folder))
            with self.assertRaisesRegex(RuntimeError, 'mcu.bin cannot be checked: no digest'):
                known('mcu.bin', folder)
            for name in ('short', 'upper', 'number'):
                with self.assertRaisesRegex(RuntimeError, 'invalid digest'):
                    known(name, folder)

    @unittest.skipUnless((LOCAL / RECORD).is_file(), 'private digest record')
    def test_sources_hold_no_recorded_digest(self):
        """Neither whole nor cut to its first eight digits; the message names the file, not the value."""
        values = json.loads((LOCAL / RECORD).read_text(encoding='utf-8'))
        starts = {name: value[:8] for name, value in values.items() if not name.startswith('_')}
        self.assertTrue(starts)
        paths = sorted(DEV.glob('*.md'))
        for folder in ('Automotive', 'BSP', 'Documentation', 'Emulation', 'Kernel', 'MCU', 'Scripts', 'Testbench',
                       'Tests'):
            paths += sorted(p for p in (DEV / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
        for path in paths:
            content = path.read_text(encoding='utf-8', errors='replace').lower()
            found = [name for name, start in starts.items() if start in content]
            self.assertEqual([], found, path.relative_to(DEV))


def public_suite():
    """Explicit allowlist: no MCU, reference archives, browser, VM or downloaded tools."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for group in (ProtocolTests, ModelTests, StockToolTests, GraphicsToolTests, AdaptationToolTests,
                  Pi4GicV2SourceTests, BootChainTests, VirtualRestoreTests, StockOtaTests,
                  InterruptedOtaTests, RetainedUsbTests, Ext4ClockTests, ProdnvAuditTests, DigestRecordTests):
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
        'software': 'NEXT 0.3 / Python ' + sys.version.split()[0],
        'hardware': 'virtual, static or absent', 'kernel': 'none in test process',
        'mcu': 'Unicorn M0 + isolated behavioral model, profile named in tests',
        'limitations': 'No HAL, full Android, physical devices, bus timing or RF',
        'summary': dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                        skipped=len(result.skipped), elapsed_s=round(time.monotonic() - start, 3)),
        'hashes': {str(p.relative_to(DEV)): digest(p) for folder in (
            'Automotive', 'BSP', 'MCU', 'Testbench', 'Tests', 'Scripts', 'Emulation', 'Kernel')
            for p in sorted((DEV / folder).glob('*')) if p.is_file()},
    }
    tag = 'test/' + str(time.time_ns()) + '/'
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(tag + 'tests.log', log.getvalue())
        out.writestr(tag + 'results.json', json.dumps(report, indent=2))
    print(log.getvalue())
    print(tag, report['summary'])
    raise SystemExit(not result.wasSuccessful())
