"""A10_EMU: documented emulation adaptations above the STOCK device image (K706 NEXT, W-37 A, W-39 B/C, W-43).

A10_EMU is NOT STOCK. It runs the original Android 10 + Linux 4.14.133 binaries of configuration STOCK with
the labelled graphics profile STOCK_SWIFTSHADER and, in one more disposable qcow2 layer, a selectable set of
workarounds for limits of the emulator. The user authorised them on 18 December 2026 on these conditions:
the STOCK baseline stays byte-identical (SHA-256 manifest before and after, see baseline()), every change is
recorded with its technical reason, the adaptations can be switched off one by one, and a boot that uses any
of them is reported apart from STOCK (configuration 'A10_EMU', receipts under 'a10emu/' in Local/S3.zip, never
'stock/').

gralloc-linear (W-37 option A)
    /vendor/lib64/hw/gralloc.ums512.so: the six inlined copies of the GPU capability immediate 0x188f become
    0x188d (A64 MOVZ, one byte each); /vendor/lib/hw/gralloc.ums512.so (Thumb-2): the MOVW of its single
    initialiser likewise (one byte). Only AFBC basic (bit 1) is cleared from the GPU capabilities, so a buffer
    that the GPU produces for the DPU - SurfaceFlinger's client target, usage 0x1a00 - is allocated linear
    (internal format 0x1 instead of 0x300000001). Reason: the bench GPU is SwiftShader, which writes linear
    pixels into that buffer, while the original HWC commits it as AFBC (E-S3-AFBC-FBTARGET); on the device the
    Mali-G52 writes genuine AFBC. Both copies change together because the mapper of every process re-derives
    the format from the buffer descriptor when it imports a buffer. DPU, VPU and camera capabilities, the
    allocation code and every other byte stay original; the result is checked by re-running the static
    decoder of Emulation/graphics/afbc.py on the patched bytes.

quiet-services (W-39 option B)
    Six vendor services whose hardware the bench does not model get `disabled` and `oneshot` options (and a
    comment) in their original .rc files, so `class_start` no longer starts them. Each one exits right after it starts
    (see QUIET_SERVICES) and init restarts it every few seconds; every reap and restart makes init's main
    thread set init.svc.* properties, which drives the deadlock of the original init's property service
    (E-S3-INIT-DEADLOCK, E-S3-RESTART-STORM). None of them declares an `interface`, so hwservicemanager cannot
    start them on demand (init answers "Could not find ... for ctl.interface_start"); the explicit `start`
    commands that remain run only in the factory-test and calibration boot modes and are left unchanged.
    `class_restart` (hwservicemanager's onrestart restarts the hal and early_hal classes) starts every
    service of a class that is not running, disabled or not (E-A10-CLASSRESTART); `oneshot` (W-41) makes such
    a revived service stop for good when it exits instead of looping again. Clients see the same absence as in
    every STOCK run, where none of the six ever came up.

watchdog-scale (W-43, authorised 19 December 2026)
    /system/framework/oat/arm64/services.odex, the original AOT code of services.jar: the two A64 MOVZ that load
    Watchdog.DEFAULT_TIMEOUT (60000 ms, a compile-time constant that dex2oat inlined) - one in Watchdog.<init>(),
    whose register is stored as mWaitMax of the seven HandlerCheckers it creates, one in
    Watchdog.addThread(Handler) - load 60000 x multiplier rounded up to the next value a single MOVZ can encode
    (multiplier 5: 327680 ms = 5.46x; --watchdog-multiplier chooses another). Only the immediate and shift fields
    of the two words change; CHECK_INTERVAL (30 s), the WAITED_HALF stack dumps at half the timeout and the kill of
    system_server when a checker is overdue stay, so the Watchdog still works with a longer limit. Reason: under
    TCG the last start-up phase of system_server is CPU-bound for longer than 60 s and the original Watchdog kills
    it before boot completes (E-A10-WATCHDOG); on Android 12+ the same role is played by ro.hw_timeout_multiplier.
    Scripts/oatinfo.py locates the methods in the OAT 170 file; the patch is refused unless the original file,
    the jar it was compiled from and exactly these two sites are found. The OAT header (and the checksum stored in
    it, which services.art compares) is unchanged.

init-sockbuf (W-39 option C, authorised 19 December 2026)
    The ramdisk gets a second gzip cpio archive holding /k706-sockbuf (Emulation/guest/k706_sockbuf.c), which the
    kernel starts as rdinit before the original /init: it raises net.core.wmem_default to 8 MiB, measures the
    effect on a fresh SOCK_SEQPACKET pair, writes one kernel log line and executes the original /init unchanged.
    Init's property socket pair, created in StartPropertyService() before any rc action runs, so gets an 8 MiB
    send buffer (init never sets SO_SNDBUF itself, E-A10-SOCKBUF-STATIC). /vendor/etc/init/k706-a10emu-sockbuf.rc
    restores the original kernel default (229376, measured by the shim before its change) on early-init, so later
    sockets are as in STOCK, and /vendor/bin/k706-sockbuf (the same program, `probe`) measures the default from the
    console. A SOCK_SEQPACKET pair then queues 10,923 messages of 128 bytes instead of 299 (36.5x) before the
    sender blocks: this raises the threshold of the init deadlock of KNOWN_ISSUES 53 (a full send buffer while the
    main thread waits for the property thread); it does not remove the defect. The ramdisk part is added by
    stock.py at boot (ramdisk_with_sockbuf); the eMMC layer holds the two vendor files. (The first layer, used by
    run 6, restored 212992, an assumed value 7 % below the measured default.)

touch-bridge (W-46, interactive demo authorised 19 December 2026)
    The original K706 reads its touchscreen through an I2C touch controller that has no model. For the demo the
    K706 QEMU machine gets a testbench input UART (-machine k706,touch-bridge=on, 0x70f00000, GIC SPI 9, ttyS3
    through the device-tree alias serial3; stock.py adds machine option and node whenever this adaptation is
    selected) whose model turns the mouse and keyboard of the QEMU window into packets.
    /vendor/bin/k706-touchd (Emulation/guest/k706_touchd.c) replays them on two uinput devices - a direct
    multi-touch screen in the 1280x720 logical display coordinates and a key device - and
    /vendor/etc/init/k706-a10emu-touch.rc starts it as root when sys.boot_completed becomes 1. Android sees an
    ordinary touchscreen named k706-testbench-touch instead of the original controller and its driver.

The adaptations are applied to the STOCK_SWIFTSHADER vendor view (Emulation/graphics/profiles.py) and, for
watchdog-scale, to the original system partition, both rebuilt in memory; only the 4 KiB blocks that differ are
written, into a qcow2 layer whose backing is either the graphics layer (cold boot) or a saved STOCK device state
(warm boot: the guest never writes the read-only vendor and system partitions, and verify() reads the whole vendor
tree and every changed system file back through the new chain to prove it). Layers live in
Local/k706-qemu/a10emu/ next to a JSON stamp that names the configuration, the settings and every change.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import stat
import struct
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / 'Scripts'))
from Emulation import emmc  # noqa: E402
from Emulation.graphics import afbc, ext4edit, lpmeta, profiles  # noqa: E402
from Emulation.guest import build as guest  # noqa: E402
import dexinfo  # noqa: E402
import oatinfo  # noqa: E402

CONFIGURATION = 'A10_EMU'
RECEIPT_PREFIX = 'a10emu'
LAYERS = emmc.LOCAL / 'k706-qemu' / 'a10emu'
LAYER_PREFIX = 'a10emu-'
GRAPHICS = 'swiftshader'                 # the vendor view the adaptations apply to (STOCK_SWIFTSHADER)
BLOCK = 4096
CLUSTER = 65536

GPU_CAPS_ORIGINAL = 0x188F
GPU_CAPS_LINEAR = GPU_CAPS_ORIGINAL & ~afbc.CAPABILITY_AFBC_BASIC          # 0x188d
GRALLOC_COPIES = {                      # vendor path -> SHA-256 of the original (STOCK) file
    afbc.GRALLOC_PATH: '9d5ab7d95b67d7b4e363492b00e5988cc634f6349fe35810ce2f2b943be1f706',
    afbc.GRALLOC32_PATH: 'f09b1aeacde6e05cab29632c778ed45b6f8d62d486b6bf0a9833918a237ccaa9',
}

# service -> (vendor .rc file, hardware the bench does not model, failure observed in STOCK warm boot 4,
# Local/S3.zip:stock/k706-1797616021293937900/)
QUIET_SERVICES = {
    'vendor.unisoc.keymaster-4-0': (
        '/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc', 'Trusty TEE (/dev/trusty-ipc-dev0)',
        "'Failed to connect to trusty keymaster -2', abort 'Could not initialize TrustyKeymaster (-2)'"),
    'vendor.vibrator-1-0': (
        '/etc/init/android.hardware.vibrator@1.0-service.rc',
        'vibrator (/sys/class/timed_output/vibrator, /sys/class/leds/vibrator)',
        "'Vibrator device does not exist', 'Could not get passthrough implementation', exit status 1"),
    'vendor.refnotify': (
        '/etc/init/refnotify.rc', 'modem SIPC channel /dev/spipe_lte8',
        "'RefNotify open /dev/spipe_lte8 failed', exit status 1"),
    'vendor.rpmbproxy': (
        '/etc/init/storageproxyd_androidp.rc', 'RPMB partition and Trusty IPC',
        "storageproxyd 'unable (2) to open rpmb device /dev/block/mmcblk0rpmb', exit status 1"),
    'vendor.nsproxy': (
        '/etc/init/storageproxyd_androidp.rc', 'Trusty IPC (/dev/trusty-ipc-dev0)',
        "storageproxyd 'failed (-2) to connect to storage server', exit status 1"),
    'vendor.tsupplicant': (
        '/etc/init/tsupplicant.rc', 'TEE firmware supplicant (Trusty)',
        'exits with status 0 after every start and is restarted (not oneshot)'),
}
QUIET_COMMENT = '    # K706 NEXT A10_EMU quiet-services (W-39 B, testbench only): hardware not modelled, not started'
QUIET_OPTIONS = ('    disabled', '    oneshot')    # oneshot (W-41): a service revived by class_restart stays down
SECTION_WORDS = ('service', 'on', 'import')

# W-43: the timeout of the Android Watchdog of system_server, in the AOT code of services.jar
WATCHDOG_ODEX = '/system/framework/oat/arm64/services.odex'     # path inside the system image (system-as-root)
WATCHDOG_JAR = '/system/framework/services.jar'
WATCHDOG_ORIGINALS = {WATCHDOG_ODEX: '8866690209c93cec62e064ed088f5ebe7be7a58039feb8e4561fcb1a8f6d4300',
                      WATCHDOG_JAR: '180b0b2bb94f9472438a77cca406443a65a1453504516a230f6e4d047f2b0fc3'}
WATCHDOG_CLASS = 'Lcom/android/server/Watchdog;'
WATCHDOG_SITES = ('<init>()V', 'addThread(Landroid/os/Handler;)V')    # one MOVZ #60000 each
WATCHDOG_DEFAULT_MS = 60000           # Watchdog.DEFAULT_TIMEOUT (AOSP Android 10: DB ? 10 * 1000 : 60 * 1000)
WATCHDOG_CHECK_INTERVAL_MS = 30000    # CHECK_INTERVAL, a constant of its own in run(): left unchanged
WATCHDOG_MULTIPLIER = 5.0             # default (authorisation of 19 December 2026: start at about 5x, 300 s)
WATCHDOG_WAIT_MAX_OFFSET = 40         # HandlerChecker.mWaitMax, written by the constructor inlined in <init>
WATCHDOG_CHECKERS = 7                 # foreground, main, ui, i/o, display, animation, surface animation

# W-39 C: net.core.wmem_default raised before /init (ramdisk) and restored on early-init (vendor)
SOCKBUF_PROGRAM = 'k706-sockbuf'                    # Emulation/guest/build.py program name
SOCKBUF_BOOTARG = 'rdinit=/k706-sockbuf'
SOCKBUF_VENDOR_BINARY = '/bin/k706-sockbuf'
SOCKBUF_VENDOR_RC = '/etc/init/k706-a10emu-sockbuf.rc'
SOCKBUF_TEMPLATES = {SOCKBUF_VENDOR_BINARY: ('/bin/awk', 0o100755, 0, 2000, 'u:object_r:vendor_file:s0'),
                     SOCKBUF_VENDOR_RC: ('/etc/init/refnotify.rc', 0o100644, 0, 0,
                                         'u:object_r:vendor_configs_file:s0')}
SOCKBUF_WMEM = 8388608                # K706_WMEM of k706_sockbuf.c
SOCKBUF_KERNEL_DEFAULT = 229376       # net.core.wmem_default of the original kernel, as the shim measured it before
SOCKBUF_RC = ('# K706 NEXT A10_EMU init-sockbuf (W-39 C): testbench only, not part of the original firmware.\n'
              '# /k706-sockbuf raised net.core.wmem_default before /init started, so the socket pair that init\n'
              '# creates in StartPropertyService() has a larger send buffer. Every socket created from here on\n'
              '# gets the kernel default again.\n'
              'on early-init\n'
              f'    write /proc/sys/net/core/wmem_default {SOCKBUF_KERNEL_DEFAULT}\n'
              '    write /dev/kmsg "<6>k706-sockbuf: early-init restored net.core.wmem_default '
              f'{SOCKBUF_KERNEL_DEFAULT}"\n')

# W-46: touch bridge of the interactive demo
TOUCH_PROGRAM = 'k706-touchd'
TOUCH_VENDOR_BINARY = '/bin/k706-touchd'
TOUCH_VENDOR_RC = '/etc/init/k706-a10emu-touch.rc'
TOUCH_TTY = '/dev/ttyS3'
TOUCH_SIZE = (1280, 720)              # logical display of the K706 (720x1280 panel, persist.sys.qf.sf.hwrotation=90)
TOUCH_TEMPLATES = {TOUCH_VENDOR_BINARY: SOCKBUF_TEMPLATES[SOCKBUF_VENDOR_BINARY],
                   TOUCH_VENDOR_RC: SOCKBUF_TEMPLATES[SOCKBUF_VENDOR_RC]}
TOUCH_RC = ('# K706 NEXT A10_EMU touch-bridge (W-46, interactive demo): testbench only, not part of the original\n'
            '# firmware. k706-touchd reads the testbench input UART (-machine k706,touch-bridge=on) and replays the\n'
            '# mouse and keyboard of the QEMU window on uinput devices (a touchscreen and a key device).\n'
            f'service vendor.k706-touchd /vendor/bin/k706-touchd {TOUCH_TTY} {TOUCH_SIZE[0]} {TOUCH_SIZE[1]} 0\n'
            '    class late_start\n'
            '    user root\n'
            '    group root input\n'
            '    seclabel u:r:shell:s0\n'
            '    disabled\n'
            '\n'
            'on property:sys.boot_completed=1\n'
            '    start vendor.k706-touchd\n')

# W-47 A: PermissionController request timeout (KNOWN_ISSUES 63), AOT code of the boot image
PERMCTRL_OAT = '/system/framework/arm64/boot-framework.oat'
PERMCTRL_JAR = '/system/framework/framework.jar'
PERMCTRL_ORIGINALS = {PERMCTRL_OAT: '37d2b03494a675eaa0e9698c2d6fbd485741655f07538f14af73ce26e7c94faa',
                      PERMCTRL_JAR: '7a04de392596a883046e9e725b57c08b37f146b317c1900856e8153256d11e60'}
PERMCTRL_CLASS = 'Landroid/permission/PermissionControllerManager$RemoteService;'
PERMCTRL_METHOD = 'getRemoteRequestMillis()J'
PERMCTRL_DEFAULT_MS = 30000           # MESSAGE_TIMEOUT_MILLIS of the original framework (const-wide/16 #0x7530)
PERMCTRL_DEX_CODE = '160030751000'    # const-wide/16 v0, #0x7530; return-wide v0
PERMCTRL_AOT_WORDS = (0xD28EA600, 0xD65F03C0)    # movz x0, #0x7530; ret
PERMCTRL_MULTIPLIER = 20.0            # default (authorisation of 20 December 2026, same scale as the Watchdog)

# W-47 B: boot animation off (the original bootanimation exits when debug.sf.nobootanimation is set)
BOOTANIM_VENDOR_RC = '/etc/init/k706-a10emu-bootanim.rc'
BOOTANIM_TEMPLATES = {BOOTANIM_VENDOR_RC: SOCKBUF_TEMPLATES[SOCKBUF_VENDOR_RC]}
BOOTANIM_PROPERTY = 'debug.sf.nobootanimation'
BOOTANIM_RC = ('# K706 NEXT A10_EMU bootanim-off (W-47 B): testbench only, not part of the original firmware.\n'
               '# The original /system/bin/bootanimation reads debug.sf.nobootanimation and exits at once when it\n'
               '# is set, so init.svc.bootanim goes to stopped and SurfaceFlinger composes nothing until the\n'
               '# launcher: SwiftShader no longer renders the animation on the emulated CPUs.\n'
               'on early-init\n'
               f'    setprop {BOOTANIM_PROPERTY} 1\n')

ADAPTATIONS = {
    'gralloc-linear': {
        'task': 'W-37', 'option': 'A',
        'summary': 'GPU capability of both original Mali gralloc copies without AFBC basic (0x188f -> 0x188d)',
        'files': sorted('/vendor' + path for path in GRALLOC_COPIES),
        'reason': 'SwiftShader fills the AFBC-allocated client target linearly; the original HWC commits it as '
                  'AFBC and nothing is presented (E-S3-AFBC-FBTARGET). The capabilities are build constants '
                  '(E-S3-AFBC-POLICY) and no property changes them (E-S3-AFBC-PROPS)',
        'effect': 'GPU-to-DPU RGBA8888 buffers become linear (internal format 0x1); on the device they are AFBC',
    },
    'quiet-services': {
        'task': 'W-39', 'option': 'B (W-41: oneshot)',
        'summary': 'six vendor services whose hardware is not modelled are marked disabled and oneshot',
        'files': sorted({'/vendor' + rc for rc, _, _ in QUIET_SERVICES.values()}),
        'services': {name: {'rc': '/vendor' + rc, 'missing_hardware': hardware, 'stock_failure': failure}
                     for name, (rc, hardware, failure) in QUIET_SERVICES.items()},
        'reason': 'their restart loops make init set init.svc.* properties continuously, which drives the '
                  'deadlock of the original init property service (E-S3-INIT-DEADLOCK, E-S3-RESTART-STORM); '
                  'class_restart starts disabled services again, so oneshot keeps a revived one from looping '
                  '(E-A10-CLASSRESTART)',
        'effect': 'the six services are not started by class_start; a class_restart can start each once, after '
                  'which it stays stopped; no STOCK run ever had them working',
    },
    'watchdog-scale': {
        'task': 'W-43', 'option': 'configurable multiplier (default 5)',
        'summary': 'Watchdog.DEFAULT_TIMEOUT of system_server 60000 ms -> 60000 x multiplier, rounded up to one '
                   'MOVZ (5: 327680 ms) in the two AOT sites of the original services.odex',
        'files': [WATCHDOG_ODEX],
        'reason': 'under TCG the CPU-bound last start-up phase of system_server outlasts the 60 s Watchdog, '
                  'which kills system_server before boot completes (E-A10-WATCHDOG)',
        'effect': 'the Watchdog dumps stacks at half and kills system_server at the full scaled timeout instead '
                  'of 30 s / 60 s; CHECK_INTERVAL stays 30 s; the Watchdog is never disabled',
    },
    'init-sockbuf': {
        'task': 'W-39', 'option': 'C',
        'summary': 'net.core.wmem_default 8 MiB before /init (ramdisk rdinit shim), kernel default restored on '
                   'early-init (vendor rc), probe program in /vendor/bin',
        'files': sorted('/vendor' + path for path in SOCKBUF_TEMPLATES) + ['ramdisk:/k706-sockbuf'],
        'reason': 'the property thread of the original init blocks when the send buffer of its socket pair to '
                  'the main thread is full while the main thread waits for it (KNOWN_ISSUES 53, '
                  'E-S3-INIT-DEADLOCK); class_restart of a whole class fills it (E-A10-CLASSRESTART)',
        'effect': "init's property socket pair queues 36.5x more messages (10,923 instead of 299 of 128 bytes) "
                  'before the deadlock can occur; the defect itself is unchanged; sockets created after early-init '
                  'have the original default (229376)',
    },
    'touch-bridge': {
        'task': 'W-46', 'option': 'interactive demo',
        'summary': 'uinput touchscreen and keys fed by the testbench input UART (k706-touchd, started on '
                   'sys.boot_completed); stock.py adds -machine k706,touch-bridge=on and its device-tree node',
        'files': sorted('/vendor' + path for path in TOUCH_TEMPLATES),
        'reason': 'the original I2C touch controller has no model; the demo needs mouse interaction',
        'effect': 'Android sees a touchscreen k706-testbench-touch (1280x720 logical coordinates) and a key '
                  'device instead of the original touch controller; nothing else changes',
    },
    'permctrl-timeout': {
        'task': 'W-47', 'option': 'A (configurable multiplier, default 20)',
        'summary': 'PermissionControllerManager request timeout 30000 ms -> 30000 x multiplier, rounded up to one '
                   'MOVZ (20: 655360 ms), in the AOT code of the original arm64 boot-framework.oat',
        'files': [PERMCTRL_OAT],
        'reason': 'under TCG forking the PermissionController process alone takes 28 s; the 30 s request of '
                  'PermissionPolicyService times out and Android 10 crashes system_server on purpose '
                  '(KNOWN_ISSUES 63, E-A10-BOOT7, E-A10-PERMCTRL-TIMEOUT)',
        'effect': 'every PermissionControllerManager request of 64-bit processes (system_server) waits up to the '
                  'scaled timeout; the timeout and the crash on timeout stay; the dex bytecode (interpreter path) '
                  'and the 32-bit boot image keep 30 s',
    },
    'bootanim-off': {
        'task': 'W-47', 'option': 'B',
        'summary': 'debug.sf.nobootanimation=1 on early-init (new vendor rc): the original bootanimation exits '
                   'at once',
        'files': sorted('/vendor' + path for path in BOOTANIM_TEMPLATES),
        'reason': 'SurfaceFlinger and bootanimation render the animation with SwiftShader and take 43 % of the '
                  'four vCPUs (E-A10-BOOT6); the original vendor rescue reboots after 600 counted seconds of '
                  'running boot animation (KNOWN_ISSUES 61)',
        'effect': 'no boot animation on the bench (black scan-out until the launcher); init.svc.bootanim stops, so '
                  'the boot-animation branch of system_rescue no longer counts; its system_server branch stays',
    },
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse(selection):
    """Canonical tuple of adaptation names from 'all', '' or a comma-separated list."""
    if not selection:
        return ()
    names = list(ADAPTATIONS) if selection == 'all' else [name.strip() for name in selection.split(',')
                                                          if name.strip()]
    unknown = [name for name in names if name not in ADAPTATIONS]
    require(not unknown, f'unknown adaptation(s) {unknown}; choose from {list(ADAPTATIONS)} or all')
    return tuple(name for name in ADAPTATIONS if name in names)


def tag(selected):
    return '+'.join(selected)


def settings_for(selected, settings=None):
    """The settings that shape the selected adaptations ({} when none applies, so older layers keep their
    identity)."""
    settings = settings or {}
    result = {}
    if 'watchdog-scale' in selected:
        result['watchdog_multiplier'] = float(settings.get('watchdog_multiplier') or WATCHDOG_MULTIPLIER)
    if 'permctrl-timeout' in selected:
        result['permctrl_multiplier'] = float(settings.get('permctrl_multiplier') or PERMCTRL_MULTIPLIER)
    return result


# ---------------------------------------------------------------- the two edits
def service_block(lines, service):
    """(header index, [stripped option lines]) of the one definition of `service` in .rc lines."""
    pattern = re.compile(r'service\s+' + re.escape(service) + r'\s+\S')
    headers = [index for index, line in enumerate(lines) if pattern.match(line.strip())]
    require(len(headers) == 1, f'{service}: {len(headers)} definitions')
    options = []
    for line in lines[headers[0] + 1:]:
        stripped = line.strip()
        if stripped.split(' ', 1)[0] in SECTION_WORDS:
            break
        if stripped and not stripped.startswith('#'):
            options.append(stripped)
    return headers[0], options


def quiet_rc(content, services):
    """(new .rc bytes, insertions): QUIET_COMMENT and QUIET_OPTIONS right after each service header."""
    lines = content.decode('utf-8').split('\n')
    inserted = []
    for service in services:
        header, options = service_block(lines, service)
        require('disabled' not in options, f'{service} is already disabled')
        require(not any(option.startswith('interface ') for option in options),
                f'{service} declares an interface: hwservicemanager could still start it')
        added = [QUIET_COMMENT] + [option for option in QUIET_OPTIONS if option.strip() not in options]
        lines[header + 1:header + 1] = added
        inserted.append({'service': service, 'header_line': header + 1, 'header': lines[header].strip(),
                         'lines_added': [line.strip() for line in added]})
    return '\n'.join(lines).encode('utf-8'), inserted


def quiet_state(content):
    """{service name: (disabled?, oneshot?)} for every service defined in .rc bytes."""
    lines = content.decode('utf-8', 'replace').split('\n')
    result = {}
    for line in lines:
        words = line.strip().split()
        if len(words) >= 3 and words[0] == 'service':
            options = service_block(lines, words[1])[1]
            result[words[1]] = ('disabled' in options, 'oneshot' in options)
    return result


def apply_gralloc_linear(views, settings):
    fs = views['vendor']
    records = []
    for path, original in GRALLOC_COPIES.items():
        data = fs.read(fs.inode(fs.lookup(path)))
        require(sha256(data) == original, f'/vendor{path} is not the original gralloc')
        patched, patches, before = afbc.with_gpu_capability(data, GPU_CAPS_LINEAR)
        after = afbc.analyse(patched) if data[4] == 2 else afbc.analyse_arm32(patched)
        require(before['caps']['gpu'] == GPU_CAPS_ORIGINAL, f'/vendor{path}: unexpected GPU capabilities')
        require(after['caps'] == {'gpu': GPU_CAPS_LINEAR, 'dpu': before['caps']['dpu']},
                f'/vendor{path}: capabilities after the patch {after["caps"]}')
        require(after['rgba8888_gpu_to_dpu_internal_format'] == f'{afbc.HAL_PIXEL_FORMAT_RGBA_8888:#x}',
                f'/vendor{path}: GPU-to-DPU RGBA8888 still {after["rgba8888_gpu_to_dpu_internal_format"]}')
        changed_words = {word for word, value in after['capability_words'].items()
                         if before['capability_words'].get(word) != value}
        gpu_word = before['ip_dispatch'][1][0]
        require(changed_words == {gpu_word}, f'/vendor{path}: capability words changed {changed_words}')
        changed_bytes = [index for index in range(len(data)) if data[index] != patched[index]]
        require(len(changed_bytes) == len(patches), f'/vendor{path}: {len(changed_bytes)} bytes changed')
        fs.rewrite_file(path, patched)
        records.append({'path': '/vendor' + path, 'bytes': len(data), 'sha256_before': original,
                        'sha256_after': sha256(patched), 'isa': 'A64' if data[4] == 2 else 'Thumb-2',
                        'instructions_patched': patches, 'bytes_changed': len(changed_bytes),
                        'gpu_capability_word': gpu_word,
                        'gpu_caps': [f'{GPU_CAPS_ORIGINAL:#x}', f'{GPU_CAPS_LINEAR:#x}'],
                        'dpu_caps': f"{before['caps']['dpu']:#x}",
                        'rgba8888_gpu_to_dpu': [before['rgba8888_gpu_to_dpu_internal_format'],
                                                after['rgba8888_gpu_to_dpu_internal_format']]})
    return records


def apply_quiet_services(views, settings):
    fs = views['vendor']
    by_file = {}
    for service, (path, _, _) in QUIET_SERVICES.items():
        by_file.setdefault(path, []).append(service)
    records = []
    for path, services in by_file.items():
        before = fs.read(fs.inode(fs.lookup(path)))
        after, inserted = quiet_rc(before, services)
        fs.rewrite_file(path, after)
        records.append({'path': '/vendor' + path, 'services': services, 'bytes_before': len(before),
                        'bytes_after': len(after), 'sha256_before': sha256(before), 'sha256_after': sha256(after),
                        'inserted': inserted})
    return records


# ---------------------------------------------------------------- W-43 watchdog-scale
def scaled_timeout(base_ms, multiplier, label):
    """(hw, imm16, milliseconds): the smallest timeout >= base_ms x multiplier that one A64 MOVZ can load."""
    require(1 <= multiplier <= 60, f'{label} multiplier {multiplier} outside 1..60')
    target = math.ceil(round(base_ms * multiplier, 3))                 # no ceil of float noise (1.09 -> 65400)
    if target <= 0xFFFF:
        return 0, target, target
    imm16 = -(-target // 0x10000)
    return 1, imm16, imm16 << 16


def watchdog_timeout(multiplier):
    """(hw, imm16, milliseconds): the smallest timeout >= 60000 x multiplier that one A64 MOVZ can load."""
    return scaled_timeout(WATCHDOG_DEFAULT_MS, multiplier, 'watchdog')


def movz_fields(word):
    """(sf, hw, imm16, rd) of an A64 MOVZ word."""
    require(word & 0x7F800000 == 0x52800000, f'{word:#010x} is not a MOVZ')
    return word >> 31, (word >> 21) & 3, (word >> 5) & 0xFFFF, word & 31


def movz_with(word, hw, imm16):
    """The same MOVZ (width and destination register kept) loading imm16 << (16 * hw)."""
    sf, _, _, _ = movz_fields(word)
    require(sf == 1 or hw < 2, 'a 32-bit MOVZ shifts by 0 or 16 only')
    return (word & ~(0x3 << 21 | 0xFFFF << 5)) | hw << 21 | imm16 << 5


def movz_text(word):
    sf, hw, imm16, rd = movz_fields(word)
    return f"movz {'x' if sf else 'w'}{rd}, #{imm16:#x}" + (f', lsl #{16 * hw}' if hw else '') + \
        f'  ; {imm16 << (16 * hw)}'


def wait_max_stores(data, start, size, register):
    """Number of `str x<register>, [xN, #40]` (64-bit STR, unsigned offset) in a code range."""
    count = 0
    for offset in range(start, start + size, 4):
        word, = struct.unpack_from('<I', data, offset)
        if word & 0xFFC00000 == 0xF9000000 and word & 31 == register and \
                (word >> 10) & 0xFFF == WATCHDOG_WAIT_MAX_OFFSET // 8:
            count += 1
    return count


def watchdog_sites(odex, dexes):
    """{method: (file offset, word, method record)} of the MOVZ #60000 in Watchdog's AOT code, plus the number of
    MOVZ #30000 (CHECK_INTERVAL) in run(); refuses any other MOVZ #60000 in the class."""
    methods = oatinfo.class_methods(odex, dexes, WATCHDOG_CLASS)
    sites, interval = {}, None
    for item in methods:
        if item['code_offset'] is None:
            continue
        found = oatinfo.movz_sites(odex, item['code_offset'], item['code_size'], WATCHDOG_DEFAULT_MS)
        if found:
            require(item['method'] in WATCHDOG_SITES and len(found) == 1,
                    f"Watchdog.{item['method']}: unexpected MOVZ #60000 {found}")
            sites[item['method']] = (found[0][0], found[0][1], item)
        if item['method'] == 'run()V':
            interval = len(oatinfo.movz_sites(odex, item['code_offset'], item['code_size'],
                                              WATCHDOG_CHECK_INTERVAL_MS))
    require(sorted(sites) == sorted(WATCHDOG_SITES), f'Watchdog timeout sites found: {sorted(sites)}')
    offset, word, item = sites['<init>()V']
    stores = wait_max_stores(odex, offset, item['code_offset'] + item['code_size'] - offset, word & 31)
    require(stores == WATCHDOG_CHECKERS, f'Watchdog.<init>: {stores} mWaitMax stores of the timeout register')
    return sites, interval


