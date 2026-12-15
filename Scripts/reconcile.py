"""Cross-check the existing research pack without editing or executing any of it."""
import argparse
import csv
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path
from verify import DEV, LOCAL, digest, require
sys.path.insert(0, str(DEV))
from MCU.qf05 import firmware, FLASH


def crosscheck(analysis):
    source = analysis / 'kernel-modernization'
    contents = {p.relative_to(analysis).as_posix(): digest(p) for p in analysis.rglob('*') if p.is_file()}
    require(digest(source / 'CHATGPT_HANDOFF.md') ==
            '6ea98ec31bf4861b666e2d6520765245eaecfb241ddc5ba654843b3a057d5113', 'handoff revision')
    data = firmware()
    assembly = (analysis / 'mcu/listing_resolved.txt').read_text(encoding='utf-8-sig')
    addresses = set()
    for match in re.finditer(r'^(08[0-9a-fA-F]{6})\s+([0-9a-fA-F]{4,8})\s+', assembly, re.M):
        offset = int(match[1], 16) - FLASH
        instruction = bytes.fromhex(match[2])
        require(data[offset:offset + len(instruction)] == instruction, 'listing disagreement ' + match[1])
        addresses.add(offset)
    require(len(addresses) == 13639, 'incomplete listing')
    with zipfile.ZipFile(LOCAL / 'Inventory.zip') as z:
        catalog = json.loads(z.read('catalog.json'))
    with zipfile.ZipFile(LOCAL / 'Firmware.zip') as z:
        raw = json.loads(z.read('report.json'))
    index = source / 'data'
    old = json.loads((index / 'evidence_index.json').read_text(encoding='utf-8-sig'))
    files = json.loads((index / 'artifacts_inventory.json').read_text(encoding='utf-8-sig'))
    known = set(raw['sha256'].values()) | {v.get('sha256') for v in catalog['files'].values()}
    summary = dict(assembly_addresses=len(addresses), previous_evidence=old['count'],
                   analysis_files=len(contents), artifact_matches=[row['id'] for row in files if row['sha256'] in known])
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['artifact', 'kind', 'bits', 'arch_or_package', 'needed', 'name_resolution_gaps',
                     'compatibility', 'status', 'limitation'])
    names = {(row['bits'], Path(key).name) for key, row in catalog['elf'].items()}
    for key, elf in sorted(catalog['elf'].items()):
        deps = sorted(set(elf['needs']))
        lost = [name for name in deps if (elf['bits'], name) not in names]
        assessment = 'unknown'
        if key.endswith('.ko'):
            assessment = 'rebuild or replace; 4.14 module'
        elif key.startswith('vendor:'):
            assessment = 'proprietary interface review'
        writer.writerow([key, 'ELF', elf['bits'], elf['arch'], ';'.join(deps), ';'.join(lost),
                         assessment, 'NOT TESTED', 'filename search, not symbol/namespace resolution'])
    for key, apk in sorted(catalog['apk'].items()):
        assessment = 'adapter candidate' if key in catalog['hits'] else 'unknown'
        writer.writerow([key, 'APK', '', apk['package'], ';'.join(apk['native']), '', assessment,
                         'NOT TESTED', 'static manifest and embedded library names only'])
    tag = 'prior/' + str(time.time_ns()) + '/'
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(tag + 'files.json', json.dumps(contents, indent=2))
        archive.writestr(tag + 'crosscheck.json', json.dumps(summary, indent=2))
        archive.writestr(tag + 'abi.csv', out.getvalue())
    print(tag, summary['analysis_files'], summary['assembly_addresses'],
          summary['previous_evidence'], len(summary['artifact_matches']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('analysis', type=Path)
    crosscheck(parser.parse_args().analysis)
