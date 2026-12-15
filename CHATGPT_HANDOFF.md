# ROCO K706 NEXT · first implementation handoff

**Session:** 2026-12-14/15 UTC · **source baseline:** `d3613e3c6873c867f299fa7ffb7ef4699668a41e` · **production status: blocked, no physical authorization**.

## Start here

The product is a modern Android OS for the original K706 with its physical QF05 unmodified. No physical connection, flashing, device testing or privileged host configuration occurred. This is a working engineering baseline, not a candidate installation. Documentation and command receipts distinguish CPU execution from simulated devices and static analysis.

Read README for reproducible invocations, PROJECT_STATUS.md, then the milestone ledger, risk register and architecture decisions. Start with a clean `git status`, run `python -B Tests\run.py` under CPython 3.11 x64 and stop if any archived input digest changes. The original directory layout is required for the firmware tests.

## What was actually present

Windows MyDocuments resolved to the Documents location containing Android Radio Virtualization. The initial recursive scan found 10,710 files and 1,761 directories with no reparse-point skips or read failures. Three siblings:

- ROCO_K706_Backup_V3: 5,373 files, including 47 root images, manifest, GPT, validation, kernel/config/runtime tree, hardware info, nested MCU archive and reference tools.
- ROCO_Test: 5,312 files with raw reference material and device-tree properties. Neither reference archive was edited.
- ROCO_K706_Development: 25 existing files, covering Android/Firmware_History (both OTA archives), Android/OTA_Analysis, Bootloader reports and Tools/AVB. No repository root or handoff in the project at discovery. All 25 files remain unchanged.

The old study was found later in a targeted Downloads search under analysis/analysis. This search returned the precise handoff path before a wider lookup timed out. The actual study was then inventoried directly. Its 229 files include the Italian handoff and reports 00–14, 421 evidence items, 58 drivers, 45 portability rows, 18 vendor groups, 31 questions and the MCU decompiler/listing/tables. Matrices preserve prior IDs; newly pinned results correct or qualify them. No additional data collection from the radio was needed. E-PRIOR retains the file hashes and cross-check.

## Integrity and no-touch boundary

47/47 matched both SHA-256 columns, GPT CRC and mirror checks succeeded; BOOT0 equals BOOT1 and both U-Boot copies match. One older checksum path is stale: the 2026 OTA under development has precisely the missing digest. Historical validation and boot reports were reused, not remediated. The preserved modem image still has the known descriptor/payload discrepancy. Userdata and RPMB were not acquired. No backup is a validated restore. All 10,710 pre-existing project files were rechecked for hash, size and mtime. No originals modified.

## Workstreams A–E

1. **A / VERIFIED limited M2 gate.** x86-64 Windows TCG → AArch64 virt/GICv3, two CPUs, 1024 MiB. QEMU portable was checksum checked and extracted locally; no installer. AOSP prebuilt GKI 6.12.38-android16-5 booted twice, guest PID 1 mounted BinderFS, created a device and observed protocol 8. Serial logs and per-run configs preserved. No kernel source compilation, live Android, network, screen or block device attached. Do not treat the pinned older GKI as a current security release.
2. **B / PARTIAL.** Real unmodified QF05 release code executed via Unicorn M0 profile. Reset, startup memory, alias controls and GPIO traces retained. 13,639 earlier opcode rows agreed. Base 0x08003800 strongly supported. Die, bootloader, exact map and IRQ behavior not proven. Passive PB6/7 experiment yielded candidate 0xc8 with ninth bit high. The ADC profile stopped at a data read 0x40012440, PC 0x08003fc2, after 3,349,534 code visits. No silent ACK. No functioning UART peer or M4 closure.
3. **C / VERIFIED extraction, PARTIAL compatibility.** Boot and recovery v2, DTs, ramdisks, installed product/vendor/system, socko and odmko, four transfers for each OTA. All 1,059,205 defined 2026 blocks agree. 210 APKs, 2,629 ELF paths, 17 modules, 62 scoped manifest declarations. Static link: MCU service defaults ttyS0 at 115200 but has platform overrides. Active Java code calls QFSerialUtils, not proven to use the separate mcuserialport library. 8N1 remains a profile to verify. See static protocol documentation.
4. **D / PARTIAL.** Compared 4.14.133 donor, 5.4/5.15 manufacturer sources, 6.1/6.6/6.12/6.18 ACK candidates and newer source leads. Real Yocto Linux 6.6.55 recipe for a different 8 GB panel configuration, not an Android BSP. Aidata 6.12 DDK donor merits review. First production candidate ACK 6.12, no product kernel or image built. Captured panel native 720 by 1280; logical UI landscape 1280 by 720. No hardware proof.
5. **E / IMPLEMENTED components.** Preserved and tested a Java channel, Python reference codec, five static factory fixtures, diagnostic decoder and HTTP loopback bench. Two identical 4,736-byte DEX builds. 25/25 host regressions, including a real bounded MCU reset through the HTTP API. Behavioral radio/audio and memory link are separate from emulated firmware. No real source routing, RDS, I²C slave, camera picture or Android integration. A separate file-only disk has synthetic GPT identifiers, exact names/geometry and no original payload. Two QCOW2 generations verified.

## Host and decisions

