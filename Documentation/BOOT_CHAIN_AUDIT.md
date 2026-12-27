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

## Evidence IDs — SHA-256

| Source | Digest |
|---|---|
| V3 mmcblk0boot0.img | `1936c90c9ef2e3eda6a43aa1698556807dad1424891ce1c6c483852e30da286e` |
| V3 mmcblk0boot1.img | `1936c90c9ef2e3eda6a43aa1698556807dad1424891ce1c6c483852e30da286e` |
| V3 uboot.img | `594b97bc28cbbbd511dc0ac6036ca1eb3a42724d7f6e020d8df949d43604ab04` |
| V3 uboot_bak.img | `594b97bc28cbbbd511dc0ac6036ca1eb3a42724d7f6e020d8df949d43604ab04` |
| V3 uboot_log.img | `b9c08983643957beaf60a01b2ccc36d320aef00ddd15b248c2ac0e63a363a5b8` |
| V3 ubootdata.img | `420e17379fc67d4597b95b730af52c0500c14eebe1b032cf0ebc9f7b4b3801c8` |
| V3 sml.img | `a95311acc5c060c3abc6d70bfa95e5bd2472bb1ee6554c2d4d8549ce98a09c46` |
| V3 sml_bak.img | `a95311acc5c060c3abc6d70bfa95e5bd2472bb1ee6554c2d4d8549ce98a09c46` |
| V3 teecfg.img | `8a50e351220e199f25cde0242b34937597bdfa42c32ede66e75a480ed19892a4` |
| V3 teecfg_bak.img | `8a50e351220e199f25cde0242b34937597bdfa42c32ede66e75a480ed19892a4` |
| V3 trustos.img | `817a6299366dbf238e2ae2a8729dbcb7bc92ccac9fe79abd889789428321b0fe` |
| V3 trustos_bak.img | `817a6299366dbf238e2ae2a8729dbcb7bc92ccac9fe79abd889789428321b0fe` |
| V3 boot.img | `f70ffdfc7c467697ca563434d4e4d2ce3fa099dca72a6f64cef0de78155e7cb5` |
| V3 dtbo.img | `d67749a32ef783d8a7807d12cede359b80170a9b52e46585afc913fd52c067be` |
| V3 recovery.img | `97a1b93c58bbc2e0cc9c7a7e085614abffa760d9c22f58715073cef594fb2d86` |
| V3 vbmeta.img | `60f8db10055cf3a578c9be1625ddfcd9572b5814275696dd671198e816c13aa8` |
| V3 vbmeta_bak.img | `60f8db10055cf3a578c9be1625ddfcd9572b5814275696dd671198e816c13aa8` |
| V3 vbmeta_vendor.img | `01d790800a6c241667f25cc57c96cae8d8599476e9173acaa1801d56dbf578c7` |
| V3 vbmeta_system.img | `225d71af7c74bd10c168dfd8b394c9846470bcccc1d2ee1e92f2fe15c127d7cf` |
| V3 Kernel/runtime.dtb | `3cef2c55c458edb2e7972c765577fd465660ab9e63e3b98a9f5c45a86c400629` |
| V3 Kernel/boot.img | `f70ffdfc7c467697ca563434d4e4d2ce3fa099dca72a6f64cef0de78155e7cb5` |
| V3 Hardware_Info/EXT_CSD.bin | `8be1ae08df53848543805e61fb03833a6b5a7b5478d0fc9fc813e0d8cf9018fd` |
| OTA boot.img | `fa1bb37a9f0b2c764e716dfdfe4d3a22ca895bf77f9ab80c8692c297222e8a66` |
| OTA dtbo.img | `4dcd63a5dcef590b4e565716675c727232390dc104dbde785f08855fde99565b` |
| OTA recovery.img | `cdc9d3b32eec9afebf2352fe70df729db3d6425eed904e59c4b7d4e2d5eb11df` |
| OTA vbmeta.img | `59e6ade2c06dddfd479fb3d9d7c398185fc10c1052cac72afb0c748e01815ee8` |
| OTA vbmeta_vendor.img | `8efb59417f932f219ae94d14cb5f128217530ede0ea0e0c6dd4211acd472641a` |
| OTA vbmeta_system.img | `85ad5c18c60a65c7a31bae952269c640dedc03bf07135c8ee50983c8dc1ee70a` |
| Stock kernel payload | `2c944a86efafb124e56d15bf912525f23dacf4acdbbaf51e55877bf9651f0776` |
| Stock rd payload | `3ce187bfbc24d987cec9b5d465c44d36c6a218f9e4b5b9fefa03c0aa70916c42` |
| Stock dtb payload | `77c0c241f1b8eebf7d6b4c91acba731b5f2ba94941a23b0b73ecca5f68de51af` |
| OTA kernel payload | `8e0d41973162946053384dcac3ba31980542c3df467acc611b265b35f1660258` |
| OTA rd payload | `3ce187bfbc24d987cec9b5d465c44d36c6a218f9e4b5b9fefa03c0aa70916c42` |
| OTA dtb payload | `77c0c241f1b8eebf7d6b4c91acba731b5f2ba94941a23b0b73ecca5f68de51af` |
| Stock recovery kernel payload | `2c944a86efafb124e56d15bf912525f23dacf4acdbbaf51e55877bf9651f0776` |
| Stock recovery rd payload | `01099c70c659c0a7a7bc10b99be4c0ff17a948b537b6e62f98ab5b1e2a88b983` |
| Stock recovery overlay payload | `affdf38fe8f77707fe9af7565bee8bd1b853091cde11b5c37d8c44b76fcfbeda` |
| Stock recovery dtb payload | `77c0c241f1b8eebf7d6b4c91acba731b5f2ba94941a23b0b73ecca5f68de51af` |
| Pi RoCoUART2/Image | `2c944a86efafb124e56d15bf912525f23dacf4acdbbaf51e55877bf9651f0776` |
| Pi RoCoUART2/rd.gz | `afaa5c082fef635df2b3ddaafb5ac25631c1be8747389760590e4414b44caf50` |
| Pi RoCoUART2/board.dtb | `8ce81b30afe7369974ace30279046ff544fc5bf3fcc786dcb1b71bd811f75054` |
| Pi RoCoUART2/args.json | `fcdd91a06da98078180f55e8e554a7d8811ec98461432893f7a5c441d3d7325d` |
| Pi C140g2/Image | `4847ae21de7a2a6761f8317a1331464abfce59ff6f2f42a345651c74b206674b` |
| Pi C140g2/rd.gz | `afaa5c082fef635df2b3ddaafb5ac25631c1be8747389760590e4414b44caf50` |
| Pi C140g2/board.dtb | `a16fea8a9a4baf91cc59051f7dfb971a1ff607fb0f55991031a07bfd2fd42637` |
| Pi C140g2/args.json | `8e13474c79f8b3e452d351c3ef291e355e88a391110c76418e9bbe4be12c9f3f` |
| Offline merged FDT | `9a28fd60343651f7b577766af49bb739d901e2437dcca73c5b9f751798e35483` |

