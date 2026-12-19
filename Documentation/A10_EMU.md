# A10_EMU — emulation adaptations of the original Android 10 (not STOCK)

**Status:** IMPLEMENTED (layer built and verified 18 Dec 2026, `oneshot` added 19 Dec); five runs: presentation verified; S8 not reached: the Android Watchdog kills system_server in its CPU-bound last start-up phase under TCG (KNOWN_ISSUES 57) and restart waves trip the original init's latent deadlock (KNOWN_ISSUES 53); see [Results](#results).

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

Three lines are inserted after the `service` line of six vendor services, nothing else in the files changes
(`oneshot` was added on 19 Dec 2026, W-41, after the first run showed `class_restart` reviving disabled services):

```
    # K706 NEXT A10_EMU quiet-services (W-39 B, testbench only): hardware not modelled, not started
    disabled
    oneshot
```

| Service | File | Hardware the bench does not model | Failure in every STOCK run (warm boot 4) |
|---|---|---|---|
| `vendor.unisoc.keymaster-4-0` | `/vendor/etc/init/android.hardware.keymaster@4.0-unisoc.service.rc` | Trusty TEE (`/dev/trusty-ipc-dev0`) | `Failed to connect to trusty keymaster -2`, abort `Could not initialize TrustyKeymaster (-2)` |
| `vendor.vibrator-1-0` | `/vendor/etc/init/android.hardware.vibrator@1.0-service.rc` | vibrator (`/sys/class/timed_output/vibrator`, `/sys/class/leds/vibrator`) | `Vibrator device does not exist`, exit 1 |
| `vendor.refnotify` | `/vendor/etc/init/refnotify.rc` | modem SIPC channel `/dev/spipe_lte8` | `RefNotify open /dev/spipe_lte8 failed`, exit 1 |
| `vendor.rpmbproxy` | `/vendor/etc/init/storageproxyd_androidp.rc` | RPMB and Trusty IPC | `unable (2) to open rpmb device '/dev/block/mmcblk0rpmb'`, exit 1 |
| `vendor.nsproxy` | `/vendor/etc/init/storageproxyd_androidp.rc` | Trusty IPC | `failed (-2) to connect to storage server`, exit 1 |
| `vendor.tsupplicant` | `/vendor/etc/init/tsupplicant.rc` | TEE firmware supplicant (Trusty) | exits with status 0 after every start; restarted because it is not oneshot |

| File | Bytes before → after | SHA-256 before | SHA-256 after (current, with `oneshot`) |
|---|---|---|---|
| `android.hardware.keymaster@4.0-unisoc.service.rc` | 157 → 282 | `fabc15e8…0210` | `32464a12…6cfa` |
| `android.hardware.vibrator@1.0-service.rc` | 128 → 253 | `d3227ec6…ea23` | `c4f06958…684b` |
| `refnotify.rc` | 107 → 232 | `65a1ebb1…9e84` | `1697d7aa…12cd` |
| `storageproxyd_androidp.rc` (two services) | 1,597 → 1,847 | `a1b4e43b…1373` | `d5ff3d84…ff5f` |
| `tsupplicant.rc` (`vendor.tsupplicant` only; `vendor.tsupplicant-cali` untouched) | 420 → 545 | `54e5bbab…e204` | `85c82532…5836` |

The first layer (used by the first run) inserted only the comment and `disabled` (sizes 270, 241, 220, 1,823 and
533 bytes).

**Reason.** In 1,500 s of a STOCK warm boot these services were started 21, 18, 16, 11, 5 and 5 times
(`E-S3-RESTART-STORM`). Every reap and restart makes init's main thread set `init.svc.*` and related properties
through the property socket of the original init (an Android-11-style property service backported to this
Android 10 build); together with the change notifications it has not yet read, this drives the deadlock of
`E-S3-INIT-DEADLOCK`, after which every property client hangs and S8 cannot be reached.

