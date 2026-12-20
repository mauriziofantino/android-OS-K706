# Execution receipts · K706 NEXT

## Session 3o · 2026-12-20 UTC (W-47 A and B, accelerated-host preparation, A10_EMU run 8, not STOCK)

Base `cb183d0`. QEMU `bin-next` `31592dd4…` (runs), `bin-el1` `2edb9897…` (el3=off).

|Test|Result|Scope and exclusions|
|---|---|---|
|T-A10EMU-W47|PASS (static and in the guest)|One MOVZ of the boot image and one vendor rc (lab tests); in run 8 the guest reads `d2a00140`, `debug.sf.nobootanimation=1`, bootanim exits at once, rescue counter 0 (E-A10-LAYER-W47, E-A10-BOOT8)|
|T-K706-EL3OFF|PASS (TCG)|Original kernel with QEMU PSCI, CPU_ON and GIC system registers, second-stage init (E-K706-EL3OFF); HVF and KVM not tested|
|T-BUNDLE|PASS (Windows)|Identical images, manifest verified, A10_EMU boot from a separate copy of the project (E-BUNDLE-PORTABLE, E-BUNDLE-BOOT)|
|T-BENCH|NOT TESTED|`Emulation/bench.py` implemented; no measurement yet|
|T-A10EMU-BOOT run 8|IN PROGRESS|First instance: past the PermissionController phase, apps started, killed by the class_restart of a hwservicemanager SIGPIPE; second instance: UI phase, Watchdog after 1,245 s under SwiftShader load (E-A10-BOOT8)|
|Regression|PASS|Lab 157 run: 155 passed, 1 skipped (post-mortem reader while run 8 writes its overlay), 1 failed on an outdated expectation (five adaptations in `all`), corrected and re-run alone (pass); public suite in the commit procedure|

## Session 3n · 2026-12-19 UTC (W-45, W-43, W-39 C, demo infrastructure and A10_EMU run 6, not STOCK)

Base `b847a20`. QEMU binaries: `fec3b87a…` (`bin`, patches 0000–0005, SDL) and `31592dd4…` (`bin-next`, + patch 0006 and the demo devices).

|Test|Result|Scope and exclusions|
|---|---|---|
|T-MCU-HOSTSTALL|PASS|Negative control on the old wall-clock timeout (host timeout, unsupported, link lost, E-W45-NEG); with the fix a simulated 120 s stall leaves bytes, instruction counts, registers and SRAM identical and the relay keeps the link (E-W45-POS)|
|T-A10EMU-WATCHDOG|PASS|Two MOVZ #60000 sites in the AOT code of the original `services.odex`, the only ones of the class; 6 bytes changed; words read back in the guest and the file mapped by system_server (E-A10-WATCHDOG-SITES, E-A10-BOOT6)|
|T-A10EMU-SOCKBUF|PARTIAL|Static premise (the original init never sets SO_SNDBUF) and the shim's measurement on the original kernel pass (E-A10-SOCKBUF-STATIC, E-A10-SOCKBUF); init answered all 29 probes through nine restart waves (E-A10-BOOT6); the property burst and the forced class_restart did not run|
|T-QEMU-DEMO|PASS|Touch bridge, console rotation and migration of every k706 device under qtest (E-QEMU-DEMO)|
|T-DEMO-SESSION|PARTIAL|Mechanism on a real guest early in boot: verified state, session usable in 11–15 s, SDL window (E-DEMO-MECH); no state at the QF launcher yet|
|T-A10EMU-BOOT run 6|FAIL (emulator timing)|`a10emu/k706-1797705320366404100/`, watchdog-scale 5x and init-sockbuf: no init deadlock, but nine Watchdog kills while system_server progressed; 43 % of the vCPUs in the software-rendered boot animation; the original `system_rescue` service rebooted at 8,541 s and the guest halted (E-A10-BOOT6, E-A10-RESCUE, E-A10-RESTART-HALT)|
|T-A10EMU-BASELINE|PASS|38 entries, 0 differences in the 34 STOCK and earlier entries of `baseline-after-3m.json`; the four new entries are A10_EMU states (E-A10-BASELINE3)|
|T-A10EMU-BOOT run 7|FAIL (emulator timing)|`a10emu/k706-1797714514275189100/`, Watchdog 20x: no Watchdog report; system_server crashed twice on the fixed 30 s PermissionController request timeout (KNOWN_ISSUES 63); init responsive; stopped by hand at about 3,040 s (E-A10-BOOT7, E-A10-PERMCTRL-TIMEOUT)|
|Regression|PASS|Lab 147 run, 0 failures, 1 skipped (the post-mortem reader skips while the seventh run writes its overlay); public 52/52; clean clone public 52/52 (E-S3-REG14)|
|Regression 3n-c|PASS|Lab 149/149, 0 skipped; public 52/52; clean clone public 52/52; STOCK baseline 0 differences (E-S3-REG15, E-A10-BASELINE4)|

