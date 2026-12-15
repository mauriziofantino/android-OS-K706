# Gate ledger · first engineering session

|Gate|Status|Evidence / exit condition|
|---|---|---|
|M0 discovery|VERIFIED|T-ARCHIVE, E-PRIOR and ADRs. Three project trees plus a 229-file prior research pack located separately. No re-collection.|
|M1 hardware contract|PARTIAL|Extraction gate demonstrated by E-LP/E-ELF and matrices. Static coverage is broad; ioctl, service and policy contracts remain incomplete.|
|M2 modern virtual kernel|VERIFIED|Narrow boot gate met twice by T-ARM. GKI, PL011 and actual Binder ioctl; W-09 remains open for virtual board modules, second link, storage and source-level debug.|
|M3 Android|BLOCKED|DEX generation is not Android boot. W-09 and W-10 need a matched image, virtual modules and capable build host.|
|M4 binary MCU|PARTIAL|Unmodified instructions, deterministic RAM checks and GPIO traffic meet an early execution target, not the startup/UART gate. No confirmed silicon or interrupt-driven UART.|
|M5 integration|PARTIAL|Working isolated panel, simulator and JVM link. No bidirectional guest ↔ binary test.|
|M6 Pi|NOT TESTED|W-16, optional 8 GB Linux host if available. No purchase.|
|M7 production kernel|PARTIAL|W-07 and W-14 active: driver/source crosswalk, board timing and binding audit. No compiled UMS512 product or hardware claim.|
|M8 production Android|BLOCKED|W-18: vendor replacement, secure boot constraints, integration and repeatable offline image needed.|
|M9 deployment readiness|BLOCKED|W-19 and W-20: no validated restoration route or approved installation. No physical step authorized.|

T-REVIEW is a future formal review. The archive audits and boot receipts above do not satisfy it. A risk acceptance never unlocks a hardware action automatically.
