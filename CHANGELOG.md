# Change log

## 0.3.1 · 2026-12-15 UTC · checkpoint

- Project-local MSYS2 UCRT64 toolchain (`Emulation/QEMU/k706qemu.py setup`), pinned QEMU 11.1.4 source with SHA-256 and signature check, incremental patch/source preparation proven by reverse checks.
- New QEMU sources and patches: `k706` machine with UMS512 addresses, SPRD UART model, UNISOC SDHC r11p1 variant of SDHCI, configure fix for paths with spaces. **Written, not yet compiled**: configure still lacks offline Python build dependencies.
- `Emulation/emmc.py`: verified virtual eMMC from working copies of the original partitions and GPT, synthetic userdata, per-run overlays.
- VSM v2: platform parameter block; fixed inverted power-off/reset GPIO pins before first use. `Emulation/stock.py --profile k706` added (not yet executed).
- Tests: 64-test lab suite and 24-test public profile.

## 0.3 · 2026-12-15 UTC

- STOCK baseline (Strategy A): executed the **unmodified** original Linux 4.14.133 Image and ramdisk on QEMU `virt` up to original Android 10 first-stage init. The kernel log is read from guest RAM because the stock kernel has no PL011 driver.
- Added `Kernel/kallsyms.py` (ARM64 Image header, compressed kallsyms with 8/256-byte alignment and u32/u64 markers, printk ring with vendor header detection) and `Kernel/fdt.py` (dependency-free DTB reader/writer).
- Added the authored EL3 monitor `Emulation/k706_vsm.S`: PSCI 1.0 subset over SMC, SMP mailboxes, logging of every SMC and `SMC_UNK` for UNISOC SiP and other unmodelled services. It is not the original UNISOC secure monitor.
- Added `Emulation/stock.py` with the `vsm` profile, the `no-monitor` negative control, deterministic `-icount` runs, a two-run determinism check and evidence-based stage and failure classification.
- Corrected the reading of the interrupted probes: the stall was a panic deadlock after an UNDEFINED SMC, not idle. Recorded a bench error in which the DT was dumped in a different QEMU firmware/ACPI mode.
- Tests: 60-test lab suite (50 existing and 10 new) and 22-test public profile. Added the MS STOCK milestone with checkpoints S0–S13, of which S0–S2 are verified.

## 0.2 · 2026-12-15 UTC

- Continued the existing local work without reinitializing the Git history. Added an Italian [entry guide](README.md), [roadmap](ROADMAP.md) and [logbook](LOGBOOK.md), preserving the prior evidence IDs.
- Added actual unmodified QF05 interrupt-driven UART exchanges under an F0-compatible model, ADC/DMA fixtures, deterministic reset, negative controls and matched ACK experiments.
- Exercised the stock firmware through a second virtual PL011 from an ARM64 Linux diagnostic and, separately, through the common Java link on a host JVM. No Android userspace or hardware claim.
- Added a board-specific ARM64 preflight, additive DTS/config review patch, donor audit, module-name comparison and offline Cuttlefish input checks. No production driver build.
- Added distinct behavioral, binary and read-only replay modes with browser tests. The 50-test lab suite includes the 17-test standard-library profile for a clean checkout.

## 0.1 · 2026-12-14/15 UTC

- First local baseline, no prior Git root. Reconciled legacy evidence, raw hashes, firmware archives and the earlier moved-OTA reference. Created private provenance and execution logs. No original assets edited.
- Added direct AArch64 GKI boot and Binder tests, synthetic GPT and QCOW2 overlays. No original Linux 4.x kernel boot required.
- Added an unmodified QF05 application harness, strict fault boundaries, scatter reference and progressively synthetic models. Reconciled the complete resolved disassembly listing. Added independent QF codec, byte FIFO, JVM and DEX checks.
- Added offline LP, boot and OTA reconstruction and ext4/Android catalog. Corrected program-header inspection for ELF objects without readable section names.
- Added production-source lock, board contract extraction, mobile and driver matrices, ten ADRs, three target profiles, evidence register and requirements traceability.
- Added functional loopback HTTP panel and host regressions. No integrated Android framework or physical driver claim.
