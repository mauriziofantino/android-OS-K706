"""Offline-only K706 preflight; no checkout, network, mounting or hardware access.

Pass a local, authorized, complete Git checkout of the pinned Aidata source with
--aidata to inspect committed blobs (never execute a donor build file). Without
one the result is BLOCKED, not a claim that any implementation is missing.
"""
import argparse
import ast
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

DEV = Path(__file__).resolve().parents[1]
LOCAL = DEV / 'Local'
BSP = DEV / 'BSP'
PINS = json.loads((BSP / 'source-lock.json').read_text(encoding='utf-8'))
REV = '94d5c92b036753d524c6dcdcf06a6827dad8d616'
KERNEL = DEV.parent / 'ROCO_K706_Backup_V3/Kernel'
MODULES = 'adt1061/modules/'
BUILD = MODULES + 'BUILD.bazel'
EXPECTED_BUILD = next(value for url, value in PINS['adt1061'].items() if url.endswith('/' + BUILD))
LABELS = {
    'PM-002': ['sprd_hw_cpufreq', 'sprd_hw_cpufreq_normal', 'sprd_top_dvfs', 'sprd_apsys_dvfs'],
    'PM-009': ['snd_soc_sprd_codec_sc2730'],
    'PM-011': ['sprd_gpu_pd'],
    'PM-021': ['sprd_iommu'],
    'PM-023': ['gpu_sched', 'panfrost'],
    'PM-024': ['sprd_drm'],
    'PM-029': ['sprd_wcn'],
    'PM-033': ['sprd_audio_sipc', 'sprd_audio_mem', 'sprd_audio_dsp', 'sprd_audio_cpboot',
               'snd_soc_sprd_vbc_v4', 'snd_soc_sprd_vbc_v4_sc2730'],
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def panel_table(data, padding=False):
    # Candidate vendor header: packet type, delay field, big-endian length.
    position = 0
    entries = []
    sizes = {0x13: 1, 0x23: 2}
    while position < len(data):
        if padding and position + 1 == len(data) and data[position] == 0:
            position += 1
            break
        require(len(data) - position >= 4, 'truncated panel header')
        kind, delay, size = struct.unpack_from('>BBH', data, position)
        require(kind in sizes and sizes[kind] == size, 'unmodeled panel operation')
        require(position + 4 + size <= len(data), 'truncated panel payload')
        entries.append((kind, delay, size))
        position += 4 + size
    require(entries and position == len(data), 'empty panel input')
    return {'count': len(entries), 'packet_types': sorted({row[0] for row in entries}),
            'delays': [(i, row[1]) for i, row in enumerate(entries) if row[1]],
            'bytes': len(data), 'sha256': sha(data)}


def git(repo, *args, binary=False):
    # A local tree is read as Git objects. No submodules, smudge, hooks or lazy
    # object fetch. Refuse a partial clone before inspecting blobs.
    argv = ['git', '--no-pager', '--no-lazy-fetch', '-C', str(repo), *args]
    child = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=45,
                           env=dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='file',
                                    GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0'))
    require(child.returncode == 0, child.stderr.decode(errors='replace')[:320])
    return child.stdout if binary else child.stdout.decode('utf-8', 'replace')


def patch_check(sample):
    patch = BSP / 'ums512-k706.patch'
    pin = next(value for url, value in PINS['ack-6.12'].items() if 'ums512-1h10.dts?' in url)
    require(sha(sample) == pin, 'board reference does not match ACK sample')
    records = []
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as folder:
        root = Path(folder)
        dts = root / 'arch/arm64/boot/dts/sprd'
        dts.mkdir(parents=True)
        original = dts / 'ums512-1h10.dts'
        original.write_bytes(sample)
        for options in (['--check'], [], ['--reverse', '--check']):
            # Never let Git locate the project index: this is an unversioned scratch tree.
            argv = ['git', 'apply', '--whitespace=error', *options, str(patch)]
            result = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                                    env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)),
                                    text=True, timeout=12)
            records.append([argv, result.returncode, result.stdout, result.stderr])
            require(result.returncode == 0, result.stderr)
        board = (dts / 'ums512-k706.dts').read_text(encoding='utf-8')
        config = (root / 'arch/arm64/configs/roco-k706.config').read_text(encoding='utf-8')
        require(original.read_bytes() == sample, 'existing board was touched')
        baseline = sample.decode('utf-8')
        labels = set(re.findall(r'&(\w+)', board))
        require(labels <= set(re.findall(r'&(\w+)', baseline)), 'unknown reference label')
        require('serial0 = &uart0;' in board and 'serial1 = &uart1;' in board,
                'port alias contract')
        require('stdout-path = "serial1:115200n8";' in board, 'console ownership')
        for name in ('uart0', 'sdio0', 'sdio3'):
            require(re.search('&' + name + r'\s*\{[^}]*status = "disabled";', board), 'unsafe review target')
        raw = (LOCAL / 'Image').read_bytes()
        cfg = gzip.decompress(raw.split(b'IKCFG_ST', 1)[1].split(b'IKCFG_ED', 1)[0]).decode()
        flags = [s for s in config.splitlines() if s.startswith('CONFIG_')]
        return {'apply': records, 'sha256': sha(patch.read_bytes()), 'labels': sorted(labels),
                'requested': flags, 'not_set_as_requested_in_guest': [s for s in flags if s not in cfg.splitlines()],
                'dtc': 'NOT TESTED: requires full pinned ACK + binding and build dependencies'}


