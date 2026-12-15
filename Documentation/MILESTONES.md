# Gate ledger · engineering baseline 0.3

|Gate|Status|Evidence / exit condition|
|---|---|---|
|MS STOCK baseline|PARTIAL|Mandatory reference before final Android 16 / 6.12 integration. STOCK S0–S2 verified (E-S3-UNDEF, E-S3-VSM, E-S3-SMP, E-S3-INIT); S3–S13 open. First-stage init alone does not satisfy MS.|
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

Configuration **STOCK** = original Android 10 userspace + original Linux 4.14.133 binary + original partitions and QF services + the existing QF05 binary emulator. Every row names its fidelity. The original kernel Image and ramdisk are executed **unmodified**; the EL3 monitor (`Emulation/k706_vsm.S`) is authored for the bench and is not the UNISOC `sml`; the Device Tree is derived (QEMU `virt` tree + original-style PSCI node + `/chosen`), not the original UMS512 tree. A reconstructed 4.14 kernel (W-30) would be reported separately and never as original-binary execution.

|Checkpoint|Status|Evidence / missing condition|
|---|---|---|
|S0 original kernel instruction execution|VERIFIED|Original Image (`2c944a86…0776`) runs at EL1; 331-record printk ring read from guest RAM through kallsyms. E-S3-SYMBOLS, E-S3-UNDEF|
|S1 EL3/PSCI integration and SMP|VERIFIED (authored monitor)|PSCI 1.0 over SMC, SiP `0x82000100` answered `SMC_UNK`, 4 CPUs via `CPU_ON`. Not the original secure monitor or Trusty. E-S3-VSM, E-S3-SMP|
|S2 original Android first-stage init|VERIFIED|`init: init first stage started!`, fstab read, waits for `metadata` and `super`. E-S3-INIT|
|S3 kernel detects virtual eMMC|TODO|W-26/W-27: eMMC image verified (E-S3-EMMC); SDHC r11p1 model and `k706` machine written but not yet built (E-S3-QEMU-CFG)|
|S4 `metadata` and `super` discovery|TODO|First-stage `InitRequiredDevices` must succeed on the unmodified ramdisk fstab|
|S5 logical partition mounting|TODO|Original `super` metadata, dm-linear, AVB policy outcome recorded|
|S6 second-stage init|TODO|After switch-root to the original system|
|S7 service managers and Zygote|TODO|Binder service managers, Zygote 32/64|
|S8 System Server and boot completion|TODO|`sys.boot_completed=1` with documented graphics fallback|
|S9 original QF services|TODO|QF packages and native services running|
|S10 Android ↔ emulated MCU|TODO|McuManagerService / QFSerialUtils on `ttyS0` (SPRD UART model, W-28) ↔ QF05 in Unicorn; actual traffic captured|
|S11 original graphical interface|TODO|Mali-G52 has no emulation model; any software-render adaptation is Strategy C and labelled as such|
|S12 essential automotive functions|TODO|Volume, mute, source, ACC, reverse request with evidence per function|
|S13 reproducible STOCK regression baseline|PARTIAL|S0–S2 deterministic under `-icount` (E-S3-DET); full baseline requires S3–S12|