**Why `disabled` and `oneshot`.** `class_start` skips disabled services. None of the six declares an `interface`, so
hwservicemanager cannot start them on demand (init answers `Could not find … for ctl.interface_start`, observed for
keymaster). The remaining explicit `start` commands run only in the factory-test and calibration boot modes (`on
factorytest-start`, `on cali-start`, and two property triggers set only by `on factorytest`); the bench boots in
normal mode, and these lines are left unchanged (lab test `test_six_services_have_no_interface_and_only_factory_starts`).
`class_restart`, however, starts every service of the class that is not running, disabled or not: when
`hwservicemanager` restarts, its `onrestart class_restart hal` and `early_hal` revive keymaster and the vibrator
HAL (E-A10-CLASSRESTART). `oneshot` makes a revived service stop for good when it exits (init marks an exited
oneshot service disabled again), so it cannot loop.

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
| `Local/k706-qemu/a10emu/a10emu-gralloc-linear+quiet-services-on-k706-state-first-boot-scan.qcow2` (first run, `disabled` only; kept for the state `a10emu-boot-1`) | STOCK state `first-boot-scan` (`12683f7e…f1be`), above STOCK_SWIFTSHADER `6d8f44b8…6f77` | `4a93ee69…234f` | `db7604eb…a558` |
| `Local/k706-qemu/a10emu/a10emu-gralloc-linear+quiet-services-c2a0944c-on-k706-state-first-boot-scan.qcow2` (current: `disabled` + `oneshot`) | same | `b27a866d…415c` | `c2a0944c…b55d` |

Layer names now carry the first eight hex digits of the content digest, so a changed change set never replaces a
layer that a saved state depends on.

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

### Second A10_EMU warm boot (19 Dec 2026, `a10emu/k706-1797670055568575300/`)

From STOCK state `first-boot-scan` with the current layer (`disabled` + `oneshot`), QEMU `7e845f2e…` (patch 0004,
W-40), 7,200 s, `-smp 4 -m 2048 --mttcg`, display path on, QF05 firmware on `ttyS0`, snapshots v6 (`sleep 800;
snap 1`, then every 1,000 s).

| Checkpoint | Result | Evidence |
|---|---|---|
| W-40 | vold trimmed `/data` (five `storage_trim` DropBox entries); the saved state `a10emu-boot-2` is 45,350,912 bytes instead of 48.5 GB | E-A10-BOOT2 |
| quiet-services | None of the six started (no `starting service` line, `init.svc.*` absent at all five snapshots); no `class_restart`, `hwservicemanager` never died | E-A10-BOOT2 |
| init | Not deadlocked at any snapshot: property thread in `epoll`, main thread runnable (13.5 min of CPU in 2 h) serving the loops of hardware the bench does not model (table below) | E-A10-BOOT2 |
| S8 | **Not reached.** The Android Watchdog killed system_server nine times, about every 10 minutes, while its main thread was still in the last start-up phase (`MakeWindowManagerServiceReady`, then UNISOC `StorageManagerService` `remountUidExternalStorage` calls to vold of 6–16 s each): the fixed 60 s budget is exceeded under TCG (KNOWN_ISSUES 57) | E-A10-WATCHDOG |
| S9 | QF binder service `qfaudio` registered; the QF apps start only after boot completion | E-A10-BOOT2 |
| S10 | Not reached: `ttyS0` tx 0, rx 0, no opener; the relay delivered 33 bytes from the firmware (two valid frames), 0 from the guest | E-A10-BOOT2 |
| S11 | Boot animation only (the QF vehicle-profile animation of the firmware, frames changing at every capture); HWC `RGBA8888` fbc N | E-A10-BOOT2 |

Loops of hardware that the bench does not model (console and logcat of this run). None of them is changed: the
list of six services is not extended without the user's decision.

| Source | Rate or count in 2 h | Hardware not modelled |
|---|---|---|
| `hwservicemanager` → init `ctl.interface_start` for keymaster (keystore polls for the disabled keymaster; in STOCK the service itself crash-loops instead) | every 3.7 s (1,770) | Trusty TEE |
| USB gadget rebind: adbd FunctionFS sets `sys.usb.ffs.ready`, init writes UDC `musb-hdrc.0.auto` and `setprop sys.usb.state` | every 12 s (548) | USB device controller |
| `CP_CONNECT_CTL`, `ENGPC`, `MODEMLSV`, `MODEM_CTRL` retry loops | about 11,000 log lines | modem (SIPC channels, `cp_time_sync_server`) |
| `gocsdk_zj` (`Wait H5 Sync Resp timeout`), restarted repeatedly | 973 timeouts | GOC Bluetooth module on a UART |
| `vendor.media.omx` | 10 restarts (signal 11) | VPU |