## Session 3m · 2026-12-19 UTC (W-40, W-41, W-42, W-44 and A10_EMU runs 2–5, not STOCK)

Base `0c299f0`. QEMU binaries: `7e845f2e…` (patch 0004), `3e624e78…` (+ KNOWN_ISSUES 56 fix), `2bbadc24…` (+ patch 0005).

|Test|Result|Scope and exclusions|
|---|---|---|
|T-QEMU-EMMC-ERASE|PASS|14 checks: five erases across backing and overlay data, single, repeated, overlapping, unaligned; reads before and after a QEMU restart, through a further overlay and after reverting a snapshot; erased value as EXT_CSD of the model and of the original part (E-A10-EMMC-ERASE)|
|T-QEMU-POWER-GPIO|PASS|Negative control on the pre-fix binary (power requests lost, QEMU exits without `-no-shutdown`), then six start-up variants and both power pins on the fixed binary; no event filtered (E-A10-POWERGPIO, E-A10-POWERGPIO-FIX)|
|T-QEMU-EMMC-READ|PASS|22 PIO steps, every read equal to the image and byte- and status-identical to the unpatched card; 21 instead of 3,294 host requests (E-A10-EMMC-READ)|
|T-A10EMU-BOOT run 2|FAIL (emulator)|`a10emu/k706-1797670055568575300/`, 4 vCPUs: trim completed, six services quiet, no init deadlock; nine Watchdog kills in the last start-up phase (E-A10-BOOT2, E-A10-WATCHDOG)|
|T-A10EMU-BOOT run 3|FAIL (emulator)|`a10emu/k706-1797677756987480100/`, 8 vCPUs: 1.7 times slower; Watchdog kill, then the init deadlock in the restart wave without the six services (E-A10-BOOT3)|
|T-A10EMU-BOOT run 4|FAIL (emulator)|`a10emu/k706-1797685433161336500/`, patch 0005: 45 KB read requests, boot not faster (CPU bound); six Watchdog kills in the last phase; init deadlock at about 6,000 s; host standby stopped the MCU relay (E-A10-BOOT4, E-A10-HOST-STANDBY)|
|T-A10EMU-W41|PARTIAL|`a10emu/k706-1797693060994160000/`: a forced class_restart (ctl.restart hwservicemanager: class_restart main, hal and early_hal, 70 services restarted) started refnotify, vibrator and keymaster once each and the other three not at all, and refnotify, which exited at 1,493 s, was not restarted while init kept starting other services (oneshot works); but the restart wave itself deadlocked the original init (last init message 1,522 s, KNOWN_ISSUES 53 signature at 1,536 s, every later setprop probe killed after 30 s), independently of the six services; the MCU relay was unaffected (E-A10-W41)|
|T-A10EMU-PRESENT|PARTIAL|Boot animation frames in every run; launcher not reached|
|T-A10EMU-BASELINE|PASS|0 differences in the STOCK inputs after the runs (E-A10-BASELINE2)|
|Regression|PASS|Lab 133/133, 0 skipped; public 46/46; clean clone public 46/46 (E-S3-REG13)|

## Session 3l · 2026-12-18 UTC (A10_EMU: W-37 A and W-39 B, not STOCK)

Base `300c7c3`. Same QEMU binary; A10_EMU adaptation layer above the STOCK state `first-boot-scan`.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-A10EMU-LAYER|PASS|7 files, 11 blocks, read back through the whole chain (E-A10-LAYER); 32-bit gralloc analysed (E-A10-GRALLOC32)|
|T-A10EMU-BASELINE|PASS|0 differences in 28 STOCK inputs before and after the first A10_EMU run (E-A10-BASELINE)|
|T-A10EMU-PRESENT|PARTIAL|HWC output GPU RGBA8888 with fbc N, 122 flips, boot animation frames on the DPU scan-out (E-A10-PRESENT); launcher not reached|
|T-A10EMU-BOOT|FAIL (emulator)|`a10emu/k706-1797624085054422400/`: no boot completion in 7200 s; vold's trim of `/data` became 48.5 GB of emulated erase writes (E-A10-FSTRIM), then the framework restarted and `class_restart hal` revived disabled HALs and the init deadlock (E-A10-CLASSRESTART); `ttyS0` unopened|
|Regression|PASS|Lab 122/122, 0 skips; public 42/42 (E-S3-REG12)|

