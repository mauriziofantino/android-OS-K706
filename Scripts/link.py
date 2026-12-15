"""Offline evidence for the K706 framework ↔ JNI ↔ UART boundary. No APK loading."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile
from inventory import IMAGES, LOCAL, Ext4, require, digest
from elftools.elf.elffile import ELFFile
import capstone as cs

DEXDUMP = Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk/build-tools/36.0.0/dexdump.exe'


def android_classes(blob, package):
    out = {}
    with tempfile.TemporaryDirectory(dir=LOCAL / 'tmp') as stage:
        scratch = Path(stage)
        with zipfile.ZipFile(io.BytesIO(blob)) as jar:
            for filename in jar.namelist():
                if not re.fullmatch(r'classes\d*\.dex', filename):
                    continue
                dex = jar.read(filename)
                if not re.search(rb'(?i)mcu|ttyS0|goc_serial', dex):
                    continue
                source = scratch / filename
                source.write_bytes(dex)
                env = dict(os.environ, TMP=stage, TEMP=stage)
                child = subprocess.Popen([str(DEXDUMP), '-d', str(source)], stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         cwd=stage, env=env)
                selection = None
                for line in child.stdout:
                    if line.startswith(b'Class #'):
                        selection = None
                    if b'Class descriptor' in line:
                        name = line.split(b"'")[1]
                        if re.search(rb'(?i)mcu|SerialPort;|qf.*(?:uart|serial|protocol|packet|checksum|comdata)', name):
                            selection = name.decode('ascii', 'replace')
                            out[selection] = bytearray()
                    if selection:
                        out[selection].extend(line)
                require(child.wait() == 0, 'dexdump failed: ' + package + ' ' + filename)
    return {key: bytes(data) for key, data in out.items()}


def native(blob):
    elf = ELFFile(io.BytesIO(blob))
    text = elf.get_section_by_name('.text')
    symbols = elf.get_section_by_name('.dynsym')
    listing = [f'{s.name}: {s.entry.st_value:#x} size {s.entry.st_size}' for s in symbols.iter_symbols()]
    if elf.elfclass == 64:
        decoder = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        decoder.skipdata = True
        for sec in (elf.get_section_by_name('.plt'), text):
            if sec is not None:
                for insn in decoder.disasm(sec.data(), sec['sh_addr']):
                    listing.append(f'{insn.address:06x} {insn.mnemonic} {insn.op_str}')
    return '\n'.join(listing)


def audit(qf_only=False):
    results = {}
    report = {'script': digest(Path(__file__)), 'dexdump': digest(DEXDUMP), 'paths': {}, 'classes': {}}
    with zipfile.ZipFile(IMAGES) as z, IMAGES.open('rb') as stream:
        fs = Ext4(stream, z.getinfo('raw/system.img'))
        for path, num, node in fs.paths():
            qf_path = '/system/priv-app/QF_Framework/QF_Framework.apk'
            if qf_only and path != qf_path:
                continue
            if path != qf_path and not re.fullmatch(r'/system/(?:lib(?:64)?/libmcuserialport\.so|framework/(?:services|framework)\.jar)', path):
                continue
            data = fs.file_data(node)
            report['paths'][path] = hashlib.sha256(data).hexdigest()
            print(path, len(data), flush=True)
            if path.endswith('.so'):
                results['jni/' + ('64' if '64' in path else '32') + '.txt'] = native(data)
            else:
                classes = android_classes(data, path)
                for key, content in classes.items():
                    location = 'framework/' + str(len(report['classes'])) + '.txt'
                    report['classes'][location] = key
                    results[location] = content
                print('classes', len(classes), flush=True)
    require(len(report['paths']) == (1 if qf_only else 5), 'unexpected paths')
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as vault:
        tag = 'link/' + str(os.getpid()) + '/'
        vault.writestr(tag + 'index.json', json.dumps(report, indent=2))
        for key, data in results.items():
            vault.writestr(tag + key, data)
    print('private static report', tag)


if __name__ == '__main__':
    import sys
    audit('--qf-only' in sys.argv)
