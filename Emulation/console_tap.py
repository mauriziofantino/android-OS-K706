"""Loopback tap on the k706 console UART (ttyS1) for the STOCK runs (K706 NEXT).

QEMU connects the SPRD UART1 chardev to a TCP endpoint served here. Every byte the guest writes (kernel console
and, once init starts the stock 'console' service on debuggable builds, the shell) is recorded unchanged. Optional
commands are typed into the original shell when a trigger text appears, exactly as an engineer would on the debug
UART: nothing in the guest images is changed. The UART receive path of the model is exercised by these bytes.

Commands are opt-in (stock.py --console-cmd); without them the tap is a passive recorder like file:console.log.
With `mirror`, every received chunk is also appended to that file as it arrives, so a long run can be followed
while it is going (the recorded bytes are the same).
"""
from __future__ import annotations

import socket
import threading
import time


class ConsoleTap(threading.Thread):
    def __init__(self, commands=(), trigger='console:/', mirror=None):
        super().__init__(daemon=True)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(1)
        self.server.settimeout(120)
        self.endpoint = 'tcp:127.0.0.1:%d' % self.server.getsockname()[1]
        self.commands = [c if c.endswith('\n') else c + '\n' for c in commands]
        self.trigger = trigger.encode()
        self.data = bytearray()
        self.sent = []                      # [(seconds since connection, command)]
        self.input_offset = None            # len(data) when the first byte was typed (end of passive part)
        self.stopping = threading.Event()
        self.connected = False
        self.error = None
        self.mirror = mirror

    def run(self):
        link = None
        mirror = open(self.mirror, 'ab') if self.mirror else None
        try:
            link, address = self.server.accept()
            if address[0] != '127.0.0.1':
                raise RuntimeError('loopback peers only')
            self.connected = True
            started = time.monotonic()
            link.settimeout(0.2)
            pending = list(self.commands)
            search_from = 0
            while not self.stopping.is_set():
                try:
                    chunk = link.recv(65536)
                    if not chunk:
                        break
                    self.data += chunk
                    if mirror:
                        mirror.write(chunk)
                        mirror.flush()
                except socket.timeout:
                    pass
                if pending:
                    found = self.data.find(self.trigger, search_from)
                    if found >= 0:
                        command = pending.pop(0)
                        if self.input_offset is None:
                            self.input_offset = len(self.data)
                        link.sendall(b'\n')                 # fresh prompt line first
                        time.sleep(0.5)
                        for byte in command.encode():       # typed, one byte at a time
                            link.sendall(bytes([byte]))
                            time.sleep(0.002)
                        self.sent.append((round(time.monotonic() - started, 1), command.strip()))
                        search_from = len(self.data)
        except Exception as exc:
            self.error = repr(exc)
        finally:
            if link is not None:
                link.close()
            self.server.close()
            if mirror:
                mirror.close()

    def stop(self):
        self.stopping.set()
        self.join(timeout=10)
        return {'connected': self.connected, 'bytes': len(self.data), 'commands_sent': self.sent,
                'commands_pending': len(self.commands) - len(self.sent), 'trigger': self.trigger.decode(),
                'input_offset': self.input_offset, 'error': self.error}