def body_report(data):
    # Evidence filter, not a C compiler. An implementation marker alone is not
    # proof of closure, a working driver, or a binding on the K706.
    text = re.sub(r'/\*.*?\*/|//[^\n]*', '', data.decode('utf-8', 'replace'), flags=re.S)
    return {
        'sha256': sha(data), 'size': len(data),
        'spdx': re.findall(rb'SPDX-License-Identifier:\s*([^\r\n*]+)', data[:2048])[0].decode(errors='replace').strip()
                if b'SPDX-License-Identifier:' in data[:2048] and re.search(rb'SPDX-License-Identifier:\s*([^\r\n*]+)', data[:2048])
                else 'unknown',
        'functions': sorted(set(re.findall(r'(?m)^[\w\s*]+?\b([a-zA-Z_]\w+)\s*\([^;{}]*\)\s*\{', text))
                            - {'if', 'else', 'for', 'while', 'switch'}),
        'matches': sorted(set(re.findall(r'\.compatible\s*=\s*"([^"]+)"', text))),
        'firmware_literals': sorted(set(re.findall(r'(?:MODULE_FIRMWARE\(|request_firmware\([^,]+,)\s*"([^"]+)"', text))),
        'headers': sorted(set(re.findall(r'(?m)^\s*#\s*include\s*[<"]([^>"]+)[>"]', text))),
        'calls': sorted(set(re.findall(r'\b((?:devm_|of_|clk_|regulator_|dma_|iommu_|snd_|drm_|request_firmware|pm_runtime_)[a-zA-Z0-9_]*)\(', text))),
    }


def module_declarations(source):
    # Starlark is not executed. Handle simple, literal calls only. Do not infer
    # glob/variable/conditional source sets or complete dependency closure.
    declarations = {}
    tree = ast.parse(source)
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not getattr(call.func, 'id', '').endswith('ddk_module'):
            continue
        fields = {arg.arg: arg.value for arg in call.keywords}
        label = getattr(fields.get('name'), 'value', None)
        if not isinstance(label, str):
            continue
        row = {'location': call.lineno, 'dynamic': []}
        for key in ('srcs', 'deps', 'hdrs'):
            expr = fields.get(key)
            row[key] = []
            if expr is None:
                continue
            if not isinstance(expr, (ast.Tuple, ast.List)) or not all(
                    isinstance(item, ast.Constant) and isinstance(item.value, str) for item in expr.elts):
                row['dynamic'].append(key)
            row[key] = [item.value for item in ast.walk(expr) if isinstance(item, ast.Constant)
                        and isinstance(item.value, str)]
        declarations[label] = row
    return declarations


