"""Reproducible build of the customized K706 QEMU (project-local MSYS2 UCRT64 toolchain).

Subcommands (run in order the first time; each is idempotent):
  setup      download MSYS2 base, extract to Local/msys64, initialise keyring, install the pinned package set
  fetch      download the pinned QEMU release tarball (SHA-256 + optional OpenPGP signature check)
  prepare    extract a fresh source tree and apply Emulation/QEMU/src (new files) and patches/*.patch
  configure  configure an aarch64-softmmu build (no downloads, docs or GUI)
  build      compile and stage qemu-system-aarch64.exe under Local/k706-qemu/bin
  test       run machine/device listing checks against the staged binary, plus the qtest eMMC erase check
  run-stock  launch the STOCK configuration on the k706 machine (Emulation/stock.py --profile k706)
  status     print what is present

Nothing here changes Windows settings, PATH or other global environment variables: every MSYS2 command
receives an explicit environment.  The standard QEMU in Local/qemu is never modified.  New device sources
are GPL-2.0-or-later (QEMU licensing); binaries and toolchains are not committed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
LOCAL = BASE / 'Local'
MSYS = LOCAL / 'msys64'
WORK = LOCAL / 'k706-qemu'
DOWNLOADS = WORK / 'downloads'
LOCK = HERE / 'toolchain.lock.json'
RECEIPTS = WORK / 'receipts'

PACKAGES = [
    'mingw-w64-ucrt-x86_64-gcc', 'mingw-w64-ucrt-x86_64-pkgconf', 'mingw-w64-ucrt-x86_64-glib2',
    'mingw-w64-ucrt-x86_64-pixman', 'mingw-w64-ucrt-x86_64-python', 'mingw-w64-ucrt-x86_64-ninja',
    'mingw-w64-ucrt-x86_64-dtc', 'make', 'diffutils',
    # configure's mkvenv installs the bundled qemu.qmp wheel offline only when these already exist
    'mingw-w64-ucrt-x86_64-python-pip', 'mingw-w64-ucrt-x86_64-python-setuptools',
    'mingw-w64-ucrt-x86_64-python-wheel',
    # SDL2: the interactive demo window (-display sdl); bench runs keep -display none
    'mingw-w64-ucrt-x86_64-SDL2',
]
# --disable-plugins: TCG plugins are not needed for the K706 machine, and on Windows their
# import library is produced by dlltool, which cannot handle the spaces that meson's resolved
# (long-form) project path contains.
CONFIGURE = ['--target-list=aarch64-softmmu', '--disable-docs', '--disable-werror', '--disable-download',
             '--enable-sdl', '--disable-sdl-image', '--disable-gtk', '--disable-vnc', '--disable-curses', '--disable-spice',
             '--disable-opengl', '--disable-virglrenderer', '--disable-slirp', '--enable-fdt=system',
             '--disable-guest-agent', '--disable-tools', '--disable-qga-vss', '--disable-plugins']


def lock():
    return json.loads(LOCK.read_text(encoding='utf-8'))


def save_lock(data):
    LOCK.write_text(json.dumps(data, indent=1) + '\n', encoding='utf-8', newline='\n')


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def download(url, target, expected=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        partial = target.with_suffix(target.suffix + '.part')
        with urllib.request.urlopen(url, timeout=120) as response, open(partial, 'wb') as out:
            shutil.copyfileobj(response, out, 1 << 20)
        partial.replace(target)
    actual = sha256_file(target)
    if expected and actual != expected:
        raise SystemExit(f'SHA-256 mismatch for {target.name}: {actual} != {expected}')
    return actual


def receipt(name, data):
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    path = RECEIPTS / f'{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}-{name}.json'
    path.write_text(json.dumps(data, indent=1), encoding='utf-8')
    return path


def msys_env():
    env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERNAME', 'COMSPEC',
                                           'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE') if key in os.environ}
    env.update(MSYSTEM='UCRT64', CHERE_INVOKING='1', MSYS2_PATH_TYPE='minimal', LANG='C.UTF-8',
               HOME=str(MSYS / 'home' / 'k706'), PYTHONUTF8='1')
    return env


def bash(command, cwd=None, timeout=7200, check=True):
    """Run one login-shell command inside the project-local MSYS2 (UCRT64 environment)."""
    argv = [str(MSYS / 'usr' / 'bin' / 'bash.exe'), '-lc', command]
    child = subprocess.run(argv, cwd=cwd or BASE, env=msys_env(), capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout)
    if check and child.returncode:
        raise SystemExit(f'MSYS2 command failed ({child.returncode}): {command}\n{child.stdout[-3000:]}\n{child.stderr[-3000:]}')
    return child


def short(path):
    """Windows 8.3 short form of an existing path (QEMU's configure rejects spaces)."""
    path = Path(path).resolve()
    if os.name == 'nt' and ' ' in str(path):
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer)):
            path = Path(buffer.value)
    if ' ' in str(path):
        raise SystemExit(f'no space-free short name for {path}: enable 8.3 names or move the project')
    return path


def to_msys(path):
    path = short(path)
    return '/' + path.drive[0].lower() + path.as_posix()[2:]


def q(path):
    """Quoted MSYS2 form of an existing path."""
    return "'" + to_msys(path) + "'"


# ---------------------------------------------------------------- setup
def setup(update=False):
    pins = lock()
    base = pins['msys2_base']
    archive = DOWNLOADS / base['file']
    digest = download(base['url'], archive, base.get('sha256'))
    if not base.get('sha256'):
        base['sha256'] = digest
        save_lock(pins)
    if not (MSYS / 'usr' / 'bin' / 'bash.exe').is_file():
        with tarfile.open(archive, 'r:xz') as tar:
            tar.extractall(LOCAL, filter='tar')
    bash('true', timeout=1800)                                    # first login: home, mtab, devices
    first_install = not (MSYS / 'etc' / 'pacman.d' / 'gnupg' / 'pubring.gpg').is_file()
    if first_install:
        bash('pacman-key --init && pacman-key --populate msys2', timeout=1800)   # non-interactive first start skips it
    if first_install or update:
        # A system update moves pinned versions; only on first install or when explicitly requested.
        bash('pacman -Syu --noconfirm --disable-download-timeout', timeout=3600, check=False)
        bash('pacman -Syu --noconfirm --disable-download-timeout', timeout=3600)
    plan = bash('pacman -Sp --needed --print-format "%n %v %s" ' + ' '.join(PACKAGES), check=False)
    bash('pacman -S --needed --noconfirm --disable-download-timeout ' + ' '.join(PACKAGES), timeout=3600)
    installed = dict(line.split(' ', 1) for line in bash('pacman -Q').stdout.splitlines() if ' ' in line)
    pins['installed'] = {name: installed[name] for name in sorted(installed)
                         if name.startswith('mingw-w64-ucrt-x86_64-') or name in ('make', 'diffutils', 'bash', 'pacman')}
    save_lock(pins)
    used = sum(f.stat().st_size for f in MSYS.rglob('*') if f.is_file())
    print(json.dumps({'msys2': str(MSYS), 'download_plan': plan.stdout.splitlines(), 'installed_bytes': used}, indent=1))
    receipt('setup', {'plan': plan.stdout.splitlines(), 'installed': pins['installed'], 'bytes': used})


# ---------------------------------------------------------------- fetch / prepare
def fetch():
    pins = lock()
    source = pins['qemu']
    archive = DOWNLOADS / source['file']
    digest = download(source['url'], archive, source.get('sha256'))
    if not source.get('sha256'):
        source['sha256'] = digest
        save_lock(pins)
    signature = DOWNLOADS / (source['file'] + '.sig')
    download(source['url'] + '.sig', signature)
    home = WORK / 'gnupg'
    home.mkdir(parents=True, exist_ok=True)
    gpg = f'gpg --homedir {q(home)} --batch'
    first = bash(f'{gpg} --verify {q(signature)} {q(archive)}', check=False)
    key = None
    for line in first.stderr.splitlines():
        if 'using' in line and 'key' in line:
            key = line.split()[-1]
    fetched = bash(f'{gpg} --keyserver hkps://keys.openpgp.org --recv-keys {key}', check=False) if key else None
    check = bash(f'{gpg} --verify {q(signature)} {q(archive)}', check=False)
    result = {'file': source['file'], 'sha256': digest, 'signing_key': key,
              'key_fetch_rc': fetched.returncode if fetched else None,
              'gpg_rc': check.returncode, 'gpg': check.stderr[-1200:],
              'note': 'key retrieved from keys.openpgp.org; not independently authenticated'}
    source['signature'] = {'key': key, 'verified': check.returncode == 0}
    save_lock(pins)
    print(json.dumps(result, indent=1))
    receipt('fetch', result)


