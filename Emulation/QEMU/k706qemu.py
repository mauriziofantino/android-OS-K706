"""Reproducible build of the customized K706 QEMU (project-local MSYS2 UCRT64 toolchain).

Subcommands (run in order the first time; each is idempotent):
  setup      download MSYS2 base, extract to Local/msys64, initialise keyring, install the pinned package set
  fetch      download the pinned QEMU release tarball (SHA-256 + optional OpenPGP signature check)
  prepare    extract a fresh source tree and apply Emulation/QEMU/src (new files) and patches/*.patch
  configure  configure an aarch64-softmmu build (no downloads, docs or GUI)
  build      compile and stage qemu-system-aarch64.exe under Local/k706-qemu/bin
  test       run machine/device listing checks against the staged binary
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
import shutil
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
]
# --disable-plugins: TCG plugins are not needed for the K706 machine, and on Windows their
# import library is produced by dlltool, which cannot handle the spaces that meson's resolved
# (long-form) project path contains.
CONFIGURE = ['--target-list=aarch64-softmmu', '--disable-docs', '--disable-werror', '--disable-download',
             '--disable-sdl', '--disable-gtk', '--disable-vnc', '--disable-curses', '--disable-spice',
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
    applied = tree / '.k706-applied'
    applied.mkdir(exist_ok=True)
    current = {p.name: p for p in sorted((HERE / 'patches').glob('*.patch'))}
    for name in sorted(set(state['patches']) - set(current), reverse=True):
        git_apply(tree, applied / name, reverse=True)
        del state['patches'][name]
    changes = []
    for name, patch in current.items():
        digest = sha256_file(patch)
        if state['patches'].get(name) == digest:
            continue
        if name in state['patches']:
            git_apply(tree, applied / name, reverse=True)
        git_apply(tree, patch)
        shutil.copyfile(patch, applied / name)
        state['patches'][name] = digest
        changes.append(name)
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


def dll_closure(binary):
    """DLLs imported (recursively) from the UCRT64 runtime, found with objdump -p."""
    runtime = MSYS / 'ucrt64' / 'bin'
    seen, pending = set(), [Path(binary)]
    while pending:
        current = pending.pop()
        dump = bash(f'objdump -p {q(current)}', check=False).stdout
        for line in dump.splitlines():
            line = line.strip()
            if line.startswith('DLL Name:'):
                name = line.split(':', 1)[1].strip()
                candidate = runtime / name
                if candidate.is_file() and name.lower() not in seen:
                    seen.add(name.lower())
                    pending.append(candidate)
    return sorted(runtime / name for name in {p for p in seen})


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
    stage = WORK / 'bin'
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    exe = out / 'qemu-system-aarch64.exe'
    shutil.copy2(exe, stage / 'qemu-k706-system-aarch64.exe')
    dlls = dll_closure(exe)
    for dll in dlls:
        shutil.copy2(dll, stage / dll.name)
    result = {'elapsed_s': elapsed, 'exe_sha256': sha256_file(exe), 'exe_bytes': exe.stat().st_size,
              'dlls': [d.name for d in dlls], 'source': lock()['qemu']}
    print(json.dumps(result, indent=1))
    receipt('build', result)


def staged():
    return WORK / 'bin' / 'qemu-k706-system-aarch64.exe'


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
    checks['passed'] = checks['machine_k706'] and checks['virt_present'] and all(checks['devices'].values())
    print(json.dumps(checks, indent=1))
    receipt('test', checks)
    return checks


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
    parser.add_argument('step', choices=('setup', 'fetch', 'prepare', 'configure', 'build', 'test', 'status',
                                         'run-stock'))
    parser.add_argument('--seconds', type=float, default=60.0)
    parser.add_argument('--smp', type=int, default=4)
    parser.add_argument('--mem', type=int, default=2048)
    parser.add_argument('--icount', action='store_true')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--fresh', action='store_true',
                        help='prepare: re-extract the pristine tree; configure: start from an empty build directory')
    parser.add_argument('--update', action='store_true', help='setup: also run a full MSYS2 system update')
    options = parser.parse_args()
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
    else:
        globals()[options.step]()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
