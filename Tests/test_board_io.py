"""Run with python -B -m unittest Tests.test_board_io; no physical hardware."""
import os
import socket
import unittest
from MCU.board_io import WireBus, Unsupported, TefBoot
from MCU.runtime import FirmwareLink, VirtualSerial, SERIAL, FIXTURE, FLASH, digest
from MCU.qf05 import known
from Automotive.qf import Decoder, command
from Emulation.mcu_link import McuRelay


class Bluetooth(unittest.TestCase):
    def test_h5_fragmented_and_hci_boundary(self):
        from Emulation.QEMU.pi4.uart2.h5 import Peer, encode
        peer = Peer()
        sync = bytes.fromhex('c0002f00d0017ec0')
        reply = b''.join(peer.feed(bytes([n])) for n in sync)
        self.assertEqual(bytes.fromhex('c0002f00d0027dc0') + sync, reply)
        self.assertEqual(b'', peer.feed(bytes.fromhex('c0002f00df017ec0')))
        self.assertEqual(1, peer.count['bad_header'])
        self.assertEqual(encode(b'\x03\xfc\x01'), peer.feed(encode(b'\x02\x7d')))
        peer.feed(encode(b'\x03\xfc\x14'))
        self.assertNotEqual('active', peer.state)
        peer.feed(encode(b'\x04\x7b\x01'))
        self.assertEqual('active', peer.state)
        self.assertEqual(b'', peer.feed(bytes.fromhex('c08031004e030c00c0')))
        self.assertEqual(0x0c03, peer.first_hci)


class Lines(unittest.TestCase):
    def setUp(self):
        self.bus = WireBus(TefBoot())
        self.bus.configured = True
        self.tick = 81000

    def line(self, clock, data):
        self.tick += 50
        self.bus.update(0x48000414, clock * 64 + data * 128, self.tick)
        return int(bool(self.bus.port & 128))

    def start(self):
        self.line(0, 1)
        self.line(1, 1)
        self.line(1, 0)
        self.line(0, 0)

    def stop(self):
        self.line(0, 0)
        self.line(1, 0)
        self.line(1, 1)

    def octet(self, value, ninth=1):
        data = 0
        for n in reversed(range(8)):
            bit = (value >> n) & 1
            self.line(0, bit)
            data = data * 2 + self.line(1, bit)
            self.line(0, bit)
        self.line(0, ninth)
        ack = self.line(1, ninth)
        self.line(0, ninth)
        return data, ack

    def test_status_and_stop(self):
        for repeat in (True, False):
            self.start()
            for n in [0xc8, 0x40, 0x80, 1]:
                self.assertEqual((n, 0), self.octet(n))
            if not repeat:
                self.stop()
            self.start()
            self.assertEqual((0xc9, 0), self.octet(0xc9))
            self.assertEqual((0, 0), self.octet(255, 0))
            self.assertEqual((0, 1), self.octet(255))
            self.stop()
            self.assertFalse(self.bus.active)
            self.assertEqual(0xc0, self.bus.port)

    def test_missing_device_and_unknown_data(self):
        self.start()
        self.assertEqual((0x80, 1), self.octet(0x80))
        self.stop()
        self.start()
        self.assertEqual((0xc8, 0), self.octet(0xc8))
        with self.assertRaises(Unsupported):
            self.octet(0x1b)

    def test_dsp_select_increment_readback(self):
        from MCU.board_io import Bu32107
        self.bus.dsp = Bu32107()
        for payload in ('800900584000', '80d0000900'):
            self.start()
            for byte in bytes.fromhex(payload):
                self.assertEqual((byte, 0), self.octet(byte))
            self.stop()
        self.start()
        self.assertEqual((0x81, 0), self.octet(0x81))
        self.assertEqual((0x58, 0), self.octet(255, 0))
        self.assertEqual((0x40, 1), self.octet(255, 1))
        self.stop()
        self.assertEqual({'FL': -12, 'FR': 0, 'RL': 'mute'}, self.bus.dsp.status()['levels'])
        with self.assertRaises(Unsupported):
            self.bus.dsp.read(3)

    def test_power_and_setup(self):
        device = self.bus.device
        device.power(None)
        self.assertFalse(device.select(0x64, False, 9999999))
        device.power(0)
        self.assertFalse(device.select(0x64, False, 79999))
        self.assertTrue(device.select(0x64, False, 80000))
        for n in (0x40, 0x80, 1):
            device.write(n, 81000)
        with self.assertRaises(Unsupported):
            device.select(0x64, True, 81799)

    def test_stream_overrun(self):
        uart = VirtualSerial(SERIAL[0])
        uart.cr[0] = 5
        uart.pclk = 12000000
        uart.brr = 104
        uart.inject(b'ab', 0, stream=True)
        uart.inject(b'c', 1, stream=True)
        uart.update(3 * uart.spacing())
        self.assertEqual((97, 2, True), (uart.rx, uart.lost, uart.overrun))


