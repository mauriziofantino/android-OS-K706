"""Public synthetic regression tests for the isolated carOS profile. No firmware, display or VM needed."""
import hashlib
from pathlib import Path
import socket
import struct
import time
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Emulation import caros, caros_build as build, stock  # noqa: E402
from Emulation.graphics import lpmeta as lp  # noqa: E402


def synthetic_super():
    head = bytearray(1 << 20)
    geometry = bytearray(struct.pack('<II32sIII', lp.GEOMETRY_MAGIC, 52, bytes(32), 65536, 2, 4096))
    geometry[8:40] = hashlib.sha256(geometry).digest()
    for start in (4096, 8192):
        head[start:start + len(geometry)] = geometry
    names = ('product', 'vendor', 'system')
    meta = {
        'header_size': 128,
        'partitions': [dict(name=n, attributes=1, group=0, first_extent=i, num_extents=1)
                       for i, n in enumerate(names)],
        'extents': [dict(target_type=0, target_data=2048 * (i + 1), num_sectors=8, target_source=0)
                    for i in range(3)],
        'groups': [dict(name='test', flags=0, maximum_size=4299161600)],
        'block_devices': [dict(first_logical_sector=2048, alignment=512, alignment_offset=0,
                               size=4299161600, name='super', flags=0)],
    }
    blob = lp.serialize(meta, 65536)
    for start in lp.slot_offsets(lp.read_geometry(head)):
        head[start:start + len(blob)] = blob
    return bytes(head)


