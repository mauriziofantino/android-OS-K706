#!/usr/bin/env python3
"""QTest for the UNISOC SDHC r11p1 DMA paths, using a synthetic RAM-backed eMMC."""
import argparse
import os
import subprocess

BASE = 0x71400000
RAM = 0x90000000
BOOT_AREAS = 2 * 4 * 1024 * 1024
USER_AREA = 4 * 1024 * 1024 * 1024
LBA = 4096
TRANSFER_COMPLETE = 0x0002
DMA_INTERRUPT = 0x0008
ERROR_INTERRUPT = 0x8000
ADDR64 = 1 << 29

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('program')
options = parser.parse_args()

card = os.memfd_create('emmc')
log = os.memfd_create('log')
os.ftruncate(card, BOOT_AREAS + USER_AREA)
pattern = b''.join(bytes([block + 1, offset]) for block in range(32) for offset in range(256))
os.pwrite(card, pattern, BOOT_AREAS + LBA * 512)

machine = subprocess.Popen(
    ['timeout', '-k', '1', '20', options.program, '-machine', 'k706,el3=off',
     '-accel', 'qtest', '-qtest', 'stdio', '-m', '2560', '-display', 'none',
     '-nodefaults', '-no-user-config', '-nic', 'none',
     '-drive', f'if=sd,index=0,format=raw,file=/proc/self/fd/{card}'],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, pass_fds=[card])


def qtest(text):
    machine.stdin.write((text + '\n').encode())
    machine.stdin.flush()
    for line in machine.stdout:
        if line.startswith(b'OK'):
            return line.split()[1:]
        if line.startswith((b'FAIL', b'ERR')):
            raise RuntimeError(line)
    raise RuntimeError('QEMU closed: ' + os.pread(log, 2000, 0).decode(errors='replace'))


def read(offset, size='l'):
    return int(qtest(f'read{size} {BASE + offset:#x}')[0], 16)


def write(offset, value, size='l'):
    qtest(f'write{size} {BASE + offset:#x} {value:#x}')


def memory(address, length):
    return bytes.fromhex(qtest(f'read {address:#x} {length:#x}')[0].decode()[2:])


def store(address, data):
    qtest(f'write {address:#x} {len(data):#x} 0x{data.hex()}')


def send(index, argument, flags, transfer=0):
    write(0x30, 0xffffffff)
    write(0x08, argument)
    write(0x0c, transfer | ((index << 8 | flags) << 16))
    return read(0x30)


def address(value):
    write(0x58, value & 0xffffffff)
    write(0x5c, value >> 32)


def start_sdma(index, first, blocks, transfer, boundary=0):
    write(0x28, 0, 'b')
    address(first)
    write(0x04, boundary << 12 | 512, 'w')
    write(0x00, blocks)
    return send(index, LBA, 0x3a, transfer)


def finish():
    status = read(0x30)
    assert status & TRANSFER_COMPLETE and not status & (DMA_INTERRUPT | ERROR_INTERRUPT), hex(status)
    assert not read(0x24) & 0x303
    send(12, 0, 0x1b)


def pause_and_resume(expected, following):
    status = read(0x30)
    assert status & DMA_INTERRUPT and not status & (TRANSFER_COMPLETE | ERROR_INTERRUPT), hex(status)
    assert read(0x58) | read(0x5c) << 32 == expected
    write(0x30, DMA_INTERRUPT)
    left = read(0x00)
    write(0x58, following & 0xffffffff)
    assert read(0x00) == left and not read(0x30) & DMA_INTERRUPT, 'Resumed too early'
    write(0x5c, following >> 32)
    return left


try:
    write(0x34, 0x02ff003b)
    write(0x29, 0x0b, 'b')
    write(0x2c, 0x0001, 'w')
    write(0x2c, 0x0005, 'w')
    write(0x3c, ADDR64)
    send(0, 0, 0)
    send(1, 0x40ff8080, 0x02)
    assert read(0x10) & 0x80000000, 'Card not ready'
    send(2, 0, 0x09)
    send(3, 0x00010000, 0x1a)
    send(7, 0x00010000, 0x1b)

    # One block: the address must come from 0x58, not from the block count.
    store(RAM, b'\xa5' * 1024)
    start_sdma(17, RAM, 1, 0x13)
    finish()
    assert memory(RAM, 1024) == pattern[:512] + b'\xa5' * 512
    print('PASS single-block SDMA read')

    # 16 blocks, 4 KiB boundary, first address in the middle of a block.
    first, second, third = RAM + 0x10300, RAM + 0x20000, RAM + 0x30000
    store(RAM + 0x10000, b'\xa5' * 0x2000)
    start_sdma(18, first, 16, 0x33)
    assert pause_and_resume(RAM + 0x11000, second) == 10
    assert pause_and_resume(second + 0x1000, third) == 2
    finish()
    assert memory(first, 0xd00) + memory(second, 0x1000) + memory(third, 0x300) == pattern[:8192]
    assert memory(RAM + 0x11000, 0x1000) == b'\xa5' * 0x1000, 'Boundary crossed'
    print('PASS SDMA read: two pauses, split block, new addresses')

    fresh = bytes(byte ^ 0xff for byte in pattern[:8192])
    store(first, fresh[:0xd00])
    store(second, fresh[0xd00:0x1d00])
    store(third, fresh[0x1d00:])
    start_sdma(25, first, 16, 0x23)
    pause_and_resume(RAM + 0x11000, second)
    pause_and_resume(second + 0x1000, third)
    finish()
    around = os.pread(card, 8192 + 1024, BOOT_AREAS + LBA * 512 - 512)
    assert around == b'\0' * 512 + fresh + pattern[8192:8704]
    print('PASS SDMA write, neighbouring blocks unchanged')

    # A transfer ending exactly on the boundary completes without a pause.
    start_sdma(18, RAM + 0x40000, 8, 0x33)
    finish()
    assert memory(RAM + 0x40000, 4096) == fresh[:4096]
    print('PASS SDMA read ending on the boundary')

    # The 128-bit ADMA2 path used by the original Linux driver.
    table, target = RAM + 0x50000, RAM + 0x60000
    store(table, (0x23 | 4096 << 16).to_bytes(4, 'little') + target.to_bytes(8, 'little') + bytes(4))
    write(0x28, 0x10, 'b')
    address(table)
    write(0x04, 512, 'w')
    write(0x00, 8)
    send(18, LBA, 0x3a, 0x33)
    finish()
    assert memory(target, 4096) == fresh[:4096]
    print('PASS ADMA2 v4 read')
    print('PASS: digital DMA behaviour only')
finally:
    machine.stdin.close()
    machine.terminate()
    machine.wait(timeout=5)
