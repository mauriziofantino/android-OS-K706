#!/usr/bin/env python3
"""K706 boot viewer for the CM3588 monitor (A10_EMU_KVM_GICV3 runs of Scripts/cm3588.py).

Full screen on the desktop of the CM3588 it shows:
  * the guest console that Emulation/console_tap.py mirrors into
    Local/k706-qemu/runs/kvm3-<ns>-<phase>.console.log, followed while it grows, with the
    boot milestones found in it and the guest kernel time of each;
  * the radio screen (DPU) from QEMU's loopback VNC server when the run has one; mouse
    buttons on the picture are sent to QEMU as VNC pointer events;
  * the QEMU build progress, the verdict of the phase report and the host temperatures.

It only reads: it never starts, stops or changes a run, its VNC session is shared (a viewer
over an SSH tunnel stays connected) and it keeps to the little cores 0-3, away from the vCPU
threads pinned on 4-7. Standard library and tkinter; Pillow when present.

From SSH on the CM3588:
    python3 Scripts/cm3588_viewer.py --launch     find the desktop session, start detached
    python3 Scripts/cm3588_viewer.py --launch --screen-only    only the radio's screen, filling the monitor
    python3 Scripts/cm3588_viewer.py --stop
Keys: F11 full screen, Esc window, S radio screen only / dashboard, R replay at guest-time pace, + / - replay speed,
L live, O rotation, Q quit.
--launch starts the viewer with an interpreter that has Tk and Pillow (any scale; Tk alone only shrinks by whole
factors) and, where possible, gi (the screen is kept on); /usr/bin/python3 when the python3 on PATH lacks them.
The picture of a VM that has stopped is cleared: a new session never starts on the previous one's last frame.

The K706 panel is a 720x1280 portrait panel mounted turned: QF composes the UI already rotated
(persist.sys.qf.sf.hwrotation=90). A portrait scan-out is therefore shown turned 90 degrees
counter-clockwise, as the radio shows it (1280x720); a run with sprd-dpu console-rotation=90 is
already landscape and is shown as it is. Clicks are mapped back to panel coordinates.
"""
from __future__ import annotations

import argparse
import codecs
import datetime
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

RUN_NAME = re.compile(r'^kvm3-(\d+)-([a-z0-9]+)\.console\.log$')
STAMP = re.compile(r'^\s*\[\s*(\d+\.\d+)\]')
CONTROL = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][0-9A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]')
# The same failure lines as Scripts/cm3588.py evaluate().
ERROR = re.compile(r'Kernel panic|Unhandled fault|Synchronous External Abort|Unable to handle kernel|'
                   r'SError Interrupt|rcu_sched detected stalls|KVM_EXIT_FAIL_ENTRY|Failed to put registers|'
                   r'KVM unable to emulate|timed out sending r/w cmd|^\s*Err:\s*[1-9]', re.I)
# Boot order. Where evaluate() checks a milestone the text is the same; K3_ lines come from the console probes.
MILESTONES = (
    ('Kernel Linux', r'Booting Linux on physical CPU'),
    ('PSCI', r'psci: PSCIv'),
    ('GICv3 redistributor', r'GICv3: CPU0: found redistributor'),
    ('Tutti i vCPU (SMP)', r'SMP: Total of \d+ processors activated'),
    ('Arch timer', r'arch_timer: .*running at'),
    ('eMMC', r'mmcblk0: mmc0:'),
    ('init, prima fase', r'init first stage started'),
    ('Switch root /system', r"Switching root to '/system'"),
    ('init, seconda fase', r'init second stage started'),
    ('DPU', r'bound 20300000\.dpu'),
    ('zygote', r"starting service 'zygote'|^K3_SERVICE zygote running"),
    ('SurfaceFlinger', r"starting service 'surfaceflinger'|^K3_SERVICE surfaceflinger running"),
    ('system_server', r'^K3_SYSTEM_SERVER [1-9]'),
    ('sys.boot_completed', r'^K3_BOOT 1$|sys\.boot_completed=1'),
    ('Launcher in primo piano', r'^K3_HOME \S'),
)
PHASES = {
    'preflight': 'controllo KVM a CPU ferme',
    'p1': 'kernel, senza display',
    'p2': 'eMMC e init Android, senza display',
    'p3': 'display DPU e SurfaceFlinger',
    'p4': 'framework Android completo',
    'watch': 'osservazione con display, fuori dai gate',
}
MAX_LINES = 3000
ROTATIONS = ('auto', 0, 90)                 # degrees counter-clockwise; auto = 90 for a portrait scan-out


def view_rotation(setting, width, height):
    return (90 if height > width else 0) if setting == 'auto' else setting


def to_panel(rotation, width, height, x, y):
    """Panel pixel under point (x, y) of the shown image (rotation counter-clockwise, panel width x height)."""
    if rotation == 90:
        x, y = width - 1 - y, x
    return min(width - 1, max(0, int(x))), min(height - 1, max(0, int(y)))

BACKGROUND = '#101418'
PANEL = '#181d23'
FOREGROUND = '#d8dee9'
DIM = '#6b7685'
GREEN = '#a3be8c'
YELLOW = '#ebcb8b'
RED = '#e06c75'
CYAN = '#88c0d0'


def find_root(start: Path) -> Path:
    """The repository: the first parent holding Scripts/cm3588.py (also for a copy kept under Local/)."""
    start = start.resolve()
    for folder in start.parents:
        if (folder / 'Scripts' / 'cm3588.py').is_file():
            return folder
    return start.parents[1]


class Paths:
    def __init__(self, root):
        self.root = Path(root)
        self.runs = self.root / 'Local' / 'k706-qemu' / 'runs'
        self.logs = self.root / 'Local' / 'cm3588'
        self.status = self.logs / 'viewer-status.json'
        self.pidfile = self.logs / 'viewer.pid'
        self.viewer_log = self.logs / 'viewer.log'


