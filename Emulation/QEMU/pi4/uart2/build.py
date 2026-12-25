from pathlib import Path
import json, shlex, subprocess, re, os
home = Path.cwd()
work = home / 'gl140'
objects = home / 'objects'
build = Path.home() / 'k706-pi4-lab/Local/k706-qemu-unix/build'
src = build.parent / 'src/qemu-11.1.4'
headers = work / 'deps/usr/include'
libs = work / 'deps/usr/lib/aarch64-linux-gnu'
config = (build / 'config-host.h').read_text()
for feature in ('CONFIG_GBM','CONFIG_OPENGL','HAVE_DRM_H'):
    config = config.replace('#undef '+feature, '#define '+feature+' 1')
config += '\n#define VIRGL_VERSION_MAJOR 1\n#define VIRGL_VERSION_MINOR 1\n#define VIRGL_VERSION_MICRO 0\n'
board = (objects / 'hw/arm/k706.c').read_text()
marker = '    k706_create_gic(kms, sysmem);'
assert board.count(marker) == 1
board = board.replace(marker,marker+"""
    /* Reserved for K706 graphics and the two read-only test drives. */
    for (unsigned i = 0; i < 3; i++) {
        sysbus_create_simple("virtio-mmio", 0x70d00000 + i * 0x1000,
                             qdev_get_gpio_in(kms->gic, 240 + i));
    }
    if (serial_hd(3)) {
        pl011_create(0x70d10000, qdev_get_gpio_in(kms->gic, 243), serial_hd(3));
    }""")
board = '#include "qemu/osdep.h"\n#include "hw/char/pl011.h"\n'+board

def put(path,data):
    if not path.exists() or path.read_text() != data:
        path.write_text(data)
board = board.replace('    memory_region_add_subregion_overlap(secure_sysmem, 0, sysmem, -1);',
    '    if (kms->el3) {\n        memory_region_add_subregion_overlap(secure_sysmem, 0, sysmem, -1);\n    }')
put(work/'config-host.h',config)
board = board.replace('#include "hw/char/sprd_uart.h"', '#include "hw/char/sprd_uart.h"\n#include "chardev/char.h"')
marker = '    k706_create_sprd_uart(kms, K706_UART1, K706_SPI_UART1, serial_hd(1));'
assert board.count(marker) == 1
board = board.replace(marker,marker+"""
    /* Bluetooth UART: a named port, independent of MCU, console and VSM. */
    Chardev *bt = qemu_chr_find("k706bt");
    if (bt) {
        k706_create_sprd_uart(kms, 0x70200000, 4, bt);
    }""")
put(work/'k706-bt.c',board)
rows = json.loads(subprocess.check_output(['ninja','-t','compdb','-x'],cwd=build))
link, = [r for r in rows if r['output']=='qemu-system-aarch64']
argv = shlex.split(link['command'])
by_output = {r['output']:r for r in rows if r['output'] in argv}
extra = []
def build_one(row, source):
    cmd = shlex.split(row['command'])
    obj = work / (source.name+'.o')
    if obj.exists() and obj.stat().st_mtime > max(source.stat().st_mtime,(work/'config-host.h').stat().st_mtime):
        return str(obj)
    for flag in ['-o','-MQ','-MF']:
        cmd[cmd.index(flag)+1] = str(obj) + ('.d' if flag=='-MF' else '')
    cmd[cmd.index('-c')+1] = str(source)
    cmd[1:1] = ['-iquote',str(work),'-iquote',str(objects/'include'),'-I'+str(objects/'include'),'-I'+str(headers),'-I'+str(headers/'virgl'),'-I'+str(headers/'libdrm'),'-I'+str(build/'ui')]
    cmd.extend(['-iquote',str((build/row['file']).resolve().parent),'-g0','-O1'])
    print(source.name,flush=True)
    subprocess.run(cmd,cwd=build,check=True)
    return str(obj)

def lookup(name):
    row, = [r for r in by_output.values() if r['file'].endswith('/'+name)]
    return row
for name in ['ui/shader.c','ui/console-gl.c','ui/egl-helpers.c','ui/egl-context.c','ui/egl-headless.c','hw/display/virtio-gpu-gl.c','hw/display/virtio-gpu-virgl.c']:
    recipe = 'ui/vnc.c' if name.startswith('ui/') else 'hw/display/virtio-gpu.c'
    if name == 'ui/egl-helpers.c':
        code = (src/name).read_text()
        cleanup = code.index('void egl_cleanup(void)')
        a = code.index('#ifdef CONFIG_GBM',cleanup)
        b = code.index('    if (qemu_egl_display)',a)
        end = code.index('\n}',b)
        put(work/'egl-helpers.c',code[:a]+code[b:end]+'\n'+code[a:b]+code[end:])
        extra.append(build_one(lookup(recipe),work/'egl-helpers.c'))
    else:
        extra.append(build_one(lookup(recipe),src/name))
for name in ['qapi-types-ui.c','qapi-visit-ui.c','qapi-introspect.c']:
    row, = [r for r in rows if r['file'].endswith('qapi/'+name) and r['output'].startswith('libqemuutil')]
    extra.append(build_one(row,build/'qapi'/name))
for obj in objects.glob('*.o'):
    if obj.stem=='sprd_adi':
        extra.append(str(obj))
        continue
    row = lookup(obj.stem+'.c')
    if obj.stem=='k706':
        obj = build_one(row,work/'k706-bt.c')
    if row['file'].endswith('/sprd_dpu.c'):
        obj = build_one(row,home/'v3d140/dpu.c')
    argv[argv.index(row['output'])] = str(obj)
for row in by_output.values():
    if row['output'] not in argv or not row['file'].endswith('.c'):
        continue
    source = (build/row['file']).resolve()
    if source.is_file() and (re.search(r'CONFIG_OPENGL|CONFIG_GBM|VIRGL_VERSION|HAVE_DRM_H',source.read_text(errors='ignore')) or str(source).endswith('/ui/console.c') or source.name in ('display-surface.c','virtio-gpu.c','virtio-gpu-base.c')):
        argv[argv.index(row['output'])] = build_one(row,source)
argv[argv.index('-o')+1] = str(home/'uart2/qemu-gl-bt')
argv[1:1] = extra
argv.extend([str(home/'v3d140/gpu.o'),'-L'+str(libs),'-L'+str(home/'K13-gpu/runtime/usr/lib/aarch64-linux-gnu'),'-Wl,-rpath,'+os.environ['LD_LIBRARY_PATH'],'-lvirglrenderer','-lepoxy','-lGLESv2','-l:libEGL.so.1','-l:libgbm.so.1','-l:libdrm.so.2'])
subprocess.run(argv,cwd=build,check=True)
subprocess.run([home/'uart2/qemu-gl-bt','--version'],check=True)
