# Customized QEMU for the K706 STOCK bench

This directory holds the **only** QEMU changes used by K706 NEXT: new source files under `src/` (mirroring the
QEMU tree) and a numbered patch series under `patches/`. Toolchains, the QEMU source tree, build products and
binaries stay under `Local/` and are never committed. The standard portable QEMU in `Local/qemu/` and the
Linux 6.12 bench that uses it are not touched; the customized binary is staged separately as
`Local/k706-qemu/bin/qemu-k706-system-aarch64.exe`.

## Pinned inputs

`toolchain.lock.json` records the QEMU release (11.1.4, SHA-256 and OpenPGP signer), the MSYS2 base archive
and the exact versions of every installed UCRT64 package. The signer key is fetched from keys.openpgp.org and
is not independently certified; the SHA-256 pin is the reproducibility anchor.

## Reproducible steps (Windows x86-64, no administrator rights, no global environment changes)

```powershell
py -3.11 -B Emulation/QEMU/k706qemu.py setup      # MSYS2 base + pinned UCRT64 packages in Local/msys64
py -3.11 -B Emulation/QEMU/k706qemu.py fetch      # QEMU tarball: SHA-256 + signature check
py -3.11 -B Emulation/QEMU/k706qemu.py prepare --fresh
py -3.11 -B Emulation/QEMU/k706qemu.py configure
py -3.11 -B Emulation/QEMU/k706qemu.py build
py -3.11 -B Emulation/QEMU/k706qemu.py test
py -3.11 -B Emulation/QEMU/k706qemu.py run-stock --seconds 90
```

`prepare` without `--fresh` re-applies only changed patches and copies only changed files, so `build` stays
incremental. QEMU refuses paths with spaces; the script passes Windows 8.3 short names to MSYS2.

## Contents

| Item | What it is | Fidelity |
|---|---|---|
| `src/hw/arm/k706.c` | `k706` machine: UMS512 addresses for GICv3, SPRD UARTs, SDHC r11p1 and DRAM; secure ROM/RAM, log UART and power GPIO for the authored EL3 monitor | Only modelled devices are mapped; every other address faults |
| `src/hw/char/sprd_uart.c` | SPRD UART after the original 4.14 `sprd_serial` driver | Behavioural FIFO, IRQ and baud model; no bit timing |
| `patches/0001-…` | Kconfig and meson integration | Build only |
| `patches/0002-…` | `sprd-sdhc-r11p1`, a vendor variant of QEMU's SDHCI after the original `sprd-sdhcr11` driver | v4 block count, 128-bit ADMA2 descriptors, vendor window at +0x200; DLL lock is behavioural |

## Licensing

QEMU is distributed under GPL-2.0 (some parts other compatible licences). The files in `src/` and the
patches are derived works intended for QEMU and are licensed **GPL-2.0-or-later** (SPDX headers in every
file). Any distributed binary must be accompanied by the corresponding source: the pinned tarball plus this
directory.

## Portability (Windows x86-64 today, Linux ARM64 / Raspberry Pi 4 later)

The sources use only QEMU APIs and contain no Windows-specific code. On Linux ARM64 the same patch series
applies to the same tarball; build with the distribution toolchain (`gcc`, `ninja`, `meson`, `glib2`,
`pixman`, `libfdt` development packages) and the same `configure` options. KVM on a Raspberry Pi 4
(Cortex-A72) is a separate question: the `k706` machine requires EL3 for its firmware and models
devices in userspace; KVM cannot run guest EL3, so a KVM variant would need PSCI from the host and the
devices as userspace models. Treat that as an untested future profile, not a property of this build.
