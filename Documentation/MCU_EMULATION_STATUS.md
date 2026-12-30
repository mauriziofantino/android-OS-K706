# QF05 emulation · original binary, inferred board

**Status: VERIFIED for the M4 unmodified application startup and UART gate under a synthetic peripheral profile.** This is not full-board emulation. No physical hardware, audio rendering, nonvolatile-state acquisition, confirmed part number or production Android service.

## Evidence and map

The outer 31,528-byte archive contains another ZIP, then a 43,300-byte `mcu.bin` for QF05.V02.13.20251124.004121. The original remains archived and is recognised by its SHA-256, kept in the private record (`Scripts/known_digests.py`). The package contains release notes concerning AVDD timing, supply dips and tuner regions. A release binary is not a physical readback. No bootloader or original MCU settings are supplied in the application payload.

- Cortex-M Thumb code, initial MSP `0x20001518`, Thumb reset pointer `0x08003979`; entry PC `0x08003978`. Candidate application `[0x08003800, 0x0800e124)`. Reset code reloads MSP and examines word 4 through address zero. The alias is *not* proven. The application branches to `0x080038b8`; scatter metadata points to the boundary of the file. At `0x0800be44` the code copies 48 words from this base to SRAM. First 46 words look vector-shaped, followed by code. The 48-word copy does not establish 48 interrupt vectors.
- Independent cross-check: 13,639 address/opcode rows in the prior resolved listing match the payload at the proposed base with zero mismatches. The earlier decompiler and function map inform the next steps, not an exact type identification. Specifically `FUN_08003e28` has alternative ADC branches, `FUN_08006040` samples a port, `FUN_0800b4f8` receives `0x1c200`. The prior report identifies IRQ27 as a USART1 handler with a 250-byte ring; it is a bring-up target, not yet an observed interrupt.
- Treat Cortex-M0 as an instruction compatibility profile, 8 KiB mapped SRAM as a test window, and STM32F0-like register addresses as a hypothesis. F0 register families are not a part number. Other vendors or derivatives (including the Geehy lead on a different board) remain candidates. UID, timer and peripheral variants and the startup system-memory branch need reconciliation. Do not map a random full board as though equivalent.

## Session 1 controls retained unchanged (legacy harness only)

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
- W-11 now meets its startup/UART gate in the new runtime. W-22 retains timing, missing-peripheral and heartbeat work. The older harness is a preserved negative control, not the current frontier.
- Unicorn 2.1.4 and Capstone 5.0.6 remain the current platform. Renode would help bus composition, interrupt nesting and virtual time; there is no proof a stock Renode board matches the application. Port only when needed and retain identical negative controls.


## Session 2 · E-S2-UART / E-S2-ACK / E-S2-POWER

`MCU/runtime.py` subclasses the original Board and retains the synthetic non-MM startup branch, vector alias, clock hypotheses and disposable settings. No instruction patch, branch skip, direct TX FIFO population or fabricated positive reply. Recompute the application digest in guest memory after execution. The released application is not an MCU bootloader or a readback.

**Identification:** Cortex-M0-compatible, STM32F030x8 / Geehy APM32F030-class F0 register map is the strongest working family, not a confirmed part. Evidence: APB clocks, GPIO BSRR/BRR, ADC at `0x40012400`, channel mask `0x3f2`, ADCAL bit 31 and post-calibration DR, DMA1 channel 1, TIM3 IRQ16, USART1 IRQ27, USART2 IRQ28, ISR at offset 0x1c and RDR/TDR at 0x24/0x28. The synthetic system-memory read at `0x1ffff7e8` selects a different branch if its final bytes are MM. That alternate branch targets different UART and ADC offsets, consistent with a derivative, not proof of MindMotion. Inventory of compatible vendors and the separate Ossuret Geehy report cannot disambiguate the K706 die. Treat even the system-memory location as application behavior, not a universal UID specification.

|Code visits|Observation|
|---:|---|
|3,349,496|Firmware requests calibration.|
|3,349,523|ADCAL clears in modeled time.|
|3,349,534|`0x08003fc2` reads a calibration factor from DR. The model rejects reads before completion.|
|3,349,589|ADRDY observed.|
|3,349,605 / 3,349,712|DMA setup and TIM3 setup entry.|
|3,349,914 / 3,350,761|USART1 and USART2 setup entry.|
|3,351,852 / 3,351,853|Interrupts unmasked, then first main-loop entry.|
|3,351,872|First recorded circular DMA scan into seven halfwords starting at `0x2000036c`.|
|3,365,920|First TIM3 handler entry via the relocated SRAM vector.|
|3,600,000|Controlled boot-complete request queued in the AP fixture. No preceding TX.|
|3,601,408 / 3,601,465|First USART1 ISR entry and observed read at `0x0800aac0`.|
|3,670,972|First TX write from guest instruction `0x0800aacc`, IRQ27, data `FF`.|
|3,684,672|First complete, checksum-valid boot reply.|
|4,260,000|Two-request exchange finished with 56 TIM3 interrupts, 91 USART1 interrupts, 18 bytes consumed, 71 transmitted, 1,774 DMA scans.|
|15,460,000|No-ACK observation interval ended by budget: 756 TIM3 and 233 USART1 interrupts, 23,649 scans, 210 TX bytes, 13 frames, no unsupported access.|

