# K706 boot path audit | 2026-12-26

**Hold physical installation.** The carOS OTA recovery header is inconsistent and neither Pi profile exercises the hardware boot chain. This is a static evidence check, not a cold boot, recovery test, signature certification or restore test. No guest was started, no OTA script was run, no radio or Pi installation was changed.

## Recovery layout — blocker

Scope: K706 V3 dump vs local carOS OTA build QF001.20261224.072939. The OTA installer targets recovery as well as boot, dtbo, vbmeta and its backup, vbmeta_system and vbmeta_vendor. The recovery issue is separate from normal boot. Both recoveries use Android header v2, 1660-byte header, 2048-byte pages, 18546700-byte kernel and no second payload.

| Recovery check (bytes from start unless marked) | V3 | OTA |
|---|---:|---:|
| Ramdisk length | 7422049 | 7385462 |
| Declared recovery_dtbo_offset (LE64 at byte 1636) | 25974784 | 25974784 |
| Page-aligned expected start | 25974784 | 25937920 |
| Only observed DT table magic d7b7ab1e | 25974784 | 25937920 |
| Bytes at declared offset (hex) | d7b7ab1e | 001bec70 |
| Observed base FDT start | 25978880 | 25942016 |

Reproduction: count the header page, then page-round the kernel, ramdisk and second stage independently. Check the resulting position against both the stored offset and actual table. Each embedded table matches all 2876 bytes of the V3 table; the following base FDT matches the V3 boot DTB. The OTA field points **36864 bytes too far, inside the base FDT**. Its actual payload follows the shorter ramdisk. The header conflicts with the [AOSP v2 format](https://android.googlesource.com/platform/system/core/+/refs/heads/android10-release/mkbootimg/include/bootimg/bootimg.h). A reader trusting the field would not find the table there; actual vendor recovery behavior is unknown. This is not evidence that a brick will necessarily occur. Obtain a correctly built, authorized package and repeat structural checks; do not edit or flash this image.

## Physical evidence and limits

- 19 V3 images match both recorded device SHA-256 and local manifest sizes and hashes. These and three supporting files match the separate backup checksum list. This checks consistency against recorded evidence, not a fresh device read. The boot areas are identical, as are each pair of U-Boot, SML, TEE configuration, TrustOS and top-level vbmeta copies. No fallback boot was tested.
- The recorded eMMC EXT_CSD byte 179 is 0x08 (boot partition 1, Linux boot0). Both boot areas have DHTB headers and loader references to TEE configuration, TrustOS and U-Boot backup. This is consistent with an early loader, not an execution trace of BootROM, SPL, DRAM init, secure monitor or TEE.
- The binary banner and matching archived log identify U-Boot 2015.07 SHARKL5PRO, Oct 16 2026 18:07:03 +0800. Older November 2025 entries also exist; do not combine them as a single boot. The matching log records AVB metadata reads and merge_dtbo (size 0xafc). Runtime bootargs identify uis7862s_1h10 and overlay index 0. The log also contains a CP reserved-memory fixup warning; no causal link to an observed failure established.
- AVB hash descriptors for boot, recovery and dtbo match the respective payloads in both sets (6 checks, including the inconsistent OTA recovery). These are payload comparisons only. The signing chain, hardware root of trust, rollback state, device acceptance and actual fallback remain unverified. Never infer trust from a supplied green command line.

## Device tree reconstruction

Both normal boot images contain the same 162219-byte base DTB at byte 19345408. The standalone DTBO partitions differ as whole files but the declared table is identical: one 2812-byte overlay at byte 64. Replayed the stock merge with fdtoverlay 1.7.2 in memory on the Pi. Compared nodes by full path, properties by raw value, ignoring order and padding. Changed property count excludes nodes added or removed.

| From → to | Added nodes | Removed nodes | Changed common nodes | Changed properties |
|---|---:|---:|---:|---:|
| Base → Merged | 10 | 0 | 4 | 8 |
| Merged → Runtime | 11 | 1 | 9 | 32 |
| Runtime → RoCoUART2 | 16 | 19 | 259 | 271 |
| Runtime → C140g2 | 17 | 19 | 260 | 271 |
| RoCoUART2 → C140g2 | 2 | 1 | 3 | 3 |

The overlay adds backlight, keys, WLAN, VDSP/face reservations and heaps. The replay is **not** the captured runtime tree. Residuals include symbols, hardware features, modem nodes, memory geometry, chosen/initrd, panel commands and timings, and the audio DSP compatible string (akm,ak7604 in the merge; akm,ak7738 at runtime). Not every residual can be attributed to a specific firmware stage. Do not transplant a runtime tree containing device-specific and boot-specific fields. Runtime memory length is 0x17ffff000 rather than base 0x80000000 or VM 0xa0000000.

## Pi 4 — actual profile inspection over SSH

Both prepared Radio profiles match their respective base profiles for kernel, DTB and ramdisk by SHA-256. Both use direct raw loads: ARM64 kernel at 0x80080000, FDT at 0x83000000, ramdisk at 0x84000000, EL3 off. Their initrd ranges match the 1590463-byte VM ramdisk. The hardware runtime range starts at 0x85500000 and matches the 793786-byte stock ramdisk length. The Pi profiles do not execute BootROM, SPL, U-Boot, the secure chain or U-Boot's overlay selection and AVB checks. Their DTBs already report green. Historical guest logs are not evidence of a new cold boot.

- RoCoUART2 uses the exact V3 kernel. C140g2 uses a different kernel from the inspected OTA. Neither uses the original boot ramdisk. The normal OTA boot kernel differs from V3, while the normal boot ramdisk is identical. The OTA recovery kernel also differs from the OTA normal kernel; this is not by itself an error.
- Both VM trees describe four A55 nodes and GIC-400 rather than six A55 plus two A75 and GICv3. Both set 242 common nodes to disabled where runtime status was absent or enabled, including PMIC, watchdog, GPIO keys and the audio DSP. This counts nodes, not independent devices. The eMMC host node remains enabled; electrical behavior is not validated. C140g2 replaces the serial node at 0x70f00000 with USB and adds virtio MMIO.
- Next evidence required: trusted corrected recovery, passive original normal/recovery traces or authoritative vendor boot documentation for actual DT selection and memory fixups, and independent validation of the recovery path. No physical installation based on QEMU success.

## Evidence IDs

SHA-256 identifiers of the firmware inputs are kept in the private evidence
record, not in this repository. Digests below refer only to test-bench builds
and model sources. `$BENCH_ROOT` is the prepared bench directory on the Pi.
`probe_uboot.py` reads the two dump digests it needs from the private file
`Local/firmware-digests.json` and stops if that file is missing or invalid.

## Follow-up: original U-Boot direct-entry test | 2026-12-26

**Partial execution, not a boot.** The preceding audit was static. This separate probe executed the unmodified V3 U-Boot payload in RAM, not a Linux kernel. No media, MCU, network or physical radio were attached. No zero-fill peripheral placeholders, exception suppression or firmware patches were used.

- Pi QEMU 11.1.4 SHA-256 `3850564871d020b1833fdd7bf18b5135f86037a74bb600233715f11fd4ecf684`, k706, TCG Cortex-A55, GICv2, 2560 MiB, EL3 off. The installed build rejected eight CPUs; both one and four CPUs reproduced the same first fault. This does not establish the actual SPL handoff state.
- From the verified V3 uboot partition, skip the 512-byte DHTB wrapper in memory and use its declared payload length 0x9c9c0. Payload SHA-256 in the private evidence record. Start address inferred from the image: 0x9f000000. QMP confirmed entry PC, first words and no block devices.
- First fault: 32-bit read, CPU0 at EL1, ELR 0x9f001720, FAR 0x327d0004, ESR 0x96000010. QEMU rejects the unmapped read. The captured hardware FDT names `/soc/syscon@327d0000` as `aon_apb_regs`. No UART output. The later invalid write at 0x32050040 occurs after exception entry; do not diagnose that as the initial fault.
- Repeat with `Emulation/QEMU/pi4/probe_uboot.py` under Linux from the Pi lab directory, feeding only the known V3 image via stdin. Select `--cpus 1` or `--cpus 4`. The probe reports the first fault, not a pass/fail verdict on boot. An empty trace is inconclusive.
- Next: verify the AON APB register semantics and reset/clock dependencies using SoC evidence, then implement and test the QEMU model. Do not force reads to succeed. No SPL, EL3, media access, AVB, DTBO selection, recovery path or kernel handoff validated here. This test does not clear the OTA recovery blocker.

## UMS512 AON APB clock gate experiment | 2026-12-26

The runtime FDT symbol `aon_apb_regs` selects `/soc/syscon@327d0000`, size 64 KiB.
Seven 32-bit clock gate masks (100 named bits) cross-checked against the Linux
[UMS512 clock driver](https://github.com/torvalds/linux/blob/master/drivers/clk/sprd/ums512-clk.c),
`ums512_aon_gate`, source SHA-256 `047efa9471599f0d5e62cf2ee7bc43fac2617bdf2d98e7c211fa6ad2e6a987ba`.
The model is opt-in (`aon-gates=on`), independent of the generic syscon fallback.
Only base read/write and SET / CLEAR writes are supported for known gates. Unknown
bits, other offsets and alias reads are rejected by lab policy, not a claim about silicon.
Initial all-off latch state is a modelling assumption, not a measured reset or SPL handoff.
The model does not propagate these gates to actual timers or implement reset controls.

Pi lab directory: `$BENCH_ROOT`. The Pi uses a different K706 board variant
from the portable tree. The same machine option and device were integrated into the Pi
variant, built separately (`aon-apb/qemu-aon`, SHA-256
`022714a7c342e54f73fef8c5d87e8353f7a3768c2f5d94a840528b3a9c1b57e9`).
Only the Pi variant was compiled and run. The launcher and standard QEMU binary are unchanged.
Use `python3 -B aon-apb/check_aon_gates.py` from the lab directory on an idle Pi.
Run `python3 -B aon-apb/probe_uboot.py --aon-gates --cpus 4` with the V3 U-Boot dump on stdin.

QTest passed: each bit set and cleared, direct replacement, bank isolation, machine reset,
unknown-bit refusal without corruption, unknown register, unsupported bank and alias read.
Control: same candidate without the option faults on the original read at 0x327d0004.
With one and four CPUs, the unchanged V3 payload completed these eight writes:

```
AON APB +0x0004: 00000000 -> 00000020 (latch only)
AON APB +0x0018: 00000000 -> 00000008 (latch only)
AON APB +0x0008: 00000000 -> 01c00000 (latch only)
AON APB +0x0018: 00000008 -> 00000e08 (latch only)
AON APB +0x0004: 00000020 -> 00000030 (latch only)
AON APB +0x0018: 00000e08 -> 00000e0c (latch only)
AON APB +0x0004: 00000030 -> 00000070 (latch only)
AON APB +0x0018: 00000e0c -> 00000e1c (latch only)
```

The resulting gates correspond to AP and AON system clocks, AP timers 0–2, the AON timer
and their RTC gates. The next first fault is a 32-bit write at 0x32610000, ELR 0x9f001800,
ESR 0x96000050. Do not infer the target peripheral from proximity. No UART output or
boot completion. This is a register-level experiment, not evidence of safe installation.

## Identification of 0x32610000 — APCPUTS0

The SharkL5Pro [chipram map](https://github.com/copslock/sprd_bsp_bootloader_chipram/blob/3114181e8418a7e68d44f5b73f40146a20324330/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/hardware.h#L88) and [U-Boot map](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/hardware.h#L88-L169)
define `SPRD_APCPUTS0_PHYS` at 0x32610000. Reference [timer_init](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/cpu/armv8/sharkl5pro/timer.c#L57-L87)
performs the same eight AON APB updates observed in the V3 test, then writes 1 to
`SPRD_APCPUTS0_BASE` to enable the timestamp clock output to the ARM architectural timer.
The reference BSP is not asserted to be the exact K706 build. In the V3 payload the words
at 0x9f0017f8 through 0x9f001808 decode to `mov x0,#0x32610000; mov w1,#1; str w1,[x0]; mov w0,#0; ret`.
The 32-bit store is at the recorded ELR 0x9f001800. This is distinct from SYSCNT at 0x322e0000.

The [AON header](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/aon_apb.h#L233-L309) lists TS0 clock enable and soft reset
as bit 17 of their respective registers. The experimental EB1 value 0x70 leaves bit 17
clear. The required state on entry, reset defaults, readback, other offsets and counter
behavior are not established. Do not force a successful write or assume the QEMU
architectural counter is already gated. No emulator or target changes in this step.

## APCPUTS0 gate dependency | 2026-12-26

Experimental opt-in for TCG: `aon-gates=on,apcputs0=on`. Only the word at
0x32610000 is mapped. EB1[17] controls availability and RST1[17] holds TS0 in
reset. Direct/SET/CLEAR writes are supported. The observed U-Boot write of 1
requests a QEMU clock output at the board's nominal 26 MHz. Its rate is visible
in QOM as `ts0-output-hz`. This is **not** a connection to the CPU generic timer:
no change to CNTFRQ, physical/virtual counter progress or interrupt timing is claimed.

The SharkL5Pro headers identify the bits; reset defaults and SPL handoff are not
established. No explicit enable was found in the reference chipram SharkL5Pro
MCU and chip configuration units or common timer source inspected. Gate-off bus
error, retained request across gate changes, write 0 to stop, reset clearing the
request and refusal of undocumented reads/values are lab policies, not silicon evidence.

Pi test binary `ts0/qemu-ts0` SHA256 `424536f53f0e519bd511099d72d2e2d45b0586a414987108cb3786761c38986a`.
From the Pi lab root run `python3 -B ts0/check_aon_gates.py --ts0`.
QTest passed the 100 gate checks as well as TS0 enable, gate drop/re-enable,
unknown bits/readback, separate stop request, soft reset and machine reset.
The old AON-only regression also passed. Pi variant compiled; portable variant
updated but not separately compiled.

Direct-entry V3, no disks or networking, no UART bytes, one and four CPUs:

| Probe option | EB1 before store | First fault | ELR |
|---|---|---|---|
| `--ts0 off` | 0x00000070 | TS0 write rejected at 0x32610000 | 0x9f001800 |
| `--ts0 on` | 0x00020070 | AP APB read at 0x71000000 | 0x9f03afe0 |

Both options set synthetic initial conditions on purpose. Use the TS0 probe with
V3 on stdin, not the standard launcher. The second case only locates a possible
next dependency: runtime FDT symbol `ap_apb_regs`, reference `SPRD_APBREG_PHYS`.
It is not evidence of a physical cold boot, successful timer operation or flash safety.

## First AP APB access: UART1 console clock

In the synthetic TS0-on run the fault at 0x9f03afe0 is a 32-bit load from
0x71000000 (AP APB EB), not an access to UART data. The V3 instruction pair at
0x9f03afd4 addresses the port table at 0x9f090b60. The selected record at offset
0x20 contains UART1 base 0x70100000, AP APB 0x71000000 and mask 0x00008000.
The following instructions would OR bit 15 into EB, then write 0x1c and 0xe1
to UART1 offsets 0x18 and 0x24. These writes are static predictions, not observed
transactions. The runtime DT names `ap_apb_regs`, assigns serial1 to this port
and specifies ttyS1 at 115200n8. UART1 soft reset is a distinct bit (14 in RST).

References: [SharkL5Pro AP APB definitions](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/ap_apb.h#L16-L68),
[Spreadtrum serial init](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/drivers/serial/serial_sprd.c#L32-L64). No QEMU changes.

## AP APB EB/RST and first serial banner | 2026-12-26

Isolated Pi variant `ap-apb/qemu-ap`, SHA-256 `d12f5f8f73d32e23e54f9e39dfeb100636c941ca29beaab56b94473debb16ba5`.
The portable source tree has the equivalent changes but was not separately built.
Opt-in `ap-apb=on` maps 64 KiB at 0x71000000; EB covers 32 bits and RST 23 bits
per [SharkL5Pro register definitions](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/ap_apb.h#L16-L81). Direct writes and SET/CLEAR aliases
are supported. RST reserved bits, misc control, alias reads and unknown offsets are rejected.
UART gates use EB[14..16] and resets RST[13..15]. Other fields are state only.
Lab assumptions: zero initial EB and RST, register retention while gated, blocked MMIO
when gated or in reset, full RX timeout restart, active-high reset clearing FIFO and
configuration. Serial TX drains immediately; no claim about physical baud or pin timing.

From `$BENCH_ROOT`, `python3 -B ap-apb/check_aon_gates.py --ap-apb`
passed 55 AP register bit tests, all three UART gate/reset/isolation checks, invalid
access tests, 100 AON gate tests and TS0 regression. The same lab directory contains
`ap-apb/probe_uboot.py`; use `--ap-apb --ts0 on` or `--ap-apb --ts0 off` and feed
the known unmodified V3 image via stdin. No storage device or physical UART attached.

TCG with 1 and 4 CPUs: TS0 off still faults at 0x32610000 without serial output.
With the **synthetic** TS0-on handoff the guest writes EB 0x8000, UART1 LCR 0x1c,
CLKD0 0xe1, then EB 0x8200 (I2C0 enabled). The UART1 banner matches an archived
V3 U-Boot log line byte for byte:

```
U-Boot 2015.07 (Oct 16 2026 - 18:07:03 +0800)SHARKL5PRO
```

The first invalid read is I2C0 at 0x70300000, ELR 0x9f035f5c. The guest prints
`I2C:` followed by the abort handler. Device tree compatible: `sprd,sharkl5pro-i2c`.
This confirms the serial initialization path only, not a complete boot or flash safety.

## SharkL5Pro I2C0 polling master | 2026-12-26

Experimental `i2c0=on` requires `ap-apb=on`. DT: 0x70300000, 256 bytes,
SPI 11, nominal 100 kHz. Clock and reset use EB[9] and RST[8]. References:
[SharkL5Pro bus table](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/i2c/sprd_i2c.h#L1-L65),
[U-Boot R8P0 driver](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/drivers/i2c/sprd_i2c_v3.c#L20-L440) and
[Linux SPRD I2C](https://raw.githubusercontent.com/torvalds/linux/master/drivers/i2c/busses/i2c-sprd.c). FIFO capacity 15 follows the reference boot driver,
not a measurement. Approximate byte timing uses a nominal 26 MHz source.
Implements 7-bit polling, direct QEMU bus ACK/NACK, START/held bus/repeated
START/STOP, completion IRQ, FIFO reset and gate/reset behavior. No DMA, high speed,
wire-level timing, clock stretching, arbitration or live migration. IRQ routing
is wired, not end-to-end verified with Linux. No K706 peripherals added.

Pi build `i2c0/qemu-i2c0` SHA256 `580c13a82ff65456281bc7343c97215b5b8da9b125bc3593d6afc14497a91ef3`.
Only the Pi variant compiled. From `$BENCH_ROOT` run
`python3 -B i2c0/check_aon_gates.py --i2c0`. QTest passed gating, reset during
transfer, FIFO refill/drain, virtual time, NACK at 0x08/0x1c/0x20, and a separate
RAM-only EEPROM at 0x50 for ACK, write and repeated-start readback. The fixture
is never attached during boot. AON, TS0, AP APB and UART regressions also passed.

V3 direct entry, no disks: `i2c0/probe_uboot.py --i2c0 --ts0 on` with V3 stdin.
With one and four CPUs, observed CTL 0x82002, DVD0 0x33004c, DVD1 zero, STA0 104,
FIFO reset, CTL 0x82006 and clock off. UART1 prints `i2c0, sprd_i2c_init() freq=100000`
matching the archived log, then `ready`. No peripheral transfer occurred in this
initialization path. Next: `Chipram magic wrong , ddr data may be broken` followed
by an unmapped write to 0x7f8edfe0, ELR 0x9f0035ac. The warning was not found in
the V3 log. Investigate the missing SPL handoff before adjusting the memory map;
no proof of a physical DDR fault. With TS0 off both runs still stop at 0x32610000.

## V3 SPL DDR handoff | 2026-12-26

**Partial execution only.** The probe tests the data contract, not BootROM,
DDR training, the complete SPL, image loading, authentication, secure stages or
Android boot. The physical number and sizes of ranks are unknown. No disks,
network, peripherals on I2C0 or radio attached. No OEM image edits. The same
4 MiB SHA256 was verified for the V3 boot0 and boot1 dumps:
in the private evidence record.

### Producer and consumer

Offsets below refer to payloads after 512-byte headers. The BSS layout comes
from V3 instructions, not a native C struct inferred from public headers.
The `spl-scratch=on` option (off by default; TCG, EL3 off) backs a lab code/BSS
window at 0xd000 and an eight-byte capacity mirror at 0x3000. The probe loads
the original 0xf0b0 SPL bytes, supplies only the rank count and two raw sizes
at SPL+0xf3e0 offsets 20, 24, 32 (LE32, LE64, LE64), and loads V3 U-Boot at
0x9f000000. The harness at 0x81000000 provides a stack, calls SPL+0x79b8,
sets X20 to the test entry, and enters SPL+0x9914. This is an explicit
experiment, not evidence that X20 targets that image on the real device.

- SPL+0x79b8 writes the rank fields at 0x82000000, subtracts 4096 bytes
  from the last populated rank, and mirrors the raw total to 0x3000/0x3004.
- SPL+0x9914 selects mode 0x104, calls SPL+0x708 and branches through X20.
  The helper writes magic 0x43454e56 at offset 0 and mode at 4, clears the
  temporary total at 8 and the field at 28. QMP verified zero output areas
  before execution and the complete 64-byte descriptor after execution.
- U-Boot 0x9f003524 checks the marker and reads the count at offset 32
  and 64-bit sizes at 40 and 48. It records 0x17ffff000 at 0x9f08c930,
  matching the runtime DT RAM length; the raw mirror is 0x180000000.
  The valid path also sets a 512 MiB working size at X18 offset 136.
  Without the marker it skips that store and later faults below DRAM.
- The UART `DRAM:  1 GiB` is a different quantity. Code at 0x9f0035a0
  sets two 512 MiB windows at 0x80000000 and 0x180000000; code at
  0x9f002d54 sums their sizes for display. All six archived V3 banner
  sequences contain `1 GiB` after I2C initialization, not the full UART prefix.
  This is not a measurement of rank geometry.

### Pi 4 reproduction and controls

Pi variant only, QEMU 11.1.4 SHA256
`89f5e96a5e45013b291c6adbda8d122792f852553c5196471e13454d53925823`.
From `$BENCH_ROOT`, use `python3 -B chipram/probe_uboot.py
--chipram 2+4 --ts0 on --cpus 4`. Feed the known V3 1 MiB U-Boot dump
followed immediately by the V3 4 MiB boot0 dump on stdin. For `empty`, feed
only U-Boot. The probe uses a sparse `reserve=off` backend, no preallocation,
a short execution window and a timeout. The Pi cannot back all 6 GiB in RAM;
this is not a configuration for memory stress testing or prolonged boot.
The original I2C0 binary and Android profiles were not replaced.

All 12 runs used the same RAM extent, an empty I2C bus and one or four CPUs.
The first faults below were observed in both CPU configurations.

| Rank hypothesis (GiB) | TS0 | UART1 | First fault | ELR |
|---|---|---|---|---|
| `empty` | on | Chipram magic wrong | 0x7f8edfe0 | 0x9f0035ac |
| `2+4`, `4+2`, `3+3`, `6` | on | DRAM: 1 GiB | 0x32050040 | 0x9f0018b4 |
| `2+4` | off | silent | 0x32610000 | 0x9f001800 |

Next blocker: a 32-bit store of 26 to AON timer channel 2 LOAD_LO.
The V3 routine at 0x9f0018a4 multiplies microseconds by 26, sets RUN in
CTL at 0x32050050, polls SHDW_LO at 0x32050058, then clears RUN. This is
consistent with the [SharkL5Pro delay driver](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/cpu/armv8/sharkl5pro/timer.c)
and [R4P0 register definitions](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/timer_reg_r4p0.h).
The runtime DT names channels 0 and 1, not 2. Timer 2 remains unmapped;
no synthetic zero reads, skipped delays or suppressed faults.

## Host maintenance: AOSP WSL 2 disk compaction | 2026-12-26

After removing 19.8 GiB of regenerable Soong intermediates from
`/aosp/out/soong/.intermediates`, the stopped `ROCO-Q39-A72` distribution
was compacted with `wsl.exe --manage ROCO-Q39-A72 --compact` (exit code 0).
The VHDX shrank from 105.35 GiB to 86.35 GiB, a reduction of 19.00 GiB
(20,398,997,504 bytes). Windows reported 137.61 GB free on C: afterward.
The cleanup and compaction figures describe the same space at different
layers and must not be added together.

The distribution remained registered and stopped. This was host storage
maintenance only; no post-compaction build or K706 boot test was performed.

## AON R4P0 timer 2 | 2026-12-27

The previous Pi build reproduced FAR 0x32050040 at ELR 0x9f0018b4 before
this change. The new `aon-tmr2=on` machine option requires AON gates and
rejects KVM. It is off by default. The Pi variant was compiled and tested;
no Android launcher or OEM image was changed.

The polling subset maps LOAD_LO, VALUE_LO, CTL and SHDW_LO at 0x32050040,
0x32050048, 0x32050050 and 0x32050058. A RUN rising edge starts a 32-bit
26 MHz one-shot. Countdown uses QEMU virtual time with fractional tick
retention. Zero persists until reloaded and software clears RUN. No IRQ,
periodic mode, 64-bit pair or high-word support. The [SharkL5Pro AON header](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/aon_apb.h)
identifies EB1 bit 6, RTC_EB bit 4 and RST1 bit 6. Requiring both enables,
freezing across gate loss, blocking gated accesses, reload semantics and
immediate shadow visibility are assumptions, not measurements on the radio.

Pi lab binary `tmr2/qemu-tmr2` SHA256
`6991a641193ab2459fe2065b55a6c1f9fb2094b62f0ca3556db18cb4641e7054`.
From the Pi lab root run `python3 -B tmr2/check_aon_gates.py --tmr2`, then
repeat separately with `--ap-apb` and `--i2c0`. The 38/39 ns tick boundary,
999/1000 ns and 9999/10000 ns expiry, full-width load, gate pause/resume,
soft and machine resets, invalid accesses and earlier controller tests passed.

Repeat the previous SPL matrix using `tmr2/probe_uboot.py` with `--tmr2`.
The probe separately captures the first exception even beyond its trace prefix.
All 12 trials used diskless TCG with one or four CPUs. The four controls kept
FAR 0x7f8edfe0 (empty) or 0x32610000 (TS0 off). All eight TS0-on SPL runs
verified the DDR sum, printed the shutdown flag and reached a warning in
`pmic_efuse.c` line 160. No data abort was observed within 5.4 seconds.
This is neither a full boot nor proof of a permanent stall.

Next investigation: U-Boot at 0x9f02e5ac polls bit 2 of PMIC 0x32120314 via
ADI, with a 3000-tick timeout. Saved links included 0x9f02e5b8; the outer
caller changed between samples. The archived V3 log contains six shutdown
flag messages but no matching line-160 warning. Check ADI/PMIC transaction
semantics before attributing a cause. No forced ready bits or delay bypass.

## SC2730 eFuse status bit 2 investigation | 2026-12-27

The V3 runtime DT identifies the ADI PMIC as SC2730 and its eFuse node at
0x300. The [reference PMIC driver](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/drivers/misc/pmic_efuse.c)
names STATUS[2] `BIT_STANDBY_BUSY`, but its SC2730 path tests the inverted
value. V3 at 0x9f02e5b8 likewise loops while bit 2 is **zero**. This is the
pre-read condition, distinct from STATUS[4] (normal read complete). The
MODE_CTRL write of 4 at 0x32120310 clears a read flag; it is not a direct
write to STATUS at 0x32120314. Physical transition timing is not established.

Reproduction: add `--adi-trace` to the diskless `--tmr2 --chipram 2+4
--ts0 on` probe with the previous V3 stdin. The new option monitors QEMU
memory-region events in memory for up to 7.5 s, stopping on the first fault.
It changes no device state. Counts vary with scheduling and trace overhead.

| CPUs | STATUS replies | Bit 2 set | Block selections | DATA_RD requests | Line-160 warnings |
|---:|---:|---:|---:|---:|---:|
| 1 | 102974 | 0 | 0 | 0 | 2 |
| 4 | 101284 | 0 | 0 | 0 | 2 |

Both runs show two sequences: MODULE_EN at 0x32121808 set to 0x40,
MODE_CTRL set to 4, repeated ADI requests for STATUS, then MODULE_EN cleared.
Every RD_DATA response was 0x00c50000: the expected address echo and a zero
16-bit payload, not a busy ADI transport. The Pi model stores PMIC register
writes and implements the watchdog but no eFuse status transitions. The
failure is in that emulation, not evidence of bad physical fuses. No OTP
values were supplied, read or programmed. Do not force readiness.

After two timeouts, both runs faulted on the AON CHIP_ID0 read at FAR
0x327d00e0, ELR 0x9f0027d8. This is a separate unsupported register, not
the cause of the eFuse warnings. These runs did not establish full boot.

## SC2730 synthetic read model | 2026-12-27

Tested on Pi 4, diskless single-thread TCG, isolated QEMU 11.1.4 build
`efuse/qemu-efuse`, SHA-256
`afc3c70608006d75ff3a6480748b8af1cea31c630376d7ded495b30536c54fea`.
The previous timer binary and Android launch profiles are not replaced.
The PMIC model is opt-in (`pmic-reset=on`, `sprd-adi.efs-lab=on`).

The [Linux SC27xx driver](https://github.com/torvalds/linux/blob/master/drivers/nvmem/sc27xx-efuse.c)
and V3 transactions support a 32-block, 16-bit read interface. The test
fixture implements only the polling path. Offsets are relative to the PMIC
window at 0x32120000. MODULE_EN 0x1808 bit 6 starts the wake interval.
STATUS 0x314 becomes STANDBY (0x04). With an index at 0x30c, MODE 0x310
command 2 enters BUSY (0x02); completion sets STANDBY and DONE (0x14) and
publishes a synthetic word at DATA_RD 0x304. Command 4 clears DONE. Power
loss or reset cancels pending work. Programming and data/status writes are
rejected. No physical OTP access, firmware patch or factory data is involved.

The 1 ms wake interval, 0.5 ms read interval, BUSY behavior and synthetic
words are model choices, not measurements. Transitions follow virtual time,
not poll counts. This tests transaction sequencing, not calibration accuracy.

| Mode | vCPUs | STATUS responses | Standby | Done | Index writes | Data requests | Line-160 warnings |
|---|---:|---:|---:|---:|---:|---:|---:|
| off | 4 | 100238 | 0 | 0 | 0 | 0 | 2 |
| no-standby | 4 | 100057 | 0 | 0 | 0 | 0 | 2 |
| no-data | 4 | 102363 | 2 | 0 | 2 | 0 | 2 |
| synthetic | 1 | 4 | 4 | 2 | 2 | 2 | 0 |
| synthetic | 4 | 4 | 4 | 2 | 2 | 2 | 0 |

These are sample counts, not timing criteria. Both successful runs had two
DATA_RD responses with correct address echoes. All five runs verified the
SPL snapshot and DDR sum and stopped at the same unsupported AON CHIP_ID0
read (FAR 0x327d00e0, ELR 0x9f0027d8). No full boot. TS0 off and empty
handoff controls stopped earlier at 0x32610000 and 0x7f8edfe0 respectively,
without eFuse requests. The UART warning alone cannot distinguish a failure
to enter standby from a failure to finish the read.

Rebuild only in an idle, provisioned Pi lab with the previous timer tree.
Set PI4 to the staged copy of Emulation/QEMU/pi4. Use a fresh directory;
the patch targets the Pi lab sources, not the upstream QEMU tree.

```bash
set -eu
cd "$BENCH_ROOT"
umask 077
mkdir efuse
cp -r tmr2/include efuse/
mkdir -p efuse/include/hw/misc
cp tmr2/{k706.c,sprd_glb.c,sprd_uart.c,sprd_i2c.c,build.py} efuse/
cp objects/hw/misc/sprd_adi.c efuse/
cp objects/include/hw/misc/sprd_adi.h efuse/include/hw/misc/
patch --fuzz=0 -d efuse -p1 < "$PI4/sc2730-efuse.patch"
cp "$PI4"/{probe_uboot.py,check_aon_gates.py} efuse/
export LD_LIBRARY_PATH="$PWD/gl140/deps/usr/lib/aarch64-linux-gnu:$PWD/K13-gpu/runtime/usr/lib/aarch64-linux-gnu"
nice -n 10 python3 -B efuse/build.py
python3 -B efuse/check_aon_gates.py --efuse
python3 -B efuse/check_aon_gates.py --efuse --ap-apb
python3 -B efuse/check_aon_gates.py --efuse --i2c0
```

QTest passed all 32 words and address echoes, both deadline boundaries,
invalid accesses, power loss and reset during a read. AON, timer, TS0,
AP APB/UART and I2C0 regression checks passed on the same build.
For the guest probe use the same V3 stdin as the timer experiment with
`python3 -B efuse/probe_uboot.py --efuse synthetic --chipram 2+4 --ts0 on --cpus 4`.
Replace synthetic with off, no-standby or no-data for controls. The option
includes the timer and ADI monitor; the monitor reports counts, not fuse words.

## AON IDs and V3 pin write trace | 2026-12-27

Isolated Pi build `pinlab/qemu-pinlab` (11.1.4), SHA-256
`c0904f6a3c67649ce55f133d0b2707d58b279e3119b84aa4c34d6d94e462d9b3`.
Starting with the previous efuse lab, copy its build inputs to a new pinlab
directory and replace `efuse` with `pinlab` in the copied build recipe.
Use the updated sprd_glb.c and both Pi probe scripts; port only the pin-trace
machine option and mapping from k706.c to the Pi-specific board source.
Do not replace the Pi board with the generic source. Run the recipe with the
same library environment as the eFuse build. No VM disks or network attached.

The V3 call at 0x9f00288c passes two null output pointers. The callee still
reads CHIP_ID0, CHIP_ID1 and VER_ID at AON +0xe0, +0xe4 and +0xf8. It does
not store the classification at this call site. The register offsets agree
with the SharkL5Pro header cited above. The separate +0xfc is not supported.
Two synthetic vectors (one recognized by the comparison, one arbitrary)
are for control-flow testing only. Neither establishes the actual silicon ID.
On 1 and 4 vCPUs both reach the same unmapped pin write at 0x3245001c,
ELR 0x9f003bc4. With the ID model disabled the +0xe0 abort returns.

The runtime DT identifies `sprd,sharkl5Pro-pinctrl` at 0x32450000. The V3
loop starting at 0x9f003bb0 copies 342 pairs from payload +0x74300. Only
aligned writes in offsets 0x004..0x2c4 and 0x434..0x6c4 are observed.
No pin effects, readback, persistent state or physical I/O are implemented.
The probe verifies the exact values and order against the supplied payload
in RAM, without exporting the table. With trace enabled both test-a (4 CPUs)
and test-b (1 CPU) matched all 342 writes and produced four ADI data replies
with no line-160 warning. The UART reached regulator setup. The next observed
wait at 0x9f003ca4 tests bit 15 of PMIC +0x1bd0 via ADI. Over the bounded
windows there were 152249 and 163586 replies respectively, none with bit 15
set. Do not force the bit; establish PMIC behavior next. No complete boot.

From the Pi lab root, run `python3 -B pinlab/check_aon_gates.py --aon-id on
--pin-trace`. Repeat without pin trace with `--aon-id off`, `--aon-id on
--ap-apb` and `--aon-id on --i2c0`. All passed including rejection of reads
and out-of-window pin writes. With the previous V3 stdin, use `python3 -B
pinlab/probe_uboot.py --chipram 2+4 --ts0 on --cpus 4 --efuse synthetic
--aon-id test-a --pin-trace`. Omit pin trace, then select --aon-id off
for the two independent controls.

## SC2730 PWR_WR_PROT_VALUE | 2026-12-27

The SC2730 [register base](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/include/power/sprd_pmic/sc2730_reg_base.h),
[register definitions](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/include/power/sprd_pmic/__regs_ana_sc2730_glb.h#L1952-L1955)
and [regulator driver](https://github.com/copslock/sprd_bsp_bootloader_u-boot15/blob/5b7db755595e98828727cbac83bc2d5aaa926421/drivers/power/regulator_2730.c#L425) identify
PMIC +0x1bd0 as ANA_GLB PWR_WR_PROT_VALUE (global offset 0x03d0),
not a voltage-ready status. V3 polls bit 15 at 0x9f003ca4. The experiment
implements the observed digital handshake only. A matching 15-bit request
produces an immediate read-only acknowledgement; any other request, including
zero, revokes it. Only POWER_PD_SW (+0x181c) is gated. Readback of the low
bits, immediacy and exact protection scope are assumptions, not measurements.
No analogue rail, storage or hardware power effects. Disabled by default.

Pi build `wrprot/qemu-wrprot` SHA-256
`b2d8cd2e1b2ddb3b26fe266be867d6d6888503c1d1f731c08a622e12d41e5d91`.
From the idle Pi lab root with the preceding pinlab inputs and PI4 set to
the staged scripts/patch directory, use a fresh directory:

```bash
set -eu
umask 077
mkdir wrprot
cp -r pinlab/include wrprot/
cp pinlab/{k706.c,sprd_glb.c,sprd_uart.c,sprd_i2c.c,sprd_adi.c,build.py} wrprot/
patch --fuzz=0 -d wrprot -p1 < "$PI4/sc2730-pwr-prot.patch"
cp "$PI4"/{probe_uboot.py,check_aon_gates.py} wrprot/
export LD_LIBRARY_PATH="$PWD/gl140/deps/usr/lib/aarch64-linux-gnu:$PWD/K13-gpu/runtime/usr/lib/aarch64-linux-gnu"
nice -n 10 python3 -B wrprot/build.py
python3 -B wrprot/check_aon_gates.py --aon-id on --pin-trace --pwr-prot on
python3 -B wrprot/check_aon_gates.py --aon-id on --pin-trace --pwr-prot off
```

QTest passed wrong requests, non-writable bit 15, direct and ADI reads,
address echo, adjacent registers, protected writes, relock, reset and the
storage control. AON, timer, eFuse and pin checks passed. Additional runs
with `--aon-id on --pwr-prot on` plus `--ap-apb` or `--i2c0` passed.

Repeat the previous guest probe from `wrprot` with `--pwr-prot on` or
`--pwr-prot off` and the same V3 stdin. Both enabled trials (4 CPUs/test-a,
1 CPU/test-b) wrote 0x6e7f twice, read 0xee7f once, wrote zero to POWER_PD_SW
and cleared PWR_WR_PROT_VALUE. The disabled 4 CPU/test-a control read 0x6e7f
156962 times without bit 15 or the subsequent POWER_PD_SW access in the
sample window. No ADI echo errors or line-160 warnings; all 342 pin writes
matched in all three runs. No guest disks. Both enabled runs stopped on the
next unimplemented read: AON_APB_FREQ_CTRL at FAR 0x327d0400, ELR 0x9f001fa8.
This is not a full boot or evidence of physical power sequencing.

## AON_APB_FREQ_CTRL and AON_APB_CLK_SEL | 2026-12-27

Diskless Pi 4 TCG lab, QEMU 11.1.4 `aonfreq/qemu-aonfreq`, SHA-256
`1a3acc88da16ff191160436aecf22c71e85c0deb1fad37df3f2528ca86a90d67`.
The SharkL5Pro AON APB header cited above defines IDLE_EN at bit 0,
FREQ_CTRL_EN at bit 1 and MASTER_BUSY at bits 7:2 of +0x400. The V3
instructions at 0x9f001fa8..0x9f001fb8 read, OR with 1 and write back.
At 0x9f001fc4 the guest writes zero to +0x080 (LP_SEL bits 2:0).
This is evidence of an idle request, not an observed change in Hz.

Both registers are opt-in and direct 32-bit only. The two enable bits and
selector are separate zero-reset latches. A fixed read-only MASTER_BUSY
input and zero reset values are lab assumptions. No dynamic bus contention,
clock rate changes, SET/CLR aliases or physical power effects are modeled.
Other bits reject writes. AON VMState v4 adds the latches, with zero initial
values for older streams. Live migration has not been tested.

| Mode | CPUs / ID | Observed transactions | First rejected address / ELR |
|---|---|---|---|
| off | 4 / test-a | none | 0x327d0400 / 0x9f001fa8 |
| ctrl | 4 / test-a | +0x400: 0 to 1 | 0x327d0080 / 0x9f001fc4 |
| pair | 4 / test-a | +0x400: 0 to 1; +0x080: 0 | 0x327d028c / 0x9f001fd4 |
| pair | 1 / test-b | +0x400: 0x54 to 0x55; +0x080: 0 | 0x327d028c / 0x9f001fd4 |

All four runs verified the SPL descriptor, DDR sum and 342 pin writes,
with PMIC acknowledgement and no eFuse line-160 warning. Next unsupported
read: APCPU_CLUSTER_ATB_LPC_CTRL. Full boot remains unverified.

Rebuild in a fresh `aonfreq` directory with the preceding `wrprot` sources
and include tree. Replace `wrprot` with `aonfreq` in its copied build recipe,
use the updated sprd_glb.c and both probe scripts, and build from the lab
root with the previous library environment. Run `python3 -B
aonfreq/check_aon_gates.py --aon-id on --pwr-prot on --aon-freq pair
--pin-trace`. The off, ctrl and pair QTests covered all enable and selector
values, busy inputs 0, 21 and 63, reserved bits, aliases, isolation and
reset. Separate pair regressions with --ap-apb and --i2c0 passed.
Use the preceding V3 stdin and `python3 -B aonfreq/probe_uboot.py --chipram
2+4 --ts0 on --cpus 4 --efuse synthetic --aon-id test-a --pin-trace
--pwr-prot on --aon-freq pair`. For the nonzero control use --cpus 1,
--aon-id test-b and --master-busy 21.

## APCPU cluster low-power control | 2026-12-27

Diskless Pi 4 TCG build `clusterlpc/qemu-clusterlpc` (QEMU 11.1.4), SHA-256
`50b8adb5e9774fce284ae90eab079c161da4e37c4d4e762c0ffd9489f00e6a8f`.
The SharkL5Pro AON APB definitions give ATB, APB, GIC and SCU the same
LP_EB bit 0 and LP_NUM field at bits 16:1. V3 reads ATB at 0x9f001fd4,
ORs with 1 and writes at 0x9f001fe4. The next three pairs follow the same
pattern through 0x9f002038. Offsets in access order: 0x28c, 0x290, 0x294,
0x320. Four independent direct word registers are opt-in. SET/CLR aliases
and reserved writes are rejected. LP_NUM at reset is a test input, not a
measured handoff. No electrical power, idle latency or GIC effects modeled.
AON VMState v5 includes the latches; migration has not been exercised.

| Mode | CPUs / ID | Observed read to write | Next fault FAR / ELR |
|---|---|---|---|
| off | 4 / test-a | none | 0x327d028c / 0x9f001fd4 |
| atb | 4 / test-a | 0x1fffe to 0x1ffff | 0x327d0290 / 0x9f001ff0 |
| all | 4 / test-a | 0 to 1 on all four | 0x327d0284 / 0x9f002044 |
| all | 1 / test-b | 0xaaaa to 0xaaab on all four | 0x327d0284 / 0x9f002044 |

The probe checked each read and write in order. DDR, 342 pin writes and
frequency controls passed; PMIC acknowledged, no line-160 warnings. Next
unsupported read: APCPU_DEBUG_PWR_LP_CTRL, not a complete boot.

Rebuild using a fresh clusterlpc directory with aonfreq inputs and include
tree. Replace aonfreq with clusterlpc in the copied recipe, stage the new
sprd_glb.c and both scripts, and use the previous library environment. Run
`python3 -B clusterlpc/check_aon_gates.py --aon-id on --pwr-prot on --aon-freq pair --cluster-lpc all --pin-trace`.
QTests passed for off, atb and all, including LP_NUM extremes, independent
readback, invalid accesses and reset. AP APB and I2C0 were tested separately
in place of --pin-trace. Repeat the preceding guest command from clusterlpc
with `--cluster-lpc all --lp-num 0`. For the one-CPU test-b use 21845;
for the ATB-only control use `--cluster-lpc atb --lp-num 65535`.

## APCPU_DEBUG_PWR_LP_CTRL | 2026-12-27

Isolated Pi 4 TCG build `debuglpc/qemu-debuglpc` (11.1.4), SHA-256
`b7ef41a22b05115167741f980f0463361d96ca2eae5604a2eede9f9155e829c2`.
V3 reads AON +0x284 at 0x9f002044, ORs with 1 and writes at 0x9f002054.
The SharkL5Pro header gives DEBUG_PWR, GIC_COL, GIC600_GIC and DDR_AB the
same LP_EB bit 0 and LP_NUM bits 16:1. The independent controls at +0x284,
+0x288, +0x298 and +0x324 follow the four earlier cluster controls. They
are off by default. Initial LP_NUM is a synthetic input. No electrical,
clock, interrupt or debug interface behavior is inferred. AON VMState v6
adds four words; migration has not been tested.

| Mode | CPUs / ID | Observed DEBUG_PWR | Next fault FAR / ELR |
|---|---|---|---|
| off | 4 / test-a | rejected | 0x327d0284 / 0x9f002044 |
| power | 4 / test-a | 0x1fffe to 0x1ffff | 0x327d0288 / 0x9f002060 |
| group | 4 / test-a | 0 to 1 | 0x327d0300 / 0x9f0020b4 |
| group | 1 / test-b | 0xaaaa to 0xaaab | 0x327d0300 / 0x9f0020b4 |

All diskless probes verified ordered reads and writes, DDR, all 342 pin
writes and the AON frequency sequence, with PMIC acknowledgement and no
line-160 warnings. Next read: APCPU_TOP_MTX_M0_LPC_CTRL; boot incomplete.

Use a fresh debuglpc directory with clusterlpc inputs and include tree,
replace clusterlpc with debuglpc in the build recipe and stage the updated
sprd_glb.c and both scripts. Build with the previous library environment.
Repeat the preceding clusterlpc commands from debuglpc with --cluster-lpc all
and add --debug-lpc off, power or group. Use --lp-num 65535 for power,
0 for the first group trial and 21845 for the one-CPU test-b trial. QTest
passed reset, bit boundaries, rejected aliases and reserved writes, bank
isolation, pin checks and separate AP APB and I2C0 regressions.

## APCPU_TOP_MTX_M0_LPC_CTRL | 2026-12-27

Diskless Pi 4 TCG build `topmtx/qemu-topmtx` (QEMU 11.1.4), SHA-256
`bcec5ac366c79ccd047bc0146497e59a176f9a8c2090e5e4c85e830c7f53bd56`.
Unlike the earlier LPCs, AON +0x300 has nine enables (M0..M3, S0..S3,
main) in bits 8:0 and a 16-bit LP_NUM in bits 24:9. V3 at 0x9f0020b4
reads the word, ORs with 0x1ff and writes it at 0x9f0020c4. The model is
opt-in and supports direct word accesses only. The initial LP_NUM is a
synthetic input. No interconnect timing or power effects are modeled.
VMState v7 adds the latch. Live migration has not been tested.

| Mode | CPUs / ID | Observed read to write | First fault FAR / ELR |
|---|---|---|---|
| off | 4 / test-a | rejected | 0x327d0300 / 0x9f0020b4 |
| on | 4 / test-a | 0x00000000 to 0x000001ff | 0x327d0388 / 0x9f0020d0 |
| on | 1 / test-b | 0x00aaaa00 to 0x00aaabff | 0x327d0388 / 0x9f0020d0 |
| on | 4 / test-a | 0x01fffe00 to 0x01ffffff | 0x327d0388 / 0x9f0020d0 |

All four probes verified the DDR handoff, 342 pin writes, frequency and
cluster control sequences with PMIC acknowledgement and no eFuse line-160
warnings. Next unsupported read: AON_MTX_M0_LPC_CTRL, not a full boot.

Use a fresh topmtx directory with the preceding debuglpc inputs, replace
debuglpc with topmtx in the copied recipe, stage the updated sprd_glb.c and
both scripts and build with the previous library environment. Repeat the
preceding --debug-lpc group commands from topmtx with --top-mtx off or on.
For enabled probes use --mtx-num 0, 21845 or 65535 as above. QTest checked
all 25 defined bits, all seven reserved bits, resets, rejected aliases and
isolation from the other LPC registers. Pin trace, AP APB and I2C0 regression
runs passed separately.

## AON_MTX_M0_LPC_CTRL and related ports | 2026-12-27

Diskless Pi 4 TCG build `aonmtx/qemu-aonmtx` (QEMU 11.1.4), SHA-256
`57015be4883033e58097721762854712345e2954e3ba748c7b2975c66fbabf4f`.
V3 reads AON +0x388 at 0x9f0020d0 and writes back at 0x9f0020e0 after
setting LP_EB (bit 0). The independent 16-bit LP_NUM field at bits 16:1
is preserved. The same operation follows for M1..M6, MAIN and S0..S9.
The 18 offsets span +0x384..+0x3c8, with MAIN first in address order but
eighth in the guest sequence. The model implements direct word accesses
only. The initial LP_NUM is synthetic. No bus timing or power changes are
inferred. VMState v8 includes the latches; migration has not been tested.

| Mode | CPUs / ID | M0 read to write | First rejected address / ELR |
|---|---|---|---|
| off | 4 / test-a | rejected | 0x327d0388 / 0x9f0020d0 |
| m0 | 4 / test-a | 0x1fffe to 0x1ffff | 0x327d038c / 0x9f0020ec |
| all | 4 / test-a | 0 to 1 | 0x327d00d0 / 0x9f00266c |
| all | 1 / test-b | 0xaaaa to 0xaaab | 0x327d00d0 / 0x9f00266c |

### Per-register results in V3 execution order

**PASS: 18/18 registers in each full-bank run.** For each register, the
probe checked the address, access order and both values. V3 set `LP_EB`
without changing `LP_NUM`: `0x00000000` to `0x00000001` on 4 vCPUs and
`0x0000aaaa` to `0x0000aaab` on 1 vCPU. These results apply to the
emulated register interface, not physical power transitions.

| Order | Register | Address | 4 vCPUs / test-a | 1 vCPU / test-b |
|---:|---|---|:---:|:---:|
| 1 | `AON_MTX_M0_LPC_CTRL` | `0x327d0388` | PASS | PASS |
| 2 | `AON_MTX_M1_LPC_CTRL` | `0x327d038c` | PASS | PASS |
| 3 | `AON_MTX_M2_LPC_CTRL` | `0x327d0390` | PASS | PASS |
| 4 | `AON_MTX_M3_LPC_CTRL` | `0x327d0394` | PASS | PASS |
| 5 | `AON_MTX_M4_LPC_CTRL` | `0x327d0398` | PASS | PASS |
| 6 | `AON_MTX_M5_LPC_CTRL` | `0x327d039c` | PASS | PASS |
| 7 | `AON_MTX_M6_LPC_CTRL` | `0x327d03a0` | PASS | PASS |
| 8 | `AON_MTX_MAIN_LPC_CTRL` | `0x327d0384` | PASS | PASS |
| 9 | `AON_MTX_S0_LPC_CTRL` | `0x327d03a4` | PASS | PASS |
| 10 | `AON_MTX_S1_LPC_CTRL` | `0x327d03a8` | PASS | PASS |
| 11 | `AON_MTX_S2_LPC_CTRL` | `0x327d03ac` | PASS | PASS |
| 12 | `AON_MTX_S3_LPC_CTRL` | `0x327d03b0` | PASS | PASS |
| 13 | `AON_MTX_S4_LPC_CTRL` | `0x327d03b4` | PASS | PASS |
| 14 | `AON_MTX_S5_LPC_CTRL` | `0x327d03b8` | PASS | PASS |
| 15 | `AON_MTX_S6_LPC_CTRL` | `0x327d03bc` | PASS | PASS |
| 16 | `AON_MTX_S7_LPC_CTRL` | `0x327d03c0` | PASS | PASS |
| 17 | `AON_MTX_S8_LPC_CTRL` | `0x327d03c4` | PASS | PASS |
| 18 | `AON_MTX_S9_LPC_CTRL` | `0x327d03c8` | PASS | PASS |

All four runs verified the DDR handoff, 342 pin writes, frequency and
previous LPC checks, with PMIC acknowledgement and no eFuse line-160
warnings. Both full-bank runs stopped at the next unsupported read:
`AUTO_GATE_CTRL0` (FAR `0x327d00d0`, ELR `0x9f00266c`). Boot remains
incomplete.

### Reproduction and regression checks

Use a fresh aonmtx directory with topmtx inputs, replace topmtx with aonmtx
in the copied recipe and stage the updated sprd_glb.c and both scripts.
Build with the preceding library environment. Repeat the previous commands
from aonmtx with --top-mtx on and add --aon-matrix off, m0 or all. Use
--aon-num 65535 for m0, 0 for all on four CPUs, 21845 for all on one CPU.
QTest covered each M0 bit, reserved writes, rejected aliases, independent
port state, boundaries and reset. The isolation check now runs before
system reset. Separate pin trace, AP APB and I2C0 regressions passed.

## AUTO_GATE_CTRL0 | 2026-12-27 · B01

**B01 — PASS for the emulated register at `0x327D00D0`.** All three
enabled runs matched both read-modify-write operations in order. The first
write applied OR mask `0x80000804`; the second applied AND mask `0xFFFFEFFD`.
All 27 unrelated bits retained their initial values. The disabled control
reproduced the original fault. This verifies register behavior, not physical
clock gating or a complete boot.

Diskless Pi 4 TCG, QEMU 11.1.4, build `autogate0/qemu-autogate0`, SHA-256
`c26848caa2509b744e54d64b0116c00d911f0f9ae892c817f5d7d6a3fc302e05`.
The previous aonmtx control reproduced FAR 0x327d00d0 / ELR 0x9f00266c
before the change. All 32 bits have names in the SharkL5Pro AON APB header.
The optional model stores direct 32-bit writes; it does not synthesize the
firmware masks or simulate downstream clocks. Initial words are synthetic.
SET/CLEAR aliases are not assumed. VMState v9 stores the latch; migration
was not exercised.

V3 reads at 0x9f00266c and writes at 0x9f002684 after setting bits 31, 11
and 2 (AP_AXI_APCPU, AP_AXI and APCPU_PMU AUTO_GATE_SEL). It reads back at
0x9f002690 and writes at 0x9f0026a4 after clearing FORCE_EN bits 12 and 1
(AP_AXI and APCPU_PMU). Both operations preserve unrelated bits.

| Mode | vCPUs / ID | First read | First write and second read | Final write | First fault FAR / ELR |
|---|---|---|---|---|---|
| off | 4 / test-a | rejected | — | — | 0x327d00d0 / 0x9f00266c |
| on | 4 / test-a | 0x00000000 | 0x80000804 | 0x80000804 | 0x327d00d4 / 0x9f0026b0 |
| on | 1 / test-b | 0x55aa55aa | 0xd5aa5dae | 0xd5aa4dac | 0x327d00d4 / 0x9f0026b0 |
| on | 4 / test-a | 0xffffffff | 0xffffffff | 0xffffeffd | 0x327d00d4 / 0x9f0026b0 |

All four runs verified the SPL/DDR handoff, 342 pin writes and 18 AON matrix
pairs without eFuse warnings. **B02 — next unsupported read:** `AUTO_GATE_CTRL1`
(FAR `0x327D00D4`, ELR `0x9F0026B0`). QTest passed single-bit writes across all 32 positions,
reset, isolation, alias rejection and disabled mode. The pin trace, AP APB
and I2C0 regressions also passed.

Copy the previous aonmtx build inputs and include tree to a fresh autogate0
directory. Replace aonmtx with autogate0 in the copied build recipe. Stage
the updated sprd_glb.c and both Python scripts. Build in the previous library
environment. Repeat the preceding --aon-matrix all commands from autogate0
with --auto-gate0 off or --auto-gate0 on. For enabled runs add
--gate0-initial with the first-read value in the table.

## AUTO_GATE_CTRL1 | 2026-12-27 · B02

**PASS for the emulated control word at 0x327d00d4.** Pi 4, diskless TCG,
QEMU 11.1.4, `autogate1/qemu-autogate1`, SHA-256
`874daca3bd401d8ff6bcb91522b7767c3c49259ba03c8c93b5f8800155b474f0`.
Both the previous autogate0 build and the disabled control reproduced
the first read fault at 0x327d00d4, ELR 0x9f0026b0.

The SharkL5Pro AON APB header names four fields at +0xd4. V3 reads at
0x9f0026b0, ANDs with 0xfffffff3, ORs with 0x08 and writes once at
0x9f0026c4. This clears TOP_DVFS_ROOT_FORCE_EN (bit 2) and sets
TOP_DVFS_ROOT_AUTO_GATE_SEL (bit 3), retaining DMC_REF_AUTO_GATE_SEL
(bit 4) and PUB_CLK_ANLG_IO_APB_EN (bit 5). Only bits 5:2 are modeled.
Rejection of writes outside this mask or via aliases is lab policy, not a
physical observation. Reset inputs are synthetic. No downstream clock or
voltage behavior is inferred. VMState v10 adds the latch; migration untested.

| Mode | vCPUs / ID | Read | Write | First fault FAR / ELR |
|---|---|---|---|---|
| off | 4 / test-a | rejected | — | 0x327d00d4 / 0x9f0026b0 |
| on | 4 / test-a | 0x00 | 0x08 | 0x327d0118 / 0x9f0026d0 |
| on | 1 / test-b | 0x34 | 0x38 | 0x327d0118 / 0x9f0026d0 |
| on | 4 / test-a | 0x3c | 0x38 | 0x327d0118 / 0x9f0026d0 |

QTest covered all 16 supported combinations, the 28 unsupported bit
positions, reset, alias rejection and isolation from CTRL0. Separate
pin-trace, AP APB and I2C0 regressions passed. The guest probes preserved
the DDR handoff, 342 pin writes, 18 AON matrix pairs and CTRL0 sequence
with no line-160 warning. The next unsupported read is AUTO_GATE_CTRL3,
not CTRL2. This is not a full boot.

Use a fresh autogate1 directory with the autogate0 inputs and include tree.
Replace autogate0 with autogate1 in the copied build recipe, stage the updated
sprd_glb.c and both scripts and build in the previous library environment.
Repeat the autogate0 commands from autogate1 with --auto-gate0 on, adding
--auto-gate1 off or --auto-gate1 on. For enabled runs pass --gate1-initial
with the read value from the table. Retain the preceding V3 stdin contract.

## AUTO_GATE_CTRL3 | 2026-12-27 · B02.2

**PASS for the emulated control word at 0x327d0118.** Diskless Pi 4 TCG,
QEMU 11.1.4, `autogate3/qemu-autogate3`, SHA-256
`d7c40b74d4accb2dc6d31bb4dd51dd31e34888b14c1f41b99c32c976fdbc3b0b`.
The unmodified autogate1 build and the new disabled control both reproduced
the first fault at FAR 0x327d0118, ELR 0x9f0026d0.

V3 reads at 0x9f0026d0, ORs with 0x3fff at 0x9f0026dc and writes once
at 0x9f0026e0. The SharkL5Pro AON APB header assigns bits 0..7 to CORE0..7
and bits 8..13 to SCU, ACE, AXI_PERIPH, ACP, GIC and PERIPH respectively.
The guest sets the enables regardless of the number of virtual CPUs. The
model stores direct 32-bit writes rather than forcing the final value.
Initial values are synthetic. Rejecting unsupported high bits and SET/CLEAR
aliases is a lab policy. Physical clock effects, power consumption and live
migration (VMState v11) have not been verified.

| Mode | vCPUs / ID | Read | Write | First fault FAR / ELR |
|---|---|---|---|---|
| off | 4 / test-a | rejected | — | 0x327d0118 / 0x9f0026d0 |
| on | 4 / test-a | 0x0000 | 0x3fff | 0x327d0134 / 0x9f0026ec |
| on | 1 / test-b | 0x1555 | 0x3fff | 0x327d0134 / 0x9f0026ec |
| on | 4 / test-a | 0x3fff | 0x3fff | 0x327d0134 / 0x9f0026ec |

QTest passed single-bit and complementary patterns for 14 enables, 18
unsupported bit positions, alias rejection, reset, isolation from CTRL0/1
and the disabled control. Pin trace, AP APB and I2C0 regressions passed.
All guest probes verified the DDR handoff, 342 pin writes, 18 AON matrix
pairs and CTRL0/1 sequences without eFuse line-160 warnings. The next
unsupported read is RC100M_CFG. This is not a full boot.

Use a fresh autogate3 directory with autogate1 inputs and include tree.
Replace autogate1 with autogate3 in the copied recipe. Stage the updated
sprd_glb.c and both scripts and build with the previous library environment.
Repeat the preceding autogate1 commands from autogate3 with --auto-gate1 on,
adding --auto-gate3 off or --auto-gate3 on. For enabled probes specify
--gate3-initial with the read value in the table. Keep the V3 stdin contract.

## RC100M_CFG | 2026-12-27 · B02.3

**PASS for the V3 configuration sequence at 0x327d0134.** Diskless Pi 4
TCG, QEMU 11.1.4, `rc100m/qemu-rc100m`, SHA-256
`87ae39162b83b8a830fd46c31ececeeab18ede8cac47a46ee40a6ba48beec4ba`.
Both the previous autogate3 build and the disabled control reproduced
FAR 0x327d0134 / ELR 0x9f0026ec.

V3 reads at 0x9f0026ec, clears FORCE_EN (bit 1), sets AUTO_GATE_EN (bit 0)
and writes at 0x9f002700. The probe verifies the exact read/write pair.
The divider, RTC precision, selector and control fields at bits 28:7 are
retained, not interpreted as measured calibration data. This path neither
starts calibration nor polls CAL_DONE. Only direct 32-bit accesses to
configuration fields are modeled. Writes asserting analog reset, CAL_START,
CAL_DONE or reserved bits are rejected without changing the word. This is
lab policy, not a claim about physical hardware. No oscillator output,
calibration timing or completion is simulated. VMState v12 is untested for
live migration.

| Mode | vCPUs / ID | Read | Write | First fault FAR / ELR |
|---|---|---|---|---|
| off | 4 / test-a | rejected | — | 0x327d0134 / 0x9f0026ec |
| on | 4 / test-a | 0x00000000 | 0x00000001 | 0x322a00a4 / 0x9f00270c |
| on | 1 / test-b | 0x15aaab02 | 0x15aaab01 | 0x322a00a4 / 0x9f00270c |
| on | 4 / test-a | 0x1fffff83 | 0x1fffff81 | 0x322a00a4 / 0x9f00270c |

QTest verified the 24 configuration bits, 12 combinations of parameters
and enables, eight excluded bits, alias rejection, isolation and reset.
Separate pin, AP APB and I2C0 regressions passed. All guest runs verified
DDR, 342 pin writes, 18 AON matrix pairs and controls 0/1/3 without eFuse
line-160 warnings. The next read is in a different block:
[TOP_DVFS_CLK_CTRL](https://raw.githubusercontent.com/copslock/sprd_bsp_bootloader_u-boot15/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/top_dvfs_apb.h), TOP_DVFS_APB base 0x322a0000, offset 0xa4.
Full boot remains unverified.

Use a fresh rc100m directory with autogate3 inputs and include tree.
Replace autogate3 with rc100m in the copied recipe, stage the updated
sprd_glb.c and both scripts and build in the previous library environment.
Repeat the autogate3 commands from rc100m with --auto-gate3 on and add
--rc100m off or --rc100m on. For enabled runs specify --rc-initial with
the read value above. Keep the same V3 stdin and no block devices.

## V3 configuration, I2C4 and digital GPIO · 2026-12-27 · B02.4–B02.9

**Configuration sequences verified, original boot incomplete.** Pi 4, QEMU
11.1.4 TCG, no disk or network. The control with the new windows disabled
reproduced 0x322a00a4 / 0x9f00270c. The first three read/modify/write
pairs at 0x9f002704–0x9f002760 select automatic gating and clear force.
Synthetic seed 6 produced 6 → 5 at TOP and 2 → 1 at APCPU and AP. The table
below shows the zero-seed run. R and W indicate observed operations, not
hardware access permissions. The masks are lab write limits.

| Stage | Register | Address | Mask | V3 sequence |
|---:|---|---|---|---|
| 1 | `TOP_DVFS_CLK_CTRL` | 0x322a00a4 | 0x00000007 | R 0 → W 1 |
| 2 | `CGM_APCPU_DVFS_CLK_GATE_CTRL` | 0x322a802c | 0x00000003 | R 0 → W 1 |
| 3 | `CGM_AP_DVFS_CLK_GATE_CTRL` | 0x7170003c | 0x00000003 | R 0 → W 1 |
| 4 | `DIALOG_DCDC_CPU1_VOL_TUNE_DOWN_CFG` | 0x322a0128 | 0x00ffffff | W 0x924924 |
| 5 | `DIALOG_DCDC_CPU1_VOL_TUNE_UP_CFG` | 0x322a0124 | 0x00ffffff | W 0x924924 |
| 6 | `MPLL2_SCU_DVFS_INDEX7` | 0x323c00d8 | 0x00007fff | W 0x362 |
| 7 | `MPLL2_SCU_DVFS_INDEX6` | 0x323c00d4 | 0x00007fff | W 0x331 |
| 8 | `MPLL2_SCU_DVFS_INDEX5` | 0x323c00d0 | 0x00007fff | W 0x2f1 |
| 9 | `MPLL2_SCU_DVFS_INDEX4` | 0x323c00cc | 0x00007fff | W 0x2b0 |
| 10 | `MPLL2_SCU_DVFS_INDEX3` | 0x323c00c8 | 0x00007fff | W 0x270 |
| 11 | `APCPU_FREQ_UPD_TYPE_CFG` | 0x322a82cc | 0x00ffffff | R 0 → W 0x0 |
| 12 | `DCDC_MM_DVFS_VOLTAGE_VALUE1` | 0x322a00e8 | 0x0003ffff | R 0 → W 0x110 |
| 13 | `ANANKE_DVFS_INDEX_CFG` | 0x322a8214 | 0x0000000f | W 0x2 |
| 14 | `PROMETHEUS_DVFS_INDEX_CFG` | 0x322a8224 | 0x0000000f | W 0x1 |
| 15 | `OVERHEAT_CTRL` | 0x327d022c | 0x00000777 | R 0 → W 0x70 |
| 16 | `CGM_EMMC_2X_CFG` | 0x20200090 | 0x00000007 | W 0x3 |

The second group follows V3 at 0x9f001e34–0x9f001f38. The thermal helper
sets 0x70; the AP clock selector is from the V3 table at 0x9f075dd0.
Sources: V3 code, original DT and [pinned SharkL5Pro register headers](https://raw.githubusercontent.com/copslock/sprd_bsp_bootloader_u-boot15/5b7db755595e98828727cbac83bc2d5aaa926421/arch/arm/include/asm/arch-sharkl5pro/chip_sharkl5pro/top_dvfs_apb.h)
for TOP, APCPU, AP, ANLG_PHY_G3, AON APB, AP APB and AP clocks. These
are separate aligned words, not permissive whole-block mappings. Only
0x327d022c overlays an existing AON aperture. No voltage transition, PLL
lock, temperature, physical frequency or eMMC enumeration is inferred.
No live migration support for this lab. QTest exercised reset, isolation
and rejected bits. A 4-vCPU staged sweep gave these first data aborts:

| Stage | Verified transactions | FAR | ELR |
|---:|---:|---|---|
| 0 | 0 | 0x322a00a4 | 0x9f00270c |
| 1 | 2 | 0x322a802c | 0x9f00272c |
| 2 | 4 | 0x7170003c | 0x9f00274c |
| 3 | 6 | 0x322a0128 | 0x9f001e44 |
| 5 | 8 | 0x323c00d8 | 0x9f001e6c |
| 10 | 13 | 0x322a82cc | 0x9f001ee0 |
| 14 | 19 | 0x327d022c | 0x9f02e2a4 |
| 15 | 21 | 0x20200090 | 0x9f037748 |
| 16 | 22 | 0x70700000 | 0x9f035f5c |

Stages 1–2 were tested on the three-word intermediate build. Stages
14–16 also matched on one vCPU. I2C4 inherits the polling master with
an independent empty bus, timer and FIFOs, 0x70700000/0x100, SPI 15,
AP APB EB bit 13 and RST bit 12. Original DT compatible matches I2C0.
V3 gated, initialized and disabled I2C4 three times. Each cycle wrote
CTL 0x82002, DVD0 0x33004c, DVD1 0, STA0 104, RST 1 and CTL 0x82006.
QTest saw a NACK on I2C4 at 0x50 while the RAM-only EEPROM on I2C0
responded. V3 ran without the test EEPROM. No DMA or external target
behavior is implied. I2C4 enabled moved the first fault to 0x32070384
at 0x9f03572c, reproduced with GPIO disabled.

The V3 table at 0x9f075c24 lists 17 banks at 0x32070000 with stride
0x80 and 16 lines per bank. See [GPIO definitions](https://raw.githubusercontent.com/copslock/sprd_bsp_bootloader_u-boot15/5b7db755595e98828727cbac83bc2d5aaa926421/include/gpio_reg_v0.h).
Only DATA, DMSK and DIR are accepted, gated and reset by AON EB1/RST1
bit 1. GPIO levels are not synthesized: reading unmodeled unmasked
inputs fails. No interrupt or physical pad model. QTest checked all 17
banks, mask retention, invalid bits, unknown input rejection, soft and
machine resets. Diagnostics use an anonymous memfd after a timeout
with a pipe drained only at exit. AP APB and I2C regressions passed.

**New boundary, both 1 and 4 vCPUs:** 342 pin stores, DDR sum, 18 AON
pairs, 22 configuration operations, three I2C4 sequences, then 12 GPIO
operations. V3 enables bank 7 masks 0x1000 then 0x3000 and bank 5 mask
0x0100, keeping both direction words zero. First fault FAR 0x8, ELR
0x9f029524, byte read `ldrb w3, [x0, #8]` with null base. This is not
an identified MMIO omission. Keep page zero unmapped. Trace the missing
handoff/initialization data before adding devices. No cause attributed
to absent storage yet. No original image, firmware or Android profile changed.

### Reproduction on the prepared bench

SHA-256 by isolated Pi build:

- v3regs: `e9ec944b0f224e53debb52ba3e498d8ffea64edfd2861919517e59e2e42bdfbe`
- i2c4lab: `8986a70847758f128ebf2a1906b98ead5d3d42835c3c17c71c159296397be554`
- gpiolab: `bad4711bf5236c8ef7834ae9881ef36d6cc7212fb561a1b09b5a40c4ccb85d11`

For the final build use a fresh gpiolab directory with the rc100m include
tree and unchanged ADI/UART inputs. Substitute gpiolab for rc100m in the
copied recipe. Stage the revised global and I2C models, both test scripts
and the matching board changes on the Pi-specific board variant (retain
its existing integration differences). Build in the same library environment.
Pi board source SHA-256: `05f6079d99f0ef913fb4f30390aab935fa642a945dde9be8c6ba70d3fd0cedf1`.
Run from the bench root with the same lock and idle checks as above:

```sh
python3 -B gpiolab/check_aon_gates.py --aon-id on --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on --aon-matrix all --auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on --pin-trace --dvfs-initial 6
python3 -B gpiolab/check_aon_gates.py --aon-id on --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on --aon-matrix all --auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on --ap-apb
python3 -B gpiolab/check_aon_gates.py --aon-id on --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on --aon-matrix all --auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on --i2c0
python3 -B gpiolab/probe_uboot.py --chipram 2+4 --ts0 on --cpus 4 --efuse synthetic --aon-id test-a --pin-trace --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on --aon-matrix all --auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on --dvfs-initial 6 < "$V3_STDIN"
```

Repeat with `--v3gpio off` for the GPIO negative control. For one vCPU
select `--cpus 1 --aon-id test-b --dvfs-initial 0` instead. For earlier
builds omit the GPIO option, use `--i2c4 off` or `--i2c4 on` on i2c4lab,
or omit both controller options for v3regs. A zero stage requires seed 0.

## Null descriptor and eMMC access in U-Boot | 2026-12-27 · B02.10

**Result: the B02.9 stop at FAR 0x8 / ELR 0x9f029524 was caused by the empty
eMMC slot of the test bench.** It was not a missing register or SPL parameter.
The bench now gets past it with a synthetic card. The original boot remains
incomplete.

### Cause

V3 finishes board initialization and enters `cboot`. There it reads the
`sysdumpdb` partition: 0x9f023e44 -> `common_raw_read` (0x9f0155e0) ->
`get_dev_hwpart("mmc")` (0x9f029110). Without a card that call returns NULL,
and V3 passes it unchecked to the partition lookup, which reads offset 8
(`part_type`). The published [BSP source](https://raw.githubusercontent.com/copslock/sprd_bsp_bootloader_u-boot15/5b7db755595e98828727cbac83bc2d5aaa926421/common/sprd_common_rw.c)
has the same unchecked call. The V3 console shows the origin:

```text
sprd_sdhci_init: host version: 4
Error!mmc_start_init(): Card did not respond to voltage select!
mmc_init: -17
```

The earlier probe printed only 320 console bytes and hid these lines.
`boot_device` is not an SPL input here: V3 stores 0x205 (eMMC) at 0x9f002e80.

### Model defect found with a card

With a card present, CMD1 and the CSD passed but `mmc_init` returned -20. V3
uses SDMA with the v4 layout: block count at 0x00, address at 0x58-0x5f. The
model also used the block count as the DMA address, so a one-block read went to
address 1. Patch 0007 corrects this for the UNISOC variant. The original Linux
driver uses ADMA2, which is why Android never showed the defect.

### Results

| Synthetic card | V3 result, 1 and 4 vCPUs | First fault FAR / ELR |
|---|---|---|
| absent (control) | `mmc_init: -17` | 0x8 / 0x9f029524 |
| blank | `mmc_init: 0`, partition error handled | 0x32070380 / 0x9f0356b8 |
| GPT with `sysdumpdb` | `mmc_init: 0`, partition found and read | 0x32070380 / 0x9f0356b8 |

`check_sdhc.py` passed single-block SDMA, two boundary pauses with new
addresses, a block split across a boundary, writes with unchanged neighbours, a
transfer ending on the boundary, and ADMA2. The previous build fails its first
test. Existing GPIO, AP APB, I2C and GPIO-off QTests passed on the new build.

**V3 writes to storage during this phase.** When the `sysdumpdb` header is
empty it stores the value 4 at offset 8 (mini dump enabled). GPT copies and all
other sectors were unchanged. Never attach a base image to this test.

### Next boundary: key inputs

V3 scans three keys and stops on GPIO 125, an input without a source. From the
V3 code at 0x9f003860, all three are active low:

| GPIO | V3 key code | Boot mode returned |
|---|---|---|
| 125 | 115 (volume up) | 17, factory test |
| 124 | 114 (volume down) | 3, recovery |
| 88 | 114 (volume down) | 3, recovery |

Which physical K706 control drives each line is not established. A released
key must be declared as an external test input, not as a hardware default.

### Limits and reproduction

RAM-backed 4 GiB test card with fixed test identifiers; no radio data. No bus
timing, electrical behaviour, real eMMC identity, original GPT, AVB or kernel
handoff tested. Android was not started with patch 0007.

- sdhclab binary SHA-256: `3f9eb59b674adae591f090525fc971141d62ae2c885f7453e4834cff01251a95`
- Build: the gpiolab recipe in a new `sdhclab` directory, plus `sdhci.c` and
  `include/hw/sd/sdhci.h` with patch 0007, replacing the `sdhci.c` object.

```sh
python3 -B sdhclab/check_sdhc.py sdhclab/qemu-sdhclab
python3 -B sdhclab/probe_uboot.py --chipram 2+4 --ts0 on --cpus 4 --efuse synthetic --aon-id test-a --pin-trace --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on --aon-matrix all --auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on --dvfs-initial 6 --emmc gpt < "$V3_STDIN"
```

Repeat with `--emmc blank`, `--emmc absent` and `--cpus 1`.

## Boot keys as declared inputs | 2026-12-27 · B02.11

`k706-aon-gates.gpio-inputs` takes external levels chosen by the operator, for
example `88=1:124=1:125=1`. They are test stimuli, not observed radio levels.
Any input not listed still fails; invalid, repeated and out-of-range entries
stop QEMU at startup. Resets keep external levels.

| Lines held low | V3 console, 1 and 4 vCPUs |
|---|---|
| none | `enter boot mode 2` (normal), after ten key scans |
| 124 | `enter boot mode 3` (recovery) |
| 88 | `enter boot mode 3` (recovery) |
| 125 | `enter boot mode 17` (factory test) |
| 124 and 125 | `enter boot mode 3`: the later key wins |

QTest covers levels, masks, direction and reset. AP APB and I2C suites passed.
The normal-mode result was also checked with a blank card on four vCPUs.

**Next boundary in every mode:** FAR 0x3208023c / ELR 0x9f0040ac, at the start
of the image loader. The BSP places this word in the AON clock core
(0x32080200 + 0x3c). V3 then sets bit 26 of AON EB2 and programs a block at
0x32260000. Entering a mode is not a completed boot: no kernel, recovery image
or AVB check was reached. The physical controls behind the three lines remain
unknown.

- keylab binary SHA-256: `ecba13e960af9c7914331d224a7985f846cdf7439580c28f9dfbff30756a9cbd`
- Build: the sdhclab recipe in a new `keylab` directory with this GPIO model.

Use the B02.10 commands with `keylab` and append
`--gpio-inputs 88=1:124=1:125=1`. For QTest append `--gpio-inputs` alone.

## PWM1 VCOM preset and storage-only windows | 2026-12-27 · B02.12

**PWM1 drives the panel VCOM reference, not the backlight.** V3 prints
`preset vcom-pwm power on. pwm_index=1  level=170`. The original runtime device
tree agrees: `/vcom-pwm` uses channel 1 (level 180, also set in the panel node)
and `/backlight` uses channel 2. The V3 value is therefore a preset.

`v3pwm=on` adds the four clock selectors at 0x32080238 and four PWM channels at
0x32260000. Sources: Linux [pwm-sprd.c](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/pwm/pwm-sprd.c)
and [ums512-clk.c](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/clk/sprd/ums512-clk.c),
and the BSP backlight code. MOD and DUTY reach the output only when DUTY is
written. DIV, VERSION and undocumented readback are rejected.

| Step | Observed V3 access |
|---|---|
| Clock | selector 1 read 0, written 1 (26 MHz) |
| Setup | PRESCALE 3, MOD 255, DUTY 170, pattern 0xffff twice |
| Start | ENABLE 1: 170/255, with the EB2 bit 26 gate already set |

QTest covers all channels, gates, field limits, apply on DUTY, isolation and
reset; AP APB and I2C suites passed. V3 passed 12 runs: boot modes 2, 3 and 17,
one and four vCPUs, model on and off. With the model off the stop stays at
0x3208023c.

### Correction: some windows do not reject unknown registers

The board also contains windows made for the Android profiles that store any
value without checking it. One of them hid the first PWM test, whose result was
discarded. V3 had already used 100 such registers before this point, and
127 including the display code. Those accesses are **not verified
behaviour**, and earlier results that depend on them are weaker than stated.
The probe now lists them on every run:

```text
pmu-apb 0x327e0000 (66)
0x0000 0x0004 0x0008 0x000c 0x0014 0x0018 0x001c 0x0030 0x0034 0x0038
0x003c 0x0040 0x0044 0x0048 0x004c 0x0050 0x0054 0x0058 0x005c 0x0060
0x0068 0x006c 0x0074 0x0078 0x007c 0x0080 0x00e8 0x017c 0x0180 0x018c
0x0288 0x028c 0x0290 0x0294 0x0298 0x029c 0x033c 0x0340 0x0344 0x035c
0x0370 0x0374 0x03b0 0x03b4 0x03e0 0x03e4 0x03e8 0x03ec 0x03f0 0x03f8
0x03fc 0x0400 0x0404 0x0408 0x040c 0x0410 0x042c 0x0430 0x07d8 0x07dc
0x07e0 0x07e4 0x0814 0x0818 0x081c 0x08a0

ap-ahb 0x20100000 (36)
0x0000 0x0004 0x0040 0x004c 0x0050 0x0054 0x0058 0x005c 0x0060 0x0064
0x0068 0x006c 0x0070 0x0074 0x0078 0x007c 0x0088 0x008c 0x0090 0x0094
0x0098 0x009c 0x00a0 0x00a4 0x00a8 0x00ac 0x0100 0x0104 0x0108 0x010c
0x0110 0x0114 0x0118 0x011c 0x0120 0x0124

mm-ahb 0x62200000 (1)
0x0000

sprd-dsi 0x20400000 (24)
0x000 0x004 0x00c 0x014 0x020 0x024 0x028 0x02c 0x030 0x034 0x038 0x040
0x044 0x048 0x078 0x09c 0x0a0 0x0a4 0x0a8 0x0ac 0x0c0 0x0d0 0x0f0 0x0f4
```

### Next boundary

V3 starts the `hx8279` panel. Its messages `dsi version check failed` and `dphy
pll can not be locked` come from the storage-only DSI window, not from a radio
fault. It then selects GPIO lines 46, 28, 86, 51 and 50 and stops at FAR
0x32070180 / ELR 0x9f035538: a read-modify-write of bank 3 while line 50 is an
input without a declared level.

GPIO 124 and 125 are the pads KEYIN0 and KEYIN1 in the original device tree.
Its `gpio-keys` node defines only the power key, on another controller, so
Android gives no further hint about the physical boot controls.

### Limits and reproduction

No waveform, pad level, panel voltage or image was produced. Only the Pi variant
was built and run. The repository variant, including patch 0007, passes a
compiler type check with the Windows build flags; it was not linked or started.

- pwmlab binary SHA-256: `08496126b94471eaafcfcb75d93b36093e7861f098dacd82f1066ff62ae6c356`
- Build: the keylab recipe in a new `pwmlab` directory with this model.
- Commands: those of B02.11 with `pwmlab`, plus `--v3pwm on` for the probe and
  `--v3pwm` for QTest.

## Original boot chain, from SPL to the kernel | 2026-12-28 · B04

**The original chain now runs without a break up to the first kernel console:**
SPL, SML (Arm Trusted Firmware BL31 v1.4), TrustOS, U-Boot 2015.07 and the
original kernel 4.14.133, on one and on eight CPUs, on this PC and on the Pi 4.
Only the SPL is placed in memory, where the mask ROM would put it. It loads the
other images from the eMMC image and verifies them with its own code. This is
not a native boot of the radio: the differences are listed below.

| Stage | Where the image comes from | Who checks it | Evidence |
|---|---|---|---|
| SPL | boot partition 1, copied to 0x5500; DRAM training replaced | nobody here (mask ROM on the radio) | prints chip, PMIC and strap values on UART1 |
| SML, TEE configuration, TrustOS, U-Boot | read by SPL from the eMMC image | SPL, with the certificate in its own image | backup selection is component-specific; for U-Boot the observed backup exceeds the loader limit (P2.04) |
| vbmeta, boot, dtbo, recovery and ten more partitions | read by U-Boot | TrustOS | state `locked`; `set_root_of_trust succeeded` |
| Kernel and device tree | U-Boot, after the checks | | `Booting Linux on physical CPU 0x0` |
| CPUs 1-7 | started by SML through the PMU | | eight CPUs enter the kernel |

### Controls

`boot_chain.py verify` runs nine cases on throw-away overlays: 10 of 10 checks
passed. The original code decides in every case; no answer is supplied for it.

| Case | Result |
|---|---|
| Original images, twice, one CPU | kernel; same console text both times, apart from measured times |
| Original images, eight CPUs | kernel |
| Unknown GPIO lines 28, 46, 50 and 86 high instead of low | kernel; the assumed level does not matter |
| One bit of TrustOS altered | kernel, from the backup copy |
| TrustOS and its backup altered | SPL stops in its own dead loop (0xef84), SML never starts |
| SML and its backup altered | SPL stops (0xeeb0) |
| One bit of the boot image altered | TrustOS stops in its own dead loop, no kernel |
| No unique key in the fuses | TrustOS waits for the cryptographic engine, no kernel |

The altered boot image matters for later work: with the lock state of this
firmware an unsigned kernel does not fall back to anything, the start ends there.

### Comparison with the radio itself

The radio keeps the U-Boot text of its last starts in the `uboot_log` partition.
Three of the six stored texts come from the U-Boot build of this backup. Of the
158 lines of the newest one **143 are identical on the bench**; two starts of the
radio differ from each other in 4 lines. The rest:

| Difference | Reason |
|---|---|
| Line breaks, `ready`, `Using default environment` | the stored copy does not keep them |
| Start times and durations | host speed, no hardware timing |
| CSD register, first status of two failed commands | QEMU's eMMC card, not the original part |
| `fgu voltage not ready` | no fuel gauge model |
| ADC timeouts instead of 1231 mV | no PMIC ADC model; both values are out of range and take the same path |
| Chip identifier zero | the identifier of the radio is private and not used |

Even the warning in `adi.c line 324` is the same: it appears only when the
original SPL has run before. The device tree handed to the kernel equals the one
captured on the radio in all 871 nodes, except the property `serial-number`,
which derives from the chip identifier. All 44 kernel arguments are equal.

### What was added

| Block | Source of the behaviour | Limit |
|---|---|---|
| Cryptographic engine 0x71600000 | BSP driver `sprd/r2p0lite`, compared with TrustOS | SHA-1/2, AES, CMAC, modular exponentiation and random numbers are calculated; anything else is never reported as done |
| Secure fuses 0x32240000 | Linux `sprd-efuse.c`, BSP `sec_efuse_sharkl5pro.c` | laboratory contents; the unique key cannot be read by software |
| Secure AON registers, timers 0x32840000 and 0x32050000 | TrustOS clock table, Linux `timer-sprd.c` | |
| CPU power domains in the PMU | SML code, public PMU header | no power-down of idle CPUs, no delays |
| D-PHY PLL and packet FIFOs of the DSI host | BSP display driver | no panel: a read request stays pending |
| RPMB partition in its own image (patch 0009) | EXT_CSD of the radio | empty, no key programmed |
| SDMA wait for a masked status (patch 0010) | sequence of the original SPL | |
| Clock, analogue and DVFS registers, firewall | public headers | they only keep the written value |

Values taken from the radio's own device tree: chip version 3, bond option T610,
crystal mode of the PMIC, PMIC model 0x2730, CPU 0x412fd050. The mask ROM leaves
three gates open, because the original code uses the blocks and never opens
them: UART1, the CPU timestamp generator and the firewall registers.

### Corrections to earlier sections

- **SPL runs at 0x5700, with its header at 0x5500.** The earlier probe used 0xd000,
  an arbitrary base. `probe_uboot.py` remains only to repeat old results.
- TrustOS is loaded at 0x94040000 and the TEE configuration at 0x94020000.
- GPIO: a read-modify-write that writes back an input bit is not an error.
- U-Boot reads its uptime at offset 4 of the 1 kHz counter. The model returned 0
  and the message was filtered out of the reports; the comparison with the radio
  showed it.
- QEMU could not load a saved state with an RPMB partition: two sections had the
  same name. Fixed in patch 0009.

### Differences that remain

- No mask ROM: nothing checks the SPL, and the real root key is not involved.
- **DRAM training is not run.** Its function (272 bytes of the SPL) is replaced in
  the RAM copy by a stub that prints a laboratory note, states 2 GiB + 4 GiB and
  calls the original code that writes the DRAM table. The DDR strap is not read.
- Unique key and fuses are laboratory values. The RPMB has no key, as on the radio: in all
  six starts stored in `uboot_log` the original U-Boot reports `rpmb key not write`, the
  card's answer when no key was ever programmed. Until 28 December this line said that the
  radio's has one: that was wrong.
- The firewall is stored, not enforced. 495 registers only keep what was written
  (242 of them in the firewall): their effect is unverified.
- Eight Cortex-A55 instead of six A55 and two A75; no engine, PLL or eMMC timing.
- No co-processors (CM4, audio, modem), no PMIC ADC or fuel gauge, no panel.
- Three writes to the PMIC register POWER_PD_SW are refused because the model
  starts locked. Whether the real part does the same is unknown.
- userdata is not in the backup.

### Next boundary

The kernel stops 1 to 2 seconds later in `amba_device_try_add`, on the CoreSight
block at 0x3c002000, which has no model. A survey run suggests GPIO register
+0x28 as the following one. These belong to the peripheral work, not to this step.
Passed on 30 December, see section P2.06.

### Reproduction

```text
python Emulation/QEMU/k706qemu.py prepare
python Emulation/QEMU/k706qemu.py build --stage bin-chain
python Emulation/QEMU/check_boot_chain.py --exe QEMU
python Emulation/QEMU/boot_chain.py run    --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER --cpus 8 --compare
python Emulation/QEMU/boot_chain.py verify --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER
```

`EMMC_IMAGE` is private: both boot partitions, then the user area. The kernel is
reached in about 30 s on this PC and 41 s on the Pi 4, both with TCG: KVM has no
EL3, so the original secure world cannot use it.

- Windows build SHA-256: `6942cf60df1d242896a46be2e5d1bc4d7a0de1bd76ffdd1c856560c96946acb6`
- Pi build SHA-256: `8c1768e04c6fa8cacc210335ebadd27e9d201756d13fed79af0187cc5a491107`
- `check_boot_chain.py`: 23 tests passed on both hosts.
- Regressions with the same builds: STOCK profile to the `boot` action of init on the
  PC; all earlier register and SDHC checks on the Pi. In `check_aon_gates.py` one
  expectation changed: writing back a GPIO input bit is ignored, not refused.
- The separate builds of the earlier sections, from `chipram` to `pwmlab`, were deleted
  from the bench on 28 December. Their digests stay here as a record only.

## Windows host: binary input for overlay construction | 2026-12-29 · P2.01

QEMU 11.1.4 opened `qemu-io write -s` inputs as text. On Windows, Ctrl-Z can
end the read and CRLF can become LF. QEMU repeats a short pattern until the
requested length is filled, so the byte count alone did not detect corruption.
Patch 0012 uses `rb`. The host-only `BinaryPatternInput` regression compares
synthetic output and both guard regions. Before: the plain control passed,
four other cases failed. After: all five passed; the current worktree build
passed 31/31 tests in `check_boot_chain.py`. No guest firmware was run.

The previous 66 non-reference update starts at SPL PC `0xeeb0` are inconclusive,
including the two old-firmware controls. The pre-fix experiment did not prove a
firmware failure. No causal link to a specific image has been tested here. A
future repeat must use new output, verify payload readback and retain the early
serial log. The old map resumes by case name, not by QEMU build.

## Binary input correction: four boot controls | 2026-12-29 · P2.02

Windows QEMU 11.1.4, patch 0012, TCG single-thread, one vCPU, fresh QCOW2
per start. Two modes ran concurrently per layout. Host seconds to the first
Linux console line from process start (UART sampled every 0.25 s):

| Input | Normal | Recovery | Pre-boot evidence |
|---|---:|---:|---|
| Reference | 28.0 s | 32.4 s | Both SML ranges agree with the reference |
| Old-package layout | 27.3 s | 32.3 s | All 16 payload extents re-read and equal in each overlay |

Both old-package controls had stopped at SPL PC `0xeeb0` before the fix.
All four runs now show SPL, BL31, U-Boot, the verified-boot marker and Linux
in order, in the requested mode. No irreversible-operation warning appeared.
The base and old package matched their pre-run SHA-256 values. The original
map was not reused. Logs and results are private in `Local/tmp/point2/rb-controls-20261229T110456Z`.

Scope: the reference SPL with the existing DRAM training substitute was
used for both layouts. The second layout uses the older package's 16 by-name
writes only, not a full OTA. These are not Android userspace or recovery UI
checks. None of the 64 intermediate/update-step starts have been repeated.

## Corrected update-state replay | 2026-12-29 · P2.03

The 64 names match exactly the numbered cases of the earlier series. No
cached boots were accepted. The two reference and two prior-package cases
are recorded separately in P2.02. This was a Windows QEMU 11.1.4 TCG run
with the binary-input correction, one vCPU per VM, at most three concurrent
VMs, independent QCOW2 overlays, the reference SPL and the existing DRAM
training substitute. A midpoint is the half payload length rounded down to
whole sectors, with the prior suffix retained. Each layout includes the
preceding completed by-name writes in the original script order.

| Input condition | Normal to kernel | Recovery to kernel | Total to kernel |
|---|---:|---:|---:|
| Halfway through the current write | 14/16 | 15/16 | 29/32 |
| Current write complete | 16/16 | 16/16 | 32/32 |
| Total | 30/32 | 31/32 | 61/64 |

Observed stops, not inferred failure causes:

- Half-written primary U-Boot: both requests stopped before BL31. The last
  UART stage was SPL and both PC samples were `0xefe8`. At this step the
  backup still has the previous payload. This does not establish whether
  the backup was tried or why it was insufficient. Completing the primary
  write reached Linux in both modes. Both backup-write layouts also booted.
- Half-written boot image: the normal path's last UART stage was U-Boot and
  the PC sampled at timeout was in TrustOS (`0xffffffffe00352a0`). Recovery
  reached Linux. Both paths reached Linux after completing this write.
- No repeat of the previous `0xeeb0` sample. No observed host errors or
  permanent-operation warnings. A stopped case is a quiet-limit observation
  (45 s without UART progress; 240 s overall limit), not a proven deadlock.

The test counts are not a probability of recovery. The 32 logical states
cover 18 distinct combinations of the written by-name payloads. Of the 16
midpoints, six differ from both endpoints (primary/backup U-Boot, primary/
backup TEE configuration, DTBO, boot). SML and TrustOS including their
backups still match the prior version at the midpoint; system and vendor
vbmeta already match the complete write. The other four payloads are
identical in both packages. On this bench, stopping at the first Linux UART
line says nothing about Android userspace, the recovery UI or restorability.
This is not the full updater, a real power interruption, ROM/SPL update or
physical-device test. No physical installation is justified by this result.

Evidence: `Local/tmp/point2/rb-update-20261229T113711Z` (private). All 1,024 final
payload extents matched expected bytes before boot, including prior suffixes
for overlapping writes. All 64 archived UART traces were cross-checked for
stage order and requested mode where reached. All input SHA-256 checks were
unchanged, the log archive passed its CRC check and no test overlays remain.

## U-Boot fallback: the header is read, the body is not | 2026-12-29 · P2.04

**Correction to B04 and answer to P2.03.** A backup name and even a valid
copy do not mean that the loader can use it. On the reference bench both
U-Boot partitions are 1 MiB and their complete bytes compare equal. In each
package the primary and backup payloads are identical to one another.

The SPL's storage reader consumes one 512-byte header and compares its
length field plus 1,024 bytes against a caller-supplied bound. The primary
call allows 1,048,576 bytes; the backup call allows 565,248 bytes (552 KiB).
This is a loader limit, not a GPT bound. The reference backup requests
642,496 bytes. The previous package's SPL also specifies 552 KiB in the
corresponding backup call and uses the same length test (static check only).

| Primary | Backup | Request | Backup bytes required | Observed result |
|---|---|---|---:|---|
| Half new, half prior at the P2.03 cut | Prior intact | Normal | 641,328 | -2, then SPL 0xefe8 |
| Same | Prior intact | Recovery | 641,328 | -2, then SPL 0xefe8 |
| Complete new | Prior intact | Normal | Not requested | SML and U-Boot markers |
| Same cut as the first row | Complete new | Normal | 642,496 | -2, then SPL 0xefe8 |

The last row is a diagnostic control, not an updater step. In all three
stopped cases one CMD18 starts at the backup's first sector. No payload
request starts at its next sector. A host-side read-ahead of 64 KiB is not
an SPL payload transfer. TCG block and register observations confirmed the
size rejection path and the -2 return to the caller, which continues to
its final check without having loaded the backup body. The loop at 0xefe8
was sampled twice, 450 ms apart. No SDHCI error was reported. There was no
handoff to U-Boot to select recovery. This does not diagnose a bad signature
on the backup, an absent GPT entry, or a failure of the physical card.

Scope: the unmodified storage and selection code of the P2.03 reference SPL,
same DRAM training shim, QEMU 11.1.4 rb, TCG one vCPU. Stop at the first
SML marker or 6 seconds of UART silence; P2.03 already ran the longer controls.
All 16 written extents were checked in each overlay. Stock base, both packages,
executable and P2.03 records retained pre-run SHA-256 values. No loader patch,
security policy change, real device test, installation or restore. Keep the
failure visible in the fidelity profile. Reject reliance on U-Boot redundancy
in any future recovery plan until a separate recovery path is verified.
Local numeric evidence only: `Local/tmp/point2/uboot-read-20261229T120919Z/storage-trace-summary.json`.

## Damage map of the partitions | 2026-12-28 · P2.05, recorded on 30 December

`damage_map.py` damages one thing at a time in a throw-away overlay: a partition erased, or one bit changed in the
middle of its data, then both copies of the parts that have a backup, the boot partitions of the card and the
partition table. The original loaders decide what happens. 101 cases, each started normally and with the recovery
key held: 202 starts on the Windows PC, TCG, one CPU.

| Damage | Normal start | Recovery start |
|---|---|---|
| `uboot`, erased or one bit | last stage SPL | last stage SPL |
| primary partition table, erased | last stage U-Boot | last stage U-Boot |
| `dtbo` or `l_agdsp`, erased or one bit | last stage U-Boot | last stage U-Boot |
| both copies of `uboot`, `sml`, `trustos`, `teecfg` or of the partition table, erased | last stage SPL | last stage SPL |
| both copies of `vbmeta`, erased | last stage U-Boot | last stage U-Boot |
| `boot`, `vbmeta_system` or `vbmeta_vendor`, erased or one bit; `socko` or `odmko`, erased | last stage U-Boot | kernel |
| `recovery`, erased or one bit | kernel | last stage U-Boot |
| the other 78 cases | kernel | kernel |

So four things have no safety net on the bench: `uboot` (P2.04 explains why its backup does not help), the primary
partition table, `dtbo` and `l_agdsp`. Damaging any one of them stops the normal and the recovery start.

Limits. "Kernel" means the first line of the kernel console: what Android does with damaged data later is not tested.
A damaged SPL cannot be judged, because the mask ROM that loads it is not available. One start per case. The map
predates patch 0012, but it only erases ranges and writes single bytes, which that fault does not touch. It describes
the bench, not the physical radio, and it is not a list of partitions that are safe to write. Private evidence:
`Local/tmp/point2/damage2/damage/damage-map.json` in the development root.

## Original kernel to its partitions, Android's init and the recovery program | 2026-12-30 · P2.06

**The original chain no longer ends at the first line of the kernel.** With the original SPL, SML, TrustOS, U-Boot,
device tree and kernel, on eight CPUs, the kernel now finds the eMMC, reads the original partition table and starts
Android's init from the original `system` partition. The recovery start reaches the original recovery program, which
runs and then asks for a reboot by itself. A register without a model is a bus error and stops the original kernel, so
nothing unknown was answered on the way. This closes the last step of plan point 2 on the bench.

| Stage | Evidence in the kernel's own messages | Host time, PC, TCG |
|---|---|---|
| kernel | first line of the console | 30 to 40 s |
| partitions | `mmcblk0: p1 p2 p3 ... p46`, HS200 | 38 to 51 s |
| init | `system`, `vendor` and `product` mounted from `super`, SELinux policy loaded, `init second stage started!` | 55 to 76 s |
| recovery | `starting service 'recovery'` | 72 to 86 s |

### Comparison with the radio

The `cache` partition holds six kernel logs that the radio saved in recovery. Order and numbers left out, **2,557 of the
2,640 kernel messages of the bench are in those logs too**, and init starts the same services in the same order. The
kernels differ in build date: the logs come from a later firmware. In the other direction 111 messages are in all six
logs and not on the bench. Almost all of them belong to the Wi-Fi, Bluetooth and GNSS chip, which has no model; the
others to the two Cortex-A75, to HS400 and the audio processor.

The kernel also prints the log of the secure system. **Its 139 lines are the same on the bench and in all six logs**,
numbers apart: TrustOS sets up memory, firewall and its services here as on the radio.

### Controls

`boot_chain.py verify` 16 of 16. New cases: Android to its init, the same with every unknown GPIO level inverted, the
recovery system to its program, and a negative one: with the table of the logical partitions erased the kernel still
reads the partition table and init never starts. `check_kernel_devices.py` 24 of 24, `check_boot_chain.py` 40 of 40,
`check_hw_i2c5.py` 14 of 14.

### What was added

Only `chain=on` uses these blocks. Every one follows the way the public Linux 4.14 driver uses it.

| Block | Behaviour | Limit |
|---|---|---|
| Idle CPUs in the PMU, patch 0016 | the original SML switches an idle CPU off with WFI; an interrupt starts it again at its reset vector | of the three values that SML accepts as "ready" the model shows 2, a laboratory choice |
| I2C0 to I2C4 | 16-byte queue and interrupts | no DMA |
| GPIO, external interrupts | level interrupts on lines with a declared level | an unknown input is an error, not a guess |
| DMA controller | memory copies and transmit requests | a device never sends anything |
| Mailbox, hardware locks | messages for the other processors wait | power, modem, audio and sensor processors do not run |
| Temperature, watchdog | constant 40 degrees; the watchdog warns and resets | no alarm |
| Trace components, touch GT911, delay line of the eMMC controller | identification as in the logs of the radio | no trace, no finger, no electrical timing |
| PLL words | the rates printed in all six logs | not read from a radio |
| GPU | declared as missing: registers read zero, the original driver gives up | no graphics in this chain |

### Mistakes corrected on the way

- The first reading of the stopped CPUs was wrong: a register picture taken at the start of the kernel was read as the
  end of the run.
- An interrupt that arrived while a CPU was switching off was lost, and that CPU never woke again.
- The calibration of the temperature sensors was put in fuse blocks 10 to 16. The SPL copies blocks 72 to 95 for the
  kernel, so every sensor read 72 degrees. Found when the messages of the bench were read again; now blocks 82 to 88.
- GPIO and PWM registers were missing from the saved state of the machine. The new test found it.
- The firewall kept the whole address of a protected register. TrustOS expects to read back the low bits only, reported
  an error and gave up that rule; the radio has no such line. The code of TrustOS also shows the reset values.

### Differences that remain

- Eight Cortex-A55 instead of six A55 and two A75. HS200, the logs show HS400.
- Start voltages and ADC of the PMIC, calibration of the PMIC fuses and both audio amplifiers are not modelled: the
  drivers print an error and go on, on the radio they do not.
- Without the GPU nothing is drawn. In a longer start of 230 s init launched 77 services and nothing stopped the
  kernel, but Android does not finish: `userdata` is in no backup, `/data` cannot be mounted, and this firmware does not
  format an empty `userdata` by itself.

### Reproduction

```text
python Emulation/QEMU/boot_chain.py run --until init --thread multi --exe QEMU --disk EMMC_IMAGE --output PRIVATE_FOLDER
python Emulation/QEMU/boot_chain.py run --recovery --until recovery --thread multi --kernel-log RADIO_LOG ... (same options)
python Emulation/QEMU/check_kernel_devices.py --exe QEMU
```

## Closing the memory and partition checks | 2026-12-31 · P2.07

**PASS on the PC bench.** This strengthens P2.06 at `66deda0`. It does not change QEMU, SPL, the DT, the guest
kernel, the boot images or any guest timeout. A check that accepted only the beginning of the partition list could
miss an incomplete scan. A last stage of “partitions” could also hide an unrelated hang. Neither is sufficient now.

### Reference and isolation

- Windows, QEMU 11.1.4, K706 `chain=on`, TCG, no survey device. Original 4.14.133 kernel. B04 limitations still
  apply: no mask ROM, RAM-only substitute for DRAM training, laboratory fuses and keys, no electrical timing.
- The trusted private SHA-256, length and modification time of the base QCOW2 agreed before and after the runs.
  A separate read-only comparison checked **49/49 regions, 5,148,525,056 bytes**: both eMMC boot areas, the two
  GPT ranges and the 45 acquired user-area partitions. No acquired `userdata` or RPMB; neither was compared.
- The two virtual GPT copies passed header and entry-array CRC, mirror, range and overlap checks. All 46 names
  and ranges matched the saved reference layout. The 244,252,672 sectors describe the user area only. This is not
  a test of whether the real bootloader can repair one GPT from the other.
- Each start used a separate disposable QCOW2 overlay. No permanent-operation alarm on accepted starts. No test
  overlay remained. The 101 fault scenarios in P2.05 and the earlier interrupted-update tests were not rerun.

### Original-chain checks

`boot_chain.py verify` passed **16/16**: 14 virtual starts and two cross-run checks. All four extended cases
below used eight Cortex-A55 vCPUs and required the verified-boot marker, one exact enumeration of p1 through p46
on `mmcblk0`, and the kernel's available and reserved memory adding up to 6,291,452 KiB with zero CMA reservation.

| Case | Kernel | All partitions | Last required observation |
|---|---:|---:|---|
| Normal | 31.3 s | 43.8 s | Android init, second stage at 64.6 s |
| Unknown GPIO levels inverted | 35.8 s | 48.4 s | Android init, second stage at 73.6 s |
| Recovery | 44.9 s | 61.7 s | Init starts the recovery service at 86.5 s |
| First MiB of `super` zeroed on overlay only | 30.3 s | 41.8 s | Expected `super-rejected` sequence at 55.8 s |

These are host observation times with two workers, not performance targets. The monitor pauses the guest to
sample its log. It looks more often in the negative case to catch the brief diagnostics before reset. Normal and
recovery paths require a SELinux policy load before the second init stage. Normal starts must also show successful
ext4 mounts of `system`, `vendor` and `product` from their respective newly mapped devices. Recovery need not
mount those volumes. The service start is not proof of a completed recovery, update or restore.

**Specific refusal.** After the full GPT scan, first-stage init reports two invalid logical geometry magic values,
identifies `super` as the unreadable metadata source, rejects the early mount and hands reboot back to the kernel.
The second stage is absent. A short scan, a single error, the wrong device, a timeout or exit alone, a panic, or an
unexpected working mount is not a pass. The diagnostic concerns logical metadata, not a failed AVB signature.

### Reproduction and scope

Use the commands in P2.06 with a fresh private directory. For the suite use `verify --exe QEMU --qemu-img QEMU_IMG
--disk EMMC_IMAGE --output PRIVATE_FOLDER --jobs 2 --quiet 90 --seconds 325` on the same runner. The two latter
limits are host observation limits. Keep a verified reference, not a partially written disk, as the backing file.
Firmware-free device suites: **40/40**, **24/24**, **14/14**. Public suite: **77/77**, including five new tests
covering synthetic GPT damage and incomplete or inconsistent guest evidence. Offline image and storage selection:
**11/11**. The general suite initially passed 180 of 181: the saved firmware and replay browser receipts
were for an earlier panel. Both tests passed again on loopback in disposable Edge profiles. The new captures
were verified and the earlier records retained. The complete rerun passed **181/181** with no skips or changes
to test expectations. These counts overlap; do not add them. The private results are under `Local/tmp/p207-20261231T104849Z` in the development root, not in Git.

This closes P2 only. R01 still has to identify a recovery path independent of U-Boot and account for the missing
backup data. No graphical Android boot, KVM run, live card, physical restore or safe-to-flash conclusion follows.

## P3/R01 — virtual reconstruction and interrupted repairs | 2026-12-31

**PC only.** The owner excludes testing a recovery on the radio. No physical connection or deployment. This is a
host-side reconstruction experiment on the original 4.14 boot path, not a flash procedure, installer run, OTA,
full Android boot or proof that a bricked unit can be recovered. The limitations in B04 and P2.07 still apply.
The operator's additional installer material is not a source for any run or part of this change.

### Reference and coverage

- The canonical V3 check verified 47 images, 46 GPT entries, 5,368 historical entries and 10,710 original files.
  The linked worktree's historical validator rejected the resolved path outside the alias. The same validation
  logic ran at the canonical root without weakening its containment check. All 49 source ranges matched the
  read-only stock image. Both GPT headers, arrays, CRCs, geometry and mirrors passed.
- The host populated a **new blank QCOW2 with no backing file** from 5,148,525,056 bytes: BOOT0/1, two GPT
  captures and 45 acquired partitions. Its 125,065,756,672 guest-visible bytes compared equal to the reference
  before and after the two control boots. This includes sparse zeros, not recovery of missing `userdata` or
  RPMB. This is not a full dump of the radio's live eMMC. Mask ROM, physical fuses, DRAM training and live
  calibration are not reproduced. No MCU update was involved.
- Windows, QEMU 11.1.4 K706 `chain=on`, TCG, eight Cortex-A55 vCPUs, two concurrent starts at most. In the
  stand-alone control, Android reached the second init stage at 54.8 s and the requested recovery service at
  67.2 s. Times are host observations of these runs, not performance comparisons. The normal check requires
  verified boot, the 46 partitions, RAM accounting, policy load and the three matching logical volume mounts.
  Recovery requires its service after second init, not merely kernel entry. No accepted start raised a
  permanent-operation alarm.

### Damage → interrupted host repair → resume

For each case the VM was started twice from the same erased state, never from the previous VM's writes.
Recovery used the emulated key rather than a `misc` request on the damaged disk. For the interrupted copy,
the host persisted a prefix stopping before the median occupied sector, verified the exact prefix followed by
zeros and reopened it as the backing of a fresh child. That child received **only the remaining suffix** from
V3. The interrupted parent remained incomplete. All seven finished logical disks matched the entire reference,
including unaffected ranges and gaps, and passed QCOW2 and both GPT checks. Fourteen separate post-repair
starts reached their requested observation point. The erased and repaired parents remained unchanged by VM
children. This simulates a stopped copy at one sector boundary, not controller write reordering, torn sectors,
physical power loss or filesystem durability.

| Erased range | Bytes erased | Prefix persisted | Normal before | Recovery before | Second init after | Recovery service after |
|---|---:|---:|---|---|---:|---:|
| `uboot` | 1,048,576 | 321,024 | SPL | SPL | 43.9 s | 55.0 s |
| GPT, first 34 sectors of user area | 17,408 | 3,584 | U-Boot | U-Boot | 67.1 s | 68.1 s |
| `dtbo` | 8,388,608 | 4,096 | TrustOS | TrustOS | 38.0 s | 45.2 s |
| `l_agdsp` | 6,291,456 | 1,273,856 | TrustOS | TrustOS | 48.1 s | 54.6 s |
| `boot` | 36,700,160 | 9,389,568 | TrustOS | recovery service | 36.9 s | 48.1 s |
| `recovery` | 41,943,040 | 12,940,288 | second init | TrustOS | 37.0 s | 44.3 s |
| `super`, first MiB only | 1,048,576 | 77,824 | liblp refusal | recovery service | 37.9 s | 45.5 s |

SPL stopped at the known fallback loop; the primary GPT case failed before verified boot. TrustOS denotes
the observed stop location after U-Boot, not an assertion about the cause inside secure code. The `super`
control required both geometry failures, the explicit liblp metadata and mount errors, and the reboot request.
Timeout alone did not qualify. P2.05's larger matrix was not rerun.

### Live child readback: a separate test

The closed **guest-written** overlay, not just its unchanged parent, was inspected after 15 additional host
seconds on the surviving path. No installation, repair command or package was supplied. Recovery with `boot`
erased and recovery with the first MiB of `super` erased left the corresponding range at zero. Normal Android
with `recovery` erased also left it at zero. None of these is evidence of automatic repair. The observation
window cannot rule out later writes or a separate interactive repair.

The first comparison targeted eight selected unit-specific ranges (`prodnv`, `persist`, `qfdata`, `qfdata2`, both
`l_fixnv` and both `l_runtimenv` copies). It reported no changes for both recovery-service samples but a
`prodnv` difference for normal init with `recovery` erased. **The first strict live-byte preservation check failed.** Its report and
nonzero exit were retained; they do not invalidate the pre-boot whole-disk comparisons. The first readback did
not retain the changed bytes. A separate matched observation is needed to classify live writes.

### Why the first protected-range result was discarded

Do not attribute the initial discrepancy to Android. The first paired measurement reported eight different
ranges on an intact VM child, while explicitly rereading all of `prodnv` on the same closed images produced
**zero differing bytes**. An empty QCOW2 child of a standalone parent then reproduced eight false differences
without launching a guest. The issue was specific to the nested raw region views of QCOW2 backing chains with
`qemu-img compare --image-opts` on this bench. This observation alone does not establish a QEMU defect at a
particular source line. Both positive and negative results of that method for live children are inconclusive.
The initial exit and four original reports are retained. The restored whole-disk comparison does not use
nested region views; neither did the direct read of the erased target in the guest child.

The replacement reads the complete logical interval at the top of each disk through the QCOW2 driver, requires
both lengths to match and compares the bytes. It never treats an error as a difference or accepts two short
reads. Eight ranges on each of four offline controls gave **32/32** expected outcomes: no guest writes, a write
outside those ranges, one changed bit in `persist`, and erasure of `recovery`. Direct base reads also matched
the raw V3 sources. The four top-level whole-disk comparisons identified exactly the unchanged child and three
changed children. The interrupted Android repair repeats also require the full disk to differ at the midpoint.
No changed field (including an ext4 mount field) is exempted from exact equality. The diagnostic field names
follow the [Linux ext4 on-disk description](https://docs.kernel.org/filesystems/ext4/super.html).

### Corrected matched control: normal init with and without recovery

Each observation used a new guest overlay. The recovery image was compared with the actual 40 MiB V3 range.
This is a passive observation of a normal boot with a separate recovery partition; no recovery code was invoked
in these four controls. The time window starts at observation of second init. An intact boot and the damaged
boot were run as a pair; the repaired boot and a second intact boot were the next pair.

| Guest parent | Second init | Further observation | Recovery partition at stop | Selected areas |
|---|---:|---:|---|---|
| intact-a | 41.5 s | 15.2 s | matches V3 | 8/8 identical |
| erased | 41.4 s | 15.2 s | still zero | 8/8 identical |
| restored | 56.5 s | 15.3 s | matches V3 | 8/8 identical |
| intact-b | 56.8 s | 15.3 s | matches V3 | 8/8 identical |

All 32 selected area comparisons were exact, including `prodnv`. Each trial checked 23,068,672 bytes of
unit-specific ranges on the closed guest child. None of these results explains unobserved later activity.
The preliminary `prodnv` indication was not reproduced with complete reads; it is not evidence of calibration
loss. The first four observations with the invalid comparator are not included here. Independently, direct
logical reads of all 49 ranges against the raw V3 files passed over 144 chunks, including the entire 4,100 MiB
`super`. This last check used 1 MiB I/O, with exact per-region slicing, not a byte sample or a nested slice.

### Direct repeat and recovery lifetime

The preceding seven-case table reports the first campaign. The three Android repairs were repeated in full
using the corrected protected-range reader. All three incomplete disks differed, all completed disks matched,
and all six starts reached their P2.07 targets. The normal `super` refusal was again explicit. The preceding
four critical cases did not use the faulty live-slice measurement and did not need rerunning.

| Erased | Surviving path | Observed after target | Erased range at stop | Repaired normal | Repaired recovery |
|---|---|---:|---|---:|---:|
| `boot` | recovery | 13.4 s | still zero | 36.1 s | 43.2 s |
| `recovery` | normal | 15.1 s | still zero | 35.8 s | 42.0 s |
| `super` | recovery | 14.3 s | still zero | 35.8 s | 43.3 s |

**Strict live-byte preservation: FAIL in one of three cases.** This time direct reads actually showed three
changed bytes in `prodnv` on normal init with `recovery` erased. All three were in the primary superblock:
one byte each of `s_mtime`, `s_wtime` and `s_kbytes_written`. Every byte outside those fields was unchanged.
The other seven selected areas were identical. Both recovery-mode samples had eight exact matches. The
strict comparison deliberately returned a nonzero exit. The earlier false-positive mechanism is not being used
to excuse this real metadata write. Host restore equality and guest write activity are separate results.

The two shorter windows ended in a Linux restart and the emulated PMIC reset, not in a 15 s observation.
The separate `recovery-watch` mode then observed recovery up to 45 s beyond service start, without an install
or repair command. The control paths used either GPIO 124 or the stock boot-control request in the VM's own
`misc` child. The target column compares `boot` for the first three rows, the first MiB of `super` for the last.

| Recovery entry | Service | Until stop | Target at stop | Selected areas |
|---|---:|---:|---|---|
| key-intact | 41.9 s | 15.6 s | matches V3 | 8/8 identical |
| key-boot-erased | 41.9 s | 16.1 s | still zero | 8/8 identical |
| request-intact | 39.4 s | 9.8 s | matches V3 | 8/8 identical |
| key-super-erased | 40.5 s | 16.0 s | still zero | 8/8 identical |

**All four restarted**, including the intact software-request and key controls. Each had the kernel restart
line and the emulated SC2730 PMIC watchdog reset; no sampled panic. That watchdog is the original kernel's
restart mechanism, not by itself evidence of a hang. `-no-reboot` ends each QEMU instance at that point. Only
the intact programmatic request captured a `sys.powerctl` reference in the last sampled kernel messages.
This R01 sample did not identify the sender (resolved in R01c) or establish a reboot loop. Nothing proves that the recovery UI
would stay usable, apply an update or repair missing bytes. The direct host restore is independent of the
**guest** U-Boot only because the host can write an offline virtual child. It is not a physical rescue route.

### Later normal init: does an untouched control write `prodnv`?

Yes. Three sequential normal boots, always in separate children, were observed for 40 host seconds after the
second init stage. One used the untouched stock reference, the next a child with `recovery` erased and the last
a V3-repaired child of that erased state. All guest processes remained present to the end of the window. The
comparison was made **after stopping** each individual VM, not on a disk still open by QEMU.

| Parent | Second init | Additional observation | Recovery range | `prodnv` changed bytes | Changed 4 KiB blocks |
|---|---:|---:|---|---:|---|
| intact | 28.8 s | 40.1 s | matches V3 | 53 | 0, 4, 5 |
| erased | 28.7 s | 40.1 s | still zero | 53 | 0, 4, 5 |
| restored | 33.3 s | 40.3 s | matches V3 | 53 | 0, 4, 5 |

- All three had the same counts and block set. Exactly three differences per run were identified in the
  superblock fields described above. The other 50 byte changes were not decoded individually. Matching
  counts do not establish matching field values, file contents or the root cause of each write.
- The V3 filesystem has one block group (1,280 blocks, 4,096 bytes each). The group descriptor identifies
  inode table start 4, with 1,280 inodes of 256 bytes; its 80 blocks are 4 through 83. Blocks 4 and 5 therefore
  belong to the inode table. Block 0 contains the primary superblock. No other block changed in the complete
  10 MiB partition. The seven other selected ranges remained identical. See the Linux [group descriptor](https://docs.kernel.org/filesystems/ext4/group_descr.html) and [inode layout](https://docs.kernel.org/filesystems/ext4/inodes.html).
- **Finding:** the fault is not necessary for these writes. The observed pattern on the repaired child also
  occurs on a clean start. The live partition is not byte-invariant; neither loss of calibration nor a
  calibration-preservation guarantee can be inferred. The original captures, reference and offline repair
  state are distinct from the live child. No byte was silently exempted from the check.

### Scope for the next operator

Reproduce with [the virtual restore runner](../Emulation/QEMU/README.md#virtual-restore-trials-p3r01).
Evidence is private under `Local/tmp/p3-restore-20261231T121233Z` in the development root. The primary evidence
is `rebuild`, `critical`, `direct-android`, `direct-activity`, `recovery-watch` and `mount-watch`. Initial
`android` and `activity` reports are retained for diagnosis of the invalid comparator and must not be used
for live-byte conclusions. The six primary reports represent **41 starts**, not 41 successful restorations.
Count each measured interval once, not as several independent tests. The reports contain aggregate results;
throw-away disks and guest logs are not part of the checkout.

At R01 the next steps were: attribute the write offsets (see R01b below) without printing per-unit data;
trace why the passive recovery requests a restart; extend the persisted-prefix control to interruptions during
actual guest writes. A new live observation must retain the raw equality result even if a difference is expected.
P3 is not a hardware release gate passed. The physical route remains suspended; no experiment on the owner's
radio. Missing `userdata`, RPMB and the unmodelled physical boot source remain explicit limitations.

### Final regression and isolation

Public 89/89, full offline laboratory 193/193, no skips. The 12 new `VirtualRestoreTests` are in both
suites; their counts overlap. The offline module ran through the same unittest loader as P2.07 without
adding to a historical archive. These are code/record regressions, **not** a replacement for the nonzero
live-byte result above. On completion the stock SHA-256, length and modification time still matched P2.07.
The repeated canonical V3 check returned the same verified inventory. All experiment QEMU processes and
temporary images had exited or been removed. No code or firmware was deployed. No physical restore was tried.

### P3/R01b — write attribution on `prodnv` | 2026-12-31 · Windows, virtual only

**Question.** Do the 53 changed bytes indicate loss of unit data during restoration? They do not show
that. A later observation, however, reveals a file overwrite that a final hash alone cannot detect. The
strict **live** partition equality test still fails. Offline comparison of the repaired disks is a separate
result. No firmware input changed and no physical recovery was attempted.

#### Coverage and failure controls

- Only original V3 inputs, Windows QEMU 11.1.4 K706 TCG, eight vCPUs, original loader chain and 4.14 guest,
  guest-facing temporary QCOW2 child. No writable backing file or original image as the VM disk. The same
  DDR-training surrogate, placeholder data area, simulated peripherals and separate temporary RPMB as R01.
  The inspector, recorder and synthetic control do not run on the radio. The CPU and timing of these tests
  must not be used to estimate physical service latency.
- The canonical inventory and recorded STOCK digest were checked first. Double-check the GPT range against
  the acquisition: `mmcblk0p1`, user LBAs 2,048–22,527 inclusive. The logical QCOW2 offset is 9,437,184,
  **not** the SD trace offset 1,048,576. The pinned `sd.c` logs the user address before adding the two 4 MiB
  boot regions. A preliminary live display used the wrong space and selected addresses from `great`;
  superseded. QMP `wr_bytes` on sd0 was zero even while writes were recorded, and is not evidence.
- The reader compares **every** controller write and erase command against the ordered guest-facing
  `blklogwrites` stream. It validates size, sector framing, flags and sequence, clips intersections, replays
  without modifying a disk and requires an exact 10 MiB reread of the closed guest child. This includes the
  5 MiB beyond the filesystem. No switch of boot region, unrecorded discard or incomplete log is accepted.
  A pure synthetic write, same-value rewrite and reset with flush all appeared in the observer. A matching
  final image alone would have missed them. No payload, timestamp value, private identifier or digest is
  included in the public evidence.
- Cross-check the group descriptor against ext4 allocations. One group, 1,280 blocks of 4 KiB, 1,280 inodes
  of 256 bytes. The inode table spans blocks 4–83. The mapper follows allocated directory entries, inode
  extensions and extents from the reference, not a list of trusted absolute offsets. Compare the **raw
  bytes** as well as the tree manifest (names, owner, group, mode, size, labels and file contents).
  The original short runs retained counts, not a list of all byte positions. The detailed mapping below is
  from new runs reproducing those stages; it does not retroactively recover a deleted child.

#### Three matched starts

110 additional host seconds from the original second-stage init marker. For the damaged run only `recovery`
was erased. The third uses a V3 repair on top of that same damaged state. Each guest has a fresh child.

| Parent | Init / end (host s) | SD operations checked, all eMMC | 512-byte requests to `prodnv` | Requests changing bytes | Net byte positions | Other seven protected areas |
|---|---:|---:|---:|---:|---:|---|
| Intact | 61.0 / 171.3 | 786 | 112 | 12 | 73 | Equal |
| Recovery missing | 52.2 / 162.5 | 808 | 136 | 12 | 73 | Equal |
| Recovery restored | 56.6 / 166.8 | 802 | 136 | 12 | 73 | Equal |

The controller and block logs agreed on 2,396 operations. Of 384 sector requests to this partition, 36
changed at least one byte at that point. The three **sets of 73 net positions** are identical, not necessarily
the values at those positions. Each guest touched blocks 0, 1, 2, 4, 5, 513 and 519. Additional requests in the
two longer sequences rewrote blocks 1, 2 and 5 unchanged; do not infer a fault-specific writer from timing.
Both sensor blocks received eight sector writes each in each of these runs. Not one of their bytes changed
on disk, even transiently. All ten regular file contents, modes, owners and the remaining 5 MiB matched. No
other protected range differed. Recovery remained zero in the damaged guest: this is not self-repair.

#### Complete p1 sector ledger for the six normal-mode windows

Cells are **submitted / changing** 512-byte requests in each 4 KiB block, relative to p1. The first three
columns are the matched starts above. The last three are a longer intact observation with the debugger,
a synthetic marker with the debugger, and a synthetic marker without it. No p1 erase in these six windows.

| Block | Area | Intact | Missing | Repaired | Longer | Marker + debugger | Marker only |
|---:|---|---:|---:|---:|---:|---:|---:|
| 0 | Superblock | 48/5 | 48/5 | 48/5 | 48/5 | 48/5 | 48/5 |
| 1 | Group descriptor | 16/0 | 24/0 | 24/0 | 24/0 | 24/0 | 24/0 |
| 2 | Block bitmap | 8/0 | 16/0 | 16/0 | 16/0 | 16/0 | 16/0 |
| 4 | Inode table | 8/2 | 8/2 | 8/2 | 8/2 | 8/2 | 8/2 |
| 5 | Inode table | 16/5 | 24/5 | 24/5 | 48/9 | 56/9 | 32/6 |
| 513 | MMC3630 profile | 8/0 | 8/0 | 8/0 | 8/0 | 8/0 | 8/0 |
| 519 | MMC3630 calibration | 8/0 | 8/0 | 8/0 | 8/0 | 8/1 | 8/1 |
| **Total** | | 112/12 | 136/12 | 136/12 | 160/16 | 168/17 | 144/14 |

Over these six windows only (excluding the preliminary pilots), all 5,242 eMMC controller operations
matched the recorder. There were 856 sector submissions to p1. Of those, 83 changed bytes at the time of
the request; 773 wrote identical data. Each window is counted once, not once per recorder. These totals
include both synthetic inputs and intervals of different lengths. They are **not** an estimate per boot.

No other p1 block was targeted. The group descriptor and block bitmap were rewritten identically,
even when timing changed. In particular, no request touched the inode bitmap at block 3 or the spare
partition tail. A changed sector can contain updates to several inodes. The controller trace identifies
the requests; the VFS observer below identifies logical callers. Buffered writeback, coalescing and repeated
identical writes prevent reliable attribution of each physical request to a single PID.

#### Which fields, which callers?

An additional, disposable guest used the TCG debugger **only** for observation; it is not a performance
measurement. No guest driver, init command, disk agent or instruction patch. Kernel entry points from the
original symbol table were verified in the running VM. The observer connected only to that VM through an
already paired local stream. It used TCG hardware breakpoints at `ext4_commit_super`, `blkdev_write_iter`,
`ext4_setattr` and `ext4_file_write_iter` after second init. It restricted evidence to the mounted device
179:1, or the equivalent raw block inode, using the 4.14 ARM64 structure layout, call stacks, operation type,
file position, size and task role. No task addresses or original times are exported. The debugger changes
scheduling; verify all outputs again against the independent block recorder, not debugger timing alone.

1. **Superblock, 3 net positions plus 2 transient.** The V3 filesystem has no ext4 journal and starts with
   `EXT4_VALID_FS` clear, not the same as the error bit being set. The ext4 allocation checks pass; this flag
   alone is not a corruption diagnosis. The normal fstab requests an ext4 check on `/mnt/vendor`. `init`
   made three `ext4_commit_super` calls on p1: setup, put, setup. Between unmount and the regular mount,
   `e2fsck` issued a 4,096-byte write at partition offset 4,096 and four 2-byte writes at 1,072, 1,076,
   1,082 and 1,400. The first group descriptor remained byte-identical. Final changed offsets 1,068
   (`s_mtime`), 1,072 (`s_wtime`) and 1,400 (`s_kbytes_written`). The recorded count incremented, reset
   and incremented; only the clean flag toggled on and back off. Offsets 1,076 (`s_mnt_count`) and 1,082
   (`s_state`) returned to their original values. A prior shorter pilot stopped here: 48 sector requests,
   five effective, **three** net bytes. This is not grounds to skip the integrity check.
2. **Ten directories, 50 net positions.** Inodes 2, 14, 17–24: mount root, productinfo, great, sensorhub,
   sensor calibration, enhance, battery, battery calibration, product OTP and audio. The original vendor common
   init rules at post-fs and post-fs-data re-apply the mode and owner on directories that already exist.
   Measured 13 `chmod_common` and 13 `chown_common` operations by `init` via `notify_change2` on these inodes.
   The last observed ctime seconds and nanoseconds matched the final inode values for **10/10**. One differing
   byte in `i_ctime` (inode offset 0x0c) plus four in `i_ctime_extra` (0x84) each. No change in epoch bits,
   file permissions or content. This explains the 53-byte pattern, including the superblock.
3. **Two MMC3630 sensor files, 20 more positions.** Inodes 25 and 26 reference blocks 513 and 519, with
   logical sizes 255 and 144 bytes. The task opened both with truncation (`do_truncate2`), then submitted
   144 bytes to inode 26 and 255 bytes to inode 25, both at file offset zero. The on-disk timestamps changed
   at inode offsets 0x0c and 0x84 (`ctime`) and 0x10 and 0x88 (`mtime`). The blocks were rewritten with
   identical payloads in the intact and repair comparison. A final hash cannot rule out loss of other input,
   or a risk between truncation and the replacement write.
4. **Display profile attributes.** A later instrumented interval reached 97 differing bytes. The additional
   24 positions in inodes 27–31 were all `ctime`, for CMS, 3D LUT, ABC, BLD and gamma. One byte of the BLD
   subsecond field happened to remain the same. No data block for these profiles was written. The number
   of differing bytes in a timestamp is not a fixed invariant or a count of actual filesystem operations.

#### Separating service names from process-name prefixes

The first instrumented guest supplied 38 p1 VFS observations up to the two file writes. Its follow-on disk
read also covered later display activity. A shortened Linux task name such as `android.hardwar` cannot identify
a HAL. A **separate** instrumented guest also watched `do_execveat_common` and associated the invoking task
with the exact executable from the acquired vendor service definition. The observer discards a match on a
new exec. It saw both expected service executions. Do not infer the process from its ABI or from a library
string. The event counts below are VFS-level actions, **not** one-to-one 512-byte operations.

| Observed task | Evidence on p1 | Calls in the marked observation |
|---|---|---:|
| `init` | temporary mount, unmount, final mount; reapply modes and owners on the ten directories | 3 commits + 26 attribute calls |
| `e2fsck` | group descriptor and four short raw superblock writes | 5 |
| `vendor.sensors-hal-1-0` | both truncation requests, 144/255-byte writes, then two mode changes | 6 |
| `vendor.enhance-hal-1-0` | five `chmod` calls on CMS, 3D LUT, ABC, BLD and gamma | 5 |

All 17 last observed change times matched the closed disk down to the nanosecond. The known service tasks
were matched independently for all six sensor operations and all five display operations. No sensor data or
per-unit strings were exported. Initial guest evidence passed up to second init. In the **late** debugger
sample the separate combined boot-evidence check returned false; its exact missing condition was not retained.
This is **not** counted as a successful full boot or a successful repeat of that combined check. It does not
negate the matched I/O evidence. Keep ordinary uninstrumented observations separate.

#### Synthetic input, not firmware or calibration repair

The test reads the directory entry, checks the file size, link count, group and exclusive single-block extent,
then inverts only the low bit of the last byte of the 144-byte MMC3630 calibration fixture in a **disposable
parent**. Its partition-relative offset here is 2,125,967. No fixed address is used for the perturbation.
The file is not a real calibration measurement. Android boots in a separate child; the host never edits the
acquisition, the standalone reference or the marked parent after preparation.

In the instrumented case, 1,034 card operations matched the block recorder. Of 168 requests to `prodnv`,
17 changed bytes at the time of writing. The 99 net differences from the marked parent included **98 metadata
bytes and the one deliberately changed byte**. That position was the only change outside the time/mount
classifier. Both complete sensor files equalled their V3 versions after the guest boot; the parent still
contained the marker. No other payload changed. The counter and clean flag returned to baseline. The display
HAL wrote no data blocks. This demonstrates overwrite of this one alternate input on this bench, not a promise
of unconditional replacement, successful calibration or recovery of arbitrary device-specific content.

#### Repeat without debugger

The independent 145 s post-init test reached second init at 63.7 s and was still running at 209.1 s;
no restart or kernel panic was observed. The guest checks passed through that init milestone. **Not** a
launcher or stability test. The card and block logs matched on 866 operations. Of 144 sector requests to
p1, 14 changed at least one byte at the time. The full 10 MiB replay matched the closed child. Of 79 net
byte differences, 78 were metadata (the usual 73 plus 5 `ctime` bytes in CMS); the only data difference
was precisely the test byte. The complete 144-byte file matched V3 again. The other sensor block never
changed and no display data block received a write. The marked parent retained the bit, the underlying
reference matched V3 and the other seven protected areas were unchanged. The whole partition did **not**
match the marked parent. The result is `measured`, not a preservation pass. This confirms that overwriting
the synthetic input did not require debugger intervention.

Keep the original receipts. The early decoder had labelled 20 positions in the normal trio and 24 in the
first late instrumented run as unknown. Replaying those recorded **positions** against the acquired inode
layout classified all of them (sensor times and display `ctime`, respectively). The same classifier leaves
one non-metadata position in **each** marked run and no unexplained positions in the unmarked runs. The
two instrumentation paths have different report schemas. No missing fields were inferred or treated as a
successful comparison.

#### Passive recovery controls: stop at the observed reset

These are four new **passive** starts, not installations. The requested 45 s post-service window was cut
short by a recorded kernel restart and PMIC reset in all four. Times below are seconds from the start of
each VM, measured on the host. The endpoint is not proof of another successful boot.

| Entry and parent | Recovery service | End | Matched eMMC operations | p1 requests | Net changed bytes on p1 |
|---|---:|---:|---:|---:|---:|
| Key, intact | 83.6 | 108.5 | 258 | 0 | 0 |
| Key, boot missing | 83.8 | 108.5 | 255 | 0 | 0 |
| Boot message, intact | 70.8 | 88.8 | 274 | 0 | 0 |
| Key, first MiB of super missing | 74.8 | 97.1 | 258 | 0 | 0 |

All 1,045 controller operations matched the block recorder in order. **No p1 write or erase**, not just a
zero final delta. The closed child in each test matched all 10 MiB of its parent. The other protected ranges
matched as well. There was no p1 ext4 mount message or panic. No recovery instruction to install, wipe or
repair was sent. The erased `boot` and erased `super` prefix remained zero. These results do not identify
the reset initiator or establish the behaviour during a real installation; they rule out p1 writes up to
these observed resets and nothing beyond them.

#### Scope and handoff

The normal VM fails strict live-byte preservation even without a preceding repair. The original 53-byte
pattern was reproduced in an intact run (64 sector requests, 11 effective, no payload block targeted).
The later sensor overwrite is an additional finding. Preserve the immutable source and pre-boot restore;
use independent test children. Do not suppress filesystem checks, skip a service, normalise an image or
infer corruption of the physical unit from this. Pending: test interruption between truncate and rewrite
on disposable virtual storage. The recovery reset is investigated in R01c below. Neither operation has been tried on
the owner's hardware, where recovery testing remains excluded.

Private aggregate receipts and the local observer remain outside the worktree under
`Local/tmp/p3-prodnv-20261231T163544Z` in the development checkout. The two early instrumented runs are
observer evidence, not additional regression passes. No guest disk, raw write log, service output, private
calibration values or identity information goes to the repository.

#### Regression and integrity after all guests stopped

Public 102/102 (6.5 s) and the complete offline module 206/206 (172.7 s), zero failures, errors or skips.
The public tests are a subset, not a second independent population. Thirteen new synthetic cases cover
recorder framing and order, replay, field classification, identical and transient writes, the marker guard,
a cross-boundary erase, no p1 request versus missing evidence, and invalid filesystem evidence. The
archive-free unittest loader did not append to the historical test archive. The tests validate the detector;
they **do not** turn the live-byte failure into a pass.

The recorded STOCK SHA-256, size and modification time matched after the runs. Canonical V3 returned
`VERIFIED`: 47 images, 46 GPT entries with matching copies, 5,368 historic checks and 10,710 original files
rechecked. No experiment VM or disposable disk remains. No OTA, deployment, radio access or publication.

Cross-checks: [Linux ext4 superblock](https://docs.kernel.org/filesystems/ext4/super.html),
[inodes](https://docs.kernel.org/filesystems/ext4/inodes.html), [Linux 4.14 chmod/chown](https://github.com/torvalds/linux/blob/v4.14/fs/open.c),
[Android 10 check_fs](https://android.googlesource.com/platform/system/core/+/refs/tags/android-10.0.0_r39/fs_mgr/fs_mgr.cpp)
and [Android 10 do_mkdir](https://android.googlesource.com/platform/system/core/+/refs/tags/android-10.0.0_r39/init/builtins.cpp).
The source references explain why these operations are plausible; the V3 layout, observed calls and
reconciled writes are the evidence for the K706.

### P3/R01c — why the original recovery restarts | 2026-12-31 · Windows TCG only

**Finding.** Entering this recovery is not a request to restore the system. Both intact entries produced
**no command**. The original QF recovery finalised that state, waited 5 guest seconds and deliberately
requested a normal reboot. The held-key entry first searched for USB media and waited an additional 6 s.
This is a difference from the AOSP interactive path, not a reason to change a watchdog, input driver,
display, partition, bootloader or recovery binary. This finding closes the initiator question for the
observed passive starts, not P3. No installation or physical test.

#### Reproducing and attributing the reset

The stock chain and the same Windows K706 TCG limitations as R01 apply: original V3 guest kernel and
recovery, RAM-only DDR-training substitute in the loader, eight vCPUs, an independent QCOW2 child per
start, no guest network, no real device or update medium. The virtual button means **GPIO 124 held low**
by the existing lab model. The comparison used an Android bootloader control block (BCB) requesting only
recovery, no operation arguments, with the button released. The full image remains immutable. The older
4 s kernel sample often missed the short power-control message. It was not evidence of its absence.

The stock cache has 128-byte inodes and its original feature flags indicate pending journal replay. It was
read only as a historical pre-replay view. Five of the six old `last_log` entries mention update arguments
and the other a wipe argument; **none** was used to drive a guest. In the first new BCB-only observation
there was no new or changed recovery log in the closed child's cache, no cache command file in the original
view, and both BCB fields were empty after the reset. The original log files would have been misleading.
The cache journal was not replayed against any original. Use the live printk record and the actual instruction
path instead. The full original boot and recovery kernel payloads compared byte for byte equal.

On the first new intact BCB observation, guest times from the kernel were:

| Guest s | Event |
|---:|---|
| 32.2529 | `init` starts the recovery service. |
| 46.6476 | `init` identifies the sender as `/system/bin/recovery` and the property as `sys.powerctl=reboot,` with an empty target. |
| 46.6759 | `init` reports its 6,000 ms shutdown timeout **after** receiving the request. |
| 46.6799 | `init` sends SIGTERM to that service, with the sender PID matching. |
| 47.3830 | `init` reports termination of that service by signal 15. |
| 48.642906 | Kernel reports restart with an empty command. SC2730 reset follows in the virtual hardware. |

This is not a process crash followed by watchdog recovery. The kernel's restart mechanism uses the SC2730
watchdog. The board's `sprd_adi_expire` then requests a QEMU guest reset. The bench stops at that reset
because of `-no-reboot`. A **repeating loop** was not tested. The BCB clearing and a continuously asserted
key must be distinguished when designing a multi-boot test. The pilot had 274 reconciled card operations,
zero p1 requests, and unchanged boot and protected areas. Two setup attempts that did not reach a verified
user decision were discarded: a virtual kernel field was not accessible on the initially selected vCPU;
then a kernel-only task check was mistakenly used at EL0. Neither is a recovery failure.

#### Original program: two instrumented intact guests

A separate local-only TCG observer followed the recovery exec in each VM. It checked kernel function bytes
and the original ELF header, identified the address space for the running recovery, and verified the active
translation table and corresponding original instruction on every reported EL0 decision hit. The task check
uses the EL1 view, not the user stack pointer. Only debug execution stops and reads, no instruction writes,
property injection or changed guest registers. Timing is affected by the observer. Neither an isolated string
nor the existence of an AOSP code path was accepted as proof. Both guests passed the original recovery-stage
checks, recorded the requesting executable, rebooted through `init` (RESTART2 with an empty command), had
no sampled panic or permanent-operation alert and left p1 and the original STOCK image unchanged.

| Selected observation (relative to this recovery ELF only) | Virtual key | BCB request only |
|---|---|---|
| Kernel `androidboot.recovery.type` and decision at `0x249f0` | 2, forced USB | 0, normal |
| `0x25538`, `0x2554c`, `0x25580` | Wait 6 s, neither USB partition nor whole disk accessible | Not executed |
| `0x258cc`, `0x258e8` | `/udisk1/update.zip` check negative, missing package branch | Not executed |
| `0x24b34`, `0x25b8c` | No package; no-operation path | Same |
| `0x25bd8`, `0x25c04`, `0x26308` | Debuggable flag true; background 3, status 3 | Same |
| `0x26498`, `0x2649c`, `0x26510`, `0x26534` | BCB clear succeeded; command-file unlink reported ENOENT | Same |
| `0x26584`, `0x265ac`, `0x265b0` | Sync; sleep argument 5 s, returned with zero remaining | Same |
| `0x2661c`, `0x217b4`, `0x218a0`, `0x2191c` | Return action 1; default normal reboot | Same |

No package installation, wipe, sideload or 20 s error-wait site was observed. Code 3 here denotes the
no-command state, not a successful installation. The background selection does not prove that pixels were
visible. The final 5 s are **not** the entire startup time or a wait for user input. In particular the
forced path's USB delay and the shutdown timeout are different, even though both mention six seconds.

For comparison, [Android 10 r39 recovery](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/recovery.cpp)
would call `prompt_and_wait` for `INSTALL_NONE`. The observed vendor paths went directly through cleanup,
the 5 s wait and return to the [main dispatch](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/recovery_main.cpp).
Reference names: [INSTALL_NONE](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/install/include/install/install.h),
[NO_COMMAND](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/recovery_ui/include/recovery_ui/ui.h),
[REBOOT](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/recovery_ui/include/recovery_ui/device.h).
This is a behavioural comparison, not evidence that QF compiled the exact tag or that all recovery entry
paths behave the same.

#### Independent control without the debugger

`restore_trials.py` has an opt-in `recovery-reset` measurement. The four original passive controls retain
both the card and `blklogwrites` recordings. Only after the recovery service starts does this mode request
a faster host-side printk sample. It deduplicates by guest timestamp and line. The sender test requires a
unique service start, the exact empty-target request and its sender in the subsequent init record, no prior
observed exit, a single later empty-target kernel restart, a PMIC reset and no sampled panic. A matching
SIGTERM is checked separately, by PID, without recording the PID. Unknown evidence stays `unresolved`.
The report distinguishes guest printk/console seconds from the host time used to run each instance. The
reported duration includes QEMU scheduling effects; it is not a physical boot-time claim.

The first parallel diagnostic set was **failed**, not counted. On a key entry with missing boot, QMP closed
when the guest restarted. Windows still reported the process alive briefly; a second host stop failed with
connection reset 10054. The previous code incorrectly tried to stop the closing connection. The new trace
accepts this order of events **only** on an already observed recovery start, with an actual closed connection,
a clean process exit within 5 host seconds, one kernel restart, one PMIC reset and no console panic. An I/O
failure, live process, missing marker, duplicate reset or failed exit remains a failure. Host observation is
now capped at 90 s after service detection only in this mode (the first pair needed over 43 s). This cap
neither triggers nor delays a reboot in the guest. The failed receipt is retained separately, not overwritten.

The repeat completed with a fresh receipt after checking all 49 acquired ranges. Two concurrent guests at
most. The intervals are measured **from the start of the recovery service**, not from power-on. Host columns
are cumulative seconds per QEMU process; guest intervals use the kernel clock. Do not add host and guest
times or combine sector counts from R01b, the pilot, the failed run and this repeat.

| Passive entry and disk | Type | Service to request, guest s | Request to kernel restart, guest s | Service / end, host s | Matched card operations | Watched range at exit |
|---|---:|---:|---:|---:|---:|---|
| Key, intact | 2 | 22.297 | 2.124 | 89.1 / 126.5 | 258 | matches V3 |
| Key, boot missing | 2 | 22.421 | 2.060 | 88.9 / 126.2 | 255 | still zero |
| Boot message, intact | 0 | 15.840 | 2.235 | 82.8 / 111.2 | 258 | matches V3 |
| Key, first MiB of super missing | 2 | 22.263 | 1.815 | 89.0 / 122.7 | 258 | still zero |

In **all four** cases: one service start, one empty-target reboot request from recovery, SIGTERM only
afterwards, one kernel restart and PMIC reset, no sampled panic and no permanent-operation alert. The
command and recovery fields in the BCB were empty after exit. All 1,029 card commands in this repeat were
reconciled. No write or erase intersected p1 and all eight protected areas per guest matched their parents.
The missing ranges remained zero, not repaired. This is **not** evidence of installation readiness or a
functional emergency recovery procedure. The two instruction traces on intact guests explain the internal
branch; the four independent controls confirm the initiator without debugger timing. They do not prove the
USB controller works with real media or that an installer would preserve identity and calibration.

Private workspace `Local/tmp/p3-reset-20261231T180928Z` in the development checkout (outside Git):
`recovery_route_probe.py` is the original-image-specific observer, `reset.json` is the failed collection,
`reset-verified.json` is the completed four-case measurement. Re-run the passive collector as documented
in the [QEMU guide](../Emulation/QEMU/README.md) with a **new** private report. Do not publish raw logs,
image bytes or private identifiers. No guest disk or live guest was retained.

**Next virtual question:** distinguish a missing USB mass-storage device from a present, empty medium in a
separate controlled trial. Use neither a real package nor a write instruction. A persistent menu, an install,
rollback, interrupted writes and any physical recovery remain outside this result.

#### R01c checks and limits

The guard tests passed 32/32. Public suite 109/109; full offline lab 213/213, no skips, failures or errors.
The lab used the standard loader, with 193 independent cases and 20 in the two idle-only classes after VM
exit. Counts overlap; the public and focused suites are not additional independent lab cases. No update
to the historical test archive. After the guests exited the STOCK SHA-256, size and modification time still
matched, and V3 verification returned `VERIFIED` (47 images, 46 GPT entries with matching copies, 5,368
historic checks, 10,710 original files rechecked). No kernel, firmware, factory artifact or physical device
was altered. W-19/W-20 and physical validation are not cleared by this finding.

### P3.1 — virtual USB mass storage for the original recovery | 2026-12-31 · Windows TCG

**Question.** On the held-key path, can the original kernel and the original recovery distinguish no
medium from an accessible but empty drive? This is a device-detection experiment, **not** an installation,
a successful mount, an unattended restore, or evidence of a usable physical unbrick path.

#### What was added

The original recovery DTB describes a SharkL5/SharkL5Pro dual-role MUSB block at `0x5fff0000`, length
`0x2000`, level-high SPI 69 (INTID 101). It starts in peripheral mode. The acquired kernel has the MUSB
SPRD glue, dual role, SPRD DMA V3 without link FIFO, USB mass storage, SCSI and SD disk support built in.
Six historical physical recovery logs show the controller and root hub, not a successful USB update.
The physical logs also contain the deferred supply and PMU regmap warnings. Those messages by themselves
are not a diagnosis of the missing medium.

* Start from `410a6d3` on `experimental/pi4-kvm-gicv2`. This experiment uses **neither KVM nor the Pi**.
  Pinned QEMU 11.1.4 has a USB core and SCSI storage but no matching MUSB host. Patch 0018 builds the
  controller supplied in `src/hw/usb/sprd_musb.c`. `k706.c` replaces only the no-cable latch, only with
  `recovery-usb=on` and the original chain. Direct boot and ordinary chain runs keep the old behavior.
  No new controller was inserted into the DTB. No firmware bytes, authentication, AVB, boot options,
  recovery decisions or guest timers were altered. The existing SPL DDR training approximation remains.
* Reference for the register interface: [UNISOC Linux MUSB sources](https://github.com/strongtz/linux-sprd/tree/d834a127aa46356c63bd5a59bc6d86c66ea371be/drivers/usb/musb),
  in particular `musb_regs.h`, `musb_sprd.c`, `musb_host.c`, `sprd_musbhsdma.c` and `sprd_musbhsdma.h`.
  The public driver is a reference, not a claim of source identity. Checked the actual guest's writes
  to DEVCTL.SESSION and OTG_EXT_CSR.HOST_FORCE_EN. A pre-attached virtual device does not trigger a
  connection while the core is in peripheral mode. The guest enables interrupts, resets the port,
  addresses the device, reads its descriptors, chooses a configuration and issues SCSI commands.
* One high-speed root port. EP0 PIO, indexed/flat views, read-to-clear core IRQ status, channel masks and
  completion clears, serialized bulk IN/OUT via 16-byte V3 list nodes with 36-bit addressing. Actual QEMU
  USB packets, including asynchronous completions, cross the device boundary; there is no fabricated
  SCSI answer or block node. Restrict descriptor and buffer accesses to non-secure ordinary DDR; reject
  MMIO, gaps, span crossings, the SML/TrustOS carve-out and invalid lists. No passthrough. No RAM state
  migration for this experimental device. ConfigData, version, 10 ms settling, transaction pacing and
  resource limits are assumptions. No physical PHY/VBUS, analog timing, clock/reset gating, hub, gadget,
  offload, alternate speed, concurrent bulk or isochronous validation.

#### Failures and discrimination

1. Previous control binary: key entry led to the original recovery at 75.6 host seconds; a root hub and
   host mode already existed with the legacy register bank. A service-requested reboot with no disk is
   the baseline, not proof of a broken driver. First staging and one-shot monitor issues were excluded
   from the results. HMP subsequently identified one high-speed QEMU MSD on the new controller.
2. First attached guest enumerated the actual high-speed device and bound `usb-storage`, then reset the
   device instead of creating a disk. TX channel 5 rejected its first transaction. The four passing
   synthetic USB tests were insufficient: a fifth reproduced the rejection on TX1 without any firmware.
   A Windows scratch-cleanup race in that attempt also disqualified it. No raw log was needed for replay.
3. Selecting the non-secure address space explicitly was appropriate but **did not fix the failure**.
   The pinned `ldl_le_p` returns signed `int`. Combining that value with a high nibble before converting
   the low word to `uint32_t` sign-extended bit 31, exactly where K706 DDR begins. The 36-bit address
   check then correctly rejected the wrong value. Fixed both list and data addresses, not the limits.
   The next SCSI guard reported UNIT ATTENTION, sense 06/29/00, expected once after power-on. The test
   now checks that response and REQUEST SENSE before requiring ready, capacity and two-sector data.
   No guest-side workaround. The next cold guest reached recovery at 77.5 host seconds, with a read-only
   removable `sda`, 131072 sectors of 512 bytes and no controller error. Host times include observation.

#### Which branch did the original executable take?

A **separate** local, cold, instrumented boot reused the R01c observer, adding the two mount returns
`0x255e8` and `0x25764` (ELF offsets). Matched the executable bytes and active page-table context at the
executed sites. Hardware execution stops only, no guest code patch, command, file or register injection.
The debugger perturbs timing. Do not use this run for throughput or count it as the unattended pair.

| Original decision | R01c key, no device | P3.1 key, unformatted USB disk |
|---|---|---|
| Forced media search | type 2, 6 s wait | type 2, 6 s wait |
| Partition access, `0x2554c` | negative | negative: no `sda1` |
| Whole-disk access, `0x25580` | negative | **zero**: `sda` accessible |
| Whole-disk mount, `0x25764` | not reached | negative, as expected for raw zeros; no errno claim |
| Package check, `0x258cc` | no usable medium | negative, package absent |
| Outcome | NO_COMMAND, REBOOT | NO_COMMAND, BCB cleared, sync, 5 s wait, REBOOT |

The independent observation correlated a completed 4096-byte READ(10) at LBA zero. Recovery itself
requested the restart, followed by init, the kernel and the PMIC. No install, wipe, sideload or automatic
repair was observed. The negative mount on a disk with no filesystem says nothing about a valid FAT volume.

#### Matched cold boots, no debugger

`restore_trials.py --case recovery-usb --jobs 1` compared all 49 V3 areas before boot. Same controller,
GPIO 124 held low, eight virtual CPUs, original verified boot path, fresh eMMC child and scratch RPMB for
each case, no command in the starting BCB. No USB path argument: `null-co` with read-zeroes **and**
read-only enabled, 64 MiB, no MBR or filesystem. Recovery and eight protected areas were read back after
clean VM exit. The report finished `measured` with `controls_confirmed` and `base_unchanged` true. The
full run including input and closed-child checks took 312.2 host seconds. These are observations, not
timing claims about the radio. As in R01c, kernel log reads briefly pause the VM.

| Observation | Port empty | Blank device |
|---|---:|---:|
| Host seconds from QEMU launch to recovery first observed / end of guest observation | 78.1 / 108.2 | 83.4 / 116.5 |
| Recovery service start, guest s | 36.816 | 39.908 |
| Forced host, guest s | 44.215 | 49.670 |
| High-speed device / `usb-storage`, guest s | absent | 49.945 / 54.040 |
| Capacity / removable disk attached, guest s | absent | 55.575 / 55.921 |
| USB CONNECT / high-speed port reset completions | 0 / 0 | 1 / 2 |
| EP0 / bulk IN / bulk OUT completions | 0 / 0 / 0 | 34 / 32 / 20 |
| Successful capacity / READ(10) commands | 0 / 0 | 3 / 1, 4096 bytes from LBA 0 |
| USB writes / transport faults / unfinished tracked commands | 0 / 0 / 0 | 0 / 0 / 0 |
| Recovery reboot request / kernel restart, guest s | 56.168 / 58.143 | 61.967 / 64.149 |
| Controller-to-block eMMC requests reconciled / `prodnv` writes | 258 / 0 | 258 / 0 |
| Recovery and protected ranges unchanged | yes, 8/8 protected | yes, 8/8 protected |

The high-speed port resets are initial USB negotiation, not VM restarts. Capacity and reads are joined
by tag across parsed SCSI requests, actual bulk bytes, successful completion and status wrappers. The
kernel identified the read-only removable disk with the expected geometry. Both boots were type 2;
one normal request from recovery, no prior unexpected exit, kernel and PMIC restart, no panic or permanent
alarm, BCB command and recovery fields empty. Matched `prodnv` replay and closed-child bytes do **not**
mean that the whole throw-away eMMC was unwritten. The base passed SHA-256, size and mtime checks.

**Timing caveat:** 6.252 guest seconds separated the host-mode log and the final disk attachment log. The
latter preceded the reboot request by 6.046 s. Neither marker is the precise start or end of the userspace
6 s wait. The separate traced access succeeded; the unattended pair proves disk enumeration and traffic,
not a timing margin or a successful userspace mount on every boot. Keep the original timeout. Recheck the
actual access and mount path on the empty partitioned medium in P3.2 before considering any package tests.

#### P3.1 outcome and limits

**PASS on this Windows TCG bench: absent vs present, block recognition and real reads.** The removable
medium has no partitions, no filesystem and no package. A partition mount, valid installation, recovery
from interruption, rollback, MCU behavior and physical recovery are **not tested**. This result makes no
claim about any particular physical USB port or power supply. No change to the stock image or to the radio.

| Check | Result |
|---|---|
| Focused synthetic recovery and prodnv tests | 35/35 |
| Public suite in this checkout / full offline lab | 112/112 and 216/216, no skips; lab 184.652 s |
| QTest chain, kernel devices, HW-I2C5 on the new binary | 45/45, 24/24, 14/14; five USB cases included in the first group |
| V3 integrity after guest exit | VERIFIED: 47 images, both GPTs (46 entries), 5368 historic checks, 10710 original files |
| STOCK image | private SHA-256 matched again after all guest exits |

Counts overlap; the public and focused sets are not extra laboratory cases. No historic results archive
was modified. The isolated binary is in the private `bin-p31` stage. In the development checkout, the
ignored `Local/tmp/p31-usb-20261231T195644Z` contains `paired1.json` (matched controls) and `decision.json`
(instrumented observation). Early filtered diagnostics are separate and do not constitute acceptance.
Do not publish these records. No temporary guest overlay or real media retained. Reproduce the unattended
case using the [QEMU guide](../Emulation/QEMU/README.md) and a new private report. P3 remains open.

### P3.2 — one empty FAT32 partition and the recovery mount | 2026-12-31 · Windows TCG

**Question:** can the stock K706 recovery find a partition, mount it, and handle a missing package?
Do not substitute an Android UI, a successful boot or a kernel disk message for this test. This is a
virtual-only storage test, not an attempt to update, restore or interact with a physical unit. No media
from the owner, no installer, real USB, OTA, wipe request, special BCB command or boot-check changes.
The existing in-memory SPL DDR assumption, eight virtual CPUs, key levels, type 2 entry, verified boot,
original kernel/DT and original recovery remain as in P3.1. No change to the guest waits or to the USB
transaction schedule. A separate `bin-p32` stage adds bounded virtual-clock diagnostics only.

#### Medium, controls and acceptance limits

`Emulation/QEMU/recovery_fat.py` constructs **all** bytes inside a fresh trial directory, without mounting
a filesystem on the PC or accepting a media path. Geometry follows the FAT32 on-disk layout (Microsoft
[FAT specification](https://aeb.win.tue.nl/linux/fs/fat/fatgen103.pdf)). Sector numbers below are absolute.

| Structure | Value |
|---|---|
| Disk | 131072 sectors of 512 bytes, 64 MiB, MBR, one inactive primary type 0x0c |
| Partition | LBA 2048–131071 inclusive, 129024 sectors (63 MiB), no other partition |
| BPB and FSInfo / backups | 2048 and 2049 / 2054 and 2055, 32 reserved sectors |
| FATs | 2080 and 3073, 993 sectors each, identical at creation |
| Data | one sector per cluster; 127006 clusters, 127005 free; root cluster 2 at 4066 |
| Contents | no label entry, no files, no directory entries, all unused data zero |

The validator checks the structures and the complete image. A separate USB BOT QTest reads seven key
sectors, including both FAT starts, over the virtual bus. The fixture is immutable at the block backend.
`fat32-ro` exposes it as write protected; `fat32-cow` adds a fresh writable QCOW2 over **the USB seed only**,
inside its own write recorder. Neither uses the guest eMMC as the USB disk. Each boot has a different
temporary eMMC overlay and RPMB scratch space. Test all of the following independently:

- Guest USB enumeration, actual capacity, protection and only `sda1`; join completed SCSI commands to their
  data and status. On the negative control this establishes discovery only, not that userspace tried a mount.
- On the positive control read the MBR, BPB, FSInfo and root, and record a FAT state transition. Match every
  WRITE(10) to its block record; reject any changed bytes outside the primary volume state, including a
  transient change subsequently undone. Compare the replay to a fresh readback of the entire closed USB disk.
  A dirty final volume is not a clean exit. The seed is rechecked separately.
- Re-read the recovery partition and eight protected areas after guest exit; reconcile controller and eMMC
  block writes and the `prodnv` replay, require no `prodnv` writes. Check the BCB, initiator, kernel and PMIC
  restart, panic and permanent-operation alarms. Verify the reference before and after. None of these tests
  claims a write-free eMMC overlay or an ability to recover real hardware.

A separate synthetic reference copy was exported **after** the tests to the ignored local path
`Local/k706-qemu/media/P3.2-empty-FAT32.img`, re-read in full, checked against the generated geometry
and marked read-only. It contains no device-specific data and is not a radio recovery disk. It is not
an input to the automated controls. Each trial still regenerates its own clean seed.

#### Why read-only is not equivalent to an empty writable stick

Original recovery first waits 6 s and checks whether `/dev/block/sda1` exists. Only if absent does it try
`/dev/block/sda`. The partition call requests `vfat` at `/udisk1` with `iocharset=utf8` and flags `0x10`
(`MS_SYNCHRONOUS`, **not** `MS_RDONLY`). It later checks the existence of `/udisk1/update.zip`. A negative
existence check after a failed mount is not proof that the root of the medium was inspected.

The Linux 4.14 reference paths are [mount_bdev](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/v4.14/fs/super.c#1075),
[blkdev_get_by_path](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/v4.14/fs/block_dev.c#1685)
and [fat_set_state](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/v4.14/fs/fat/inode.c#652).
The first requests write access unless the mount is read-only. The second can reject that on a protected
block device. On a writable FAT32 mount Linux sets bit 0 at offset 65 in the primary BPB; that bit can be
cleared at unmount or on remount read-only. A dirty-to-clean transition alone does not distinguish those paths.
The vendor kernel and original executable are checked separately, not assumed identical to upstream.

#### Enumeration race: a missing hardware response

The first protected and writable boots occasionally showed `sda1` **after** both userspace `access` calls
had failed. Even with the key held and no error reported by the USB core, a kernel announcement later in
the same boot does not establish that userspace saw the partition. Initial host-role to `sda1` log intervals
were 6.390 and 11.172 guest seconds. Separate diagnostics with virtual-clock stamps and the old register
behavior found 5.417–6.507 s in four samples. An occasional successful mount without a debugger
was also possible. Neither a missing filesystem nor an issue with the original 6 s wait explains the
large variability on its own. The timer delay to dispatch summed across **all** packets was 72–112 ms;
most of the interval was between transfers, particularly after EP0 IRQ acknowledgement.

1. The recovery DT contains `sprd,sharkl5pro-musb`. In the actual 4.14 `musb_sprd_probe` the matching
   compatible enables the same flag tested in both `musb_default_read_fifo` and `musb_default_write_fifo`.
   This agrees with [the SPRD glue](https://github.com/strongtz/linux-sprd/blob/d834a127aa46356c63bd5a59bc6d86c66ea371be/drivers/usb/musb/musb_sprd.c#L1079),
   [the EP0 FIFO workaround](https://github.com/strongtz/linux-sprd/blob/d834a127aa46356c63bd5a59bc6d86c66ea371be/drivers/usb/musb/musb_core.c#L127)
   and [the register map](https://github.com/strongtz/linux-sprd/blob/d834a127aa46356c63bd5a59bc6d86c66ea371be/drivers/usb/musb/sprd_musbhsdma.h#L14).
   To avoid losing FIFO data, request global DMA pause, poll for quiescence, move PIO bytes and release.
   The bounded loop permits up to 262145 reads **per transfer**. This is a software bound, not a measured
   poll count on the radio.
2. In the prior *optional* MUSB model, `MUSB_DMA_PAUSE` at `0x5fff1000` was just a latch. Writing bit 0
   returned `0x00000001` even after 250 ms with an idle controller: bit 16 never became set. This is
   distinct from a per-channel cancel or an interrupt. It explains how the driver can eventually move data
   despite an incorrect device response; it is not a firmware defect.
3. The corrected model returns `0x00010001` on an idle request, and zero again on release. The grant bit
   is read-only and conditional. Outstanding asynchronous packet data completes first; new descriptor reads,
   new bulk packets and continuation packets wait while paused. Release re-arms only pending work. EP0 PIO
   remains available. No controller IRQ is invented. Lost sessions and cleared channels cannot resume a stale
   transfer. The idle/packet-boundary behavior is a model, not a silicon latency measurement. Multiple
   simultaneously active independent channels remain outside this serialized BOT subset.
4. A targeted QTest proved that a held list cannot fetch an invalid placeholder, the real list can start on
   release, a two-packet read stops halfway with the second half untouched, and release finishes the transfer
   with the right tag and intact guard bytes. Additional controls cover a software attempt to write ACK,
   PIO and disconnect, repeated release and cancellation while parked. These tests use no guest firmware.

#### Direct confirmation in the original executable (separate from the unattended runner)

Use the same private, loopback-only TCG observation method as P3.1. Confirm the original recovery ELF,
current task/address space and the instructions at the observed sites. Observe, do not change, system
call arguments, return values, guest clock or decisions. Two new boots of the corrected build matched
all sites; both reached `sda1` before the check. Neither took the whole-disk fallback. A previous host-only
diagnostic failed its own final check because its code reused the variable holding the input stamp for a USB
sector. An independent reread agreed with the private SHA-256, size and mtime. That diagnostic is **not**
counted as a pass. The replacement collector and both independent final runs checked the parent again.

| Observation | Read-only FAT32 | Identical seed + writable USB child |
|---|---|---|
| Controller host role / single `sda1`, guest seconds | 39.728 / 42.404 | 47.253 / 49.557 |
| Interval using unrounded timestamps | 2.676 s | 2.303 s |
| DMA pause sequences requested / observed / released | 22 / 22 / 22 | 22 / 22 / 22 |
| Userspace wait / partition existence | 6 s / return 0 | 6 s / return 0 |
| `mount_bdev` opening the device for write | **-30, EROFS** | opened; block device not read-only |
| Recovery `mount` return | negative | **0** |
| Successful READ(10) / WRITE(10) | 1 / 0 | 5 / 2 |
| Root inspected on the synthetic partition | no | yes, LBA 4066 |
| Expected pathname `F_OK` / package pointer | negative / null | negative / null |
| BCB cleared, p1 equal, original parent unchanged | yes | yes |

In the protected guest **the observed error is EROFS**, not a prediction of EACCES from a later branch
in the reference source. The block open had already failed. The writable path emitted the stock UTF-8
charset warning about case sensitivity. This is not a mount failure. Only the expected lowercase pathname
was tested. Both followed the absent-package path, NO_COMMAND, BCB finalisation, sync, a 5 s final wait
and a normal restart request to init. No install, wipe, sideload or fallback to whole-disk mount. There
is no basis to call the deliberate reboot a crash or the protected failure a corrupt filesystem.

#### Independent cold pair without a debugger

`--case recovery-fat32` completed in 348.6 s wall time including preflight, two boots, post-mortem
readbacks and input checks. All 49 acquired ranges checked against the V3 reference; private STOCK
SHA-256, size and mtime matched again after the run. No real `userdata` or RPMB is inferred. The matched
pair observes the unmodified driver, bus and block traffic without tracing the recovery executable.
`measured` and both controls confirmed. Use guest printk differences **only** as discovery intervals,
not a benchmark of hardware speeds or an exact measure of the userspace search window.

| Measurement | Protected control | Fresh writable child |
|---|---:|---:|
| Wall time from VM creation to exit observation, s | 127.7 | 106.6 |
| Guest host role / storage / only `sda1`, s | 57.908 / 58.492 / 59.900 | 43.285 / 43.812 / 45.176 |
| Host role to `sda1`, guest s | **1.993** | **1.891** |
| DMA pause request / ACK observed / release | 22 / 22 / 22 | 22 / 22 / 22 |
| Interrupt ACK to next EP0 submission, 32 intervals total | 1.140 s | 1.121 s |
| Dispatched / completed USB packets | 95 / 95 | 121 / 121 |
| High-speed resets / EP0 / bulk IN / bulk OUT | 2 / 34 / 33 / 21 | 2 / 34 / 47 / 33 |
| READ(10) commands and data | 1, 4096 B (MBR region) | 5, 6144 B (MBR, BPB, FSInfo, FAT 1, root) |
| WRITE(10) / block writes / USB recorder flushes | 0 / 0 / not recorded | 2 / 2 / 2 |
| Transport faults / tracked unfinished requests | 0 / 0 | 0 / 0 |
| Volume state byte / sectors different at exit | 0 / 0 | 0 → 1 → 0 / 0 |
| Recovery reboot request / kernel restart, guest s | 71.037 / 73.292 | 55.920 / 57.754 |
| eMMC requests reconciled / `prodnv` writes | 258 / 0 | 258 / 0 |
| Final recovery image / protected ranges matching V3 | yes / 8 of 8 | yes / 8 of 8 |

In the writable case the kernel also emitted the UTF-8 diagnostic at 49.322 guest seconds. The two
512-byte writes both targeted USB LBA 2048; only byte 65 changed during the run. Independent block
replay agreed with the closed QCOW2 and the entire 64 MiB logical view returned to the exact synthetic
seed. No unexpected file, extra payload or root entry. The empty BCB, key entry, type 2, one restart
request **from recovery**, and subsequent kernel/PMIC restart were confirmed twice; no kernel panic or
permanent-operation alarm. Do not infer that the eMMC was never written: it was the base that remained
immutable, and the disposable eMMC children were checked separately from the USB recorder.

#### P3.2 disposition and regression evidence

**PASS for this specific Windows TCG experiment:** partition detection, real writable VFAT mount of a
synthetic empty medium, missing-file handling and normal reboot by the original recovery. Write protection
was a deliberately negative control. With the corrected model the four FAT32 observations (two traced,
two unattended) had host-role to `sda1` intervals between 1.891 and 2.676 guest seconds. This does not
set a universal timing bound, and a missing archive is not an installation or a successful recovery.

**Earlier controls re-run, not reused:** after the fix the debugger-free P3.1 pair was repeated (318.9 s
including all checks). No device produced no USB traffic. The zero-filled read-only medium still produced
a removable disk with no partition, one completed 4096-byte READ(10) at LBA 0 and no writes. Both guests
requested a normal reboot. The 49 inputs matched; 258 eMMC requests reconciled per case, zero `prodnv`
writes and no recovery or protected-area differences. No host disk, firmware ZIP or physical unit was used.

| Check on the resulting sources or binary | Result |
|---|---|
| Recovery and `prodnv` synthetic tests | 42/42 |
| Public suite in the worktree | 119/119, no skips |
| Final complete offline lab | 223/223, 0 failures, 0 errors, 0 skipped; 121.764 s |
| Source-only copy, no inputs or Git state | 118 passed, 1 private-record test skipped by design; that test passed locally |
| QTest boot chain / kernel devices / HW-I2C5 | 49/49 (9 USB included), 24/24, 14/14; 87 total |
| V3 source integrity after the trials | VERIFIED: 47 images, mirrored GPT with 46 entries, 5368 historical checks, 10710 original files |
| STOCK eMMC image | private SHA-256 verified again after both pairs |

The first complete run had 10 errors: a file-spec loader did not have the sibling Python module on the
search path. Test order hid the dependency in the earlier public subset. Fixed the standalone loader,
not the tests. All 10 existing cases then passed alone, as did isolated imports from a fresh source-only
tree, the repeated public and complete lab suites, and all 9 USB QTests again. The package-import path of
the original trials and the emulated hardware did not change in that correction.

Counts overlap, do not add them. Private summaries under the development checkout's ignored
`Local/tmp/p32-usb-20261231T204143Z`: `paired-fat32.json` (unattended pair), `ro-ack.json` and
`cow-ack.json` (separate matched observations) and `p31-after-ack.json` (fresh earlier pair). The
pre-fix timing data are diagnostic only. No trial overlay is a deployable image. Reproduce the paired
checks using the [QEMU guide](../Emulation/QEMU/README.md) and fresh, private reports. P3 remains open:
no payload acceptance, recovery from interruption, rollback or physical validation. No owner-device test.

### P3.3 — same-build K706 stock reinstall on isolated USB and eMMC children | 2026-12-31

**Scope.** PC/Windows, QEMU 11.1.4, TCG, eight vCPUs, key entry. Existing SPL RAM-only DDR training
substitute. Original SML, TrustOS, U-Boot, kernel, DT, stock recovery and updater. No physical device,
real USB, network, queued BCB command, modified package, debugger, key injection, wipe request or
change in verification policy. No use of the external carOS installer. No acquisition of real `userdata`
or RPMB is claimed. This is the stock 2026 K706 full OTA **on its own release**, not a version transition.
The 2023 archive is older; the separate carOS recovery header issue remains out of scope.

**Input controls.** The initial hash checks, all 49 eMMC acquisition ranges, original recovery and
empty BCB passed. ZIP: 2,470,661,318 bytes, 31 members with matching CRCs, pinned local identity.
K706, platform 7862, board condition, timestamp, incremental revision, SDK 29 and full block type
checked. The packaged certificate matches the single public anchor in V3 recovery. OpenSSL verified
the original detached Android CMS over all 2,470,659,738 signed bytes using only that anchor. This is
not, by itself, the guest's verdict or a manufacturer identity check. Never publish the records.

**Negative control against a false positive.** A 97.0 s independent reconstruction in fresh temporary
files found all 16 direct prefixes (54,559,718 bytes) and every defined 4 KiB block already present
in the acquisition. Prior cache contained a success record and several historical logs. A simple hash
match, reboot or search for a success string would therefore be a false test. The script writes the
five primary/backup pairs (U-Boot, SML, TrustOS, TEE configuration and vbmeta), two subordinate
vbmeta images, DTBO and two modem targets, then updates dynamic metadata and partitions, `socko`
and finally `boot`. It does not replace SPL or recovery. A later package-cache cleanup requests `/data`;
that synthetic volume is not representative of owner data.

| Target | New blocks | Zero | Erase, not defined payload |
|---|---:|---:|---:|
| product | 295052 | 1236 | 0 |
| vendor | 76094 | 278 | 0 |
| system | 670055 | 1975 | 1003 |
| socko | 12449 | 2066 | 4685 |
| Total | 1053650 | 5555 | 5688 |

**Transport.** A synthetic 3 GiB disk presents just one MBR/FAT32 partition at LBA 2048. Its root
contains only the unmodified archive (`update.zip`, matching short alias, first file LBA 14372). The
USB overlay and recorded eMMC overlay are distinct. The opt-in `hs-burst` controller path groups at
most 13 high-speed 512-byte transactions per 125 µs microframe, at most 8 microframes per dispatch,
within the original DMA request. This is a timing model, not a physical bandwidth measurement. It
is off by default. EP0, OUT, DMA pause and status checks remain required. The ten USB QTests passed,
including a 61,440-byte read traversing two descriptors and two dispatch windows.

**Measurement notes.** First run provisional SD counters used a missing 8 MiB offset. They are excluded:
the authoritative audit adds both eMMC boot areas to controller user addresses and checks every operation
against the independent block log. The guest addresses and data were not affected. The initial USB checker
also expected the empty-volume metadata pattern from P3.2. On opening the archive the guest additionally
updated the short entry last-access date (root-sector bytes 50 and 51) to the FAT epoch. The revised
check permits that specific date or the original one; no exception for names, sizes, other timestamps,
file payload or unused sectors. Do not change a guest clock to conceal this difference.

#### Trial01 — deliberately blank unacquired userdata: FAIL, useful negative control

Type 2 entered from the original key path. The service appeared at 59.6 wall seconds after guest start;
`sda1` at 32.807 guest seconds. 42,421 completed reads, 2,473,083,904 bytes transferred, covering all
4,825,511 archive sectors. Four completed writes (BPB dirty/clean and last-access date twice) and four
flushes, zero transport faults and zero pending requests. The original observation process rejected
that directory timestamp after the guest had already exited. Its failure receipt is retained, not edited.
A separate observer captured the closed USB layer before temporary cleanup. Independent full readback
against the verified seed and replay of all four writes proved only those metadata transitions, a clean
volume and identical package. **This checker failure did not cause the guest failure.**

The new recovery reports confirm its signature check, all four block patches and an actual **failure**.
After `boot` the script requires an F2FS mount of `/data`. V3 has no acquired user data; the base is
all zero there. The guest kernel recorded two F2FS magic mismatches on p46. The updater recorded mount
`EINVAL`, then `Failed to unmount /data: No such volume`, script abort, status **7**, error **25**.
In the [Android 10 mount and unmount implementation](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/updater/install.cpp),
mount failure can return an empty string and unmount without a volume returns null. The [updater](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/updater/updater.cpp)
returns 7 for evaluation failure; [25 is generic script execution failure](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r39/otautil/include/otautil/error_code.h),
not a signature verdict. These references explain the observed sequence; they are not a claim that the
vendor binary is identical to AOSP.

Despite this, **all payload comparisons and all required sector writes passed**, including the exact
ERASE addresses and counts for system and socko. All 8,741,967 SD requests matched the independent
recorder, with 6,448 additional flushes. Both LP layouts and mirrors checked, the BCB was clear, and no
writes, erases or final differences affected the eight protected areas, recovery, Boot0/1 or either GPT.
The OTA and original eMMC remained unchanged. Guest install timer 5,638 s; one normal reboot request
from recovery at guest 5,706.828 s; kernel restart 5,712.105 s and PMIC reset, no panic. Whole control
including host checks 6,345.4 s. No normal post-boot of the failed child was allowed.

**Unexpected write, kept in the record.** In addition to housekeeping (`uboot_log`, `misc`, `cache`),
264 sector writes on `great` touched 22 distinct 4 KiB blocks, 18 different at exit. The recovery's
post-update path mounted it. One empty `protect_dir/first_boot_after_update_fail` directory appeared:
40 objects became 41, no removal, only the existing parent directory changed. No net change in any
other existing object's content or inode, including `car.config`. The remaining traffic mapped to the
superblock, group descriptors, allocation bitmaps, inode tables and internal journal. No blanket write
exception was added. The failure marker is an independent negative signal, never an acceptable success.

#### Trial02 — isolated synthetic F2FS control

Same OTA, verification, machine, kernel, guest program, key, timing, USB and 49 acquired ranges. A new
intermediate QCOW2 contains **only** the previously unacquired p46 filesystem. `make_f2fs` 1.16.0 produced
an Android sparse file; seven bounded raw runs (61,440 B) over verified zero space. 119,917,211,648
filesystem bytes; 19,968 B left at the end (16 KiB encryption-footer reserve plus 3,584 B alignment).
Both F2FS superblocks, the 4 KiB geometry, encryption support, every new allocation and both GPTs were
checked before boot. This is not the owner's encrypted filesystem. The ordinary synthetic ext4 Android
fixture cannot answer the explicit F2FS request. New independent eMMC/USB children, never resumed trial01.

**Overnight checkpoint · 2027-01-01 00:22 UTC — INTERRUPTED BY REQUEST.** Trial02 reached the service
at 62.6 s from VM start. All 4,825,511 archive sectors transferred. Last sample: 1524.4 MiB of super
writes requested. The audit waiter was cancelled and the guest session interrupted before completion.
No associated process remained. This is neither a guest failure nor a successful install or a controlled
power-loss experiment. `STOPPED.json` supersedes the stale live receipt. Do not boot or reuse this child.
Use a new directory and the F2FS control from a verified base next time. No final source recheck of this
interrupted run. Public 131/131; clean source-only 130 passed and one private-record case skipped by design;
12/12 OTA synthetic, 10/10 USB QTests. Full lab, all device suites and final V3 comparison still due.

#### Trial03 — positive same-build control | 2027-01-01 · Windows TCG

**PASS for the virtual reinstall and the specified cold boot checkpoint.** New trial from `a127f78`;
no use of either failed/stopped child. This is **not** an upgrade to another release or carOS. The only
intentional input change relative to trial01 was the separate synthetic F2FS seed on unacquired p46,
with the geometry described above. No change to the stock images, recovery, updater, boot checks or
command, and no console correction. The eight-vCPU bench, training surrogate, signed 2026 full archive,
stock recovery trust, GPIO key and instrumented mass-storage path were the same. All 49 source ranges
matched. SHA-256, sizes and modification times of the eMMC reference, OTA and private seed matched their
pre-run checks after the trial. A new closed-image read confirmed the guest installer duration.

| Independent check | Result from the closed trial03 evidence |
|---|---|
| USB transport and payload | 42,421 completed reads, 2,473,083,904 bytes including filesystem traffic; coverage 4,825,511/4,825,511 archive sectors. Four USB writes and four flushes. Dirty-state sequence 0 → 1 → 0, access date as expected, file unchanged. No transport fault or unfinished command. |
| Guest installer | New `last_install` success, correct target build; new `last_log` with whole-file verification and product, vendor, system, socko patch events. No abort, status 7, error 25 or outstanding cache journal replay. No reuse of the old success record. |
| User data | New `last_kmsg` reports F2FS mounted with checkpoint on p46, no magic mismatch or updater mount/unmount error. 264 sectors written, highest end 20,975,616 bytes, inside the generated filesystem. Superblocks and footer reserve unchanged. |
| Payload | All 16 direct targets matched, with explicit prefix writes and unchanged tails. 1,059,205 defined new/zero blocks matched, none missing. Both logical layouts and metadata mirrors intact. ERASE coverage exact: 8,024 sectors in super and 37,480 in socko. |
| Storage | 8,776,035 controller requests matched independent records; 5,100 flushes. No request or final difference in the eight protected areas, recovery, either boot area or either GPT. `cache` and `uboot_log` housekeeping erases are not payload. Do not add overlapping sector counts as if they were unique. |
| QF result | `great`: 264 sector writes, 22 touched blocks, 18 different. Only `protect_dir/first_boot_after_update` added, 40 objects became 41. Existing configuration and all other objects outside the parent unchanged, no replay pending, zero unexplained blocks. This is the **success** counterpart of trial01's failure directory. |
| Reset | Empty BCB command and recovery arguments. One empty-target reboot requested by the recovery executable, kernel restart then virtual SC2730 reset. No sampled panic or permanent-operation alarm. |
| Post-install cold boot | Only after 13/13 independent gates: new grandchild without USB or forced key, SPL → SML → U-Boot → verified boot → kernel → expected partitions → second init. Matching `system`, `vendor`, `product` mapper mounts and SELinux policy before second init. No change to the completed trial03 parent. |

**Times in separate domains.** Guest installer timer **2,640 s**. The recovery service started at guest
12.046 s, requested restart at 2,679.946 s and Linux restarted at 2,682.708 s. Host elapsed to the
recovery service from VM start **33.5 s**; final VM trace sample **2,818.9 s**. The trial including
preflight and final source checks took **2,876.0 s**, excluding the independent audit and second boot.
On that next cold VM, verified boot was seen at 10.8 s, kernel at 14.7 s, the partition list at 18.8 s
and second init at **27.0 s** from VM start. Sampling and I/O distort real time; do not extrapolate to
the head unit or infer a speedup from the different duration of trial01.

**Finding.** The earlier status 7 was reproducible as a dependency on the unacquired data filesystem,
not evidence of a bad package signature. Supplying a valid, *empty* F2FS in scratch resolved the
observed blocker. The control says nothing about the owner's encrypted data, a launcher, a different
release, a downgrade, real eMMC power loss or a means of recovery on the physical unit.

### P3.4 — interruption during original recovery writes | 2027-01-01 · Windows TCG

**Question.** What does the unmodified boot chain actually do on the next cold start without the USB
medium after an update is interrupted? This is the outstanding real-guest-write case from R01, not a
request to alter the BCB, repair a filesystem or disable a check. The condition for starting was the
positive trial03 with its post-boot, not a reusable update child. See the [procedure](../Emulation/QEMU/README.md).

**Boundary fixed in advance.** Another fresh signed same-build install, on an independent empty F2FS
seed. Stop at the first observed 8 MiB of `super` writes after 15 early direct targets; reject 32 MiB
or more, `socko`, `boot`, `userdata`, `great`, an unexplained event or a late stop. Require a confirmed
QMP pause and exit **without** Android shutdown. QEMU can drain I/O. This is loss of guest execution,
not a power interruption in a real controller. Read the closed layers, compare all early prefixes, the
recorded writes and neighbours over **every** allocated or touched page. Leave the actual BCB unchanged.
Boot a new child with normal GPIO levels and the MUSB host still present **without** storage. The QEMU
process exits on a guest reset (`-no-reboot`); a second clean machine starts on a further descendant only
after controller, write-log, cold route and reset attribution checks. No resume of CPU or device state.

#### Trial04 — pilot, including the failed expectation

- At 429.34 host seconds the paused run had covered all 4,825,511 USB archive sectors. Two writes, FAT
  dirty (0 → 1), no USB fault or incomplete transfer. The closed archive was intact; this top and its
  dirty filesystem were **not** used again as a stick. 51,802 SD requests and 41 flushes; 42 checked
  1 MiB pages. Fifteen verified prefixes and 16,400 distinct sectors of `super` (8,396,800 bytes),
  none of the late destinations. Zero net sector differences on any OTA target. BCB: `boot-recovery`,
  recovery program and `--retry_count=1`, **no package path**. Not an installation success receipt.
- **Cold 1:** type 0 rather than the original forced USB type 2. Service at 29.6 host s. One restart
  request from the recovery program, 7.608 guest seconds after start; one normal kernel reboot and one
  emulated PMIC reset. 291 SD requests, housekeeping only. BCB cleared. No media activity or payload writes.
- **Cold 2:** normal kernel, expected mapper mounts, SELinux and second init at 23.6 host s. 58 SD requests,
  no USB transfers and no target or protected writes. **Original three-area footprint check FAILED:**
  `metadata` (p42) received 24 sectors. The trial04 report remains negative, not edited into a success.
  The cut, parent chain, V3 reference, private seed and archive all passed their unchanged checks.
- **Independent control, no update:** sibling of the cut on the unmodified seed; no preceding recovery,
  forced key or medium. Normal init at 28.7 host s and 58 SD operations. The same strict footprint check
  **also failed**: the same 24 sectors in the same order, the same 30 changed bytes in five sectors and
  **byte-for-byte identical final 16 MiB**. Neither strict failure was waived or overwritten. The
  independent offline recheck below re-read the closed parents and matched both recorders.

#### Why p42 changed

The two normal boots started with exactly the acquired p42. It already had the ext4 needs-recovery flag
and one committed transaction in the internal journal (inode 8). The descriptor was for block 4 only,
with LAST_TAG, the expected transaction number and corresponding commit. The stored 4 KiB journal payload
was **exactly** the final inode block. Checking the firmware archive alone cannot explain or detect this.

| Ordered p42 requests | Actual effect over the acquired view |
|---|---|
| Sectors 32–39, block 4 | The committed data is the inode table block. Exactly the 24 bytes of `i_ctime` for directory inodes 12–17 differed; no regular file payload change. |
| Sectors 0–7, block 0 | Four bytes differed in `s_mtime`, `s_wtime`, `s_mnt_count` (one additional mount) and `s_kbytes_written` (4 KiB increase). |
| Sectors 1104–1111, block 138 | Two bytes differed in the JBD2 superblock: sequence advanced by two and log start changed from 1 to 0. The ext4 needs-recovery bit remained set in the mounted snapshot. No claim of a clean unmount. |

These are volume-relative sectors, **not** eMMC addresses. References: [ext4 superblock](https://docs.kernel.org/filesystems/ext4/super.html),
[inode fields](https://docs.kernel.org/filesystems/ext4/inodes.html), [JBD2 layout](https://docs.kernel.org/filesystems/ext4/journal.html)
and [Linux 4.14 recovery passes](https://github.com/torvalds/linux/blob/v4.14/fs/jbd2/recovery.c).
No host mount, journal replay into a file, filesystem check with repairs or guest modification. This is
separate from the p1 sensor observations and from the logical partition metadata **inside** `super`.

**Repeat criterion, defined before trial05:** require a no-install normal sibling on a new seed, then an
independent interrupted install on that same seed. The raw housekeeping-only check remains visible. Only
on normal init require the exact V3 journal descriptor, payload, commit, field-level result, sector order,
no extra or transient data, plus **complete equality of p42** against the no-install sibling. No blanket
permission for `metadata`, no new recovery write allowance. A changed target or protected region stops the
sequence. The older two negative reports are not the positive control. All generated evidence stays private.

#### Trial05 — path reproduced, raw equality failed by two bytes

A fresh sibling reached normal init at host 23.3 s. The separate OTA guest was paused at 468.92 s.
Again: 51,802 SD requests, 15 complete early prefixes, 16,400 distinct sectors in `super`, no later
targets, no net payload change, same package-less BCB and dirty synthetic FAT after interruption.
The USB archive was intact. First cold boot again took the recovery route (type 0), cleared the request,
then restarted normally via the recovery process, Linux and SC2730; 291 requests. Second cold boot
took the normal route with logical mounts and policy, second init at host 51.5 s and 58 requests.
Neither reboot touched a payload or a protected range. All frozen parents and source checks passed.

The original equality criterion **FAILED**. Both normal starts had kernel p42 recovery complete, ext4
mounted and successful init mount events. Both independently passed the same journal and sector checks.
In all 16,777,216 bytes, the two outputs differed **only** at 1,068 and 1,072, the low bytes of the
little-endian `s_mtime` and `s_wtime` words. They were both 4 s in the control and 11 s in the post-cut boot
on the relative bench clock. No other change. The 7 s difference is in the two clock values, not the
measured host boot time. The trial did **not** save independent guest clock samples at mount, so it is
not retroactively qualified. The negative receipt is retained as generated.

**Clock pilot before a new pair.** A separate unmodified guest on the untouched seed, no OTA or medium,
reported p42 recovery complete at guest 11.074199 s, mounted at 11.089578 s, and a successful mount
return at 11.090624 s. The two disk words were both 11. No clock or program modification. Linux 4.14
[`ext4_setup_super` and `ext4_commit_super`](https://github.com/torvalds/linux/blob/v4.14/fs/ext4/super.c)
use whole seconds for the mount and write fields. The guest printk timestamp is not generally civil time;
the following prediction is specific to this measured bench clock, **not** the physical RTC.

**Trial06 criterion set in advance.** Require unique ordered first init, p42 journal recovery completion,
mount, successful mount return and second init. The two ext4 events must be in the same guest second.
Predict both little-endian superblock words from that measured second of **each** paused guest, before
opening its closed layer. Reject ambiguity, out-of-domain time or mismatch of **any** reconstructed byte,
including either clock. Also compare the two full volumes directly, retain raw equality and number of
clock bytes differing, and reject any difference outside those two independently verified words. The two
checks answer different questions. No timestamp is set, no field of either image is normalised on disk.

#### Trial06 — paired interruption and two cold boots, 1 January 2027

**PASS for observing this bounded route with reconciled writes. Not an installation, repair or rollback
PASS.** New independent full run after the clock pilot, using the verified trial03 evidence only as a
prerequisite. No reuse of an interrupted or completed guest disk. All parents were checked before and
after use. Wall time **1,194.6 s** including preflight, the independent no-update sibling, the interrupted
install, two cold observations and readbacks. The 49 acquired V3 ranges matched. Original eMMC, signed
archive, generated seed, frozen cut, control and each cold parent were unchanged by their descendants.

| Stage | Host observation | Independent evidence |
|---|---|---|
| No-update sibling | Normal init at 48.7 s | 58 SD operations, normal GPIOs, no USB medium or BCB request. Loaded SELinux and mounted the three logical volumes. |
| Guest interruption | Paused at 838.81 s from that VM's start | 51,778 SD operations and 51 flushes, 41 checked pages. 15 verified early prefixes and 16,400 distinct sectors of `super`. No later target. No net change on **any** OTA target. |
| Cold 1 | Recovery service at 65.6 s | Type 0, service at guest 27.527377 s, one `reboot,` request at 38.986752 s, normal Linux restart at 40.810208 s then PMIC. 291 operations: only `uboot_log`, `misc` and `cache`. BCB clear. |
| Cold 2 | Verified boot 21.6 s; kernel 31.2 s; partitions 39.5 s; normal second init **55.9 s** | 58 operations. Both init stages in order, SELinux policy and mapped `system`, `vendor`, `product` mounts. Empty BCB; no observed reset by the checkpoint. |

**At interruption:** USB coverage 4,825,511/4,825,511 package sectors, 42,421 completed reads, two writes,
no faults or unfinished transactions. The closed USB overlay had the expected mount bit still set; complete
archive readback matched, unlike a clean normal unmount. The BCB retained a retry count of one but no
package path, as in the earlier pilots. Neither cold guest had a storage device on USB, made any USB
transfer, or wrote/erased a payload destination or protected area. No panic or permanent-operation alarm.
The first recovery boot cleared the command; it did **not** resume rewriting the package.

**Normal-boot p42 result:** both normal boots had a single ordered journal-recovery, mount and successful
mount-return sequence between first and second init. The control reported recovery complete at 12.378743 s,
mount 12.394287 s, return 12.395630 s; the post-cut guest at 10.841009 s, 10.849548 s and 10.850392 s.
Predictions of 12 and 10 whole seconds respectively matched both timestamps on each disk. Each full 16 MiB
prediction including its own clocks matched, with the same 24 ordered sectors and the same committed
journal payload. **Strict raw equality between the two outputs: NO**, with two clock bytes different;
**equality outside the clock fields: YES**, zero unexplained differences. The flag requiring recovery is
still set on the mounted filesystem. The two previous failures remain negative receipts.

**Limits and next test.** Three separate interrupted guests took the same retry → recovery → normal-init
route. Only the last used the complete pre-registered paired clock evidence. No package path is not proof
of how the program would behave with a stick left in place. All firmware targets already held this release;
normal init would be possible even if no update were applied. This is **not** evidence for recovering from a
mixed build, replacing erased bytes, changing version or preserving real data. A distinct subsequent
virtual-only question is the same interruption with the original medium still present through the cold
start. Preserve the actual FAT state; a freshly rebuilt clean stick is a different experiment. No real-unit
recovery attempt, key change, hardware approval, launcher claim or carOS result.

#### Regression and integrity checks after the paired run

- **252/252** offline laboratory tests, none skipped. **148/148** public-profile checks including 17 new
  interruption tests. **81/81** targeted boot, recovery, storage and interruption checks (overlap, not
  additive). Source-only run documented in the logbook; the digest-presence test requires a private record.
- Same Windows bench binary, firmware-free QTests: **50/50** boot chain (includes ten recovery USB),
  **24/24** original-kernel peripherals, **14/14** I2C5. No skipped device test.
- Read-only final reference check using the canonical private paths: 47 acquired images verified, both GPTs
  agreeing on 46 entries, 5,368 historical checks, 10,710 original files rechecked. The standalone eMMC and
  the original OTA matched their recorded SHA-256. The V3 acquisition excludes `userdata` and RPMB.
- Reproducible procedure and isolation boundaries: [QEMU guide](../Emulation/QEMU/README.md). Keep all logs,
  media, source fingerprints, per-unit data, and execution receipts out of Git. W-19/W-20 remain blocked.

### P3.5 — medium still on the port at the next cold starts | 2027-01-01 · Windows TCG

**Question:** after the real guest-write interruption in P3.4, does keeping the same USB disk attached
make the original recovery rediscover the signed package or reapply any of it? This is **not** the
original key entry, a new BCB, a reformat, an extra recovery command or a carOS installation.

#### Paired design and custody

- P3.4 trial06 is the absent-medium comparison. Use its exact point of loss of guest execution: 15 early
  direct targets and 8,396,800 bytes in `super` already written, no changed firmware sectors. No second
  approximation of the cut time. Revalidate the P3.3 signed positive control, original kernel and 49 source
  ranges, both GPTs, seed geometry, cut, the no-update sibling and the no-stick restarts. The inputs to each
  arm include the same real recovery-generated message with a retry count but no package path.
- The saved USB **upper** layer is not a complete disk. Compose it over the verified lower bytes on a
  new temporary path; the clean lower file alone is never connected for these cold boots. Check all 3 GiB
  against the FAT structure, archive, length and free space and independently check the original USB writes.
  In particular, the volume dirty bit is still set and the post-access directory state is preserved. The
  interrupted archive had 4,825,511 covered sectors. No host mount, filesystem repair, guest-clock adjustment,
  package replacement, forced GPIO or command edit. The archive remains subject to stock trust checks.
- Each cold start uses its own eMMC and USB children. On the second, **both** parents are the closed results
  of the first. No resumed CPU, RAM, live device or bus-power state. The control concerns a physically
  present *modelled device at each cold power-up*, not a bus powered continuously during an actual outage.
- Check QEMU's USB object and attached property, port number, USB listing and writable block recorder
  **before guest observation and again at init**. Independently observe MUSB session/role, connection,
  transfers, Linux recognition, SCSI commands with CSW and eMMC target writes. An empty USB log alone is
  not proof. Require no SCSI write, no data allocation in its upper layer and equality of the full closed
  USB view to its incoming parent. Full hash checks of the standalone eMMC and signed OTA and of 19 private
  input files before and after the run, plus per-boot parent checks. All artifacts stay private.

#### Trial07 — actual recovery and normal boot

| Observation | P3.4 trial06, absent | P3.5 trial07, retained |
|---|---|---|
| Initial entry | BCB, type 0 | Same BCB, type 0. Device attached to port 1 and writable recorder present. |
| Recovery service from VM start | 65.6 host s | 67.9 host s |
| Request for normal restart | One from recovery | One from recovery. Service at 29.112446 guest s, request at 40.867682 s, Linux restart at 42.640058 s then SC2730. |
| Writes before restart | 291 controller requests, BCB cleared | Same per-partition counts: `uboot_log`, `misc`, `cache`. BCB cleared. No target or protected-area request. |
| Following cold start | Normal second init at 55.9 host s | Normal second init at 57.9 host s. SELinux, `system`, `vendor`, `product` confirmed, not the UI. |
| Normal storage | 58 operations | Same counts. p42 clock prediction matched both fields at 11 s. Known journal and ordered requests verified. |
| Package sectors read after the cut | No medium | **0** during recovery and **0** up to normal second init. No new payload write or erase on either start. |

The retained run took 373.9 host s including source verification, closed readbacks and both boots. SD
request counts match the no-stick pair; do not claim all cache bytes, event order, times or flushes equal.
There were 11 recovery-side recorder flushes vs 12 without the stick. The normal `metadata` readback
matched the per-boot prediction including both time fields. Raw p42 equality to the original no-update
sibling remained false at two time bytes, with all other bytes identical. No panic or permanent alert.

#### The device was present, not enumerated

QEMU reported one attached disk on port 1 at all four observations. Linux saw the MUSB controller and
root hub. During recovery the 19 controller diagnostics included two requests for `DEVCTL.SESSION` and
**zero** for `OTG_EXT.FORCE_HOST`; the 19 diagnostic events have the same multiset as without the stick,
not necessarily the same ordering. During normal boot up to second init neither request was asserted.
No link connect, high-speed reset, EP0 enumeration, bulk I/O, READ CAPACITY, sector read/write, partition
recognition or FAT mount occurred in these windows. Both USB outputs remained dirty, identical byte for
byte to the incoming views; no new data clusters or recorder entries.

This is an important distinction: the original software did not read and reject a dirty filesystem or
verify and reject the archive in these boots. **There was no USB data path to the package.** In
`sprd_musb.c`, `host_session()` requires bit 0 of both `DEVCTL` (offset `0x60`) and `OTG_EXT` (`0x34b`).
`check_link()` only schedules a connect for that combination and an attached device. The original
forced type-2 entry at the common cut had both settings, one connect and complete archive coverage.
The unforced type-0 restart did not. This is consistent with the separate vendor path observed in R01c.
It is not proof of the ID/VBUS/extcon behaviour, connector wiring or independent port power of a real K706.

#### Independent positive port control

Separate QTest, no guest instructions or eMMC in that controller test, and no injected host mode on the
Android path. Recover the **same dirty view** from the frozen pair. SESSION by itself produced no link;
asserting the controller host-role bit in QTest allowed connection and high-speed enumeration. INQUIRY,
unit attention, REQUEST SENSE, readiness, READ CAPACITY: 6,291,456 sectors of 512 bytes. **10/10** complete
READ(10) sample sectors matched the expected MBR, primary BPB, FSInfo, backup BPB, both FATs, directory
and first, middle and last archive sectors. No new allocation or parent change. This is a transport check,
not an Android mount or reinstall. The QTest receipt deliberately cannot serve as a guest boot receipt.

#### Trial08 — independent repeat and explicit negative timing result

Another pair of cold descendants from the **same frozen cut**, not from the final disk of trial07.
Same positive input checks, attached mass storage on port 1 at all four observations, unchanged USB
parents, zero data allocations, zero SCSI transfers and no enumeration. No storage-link fault or
physical hardware claim. Type 0 recovery again requested normal reboot (guest service at 28.569759 s,
request at 40.199028 s, Linux restart at 41.915854 s, one PMIC reset). The BCB was cleared, with 291
controller requests, no OTA or protected-area operations. Normal second init at 59.3 host s after
logical mounts and policy, 58 controller requests. The two boots plus verification took 378.2 host s.

**The full repeat did not pass.** In the second boot the ext4 recovery-complete message occurred at
14.021924 guest s, the mount message at 14.037333 s and successful return at 14.038700 s. The existing
strict checker predicted 14 for both p42 superblock clock words. The recorded and closed values were
both 13. A separate read-only comparison against trial07 confirmed the same incoming p42 bytes, same 24
sector addresses in the same order, and every recorded value matched the respective closed volume.
The **only** differences between those two complete 16 MiB volumes, and between the two write streams
for this partition, are bytes 1,068 and 1,072 in the two time words. No other data, inode or journal
byte differed between the two trials. No tolerance, clock edit, forced role or retroactive success.

The completion messages are not timestamps for the actual earlier update of each superblock field.
An integer-second boundary is plausible here, not established: these SD traces carry addresses and
lengths, not a guest time at that write. If a tighter timestamp claim is required, observe the update
in the guest clock domain separately rather than relaxing the comparison. The trial08 `observed=false`
receipt is retained. This discrepancy does not explain the absence of a USB link on the earlier boot.

**Disposition:** 2/2 pairs exhibited the same recovery and boot route and **no USB access**; only 1/2
passed every strict storage-and-clock check. No automatic update resume, fresh installation or repair
observed in this window. Stopping at normal second init is neither launcher nor full Android completion.
There was no real power cut, crossing of builds, carOS guest, physical unit or USB passthrough. W-19 and
W-20 remain blocked. Do not treat leaving the stick inserted as a safe physical recovery method.

#### Regression and reference check after P3.5

Laboratory 259/259, public 155/155. A clean 199-file source export produced 154 passes, one private-input
skip and no failures. Independent QTests: 50 boot-chain (including 10 USB), 24 kernel peripheral and 14
I2C5, all 88 passed. These suites do not convert the trial08 timing failure to a pass. The V3 verifier
reported 47 images, 46 mirrored GPT entries, 5,368 historical checks and 10,710 originals rechecked.
The reference eMMC, signed package and frozen comparison inputs remained unchanged. Local only.

#### P3.5 clock diagnostic — where p42 is actually written (1 January 2027)

**Scope.** Windows, MTTCG, private observation link of the matching QEMU 11.1.4 build. Both cold
chains start from the verified P3.4 trial06 pair with unmodified ordinary GPIOs, the same ROCO 2026
kernel in boot and recovery, and new descendants for every eMMC and USB observation. No timestamps,
checks, OTA contents, firmware instructions or device roles were changed. The release source tree,
objects and executable are not rewritten. This measures virtual events in this kernel, not physical
NAND durability, performance or the ability of an interrupted upgrade to repair itself.

**Points derived from the acquired kernel.** The two stores are not an atomic pair. The 4.14 ARM64
`get_seconds` loads the cached seconds at `tk_core + 0x78`. `ext4_setup_super + 0x124` calls it and
`+0x128` stores W0 to `s_mtime` at offset 44 in the superblock. `ext4_commit_super + 0x8c` calls it again
and `+0x90` stores W0 to `s_wtime` at offset 48. At `+0x204` the latter calls `__sync_dirty_buffer`.
In `ext4_fill_super` the call to setup at `+0x2270` precedes the recovery and mount messages at
`+0x2760` and `+0x284c`. The message announcing the mount is not where either timestamp is sampled.

**Attribution.** Use symbol-relative sites and a local instruction match, not an assumed first ext4
mount. Check the return PCs of the two time reads and the values on both sides of each store. Select
the single setup transaction enclosing the synchronous SD write at p42 start plus 1,024 bytes, after
accounting for boot areas. Capture the two little-endian words at the block boundary and the return
from that same call. This brackets the QEMU block operation, not an fsync of the host storage device.
Verify every p42 write in the independent block recorder, then the entire closed 16 MiB volume. Use only
the independently sampled register values as predictors. Keep the original `mount_clock` verdict and
the original failed trial08 receipt. No +/- one-second window, timestamp exclusion or retry-until-pass.

**Time domains.** `printk_get_ts` selects `ktime_get_boot_fast_ns`, **not** `sched_clock`. The ARM
counter is configured at 26 MHz; this QEMU uses integer 38 ns periods on `QEMU_CLOCK_VIRTUAL` and the
guest converts counts using its own multiplier, shift, epoch and mask. Wall time on Windows, VM time,
Linux boot time and the cached whole real-time seconds are distinct. Probes run at translation sites,
with no breakpoint or pausing at those sites; observations stay buffered until exit. Existing coarse
boot monitoring remains enabled. Do not compare benchmark performance between instrumented builds.

**First diagnostic pair (pair01).** Recovery cleared the retry again; cache accounted for 272 sectors
versus 240 on trial07. No target rewrite. Second init was reached in 70.0 host s on the normal branch.
In that normal boot both sampled and submitted time words were 18. Six consistent primary timekeeper
snapshots identified an SD completion near 18.512769 s versus the mount record at 18.554318834 s.
This first build did not sample the suspend offset. The two printk call brackets constrain boot minus
monotonic time to -2,230 through +3,847 ns in this window. The SD completion therefore preceded the
mount message by 41.545961 to 41.552038 ms. All 24 p42 sectors and the transaction matched. Do not
claim nanosecond accuracy by assuming the offset. This pilot used an earlier event format; the final
reader intentionally requires the direct fast clock samples below.

**Final probe, pair02.** Run the same signed same-build cold pair from trial06, not the result of
pair01. The guest timer callback was observed through `log_store`: fast monotonic counter read,
monotonic return and final boot-time word. Six in-window samples verified the timekeeper against the
active `tk_fast_mono` bank, including sequence checks, counter source, base, mask, multiplier and shift.
The boot offset was zero. Converting the sampled CNTVCT reproduced the fast monotonic result and
adding the observed boot offset reproduced the logged word with **zero ns residual** for both p42
records. This was also checked for all 3 recovery and all 5 normal observed ext4 messages. Never use
an assumed zero suspend offset, or the separate scheduler clock, to make these checks pass.

| Normal guest event, in causal order | Boot time (seconds) | Evidence |
|---|---:|---|
| Entry to the call of `ext4_setup_super` | 16.934604066 | Start of the identified setup interval, not syscall entry |
| Load of seconds for `s_mtime` | 16.934710027 to 16.934710104 | `get_seconds` returned 16 |
| Store of `s_mtime` to RAM | 16.934720835 to 16.934720950 | 115 ns bracket, superblock offset 44 |
| Load of seconds for `s_wtime` | 16.935136835 to 16.935136950 | `get_seconds` returned 16 |
| Store of `s_wtime` to RAM | 16.935155066 to 16.935155181 | 115 ns bracket, superblock offset 48 |
| Submission of the superblock sector | 16.939873681 | Both guest words 16; p42 relative sector 2 |
| Successful block return | 16.940122373 | 248,692 ns request interval, 74,998,693 ns before mounted |
| `__sync_dirty_buffer` returned | 16.959827027 | Success |
| `ext4_commit_super` returned | 16.962496258 | Success |
| `ext4_setup_super` returned | 16.962640296 | Success |
| `recovery complete` | 16.985531066 | Actual printk timestamp |
| `mounted filesystem` | 17.015121066 | Actual printk timestamp, not syscall return |

These are guest clock readings at the probe boundaries. A 115 ns bracket is **not** an exact time
for an individual CPU store. Nanosecond units are not an accuracy claim about the physical eMMC.
In particular, the virtual block completion preceded both the synchronous buffer return and the
mount announcement. The message does not timestamp the store or prove the OS had persisted it to NAND.

**Disposition of the second pair: keep the original FAIL.** The old check rejected `ambiguous mount
second` (return 1) before it could save the normal clock dictionary. The second-stage init marker was
seen at 72.8 host s, the three logical mounts and successful `/metadata` return were observed, but
there are no saved ring timestamps for the syscall return or the two init stages. Do not invent them.
The summary still says `observed=false`. The separate read-only diagnostic selects the unique
`log_store` value **within each corresponding ext4 call**, requires proof of the second boundary and
checks both directly measured clocks. It cannot replace a saved clock or produce a passing pair.

The independent closed-state audit reconciled SD requests and the block recorder, checked parent and
child GPTs and the cleared BCB, then verified the 24 p42 writes in order and the whole 16 MiB output
against the unchanged transaction model driven by the two independently captured 16 s values. Five
sectors had net changes (30 bytes), zero bytes were unexplained. The remaining normal writes/erases
were in `uboot_log`. There were no OTA-target writes, protected destination changes or USB transfers.
The USB child had no allocated data. No retroactive overall USB or normal cold-pair acceptance.

**Implication for trial08.** The demonstrated failure is a clock assumption in the diagnostic, not
evidence of a damaged p42 in pair02. The earlier trial08 also read one second below the later mount
announcement but its *two messages were both in second 14*. Pair02 instead straddled seconds 16 and
17 between the messages. The measured lead provides a concrete mechanism for the old discrepancy, not
an exact reconstruction of the old event. No timing tolerance, replacement word, boot bypass or
post-hoc reclassification. For future measurements bind the expected fields to the actual time loads;
retain the full sector/byte comparison and report the old prediction separately.

**Clock follow-up verification.** 11 dedicated synthetic controls including the explicit second-boundary
postmortem and its rejection cases. Laboratory 270/270, public 166/166, isolated 202-file source export
165 passes and one private registry skip. The second instrumented link passed 50 boot-chain, 24 peripheral
and 14 I2C5 QTests (88/88), separate from the clock trial. The second offline reading reproduced the timing
report exactly; all 84 evidence files checked across trial07, trial08, pair01 and pair02 were unchanged.
These component results do not turn either failed cold-pair receipt into a pass.

#### P3.4 / P3.5 — automatic ext4 sample validator (1 January 2027)

**Change in rule, not in the guest.** New Windows TCG normal-boot trials use `p42-ext4-get-seconds-v1`.
The preflight expects the complete private 11.1.4 observer and its matching build output. Release, partial
and missing probes must not become clock fallbacks. Observer-only requirements are not applied to the
firmware-free USB port QTest. The P3.3 signed control, kernel, virtual hardware sources and all previous
receipts remain unmodified. See the [build and test procedure](../Emulation/QEMU/README.md).

1. Keep the five unique ordered ring markers from first init to second init. Capture and save them before
   QEMU closes. They establish identity, chronology and successful mount return; neither ext4 message
   supplies an expected on-disk second. Crossing the integer boundary is no longer an error by itself.
2. After clean exit, require the matching p42 trace. Recheck symbol sources, counter conversions, the
   two printk timestamps, monotonic cached-time bounds, ordered load/STR pairs, the superblock sector and
   synchronous return. Select the two measured register values independently. `s_mtime` and `s_wtime`
   may differ if the tick falls between the reads. They may not be reversed or inferred from disk.
3. Pack exactly those two little-endian words. The existing full transaction prediction still checks all
   16 MiB, the exact sequence of 24 sector writes, their intermediate contents, journal transaction, inode
   changes and counters. A p42 request crossing the partition boundary is refused. No second candidate,
   rounding correction, p42 exemption, changed clock, whole-second tolerance or write to a parent.
4. Store the sanitized measurement under `clock.ext4`, including the observed intervals and the separate
   `legacy_predictor` verdict. The latter is informative only. New frozen comparisons rederive the clock
   using the recorded probe stream and require agreement with the saved receipt. A **previously accepted**
   old P3.4 control can be checked only as `archived-printk-v0` with the old format, empty streams and the
   original strict same-second prediction. Neither a rejected trial nor a new boot qualifies. The comparison
   inventory now also covers the three probe streams, including empty ones in the historical input.

**Read-only counterexample.** Replayed the actual pair02 block record and the full closed partition.
The direct prediction (16, 16) passed every sector and byte. The later message estimate (17, 17), an
individually early mount value (15, 16), and an individually late write value (16, 17) were each rejected.
The historical failure is still present; the test of that transaction is not a reclassification of the
old pair, which lacked complete saved clock/route evidence. Synthetic integration also exercises a real
clock tick in the fixture between the two reads (13, 14), corruption of either field including matching
forged sector contents, an unrelated guest, stale records, truncation and missing probes.

**Live check — retained medium, Windows TCG, 14:09 UTC.** One new P3.5 pair, not a new P3.4
interruption. Rechecked the frozen trial06 input (49 ranges and 22 comparison files) under the named
historical policy. The two new overlays used the direct clock policy. The first boot entered recovery,
cleared `recovery-retry-one` and requested reboot. The second followed `normal-init` to second-stage
init with `system`, `vendor` and `product` mounted. The medium was present for both boots; no USB data
transfers, OTA archive reads or OTA-target writes on either. The pair took 389.6 s including host-side
checks. It did **not** install the package, prove a repaired system or reach a verified launcher.

| Normal boot measurement, guest clock | Value |
|---|---|
| First register sample / second register sample | 13 / 13 s |
| Superblock block-layer return | 13.320352414 s |
| Later `mounted` message | 13.355313376 s |
| Return before message | 34.960962 ms |
| Counter cross-checks / old estimate | 2 exact / same second on this run |
| Metadata verification | 24 sectors in order; 16 MiB checked; 30 changed bytes; 0 unexplained |

A separate read-only analysis of the saved pair reproduced both samples and the full transaction.
Compared with trial06 only two clock bytes differed on p42. The historical counterexample above, not
this same-second pair, demonstrates why the rule had to change. The USB and disk parents, reference,
package, comparison and 84 older evidence files were unchanged. The historical pair02 and trial08
failures stand. This measurement is at the guest/block boundary, not physical flash persistence.

**Regression totals for this change.** 52/52 focused (including 16 timing tests), 275/275 laboratory,
171/171 public. On an isolated export of 202 public files: 170 passed, one private registry test skipped,
no errors. The earlier 88 observer QTests are not a new run. No hardware or release QEMU change.

## K6.01 — 29 December 2026 — Kernel 6.12 build and handoff check (local)

**Question.** Does the original lab chain start the newly built kernel? **Not
observed.** The ACK kernel runs on a generic ARM64 VM. Do not equate that
result with acceptance by the K706 boot chain or functioning hardware.

**Target (clarified).** Ossuret S8 / ROCO K706 is the radio family.
The generic 7862 label does not establish a suffix. Both the embedded and
captured runtime DTs set root `cpuinfo_hardware` to `Unisoc UIS7862S` and
root `compatible` to `sprd,ums512`. Only the runtime DT also reports
`UMS512-AC` in `chipid` under `/hwfeature/auto`. Use UIS7862S for the
firmware target and the captured DT bindings for driver work (six A55,
two A75). This is not an independent inspection of the physical chip.
Do not substitute a tablet DT.

**Build.** Android common `android16-6.12-2025-12_r3` (6.12.58, commit
`1cec532ddb42eac6a194594d3dd00c14de1f01bd`), Android Clang r536225,
AArch64, 8 jobs. Kbuild `olddefconfig` on the captured Linux 4.14.133 config,
not a GKI certification. The 529 s build retained 1,077 of 1,360 active
symbols. Legacy numeric zeros in BASE_SMALL and KASAN_STACK produced
configuration warnings. 283 names were not emitted, not necessarily 283
missing features. Verified embedded config and raw/gzip identity. The raw
Image is 22,853,640 bytes; text_offset differs (0x80000 to 0), so physical
placement remains a separate check if a trusted handoff becomes available.

**Controlled comparison.** Windows, QEMU 11.1.4 binary-mode reader, TCG
one vCPU, normal SPL/SML/TrustOS/U-Boot lab setup including the existing
DDR training simulation. Independent QCOW2 children, full 35 MiB boot
readback before each run, no other partition input changed. Times are lab
seconds from QEMU start, not complete Android boot times.

| Input | U-Boot | Trust success marker | Linux | Observation |
|---|---:|---|---|---|
| Unchanged reference | 1.5 s | 19.5 s | 4.14.133 at 26.4 s | Positive control |
| New unsigned v2 body | 1.7 s | Not seen | Not seen | In TrustOS on stop at 49.7 s, including 42 s UART silence |

AOSP v2 packaging reproduced the reference body byte-for-byte (19,509,248
bytes, excluding trailing data). The separate 23,816,192-byte test body
retained the captured ramdisk, DTB and command line, with adjusted kernel
length and DT position. It fits the 36,700,160-byte slot. It is not an
accepted signed equivalent. The observed endpoint is consistent with the
negative integrity control, not a specific error code or a demonstrated
kernel/CPU incompatibility. No policy change, install, physical I/O or
new recovery claim. Removed both children. Rechecked both config captures,
boot backup, stock base and QEMU executable by SHA-256, unchanged.

**Independent tests.** Diskless QEMU virt/GICv3, two Cortex-A55 TCG vCPUs,
no K706 firmware. The same Image executed AArch64 and ARM EABI5 PID 1
probes checking the kernel release. The third AArch64 run loaded a separate
SDHC R11P1 module built from `mmetem55/adt1061_kernel` at
`94d5c92b036753d524c6dcdcf06a6827dad8d616` (normal external-module taint).
Each run supplied a printk marker, SMP evidence and guest-originated shutdown.
A reader parsing error in the initial ROM-address format was corrected and
those initial readings excluded. Repeated all three probes from a fresh
extraction of the local lab kit: 3/3. No matching SDHC hardware on virt:
no driver probe, disk access, GPU, Android, real board or KVM result.

Next: check SDHC clock, IRQ, DMA and
storage dependencies against the captured interface. Treat original trust
acceptance as a separate gate, not a driver problem. No release artifact.

## K6.02 — 29 December 2026 — Linux 6.12 on the K706 model (local)

**Scope.** Windows custom QEMU 11.1.4, K706 direct development boot, TCG,
eight homogeneous Cortex-A55 vCPUs. Not `virt`, not KVM, not real big.LITTLE
silicon. Firmware-reported UIS7862S, captured `sprd,ums512` compatible. Same
6.12.58 kernel as K6.01. This run does not execute the original bootloader
or trusted firmware. K6.01's lack of a Linux handoff there remains unresolved.

The setup attempt A0 was rejected before execution due to RAM rounding.
Use the exact 6,291,452 KiB backend. The captured first page is reserved:
load the kernel at 0x80200000 (text offset zero), diagnostic DT at 0x83000000
and lab initramfs at 0x84000000. Checked all 15 reservations and read back
the three guest payloads before execution. A1/A2 replace only the `/chosen`
command line and initrd bounds in a private copy. Early console is not proof
of a working normal UART driver. No Android image or partition attached.

| Run | Result | Evidence and limits |
|---|---|---|
| A1/A2 | FAIL | PSCI v1.1 SMC, GICv3, 26 MHz counter and eight CPUs, then synchronous external abort in `amba_read_periphid+0xbc`. Faulting load from X11 translated to 0x3c002fe0 (unmapped CoreSight funnel). |
| A3 | FAIL | Disabling only that funnel moved the same abort to 0x3c003fe0. Not an isolated bad ID. |
| B1/B2 | PASS, Linux only | Disable the 15 CoreSight PrimeCell nodes in the test DT only. Separate AArch64 and ARM EABI5 PID 1 programs checked kernel release, printed markers and requested poweroff. No device-model fix implied. |
| B3 | PASS, load only | R11P1 module loaded, not evidence of a working controller. |
| C1–C3 | BLOCKED | Blank sparse QCOW2, no backing. C1 output partial. C2/C3 identified the deferred supplier `LDO_VDDEMMCCORE` for `71400000.sdio`, even with the modeled PMIC enabled in C3. |
| D1/D2 | BLOCKED | ADI bound, SC27xx PMIC on spi4.0 and `vddemmccore` registered. Explicit deferred reason changed to `supplier soc:pll1 not ready`. No SDHC driver link or MMC block device. No storage I/O result. |

D1/D2 used isolated guest modules built from the K6.01 ADT1061 donor, with
a distinct ADI driver name and explicit `sprd,sc2730-regulator` match for
the ACK MFD child. Registration does not verify electrical behavior. The
QEMU CPU map shows ADI and SDHC but not the G3 PLL syscon (0x323c0000), AP
clock bank (0x20200000) or AP APB gates (0x71000000) in **this profile**.
Next, verify the clock provider graph and model the required registers;
prove card detection and data reads on synthetic media before any Android
claim. Do not hard-code ready status or change the original DT or trust policy.

**Reproduction.** Local private package `K706-K6.02-board-lab.zip` in the K6.02
lab directory `K706-20261229T150629Z`; follow the included instructions with the
matching K6.01 Image, unmodified private DT capture and custom QEMU. Fresh
extraction: `linux64` reached PID 1 (21.34 s total); `power` repeated the
PLL blocker (23.83 s total). Wall times include the probes; not Android
startup times. Eight SHA-256 checks unchanged, including captured configs,
boot backup, stock base, runtime DT, kernel, prior lab archive and QEMU.
Temporary guest disks removed. No physical operation, Android, graphics,
recovery, trust acceptance or installation verdict.

## K6.03 — 29 December 2026 — Direct Linux clock providers and eMMC reads (local)

**Scope.** Windows K706, QEMU 11.1.4 TCG (single translation thread), eight
virtual Cortex-A55 CPUs, GICv3, same raw K6.01 Linux 6.12.58, same K6.02
placement, PSCI, timer and test DT. Relative to the captured DT, only the
three `/chosen` lab properties and the status of 15 unmodelled CoreSight
nodes change. No clock phandle, regulator property, compatible string or
interrupt was changed. No real filesystem or partition, stock disk,
firmware, physical board, Android, KVM or trusted boot path was used.
Local branch `experimental/pi4-kvm-gicv2`, working tree after `bd9efee`;
the branch name does not describe the controller in this particular run.

### Why the device waited for soc:pll1

K6.02 had both a missing provider and missing MMIO. The ACK includes
`CONFIG_SPRD_UMS512_CLK=y`, but its match strings are `sprd,ums512-*`, not
these `sprd,sharkl5pro-*` names. Some clock IDs, in particular PMU gate
IDs, also differ. Mapping only the registers **did not** fix the problem
(E0 and G6). The R11P1 driver may fall back to 26 MHz if the source rate
is zero. That is an explicit test failure, not a workaround.

| Original consumer or dependency | Resolved clock | Bench implementation |
|---|---|---|
| `71400000.sdio` `sdio_clk_source` | G3 `[0]` RPLL | Three 32-bit words at `0x323c0000`, reference `ext-26m` |
| `sdio_clk` | AP `[21]` `emmc-2x` | `0x20200090` bits 2:0, original SPL selector 3, Linux reparent to 4 |
| `sdio_ahb_enable` | AP APB `[25]` `emmc-eb` | `0x71000000` bit 25 and SET/CLEAR aliases qualify the R11P1 clock |
| AP clock bank | AP APB `[4]` | AP register gate; enabled by the lab provider |
| G3 DT dependency | PMU `[0]` | Vendor ID 0 is ISPPLL gate, not RPLL's signal parent. Vendor `[6]` is RPLL gate. PMU latches are not full power models. |
| UART0–2 | AP `[2,3,4]`, AP APB `[14,15,16]` | Crystal plus integer divider at `0x20200028/2c/30`; gate/reset lines retained |

**Evidence and assumptions.** Six previously captured Linux 4.14.133
recovery logs report the same 390 MHz eMMC **base clock**. They are not a
PLL register dump. Field positions, selector order, bias table and clock
operations were compared between ACK `drivers/clk/sprd/ums512-clk.c`,
`pll.c` and the ADT1061 `sprd_common_clk` vendor description and headers
at `94d5c92b036753d524c6dcdcf06a6827dad8d616`. Direct entry assumes a
26 MHz reference, NINT 30, KINT zero and the divide-by-two postdivider.
This is one consistent synthetic handoff, not a measured power-on reset.
The 240 us settling time models the Linux delay. The lock bit is read-only;
invalid feedback does not lock. The conservative VCO envelope is a lab
assumption. TWPLL is not present: selector 3 does not silently drive a
clock before Linux reparents. No dummy clock or forced successful probe.

**Opt-in changes.** `emmc-clocks=on` requires `ap-apb=on`, direct TCG or
qtest, `el3=off` and GICv3; it rejects chain and V3 register profiles.
Default off. The board wires the AP gate, RPLL, eMMC selector, three UART
dividers and the R11P1 input. Patch 0013 builds the new clock device and
qualifies SDHC internal clock stability only with a connected input. It
does not alter generic SDHCI clock handling. The discrete clock model
is in `Emulation/QEMU/src/hw/misc/k706_emmc_clock.c`. The guest module in
`Kernel/k706-emmc-clock` uses ACK CCF operations with a sparse vendor ID
map; unlisted clocks are refused. It requires explicit `lab=1` in the lab
initramfs and has no automatic modalias. Neither the original RADIO nor
the existing ACK Image was modified. UART probe warnings before module
load remain; UART0/1/2 all bound with 26 MHz CCF rates afterward. This
does not test their serial protocols or bit accuracy.

### Verification

The sparse QCOW2 card is freshly created without a backing image for each
run. There are two empty 4 MiB boot areas, no RPMB, and 244,252,672 user
sectors. The guest opens its synthetic block device read-only and compares
4 KiB each at user offsets 1 MiB, 1.5 MiB and 2 MiB with A5, zero and 5A.
G8 instead seeds 69 at the last location. No partition table is needed.
Each case read back the kernel, DT and initrd before running, checked 15
reserved ranges and ended with a guest-requested power-off. Times below
are wall seconds from QMP start through the lab observer, **not Android
boot times** or an I/O benchmark.

| Final build | Result | Evidence |
|---|---|---|
| G1, G2, G3 | READS_OK | 27.00, 14.42, 17.23 s. RPLL, AP and SDHC base 390 MHz. Each run: 3/3 correct blocks, ADMA2 selected, GIC INTID 42 from 18 to 21, gate closed and reopened. |
| G4 | READS_OK | NINT 31 only; QEMU, CCF and SDHC agreed on 403 MHz; all blocks still matched. |
| G5 | BLOCKED as intended | NINT 0, no lock, no G3 clock, no card. No 26 MHz FPGA success. |
| G6 | BLOCKED as intended | QEMU hardware only: still `supplier soc:pll1 not ready`. |
| G7 | BLOCKED as intended | K6.02 direct defaults: no new MMIO windows and same deferral. |
| G8 | MISMATCH DETECTED | IRQ 18 to 21 again but the last block failed. Interrupts alone are not proof of correct I/O. |
| G9, G10 | PID1_OK | ARM EABI5 and AArch64 control programs, no disk or new clock option. |

`check_boot_chain.py` ran **39/39** firmware-free QEMU tests (31 prior and 8
new, not the whole project suite). The initial migration test exposed an
absolute expiry of 480000 ns on a destination whose qtest clock began at
zero. VMState v2 of the new device now carries only the remaining delay.
After migration during settling, lock and SDHC stability are still low at
139999 ns and high one ns later. This is a qtest-to-qtest check, not
migration to hardware acceleration. No changes to the existing chain state.

**Reproduction.** From the same working tree after applying the standard
QEMU patch series through 0013, use the new build, not the old staged
binary. Run `python Emulation/QEMU/check_boot_chain.py --exe QEMU_PATH -v`
with its runtime DLL directory on PATH; append `DirectEmmcClock` to select
only these tests. Private package `K706-K6.03-clock-lab.zip` under the
local kernel lab directory `K706-20261229T160714Z` includes instructions,
module and PID 1 sources, initramfs, named control cases and selected
evidence. The independent build produced the identical 144896-byte CPIO.
Fresh CLI extraction: nominal exit 0 READS_OK (31.11 s), bad-marker exit
2 MISMATCH_DETECTED (30.48 s). Eight local input hashes stable across final
validation: captured DT, both configs, boot backup, stock base, K6.01 Image,
K6.02 kit and the previous staged QEMU. No private binary tracked.

**Limit.** MMC high speed, Linux bus request 52 MHz; not a 390 MHz card
bus and not HS400 as seen in the captures. Optional clock and missing
signalling-voltage warnings also occur in those logs; there is no proof of
physical VQMMC behaviour. Hardware card reset, full PMU and actual transfer
timing are not modelled. K6.01 trusted handoff and CoreSight remain separate
blockers. Next: generated GPT and a read-only test filesystem, still on
synthetic media; keep the three-block and IRQ controls.

## K6.04A — 29 December 2026 — carOS kernel reconstruction (local, static only)

**No identical build.** This is a source/ABI experiment, not a new boot result or a
successful HS400 test. No change to the original kernel, device trees, firmware,
boot chain, card, QEMU, Pi or radio. No signing, repackaging or module loading.

The local carOS 1.40 system is Android 16; its Android 10 vendor and 4.14.133
boot kernel date to July 20. Its recovery kernel dates to June 5. The October V3
kernel is newer than both. Their compressed IKCONFIG and embedded board DTB are
identical, as are both boot ramdisks. The three kernel bodies are different. Both
boot kernels have the same 46,221 distinct named text symbols excluding linker
erratum stubs, and all three agree on 9,752 exported names and version CRCs.
Names or ABI agreement do **not** establish identical implementations.

[carOS specifications](https://caros-project.org/specs.html) describe a generic
system image on the factory hardware layer. The [project installer](https://caros-project.org/install.html)
lists QF001.20260720.114610 as the minimum factory release. Those pages covered
1.41 when checked. OEM reuse is plausible; the matching July factory package
was not among the stock packages checked. Do not infer source ownership from
build labels. Request the exact OEM base / corresponding GPL release and board
patches rather than assuming a public SoC kernel is the manufacturer's tree.

**Build comparison.** Three isolated Linux ARM64 4.14.133 Images and their two
in-tree crypto modules, with Android clang r353983c, olddefconfig on the carOS
input and no Pi/VM configuration. The public build loses 31 active items, the
secondary control loses 25 and adds one. Build labels aligned privately to
control metadata noise, not evidence of authorship. Independent 4.14 export
parser and embedded configuration checked against each build's symbol and
configuration files. This is not a signature, KMI guarantee or load test.

| Input or variant | Same versioned exports | Changed | Absent | OTA Mali r27p0 matching requirements |
|---|---:|---:|---:|---:|
| V3 boot vs carOS | 9752 | 0 | 0 | 300/300 |
| [strongtz](https://github.com/strongtz/linux-sprd/tree/d834a127aa46356c63bd5a59bc6d86c66ea371be) | 9586 | 67 | 99 | 300/300 |
| Same plus the SDIO type callback | 9588 | 65 | 99 | 300/300 |
| [Independent UNISOC source control](https://github.com/MotorolaMobilityLLC/kernel-sprd/tree/28b19e349ff5e2cbdf6bef05210d57bf87fcab09) | 2990 | 6702 | 60 | 157/300 |
| K6.01 6.12.58 test, Mali only | — | — | — | 47/300 |

Secondary control needed an OLED HBM configuration guard and still has a
battery-to-init section mismatch warning. It is not the target board. The
6.12 comparison uses the symbol list of the build whose Image was checked
against the earlier artifact: 186 different Mali CRCs and 67 missing names.
No claim of portability of a 4.14 module to 6.x.

**Wireless ABI finding.** The common `sprdwcn_bus_ops` SDIO type callback
is absent in the public import but present in the reference symbol tables.
DWARF in three captured Wi-Fi, BT TTY and FM modules expects a pointer at
offset 32. Rebuilt an isolated variant with this public UNISOC interface and
the actual SDIO callback. The observed structure now has the same 37 field
names and offsets (296 bytes, up from 288). Only `get_wcn_bus_ops` and
`module_ops_register` changed export versions; both now match. No CRC edits.

Of 18 alternative files (17 saved socko and one in the OTA), 1,806 versioned
kernel imports counted with repetitions and 15 peer imports now match. There
are 13 additional unversioned peer references resolved by name only. The two
Mali modules are alternatives. The optional Synaptics module overlaps two
stock built-in symbols. This is NOT evidence that all modules can load or that
the head unit uses the UNISOC FM and BT paths for automotive functions.

**Hardware gates.** Six distinct saved recovery logs each show Goodix 911
identification and input registration, `back_det`, the two 360 inputs, elink
panel setup and Marlin SDIO activity. The public rebuild lacks the K706
GT9xx, reverse, elink and AK7604/AK7738 entry points. Many touch alternatives
in DT do not prove many physical chips. Identify the actual audio codec and
trace GT911 remapping, learned keys and reverse handling before selecting
replacements. No transfer mode or voltage changes. Keep the K6.03 control,
HS400 investigation, trusted handoff and P2.04 recovery risk separate.

The private K6.04A comparison kit has a replay recipe, public-source deltas,
per-file table and static results only. Both patch contexts, original config
extraction, independent vendor reconstruction, three export parsers vs build
outputs, four malformed report controls and an empty-table control were checked.
The full replay wrapper was not rerun end-to-end; the builds were run individually.
Twelve selected original/reference inputs retained their SHA-256. No device test,
boot campaign or whole-project regression rerun for this static comparison.

## K6.04B — 29 December 2026 — Published drivers and 6.12 compile gates (local)

**Correction to the K6.04A attribution hypothesis.** The [carOS authors](https://github.com/mbreitzke/caros-kernel-sources/tree/111edecffd1c2c2cf3652f8370e2f4a91269cbd3)
explicitly say the QF factory boot image of July 20 was used unmodified and
they do not have the corresponding kernel sources. The full local carOS 1.40
boot image and the vendor Mali module independently match their published
SHA-256 values. The October ROCO V3 build is distinct. No separate July
factory package was used in this comparison. The authors used the public
[Iscle tree](https://github.com/Iscle/android_kernel_unisoc_ums512/tree/9d88b309b1eaf38f7bdf910f094af530d3178fe7)
to prepare a module build environment, not to replace the running kernel.

**Mali evidence.** Built the public carOS r27p0-01eac0 SharkL5Pro source twice
with Android Clang 9: first against the K6.04A strongtz SDIO control, then a
fresh Iscle 4.14.133 build using the published build config and a relative
devfreq include path. Both match the shipped module on 300/300 versioned
requirements, all 1,088 named functions, all 324,864 bytes of unrelocated
`.text`, `.init.text`, `.exit.text`, `.rodata` and `__versions`. Neither is
byte-identical as a file. `.modinfo` and relocation records differ. Normalized
code-relocation differences resolve to 2,428 string references with identical
final path components. No module was loaded. No GPU performance or 6.x binary
compatibility is inferred. The original ROCO driver is r21p0.

**Independent 6.12.58 tests.** Built a separate Android common Image and
modules at `1cec532ddb42eac6a194594d3dd00c14de1f01bd`, adding modular Goodix,
Panfrost, SPRD MCDT and the SPRD SDHCI stack to the earlier configuration.
This did not replace the tested K6.03 clock/eMMC control. Used the independent
[Ossuret reference](https://github.com/Thugmek/ossuret-yocto/tree/3178ee7de409a0979a316c1ab3f8f8df12aad5a0)
as a donor only. Initial board object pass 2/11. Adapted void remove callbacks,
header and include paths, ASoC DAI and jack interfaces, GPIO lookup/polarity,
debounce and built-in provider handling. Verified 19 explicit audio trigger
pairs use POST; unsupported trigger values are not silently translated. Used
the real SC2730 headset source rather than the donor placeholder. The private
source kit replayed in new scratch space with the same prepared build outputs:

| Gate | Outcome | Limit |
|---|---|---|
| SC2730 regulator, I2C, mailbox, PHY, ASoC, headset, VBC, AGDSP, SIPC, memory and MCDT | 15/15 ARM64 objects | No final board link, supplier resolution or hardware probe |
| DRM, DPU, DSI and D-PHY PLL | 4/4 ARM64 objects | Isolated compile; donor PLL changes need variant isolation |
| Alternative Goodix 6.12 source | module linked | Binding, signed coordinates and calibration differ |
| Offline input and panel contracts | 7/7 synthetic tests; 3/3 saved panel lists parse | Not electrical validation, not a QF driver |
| 6.12 boot, display, GPU, audio, automotive input on board | NOT TESTED | No device connected, no flash, no authorization implied |

**Board-specific evidence.** The panel selected in the saved runtime tree is
QF index 78, K0909S4936-T08-59-V1, four DSI lanes, native 720 by 1280,
not the independent project's 1024 by 600 panel. Both OEM kernels subtract
one byte at the panel initialization call. Exactly 205 valid six-byte records
precede the terminal zero in the 1,231-byte property. Both 10-byte sleep
lists parse without subtraction. Do not copy sequences from the donor.
The two saved touch learning tables agree: five populated signed coordinates,
not the donor layout. The same GT911 version is available in a public 4.14
BSP but the QF remap and learn logic is not. Both builds sample reverse and
side lines in the IRQ handler, then queue 25 ticks at HZ 250 and rearm the
opposite level. The local non-driving model checks event sequences, not
physical polarity or lamp/camera power outputs.

**Remaining blockers.** The SC2730 is supported by the saved logs and DT.
The external codec node name and compatible disagree; AK7604 and AK7738 are
both present in the OEM kernels. The generic AK7738 reference failed 6.12
and raised warnings on 4.14. AK7604 board sources were not recovered. WLAN
failed on an nl80211 API mismatch, Bluetooth lacks a notifier, FM linked but
has more imports. Camera core and sensor depend on missing IOMMU and charger
providers; VDSP imports differ. Do not substitute those modules for the
actual MCU/UART paths. Keep automotive functions and audio routing open.

**Next.** Check in-tree link, modpost and DT supplier relationships for a
non-deployable 6.12 board build. Test QF-specific panel, remapping, GPIO and
audio power contracts independently. No change to HS400 or recovery gates.
The private local kit contains 1,477 selected source/reference files, pinned
provenance, changes, tests, matrix and a per-file manifest. All 17 measured
original/reference inputs retained SHA-256; earlier build controls remained
unchanged. No whole-project regression, Android boot, GPU runtime or physical
test was performed in this source-recovery task. No commit or remote publication.

## K6.04C — 29 December 2026 — Integrated 6.12.58 (local; not for installation)

**Result: kernel linked and independently reproduced. The direct Linux profile
with I2C5 still enabled FAILS. An isolated DT can reach diagnostic PID 1.**
This is not an Android boot, a handoff by the original loader, a signed image,
a complete UIS7862S BSP or a board safety approval. No physical, Pi or CM3588
trial. No update to any original partition, DTB, QEMU binary or K6.03 control.

### What changed

Separate export of Android common `1cec532ddb42eac6a194594d3dd00c14de1f01bd`,
Android Clang r536225 (19.0.1), resolved 6.12 configuration derived from the
K6.04B lab. No 4.14 module reuse. The new `K706_INTEGRATED` subtree selects
real VBC, headset, codec, ASoC helpers, DSP access, IPC, MCDT, regulator, PHY,
mailbox and hardware I2C code. It includes the missing PCM, FE DAI, message
and power-domain providers. Keep one SC2730 regulator and one ADI provider.
Werror, ARM compat, 4 KiB pages, modversions, SELinux and dm-verity support
remain selected; compiled support is not evidence of Android enforcement.
The AArch64 output `6.12.58-k706-604c-integrated` is a 23,701,512-byte raw
Image. A fresh git export plus 10 edited files and 71 new board files rebuilt
the same Image. The final lab module and observer changes were regenerated in both trees.

| Check | Outcome | Scope |
|---|---|---|
| In-tree build, link, modpost | PASS | All 15 K6.04B board objects plus 9 additional K706 objects, not 24 complete subsystems. No undefined kernel symbols. |
| Other linked objects sampled | PASS | 4 SPRD DRM objects, Goodix core and firmware loader code, Panfrost core, ACK SDHCI, ADI and the distinct upstream MCDT path. |
| Four new modules | PASS, static | AArch64 and matching vermagic; isolated depmod checks against both symbol files. Clock and R11P1 require explicit lab opt-in, no auto aliases. Two standard modules are not K706 drivers. |
| Independent checks | PASS | Identical configuration, Image, vmlinux, System.map, Module.symvers, four modules and four final cpio payloads (13/13). Final six-file probe manifests also identical. |
| Host-only display logic | PASS, limited | Variant-specific Hz input and 552000 kHz conversion, 2208 MHz VCO, output divider 4. Tested all 2,343,751 integral in-range kHz inputs, five rejected rates, twelve ordered register writes and twelve injected write failures. No MMIO, display output or PLL lock inferred. |
| Offline contract regression | PASS, 7/7 | Panel framing, signed edge windows and modelled input events, not real GPIO or touch. |
| Standard K6.03 direct Linux fixture | FAIL | Repeated early abort on HW-I2C5. The final control failed at the same instruction. |
| Isolated AArch64 and AArch32 PID 1 | PASS, synthetic only | Both ABIs executed on ARM64. Eight virtual CPUs online. One extra DT status change. |
| eMMC positive control and alternate PLL | PASS, storage checks only | 390 and 403 MHz controller source; 52 MHz requested. Three reads, ADMA2, interrupt count 18 to 21. Does not clear the supplier warning. |
| Negative controls | EXPECTED | Model clocks absent, module withheld, or no lock: blocked. Incorrect second marker detected. No false data success. |
| Android, physical K706, original handoff, GPU/scanout, live audio, HS400 | NOT TESTED | No claim of safety or readiness. No full project regression run. |

### Identified limits, not workarounds for the radio

- The former CPU-only fixture did not provide ADI. Its built-in driver now
  touches that address and faulted. Require the existing QEMU PMIC model for
  all cases. Independently, the K6.03 direct fixture (three chosen edits and
  fifteen CoreSight status edits) faults on the HW-I2C5 status access at
  `0x32060014` in `sprd_i2c_hw_clear_ack`. No QEMU FlatView coverage for
  `0x32060000..0x32060fff`. The original-chain latch is not a bus model.
  All six saved radio logs also have the four clock lookup complaints, but
  they get a FAN53555 ID response. The clocks alone do not explain the abort.
- Diagnostic `bench-*` cases add exactly one in-memory status change, only if
  the entire I2C5 window is absent. That also removes its voltage-controller
  children from the test. Never propagate this status to a target DT. QEMU
  runs eight A55s under single-thread TCG/GICv3 and injects a fresh cpio,
  not the production topology or persistent Android storage. In isolation
  ADI, the SC2730 regulator (32 supplies), audio memory and IPC have driver
  links. Three read-only 4 KiB samples and INTID 42 check a fresh synthetic
  card. R11P1 used the lab clock path, **not** the built-in ACK SDHCI driver.
  The early UART warning, missing signal voltage and incomplete card reset
  are still visible. Clock input is not the card transfer rate.
- The mailbox code expects a `clk` phandle; the actual DT has `syscons` and
  `syscon-names` via AON. Its two banks and AON control lack MMIO coverage
  here. Both ADC and codec wait for calibration; `NVMEM_SC27XX_EFUSE` is not
  selected in this build. VBC waits for the pinctrl state and the ASoC card
  waits for GPIO. No calibration values were invented. The donor modem wake
  notifier is not a working modem path. A loaded IPC driver is not ADSP audio.
- Six of twenty selected literal OF checks do not match: DPU, DSI, Panfrost,
  touch bus, Goodix endpoint, and upstream SDHCI. A matching string alone is
  not proof of binding. Original QF graph/DPHY, portrait panel, panel power
  and signed button transforms remain open. No 4.14 Mali, WLAN/BT/FM,
  external AK DSP, camera, proprietary HAL or VDSP module was transplanted.
- The early observer used the wrong adapter number and headset path for two
  fields. Those fields are superseded by checks of I2C3 at `0x70600000`,
  endpoint `0x5d`, ADC and codec below the actual PMIC. One expanded observer
  run lost its required final log marker after the printk burst and remains
  INCOMPLETE despite data reads. The final observer batches short messages,
  preserving logging limits and every required check. A separate intermittent
  `device_links_driver_bound` warning at offset `0x208` during deferred probe
  points to a managed supplier not in `DL_STATE_CONSUMER_PROBE`. Do not hide
  the warning, change fw_devlink defaults or claim the graph is healthy.
  The final 390 MHz, no-lock and bad-marker runs showed this warning.
- The initial 403 MHz trial reached its expected CCF rate, then aborted in
  `sprd_reset_ios` after deferred probing reached the SD socket at `0x71100000`.
  Three active slots share `sprd,sdhc-r11p1`. Only the lab R11P1 module now
  checks opt-in, machine, active node, exact resource, `sdio_emmc` name,
  8-bit width and non-removable property before allocating or mapping anything.
  Neither the DT population nor the raw Image changed. Rebuilt the module in
  both trees. Two positive C checks and 17 deliberate rejections passed.
  The 403 MHz repeat completed its reads. This does not validate SD/Wi-Fi or
  demonstrate that the original late-probe order happened again: none of the
  last nine boots recorded a new request for that second socket. In the slow
  attempt ASoC also logged a dummy-codec fallback, not a working audio path.

**Next gate.** Reconstruct the actual HW-I2C5 and FAN53555 interactions using
board evidence, including timeout, busy, ACK and IRQ behaviour. Remove the
diagnostic exclusion and repeat the same controls. Identify the supplier and
consumer behind the intermittent warning; then resolve AON/mailbox, verified
calibration supply and pinctrl/GPIO. Keep the panel/Goodix, GPU ABI/IOMMU,
HS400 and recovery gates independent. The original U-Boot path and recovery
concerns remain open. The private kit contains the source delta, compiled
artifacts, resolved config, build procedure, bench and all 26 trial summaries.
Windows readback checked all 149 manifest entries. In the final nine trials,
eight scoped expectations held; the default profile still failed.
All 17 measured original/reference inputs and seven prior build controls kept
their SHA-256 values. No raw private records in Git. No commit or publication.


## K6.04D — 29 December 2026 — Driver suppliers and DT contracts (local diagnosis)

**Decision: no deployment.** The kernel, two opt-in test modules, QEMU model,
firmware and captured tree are unchanged. This is a supplement to K6.04C, not
another kernel or a flash payload. The goal is to distinguish missing model
behaviour from faults that would survive on the UIS7862S board.

### First failure vs board evidence

The existing K6.04C control 24 (18 in-memory K6.03 DT deltas, not stock) aborts
on HW-I2C5 status at `0x32060014`, `sprd_i2c_hw_clear_ack+0x18`. Built-in OF
matches exist for the controller and `fcs,fan53555`. The CPU map lacks the
status word. The board tree lists four clock names without the clock references.
All six original recovery logs show four clock lookups failing, then a real
`5-0060` reply (Option 14, Rev 1) and a regulator probe failure `-22`. The
6.12 Fairchild code also rejects that option. Do not substitute a supported ID,
infer the exact chip, change voltages or assume that address `0x62` replies.
Model the bus, status, IRQ, ACK, busy and failure paths and retest with I2C5
present before attributing this abort to the board. No Android or U-Boot test
was attempted here.

### Recorded controls

Added a read-only sysfs sampler to a separate lab initramfs. Same 6.12.58
K6.04C Image, direct eight-CPU TCG bench, synthetic storage with no original
backing; 19 DT deltas in RAM include the one **diagnostic** I2C5 exclusion in
all four cases. Device counts are selected platform driver links, not a device
census. Link status is sampled before and after loading the lab modules.

| Trial | Clock setup | Bound paths | Active supplier pairs after | Observation |
|---|---|---|---|---|
| D1 | lab nominal | 5 to 13 of 35 | 12 of 31 | Three synthetic reads; two distinct warning timestamps at one site. |
| D2 | clock module omitted | 5 to 5 of 35 | 0 of 31 | Expected block, controller module present, no usable eMMC. |
| D3 | RPLL not locked | 5 to 11 of 35 | 7 of 31 | UART0/1/2 bound, eMMC waiting for `soc:pll1`, no reads. |
| D4 | lab nominal, expanded observer | 5 to 13 of 38 | 12 of 36 | Reads reproduced. D-PHY exists, unbound. No new warning in this trial. |

The first five paths are ADI, SC2730 regulator, MCDT, audio memory and SIPC.
Both nominal cases requested 52 MHz and INTID 42 advanced from 18 to 21. This
is neither HS400 nor an eMMC reset, tuning, filesystem or recovery validation.
D1 emitted `device_links_driver_bound+0x208` twice under deferred probe between
registration of ttyS1 and ttyS2. Count identical console copies only once. The
specific link is **not** identified; instrument origin, target and state, not a
probe-order workaround. This warning is not cleared by D4. The D-PHY path used
in D1–D3 was a lookup miss; D4 used the verified `20400000.dphy` device. Twelve
links active in D4, eight available, twelve dormant and four not exposed at the
sampled path. No direct parent link is not proof a child dependency is absent.

### Compatibility decisions

* Runtime tree: 871 nodes, 441 handles, 286 of 296 compatible nodes enabled
  with their ancestors. Checked the AArch64 OF layout and extracted candidate
  metadata from vmlinux and the two lab modules. Of the enabled nodes, 52 have
  built-in candidates, seven lab-only, 227 neither. This is **not** a count of
  defective drivers: manual lookup, fixed clocks, MFD children, alternatives and
  tables unrelated to a platform driver's actual binding all matter. Selected
  graph: 685 references, 230 clock requests, 43 vendor codec selectors. This is
  not a complete DT schema check.
* Compare the captured legacy ABI to the public 4.14 SPRD source as a reference,
  not proof of factory source identity. Sixteen `sharkl5pro` clock controllers
  vs fifteen UMS512; fourteen banks retain legacy symbolic slots, no direct
  secure AP CPU equivalent, all eleven legacy PMU gate numbers shifted by ten.
  Of 230 requests, 182 retain symbol and number only, 44 are fixed clocks and
  four would silently select the wrong PMU entry after a compatible-only alias:
  `pll1`, `pll2`, `mpll1` use slot 0 (ISPPLL gate, now 10, not 26M_AUD),
  `dpll0` slot 1 (DPLL0 gate, now 11, not 13M). Do not mistake the PMU edge for
  the RPLL parent (`ext-26m`). The opt-in four-bank module has 12 slots covering
  14 requests. Validate clocks, register semantics and lock loss, not spellings.
* AON gate 25 to HW spinlock and its edges to PMIC eFuse, ADC and AGDSP remain
  dormant. Locks 12/4/11 respectively. SC2730 NVMEM support exists but is off.
  ADC and codec defer on `calib@1` and `calib@3`; thermal waits for ADC. Verify
  read-only evidence, never write OTP or inject made-up calibration. Missing
  AON APB, spinlock, GPIO, pinctrl and mailbox mappings in the direct profile.
  VBC defers on `vbc-iis2-3`, card on GPIO, extcon on PMIC EIC. The selected
  GPIO and EIC compatibles do not match this board.
* Mailbox code looks up `clk` manually rather than `syscons` named `clk` in
  the capture. All four trials report failed `mailbox_gpr` mapping. Imported
  AGDSP access thread lacks initial SMSG exchange and uses a local count rather
  than the reference shared one. A `ready` flag or an SIPC binding is not audio
  or QF05 evidence. Primary 54 DAI links: 41 zero selectors, one special
  OFFLOAD dummy playback, 11 SC2730 and one unconfirmed `akm,ak7738` route.
  All six original logs show 42 parser messages and a successful OFFLOAD dummy
  mapping. Do not count those as 42 missing codecs. Verify the playback DAI
  registration separately.
* Touch: first supply I2C3 (missing AP APB 12 / AP 8 in the lab and mismatched
  compatible), GPIO and wiring, then GT911 (`911_1060` in all six captures).
  Verify reset/IRQ and rails rather than replacing the `gt9xx` string. DSI port
  1 leads back to the DPU; the current driver looks there for the panel bridge.
  The board uses port 0 through D-PHY. AP AHB to DPU/DSI and PLL2 to DPU/GPU
  remain dormant. Display IOMMU support is off and its binding differs. Panfrost
  cannot treat AON GPU gate index 8 as a core rate. Verify PHY/syscon contracts,
  panel, GPU power, OPP, userspace ABI and USB/EXTCON independently.

**Recheck.** Desktop CLI and the in-memory graph agree on 1,244 inventory rows;
two artificial DT errors and three malformed observation cases were detected.
Four decodes agreed with their recorded samples. Verified 17 original/reference
hashes, seven earlier build controls, 81 source entries, original and observer
fixture manifests, prior kits and Image. Private report and 28-entry evidence
manifest under `Local/kernel-6.12/K706-20261229T220053Z` in the development root.
No private input, unfiltered log, firmware or compiled payload added to Git.


## K6.05 — 29 December 2026 — AON HW-I2C5, direct ARM channel (local)

**Result: the previous I2C5 abort is resolved for the direct lab when explicitly
enabled. Not an Android boot, a regulator qualification or a flash candidate.**
No modification of the physical radio, K6.04C kernel/ramdisk, firmware, capture,
backups, partition images or other profiles. The normal machine property is off.
No writes to physical I2C, GPIO, regulators or eMMC. Private evidence remains in
the development root under `Local/kernel-6.12/K706-20261229T223931Z`.

### Contract and boundary

* `-machine k706,el3=off,gic-version=3,hw-i2c5=on` selects the direct TCG/qtest
  implementation. Chain, EL3, V3 register lab, other accelerators and GICv2 are
  refused for this option. Without it, direct boot still has a hole at this
  address; `chain=on` keeps its previous latch. No alias of AP I2C0/4, no
  generic MMIO fallback. New controller and responder in `sprd_hw_i2c.c`, board
  routing in `k706.c`, Meson patch 0014. New isolated tests and direct wrapper
  use the project's normal build overlay.
* The K706 capture has the `sprd,sharkl5pro-hw-i2c` binding, 4 KiB at
  `0x32060000`, SPI 68 level-high (GIC INTID 100), 1 MHz request, four clock
  names but no phandles. The public SPRD 4.14 reference and K6.04C ARM channels
  are identical through probe; only driver removal differs. They use a 26 MHz
  fallback, divider words `00030005` and zero, hold `14` hex, `CTL 100/106`,
  `HW_CTL 30`, `PRIL 64` (hex). Both poll `ARM_RD_DATA` bit 31. The driver
  does not request a handler for the IRQ. The atomic poll arguments are in
  microseconds despite the vendor timeout comment.
* ARM read command `+13c` uses a 7-bit address in bits 16:10 and an 8-bit
  selector in bits 9:2. Selector write, repeated START, byte read, master NACK
  and STOP operate on a real QEMU I2CBus. The write path uses `+134/+138`.
  Model pending/debug, BUSY, NACK, DONE, reset, and gated IRQ; refuse invalid
  commands/registers instead of returning fabricated programming success.
  Model assumptions: duration from standard-mode LOW and start hold, virtual
  26 MHz ticks, 9 clocks per byte; IRQ on completion and W0C derived from the
  related AP design, not measured. Failed reads keep data invalid. Unused
  diagnostic words for autonomous channels return zero with a trace. No HS
  master code, wire timing, clock tree, automatic HW DVFS, supply programming
  or proof of IRQ-clearing behaviour on silicon.
* Six recovery logs show the same response at `5-0060`. Model only ID1/ID2
  selectors 3 and 4, low nibbles 14 and 1; unknown upper nibbles zero. Commands
  `0x1800c` and `0x18010` return ACK and data `0x0e`, `0x01`. The unchanged
  Linux driver rejects this combination with -22, then the kernel continues.
  Unknown selectors and writes NACK. The DT describes `0x62` but its response
  is unknown; no such device is supplied. A test-only TMP105 at `0x49` checks
  the positive write path and is never instantiated on the boot bench.

### Validation and failed attempts

* Isolated Windows UCRT64 build from the pinned QEMU 11.1.4 archive: 2,074
  Ninja steps, with all project overlays. Incremental and independent builds
  each passed **14/14 new register tests and 39/39 existing device tests**.
  This is not the entire Android laboratory/public regression matrix. No live
  KVM, stock firmware or Pi guest was used in this step. Existing Windows
  QEMU executable, earlier sources, 17 inputs, seven prior controls, 81 source
  entries and fixture manifests rechecked unchanged.
* Initial qtest run 12/14: zero-duration step invalid in qtest and the save
  wrongly used absolute virtual time. Measured at source time 19,000 ns:
  pre-fix completion at destination 34,002 ns, not 15,002. Save remaining
  ticks instead; reject inconsistent phases; restore timer and IRQ. The test
  now checks one ns before and exactly at completion. Migration tested only
  between matched diskless qtest machines, never transferred across hosts.
* E01 read both IDs but hit a host observation limit of 100 s before PID 1.
  The subsequent host budget is 300 s (silence limit 65 s); **no guest timeout
  changed**. E02 ran through the synthetic reads. E03/E06 absent responder:
  address NACK, Linux -110. E04/E07 injected stuck bus: no reply, Linux -110.
  Both are negative tests; the independent eMMC reads still succeeded.
* E05 nominal, E08 ARM EABI5 and E09 AArch64 PID 1, E10 no RPLL lock, E11 no
  clock module, E12 bad marker and E13 NINT 31 (403 MHz base) met their scoped
  expectations. E14 with model off reproduced the old fatal external abort in
  `sprd_i2c_hw_clear_ack+0x18`, not a successful boot. All 18 guest attempts
  used the 18 direct in-memory deltas, no additional I2C5 exclusion.
* E15/E16 lab-shell previews; E17 normal PowerShell policy denied before VM
  launch. No execution-policy change. E18 tested a separate Python launcher.
  E19 on the freshly built final executable: eight CPUs, driver link
  `sprd-i2c-r9p0`, both ID reads and expected -22, PID 1, synthetic eMMC
  three marker reads, 52 MHz requested, INTID 42 from 18 to 21, controlled
  shutdown in 23.56 s wall from guest start. No kernel warning site in E19;
  previous K6.04D warning not declared resolved. Not a performance benchmark.
* `pi4/watch-k605 --follow` displays filtered live events, or a clearly marked
  final replay on the Pi. E18 and E19 both confirmed through real SSH with
  a live and a final readback. Only a user-mode viewer and latest selected
  events, no Android images, no port opened or display reconfiguration. Both
  HDMI outputs reported disconnected. No claim of visible HDMI or native Pi
  execution. Closing the viewer is independent of the Windows test.

**Next: K6.06.** Translate the four actual PMU requests and the AON gate
contracts before exposing more MMIO. Verify the frequency, hardware lock and
register semantics, including loss of the parent. Mailbox GPR, HW spinlock,
SC2730 calibration and pinctrl/GPIO still block consumers. Keep identification,
board power, HS400, stock loader handoff, recovery and Android as separate gates.
