"""One-shot post-boot recovery for the K706 carOS VM; no ADB or physical USB."""
import json
import os
from pathlib import Path
import socket
import sys
import time


def console(command):
    data = ('\x15' + command + '\n').encode()
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(5)
        channel.connect('tty.sock')
        for i in range(0, len(data), 12):
            channel.sendall(data[i:i+12])
            time.sleep(0.22)
        time.sleep(1)


def tail():
    with open('console.log', 'rb') as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 32768))
        return stream.read()


def recover(run):
    os.chdir(run)
    args = json.loads(Path('args.json').read_text())
    if not {'carOS-16-K706-KVM', 'usb-tablet,port=1', 'usb-kbd,port=2'} <= set(args):
        raise ValueError('Wrong VM or input devices')
    if not any(x.startswith('unix:tty.sock,') for x in args):
        raise ValueError('No private guest console')
    if not any(x.endswith('/uart2/qemu-gl-bt') for x in args):
        raise ValueError('Wrong QEMU profile')
    pid = Path('vm.pid').read_text().strip()
    if not pid.isdecimal() or not Path('/proc', pid).is_dir():
        raise ValueError('Guest not running')
    for _ in range(90):
        if not Path('vm.pid').exists() or Path('vm.pid').read_text().strip() != pid:
            return
        if b'console:/' in tail() and Path('tty.sock').is_socket():
            break
        time.sleep(2)
    else:
        raise TimeoutError('No guest shell')
    # Wait for Android, never interact with an actual lock screen.
    token = 'P4' + str(time.monotonic_ns())
    def check(command, label):
        marker = token + label
        console(command + ' && echo ' + token + '""' + label)
        time.sleep(2)
        return marker.encode() in tail()
    for i in range(24):
        if check('test "$(getprop sys.boot_completed)" = 1', 'READY' + str(i)):
            break
        time.sleep(8)
    else:
        raise TimeoutError('Android did not finish booting')
    time.sleep(8)
    # Rebind only the failed emulated OHCI, and only when both HID devices are absent.
    failed = b'ohci-platform 70f00000.usb: HC died' in Path('console.log').read_bytes()
    if failed:
        console('d=/sys/bus/platform/drivers/ohci-platform; '
                'if test -L $d/70f00000.usb && ! grep -q "QEMU USB" /proc/bus/input/devices; '
                'then echo 70f00000.usb >$d/unbind && echo 70f00000.usb >$d/bind; fi')
        time.sleep(3)
    # A zero-window session is distinct from the 1 px auto-hide window.
    bar = 'dev.breitzke.id9leiste/.BarService'
    console('if dumpsys -t 4 window policy | grep -q "mIsShowing=false" && '
            'dumpsys -t 4 window | grep -q "numWindow=0 .*mPackageName=dev.breitzke.id9leiste" && '
            'dumpsys -t 4 activity services dev.breitzke.id9leiste | grep -q "ServiceRecord.*BarService"; '
            'then am stopservice -n ' + bar + ' && sleep 1 && am startservice -n ' + bar + '; fi')
    time.sleep(5)
    tablet = check('grep -q "QEMU USB Tablet" /proc/bus/input/devices', 'TABLET')
    window = check('dumpsys -t 5 window | grep -q "numWindow=[1-9].*mPackageName=dev.breitzke.id9leiste"', 'BAR')
    print('USB tablet:', tablet, 'Bar window:', window, flush=True)
    if not tablet or not window:
        raise SystemExit(1)


if __name__ == '__main__':
    recover(sys.argv[1])