Function-entry marks are recorded just before the instruction; memory events include the current visit. These counts are deterministic under the recorded program, not retired instructions or elapsed vehicle time. The exact old ADC stop remains reproducible with the legacy profile. A first extension also trapped a pre-clock USART2 disable; the decompiler confirms the firmware clears UE and interrupt enables before clocking that port. Only the zero read/clear at that disabled control register is accepted; the clock rule remains for configuration.

**Fidelity:** selected APB prescaling gives a modeled 12 MHz serial source, divider 104, approximately 115385 baud for the 115200 request. The 48 MHz core and three clocks per visit are hypotheses. TIM3 uses prescaler 23 and reload 999. NVIC priority arbitration, ISER/ICER, pending, PRIMASK, stacking on MSP, actual ISR instructions and exception return are modeled. No nesting, tail chaining or PSP support. Scheduling is polled every 32 visits in the main-loop phase. No claim of precise latency. USART2 is configured only; no CAN traffic claim. ADC fixture order is channels 1, 4, 5, 6, 7, 8, 9; the 8-bit samples and 7-bit calibration are arbitrary lab inputs. DMA supports only the observed circular geometry. Neither idle nor unmodeled GPIO behavior is evidence of real pin levels.

**Remaining limits:** only one candidate two-wire byte `C8` with ninth bit high; no acknowledged device. No supported DSP, tuner or watchdog transaction was required during the observed window. Unmodeled accesses trap rather than fake success. Watchdog, RTC, external interrupts, full I2C/SPI, actual DSP and tuner initialization, heartbeat identity, full CAN and alternate silicon branch remain open. Sleep and wake returned protocol responses but not measured physical standby. The extended profile ended at a deliberate budget, not an ADC or UART fault. Preserve the failure PC for any newly observed trap.


## Banco V08 e V02 · comportamento osservato, non equivalenza fisica

Nel worktree Windows del banco, Testbench/AvviaBanco.cmd seleziona V08 TEST, porta
8706 su loopback. Python 3.11, Unicorn 2.1.4, Capstone 5.0.6. Fuori dal banco,
impostare K706_QF05_V02_DIR (directory archivio RoCo) e K706_QF05_V08 (payload
carOS). Eseguire `python -B -m unittest Tests.test_board_io` e
`python -B Testbench/lab.py --profile caros`. Il profilo firmware è V02;
behavioral è un modello separato, mai fonte di risposte per il firmware.

Il relay Emulation.mcu_link sceglie K706_MCU_PROFILE=roco|caros e
K706_MCU_DEVICES=none|dsp|tef|both. Non sostituisce automaticamente il relay
privato relay140 della Pi. L'esperimento UART2 è separato: h5.py si esegue
dalla directory di sessione QEMU contenente uart2.sock. Solo negoziazione
H5 (finestra 1 senza CRC), stop al primo opcode HCI, nessuna identità simulata.

Prova discriminante V08: avvio pulito, boot_complete, portare PA0 basso e
avanzare quattro volte di un milione di visite. Senza DSP: cinque scritture
indirizzo 0x80 senza ACK. Con BU32107: selezione 0900 e sei codici 58, quindi
sei attenuazioni richieste di −12 dB. Dal pannello collegare il modello tramite
riaccensione prima del boot_complete; la flash preservata cambia le tempistiche.
L'ulteriore scrittura FEFE 81 è solo registrata. Non ne dedurre l'effetto.
Con PA0 alto non si osserva la stessa sequenza nella finestra. Non identificare
PA0 con ACC senza misura. I tentativi prima di configurare GPIOB non ricevono
ACK. Il tempo è sintetico. Il DSP assume alimentazione e reset già stabilizzati,
conserva scritture ma non modella tutti gli effetti, default o eccezioni
all'autoincremento. Il TEF opzionale implementa solo presenza e stato di boot.
TIM1 e TIM14: sottoinsieme base tempi, non forma d'onda PWM. Il bit 15 a offset
0x44 su TIM14/TIM3 è un latch sperimentale, non prova di BDTR fisico.

Confronto UART: importare JSON locale con rx_hex e tx_hex (esadecimale continuo,
rispettivamente byte ricevuti e trasmessi dalla MCU), sha256 facoltativo del
firmware. Stessa finestra, stessi ingressi e medesimo stato iniziale. Esportazione
SIL su /v1/trace: RX consumati, TX completati, registri con tick, finestre
circolari GPIO e I2C; non include flash o un dump della radio. La corrispondenza
dei byte non convalida tempi, MCU fisica, livelli elettrici o uscita sonora.
Per il confronto hardware servono acquisizioni passive sincronizzate UART,
PB6/7, PA0 e alimentazioni con eventi annotati; nessuna connessione fisica qui.

Riferimenti: [ROHM bus p.60](https://www.alldatasheet.net/html-pdf/2138051/ROHM/BU32107EFV-M/7373/60/BU32107EFV-M.html),
[ROHM DVol p.93](https://www.alldatasheet.net/html-pdf/2138051/ROHM/BU32107EFV-M/11432/93/BU32107EFV-M.html),
[TEF668X §§5-6](https://raw.githubusercontent.com/makserge/tef6686_radio/master/User_Manual_TEF6686.pdf).
