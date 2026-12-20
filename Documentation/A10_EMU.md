# A10_EMU — emulation adaptations of the original Android 10 (not STOCK)

**Status:** IMPLEMENTED (layer built and verified 18 Dec 2026, `oneshot` added 19 Dec, W-43/W-39 C/W-46 on 19 Dec, W-47 A and B on 20 Dec); seven runs: presentation verified; S8 not reached so far: fixed time limits of Android 10 against TCG speed (Watchdog, PermissionController request, vendor rescue: KNOWN_ISSUES 57, 61, 63); eighth run in progress; see [Results](#results).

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

Since 19 Dec 2026 (authorisation of W-43, W-39 option C and the interactive demo) three more adaptations exist;
they also touch the system partition (`watchdog-scale`, two instructions), the boot files (`init-sockbuf`: a second
ramdisk archive and one boot argument) and the machine (`touch-bridge`: a testbench UART and its device-tree node).
With all five, 12 paths differ from STOCK_SWIFTSHADER (4 of them new vendor files and 2 their directories) and 27
blocks of 4 KiB are written (content `6bb4adb2…f894`). Each one can still be selected alone.

Since 20 Dec 2026 (authorisation of W-47 options A and B) two more exist: `permctrl-timeout` (one instruction of the arm64 boot image) and `bootanim-off` (one new vendor rc). With all seven the layer content is `a2d954a5…302b` (file `3cb96fa5…fc40`; Watchdog 1,245,184 ms and PermissionController 655,360 ms at multiplier 20). Layer file names longer than the Windows path limit use short codes (`gl+qs+wd+sb+tb+pc+ba`); the stamp lists the full names.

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

### watchdog-scale (W-43, authorised 19 Dec 2026)

| File | Bytes | SHA-256 before (original) | SHA-256 after (multiplier 5) |
|---|---|---|---|
| `/system/framework/oat/arm64/services.odex` (OAT 170, compiler filter `speed`, AOT code of `services.jar`) | 29,877,928 | `88666902…4300` | `1f057e83…22c0` |

| Method | File offset | Before | After |
|---|---|---|---|
| `com.android.server.Watchdog.<init>()` | 0x156e580 | `d29d4c15` `movz x21, #0xea60` (60000) | `d2a000b5` `movz x21, #0x5, lsl #16` (327680) |
| `com.android.server.Watchdog.addThread(Handler)` | 0x156f0e4 | `d29d4c03` `movz x3, #0xea60` (60000) | `d2a000a3` `movz x3, #0x5, lsl #16` (327680) |

**Original behaviour.** `Watchdog.DEFAULT_TIMEOUT` (60 s) is a compile-time constant that dex2oat inlined: in
`<init>()` the register loaded at 0x156e580 is stored seven times as `mWaitMax` of the HandlerCheckers it creates
(foreground, main, ui, i/o, display, animation and surface animation threads: seven `str x21, [xN, #40]` after the
site), and `addThread(Handler)` passes it to `addThread(Handler, long)`. Every 30 s (`CHECK_INTERVAL`, five
`movz #30000` in `run()`, unchanged) the Watchdog checks its handlers; one blocked for half the timeout dumps
stacks (`WAITED_HALF`), one blocked for the whole timeout kills system_server (`*** WATCHDOG KILLING SYSTEM PROCESS`)
and zygote and the framework restart.

**Change.** Only the immediate and the shift of the two MOVZ change (6 bytes in logical blocks 5486/5487, physical
blocks 209596/209597 of the system partition): the timeout becomes 60 s x multiplier rounded up to the next value a
single MOVZ can load (`--watchdog-multiplier`, default 5: 327,680 ms = 5.46 x, half 163,840 ms; 10 would give
655,360 ms). The Watchdog is not disabled: it still dumps at half and kills at the full scaled timeout. No property
on Android 10 scales it; Android 12 and later have `ro.hw_timeout_multiplier` for slow or emulated hardware.

**How it is checked.** `Scripts/oatinfo.py` reads the OAT 170 file (header, OatDexFile records whose checksums are the
CRC-32 of the jar's dex entries, OatClass tables and the method headers) and locates the AOT code of every
`Watchdog` method from the original `services.jar`; the patch is refused unless the original odex and jar
(SHA-256), exactly one MOVZ #60000 in each of the two methods and none elsewhere in the class, the seven
`mWaitMax` stores and the five CHECK_INTERVAL loads are found, and the read-back after the layer is built shows the
new words. The OAT header, including the checksum stored in it that `services.art` compares, is unchanged; the
guest reads the words back with `od` and `system_server` maps the file (`/proc/<pid>/maps`).

**Effect on fidelity.** A main thread blocked for 60–327 s is not killed on the bench where the device would kill
it. On the device the start-up phase concerned takes seconds; the change only compensates TCG speed.

### init-sockbuf (W-39 option C, authorised 19 Dec 2026)

| Part | Content | SHA-256 |
|---|---|---|
| Ramdisk (boot file, applied by `stock.py`) | original `rd.gz` (793,786 bytes, byte-identical first), 2 zero bytes, a second gzip newc archive (3,010 bytes) with `/k706-sockbuf` 0755; 796,798 bytes; device-tree `linux,initrd-end` follows | `fc881a7c…2850` (original `3ce187bf…6c42`) |
| Boot argument | `rdinit=/k706-sockbuf` appended to the allowlisted original arguments | — |
| `/vendor/bin/k706-sockbuf` (new, 0755 root:shell, `vendor_file` like `/vendor/bin/awk`) | the same program (`Emulation/guest/k706_sockbuf.c`, freestanding AArch64, clang 22.1.3 + ld.lld, 6,776 bytes) | `3877d316…4ffc` |
| `/vendor/etc/init/k706-a10emu-sockbuf.rc` (new, 0644 root:root, `vendor_configs_file` like `refnotify.rc`) | `on early-init`: `write /proc/sys/net/core/wmem_default 229376` and one kernel-log line | `97b9fda8…` |

**Original behaviour.** The property service of this init runs in its own thread and sends every property change
to the main thread over an AF_UNIX `SOCK_SEQPACKET|SOCK_CLOEXEC` socket pair created in `StartPropertyService()`,
before any rc action. Its send buffer is `net.core.wmem_default` at that moment: the original init calls
`setsockopt` once, with `SOL_SOCKET`/`SO_PASSCRED` (0x10), never `SO_SNDBUF` or `SO_SNDBUFFORCE`, and creates both of
its socket pairs with `mov w1, #0x5; movk w1, #0x8, lsl #16` (`E-A10-SOCKBUF-STATIC`, lab test
`test_original_init_never_sets_the_send_buffer`). When the pair is full while the main thread waits for the
property thread, both wait for ever (KNOWN_ISSUES 53).

**Change.** The kernel starts `/k706-sockbuf` instead of `/init`. As PID 1 it mounts `proc`, measures a fresh
socket pair, writes 8388608 to `net.core.wmem_default`, measures again, writes one line to the kernel log, unmounts
`proc` and executes the original `/init` with the same arguments and environment (argv[0] `/init`, PID 1). Measured
on the original kernel (state `demo-mech-1`): `before: wmem_default 229376 SO_SNDBUF 229376 messages128 299; after:
wmem_default 8388608 SO_SNDBUF 8388608 messages128 10923; applied` — the pair queues 36.5 times more 128-byte
messages before the sender blocks. The vendor rc restores 229376 on early-init (`k706-sockbuf: early-init restored
net.core.wmem_default 229376`), so every socket created afterwards has the original size; init's property pair, its
listening `property_service` socket and the vendor subcontext pair (created before early-init) keep 8 MiB.
`/vendor/bin/k706-sockbuf probe` prints the current default and a measurement from the console. The first layer
(run 6) restored 212992, an assumed value 7 % below the measured default; corrected before run 7.

**Effect on fidelity.** The deadlock of KNOWN_ISSUES 53 needs a burst 36.5 times larger; the defect itself is
unchanged and is not considered solved. The kernel unpacks one more archive and runs one more program before
`/init`.

### touch-bridge (W-46, interactive demo, authorised 19 Dec 2026)

| Part | Content |
|---|---|
| Machine | `-machine k706,touch-bridge=on`: a SPRD UART at 0x70f00000, GIC SPI 9 (both unused by the original device tree) with the model's input bridge (`Emulation/QEMU/src/hw/char/sprd_uart.c`) |
| Device tree (`stock.py`) | `/soc/ap-apb/serial@70f00000`, a copy of `serial@70100000` with that address and interrupt, alias `serial3`: the original `sprd_serial` driver registers `ttyS3` (`70f00000.serial: ttyS3 at MMIO 0x70f00000 (irq = 9 …)`) |
| `/vendor/bin/k706-touchd` (new, 0755 root:shell, `vendor_file`) | `Emulation/guest/k706_touchd.c` (10,616 bytes, `0295850a…bbce`): reads the bridge packets from `/dev/ttyS3` (raw mode) and replays them on two uinput devices: `k706-testbench-touch` (direct multi-touch, protocol B, one contact, 1280x720 logical display coordinates) and `k706-testbench-keys` |
| `/vendor/etc/init/k706-a10emu-touch.rc` (new, 0644 root:root, `vendor_configs_file`) | service `vendor.k706-touchd /vendor/bin/k706-touchd /dev/ttyS3 1280 720 0` (root, `seclabel u:r:shell:s0`, disabled), started on `sys.boot_completed=1` |

**Reason.** The demo needs mouse interaction; the K706 reads its touchscreen through an I2C controller (the
original DT lists Goodix, FocalTech, Himax, Atmel and other candidates on `i2c@70600000`) and the bench models no
I2C. The K706 panel is 720x1280; Android renders a 1280x720 logical display and the original SurfaceFlinger turns it
into the panel (`persist.sys.qf.sf.hwrotation=90`), so touch coordinates are logical-display coordinates.

**Effect on fidelity.** Android sees a testbench touchscreen and key device instead of the original controller and
driver; the bench's UART2 (`ttyS2`, the Bluetooth module of `gocsdk`) is deliberately not used.

### permctrl-timeout (W-47 option A, authorised 20 Dec 2026)

| File | Bytes | SHA-256 before (original) | Method | File offset | Before | After (multiplier 20) |
|---|---|---|---|---|---|---|
| `/system/framework/arm64/boot-framework.oat` (boot image, AOT code of `framework.jar`) | 45,657,408 | `37d2b034…4faa` | `android.permission.PermissionControllerManager$RemoteService.getRemoteRequestMillis()` | 32,156,512 | `d28ea600` `movz x0, #0x7530` (30000) | `d2a00140` `movz x0, #0xa, lsl #16` (655360) |

**Original behaviour.** At start-up `PermissionPolicyService` asks the PermissionController app to grant or upgrade
the default runtime permissions through `PermissionControllerManager`; every request of its `RemoteService` has the
timeout `getRemoteRequestMillis()`, 30 s (dex `const-wide/16 v0, #0x7530; return-wide v0`, eight bytes of AOT
code `movz x0, #0x7530; ret`). When the request times out, Android 10 throws `IllegalStateException: Error
granting/upgrading runtime permissions` on purpose and system_server dies (KNOWN_ISSUES 63).

**Change.** The single MOVZ loads 30 s x multiplier rounded up to one MOVZ (`--permctrl-multiplier`, default 20:
655,360 ms). The patch is refused unless `framework.jar` and the boot image are the originals (SHA-256), the dex
bytecode and the eight AOT bytes are exactly the expected ones and the class holds no other MOVZ #30000; the
read-back after the layer is built shows the new word. The timeout and the crash on timeout stay; the
interpreter path (dex bytecode) and the 32-bit boot image keep 30 s: system_server is a 64-bit process.

**Effect on fidelity.** A PermissionController request may take up to 11 minutes on the bench where the device
would crash system_server after 30 s.

### bootanim-off (W-47 option B, authorised 20 Dec 2026)

| Part | Content |
|---|---|
| `/vendor/etc/init/k706-a10emu-bootanim.rc` (new, 0644 root:root, `vendor_configs_file`) | `on early-init`: `setprop debug.sf.nobootanimation 1` |

**Original behaviour.** `bootanim` is a `disabled`, `oneshot` service (`/system/etc/init/bootanim.rc`) that
SurfaceFlinger starts; the original `/system/bin/bootanimation` (`cd099c40…a499`) reads `debug.sf.nobootanimation`
(and `ro.boot.quiescent`) and, as in AOSP, exits at once when it is set. On the bench SurfaceFlinger and
bootanimation render the animation with SwiftShader and take 43 % of the four vCPUs (E-A10-BOOT6); the vendor
`system_rescue` counts the time the animation runs (KNOWN_ISSUES 61).

**Change.** One property set on early-init by a new vendor rc; no binary changes. In the eighth run bootanim
started at 570 s and exited with status 0 at 633 s.

**Effect on fidelity.** No boot animation (black scan-out until the launcher). `init.svc.bootanim` is `stopped`,
so the boot-animation branch of `system_rescue` never counts; its "no system_server for two minutes" branch stays.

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

### Sixth A10_EMU warm boot (19 Dec 2026, `a10emu/k706-1797705320366404100/`)

From STOCK state `first-boot-scan` with four adaptations: gralloc-linear, quiet-services and the two authorised on
19 December, watchdog-scale (multiplier 5: 327,680 ms) and init-sockbuf (layer content `13c86e7f…`, file
`e076327c…`). QEMU `fec3b87a…` (patches 0000–0005, SDL compiled in, `-display none`), 9,000 s, `-smp 4 -m 2048
--mttcg`, `--keep-awake`, original QF05 firmware with the W-45 fix. Console commands v9: W-43 and W-39 C evidence
at the start, then every 2.5 minutes a progress line, a setprop probe and a system_server sample (state, CPU ticks,
wait channel, `services.odex` mappings); after boot completion the UI steps, then the W-39 C property burst and the
forced class_restart.

| Checkpoint | Result | Evidence |
|---|---|---|
| watchdog-scale in the guest | `od` reads `d2a000b5` at offset 22,472,064 (0x156e580) and `d2a000a3` at 22,474,980 (0x156f0e4) of `/system/framework/oat/arm64/services.odex`; every system_server sample maps the file (5–6 mappings) | E-A10-BOOT6 |
| init-sockbuf in the guest | Kernel log at 5.66 s: `before: wmem_default 229376 SO_SNDBUF 229376 messages128 299; after: wmem_default 8388608 SO_SNDBUF 8388608 messages128 10923; applied; exec /init`. At 25.5 s the vendor rc restored 212992, an assumed value (corrected to the measured 229376 before the seventh run). At 962 s the default was 1,048,576: the original `/vendor/etc/init/hw/init.common.rc` writes `wmem_default` 1048576 and `wmem_max` 3145728 `on boot` (UNISOC comment "bug 713396"), so the restored value only concerns sockets created between early-init and boot | E-A10-BOOT6, E-A10-SOCKBUF |
| init | **Responsive for the whole run:** all 29 setprop probes from 1,053 s to 8,372 s answered (rc 0, 7–25 s each) through ten system_server instances and nine restart waves; init's threads in `SyS_epoll_wait` or `__skb_wait_for_more_packets` (the property thread waiting for a message), never the KNOWN_ISSUES 53 signature. In the third and fourth runs the first restart waves deadlocked init | E-A10-BOOT6 |
| S8 | **Not reached.** The Watchdog, now at 327 s, still killed system_server: `sys.system_server.start_count` went from 1 to 10 and each instance lived 750–1,000 s. The logged stacks put the main thread in the first-boot default permission grant of `systemReady` (`DefaultPermissionGrantPolicy.grantRuntimePermissions` → `AppOpsManager.setUidMode` → `AppOpsService.setUidMode` → `notifyOpChangedSync`; `PackageManagerService.checkPermissionImpl`), which every instance starts again because none completes. The main thread was progressing, not stuck: the frames differ between dumps and system_server used 2,600–10,800 CPU ticks per 250 s sample (10–43 % of one vCPU) | E-A10-BOOT6 |
| CPU | Watchdog CPU dump at 09:01:56 guest time: surfaceflinger 89 % (four SwiftShader worker threads at 18–19 % each), bootanimation 82 % (four render threads at 19–20 %), system_server 18 %; composing and rendering the boot animation in software takes 171 % of 400 %, 43 % of the four vCPUs; load average 19.8–24.1 | E-A10-BOOT6 |
| End | At 8,541 s the original vendor rescue service rebooted the guest (`init: qf.Received sys.powerctl='reboot,shell' from pid: 4951 (reboot)`, domain `system_rescue`; see below). The original kernel restarts through its restart handler `sprd_adi_restart_handler` (SC2730 PMIC over ADI), not PSCI SYSTEM_RESET, and the bench does not model that reset: the kernel stopped with `Reboot failed -- System halted` (PC in `machine_restart` at 8,900 and 9,000 s) | E-A10-RESCUE, E-A10-RESTART-HALT |
| quiet-services | None of the six started | E-A10-BOOT6 |
| W-39 C repetition | Not run: the property burst and the forced class_restart were queued behind the boot wait, which never ended | — |
| S9, S10 | Not reached; MCU relay connected, 33 bytes (two valid frames) from the firmware, 0 from the guest, no host stall | E-A10-BOOT6 |
| Saved state | `a10emu-boot-6` (69,402,624 bytes, `fa5ccb47…`), A10_EMU-classified, eMMC of the halted guest; not a useful base | — |

**The vendor rescue service (original firmware).** `/vendor/etc/init/hw/init.common.rc` declares `service
system_rescue /system/bin/system_rescue.sh` (`class core`, user root). The script loops `sleep 5`, `ps -A | grep
system_server`, `getprop init.svc.bootanim`, adds 5 to a counter on each pass, and runs `reboot` when the boot
animation has been `running` for more than 600 ("bootanim running 10 minutes, reboot...") or system_server has
been absent for more than 120 ("no system_server process 2 minutes"). It counts passes, not time: under TCG a pass
took about 62 s (from 80 to 600 in 107 minutes), so the "10 minutes" became about two hours of boot animation.
On the device it recovers a hung boot; on the bench it is a second fixed time limit next to the Watchdog, and it
ends any A10_EMU or STOCK run whose boot animation is still running after about 8,500 s (KNOWN_ISSUES 61). No
adaptation touches it: quieting it would extend the list of disabled services, which needs the user's decision.

**Reading.** init-sockbuf removed the failure that ended runs 3 and 4 (nine restart waves without a deadlock,
where earlier the first one or two sufficed); it does not prove the defect gone. watchdog-scale at 5 is applied
and active but too small: the phase that the Watchdog interrupts lasts longer than 327 s on this bench while
system_server keeps working, so the multiplier was raised to 20 (1,310,720 ms, half 655,360 ms) for the seventh
run, as the authorisation allows when measurements justify it. Behind both, a third of the CPU goes to the
software-rendered boot animation (SwiftShader); the boot animation also drives the rescue counter.

### Seventh A10_EMU warm boot (19 Dec 2026, `a10emu/k706-1797714514275189100/`)

From STOCK state `first-boot-scan` with all five adaptations (touch-bridge added for the demo) and the Watchdog
multiplier 20 (1,310,720 ms, half 655,360 ms); layer content `ab339d41…`, file `d55c7c57…`; QEMU `bin-next`
`31592dd4…` (patches 0000–0006, demo devices, `-machine k706,touch-bridge=on`); `-smp 4 -m 2048 --mttcg`,
`--keep-awake`; planned 18,000 s with the demo snapshot taken automatically after `sys.boot_completed=1`. Stopped
by hand at about 3,040 s (22:59 local) once the new blocker had repeated; the receipt has the QMP error of that
stop and neither a saved state nor a demo snapshot.

| Checkpoint | Result | Evidence |
|---|---|---|
| init-sockbuf | Shim line as in run 6; `k706-sockbuf: early-init restored net.core.wmem_default 229376` (the measured default) | E-A10-BOOT7 |
| touch-bridge | `70f00000.serial: ttyS3 at MMIO 0x70f00000 (irq = 9 …)`; `/dev/ttyS3`, `/dev/uinput` and `/vendor/bin/k706-touchd` present; the daemon starts only after boot completion, not reached | E-A10-BOOT7 |
| watchdog-scale at 20 | **No Watchdog report at all:** no `WAITED_HALF`, no `Blocked in handler`, no kill, no `system_server_watchdog` DropBox entry; the first system_server lived 1,100 s and passed the phase where every instance of run 6 was killed | E-A10-BOOT7 |
| S8 | **Not reached; new blocker.** system_server crashed at 1,956 s and 2,924 s with `java.lang.IllegalStateException: Error granting/upgrading runtime permissions`, thrown from `PermissionControllerManager$PendingGrantOrUpgradeDefaultRuntimePermissionsRequest.onTimeout`. `PermissionPolicyService` asks the PermissionController app to grant or upgrade the default runtime permissions and, by design, crashes system_server when that request times out ("let us crash and have rescue party suggest a wipe"). The timeout is fixed: `RemoteService.getRemoteRequestMillis()` returns 30,000 ms (dex `const-wide/16 v0, #0x7530`; AOT `movz x0, #0x7530` in `boot-framework.oat`). On the bench forking the PermissionController process alone took 28.2 s (`Slow operation: 28178ms so far, now at startProcess: returned from zygote!`) and the request expired one second after the process started. The grant is repeated by every instance, because the runtime-permission fingerprint is only stored after a success | E-A10-BOOT7, E-A10-PERMCTRL-TIMEOUT |
| init | Responsive through four zygote restart waves (threads in `SyS_epoll_wait`, `__skb_wait_for_more_packets` or `io_schedule` at every progress line) | E-A10-BOOT7 |
| quiet-services, MCU | None of the six started; relay 33 bytes (two valid frames) from the firmware, 0 from the guest | E-A10-BOOT7 |
| Display | Original boot animation on the scan-out at 1,200 and 2,400 s | E-A10-BOOT7 |

**Reading.** The Watchdog adaptation does what it was authorised for: at 20 the Watchdog never reports. Behind it
is a third fixed time limit of the original firmware, calibrated for the device: the 30 s request timeout of the
PermissionController, after the Watchdog (60 s, scaled) and the vendor rescue ("10 minutes", about two hours on
this bench). Each one costs a run of one to two and a half hours to find, and the run does not show what comes
after it. Continuing needs a decision (W-47): another A10_EMU timing adaptation (this timeout is a single MOVZ in
the boot image, like the Watchdog sites), less load (boot animation off), a faster host, or moving S9–S12 to the
Android 16 bench, where `ro.hw_timeout_multiplier` exists.

### Condition 4 (dynamic part)

Still open: it needs S8. In all seven runs the parts that do not depend on the QF framework behaved as in STOCK
(keystore waiting for keymaster, the MCU relay delivering the firmware's spontaneous reports: 33 bytes, two valid
frames, in every run), and the six services ran only when a class_restart started them, once each. Whether the QF
services and the MCU link work with them disabled can only be checked once `com.qf.framework` starts (S9/S10),
which no run reached.
