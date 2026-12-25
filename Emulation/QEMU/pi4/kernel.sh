set -eo pipefail
export PATH=/usr/bin:/bin
export BASE=/aosp/roco-virgl-414
export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-android-
export CLANG_TRIPLE=aarch64-linux-gnu-
export PATH=/aosp/src/prebuilts/clang/host/linux-x86/clang-r353983c/bin:/aosp/src/prebuilts/gcc/linux-x86/aarch64/aarch64-linux-android-4.9/bin:$PATH
export TMPDIR=$BASE/tmp
export KBUILD_BUILD_USER=roco
export KBUILD_BUILD_HOST=pi4-kvm
mkdir "$BASE"
mkdir "$BASE"/{tmp,src}
gzip -dc ROCO_K706_Backup_V3/Kernel/kernel_config.gz > "$BASE/radio.config"
cd "$BASE"
clang.real --version
curl -fLsS --max-time 200 https://codeload.github.com/strongtz/linux-sprd/tar.gz/d834a127aa46356c63bd5a59bc6d86c66ea371be | tar xz --strip-components=1 -C src
cd src
find scripts arch/arm64 -type f -name '*.sh' -exec chmod u+x {} +
chmod u+x scripts/{config,setlocalversion,link-vmlinux.sh}
cp ../radio.config .config
scripts/config -e DRM_VIRTIO_GPU -e DRM_TTM -e VIRTIO_BLK -d DEBUG_INFO -d DRM_FBDEV_EMULATION
cd "$BASE/src"
if ! grep -q '^CFLAGS_sprd_dfs_auto_drv.o' drivers/devfreq/sprd/Makefile; then
    echo 'CFLAGS_sprd_dfs_auto_drv.o += -I$(src)' >> drivers/devfreq/sprd/Makefile
fi
cd "$BASE/src"
python3 - <<'PY'
from pathlib import Path
path=Path('drivers/gpu/drm/virtio/virtgpu_drv.c')
s=path.read_text()
old='module_virtio_driver(virtio_gpu_driver);'
assert s.count(old)==1
path.write_text(s.replace(old,"""/* K706: keep the native SPRD panel as the primary DRM device. */
#ifdef MODULE
module_virtio_driver(virtio_gpu_driver);
#else
static int __init k706_virtio_gpu_register(void)
{
    return register_virtio_driver(&virtio_gpu_driver);
}
late_initcall_sync(k706_virtio_gpu_register);
#endif"""))
PY
cd "$BASE/src"
km=(make -j12 -k CC=clang.real HOSTCC=gcc HOSTCFLAGS='-O2 -fcommon' KCFLAGS='-Wno-error')
"${km[@]}" olddefconfig > ../conf.log 2>&1
"${km[@]}" Image > ../build.log 2>&1
echo DONE
