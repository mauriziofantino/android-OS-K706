# Risks, recovery and inherited questions

**Stop conditions:** uncertain boot acceptance or restore, modem descriptor mismatch, unknown power/thermal state, unvalidated reverse image or audio mute, unavailable source/license, memory overlap or private artifact leakage. Each blocks the affected milestone. No release exception inferred.

## Recovery readiness · W-19/W-20

**31 December 2026 · P3/R01, Windows TCG.** The owner rules out recovery trials on the radio. No manufacturer
recovery route is established. Physical validation is suspended and W-19/W-20 remain blocked. The virtual host
rebuilt the acquired eMMC ranges into a fresh image and completed seven interrupted-copy repairs; this proves
only that the host can supply those bytes while the guest is off. `userdata`, real RPMB and hardware state
are not part of the reconstruction. U-Boot, the primary GPT, DTBO and audio DSP damage each kept recovery from
starting. Even intact recovery restarted in the passive test. Original Android also wrote to the filesystem
on `prodnv` in intact and damaged VM children, so keep a strict pre-boot reference and measure live changes
separately. Do not treat every change as lost calibration, or waive byte mismatches. See the [P3/R01
observations](BOOT_CHAIN_AUDIT.md). No automatic repair, verified hardware restore or safe installation follows.

**31 December 2026 · R01b, first-boot overwrite risk.** The normal guest writes to `prodnv`, even without a
repair. Do not normalise timestamps in a reference image. Keep the acquisition and the offline restored state
immutable and use a separate disposable child for each boot. A **matched executable and file operation** in
that VM showed the sensor HAL opening both MMC3630 files with truncation before rewriting them. One synthetic
bit in a disposable copy of the 144-byte calibration file did not survive, with or without a debugger.
Four passive recovery starts had no p1 writes up to reset; no installer ran. This is **not** evidence
of corruption on the radio or proof of the values that a physical sensor should have. Identical final hashes
in an unperturbed run cannot establish preservation of other values, nor atomicity. Keep this risk open;
no automatic repair, disabling of checks, physical calibration change or flash is authorised. Test interrupted
writes only in isolated virtual descendants. See [R01b in the audit](BOOT_CHAIN_AUDIT.md).

**31 December 2026 · P3/R01c, original recovery on the Windows VM.** Entering recovery does not request
restoration. The held key selects the vendor USB search path; the empty boot message skips it. Both intact
paths reached NO_COMMAND with no package and selected a normal reboot after finalisation. No permanent menu
or unattended fallback was demonstrated. Even a genuine guest-initiated reset is **not** evidence of a crash,
watchdog timeout fault or successful repair. Do not mask resets, force a menu or infer what a real installer
would write. The VM has no USB update medium in this test. A key held low by the model could select the same
path on a subsequent power-up; a repeating boot was not verified. No physical recovery trial is authorised.
See [P3/R01c](BOOT_CHAIN_AUDIT.md).

**31 December 2026 · P3.1, virtual USB only.** The original recovery can now see a real QEMU USB mass
storage device in the optional model. Missing media and an accessible unformatted disk **both** lead to
NO_COMMAND and reset. Do not diagnose a controller fault from the reboot alone. The medium is immutable,
zero-reading, has no partition and cannot carry an installer. A probe of a blank disk does not qualify
filesystem mounting, power interruption, flash layout, package acceptance, rollback, preservation during
an installation, or the electrical interface on the vehicle. The simulated USB host is not a physical
recovery method. W-19 and W-20 stay open. Partition discovery and an empty filesystem are assessed
separately on synthetic media only. See [P3.1 and P3.2](BOOT_CHAIN_AUDIT.md).

**31 December 2026 · P3.2, empty synthetic FAT32.** The original recovery does not request a read-only
mount. A write-protected virtual stick can enumerate in time yet fail at open (`-EROFS` observed in the
vendor kernel), even with a correct partition table. Use a disposable USB overlay over an immutable seed,
not a writable backup. A clean final comparison alone misses the two transient BPB state writes. Record
and replay the operations, and distinguish a dirty final volume. Do not generalise FAT case behaviour:
the original `iocharset=utf8` option generates a warning. No alternative spellings were tested.

