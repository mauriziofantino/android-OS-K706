# Project status · 0.1 / first implementation session

**Product gate: NOT READY.** No physical action, no approved restore, no production kernel. Core revision `d3613e3c6873c867f299fa7ffb7ef4699668a41e`. See the per-test evidence before interpreting a status. This file describes the first release of the local bench, not an OS release.

|Stream|Observed|Next task|
|---|---|---|
|A virtual ARM64|Two Linux 6.12.38 ACK boots on x86 TCG, generated PID 1 and live Binder ioctl. No kernel compilation.|W-09: provision matched 4K guest modules and second isolated channel. W-10: AOSP build workspace.|
|B MCU|Flat 43,300-byte app, startup memory matched, partial MMIO and passive PB trace. ADC data read traps.|W-11: verify calibration read, IRQ and UART; no fabricated ACK.|
|C Android originals|v2 boot and recovery, LP slot 0, ext4 static inventory and both OTAs reconstructed. Corrected native link attribution.|W-08: verify ELF/ABI closure, board HAL and QF configuration.|
|D production|69 individually pinned public files, 103 crosswalk entries for drivers/subsystems. Real other-board Yocto recipe verified.|W-07: minimal K706 DTS and donor delta audit; W-14/17: media and power.|
|E shared|Java/D8 and Python codec, 25 regressions, local panel, synthetic disk and overlay checks.|W-12/13/15: measured binary UART and guest integration, DSP/tuner and long-run cases.|

**Requirements:** PARTIAL: 20; VERIFIED: 9; NOT TESTED: 2; IMPLEMENTED: 5; BLOCKED: 3; TODO: 7; NOT SUPPORTED: 1. Counts are for 47 top-level trace rows, not percent product completion. W-IDs have measurable acceptance and dependencies. PM/DRV and HAL rows remain production NOT TESTED even where a matching virtual feature exists.

**Critical path:** continue the MCU and UMS512 work independently of a large AOSP sync. Resolve OEM source availability and the CPU, eMMC, DSI, GPU, VBC, camera, Trusty and sleep contracts with no physical access. Provision a suitable clean builder before M3. No hardware purchase, privileged installation or head unit access is implied.
