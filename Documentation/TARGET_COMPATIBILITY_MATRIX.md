# Targets and repeatability

|Facet|A: PC SIL|B: Pi 4 auxiliary|C: K706 production|
|---|---|---|---|
|CPU|ARM64 `virt`, emulated by TCG on Intel|BCM2711 Cortex-A72, native or KVM|UMS512 Cortex-A55/A75|
|Kernel|Android common 6.12 prebuilt booted|Modern host and same guest preferred|Maintained 6.x ACK port to qualify|
|OS / UI|Diagnostic PID 1; Java module built separately|ARM64 Android guest planned|AOSP 16 plus production BSP planned|
|Serial|PL011 console, independent memory protocol wire|VirtIO or isolated service channel planned|SPRD ttyS0 default; exclusive HAL owner|
|Graphics|No display launched; virtual GPU and touch planned|Headless first; optional VC4/V3D native|DRM DPU/DSI and Mesa/candidate matched vendor stack|
|Storage|Kernel uses initramfs; file-only empty QCOW2 GPT lab|SSD and snapshots|Preserve original eMMC geometry and boot chain|
|MCU|Unicorn bounded runs; separate behavioral model|Prefer PC-hosted model, same protocol|Keep original physical controller unchanged|
|Build, launch|Root README recipes; no hypervisor dependency|No build or board deployment yet|No legitimate installation gate passed|
|Debug, reset|Private serial log; emulator halt and new CPU per run; fresh VM per boot|Plan remote log relay and disposable disk generation|Offline structural checks only; no device reset command|
|Test|T-ARM, T-MCU, T-JAVA, T-DISK, T-REG|T-PI pending|T-PROD and T-REVIEW blocked|

## Pi choice · no purchase requested

- **A / virtual:** 64-bit Linux host and `virt` guest with KVM only if EL2, kernel support, permissions and guest capability are established on the actual Pi. Native ISA virtualization is useful; KVM performance is not guaranteed and no Pi runtime was observed. Prefer shared virtual images and snapshots. VM display does not automatically use host V3D.
- **B / native:** Pi-specific kernel, firmware, VC4 KMS, graphics, input and audio BSP. Lower display overhead but another BSP to audit, not a UMS512 driver demonstration. Community images require independent availability, license and source revision review. Do not put BCM dependencies in common services.
- **C / hybrid recommendation:** prefer the 8 GB variant if available. Offload builds and initially the MCU to another authorized host, and use Pi as ARM64 execution/debug target, optionally with KVM as above. 4 GB: suitable for early headless or native tests; avoid a full graphical Android VM competing with host services. 8 GB: budget guest headroom conservatively and measure load, swap and jitter. Both use BCM2711; neither reproduces SC2730, G52 or DPU. No RAM amount makes the Pi the AOSP builder.
- Gigabit Ethernet for logs, two USB 3 ports plus USB 2, SSD over USB 3 recommended. Verify actual shared bandwidth for camera, storage, debug and audio; budget cooling, stable power and sustained thermal measurements. No assertion of throughput. Native USB/GPIO/UART/I²C or external CAN adapters are later HIL experiments only with isolated fixtures, explicit permission and electrical review. No vehicle, MCU, head-unit connection or device probing now.

**Next validation:** same diagnostic GKI, protocol vectors and emulator trace comparison on the chosen board. Record CPU, memory, throttling and UART delay, then compare KVM versus native graphics before committing to a Pi-specific Android build.
