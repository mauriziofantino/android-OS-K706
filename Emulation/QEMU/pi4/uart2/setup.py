from pathlib import Path
from Emulation import stock,caros_build as b
import json,sys,shutil,os
home=Path.cwd()
base=home/sys.argv[2]
run=home/sys.argv[1]
assert base.parent==run.parent==home and not (base/'vm.pid').exists()
assert 'System halted' in (base/'console.log').read_bytes()[-500:].decode(errors='ignore')
run.mkdir(mode=0o700)
disk=run/'boot.qcow2'
b.STORE=run
b.make_layer(disk,base/'boot.qcow2')
for name in ('Image','rd.gz'):
    shutil.copyfile(base/name,run/name)
t=stock.fdt.Tree.parse((base/'board.dtb').read_bytes())

def enable_bt(t):
    aliases=t.find('/aliases')
    node=t.find(aliases.text('serial2'))
    source=t.find(aliases.text('serial0'))
    assert node.cells('reg')==[0,0x70200000,0,256]
    assert node.cells('interrupts')==[0,4,4]
    assert source.strings('clock-names')==node.strings('clock-names')
    node.set('clocks',source.get('clocks'))
    node.delete('dmas')
    node.delete('dma-names')
    node.set('status','okay')
enable_bt(t)

(run/'board.dtb').write_bytes(t.serialize())
cmd=json.loads((base/'args.json').read_text())
cmd[cmd.index('-drive')+1]='if=sd,index=0,format=qcow2,file='+str(disk)
cmd[3]=str(home/'uart2/qemu-gl-bt')
assert cmd[0]=='taskset' and cmd[cmd.index('-nic')+1]=='none'
if not any('id=k706bt,' in arg for arg in cmd):
    cmd+=['-chardev','socket,id=k706bt,path=uart2.sock,server=on,wait=off']
(run/'args.json').write_text(json.dumps(cmd,indent=2))
