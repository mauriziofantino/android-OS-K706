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
|S7 service managers and Zygote|PARTIAL|servicemanager, hwservicemanager, vndservicemanager running; with synthetic ext4 `/data` (E-S3-USERDATA) init starts zygote and zygote_secondary (E-S3-ZYGOTE); with MTTCG and 4 vCPUs also the `boot` actions, HAL/core classes and surfaceflinger (E-S3-MTTCG). The camera-driver oops is removed by the PMU/MM global-register model and the camera power domain (E-S3-CAMPW). Zygote starts `ZygoteInit` and preloads, but is restarted with every surfaceflinger restart: first by the HWC → surfaceflinger → zygote chain (E-S3-HWC-DRM), with the display models by the surfaceflinger crash after the Mali EGL failure (E-S3-SF-MALI). Keymaster aborts (no TEE). Negative control: blank userdata, no Zygote (E-S3-USERDATA-NEG)|
|S8 System Server and boot completion|BLOCKED|Display path done for the kernel and HWC: the original sprd DRM driver binds the DPU/DSI/GSP models and creates `/dev/dri/card0`, the original HWC 2.1 initialises and no longer exits (W-32, E-S3-DRM-BIND, E-S3-HWC-INIT). SurfaceFlinger then loads the original `libGLES_mali.so`, which finds no Mali kbase device and SurfaceFlinger dies with SIGSEGV; its restart kills zygote, so system_server never starts (E-S3-SF-MALI). Next: W-33 labelled software EGL/GLES (Mali-G52 cannot be emulated). Logcat on `/data` (E-S3-LOGCAT-FILE)|
|S9 original QF services|TODO|QF packages and native services running|
|S10 Android ↔ emulated MCU|TODO|McuManagerService / QFSerialUtils on `ttyS0` (SPRD UART model, W-28) ↔ QF05 in Unicorn; actual traffic captured. Relay to the original firmware verified standalone (E-S3-RELAY); UART receive path verified on the console (E-S3-UART-RX). McuManagerService lives in the privileged `com.qf.framework` package and opens `/dev/ttyS0` when its class loads, so S10 needs system_server (S8/S9)|
|S11 original graphical interface|TODO|DPU scan-out to a QEMU console implemented (layers through the DPU MMU, captured by `screendump` at the end of each display run) but not yet exercised: the CRTC is never enabled while SurfaceFlinger cannot start. Any software-render adaptation (W-33) is Strategy C and labelled as such|
|S12 essential automotive functions|TODO|Volume, mute, source, ACC, reverse request with evidence per function|
|S13 reproducible STOCK regression baseline|PARTIAL|S0–S2 deterministic under `-icount` (E-S3-DET); k706 runs regression-checked from receipts (T-STOCK-ZYGOTE, negative control) but not yet compared under `-icount`; full baseline requires S7–S12|
