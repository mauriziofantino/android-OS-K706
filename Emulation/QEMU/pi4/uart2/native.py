from Emulation import stock
from pathlib import Path
import struct
w=Path('uart2')
t=stock.fdt.Tree.parse(Path('gl140/android.dtb').read_bytes())
blk=t.root.child('virtio_mmio@70d01000',True)
blk.set('compatible','virtio,mmio')
blk.set('reg',[0,0x70d01000,0,512])
blk.set('interrupts',[0,241,4])
blk.set('dma-coherent',b'')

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
chosen=t.find('/chosen')
chosen.set('linux,initrd-end',struct.pack('>Q',0x84000000+(w/'native.cpio').stat().st_size))
chosen.set('bootargs','earlycon=sprd_serial,0x70100000,115200n8 console=ttyS1,115200n8 loglevel=5 panic=1 rdinit=/init mem=896M lcd_name=hx8279_sl101pm32d1720_b06_wuxga virtio_gpu.fbdev=0')
(w/'native.dtb').write_bytes(t.serialize())