def source_tree():
    pins = lock()
    return WORK / 'src' / pins['qemu']['file'].replace('.tar.xz', '')


def git_apply(tree, patch, reverse=False):
    """Apply (or revert) a patch to the QEMU tree as a plain patch tool.

    The tree lies inside the project's Git work tree; without a ceiling, `git apply` resolves patch paths
    against the project root and silently skips them. Discovery is stopped at the tree's parent, and the
    result is proven with a reverse/forward --check afterwards.
    """
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(Path(tree).parent))
    base = ['git', 'apply', '--whitespace=nowarn']
    action = base + (['-R'] if reverse else []) + [str(patch)]
    child = subprocess.run(action, cwd=tree, capture_output=True, text=True, env=env)
    if child.returncode:
        raise SystemExit(f'{"reverting" if reverse else "applying"} {Path(patch).name} failed:\n{child.stderr}')
    proof = base + ['--check'] + ([] if reverse else ['-R']) + [str(patch)]
    check = subprocess.run(proof, cwd=tree, capture_output=True, text=True, env=env)
    if check.returncode:
        raise SystemExit(f'{Path(patch).name}: {"revert" if reverse else "application"} not confirmed:\n{check.stderr}')


def update_patches(tree, state, patches):
    """Bring the applied series to {name: file}. Patches can touch the same lines: from the first one that changed
    or disappeared on, all are taken off, last first, and applied again in order. Returns the names applied."""
    applied = tree / '.k706-applied'
    applied.mkdir(exist_ok=True)
    digests = {name: sha256_file(patch) for name, patch in patches.items()}
    stale = [name for name, digest in state['patches'].items() if digests.get(name) != digest]
    for name in sorted(state['patches'], reverse=True):
        if stale and name >= min(stale):
            git_apply(tree, applied / name, reverse=True)
            del state['patches'][name]
    changes = []
    for name in sorted(patches):
        if name not in state['patches']:
            git_apply(tree, patches[name])
            shutil.copyfile(patches[name], applied / name)
            state['patches'][name] = digests[name]
            changes.append(name)
    return changes


def prepare(fresh=False):
    """Fresh tree on first use (or --fresh); afterwards only changed patches/files are touched."""
    pins = lock()
    tree = source_tree()
    state_file = tree / '.k706-state.json'
    if fresh or not state_file.is_file():
        if tree.exists():
            shutil.rmtree(tree)
        tree.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(DOWNLOADS / pins['qemu']['file'], 'r:xz') as tar:
            tar.extractall(tree.parent, filter='tar')
        state = {'patches': {}, 'files': {}}
    else:
        state = json.loads(state_file.read_text(encoding='utf-8'))
    try:
        changes = update_patches(tree, state, {p.name: p for p in (HERE / 'patches').glob('*.patch')})
    finally:                                # after a patch that does not apply, the record still matches the tree
        state_file.write_text(json.dumps(state, indent=1), encoding='utf-8')
    for item in sorted((HERE / 'src').rglob('*')):
        if not item.is_file():
            continue
        rel = item.relative_to(HERE / 'src').as_posix()
        digest = sha256_file(item)
        target = tree / rel
        if state['files'].get(rel) == digest and target.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, target)
        state['files'][rel] = digest
        changes.append(rel)
    state_file.write_text(json.dumps(state, indent=1), encoding='utf-8')
    result = {'tree': str(tree), 'patches': state['patches'], 'files': state['files'], 'changed': changes}
    print(json.dumps(result, indent=1))
    receipt('prepare', result)


# ---------------------------------------------------------------- configure / build / stage / test
def build_dir():
    return WORK / 'build'


def windres_command():
    """configure's WINDRES: binutils windres behind tools/k706-windres.py (space-free paths).

    configure expands $windres unquoted into the meson native file, so the three words become the
    list [python, wrapper, windres]; all three are given in their 8.3 forms.
    """
    parts = (MSYS / 'ucrt64' / 'bin' / 'python.exe', HERE / 'tools' / 'k706-windres.py',
             MSYS / 'ucrt64' / 'bin' / 'windres.exe')
    return ' '.join(short(part).as_posix() for part in parts)


def configure(fresh=False):
    """(Re)configure the build directory; objects of an earlier configuration are kept unless fresh."""
    tree, out = source_tree(), build_dir()
    if fresh and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    options = ' '.join(CONFIGURE)
    windres = windres_command()
    child = bash(f"cd {q(out)} && WINDRES='{windres}' {q(tree)}/configure {options}", timeout=3600, check=False)
    (out / 'k706-configure.log').write_text(child.stdout + child.stderr, encoding='utf-8')
    if child.returncode:
        raise SystemExit('configure failed; see ' + str(out / 'k706-configure.log') + '\n' + child.stdout[-2500:])
    receipt('configure', {'options': CONFIGURE, 'windres': windres, 'fresh': fresh, 'tail': child.stdout[-4000:]})
    print(child.stdout[-1500:])


# DLLs that a staged DLL loads at run time with LoadLibrary, which objdump -p cannot see. MSYS2's SDL2.dll is
# sdl2-compat: it forwards the SDL2 API to SDL3.dll and, when SDL3.dll is missing, stops the process at start-up
# with a message box (even `--version` then never returns).
RUNTIME_LOADED = {'sdl2.dll': ('SDL3.dll',)}


def dll_closure(binary):
    """DLLs imported (recursively) from the UCRT64 runtime, found with objdump -p, plus RUNTIME_LOADED."""
    runtime = MSYS / 'ucrt64' / 'bin'
    seen, pending = set(), [Path(binary)]
    while pending:
        current = pending.pop()
        dump = bash(f'objdump -p {q(current)}', check=False).stdout
        names = [line.split(':', 1)[1].strip() for line in map(str.strip, dump.splitlines())
                 if line.startswith('DLL Name:')]
        names += list(RUNTIME_LOADED.get(Path(current).name.lower(), ()))
        for name in names:
            candidate = runtime / name
            if candidate.is_file() and name.lower() not in seen:
                seen.add(name.lower())
                pending.append(candidate)
    return sorted(runtime / name for name in {p for p in seen})


STAGE = 'bin'           # staging folder under Local/k706-qemu (--stage: e.g. bin-next while a run uses bin)


def build(jobs=None):
    out = build_dir()
    jobs = jobs or os.cpu_count() or 4
    started = time.monotonic()
    child = bash(f'cd {q(out)} && ninja -j{jobs} qemu-system-aarch64.exe', timeout=4 * 3600, check=False)
    log = out / 'k706-build.log'
    log.write_text(child.stdout + child.stderr, encoding='utf-8')
    elapsed = round(time.monotonic() - started, 1)
    if child.returncode:
        receipt('build-failed', {'elapsed_s': elapsed, 'tail': (child.stdout + child.stderr)[-6000:]})
        raise SystemExit('build failed; see ' + str(log) + '\n' + (child.stdout + child.stderr)[-4000:])
    stage = WORK / STAGE
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    exe = out / 'qemu-system-aarch64.exe'
    shutil.copy2(exe, stage / 'qemu-k706-system-aarch64.exe')
    dlls = dll_closure(exe)
    for dll in dlls:
        shutil.copy2(dll, stage / dll.name)
    result = {'elapsed_s': elapsed, 'exe_sha256': sha256_file(exe), 'exe_bytes': exe.stat().st_size,
              'dlls': [d.name for d in dlls], 'stage': STAGE, 'source': lock()['qemu']}
    print(json.dumps(result, indent=1))
    receipt('build', result)


def staged():
    return WORK / STAGE / 'qemu-k706-system-aarch64.exe'


