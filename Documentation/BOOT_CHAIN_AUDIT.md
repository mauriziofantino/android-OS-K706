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
| SML, TEE configuration, TrustOS, U-Boot | read by SPL from the eMMC image | SPL, with the certificate in its own image | an altered copy is refused, the backup copy is used |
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
- Unique key and fuses are laboratory values; the RPMB has no key (the radio's has).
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