The earlier optional MUSB implementation did not acknowledge the global DMA pause, making discovery
sometimes miss the original search window on TCG. The handshake now gates bulk work, not timeouts or
userspace. The virtual model has no calibrated electrical behaviour, multi-device concurrency or power-loss
qualification. An empty mount, a normal reboot and no changes in the checked ranges say nothing about an
actual update's writes, recovery from a failed installation, or whether the owner's unit could recover.
W-19 and W-20 remain open. Do not introduce an archive, issue an install/wipe request or test a physical
unit on the strength of [this experiment](BOOT_CHAIN_AUDIT.md).

**31 December 2026 · P3.3, same-build virtual OTA.** A successful whole-file signature verification
on the host is not evidence that the original recovery accepted or installed anything. All 16 direct
prefixes and all 1,059,205 defined blocks already match the reference, and an old success report is
present in cache. Require a *new* guest report, per-sector writes reconciled at two levels, payload
comparison after closure and an independent cold boot. Protect the write logs like the source dumps.
A normal virtual reinstall does not establish a downgrade route, rollback, power-loss survival or
preservation of real user data. The owner unit is excluded, as are V3 modifications and real USB.
The guest may report an error after writing all boot and system targets: a blank p46 reproduced this
in trial01. A raw disk with matching bytes is not a safe rollback point. QF also writes an outcome marker
in `great` *outside* the package's direct list. Assess it independently from `prodnv` and verify the
existing vehicle configuration. A generated F2FS without user data does not qualify the original volume.
Physical W-19/W-20 remain blocked. See [P3.3](BOOT_CHAIN_AUDIT.md) for the measured scope.

Protect both GPTs and all original images, BOOT0/1, SPL, U-Boot, secure monitor, TrustOS, TEE config, calibration, MCU and device-specific data. Current V3 is not a verified restore and lacks userdata and RPMB. Existing analysis describes raw arm64 boot header v2, DT and recovery overlay, DHTB boot containers, stock OTA and AVB. U-Boot strings referencing Fastboot, download and unlocking establish neither physical access nor a supported install. Only evaluate manufacturer-supported releases, signing and documented owner processes. No bootloader alteration, bypass, partition change, physical connection or recovery trial.

Future independent gates: (1) obtain authoritative compatibility, authorization and licensed recovery materials; (2) validate supported format, partition fit, rollback behavior, per-unit dependencies and unmodified reference hashes offline; (3) separately authorize and demonstrate a traceable restoration on an appropriate non-production equivalent; (4) verify power loss, rollback checkpoints and preservation of per-unit state under approved conditions; (5) independent product review and separate explicit owner authorization. No approved loader, eMMC recovery route or hard-brick recovery has been established. Do not infer that downgrade support extends to unsigned software.

## Risk register

|ID|Risk / impact|Mitigation and gate|
|---|---|---|
|K-01|Critical: unrecoverable unit|W-19 and W-20 remain blocked. No deployment instructions or target connector.|
|K-02|Critical: reverse video unavailable or late|W-17 requires valid frame, fallback state and timing under all boot cases.|
|K-03|Critical: power, thermal or speaker transients|W-13/17: board-specific characterization, default mute, wake and temperature limits.|
|K-04|High: unknown modem payload or calibration|Preserve original only; seek supplier resolution, never normalize backup.|
|K-05|High: GKI and vendor ABI incompatibility|W-07/08: use matched module source, symbol/namespace and policy tests.|
|K-06|High: unknown silicon, timing and power transitions|IRQ UART passed under modeled conditions. Preserve negative controls, independently check peripheral timing and confirm the actual variant before relying on hardware behavior.|
|K-07|High: overcommit local memory or SSD|No AOSP sync or large VM; provision authorized separate Linux build capacity.|
|K-08|High: accidental proprietary content publication|Review staged paths and all outgoing history. Only approved source and sanitized documentation go to the designated project repository. Exclude all raw inputs, local evidence, binaries, personal data and credentials.|
|K-09|High: version and distribution risk|Reference pins are not patches. Requalify maintained GKI and stable emulator before product work.|

## UNK crosswalk

The earlier study lists 31 questions. Its original text and resolution proposals remain in its data index. New evidence changes only the portion named below; no live evidence was recollected.

