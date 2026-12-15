"""Transport-independent, evidence-limited QF UART framing. No hardware endpoint."""
from dataclasses import dataclass
from functools import reduce
import json
import operator
from pathlib import Path
from typing import Protocol

SPEC = json.loads(Path(__file__).with_name('QF05.json').read_text(encoding='utf-8'))
SYNC = {side: bytes.fromhex(SPEC[side]) for side in ('tx', 'rx')}
TRAILER = SPEC['trailer']
LIMIT = SPEC['body_lab_limit']


@dataclass(frozen=True)
class Frame:
    side: str
    body: bytes

    def encode(self):
        if self.side not in SYNC or not 2 <= len(self.body) <= LIMIT:
            raise ValueError('unsupported side/length under bench policy')
        checksum = reduce(operator.xor, self.body, 0)
        return SYNC[self.side] + bytes([len(self.body)]) + self.body + bytes([checksum, TRAILER])


class Decoder:
    """Fragment-safe. Keep a possible sync prefix, never split at an in-body FF."""
    def __init__(self, side):
        self.side = side
        self.sync = SYNC[side]
        self.buffer = bytearray()
        self.errors = []
        self.offset = 0

    def skip(self, count, reason=None):
        if reason:
            self.errors.append({'at': self.offset, 'reason': reason, 'count': count})
            self.errors = self.errors[-64:]
        del self.buffer[:count]
        self.offset += count

    def expire(self):
        if self.buffer:
            self.skip(len(self.buffer), 'timeout')

    def push(self, chunk):
        if len(chunk) > 4096:
            raise ValueError('read at most 4096 bytes per chunk')
        self.buffer.extend(chunk)
        frames = []
        while self.buffer:
            start = self.buffer.find(self.sync)
            if start < 0:
                keep = max((n for n in (2, 1) if self.buffer.endswith(self.sync[:n])), default=0)
                if keep < len(self.buffer):
                    self.skip(len(self.buffer) - keep, 'noise')
                break
            if start:
                self.skip(start, 'noise')
            if len(self.buffer) < 4:
                break
            size = self.buffer[3]
            if not 2 <= size <= LIMIT:
                self.skip(1, 'length')
                continue
            total = size + 6
            if len(self.buffer) < total:
                break
            body = bytes(self.buffer[4:4 + size])
            if self.buffer[total - 1] != TRAILER:
                self.skip(1, 'trailer')
                continue
            if reduce(operator.xor, body, 0) != self.buffer[total - 2]:
                self.skip(1, 'checksum')
                continue
            frames.append(Frame(self.side, body))
            self.skip(total)
        return frames


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...
    def read(self, limit: int) -> bytes: ...
    def reset(self) -> None: ...


class MemoryWire:
    def __init__(self):
        self.fifo = bytearray()

    def write(self, data):
        if len(self.fifo) + len(data) > 4096:
            raise BufferError('serial backlog')
        self.fifo.extend(data)

    def read(self, limit):
        if not 1 <= limit <= 4096:
            raise ValueError('read length')
        result = bytes(self.fifo[:limit])
        del self.fifo[:limit]
        return result

    def reset(self):
        self.fifo.clear()


def command(action, value=None):
    """Only Android-side factory methods with static evidence. No arbitrary command API."""
    states = {'boot_complete': 0, 'sleep': 1, 'wake': 2}
    if action in states:
        body = bytes((1, 0x10, states[action]))
    elif action == 'volume' and type(value) is int and 0 <= value <= 255:
        body = bytes((1, 0x83, value))
    elif action == 'mute' and type(value) is bool:
        # The factory increments a field but does not store the count in payload[1].
        body = bytes((1, 0x82, int(value), 0))
    else:
        raise ValueError('no evidenced serialization for action or value')
    return Frame('tx', body)


def describe(frame):
    body = frame.body
    if frame.side == 'tx':
        for key in ('boot_complete', 'sleep', 'wake'):
            if frame == command(key):
                return key, None
        if body[:2] == b'\x01\x83' and len(body) == 3:
            return 'volume', body[2]
        if body[:2] == b'\x01\x82' and len(body) == 4 and body[2] in (0, 1) and body[3] == 0:
            return 'mute', bool(body[2])
        if body[:1] == b'\x02' and len(body) == 2:
            return 'ack-candidate', body[1]
    return 'unknown', body.hex()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Offline hex packet analyzer, no port access')
    parser.add_argument('side', choices=['tx', 'rx'])
    parser.add_argument('hex_bytes')
    args = parser.parse_args()
    decoder = Decoder(args.side)
    packets = decoder.push(bytes.fromhex(args.hex_bytes))
    print(json.dumps({'packets': [dict(wire=f.encode().hex(), decoded=describe(f)) for f in packets],
                      'errors': decoder.errors, 'pending': len(decoder.buffer)}))