## Session 3k · 2026-12-18 UTC (W-38 S8 root cause)

Base `74d6247`. Same binaries; warm boots chained from the saved states (E-S3-STATES).

|Test|Result|Scope and exclusions|
|---|---|---|
|T-STOCK-INIT|FAIL (root cause found)|`stock/k706-1797616021293937900/`: init's main thread in `recvfrom` waiting for its own property reply, its property thread blocked in `sendto` to the main thread; other clients in `unix_wait_for_peer` (E-S3-INIT-DEADLOCK). Static: the original init routes the main thread's `property_set` through the socket. Restart loops of unmodelled-hardware services feed it (E-S3-RESTART-STORM).|
|T-STOCK-BOOT|BLOCKED|S8 waits for the W-39 decision. Warm boots 2–4: `pms_ready`, services up to the QF audio service and InputManagerService; audioserver and the audio HAL initialise (E-S3-W38-WARM2).|
|T-STOCK-WARM|PASS|Five chained states saved and verified (E-S3-STATES).|
|T-STOCK-MCU|NOT YET|`ttyS0` never opened in any boot; relay 33 bytes from the firmware, 0 from the guest.|
|T-REG|PASS|106 tests, 0 failures, 0 errors, 0 skips (`test/1797618944512124700/`, E-S3-REG11); T-PUBLIC 36/36.|

## Session 3j · 2026-12-18 UTC (W-38 first boot and warm boot)

Base `c3031e8`. Same binaries; STOCK_SWIFTSHADER, `ext4-silent`, original QF05 firmware on `ttyS0` through the relay.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-STOCK-BOOT|PARTIAL|First boot `stock/k706-1797597277473729800/` (7200 s): package scan ends at 2713 s, `packages.xml` written; main thread silent after 2887 s under heavy log loss (E-S3-W38-FIRSTBOOT). Warm boot `stock/k706-1797604679277283600/` (3600 s): `pms_ready` at 1714 s, other services up to InputManagerService (E-S3-W38-WARM1). No `sys.boot_completed` yet.|
|T-STOCK-WARM|PASS|States `first-boot-scan` (sha256 `12683f7e…f1be`) and `warm-boot-1` (`e3a5ae99…bac9`) saved, verified and booted; the receipts record the state (E-S3-STATE-FIRSTBOOT).|
|T-STOCK-MCU|NOT YET|No process opened `ttyS0` (tx 0 / rx 0); relay: 33 bytes from the firmware, 0 from the guest.|
|T-STOCK-PRESENT|BLOCKED|Unchanged: W-37 decision pending; all screendumps black.|
|T-REG|PASS|102 tests, 0 failures, 0 errors, 1 skip (live overlay) (`test/1797608632756609800/`, E-S3-REG10); T-PUBLIC 35/35.|

## Session 3i · 2026-12-18 UTC (W-38 warm boot)

Base `8e40a9b`. Tooling only; the W-38 run started at checkpoint 3h continues with the same binaries.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-STOCK-WARM|PASS (unit)|Lab test on temporary qcow2 images with the real `qemu-img`: a frozen overlay is read-only, its warm child chains state → layer → base, a rebuilt layer and a modified state are refused. Not yet exercised with a real STOCK boot.|
|T-REG|PASS|100 tests, 0 failures, 0 errors, 1 skip (post-mortem reader while the W-38 QEMU writes its overlay) (`test/1797598668173555800/`, E-S3-REG9); T-PUBLIC 35/35.|

## Session 3h · 2026-12-18 UTC (W-33 presentation analysis, W-38)

Base `726f557`. Target: custom QEMU 11.1.4 machine `k706`, binary `ac5c3d58…ed86` (unchanged); original kernel and ramdisk unmodified; `--display dpu` (boot-loader handoff). MTTCG, 4 vCPU, 2 GiB, not deterministic.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-GFXTEST|PASS (both profiles)|STOCK_MALI negative control `stock/k706-1797596527858368200/`: 3 PASS, 1 FAIL (`egl_initialize`: Mali base context cannot open a kernel driver), 4 SKIP, exit 1; same gralloc strides as STOCK_SWIFTSHADER (E-S3-GFXTEST-MALI).|
|T-GFX-AFBC-POLICY|PASS|Original gralloc decoded statically: GPU caps 0x188f, DPU caps 0x807 in six inlined initialiser copies, CPU usage mask 0x66, no loader imports; FBC properties have no reader in any image (E-S3-AFBC-POLICY, E-S3-AFBC-PROPS).|
|T-STOCK-FBTARGET|PASS (diagnosis)|`stock/k706-1797594344903773000/` (1800 s, `ext4-silent`): client target usage 0x1a00 registered as internal format 0x300000001, HWC `fbc Y`, DPU layer format 8 not drawn, 14 black screendumps (E-S3-AFBC-FBTARGET).|
|T-STOCK-PRESENT|BLOCKED|Waiting for the W-37 decision (GRAPHICS_PROFILES.md Phase 5). Bootanimation now survives the whole run (E-S3-BOOTANIM-SILENT).|
|T-STOCK-S8|PARTIAL|system_server alive at 1800 s but still in the first-boot package scan (51 of 210 APK names scanned in 13 min, E-S3-PMS-FIRSTBOOT); long run W-38 in progress.|
|T-REG|PASS|98 tests, 0 failures, 0 errors, 0 skips (`test/1797598056865868400/`, E-S3-REG8); T-PUBLIC 34/34.|