def test():
    exe = staged()
    checks = {}
    version = subprocess.run([str(exe), '--version'], capture_output=True, text=True, timeout=60)
    checks['version'] = version.stdout.strip().splitlines()[0] if version.stdout else version.stderr[-300:]
    machines = subprocess.run([str(exe), '-machine', 'help'], capture_output=True, text=True, timeout=60).stdout
    checks['machine_k706'] = any(line.split()[:1] == ['k706'] for line in machines.splitlines())
    checks['virt_present'] = any(line.split()[:1] == ['virt'] for line in machines.splitlines())
    # Sysbus devices are not user-creatable, so `-device help` does not list them; ask each type directly.
    checks['devices'] = {}
    for name, expected in (('sprd-uart', 'clock-frequency'), ('sprd-sdhc-r11p1', 'hcver'),
                           ('sprd-systimer', 'frequency'), ('sprd-glb', 'pd-ctrl'),
                           ('sprd-dpu-r4p0', 'dpi-clock-hz'), ('sprd-dsi-r3p1', None),
                           ('emmc', 'boot-partition-size')):
        probe = subprocess.run([str(exe), '-device', f'{name},help'], capture_output=True, text=True, timeout=60)
        checks['devices'][name] = probe.returncode == 0 and (expected is None or expected in probe.stdout)
    checks['emmc_model'] = checks['devices']['emmc']
    checks['emmc_erase'] = test_emmc_erase(exe)
    checks['emmc_read_ahead'] = test_emmc_read_ahead(exe)
    checks['power_gpio'] = test_power_gpio(exe)
    checks['demo'] = test_demo_devices(exe)
    checks['passed'] = checks['machine_k706'] and checks['virt_present'] and all(checks['devices'].values()) and \
        checks['emmc_erase']['passed'] and checks['emmc_read_ahead']['passed'] and checks['power_gpio']['passed'] \
        and checks['demo']['passed']
    print(json.dumps(checks, indent=1))
    receipt('test', checks)
    return checks


def test_demo_devices(exe):
    """Touch bridge, console rotation and migration of every k706 device (K706 NEXT interactive demo)."""
    result = {'touch_bridge': test_touch_bridge(exe), 'console_rotation': test_console_rotation(exe),
              'migration': test_migration(exe)}
    result['passed'] = all(item['passed'] for item in result.values())
    return result


def test_demo():
    """Only the demo device checks, with their own receipt."""
    result = test_demo_devices(staged())
    print(json.dumps(result, indent=1))
    receipt('test-demo', result)
    return result


# ---------------------------------------------------------------- eMMC erase (patch 0004, K706 NEXT W-40)
SDHC = 0x71400000                       # k706 machine: UNISOC SDHC r11p1 with QEMU's emmc card
EMMC_BOOT = 8 << 20                     # two 4 MiB boot partitions before the user area in the image


class Qtest:
    """Minimal qtest client over a loopback TCP chardev (QEMU's Windows stdio chardev does not serve
    pipes); IRQ notifications are skipped."""

    def __init__(self, argv, cwd, port, timeout=60):
        import socket
        self.child = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.link = socket.create_connection(('127.0.0.1', port), timeout=timeout)
                break
            except OSError:
                if self.child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f'qtest endpoint not reachable: {self.child.stdout.read()[-800:]}')
                time.sleep(0.2)
        self.stream = self.link.makefile('rw', encoding='ascii', newline='\n')

    def __call__(self, line):
        self.stream.write(line + '\n')
        self.stream.flush()
        return self.reply(line)

    def reply(self, line):
        while True:
            reply = self.stream.readline()
            if not reply:
                raise RuntimeError(f'qtest closed after {line!r}')
            if reply.startswith(('OK', 'FAIL', 'ERR')):
                if not reply.startswith('OK'):
                    raise RuntimeError(f'qtest {line!r}: {reply.strip()}')
                return reply.split()[1] if len(reply.split()) > 1 else None

    def pipeline(self, lines, chunk=1024):
        """Many commands with one round trip per chunk (qtest answers them in order); the reply values."""
        values = []
        for start in range(0, len(lines), chunk):
            part = lines[start:start + chunk]
            self.stream.write('\n'.join(part) + '\n')
            self.stream.flush()
            values.extend(self.reply(line) for line in part)
        return values

    def close(self):
        self.stream.close()
        self.link.close()


def qmp_quit(port, timeout=30):
    """Graceful exit through QMP, so that the qcow2 metadata (zero clusters) is flushed."""
    import socket
    deadline = time.monotonic() + timeout
    while True:
        try:
            link = socket.create_connection(('127.0.0.1', port), timeout=5)
            break
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
    with link:
        stream = link.makefile('rw', encoding='utf-8', newline='\n')
        stream.readline()                                                  # greeting
        for command in ('qmp_capabilities', 'quit'):
            stream.write(json.dumps({'execute': command}) + '\n')
            stream.flush()
            stream.readline()


def free_ports(count):
    """Distinct free loopback ports (all bound at once, then released)."""
    import socket
    probes = []
    for _ in range(count):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        probes.append(probe)
    ports = [probe.getsockname()[1] for probe in probes]
    for probe in probes:
        probe.close()
    return ports


class EmmcBench:
    """One qtest QEMU (k706 machine, SDHC r11p1, QEMU's emmc card on `image`), card brought to the transfer
    state through the controller registers as a driver does: CMD0, CMD1, CMD2, CMD3, CMD7."""

    INIT = (('CMD0', 0, 0, 0x00), ('CMD1', 1, 0x40FF8080, 0x02), ('CMD2', 2, 0, 0x09),
            ('CMD3', 3, 0x10000, 0x1A), ('CMD7', 7, 0x10000, 0x1B))

    def __init__(self, exe, folder, image, extra=()):
        self.qmp_port, qtest_port = free_ports(2)
        # -no-shutdown/-no-reboot as Emulation/stock.py uses them (since the KI 56 fix they are not required)
        argv = [str(exe), '-machine', 'k706', '-accel', 'qtest', '-no-shutdown', '-no-reboot', '-qtest',
                f'tcp:127.0.0.1:{qtest_port},server=on,wait=on', '-qtest-log', 'none', '-display', 'none',
                '-nodefaults', '-bios', 'bios.bin', '-qmp', f'tcp:127.0.0.1:{self.qmp_port},server=on,wait=off',
                '-drive', f'if=sd,index=0,format=qcow2,file={image}', *extra]
        self.qtest = Qtest(argv, folder, qtest_port)
        q = self.qtest
        q(f'writeb {SDHC + 0x29:#x} 0xf')                                    # bus power, 3.3 V
        q(f'writew {SDHC + 0x2C:#x} 0x5')                                    # internal + SD clock on
        q(f'writew {SDHC + 0x34:#x} 0xffff')                                 # normal status enables
        q(f'writew {SDHC + 0x36:#x} 0xffff')                                 # error status enables
        self.init = {name: self.command(index, argument, flags) for name, index, argument, flags in self.INIT}

    def command(self, index, argument, flags, transfer_mode=0, clear=True):
        """Issue one command; returns RSPREG0 and the normal and error interrupt status it raised."""
        q = self.qtest
        q(f'writel {SDHC + 0x08:#x} {argument:#x}')
        q(f'writel {SDHC + 0x0C:#x} {(((index << 8) | flags) << 16) | transfer_mode:#x}')
        reply = {'response': int(q(f'readl {SDHC + 0x10:#x}'), 16),
                 'normal': int(q(f'readw {SDHC + 0x30:#x}'), 16),
                 'error': int(q(f'readw {SDHC + 0x32:#x}'), 16)}
        if clear:
            self.clear()
        return reply

    def clear(self):
        self.qtest(f'writew {SDHC + 0x30:#x} 0xffff')
        self.qtest(f'writew {SDHC + 0x32:#x} 0xffff')

    def read_block(self, index, argument):
        """One 512-byte block read in PIO mode (CMD8 SEND_EXT_CSD or CMD17 READ_SINGLE_BLOCK)."""
        q = self.qtest
        q(f'writew {SDHC + 0x04:#x} 0x200')                                  # block size 512
        q(f'writew {SDHC + 0x06:#x} 0x1')                                    # one block
        reply = self.command(index, argument, 0x3A, transfer_mode=0x10, clear=False)   # R1, data, read
        data = b''.join(struct.pack('<I', int(q(f'readl {SDHC + 0x20:#x}'), 16)) for _ in range(128))
        reply['after_read'] = int(q(f'readw {SDHC + 0x30:#x}'), 16)
        self.clear()
        return data, reply

    def erase(self, first, last):
        """CMD35/CMD36/CMD38 (eMMC erase group start/end, erase) and CMD13 for the state afterwards."""
        steps = {'CMD35': self.command(35, first, 0x1A), 'CMD36': self.command(36, last, 0x1A),
                 'CMD38': self.command(38, 0, 0x1B), 'CMD13': self.command(13, 0x10000, 0x1A)}
        return {'errors': sorted({step['error'] for step in steps.values()}),
                'state_after': (steps['CMD13']['response'] >> 9) & 0xF,
                'erase_status': f"{steps['CMD38']['response']:#010x}"}

    def switch_partition(self, access):
        """CMD6 SWITCH, write byte EXT_CSD 179 PARTITION_CONFIG: access 0 user area, 1 boot 1, 2 boot 2."""
        return {'CMD6': self.command(6, (3 << 24) | (179 << 16) | (access << 8), 0x1B),
                'CMD13': self.command(13, 0x10000, 0x1A)}

    def pio(self, index, argument, count, write=False, cmd23=False, payload=b''):
        """Data command in PIO mode through the Buffer Data Port, as a driver without DMA issues it: CMD17/CMD24
        for one block, CMD18/CMD25 counted with an explicit CMD23 SET_BLOCK_COUNT or open-ended with Auto CMD12.
        Returns the statuses of every command and the data read."""
        q = self.qtest
        steps = {}
        multi = index in (18, 25)
        if cmd23:
            steps['CMD23'] = self.command(23, count, 0x1A)
        q(f'writew {SDHC + 0x04:#x} 0x200')                                  # 512-byte blocks
        q(f'writew {SDHC + 0x06:#x} {count:#x}')
        mode = 0x02 | (0 if write else 0x10) | (0x20 if multi else 0) | (0x04 if multi and not cmd23 else 0)
        reply = self.command(index, argument, 0x3A, transfer_mode=mode, clear=False)
        port = f'{SDHC + 0x20:#x}'
        if write:
            words = struct.unpack(f'<{len(payload) // 4}I', payload)
            self.qtest.pipeline([f'writel {port} {word:#x}' for word in words])
            data = b''
        else:
            values = self.qtest.pipeline([f'readl {port}'] * (count * 128))
            data = struct.pack(f'<{len(values)}I', *(int(value, 16) for value in values))
        reply.update(normal_end=int(q(f'readw {SDHC + 0x30:#x}'), 16),
                     error_end=int(q(f'readw {SDHC + 0x32:#x}'), 16))
        self.clear()
        steps[f'CMD{index}'] = reply
        steps['CMD13'] = self.command(13, 0x10000, 0x1A)
        return steps, data

    def close(self):
        try:
            self.qtest.close()
            qmp_quit(self.qmp_port)
            self.qtest.child.wait(timeout=60)
        except Exception:                                                    # never leave a QEMU behind
            self.qtest.child.kill()
            raise


