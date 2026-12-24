#!/usr/bin/env python3
"""Initialize a paused, diskless GICv2 VM on a Linux ARM64 KVM host."""

import argparse
import json
import os
from pathlib import Path
import platform
from queue import Empty, Queue
import subprocess
from threading import Thread
from time import monotonic


MACHINES = {'host': 'virt,gic-version=2', 'k706': 'k706,el3=off,gic-version=2'}
COMMANDS = ('qmp_capabilities', 'query-kvm', 'query-status', 'quit')


def qmp_dialogue(incoming, output, remaining):
    def receive(expected=None):
        while True:
            line = incoming.get(timeout=remaining())
            if line is None:
                raise ValueError('incomplete QMP dialogue (QEMU closed its output)')
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError('non-object QMP message')
            if 'event' in message:
                continue
            if expected is None and 'QMP' in message:
                return message['QMP']
            if (expected is None or message.get('id') != expected or 'error' in message
                    or not isinstance(message.get('return'), dict)):
                raise ValueError(f'unexpected QMP reply for {expected or "greeting"}')
            return message['return']

    receive()
    replies = {}
    for name in COMMANDS:
        output.write(json.dumps({'execute': name, 'id': name}) + '\n')
        output.flush()
        replies[name] = receive(name)
    return replies


def exchange(argv, timeout):
    deadline = monotonic() + timeout
    incoming = Queue()

    def remaining():
        return max(0.0, deadline - monotonic())

    def read_output(stream):
        try:
            for line in stream:
                incoming.put(line)
        finally:
            incoming.put(None)

    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          encoding='utf-8', errors='replace') as child:
        reader = Thread(target=read_output, args=(child.stdout,), daemon=True)
        reader.start()
        try:
            replies = qmp_dialogue(incoming, child.stdin, remaining)
            if child.wait(timeout=remaining()):
                raise ValueError(f'QEMU exited {child.returncode}')
            return replies
        except (Empty, subprocess.TimeoutExpired) as exc:
            raise ValueError(f'QEMU did not complete the paused KVM probe within {timeout} s') from exc
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            reader.join()


def probe(qemu, machine, cpus):
    argv = [str(qemu), '-machine', MACHINES[machine], '-accel', 'kvm', '-cpu', 'host',
            '-smp', str(cpus), '-m', '256M', '-nodefaults', '-no-user-config', '-nic', 'none',
            '-display', 'none', '-serial', 'none', '-monitor', 'none', '-S', '-qmp', 'stdio']
    replies = exchange(argv, timeout=20)
    kvm = replies['query-kvm']
    if kvm.get('present') is not True or kvm.get('enabled') is not True:
        raise ValueError('QMP did not confirm that KVM was enabled')
    status = replies['query-status']
    if status.get('running') is not False or status.get('status') not in ('prelaunch', 'paused'):
        raise ValueError('QMP did not confirm that the VM was paused')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('machine', choices=MACHINES)
    parser.add_argument('--qemu', required=True)
    parser.add_argument('--cpus', type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    if platform.system() != 'Linux' or platform.machine() not in ('aarch64', 'arm64'):
        parser.exit(1, 'FAIL: this probe requires Linux ARM64\n')
    if not os.access(Path('/dev/kvm'), os.R_OK | os.W_OK):
        parser.exit(1, 'FAIL: /dev/kvm is not readable and writable by the current user\n')
    try:
        probe(args.qemu, args.machine, args.cpus)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'FAIL: {exc}\n')
    print(f'PASS: {MACHINES[args.machine]}, KVM enabled, {args.cpus} vCPU configured, VM paused and closed')


if __name__ == '__main__':
    main()
