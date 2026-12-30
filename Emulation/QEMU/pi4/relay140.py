from pathlib import Path
import model08 as model, runner08 as runtime
import hashlib
import json
payload = Path('v08.bin').read_bytes()
# The digest is private: Local/firmware-digests.json of the bench, as for probe_uboot.py.
recorded = json.loads(Path('Local/firmware-digests.json').read_text(encoding='utf-8'))['caros/mcu-v08.22.bin']
if hashlib.sha256(payload).hexdigest() != recorded:
    raise SystemExit('v08.bin is not the known carOS MCU file')
model.EXPECTED = recorded
model.firmware = lambda: payload

import os
import socket
import sys
import time
from Automotive.qf import Decoder

os.chdir(sys.argv[1])
vm = runtime.Machine()
vm.advance(5200000)
assert vm.main and vm.end == 'budget' and not vm.unknown
uart = vm.uarts[0]
assert uart.cr[0] & 5 == 5
rx = Decoder('tx')
received = 0
sent = 0
frames_in = 0
frames_out = 0
last = 0

def write_state(status):
    snapshot = dict(
        state=status,
        main=vm.main,
        tick=vm.instructions,
        fromAndroid=received,
        toAndroid=sent,
        commands=frames_in,
        responses=frames_out,
        queued=len(uart.queued),
        rxErrors=len(rx.errors),
        txErrors=len(uart.decoder.errors),
        unsupported=len(vm.unknown),
        overrun=uart.overrun,
        issue=vm.reason,
        tim3Gate=vm.timers[runtime.TIM3].gate_writes,
        tim1=vm.timers[runtime.TIM1].status(),
        tim1Accesses=vm.mmio_histogram.get(hex(runtime.TIM1), 0),
        gateWrites=vm.timers[runtime.TIM14].gate_writes,
        location=vm.unknown[-1][1:5] if vm.unknown else None,
    )
    Path('mcu.tmp').write_text(json.dumps(snapshot))
    Path('mcu.tmp').replace('mcu.json')

write_state('ready')
with socket.socket(socket.AF_UNIX) as channel:
    channel.settimeout(2)
    for attempt in range(600):
        if Path('mcu.sock').exists():
            channel.connect('mcu.sock')
            break
        time.sleep(0.25)
    else:
        raise TimeoutError('UART not connected')
    write_state('connected')
    uart.tx.clear()
    uart.frames.clear()
    while True:
        if not uart.queued and uart.rx is None:
            try:
                import select
                if select.select([channel], [], [], 0)[0]:
                    buf = channel.recv(512)
                    if not buf:
                        break
                    received += len(buf)
                    frames_in += len(rx.push(buf))
                    uart.inject(bytearray(buf), vm.instructions)
            except BlockingIOError:
                pass
        vm.advance(24000)
        if vm.end != 'budget':
            write_state('stopped')
            raise RuntimeError(vm.reason or vm.end)
        if uart.tx:
            channel.sendall(uart.tx)
            sent += len(uart.tx)
            uart.tx.clear()
            frames_out += len(uart.frames)
            uart.frames.clear()
        for port in vm.uarts:
            for entries in [port.read_bytes, port.tx_writes, port.read_log, port.input_packets]:
                if len(entries) > 1024:
                    entries.clear()
        if time.monotonic() - last > 5:
            write_state('running')
            last = time.monotonic()
        time.sleep(0.015)
    write_state('disconnected')