## Session 3g · 2026-12-18 UTC (W-33)

Base `e87b9ac`. Target: custom QEMU 11.1.4 machine `k706`, binaries `8db4ea05…1ae8` (DPU/DSI accept 64-bit accesses) and `ac5c3d58…ed86` (plus the DPU `boot-running` handoff); original kernel and ramdisk unmodified; derived DT as in 3f, with `--display dpu` now keeping the original DPU node. Graphics profiles: STOCK_MALI (original, unchanged) and STOCK_SWIFTSHADER (layer content `6d8f44b8…6f77`, labelled Strategy C). MTTCG, 4 vCPU, 2 GiB, not deterministic.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-STOCK-EGL (static)|PASS|`swiftshader.py inspect`: 3 libraries, 736/736 dynamic imports resolved with their versions in the original sphal namespace (one LL-NDK unversioned binding, as in the original gralloc/HWC); gralloc1 path. Static only (E-S3-SWS-ABI).|
|T-GFX-LAYER|PASS|Layer read back through the qcow2 chain: planned clusters only, LP slot 1 identical, 1,363 original vendor entries unchanged except `/build.prop`, 4 new entries with pinned hashes and labels, ext4 check clean; an unpinned binary is refused (E-S3-GFX-LAYER).|
|T-GFXTEST|PASS (STOCK_SWIFTSHADER)|`stock/k706-1797588511600061000/`: 7 PASS, 0 FAIL, 1 SKIP (no `EGL_ANDROID_native_fence_sync`); in memory only (E-S3-GFXTEST-SWS). STOCK_MALI negative control: pending.|
|T-STOCK-S8|PARTIAL (STOCK_SWIFTSHADER)|SurfaceFlinger renders with SwiftShader, system_server starts and runs 1800 s; no `sys.boot_completed` (E-S3-SF-SWS, E-S3-SWS-BOOT3). STOCK_MALI unchanged (blocked).|
|T-STOCK-PRESENT|NOT YET|Display enabled through the original HWC/DRM; first boot aborted on a rejected 64-bit store (fixed, E-S3-SWS-BOOT1, E-S3-DPU-STP); stop-state DT stalls vsync (E-S3-VSYNC-STALL, fixed by the handoff, E-S3-DPU-HANDOFF); with the handoff the only early layer (bootanimation) crashes on the audio error path (E-S3-BOOTANIM-AUDIO). All screendumps black so far.|
|T-QEMU-BUILD|PASS|Two incremental builds (64-bit split; `boot-running`), `test` probes all K706 devices.|
|T-STOCK-DISPLAY-HANDOFF|PASS|`stock/k706-1797590776348704800/` (60 s): original DRM driver binds a running DPU, no "not initialized" warning, no abort.|

## Session 3f · 2026-12-17 UTC

Base `c294e7c`. Target: custom QEMU 11.1.4 machine `k706`, binary `100f31bb…1ade` (adds `sprd-dpu-r4p0`, `sprd-dsi-r3p1`, AP AHB and AON PWM global registers); original kernel and ramdisk unmodified; derived DT with `--display dpu` (display nodes kept, fixed display clocks, `sprd,initial-stop-state`, `lcd_name` kept in the boot arguments, ION enabled). MTTCG, 4 vCPU, not deterministic.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-QEMU-BUILD|PASS|Incremental build 35.6 s without new Kconfig symbols; `test` probes the two new display devices.|
|T-STOCK-DRM|PASS|`stock/k706-1797522445424413900/` (50 s): DPU, DSI and GSP bound by the original DRM master, `/dev/dri/card0` (minor 0), panel probe after the PWM backlight; no external abort.|
|T-STOCK-HWC|PASS|Two 660 s runs: original HWC 2.1 initialises (`SprdDrm:: Init success`, mode 720×1280@60), 0 HWC exits.|
|T-STOCK-S8|BLOCKED|`stock/k706-1797523347152346500/`: SurfaceFlinger loads `libGLES_mali.so`, Mali base context fails (no GPU), SIGSEGV; 4 surfaceflinger and 4 zygote starts; no system_server.|
|T-STOCK-DISPLAY-NEG|PASS (negative control)|`--display none` with the same binary (`stock/k706-1797524691928633900/`, 330 s): no DRM device, HWC exits with status 1 (E-S3-DISPLAY-NEG).|
|T-REG|PASS|76 tests, 0 failures, 0 errors, 0 skips (receipt in E-S3-REG6); T-PUBLIC 28/28.|