def donor(repository, matches):
    result = {'repo': 'https://github.com/mmetem55/adt1061_kernel', 'commit': REV,
              'build_sha256': EXPECTED_BUILD, 'path': BUILD, 'labels': LABELS,
              'compiled': False, 'complete': 'unknown', 'status': 'BLOCKED: no local pinned tree'}
    if repository is None:
        return result
    require(git(repository, 'rev-parse', '--verify', REV + '^{commit}').strip() == REV,
            'target commit not locally present')
    def blob(path):
        return git(repository, 'cat-file', 'blob', REV + ':' + path, binary=True)
    build = blob(BUILD)
    require(sha(build) == EXPECTED_BUILD, 'different build revision')
    all_files = git(repository, 'ls-tree', '-r', '--name-only', REV, '--',
                    MODULES, 'arch/arm64/boot/dts/sprd').splitlines()
    declarations = module_declarations(build.decode('utf-8'))
    result['status'] = 'PARTIAL: static bodies, not Kleaf resolution'
    result['declarations'] = declarations
    found = {}
    for file in sorted(all_files):
        if not file.startswith(MODULES) or not file.endswith('.c'):
            continue
        data = blob(file)
        report = body_report(data)
        report['k706_tokens'] = sorted(matches & set(report['matches']))
        found[file] = report
    result['bodies'] = found
    result['module_review'] = {}
    for name in sorted({label for names in LABELS.values() for label in names}):
        if name not in declarations:
            result['module_review'][name] = {'status': 'unresolved or generated label'}
            continue
        declaration = declarations[name]
        names = [MODULES + key for key in declaration['srcs'] if key.endswith('.c')]
        verified = [path for path in names if path in found and found[path]['functions']]
        result['module_review'][name] = {'direct_c': names, 'confirmed_body_markers': verified,
            'missing_or_unresolved': sorted(set(names) - set(verified)),
            'dynamic': declaration['dynamic'], 'closed': False}
    return result



def kernel_btf(image):
    """Parse embedded BTF strictly as a type-name inventory, not a KMI export list."""
    from Emulation.arm64 import IMAGE_HASH
    require(sha(image) == IMAGE_HASH, 'review GKI revision before changing the comparison')
    marker = struct.pack('<HBBI', 0xeb9f, 1, 0, 24)
    require(image.count(marker) == 1, 'ambiguous BTF header')
    offset = image.index(marker)
    start, length, strings, string_size = struct.unpack_from('<4I', image, offset + 8)
    base = offset + 24
    require(start + length == strings and base + strings + string_size <= len(image), 'bad BTF size')
    names = image[base + strings:base + strings + string_size]
    require(names[:1] == b'\0', 'invalid BTF name table')
    pos = base + start
    end = pos + length
    counts = {}
    types = set()
    functions = set()
    variables = set()
    # Kind-specific trailing fields from include/uapi/linux/btf.h.
    fixed = {1: 4, 2: 0, 3: 12, 7: 0, 8: 0, 9: 0, 10: 0, 11: 0, 12: 0,
             14: 4, 16: 0, 17: 4, 18: 0}
    variable = {4: 12, 5: 12, 6: 8, 13: 8, 15: 12, 19: 12}
    while pos < end:
        name_at, info, _ = struct.unpack_from('<III', image, pos)
        kind = (info >> 24) & 0x1f
        count = info & 65535
        require(kind in fixed or kind in variable, 'unknown BTF kind')
        pos += 12 + fixed.get(kind, 0) + count * variable.get(kind, 0)
        require(name_at < len(names) and pos <= end, 'BTF overrun')
        counts[kind] = counts.get(kind, 0) + 1
        if name_at and kind in (4, 5, 12, 14):
            name = names[name_at:names.index(b'\0', name_at)].decode('utf-8', 'replace')
            if kind == 12:
                functions.add(name)
            elif kind == 14:
                variables.add(name)
            else:
                types.add(name)
    require(pos == end and len(functions) > 100, 'BTF parse did not close')
    return {'offset': offset, 'functions': len(functions), 'variables': len(variables),
            'aggregate_types': len(types), 'counts': counts, 'sha256': IMAGE_HASH}, functions | variables


