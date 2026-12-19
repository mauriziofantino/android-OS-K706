"""QEMU migration streams kept in files, over a loopback socket (K706 NEXT demo snapshots).

QEMU 11.1's `file:` migration URI does not work on a Windows host: the file channel cannot be switched to
non-blocking mode and the migration fails ("Failed to set FD nonblocking", known issue 60). The stream
therefore goes through a loopback TCP connection, which QEMU supports on every host:

    saver = Saver(path)                  # serves one connection, writes everything QEMU sends to `path`
    qmp('migrate', uri=saver.uri)        # QEMU connects and streams its RAM and device state
    (query-migrate until 'completed')
    saver.finish()                       # QEMU keeps the socket open after completion: stop when it is quiet
    saver.result()                       # path, bytes and SHA-256 of the stream

    port = free_port()
    start QEMU with -incoming tcp:127.0.0.1:<port>
    load(path, port)                     # connects to the waiting QEMU and sends the saved stream

The stream is QEMU's own migration format, unchanged; this module only carries it. Only loopback
addresses are used.
"""
from __future__ import annotations

import hashlib
import socket
import threading
import time
from pathlib import Path

CHUNK = 1 << 20


class Saver(threading.Thread):
    """One-shot loopback endpoint that writes an outgoing QEMU migration stream to a file."""

    def __init__(self, path, timeout=900):
        super().__init__(daemon=True)
        self.path = Path(path)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(1)
        self.server.settimeout(timeout)
        self.uri = 'tcp:127.0.0.1:%d' % self.server.getsockname()[1]
        self.bytes = 0
        self.sha256 = None
        self.seconds = None
        self.error = None
        self.completed = threading.Event()

    def run(self):
        partial = self.path.with_name(self.path.name + '.partial')
        started = time.monotonic()
        try:
            link, address = self.server.accept()
            if address[0] != '127.0.0.1':
                raise RuntimeError('loopback peers only')
            link.settimeout(0.5)
            digest = hashlib.sha256()
            with link, open(partial, 'wb') as out:
                while True:
                    try:
                        chunk = link.recv(CHUNK)
                    except socket.timeout:
                        if self.completed.is_set():
                            break                       # QEMU reported completion and sent nothing more
                        continue
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    self.bytes += len(chunk)
            partial.replace(self.path)
            self.sha256 = digest.hexdigest()
        except Exception as exc:                        # reported to the caller, never raised in the thread
            self.error = repr(exc)
        finally:
            self.server.close()
            self.seconds = round(time.monotonic() - started, 2)

    def finish(self, timeout=60):
        """Call once QEMU reports the migration completed: end after the last bytes have arrived."""
        self.completed.set()
        self.join(timeout)
        return self.result()

    def result(self):
        return {'path': str(self.path), 'bytes': self.bytes, 'sha256': self.sha256, 'seconds': self.seconds,
                'error': self.error}


def free_port():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def load(path, port, timeout=120, expected_sha256=None):
    """Send a saved stream to a QEMU waiting with -incoming tcp:127.0.0.1:<port>; returns a short report."""
    path = Path(path)
    if expected_sha256 and file_sha256(path) != expected_sha256:
        raise RuntimeError(f'{path} changed since it was saved (SHA-256 differs)')
    started = time.monotonic()
    deadline = started + timeout
    while True:
        try:
            link = socket.create_connection(('127.0.0.1', port), timeout=timeout)
            break
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
    digest = hashlib.sha256()
    sent = 0
    with link, open(path, 'rb') as source:
        while True:
            chunk = source.read(CHUNK)
            if not chunk:
                break
            link.sendall(chunk)
            digest.update(chunk)
            sent += len(chunk)
        link.shutdown(socket.SHUT_WR)
    return {'path': str(path), 'bytes': sent, 'sha256': digest.hexdigest(),
            'seconds': round(time.monotonic() - started, 2)}


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for chunk in iter(lambda: source.read(CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()
