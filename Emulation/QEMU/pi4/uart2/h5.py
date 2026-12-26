"""K706 UART2, H5 link layer only. No fictitious controller identity or pairing.

Optional peer for QEMU's local uart2.sock. Negotiates window 1 without CRC,
then stops at the first HCI packet, which needs an actual controller model.
"""
import socket
import sys
from collections import Counter
from pathlib import Path

SYNC = bytes.fromhex('01 7e')
SYNC_RSP = bytes.fromhex('02 7d')
CONFIG = bytes.fromhex('03 fc')
CONFIG_RSP = bytes.fromhex('04 7b')


def encode(payload):
    if not 2 <= len(payload) <= 3:
        raise ValueError('link control size')
    kind = len(payload) << 4 | 15
    raw = bytes([0, kind, 0, 255 - kind]) + payload
    return b'\xc0' + raw.replace(b'\xdb', b'\xdb\xdd').replace(b'\xc0', b'\xdb\xdc') + b'\xc0'


class Peer:
    def __init__(self):
        self.state = 'sync'
        self.partial = None
        self.escaped = False
        self.count = Counter()
        self.first_hci = None
        self.responded = self.accepted = False

    def feed(self, data):
        out = bytearray()
        for n in data:
            if n == 192:
                if self.escaped:
                    self.count['bad_escape'] += 1
                elif self.partial:
                    out.extend(self.packet(bytes(self.partial)))
                self.partial = bytearray()
                self.escaped = False
            elif self.partial is not None:
                if self.escaped:
                    self.escaped = False
                    if n not in (220, 221, 222, 223):
                        self.partial = None
                        self.count['bad_escape'] += 1
                        continue
                    n = (192, 219, 17, 19)[n - 220]
                elif n == 219:
                    self.escaped = True
                    continue
                if len(self.partial) >= 4101:
                    self.partial = None
                    self.count['oversize'] += 1
                else:
                    self.partial.append(n)
        return bytes(out)

    def packet(self, raw):
        if len(raw) < 4 or sum(raw[:4]) & 255 != 255:
            self.count['bad_header'] += 1
            return b''
        first, second, third = raw[:3]
        payload = raw[4:]
        if first & 64 or len(payload) != (third << 4 | second >> 4):
            self.count['crc_or_length'] += 1
            return b''
        if second & 15 != 15:
            if (self.state == 'active' and second & 15 == 1 and first & 128
                    and len(payload) >= 3 and len(payload) == 3 + payload[2]):
                if self.first_hci is None:
                    self.first_hci = int.from_bytes(payload[:2], 'little')
                self.count['hci_command'] += 1
            else:
                self.count['unhandled'] += 1
            return b''
        if first & 0x87:
            self.count['bad_link'] += 1
            return b''
        if payload == SYNC:
            self.count['sync'] += 1
            self.responded = self.accepted = False
            self.state = 'config'
            return encode(SYNC_RSP) + encode(SYNC)
        if self.state == 'sync':
            self.count['premature'] += 1
            return b''
        if payload == SYNC_RSP:
            return encode(CONFIG + b'\x01')
        if len(payload) not in (2, 3):
            self.count['bad_link'] += 1
            return b''
        if payload[:2] == CONFIG:
            if len(payload) == 3 and not payload[2] & 7:
                self.count['window_zero'] += 1
                return b''
            self.responded = True
            if self.accepted:
                self.state = 'active'
            return encode(CONFIG_RSP + b'\x01') + (b'' if self.accepted else encode(CONFIG + b'\x01'))
        if payload[:2] == CONFIG_RSP and payload[2:] == b'\x01':
            self.accepted = True
            if self.responded:
                self.state = 'active'
            return b''
        self.count['unsupported_config_or_control'] += 1
        return b''


def observe():
    peer = Peer()
    path = Path('uart2.sock')
    if not path.is_socket():
        raise RuntimeError('run from the directory containing QEMU uart2.sock')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as uart:
        uart.settimeout(30)
        uart.connect(str(path))
        while peer.first_hci is None:
            incoming = uart.recv(4096)
            if not incoming:
                break
            reply = peer.feed(incoming)
            if reply:
                uart.sendall(reply)
    print(peer.state, dict(peer.count), 'HCI opcode:', peer.first_hci)
    return peer.first_hci is not None


if __name__ == '__main__':
    sys.exit(0 if observe() else 1)