Windows 11 Enterprise, Core i7-1355U, roughly 32 GiB physical / 5.2 GiB initially available, dropping near 1 GiB. RTX A500 Laptop plus Intel UHD; no GPU acceleration assumption. Approx. 227.6 GiB free initially; about 194 GiB at review, not all change attributable to this work. Hypervisor present; Hyper-V query denied. Only stopped Docker WSL2 distribution, local Docker pipe unavailable. NVIDIA telemetry permission denied. Do not elevate. No full AOSP sync here. Use another authorized Linux x86-64 builder with 64+ GB RAM and 400+ GB free. Android 16 standard AOSP preferred over 15 and 17 initially; preserve an AAOS interface option. Pi 4 hybrid, preferably 8 GB with SSD and cooling, KVM where verified. No hardware purchased or needed for this phase.

## Resume order and blockers

1. W-11: distinguish ADC calibration return from sampled input, add measured fixtures, interrupt delivery, timers and USART1 without application patches. Run the negative profile alongside every extension. W-12 waits for real bidirectional evidence.
2. W-07/14/17 in parallel: audit clock, PMIC, serial and SDHCI against the runtime DT and newer donor files. Prepare board-specific binding checks and source/KMI closure. Resolve reverse video, graphics, audio, suspend and licensing before any compatibility claim.
3. W-09/10: obtain build capacity and matching virtual device modules, separate console from MCU stream, then boot AOSP 16 with logging, display and isolated networking. No guest is connected to a physical device.
4. W-13/15: validate peripheral state and error handling against emulator traces. Add integrated guest controls, timing and long-run tests only when peers exist. W-19/20: require a manufacturer-supported installation route and independently validated restoration before future deployment review. This grants no physical permission.

## Commands, files, and provenance

The working recipes are in README.md and the exact Windows process invocations, session outputs, timeouts, versions, pinned fetch digests and file ledger are inside the private Local/Session.zip. Inspect `receipts/commands.json`, `receipts/jobs.json`, `receipts/fetches.json`, the PowerShell probes under `discovery/`, `receipts/files.json`, and per-test evidence. The VM receipt includes the precise guest args and transient initrd name; recreate by running the script. Python-based inventory and analysis were also performed in memory. No remote publication. Core outputs, manifests, tests and external URL pins are reviewable in Git; no imported archives, identity values or private disassembly were committed.

### New authored files relative to the development root

- `.gitignore`
- `Automotive/Android.bp`
- `Automotive/QF05.json`
- `Automotive/QfChannel.java`
- `Automotive/qf.py`
- `BSP/contract.py`
- `BSP/source-lock.json`
- `CHANGELOG.md`
- `CHATGPT_HANDOFF.md`
- `Documentation/ANDROID_SELECTION.md`
- `Documentation/ARCHITECTURE.md`
- `Documentation/DRIVER_COMPATIBILITY_MATRIX.csv`
- `Documentation/EMULATION_FIDELITY_MATRIX.md`
- `Documentation/EVIDENCE_REGISTER.csv`
- `Documentation/FIRMWARE_INVENTORY.md`
- `Documentation/HAL_COMPATIBILITY_MATRIX.csv`
- `Documentation/HARDWARE_INVENTORY.md`
- `Documentation/KERNEL_SELECTION.md`
- `Documentation/KNOWN_ISSUES.md`
- `Documentation/MCU_EMULATION_STATUS.md`
- `Documentation/MCU_PROTOCOL_SPECIFICATION.md`
- `Documentation/MILESTONES.md`
- `Documentation/REQUIREMENTS.md`
- `Documentation/REQUIREMENTS_MATRIX.csv`
- `Documentation/RISK_REGISTER.md`
- `Documentation/SOURCE_REFERENCES.md`
- `Documentation/TARGET_COMPATIBILITY_MATRIX.md`
- `Documentation/TASK_MATRIX.csv`
- `Documentation/TEST_PLAN.md`
- `Documentation/TEST_RESULTS.md`
- `Emulation/arm64.py`
- `Emulation/storage.py`
- `MCU/qf05.py`
- `PROJECT_STATUS.md`
- `README.md`
- `Scripts/android.py`
- `Scripts/firmware.py`
- `Scripts/inventory.py`
- `Scripts/link.py`
- `Scripts/prepare.py`
- `Scripts/reconcile.py`
- `Scripts/requirements.lock`
- `Scripts/verify.py`
- `Testbench/index.html`
- `Testbench/lab.py`
- `Tests/CrossCheck.java`
- `Tests/run.py`

### Private generated top-level artifacts

- `Local/Image`
- `Local/geometry.qcow2`
- `Local/work.qcow2`
- `Local/Firmware.zip`
- `Local/Inventory.zip`
- `Local/Session.zip`

Private tool packages are under Local/py and Local/qemu. Local/tmp is scratch only. Git metadata is local. The complete retained per-file list, apart from Git internals and the self-referential log hash, is in the private ledger. No files from the pre-existing root or prior analysis were edited. A temporary preparation script authored during setup was removed after PowerShell policy refused it; the Python staging script is the supported method. Revisions during this session are to the newly authored files only.

### Traceability

M0 and the narrow M2 gate are verified. M1/M4/M5/M7 partial. M3/M8/M9 blocked; M6 not tested. See PROJECT_STATUS.md and Documentation/REQUIREMENTS_MATRIX.csv for the 47 requirement summary, Documentation/TASK_MATRIX.csv for dependencies and acceptance, Documentation/TEST_RESULTS.md for run records and limits, and Documentation/KNOWN_ISSUES.md for deviations. No code in this project authorizes hardware action.