def module_review(catalog):
    import io
    sys.path.insert(0, str(DEV))
    sys.path.insert(0, str(DEV / 'Scripts'))
    from inventory import getfile
    from elftools.elf.elffile import ELFFile
    btf, names = kernel_btf((LOCAL / 'Image').read_bytes())
    result = {
        'gki': btf, 'modules': {},
        'scope': 'Static undefined ELF symbols vs BTF function/variable names. Not a loader, ABI check, export list, signing proof or coverage score.',
    }
    all_imports = set()
    for key in sorted(catalog['modules']):
        file = getfile(key, catalog)
        elf = ELFFile(io.BytesIO(file))
        require(elf['e_machine'] == 'EM_AARCH64' and elf['e_type'] == 'ET_REL', 'unexpected stock module')
        symbols = elf.get_section_by_name('.symtab')
        require(symbols is not None, 'no symbol table: ' + key)
        imports = {symbol.name for symbol in symbols.iter_symbols()
                   if symbol['st_shndx'] == 'SHN_UNDEF' and symbol.name}
        all_imports.update(imports)
        modinfo = elf.get_section_by_name('.modinfo')
        attrs = {}
        if modinfo is not None:
            for word in modinfo.data().split(b'\0'):
                name, sep, value = word.partition(b'=')
                if sep and name in (b'vermagic', b'depends', b'license', b'firmware'):
                    attrs.setdefault(name.decode(), []).append(value.decode(errors='replace'))
        result['modules'][Path(key).name] = {
            'sha256': sha(file), 'elf_imports': len(imports), 'btf_name_hits': len(imports & names),
            'not_seen_in_guest_btf': sorted(imports - names), 'observed_modinfo': attrs,
        }
    result['unique_imports'] = len(all_imports)
    result['not_seen_in_guest_btf'] = len(all_imports - names)
    return result



def provider_graph():
    """Resolve stock provider cells; never interpret a phandle as an address/clock ID."""
    root = KERNEL / 'device-tree'
    handles = {}
    for file in root.rglob('phandle'):
        value = file.read_bytes()
        require(len(value) == 4 and value not in handles, 'duplicate or malformed phandle')
        handles[value] = file.parent.relative_to(root).as_posix()
    widths = {
        'clocks': ('#clock-cells', 'clock-names'),
        'dmas': ('#dma-cells', 'dma-names'),
        'iommus': ('#iommu-cells', None),
        'resets': ('#reset-cells', 'reset-names'),
        'power-domains': ('#power-domain-cells', 'power-domain-names'),
        'hwlocks': ('#hwlock-cells', 'hwlock-names'),
    }
    seeds = [
        'soc/ap-apb/serial@70000000', 'soc/ap-apb/serial@70100000',
        'soc/ap-apb/sdio@71400000', 'soc/aon/spi@32100000',
        'soc/mm/gpu@60000000', 'soc/ap-ahb/dpu@20300000',
        'soc/ap-ahb/dsi@20400000', 'soc/agcp/vbc@33480000',
        'soc/mm/mm_domain', 'soc/pmu-gate', 'soc/ap-ahb/iommu@20300000',
        'soc/aon/cpudvfs-dev@322a8000', 'soc/aon/topdvfsctrl@322a0000',
        'soc/clock-controller@20200000', 'soc/clock-controller@32080000',
        'soc/agcp/agdsp-access', 'soc/aon/spi@32100000/pmic@0/adc@504',
    ]
    seen = set()
    queue = list(seeds)
    edges = []
    warnings = []
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        origin = root / path
        require(origin.is_dir(), 'missing contract root ' + path)
        for file in sorted(origin.iterdir()):
            if not file.is_file():
                continue
            spelling = file.name
            if spelling not in widths and not spelling.endswith('-supply'):
                continue
            field, names_field = widths.get(spelling, (None, None))
            data = file.read_bytes()
            pos = 0
            names = []
            if names_field and (origin / names_field).is_file():
                names = (origin / names_field).read_bytes().rstrip(b'\x00').decode().split('\x00')
            index = 0
            while pos < len(data):
                token = data[pos:pos + 4]
                pos += 4
                provider = handles.get(token)
                require(provider is not None, f'unknown provider in {path}/{spelling}')
                target = root / provider
                width = 0
                if field:
                    require((target / field).is_file(), 'missing provider cells ' + provider)
                    width = struct.unpack('>I', (target / field).read_bytes())[0]
                require(width <= 8 and pos + 4 * width <= len(data), 'truncated provider cells')
                args = struct.unpack_from('>' + 'I' * width, data, pos)
                pos += 4 * width
                state = target / 'status'
                enabled = not state.is_file() or state.read_bytes().rstrip(b'\x00') in (b'okay', b'ok')
                if not enabled:
                    warnings.append('disabled provider: ' + provider)
                edges.append({'consumer': path, 'property': spelling, 'provider': provider,
                              'index': index, 'name': names[index] if index < len(names) else None,
                              'args': args, 'provider_enabled_or_implicit': enabled})
                index += 1
                if provider not in seen:
                    queue.append(provider)
            if names and len(names) != index:
                warnings.append('parallel name count: ' + path + '/' + spelling)
    parent = handles.get((root / 'interrupt-parent').read_bytes())
    require(parent == 'interrupt-controller@12000000', 'unexpected main IRQ parent')
    return {'roots': seeds, 'visited': len(seen), 'edges': edges, 'warnings': warnings,
            'interrupt_parent': parent,
            'scope': 'Typed edges only. Vendor syscons, OPP and custom reset/power properties need a separate binding review.'}


