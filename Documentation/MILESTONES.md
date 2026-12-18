# Gate ledger · engineering baseline 0.3

|Gate|Status|Evidence / exit condition|
|---|---|---|
|MS STOCK baseline|PARTIAL|Mandatory reference before final Android 16 / 6.12 integration. STOCK S0–S6 verified (S0–S2 on `virt`, S3–S6 on the custom `k706` machine: E-S3-EMMC-DETECT, E-S3-FIRSTSTAGE, E-S3-SECONDSTAGE); S7 partial (Zygote and surfaceflinger started, camera power domain modelled: E-S3-ZYGOTE, E-S3-MTTCG, E-S3-CAMPW); display path modelled: original DRM driver bound and HWC initialised (E-S3-DRM-BIND, E-S3-HWC-INIT); S8 blocked by the GPU: SurfaceFlinger dies after the Mali EGL driver finds no GPU (E-S3-SF-MALI); S9–S13 open. Neither first- nor second-stage init satisfies MS.|
|M0 discovery|VERIFIED|T-ARCHIVE, E-PRIOR and ADRs. Three project trees plus a 229-file prior research pack located separately. No re-collection.|
|M1 hardware contract|PARTIAL|Extraction gate demonstrated by E-LP/E-ELF and matrices. Static coverage is broad; ioctl, service and policy contracts remain incomplete.|
|M2 modern virtual kernel|VERIFIED|T-ARM and T-BRIDGE: 6.12.38 ARM64, Binder protocol 8 and dedicated second PL011. Block, network, graphics and input drivers for the Android profile remain W-09.|
|M3 Android|BLOCKED|The GKI diagnostic is not Android. T-CF-INPUT found no approved matched host and image pair. W-09/23/10 remain open.|
|M4 binary MCU|VERIFIED|W-11 bounded startup/UART gate: unmodified application, main loop, TIM3 and relocated IRQ27, original RX/TX and negative controls. This is not a complete silicon, interrupt or peripheral model; W-22 remains open.|
|M5 integration|PARTIAL|T-BRIDGE and T-JVM-MCU passed separately. No guest Android framework, live production service, actual audio path or complete peripherals.|
|M6 Pi|NOT TESTED|KVM template and rejection on x86 verified only. No Pi runtime measurement; W-16.|
|M7 production kernel|PARTIAL|T-BSP and T-BRIDGE: offline source audit, additive patch, dependency graph and ARM64 contract checks. No Linux product DTB or UMS512 kernel build. W-21 and W-24 still required.|
|M8 production Android|BLOCKED|W-18: vendor replacement, secure boot constraints, integration and repeatable offline image needed.|
|M9 deployment readiness|BLOCKED|W-19 and W-20: no validated restoration route or approved installation. No physical step authorized.|

T-REVIEW is a future formal review. The archive audits and boot receipts above do not satisfy it. A risk acceptance never unlocks a hardware action automatically.

## MS · STOCK baseline checkpoints

Configuration **STOCK** = original Android 10 userspace + original Linux 4.14.133 binary + original partitions and QF services + the existing QF05 binary emulator. Every row names its fidelity. The original kernel Image and ramdisk are executed **unmodified**; the EL3 monitor (`Emulation/k706_vsm.S`) is authored for the bench and is not the UNISOC `sml`; the Device Tree is derived: on `virt` (S0–S2) the QEMU `virt` tree + original-style PSCI node + `/chosen`; on the custom `k706` machine (S3+) the **original runtime DT** with only the modelled devices enabled and every edit listed in the receipt (`dtb_edits`). A reconstructed 4.14 kernel (W-30) would be reported separately and never as original-binary execution.