def run_info(path):
    """(start ns, phase) from kvm3-<ns>-<phase>.console.log, or (None, None)."""
    match = RUN_NAME.match(Path(path).name) if path else None
    return (int(match[1]), match[2]) if match else (None, None)


def guest_time(seconds):
    if seconds is None:
        return '—'
    if seconds < 60:
        return f'{seconds:.2f} s'
    minutes, rest = divmod(seconds, 60)
    return f'{int(minutes)} min {rest:04.1f} s'


def wall_time(seconds):
    minutes, rest = divmod(int(max(0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02d}:{rest:02d}' if hours else f'{minutes:02d}:{rest:02d}'


def tail(path, size=8192):
    try:
        with open(path, 'rb') as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - size))
            return handle.read().decode('utf-8', 'replace')
    except OSError:
        return ''


class BootLog:
    """Lines, milestones and failure lines of one console transcript, fed as it grows."""

    def __init__(self):
        self.lines = []
        self.partial = ''
        self.reached = {}           # label -> (guest seconds, approximate, line number)
        self.errors = []
        self.last_stamp = None
        self.patterns = [(label, re.compile(pattern)) for label, pattern in MILESTONES]

    def feed(self, text):
        """Add decoded console text; return the lines it completed."""
        pieces = (self.partial + text).split('\n')
        self.partial = pieces.pop()
        completed = [CONTROL.sub('', piece).rstrip() for piece in pieces]
        for line in completed:
            self.add(line)
        return completed

    def add(self, line):
        self.lines.append(line)
        stamp = STAMP.match(line)
        if stamp:
            self.last_stamp = float(stamp[1])
        for label, pattern in self.patterns:
            if label not in self.reached and pattern.search(line):
                seconds = float(stamp[1]) if stamp else self.last_stamp
                self.reached[label] = (seconds, stamp is None, len(self.lines))
        if ERROR.search(line):
            self.errors.append(line)

    def kind(self, line):
        if ERROR.search(line):
            return 'error'
        if any(pattern.search(line) for _, pattern in self.patterns):
            return 'milestone'
        if line.startswith('K3_'):
            return 'probe'
        return None


class Follower:
    """Follows the newest kvm3 console mirror (or one pinned file) while it grows."""

    def __init__(self, runs, pinned=None, chunk=4 << 20):
        self.runs = Path(runs)
        self.pinned = Path(pinned) if pinned else None
        self.chunk = chunk
        self.path = None
        self.offset = 0
        self.log = BootLog()
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')

    def newest(self):
        if self.pinned is not None:
            return self.pinned if self.pinned.is_file() else None
        try:
            candidates = [p for p in self.runs.glob('kvm3-*.console.log') if RUN_NAME.match(p.name)]
        except OSError:
            return None
        return max(candidates, key=lambda p: run_info(p)[0], default=None)

    def restart(self, path):
        self.path, self.offset, self.log = path, 0, BootLog()
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')

    def poll(self):
        """(switched to another transcript, new complete lines)."""
        path = self.newest()
        switched = path != self.path
        if switched:
            self.restart(path)
        if path is None:
            return switched, []
        try:
            size = path.stat().st_size
            if size < self.offset:              # rewritten from the start
                self.restart(path)
                switched = True
            with path.open('rb') as handle:
                handle.seek(self.offset)
                data = handle.read(min(size - self.offset, self.chunk))
        except OSError:
            return switched, []
        self.offset += len(data)
        return switched, self.log.feed(self.decoder.decode(data))


class Replay:
    """Plays complete lines again at guest kernel time; lines without a stamp follow the one before."""

    def __init__(self, lines, speed=1.0, clock=time.monotonic):
        self.lines = list(lines)
        self.index = 0
        self.speed = speed
        self.clock = clock
        self.log = BootLog()
        first = next((float(m[1]) for m in map(STAMP.match, self.lines) if m), 0.0)
        self.guest = first
        self.last = clock()

    @property
    def done(self):
        return self.index >= len(self.lines)

    def poll(self, limit=400):
        now = self.clock()
        self.guest += (now - self.last) * self.speed
        self.last = now
        shown = []
        while self.index < len(self.lines) and len(shown) < limit:
            line = self.lines[self.index]
            stamp = STAMP.match(line)
            if stamp and float(stamp[1]) > self.guest:
                break
            self.index += 1
            self.log.add(line)
            shown.append(line)
        return shown