## Follow-up: original U-Boot direct-entry test | 2026-12-26

**Partial execution, not a boot.** The preceding audit was static. This separate probe executed the unmodified V3 U-Boot payload in RAM, not a Linux kernel. No media, MCU, network or physical radio were attached. No zero-fill peripheral placeholders, exception suppression or firmware patches were used.

- Pi QEMU 11.1.4 SHA-256 `3850564871d020b1833fdd7bf18b5135f86037a74bb600233715f11fd4ecf684`, k706, TCG Cortex-A55, GICv2, 2560 MiB, EL3 off. The installed build rejected eight CPUs; both one and four CPUs reproduced the same first fault. This does not establish the actual SPL handoff state.
- From the verified V3 uboot partition, skip the 512-byte DHTB wrapper in memory and use its declared payload length 0x9c9c0. Payload SHA-256 `c698bb72ea2c193150775d3a4547087f0281f5adf5791105a19ea60064ba0b00`. Start address inferred from the image: 0x9f000000. QMP confirmed entry PC, first words and no block devices.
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

Pi lab directory: `/home/roco/caros-pi4-cm`. The Pi uses a different K706 board variant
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

From `/home/roco/caros-pi4-cm`, `python3 -B ap-apb/check_aon_gates.py --ap-apb`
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
Only the Pi variant compiled. From `/home/roco/caros-pi4-cm` run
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
`1936c90c9ef2e3eda6a43aa1698556807dad1424891ce1c6c483852e30da286e`.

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
From `/home/roco/caros-pi4-cm`, use `python3 -B chipram/probe_uboot.py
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
cd ~/caros-pi4-cm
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
