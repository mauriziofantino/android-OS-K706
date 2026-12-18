# A10_EMU — emulation adaptations of the original Android 10 (not STOCK)

**Status:** IMPLEMENTED (layer built and verified, 18 Dec 2026); first run: presentation verified, S8 blocked by two emulator limits (see [Results](#results)).

A10_EMU runs the original Android 10 + Linux 4.14.133 binaries of configuration STOCK on the custom `k706`
QEMU machine, with the labelled graphics profile STOCK_SWIFTSHADER (W-33) and, in one more disposable qcow2
layer, a selectable set of workarounds for limits of the emulator. **A boot that uses any of them is not a STOCK
boot.** It is reported as configuration `A10_EMU`, its receipts are stored under `a10emu/` in `Local/S3.zip`
(never `stock/`), its run overlay is `Local/k706-qemu/runs/last-a10emu.qcow2`, and a device state saved from it
records `configuration: A10_EMU` and its adaptations, so every later boot from that state is A10_EMU too.

The final goal is unchanged: the Android 16 port (NEXT). A10_EMU only serves to observe the original
Android 10 userspace beyond the points where the emulator, not the firmware, stops it (S8–S11).

## Authorisation and conditions

Authorised by the user on 18 Dec 2026: W-37 option A and W-39 option B, on these conditions.

| Condition | How it is met |
|---|---|
| STOCK baseline preserved, verified by SHA-256 | `Emulation/adaptations.py baseline` hashes `Local/Firmware.zip`, the STOCK eMMC base, every STOCK userdata and graphics layer, every saved STOCK state, the original kernel and ramdisk and the original files the adaptations derive from; the manifest taken before the first layer is compared with one taken after the runs ([Baseline integrity](#baseline-integrity)) |
| Changes only in the emulation profile, reversible and switchable | A separate qcow2 layer above the STOCK_SWIFTSHADER layer or above a STOCK state; nothing below it is written. `--adapt gralloc-linear`, `--adapt quiet-services` or `--adapt all`; without `--adapt` the runner builds exactly the STOCK chain as before |
| Every binary and configuration change documented with its reason | [Changes](#changes) below; the layer's JSON stamp records every patched instruction, file hash before and after and the reasons |
| Disabling the six services must not compromise the QF services and the MCU link | [Condition 4](#condition-4-qf-services-and-mcu) (static analysis and run evidence) |
| A10_EMU results kept apart from STOCK | Configuration `A10_EMU`, receipt prefix `a10emu/`, test `T-A10EMU-BOOT`, separate milestone rows in `MILESTONES.md`; the runner refuses a run whose chain does not match the configuration it reports |
| S8, S9, S10 and S11 reached and verified | [Results](#results) |
| Regression tests and clean-clone reproducibility | `Tests/run.py` (`AdaptationToolTests` public, `AdaptationLabTests`, `A10EmuReceiptTests`) |

## Changes

All changes are applied to the vendor partition as STOCK_SWIFTSHADER presents it (the original vendor with the
three 64-bit SwiftShader libraries, the 32-bit alias and two `build.prop` lines, `GRAPHICS_PROFILES.md`). Seven
files change; no file is added or removed; 11 blocks of 4 KiB are written.

### gralloc-linear (W-37 option A)

| File | Bytes | SHA-256 before (original) | SHA-256 after | Change |
|---|---|---|---|---|
| `/vendor/lib64/hw/gralloc.ums512.so` (A64) | 85,648 | `9d5ab7d9…f706` | `f6e54f20…fcbb` | 6 instructions `mov w8, #0x188f` → `mov w8, #0x188d` at file offsets 0xd770, 0xd954, 0xda90, 0xdccc, 0xe508, 0xe5c0 (`e8118352` → `a8118352`, one byte each) |
| `/vendor/lib/hw/gralloc.ums512.so` (Thumb-2) | 72,152 | `f09b1aea…caa9` | `20c4298c…f92c` | 1 instruction `movw r2, #0x188f` → `movw r2, #0x188d` at file offset 0xa5de (`41f68f02` → `41f68d02`, one byte) |

**Reason.** Android 10 SurfaceFlinger renders its client target through an EGLImage; the buffer has usage 0x1a00
(GPU render target, composer client target, no CPU bit). The original Arm Mali gralloc decides the layout from
IP capabilities that are build constants (GPU 0x188f, DPU 0x807; `E-S3-AFBC-POLICY`); both support AFBC basic and
split block, so the buffer is allocated AFBC (internal format 0x300000001). SwiftShader writes linear pixels into it
through a CPU lock, the original HWC commits it as an AFBC (XFBC) layer and the DPU model has nothing valid to
show: the screen stays black (`E-S3-AFBC-FBTARGET`). No property changes the policy (`E-S3-AFBC-PROPS`).

**Change.** Bit 1 (AFBC basic) is cleared from the GPU capability word only. The intersection of GPU and DPU
capabilities then has no AFBC and an RGBA8888 GPU→DPU buffer becomes linear (internal format 0x1). DPU (0x807), VPU
(0x1803) and camera capabilities, the allocation code and every other byte are unchanged.

**Why both copies.** The allocator service uses one copy, but the mapper loaded in every process re-derives the
format from the buffer descriptor when it imports a buffer ("does not match descriptor (derived)"); 64-bit and
32-bit processes must therefore derive the same layout.

**How it is checked.** `Emulation/graphics/afbc.py` decodes both copies statically. The 64-bit copy inlines the
capability initialiser six times (all six immediates are patched and each is followed by the store into the GPU
word); the 32-bit copy has one initialiser function at 0xa5c4, called from `mali_gralloc_get_caps`,
`mali_gralloc_select_format` and three local functions, and no other store into the capability words. After the
patch the decoder is run again on the new bytes: GPU 0x188d, DPU 0x807, GPU→DPU RGBA8888 = 0x1 for both copies; only
the GPU capability word changed and exactly one byte per patched instruction differs.

**Effect on fidelity.** Buffers that the Mali-G52 would write as AFBC are linear on the bench. Memory bandwidth and
DPU decompression on the device are not represented. SwiftShader cannot write AFBC, so this describes the bench's
GPU honestly; it says nothing about the Mali/DPU AFBC path of the device.

### quiet-services (W-39 option B)

Two lines are inserted after the `service` line of six vendor services, nothing else in the files changes:

```
    # K706 NEXT A10_EMU quiet-services (W-39 B, testbench only): hardware not modelled, not started
    disabled
```

| Service | File | Hardware the bench does not model | Failure in every STOCK run (warm boot 4) |
|---|---|---|---|
| `vendor.unisoc.keymaster-4-0` | `/vendor/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc` | Trusty TEE (`/dev/trusty-ipc-dev0`) | `Failed to connect to trusty keymaster -2`, abort `Could not initialize TrustyKeymaster (-2)` |
| `vendor.vibrator-1-0` | `/vendor/etc/init/android.hardware.vibrator@1.0-service.rc` | vibrator (`/sys/class/timed_output/vibrator`, `/sys/class/leds/vibrator`) | `Vibrator device does not exist`, exit 1 |
| `vendor.refnotify` | `/vendor/etc/init/refnotify.rc` | modem SIPC channel `/dev/spipe_lte8` | `RefNotify open /dev/spipe_lte8 failed`, exit 1 |
| `vendor.rpmbproxy` | `/vendor/etc/init/storageproxyd_androidp.rc` | RPMB and Trusty IPC | `unable (2) to open rpmb device '/dev/block/mmcblk0rpmb'`, exit 1 |
| `vendor.nsproxy` | `/vendor/etc/init/storageproxyd_androidp.rc` | Trusty IPC | `failed (-2) to connect to storage server`, exit 1 |
| `vendor.tsupplicant` | `/vendor/etc/init/tsupplicant.rc` | TEE firmware supplicant (Trusty) | exits with status 0 after every start; restarted because it is not oneshot |

| File | Bytes before → after | SHA-256 before | SHA-256 after |
|---|---|---|---|
| `android.hardware.keymaster@4.0-unisoc.service.rc` | 157 → 270 | `fabc15e8…0210` | `adf29a4b…8062` |
| `android.hardware.vibrator@1.0-service.rc` | 128 → 241 | `d3227ec6…ea23` | `21a87301…f58c` |
| `refnotify.rc` | 107 → 220 | `65a1ebb1…9e84` | `0b0447dd…dc2a` |
| `storageproxyd_androidp.rc` (two services) | 1,597 → 1,823 | `a1b4e43b…1373` | `f90dd7f0…d736` |
| `tsupplicant.rc` (`vendor.tsupplicant` only; `vendor.tsupplicant-cali` untouched) | 420 → 533 | `54e5bbab…e204` | `9d3af81c…989f` |

**Reason.** In 1,500 s of a STOCK warm boot these services were started 21, 18, 16, 11, 5 and 5 times
(`E-S3-RESTART-STORM`). Every reap and restart makes init's main thread set `init.svc.*` and related properties
through the property socket of the original init (an Android-11-style property service backported to this
Android 10 build); together with the change notifications it has not yet read, this drives the deadlock of
`E-S3-INIT-DEADLOCK`, after which every property client hangs and S8 cannot be reached.

**Why `disabled` is enough.** `class_start` skips disabled services. None of the six declares an `interface`, so
hwservicemanager cannot start them on demand (init answers `Could not find … for ctl.interface_start`, observed for
keymaster). The remaining explicit `start` commands run only in the factory-test and calibration boot modes (`on
factorytest-start`, `on cali-start`, and two property triggers set only by `on factorytest`); the bench boots in
normal mode, and these lines are left unchanged (lab test `test_six_services_have_no_interface_and_only_factory_starts`).

**Effect on fidelity.** On the device these services work: without them keystore has no hardware keymaster,
Trusty secure storage has no RPMB proxy and the modem reference notifier is absent. In every STOCK run on the bench
none of the six ever came up either (each exits within seconds of its start), so A10_EMU removes their restart
loops, not a function that the emulated STOCK system had. keystore keeps waiting for keymaster exactly as in STOCK.

## Layer construction and verification

`Emulation/adaptations.py` rebuilds the STOCK_SWIFTSHADER vendor in memory (`profiles.build_vendor`), applies the
selected edits with the ext4 editor (in-place rewrites; the 64-bit gralloc is a sparse file whose hole at logical
block 19 stays a hole), writes only the 4 KiB blocks that differ into a new qcow2 layer, and verifies it
independently by reading back through the whole qcow2 chain: allocation map inside the planned clusters, LP
metadata slot 0 equal to the STOCK_SWIFTSHADER layout, ext4 consistency check, the whole vendor tree (1,367
entries) equal to the planned tree, only the seven listed paths different from STOCK_SWIFTSHADER, the static AFBC
decoder on the read-back gralloc copies (0x1) and the `disabled` state of the six services in the read-back .rc
files. The layer is then made read-only and its SHA-256 is stored in its stamp.

| Layer | Backing | Layer SHA-256 | Content SHA-256 |
|---|---|---|---|
| `Local/k706-qemu/a10emu/a10emu-gralloc-linear+quiet-services-on-k706-state-first-boot-scan.qcow2` | STOCK state `first-boot-scan` (`12683f7e…f1be`), above STOCK_SWIFTSHADER `6d8f44b8…6f77` | `4a93ee69…234f` | `db7604eb…a558` |

Warm boot (A10_EMU chain): run overlay → adaptation layer → STOCK state → STOCK_SWIFTSHADER layer → synthetic
userdata → STOCK eMMC base. The guest never writes the read-only vendor partition, so the layer can sit above a
state; the read-back verification proves the state holds the STOCK_SWIFTSHADER vendor unchanged. Cold boot:
run overlay → adaptation layer → STOCK_SWIFTSHADER layer → userdata → base.

```
py -3.11 -B Emulation/adaptations.py describe
py -3.11 -B Emulation/adaptations.py build --adapt all --state first-boot-scan
py -3.11 -B Emulation/stock.py --profile k706 --from-state first-boot-scan --adapt all --mcu firmware \
    --seconds 7200 --smp 4 --mem 2048 --mttcg --save-state a10emu-boot-1
py -3.11 -B Emulation/adaptations.py baseline --output Local/k706-qemu/a10emu/baseline-after.json \
    --compare Local/k706-qemu/a10emu/baseline-before.json
```

Switching an adaptation off: run without it (`--adapt gralloc-linear` or `--adapt quiet-services`), which builds
a separate layer, or run without `--adapt` for STOCK. A state saved from an A10_EMU run can only continue as A10_EMU.

## Baseline integrity

Manifest before the first layer (`Local/k706-qemu/a10emu/baseline-before.json`, 18 Dec 2026 19:58 UTC, 46 s):
28 files (Firmware.zip 12,860,086,802 bytes `eb56ef07…`, `stock-base.qcow2` `fe601c30…`, four STOCK_SWIFTSHADER
layers, four userdata layers, five STOCK states with their descriptions) plus the derived hashes of the original
kernel `Image` (`2c944a86…0776`), ramdisk (`3ce187bf…6c42`), both gralloc copies and the five .rc files.
After the first A10_EMU run (`baseline-after-run1.json`, 30 files including the new A10_EMU state): 0 differences.

## Condition 4: QF services and MCU

**Static (original system partition).** 39 QF components were scanned (the 37 `QF_*` priv-apps with their
decompressed DEX and native libraries, and both `libmcuserialport.so`) for references to the six services or their hardware
(`keymaster`, `vibrator`, `refnotify`, `spipe_lte`, `rpmb`, `storageproxyd`, `sprd_ss`, `nsproxy`,
`tsupplicant`, `trusty`) and to the key store:

* the MCU path — `libmcuserialport.so` (32 and 64 bit) and `QF_Framework.apk` — references none of them;
* no QF component references refnotify, the modem SIPC channel, RPMB, the storage proxies, the supplicant or Trusty;
* 27 apps reference the framework API `android.os.Vibrator`, but this QF `system_server` never constructs
  `VibratorService` (no caller of its constructor in `services.jar`, no `StartVibratorService` step): the vendor
  vibrator HAL has no client on this firmware, on the device as on the bench;
* key-store references (10 apps) are `java.security.KeyStore` (TLS stacks) and `AndroidKeyStore` in
  `QF_OTAUpgrade` and the VLC library of the media players; they would need keystore + keymaster, which never came
  up in any STOCK run.

**Run evidence.** See [Results](#results).

## Results

### First A10_EMU warm boot (18 Dec 2026, `a10emu/k706-1797624085054422400/`)

From STOCK state `first-boot-scan` with both adaptations, 7,200 s, `-smp 4 -m 2048 --mttcg`, display path on,
original QF05 firmware on `ttyS0`, console snapshots v6 (`getprop`, `ps` with wait channels, `/proc/tty/driver`,
`lsof` for tty openers, `service list`, init threads, `dumpsys SurfaceFlinger`, `dumpsys window`).

| Checkpoint | Result | Evidence |
|---|---|---|
| Presentation (W-37 A) | **First frames presented.** SurfaceFlinger reports `Output:GPU - RGBA8888`, fbc `N` (STOCK_SWIFTSHADER: fbc `Y`), FramebufferSurface format 1, 122 flips; the DPU scan-out shows the original boot animation and changes at every capture from 1,500 s to 5,700 s | E-A10-PRESENT |
| quiet-services (W-39 B) | None of the six services started through `class_start`; init idle at the first snapshot (about 1,850 s) with system_server, the zygotes and bootanimation running | E-A10-BOOT1 |
| S8 | **Not reached.** system_server's fstrim step made vold trim `/data`; the eMMC model turned it into 48.5 GB of erase-pattern writes, I/O starved, the framework restarted, `hwservicemanager` died (SIGPIPE, 4,987 s) and its `class_restart hal`/`early_hal` restarted every HAL, including the disabled vibrator and keymaster; the init deadlock signature returned at the last snapshot | E-A10-FSTRIM, E-A10-CLASSRESTART |
| S9, S10 | Not reached (need S8); `ttyS0` tx 0, rx 0; relay 33 bytes from the firmware, 0 from the guest | E-A10-BOOT1 |
| Baseline | 0 differences in the 28 STOCK inputs after the run | E-A10-BASELINE |

Both new blockers are emulator limits, not firmware behaviour: the eMMC erase model (`Documentation/KNOWN_ISSUES.md`
54, task W-40, a QEMU fix) and the `class_restart` path that `disabled` does not cover (issue 55, task W-41: candidate
`oneshot`, a refinement inside the authorised option B, to be confirmed). The saved state `a10emu-boot-1`
(48.5 GB, mostly erase pattern) is A10_EMU-classified and not a useful base for the next run; the next run starts
again from `first-boot-scan` with the existing layer once W-40 is in place.

### Condition 4 (dynamic part)

Still open: it needs S8. The run shows that, until the hwservicemanager death, the QF-independent parts behaved as in
STOCK (keystore waiting for keymaster, the MCU relay delivering the firmware's spontaneous reports) and that the
six services did not run; whether the QF services and the MCU link work with them disabled is checked as soon as
`com.qf.framework` starts (S9/S10).
