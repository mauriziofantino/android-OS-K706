"""CM3588 boot viewer regressions: console milestones, replay pacing and the RFB client.

The RFB client is exercised against a scripted loopback server; no display, QEMU or Tk is needed.
Run: python Tests/cm3588_viewer.py
"""
from __future__ import annotations

from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Scripts import cm3588_viewer as viewer  # noqa: E402

CONSOLE = (
    '[    0.000000] Booting Linux on physical CPU 0x0000000000 [0x412fd050]\n'
    '[    0.000000] psci: PSCIv1.1 detected in firmware.\n'
    '[    0.031250] SMP: Total of 4 processors activated.\n'
    '[    2.500000] init: init first stage started!\n'
    '\x1b[0mconsole:/ $ echo K3_BOOT $(getprop sys.boot_completed)\r\n'
    'K3_BOOT 1\r\n'
    "[    3.000000] init: starting service 'zygote_secondary'...\n"
    '[    3.100000] Unable to handle kernel paging request at virtual address 0000000000000000\n'
    '[    3.2000'
)


class BootLogTest(unittest.TestCase):
    def test_milestones_errors_and_partial_line(self):
        log = viewer.BootLog()
        lines = log.feed(CONSOLE[:61]) + log.feed(CONSOLE[61:])
        self.assertEqual(8, len(lines))
        self.assertEqual('[    3.2000', log.partial)
        self.assertEqual((0.0, False), log.reached['Kernel Linux'][:2])
        self.assertEqual((0.03125, False), log.reached['Tutti i vCPU (SMP)'][:2])
        self.assertEqual((2.5, False), log.reached['init, prima fase'][:2])
        # The echoed command is not the answer; the answer has no stamp and takes the last one.
        self.assertEqual((2.5, True, 6), log.reached['sys.boot_completed'])
        self.assertNotIn('zygote', log.reached)            # zygote_secondary is another service
        self.assertEqual(1, len(log.errors))
        self.assertEqual('console:/ $ echo K3_BOOT $(getprop sys.boot_completed)', lines[4])
        self.assertEqual('error', log.kind(lines[7]))
        self.assertEqual('probe', log.kind('K3_PIDS 1 2 3'))

    def test_milestone_patterns_follow_the_phase_checks(self):
        source = (ROOT / 'Scripts/cm3588.py').read_text(encoding='utf-8')
        for needle in ('Booting Linux on physical CPU', 'psci: PSCIv', 'init first stage started',
                       "Switching root to '/system'", 'init second stage started', 'bound 20300000.dpu',
                       '^K3_BOOT 1$'):
            self.assertIn(needle, source)
        self.assertEqual(viewer.ERROR.pattern.split('|')[0], 'Kernel panic')

    def test_run_names(self):
        self.assertEqual((1766330000123456789, 'p1'),
                         viewer.run_info(Path('kvm3-1766330000123456789-p1.console.log')))
        self.assertEqual((None, None), viewer.run_info(Path('a10emu-1.console.log')))
        self.assertEqual('1 min 05.5 s', viewer.guest_time(65.5))
        self.assertEqual('01:05', viewer.wall_time(65.9))


