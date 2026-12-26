"""End-to-end UART0 test with diskless K706 TCG and real V08 on the host."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from Automotive.qf import command, Decoder
from Testbench.vehicle import McuRelay, Vehicle, dashboard, arguments


def guest_rom():
    # AArch64 EL3 test ROM: send one AP boot request on SPRD UART0, then
    # mirror every received byte to UART1 for independent guest-side checks.
    code = [0xd2ae0000, 0xd2ae0201]  # x0=0x70000000, x1=0x70100000
    for byte in command('boot_complete').encode():
        code.extend([0x52800002 | (byte << 5), 0xb9000002])
    code.extend([0xb9400c02, 0x12001c42, 0x34ffffc2, 0xb9400402, 0xb9000022, 0x17fffffb])
    return struct.pack('<%dI' % len(code), *code).ljust(4096, b'\0')


class VehicleTest(unittest.TestCase):
    def test_invalid_requests(self):
        car = Vehicle('test')
        with self.assertRaises(ValueError):
            car.request({'line': 'serial', 'raw': 'test'})
        with self.assertRaises(RuntimeError):
            car.request(dict(session=car.session, revision=0, line='acc', on=True))
        with self.assertRaises(ValueError):
            arguments(['other'], 'tcp:127.0.0.1:1234')

    @unittest.skipUnless(os.getenv('K706_QF05_V08') and os.getenv('K706_TEST_QEMU'), 'local files required')
    def test_uart(self):
        car = Vehicle('K706 · test senza Android')
        with dashboard(car, 0) as http, tempfile.TemporaryDirectory(dir='Local/tmp') as tmp:
            url = f'http://127.0.0.1:{http.server_port}'
            threading.Thread(target=http.serve_forever, daemon=True).start()
            def state():
                with urlopen(url + '/state', timeout=5) as response:
                    return json.load(response)
            def wait(predicate):
                end = time.monotonic() + 85
                while time.monotonic() < end:
                    s = state()
                    if predicate(s):
                        return s
                    if s['status'] in ('fault', 'closed'):
                        self.fail(str(s))
                    time.sleep(.15)
                self.fail(str(state()))
            def switch(key, active=True):
                s = wait(lambda r: r['status']=='online' and not r['pending'])
                body = dict(session=s['session'], revision=s['revision'], line=key, on=active)
                req = Request(url + '/line',json.dumps(body).encode(),{'Content-Type':'application/json'})
                with urlopen(req, timeout=4) as response:
                    self.assertEqual(response.status, 202)
                with self.assertRaises(HTTPError) as conflict:
                    urlopen(req, timeout=4)
                self.assertEqual(409, conflict.exception.code)
                def confirmed(r):
                    item = r['lines'][key]
                    return item['on']==active and item['fresh'] and item['raw']==item['expected']
                s = wait(confirmed)
                print(key, active, s['lines'][key], s['visits'], flush=True)
            folder = Path(tmp)
            (folder / 'probe.bin').write_bytes(guest_rom())
            relay = McuRelay(profile='caros', vehicle=car)
            relay.start()
            cmd = [os.environ['K706_TEST_QEMU'],'-machine','k706','-cpu','cortex-a55',
                   '-accel','tcg','-smp','1','-m','256','-nodefaults','-display','none','-nic','none',
                   '-bios','probe.bin','-serial',relay.endpoint,'-serial','file:received.bin','-serial','null']
            with subprocess.Popen(cmd, cwd=folder) as child:
                try:
                    wait(lambda s:s.get('rx')==9 and s.get('frames',0)>=4)
                    for line in ('acc','lights','brake','reverse'):
                        switch(line)
                    switch('reverse',False)
                    self.assertEqual(state()['lost'],0)
                    time.sleep(.3)
                finally:
                    child.terminate()  # only this disposable diskless probe
                    child.wait(timeout=5)
                    relay.join(timeout=5)
                    http.shutdown()
            self.assertFalse(relay.is_alive())
            self.assertIn(car.snapshot()['status'], ('closed','fault'))
            wire = (folder/'received.bin').read_bytes()
            frames = Decoder('rx').push(wire)
            bodies = [f.body.hex() for f in frames]
            print('Guest UART0:',len(wire),bodies,flush=True)
            self.assertTrue(wire)
            self.assertEqual(wire, bytes(relay.vm.uarts[0].tx[:len(wire)]))
            self.assertTrue({'021000','012400','012200','012300','012801','012800'} <= set(bodies))
