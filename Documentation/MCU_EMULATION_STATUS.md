# QF05 emulation · original binary, inferred board

**Status: PARTIAL.** M4 is not closed. The factory release payload runs without patches in an emulated M-class CPU. No connection to the radio. No claim of full peripheral initialization, responsive firmware, interrupt delivery, serial exchange or real audio.

## Evidence and map

The outer 31,528-byte archive contains another ZIP, then a 43,300-byte `mcu.bin` for QF05.V02.13.20251124.004121. The original remains archived. SHA-256 `bd013e4465d1188c2e8a13ed9ad14e850f0b5be88f5976c9ce58a3eefaaf14b0`. The package contains release notes concerning AVDD timing, supply dips and tuner regions. A release binary is not a physical readback. No bootloader or original MCU settings are supplied in the application payload.

- Cortex-M Thumb code, initial MSP `0x20001518`, Thumb reset pointer `0x08003979`; entry PC `0x08003978`. Candidate application `[0x08003800, 0x0800e124)`. Reset code reloads MSP and examines word 4 through address zero. The alias is *not* proven. The application branches to `0x080038b8`; scatter metadata points to the boundary of the file. At `0x0800be44` the code copies 48 words from this base to SRAM. First 46 words look vector-shaped, followed by code. The 48-word copy does not establish 48 interrupt vectors.
- Independent cross-check: 13,639 address/opcode rows in the prior resolved listing match the payload at the proposed base with zero mismatches. The earlier decompiler and function map inform the next steps, not an exact type identification. Specifically `FUN_08003e28` has alternative ADC branches, `FUN_08006040` samples a port, `FUN_0800b4f8` receives `0x1c200`. The prior report identifies IRQ27 as a USART1 handler with a 250-byte ring; it is a bring-up target, not yet an observed interrupt.
- Treat Cortex-M0 as an instruction compatibility profile, 8 KiB mapped SRAM as a test window, and STM32F0-like register addresses as a hypothesis. F0 register families are not a part number. Other vendors or derivatives (including the Geehy lead on a different board) remain candidates. UID, timer and peripheral variants and the startup system-memory branch need reconciliation. Do not map a random full board as though equivalent.

## Reproduce one profile at a time

Run from development with CPython 3.11 and pinned private wheels. Each call builds a fresh CPU, reads verified bytes only, records first-visit disassembly, PC counts, recent path, register state, MMIO events, unsupported accesses and a private SRAM snapshot. The counter is code-hook visits including a faulting fetch/access, **not retired cycles**. A normal process exit can represent an intentionally trapped experiment.

|Profile / arguments after `python -B MCU/qf05.py`|Observation|Boundary|
|---|---|---|
|`strict`|4 visits, read `0x00000004`|Negative control, unknown alias.|
|`alias --halt 0x08003920`|4,519 visits. All 480 bytes at `0x200000c0` match the independent decompressor. All 4,728 bytes beginning `0x200002a0` match zero-fill. RAM had a nonzero poison pattern.|This checkpoint measures initialization before later code modifies RAM.|
|`alias`|4,960 visits, 192-byte vector-region relocation confirmed, read `0x1ffff7e8` at PC `0x080094de`.|Only application vector alias assumed. Two reset traces compared.|
|`lab --steps 3600000`|Synthetic 12-byte ID, clock readiness based on oscillator enables, port/timer configuration latches. Clock switch and real busy delay loops; first outside application page read `0x0800f800`.|No original identifier supplied. Original limited model stopped earlier on `0x40015804`.|
|`blank --steps 4000000`|Separate read-only erased page; firmware attempts controller state read `0x40022010`.|Not a captured setting.|
|`nvm --steps 4200000`|20 bytes of writes to disposable emulated settings only. GPIO activity. Stops at PB input `0x48000410`.|No application-flash writes allowed. Model has only a narrow guest controller, not validated NVM geometry.|
|`passive --steps 5200000`|3,349,408 visits. PB6/PB7 decode candidate byte `0xc8`, ninth sampled high. Stops reading `0x4001240c`.|No attached slave or positive acknowledgement.|
|`adc --steps 3550000`|3,349,534 visits. ADC register configuration and calibration polling; stops at `0x40012440`, PC `0x08003fc2`.|No invented measurement. E-I2C hypothesis; ADC model is not electrical.|

The private session retains previous attempts. Early alias runs compared *compressed source* to RAM; those equality fields are not a valid checkpoint. Use the corrected independent decoder at the breakpoint. Later snapshots include real stack and data use, so comparing post-startup SRAM to pristine startup data is invalid too.

## Peripheral contract / next steps

- Map observed RCC, remap, timer, debug and GPIO configuration cells, not a blanket read-success region. Unsupported accesses trap with the exact PC. Synthetic clock transitions use read counts; flash and ADC waits use instruction ticks, not real durations. No flash/persistence bridge, no native serial and no electrical feedback.
- Interpret candidate PB6 clock, PB7 data only as provisional. `0xc8` would indicate 7-bit address `0x64` with write direction. Do not infer the chip from one unacknowledged byte. Earlier tables describe a 129-entry BU32107 shadow map at `0x0800c243` and TEF initialization data at `0x0800ded6`; reconcile indexing, byte order and transactions against traces. No guessed success responses. Verify bus selection, reset, firmware/patch requirements, clock, state transitions and documented status errors per silicon revision.
- W-11 next: distinguish calibration data read from sampled inputs, add explicit traceable ADC fixtures for both board paths, implement timer/interrupt scheduling and NVIC priority/reset semantics, then map USART1 TX/RX with queued events. Capture startup/heartbeat/ACK both directions before connecting Android. I²C, SPI, watchdog, RTC, CAN decoder, GPIO keys, power and bus errors require evidence. Deterministic traces in this engine are not timing certification.
- Unicorn 2.1.4 plus Capstone 5.0.6 are fast to instrument and inspect; model hooks, register and memory reads, halt and reset work. Renode is the next comparison for a custom bus, NVIC, UART and reproducible integration scripts. No exact Renode platform verified. QEMU system ARM provides CPU/debug infrastructure but board devices need matching emulation. Require identical unmodified startup checkpoints on any replacement. Do not confuse the existing AArch64 VM with the MCU.
