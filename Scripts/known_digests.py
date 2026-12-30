"""SHA-256 of the private firmware files, kept outside Git.

Several programs accept a firmware file only when it is byte-identical to the one examined on the lab PC. The
digests of those files are private evidence. They are read from Local/firmware-digests.json, which Git ignores:
a flat JSON object {"name": "64 hexadecimal digits"}. A name is the path of the file on the device
("/vendor/lib64/hw/gralloc.ums512.so"), the member of Local/Firmware.zip ("boot/Image") or a label such as
"mcu.bin" or "ota/2026/update.zip".

There is no fallback: without a valid entry known() raises, so a file that cannot be checked is never accepted.
Another computer needs a copy of the record from the lab PC; Scripts/k706_bundle.py export adds it to the bundle.
"""
import json
from pathlib import Path
import re

LOCAL = Path(__file__).resolve().parents[1] / 'Local'
RECORD = 'firmware-digests.json'


def known(name, local=LOCAL):
    """Recorded SHA-256 of one private file, in lowercase hexadecimal digits."""
    record = Path(local) / RECORD
    try:
        value = json.loads(record.read_text(encoding='utf-8'))[name]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f'{name} cannot be checked: no digest in the private record {record} '
                           f'({type(error).__name__}). Copy that file from the lab PC.') from error
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise RuntimeError(f'{name} cannot be checked: invalid digest in the private record {record}')
    return value