EXT_CSD_FIELDS = {181: 'ERASED_MEM_CONT', 175: 'ERASE_GROUP_DEF', 224: 'HC_ERASE_GRP_SIZE',
                  231: 'SEC_FEATURE_SUPPORT', 232: 'TRIM_MULT', 192: 'EXT_CSD_REV'}
ORIGINAL_EXT_CSD = BASE.parent / 'ROCO_K706_Backup_V3' / 'Hardware_Info' / 'EXT_CSD.bin'   # read only


def read_window(emmc, image, folder, offset, length):
    out = Path(folder) / 'window.raw'
    emmc.qemu_img('convert', '--image-opts', f'driver=raw,offset={offset},size={length},file.driver=qcow2,'
                  f'file.file.filename={image}', '-O', 'raw', out)
    data = out.read_bytes()
    out.unlink()
    return data


def test_emmc_erase(exe):
    """Erase semantics of the k706 eMMC model under qtest (patch 0004, W-40, no guest code).

    Image: 8 MiB boot area + 4 GiB user area (high capacity). An 8 MiB window at user offset 1 GiB holds 0xab
    in the backing file and, from 4 to 5 MiB, 0xcd written into the overlay; an internal snapshot
    `pre-erase` is taken. Session 1 reads the card's EXT_CSD (CMD8), then erases: an aligned range across
    backing-only and overlay data (3-5 MiB), one single block, the first range again, an overlapping range
    (4.5-6 MiB) and a range with unaligned ends (7 MiB + 512 B ... + 130,560 B), and reads boundary blocks
    back through the card (CMD17). Session 2 restarts QEMU on the same overlay and reads them again. Then
    the image is read whole, through a further overlay (the device-state chain), and after reverting the
    internal snapshot.
    """
    sys.path.insert(0, str(BASE))
    from Emulation import emmc
    import tempfile
    user = 1 << 30
    window = (EMMC_BOOT + user, 8 << 20)
    first_sector = user >> 9
    erases = [('across-backing-and-overlay', 6144, 10239), ('single-block', 1, 1),
              ('repeated', 6144, 10239), ('overlapping', 9216, 12287), ('unaligned-ends', 14337, 14590)]
    expected = bytearray(b'\xab' * window[1])
    expected[4 << 20:5 << 20] = b'\xcd' * (1 << 20)
    before = bytes(expected)
    for _, low, high in erases:
        expected[low * 512:(high + 1) * 512] = bytes((high - low + 1) * 512)
    expected = bytes(expected)
    probes = sorted({p for _, low, high in erases for p in (low - 1, low, high, high + 1)} | {0, 2, 16383})
    result = {'passed': False, 'erases': [], 'checks': {}}
    checks = result['checks']
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        folder = Path(folder)
        base, overlay, chained = folder / 'base.qcow2', folder / 'overlay.qcow2', folder / 'chained.qcow2'
        emmc.qemu_img('create', '-f', 'qcow2', base, str(EMMC_BOOT + (4 << 30)))
        (folder / 'ab.raw').write_bytes(b'\xab' * window[1])
        emmc.qemu_img('convert', '-n', '-f', 'raw', folder / 'ab.raw', '--target-image-opts',
                      emmc.region(base, window[0], window[1]))
        emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', base, overlay)
        (folder / 'cd.raw').write_bytes(b'\xcd' * (1 << 20))
        emmc.qemu_img('convert', '-n', '-f', 'raw', folder / 'cd.raw', '--target-image-opts',
                      emmc.region(overlay, window[0] + (4 << 20), 1 << 20))
        emmc.qemu_img('snapshot', '-c', 'pre-erase', overlay)
        (folder / 'bios.bin').write_bytes(bytes(4096))
        checks['setup_matches'] = read_window(emmc, overlay, folder, *window) == before

        bench = EmmcBench(exe, folder, overlay)
        try:
            result['init'] = {name: {key: f'{value:#x}' for key, value in reply.items()}
                              for name, reply in bench.init.items()}
            ext_csd, _ = bench.read_block(8, 0)
            for name, low, high in erases:
                result['erases'].append(dict(bench.erase(first_sector + low, first_sector + high),
                                             name=name, first=low, last=high))
            session1 = {p: bench.read_block(17, first_sector + p)[0] for p in probes}
        finally:
            bench.close()
        bench = EmmcBench(exe, folder, overlay)                                # restart on the same image
        try:
            session2 = {p: bench.read_block(17, first_sector + p)[0] for p in probes}
        finally:
            bench.close()

        model = {name: ext_csd[index] for index, name in EXT_CSD_FIELDS.items()}
        result['ext_csd_model'] = {name: f'{value:#04x}' for name, value in model.items()}
        checks['card_high_capacity'] = bool(int(result['init']['CMD1']['response'], 16) & 0x40000000)
        checks['ext_csd_sector_count'] = struct.unpack_from('<I', ext_csd, 212)[0] == (4 << 30) >> 9
        erased_value = 0 if model['ERASED_MEM_CONT'] == 0 else 0xFF
        checks['erased_value_matches_model_ext_csd'] = erased_value == 0
        if ORIGINAL_EXT_CSD.is_file():
            original = ORIGINAL_EXT_CSD.read_bytes()
            result['ext_csd_original'] = {name: f'{original[index]:#04x}' for index, name in EXT_CSD_FIELDS.items()}
            checks['erased_value_matches_original_ext_csd'] = original[181] == model['ERASED_MEM_CONT'] == 0
        checks['erase_commands_ok'] = all(item['errors'] == [0] and item['state_after'] == 4
                                          for item in result['erases'])
        checks['card_reads_after_erase'] = all(session1[p] == expected[p * 512:(p + 1) * 512] for p in probes)
        checks['card_reads_after_restart'] = all(session2[p] == expected[p * 512:(p + 1) * 512] for p in probes)
        image = read_window(emmc, overlay, folder, *window)
        checks['image_matches_expected'] = image == expected
        checks['adjacent_blocks_intact'] = all(
            image[(low - 1) * 512:low * 512] == expected[(low - 1) * 512:low * 512] and
            image[(high + 1) * 512:(high + 2) * 512] == expected[(high + 1) * 512:(high + 2) * 512]
            for _, low, high in erases)
        mapping = json.loads(emmc.qemu_img('map', '--output=json', overlay))
        top = [item for item in mapping if item.get('depth') == 0]
        data_ranges = [(item['start'], item['start'] + item['length']) for item in top if item.get('data')]
        zero_ranges = [(item['start'], item['start'] + item['length']) for item in top if item.get('zero')]
        full = (window[0] + (3 << 20), window[0] + (6 << 20))                 # union of the aligned erases
        covered = sum(max(0, min(end, full[1]) - max(start, full[0])) for start, end in zero_ranges)
        checks['zero_clusters_cover_aligned_erases'] = covered == full[1] - full[0]
        result['overlay_data_bytes'] = sum(end - start for start, end in data_ranges)
        checks['data_only_in_partial_clusters'] = result['overlay_data_bytes'] <= 3 * 65536 and all(
            window[0] <= start and end <= window[0] + window[1] for start, end in data_ranges)
        emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', overlay, chained)
        checks['state_chain_reads_erased'] = read_window(emmc, chained, folder, *window) == expected
        chained.unlink()
        emmc.qemu_img('snapshot', '-a', 'pre-erase', overlay)
        checks['snapshot_revert_restores_data'] = read_window(emmc, overlay, folder, *window) == before
        result['probes'] = len(probes)
        result['passed'] = all(checks.values())
    return result