## Session 3d/3e · 2026-12-16 UTC

Base `7ec8924`. Target: custom QEMU 11.1.4 machine `k706`, binary `eb79a2a3…5eaf` (adds the `sprd-glb` global-register model at PMU APB `0x327e0000` and MM AHB `0x62200000`); original kernel and ramdisk unmodified; derived DT now keeps `mm_domain` with two fixed-factor clocks. Runs with `--mttcg --smp 4` (not deterministic). Serial 1 goes to the console tap (`Emulation/console_tap.py`), which records every byte and types commands only when asked.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-QEMU-BUILD|PASS|Incremental build without new Kconfig symbols (103 s); `test` probes `sprd-uart`, `sprd-sdhc-r11p1`, `sprd-systimer`, `sprd-glb`, `emmc`.|
|T-STOCK-CAMPW|PASS|`stock/k706-1797433741106515300/` (600 s): camera power domain probed, powered on (`Done, uses: 1`) and off by the original driver; no oops or panic. Earlier attempt with one shared clock kept as evidence (`-2`, E-S3-CAMPW-CLK).|
|T-STOCK-UART|PARTIAL|TX (console) and now RX: commands typed into the stock shell on `ttyS1` executed (`stock/k706-1797434575336693800/`). `ttyS0` guest traffic still pending S9.|
|T-STOCK-LOGCAT|PASS|4,958 logcat lines and a getprop/ps snapshot captured through the stock console; no image changed.|
|T-STOCK-S8|BLOCKED|HWC 2.1 without `/dev/dri` exits 7 times in 660 s; each exit restarts surfaceflinger and zygote; no system_server, no `sys.boot_completed` (E-S3-HWC-DRM).|
|T-STOCK-ZYGOTE|PARTIAL|Re-checked from the latest 660 s receipt by re-classifying its own ring and passive console (E-S3-CLASSIFY).|
|T-REG|PASS|73 tests, 0 failures, 0 errors, 0 skips (`test/1797520392642984200/`); T-PUBLIC 28/28.|

## Session 3c · 2026-12-16 UTC

Base `78117b6`. Target: custom QEMU 11.1.4 machine `k706` (binary `5464a9b0…b937`): UMS512 addresses for GICv3, SPRD UART 0/1, SDHC r11p1 + eMMC, AON counters and DRAM; authored EL3 monitor; DT derived from the **original** runtime DT (edits listed in each receipt). Kernel and ramdisk: original, unmodified. One vCPU, TCG single thread, real time. MCU: not connected in these runs (relay tested separately).

|Test|Result|Scope and exclusions|
|---|---|---|
|T-QEMU-BUILD|PASS|configure + build + `test` (machine `k706`; `sprd-uart`, `sprd-sdhc-r11p1`, `emmc`). Standard QEMU in `Local/qemu` and the Linux 6.12 bench untouched.|
|T-STOCK-UART|PARTIAL|Original console on SPRD UART1 from earlycon to userspace (`console.log`). First run failed on a byte store to TXD (negative evidence kept). ttyS0 guest traffic not yet exercised.|
|T-STOCK-EMMC|PASS|S3: `mmcblk0: mmc0:0001 QEMU!! 116 GiB`, boot0/boot1, `p1 … p46`. After the Auto-CMD23 fix no SDHC error dump in the run (`stock/k706-1797422610952226400`). QEMU eMMC model: CID "QEMU!!", EXT_CSD HS52 only, no HS200, no RPMB.|
|T-STOCK-FIRSTSTAGE|PASS|S4–S5: logical partitions from the original `super`, `metadata` mounted, switch-root to the original system, vendor and product mounted.|
|T-STOCK-SECONDSTAGE|PASS|S6: second-stage init, vendor precompiled SELinux policy (permissive), core services started.|
|T-STOCK-USERDATA|PASS|Synthetic ext4 layer (content `aa9c3202…8fab`): Android e2fsck clean, resize2fs nothing to do, `/data` mounted as ext4.|
|T-STOCK-USERDATA-NEG|PASS (negative control)|`--userdata blank`: invalid superblock, `mount_all` error, no Zygote (`stock/k706-1797424600775372100`).|
|T-STOCK-ZYGOTE|PARTIAL|S7: init starts zygote and zygote_secondary at 72 s and later the vendor HALs (`stock/k706-1797423877572804200`, 300 s). Keymaster aborts without a TEE. System Server and boot completion not observed.|
|T-MCU-RELAY|PASS|Original QF05 firmware behind the raw relay: spontaneous `01 B1 …`/`01 B0 40`, reply `02 10 02` to `wake`; counts match; no unsupported access.|
|T-REG|PASS|71 tests, 0 failures, 0 errors, 0 skips (`test/1797424914941378300/`); T-PUBLIC 27/27.|
|T-STOCK-MTTCG|PARTIAL|4 vCPU, multi-threaded TCG, 600 s (`stock/k706-1797425392496727100/`): `boot` actions, HAL and core classes, surfaceflinger started at 264.9 s; kernel oops (NULL dereference) in `sprd_cam_pw_on` and panic at 311.5 s. Not deterministic.|
|T-DATAFS|PASS|Read-only walk of `/data` from the run overlay through the qcow2 chain: 163 entries written by the original Android.|
|T-REG (checkpoint 3d)|PASS|72 tests, 0 failures (`test/1797426246999288200/`); T-PUBLIC 27/27.|

