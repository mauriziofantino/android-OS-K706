# Change log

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