|Checkpoint|Status|Evidence / missing condition|
|---|---|---|
|S0 original kernel instruction execution|VERIFIED|Original Image (`2c944a86…0776`) runs at EL1; 331-record printk ring read from guest RAM through kallsyms. E-S3-SYMBOLS, E-S3-UNDEF|
|S1 EL3/PSCI integration and SMP|VERIFIED (authored monitor)|PSCI 1.0 over SMC, SiP `0x82000100` answered `SMC_UNK`, 4 CPUs via `CPU_ON`. Not the original secure monitor or Trusty. E-S3-VSM, E-S3-SMP|
|S2 original Android first-stage init|VERIFIED|`init: init first stage started!`, fstab read, waits for `metadata` and `super`. E-S3-INIT|
|S3 kernel detects virtual eMMC|VERIFIED (k706, QEMU eMMC model)|Original `sprd-sdhcr11` on the SDHC r11p1 model: `mmcblk0: mmc0:0001 QEMU!! 116 GiB`, boot0/1, `p1 … p46` from the original GPT; Auto-CMD23 required (E-S3-EMMC-DETECT, E-S3-CMD23)|
|S4 `metadata` and `super` discovery|VERIFIED|Unmodified ramdisk fstab: by-name devices found, `metadata` mounted, LP metadata of the original `super` read (E-S3-FIRSTSTAGE)|
|S5 logical partition mounting|VERIFIED|product/vendor/system on dm-0/1/2, system mounted, `Switching root to '/system'`, vendor and product mounted. AVB outcome recorded: no verity mapping observed for logical partitions; `socko` AVB setup skipped (KNOWN_ISSUES 27)|
|S6 second-stage init|VERIFIED|`init second stage started!`, vendor precompiled SELinux policy (permissive), init scripts parsed, core services started (E-S3-SECONDSTAGE)|
|S7 service managers and Zygote|PARTIAL|servicemanager, hwservicemanager, vndservicemanager running; with synthetic ext4 `/data` (E-S3-USERDATA) init starts zygote and zygote_secondary (E-S3-ZYGOTE); with MTTCG and 4 vCPUs also the `boot` actions, HAL/core classes and surfaceflinger (E-S3-MTTCG). STOCK_MALI: zygote is restarted with every surfaceflinger crash (E-S3-SF-MALI). STOCK_SWIFTSHADER: surfaceflinger stays up, so zygote preloads and forks system_server, which keeps running for the whole 1800 s run (E-S3-SF-SWS, E-S3-SWS-BOOT3). Keymaster aborts (no TEE). Negative control: blank userdata, no Zygote (E-S3-USERDATA-NEG)|
|S8 System Server and boot completion|PARTIAL (STOCK_SWIFTSHADER only)|STOCK_MALI stays blocked by the GPU (E-S3-SF-MALI). In the labelled STOCK_SWIFTSHADER profile (W-33, Strategy C) SurfaceFlinger renders with SwiftShader and system_server starts and runs (first time in STOCK, E-S3-SF-SWS); boot completion not yet reached in 1800 s: with the diagnostic fixture `ext4-silent` bootanimation survives (E-S3-BOOTANIM-SILENT, its audio crash is E-S3-BOOTANIM-AUDIO), the first-boot package scan of 210 APKs ends at 2713 s and writes packages.xml (E-S3-W38-FIRSTBOOT); from that saved device state a warm boot reaches boot_progress_pms_ready at 1714 s and starts the other services up to InputManagerService (E-S3-STATE-FIRSTBOOT, E-S3-W38-WARM1); the boot then stops because the original init deadlocks in its own property service (main thread waiting for its property_set reply, property thread unable to send it a notification), made reachable by TCG speed and the restart loops of services whose hardware is not modelled (E-S3-INIT-DEADLOCK, E-S3-RESTART-STORM); BLOCKED on the W-39 decision|
|S9 original QF services|TODO|QF packages and native services running|
|S10 Android ↔ emulated MCU|TODO|McuManagerService / QFSerialUtils on `ttyS0` (SPRD UART model, W-28) ↔ QF05 in Unicorn; actual traffic captured. Relay to the original firmware verified standalone (E-S3-RELAY) and connected during a STOCK_SWIFTSHADER boot: 33 bytes of spontaneous firmware reports reached the guest, nothing came back yet because the QF services had not started (E-S3-SWS-BOOT3). McuManagerService lives in the privileged `com.qf.framework` package and opens `/dev/ttyS0` when its class loads, so S10 needs system_server (S8/S9); a 2 h headless run with the firmware relay is in progress (W-38)|
|S11 original graphical interface|PARTIAL (STOCK_SWIFTSHADER only)|Original SurfaceFlinger renders with SwiftShader, the original HWC powers the display on through the original DRM driver (`sprd_crtc_atomic_enable`), and the QF 90° rotation is active (720×1280 panel shown as 1280×720) (E-S3-SF-SWS). The DPU model now accepts the driver's 64-bit stores (E-S3-DPU-STP) and reproduces the boot-loader handoff (E-S3-DPU-HANDOFF); without it no vsync ever arrives (E-S3-VSYNC-STALL). No frame presented yet: with bootanimation alive, SurfaceFlinger composes it (flips > 0) into a client target that the original gralloc allocates AFBC by build-constant capabilities; SwiftShader fills it linearly, the HWC commits an XFBC layer and the DPU model does not draw it (E-S3-AFBC-POLICY, E-S3-AFBC-FBTARGET). BLOCKED on the user's decision W-37 (GRAPHICS_PROFILES.md Phase 5). Software rendering is a labelled Strategy C adaptation (W-33)|
|S12 essential automotive functions|TODO|Volume, mute, source, ACC, reverse request with evidence per function|
|S13 reproducible STOCK regression baseline|PARTIAL|S0–S2 deterministic under `-icount` (E-S3-DET); k706 runs regression-checked from receipts (T-STOCK-ZYGOTE, negative control) but not yet compared under `-icount`; full baseline requires S7–S12|

## A10_EMU · adapted Android 10 checkpoints (NOT STOCK)

Original Android 10 + Linux 4.14.133 binaries with the labelled STOCK_SWIFTSHADER profile and the authorised emulation adaptations `gralloc-linear` (W-37 A) and `quiet-services` (W-39 B) in a separate layer (Documentation/A10_EMU.md). Results here never count for the STOCK rows above.

|Checkpoint|Status|Evidence / missing condition|
|---|---|---|
|Adaptation layer|VERIFIED|7 vendor files changed exactly as planned, read back through the whole chain; STOCK baseline unchanged before/after (E-A10-LAYER, E-A10-BASELINE)|
|S8 System Server and boot completion|PARTIAL|First A10_EMU warm boot (7200 s): init responsive at the first snapshots, bootanimation and system_server running; `sys.boot_completed` not reached: vold's trim of `/data` turned into 48.5 GB of emulated erase writes (KI 54, E-A10-FSTRIM), the framework restarted and the class_restart of all HALs re-created the init deadlock (KI 55, E-A10-CLASSRESTART). Next: W-40 (eMMC erase model), W-41|
|S9 original QF services|TODO|Needs S8|
|S10 Android ↔ emulated MCU|TODO|`ttyS0` not yet opened (tx 0, rx 0); relay 33 bytes from the original QF05 firmware, 0 from the guest|
|S11 original graphical interface|PARTIAL|First frames presented: HWC output `RGBA8888`, fbc N, 122 flips; DPU scan-out shows the original boot animation advancing between 1500 s and 3900 s (E-A10-PRESENT). QF launcher not yet (needs S8)|