## Session 3 · 2026-12-15 UTC

Base `929fe1a`. Private receipts are in `Local/S3.zip` (`stock/…`) and `Local/S2.zip` (`test/…`) and are indexed as `E-S3-*`. Target: QEMU 11.1.94 `virt` with TCG, a generic ARMv8.2 Cortex-A55 and GICv3, **not** a UMS512 model. Kernel: original 4.14.133 Image, unmodified. MCU: not connected in STOCK yet.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-STOCK-NEG|PASS (negative control)|`no-monitor`: Oops at `__arm_smccc_smc` from `sprd_sip_svc_init+0x48`, then panic and sysdump fault; 0 SMC served. Expected without EL3 firmware.|
|T-STOCK-A|PASS to STOCK S2, then BLOCKED|`vsm`: PSCI 1.0 and SiP `SMC_UNK` logged; `init: init first stage started!`; first-stage mount times out on `metadata, super` (missing-peripheral-model). Authored monitor and derived DT.|
|T-STOCK-SMP|PASS|4 CPUs booted through PSCI `CPU_ON` and init reached; real-time TCG with a single host thread.|
|T-STOCK-DET|PASS|Two `-icount shift=0,sleep=off` runs: identical inputs, identical 331-record log including timestamps, identical SMC trace and byte-identical 1 MiB printk ring.|
|T-REG|PASS|60 tests, 0 failures, 0 errors, 0 skips (`test/1797338786783363200/`); 50 previous and 10 new.|
|T-PUBLIC|PASS|22 standard-library tests with `-I -S`; a subset of T-REG, not an additional count.|
|T-QEMU-SETUP|PASS|MSYS2 UCRT64 toolchain installed under `Local/msys64` (1.38 GB); QEMU 11.1.4 SHA-256 and OpenPGP signature verified.|
|T-QEMU-BUILD|BLOCKED|Patches 0000–0002 applied and confirmed; `configure` stops: offline `mkvenv` needs setuptools, wheel and pip for the bundled `qemu.qmp`. No k706 binary yet.|
|T-EMMC-BASE|PASS|49 regions (BOOT0/1, both GPT copies, 45 partitions) byte-identical to the originals; userdata zero; RPMB absent.|
|T-STOCK-DET (v2)|PASS|VSM v2 with the corrected power pins: two `-icount` runs identical (331 records).|
|T-REG (checkpoint)|PASS|64 tests, 0 failures (`test/1797341757425095000/`); T-PUBLIC 24/24.|

## Session 2 · 2026-12-15 UTC

Source implementation `6f15c49fa74129f0157629fa13398c6d49e0ecb7`. Execution records are indexed under `E-S2-*` in the [evidence register](EVIDENCE_REGISTER.csv). The private Session 2 archive is not a Git dependency of the public tests. The following summarizes measured results, not a product release.