def file_block(fs, path, offset):
    """Physical block of byte `offset` of a file."""
    logical = offset // BLOCK
    for first, physical, count in fs.extents(fs.inode(fs.lookup(path))):
        if first <= logical < first + count:
            return physical + logical - first
    raise ext4edit.Ext4Error(f'{path}: byte {offset} in a hole')


def apply_watchdog_scale(views, settings):
    system = views['system']
    files = {}
    for path, original in WATCHDOG_ORIGINALS.items():
        files[path] = system.read(system.inode(system.lookup(path)))
        require(sha256(files[path]) == original, f'{path} is not the original file')
    odex = files[WATCHDOG_ODEX]
    oat = oatinfo.Oat(odex)
    sites, interval = watchdog_sites(odex, dexinfo.from_bytes(files[WATCHDOG_JAR], 'services.jar'))
    multiplier = settings['watchdog_multiplier']
    hw, imm16, timeout = watchdog_timeout(multiplier)
    patched = bytearray(odex)
    records, edges = [], []
    for method in WATCHDOG_SITES:
        offset, word, item = sites[method]
        new = movz_with(word, hw, imm16)
        struct.pack_into('<I', patched, offset, new)
        edges.append(offset)
        records.append({'method': f'com.android.server.Watchdog.{method}', 'code_offset': item['code_offset'],
                        'code_size': item['code_size'], 'file_offset': offset, 'word_before': f'{word:#010x}',
                        'word_after': f'{new:#010x}', 'before': movz_text(word), 'after': movz_text(new),
                        'bytes_changed': sum(a != b for a, b in zip(odex[offset:offset + 4],
                                                                    patched[offset:offset + 4])),
                        'block': file_block(system, WATCHDOG_ODEX, offset)})
    cursor = 0
    for offset in sorted(edges) + [len(odex)]:      # everything outside the two words is the original
        require(patched[cursor:offset] == odex[cursor:offset], 'bytes outside the two sites changed')
        cursor = offset + 4
    system.rewrite_file(WATCHDOG_ODEX, bytes(patched))
    return [{'partition': 'system', 'path': WATCHDOG_ODEX, 'bytes': len(odex), 'sha256_before': sha256(odex),
             'sha256_after': sha256(patched), 'jar': {'path': WATCHDOG_JAR, 'sha256': sha256(files[WATCHDOG_JAR])},
             'oat': {'version': oat.header['version'].decode('ascii', 'replace').strip('\0'),
                     'stored_checksum': f"{oat.header['checksum']:#010x}",
                     'compiler_filter': oat.store.get('compiler-filter')},
             'multiplier': multiplier, 'timeout_ms': [WATCHDOG_DEFAULT_MS, timeout],
             'waited_half_ms': [WATCHDOG_DEFAULT_MS // 2, timeout // 2],
             'check_interval_ms': WATCHDOG_CHECK_INTERVAL_MS, 'check_interval_sites_in_run': interval,
             'handler_checkers_in_init': WATCHDOG_CHECKERS, 'sites': records,
             'bytes_changed': sum(item['bytes_changed'] for item in records),
             'blocks': sorted({item['block'] for item in records})}]


# ---------------------------------------------------------------- new vendor files (W-39 C, W-46)
def create_vendor_files(vendor, items, templates):
    """Create new vendor files [(path, content)] with mode, owner and SELinux label of their templates."""
    records = []
    for path, content in items:
        template, mode, uid, gid, label = templates[path]
        number = vendor.lookup(template)
        template_inode = vendor.inode(number)
        require(ext4edit.selinux_label(template_inode) == label, f'/vendor{template}: unexpected SELinux label')
        try:
            vendor.lookup(path)
        except ext4edit.Ext4Error:
            pass
        else:
            raise RuntimeError(f'/vendor{path} already exists')
        folder, name = path.rsplit('/', 1)
        created, first, blocks = vendor.create_file(folder, name, content, number, mode=mode, uid=uid, gid=gid)
        records.append({'path': '/vendor' + path, 'created': True, 'inode': created, 'first_block': first,
                        'blocks': blocks, 'bytes': len(content), 'sha256_before': None,
                        'sha256_after': sha256(content), 'mode': oct(mode), 'uid': uid, 'gid': gid,
                        'selinux': label, 'template': '/vendor' + template})
    return records


def program_record(stamp):
    return {key: stamp[key] for key in ('source', 'source_sha256', 'compiler', 'compile_flags', 'link_flags',
                                        'bytes', 'sha256')}


def apply_init_sockbuf(views, settings):
    binary, stamp = guest.program(SOCKBUF_PROGRAM)
    records = create_vendor_files(views['vendor'], ((SOCKBUF_VENDOR_BINARY, binary),
                                                    (SOCKBUF_VENDOR_RC, SOCKBUF_RC.encode('ascii'))),
                                  SOCKBUF_TEMPLATES)
    records[0]['program'] = program_record(stamp)
    records[1]['content'] = SOCKBUF_RC
    return records


def apply_touch_bridge(views, settings):
    binary, stamp = guest.program(TOUCH_PROGRAM)
    records = create_vendor_files(views['vendor'], ((TOUCH_VENDOR_BINARY, binary),
                                                    (TOUCH_VENDOR_RC, TOUCH_RC.encode('ascii'))),
                                  TOUCH_TEMPLATES)
    records[0]['program'] = program_record(stamp)
    records[1]['content'] = TOUCH_RC
    return records


def newc(name, data, mode, inode):
    """One cpio 'newc' entry (uid/gid 0, mtime 0, one link)."""
    fields = (inode, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0)
    entry = b'070701' + ''.join(f'{value:08X}' for value in fields).encode('ascii') + name.encode('ascii') + b'\0'
    entry += b'\0' * (-len(entry) % 4)
    return entry + data + b'\0' * (-len(data) % 4)


def ramdisk_with_sockbuf(ramdisk, *, portable=False):
    """(ramdisk, record): the original gzip cpio unchanged, zero padding to 4 bytes, then a second gzip cpio
    holding /k706-sockbuf (0755). The kernel unpacks concatenated archives in order (zero bytes between them are
    skipped); the boot argument SOCKBUF_BOOTARG makes it the first process."""
    require(ramdisk[:2] == b'\x1f\x8b', 'the original ramdisk is not gzip')
    load = guest.portable_program if portable else guest.program
    binary, stamp = load(SOCKBUF_PROGRAM)
    archive = newc(SOCKBUF_VENDOR_BINARY.rsplit('/', 1)[1], binary, 0o100755, 1) + newc('TRAILER!!!', b'', 0, 0)
    compressed = gzip.compress(archive, compresslevel=9, mtime=0)
    require(gzip.decompress(compressed) == archive, 'appended archive does not round-trip')
    padding = b'\0' * (-len(ramdisk) % 4)
    result = ramdisk + padding + compressed
    return result, {'adaptation': 'init-sockbuf', 'original_bytes': len(ramdisk), 'original_sha256': sha256(ramdisk),
                    'bytes': len(result), 'sha256': sha256(result), 'padding': len(padding),
                    'appended': {'path': '/k706-sockbuf', 'mode': '0100755', 'gzip_bytes': len(compressed),
                                 'cpio_bytes': len(archive), 'program_sha256': stamp['sha256'],
                                 'program_source_sha256': stamp['source_sha256'], 'compiler': stamp['compiler']},
                    'bootarg': SOCKBUF_BOOTARG}


def dex_method_code(dexes, descriptor, method):
    """Hex of the instructions of one method of a class in a list of dexinfo.Dex."""
    for dex in dexes:
        for entry in dex.classes():
            if entry['name'] != descriptor:
                continue
            for index, _, code_offset in dex.methods(entry['class_data']):
                if dex.method(index).split('->', 1)[1] == method:
                    insns, = struct.unpack_from('<I', dex.data, code_offset + 12)
                    return dex.data[code_offset + 16:code_offset + 16 + 2 * insns].hex()
    raise RuntimeError(f'{descriptor}->{method} not found')


def apply_permctrl_timeout(views, settings):
    system = views['system']
    files = {}
    for path, original in PERMCTRL_ORIGINALS.items():
        files[path] = system.read(system.inode(system.lookup(path)))
        require(sha256(files[path]) == original, f'{path} is not the original file')
    image = files[PERMCTRL_OAT]
    oat = oatinfo.Oat(image)
    dexes = dexinfo.from_bytes(files[PERMCTRL_JAR], 'framework.jar')
    require(dex_method_code(dexes, PERMCTRL_CLASS, PERMCTRL_METHOD) == PERMCTRL_DEX_CODE,
            f'{PERMCTRL_METHOD}: unexpected dex bytecode')
    methods = {item['method']: item for item in oatinfo.class_methods(image, dexes, PERMCTRL_CLASS)}
    item = methods[PERMCTRL_METHOD]
    require(item['code_offset'] is not None and item['code_size'] == 8, f'{PERMCTRL_METHOD}: no 8-byte AOT code')
    offset = item['code_offset']
    words = struct.unpack_from('<II', image, offset)
    require(words == PERMCTRL_AOT_WORDS, f'{PERMCTRL_METHOD}: AOT code {[hex(w) for w in words]}')
    sites = oatinfo.movz_sites(image, offset, item['code_size'], PERMCTRL_DEFAULT_MS)
    require(sites == [(offset, PERMCTRL_AOT_WORDS[0])], f'{PERMCTRL_METHOD}: MOVZ sites {sites}')
    multiplier = settings['permctrl_multiplier']
    hw, imm16, timeout = scaled_timeout(PERMCTRL_DEFAULT_MS, multiplier, 'permctrl')
    word = PERMCTRL_AOT_WORDS[0]
    new = movz_with(word, hw, imm16)
    patched = bytearray(image)
    struct.pack_into('<I', patched, offset, new)
    require(patched[:offset] == image[:offset] and patched[offset + 4:] == image[offset + 4:],
            'bytes outside the site changed')
    system.rewrite_file(PERMCTRL_OAT, bytes(patched))
    site = {'method': PERMCTRL_CLASS[1:-1].replace('/', '.') + '.' + PERMCTRL_METHOD,
            'code_offset': offset, 'code_size': item['code_size'], 'file_offset': offset,
            'word_before': f'{word:#010x}', 'word_after': f'{new:#010x}', 'before': movz_text(word),
            'after': movz_text(new), 'bytes_changed': sum(a != b for a, b in zip(image[offset:offset + 4],
                                                                                 patched[offset:offset + 4])),
            'block': file_block(system, PERMCTRL_OAT, offset)}
    return [{'partition': 'system', 'path': PERMCTRL_OAT, 'bytes': len(image), 'sha256_before': sha256(image),
             'sha256_after': sha256(patched), 'jar': {'path': PERMCTRL_JAR, 'sha256': sha256(files[PERMCTRL_JAR]),
                                                      'dex_code': PERMCTRL_DEX_CODE},
             'oat': {'version': oat.header['version'].decode('ascii', 'replace').strip('\0'),
                     'stored_checksum': f"{oat.header['checksum']:#010x}",
                     'compiler_filter': oat.store.get('compiler-filter')},
             'multiplier': multiplier, 'timeout_ms': [PERMCTRL_DEFAULT_MS, timeout], 'sites': [site],
             'bytes_changed': site['bytes_changed'], 'blocks': [site['block']],
             'not_changed': ['dex bytecode of framework.jar (interpreter path)',
                             '/system/framework/arm/boot-framework.oat (32-bit processes)']}]


def apply_bootanim_off(views, settings):
    records = create_vendor_files(views['vendor'], ((BOOTANIM_VENDOR_RC, BOOTANIM_RC.encode('ascii')),),
                                  BOOTANIM_TEMPLATES)
    records[0]['content'] = BOOTANIM_RC
    return records


APPLY = {'gralloc-linear': apply_gralloc_linear, 'quiet-services': apply_quiet_services,
         'watchdog-scale': apply_watchdog_scale, 'init-sockbuf': apply_init_sockbuf,
         'touch-bridge': apply_touch_bridge, 'permctrl-timeout': apply_permctrl_timeout,
         'bootanim-off': apply_bootanim_off}
SYSTEM_ADAPTATIONS = ('watchdog-scale', 'permctrl-timeout')


# ---------------------------------------------------------------- plan, layer, verification
def partition_pieces(super_path, meta, name):
    return [(super_path, start * profiles.SECTOR, sectors * profiles.SECTOR)
            for start, sectors in lpmeta.partition_extents(meta, name)]


def partition_block_offset(meta, name, block):
    """Byte offset inside super of logical block `block` of partition `name` under `meta`."""
    sector, cursor = block * BLOCK // profiles.SECTOR, 0
    for start, sectors in lpmeta.partition_extents(meta, name):
        if sector < cursor + sectors:
            return (start + sector - cursor) * profiles.SECTOR
        cursor += sectors
    raise RuntimeError(f'{name} block {block} beyond the partition')


def plan(selected, settings=None):
    """Writes of the adaptation layer as merged [(eMMC offset, bytes)], the change record and expectations."""
    require(selected, 'no adaptation selected')
    settings = settings_for(selected, settings)
    super_path, super_offset, _ = profiles.super_region()
    _, _, meta, _, _ = profiles.read_metadata(super_path)
    new_meta, _ = profiles.plan_metadata(meta, super_path)
    fs, _ = profiles.build_vendor(new_meta, super_path)
    system = None
    try:
        profile_blocks = dict(fs.overlay)
        expected_before = fs.manifest()                  # the STOCK_SWIFTSHADER vendor tree
        views = {'vendor': fs}
        if any(name in SYSTEM_ADAPTATIONS for name in selected):
            system = ext4edit.Ext4(ext4edit.FileBlocks(partition_pieces(super_path, new_meta, 'system')))
            views['system'] = system
            system_before = system.check()
            require(system_before['ok'], f'original system fails the consistency check: {system_before}')
        changes = {name: APPLY[name](views, settings) for name in selected}
        check = fs.check()
        require(check['ok'], f'adapted vendor fails the consistency check: {check}')
        writes = []
        for block in sorted(fs.overlay):
            previous = profile_blocks.get(block)
            if previous is None:
                previous = fs.source(block)
            if fs.overlay[block] != previous:
                writes.append((super_offset + profiles.vendor_block_offset(new_meta, block), fs.overlay[block]))
        expected_after = fs.manifest()
        system_record = None
        if system is not None:
            system_check = system.check()
            require(system_check['ok'], f'adapted system fails the consistency check: {system_check}')
            system_blocks = [block for block in sorted(system.overlay) if system.overlay[block] != system.source(block)]
            planned = {block for name in selected if name in SYSTEM_ADAPTATIONS
                       for item in changes[name] for block in item['blocks']}
            require(set(system_blocks) == planned, f'system blocks written {system_blocks}, planned {sorted(planned)}')
            for block in system_blocks:
                writes.append((super_offset + partition_block_offset(new_meta, 'system', block),
                               system.overlay[block]))
            system_record = {'blocks_written': system_blocks, 'check_before': system_before,
                             'check_after': system_check,
                             'view': 'original system partition (LP metadata of STOCK_SWIFTSHADER, same start)'}
    finally:
        fs.source.close()
        if system is not None:
            system.source.close()
    changed = sorted(path for path in expected_after if expected_after[path] != expected_before.get(path))
    created = sorted('/vendor' + path for path in expected_after if path not in expected_before)
    system_changed = sorted(item['path'] for name in selected if name in SYSTEM_ADAPTATIONS for item in changes[name])
    record = {'configuration': CONFIGURATION, 'adaptations': list(selected), 'changes': changes,
              'settings': settings, 'changed_paths': sorted(['/vendor' + path for path in changed] + system_changed),
              'created_paths': created, 'blocks_written': len(writes), 'vendor_check': check,
              'base_view': 'STOCK_SWIFTSHADER vendor (Emulation/graphics/profiles.py)'}
    if system_record:
        record['system'] = system_record
    return profiles.merge(writes), record, new_meta, expected_before, expected_after


SHORT_NAMES = {'gralloc-linear': 'gl', 'quiet-services': 'qs', 'watchdog-scale': 'wd', 'init-sockbuf': 'sb',
               'touch-bridge': 'tb', 'permctrl-timeout': 'pc', 'bootanim-off': 'ba'}
MAX_LAYER_PATH = 240                  # qemu-img on Windows fails beyond MAX_PATH (260 characters)


def layer_paths(selected, backing, content_sha256):
    """Layer and stamp paths; the content digest in the name keeps every earlier layer (and the states saved
    above it) intact when the change set evolves. A name that would make the path too long for Windows tools
    uses the short adaptation codes of SHORT_NAMES (the stamp lists the full names)."""
    stem = f'{LAYER_PREFIX}{tag(selected)}-{content_sha256[:8]}-on-{Path(backing).stem}'
    if len(str(LAYERS / f'{stem}.qcow2')) > MAX_LAYER_PATH:
        short = '+'.join(SHORT_NAMES[name] for name in selected)
        stem = f'{LAYER_PREFIX}{short}-{content_sha256[:8]}-on-{Path(backing).stem}'
    return LAYERS / f'{stem}.qcow2', LAYERS / f'{stem}.json'


def gfx_identity():
    """content_sha256 the current code gives the STOCK_SWIFTSHADER layer (its vendor view is adapted here)."""
    runs, _, _ = profiles.plan()
    return profiles.content_digest(runs)


def build(selected, backing, backing_identity, force=False, settings=None):
    """Create (or reuse) the adaptation layer above `backing`; returns its verified stamp."""
    selected = parse(','.join(selected)) if not isinstance(selected, str) else parse(selected)
    backing = Path(backing)
    require(backing.is_file(), f'{backing} does not exist')
    settings = settings_for(selected, settings)
    runs, record, new_meta, expected_before, expected_after = plan(selected, settings)
    layer, stamp = layer_paths(selected, backing, profiles.content_digest(runs))
    identity = {'configuration': CONFIGURATION, 'adaptations': list(selected),
                'content_sha256': profiles.content_digest(runs), 'backing': str(backing),
                'backing_identity': backing_identity}
    if settings:
        identity['settings'] = settings
    if layer.exists() and stamp.is_file() and not force:
        previous = json.loads(stamp.read_text(encoding='utf-8'))
        if all(previous.get(key) == value for key, value in identity.items()) and \
                previous.get('layer_sha256') == emmc.file_sha256(layer):
            return previous
    LAYERS.mkdir(parents=True, exist_ok=True)
    if layer.exists():
        os.chmod(layer, stat.S_IREAD | stat.S_IWRITE)
        layer.unlink()
    started = time.monotonic()
    emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', backing, layer)
    with tempfile.TemporaryDirectory(dir=BASE / 'Local' / 'tmp') as folder:
        for index, (offset, data) in enumerate(runs):
            raw = Path(folder) / f'run{index}.raw'
            raw.write_bytes(data)
            emmc.qemu_img('convert', '-n', '-f', 'raw', raw, '--target-image-opts',
                          emmc.region(layer, offset, len(data)))
    result = dict(identity, layer=str(layer), runs=[[offset, len(data)] for offset, data in runs],
                  record=record, motivation={name: ADAPTATIONS[name] for name in selected},
                  build_s=round(time.monotonic() - started, 1),
                  utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    result['verification'] = verify(layer, runs, new_meta, record, expected_before, expected_after)
    require(result['verification']['ok'], f"adaptation layer verification failed: {result['verification']}")
    os.chmod(layer, stat.S_IREAD)
    result['layer_sha256'] = emmc.file_sha256(layer)
    stamp.write_bytes((json.dumps(result, indent=1) + '\n').encode('utf-8'))
    return result


def verify(layer, runs, new_meta, record, expected_before, expected_after):
    """Independent read-back through the whole qcow2 chain: allocation, LP metadata, the whole vendor tree and
    every changed system file."""
    from Emulation import datafs
    problems = []
    mapping = json.loads(emmc.qemu_img('map', '--output=json', layer))
    top = [(item['start'], item['start'] + item['length']) for item in mapping
           if item.get('depth') == 0 and item.get('data')]
    allowed = set()
    for offset, data in runs:
        allowed.update(range(offset // CLUSTER, -(-(offset + len(data)) // CLUSTER)))
    stray = [span for span in top
             if any(index not in allowed for index in range(span[0] // CLUSTER, -(-span[1] // CLUSTER)))]
    if stray:
        problems.append(f'layer allocates outside the planned writes: {stray[:4]}')
    image = datafs.Qcow2(layer)
    try:
        super_path, super_offset, _ = profiles.super_region()
        geometry = lpmeta.read_geometry(image.read(super_offset, lpmeta.RESERVED + 2 * lpmeta.GEOMETRY_SIZE))
        offsets = lpmeta.slot_offsets(geometry)
        head = image.read(super_offset, offsets[-1] + geometry['metadata_max_size'])
        count = geometry['metadata_slot_count']
        active = [lpmeta.parse(head, offsets[profiles.ACTIVE_SLOT]),
                  lpmeta.parse(head, offsets[count + profiles.ACTIVE_SLOT])]
        if any(copy != new_meta for copy in active):
            problems.append('LP metadata slot 0 differs from the STOCK_SWIFTSHADER layout')

        def reader(name):
            pieces = lpmeta.partition_extents(active[0], name)

            def read_block(number):
                sector, cursor = number * BLOCK // profiles.SECTOR, 0
                for start, sectors in pieces:
                    if sector < cursor + sectors:
                        return image.read(super_offset + (start + sector - cursor) * profiles.SECTOR, BLOCK)
                    cursor += sectors
                raise ext4edit.Ext4Error(f'block {number} beyond {name}')
            return read_block

        vendor = ext4edit.Ext4(reader('vendor'))
        system = ext4edit.Ext4(reader('system')) if 'system' in record else None
        check = vendor.check()
        if not check['ok']:
            problems.append(f'vendor check: {check["problems"]}')
        system_check = system.check() if system else None
        if system_check and not system_check['ok']:
            problems.append(f'system check: {system_check["problems"]}')
        after = vendor.manifest()
        readback = {}
        for name, items in record['changes'].items():
            for item in items:
                if item.get('partition') == 'system':
                    data = system.read(system.inode(system.lookup(item['path'])))
                else:
                    data = vendor.read(vendor.inode(vendor.lookup(item['path'][len('/vendor'):])))
                readback[item['path']] = data
                if sha256(data) != item['sha256_after']:
                    problems.append(f"{item['path']}: read-back content differs from the plan")
    finally:
        image.close()
    if after != expected_after:
        problems.append('vendor tree read back differs from the planned tree')
    vendor_changed = ['/vendor' + path for path in after if after[path] != expected_before.get(path)]
    system_changed = [item['path'] for items in record['changes'].values() for item in items
                      if item.get('partition') == 'system']
    changed = sorted(vendor_changed + system_changed)
    created = sorted('/vendor' + path for path in set(after) - set(expected_before))
    if changed != record['changed_paths'] or created != record.get('created_paths', []) or \
            set(expected_before) - set(after):
        problems.append(f'unexpected vendor changes: {changed[:8]} created {created[:8]}')
    checks = {}
    if 'gralloc-linear' in record['changes']:
        for item in record['changes']['gralloc-linear']:
            data = readback[item['path']]
            report = afbc.analyse(data) if data[4] == 2 else afbc.analyse_arm32(data)
            checks[item['path']] = report['rgba8888_gpu_to_dpu_internal_format']
            if checks[item['path']] != '0x1':
                problems.append(f"{item['path']}: read-back GPU-to-DPU format {checks[item['path']]}")
    if 'quiet-services' in record['changes']:
        for item in record['changes']['quiet-services']:
            state = quiet_state(readback[item['path']])
            checks[item['path']] = state
            if not all(state.get(service) == (True, True) for service in item['services']):
                problems.append(f"{item['path']}: services not disabled and oneshot {state}")
    for name in ('watchdog-scale', 'permctrl-timeout'):
        for item in record['changes'].get(name, ()):
            data = readback[item['path']]
            words = {}
            for site in item['sites']:
                word, = struct.unpack_from('<I', data, site['file_offset'])
                words[site['method']] = movz_text(word)
                if f'{word:#010x}' != site['word_after']:
                    problems.append(f"{item['path']}: {site['method']} reads back {word:#010x}")
            checks[item['path']] = words
    for name in ('init-sockbuf', 'touch-bridge', 'bootanim-off'):
        for item in record['changes'].get(name, ()):
            entry = after.get(item['path'][len('/vendor'):])
            checks[item['path']] = entry and {'mode': entry[0], 'uid': entry[1], 'gid': entry[2],
                                              'selinux': entry[5]}
            if not entry or (entry[0], entry[1], entry[2], entry[5]) != (item['mode'], item['uid'], item['gid'],
                                                                       item['selinux']):
                problems.append(f"{item['path']}: read-back attributes {entry and entry[:3]}")
    return {'ok': not problems, 'problems': problems, 'top_layer_ranges': len(top), 'entries': len(after),
            'changed': changed, 'created': created, 'vendor_check': check, 'system_check': system_check,
            'readback_checks': checks}


# ---------------------------------------------------------------- where the layer goes
def layer_on_state(selected, state_name, force=False, settings=None):
    """Adaptation layer above a saved STOCK device state (warm boot); the state is verified first."""
    image, description = emmc.load_state(state_name)
    require(not description.get('adaptations'), f'state {state_name} is already {CONFIGURATION}')
    gfx = [layer for layer in description['layers'] if Path(layer['path']).name.startswith('stock-gfx-swiftshader-')]
    require(len(gfx) == 1, f'state {state_name} is not above a STOCK_SWIFTSHADER layer')
    gfx_stamp = json.loads(Path(gfx[0]['path']).with_suffix('.json').read_text(encoding='utf-8'))
    require(gfx_stamp['content_sha256'] == gfx_identity(),
            'the STOCK_SWIFTSHADER layer below the state is not the one this code builds')
    identity = {'state': state_name, 'state_sha256': description['sha256'],
                'gfx_content_sha256': gfx_stamp['content_sha256']}
    return build(selected, image, identity, force=force, settings=settings)


def layer_cold(selected, userdata, force=False, settings=None):
    """Adaptation layer above the STOCK_SWIFTSHADER layer of a synthetic userdata fixture (cold boot)."""
    gfx = profiles.build(GRAPHICS, userdata)
    identity = {'gfx_layer': gfx['layer'], 'gfx_content_sha256': gfx['content_sha256'],
                'gfx_backing_content_sha256': gfx.get('backing_content_sha256')}
    return build(selected, gfx['layer'], identity, force=force, settings=settings)


def summary(stamp):
    """Short description of a layer stamp for run results."""
    return {'configuration': CONFIGURATION, 'adaptations': stamp['adaptations'], 'layer': stamp['layer'],
            'layer_sha256': stamp.get('layer_sha256'), 'content_sha256': stamp['content_sha256'],
            'backing': stamp['backing'], 'settings': stamp.get('settings', {}),
            'changed_paths': stamp['record']['changed_paths'],
            'changes_sha256': sha256(json.dumps(stamp['record']['changes'], sort_keys=True).encode())}


# ---------------------------------------------------------------- STOCK baseline integrity
def baseline_inputs():
    """Every STOCK input this configuration builds on, with the way its identity is taken."""
    inputs = [('firmware', emmc.LOCAL / 'Firmware.zip'), ('emmc-base', emmc.BASE_IMAGE)]
    inputs += [('emmc-layer', path) for path in sorted(emmc.STORE.glob('stock-*'))]
    inputs += [('state', path) for path in sorted(emmc.STATES.glob(f'{emmc.STATE_PREFIX}*'))]
    return inputs


def baseline():
    """SHA-256 manifest of the STOCK inputs plus the original files the adaptations derive from."""
    from Emulation import stock
    started = time.monotonic()
    files = {}
    for kind, path in baseline_inputs():
        files[str(path.relative_to(BASE))] = {'kind': kind, 'bytes': path.stat().st_size,
                                              'sha256': emmc.file_sha256(path)}
    image, ramdisk = stock.load_stock()
    derived = {'kernel Image (boot.img)': sha256(image), 'ramdisk rd.gz (boot.img)': sha256(ramdisk)}
    start, length = afbc.swiftshader.stored_member(emmc.LOCAL / 'Firmware.zip', 'raw/vendor.img')
    vendor = ext4edit.Ext4(ext4edit.FileBlocks([(emmc.LOCAL / 'Firmware.zip', start, length)]))
    try:
        for path in list(GRALLOC_COPIES) + sorted({rc for rc, _, _ in QUIET_SERVICES.values()}):
            derived['/vendor' + path] = sha256(vendor.read(vendor.inode(vendor.lookup(path))))
    finally:
        vendor.source.close()
    start, length = afbc.swiftshader.stored_member(emmc.LOCAL / 'Firmware.zip', 'raw/system.img')
    system = ext4edit.Ext4(ext4edit.FileBlocks([(emmc.LOCAL / 'Firmware.zip', start, length)]))
    try:
        for path in sorted(WATCHDOG_ORIGINALS) + sorted(PERMCTRL_ORIGINALS) + ['/system/bin/init']:
            derived['system:' + path] = sha256(system.read(system.inode(system.lookup(path))))
    finally:
        system.source.close()
    states = {item['name']: item['sha256'] for item in emmc.list_states()}
    return {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'files': files, 'derived': derived,
            'states_recorded': states, 'seconds': round(time.monotonic() - started, 1)}


def compare_baselines(before, after):
    """[differences] between two baseline manifests (files present in both and the derived hashes)."""
    problems = []
    for name, entry in before['files'].items():
        other = after['files'].get(name)
        if other is None:
            problems.append(f'{name}: missing')
        elif (other['bytes'], other['sha256']) != (entry['bytes'], entry['sha256']):
            problems.append(f'{name}: changed')
    for name, value in before['derived'].items():
        if after['derived'].get(name) != value:
            problems.append(f'{name}: changed')
    for name, value in before['states_recorded'].items():
        if after['states_recorded'].get(name) != value:
            problems.append(f'state {name}: record changed')
    return problems


def receipt(kind, payload):
    import zipfile
    name = f'{RECEIPT_PREFIX}/{kind}-{time.time_ns()}/{kind}.json'
    with zipfile.ZipFile(emmc.LOCAL / 'S3.zip', 'a', zipfile.ZIP_DEFLATED) as out:
        out.writestr(name, json.dumps(payload, indent=1))
    return name


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='A10_EMU adaptation layers (not STOCK)')
    commands = parser.add_subparsers(dest='command', required=True)
    describe = commands.add_parser('describe', help='list the adaptations and their reasons')
    describe.add_argument('--json', action='store_true')
    layer = commands.add_parser('build', help='build and verify an adaptation layer')
    layer.add_argument('--adapt', default='all')
    where = layer.add_mutually_exclusive_group(required=True)
    where.add_argument('--state', help='saved STOCK device state to stack on (warm boot)')
    where.add_argument('--userdata', help='synthetic userdata fixture of a cold boot (ext4, ext4-silent, ...)')
    layer.add_argument('--force', action='store_true')
    layer.add_argument('--watchdog-multiplier', type=float, default=WATCHDOG_MULTIPLIER,
                       help='watchdog-scale: Watchdog timeout = 60 s x this, rounded up to one MOVZ (default 5)')
    layer.add_argument('--permctrl-multiplier', type=float, default=PERMCTRL_MULTIPLIER,
                       help='permctrl-timeout: PermissionController request timeout = 30 s x this, rounded up to one '
                            'MOVZ (default 20)')
    snapshot = commands.add_parser('baseline', help='SHA-256 manifest of the STOCK inputs')
    snapshot.add_argument('--output', type=Path, required=True)
    snapshot.add_argument('--compare', type=Path, help='earlier manifest to compare with')
    options = parser.parse_args(argv)
    if options.command == 'describe':
        print(json.dumps(ADAPTATIONS, indent=1) if options.json else
              '\n'.join(f"{name}: {item['task']} option {item['option']} - {item['summary']}"
                        for name, item in ADAPTATIONS.items()))
        return 0
    if options.command == 'build':
        selected = parse(options.adapt)
        settings = {'watchdog_multiplier': options.watchdog_multiplier,
                    'permctrl_multiplier': options.permctrl_multiplier}
        result = layer_on_state(selected, options.state, options.force, settings) if options.state else \
            layer_cold(selected, options.userdata, options.force, settings)
        receipt('layer', result)
        print(json.dumps({key: result.get(key) for key in ('layer', 'layer_sha256', 'content_sha256', 'build_s',
                                                           'settings')} |
                         {'changed': result['verification']['changed'],
                          'created': result['verification'].get('created'),
                          'checks': result['verification']['readback_checks'],
                          'ok': result['verification']['ok']}, indent=1))
        return 0
    manifest = baseline()
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    verdict = {'files': len(manifest['files']), 'seconds': manifest['seconds']}
    if options.compare:
        verdict['differences'] = compare_baselines(json.loads(options.compare.read_text(encoding='utf-8')),
                                                   manifest)
    receipt('baseline', dict(manifest, verdict=verdict))
    print(json.dumps(verdict, indent=1))
    return 1 if verdict.get('differences') else 0


if __name__ == '__main__':
    sys.exit(main())