# ---------------------------------------------------------------- eMMC multi-block read-ahead (patch 0005, W-44)
EMMC_PART_BASE = {0: EMMC_BOOT, 1: 0, 2: EMMC_BOOT // 2}          # image offset of each partition access


def emmc_read_sequence(user_blocks, window_block, overlay_block):
    """The fixed command sequence of the read-ahead suite: (step, kind, partition, first block, count, cmd23)."""
    last = user_blocks - 1
    boot = (EMMC_BOOT // 2) // 512
    return [
        ('user-2100-cmd23', 'read', 0, window_block + 1, 2100, True),      # > 1 MiB: the window refills
        ('user-1-cmd23', 'read', 0, window_block + 5000, 1, True),
        ('user-7-overlay-cmd23', 'read', 0, overlay_block + 3, 7, True),
        ('user-200-open', 'read', 0, overlay_block - 16, 200, False),       # > 64 KiB open-ended window
        ('user-end-512-cmd23', 'read', 0, last - 511, 512, True),
        ('user-end-64-open', 'read', 0, last - 63, 64, False),
        ('user-past-end-cmd23', 'read', 0, last - 1, 4, True),              # two blocks beyond the card
        ('stop-after-past-end', 'stop', 0, 0, 0, False),                    # CMD12, as a driver recovers
        ('switch-boot1', 'switch', 1, 0, 0, False),
        ('boot1-end-256-cmd23', 'read', 1, boot - 256, 256, True),
        ('boot1-end-64-open', 'read', 1, boot - 64, 64, False),
        ('boot1-across-end-cmd23', 'read', 1, boot - 4, 8, True),
        ('switch-boot2', 'switch', 2, 0, 0, False),
        ('boot2-head-16-cmd23', 'read', 2, 0, 16, True),
        ('switch-user', 'switch', 0, 0, 0, False),
        ('user-before-write', 'read', 0, window_block + 100, 16, True),
        ('write-cmd24', 'write', 0, window_block + 103, 1, False),
        ('user-after-cmd24', 'read', 0, window_block + 100, 16, True),
        ('write-cmd25-cmd23', 'write', 0, window_block + 108, 4, True),
        ('user-after-cmd25', 'read', 0, window_block + 100, 16, True),
        ('erase', 'erase', 0, window_block + 110, 2, False),
        ('user-after-erase', 'read', 0, window_block + 100, 16, True),
    ]


def run_read_sequence(exe, folder, image, user_blocks, sequence, payloads, trace):
    """Run the sequence on one binary; returns per step the statuses, the data and the elapsed time."""
    bench = EmmcBench(exe, folder, image, extra=('-trace', f'enable=sdcard_read_block,file={trace}'))
    steps = {}
    try:
        for name, kind, partition, first, count, cmd23 in sequence:
            started = time.monotonic()
            if kind == 'switch':
                status, data = bench.switch_partition(partition), b''
            elif kind == 'stop':
                status = {'CMD12': bench.command(12, 0, 0x1B), 'CMD13': bench.command(13, 0x10000, 0x1A)}
                data = b''
            elif kind == 'erase':
                status, data = bench.erase(first, first + count - 1), b''
            elif kind == 'write':
                status, data = bench.pio(25 if count > 1 else 24, first, count, write=True, cmd23=cmd23,
                                         payload=payloads[name])
            else:
                status, data = bench.pio(18, first, count, cmd23=cmd23)
            steps[name] = {'status': status, 'data': data, 'seconds': round(time.monotonic() - started, 4)}
    finally:
        bench.close()
    return steps


def test_emmc_read_ahead(exe, reference=None):
    """Multi-block reads of the k706 eMMC model under qtest (patch 0005, W-44, no guest code).

    Image: 8 MiB boot area (two 4 MiB boot partitions) + 4 GiB user area, with deterministic random data in a
    3 MiB user window (and 192 KiB more, at an offset that is not cluster aligned, in an overlay), in the last
    256 KiB of the user area, the last 128 KiB of boot 1 and the first 128 KiB of boot 2. A fixed sequence of
    PIO transfers (emmc_read_sequence): CMD18 counted with CMD23 up to 2100 blocks, so that the 1 MiB window
    refills, and open-ended with Auto CMD12; reads at the end of the user area, past it, at the end of boot 1
    and across it (with CMD12 after the past-end read, as a driver recovers), in boot 2; reads after a CMD24
    and a CMD25 write and after an erase of blocks that the
    previous read had fetched. Every read is compared with the image content (the out-of-range blocks of the
    past-end read are left to the reference), and the host block requests are counted with the
    sdcard_read_block trace. With `reference`, a binary without the patch, the same sequence runs there too on
    a copy of the image, and every status and every byte must be identical.
    """
    sys.path.insert(0, str(BASE))
    from Emulation import emmc
    import random
    import re
    import tempfile
    user_size = 4 << 30
    user_blocks = user_size // 512
    window = (EMMC_BOOT + (1 << 30), 3 << 20)
    overlay_offset = window[0] + (1 << 20) + 4096
    regions = {
        'user-window': (window[0], random.Random(7061).randbytes(window[1])),
        'user-end': (EMMC_BOOT + user_size - (256 << 10), random.Random(7062).randbytes(256 << 10)),
        'boot1-end': (EMMC_BOOT // 2 - (128 << 10), random.Random(7063).randbytes(128 << 10)),
        'boot2-head': (EMMC_BOOT // 2, random.Random(7064).randbytes(128 << 10)),
    }
    overlay_data = random.Random(7065).randbytes(192 << 10)
    window_block = (window[0] - EMMC_BOOT) // 512
    overlay_block = (overlay_offset - EMMC_BOOT) // 512
    sequence = emmc_read_sequence(user_blocks, window_block, overlay_block)
    payloads = {'write-cmd24': random.Random(7066).randbytes(512),
                'write-cmd25-cmd23': random.Random(7067).randbytes(4 * 512)}
    image_model = {}                                                 # image block -> 512 bytes (absent: zeros)

    def store(offset, data):
        for index in range(0, len(data), 512):
            image_model[(offset + index) // 512] = data[index:index + 512]

    for offset, data in regions.values():
        store(offset, data)
    store(overlay_offset, overlay_data)
    expected = {}
    for name, kind, partition, first, count, cmd23 in sequence:
        base = EMMC_PART_BASE[partition] // 512
        if kind == 'write':
            store((base + first) * 512, payloads[name])
        elif kind == 'erase':
            store((base + first) * 512, bytes(count * 512))
        elif kind == 'read':
            inside = max(0, min(count, user_blocks - first)) if partition == 0 else count
            expected[name] = b''.join(image_model.get(base + first + i, bytes(512)) for i in range(inside))

    result = {'passed': False, 'checks': {}, 'steps': {}}
    checks = result['checks']
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        folder = Path(folder)
        base_image, overlay = folder / 'base.qcow2', folder / 'overlay.qcow2'
        emmc.qemu_img('create', '-f', 'qcow2', base_image, str(EMMC_BOOT + user_size))
        for name, (offset, data) in regions.items():
            (folder / f'{name}.raw').write_bytes(data)
            emmc.qemu_img('convert', '-n', '-f', 'raw', folder / f'{name}.raw', '--target-image-opts',
                          emmc.region(base_image, offset, len(data)))
        emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', base_image, overlay)
        (folder / 'overlay.raw').write_bytes(overlay_data)
        emmc.qemu_img('convert', '-n', '-f', 'raw', folder / 'overlay.raw', '--target-image-opts',
                      emmc.region(overlay, overlay_offset, len(overlay_data)))
        (folder / 'bios.bin').write_bytes(bytes(4096))
        runs = {'patched': (exe, overlay)}
        if reference:
            twin = folder / 'overlay-reference.qcow2'
            emmc.qemu_img('create', '-f', 'qcow2', '-F', 'qcow2', '-b', base_image, twin)
            emmc.qemu_img('convert', '-n', '-f', 'raw', folder / 'overlay.raw', '--target-image-opts',
                          emmc.region(twin, overlay_offset, len(overlay_data)))
            runs['reference'] = (Path(reference), twin)
        outcome, requests = {}, {}
        for label, (binary, image) in runs.items():
            trace = folder / f'trace-{label}.log'
            outcome[label] = run_read_sequence(binary, folder, image, user_blocks, sequence, payloads, trace)
            sizes = [int(size, 16) for size in re.findall(r'sdcard_read_block addr 0x[0-9a-f]+ size 0x([0-9a-f]+)',
                                                         trace.read_text(errors='replace'))]
            requests[label] = {'requests': len(sizes), 'bytes': sum(sizes), 'largest': max(sizes, default=0),
                               'single_block': sum(1 for size in sizes if size == 512)}
        patched = outcome['patched']
        reads = [name for name, kind, *_ in sequence if kind == 'read']
        mismatched = [name for name in reads if patched[name]['data'][:len(expected[name])] != expected[name]]
        checks['reads_match_image'] = not mismatched
        checks['window_refills_beyond_1_MiB'] = requests['patched']['largest'] == 1 << 20
        checks['reads_after_write_and_erase_see_new_data'] = all(
            patched[name]['data'] == expected[name]
            for name in ('user-after-cmd24', 'user-after-cmd25', 'user-after-erase'))
        checks['commands_without_errors'] = all(
            reply['error'] == 0 and reply.get('error_end', 0) == 0
            for name, kind, *_ in sequence if name not in ('user-past-end-cmd23', 'stop-after-past-end')
            for reply in (patched[name]['status'].values() if kind != 'erase' else []))
        checks['erase_without_errors'] = patched['erase']['status']['errors'] == [0]
        checks['past_end_reports_address_error'] = bool(
            patched['user-past-end-cmd23']['status']['CMD13']['response'] & (1 << 30) or
            any(reply.get('response', 0) & (1 << 30)
                for reply in patched['user-past-end-cmd23']['status'].values()))
        checks['fewer_host_requests'] = requests['patched']['requests'] * 20 < sum(
            len(expected[name]) // 512 for name in reads)
        if reference:
            different = [name for name, *_ in sequence
                         if outcome['patched'][name]['data'] != outcome['reference'][name]['data']
                         or json.dumps(outcome['patched'][name]['status'], sort_keys=True) !=
                         json.dumps(outcome['reference'][name]['status'], sort_keys=True)]
            checks['identical_to_reference'] = not different
            result['different_from_reference'] = different
        result['mismatched'] = mismatched
        result['host_requests'] = requests
        result['steps'] = {name: {label: {'seconds': outcome[label][name]['seconds'],
                                          'bytes': len(outcome[label][name]['data']),
                                          'sha256': hashlib.sha256(outcome[label][name]['data']).hexdigest()[:16],
                                          'status': {cmd: {key: f'{value:#x}' for key, value in reply.items()}
                                                     if isinstance(reply, dict) else reply
                                                     for cmd, reply in outcome[label][name]['status'].items()}}
                                  for label in outcome}
                           for name, *_ in sequence}
        result['reference'] = str(reference) if reference else None
        result['passed'] = all(checks.values())
    return result


def test_emmc_read(exe=None, reference=None):
    """Only the read-ahead suite (patch 0005), with its own receipt; `reference` is a binary without the patch."""
    exe = Path(exe) if exe else staged()
    result = test_emmc_read_ahead(exe, reference)
    result['exe'] = {'path': str(exe), 'sha256': sha256_file(exe)}
    if reference:
        result['reference_sha256'] = sha256_file(reference)
    print(json.dumps({key: value for key, value in result.items() if key != 'steps'}, indent=1))
    receipt('test-emmc-read', result)
    return result


# ---------------------------------------------------------------- power GPIO (known issue 56)
# Minimal EL3 programs for the secure ROM at 0 (A64 machine code). PL061 at 0x0f010000: GPIODIR +0x400,
# GPIODATA with all pins in the address mask +0x3fc. Pin 0 drives gpio-pwr "shutdown", pin 1 "reset".
POWER_FIRMWARE = {
    'idle': [0x14000000],                                                    # b .
    'power-off': [0xD2A1E020,            # movz x0, #0x0f01, lsl #16
                  0x52800021,            # mov  w1, #1
                  0xB9040001,            # str  w1, [x0, #0x400]   pin 0 output
                  0xB903FC01,            # str  w1, [x0, #0x3fc]   pin 0 high
                  0x14000000],           # b .
    'reset': [0xD2A1E020, 0x52800041,    # movz x0, #0x0f01, lsl #16; mov w1, #2
              0xB9040001, 0xB903FC01,    # pin 1 output, pin 1 high
              0x14000000],
}


def qmp_events(exe, folder, firmware, extra, seconds):
    """Run the k706 machine (TCG) on one firmware; return (QMP events, still running, exit status).

    QEMU starts paused (-S); the CPU runs only after QMP is negotiated, so no event is lost. The machine
    reset at creation still happens before, so a spurious power request at reset ends QEMU at once."""
    import socket
    image = Path(folder) / f'{firmware}.bin'
    words = POWER_FIRMWARE[firmware]
    image.write_bytes(struct.pack(f'<{len(words)}I', *words).ljust(4096, b'\0'))
    port, = free_ports(1)
    argv = [str(exe), '-machine', 'k706', '-accel', 'tcg', '-display', 'none', '-nodefaults',
            '-bios', image.name, '-qmp', f'tcp:127.0.0.1:{port},server=on,wait=on', '-S', *extra]
    child = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    events = []
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                link = socket.create_connection(('127.0.0.1', port), timeout=5)
                break
            except OSError:
                if child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f'QMP not reachable: {child.stdout.read()[-600:]}')
                time.sleep(0.2)
        with link:
            stream = link.makefile('rw', encoding='utf-8', newline='\n')
            stream.readline()                                                # greeting
            for command in ('qmp_capabilities', 'cont'):                     # paused until events flow
                stream.write(json.dumps({'execute': command}) + '\n')
                stream.flush()
            link.settimeout(0.5)
            end = time.monotonic() + seconds
            while time.monotonic() < end and child.poll() is None:
                try:
                    line = stream.readline()
                except (TimeoutError, socket.timeout):
                    continue
                except OSError:
                    break
                if not line:
                    break
                message = json.loads(line)
                if 'event' in message:
                    events.append({'event': message['event'], 'data': message.get('data', {})})
            if any(event['event'] == 'SHUTDOWN' for event in events):
                try:                                                         # QEMU exits right after the event
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
            running = child.poll() is None
            if running:
                link.settimeout(5)
                try:
                    stream.write(json.dumps({'execute': 'quit'}) + '\n')
                    stream.flush()
                except OSError:
                    pass
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
    return events, running, child.returncode


def test_power_gpio(exe):
    """Known issue 56: no spurious power event at reset, and the firmware's own requests still work."""
    import tempfile
    result = {}
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        events, running, status = qmp_events(exe, folder, 'idle', [], 4.0)
        result['idle_without_no_shutdown'] = {'events': events, 'running_after_4s': running, 'exit': status}
        events, running, status = qmp_events(exe, folder, 'power-off', [], 10.0)
        result['power_off'] = {'events': events, 'running': running, 'exit': status}
        events, running, status = qmp_events(exe, folder, 'reset', ['-no-reboot'], 10.0)
        result['reset_no_reboot'] = {'events': events, 'running': running, 'exit': status}
        events, running, status = qmp_events(exe, folder, 'reset', [], 4.0)
        result['reset_reboots'] = {'events': [e for e in events if e['event'] == 'RESET'][:3],
                                   'resets': sum(1 for e in events if e['event'] == 'RESET'), 'running': running}

    def reasons(case, name):
        return [event['data'].get('reason') for event in result[case]['events'] if event['event'] == name]

    result['checks'] = {
        'idle_keeps_running': result['idle_without_no_shutdown']['running_after_4s'] and
        not [e for e in result['idle_without_no_shutdown']['events'] if e['event'] in ('SHUTDOWN', 'RESET')],
        'power_off_request_shuts_down': reasons('power_off', 'SHUTDOWN')[:1] == ['guest-shutdown'] and
        not result['power_off']['running'] and result['power_off']['exit'] == 0,
        'reset_request_with_no_reboot_stops': reasons('reset_no_reboot', 'SHUTDOWN')[:1] == ['guest-reset'] and
        not result['reset_no_reboot']['running'],
        'reset_request_reboots': result['reset_reboots']['resets'] >= 1,
    }
    result['passed'] = all(result['checks'].values())
    return result


# ---------------------------------------------------------------- demo devices (K706 NEXT interactive demo)
BRIDGE_UART = 0x70f00000                # -machine k706,touch-bridge=on: testbench input UART
DPU = 0x20300000


class QmpClient:
    """Minimal QMP client over a loopback TCP chardev; asynchronous events are skipped."""

    def __init__(self, port, timeout=30):
        import socket
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.link = socket.create_connection(('127.0.0.1', port), timeout=timeout)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        self.stream = self.link.makefile('rw', encoding='utf-8', newline='\n')
        self.stream.readline()                                             # greeting
        self.execute('qmp_capabilities')

    def execute(self, command, **arguments):
        message = {'execute': command}
        if arguments:
            message['arguments'] = arguments
        self.stream.write(json.dumps(message) + '\n')
        self.stream.flush()
        while True:
            line = self.stream.readline()
            if not line:
                raise RuntimeError(f'QMP closed after {command}')
            reply = json.loads(line)
            if 'return' in reply:
                return reply['return']
            if 'error' in reply:
                raise RuntimeError(f"QMP {command}: {reply['error']}")

    def close(self):
        self.stream.close()
        self.link.close()


def demo_machine(exe, folder, extra=(), machine='k706,touch-bridge=on'):
    """(qtest, qmp) of a qtest k706 machine with the demo devices (no guest code runs)."""
    qmp_port, qtest_port = free_ports(2)
    argv = [str(exe), '-machine', machine, '-m', '256M', '-accel', 'qtest', '-qtest',
            f'tcp:127.0.0.1:{qtest_port},server=on,wait=on', '-qtest-log', 'none', '-display', 'none',
            '-nodefaults', '-bios', 'bios.bin', '-qmp', f'tcp:127.0.0.1:{qmp_port},server=on,wait=off', *extra]
    qtest = Qtest(argv, folder, qtest_port)
    return qtest, QmpClient(qmp_port)


def bridge_read(q, limit=4096):
    """Bytes waiting in the bridge UART receive FIFO, read through STS1 and RXD as a driver does."""
    data = bytearray()
    while len(data) < limit and int(q(f'readl {BRIDGE_UART + 0x0C:#x}'), 16) & 0xFF:
        data.append(int(q(f'readl {BRIDGE_UART + 0x04:#x}'), 16) & 0xFF)
    return bytes(data)


def bridge_decode(data):
    """[(type, flags, a, b)] of 8-byte bridge packets; raises on a bad sync byte or checksum."""
    packets = []
    for start in range(0, len(data) - len(data) % 8, 8):
        p = data[start:start + 8]
        if p[0] != 0xA5 or sum(p[1:7]) & 0xFF != p[7]:
            raise ValueError(f'bad bridge packet {p.hex()}')
        packets.append((p[1], p[2], p[3] << 8 | p[4], p[5] << 8 | p[6]))
    return packets


def send_input(qmp, *events):
    qmp.execute('input-send-event', events=list(events))


def abs_event(axis, value):
    return {'type': 'abs', 'data': {'axis': axis, 'value': value}}


def btn_event(button, down):
    return {'type': 'btn', 'data': {'button': button, 'down': down}}


def test_touch_bridge(exe):
    """Input bridge of the testbench UART: QMP input events become checked packets in the receive FIFO."""
    import tempfile
    result = {'checks': {}}
    checks = result['checks']
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        folder = Path(folder)
        (folder / 'bios.bin').write_bytes(bytes(4096))
        q, qmp = demo_machine(exe, folder)
        try:
            checks['empty_at_start'] = bridge_read(q) == b''
            send_input(qmp, abs_event('x', 16384), abs_event('y', 8192))
            checks['hover_sends_nothing'] = bridge_read(q) == b''
            send_input(qmp, btn_event('left', True))
            send_input(qmp, abs_event('x', 20000), abs_event('y', 9000))
            send_input(qmp, btn_event('left', False))
            send_input(qmp, btn_event('right', True))
            send_input(qmp, btn_event('right', False))
            send_input(qmp, {'type': 'key', 'data': {'down': True, 'key': {'type': 'qcode', 'data': 'esc'}}})
            packets = bridge_decode(bridge_read(q))
            result['packets'] = packets
            checks['press_move_release'] = packets[:3] == [(1, 1, 16384, 8192), (1, 0x81, 20000, 9000),
                                                           (1, 0, 20000, 9000)]
            checks['right_button_is_back'] = packets[3:5] == [(2, 1, 158, 0), (2, 0, 158, 0)]
            checks['key_is_linux_code'] = packets[5:] == [(2, 1, 1, 0)]
            # nobody reads: 16 packets fit the FIFO, 128 wait; movement beyond that is dropped, the release is kept
            send_input(qmp, btn_event('left', True))
            for step in range(300):
                send_input(qmp, abs_event('x', step * 100), abs_event('y', step * 50))
            send_input(qmp, btn_event('left', False))
            flood = bridge_decode(bridge_read(q))
            result['flood'] = {'packets': len(flood), 'first': flood[:1], 'last': flood[-1:]}
            checks['flood_keeps_press_and_release'] = flood[0][:2] == (1, 1) and flood[-1][:2] == (1, 0) and \
                len(flood) <= 16 + 128
        finally:
            qmp.close()
            q.close()
            q.child.kill()
    result['passed'] = all(checks.values())
    return result


def read_ppm(path):
    data = Path(path).read_bytes()
    parts = data.split(b'\n', 3)
    width, height = (int(v) for v in parts[1].split())
    return width, height, parts[3]


def test_console_rotation(exe):
    """sprd-dpu console-rotation=90: the 720x1280 panel image appears as 1280x720, turned counter-clockwise."""
    import tempfile
    result = {'checks': {}}
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        folder = Path(folder)
        (folder / 'bios.bin').write_bytes(bytes(4096))
        q, qmp = demo_machine(exe, folder, ['-global', 'sprd-dpu-r4p0.console-rotation=90'], machine='k706')
        try:
            q(f'writel {DPU + 0x20:#x} {1280 << 16 | 720:#x}')                # PANEL_SIZE 720 x 1280
            q(f'writel {DPU + 0x2C:#x} 0x0')                                   # black background
            layer = DPU + 0x30
            q(f'writel {layer + 0x1C:#x} 0x0')                                 # position 0,0
            q(f'writel {layer + 0x14:#x} {20 << 16 | 10:#x}')                  # 10 wide, 20 high
            q(f'writel {layer + 0x20:#x} 0xff')                                # opaque
            q(f'writel {layer + 0x28:#x} 0xff0000')                            # solid red
            q(f'writel {layer + 0x10:#x} {1 | 1 << 13:#x}')                    # enabled solid layer
            q(f'writel {DPU + 0x04:#x} 0x1')                                   # RUN
            qmp.execute('screendump', filename='shot.ppm')
            width, height, pixels = read_ppm(folder / 'shot.ppm')

            def pixel(x, y):
                offset = (y * width + x) * 3
                return tuple(pixels[offset:offset + 3])

            result['size'] = [width, height]
            # panel (0..9, 0..19) turned counter-clockwise: console x 0..19, y 710..719
            result['checks'] = {'size_1280x720': (width, height) == (1280, 720),
                                'block_bottom_left': pixel(5, 715) == (255, 0, 0) and pixel(19, 710) == (255, 0, 0),
                                'outside_black': pixel(5, 5) == (0, 0, 0) and pixel(25, 715) == (0, 0, 0)}
        finally:
            qmp.close()
            q.close()
            q.child.kill()
    result['passed'] = all(result['checks'].values())
    return result


MIGRATION_REGISTERS = [                   # (access, address, value): state the guest would have programmed
    ('writel', 0x327E0100, 0x12345678),   # PMU APB global register (storage)
    ('writel', 0x327E1104, 0x000000F0),   # ... its set alias
    ('writel', 0x327E2024, 0x02000000),   # MM power domain: force-shutdown cleared through the clear alias
    ('writel', 0x20100010, 0x0000CAFE),   # AP AHB global register
    ('writel', 0x70100010, 0x00002001),   # UART1 IEN
    ('writel', 0x70100018, 0x0000001C),   # UART1 LCR
    ('writel', 0x70100020, 0x00000040),   # UART1 CTL2
    ('writel', 0x71400204, 0x00ABCDEF),   # SDHC r11p1 vendor DLL_DLY
    ('writel', 0x7140028C, 0x00000005),   # SDHC r11p1 vendor DEBOUNCE
    ('writew', 0x71400004, 0x00000200),   # SDHC block size
    ('writel', 0x20300020, 0x050002D0),   # DPU PANEL_SIZE
    ('writel', 0x2030002C, 0x00123456),   # DPU BG_COLOR
]
MIGRATION_READS = [('readl', 0x327E0100), ('readl', 0x327E0104), ('readl', 0x327E0024), ('readl', 0x327E010C),
                   ('readl', 0x20100010), ('readl', 0x70100010), ('readl', 0x70100018), ('readl', 0x70100020),
                   ('readl', 0x71400204), ('readl', 0x7140028C), ('readw', 0x71400004), ('readl', 0x20300020),
                   ('readl', 0x2030002C)]


def wait_migration(qmp, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = qmp.execute('query-migrate').get('status')
        if status in ('completed', 'failed', 'cancelled'):
            return status
        time.sleep(0.2)
    return 'timeout'


def test_migration(exe):
    """Device state of the k706 machine (demo devices included) survives migration to a file: registers
    programmed in one QEMU read back the same in a second one started with -incoming. The stream travels
    over loopback TCP into a file and back (Emulation/vmstate_file.py): QEMU's own file: URI fails on Windows
    (known issue 60)."""
    import tempfile
    sys.path.insert(0, str(BASE))
    from Emulation import vmstate_file
    result = {'checks': {}}
    checks = result['checks']
    source_bridge = None
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        folder = Path(folder)
        (folder / 'bios.bin').write_bytes(bytes(4096))
        q, qmp = demo_machine(exe, folder)
        try:
            for access, address, value in MIGRATION_REGISTERS:
                q(f'{access} {address:#x} {value:#x}')
            send_input(qmp, abs_event('x', 1000), abs_event('y', 2000), btn_event('left', True))
            send_input(qmp, btn_event('left', False))
            before = {f'{a} {addr:#x}': q(f'{a} {addr:#x}') for a, addr in MIGRATION_READS}
            qmp.execute('stop')
            saver = vmstate_file.Saver(folder / 'state.bin', timeout=120)
            saver.start()
            qmp.execute('migrate', uri=saver.uri)
            result['source_status'] = wait_migration(qmp)
            result['saved'] = saver.finish(timeout=120)
        finally:
            qmp.close()
            q.close()
            q.child.kill()
        port = vmstate_file.free_port()
        q, qmp = demo_machine(exe, folder, ['-incoming', f'tcp:127.0.0.1:{port}'])
        try:
            result['loaded'] = vmstate_file.load(folder / 'state.bin', port,
                                                 expected_sha256=result['saved']['sha256'])
            result['destination_status'] = wait_migration(qmp)
            after = {f'{a} {addr:#x}': q(f'{a} {addr:#x}') for a, addr in MIGRATION_READS}
            source_bridge = bridge_decode(bridge_read(q))
        finally:
            qmp.close()
            q.close()
            q.child.kill()
    result['before'], result['after'], result['bridge_after'] = before, after, source_bridge
    checks['migrated'] = result['source_status'] == 'completed' and result['destination_status'] == 'completed'
    checks['registers_restored'] = before == after
    checks['power_domain_on'] = int(after['readl 0x327e010c'], 16) & 0x00FF0000 == 0
    checks['bridge_queue_restored'] = source_bridge == [(1, 1, 1000, 2000), (1, 0, 1000, 2000)]
    result['passed'] = all(checks.values())
    return result


def test_power():
    """Only the power GPIO check (known issue 56), with its own receipt."""
    result = test_power_gpio(staged())
    print(json.dumps(result, indent=1))
    receipt('test-power', result)
    return result


def status():
    pins = lock()
    print(json.dumps({
        'msys2': (MSYS / 'usr' / 'bin' / 'bash.exe').is_file(),
        'gcc': (MSYS / 'ucrt64' / 'bin' / 'gcc.exe').is_file(),
        'qemu_tarball': (DOWNLOADS / pins['qemu']['file']).is_file(),
        'source_tree': source_tree().is_dir(),
        'build': (build_dir() / 'build.ninja').is_file(),
        'staged': staged().is_file(),
        'standard_qemu_untouched': (LOCAL / 'qemu' / 'qemu-system-aarch64.exe').is_file(),
        'pins': {k: pins[k] for k in ('msys2_base', 'qemu')},
    }, indent=1))


def run_stock(seconds=60.0, smp=4, mem=2048, icount=False):
    argv = [sys.executable, '-B', str(BASE / 'Emulation' / 'stock.py'), '--profile', 'k706',
            '--seconds', str(seconds), '--smp', str(smp), '--mem', str(mem)] + (['--icount'] if icount else [])
    return subprocess.run(argv, cwd=BASE).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('step', choices=('setup', 'fetch', 'prepare', 'configure', 'build', 'test', 'test-power',
                                         'test-emmc-read', 'test-demo', 'status', 'run-stock'))
    parser.add_argument('--exe', help='test-emmc-read: binary to test (default: the staged one)')
    parser.add_argument('--reference', help='test-emmc-read: binary without patch 0005 to compare with')
    parser.add_argument('--seconds', type=float, default=60.0)
    parser.add_argument('--smp', type=int, default=4)
    parser.add_argument('--mem', type=int, default=2048)
    parser.add_argument('--icount', action='store_true')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--stage', default='bin',
                        help='build/test: staging folder under Local/k706-qemu (default bin; use another one, e.g. '
                             'bin-next, while a run is using bin)')
    parser.add_argument('--fresh', action='store_true',
                        help='prepare: re-extract the pristine tree; configure: start from an empty build directory')
    parser.add_argument('--update', action='store_true', help='setup: also run a full MSYS2 system update')
    options = parser.parse_args()
    global STAGE
    if not re.fullmatch(r'bin[-\w]*', options.stage):
        parser.error('--stage must be bin or start with bin-')
    STAGE = options.stage
    if options.step == 'build':
        build(options.jobs)
    elif options.step == 'run-stock':
        return run_stock(options.seconds, options.smp, options.mem, options.icount)
    elif options.step == 'prepare':
        prepare(options.fresh)
    elif options.step == 'configure':
        configure(options.fresh)
    elif options.step == 'setup':
        setup(options.update)
    elif options.step == 'test-emmc-read':
        test_emmc_read(options.exe, options.reference)
    else:
        globals()[options.step.replace('-', '_')]()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