|Test|Result|Scope and exclusions|
|---|---|---|
|T-ARM|PASS|Diagnostic Linux 6.12.38 GKI, Binder protocol 8 on x86-hosted TCG. ARM KVM mode rejected on this host, not run on Pi.|
|T-BUS|PASS|Original QF05 with modeled peripherals. Boot reply, version, volume, mute, sleep and wake in separate scenarios; no positive physical response inferred.|
|T-BRIDGE|PASS|Guest on a dedicated second PL011: 18 input bytes, 71 output bytes, 5 validated frames. 56 timer and 91 UART interrupts at 4,260,000 code visits.|
|T-JVM-MCU|PASS|Host JVM sent 3 requests and checked 6 firmware frames. Generated DEX unchanged, not installed on Android.|
|T-BSP|PARTIAL|58 driver records and 58 typed dependency edges. Cross-compiled read-only preflight evaluated 69 selected properties. No complete K706 kernel or donor driver build.|
|T-CF-INPUT|BLOCKED|No approved paired device and host inputs. No Android framework boot.|
|T-UI|PASS|Disposable Edge profile: simulator, firmware interaction, replay navigation and write gating. No physical or Android session.|
|T-REG|PASS|50 tests, 0 failures, 0 errors, 0 skips. Includes receipt checks, not 50 separate guest boots.|

The controlled no-ACK run ended at 15,460,000 visits with 210 transmitted bytes and 13 frames. In matched windows to 9,060,000 visits, the unacknowledged group of three messages repeated; an ACK fixture suppressed the first repeat. This is not heartbeat identification. See the [MCU evidence](MCU_EMULATION_STATUS.md) and [protocol](MCU_PROTOCOL_SPECIFICATION.md).

The first guest relay over standard I/O timed out. The successful path used an ephemeral loopback serial relay, not a guest network or a physical serial device. An earlier reset comparison failed because a snapshot shared mutable counters; detached snapshots fixed the regression without weakening the check. The initial failing runs were retained locally.

### Guest diagnostic markers

```text
K706:STOCK-MASK=00000000
K706:SWAPPED-MASK=00000008
K706:BADPANEL-MASK=00002000
K706:BOARD-CONTRACT-OK
K706:PL011-1-READY
K706:MCU-VERSION=QF05.V02.13.20251124.004121
K706:BOOT-ACK-OK
K706:SERIAL-EXCHANGE-OK
```

### Source distribution check

On CPython 3.11.9, `py -3.11 -B -I -S Tests/run.py --public` passed 17 tests without site packages. `py -3.11 -B -m unittest discover -s Tests -p run.py -v` passed 50 in the private workspace without appending to the historical archives. Both suites reported zero errors or failures. These counts overlap. No acquired inputs are shipped.

## Session 1 · historical results

Implementation revision `d3613e3c6873c867f299fa7ffb7ef4699668a41e`. Test runner CPython 3.11.9, Windows x86-64. Private log: Local/Session.zip. Source hashes are captured per test suite or action. Early and failed runs are retained; latest T-REG digests were rechecked against the implementation commit. Reported times are not on-board benchmarks.

|Test|Target / hardware / software|Outcome and evidence|Limits|
|---|---|---|---|
|T-ARCHIVE|Offline Windows; no guest, MCU or physical device|47 images, 5,368 sums with one relocated OTA, 46 partitions and all 10,710 pre-existing files rechecked. Prior 13,639 matching addresses. `discovery` and `prior` records.|Not a restore or firmware-authenticity attestation.|
|T-EXTRACT|Offline LP10, ext4, cpios, Brotli transfer v4; no guest|Five installed partitions; eight reconstructed OTA payloads; 1,059,205 defined 2026 blocks identical. `Firmware.zip` report and `Inventory.zip` catalog.|No live Android ABI validation.|
|T-DISK|QEMU image tool, synthetic GPT; no guest or MCU|Passed mirror readback and reset; base 524,288 bytes, virtual size 244,252,672 sectors. `storage/1797293026419066800.json`.|No partition data, crypto, RPMB or mounted filesystem.|
|T-JAVA|Host JVM 25.0.4.1, D8 8.10.9-dev, memory transport, no guest|Two matching 4,736-byte DEX builds, five fixture lines each. `android/1797293348648559400/result.json` and `android/1797293622973816700/result.json`.|No Soong or ART execution.|
|T-MCU|Unicorn 2.1.4 Cortex-M0 candidate, original release, no OS|4,519-step RAM check; deterministic 4,960-visit alias trap; passive wire and ADC stop. `mcu/20261215T001501Z-18680-adc/trace.json`.|Profiles are progressively hypothetical. No successful UART reply.|
|T-REG|Host component and archived evidence tests, emulated QF and behavioral models; no guest|25 tests, 0 failures, 0 errors, 0 skipped. `test/1797294101382763000/tests.log`.|No integrated Android or HIL. Browser UI not rendered; Node syntax checked and API exercised over loopback.|

## T-ARM · actual boots

