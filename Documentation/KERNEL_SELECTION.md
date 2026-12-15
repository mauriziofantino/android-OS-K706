# Linux selection and evidence

The first virtual execution kernel is **AOSP GKI 6.12.38-android16-5-g501f58f107ab-ab13974591-4k**, prebuilt, not compiled here. Pinned Android 16 QPR2 ARM64 repository revision `53f5d249d8ca2d350a65cdf8e8131599b1c9f9e0`; Git blob `8b38752d711445044c2766afcf960c9f2a6a64d9`. GKI build 13974591, embedded Clang 19.0.1, common source commit `501f58f107abffc12890886764a1be3641742660`. The HEAD used for current 6.12 driver comparisons is a **different** source snapshot; do not combine arbitrary modules. Image SHA-256 `77bf0848e2a8d6bf76fadafd8386c608f63f87681adb2c63af41906fa73d7304`. Gzip SHA-256 `afed53eaa6fcede577cfef0277a3f67c158610f6038c2d75071716a92ae4cd9b`.

## Comparison / ADR-01

|Candidate|Observed support and missing capability|Decision|
|---|---|---|
|Motorola 4.14.133 Q|Same SoC family, SharkL5Pro, T610 DVFS, SC2730, 1H10 source. Prior score 286/287 in its broader search; exact ROCO GPL source not established.|Behavior and interface reference only. Never a product kernel.|
|5.4.210 vendor|Verified Motorola overlay, UMS512, SharkL5Pro and PMIC nodes. Similar-era ION interfaces; vendor branches useful for audio, display and WCN study, not evidence of complete modules or current security.|Donor only.|
|5.15.119 and .178 vendor|Manufacturer tree contains 1H10 and UMS512-specific display, GPU, UART, SDIO, camera and audio descriptions. Absence of upstream board in sampled 5.15 ACK. Descriptions do not imply shipped driver code. No legacy ION assumption.|Primary vendor bridge reference, not baseline.|
|6.1 ACK|Maintained Android 14 line, clock source lead. No UMS512 board in sampled ARM64 SPRD tree; upstream board came later.|Compare older APIs.|
|6.6 ACK / 6.6.55 Yocto|AOSP base 1H10 and upstream eMMC/serial. Real Yocto port checked separately below; not an Android BSP.|Control donor for board porting; Android 15 alternative.|
|6.12 ACK|AOSP 16 and booted GKI. Real UMS512 1H10 base, public DDK module recipes on another board. 6.12.97 source sample distinct from booted kernel.|Selected initial port target, not a production compatibility or maintenance guarantee.|
|6.18 ACK|AOSP 17, UMS512 sources. Longer projected life but larger API jump and no reproduced K706 driver set.|Track as migration path; defer until virtual image and multimedia contracts pass.|
|Newer lines|Android 18 development reference surfaced; outside demonstrated baseline. Armbian fork 7.3 targets another board.|Read-only driver comparison only.|

Android ACK reference dates observed during research: android14-6.1 and android16-6.12 through 2029-07-01, android15-6.6 through 2028-07-01, android17-6.18 through 2030-07-01. Recheck before making a release choice. These dates do not patch the pinned GKI. Production must use a maintained patch level and qualified modules.

## Production audit · W-07