|ID|Area|Question from prior audit|Current disposition|
|---|---|---|---|
|UNK-001|Source availability|Can the GPL source of the stock kernel (4.14.133, SDK SP7862_PUBLIC_20230601 target uis7862s_1h10) and of the socko/odmko modules be obtained from ROCO, Ossuret, QF or Unisoc?|BLOCKED: needs independent evidence.|
|UNK-002|Source availability|How far does the stock Image differ from the closest public tree (Motorola Q-10-release-qoh, 4.14.133)? 54/54 embedded paths and 286/287 sprd compatible strings match, but patch level, config and the one missing string are unexplained.|TODO: retain original question and evidence requirements.|
|UNK-003|Artifacts not analysed|Content of the odmko partition and of the l_modem, l_ldsp, l_gdsp, l_agdsp, pm_sys images (named in the AVB chain but not part of the analysed OTA).|PARTIAL: raw modem, DSP, PM and odmko now present; no odmko modules found. Firmware semantics remain open.|
|UNK-004|Boot chain|Exact GPT of the unit (partition names, sizes, order) and which of them are unit-specific (qfdata, qfdata2, prodnv, persist, l_fixnv*, l_runtimenv*).|PARTIAL: GPT geometry and names verified. Individual personalization and recoverability are separate.|
|UNK-005|Boot chain|Bootloader lock state of the K706 (U-Boot has a persistent lock flag and token unlock): one unit is reported 'Locked, AVB green', Ossuret reports self-signed boots passing on a locked unit.|PARTIAL: captured DT says locked and green; actual acceptance and supported owner options remain unknown.|
|UNK-006|Boot chain|Does the stock U-Boot enforce AVB with the AOSP test key on the K706 (rollback index, RPMB), and does it accept a boot.img signed by the same public test key?|PARTIAL: historical AVB results available, including modem mismatch; enforcement not demonstrated.|
|UNK-007|Hardware identity|Real RAM size: the DT declares 2 GiB at 0x80000000, third parties report 4 GB (LEGAL.md says 'MemPlus' is faked by U-Boot) and 6 GB (5.9 GiB MemTotal).|PARTIAL: runtime DT describes nearly 6 GiB. Base 2 GiB template is unsuitable; usable memory not measured.|
|UNK-008|SoC identity|Is UIS7862S the same die as T610/T618 (UMS512)? The DT supports both speed bins; a third-party document says the eFuse of one unit reports T610.|PARTIAL: runtime labels T610 and UMS512-AC, no proof of exact die equivalence.|
|UNK-009|Display|Which panel is actually fitted and what are the effective timings? DT tables say 720x1280 4-lane; a unit reports 768x1024 at 160 dpi with hwrotation=270; QF documents mention 1024x600, 1280x720, up to 1920x720.|PARTIAL: selected HX8279 portrait mode and timing now identified; actual scanout and transform need testing.|
|UNK-010|Display|Which of the nine touch controllers on i2c@70600000 is actually fitted (Goodix, FocalTech, Synaptics, Himax, Jadard, Atmel, Sitronix, AXS15205; socko also holds ssd20xx and synaptics td4310)?|BLOCKED: many candidate touch controllers. Do not copy Yocto Goodix selection.|
|UNK-011|GPU|Are the sources of the stock Mali kbase r21p0-01rel0 (UK 11.17) obtainable? No public 4.14.133 tree contains kbase; public r27p0 (4.14.193) and r34p0 (5.4) are different releases.|BLOCKED: needs independent evidence.|
|UNK-012|GPU|carOS says the r27p0 kernel module is needed so Vulkan matches an r27p0 user-space driver, but the userspace DDK in the analysed factory firmware reports r21p0-01rel0. Is the userspace replaced, or does the r27p0 module accept the r21p0 blob?|PARTIAL: carOS publishes r27p0 kernel-side work; reconcile exact userspace before choosing any matched pair.|
|UNK-013|GPU / Android|Is there any working Android integration of Panfrost on UMS512 (gralloc, hwcomposer, Vulkan loader) ? Mesa documentation does not describe one; RG Rotate and Ossuret run Panfrost without Android.|BLOCKED: needs independent evidence.|
|UNK-014|Audio|Which driver actually drives the I2S link to the BU32107? The DT node sprd,i2s (with i2s-null-codec) is not bound by any stock driver, while the HAL reads persist.sys.qf.arm.use.i2s and the audio path is reported as VBC IIS2 -> vbc_iism0 -> BU32107.|BLOCKED: AGDSP, VBC, analog routing and board interconnect need proof.|
|UNK-015|Audio / DSP|Redistribution and licence terms of the DSP and modem firmware (l_agdsp, dsp_vbc, audio_structure, wcnmodem.bin, wifi_2355b001, vdsp_firmware.bin) and of Unisoc files under LicenseRef-Unisoc-General-1.0.|TODO: retain original question and evidence requirements.|
|UNK-016|Connectivity|Which SC2355/Marlin variant and firmware set does the unit really use, and does the community driver (uwe5622-style, compiled against 6.6.55) support that variant? Bluetooth is a separate GOC daemon on /dev/goc_serial.|TODO: retain original question and evidence requirements.|
|UNK-017|Connectivity|Use of ttyS2 (ueventd owner 'system') and of /dev/ttyS3, /dev/ttyS4 named by libgnssmgt: the DT declares only three UARTs (ttyS0 MCU, ttyS1 console, ttyS2).|TODO: retain original question and evidence requirements.|
|UNK-018|USB|Which USB role and port serves CarPlay/Android Auto (Zlink, z-usbmuxd in system/bin) and the 'carplay' I2C device at 0x08; is host mode via the SC2730/Type-C path or an external hub?|TODO: retain original question and evidence requirements.|
|UNK-019|MCU / power|Extra MCU-to-SoC lines (reset, wake, ACC sense, standby) and the exact suspend/resume handshake; the only DT evidence is a gpio-keys power key with wakeup-source in the DTBO.|BLOCKED: no authorized real wake or wire observability. Compare with future isolated HIL.|
|UNK-020|MCU|MCU firmware version in the field (V02.11 vs V02.13/V02.14) and the real silicon vendor (STM32F0-class vs Geehy).|PARTIAL: supplied QF05 V02.13 verified. Installed firmware, family and settings not directly proven.|
|UNK-021|Camera|Wiring of the reverse camera and AVM: TP2815/TP9950 I2C addresses, MIPI/CSI lanes (the csi-phy nodes are disabled in the base DT), and whether back_det or MCU message 0x28 (or both) triggers the reverse view.|BLOCKED: reverse video safety gate. No loss-of-video substitute.|
|UNK-022|Power / DVFS|How to drive the SoC hardware DVFS (cpufreq-data-v1, sprd,hwdvfs-* blocks, multi-version OPP selected by eFuse, devfreq DMC) on a modern kernel; Ossuret reports its CPU DVFS port disabled, RG Rotate reports cpufreq ported from 4.14.|PARTIAL: ADT1061 DDK targets identified; do not copy frequency/voltage tables.|
|UNK-023|Secure world|Which services depend on Trusty (keymaster 4.0, gatekeeper, RPMB rollback storage) and whether a kernel without Unisoc's Trusty glue can keep Android storage encryption and verified boot working.|TODO: retain original question and evidence requirements.|
|UNK-024|Android compatibility|Does Android 16 still support a level-4 (Android 10) vendor? The FCM documentation says 'seven total' but the compatibility_matrix.4.xml disappears from android15/16-release.|BLOCKED: do not assume FCM4 or Android 10 proprietary stack loads under AOSP 16.|
|UNK-025|Android compatibility|Has anyone run a vendor Android 10 (ION, kbase r21p0, VBC/AGDSP, WCN) on a kernel newer than 4.14 for UMS512? No evidence was found.|BLOCKED: needs independent evidence.|
|UNK-026|Kernel config|SELinux state: the boot.img cmdline has androidboot.selinux=disabled while another unit's notes report Permissive at runtime.|PARTIAL: competing SELinux declarations and owner report. Do not propagate weak settings.|
|UNK-027|External sources|Content of the 4PDA thread 1065343 and of the XDA carOS thread (HTTP 403 / not reachable).|TODO: retain original question and evidence requirements.|
|UNK-028|Modern ports|Residual gaps after the mainline presence survey (torvalds/linux tags v4.14..v6.18 + v7.3): (a) entries derived from a first-release probe assume no later removal; (b) drivers/watchdog/sc27xx_wdt.c and drivers/bluetooth/btsprd* were not probed (API rate limit); (c) file presence is not UMS512 support: DMA and UART match through fallback compatibles, sprd-efuse knows only ums312, sprd-iommu uses sprd,iommu-v1 (K706 DT: iommuvaul5p), the mailbox has no UMS512 compatible; (d) nothing was compiled or booted here.|PARTIAL: new 6.12 and 7.3 donor leads; no K706 compatibility proof.|
|UNK-029|Hardware verification|No third-party project has booted a modern kernel on a K706 with the stock Android vendor; Ossuret (6.6.55, Yocto) targets an UIS7862S head unit of another vendor, RG Rotate a handheld, VXTux a tablet (compile-verified only).|BLOCKED: needs independent evidence.|
|UNK-030|Kernel config|Real DDR/memory carveout usage at runtime (ION heaps, framebuffer, writeback, logo buffers) versus the DT: CMA is disabled and swiotlb=1.|TODO: retain original question and evidence requirements.|
|UNK-031|SoC identity|Value of the bootloader-supplied chip id (androidboot.auto.chipid: UMS512-AB vs UMS512-AC) on the K706 and what the kernel does with it; the DPU-DVFS init compares it with the literal UMS512-AB, and one third-party unit reports UMS512-AC.|VERIFIED: runtime bootloader property reports UMS512-AC. No wider chip identity conclusion.|
|UNK-032|Graphics fallback (W-33)|Will a software EGL/GLES work with the original UNISOC/Arm gralloc? Answered for 64-bit: (a) the official Android 10 SwiftShader 4.1.0.5 is built with gralloc1 and uses LOCK/UNLOCK of the original module (E-S3-SWS-GRALLOC1); (e) every import resolves in the original sphal namespace (E-S3-SWS-ABI); at run time gralloc CPU round trips, EGLImage on Mali-gralloc buffers and window surfaces pass (E-S3-GFXTEST-SWS) and SurfaceFlinger renders with SwiftShader (E-S3-SF-SWS). Remaining: 32-bit GL clients (no official 32-bit build, alias to Mali, W-35); (b) MATERIALISED: the SurfaceFlinger client target (usage 0x1a00, no CPU bits) is allocated AFBC by the build-constant gralloc capabilities and filled linearly by SwiftShader, so the HWC commits an XFBC layer and nothing is drawn (E-S3-AFBC-POLICY, E-S3-AFBC-FBTARGET); no configuration switch exists (E-S3-AFBC-PROPS); (c) YUV/LOCK_FLEX not exercised; (d) presentation through the HWC/DPU with a live layer not yet observed (S11).|PARTIAL: 64-bit path verified statically and in memory; presentation blocked by (b) pending the user's decision on the options in GRAPHICS_PROFILES.md Phase 5 (W-37); 32-bit open (W-35).|
|UNK-033|Missing audio model (W-36)|Original code paths that need audio fail without it: the original bootanimation crashes in `audioplay::playClip` when the OpenSL ES player cannot realize (E-S3-BOOTANIM-AUDIO); system services waiting for `media.audio_policy` may slow or block boot completion and the QF audio/radio services (S9, S12).|OPEN: graphics runs use `ext4-silent`; a minimal audio path (W-36) is needed before S9/S12 claims.|
|UNK-034|Original init (STOCK reference, physical unit)|Can the init property-service deadlock (E-S3-INIT-DEADLOCK) also hang the physical K706 at boot, for example when hardware faults make vendor services restart in loops? The design flaw is in the original /system/bin/init; on the device the main thread is normally fast enough. The production NEXT image uses its own init and must not inherit this backport.|OPEN: reproduced only under emulation; no physical test (forbidden). Relevant for any STOCK-based comparison and for diagnosing field hangs. Update 18 Dec: in the A10_EMU bench (quiet-services) the deadlock returned through a different trigger, the `class_restart hal` wave after a hwservicemanager death (E-A10-CLASSRESTART): any burst of service restarts can reach it.|
|UNK-035|A10_EMU configuration (bench)|Can results of the adapted Android 10 (gralloc-linear, quiet-services) be mistaken for STOCK, or hide a defect the adaptations mask? Mitigation: separate configuration, receipt prefix, run overlay, state classification from the layer stamps, receipt test that no stock/ receipt carries adaptations, documented change list (Documentation/A10_EMU.md). Residual: buffers are linear where the device uses AFBC; keymaster, RPMB proxies, TEE supplicant, vibrator HAL and modem notifier absent (as in every STOCK run)|MITIGATED: classification enforced by the runner and tests; fidelity limits listed|