class VncClient(threading.Thread):
    """Minimal RFB 3.7/3.8 viewer: security None, shared, 32-bit BGRX, Raw + CopyRect + DesktopSize."""

    ENCODINGS = (0, 1, -223)

    def __init__(self, host, port, retry=2.0, pace=0.04):
        super().__init__(name='vnc', daemon=True)
        self.host, self.port, self.retry, self.pace = host, port, retry, pace
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.sock = None
        self.width = self.height = 0
        self.pixels = bytearray()
        self.version = 0
        self.connected = False
        self.name = ''
        self.state = 'in attesa'
        self.full_refresh = True
        self.stopping = threading.Event()

    def stop(self):
        self.stopping.set()
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        while not self.stopping.is_set():
            try:
                self.session()
            except ConnectionRefusedError:
                self.state = 'nessun server VNC in ascolto (fase senza display)'
            except (OSError, ValueError, struct.error) as error:
                self.state = f'{"disconnesso" if self.connected else "non disponibile"}: {error}'
            finally:
                was_connected = self.connected
                self.connected = False
                sock, self.sock = self.sock, None
                if sock is not None:
                    sock.close()
                if was_connected:
                    with self.lock:                     # the picture of a VM that has stopped is not kept
                        self.resize(0, 0)
            self.stopping.wait(self.retry)

    def receive(self, count, into=None):
        buffer = into if into is not None else memoryview(bytearray(count))
        done = 0
        while done < count:
            got = self.sock.recv_into(buffer[done:], count - done)
            if not got:
                raise ConnectionError('closed by the server')
            done += got
        return buffer

    def read(self, count):
        return bytes(self.receive(count))

    def send(self, data):
        with self.send_lock:
            if self.sock is None:
                raise OSError('not connected')
            self.sock.sendall(data)

    def session(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        server = self.read(12)
        if not re.fullmatch(rb'RFB \d{3}\.\d{3}\n', server):
            raise ValueError('not an RFB server')
        minor = min(8, int(server[8:11])) if int(server[4:7]) == 3 else 8
        if minor < 7:
            raise ValueError(f'RFB {server[4:11].decode()} is too old')
        self.sock.sendall(b'RFB 003.%03d\n' % minor)
        count = self.read(1)[0]
        if count == 0:
            reason = self.read(struct.unpack('>I', self.read(4))[0])
            raise ValueError('refused: ' + reason.decode('utf-8', 'replace'))
        offered = self.read(count)
        if 1 not in offered:
            raise ValueError(f'security types {list(offered)}: only None (1) is supported')
        self.sock.sendall(b'\x01')
        if minor >= 8 and struct.unpack('>I', self.read(4))[0] != 0:
            raise ValueError('security handshake failed')
        self.sock.sendall(b'\x01')                                  # ClientInit: shared session
        width, height = struct.unpack('>HH', self.read(4))
        self.read(16)                                               # server pixel format, replaced below
        self.name = self.read(struct.unpack('>I', self.read(4))[0]).decode('utf-8', 'replace')
        with self.lock:
            self.resize(width, height)
        self.send(struct.pack('>B3xBBBBHHHBBB3x', 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
        self.send(struct.pack('>BxH', 2, len(self.ENCODINGS)) +
                  struct.pack(f'>{len(self.ENCODINGS)}i', *self.ENCODINGS))
        self.sock.settimeout(None)
        self.connected = True
        self.state = 'connesso'
        self.request(incremental=False)
        while not self.stopping.is_set():
            kind = self.read(1)[0]
            if kind == 0:
                self.framebuffer_update()
                self.stopping.wait(self.pace)
                self.request(incremental=not self.full_refresh)
            elif kind == 1:                                         # SetColourMapEntries
                self.read(6 * struct.unpack('>xHH', self.read(5))[1])
            elif kind == 2:                                         # Bell
                pass
            elif kind == 3:                                         # ServerCutText
                self.read(3)
                self.read(struct.unpack('>I', self.read(4))[0])
            else:
                raise ValueError(f'unexpected server message {kind}')

    def request(self, incremental=True):
        with self.lock:
            width, height = self.width, self.height
        self.full_refresh = False
        self.send(struct.pack('>BBHHHH', 3, 1 if incremental else 0, 0, 0, width, height))

    def resize(self, width, height):
        self.width, self.height = width, height
        self.pixels = bytearray(4 * width * height)

    def check(self, x, y, w, h):
        if x + w > self.width or y + h > self.height:
            raise ValueError(f'rectangle {w}x{h}+{x}+{y} outside {self.width}x{self.height}')

    def framebuffer_update(self):
        for _ in range(struct.unpack('>xH', self.read(3))[0]):
            x, y, w, h, encoding = struct.unpack('>HHHHi', self.read(12))
            if encoding == 0:
                self.raw(x, y, w, h)
            elif encoding == 1:
                source_x, source_y = struct.unpack('>HH', self.read(4))
                self.copy_rect(source_x, source_y, x, y, w, h)
            elif encoding == -223:
                with self.lock:
                    self.resize(w, h)
                self.full_refresh = True
            else:
                raise ValueError(f'encoding {encoding} was not requested')
        with self.lock:
            self.version += 1

    def raw(self, x, y, w, h):
        self.check(x, y, w, h)
        row, stride = 4 * w, 4 * self.width
        if x == 0 and w == self.width:                              # whole rows: straight into the frame
            with memoryview(self.pixels) as frame:
                self.receive(row * h, into=frame[y * stride:(y + h) * stride])
            return
        data = self.read(row * h)
        with self.lock:
            for line in range(h):
                start = (y + line) * stride + 4 * x
                self.pixels[start:start + row] = data[line * row:(line + 1) * row]

    def copy_rect(self, source_x, source_y, x, y, w, h):
        self.check(x, y, w, h)
        self.check(source_x, source_y, w, h)
        row, stride = 4 * w, 4 * self.width
        with self.lock:
            rows = [bytes(self.pixels[(source_y + line) * stride + 4 * source_x:
                                      (source_y + line) * stride + 4 * source_x + row]) for line in range(h)]
            for line, data in enumerate(rows):
                start = (y + line) * stride + 4 * x
                self.pixels[start:start + row] = data

    def snapshot(self):
        """(width, height, BGRX bytes, version) or None before the first frame."""
        with self.lock:
            if not self.width or not self.height or not self.version:
                return None
            return self.width, self.height, bytes(self.pixels), self.version

    def pointer(self, x, y, buttons):
        if not self.connected:
            return False
        try:
            self.send(struct.pack('>BBHH', 5, buttons, x, y))
            return True
        except OSError:
            return False


def inhibit_idle(reason):
    """Keep the GNOME session from blanking while the viewer runs; released when the process ends."""
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
                              'Inhibit', GLib.Variant('(susu)', ('k706-viewer', 0, reason, 8)),
                              GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 5000, None)
        return bus, f'inibito (cookie {reply.unpack()[0]})'
    except Exception as error:              # optional: no GNOME session, no PyGObject
        return None, f'non inibito: {error}'


class Viewer:
    def __init__(self, args, paths):
        import tkinter as tk
        from tkinter import font as tkfont
        try:
            from PIL import Image, ImageTk
        except ImportError:
            Image = ImageTk = None
        self.tk, self.Image, self.ImageTk = tk, Image, ImageTk
        self.args, self.paths = args, paths
        self.follower = Follower(paths.runs, args.log)
        self.replay = None
        self.speed = 1.0
        self.frame = None
        self.photo = None
        self.shown_version = -1
        self.scale, self.offset = 1.0, (0, 0)
        self.rotation_setting, self.rotation = 'auto', 0
        self.last_render = self.last_slow = self.last_status = 0.0
        self.problem = None
        self.closing = False
        self.layout = None
        self.screen_only = bool(getattr(args, 'screen_only', False))
        self.picture = None                     # (size, offset) of the last picture drawn, for the status file
        self.vnc = None
        if args.vnc != 'none':
            host, _, display = args.vnc.rpartition(':')
            self.vnc = VncClient(host or '127.0.0.1', 5900 + int(display))

        self.root = tk.Tk(className='k706-viewer')
        self.root.title('K706 su CM3588 — boot KVM GICv3')
        self.root.configure(bg=BACKGROUND)
        self.root.geometry('1600x900')
        family = 'DejaVu Sans Mono' if 'DejaVu Sans Mono' in tkfont.families() else 'TkFixedFont'
        self.fonts = {
            'title': tkfont.Font(size=20, weight='bold'),
            'sub': tkfont.Font(size=13),
            'row': tkfont.Font(size=13),
            'mono': tkfont.Font(family=family, size=11),
            'small': tkfont.Font(size=11),
        }
        self.build_widgets()
        self.inhibitor, self.inhibit_state = (None, 'disattivato') if args.no_inhibit else inhibit_idle(
            'K706: boot in corso sullo schermo')
        for key, action in (('<F11>', self.toggle_fullscreen), ('<Escape>', self.leave_fullscreen),
                            ('<q>', self.quit), ('<Q>', self.quit), ('<r>', self.start_replay),
                            ('<R>', self.start_replay), ('<l>', self.go_live), ('<L>', self.go_live),
                            ('<plus>', self.faster), ('<KP_Add>', self.faster),
                            ('<minus>', self.slower), ('<KP_Subtract>', self.slower),
                            ('<o>', self.cycle_rotation), ('<O>', self.cycle_rotation),
                            ('<s>', self.toggle_screen_only), ('<S>', self.toggle_screen_only)):
            self.root.bind(key, action)
        self.root.protocol('WM_DELETE_WINDOW', self.quit)
        signal.signal(signal.SIGTERM, self.on_signal)
        signal.signal(signal.SIGINT, self.on_signal)
        if not args.window:
            self.root.attributes('-fullscreen', True)
        self.root.lift()
        self.root.attributes('-topmost', True)
        self.root.after(1500, lambda: self.root.attributes('-topmost', False))
        if args.replay:
            self.root.after(300, self.start_replay)
        if self.vnc is not None:
            self.vnc.start()
        self.started = time.monotonic()
        self.arrange()
        self.root.after(100, self.tick)

    # ---- widgets -------------------------------------------------------------------------------------
    def build_widgets(self):
        tk = self.tk
        header = tk.Frame(self.root, bg=BACKGROUND)
        header.pack(fill='x', padx=16, pady=(12, 6))
        self.header = header
        titles = tk.Frame(header, bg=BACKGROUND)
        titles.pack(side='left', fill='x', expand=True)
        tk.Label(titles, text='Radio ROCO K706 · Android 10 su CM3588 (KVM + GICv3)', font=self.fonts['title'],
                 bg=BACKGROUND, fg=FOREGROUND, anchor='w').pack(fill='x')
        self.run_label = tk.Label(titles, font=self.fonts['sub'], bg=BACKGROUND, fg=CYAN, anchor='w')
        self.run_label.pack(fill='x')
        buttons = tk.Frame(header, bg=BACKGROUND)
        buttons.pack(side='right')
        for label, action in (('Replay (R)', self.start_replay), ('Live (L)', self.go_live),
                              ('Schermo intero (F11)', self.toggle_fullscreen), ('Chiudi (Q)', self.quit)):
            tk.Button(buttons, text=label, command=action, font=self.fonts['small'], bg=PANEL, fg=FOREGROUND,
                      activebackground='#2e3440', activeforeground=FOREGROUND, relief='flat', padx=10,
                      pady=4).pack(side='left', padx=4)

        self.footer = tk.Label(self.root, font=self.fonts['small'], bg=PANEL, fg=DIM, anchor='w', padx=16, pady=6)
        self.footer.pack(side='bottom', fill='x')

        self.body = tk.Frame(self.root, bg=BACKGROUND)
        self.body.pack(fill='both', expand=True, padx=16, pady=(0, 10))
        self.body.rowconfigure(0, weight=1)
        self.left = tk.Frame(self.body, bg=BACKGROUND)
        self.right = tk.Frame(self.body, bg=BACKGROUND)
        self.left.grid(row=0, column=0, sticky='nsew', padx=(0, 10))
        self.right.grid(row=0, column=1, sticky='nsew')

        # Created after the two columns so that they stay above them when packed into either.
        self.screen = tk.Canvas(self.body, bg='black', highlightthickness=0)
        self.screen.bind('<Configure>', lambda event: self.render())
        self.screen.bind('<ButtonPress-1>', lambda event: self.pointer(event, 1))
        self.screen.bind('<B1-Motion>', lambda event: self.pointer(event, 1))
        self.screen.bind('<ButtonRelease-1>', lambda event: self.pointer(event, 0))

        self.milestone_box = tk.Frame(self.body, bg=PANEL, padx=14, pady=10)
        tk.Label(self.milestone_box, text='Tappe del boot (tempo guest)', font=self.fonts['sub'], bg=PANEL,
                 fg=FOREGROUND, anchor='w').grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 6))
        self.rows = {}
        for number, (label, _) in enumerate(MILESTONES, 1):
            mark = tk.Label(self.milestone_box, text='○', font=self.fonts['row'], bg=PANEL, fg=DIM, width=2)
            name = tk.Label(self.milestone_box, text=label, font=self.fonts['row'], bg=PANEL, fg=DIM, anchor='w')
            when = tk.Label(self.milestone_box, text='', font=self.fonts['row'], bg=PANEL, fg=DIM, anchor='e')
            mark.grid(row=number, column=0, sticky='w')
            name.grid(row=number, column=1, sticky='w')
            when.grid(row=number, column=2, sticky='e', padx=(20, 0))
            self.rows[label] = (mark, name, when)
        self.milestone_box.columnconfigure(1, weight=1)
        self.summary = tk.Label(self.milestone_box, font=self.fonts['small'], bg=PANEL, fg=DIM, anchor='w',
                                justify='left', wraplength=560)
        self.summary.grid(row=len(MILESTONES) + 1, column=0, columnspan=3, sticky='we', pady=(8, 0))

        self.console_box = tk.Frame(self.body, bg=BACKGROUND)
        self.console = tk.Text(self.console_box, font=self.fonts['mono'], bg='#0b0e11', fg=FOREGROUND,
                               insertbackground=FOREGROUND, relief='flat', wrap='none', padx=8, pady=6)
        scroll = tk.Scrollbar(self.console_box, command=self.console.yview)
        self.console.configure(yscrollcommand=scroll.set, state='disabled')
        scroll.pack(side='right', fill='y')
        self.console.pack(side='left', fill='both', expand=True)
        self.console.tag_configure('error', foreground=RED)
        self.console.tag_configure('milestone', foreground=YELLOW)
        self.console.tag_configure('probe', foreground=CYAN)
        self.console.tag_configure('note', foreground=DIM)

    def arrange(self):
        layout = 'radio' if self.screen_only else 'screen' if self.frame is not None else 'console'
        if layout == self.layout:
            return
        previous, self.layout = self.layout, layout
        for widget in (self.screen, self.milestone_box, self.console_box):
            widget.pack_forget()
        if layout == 'radio':
            # only the radio's screen, on black, as large as the monitor allows
            self.header.pack_forget()
            self.footer.pack_forget()
            self.body.pack_configure(padx=0, pady=0)
            self.right.grid_remove()
            self.body.columnconfigure(0, weight=1, uniform='')
            self.body.columnconfigure(1, weight=0, uniform='')
            self.left.grid_configure(columnspan=2, padx=0)
            for widget in (self.root, self.body, self.left):
                widget.configure(bg='black')
            self.screen.pack(in_=self.left, fill='both', expand=True)
            self.render()
            return
        if previous == 'radio':
            self.body.pack_forget()
            self.header.pack(fill='x', padx=16, pady=(12, 6))
            self.footer.pack(side='bottom', fill='x')
            self.body.pack(fill='both', expand=True, padx=16, pady=(0, 10))
            self.left.grid_configure(columnspan=1, padx=(0, 10))
            self.right.grid()
            for widget in (self.root, self.body, self.left):
                widget.configure(bg=BACKGROUND)
        if layout == 'screen':
            self.body.columnconfigure(0, weight=3, uniform='columns')
            self.body.columnconfigure(1, weight=2, uniform='columns')
            self.screen.pack(in_=self.left, fill='both', expand=True)
            self.milestone_box.pack(in_=self.right, fill='x')
            self.console_box.pack(in_=self.right, fill='both', expand=True, pady=(10, 0))
        else:
            self.body.columnconfigure(0, weight=5, uniform='columns')
            self.body.columnconfigure(1, weight=2, uniform='columns')
            self.console_box.pack(in_=self.left, fill='both', expand=True)
            self.milestone_box.pack(in_=self.right, fill='x')

    def toggle_screen_only(self, event=None):
        self.screen_only = not self.screen_only
        self.arrange()

    # ---- console ---------------------------------------------------------------------------------------
    def current_log(self):
        return self.replay.log if self.replay is not None else self.follower.log

    def clear_console(self, note=None):
        self.console.configure(state='normal')
        self.console.delete('1.0', 'end')
        if note:
            self.console.insert('end', note + '\n', 'note')
        self.console.configure(state='disabled')

    def append(self, lines, log):
        lines = lines[-MAX_LINES:]
        at_end = self.console.yview()[1] >= 0.999
        self.console.configure(state='normal')
        for line in lines:
            self.console.insert('end', line + '\n', log.kind(line) or ())
        count = int(self.console.index('end-1c').split('.')[0])
        if count > MAX_LINES:
            self.console.delete('1.0', f'{count - MAX_LINES}.0')
        self.console.configure(state='disabled')
        if at_end:
            self.console.see('end')

    def pump_console(self):
        if self.replay is not None and self.follower.newest() != self.follower.path:
            self.replay = None              # a new run started: back to live
        if self.replay is not None:
            lines, log = self.replay.poll(), self.replay.log
        else:
            previous = self.follower.path
            switched, lines = self.follower.poll()
            log = self.follower.log
            if switched:
                self.clear_console(f'— {self.follower.path} —' if self.follower.path else
                                   '— nessuna console kvm3 ancora: la run non è partita —')
                if previous is not None:        # another run: only its own frames from here on
                    self.frame, self.photo = None, None
                    self.shown_version = self.vnc.version if self.vnc is not None else -1
                    self.screen.delete('all')
                    self.arrange()
        if lines:
            self.append(lines, log)

    def start_replay(self, event=None):
        lines = list(self.follower.log.lines)
        if not lines:
            return
        self.replay = Replay(lines, self.speed)
        self.clear_console(f'— replay di {self.follower.path.name} a ×{self.speed:g} del tempo guest —')

    def go_live(self, event=None):
        self.replay = None
        self.follower.restart(self.follower.path)   # same transcript, read again from the start
        self.clear_console(f'— {self.follower.path} —' if self.follower.path else None)

    def faster(self, event=None):
        self.set_speed(min(64.0, self.speed * 2))

    def slower(self, event=None):
        self.set_speed(max(0.25, self.speed / 2))

    def set_speed(self, speed):
        self.speed = speed
        if self.replay is not None:
            self.replay.speed = speed

    # ---- screen ----------------------------------------------------------------------------------------
    def pump_screen(self, now):
        if self.vnc is not None and not self.vnc.connected and self.frame is not None:
            self.frame, self.photo = None, None             # the VM stopped: no picture of it stays on screen
            self.shown_version = -1
            self.arrange()
            self.render()
            return
        if self.vnc is None or self.vnc.version == self.shown_version or now - self.last_render < 0.1:
            return
        snapshot = self.vnc.snapshot()
        if snapshot is None:
            return
        width, height, data, version = snapshot
        self.frame, self.shown_version, self.last_render = (width, height, data), version, now
        self.arrange()
        self.render()

    def render(self):
        if self.frame is None:
            self.picture = None
            self.screen.delete('all')
            if self.layout == 'radio':                      # what the monitor shows while there is no picture
                connected = self.vnc is not None and self.vnc.connected
                note = ('Radio K706 · avvio…' if connected else
                        'Radio K706 spenta · in attesa della VM (bash Scripts/radio.sh start)')
                self.screen.create_text(self.screen.winfo_width() // 2, self.screen.winfo_height() // 2,
                                        text=note, fill=DIM, font=self.fonts['sub'])
            return
        width, height, data = self.frame
        area_w, area_h = self.screen.winfo_width(), self.screen.winfo_height()
        if area_w < 16 or area_h < 16:
            return
        self.rotation = view_rotation(self.rotation_setting, width, height) if self.Image is not None else 0
        shown_w, shown_h = (height, width) if self.rotation == 90 else (width, height)
        scale = min(area_w / shown_w, area_h / shown_h)
        if self.Image is not None:
            target = (max(1, round(shown_w * scale)), max(1, round(shown_h * scale)))
            image = self.Image.frombuffer('RGB', (width, height), data, 'raw', 'BGRX', 0, 1)
            if self.rotation == 90:
                image = image.transpose(getattr(self.Image, 'Transpose', self.Image).ROTATE_90)
            if target != (shown_w, shown_h):
                resample = getattr(self.Image, 'Resampling', self.Image).BILINEAR
                image = image.resize(target, resample)
            self.photo = self.ImageTk.PhotoImage(image)
        else:                               # Tk alone: PPM with an integer shrink factor
            rgb = bytearray(3 * width * height)
            rgb[0::3], rgb[1::3], rgb[2::3] = data[2::4], data[1::4], data[0::4]
            photo = self.tk.PhotoImage(data=b'P6\n%d %d\n255\n' % (width, height) + bytes(rgb), format='PPM')
            factor = max(1, -(-width // area_w), -(-height // area_h))
            self.photo = photo.subsample(factor) if factor > 1 else photo
            scale = 1 / factor
            target = (width // factor, height // factor)
        self.scale = scale
        self.offset = ((area_w - target[0]) // 2, (area_h - target[1]) // 2)
        self.picture = (list(target), list(self.offset))
        self.screen.delete('all')
        self.screen.create_image(*self.offset, image=self.photo, anchor='nw')

    def pointer(self, event, buttons):
        if self.frame is None or self.vnc is None:
            return
        width, height, _ = self.frame
        x, y = to_panel(self.rotation, width, height, (event.x - self.offset[0]) / self.scale,
                        (event.y - self.offset[1]) / self.scale)
        self.vnc.pointer(x, y, buttons)

    def cycle_rotation(self, event=None):
        self.rotation_setting = ROTATIONS[(ROTATIONS.index(self.rotation_setting) + 1) % len(ROTATIONS)]
        self.render()

    # ---- panels ----------------------------------------------------------------------------------------
    def run_folder(self):
        start, phase = run_info(self.follower.path)
        return (self.paths.logs / f'{start}-{phase}') if start else None

    def report(self, folder):
        try:
            return json.loads((folder / 'report.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            return None

    def newest_report(self):
        try:
            folders = sorted(self.paths.logs.glob('*-*/report.json'), key=lambda p: p.parent.name)
        except OSError:
            return None, None
        return (folders[-1].parent, self.report(folders[-1].parent)) if folders else (None, None)

    def build_progress(self):
        try:
            build = max(self.paths.logs.glob('build-*.log'), key=lambda p: p.stat().st_mtime, default=None)
            if build is None or time.time() - build.stat().st_mtime > 300:
                return None
        except OSError:
            return None
        recent = tail(build)
        if '"utc":' in recent:                  # build-unix.sh prints its receipt last
            return 'build QEMU completata'
        steps = re.findall(r'\[(\d+)/(\d+)\]', recent)
        return f'build QEMU in corso [{steps[-1][0]}/{steps[-1][1]}]' if steps else f'build QEMU: {build.name}'

    def host_line(self, folder):
        rows = [row for row in tail(folder / 'host.jsonl', 16384).splitlines() if row.startswith('{')] if folder else []
        try:
            sample = json.loads(rows[-1])
        except (IndexError, ValueError):
            return None
        temps = [int(v) / 1000 for v in sample.get('temperature_mc', {}).values() if v and v.lstrip('-').isdigit()]
        load = sample.get('load', [0])[0]
        return f'host: {max(temps):.0f} °C max, carico {load:.1f}' if temps else f'host: carico {load:.1f}'

    def refresh_panels(self):
        log = self.current_log()
        path = self.follower.path
        start, phase = run_info(path)
        folder = self.run_folder()
        report = self.report(folder) if folder else None
        if path is None:
            run = 'In attesa della prossima run kvm3 (build, preflight o fase p1–p4)'
        else:
            begun = datetime.datetime.fromtimestamp(start / 1e9)
            elapsed = report.get('wall_s') if report and report.get('wall_s') else time.time() - start / 1e9
            state = f'report {report.get("status")}' if report else 'in corso'
            run = (f'Run {path.stem.replace(".console", "")} · fase {phase} ({PHASES.get(phase, "?")}) · '
                   f'avviata {begun:%H:%M:%S} · {wall_time(elapsed)} · {state}')
        if self.replay is not None:
            run += f' · REPLAY ×{self.speed:g}' + (' (finito)' if self.replay.done else '')
        self.run_label.configure(text=run)

        for label, (mark, name, when) in self.rows.items():
            hit = log.reached.get(label)
            colour = GREEN if hit else DIM
            mark.configure(text='✔' if hit else '○', fg=colour)
            name.configure(fg=FOREGROUND if hit else DIM)
            when.configure(text=(('≈ ' if hit[1] else '') + guest_time(hit[0])) if hit else '', fg=colour)
        summary = [f'tempo guest attuale: {guest_time(log.last_stamp)} · righe: {len(log.lines)}']
        if log.errors:
            summary.append(f'⚠ {len(log.errors)} righe di errore, la prima: {log.errors[0][:160]}')
        if report:
            failed = [key for key, value in report.get('checks', {}).items() if not value]
            summary.append(f'report {report.get("phase")}: {report.get("status")}' +
                           (f' — controlli non superati: {", ".join(failed)}' if failed else ''))
        self.summary.configure(text='\n'.join(summary), fg=RED if log.errors else DIM)

        parts = []
        if self.vnc is None:
            parts.append('schermo radio: VNC disattivato')
        else:
            size = f' {self.vnc.width}×{self.vnc.height}' if self.vnc.connected else ''
            if self.vnc.connected and self.rotation:
                size += f', mostrato ruotato di {self.rotation}° come sulla radio (O)'
            parts.append(f'schermo radio (VNC {self.vnc.host}:{self.vnc.port}): {self.vnc.state}{size}')
        newest_folder, newest = self.newest_report()
        if newest and newest_folder != folder:
            parts.append(f'ultimo report {newest.get("phase")}: {newest.get("status")}')
        for extra in (self.build_progress(), self.host_line(folder), f'schermo: {self.inhibit_state}', self.problem):
            if extra:
                parts.append(extra)
        self.footer.configure(text='   ·   '.join(parts))

    def focus(self):
        try:
            widget = self.root.focus_get()
        except (KeyError, self.tk.TclError):
            return None
        return str(widget) if widget is not None else None

    def write_status(self):
        log = self.current_log()
        status = {
            'pid': os.getpid(), 'time': time.time(), 'uptime_s': round(time.monotonic() - self.started, 1),
            'window': {'mapped': bool(self.root.winfo_ismapped()), 'viewable': bool(self.root.winfo_viewable()),
                       'state': self.root.state(), 'geometry': self.root.winfo_geometry(),
                       'fullscreen': self.fullscreen(),
                       'screen': [self.root.winfo_screenwidth(), self.root.winfo_screenheight()],
                       'focus': self.focus()},
            'display': os.environ.get('DISPLAY'), 'layout': self.layout,
            'picture': None if self.picture is None else {'size': self.picture[0], 'offset': self.picture[1]},
            'pillow': self.Image is not None, 'python': sys.executable,
            'console': str(self.follower.path) if self.follower.path else None, 'lines': len(log.lines),
            'replay': None if self.replay is None else {'speed': self.speed, 'done': self.replay.done},
            'milestones': {label: hit[0] for label, hit in log.reached.items()}, 'errors': len(log.errors),
            'vnc': None if self.vnc is None else {'state': self.vnc.state, 'connected': self.vnc.connected,
                                                  'size': [self.vnc.width, self.vnc.height],
                                                  'updates': self.vnc.version},
            'inhibit': self.inhibit_state, 'problem': self.problem,
        }
        temporary = self.paths.status.with_suffix('.tmp')
        temporary.write_text(json.dumps(status, indent=1), encoding='utf-8')
        os.replace(temporary, self.paths.status)

    # ---- loop ------------------------------------------------------------------------------------------
    def tick(self):
        if self.closing or (self.args.exit_after and time.monotonic() - self.started > self.args.exit_after):
            self.shutdown()
            return
        now = time.monotonic()
        try:
            self.pump_console()
            self.pump_screen(now)
            if now - self.last_slow >= 1.0:
                self.last_slow = now
                self.refresh_panels()
            if now - self.last_status >= 2.0:
                self.last_status = now
                self.write_status()
        except Exception as error:          # keep the window alive and show what went wrong
            self.problem = f'errore viewer: {type(error).__name__}: {error}'
        self.root.after(100, self.tick)

    def fullscreen(self):
        return bool(self.root.tk.getboolean(self.root.attributes('-fullscreen')))

    def toggle_fullscreen(self, event=None):
        self.root.attributes('-fullscreen', not self.fullscreen())

    def leave_fullscreen(self, event=None):
        self.root.attributes('-fullscreen', False)

    def on_signal(self, signum, frame):
        self.closing = True

    def quit(self, event=None):
        self.closing = True

    def shutdown(self):
        if self.vnc is not None:
            self.vnc.stop()
        try:
            self.write_status()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ---- process handling ------------------------------------------------------------------------------------
VIEWER_MODULES = ('import tkinter\nfrom PIL import Image, ImageTk\ntry:\n    import gi\n    print(2)\n'
                  'except ImportError:\n    print(1)\n')


def viewer_python(candidates=None, probe=None):
    """The interpreter for the viewer: one with Tk and Pillow's ImageTk, preferring one that also has gi (the
    screen is kept on). The python3 on PATH can be another installation (conda) without them."""
    candidates = candidates or [sys.executable, '/usr/bin/python3']
    probe = probe or (lambda python: subprocess.run([python, '-c', VIEWER_MODULES], capture_output=True,
                                                    text=True, timeout=30))
    best = None
    for python in dict.fromkeys(candidates):
        if not python or not Path(python).exists():
            continue
        try:
            done = probe(python)
        except (OSError, subprocess.SubprocessError):
            continue
        score = int(done.stdout.strip() or 0) if done.returncode == 0 and done.stdout.strip().isdigit() else 0
        if score and (best is None or score > best[0]):
            best = (score, python)
    return best[1] if best else sys.executable


def session_environment(display):
    """DISPLAY, XAUTHORITY and the session bus of the desktop of this user, for a start from SSH."""
    runtime = Path(f'/run/user/{os.getuid()}')
    env = dict(os.environ, DISPLAY=display, XDG_RUNTIME_DIR=str(runtime))
    auths = sorted(runtime.glob('.mutter-Xwaylandauth.*'), key=lambda p: p.stat().st_mtime)
    if auths:
        env['XAUTHORITY'] = str(auths[-1])
    if (runtime / 'bus').exists():
        env['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path={runtime / "bus"}'
    return env


def running_viewer(paths):
    try:
        pid = int(paths.pidfile.read_text().strip())
        command = Path(f'/proc/{pid}/cmdline').read_bytes()
    except (OSError, ValueError):
        return None
    return pid if b'cm3588_viewer.py' in command else None


def stop_viewer(paths, wait=5.0):
    pid = running_viewer(paths)
    if pid is None:
        return None
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and running_viewer(paths) == pid:
        try:
            state = Path(f'/proc/{pid}/stat').read_text().split(') ')[1][0]
        except (OSError, IndexError):
            break
        if state == 'Z':
            break
        time.sleep(0.1)
    return pid


def launch(paths, argv, display, settle=5.0):
    paths.logs.mkdir(parents=True, exist_ok=True)
    replaced = stop_viewer(paths)
    forwarded = [item for item in argv if item != '--launch']
    python = viewer_python()
    with paths.viewer_log.open('ab') as log:
        child = subprocess.Popen([python, '-B', str(Path(__file__).resolve()), *forwarded],
                                 cwd=paths.root, env=session_environment(display), stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + settle
    status = None
    while time.monotonic() < deadline and child.poll() is None:
        time.sleep(0.5)
        try:
            status = json.loads(paths.status.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if status.get('pid') == child.pid and status['window']['mapped']:
            break
    alive = child.poll() is None
    print(json.dumps({'pid': child.pid, 'alive': alive, 'replaced': replaced, 'display': display, 'python': python,
                      'status': status if status and status.get('pid') == child.pid else None}, indent=1))
    return 0 if alive else 1


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=find_root(Path(__file__)), help='repository (default: found)')
    parser.add_argument('--log', type=Path, help='show this console transcript instead of the newest kvm3 run')
    parser.add_argument('--vnc', default='127.0.0.1:0', help="QEMU VNC display HOST:N, or 'none'")
    parser.add_argument('--replay', action='store_true', help='start by replaying the transcript at guest time')
    parser.add_argument('--window', action='store_true', help='start in a window instead of full screen')
    parser.add_argument('--screen-only', action='store_true',
                        help="only the radio's screen, as large as the monitor allows (key S switches)")
    parser.add_argument('--cpus', default='0-3', help="host CPUs for the viewer, or 'all'")
    parser.add_argument('--no-inhibit', action='store_true', help='let the desktop blank the screen')
    parser.add_argument('--exit-after', type=float, default=0, help='close after this many seconds (tests)')
    parser.add_argument('--display', default=':0', help='X display for --launch')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--launch', action='store_true', help='start detached on the desktop session')
    action.add_argument('--stop', action='store_true', help='close the viewer started with --launch')
    return parser.parse_args(argv)


def cpu_list(text):
    cpus = set()
    for part in text.split(','):
        first, _, last = part.partition('-')
        cpus.update(range(int(first), int(last or first) + 1))
    return cpus


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = cli(argv)
    paths = Paths(args.root)
    if args.stop:
        print(json.dumps({'stopped': stop_viewer(paths)}))
        return 0
    if args.launch:
        return launch(paths, argv, args.display)
    if args.cpus != 'all' and hasattr(os, 'sched_setaffinity'):
        allowed = cpu_list(args.cpus) & os.sched_getaffinity(0)
        if allowed:
            os.sched_setaffinity(0, allowed)            # before any thread: they inherit it
    if hasattr(os, 'nice'):
        os.nice(5)
    paths.logs.mkdir(parents=True, exist_ok=True)
    viewer = Viewer(args, paths)
    paths.pidfile.write_text(f'{os.getpid()}\n')
    try:
        viewer.run()
    finally:
        if running_viewer(paths) == os.getpid():
            paths.pidfile.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
