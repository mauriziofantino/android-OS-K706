"""Loopback tap on the k706 console UART (ttyS1) for the STOCK runs (K706 NEXT).

QEMU connects the SPRD UART1 chardev to a TCP endpoint served here. Every byte the guest writes (kernel console
and, once init starts the stock 'console' service on debuggable builds, the shell) is recorded unchanged. Optional
commands are typed into the original shell when a trigger text appears, exactly as an engineer would on the debug
UART: nothing in the guest images is changed. The UART receive path of the model is exercised by these bytes.

Commands are opt-in (stock.py --console-cmd); without them the tap is a passive recorder like file:console.log.
With `mirror`, every received chunk is also appended to that file as it arrives, so a long run can be followed
while it is going (the recorded bytes are the same).

An `Await` item in the command list (stock.py --console-await, used across guest restarts) types nothing: the tap
stops typing until its text has appeared after the previous command was typed, and the next command then waits for
the trigger after it. The tap types one command ahead of the shell (every prompt, including the one a typed empty
line produces, is a trigger), so without a pause a command typed before a restart is lost with the old kernel's
terminal buffer, or runs in the old system while it shuts down.

With `done` (stock.py --console-done TEXT, opt-in) the tap is sequential: after typing a command it waits until
TEXT appears (each command prints it last, as output only) before the next trigger counts, so nothing is typed while
a command runs and the echo of typed text never lands inside command output. An Await item ends that wait too.
"""
from __future__ import annotations

import socket
import threading
import time


class Await(str):
    """Pause in the command list until this text appears on the console (never typed)."""


class ConsoleTap(threading.Thread):
    def __init__(self, commands=(), trigger='console:/', mirror=None, done=None):
        super().__init__(daemon=True)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(1)
        self.server.settimeout(120)
        self.endpoint = 'tcp:127.0.0.1:%d' % self.server.getsockname()[1]
        self.commands = [c if isinstance(c, Await) or c.endswith('\n') else c + '\n' for c in commands]
        self.trigger = trigger.encode()
        self.done = done.encode() if done else None
        self.data = bytearray()
        self.sent = []                      # [(seconds since connection, command)]
        self.awaited = []                   # [(seconds since connection, text)] for Await items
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
            running = False                 # sequential mode: the last typed command has not printed `done` yet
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
                while pending and isinstance(pending[0], Await):
                    awaited = pending[0].encode()
                    found = self.data.find(awaited, search_from)
                    if found < 0:
                        break
                    self.awaited.append((round(time.monotonic() - started, 1), str(pending.pop(0))))
                    search_from = found + len(awaited)
                    running = False
                if pending and not isinstance(pending[0], Await) and running:
                    finished = self.data.find(self.done, search_from)
                    if finished >= 0:
                        search_from = finished + len(self.done)
                        running = False
                if pending and not isinstance(pending[0], Await) and not running:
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
                        running = self.done is not None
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
        summary = {'connected': self.connected, 'bytes': len(self.data), 'commands_sent': self.sent,
                   'commands_pending': len(self.commands) - len(self.sent) - len(self.awaited),
                   'trigger': self.trigger.decode(), 'input_offset': self.input_offset, 'error': self.error}
        if any(isinstance(c, Await) for c in self.commands):
            summary['awaited'] = self.awaited
        if self.done is not None:
            summary['done'] = self.done.decode()
        return summary