Windows TCG x86-64 → AArch64 QEMU virt GICv3, 2 emulated cores, 1024 MiB. Virtual PL011 and initramfs only, no MCU, network or disk. Linux 6.12.38-android16-5. Custom PID 1 via self-generated AArch64 ELF. Same Image and initramfs hashes in both runs. Reached the actual Binder driver, not a string-only boot check.

- `arm64/20261214T235408Z-33324/console.log`: exit 0, host wall time 10.297 s. `guest.config` and `result.json` saved alongside.
- `arm64/20261215T001141Z-26336/console.log`: exit 0, host wall time 10.188 s. `guest.config` and `result.json` saved alongside.

```text
Run /init as init process
K706:INIT-AARCH64
K706:BINDERFS-MOUNTED
K706:BINDER-PROTOCOL-8
K706:success
reboot: Power down
```

## Artifact hashes

Hashes below are SHA-256 of private outputs, not redistribution grants. The log archive is append-only during the session and excluded from self-hashing.

```text
Firmware.zip 12860086802 eb56ef0780033c40badf58f93e2503d0024dde54c1f59a9e6f13450965172622
Inventory.zip 394216 2802e007b9cacde11fb336974cf99e86042a72add77aca4d98f4511b39fb52cc
Image 39959040 77bf0848e2a8d6bf76fadafd8386c608f63f87681adb2c63af41906fa73d7304
geometry.qcow2 524288 8c88b8f80c871e8ec11049bb6a6074b8ae8210843896414ab345b56bd2b131c8
work.qcow2 198656 72acf642878eb82ff6419fde3447641ba80ceaef72176a6b9164565804be452e
qemu/qemu-system-aarch64.exe 31627160 399ac9b06da6f18c88759b8bd7cb92e25af2f10f65cea6be2e9856f361726de4
qemu/qemu-img.exe 1917336 ffcf67d362d9c740b0b72847240ac2d724d58a21053b5c850ee906bce85e5cd9
Generated guest initramfs bdf424c9b0c5428bd2c9fd6310d5ab84780f4f3238c2771745ecb2e73d4a4123
Generated Android DEX e4197052b8aa8ff2671d0ef48a7abacb0874b4704187afe1b875d970194cf4f8
```

## Faults and retries

First generic emulator attempt could not resolve SDK runtime dependencies. With its library search path set only for the child, the SDK still selected the Android frontend. Staged the standalone, hash-checked QEMU instead. Firmware inventory parser and storage trial failures are recorded in the command ledger. T-REG initially required the correct Python ABI and had an HTTP test scope error; see `test/1797293470899652600/results.json`. The successful rerun below used the installed CPython 3.11.9. No change to Windows policy or any source archive.

## Last test-run output

```text
test_loopback (__main__.ApiTests.test_loopback) ... ok
test_catalog (__main__.ImageTests.test_catalog) ... ok
test_defined_blocks (__main__.ImageTests.test_defined_blocks) ... ok
test_gpt (__main__.ImageTests.test_gpt) ... ok
test_lp (__main__.ImageTests.test_lp) ... ok
test_ota_semantics (__main__.ImageTests.test_ota_semantics) ... ok
test_panel_contract (__main__.ImageTests.test_panel_contract) ... ok
test_audio (__main__.ModelTests.test_audio) ... ok
test_bus_unknown (__main__.ModelTests.test_bus_unknown) ... ok
test_fault_model (__main__.ModelTests.test_fault_model) ... ok
test_power_cycles (__main__.ModelTests.test_power_cycles) ... ok
test_radio (__main__.ModelTests.test_radio) ... ok
test_reverse_request (__main__.ModelTests.test_reverse_request) ... ok
test_steering_and_mute (__main__.ModelTests.test_steering_and_mute) ... ok
test_application_base (__main__.OriginalTests.test_application_base) ... ok
test_passive_replay (__main__.OriginalTests.test_passive_replay) ... ok
test_ram_initialization (__main__.OriginalTests.test_ram_initialization) ... ok
test_repeated_reset (__main__.OriginalTests.test_repeated_reset) ... ok
test_unmapped_alias (__main__.OriginalTests.test_unmapped_alias) ... ok
test_corrupt_then_good (__main__.ProtocolTests.test_corrupt_then_good) ... ok
test_every_split (__main__.ProtocolTests.test_every_split) ... ok
test_opaque_rx_and_prefix (__main__.ProtocolTests.test_opaque_rx_and_prefix) ... ok
test_timeout (__main__.ProtocolTests.test_timeout) ... ok
test_transport_contract (__main__.ProtocolTests.test_transport_contract) ... ok
test_tx_fixtures (__main__.ProtocolTests.test_tx_fixtures) ... ok

----------------------------------------------------------------------
Ran 25 tests in 3.829s

OK
```