The receipt of this run keeps only the first 8 MiB of its 29.5 MB console (up to 2,785 s). Since then
`stock.py` stores the head and the tail of every log up to 32 MiB each (`vault_logs`, sizes in `long_logs`).

### Third A10_EMU warm boot (19 Dec 2026, `a10emu/k706-1797677756987480100/`)

From the A10_EMU state `a10emu-boot-2`, same layer, QEMU `3e624e78…` (KNOWN_ISSUES 56 fixed), 7,200 s, **`-smp 8
-m 4096`** (first step of W-43: closer to the original 8 cores and 6 GiB), console commands v7 (wait for
`sys.boot_completed` up to 150 × 30 s, then snapshots, screencaps, keys and the W-41 step).

| Checkpoint | Result | Evidence |
|---|---|---|
| Speed | **Slower, not faster:** second-stage init 20.6 s (second run: 12.7 s), `mount_all` done 824 s (487 s), zygote 894 s (521 s), SurfaceFlinger 1,093 s (660 s), boot animation 1,701 s (854 s). Early in the boot the QEMU process read about 1,850 blocks of 512 bytes per second while it used 2.3 of 12 host threads: the guest waited for the eMMC model (KNOWN_ISSUES 58); later phases were CPU bound (4–6 threads) | E-A10-BOOT3, E-A10-IO-BOUND |
| S8 | **Not reached.** system_server (first log line at about 1,880 s) was still constructing `PackageManagerService` (UNISOC `PackageManagerServiceEx.<init>`) when the Watchdog reported its main thread (`WAITED_HALF` at about 1,910 s, stack at about 2,130 s); it died at 2,177 s | E-A10-BOOT3 |
| init | **Deadlocked at 2,190 s**, 13 s into the restart wave that followed (zygote, audioserver, cameraserver, media, netd, wificond, zygote_secondary, audio HAL): no init message afterwards, the keymaster and USB loops stop, and the snapshot after the wait loop shows the signature of E-S3-INIT-DEADLOCK (main thread in `unix_stream_read_generic`, property thread in `sock_alloc_send_pskb`) | E-A10-BOOT3 |
| quiet-services | None of the six started (console, their logcat signatures, `init.svc.*` absent) | E-A10-BOOT3 |
| W-41 | Not tested: the boot wait used the run and the forced `ctl.restart hwservicemanager` never ran | — |
| S9–S11 | system_server absent at the snapshot (34 binder services); `ttyS0` tx 0, rx 0; relay 33 bytes from the firmware, 0 from the guest; boot animation frames changing until 7,100 s (3,536 flips) | E-A10-BOOT3 |

What the third run shows: 8 vCPUs make this TCG bench slower (possible causes, not measured separately: MTTCG's
synchronous TLB maintenance across more vCPUs, host threads on efficiency cores, other host load), so the bench
stays at 4 vCPUs; and the latent deadlock of the original init (KNOWN_ISSUES 53) is reachable without the six
services, through the restart wave of a Watchdog kill. quiet-services removes one trigger, not the defect, so
the Watchdog kills (KNOWN_ISSUES 57) are the step to remove, and the eMMC throughput (KNOWN_ISSUES 58, W-44) is
the first bench limit behind them. The fourth run repeats the second run's inputs with patch 0005.

### Fourth A10_EMU warm boot (19 Dec 2026, `a10emu/k706-1797685433161336500/`)

The second run's inputs (state `first-boot-scan`, layer `c2a0944c`, `-smp 4 -m 2048 --mttcg`, 7,200 s) with QEMU
`2bbadc24…` (patch 0005, W-44); console commands v8 (progress and a setprop probe bounded to 30 s every five
minutes, interactions only after boot completion, the W-41 step unconditionally).