class RotationTest(unittest.TestCase):
    def test_portrait_panel_is_shown_like_the_radio(self):
        self.assertEqual(90, viewer.view_rotation('auto', 720, 1280))
        self.assertEqual(0, viewer.view_rotation('auto', 1280, 720))     # console-rotation=90 already
        self.assertEqual(0, viewer.view_rotation(0, 720, 1280))
        # Shown image 1280x720 (panel turned counter-clockwise): its top-left corner is the panel's
        # top-right pixel and its bottom-left corner the panel's top-left one.
        self.assertEqual((719, 0), viewer.to_panel(90, 720, 1280, 0, 0))
        self.assertEqual((0, 0), viewer.to_panel(90, 720, 1280, 0, 719))
        self.assertEqual((0, 1279), viewer.to_panel(90, 720, 1280, 1279, 719))
        self.assertEqual((10, 20), viewer.to_panel(0, 720, 1280, 10.7, 20.2))
        self.assertEqual((719, 1279), viewer.to_panel(0, 720, 1280, 5000, 5000))

    def test_rotation_matches_pillow(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow not installed')
        panel = Image.new('RGB', (4, 6))
        panel.putpixel((3, 0), (255, 0, 0))                              # panel top-right
        shown = panel.transpose(getattr(Image, 'Transpose', Image).ROTATE_90)
        self.assertEqual((6, 4), shown.size)
        self.assertEqual((255, 0, 0), shown.getpixel((0, 0)))
        self.assertEqual((3, 0), viewer.to_panel(90, 4, 6, 0, 0))


class FollowerReplayTest(unittest.TestCase):
    def test_follows_newest_run_and_growth(self):
        with tempfile.TemporaryDirectory() as folder:
            runs = Path(folder)
            older = runs / 'kvm3-100-p1.console.log'
            older.write_bytes(b'[    0.000000] Booting Linux on physical CPU 0x0\n')
            follower = viewer.Follower(runs)
            switched, lines = follower.poll()
            self.assertTrue(switched)
            self.assertEqual(1, len(lines))
            newer = runs / 'kvm3-200-p2.console.log'
            newer.write_bytes('[    0.000000] psci: PSCIv1.1 \u00e8'.encode()[:-1])   # split UTF-8 sequence
            switched, lines = follower.poll()
            self.assertTrue(switched)
            self.assertEqual([], lines)
            with newer.open('ab') as handle:
                handle.write('\u00e8'.encode()[-1:] + b'\n')
            switched, lines = follower.poll()
            self.assertFalse(switched)
            self.assertEqual(['[    0.000000] psci: PSCIv1.1 \u00e8'], lines)
            self.assertIn('PSCI', follower.log.reached)

    def test_replay_keeps_guest_time(self):
        now = [10.0]
        lines = ['[    1.000000] Booting Linux on physical CPU 0x0', 'no stamp',
                 '[    3.000000] psci: PSCIv1.1', '[    9.000000] init: init first stage started!']
        replay = viewer.Replay(lines, speed=2.0, clock=lambda: now[0])
        self.assertEqual(lines[:2], replay.poll())
        now[0] += 1.0                       # two guest seconds at x2
        self.assertEqual(lines[2:3], replay.poll())
        self.assertFalse(replay.done)
        now[0] += 3.0
        self.assertEqual(lines[3:], replay.poll())
        self.assertTrue(replay.done)
        self.assertEqual(9.0, replay.log.reached['init, prima fase'][0])


class ScriptedServer(threading.Thread):
    """One RFB 3.8 session: records what the client sends, answers with fixed updates in lock step."""

    def __init__(self):
        super().__init__(daemon=True)
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        self.received = {}
        self.error = None
        self.ready_second = threading.Event()
        self.go_second = threading.Event()
        self.ready_third = threading.Event()
        self.pointer_seen = threading.Event()

    def read(self, link, count):
        data = b''
        while len(data) < count:
            chunk = link.recv(count - len(data))
            if not chunk:
                raise ConnectionError('client closed')
            data += chunk
        return data

    def run(self):
        try:
            link, _ = self.listener.accept()
            with link:
                link.sendall(b'RFB 003.008\n')
                self.received['version'] = self.read(link, 12)
                link.sendall(b'\x01\x01')
                self.received['security'] = self.read(link, 1)
                link.sendall(struct.pack('>I', 0))
                self.received['shared'] = self.read(link, 1)
                name = b'QEMU (k706)'
                link.sendall(struct.pack('>HH', 4, 2) + bytes(16) + struct.pack('>I', len(name)) + name)
                self.received['pixel_format'] = self.read(link, 20)
                self.received['encodings'] = self.read(link, 4 + 4 * 3)
                self.received['first_request'] = self.read(link, 10)
                pixels = bytes(range(32))                           # 4x2 BGRX, every byte distinct
                link.sendall(struct.pack('>BxH', 0, 2) +
                             struct.pack('>HHHHi', 0, 0, 4, 2, 0) + pixels +
                             struct.pack('>HHHHi', 2, 1, 2, 1, 1) + struct.pack('>HH', 0, 0))
                self.received['second_request'] = self.read(link, 10)
                self.ready_second.set()
                self.go_second.wait(10)
                link.sendall(struct.pack('>BxH', 0, 2) + struct.pack('>HHHHi', 0, 0, 2, 2, -223) +
                             struct.pack('>HHHHi', 1, 1, 1, 1, 0) + b'\x0a\x0b\x0c\x00')
                self.received['third_request'] = self.read(link, 10)
                self.ready_third.set()
                self.received['pointer'] = self.read(link, 6)
                self.pointer_seen.set()
                self.read(link, 1)                                  # until the client goes away
        except Exception as error:  # noqa: BLE001 - reported by the test
            self.error = error
        finally:
            for event in (self.ready_second, self.ready_third, self.pointer_seen):
                event.set()
            self.listener.close()


class VncClientTest(unittest.TestCase):
    def test_handshake_updates_resize_and_pointer(self):
        server = ScriptedServer()
        server.start()
        client = viewer.VncClient('127.0.0.1', server.port, retry=30, pace=0)
        client.start()
        try:
            self.assertTrue(server.ready_second.wait(10))
            self.assertIsNone(server.error)
            width, height, data, version = client.snapshot()
            self.assertEqual((4, 2, 1), (width, height, version))
            expected = bytearray(range(32))
            expected[24:32] = bytes(range(0, 8))                    # CopyRect (0,0) 2x1 -> (2,1)
            self.assertEqual(bytes(expected), data)
            server.go_second.set()
            self.assertTrue(server.ready_third.wait(10))
            self.assertIsNone(server.error)
            width, height, data, version = client.snapshot()
            self.assertEqual((2, 2, 2), (width, height, version))
            self.assertEqual(bytes(12) + b'\x0a\x0b\x0c\x00', data)
            self.assertTrue(client.pointer(1, 1, 1))
            self.assertTrue(server.pointer_seen.wait(10))
            self.assertIsNone(server.error)
        finally:
            client.stop()
            client.join(5)
        received = server.received
        self.assertEqual(b'RFB 003.008\n', received['version'])
        self.assertEqual(b'\x01', received['security'])
        self.assertEqual(b'\x01', received['shared'])
        self.assertEqual(struct.pack('>B3xBBBBHHHBBB3x', 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0),
                         received['pixel_format'])
        self.assertEqual(struct.pack('>BxHiii', 2, 3, 0, 1, -223), received['encodings'])
        self.assertEqual(struct.pack('>BBHHHH', 3, 0, 0, 0, 4, 2), received['first_request'])
        self.assertEqual(struct.pack('>BBHHHH', 3, 1, 0, 0, 4, 2), received['second_request'])
        # After DesktopSize the next request asks again for the whole, resized frame.
        self.assertEqual(struct.pack('>BBHHHH', 3, 0, 0, 0, 2, 2), received['third_request'])
        self.assertEqual(struct.pack('>BBHH', 5, 1, 1, 1), received['pointer'])

    def test_refused_connection_is_reported(self):
        probe = socket.create_server(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        client = viewer.VncClient('127.0.0.1', port, retry=30)
        client.start()
        try:
            for _ in range(100):
                if 'nessun server' in client.state:
                    break
                threading.Event().wait(0.05)
            self.assertIn('nessun server VNC', client.state)
            self.assertIsNone(client.snapshot())
        finally:
            client.stop()

    def test_frame_of_a_stopped_vm_is_not_kept(self):
        listener = socket.create_server(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        sent = threading.Event()
        close = threading.Event()

        def serve():
            link, _ = listener.accept()
            with link:
                link.sendall(b'RFB 003.008\n')
                link.recv(12)
                link.sendall(b'\x01\x01')
                link.recv(1)
                link.sendall(struct.pack('>I', 0))
                link.recv(1)
                link.sendall(struct.pack('>HH', 2, 1) + bytes(16) + struct.pack('>I', 0))
                received = b''
                while len(received) < 20 + 16 + 10:                  # pixel format, encodings, first request
                    received += link.recv(64)
                link.sendall(struct.pack('>BxH', 0, 1) + struct.pack('>HHHHi', 0, 0, 2, 1, 0) + bytes(range(8)))
                sent.set()
                close.wait(10)                                      # then QEMU exits: the connection closes
            listener.close()

        threading.Thread(target=serve, daemon=True).start()
        client = viewer.VncClient('127.0.0.1', port, retry=30, pace=0)
        client.start()
        try:
            self.assertTrue(sent.wait(10))
            for _ in range(100):
                if client.snapshot():
                    break
                threading.Event().wait(0.05)
            self.assertEqual((2, 1), client.snapshot()[:2])
            close.set()
            for _ in range(100):
                if not client.connected:
                    break
                threading.Event().wait(0.05)
            self.assertFalse(client.connected)
            self.assertIsNone(client.snapshot())                    # nothing of the old session stays shown
        finally:
            client.stop()


class LaunchTest(unittest.TestCase):
    def test_interpreter_with_tk_and_pillow_is_chosen(self):
        class Done:
            def __init__(self, code, out):
                self.returncode, self.stdout = code, out

        answers = {'/conda/python3': Done(1, ''), '/usr/bin/python3': Done(0, '2\n'), '/other/python3': Done(0, '1\n')}
        with tempfile.TemporaryDirectory() as folder:
            pythons = []
            for name in answers:
                path = Path(folder) / name.strip('/').replace('/', '_')
                path.write_text('')
                pythons.append(str(path))
            probes = dict(zip(pythons, answers.values()))
            # conda python3 without Pillow is skipped; the one that also has gi wins over Tk and Pillow alone
            self.assertEqual(pythons[1], viewer.viewer_python(pythons, probe=probes.get))
            self.assertEqual(pythons[2], viewer.viewer_python([pythons[0], pythons[2]], probe=probes.get))
            self.assertEqual(sys.executable, viewer.viewer_python([pythons[0]], probe=probes.get))
            self.assertEqual(sys.executable, viewer.viewer_python([str(Path(folder) / 'absent')], probe=probes.get))

    def test_screen_only_option(self):
        self.assertTrue(viewer.cli(['--launch', '--screen-only']).screen_only)
        self.assertFalse(viewer.cli([]).screen_only)


if __name__ == '__main__':
    unittest.main(verbosity=2)
