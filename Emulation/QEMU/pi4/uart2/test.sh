umask 077
lab=$HOME/k706-pi4-lab
stage=$lab/Local/caros-pi-stage
q=$lab/Local/k706-qemu-unix
bin=$lab/Local/k706-qemu/bin-gicv2
new=$HOME/caros-pi4-cm
export PATH=$PATH:/usr/sbin
cd "$new"
export PYTHONPATH=$stage:$stage/Emulation
export K706_QEMU_IMG=$bin/qemu-img
export PYTHONDONTWRITEBYTECODE=1
export PATH=$new/env/bin:$bin:$PATH
export PYTHONPATH=$new:$PYTHONPATH
work="$new/gl140"
src="$q/src/qemu-11.1.4"
export LD_LIBRARY_PATH="$work/deps/usr/lib/aarch64-linux-gnu:$new/K13-gpu/runtime/usr/lib/aarch64-linux-gnu"
export PKG_CONFIG_PATH="$work/deps/usr/lib/aarch64-linux-gnu/pkgconfig"
export XDG_RUNTIME_DIR="$work"
export MESA_SHADER_CACHE_DIR="$work/cache"
set -eu
ulimit -c 0
mkdir -p uart2/ram/{sys,proc,bin,dev}
cp K13-gpu/runtime/usr/bin/busybox uart2/ram/bin/
ln -sfn busybox uart2/ram/bin/sh
cp uart2/init.sh uart2/ram/init
chmod +x uart2/ram/init
(cd uart2/ram && find . | cpio -o -H newc --quiet > ../native.cpio)
python3 uart2/native.py
python3 uart2/verify.py uart2/qemu-gl-bt -M k706,el3=off,pmic-reset=on,entropy-bridge=on -cpu host,pmu=off -smp 4 -m 2560 -accel kvm -nodefaults -no-reboot -nic none \
    -serial null -serial stdio -serial null -monitor none -display none \
    -chardev socket,id=k706bt,path=uart2/test.sock,server=off \
    -device loader,file=lab414/Image,addr=0x80080000,force-raw=on \
    -device loader,file=uart2/native.dtb,addr=0x83000000,force-raw=on \
    -device loader,file=uart2/native.cpio,addr=0x84000000,force-raw=on
grep -a 'UART2_COUNT=256' uart2/test.log