| Checkpoint | Result | Evidence |
|---|---|---|
| Storage (W-44) | Average host read request 45,163 bytes (third run: 639). The boot is not faster: class preloading of the first zygote 69.0 s (second run: 74.2 s), and the early milestones are not earlier (second-stage init 14 s, `mount_all` 540 s, zygote 575 s, boot animation 886 s; other programs used about 45 % of the host CPU) | E-A10-BOOT4 |
| S8 | **Not reached.** system_server started seven times (`sys.system_server.start_count`); six Watchdog entries; the logged kill has the main thread in `IVold.remountUid` from `StorageManagerService.remountUidExternalStorage`, the phase of the second run. This build pauses the main-thread check during PackageManagerService construction and dexopt (`Pausing HandlerChecker: main thread for reason: dexopt`) | E-A10-BOOT4 |
| init | Answered every probe until 5,509 s, but each `setprop` took 10–36 s; deadlocked between 5,509 and 6,196 s (keymaster and USB loops stop at 5,989 and 5,971 s, later probes killed after 30 s, threads in `__skb_wait_for_more_packets` and `sock_alloc_send_pskb`) | E-A10-BOOT4 |
| quiet-services | None of the six started | E-A10-BOOT4 |
| W-41 | Not tested: the forced `ctl.restart hwservicemanager` came after the deadlock and never reached init | E-A10-BOOT4 |
| S9–S11 | No QF binder service at the snapshot (the system_server instance alive then was still starting); `ttyS0` tx 0, rx 0; relay 33 bytes from the firmware, 0 from the guest; boot animation frames changing until 7,100 s | E-A10-BOOT4 |
| Host | The PC entered Modern Standby at 15:44–15:51 local; afterwards the MCU relay stopped on its Unicorn wall-clock timeout (KNOWN_ISSUES 59); `stock.py --keep-awake` added | E-A10-HOST-STANDBY |

Outcome of runs 2–4: with 4 vCPUs the boot is CPU bound, not storage bound (patch 0005 changes the request
pattern, not the milestones); the last start-up phase of system_server is CPU bound under TCG and exceeds the fixed 60 s Watchdog budget of Android 10, and every kill starts a restart wave that can trip
the original init's deadlock. Android 12 and later scale the Watchdog with `ro.hw_timeout_multiplier` for slow or
emulated hardware (the mechanism the Android 16 bench will use); Android 10 has none. Reaching S8 here therefore
needs a decision: an A10_EMU adaptation that scales the Watchdog timeout, or a faster (ARM64 KVM) host.

### W-41: forced class_restart (19 Dec 2026, `a10emu/k706-1797693060994160000/`)

A dedicated 3,000 s run with the second run's inputs and the patch-0005 binary, `--keep-awake`. About 60 s after
the console was available (1,243 s) a setprop probe answered (27 s, init idle in `epoll`); then
`setprop ctl.restart hwservicemanager` (1,406 s). Its `onrestart` ran `class_restart main` (55 s), `class_restart
hal` (17 s) and `class_restart early_hal`: 70 services were killed and started again.

| Check | Result |
|---|---|
| Each of the six starts at most once | **Yes.** `vendor.refnotify` (class main) started at 1,450 s, `vendor.vibrator-1-0` at 1,479 s, `vendor.unisoc.keymaster-4-0` at 1,481 s, once each; rpmbproxy, nsproxy and tsupplicant were not started (their classes were not restarted) |
| A revived service is not restarted after it exits | **Yes** for the one that exited while init was still active: refnotify exited with status 1 at 1,493 s and was not started again, although init kept starting other services until 1,522 s (the restart delay is 5 s) |
| init and the property service stay responsive | **No.** init's last message is at 1,522 s, in the middle of the restart wave; at 1,536 s its threads show the signature of KNOWN_ISSUES 53 (`unix_stream_read_generic`, `sock_alloc_send_pskb`) and all 14 later setprop probes were killed after 30 s. The wave of 70 restarts trips the original init's deadlock on its own, with none of the six in a loop |
| QF services and MCU | The MCU relay was unaffected (33 bytes from the original firmware, no error); the QF services could not be observed (the framework was restarting when init stopped) |

So `oneshot` does what W-41 asked of it, and the remaining failure is KNOWN_ISSUES 53, a latent defect of the
original init that any burst of service restarts reaches on this bench. Options were listed with W-39 (A: model
the missing hardware, B: quiet services (chosen), C: raise the socket buffer default before init so that the
notification socket cannot fill, D: retries); C addresses the mechanism itself and is proposed for decision.

### Condition 4 (dynamic part)

Still open: it needs S8. In all five runs the parts that do not depend on the QF framework behaved as in STOCK
(keystore waiting for keymaster, the MCU relay delivering the firmware's spontaneous reports: 33 bytes, two valid
frames, in every run), and the six services ran only when a class_restart started them, once each. Whether the QF
services and the MCU link work with them disabled can only be checked once `com.qf.framework` starts (S9/S10),
which no run reached.
