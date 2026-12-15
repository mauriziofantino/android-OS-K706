"""Offline K706 DT contract filter and pin-checked comparison. Never emit chosen IDs."""
import argparse
import base64
import collections
import hashlib
import json
from pathlib import Path
import re
import struct
import time
import urllib.request
import zipfile

DEV = Path(__file__).resolve().parents[1]
DT = DEV.parent / 'ROCO_K706_Backup_V3' / 'Kernel' / 'device-tree'
PANEL = 'hx8279_sl101pm32d1720_b06_wuxga'
LOCK = Path(__file__).with_name('source-lock.json')


def cells(data):
    return [row[0] for row in struct.iter_unpack('>I', data)]


def contract():
    raw = {p.relative_to(DT).as_posix(): p.read_bytes() for p in DT.rglob('*') if p.is_file()}
    bindings = collections.defaultdict(list)
    for path, content in raw.items():
        if path.endswith('/compatible'):
            node = path.rsplit('/', 1)[0]
            state = raw.get(node + '/status', b'unspecified').rstrip(b'\0').decode('ascii', 'replace')
            for token in content.rstrip(b'\0').split(b'\0'):
                bindings[token.decode('ascii', 'replace')].append([node, state])
    lcd = 'lcds/' + PANEL + '/'
    timing = {k.split('/')[-1]: cells(v)[0] for k, v in raw.items()
              if k.startswith(lcd + 'display-timings/timing0/') and not k.endswith('/name')}
    totals = [sum(timing[axis + suffix] for suffix in ('active', 'sync-len', 'back-porch', 'front-porch'))
              for axis in ('h', 'v')]
    lcd_spec = {'name': PANEL, 'timing': timing, 'totals': totals,
                'approx_hz': timing['clock-frequency'] / totals[0] / totals[1],
                'logical_android': [1280, 720], 'rotation': 'verify HWC, touch and camera separately',
                'reset': cells(raw[lcd + 'sprd,reset-on-sequence']),
                'lanes': cells(raw[lcd + 'sprd,dsi-lane-number'])[0],
                'initial_command_bytes': len(raw[lcd + 'sprd,initial-command']),
                'initial_command_sha256': hashlib.sha256(raw[lcd + 'sprd,initial-command']).hexdigest()}
    aliases = {k.split('/')[-1]: v.rstrip(b'\0').decode() for k, v in raw.items() if k.startswith('aliases/serial')}
    chosen = raw['chosen/bootargs'].decode('utf-8', 'replace').rstrip('\0').split()
    parts = {'model': raw['model'].rstrip(b'\0').decode(), 'panel': lcd_spec, 'aliases': aliases,
             'hardware': [s for s in chosen if s.split('=')[0] in {
                 'androidboot.hardware', 'androidboot.auto.chipid', 'androidboot.auto.efuse',
                 'androidboot.verifiedbootstate', 'androidboot.flash.locked', 'androidboot.vbmeta.avb_version'}],
             'ram_cells': cells(raw['memory/reg']), 'panel_selected': ('lcd_name=' + PANEL) in chosen,
             'bindings': dict(sorted(bindings.items()))}
    return parts


def comparison(contract, fetch):
    table = json.loads(LOCK.read_text(encoding='utf-8'))
    results = {}
    for label, urls in table.items():
        tokens = set()
        count = 0
        for url, expected in urls.items():
            data = fetch(url)
            if url.endswith('format=TEXT'):
                data = base64.b64decode(data)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError('source changed: ' + url)
            count += 1
            source = data.decode('utf-8', 'replace')
            for prop in re.findall(r'\bcompatible\s*=\s*([^;}]+)', source):
                tokens.update(re.findall(r'"([^"\n]+)"', prop))
        common = set(contract['bindings']) & tokens
        results[label] = {'files': count, 'literal_intersection': sorted(common),
                          'caution': 'Sampled names only, not a driver test or support fraction'}
    return results


def read_url(url):
    with urllib.request.urlopen(url, timeout=25) as f:
        return f.read(2097152)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fetch-pins', action='store_true')
    record = contract()
    if parser.parse_args().fetch_pins:
        record['source_samples'] = comparison(record, read_url)
    name = 'bsp/' + str(time.time_ns()) + '.json'
    with zipfile.ZipFile(DEV / 'Local/Session.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(name, json.dumps(record, indent=2))
    print(name, record['model'], len(record['bindings']), record['panel'])
