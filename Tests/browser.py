"""Exercise the panel in a disposable loopback-only Edge profile.
The browser observer is injected into the test server only, never the product API.
"""
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

BASE = Path(__file__).resolve().parents[1]
LOCAL = BASE / 'Local'
sys.path.insert(0, str(BASE))
from Testbench.lab import Bench, Handler

BROWSER = Path(os.environ.get('ProgramFiles(x86)', '')) / 'Microsoft/Edge/Application/msedge.exe'

TEST_JS = r"""
(async function(){
  const verify = (success, message) => {
    if (!success) throw Error(message);
  };
  const byId = id => document.getElementById(id);
  const wait = async () => {
    while (document.body.dataset.busy !== 'false') {
      await new Promise(resolve=>setTimeout(resolve,35));
    }
    verify(!byId('notice').textContent, 'request error: '+byId('notice').textContent);
  };
  const click = async (selector) => {
    const before = document.body.dataset.rendered;
    const item = document.querySelector(selector);
    verify(item && !item.disabled && item.getClientRects().length, 'not interactive '+selector);
    item.click();
    await wait();
    verify(before !== document.body.dataset.rendered, 'no render '+selector);
  };
  const changes = [];
  try {
    await wait();
    verify(document.querySelector('nav button[disabled]').disabled, 'physical button');
    if ('@MODE@' === 'firmware') {
      await click('#vehicle-acc');
      verify(byId('count').textContent === 'ON', 'simulated ACC');
      changes.push('simulated ACC');
      await click('[data-mode="firmware"]');
      verify(byId('sim').hidden && byId('models').hidden, 'models still visible');
      verify(byId('frames').textContent === '0', 'not an empty firmware boot');
      changes.push('fresh firmware');
      await click('#bootComplete');
      verify(byId('frames').textContent === '4', 'boot frame count');
      verify(byId('packets').textContent.includes('QF05.V02.13'), 'missing version');
      changes.push('boot reply and version');
      byId('vol').value = 12;
      await click('#sendVolume');
      verify(byId('packets').textContent.includes('volume reply 12'), 'missing volume reply');
      verify(byId('frames').textContent === '5', 'response count');
      changes.push('firmware volume response');
    } else {
      await click('[data-mode="replay"]');
      verify(byId('transportControls').hidden, 'write surface in replay');
      await click('#next');
      await click('#next');
      verify(byId('frames').textContent === '2 / 5', 'cursor');
      changes.push('replay cursor and write gating');
      await click('#reset');
      verify(byId('frames').textContent === '0 / 5', 'reset cursor');
      changes.push('rewind');
      for (let n=0; n<5; ++n) await click('#next');
      verify(byId('next').disabled, 'should stop at end');
      changes.push('replay end');
    }
    verify(document.documentElement.scrollWidth <= window.innerWidth + 1, 'horizontal overflow');
    const receipt = {
      passed:true, mode:document.body.dataset.mode, changes,
      frames:byId('frames').textContent, badge:byId('mode').textContent,
      size:[window.innerWidth,window.innerHeight], height:document.documentElement.scrollHeight
    };
    await fetch('/browser-result',{method:'POST',body:JSON.stringify(receipt)});
  } catch (err) {
    const failure = {passed:false,changes,error:String(err)};
    await fetch('/browser-result',{method:'POST',body:JSON.stringify(failure)});
  }
})();
"""


class Observed(Handler):
    def do_GET(self):
        if self.path != '/':
            return super().do_GET()
        html = (BASE / 'Testbench/index.html').read_text(encoding='utf-8')
        script = TEST_JS.replace('@MODE@', self.server.target)
        html = html.replace('</body>', '<script>' + script + '</script></body>')
        self.answer(200, html.encode('utf-8'), 'text/html')

    def do_POST(self):
        if self.path == '/browser-result' and self.permitted():
            length = int(self.headers.get('Content-Length', '0'))
            if 1 <= length <= 4096:
                self.server.observed = json.loads(self.rfile.read(length))
                self.answer(200, {'received': True})
                return
        return super().do_POST()


def check(target, width=1480, height=1390):
    if not BROWSER.is_file():
        raise RuntimeError('No supported local Edge binary')
    stamp = 'browser/' + str(time.time_ns()) + '/'
    log = {
        'test': 'T-UI', 'software': 'Edge headless and HTTP v1', 'kernel': None,
        'target': target, 'hardware': 'SIL only', 'mcu': 'Unicorn or verified recording',
        'limitations': 'local desktop viewport, no Android renderer',
        'panel_sha': hashlib.sha256((BASE / 'Testbench/index.html').read_bytes()).hexdigest(),
        'test_sha': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    scratch = Path(tempfile.mkdtemp(dir=LOCAL / 'tmp'))
    screen = scratch / 'panel.png'
    passed = False
    try:
        with ThreadingHTTPServer(('127.0.0.1', 0), Observed) as http:
            http.bench = Bench()
            http.target = target
            http.observed = None
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            url = f'http://127.0.0.1:{http.server_port}/'
            args = [
                str(BROWSER), '--headless=new', '--no-first-run', '--no-default-browser-check',
                '--disable-background-networking', '--disable-sync',
                '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                '--user-data-dir=' + str(scratch / 'profile'),
                '--window-size=' + str(width) + ',' + str(height), '--force-device-scale-factor=1',
                '--virtual-time-budget=20000', '--screenshot=' + str(screen), url,
            ]
            log['args'] = args
            try:
                child = subprocess.run(
                    args, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, errors='replace', timeout=110,
                    env=dict(os.environ, TEMP=str(scratch), TMP=str(scratch)),
                )
                log['exit'] = child.returncode
                log['stderr'] = child.stderr[-2000:]
                log['observer'] = http.observed
            finally:
                http.shutdown()
                worker.join(timeout=5)
            passed = bool(screen.exists() and http.observed and http.observed.get('passed')
                          and http.observed.get('mode') == target and child.returncode == 0)
    finally:
        with zipfile.ZipFile(LOCAL / 'S2.zip', 'a', zipfile.ZIP_DEFLATED) as archive:
            if screen.is_file():
                pixels = screen.read_bytes()
                log['sha256'] = hashlib.sha256(pixels).hexdigest()
                archive.writestr(stamp + 'panel.png', pixels)
                if passed:
                    (LOCAL / ('S2-' + target + '.png')).write_bytes(pixels)
            log['passed'] = passed
            archive.writestr(stamp + 'result.json', json.dumps(log, indent=2))
        for _ in range(8):
            try:
                shutil.rmtree(scratch)
                break
            except OSError:
                time.sleep(0.4)
    print(stamp, log.get('observer'), 'verified', passed)
    return passed


if __name__ == '__main__':
    modes = sys.argv[1:] or ['firmware', 'replay']
    if any(mode not in ('firmware', 'replay') for mode in modes):
        raise ValueError('unsupported UI suite')
    results = [check(mode) for mode in modes]
    raise SystemExit(not all(results))