- Start from validated DT, never the board name alone. E-DT yields 241 distinct compatible tokens below the root. A small pin-checked sample finds 192 shared literals in four Motorola Q files, 80 in four 5.4 files, 61 in eighteen 5.15 files and 14 in nineteen selected ACK 6.12 files. **Not comparable percentages.** Coverage differs, excludes include expansion, and a string match is neither driver binding nor a test. Do not contradict or substitute this for the prior 286/287 wider inventory.
- ARM64, PSCI, GIC, architected timer and UART fallback are lowest risk. Check board clock parents, ADI, PMIC and regulator sequencing, pinctrl, watchdog, reset and DMA/IOMMU first. The ACK UART driver matches `sprd,sc9836-uart`; verify tty numbering. Reference SDHCI uses r11, not automatically stock r11p1. Regulator source for SC2731 is not SC2730 support.
- ACK contains `sprd_dpu` and `sprd_dsi`, but sampled matches are SharkL3-specific. Captured strings `sprd,display-processor` and `sprd,dsi-host` are different. Port DPU/DSI/PHY, panel and memory dependencies together. `sprd,mali-gondul` needs correct clocks, regulators, IOMMU and power domains. Generic audio PCM/MCDT is not VBC v4, AGDSP or the external DSP. Wi-Fi/BT involve separate firmware and interfaces, USB PHY and OTG routing need board-specific review. Video codecs, CSI, reverse path, modem services, suspend and security are independent release blockers.
- Use upstream-first, then separately qualified source modules. Check each module's GPL and firmware permissions, vendor hooks, KMI symbol allowlist, modversions, dependencies, VINTF level and SELinux. A 4.14 binary module is **not** a 6.x module. Distinguish a GKI virtual experiment from production requirements on a legacy board. Keep an isolated downstream patch series if required; do not claim GKI compliance without ABI and Android conformance tests.
- No product kernel or board DTB has been built. An additive review patch now introduces a K706 DTS and configuration fragment without overwriting the reference board. It was applied and reverse-checked in scratch. It intentionally disables storage and MCU UART on the unqualified product target. Register the target in the pinned Kbuild environment and resolve the reserve map, clocks and regulator bindings before considering integration.

## Ossuret investigation

Thugmek/ossuret-yocto is genuine, public and inspectable at the recorded commit. Recipe points to upstream stable 6.6.55 (`9b15f68c41270b636153f94443acb86033b6e818`); Makefile independently checked. Source includes a UMS512/SharkL5Pro machine DTS, SC2730 and clock work, DPU/DSI patch, backlight/touch, MUSB, audio routing and WCN recipes and an MCU daemon. Prior evidence describes third-party display, touch, USB, Wi-Fi, audio and MCU operation. The top README also contains staged plans. This is not a reproduction or proof of full support.

Their **8 GB** unit names **YJ070WS014-A0** and Goodix, unlike this RAM map and panel. Bluetooth, reverse camera, hardware codecs, full DVFS and Android HALs remain unqualified. Kernel recipe GPL-2.0-only, no blanket repository license; daemon, WCN, Wi-Fi and audio recipes marked CLOSED. Review individual patch copyrights and provenance; use public behavior as evidence, not permission to import proprietary components. Useful DSI, host USB and power leads, not the production base.

The newly confirmed Aidata ADT1061 DDK BUILD file gives concrete 6.12 candidates for VBC4, SC2730, SIPC, GPU power, Panfrost, WCN, DRM, DVFS and IOMMU. Its claims of display and storage apply to another panel/device. The project documents unverified audio, unavailable camera work and idle problems. Audit module-by-module. This supersedes the old blanket absence of any 6.12 lead, not the lack of a complete K706 BSP.


## Session 2 · evidence boundary

The ARM64 read-only preflight exercised 69 selected DT properties, including a regulator-to-eMMC link, GPU supply, DPU/IOMMU association and panel data. It accepted the original subset and rejected two in-memory changes: swapped UART aliases and a malformed panel record. The reduced DT inputs are never machine boot trees. Clang and LLD 22.1.3 produced a diagnostic object and executable, not Linux drivers.

`BSP/audit.py` found 58 typed provider edges across 30 visited nodes, including 49 clocks and four DMA references. Its secondary comparison found 239 of 655 stock module import names absent from the diagnostic kernel BTF name inventory. BTF names do not prove exportability, symbol versions, ABI compatibility or module signing. `CONFIG_ARCH_SPRD=y` was not resolved as requested in that virtual config. Do not reuse the virtual config as production evidence.

The Aidata directory was not present as a complete verifiable source checkout. Its pinned build declarations remain leads only. W-21 requires translation units, generated sources, bindings, permissions, firmware and a Kleaf build before driver availability can be concluded. See the [existing driver matrix](DRIVER_COMPATIBILITY_MATRIX.csv) for individual dispositions.