def survey(analysis, aidata=None):
    pins = {digest: key for key, items in PINS.items() for digest in items.values()}
    prior = {}
    board = None
    for file in sorted(analysis.rglob('*')):
        if file.suffix not in ('.dts', '.dtsi', '.c', '.h') or not file.is_file():
            continue
        raw = file.read_bytes()
        label = pins.get(sha(raw))
        if not label:
            continue
        if label == 'ack-6.12' and file.name == 'ums512-1h10.dts':
            board = raw
        prior.setdefault(label, []).append([file.name, sha(raw)])
    require(board is not None, 'local hash-equivalent 1H10 reference needed')
    with zipfile.ZipFile(LOCAL / 'Session.zip') as old:
        reference = json.loads(old.read('bsp/compare-final.json'))
    with zipfile.ZipFile(LOCAL / 'Inventory.zip') as z:
        stock = json.loads(z.read('catalog.json'))
    modules = sorted(Path(key).name for key in stock['modules'])
    matches = {token.decode('ascii', 'replace') for path in (KERNEL / 'device-tree').rglob('compatible')
               if path.is_file() for token in path.read_bytes().rstrip(b'\0').split(b'\0')}
    kcfg = gzip.decompress((KERNEL / 'kernel_config.gz').read_bytes()).decode().splitlines()
    report = {'test': 'T-BSP', 'target': 'C / offline', 'hardware': 'none', 'mcu': None,
              'kernel': 'ACK 6.12 board reference, no product Image built', 'tool': sha(Path(__file__).read_bytes()),
              'review_only': True, 'references': prior, 'stock_modules': modules,
              'patch': patch_check(board), 'drivers': {}, 'panel': {}, 'aidata': donor(aidata, matches)}
    report['module_review'] = module_review(stock)
    report['providers'] = provider_graph()
    panel = KERNEL / 'device-tree/lcds/hx8279_sl101pm32d1720_b06_wuxga'
    for command in ('initial', 'sleep-in', 'sleep-out'):
        path = panel / ('sprd,' + command + '-command')
        report['panel'][command] = panel_table(path.read_bytes(), command == 'initial')
    with (DEV / 'Documentation/DRIVER_COMPATIBILITY_MATRIX.csv').open(encoding='utf-8-sig', newline='') as file:
        for row in csv.DictReader(file):
            if row['kind'] != 'driver':
                continue
            field = row['kernel_interface']
            tokens = sorted({tok.strip() for tok in re.split(r'[|;]', field) if tok.strip() in matches})
            report['drivers'][row['id']] = {
                'runtime_literals': tokens,
                'stock_config_exact': sorted({s.strip() for s in re.split(r'[|;]', field) if s.strip() in kcfg}),
                'modules': [item for item in modules if item in field],
                'prior_source_literal_match_only': {
                    label: sorted(set(tokens) & set(source['literal_intersection']))
                    for label, source in reference.items() if label.startswith(('moto-', 'ossuret-', 'ack-6.12'))},
            }
    require(len(report['drivers']) == 58, 'legacy driver row count')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('analysis', type=Path)
    parser.add_argument('--aidata', type=Path)
    args = parser.parse_args()
    result = survey(args.analysis, args.aidata)
    stamp = 'bsp/' + str(time.time_ns()) + '/audit.json'
    with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(stamp, json.dumps(result, indent=2))
    print(stamp, len(result['drivers']), 'driver rows;', len(result['stock_modules']), 'modules')
    print('Aidata:', result['aidata']['status'])
    print('Patch applied, reverse check clean; missing from virtual config:',
          result['patch']['not_set_as_requested_in_guest'])
    print('Panel input record count', result['panel']['initial']['count'])
