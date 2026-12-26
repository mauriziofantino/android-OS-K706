import json,socket,sys,os,time
from pathlib import Path
os.chdir(sys.argv[1])
sock=socket.socket(socket.AF_UNIX)
sock.settimeout(5)
sock.connect('qmp.sock')
f=sock.makefile('rb')
f.readline()
def q(action,**args):
    sock.sendall(json.dumps(dict(execute=action,arguments=args)).encode()+b'\n')
    while True:
        reply=json.loads(f.readline())
        if 'error' in reply:
            raise ValueError(reply)
        if 'return' in reply:
            return reply['return']
q('qmp_capabilities')
print(q('query-status'),q('query-kvm'),len(q('query-cpus-fast')))
for action in sys.argv[2:]:
    if action=='start':
        assert len(q('query-cpus-fast'))==4
        assert q('query-kvm')['enabled']==('kvm,kernel-irqchip=on' in json.loads(Path('args.json').read_text()))
        print(q('cont'))
    elif action=='screen':
        q('screendump',filename='screen.ppm')
    else:
        print(q(action))
