"""JVM cross-test and D8 Android bytecode generation. Not a platform build."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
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


def build():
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
        evidence['passed'] = True
    stamp = 'android/' + str(time.time_ns()) + '/'
    with zipfile.ZipFile(LOCAL / 'Session.zip', 'a', zipfile.ZIP_DEFLATED) as log:
        log.writestr(stamp + 'result.json', json.dumps(evidence, indent=2))
        log.writestr(stamp + 'classes.dex', binary)
    print(stamp, 'fixtures', len(output.splitlines()), 'DEX bytes', len(binary), evidence['dex_sha256'])


if __name__ == '__main__':
    build()