class Layout(unittest.TestCase):
    def test_strict_full_transfer(self):
        head = ['4', '8', '0', '0']
        rows = head + ['new 4,0,1,2,5', 'zero 2,1,2', 'erase 2,5,8']
        self.assertEqual(list(build.block_ranges(rows, 8)),
                         [('new', 0, 1), ('new', 2, 5), ('zero', 1, 2), ('erase', 5, 8)])
        for bad in (['new 2,0,9'], ['move 2,0,8'], ['new 2,0,7'], ['new 4,0,8'],
                    ['new 2,0,8', 'zero 2,1,7'], ['new 2,-1,8'], ['new 2,0,0']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(build.block_ranges(head + bad, 8))

    def test_super_all_metadata_slots(self):
        original = synthetic_super()
        image, offsets = build.super_layout(original)
        slots = lp.slot_offsets(lp.read_geometry(image))
        self.assertEqual(4, len(slots))
        ref = lp.parse(image, slots[0])
        self.assertTrue(all(lp.parse(image, i) == ref for i in slots))
        self.assertEqual(set(offsets), set(build.IMAGES))
        for name, offset in offsets.items():
            length = build.VENDOR_SIZE if name == 'vendor' else build.IMAGES[name][0]
            self.assertEqual([(offset // 512, length // 512)], lp.partition_extents(ref, name))
            self.assertEqual(0, offset % build.MIB)
            self.assertLessEqual(offset + length, 4299161600)
        self.assertEqual(original[:slots[0]], image[:slots[0]])
        self.assertEqual(8, lp.partition_sectors(lp.parse(original, slots[0]), 'system'))

    def test_measured_metadata_order(self):
        entries = []
        for name in (b'boot', b'vbmeta_system'):
            body = struct.pack('>III', 1, len(name), 0) + bytes(64) + name
            body += bytes(-len(body) % 8)
            entries.append(struct.pack('>QQ', 4, len(body)) + body)
        header = bytearray(256)
        table = b''.join(entries)
        struct.pack_into('>QQ', header, 96, 0, len(table))
        self.assertEqual(['boot', 'vbmeta_system'], caros.chain_names(header + table))
        with self.assertRaises(ValueError):
            caros.chain_names(header + table[:-1])

    def test_roots_and_driver_pair(self):
        self.assertEqual(build.STORE, caros.USER.parent)
        self.assertNotIn(build.BLANK, (caros.USER, build.BASE, build.HARDWARE))
        self.assertEqual(3, len({caros.USER, build.BASE, build.HARDWARE}))
        lib32 = {name.removeprefix('/lib/') for name in build.DRIVERS if name.startswith('/lib/')}
        lib64 = {name.removeprefix('/lib64/') for name in build.DRIVERS if name.startswith('/lib64/')}
        self.assertEqual(lib32, lib64)
        self.assertGreaterEqual(len(lib32), 3)
        self.assertTrue(all(len(sha) == 64 for sha in build.DRIVERS.values()))

    def test_refuse_other_disk(self):
        with patch.object(build.emmc, 'qemu_img') as qemu:
            with self.assertRaises(ValueError):
                build.make_layer(build.BLANK, build.BASE)
            qemu.assert_not_called()


class Runtime(unittest.TestCase):
    def setUp(self):
        self.monitor = caros.Monitor()
        self.addCleanup(self.monitor.listener.close)

    def test_boot_ready_and_relaunch(self):
        monitor = self.monitor
        monitor.observe(b'console:/ # echo CAROS_HEALTH 1 B1 S88 D69')
        self.assertFalse(monitor.health['android'])
        monitor.observe(b'CAROS_HEALTH 0 B S99 D100\r')
        self.assertFalse(monitor.health['android'])
        monitor.observe(b'CAROS_HEALTH 1 B1 S99 D100\r')
        self.assertTrue(monitor.health['android'])
        self.assertTrue(monitor.health['id8_seen'])
        monitor.observe(b'CAROS_HEALTH 0 B1 S D100')
        self.assertFalse(monitor.health['android'])
        monitor.observe(b'CAROS_HEALTH 0 B1 S101 D100')
        self.assertEqual(1, monitor.health['restarts'])
        self.assertFalse(monitor.health['id8_seen'])

    def test_methods_match_firmware_events(self):
        self.monitor.observe(b'[    1.333] input: QEMU QEMU USB Tablet as /devices/test')
        self.monitor.observe(b'[    5.111] init: [libfs_avb] Returning avb_handle with status: Success')
        self.assertTrue(self.monitor.health['hid'] and self.monitor.health['avb'])

    def test_fixed_console_probe_and_shutdown(self):
        tap = self.monitor
        tap.start()
        self.addCleanup(tap.join, 3)
        self.addCleanup(tap.finish.set)
        with socket.create_connection(tap.listener.getsockname(), timeout=6.0) as peer:
            peer.sendall(b'console:/ # ')
            with peer.makefile('rb') as incoming:
                self.assertEqual(b'\n', incoming.readline())
                self.assertIn(b'getprop sys.boot_completed', incoming.readline())
                peer.sendall(b'\nCAROS_HEALTH 1 B1 S101 D150\r\n')
                deadline = time.monotonic() + 3
                while not tap.health['android'] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(tap.health['id8_seen'])
                tap.stop_requested.set()
                self.assertEqual(b'\n', incoming.readline())
                self.assertEqual(b'sync; reboot -p\n', incoming.readline())

    def test_guest_isolation(self):
        with patch.object(stock, 'K706_QEMU'):
            argv = [str(i) for i in caros.qemu_args(SimpleNamespace(endpoint='mcu'), self.monitor)]
        self.assertIn(str(build.OUTPUT), argv)
        self.assertEqual('none', argv[argv.index('-nic') + 1])
        self.assertEqual('127.0.0.1:0', argv[argv.index('-vnc') + 1])
        self.assertIn('usb-tablet,port=1', argv)
        self.assertIn('usb-kbd,port=2', argv)
        self.assertFalse(any('touch-bridge=on' in s for s in argv))
        self.assertEqual(1, argv.count('-drive'))
        self.assertTrue(argv[argv.index('-drive') + 1].endswith('file=' + str(caros.USER)))
        self.assertNotIn('-loadvm', argv)
        self.assertNotIn('-incoming', argv)
        self.assertIn('-S', argv)
        self.assertIn('4-7', argv)


if __name__ == '__main__':
    unittest.main()
