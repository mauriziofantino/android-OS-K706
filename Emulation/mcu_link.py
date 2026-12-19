"""Raw byte relay between a guest UART and the ORIGINAL QF05 firmware (STOCK S10).

QEMU connects the guest's ttyS0 (SPRD UART0 of the k706 machine) to a loopback TCP endpoint served here.
Bytes from the guest are injected unchanged into the firmware's USART1 receive path; only bytes the
unmodified firmware itself transmitted (USART1 TDR) are sent back. Nothing is synthesised, filtered or
acknowledged on the firmware's behalf. Every byte is logged with the firmware instruction count.

This differs from MCU.runtime.FirmwareLink, the packet-scoped and allow-listed adapter of the control panel:
the original Android service decides what to send. Fidelity limits: the firmware runs in Unicorn on its own
time base (code visits), not synchronised with the QEMU guest clock; external MCU peripherals are the
existing models. A suspended or starved host only pauses the firmware (W-45): no byte is lost or reordered and
the firmware's own timing is unchanged; the guest clock, however, jumps when QEMU resumes. Diagnostic trace lists of the firmware machine are trimmed to bound memory; emulation
state is not touched.
"""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from MCU.runtime import FIXTURE, Machine  # noqa: E402

TRACE_LIMIT = 200000


class McuRelay(threading.Thread):
    def __init__(self, slice_visits=60000, boot_visits=3600000):
        super().__init__(daemon=True)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(1)
        self.server.settimeout(120)
        self.endpoint = 'tcp:127.0.0.1:%d' % self.server.getsockname()[1]
        self.slice_visits = slice_visits
        self.vm = Machine(FIXTURE, 31)
        self.vm.advance(boot_visits)
        if self.vm.end != 'budget' or not self.vm.main:
            raise RuntimeError('original firmware did not reach its main loop')
        self.log = []                 # [direction, firmware instruction, hex bytes]
        self.stopping = threading.Event()
        self.error = None
        self.connected = False
        self.trimmed = 0

    def run(self):
        link = None
        try:
            link, address = self.server.accept()
            if address[0] != '127.0.0.1':
                raise RuntimeError('loopback peers only')
            self.connected = True
            link.setblocking(False)
            link.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            uart = self.vm.uarts[0]
            cursor = len(uart.tx)
            while not self.stopping.is_set():
                try:
                    data = link.recv(4096)
                    if data == b'':
                        break
                    uart.inject(bytearray(data), self.vm.instructions)
                    self.log.append(['guest->mcu', self.vm.instructions, data.hex()])
                except (BlockingIOError, InterruptedError):
                    pass
                self.vm.advance(self.slice_visits)
                if self.vm.end != 'budget':
                    raise RuntimeError(f'firmware stopped: {self.vm.end} {self.vm.reason}')
                if len(uart.tx) > cursor:
                    out = bytes(uart.tx[cursor:])
                    cursor = len(uart.tx)
                    link.sendall(out)
                    self.log.append(['mcu->guest', self.vm.instructions, out.hex()])
                for trace in (self.vm.events, self.vm.irq_events):
                    if len(trace) > TRACE_LIMIT:
                        self.trimmed += len(trace) - 1000
                        del trace[:-1000]
                time.sleep(0.0005)
        except Exception as exc:
            self.error = repr(exc)
        finally:
            if link is not None:
                link.close()
            self.server.close()

    def stop(self):
        self.stopping.set()
        self.join(timeout=10)
        return self.summary()

    def summary(self):
        sent = sum(len(bytes.fromhex(h)) for d, _, h in self.log if d == 'guest->mcu')
        received = sum(len(bytes.fromhex(h)) for d, _, h in self.log if d == 'mcu->guest')
        return {'connected': self.connected, 'guest_to_mcu_bytes': sent, 'mcu_to_guest_bytes': received,
                'firmware_instructions': self.vm.instructions, 'firmware_end': self.vm.end,
                'unsupported_accesses': len(self.vm.unknown), 'trace_entries_trimmed': self.trimmed,
                'host_stalls': len(self.vm.host_stalls), 'host_stall_events': self.vm.host_stalls[:100],
                'error': self.error, 'log': self.log[:2000]}
