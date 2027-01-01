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
incremental; `configure` keeps the build directory (and its objects) unless `--fresh` is given.

**Paths with spaces (this project lives below one):** QEMU's configure refuses them and meson resolves the
source and build directories to their long forms. The script passes Windows 8.3 short names to MSYS2; patch
0000 keeps the venv interpreter and meson in 8.3 mixed form; TCG plugins are disabled because their import
library is made by `dlltool`; `windres` runs through `tools/k706-windres.py`, which rewrites spaced path
arguments to 8.3 form (binutils starts the preprocessor through `cmd.exe` unquoted); patch 0003 lets meson's
`qemu-bundle` step fall back to hard links/copies when symlinks need a privilege. No Windows setting
(Developer Mode, policies, environment) is changed.

**Rebuild cost:** a change to a Kconfig symbol regenerates `config-devices.h` and recompiles nearly the whole
tree (~30 min on the lab PC); a source change rebuilds one file and relinks (~30–60 s).

## Contents

| Item | What it is | Fidelity |
|---|---|---|
| `src/hw/arm/k706.c` | `k706` machine: UMS512 addresses for GICv3, SPRD UARTs, SDHC r11p1, AON counters, PMU APB, MM AHB and AP AHB global registers, AON PWM, DPU and DSI and DRAM; secure ROM/RAM, log UART and power GPIO for the authored EL3 monitor (PL061 pins pulled down, pin 0 power-off, pin 1 reset); with `-machine k706,touch-bridge=on` a **testbench** input UART at `0x70f00000`, GIC SPI 9 (both unused by the original device tree) | Only modelled devices are mapped; every other address faults. Power and reset reach QEMU only when the EL3 firmware drives a pin high (PSCI SYSTEM_OFF / SYSTEM_RESET); the original platform does this through the PMIC. The input UART exists only for the interactive demo (K706 NEXT W-46); the K706 reads its touchscreen through an I2C controller that has no model |
| `src/hw/char/sprd_uart.c` | SPRD UART after the original 4.14 `sprd_serial` driver; property `input-bridge` (default off) turns the pointer and keyboard of the QEMU window into 8-byte packets on its receive side, for the guest daemon `Emulation/guest/k706_touchd.c` | Behavioural FIFO, IRQ and baud model; 1–4 byte accesses; LSR `TX_OVER` always set (TX drains at once); no bit timing. Input bridge: absolute console coordinates 0–32767, a packet per button change and per movement while the left button is held, right button = KEY_BACK, keys as Linux codes; packets wait in a 1 KiB buffer while the FIFO is full (movement dropped first, buttons kept); its state is a migration subsection |
| `src/hw/timer/sprd_systimer.c` | AON `syst` (1 kHz, 32-bit) and `sysfrt` (32768 Hz, 64-bit) counters read by `sprd_systimer_init` | Only the offsets the original kernel reads; QEMU virtual clock |
| `src/hw/display/sprd_dpu.c` | UNISOC DPU r4p0 at `0x20300000` (8 KiB window: DPU, DPU MMU at +0x800, GSP r8p0 at +0x1000), GIC SPI 27 (GSP 26) | RUN/STOP/REG_UPDATE, interrupt registers, frame timer from the programmed timing and the `dpi-clock-hz` property (76.8 MHz, the original panel's pixel clock), scan-out through the MMU page table to a graphic console; 8-byte accesses (merged STP stores of the original driver) split into two 32-bit register accesses; `boot-running` property: leave reset running, as the original U-Boot hands the display over (set by `stock.py --display dpu`); GSP, write-back, version and LUT read-back logged and never answered. Viewing aids without effect on the guest (default off): `console-rotation` (0/90/180/270, counter-clockwise; 90 shows the 720x1280 panel as the 1280x720 landscape picture of `persist.sys.qf.sf.hwrotation=90`) and `lazy-redraw` (recompose only after a latched register update, at least every 15 refreshes) |
| `src/hw/display/sprd_dsi.c` | MIPI DSI host r3p1 and D-PHY window at `0x20400000`, GIC SPI 30/31 | Storage and first-access logging only (8-byte accesses split as for the DPU); interrupts never raised (the original kernel does not program DSI on the first enable) |
| `src/hw/misc/sprd_glb.c` | UNISOC global register block (`sprd-glb`): PMU APB `0x327e0000` with the MM power-domain rule, MM AHB `0x62200000` | 32-bit storage with SET (+0x1000) and CLR (+0x2000) aliases; a power-domain state field follows its force-shutdown bit; first access to any other register is logged (`LOG_UNIMP`, `mmio.log`); the register file is migrated |
| `src/hw/misc/sprd_adi.c` | ADI controller at `0x32100000` with the SC2730 PMIC: watchdog and reboot mode, polled eFuse, write protection, crystal straps, model number (`pmic-reset=on` or `chain=on`) | Other PMIC registers are storage; no regulators, ADC, RTC or fuel gauge |
| `src/hw/misc/sprd_i2c.c` | I2C0 and I2C4 (`i2c0=on`, `i2c4=on`), with `chain=on` also I2C1 to I2C3: 16-byte queue, interrupts at the end of a message and at its two levels | No DMA, no electrical behaviour; devices answer only if they are modelled |
| `src/hw/misc/sprd_ce.c`, `sprd_secure.c` | `chain=on` only: cryptographic engine, secure fuses, secure AON registers, timers, firewall and clock registers used by the original SPL, SML and TrustOS. `tee-guard=on` closes the same DRAM for a direct kernel start | Results are calculated; unknown commands are never reported as done. The DRAM segment of the firewall is enforced (a refused access is a bus error, an assumption); its other rules and the clocks only keep what was written. A blown fuse is logged as `PERMANENT` |
| `src/hw/misc/k706_emmc_clock.c` | `emmc-clocks=on`, direct Linux laboratory only: RPLL, eMMC clock selector and UART dividers | Rates follow the public driver; the lock delay is an assumption and no electrical clock exists |
| `src/hw/misc/sprd_hw_i2c.c` | `hw-i2c5=on` or `chain=on`: always-on hardware I2C channel 5 | One target, which only gives the two identification nibbles seen in the radio's logs; no voltage control. The channels of automatic voltage scaling keep their words and never start a transfer |
| `src/hw/misc/sprd_dma.c` | `chain=on` only: DMA controller at `0x20000000` | Memory copies and transmit requests; no receive request ever comes. Link lists and wrapping are reported, never shown as done |
| `src/hw/misc/sprd_mailbox.c` | `chain=on` only: mailbox between the processors of the chip, and the 32 hardware locks | Modem, power, audio and sensor processors do not run: messages wait in their queues and nobody answers |
| `src/hw/misc/sprd_eic.c` | `chain=on` only: external interrupt controller, four banks | Constant levels. Only the detect line of the memory card is known: the slot is empty |
| `src/hw/misc/sprd_monitor.c` | `chain=on` only: temperature sensors and watchdog of the application processors | One constant temperature, about 40 degrees; no alarm |
| `src/hw/misc/k706_coresight.c` | `chain=on` only: identification registers of the 15 trace components | No trace. Funnel and trace-memory part numbers are assumed |
| `src/hw/misc/k706_gt911.c` | `chain=on` only: touch controller GT911 behind I2C3 | Name and version seen in the radio's logs; its configuration is unknown and no finger touches it |
| `src/hw/misc/k706_scout.c` | `chain=on,scout=on`: logs unknown accesses instead of faulting | Survey tool; its runs are not evidence |
| `tools/k706-windres.py` | Build helper for `windres` below paths with spaces | Build only |
| `patches/0000-…` | configure: venv interpreter and meson in 8.3 mixed form | Build only |
| `patches/0001-…` | Kconfig and meson integration (machine, UART, AON counters; `sprd_glb.c`, `sprd_dpu.c` and `sprd_dsi.c` built under `CONFIG_K706` without a new symbol) | Build only |
| `patches/0002-…` | `sprd-sdhc-r11p1`, a vendor variant of QEMU's SDHCI after the original `sprd-sdhcr11` driver | v4 block count, 128-bit ADMA2 descriptors, Auto-CMD23 (generic quirk, off for other boards), combined CMD/DATA reset, vendor window at +0x200; DLL lock is behavioural |
| `patches/0003-…` | meson `qemu-bundle`: hard link/copy fallback without symlink privilege | Build only |
| `patches/0004-…` | `hw/sd/sd.c`: a block-addressed eMMC erases (CMD35/36/38, also sent for trim and discard) with `blk_pwrite_zeroes(BDRV_REQ_MAY_UNMAP)` instead of writing 0xff into every block (K706 NEXT W-40, known issue 54) | Erased blocks read 0, as EXT_CSD `ERASED_MEM_CONT` of the model and of the original K706 part declare; a qcow2 image records zero clusters, no data. SD and byte-addressed cards unchanged |
| `patches/0005-…` | `hw/sd/sd.c`: READ_MULTIPLE_BLOCK reads the blocks the transfer will still deliver (CMD23 count, or 64 KiB open-ended, at most 1 MiB) with one host request into a read-ahead window, instead of one `blk_pread` per 512-byte block (K706 NEXT W-44) | Host side only: the window is emptied by every command and by reset, ends at the end of the accessed partition, and every block it does not cover is read as before; data and status seen by the guest are identical to the unpatched card (qtest comparison). RPMB, single-block reads and all writes unchanged |
| `patches/0006-…` | `hw/sd/sdhci.c`: the SDHC r11p1 vendor window and 32-bit block count are migrated together with QEMU's standard SDHCI state (K706 NEXT W-46) | Saved testbench states resume with the controller as the kernel left it; nothing else changes |
| `patches/0007-…` | `hw/sd/sdhci.c`: SDMA on the SDHC r11p1 takes its address from 0x58-0x5f, as the original U-Boot driver does, instead of the block count at 0x00 | Boundary pause and resume follow the v4 rules; a bus error is only logged. ADMA2, used by the original Linux driver, is unchanged. Checked with `pi4/check_sdhc.py` on the Pi bench only |
| `patches/0008-…` | Builds the four files of `src/hw/misc` above | Build only |
| `patches/0009-…` | `hw/sd/sd.c`: optional second image (`-drive if=sd,index=1`) with the RPMB partition, its key and its write counter; own name for the saved RPMB section | Without the second image nothing changes. The radio's RPMB is in no backup: the partition starts empty |
| `patches/0010-…` | `hw/sd/sdhci.c`: an SDMA transfer of the r11p1 goes on when the next address is written and the DMA status is enabled | Needed by the original SPL, which masks the status in between; other drivers see no change |
| `patches/0011-…` | `hw/sd/sd.c`: with `chain=on` the card declares what the radio's eMMC declares and answers the tuning command; changes that the real card keeps for ever are logged as `PERMANENT` | Declared features, not timing: no HS200/HS400 speed, no effect of the volatile cache, no command queue. The serial number stays fake. Other profiles are unchanged |
| `patches/0012-…` | `qemu-io write -s` reads its file as binary | Host tool on Windows: before it, some damage and update tests wrote other bytes than intended |
| `patches/0013-…` | `hw/sd/sdhci.c`: optional clock input of the SDHC r11p1 | Used only with `emmc-clocks=on` |
| `patches/0014-…` | Builds `sprd_hw_i2c.c` | Build only |
| `patches/0015-…` | Builds the six files of `src/hw/misc` that only `chain=on` uses, and names two parts of QEMU that the machine needs | Build only |
| `patches/0016-…` | `target/arm`, `hw/intc`: a hook that lets a board switch off a CPU which executes WFI with its power-down request set, and an output that says when an interrupt waits for a sleeping redistributor | Used only with `chain=on`, where the original SML switches idle CPUs off; other machines see no change |
| `patches/0017-…` | `hw/sd/sdhci.c`: length of the delay line of the SDHC r11p1 (`dll-count`) | The value of the radio's logs with `chain=on`, zero otherwise. No electrical timing: every phase works, on the radio a few do not |

Every device of the `k706` machine has migration state, so a running guest can be saved and resumed
(`stock.py --demo-snapshot`, `Emulation/demo.py`). QEMU 11.1's `file:` migration URI fails on a Windows host
("Failed to set FD nonblocking", known issue 60); the stream travels over a loopback socket into a file and back
(`Emulation/vmstate_file.py`). The build includes the SDL display (`mingw-w64-ucrt-x86_64-SDL2`, which in MSYS2
is `sdl2-compat` and loads `SDL3.dll` at run time; `k706qemu.py build` stages both). `k706qemu.py build --stage
bin-next` (and `test --stage bin-next`) stage into another folder while a run is using `bin`; `stock.py
--qemu-stage bin-next` runs that build.

The eMMC itself is QEMU's `emmc` model (CID "QEMU!!", EXT_CSD HS 26/52, no HS200, RPMB only with patch 0009; with
`chain=on` it presents itself as the radio's card, patch 0011) fed with the
verified working-copy image from `Emulation/emmc.py` and, by default, the synthetic userdata layer from
`Emulation/userdata.py`.

## Original boot chain

`-machine k706,el3=on,chain=on,kernel-entry=0x5700` starts CPU 0 in EL3 at the original SPL, which loads and verifies
SML, TrustOS and U-Boot itself. `boot_chain.py` prepares the private inputs, runs it and reports the stages:

```text
python Emulation/QEMU/boot_chain.py run    --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER --cpus 8 --compare
python Emulation/QEMU/boot_chain.py verify --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER
```

`run --until init` goes on to the second stage of Android's init, which runs from the original system partition, and
`run --recovery --until recovery` to the program of the recovery system; `--thread multi` makes both faster. A
register without a model is a bus error, which stops the original kernel: such a stage says that no unknown block was
used on the way. The GPU is declared as missing. `--kernel-log FILE ...` compares the kernel messages with logs saved
by the radio. A start that would change something for ever on the radio (fuses, RPMB key, one-time card
settings) is reported with the words `NEVER repeat this start on the radio`. `damage_map.py` damages one partition at
a time, or stops an update halfway, and tells whether the normal and the recovery start still reach the kernel; every
case uses a throw-away overlay.

`verify` requires an intact K706 reference, not a previously damaged overlay. Give each invocation a fresh private
output directory. Before boot it checks both GPT headers and entry arrays, their CRCs, mirror agreement, card size
and 46 named ranges. The four deeper controls require a single ordered p1 through p46 list on `mmcblk0`, consistent
memory accounting and the verified-boot marker. Normal starts must mount the three expected logical volumes from
their own mapper nodes. Recovery is checked separately. `super-rejected` is a **negative** result expected only for
the temporary copy missing logical metadata. A timeout, exit, unrelated reboot or panic cannot stand in for its
specific init diagnostics. See the [P2.07 audit](../../Documentation/BOOT_CHAIN_AUDIT.md) for scope and results.

TCG only: KVM and HVF have no EL3. The DRAM training is replaced and the keys are laboratory values; the full list of
differences is in [the audit](../../Documentation/BOOT_CHAIN_AUDIT.md), section B04. The Android launchers do not use it.

## Virtual restore trials (P3/R01)

The host rebuilds or repairs **disposable virtual images only** from the private V3 acquisition. No device is
attached. The acquisition, the standalone stock reference and all earlier states are read-only inputs. Never use
an Android launcher, an OTA or a physical storage device for these trials. Check the V3 manifest and the trusted
base fingerprint first. Use the canonical acquisition root for the historical manifest: a linked worktree may
resolve paths outside its alias, which the historical validator correctly refuses.

From the repository root, with the verified bench and a new private report location, run:

```text
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 2 --report PRIVATE_FOLDER/rebuild.json --case rebuild
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 2 --report PRIVATE_FOLDER/critical.json --case uboot gpt dtbo l_agdsp
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 2 --report PRIVATE_FOLDER/direct-android.json --case boot recovery super
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 2 --report PRIVATE_FOLDER/direct-activity.json --case activity
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 2 --report PRIVATE_FOLDER/recovery-watch.json --case recovery-watch
python Emulation/QEMU/restore_trials.py --exe QEMU --jobs 1 --report PRIVATE_FOLDER/mount-watch.json --case mount-watch
```

Use one worker on a smaller host. The program refuses an existing report. It compares all 49 source ranges,
uses a new temporary directory and checks the base fingerprint again at the end. A rebuild has no backing
file. A repair uses separate layers for erasure, a persisted prefix and a resumed suffix. A complete match
includes gaps and the zero placeholder for missing `userdata`; it does not recover that data or RPMB. Every
boot writes to one more temporary child. An interrupted copy is a model of a persisted prefix, not a live
power failure or a claim about sector atomicity. The host, not Android, supplies the missing bytes.

Read the per-case observations as well as the exit status: a failed preservation check is not a failed byte
comparison of the restored medium. Each check is independent. In the Android cases the strict preservation check
also covers the **running VM's own child** on the path that can still reach init or recovery. A changed byte in
any of the eight selected areas causes a nonzero result, even when all seven host repairs succeeded. Do not
replace that result with the result of the separate `activity` measurement. It records two intact normal starts,
one with recovery erased and one after a V3 repair. The program reports `measured`, not `pass`, for this mode.
For changed `prodnv` bytes it records the ext4 field names and counts, never field values or original bytes.
Run each diagnostic by itself. `recovery-watch` compares two ways of starting the intact recovery and
two missing-data cases. A 45 s maximum post-service window distinguishes a running guest from an early kernel
restart confirmed by the PMIC model. `-no-reboot` ends that individual run, so this is not a reboot-loop test.
`mount-watch` uses sequential normal boots, each with 40 extra host seconds after second init. Neither a
measurement exit code of zero nor a stopped VM means that Android repaired the medium. Check `still_running`,
`reset`, and the closed-child measurements. An observed metadata change is still a byte change. Keep the
reports outside Git. See the [boot audit](../../Documentation/BOOT_CHAIN_AUDIT.md) for boundaries and results.

### Trace every eMMC request to `prodnv` (P3/R01)

Use the same verified PC bench, a new **private** report for each measurement and an idle host. The first
command observes three normal boots for 110 host seconds after second init; the second observes the original
recovery on two intact paths and with `boot` or the start of `super` missing. The optional third test is a
**synthetic perturbation** in a throw-away parent plus one guest child, not a repair. It flips just the low
bit of the last byte in the disposable MMC3630 calibration fixture and watches a 145 s post-init window. There is
no arbitrary write address, input file or physical destination. Do not export or reuse a marked disk.

```text
python -B Emulation/QEMU/restore_trials.py --exe QEMU --jobs 1 --report PRIVATE_FOLDER/normal.json --case prodnv-writes
python -B Emulation/QEMU/restore_trials.py --exe QEMU --jobs 1 --report PRIVATE_FOLDER/recovery.json --case prodnv-recovery
python -B Emulation/QEMU/restore_trials.py --exe QEMU --jobs 1 --report PRIVATE_FOLDER/marker.json --case prodnv-marker
python -B -m unittest Tests.run.ProdnvAuditTests Tests.run.VirtualRestoreTests
```

- The three `prodnv-` cases require the private reference digest, both GPTs, the original V3 sources, the
  `blklogwrites` driver and the `log` trace backend of the pinned QEMU. No host device, networked guest,
  filesystem mount on the PC or guest agent. Other launch modes use their existing disk arguments.
- Run one case at a time. `sdcard_write_block` reports user-area byte offsets and `sdcard_erase` reports
  inclusive LBAs. The separate RPMB is not in the user disk. Add the two boot areas (8 MiB) exactly once
  to the SD coordinates. The block recorder already includes them. Validate all requests in order, then
  replay the overlapping bytes against the input in memory and compare to the **closed child**. This is
  not an estimate from changed QCOW2 clusters or QMP byte counters. A missing event, unsupported discard,
  truncated log, inconsistent frame, reorder, I/O error or readback mismatch cannot clear a test.
- Read `prodnv_trace` for each guest. `requests` includes unchanged writes. `effective_requests` counts
  operations that changed at least one byte compared to the previous write, not the number of files.
  `returned_to_baseline` records transient positions. `fields` is the net delta; `unclassified_bytes` counts
  *all* distinct positions outside the recognised timestamp and mount fields, including data and synthetic
  markers. Per-event offset lists and the two summary offset lists are capped at 128; always check counts
  before using a saved list for complete attribution. File-sector contacts are distinct from payload changes.
  The file manifest includes lengths, modes, owners, SELinux labels and content, **not** inode timestamps.
- The expected V3 geometry is one ext4 group of 1,280 4 KiB blocks in a 10 MiB partition. Validate the
  descriptor, allocations, directory entries, extent locations and inode extension before assigning roles.
  Unknown differences remain visible. `strict_equal` compares the entire partition, including trailing space.
  The original `protected_unchanged` gate is unchanged. A `measured` report means that the observation ran,
  not that preservation, full Android boot, or a recovery on the radio has passed.
- The raw block stream is sensitive: the recorder sits above the guest disk, not just this partition. The
  runner removes it with the temporary VM. Do not publish traces, proprietary media or private identifiers.
  The ordinary runner records filesystem-level evidence, not process identities. Separate PC-only VFS
  observations and timing caveats are documented in the [boot audit](../../Documentation/BOOT_CHAIN_AUDIT.md).

### Trace the passive recovery reset (P3/R01c)

Use the same idle, isolated PC bench and a fresh private report. There is **no** update package, USB disk,
ADB session, erase command or interactive input. The two missing-range controls are generated only on
throw-away virtual parents; every guest writes to a distinct disposable child. Leave the original recovery,
its boot arguments and timers alone. The default runs one VM at a time; use `--jobs 2` only with enough RAM.

```text
python -B Emulation/QEMU/restore_trials.py --exe QEMU --jobs 1 --report PRIVATE_FOLDER/reset.json --case recovery-reset
python -B -m unittest Tests.run.VirtualRestoreTests Tests.run.ProdnvAuditTests
```

The four inputs are the same as for `prodnv-recovery`. There is no debugger in this command. It additionally
reads the guest printk ring more often **after** init starts recovery. Each snapshot momentarily stops the VM;
therefore host elapsed times include sampling overhead. `restart_trace` gives guest printk/console seconds,
entry path, recognised recovery type, sender, ordering of termination, and readback of the two BCB fields.
No process ID, raw property value, command line or log is exported. Only the request for a normal, empty-target
reboot from the original recovery executable, followed by a kernel restart and PMIC reset without a sampled
panic or prior service exit, can be attributed to `recovery`. An ambiguous observation is `unresolved`.
`measured` only means the experiment ran. The service start, elapsed time, watchdog line, BCB becoming empty,
or initiator alone cannot prove an install, an automatic repair, or the reason inside the recovery executable.
The separate, instruction-level decisions are documented in [R01c](../../Documentation/BOOT_CHAIN_AUDIT.md).

### Detect an empty USB medium in the original recovery (P3.1)

This is an isolated Windows TCG test of the original **host driver and recovery**, not a USB passthrough
feature. From the experimental worktree root, with the usual complete private lab inputs and an idle bench,
use a **new, private** report in an existing directory outside Git. The first build assumes the configured
11.1.4 build cache; `bin-p31` must be unused by any running process. Never replace the control binary.

```powershell
python -B Emulation/QEMU/k706qemu.py prepare
python -B Emulation/QEMU/k706qemu.py build --jobs 4 --stage bin-p31
$exe = 'Local/k706-qemu/bin-p31/qemu-k706-system-aarch64.exe'
python -B Emulation/QEMU/check_boot_chain.py --exe $exe RecoveryUsb
python -B -m unittest Tests.run.VirtualRestoreTests Tests.run.ProdnvAuditTests
$private = (Resolve-Path 'Local').Path
$report = Join-Path $private ('p31-usb-' + [guid]::NewGuid().ToString('N') + '.json')
python -B Emulation/QEMU/restore_trials.py --exe $exe --report $report --jobs 1 --case recovery-usb
```

Use a short, writable, private project scratch directory for `$private` if the worktree has only selected
links to the local lab. Stop on a failed command. No USB path, ISO, package, host block device, device ID,
bootloader request or untrusted input can be supplied as the test medium. The stock image digest must
match the private record. The 49 acquired areas are compared with the reference. The runner rejects
non-empty command or recovery fields in the initial BCB. Both boots start fresh, with separate temporary
QCOW2 children and RPMB scratch space, GPIO 124 held low and no guest debugger. The controller is the same
for both cases. They run serially even if a larger worker count is given.

* `absent`: controller, root hub, role switch; no connected device, EP0, SCSI disk or payload.
* `blank`: one `usb-storage` on port 1 backed by a zero-reading, read-only 64 MiB `null-co` node; **no**
  partition table, filesystem or package. Expect an enumerated high-speed disk, capacity, write protection,
  and a completed READ(10) beginning at sector zero. Verify the tag, LBA, data count and status; a driver
  registration, an EP0 descriptor, or a read request alone is not sufficient.

Require `status=measured`, `base_unchanged=true` and `cases.recovery-usb.controls_confirmed=true`. Check
`usb.guest_s` (guest printk seconds), `usb.transport` (transactions), `restart_trace` and `prodnv_trace`
for **each** case. As in R01c, a service exit or reboot alone proves nothing. The expected outcome on an
unformatted disk is **not** a successful mount. The extra direct tracing of the recovery executable in the
[audit](../../Documentation/BOOT_CHAIN_AUDIT.md) was a separate, local diagnosis, not part of this runner.

`recovery-usb=on` is optional, requires `chain=on` (EL3, GICv3, TCG or qtest) and does not support VM
migration. The default remains the no-cable register bank. The model implements the single high-speed
MUSB recovery port, EP0 via PIO and serialized bulk transfers via bounded SPRD V3 list DMA. DMA is restricted
to ordinary non-secure DDR. No gadget, hub, low/full-speed transport, isochronous, physical PHY, analog
VBUS or precise timing claim. Firmware, boot checks, original DT and kernel do not change. Never use
`usb-host`, real disks or update packages for this test.

### Mount one empty FAT32 partition without a package (P3.2)

Use the **same private inputs and safety rules as P3.1**. No USB device on the host, physical radio,
installer, archive argument, wipe command, manual keystroke or external FAT driver is needed. There is
no arbitrary disk-image input. Use the worktree root, on an idle Windows bench, and an unused stage.
Stop on any error. Do not reuse the report name or any leftover scratch folder.

```powershell
python -B Emulation/QEMU/k706qemu.py prepare
python -B Emulation/QEMU/k706qemu.py build --jobs 4 --stage bin-p32
$exe = 'Local/k706-qemu/bin-p32/qemu-k706-system-aarch64.exe'
python -B Emulation/QEMU/check_boot_chain.py --exe $exe RecoveryUsb
python -B -m unittest Tests.run.VirtualRestoreTests Tests.run.ProdnvAuditTests
$private = (Resolve-Path 'Local').Path
$report = Join-Path $private ('p32-fat32-' + [guid]::NewGuid().ToString('N') + '.json')
python -B Emulation/QEMU/restore_trials.py --exe $exe --report $report --jobs 1 --case recovery-fat32
```

`recovery_fat.py` builds a 64 MiB synthetic disk with one 63 MiB primary MBR partition. It validates
**all** bytes before use, including spare sectors and empty space, both BPBs, both FSInfo sectors,
both FATs, and an empty root. No bootable flag, partition number other than 1, or directory entry.
The fresh USB fixture is distinct from the private eMMC. The seed is never open for guest writes.
A local, read-only reference image `Local/k706-qemu/media/P3.2-empty-FAT32.img` was also exported for
inspection on this bench. It is not required by the runner, is not tracked in Git, and is not boot or
recovery media for the radio. To verify its contents, compare it with `recovery_fat.empty_image()` and
pass its bytes to `recovery_fat.validate()`; no external volume needs to be mounted.

1. `fat32-ro`: QEMU read-only block device. Require a write-protected disk, only `sda1`, a completed
   read of LBA 0, no root read and no writes. This is a recognition control, not evidence of the result
   of a particular system call. Recovery requests a synchronous **writable** mount.
2. `fat32-cow`: identical seed behind a separate, expendable USB QCOW2 and block-write recorder.
   Require `sda1`, completed reads covering the MBR, BPB, FSInfo and root, a FAT state transition,
   all writes matched between USB and block layer, and a byte-exact replay against the closed child.
   Only the primary BPB's state byte can change. `state_history` of `[0,1,0]` means clean again;
   `[0,1]` records a mount with a **dirty** final volume and must not be reported as a clean exit.

Require `status=measured`, `ranges=49`, `base_unchanged=true` and `cases.recovery-fat32.controls_confirmed=true`.
Check both `measurements` for the original request and restart, empty BCB fields, unchanged protected ranges,
unchanged `prodnv` with zero writes, `usb.media.seed_unchanged`, `usb.media.read_regions` and, separately,
`usb.media.final_equal`. The test checks the closed child, not just the final seed or a printk message.
The P3.2 binary must expose a complete `usb.clock` trace with the real DMA pause requests, grants and
releases in order and as many packet completions as dispatches. No time threshold is inferred: queue delay
in virtual microseconds is distinct from the interval between acknowledging EP0 and the next request.
Earlier builds without `MUSB_DMA_PAUSE` handshaking can miss the original 6 s search. A disk attached
later, one read at LBA 0, or a normal reboot alone is insufficient. Keep any failed
report; do not extend the delay or infer a bad FAT. See the [P3.2 audit](../../Documentation/BOOT_CHAIN_AUDIT.md)
for the separate confirmation of the actual recovery calls and the remaining limitations. The unattended
runner does not attach a debugger and deliberately cannot install anything from the synthetic medium.

### Observe the original recovery installing a same-build stock package (P3.3)

**Isolated full-system TCG experiment only.** Use an idle Windows bench, the pre-existing V3
acquisition, its recorded, standalone QCOW2, private local digest record and a matching, identified
2026 K706 full OTA. No physical disk, real USB connection, carOS package, Android installer on the PC,
ADB, manual recovery command, downgrade, wipe, altered key or alternate boot policy is part of this
procedure. A read-only host reference is not a deployable recovery medium. Do not attach the experiment
to a radio. Keep the directory private: even a write journal can contain original firmware and data.

Use the existing project Python with Brotli, the pinned QEMU tree, and a trusted local OpenSSL CLI with
CMS support (tested with 4.1.1). Also use the installed Android platform-tools `make_f2fs.exe` (tested
with 1.16.0). Set `K706_STOCK_OTA` to the existing, unmodified stock `update.zip` and `K706_OPENSSL`
to the OpenSSL executable. From the worktree root, use a fresh stage and a fresh private run.
Stop on preflight error; do not edit an input to force acceptance. Allow at least 35 GiB available scratch
for the trial and 18 GiB for the subsequent audit. The scripts never invoke an updater on the host.

```powershell
$ErrorActionPreference = 'Stop'
python -B Emulation/QEMU/k706qemu.py prepare
if ($LASTEXITCODE) { throw 'prepare' }
python -B Emulation/QEMU/k706qemu.py build --jobs 4 --stage bin-p33
if ($LASTEXITCODE) { throw 'build' }
$exe = 'Local/k706-qemu/bin-p33/qemu-k706-system-aarch64.exe'
python -B Emulation/QEMU/check_boot_chain.py --exe $exe RecoveryUsb
if ($LASTEXITCODE) { throw 'USB controls' }
python -B -m unittest Tests.run.StockOtaTests Tests.run.VirtualRestoreTests Tests.run.ProdnvAuditTests
if ($LASTEXITCODE) { throw 'synthetic controls' }
$tmp = python -B -c "from Emulation import emmc; print(emmc.BASE_IMAGE.resolve(strict=True).parents[2] / 'tmp')"
if ($LASTEXITCODE) { throw 'private path' }
$trial = Join-Path $tmp ('p33-' + [guid]::NewGuid().ToString('N'))
$ota = (Resolve-Path -LiteralPath $env:K706_STOCK_OTA).Path
$ssl = (Resolve-Path -LiteralPath $env:K706_OPENSSL).Path
$mkfs = (Get-Command make_f2fs.exe -CommandType Application).Source
python -B -u Emulation/QEMU/ota_trial.py --exe $exe --ota $ota --openssl $ssl --make-f2fs $mkfs --output $trial --limit 10800
if ($LASTEXITCODE) { throw 'retain evidence and investigate the observation failure' }
python -B -u Emulation/QEMU/ota_audit.py --trial $trial --ota $ota --report (Join-Path $trial 'audit.json') --reboot-exe $exe
if ($LASTEXITCODE) { throw 'incomplete or negative independent evidence' }
```

- `recovery_ota.py` checks the private digest, ZIP CRCs, compatibility and updater contract. It checks the
  Android whole-file detached CMS against the **stock recovery** trust anchor, not just a certificate from
  the package. The guest is still responsible for its own checks. This fixture is not a generic OTA tool.
- The stock source is deliberately missing real `userdata`. The optional `--make-f2fs` is a **tool**, not a
  disk argument. It creates one new sparse Android file with encryption support in the new private directory.
  The runner verifies the zero backing and seeds **only** the synthetic userdata range in an intermediate
  QCOW2. It checks both superblocks, every allocation, and the crypto-footer reserve. Do not point any
  formatting utility at a physical disk. Without that option the trial is the **blank negative control**:
  the guest updater is expected to abort on the missing `/data`. The existing Android ext4 fixture is not
  a substitute because this updater explicitly requests F2FS. Always use a different trial directory.
- A new 3 GiB MBR/FAT32 seed holds only that archive from cluster 3. Two distinct recorders cover an
  expendable USB child and a separate eMMC child. The key enters original type-2 recovery. The only optional
  MUSB change, `hs-burst=on`, aggregates contiguous bulk IN data within at most one high-speed frame per
  dispatch. It retains the pause handshake and a virtual-time budget, not a measured electrical throughput.
  It is off for earlier profiles. No injected success, guest debugger or accelerated guest clock.
- `observation.json` is a live status file, **not** an installation receipt. The limit bounds observation
  after recovery starts, not an Android timeout. Never reopen the live QCOW2 in another writer. Do not
  resume a prior disk as a fresh trial. A small closed USB top is for audit with its verified synthetic seed
  only; it does not include the package. The large generated USB seed and temporary readback are removed.
- The separate audit consumes closed evidence only. It joins SCSI completion, transferred length and CSW
  by tag, checks complete archive coverage and replays USB writes. Only the observed BPB mount bit and
  the short entry's last-access date clamped to 1980-01-01 are accepted metadata changes. It reconciles
  the SD trace (8 MiB boot prefix) to the block log, re-parses GPT and LP mirrors, compares every direct
  prefix and tail and independently reconstructs the four v4 block lists. Matching bytes without writes
  are not enough. `erase` is separate from `new` and `zero`; re-reading inherited data is not a write.
- The `gates` include boot route, new cache reports, guest verification and result, protected ranges,
  F2FS mount evidence in the new kernel log, and the vendor outcome directory on `great`. That filesystem
  is not exempted: inspect every existing entry, its configuration data, changed directory, journal and
  all touched blocks. Also require bounded writes, cleared BCB and a recovery-initiated normal reset. No raw logs or digests in the summary.
  Without `--reboot-exe` this step does not boot anything. With it, after all gates, one new grandchild
  boots without USB and stops at the second init after logical mounts and SELinux. `post_boot` must exist
  to claim this last observation. This is neither a launcher test nor a physical recovery certification.

### Build the required p42 observer for P3.4 and P3.5 (Windows TCG only)

P3.3 and the deployment binary stay unchanged. Before **new** P3.4 or P3.5 guest observations use the
private timing link below. The P3.3 executable `$exe` remains the input reference, not a replacement
for `$diag`. An ordinary or partial observer is rejected **before** creating a guest or output layer.
Use the original 11.1.4 MinGW build tree, objects and controls from above. A standalone USB QTest
(`--port-control`) has no Linux guest and still uses `$exe`.

```powershell
$projectLocal = Split-Path $tmp
$build = Join-Path $projectLocal 'k706-qemu/build'
$cc = Join-Path $projectLocal 'msys64/ucrt64/bin/cc.exe'
$work = Join-Path $tmp ('p35-clock-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
$bin = Join-Path $work 'host'
if (Get-Process -Name 'qemu*' -ErrorAction SilentlyContinue) { throw 'another emulator is active' }
python -B -m unittest Tests.run.Ext4ClockTests
if ($LASTEXITCODE) { throw 'clock tests failed' }
python -B -u Emulation/QEMU/build_ext4_probe.py --build $build --exe $exe --cc $cc --out $bin
if ($LASTEXITCODE) { throw 'probe build failed' }
$diag = Join-Path $bin 'qemu-p42.exe'
```

Keep the locally generated match table and probe include beside `$diag` for the capability check. The
builder compiles scratch copies of just the translation and SD units; do not distribute any generated
files, raw traces, clock headers or binaries. Only the selected TCG host executable changes. No patch,
clock adjustment or breakpoint is applied in Linux. `$diag` is **not** for production or timing benchmarks.
Use private evidence paths under `$tmp`. Preserve the entire matching control chain and use a new output
path per run.

A new receipt declares `clock_policy=p42-ext4-get-seconds-v1`. The five ordered Linux markers still
identify a successful p42 mount. The two calibrated printk events must match this boot's captured
ring, even when the two messages are in different seconds. After the observer closes, the validator
selects the sole p42 setup enclosing the matching sector. It checks the two `get_seconds()` results,
each before and after its RAM store, the ordered clock bounds, both SD payload words and successful
synchronous return. Each little-endian word is predicted independently before comparing the entire
transaction. Different seconds are legitimate **only** if actually observed in the correct order.
No inference from disk bytes, same-second requirement, rounding or tolerance. A missing, ambiguous,
incomplete or inconsistent trace blocks acceptance. The standard error stream is private evidence.

Inspect `clock.ext4.s_mtime`, `clock.ext4.s_wtime`, both load/store intervals, `block_ns`,
`block_before_mount_ns` and `legacy_predictor`. `legacy_predictor.would_pass` describes the previous
log-based rule only. It never overrides the direct result. A successful metadata comparison still
requires the untouched parent, precise ext4/JBD2 effect, all 24 sectors in order and no other changes.

### Interrupt a separate guest during a signed reinstall (P3.4)

Windows TCG, K706 V3 lab only. This **never** interrupts the P3.3 control. Run after its command block above
in the same PowerShell session, with the same private inputs and a completed positive `$trial` including
`post_boot`. Allow 20 GiB free scratch **in addition to** the retained control. Do not attach a physical drive.
The harness accepts no physical targets, firmware overrides, recovery commands or paths to a writable parent.

```powershell
if (Get-Process -Name 'qemu*' -ErrorAction SilentlyContinue) { throw 'another emulator is active' }
python -B -m unittest Tests.run.StockOtaTests Tests.run.InterruptedOtaTests Tests.run.Ext4ClockTests
if ($LASTEXITCODE) { throw 'offline OTA checks failed' }
$cut = Join-Path $tmp ('p34-' + [guid]::NewGuid().ToString('N'))
python -B -u Emulation/QEMU/ota_interruption.py --exe $diag --ota $ota --openssl $ssl --make-f2fs $mkfs --control $trial --output $cut
if ($LASTEXITCODE) { throw 'retain the private report and layers; review before a further boot' }
$proof = Get-Content -Raw (Join-Path $cut 'report.json') | ConvertFrom-Json
$proof.status
$proof.cut.bcb
$proof.normal_control.clock.ext4
$proof.restarts | Where-Object route -eq 'normal-init' | ForEach-Object { $_.clock.ext4 }
$proof.restarts | Select-Object route,before_bcb,bcb,parent_unchanged
```

1. The positive receipt is a prerequisite, **not** a boot source. Recheck all reference ranges, the two
   kernel payloads, trust against the acquired recovery and a fresh synthetic F2FS seed. Enter recovery by
   virtual key with exactly the same signed archive **only after** a successful no-update normal boot
   in a sibling of the cut on the new seed. No guest patch, debugger, clock change or host updater.
2. After the first 15 direct targets, pause at the first observation of at least 8 MiB of SD write requests
   to `super`. Confirm the QMP paused state before `quit`. Reject 32 MiB or more, any late target, guest
   restart, error or unexpected operation. A pause is **not** a physical loss of power: QEMU can drain I/O.
3. After close, verify USB read coverage, FAT metadata, both recorders, all early direct payloads, the
   partial `super` footprint, BCB, GPT and parent links. Replay sectors over the actual parent including
   overlaps and compare every page touched or allocated in the child, including neighbours and zero clusters.
   The 192 MiB allocation budget is a guard for this specific early experiment, not a generic replay engine.
4. With the original USB controller but **no** stick, key press or host BCB edit, boot the frozen state
   through a new child. A further fresh boot is allowed only after an attributed recovery restart and a
   checked, closed first restart. Bound the sequence at two starts. Refuse unknown commands, storage activity
   on USB, unexplained exits and permanent alerts. In recovery only `cache`, `misc`, `uboot_log` are accepted.
   At **normal** init the acquired p42 also has a pre-existing pending journal transaction. Require exactly
   the 24 recorded sectors, their order, the existing ext4/JBD2 transaction and counter changes, no erase,
   and an independently predicted **complete 16 MiB volume** on each boot. Use the two actual ext4 clock
   samples from the same closed guest, never the later message second. An incomplete observation fails. Keep raw A/B equality (`metadata.same_as_control`) visible even if different clock values
   are proven. Reject any other A/B difference. `housekeeping_only` is still false on this normal startup.
   No general p42 exclusion; this is a V3 bench-specific test, not an assumption about real clocks. Unexpected
   `prodnv` changes are analysed, **not** exempted. Recheck every ancestor and the no-update sibling.
5. Read `cut.sectors`, `cut.net_target_changes` and each restart's `route`, `targets_touched`, `bcb`, `mounts`
   and `requester` where present. Requested bytes, recorded sectors, distinct sectors and net differences are
   different measurements. A normal route requires the original chain, both Android init stages, SELinux and
   the three logical mounts. It does not establish launcher usability, auto-repair, rollback or safe flashing.

`observed=true` describes the checked **route**, not a completed update. The measured case was a
package-less retry, cleared BCB, then normal init without any payload repair. See the [P3.4 audit](../../Documentation/BOOT_CHAIN_AUDIT.md)
for both rejected preliminary comparisons, the fresh control, and the clock-specific evidence.

Never publish the working directory: even an apparently small write log or a frozen top can contain private
firmware. Never boot an incomplete child directly, open a live layer for writing or edit a report to resume.

### Keep the actual cut USB medium through both cold observations (P3.5)

This is a **paired** comparison, not another install on a new stick. Requirements: the completed positive
P3.3 `$trial`, the completed paired P3.4 `$cut` (including the kernel clock evidence) and their unchanged
private backing chains, write recorders and traces. Use the same PowerShell definitions as above and
at least 35 GiB of free private space. Do not supply a path to a physical device. Each command needs a
new output directory and exclusive use of the bench.

```powershell
if (Get-Process -Name 'qemu*' -ErrorAction SilentlyContinue) { throw 'another emulator is active' }
python -B -m unittest Tests.run.RetainedUsbTests Tests.run.InterruptedOtaTests Tests.run.StockOtaTests
if ($LASTEXITCODE) { throw 'offline USB and OTA tests failed' }
$held = Join-Path $tmp ('p35-' + [guid]::NewGuid().ToString('N'))
$port = Join-Path $tmp ('p35-port-' + [guid]::NewGuid().ToString('N'))
python -B -u Emulation/QEMU/ota_retained.py --exe $diag --ota $ota --openssl $ssl --control $trial --interrupted $cut --output $held
if ($LASTEXITCODE) { throw 'keep the closed trial and review its receipts' }
$proof = Get-Content -Raw (Join-Path $held 'report.json') | ConvertFrom-Json
$proof.restarts | Select-Object route,before_bcb,bcb,role,access,targets_touched
$proof.comparison_clock_policy
$proof.restarts | Where-Object route -eq 'normal-init' | ForEach-Object { $_.clock.ext4 }
# Independent read-only audit for a closed recovery-reboot followed by normal-init:
python -B -u Emulation/QEMU/ext4_clock.py $held
if ($LASTEXITCODE) { throw 'timing and storage could not be reverified' }
python -B -u Emulation/QEMU/ota_retained.py --exe $exe --ota $ota --openssl $ssl --control $trial --interrupted $cut --output $port --port-control
if ($LASTEXITCODE) { throw 'independent port check failed' }
(Get-Content -Raw (Join-Path $port 'report.json') | ConvertFrom-Json).port_control
```

- The harness rechecks the private signatures and digests, all recorded V3 ranges and the control receipts.
  It reconciles the original cut and the two **absent** cold traces again. The small archived USB top was
  retained by P3.4 after an unclean guest exit. It has to be read over the verified original backing bytes.
  The clean lower level alone is **not** the trial medium. The full 3 GiB closed view must reproduce both
  the recorded FAT dirty bit and access date, file data and free space. Do not reformat, repair or mount it.
- For the **retained** arm start a fresh eMMC child of that exact cut with normal GPIOs and no BCB edit.
  Port 1 has a new writable USB child on that exact full view. After a verified guest restart, the next
  eMMC and USB children inherit the immediately preceding closed results, not the clean pre-install seed.
  USB device/controller runtime state is cold on every power-up; this is not a continuous powered-bus model.
- Distinguish QOM attachment and the writable recorder from MUSB host requests, connect indication, actual
  enumeration, tagged SCSI/CSW transfers, distinct file sectors read and actual eMMC writes. Reads alone
  would not prove execution. An empty block log is not enough: without submitted writes, require a full
  view comparison and no child data allocation. No rewriting of the package, request or FAT at startup.
  An unexpected target change or protocol fault warrants a separate investigation, not an automatic PASS.
- `--port-control` is intentionally separate: QTest runs the controller, **not** the guest. Its host-role
  stimulus is never sent to Android. It checks device enumeration, readiness, capacity and samples from
  metadata and the archive via READ(10), not Android package selection or installation. It cannot produce a
  cold-boot success receipt. Raw traces, recorder contents, all backing media and snapshots stay private.

For new P3.4 comparisons the observer logs are included in the checked input set: the P3.5 loader
rederives each clock from its own trace and compares it with its saved receipt. The only legacy path
is revalidation of a **previously accepted** uninstrumented P3.4 pair with both old-format clocks and
empty observation streams. It keeps the strict old check and is identified as `archived-printk-v0`
in `comparison_clock_policy`. There is no legacy option for a new run, and no upgrade of old FAILs.

The original comparison, the independent USB control and the direct timing results are in the [P3.5 audit](../../Documentation/BOOT_CHAIN_AUDIT.md). The retained medium was attached,
but neither automatic cold sequence negotiated a storage link. Check `observed`, not just `route`: a
storage timing failure can occur **after** the two reported boot stages. Preserve failed receipts.

### Inspect the historical second-boundary failure (not a boot command)

Only for a **pre-correction**, complete-probe P3.5 pair which failed with `ambiguous mount second`
prior to saving its five timestamps: set `$pair` to the existing private evidence directory. The
controller interval is the host block submission/return, never a measurement of physical NAND durability.

```powershell
python -B Emulation/QEMU/ext4_clock.py --inspect-straddle $pair
if ($LASTEXITCODE) { throw 'no independently verified boundary' }
```

This mode requires a verified predecessor and two unique in-call `log_store` samples on opposite sides
of the boundary. It refuses a saved clock, a same-second pair, a torn clock latch, an unpaired counter,
a conflicting sector, or a missing observation. It reconstructs neither a missing mount-return timestamp
nor missing init times. Exit 0 from the **diagnostic** means the timing and closed transaction agree;
it is not the exit code of the paired test. The measured case and its limits are in the
[boot audit](../../Documentation/BOOT_CHAIN_AUDIT.md). Leave the original report unchanged.

## Tests

`check_boot_chain.py --exe QEMU` checks the devices of `chain=on` and the eMMC clocks with QTest, without firmware: 50
tests (including ten for recovery USB) with standard vectors and Python's own library as the reference, including a saved state, the closed memory, the
`PERMANENT` reports and an RPMB that survives a restart. `check_kernel_devices.py --exe QEMU` does the same for the
blocks that the original kernel needs on the way to its partitions (24 tests), and `check_hw_i2c5.py --exe QEMU` for
I2C channel 5 (14 tests). `probe_hw_i2c5.py` runs the laboratory Linux 6.12 with that channel and needs a private probe folder;
`pi4/watch-k605` shows its selected messages in a terminal of the Pi.

`k706qemu.py test` checks the machine and device list, then:

* **eMMC erase (qtest, no guest code):** the SDHC r11p1 registers initialise the card (CMD0, CMD1, CMD2, CMD3,
  CMD7) and read its EXT_CSD (CMD8); five erases with CMD35/CMD36/CMD38 (aligned across backing-file and
  overlay data, a single block, the same range again, an overlapping range, a range with unaligned ends) in an
  8 MiB window; boundary blocks are read back through the card (CMD17) before and after restarting QEMU; the
  window must equal the expected image, the overlay must hold zero clusters and data only in partial
  clusters, a further overlay must read the same, and reverting an internal qcow2 snapshot must restore the
  data. The erased value is checked against `ERASED_MEM_CONT` of the model and of the original K706 EXT_CSD.
* **eMMC multi-block read-ahead (qtest, no guest code; also `k706qemu.py test-emmc-read [--exe BIN] [--reference BIN]`):** deterministic random data in a 3 MiB user window (plus 192 KiB in an overlay at an
  offset that is not cluster aligned), at the end of the user area, at the end of boot 1 and the start of
  boot 2; 22 PIO steps: CMD18 counted with CMD23 (1 to 2,100 blocks, so that the 1 MiB window refills) and
  open-ended with Auto CMD12, reads at and past the end of the user area (then CMD12), at the end of boot 1
  and across it, in boot 2, and reads after a CMD24 write, a CMD25 write and an erase of blocks the previous
  read had fetched. Every read must equal the image; the `sdcard_read_block` trace counts host requests. With
  `--reference` (a binary without patch 0005) the same sequence runs on a twin image and every status and
  byte must be identical.
* **Power GPIO (TCG, minimal EL3 programs, QMP events; also `k706qemu.py test-power`):** an idle firmware keeps
  running without `-no-shutdown`; a firmware that drives pin 0 high gives `SHUTDOWN` (`guest-shutdown`) and QEMU
  exits; pin 1 gives `guest-reset` (`SHUTDOWN` with `-no-reboot`, `RESET` otherwise). Before the known-issue-56
  fix the PL061 kept QEMU's default pull-ups: the power-off line was high from reset (QEMU exited at once
  without `-no-shutdown`) and later firmware requests made no edge and were lost.
* **Demo devices (qtest, QMP; also `k706qemu.py test-demo`):** touch bridge - hover sends nothing, press, move
  and release give checked packets with the QMP coordinates, the right button is KEY_BACK, a key arrives as
  its Linux code, a flood of 300 movements without a reader keeps the press and the release; console rotation -
  a solid 10x20 layer at panel (0,0) appears at the bottom left of a 1280x720 console; migration - registers of
  the global blocks (with the power-domain rule), UART1, the SDHC standard and vendor windows and the DPU, and
  two queued bridge packets, programmed in one QEMU, read back the same in a second one started with
  `-incoming` after the stream went through a file.

Receipts are written to `Local/k706-qemu/receipts/<time>-test.json` (and `-test-power.json`, `-test-emmc-read.json`).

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
