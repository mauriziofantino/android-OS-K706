"""JVM cross-test and D8 Android bytecode generation. Not a platform build."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

from verify import DEV, LOCAL, digest, require

JBR = Path(os.environ['ProgramFiles']) / 'Android/Android Studio/jbr/bin'
SDK = Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk'
D8 = SDK / 'build-tools/36.0.0/lib/d8.jar'
LIB = SDK / 'platforms/android-35/android.jar'
SRC = DEV / 'Automotive/QfChannel.java'
TEST = DEV / 'Tests/CrossCheck.java'


def exercise_firmware(args, folder, log):
    """Pipe packets from the installed host JVM to the same constrained firmware transport."""
    import queue
    import threading
    sys.path.insert(0, str(DEV))
    from MCU.runtime import FirmwareLink, known
    from Automotive.qf import command

    adapter = FirmwareLink()
    process = subprocess.Popen([str(v) for v in args], cwd=folder, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=dict(os.environ, TMP=str(folder), TEMP=str(folder)))
    incoming = queue.Queue()

    def read():
        while True:
            byte = process.stdout.read(1)
            if not byte:
                incoming.put(None)
                return
            incoming.put(byte)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    serial = []
    try:
        for frame in [command('boot_complete'), command('volume', 12), command('mute', True)]:
            packet = bytearray()
            for _ in frame.encode():
                part = incoming.get(timeout=15)
                require(part is not None, 'unexpected JVM EOF')
                packet.extend(part)
            require(packet == frame.encode(), 'JVM and Python commands differ')
            adapter.write(bytes(packet))
            adapter.advance(330000)
            require(adapter.vm.end == 'budget', 'firmware halted')
            response = adapter.read(4096)
            serial.append({'ap': packet.hex(), 'firmware': response.hex()})
            process.stdin.write(len(response).to_bytes(2, 'big') + response)
            process.stdin.flush()
        require(process.wait(timeout=15) == 0, 'Java response checks failed')
        report = adapter.vm.report()
        require(report['firmware_sha256'] == known('mcu.bin') and not report['unsupported'], 'MCU trace')
        port = report['uart'][0]
        require(port['rx_consumed'] == ''.join(row['ap'] for row in serial), 'RX not consumed')
        require(port['tx'] == ''.join(row['firmware'] for row in serial), 'TX provenance')
        require(all(row[3] == 27 for row in port['rx_reads'] + port['tx_writes']), 'IRQ provenance')
        return report
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        thread.join(timeout=3)
        stderr = process.stderr.read().decode('utf-8', 'replace')
        log['runs'].append([[str(v) for v in args], process.returncode, serial, stderr])
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()


def build(live=False):
    report = None
    evidence = {'test': 'T-JAVA', 'target': 'host JVM + Android DEX', 'kernel': None, 'mcu': 'memory wire',
                'hardware': 'none', 'limitation': 'No ART, AOSP image or Soong build', 'runs': []}
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        scratch = Path(folder)
        def call(*args):
            argv = [str(arg) for arg in args]
            run = subprocess.run(argv, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True,
                                 env=dict(os.environ, TEMP=folder, TMP=folder), timeout=60, text=True)
            evidence['runs'].append([argv, run.returncode, run.stdout, run.stderr])
            require(run.returncode == 0, run.stderr)
            return run.stdout

        jvm = [JBR / 'java.exe', '-XX:-UsePerfData', '-Djava.io.tmpdir=' + folder, '-Xmx256m']
        call(*jvm, '-version')
        call(JBR / 'javac.exe', '-J-XX:-UsePerfData', '-J-Djava.io.tmpdir=' + folder, '-g:none',
             '--release', '11', '-d', folder, SRC, TEST)
        output = call(*jvm, '-cp', folder, 'org.roco.k706.CrossCheck')
        spec = json.loads((DEV / 'Automotive/QF05.json').read_text(encoding='utf-8'))
        require(output.splitlines() == [s['wire'] for s in spec['test_vectors']], 'fixture mismatch')
        call(*jvm, '-cp', D8, 'com.android.tools.r8.D8', '--version')
        classes = sorted((scratch / 'org/roco/k706').glob('QfChannel*.class'))
        call(*jvm, '-cp', D8, 'com.android.tools.r8.D8', '--min-api', '35', '--lib', LIB,
             '--release', '--output', folder, *classes)
        binary = (scratch / 'classes.dex').read_bytes()
        require(binary.startswith(b'dex\n') and b'QfChannel;' in binary, 'DEX validation')
        evidence['files'] = {p.name: digest(p) for p in (SRC, TEST, LIB, D8)}
        evidence['dex_sha256'] = hashlib.sha256(binary).hexdigest()
        if live:
            evidence.update(test='T-JVM-MCU', mcu='original QF05 / Unicorn M0 candidate',
                            hardware='simulated; host JVM, not Android runtime')
            report = exercise_firmware([*jvm, '-cp', folder, 'org.roco.k706.CrossCheck', 'firmware'],
                                       scratch, evidence)
        evidence['passed'] = True
    stamp = 'android/' + str(time.time_ns()) + '/'
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        if report is not None:
            log.writestr(stamp + 'mcu.json', json.dumps(report))
            print('JVM exchanges:', len(evidence['runs'][-1][2]), 'firmware frames:', len(report['uart'][0]['frames']))
        log.writestr(stamp + 'result.json', json.dumps(evidence, indent=2))
        log.writestr(stamp + 'classes.dex', binary)
    print(stamp, 'fixtures', len(output.splitlines()), 'DEX bytes', len(binary), evidence['dex_sha256'])




def preflight(folder):
    """Inspect a locally approved Android build pair; never fetch, launch or extract it.

    Accept an exact build-id provenance statement and two expected archive digests.
    A successful structural check cannot prove a KMI match or Android execution.
    """
    import re
    import tarfile
    from pathlib import PurePosixPath

    product = 'aosp_cf_arm64_only_phone'
    checks = {
        'test': 'T-CF-INPUT', 'target': 'A / offline inspection',
        'kernel': '6.12.38 diagnostic only', 'software': 'Android 16 ARM64 candidate',
        'hardware': 'none', 'mcu': None, 'booted': False,
        'status': 'BLOCKED', 'missing': [], 'verified_inputs': {},
        'limits': 'Archive and name checks only. No build host, KVM, KMI or vendor compatibility claim.',
    }
    index = folder / 'provenance.json'
    if not index.is_file():
        checks['missing'].append('reviewed Cuttlefish provenance and matching image/host pair')
        return checks
    require(index.stat().st_size < 32768 and not index.is_symlink(), 'invalid provenance file')
    info = json.loads(index.read_text(encoding='utf-8'))
    build = info.get('build_id', '')
    require(type(build) is str and re.fullmatch('[0-9]{5,14}', build), 'invalid build ID')
    require(info.get('host_build_id') == build, 'host/image build IDs differ')
    require(info.get('product') == product and info.get('sdk') == 36, 'not the nominated API 36 target')
    require(info.get('page_size') == 4096, '4K candidate required; 16K is a separate profile')
    checks['build_id'] = build
    checks['host_arch'] = info.get('host_arch', 'not recorded')
    require(checks['host_arch'] in ('aarch64', 'x86_64'), 'host architecture not recorded')
    inputs = {'device': f'{product}-img-{build}.zip', 'host': 'cvd-host_package.tar.gz'}
    for kind, filename in inputs.items():
        path = folder / filename
        if not path.is_file():
            checks['missing'].append(kind + ' archive')
            continue
        require(not path.is_symlink() and path.resolve().parent == folder.resolve(), 'untrusted local path')
        expected = info.get(kind + '_sha256', '')
        require(isinstance(expected, str) and re.fullmatch('[a-f0-9]{64}', expected), 'missing hash for ' + kind)
        require(digest(path) == expected, 'archive digest differs for ' + kind)
        checks['verified_inputs'][kind] = {'sha256': expected, 'bytes': path.stat().st_size}
    if checks['missing']:
        return checks
    with zipfile.ZipFile(folder / inputs['device']) as device:
        names = [PurePosixPath(entry.filename).name for entry in device.infolist()
                 if not entry.is_dir() and entry.file_size > 0]
        required = ['boot.img', 'init_boot.img', 'vendor_boot.img', 'vbmeta.img']
        for name in required:
            if names.count(name) != 1:
                checks['missing'].append('one unambiguous ' + name)
        has_system = names.count('super.img') == 1 or all(
            names.count(name) == 1 for name in ('system.img', 'vendor.img', 'product.img'))
        if not has_system:
            checks['missing'].append('super or a complete logical image set')
        checks['images'] = sorted(name for name in names if name.endswith('.img'))
    with tarfile.open(folder / inputs['host'], 'r|gz') as host:
        have_cvd = False
        for i, member in enumerate(host):
            require(i < 100000, 'unexpected host file count')
            if member.isfile() and member.size > 0 and member.name.removeprefix('./') in (
                    'bin/cvd', 'bin/launch_cvd'):
                have_cvd = True
                break
        if not have_cvd:
            checks['missing'].append('host cvd launcher')
    if not checks['missing']:
        checks['status'] = 'PARTIAL'
    checks['next'] = 'Verify trusted origin, VINTF, release and ABI, AVB, vendor ramdisks, GKI KMI and runtime host'
    return checks


def inspect_candidate():
    folder = LOCAL / 'Cuttlefish'
    result = preflight(folder)
    tag = 'aosp/' + str(time.time_ns()) + '/preflight.json'
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(tag, json.dumps(result, indent=2))
    print(tag, result['status'], 'booted:', result['booted'], 'gaps:', result['missing'])
    return 2 if result['status'] == 'BLOCKED' else 0


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--firmware', action='store_true')
    mode.add_argument('--preflight', action='store_true')
    args = parser.parse_args()
    if args.preflight:
        raise SystemExit(inspect_candidate())
    build(args.firmware)
