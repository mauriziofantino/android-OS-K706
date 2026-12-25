from pathlib import Path
import shlex
import subprocess
import json

home = Path.cwd()
work = home / 'v3d140'
objects = home / 'objects'
source = objects / 'hw/display/sprd_dpu.c'
code = source.read_text()
marker = 'static bool sprd_dpu_update_display(void *opaque)'
assert code.count(marker) == 1
code = code.replace(marker, (work / 'scanout.h').read_text() + '\n' + marker)
marker = '    s->drawn_updates = s->updates;'
assert code.count(marker) == 1
code = code.replace(marker, marker + """
    if ((s->running || s->frames) && v3d_scanout(s, surface)) {
        qemu_console_update(s->con, 0, 0, out_w, out_h);
        return true;
    }""")
(work / 'dpu.c').write_text(code)
build = Path.home() / 'k706-pi4-lab/Local/k706-qemu-unix/build'
libs = home / 'K13-gpu/runtime/usr/lib/aarch64-linux-gnu'
headers = home / 'K13-gpu/runtime/usr/include'
subprocess.run(['gcc','-O3','-fPIC','-I'+str(headers),'-c',work/'compose.c','-o',work/'gpu.o'],check=True)
rows = json.loads(subprocess.check_output(['ninja','-t','compdb','-x'],cwd=build))
link, = [r for r in rows if r['output']=='qemu-system-aarch64']
argv = shlex.split(link['command'])
for obj in objects.glob('*.o'):
    if obj.stem == 'sprd_adi':
        continue
    row, = [r for r in rows if r['file'].endswith('/'+obj.stem+'.c') and r['output'] in argv]
    if obj.stem == 'sprd_dpu':
        cmd = shlex.split(row['command'])
        obj = work / 'sprd_dpu.o'
        for flag in ['-o','-MQ','-MF']:
            cmd[cmd.index(flag)+1] = str(obj) + ('.d' if flag=='-MF' else '')
        cmd[cmd.index('-c')+1] = str(work/'dpu.c')
        cmd[1:1] = ['-iquote',str(objects/'include'),'-I'+str(objects/'include')]
        subprocess.run(cmd,cwd=build,check=True)
    index = argv.index(row['output'])
    argv[index] = str(obj)
    if obj.stem == 'sprd_glb':
        argv.insert(index,str(objects/'sprd_adi.o'))
argv[argv.index('-o')+1] = str(work/'qemu-v3d')
argv.extend([str(work/'gpu.o'),'-L'+str(libs),'-Wl,-rpath,'+str(libs),'-lGLESv2','-l:libEGL.so.1','-l:libgbm.so.1'])
subprocess.run(argv,cwd=build,check=True)
subprocess.run([work/'qemu-v3d','--version'],check=True)
