# Graphics profiles of the STOCK configuration (W-33)

**Scope.** The Mali-G52 of the UMS512 has no emulation model, so the original Mali EGL driver cannot create a
context and SurfaceFlinger aborts (E-S3-SF-MALI). W-33 adds a *selectable, testbench-only* software renderer
so that the original Android 10 userspace can progress past S8, while the unmodified stack stays available as
the negative control. SwiftShader is an engineering instrument for the testbench, not the production renderer:
the physical K706 must eventually use the Mali-G52 through the modern UMS512 kernel (see "Future graphics
architecture").

| Profile | Selection | What differs from the original firmware | Fidelity |
|---|---|---|---|
| `STOCK_MALI` | `stock.py --graphics mali` (default) | Nothing | Original graphics stack; fails at EGL context creation because no GPU exists (negative control) |
| `STOCK_SWIFTSHADER` | `stock.py --graphics swiftshader` | One copy-on-write eMMC layer, change set below | Original kernel, SurfaceFlinger (QF build), gralloc, HWC, DRM/DPU drivers, apps and services; 64-bit GLES rendered by SwiftShader on the CPU; **not** an unmodified STOCK environment |
| future accelerated backend | not implemented | to be decided (below) | — |

## Phase 1 — compatibility investigation (static, reproducible)

`py -3.11 -B Emulation/graphics/swiftshader.py all` re-runs everything below from the pinned download.

**Provenance (E-S3-SWS-PROVENANCE).** `system-images;android-29;default;arm64-v8a` revision 8 from Google's
SDK repository (manifest `https://dl.google.com/android/repository/sys-img/android/sys-img2-3.xml`), archive
`arm64-v8a-29_r08.zip`, 498,049,256 bytes, SHA-1 `fa0d67d7…4e264` equal to the manifest, SHA-256
`7fd1610e…0acdd`. Build `Android/sdk_phone64_arm64/emulator64_arm64:10/QSR1.211112.002/7910984:userdebug/test-keys`.
`vendor.img` is a GPT disk (one ext4 partition `vendor`, offset 1 MiB, 56,623,104 bytes; ro_compat
`shared_blocks`). All values are pinned in `Emulation/graphics/swiftshader.lock.json`; binaries stay in `Local/`.

**Version and build configuration.** SwiftShader 4.1.0.5, `GL_VERSION` string "OpenGL ES 3.0 SwiftShader 4.1.0.5".
The AOSP android10 `external/swiftshader` build defines `HAVE_GRALLOC1`.

| Library | Bytes | SHA-256 | build-id |
|---|---|---|---|
| `/lib64/egl/libEGL_swiftshader.so` | 2,723,168 | `bff96edc…9d8760` | `51dcc2fc…` |
| `/lib64/egl/libGLESv1_CM_swiftshader.so` | 13,412,832 | `fc4e2ced…e6c2b3` | `521bf97f…` |
| `/lib64/egl/libGLESv2_swiftshader.so` | 14,037,264 | `e415dd4b…768e8d` | `417574eb…` |

**32-bit (E-S3-SWS-ABI32).** The image is 64-bit only (`ro.vendor.product.cpu.abilist32` empty, no `/lib/egl`),
and Google publishes no armeabi-v7a API 29 system image (only arm64-v8a, x86, x86_64 in both manifests). The
K706 is `zygote64_32`; see "32-bit processes" below.

**ELF, namespaces, symbols (E-S3-SWS-ABI).** All three libraries are ELF64 AArch64 with the same `NEEDED` set:
`liblog libcutils libhardware libnativewindow libsync libc++ libc libm libdl`. In the original
`/system/etc/ld.config.29.txt` the `sphal` namespace (search `/odm/lib64:/vendor/lib64:/vendor/lib64/hw`,
permitted `/odm/lib64:/vendor/lib64:/system/vendor/lib64`) links `liblog libnativewindow libsync libc libm
libdl` from `default` (LL-NDK) and `libc++ libcutils libhardware` from `vndk` (VNDK-SP). Every undefined dynamic
symbol (142, 279 and 315) resolves against the original K706 libraries with its version. One binding uses
bionic's rule for providers without version definitions: `sync_wait@LIBSYNC` binds to the unversioned
`sync_wait` of the original `libsync.so` — the normal LL-NDK case (vendor code links versioned stubs). The
original `gralloc.ums512.so` (`sync_wait@LIBSYNC`) and `hwcomposer.ums512.so` (`sync_wait`, `sync_merge`
`@LIBSYNC`), which already run in the bench, depend on exactly the same rule. Static resolution does not prove
run-time behaviour; Phase 2 does that.

**Buffer access (E-S3-SWS-GRALLOC1).** SwiftShader does not use the mapper HIDL, AHardwareBuffer or ION: it calls
`hw_get_module("gralloc")` (libhardware finds the original `gralloc.ums512.so`), reads the module API major
version and, for 1, opens the gralloc1 device and takes `GRALLOC1_FUNCTION_LOCK` (18) and `UNLOCK` (20). The
original module is API 1.0 with all 25 gralloc1 descriptors present (E-S3-GRALLOC), so the path exists. Locks use
CPU usage `0x33` (SW read+write often) with fence −1; unlock returns a release fence that SwiftShader waits for
with `sync_wait`. Window surfaces add `GRALLOC_USAGE_SW_READ_OFTEN | SW_WRITE_OFTEN` to the window usage; EGLImages
from native buffers are locked the same way (formats RGBA/RGBX/BGRA 8888, RGB565, YV12, YCbCr_420_888, RGBA_FP16;
`IMPLEMENTATION_DEFINED` treated as XBGR). Memory still comes from the original allocator (Mali gralloc, ION).

**AFBC.** Mali gralloc refuses AFBC whenever CPU read/write usage is requested (`usage & 0x66`, logged as "CPU R/W
do not support AFBC"), so buffers of SwiftShader window surfaces and of apps are linear and readable by the DPU
model. For every other buffer the decision comes from IP capability words that are constants of the original build
(GPU 0x188f, DPU 0x807, VPU 0x1803; no dlopen/dlsym probe, the only property read is `ro.product.device`;
E-S3-AFBC-POLICY, decoded by `Emulation/graphics/afbc.py`). The UNISOC switches `ro.vendor.{gpu,sf,vsp}.fbc=1`
set by `init.common.rc` have no reader anywhere in the images (E-S3-AFBC-PROPS). A GPU-to-DPU RGBA8888 buffer is
therefore AFBC basic + split block (internal format 0x300000001) — which is what the SurfaceFlinger client target
turned out to be at run time (Phase 4, UNK-032 b).

**Driver selection (E-S3-EGL-SELECT).** The Android 10 loader tries `ro.hardware.egl`, then `ro.board.platform`
(`ums512`), as exact names in `/vendor/lib(64)/egl` and `/system/lib(64)/egl`, then a prefix scan, which it skips
if the `ro.hardware.egl` lookup failed. The original sets `ro.hardware.egl=mali` with `setprop` in
`/vendor/etc/init/hw/init.common.rc` (`on early-init`); `vendor/build.prop` does not set it.

**Space (E-S3-VENDOR-SPACE).** The original file systems are nearly full: vendor 230 free blocks (0.9 MiB) and
19 free inodes, system 2,027 blocks, product 873 blocks; super has 29,208 unallocated sectors (14.3 MiB).
SwiftShader needs 7,368 blocks (28.8 MiB). The tail of every logical partition is its AVB hashtree, FEC, vbmeta
and `AVBf` footer (`original_image_size` = file-system size); system's tail is 85,136 sectors (41.6 MiB).

**AVB of logical partitions (E-S3-AVB-LOGICAL).** The original fstab mounts `system`, `vendor` and `product` with
`wait,logical,first_stage_mount` and no `avb` flag (only `socko` and `odmko` carry `avb=`), so dm-verity never
reads those tails — on the device and in the bench. This is the explanation of KNOWN_ISSUES #27.

**LP metadata slots (E-S3-LP-SLOTS).** Slot 0 (primary and backup) describes the layout that matches the partition
images (product, vendor, system; 512-byte alignment). Slot 1 (primary and backup) holds an older layout (system
first, 1 MiB alignment). First-stage init of this non-A/B device reads slot 0 only.

## STOCK_SWIFTSHADER change set (exact)

Built by `Emulation/graphics/profiles.py` as `Local/k706-qemu/emmc/stock-gfx-swiftshader-<userdata>.qcow2`
above the userdata layer; the base eMMC, the original images and the other layers are never written.

1. **Super LP metadata, slot 0 (primary at 12,288 and backup at 143,360):** `system` 5,384,264 → 5,299,128
   sectors (exactly its ext4, 662,391 blocks; its AVB tail is no longer mapped); `vendor` gains a second extent
   `[8,282,456, +114,344)` = system's former tail + the unallocated end of super. `product` and slot 1 are
   unchanged. The serializer reproduces the original slots byte for byte before the change.
2. **Vendor ext4:** grown inside its last block group from 75,147 to 90,665 blocks (no new group, backup
   superblocks updated for geometry only), group-descriptor checksums recomputed.
3. **Added files:** the three libraries above in `/vendor/lib64/egl/` (root:root 0644, label
   `same_process_hal_file`, cloned from `libGLES_mali.so`), contiguous from block 74,917.
4. **Added symlink:** `/vendor/lib/egl/libGLES_swiftshader.so -> libGLES_mali.so` (32-bit processes).
5. **Modified file:** `/vendor/build.prop` (5,806 → 5,932 bytes, SHA-256 `d5aee565…` → `91394b21…`), two lines
   appended: a comment and `ro.hardware.egl=swiftshader`. Because init loads build.prop before any action, the
   original `setprop ro.hardware.egl "mali"` in `init.common.rc` is refused and logged ("Read-only property was
   already set"); `init.common.rc` stays byte-identical.

Verification (independent read-back through the qcow2 chain): the layer allocates only the planned clusters;
slot 0 reads back as planned and slot 1 is byte-identical; the whole vendor tree is compared with the original —
1,363 original entries, only `/build.prop` differs, exactly the four new entries exist with the pinned hashes and
labels; the file-system check (bitmaps vs descriptors vs superblock, checksums) passes. Free after the change:
8,380 blocks (32.7 MiB), 15 inodes. Layer content SHA-256 `6d8f44b8…6f77`.

**Unchanged:** kernel image and ramdisk, every system and product file, every original vendor file except
`build.prop` (gralloc, HWC, Mali driver, init scripts, firmware), the GPT and all other partitions.

## 32-bit processes

With `ro.hardware.egl=swiftshader` and no 32-bit SwiftShader, the Android 10 loader would abort every 32-bit
process that loads EGL — zygote32 preloads the driver, and `zygote_secondary` restarts `zygote` — so the profile
adds the alias in item 4: 32-bit processes load the original Mali driver exactly as in STOCK_MALI (and fail the
same way when they create a context). 32-bit GL clients therefore remain broken in both profiles; a 32-bit
SwiftShader would need the source build of Phase 5.

## Phase 2 — isolated graphics tests

`Tests/graphics/k706_gfxtest.c`, built by `Emulation/graphics/gfxtest.py` with the Visual Studio LLVM
(`clang --target=aarch64-linux-android29`, `ld.lld`) directly against the original K706 libraries (no NDK),
delivered as `/data/k706/gfxtest` by the `ext4-gfxtest` userdata fixture and started from the console. It
renders into memory only:

| Test | What it exercises |
|---|---|
| `gralloc_rgba8888_cpu_round_trip`, `gralloc_rgbx8888_cpu_round_trip`, `gralloc_rgba8888_720x1280` | AHardwareBuffer → allocator/mapper HALs → original Mali gralloc: allocate, describe (stride), CPU write lock, unlock fence, CPU read lock, pattern check, release |
| stride and `isSupported` surveys (INFO) | stride for widths 1…1280; RGBA/RGBX/RGB565 support |
| `gralloc_gpu_only_buffer` (INFO) | CPU lock of a buffer allocated without CPU usage (possible AFBC) |
| `egl_initialize` | driver selection, EGL version, vendor, extensions, RGBA8888 configs |
| `egl_pbuffer_render` | ES2 context, clear + scissor pattern, `glReadPixels` |
| `egl_image_gralloc_render` | EGLImage from a Mali-gralloc buffer, render to texture, CPU readback through gralloc |
| `egl_window_surface_bufferqueue` | EGL window surface on an AImageReader BufferQueue, `eglSwapBuffers`, acquire, CPU readback |
| `egl_native_fence_sync` | `EGL_ANDROID_native_fence_sync` fence fd and `sync_wait` |

Presentation through SurfaceFlinger, the original HWC and the DPU is checked at system level (logs,
`dumpsys SurfaceFlinger`, the DPU `screendump`). Results: see TEST_RESULTS.md (T-STOCK-EGL).

**Results in STOCK_SWIFTSHADER (E-S3-GFXTEST-SWS, run `k706-1797588511600061000`): 7 PASS, 0 FAIL, 1 SKIP.**

| Test | Result | Measured |
|---|---|---|
| gralloc RGBA8888 / RGBX8888 256×128, RGBA8888 720×1280 round trips | PASS | stride 256 / 256 / 720 px; unlock fence −1 (synchronous); patterns intact |
| stride survey | INFO | widths 1, 7, 64, 100, 720, 1280 → stride 16, 16, 64, 112, 720, 1280 (16-pixel alignment) |
| `isSupported` RGBA/RGBX/RGB565 with CPU+GPU usage | INFO | all supported |
| GPU-only buffer CPU lock | INFO | accepted (stride 256); whether Mali gralloc chose AFBC is not observable from here |
| `egl_initialize` | PASS | EGL 1.4 "Android META-EGL"; pbuffer and window RGBA8888 configs |
| `egl_pbuffer_render` | PASS | scissor (255,0,0,255), clear (64,128,191,255); renderer "Google SwiftShader", "OpenGL ES 3.0 SwiftShader 4.1.0.5" |
| `egl_image_gralloc_render` | PASS | render into an EGLImage of a Mali-gralloc buffer, CPU readback (0,255,0,255) |
| `egl_window_surface_bufferqueue` | PASS | swap, acquire and CPU readback (0,0,255,255), buffer usage 0x33 |
| `egl_native_fence_sync` | SKIP | `EGL_ANDROID_native_fence_sync` not exposed by SwiftShader 4.1 (SurfaceFlinger reports "Sync configuration: using EGL_KHR_fence_sync") |

These results show rendering into memory through the original buffer stack; they say nothing yet about presentation.

**Negative control in STOCK_MALI (E-S3-GFXTEST-MALI, run `k706-1797596527858368200`): 3 PASS, 1 FAIL, 4 SKIP.** The
same binary on the unmodified stack: the three gralloc round trips pass with identical strides and the GPU-only
buffer is CPU-lockable as before; the original Mali EGL cannot open its kernel driver ("Failed creating base context
during opening of kernel driver"), so `egl_initialize` fails and the four EGL tests are skipped (exit status 1).
SurfaceFlinger keeps restarting and system_server never starts. The difference between the two profiles is the EGL
implementation alone.

## Phase 4 — boot progression with STOCK_SWIFTSHADER

| Run | Configuration | Outcome |
|---|---|---|
| `k706-1797587041306872300` | QEMU `100f31bb…`, stop-state DT | init refuses the original `setprop ro.hardware.egl "mali"` (E-S3-EGL-SELECT); surfaceflinger starts at 503.6 s and does not crash; at 830.9 s the composer enables the display and the kernel takes an external abort in `dpu_init` on a 64-bit store the DPU model rejected (E-S3-SWS-BOOT1) → model fixed (E-S3-DPU-STP) |
| `k706-1797588511600061000` | QEMU `8db4ea05…`, stop-state DT, `ext4-gfxtest` | no abort; at ≈770 s surfaceflinger, composer, allocator, both zygotes, **system_server** (first time in STOCK) and **bootanimation** run; surfaceflinger renders with SwiftShader, display on with the QF 90° rotation; but no vsync ever reaches it (count 0, `flips=0`), the HWC event thread times out and the DPU scan-out stays black (E-S3-SF-SWS, E-S3-VSYNC-STALL) |

The stall is a bench artefact: the derived DT carried `sprd,initial-stop-state`, so the original driver never starts
the DPU in DPI mode (it expects U-Boot to have done it). The DPU model now reproduces the boot-loader handoff
(`boot-running`) and `--display dpu` keeps the original DPU node; `--display dpu-reset` keeps the stall as a control
(E-S3-DPU-HANDOFF).

| Run | Configuration | Outcome |
|---|---|---|
| `k706-1797590776348704800` | QEMU `ac5c3d58…`, handoff, 60 s smoke run | original DRM driver binds a running DPU: no "DPU is not initialized" warning, no abort (E-S3-DPU-HANDOFF) |
| `k706-1797590882326126800` | handoff, `--mcu firmware`, 1800 s | surfaceflinger and system_server stay up for the whole run; SurfaceFlinger starts bootanimation at 489 s, **bootanimation dies with SIGSEGV at 670.5 s**; no layer afterwards, `flips=0`, screendumps black; boot not completed; MCU relay: 33 bytes of spontaneous firmware reports, nothing from the guest yet (E-S3-SWS-BOOT3) |
| `k706-1797593105448462600` | handoff, `print-fatal-signals=1` set from the console | fault in thread `BootAnimation` at offset 0x307c of the original `/system/bin/bootanimation` = `audioplay::playClip+0xa0`, `ldr x8,[x0]` on a NULL OpenSL ES buffer queue (E-S3-BOOTANIM-AUDIO) |
| `k706-1797594344903773000` | handoff, `ext4-silent`, 1800 s, screendumps every 100 s from 500 s | bootanimation alive for the whole run (E-S3-BOOTANIM-SILENT); SurfaceFlinger composes its layer with GLES (`flips=158`), but the client target is AFBC and the DPU model does not draw the XFBC layer: every screendump black (E-S3-AFBC-FBTARGET); system_server still in the first-boot package scan at 1800 s (E-S3-PMS-FIRSTBOOT) |

**Bootanimation crash, root cause.** The QF `libbootanimation.so` first loads `/great/bootanimation.zip` (QF
`great` partition: 1280×720 at 30 fps, `part0/audio.wav` of 705,644 bytes — the clip in the crash registers).
With no audio model, `media.audio_policy` is never published, the OpenSL ES player cannot realize
(`createTrack returned error -38`, `AudioTrack::initCheck`), and Android 10's `audioplay` leaves the player object
set on that error path, so `playClip` dereferences a NULL buffer queue. It is a defect of the original audio error
path exposed by a missing peripheral model, not a SwiftShader or gralloc problem. The original switch
`persist.sys.bootanim.play_sound` (read by `playSoundsAllowed()`) skips `playClip`; the diagnostic userdata fixture
`ext4-silent` sets it to 0 (user data only), and `ext4-logcat` remains the control that reproduces the crash.

**Presentation: why the scan-out stays black (E-S3-AFBC-FBTARGET).**

1. The only layer, `BootAnimation#0` (1280×720 RGBX8888), has usage 0x933 (CPU read/write): linear.
2. SurfaceFlinger forces client composition for it (`forceClientComposition=true`, display transform ROT_90 for the
   QF landscape rotation; the UNISOC HWC dump says "h/w composer disabled — Disable HWC - SF"), so every frame goes
   through the client target.
3. Android 10 RenderEngine draws the client target through an EGLImage; the FramebufferSurface buffers (720×1280)
   carry usage 0x1a00 = HW_FB | HW_COMPOSER | HW_RENDER and no CPU bit, so the original gralloc allocates them AFBC
   basic + split block: `gralloc_register_buffer … internal_format=300000001 … usage=0x1a00` in SurfaceFlinger.
4. SwiftShader cannot produce AFBC: it locks the buffer for the CPU and writes linear pixels into it.
5. The original HWC reports `Output:GPU - RGBA8888 | fbc Y`, commits the target with compression, and the DPU sees
   layer format 8 (XFBC-ARGB8888), which the model does not decode: "layer 0 format 8 … not drawn".

On the device the Mali-G52 writes genuine AFBC into the same buffer and the DPU decodes it. Decoding XFBC in the
model alone would not help, because the data in the buffer is linear; treating XFBC as linear would fabricate output.

## Phase 5 — fallbacks and the AFBC decision (W-37)

The AFBC client target is a run-time incompatibility between a CPU renderer and the original allocation policy.
There is no configuration switch (E-S3-AFBC-PROPS); every fix changes the behaviour of the original graphics stack
in the STOCK_SWIFTSHADER layer and therefore waits for the user's authorization:

| Option | Change | Original binaries | Fidelity | Effort |
|---|---|---|---|---|
| A. Capability adaptation | In the profile layer's copy of the allocator's `gralloc.ums512.so`, the six inlined copies of the GPU capability immediate 0x188f become 0x188d (AFBC basic cleared): GPU-produced buffers become linear; VPU/camera paths untouched | gralloc modified in the STOCK_SWIFTSHADER layer only (6 instruction words, recorded hashes); STOCK_MALI unchanged | linear where the device uses AFBC — matches what SwiftShader can produce | ≈0.5 day incl. read-back verification and tests |
| B. Allocation adapter | A small gralloc1 module selected with `ro.hardware.gralloc` in the layer, forwarding every call to the unmodified original and adding the private no-AFBC usage to GPU allocations | original gralloc byte-identical behind an adapter; one property | as A, with an extra layer in every allocation and import | 1–2 days |
| C. AFBC-capable software path | Rebuild SwiftShader 4.1 for Android 10 with an AFBC encoder for AFBC-flagged destinations, and add AFBC (XFBC) decoding to the DPU model | none modified | highest: buffer layout as on the device; encoder/decoder must be validated against the public AFBC layout | 1–2 weeks plus a Linux build host |
| D. Headless continuation | none: the display stays black | none | S11 not reachable; S8–S10 unaffected | — (in progress) |

**Decision (18 Dec 2026):** the user authorised option A with conditions (STOCK baseline preserved and verified, changes only in a switchable emulation profile, every change documented, results kept apart from STOCK). It is implemented as the adaptation `gralloc-linear` of the separate configuration A10_EMU (`Emulation/adaptations.py`, `Documentation/A10_EMU.md`), in its own qcow2 layer above STOCK_SWIFTSHADER rather than inside it, so STOCK_SWIFTSHADER keeps the original gralloc. The 32-bit copy is patched too (one Thumb-2 MOVW, its initialiser is not inlined), because the mapper of every process re-derives the buffer format. Result: HWC output RGBA8888 with fbc N and the original boot animation on the DPU scan-out (E-A10-PRESENT).

Rejected: treating XFBC layers as linear in the DPU model (fabricated output) and setting `ro.vendor.sf.fbc=0`
(no reader, E-S3-AFBC-PROPS). Recommendation: A, because it is the smallest, fully reversible change confined to the
testbench layer and it describes the bench honestly (its GPU cannot produce AFBC); C if no original binary may change.

Other fallbacks (unchanged):

* **32-bit SwiftShader:** build AOSP android10 `external/swiftshader` for `arm` (and `arm64` for parity) against
  the API 29 LL-NDK/VNDK-SP stubs. Needs a Linux AOSP checkout of the relevant projects (tens of GB) or a
  CMake/NDK port of SwiftShader 4.1 with the Android `GrallocAndroid` path; estimate 2–4 engineering days plus a
  Linux build host. Space: 8,380 free blocks remain in the grown vendor.
* **Compatibility adapter:** only if a run-time incompatibility appears in gralloc1 lock/unlock (none found
  statically): a small vendor library interposed on `hw_get_module("gralloc")` for SwiftShader only; 1–2 days.
* Not done without separate authorization: replacing gralloc or the HWC, disabling AFBC globally.

## Future graphics architecture (notes, not a W-33 blocker)

* **Host-accelerated virtual rendering:** virtio-gpu with virgl (OpenGL) or venus (Vulkan), or gfxstream
  (Cuttlefish/emulator) — QEMU added the `virtio-gpu-rutabaga` device in 8.2. virglrenderer and `virtio-gpu-gl`
  primarily target Linux hosts; no standard MSYS2 package exists, so the Windows host would need its own port or a
  Linux host. All of them need guest drivers the original 4.14 kernel lacks (no virtio-gpu), so they belong to
  the KERNEL_UPGRADE/NEXT configurations, not to STOCK.
* **ANGLE:** GLES on Vulkan; useful with SwiftShader-Vulkan or venus in NEXT, not for the 4.14 STOCK image.
* **Mesa Panfrost / PanVK:** Mesa documents Panfrost support for Mali-G52 (Bifrost) with conformant OpenGL ES 3.1;
  PanVK provides Vulkan on Bifrost. This is the open route for the production Mali-G52 with the modern UMS512
  kernel (production graphics, W-14), to be weighed against the proprietary Mali DDK.
* **Raspberry Pi 4:** Mesa `v3d` (GLES) and `v3dv` (Vulkan) with minigbm/gbm gralloc, as in GloDroid; hardware
  rendering on the Pi says nothing about the UMS512 path.
* **Production K706:** hardware-accelerated Mali-G52 is required; SwiftShader is never shipped.
