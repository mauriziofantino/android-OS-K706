# Gate ledger · engineering baseline 0.2

|Gate|Status|Evidence / exit condition|
|---|---|---|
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