@unittest.skipUnless(os.environ.get('K706_QF05_V08'), 'private carOS V08 required')
class FirmwareV08(unittest.TestCase):
    def test_commands_reset_and_adc(self):
        link = FirmwareLink(profile='caros')
        vm = link.vm
        self.assertEqual(known('caros/mcu-v08.22.bin'), digest(bytes(vm.uc.mem_read(FLASH, len(vm.data)))))
        self.assertEqual(4683330, vm.timeline['main'])
        self.assertEqual(20, vm.saved_bytes)
        self.assertEqual(['0x22', '0x22'], [v['byte'] for v in vm.wires.transfers])
        with self.assertRaises(ValueError):
            vm.set_inputs(pin=['B', 6, False])
        for op, value, response in [('boot_complete', None, '021000'), ('volume', 15, '02830f'),
                                    ('mute', True, '028201'), ('sleep', None, '021001'),
                                    ('wake', None, '021002')]:
            link.write(command(op, value).encode())
            link.advance(330000)
            bodies = [frame.body for frame in Decoder('rx').push(link.read(4096))]
            self.assertIn(bytes.fromhex(response), bodies)
            if op == 'boot_complete':
                self.assertIn(b'\x01\x25QF05.V08.22.KMP00022.001121', bodies)
        self.assertFalse(vm.uarts[0].lost or vm.unknown or vm.reason)
        self.assertTrue(all(row[3] == 27 for row in vm.uarts[0].tx_writes))
        samples = [22, 44, 66, 88, 110, 132, 154]
        vm.set_inputs(samples=samples)
        self.assertEqual(list(FIXTURE), vm.report()['adc']['data'])
        link.advance(32000)
        self.assertEqual(samples, vm.report()['adc']['data'])
        link.reset(retain=True)
        self.assertEqual(vm.board_state()['nvm_digest'], link.vm.board_state()['nvm_digest'])
        self.assertEqual(0, link.vm.saved_bytes)
        link.fault = 'corrupt'
        link.write(command('boot_complete').encode())
        link.advance(330000)
        self.assertEqual(b'', link.read(4096))

    def test_pa0(self):
        vm = FirmwareLink(profile='caros').vm
        vm.send_fixture('boot_complete')
        vm.advance(330000)
        vm.set_inputs(pin=['A', 0, False])
        for _ in range(8):
            vm.advance(1000000)
            self.assertEqual(('budget', None, []), (vm.end, vm.reason, vm.unknown))
        attempts = [(v['byte'], v['ninth']) for v in vm.wires.transfers if v['type'] == 'address']
        self.assertEqual([('0x80', 1)] * 5, attempts)
        self.assertEqual(2, sum(row[1] == 'calibration completed' for row in vm.adc.events))
        self.assertFalse(vm.odr[2] & 0x8000)
        self.assertEqual(1, vm.timers[0x40012c00].reg[0])

    def test_dsp_from_firmware(self):
        from MCU.board_io import Bu32107
        vm = FirmwareLink(profile='caros').vm
        vm.wires.dsp = Bu32107()
        vm.send_fixture('boot_complete')
        vm.advance(330000)
        vm.set_inputs(pin=['A', 0, False])
        vm.advance(4000000)
        self.assertEqual('budget', vm.end)
        status = vm.board_state()['dsp']
        self.assertEqual(6, status['writes'])
        self.assertEqual('0900585858585858', status['transactions'][0][1])
        self.assertEqual([-12] * 6, list(status['levels'].values()))

    def test_fragmented_relay(self):
        relay = McuRelay(profile='caros', slice_visits=4096)
        relay.start()
        request = command('boot_complete').encode()
        decoder = Decoder('rx')
        bodies = []
        try:
            with socket.create_connection(('127.0.0.1', relay.server.getsockname()[1]), timeout=10) as conn:
                for byte in request:
                    conn.sendall(bytes([byte]))
                while len(bodies) < 4:
                    chunk = conn.recv(4096)
                    self.assertTrue(chunk)
                    bodies.extend(f.body for f in decoder.push(chunk))
        finally:
            result = relay.stop()
        self.assertIn(b'\x01\x25QF05.V08.22.KMP00022.001121', bodies)
        self.assertEqual((None, 0, 0), (result['error'], result['overruns'], result['unsupported_accesses']))
