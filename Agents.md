# ROCO K706 NEXT — project travel logbook and AI handoff

**Project rule: update this logbook at every step, in English**, including failed attempts, decisions, resumed work, negative tests and publications. Before starting, read the resume point and the latest entries. Before leaving, record the outcome and say where to resume. Do not wait for the end of the session or for a commit.

## Resume point · 28 December 2026

| Question | Verifiable answer |
|---|---|
| Where do we work? | [K706 repository](https://github.com/mauriziofantino/android-OS-K706), branch `experimental/pi4-kvm-gicv2`, separate from `main`. Last published revision: `0cdaf83`. The work of 28 December is in local commits after it. Check again before making changes. |
| What works? | RoCo and carOS can be started on the prepared Pi bench (direct kernel start, KVM). Separately, **the original boot chain runs from SPL to the first kernel console** with TCG, on one and eight CPUs, on the PC and on the Pi: SPL, SML, TrustOS, U-Boot, kernel 4.14.133. |
| Where does it stop? | In the original kernel, 1-2 s after its start: `amba_device_try_add` on the CoreSight block at `0x3c002000`, which has no model. |
| Important limit | It is not a native boot. No mask ROM; the DRAM training function of SPL is replaced; laboratory keys and fuses; 495 registers only keep what was written. Full list in the audit, section B04. |
| What to do now? | Plan point 2, memory and partitions, then point 5, original peripherals: CoreSight, GPIO `+0x28`, PMIC ADC and fuel gauge. Start from `Emulation/QEMU/boot_chain.py`. |
| Documentation status | DOC02-DOC05 and B01-B02.12 published. DOC06 (translation of this logbook) and B04 are local and not published. Check Git before resuming. |
| What must not be touched? | Physical radio, base images, keys, original data and other people's sessions. Installation and restore are **blocked**. The black screen with `--fast` is **not solved**. |

### Where to find the evidence

- [Boot audit and table of the 18 registers](Documentation/BOOT_CHAIN_AUDIT.md): addresses, comparisons, hashes and instructions for later builds. [Pi bench](Emulation/QEMU/pi4/README.md): requirements and launcher.
- [Historical logbook](LOGBOOK.md), [previous handoff](CHATGPT_HANDOFF.md), [changelog](CHANGELOG.md), [roadmap](ROADMAP.md). These are dated documents: always distinguish profile, revision and date. This logbook links them; it does not replace them.
- [Fidelity matrix](Documentation/EMULATION_FIDELITY_MATRIX.md), [results](Documentation/TEST_RESULTS.md), [evidence register](Documentation/EVIDENCE_REGISTER.csv), [tasks](Documentation/TASK_MATRIX.csv), [requirements](Documentation/REQUIREMENTS_MATRIX.csv), [risks](Documentation/RISK_REGISTER.md).
- [Pi/KVM setup](Documentation/PI4_KVM_GICV2.md), [A10_EMU profile](Documentation/A10_EMU.md), [Android 16 plan](Documentation/ANDROID16_BENCH.md), [MCU](Documentation/MCU_EMULATION_STATUS.md), [protocol](Documentation/MCU_PROTOCOL_SPECIFICATION.md), [drivers](Documentation/DRIVER_COMPATIBILITY_MATRIX.csv) and [HALs](Documentation/HAL_COMPATIBILITY_MATRIX.csv).

## Goal and limits of the evidence

The product goal is modern Android on the K706 UMS512/UIS7862S, with a Linux kernel later than the 4.x series, the original MCU and the essential head-unit functions. The Pi is used to find errors before touching the product. It is not the product. A test passes only for the profile and the behaviour actually observed.

| Path | What it runs | What it does not prove |
|---|---|---|
| Working Android | Pi 4 ARM64, KVM/GICv2, four CPUs, EL3 disabled. RoCoUART2 uses the V3 kernel; C140g2 uses an adapted kernel. Kernel, DTB and ramdisk are loaded directly; separate QCOW2 disks. | It does not go through BootROM, SPL, U-Boot, overlay selection or the radio's boot checks. It is not the physical eight-core topology with GICv3. |
| Original boot chain | QEMU K706 with `chain=on`, TCG, no network. SPL from its own entry point, then SML, TrustOS, U-Boot and the kernel, all read and verified by the original code from an overlay on the eMMC image. Before 28 December only portions of SPL and U-Boot were run. | It does not measure DDR training, electrical timing, power consumption, the actual silicon identity or boot security. Getting past an MMIO access is not enough to validate a device. |
| Historical STOCK and A10_EMU | Separate tests with the original 4.14.133 kernel, graphics sub-profiles and declared adaptations. | Do not carry a PASS over between STOCK, SwiftShader, A10_EMU, RoCo, carOS or NEXT. |
| NEXT / Android 16 | Plan for AOSP 16 / API 36 and Linux 6.12, with a study alternative on 4.14.133. | A trade name, a UI or the name of a VM does not verify version, ABI, BSP compatibility or a NEXT boot. |

## Reconstructed history

The dates below are those of the checkpoints and documented tests, not new runs. For details use the Git hashes and the references above. PASS means a check was passed; PARTIAL limits the result; BLOCKED identifies the condition that prevents the next step.

### 14–24 December 2026 · From the inventory to the Pi branch

| Date / references | Work, result and decision |
|---|---|
| 14–15 · `d3613e3`, `acd1997`, `6f15c49`, `929fe1a` | Offline inventory, initial check of 47 images, hardware contracts, ARM64/Binder bench, tests without firmware. Original QF05 application with IRQ/UART and separate Linux/JVM links. The microcontroller identity and the electrical circuit remain hypotheses. |
| 15–16 · `92c0529`, `78117b6`, `b5de7e5`, `7ec8924` | Original kernel up to first-stage init; `k706` machine, UART, SDHC/eMMC, GPT and logical partitions. STOCK S0–S6, Zygote and then SurfaceFlinger observed; post-mortem analysis tools. This is not equivalent to a usable interface. |
| 17–18 · `c294e7c`, `d831a30`, `5c84cad`, `e87b9ac`, `726f557`, `8e40a9b` | Camera domain, logcat, DPU/DSI, DRM/HWC, negative controls, gralloc and AFBC. The original Mali is not reproduced. SwiftShader is isolated from the stock profile. |
| 18–20 · `c3031e8`, `74d6247`, `300c7c3`, `0c299f0`, `5c19cd5`, `b847a20`, `713de77`, `740b477`, `cb183d0` | Analysis of cold and warm boots, package scan, property service hang, separate A10_EMU layer, eMMC and GPIO. Corrected the earlier judgement on performance: no measurable gain with four vCPUs. Recorded the rescue reboot and the PermissionController timeout. |
| 20–21 · `e5d460f`, `74b949d`, `b4402db`, `9f95007`, `69d77f3` | ARM64 preparation, optional EL3, configurable DPU frequency, handoffs and the GPU/Android 16 plan. Separate GICv2 branch for the Pi 4. A queued test is not a result. |
| 24 · `97fe886` | QMP tests without disks and without firmware. The Windows check rejected TCG as expected; SSH had timed out at that point, so there was no Pi confirmation in that session. The later Pi tests concern specific profiles. |

### 26 December · Bench, firmware and reliability

- `362ad8f`, `d3b5a59`, `d974f11`: Pi bench, RoCo/carOS start and stop, MCU and peripherals. Working storage is separate from the base images. Direct boot leaves many DT nodes disabled. The Pi variant of the board must not be overwritten with the generic source.
- Graphics: Linux GLES test with verified pixels on VirGL/V3D; Android applications still mostly SwiftShader. USB OHCI/HID and ID9 bar: assisted recovery is possible, cold-start reliability not demonstrated. UART2 isolated: all 256 values of a byte transferred; H5 SYNC observed at 115200 baud, not Bluetooth pairing.
- carOS is connected to the V08 MCU on UART0; RoCo, in the observed profile, records the traffic. Distinguish the historical QF05 bench from the V08 relay tests. Volume, mute, EQ, tuner, ACC, reverse gear and keys are models or partial functions, not evidence of real audio, RF or video.
- V3 audit: 19 images match the recorded references. This set is not the same as the initial inventory. Checked the layouts, DTB/DTBO and six payload hash comparisons; they do not prove acceptance, signatures or recoverability. Userdata and RPMB are missing from the backup. Pre-existing modem anomaly not resolved.
- **STOP recovery:** the carOS OTA `QF001.20261224.072939` declares the table at byte 25,974,784, but it is found at byte 25,937,920. The difference is 36,864 bytes, separate from the normal boot. Do not correct or install the package: obtain a corrected authorized version and repeat the checks.
- Host maintenance: WSL compaction of the AOSP distribution, with an observed reduction of 19 GiB. This is neither a build test nor a K706 boot.

### 26–27 December · V3 boot sequence

| Stage / build | Bench evidence and limit |
|---|---|
| AON APB, TS0, AP APB | 100 clock bits, SET/CLEAR and reset; negative control with TS0 off at `0x32610000`. UART1 shows the original banner. Not all physical clocks are reconstructed. |
| I2C0 and SPL | Polling, FIFO, ACK/NACK, repeated START and volatile EEPROM in QTest only. The partial SPL produces the DDR descriptor; U-Boot records `0x17ffff000` with synthetic ranks. Empty control at `0x7f8edfe0`. The 1 GiB indication on the console still has to be reconciled. |
| `tmr2` · `2a86f5e` | AON R4P0 timer at a virtual 26 MHz, 32-bit one-shot. Boundaries and reset verified. Two PMIC timeouts open the ADI investigation. |
| `efuse` · `fefb47b` | SC2730: 32 synthetic 16-bit words, read-only. STANDBY and DONE are separate. Two successful reads instead of two warnings at line 160. Without standby, no selection; without completion, two selections but no data. No physical OTP. |
| `chipid` and `pinlab` | ID0, ID1 and VER_ID read-only with two test combinations; they do not identify the real revision. 342 pinctrl writes verified by address, value and order. No electrical simulation. |
| `wrprot` | SC2730 digital acknowledgement at `0x32121bd0`, POWER_PD_SW write and restoration of the protection. Control disabled: wait reproduced. This is not a voltage measurement. |
| `aonfreq` | `0x327d0400` IDLE_EN and `0x327d0080` LP selector. Synthetic MASTER_BUSY preserved. No physical effect on frequency. |
| `clusterlpc`, `debuglpc` | ATB, APB, GIC, SCU, DEBUG_PWR, GIC_COL, GIC600_GIC and DDR_AB: eight independent registers. Fixed an initial VMState build incompatibility; live migration not tested. |
| `topmtx` | The nine enables set at `0x327d0300`, LP_NUM preserved in bits 24:9. Next first access at `0x327d0388`. |
| `aonmtx` · `184ede8` | M0–M6, MAIN, S0–S9: 18 read/write pairs in order with one and four CPUs. LP_EB set, LP_NUM preserved. Fixed the test, which reset before checking isolation. Next first stop: AUTO_GATE_CTRL0. |

### 27 December · Display and publication

- X11: the Windows server was running, but DISPLAY was missing before SSH. Remote `xdpyinfo` test succeeded. Do not set DISPLAY manually on the Pi side.
- Black screen or slowness reported with `--fast`. Three synthetic images were identical between the two engines; VNC pixels also verified on reconnection. The real Android/X11/HDMI problem was not reproduced. A USB `HC died` event was seen with both engines: no causal link demonstrated.
- `01722f6`: engine check on reconnection and windowed `--safe-view`. The launcher installed on the Pi keeps the earlier automatic carOS input recovery; in the repository it is explicit. Do not count an assisted repair as a clean boot.
- `184ede8`: model and tests published up to the AON matrix. The table of the 18 ports was later added to the audit locally. No new boot result is inferred from documentation alone.

## Work plan and completion criteria

The IDs below are local to this logbook; do not renumber the historical W, M or S tasks. Independent tasks may proceed in parallel on separate copies. Only one operator at a time uses the Pi.

| ID / priority | Work to do | When it can be declared complete |
|---|---|---|
| **B01 · PASS on the bench** | `AUTO_GATE_CTRL0`: compare the SharkL5Pro header, the V3 instructions and the trace. Define only justified accesses and fields. | With the model off, the same FAR/ELR is reproduced. With the model on: transactions and reads verified, reset and negative cases passed, first new stop or timeout documented on one and four CPUs. |
| **B02.1 · PASS on the bench** | `AUTO_GATE_CTRL1`: automatic DVFS enabled, forcing disabled, bits 4 and 5 preserved. | Negative and positive controls verified. See audit B02. |
| **B02.2 · PASS on the bench** | `AUTO_GATE_CTRL3`: V3 sets the 14 documented bits on 1 and 4 vCPUs. | Negative control and three runs with the model on verified. See audit B02.2. |
| **B02.3 · PASS on the bench** | `RC100M_CFG`: automatic control enabled, RTC and DIV parameters preserved. | Negative control and three runs with the model on. No calibration request in the observed sequence. |
| **B02.4–7 · PASS on the bench** | 14 DVFS words, OVERHEAT_CTRL and CGM_EMMC_2X_CFG. | 22 transactions verified; no physical frequency or voltage simulated. |
| **B02.8 · PASS on the bench** | Three I2C4 initializations. | Independent buses, NACK test with the EEPROM on I2C0 only. |
| **B02.9 · PASS on the bench** | QTest on 17 GPIO banks. V3 configures banks 7 and 5. | No physical input simulated. |
| **B02.10 · PASS on the bench** | Null base caused by the missing eMMC on the bench. Fixed the model's v4 SDMA address (patch 0007). | Three cases (absent, blank, GPT) on 1 and 4 vCPUs; DMA QTest passed, previous binary failed as expected. |
| **B02.11 · PASS on the bench** | GPIO keys 125, 124, 88 as declared inputs. | Modes 2, 3 and 17 verified on 1 and 4 vCPUs; undeclared inputs still fail. Physical controls not identified. |
| **B02.12 · PASS on the bench** | PWM clock and controller. V3 sets the panel VCOM on PWM1 to 170/255; the backlight is PWM2. | QTest on the 4 channels; 12 V3 runs on 1 and 4 vCPUs, modes 2, 3 and 17, model on and off. |
| **B02.13 · moved** | Permissive windows: 91 PMU APB registers, 36 AP AHB, 1 MM AHB in the complete chain. CPU power domains now have a model. | Part of the peripheral work: every register either has fields justified by a source or stops with an error; Android profiles unchanged. |
| **B02.14 · PASS on the bench** | Panel GPIO lines and DSI/D-PHY registers. | DSI version and PLL lock follow the public driver; the unknown GPIO levels do not change the result; no panel answers. |
| **B03 · PASS on the bench** | The original loaders enumerate the eMMC, read the original partition table and all the images they need. | Writes go to a throw-away overlay only; altered images are refused by the original code. eMMC timing and the original card registers remain. |
| **B04 · PASS on the bench, with declared differences** | Continuous trace from SPL to the first kernel console; device tree equal to the radio's except the serial number; 143 of the 158 U-Boot lines stored by the radio are identical. | Repeat with `boot_chain.py verify` (10 checks) and `check_boot_chain.py` (23 tests). Never call it a native boot: see the differences in the audit. |
| D01 · in parallel | Reproduce the `--fast` black screen with the same initial state, the same load and an identical output. Compare QEMU, VNC, X11 and HDMI frames separately. | The first point where the frame turns black is identified, or the outcome is documented as not reproduced. Compare timings on the same path and repeat after any fix. |
| D02 · stability | Investigate `HC died`, HID/touch, the ID9 bar, boot, reconnection and shutdown. Distinguish clean and assisted tests. | Agreed series of cold and warm boots with working input and bar, no manual recovery, shutdown confirmed. Record the first failure as well. |
| D03 · graphics | Identify the renderer actually used by the Android apps; verify composition, acceleration and latency. | Output and timings measured on the Android guest, not only Linux GLES tests. Reproducible comparison with the standard mode. |
| V01 · MCU | Verify the Android service in ART ↔ UART0 ↔ emulated firmware, heartbeat, timeouts and recovery. Distinguish the MCU profiles. | Reproducible two-way commands and replies, including loss and recovery of the link; observable state. |
| V02 · audio and radio | PCM, mute, routing, DSP, equalizer, FM/RDS; BT controller, pairing and reconnection. | End-to-end functional tests, separate for each path. Do not force incompatible vendor modules or equate a serial reply with audio. |
| V03 · vehicle | ACC, suspend, wake, keys, CAN, camera, signal loss, thermal and power. | Sequences, timings, errors and safe state documented. A reverse-gear command is not equivalent to a valid frame. |
| N01 · platform | Review the AOSP 16/Cuttlefish ARM64 plan, KVM host, space, 32/64-bit ABI, QF_CarSettings and Bluetooth services. | Reasoned decision on multilib, compatible artefacts and a repeatable first boot in a dedicated profile. External downloads or costs require authorization. |
| N02 · product | Modern Linux, BSP, DT, HALs, privileged services, permissions and drivers. Comparison with the original hardware and the CPU/GIC topology. | Reproducible build, updated compatibility matrix, separate checks of the essential requirements and of the remaining differences. |
| I01 · infrastructure | Check Pi space before new builds. Last historical measurement: about 4.5 GB available. Prepare external storage and a provisioning recipe; align documentation and Pi variants. | Bench rebuildable on a clean copy with declared dependencies and versions. No automatic deletion of images or evidence. |
| R01 · blocking | Obtain a correct recovery, compatibility and restore tests, and an inventory of the gaps in the backup. | Independent review of evidence and risks. No automatic installation: separate authorization from the owner is required in any case. |

## Resume procedure for the next operator

1. Check branch, worktree and differences with `git status -sb`, `git log -3 --oneline`, `git diff --stat` and `git diff --cached --stat`. Do not overwrite other people's changes. If two AIs work at the same time, assign different IDs and scopes and agree on who integrates the logbook.
2. Read the activity log at the bottom and the relevant audit section. On the Pi check `./start-radio status` and `df -h .` from the root of the prepared bench `~/caros-pi4-cm`. Historical state is not current state: do not interrupt running VMs, do not remove PIDs or locks. Do not run tests at the same time as the launcher.
3. A Git clone alone does not contain the firmware, private dumps, base images, build objects, toolchain or all the Pi dependencies. Check manifests and hashes. If a prerequisite is missing, stop and record it. Use only authorized data; do not write credentials, private identifiers, raw logs or OEM payloads in the logbook or in Git.
4. **Boot chain, since 28 December:** use `Emulation/QEMU/boot_chain.py` and `check_boot_chain.py`; commands in the audit, section B04. On the Pi the program and the private 33 MiB image are in `~/k706-pi4-lab/Local/boot-chain`, the binaries in `~/caros-pi4-cm/bootchain`. The rest of this step and steps 5-6 only repeat the earlier partial tests.
   For B02.13 use `pwmlab` with `--emmc gpt --gpio-inputs 88=1:124=1:125=1 --v3pwm on` (audit sections B02.10–B02.12), expected FAR `0x32070180`; with `--v3pwm off`, FAR `0x3208023c`. **V3 writes to `sysdumpdb`: never attach a base image.** For the B02.9 control use `gpiolab` (SHA-256 `bad4711bf5236c8ef7834ae9881ef36d6cc7212fb561a1b09b5a40c4ccb85d11`). In the commands below replace `aonmtx` with `gpiolab` and add `--auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on` before the redirection. Expected FAR `0x8`. Control with `--v3gpio off`: FAR `0x32070384`. For earlier variants see the audit. Do not modify the firmware, force answers or connect the radio.
   `probe_uboot.py` checks the dumps against the digests in `Local/firmware-digests.json` (fields `uboot` and `boot0`), a private file already present on the Pi bench and excluded from Git. If it is missing or invalid the script stops: do not bypass the check.
5. Before the firmware tests, run QTest. Use a single free bench, the shared launch lock and the PID checks. These examples are for the already prepared Pi, not for a Windows PC or the radio. The second command needs the authorized V3 bytes as input, U-Boot followed by boot0 as described in the audit; it is not a download or an installation.

```bash
# Pi, from the bench root. Stop if the launcher is busy.
(
    set -eu
    umask 077
    exec 9>.start-radio.lock
    flock -n 9 || exit 3
    if ls */vm.pid >/dev/null 2>&1; then
        echo 'Bench busy: stop here.'
        exit 4
    fi
    ulimit -c 0
    python3 -B aonmtx/check_aon_gates.py --aon-id on --pin-trace \
        --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group \
        --top-mtx on --aon-matrix all
    # Only if the operator has prepared the private V3 input.
    if [ -n "${V3_STDIN:-}" ]; then
        python3 -B aonmtx/probe_uboot.py --chipram 2+4 --ts0 on --cpus 4 \
            --efuse synthetic --aon-id test-a --pin-trace --pwr-prot on \
            --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on \
            --aon-matrix all --aon-num 0 < "$V3_STDIN"
    fi
)
```

6. For the second case use `--cpus 1 --aon-id test-b --aon-num 21845` instead of the three values above. Compare the results with the audit. Keep the first error event, not only the last PC. The historical `aonmtx` control must stop at `0x327D00D0`. Without the V3 stream only QTest is run: report it as such.
7. For the graphics branch, check the engine before reconnecting. Use standard mode, or `./start-radio caros --safe-view` with X11 already working. Closing the window does not shut Android down. Do not switch engine while it is running and do not stop another operator's work. Local VNC only. No recovery automation in a test declared clean.
8. After each step, record state and evidence here. Also update the audit or the relevant matrices if the behaviour has changed. Check differences and documents. Commit and publish only when requested; check the remote before writing "published".

## Update agreement between collaborators

- **Before starting:** read this logbook, pick the plan ID and open an IN PROGRESS entry. If the task does not exist, add an ID and an exit criterion. If the agent does not load the logbook automatically, ask it explicitly to read it.
- **At every significant step:** add a dated line for analysis, change, build, test, error, correction, decision or delivery. Update the resume point at the top when it changes. Do not wait for the push. A correction does not delete the previous attempt.
- **Before stopping:** state what is still running or unverified, what is local and who can continue. In case of conflict preserve both histories. Do not invent results, hashes or approvals. Cite any commit in the next step, without trying to include a commit's own hash in it.
- **How to read the status:** PASS only for a test that was run; FAIL for an expectation that was not met; PARTIAL for incomplete coverage; BLOCKED for a missing dependency; NOT TESTED when there has been no run. Updating is the responsibility of whoever is working; no automatic monitor watches other sessions.

### Template to copy for each step

```text
YYYY-MM-DD HH:MM UTC | task ID / sequence number | author | status
Purpose and exit criterion:
Environment, profile, branch and starting revision:
Action or decision / components touched:
Test and negative control / expected and observed results:
Repeatable evidence, first error, limits:
Git and bench state left at the end:
Next action / owner / authorization if needed:
```

## Shared activity log · append at the end

### 2026-12-27 14:44 UTC · DOC01 · ChatGPT · handoff

- **01 / Analysis — PASS.** Read the titles of 36 commits on the branch up to `184ede8` (not the individual diffs), the historical logbook, the roadmap, the audit and the local state. The table of the 18 ports was already in the worktree; do not overwrite it.
- **02 / Writing — PASS.** Created the shared logbook with history, goals, completion criteria and the standing rule to update it at every step. The review covers the documentation, not a new boot test. No access to the Pi and no firmware change in this task.
- **03 / Check and delivery — PASS · 2026-12-27 14:44 UTC.** Checked the 19 internal links, the references to the 36 commits and the UTF-8 re-read. The logbook and the audit addition are local, not published. Next operational step: B01, reproduce the first stop on AUTO_GATE_CTRL0 before changing the model.

### 2026-12-27 14:50 UTC · DOC02 · ChatGPT · publication of the logbook and audit

- **Check — PASS.** Branch `experimental/pi4-kvm-gicv2` aligned with `184ede8` before the commit. Confirmed 18 rows with a double PASS in the audit, for 4 and 1 vCPUs.
- **Delivery requested by the owner.** This commit collects the shared logbook and the AON matrix table. No code change and no new test on the Pi. Next step: B01, negative control on `AUTO_GATE_CTRL0`.

### 2026-12-27 14:55 UTC · B01 · ChatGPT · AUTO_GATE_CTRL0

- **2026-12-27 14:55 UTC · 01 / IN PROGRESS.** Starting from the clean experimental branch `6ce1607`. Check the V3 read at `0x327d00d0` with a negative control, an optional model and regressions. Diskless Pi TCG only.
- **2026-12-27 14:56 UTC · 02 / Preflight PASS.** Pi free; the `aonmtx` control build matches the recorded SHA-256, 4.4 GB available. The SHARKL5PRO reference assigns all 32 bits of the register.
- **2026-12-27 14:56 UTC · 03 / Negative control PASS.** With 4 vCPU/test-a on `aonmtx`, reproduced the first error at FAR `0x327d00d0`, ELR `0x9f00266c`, after the 18 access pairs.
- **2026-12-27 14:56 UTC · 04 / Analysis PASS.** V3 reads at `0x9f00266c` and `0x9f002690`; it writes at `0x9f002684` and `0x9f0026a4`. It selects bits 31, 11 and 2 and clears force-enable bits 12 and 1. Optional model of the configuration only, with no invented frequencies.
- **2026-12-27 14:56 UTC · 05 / Implementation.** Isolated `autogate0` variant: 32-bit word, configurable initial test value, reset, VMState v9 and tracing. Previous build not replaced.
- **2026-12-27 14:56 UTC · 06 / Build PASS.** Pi QEMU built, SHA-256 `c26848caa2509b744e54d64b0116c00d911f0f9ae892c817f5d7d6a3fc302e05`. Migration not tested.
- **2026-12-27 14:57 UTC · 07 / Tests prepared.** Added checks on all bits and an independent check of the four transactions expected from the guest, with the configuration disabled or synthetically initialized.
- **2026-12-27 14:57 UTC · 08 / QTest PASS.** Six configurations: control off, initial values all zeros, all ones and mixed, pin trace, AP APB and I2C0. Verified the 32 bits, reset, isolation and rejection of undocumented aliases.
- **2026-12-27 14:57 UTC · 09 / V3 trace PASS.** 4 vCPU, test-a, off, initial `0x00000000`: ...with FAR 0x327d00d0 · ...with ELR 0x9f00266c · AUTO_GATE_CTRL0 events: []
- **2026-12-27 14:57 UTC · 09 / V3 trace PASS.** 4 vCPU, test-a, on, initial `0x00000000`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read 00000000', 'AUTO_GATE0 write 80000804', 'AUTO_GATE0 read 80000804', 'AUTO_GATE0 write 80000804']
- **2026-12-27 14:58 UTC · 09 / V3 trace PASS.** 1 vCPU, test-b, on, initial `0x55aa55aa`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read 55aa55aa', 'AUTO_GATE0 write d5aa5dae', 'AUTO_GATE0 read d5aa5dae', 'AUTO_GATE0 write d5aa4dac']
- **2026-12-27 14:58 UTC · 09 / V3 trace PASS.** 4 vCPU, test-a, on, initial `0xffffffff`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read ffffffff', 'AUTO_GATE0 write ffffffff', 'AUTO_GATE0 read ffffffff', 'AUTO_GATE0 write ffffeffd']
- **2026-12-27 14:58 UTC · 10 / Results saved.** Local sources and tests compared with the Pi build. Audit updated. B01 PASS for the digital configuration, not for the physical clocks.
- **2026-12-27 14:58 UTC · 11 / Delivery.** Git checks passed, changes not published. No managed VM active. Next goal B02: `AUTO_GATE_CTRL1` at `0x327d00d4`.

### 2026-12-27 15:00 UTC · B01 · ChatGPT · audit review

- **IN PROGRESS.** Checking the explicit verdict and the masks against the four traces already acquired.
- **PASS.** Audit completed with the B01 outcome, the masks and the preservation of the other 27 bits. Three runs with the model on and the negative control confirmed from the existing logs. No new run on the Pi. B02 unchanged; local change.

### 2026-12-27 15:29 UTC · B02 · ChatGPT · AUTO_GATE_CTRL1

- **2026-12-27 15:29 UTC · 01 / IN PROGRESS.** Git base `6ce1607` plus local B01. Reproduce the first stop and check the behaviour of the register at `0x327d00d4` without Android disks.
- **2026-12-27 15:30 UTC · 02 / Preflight PASS.** Pi free, 4.3 GB available. The hash of the B01 build matches. SHARKL5PRO reference: documented fields in bits 2, 3, 4 and 5.
- **2026-12-27 15:30 UTC · 03 / Negative control PASS.** Reproduced the unhandled read on B01: FAR `0x327d00d4`, ELR `0x9f0026b0`, 4 vCPU/test-a.
- **2026-12-27 15:30 UTC · 04 / Analysis PASS.** V3 reads at `0x9f0026b0`, clears bits 2 and 3 and sets bit 3 before the write at `0x9f0026c4`. Model limited to the documented bits 5:2. No simulation of the physical clock.
- **2026-12-27 15:30 UTC · 05 / Implementation.** Separate Pi variant `autogate1`. Direct 32-bit accesses, mask `0x3c`, synthetic initial state, reset, trace and VMState v10. The previous build remains available.
- **2026-12-27 15:30 UTC · 06 / Build PASS.** Pi QEMU built, SHA-256 `874daca3bd401d8ff6bcb91522b7767c3c49259ba03c8c93b5f8800155b474f0`. Migration not tested.
- **2026-12-27 15:31 UTC · 07 / Tests prepared.** QTest covers all documented combinations and the unsupported accesses; the V3 monitor checks address, sequence and value without changing the guest state.
- **2026-12-27 15:31 UTC · 08 / QTest PASS.** Sixteen combinations, 28 excluded bits, isolation from CTRL0, reset, aliases and disabled control. Pin, AP APB and I2C0 regressions passed.
- **2026-12-27 15:31 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, off, initial `0x00`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL1 events: []
- **2026-12-27 15:31 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x00`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 00000000', 'AUTO_GATE1 write 00000008']
- **2026-12-27 15:31 UTC · 09 / V3 test PASS.** 1 vCPU, test-b, on, initial `0x34`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 00000034', 'AUTO_GATE1 write 00000038']
- **2026-12-27 15:31 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x3c`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 0000003c', 'AUTO_GATE1 write 00000038']
- **2026-12-27 15:32 UTC · 10 / Check PASS.** Hashes of the sources and local scripts compared with the Pi. Audit updated. PASS for CTRL1 at register level; effects on the physical clock and migration not verified.
- **2026-12-27 15:32 UTC · 11 / Delivery.** B02.1 finished; local changes not published. State at the final check: No managed VM is active. Next step B02.2: AUTO_GATE_CTRL3.

### 2026-12-27 15:48 UTC · B02.2 · ChatGPT · AUTO_GATE_CTRL3

- **2026-12-27 15:48 UTC · 01 / IN PROGRESS.** Base `6ce1607` plus local B01 and B02.1. Reproduce the first stop at `0x327d0118`, identify the fields and check the V3 sequence on the diskless Pi TCG bench.
- **2026-12-27 15:49 UTC · 02 / Preflight PASS.** Bench free, 4.1 GB available. Hashes of the B02.1 sources and control binary match. SHARKL5PRO documents 14 bits, from CORE0 to PERIPH.
- **2026-12-27 15:49 UTC · 03 / Negative control PASS.** On `autogate1`, 4 vCPU/test-a: FAR `0x327d0118`, ELR `0x9f0026d0` confirmed after CTRL1.
- **2026-12-27 15:49 UTC · 04 / Analysis PASS.** V3 reads at `0x9f0026d0`, ORs with `0x3fff` and writes at `0x9f0026e0`. Digital storage of bits 13:0 only, with no real activation of clocks or cores.
- **2026-12-27 15:49 UTC · 05 / Implementation.** Isolated `autogate3` variant: direct 32-bit access, input checks, synthetic reset, trace and VMState v11. B02.1 not replaced.
- **2026-12-27 15:50 UTC · 06 / Build PASS.** Pi QEMU built, SHA-256 `d7c40b74d4accb2dc6d31bb4dd51dd31e34888b14c1f41b99c32c976fdbc3b0b`. Migration not tested.
- **2026-12-27 15:50 UTC · 07 / Tests prepared.** QTest checks single and complementary enables, and the V3 monitor compares the actual sequence with the expected initial read and write.
- **2026-12-27 15:50 UTC · 08 / QTest PASS.** Fourteen bits and their complements, 18 unsupported high positions, aliases, reset and isolation from CTRL0/1. Pin, AP APB and I2C0 regressions passed.
- **2026-12-27 15:50 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, off, initial `0x0000`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL3 events: []
- **2026-12-27 15:51 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x0000`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00000000', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 09 / V3 test PASS.** 1 vCPU, test-b, on, initial `0x1555`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00001555', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x3fff`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00003fff', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 10 / Check PASS.** Hashes of sources, scripts and binary compared with the Pi. Audit updated with the four cases. PASS on the register, not on physical clock management.
- **2026-12-27 15:51 UTC · 11 / Delivery.** Local changes not published. B02.3: `RC100M_CFG` at `0x327d0134`. Pi check: No managed VM is active.

### 2026-12-27 15:57 UTC · B02.3 · ChatGPT · RC100M_CFG

- **2026-12-27 15:57 UTC · 01 / IN PROGRESS.** Base `6ce1607` plus local B01–B02.2. Check the first V3 stop at `0x327d0134` on the diskless Pi TCG bench.
- **2026-12-27 15:57 UTC · 02 / Preflight PASS.** Bench free, 4.0 GB available. The autogate3 binary and sources match B02.2.
- **2026-12-27 15:57 UTC · 03 / Negative control PASS.** With 4 vCPU/test-a, confirmed on autogate3 the first error FAR `0x327d0134`, ELR `0x9f0026ec`.
- **2026-12-27 15:57 UTC · 04 / Analysis PASS.** V3 reads at `0x9f0026ec`, clears bits 1:0 and sets bit 0 before the write at `0x9f002700`. It neither requests nor waits for calibration. Model limited to the configuration path.
- **2026-12-27 15:57 UTC · 05 / Implementation.** Isolated `rc100m` variant. Stores bits 28:7 and 1:0. Rejects unmodelled analogue commands, writes to CAL_DONE and reserved bits. VMState v12, configurable reset.
- **2026-12-27 15:58 UTC · 06 / Build PASS.** Pi QEMU 11.1.4, SHA-256 `87ae39162b83b8a830fd46c31ececeeab18ede8cac47a46ee40a6ba48beec4ba`. Migration not tested.
- **2026-12-27 15:58 UTC · 07 / Tests prepared.** QTest covers preservation of the DIV and RTC fields, four states of the enable bits, unsupported accesses and reset. The monitor checks the two exact V3 transactions.
- **2026-12-27 15:59 UTC · 08 / QTest PASS.** Verified the 24 supported bits, 12 parameter/enable combinations, 8 excluded bits, aliases, isolation and reset. Pin, AP APB and I2C0 regressions passed.
- **2026-12-27 15:59 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, off, initial `0x00000000`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · RC100M_CFG events: []
- **2026-12-27 15:59 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x00000000`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 00000000', 'RC100M write 00000001']
- **2026-12-27 15:59 UTC · 09 / V3 test PASS.** 1 vCPU, test-b, on, initial `0x15aaab02`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 15aaab02', 'RC100M write 15aaab01']
- **2026-12-27 15:59 UTC · 09 / V3 test PASS.** 4 vCPU, test-a, on, initial `0x1fffff83`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 1fffff83', 'RC100M write 1fffff81']
- **2026-12-27 16:00 UTC · 10 / Identification.** The topdvfsctrl DT node and the SHARKL5PRO reference confirm `TOP_DVFS_CLK_CTRL` at `0x322a00a4`, the first unhandled read in the three runs with the model on.
- **2026-12-27 16:00 UTC · 11 / Check PASS.** Sources and tests saved locally, hashes checked against the Pi. Audit updated. The V3 digital path is verified, not the physical calibration.
- **2026-12-27 16:00 UTC · 12 / Delivery.** Local changes not published. B02.4: `TOP_DVFS_CLK_CTRL` at `0x322a00a4`. Last Pi check: No managed VM is active.

### 2026-12-27 16:33 UTC · B02.4 · ChatGPT · DVFS and the following peripherals

- **2026-12-27 16:33 UTC · 01 / IN PROGRESS.** At Maurizio's request, continue in groups without stopping at every register. Starting from `6ce1607` with local B01–B02.3; keep the rc100m control. Diskless TCG only.
- **2026-12-27 16:33 UTC · 02 / Preflight PASS.** Pi free, 3.9 GB available, hashes of the rc100m sources and binary confirmed.
- **2026-12-27 16:34 UTC · 03 / Negative control PASS.** With 4 vCPUs and test-a, reproduced the first unhandled access 0x322a00a4 at 0x9f00270c.
- **2026-12-27 16:35 UTC · 04 / Analysis.** Compared the V3 sequence 0x9f002704..0x9f002760 with the TOP, APCPU and AP headers. Three independent words: bit 0 automatic, 1 force, 2 only on TOP for RCO. No effect on voltages and frequencies.
- **2026-12-27 16:35 UTC · 05 / Implementation.** Optional device with one-word windows, disabled by default and not migratable. The Pi and repository board variants are kept separate.
- **2026-12-27 16:35 UTC · Build PASS.** Isolated `v3regs` variant, SHA-256 `b5aedc79b7ce7379e629718e31d47e588f37401858e72b306df6adae855578c4`.
- **2026-12-27 16:36 UTC · 06 / Tests prepared.** Checks for stages 0–3, RMW comparison and isolation from RC100M. No persistent image.
- **2026-12-27 16:36 UTC · 07 / QTest PASS.** Three DVFS windows with synthetic initial values 6, 2, 2. Continuing with the V3 checks by stage.
- **2026-12-27 16:37 UTC · 08 / Check rejected.** Stage 0 with a non-zero initial value was refused by the parser, as expected. Repeated with zero.
- **2026-12-27 16:37 UTC · V3 trace.** Stage 0, 4 vCPU, initial 0: Invalid read at addr 0x322A00A4, size 4, region '(null)', reason: rejected · ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c
- **2026-12-27 16:37 UTC · V3 trace.** Stage 1, 4 vCPU, initial 6: Invalid read at addr 0x322A802C, size 4, region '(null)', reason: rejected · ...with FAR 0x322a802c · ...with ELR 0x9f00272c
- **2026-12-27 16:37 UTC · V3 trace.** Stage 2, 4 vCPU, initial 6: Invalid read at addr 0x7170003C, size 4, region '(null)', reason: rejected · ...with FAR 0x7170003c · ...with ELR 0x9f00274c
- **2026-12-27 16:37 UTC · V3 trace.** Stage 3, 4 vCPU, initial 6: Invalid write at addr 0x322A0128, size 4, region '(null)', reason: rejected · Invalid write at addr 0x128, size 4, region '(null)', reason: rejected · ...with FAR 0x322a0128
- **2026-12-27 16:39 UTC · V3 trace.** Stage 3, 1 vCPU, initial 0: Invalid write at addr 0x322A0128, size 4, region '(null)', reason: rejected · Invalid write at addr 0x128, size 4, region '(null)', reason: rejected · ...with FAR 0x322a0128
- **2026-12-27 16:39 UTC · B02.4 / Outcome.** With 1 and 4 vCPUs the next first store is 0x322a0128 from 0x9f001e44. Examining the sequence 0x9f001e34..0x9f001f38.
- **2026-12-27 16:41 UTC · B02.5 / Sources.** Found the match for 11 words: TOP DCDC, MPLL2 SCU indices 7–3, APCPU update and indices. ANLG_PHY_G3 confirmed by the header and by syscon 0x323c0000 in the original DT (phandle 0x8d).
- **2026-12-27 16:42 UTC · Build PASS.** Isolated `v3regs` variant, SHA-256 `ce6d70aa33db031f0bb9ac3ae895188ef6b20c32da445139217d52b18f2ec763`.
- **2026-12-27 16:42 UTC · QTest PASS.** Stage 14, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:42 UTC · V3 trace.** Stage 14, 4 vCPU, initial 6: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:43 UTC · B02.6 / OVERHEAT_CTRL.** V3 sets 0x70 through the OR helper from 0x9f003510; 0x777 is documented. Alarm configuration only, not a thermal model.
- **2026-12-27 16:43 UTC · Build PASS.** Isolated `v3regs` variant, SHA-256 `37410fe26891d5c75d85f91c11ee1d13fddec9afcbdafd337e2027eb4ac67094`.
- **2026-12-27 16:43 UTC · QTest PASS.** Stage 15, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:43 UTC · V3 trace.** Stage 15, 4 vCPU, initial 6: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:44 UTC · B02.7 / eMMC.** U-Boot table at 0x9f075dd0: CGM_EMMC_2X_CFG at 0x20200090, value 3, mask 7. The AON clock at 0x327d013c is already modelled. Tested with no media attached.
- **2026-12-27 16:44 UTC · Build PASS.** Isolated `v3regs` variant, SHA-256 `e9ec944b0f224e53debb52ba3e498d8ffea64edfd2861919517e59e2e42bdfbe`.
- **2026-12-27 16:44 UTC · V3 trace.** Stage 16, 4 vCPU, initial 6: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:47 UTC · B02.7 / Save.** Saved the 16 registers and the two tools in the worktree, keeping the differences of the Pi board. Build SHA and inactive VM state checked again.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 0, default.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 3, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 5, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 10, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 14, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 15, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stage 16, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · B02.7 / Bench assertion.** The wrapper looks for the DVFS marker even in the separate --ap-apb mode. Checking the outcomes of the dedicated tests directly.
- **2026-12-27 16:48 UTC · B02.7 / Regression.** --ap-apb: PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:48 UTC · B02.7 / Regression.** --i2c0: PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:48 UTC · V3 trace.** Stage 0, 4 vCPU, initial 0: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · Verified V3 transactions: 0
- **2026-12-27 16:48 UTC · V3 trace.** Stage 3, 4 vCPU, initial 6: ...with FAR 0x322a0128 · ...with ELR 0x9f001e44 · Verified V3 transactions: 6
- **2026-12-27 16:48 UTC · V3 trace.** Stage 5, 4 vCPU, initial 6: ...with FAR 0x323c00d8 · ...with ELR 0x9f001e6c · Verified V3 transactions: 8
- **2026-12-27 16:48 UTC · V3 trace.** Stage 10, 4 vCPU, initial 6: ...with FAR 0x322a82cc · ...with ELR 0x9f001ee0 · Verified V3 transactions: 13
- **2026-12-27 16:48 UTC · V3 trace.** Stage 14, 4 vCPU, initial 6: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:48 UTC · V3 trace.** Stage 15, 4 vCPU, initial 6: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:48 UTC · V3 trace.** Stage 16, 4 vCPU, initial 6: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:49 UTC · V3 trace.** Stage 14, 1 vCPU, initial 0: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:49 UTC · V3 trace.** Stage 15, 1 vCPU, initial 0: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:49 UTC · V3 trace.** Stage 16, 1 vCPU, initial 0: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:50 UTC · B02.8 / I2C4.** V3 DT and AP APB: port 4 at 0x70700000, SPI 15, EB 13, RST 12. Test on a separate bus using the existing polling master, compared with I2C0. No ACK added.
- **2026-12-27 16:50 UTC · B02.8 / Preparation.** Separate MMIO, control lines, IRQ and bus for I2C4. Directory i2c4lab on the Pi, v3regs kept for comparison.
- **2026-12-27 16:51 UTC · B02.8 / Build PASS.** i2c4lab SHA-256 `8986a70847758f128ebf2a1906b98ead5d3d42835c3c17c71c159296397be554`.
- **2026-12-27 16:51 UTC · B02.8 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:51 UTC · B02.8 / Trace.** off 4 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['AP APB EB +0x0000: 00000000 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 00008200 (UARTs wired)', 'AP APB EB +0x0000: 00008200 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 02008000 (UARTs wired)', 'AP APB EB +0x0000: 02008000
- **2026-12-27 16:51 UTC · B02.8 / Trace.** on 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['AP APB EB +0x0000: 00000000 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 00008200 (UARTs wired)', 'AP APB EB +0x0000: 00008200 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 02008000 (UARTs wired)', 'AP APB EB +0x0000: 02008000
- **2026-12-27 16:53 UTC · B02.8 / Trace.** off 1 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['enable']
- **2026-12-27 16:53 UTC · B02.8 / Trace.** off 4 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['enable']
- **2026-12-27 16:53 UTC · B02.8 / Trace.** on 1 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00000000', 'I2C4 +0x28 <- 00000068', 'I2C4 +0x2c <- 00000001', 'I2C4 +0x00 <- 00082006', 'disable', 'enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00
- **2026-12-27 16:53 UTC · B02.8 / Trace.** on 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00000000', 'I2C4 +0x28 <- 00000068', 'I2C4 +0x2c <- 00000001', 'I2C4 +0x00 <- 00082006', 'disable', 'enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --pin-trace --dvfs-initial 6: PASS: RC100M_CFG on 0x0 / PASS: V3 DVFS isolated windows: 16
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --ap-apb: PASS: TS0 clock, gate dependency, retained request, invalid accesses, soft and machine reset / PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:53 UTC · B02.8 / QTest.** off --i2c0: PASS: 100 clock bits, SET, CLEAR, replacement, bank isolation, reset, four negative cases / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:53 UTC · B02.8 / Save.** Port 4 verified and saved. Three clock and configuration cycles on 1 and 4 vCPUs. The new access at 0x32070384 is in GPIO bank 7.
- **2026-12-27 16:54 UTC · B02.9 / GPIO.** The request for the GPIO file in drivers/gpio returned HTTP 404. Checking the BSP index and the V3 code, without assuming that an input is low or high.
- **2026-12-27 16:55 UTC · B02.9 / Model.** BSP header include/gpio_reg_v0.h and the gpio_phy table: DATA, DMSK, DIR. Test with outputs only, bit 1 of EB1/RST1, error for inputs without a source.
- **2026-12-27 16:55 UTC · B02.9 / Build PASS.** gpio7lab SHA-256 `cb7946b52f4fa143cd0e6f6b9ec9260dc180ced2d0212250f2933a32be568da7`.
- **2026-12-27 16:56 UTC · B02.9 / Trace.** on 4 vCPU: Invalid read at addr 0x32070284, size 4, region '(null)', reason: rejected Invalid read at addr 0x284, size 4, region '(null)', reason: rejected ...with FAR 0x32070284 ...with ELR 0x9f03572c GPIO7 events: ['GPIO7 R 4 0000', 'GPIO7 W 4 1000', 'GPIO7 R 8 0000', 'GPIO7 W 8 0000', 'GPIO7 R 4 1000', 'GPIO7 W 4 3000', 'GPIO7 R 8 0000', 'GPIO7 W 8 0000']
- **2026-12-27 16:56 UTC · B02.9 / V3 table.** With bank 7 only, V3 sets DMSK 0x3000 and DIR 0, then accesses 0x32070284. At 0x9f075c24 there are 17 digital banks with 16 lines each and stride 0x80. Extending only the three words with known semantics.
- **2026-12-27 16:57 UTC · B02.9 / Build PASS.** gpiolab SHA-256 `bad4711bf5236c8ef7834ae9881ef36d6cc7212fb561a1b09b5a40c4ccb85d11`.
- **2026-12-27 16:57 UTC · B02.9 / Complete trace.** on 4 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:58 UTC · B02.9 / MMIO limit.** At 0x9f029524 V3 executes LDRB W3,[X0,#8], FAR 8. Null base, not a peripheral address. Do not map page zero.
- **2026-12-27 16:58 UTC · B02.9 / QTest interrupted.** on --pin-trace --dvfs-initial 6 : 1
- **2026-12-27 16:58 UTC · B02.9 / QTest fix.** Timeout during the final checks: the stderr pipe, read at the end of the test, was replaced with an anonymous memfd. Same assertions, no change to the guest.
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --pin-trace --dvfs-initial 6: PASS: V3 DVFS isolated windows: 16 / PASS: V3 GPIO 17 banks, gate, mask, isolation, unknown inputs and resets
- **2026-12-27 16:58 UTC · B02.9 / QTest.** off --pin-trace: PASS: RC100M_CFG on 0x0 / PASS: V3 DVFS isolated windows: 16
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --ap-apb: PASS: TS0 clock, gate dependency, retained request, invalid accesses, soft and machine reset / PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:58 UTC · B02.9 / Complete trace.** off 1 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c V3GPIO events: []
- **2026-12-27 16:59 UTC · B02.9 / Complete trace.** off 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c V3GPIO events: []
- **2026-12-27 16:59 UTC · B02.9 / Complete trace.** on 1 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:59 UTC · B02.9 / Complete trace.** on 4 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:59 UTC · B02.9 / Save.** Saved the model of the 17 banks and the tests. The 12 V3 operations on banks 7 and 5 are identical with one and four CPUs.
- **2026-12-27 17:00 UTC · B02.9 / Audit.** Updated the English audit with the register table, sequences, hashes, limits and instructions for repeating the tests. Confirmed the Pi source hashes and the idle state.
- **2026-12-27 17:00 UTC · Delivery.** Updated the resume point to B02.10. git diff --check clean. No push. No managed VM active; repeatable stop on the null base, original boot incomplete.
- **2026-12-27 19:15 UTC · B02.10 / Cause and fix.** Null pointer = missing synthetic eMMC (mmc_init -17). With a card: the v4 SDMA used the block count as the address. Isolated build sdhclab SHA-256 `3f9eb59b674adae591f090525fc971141d62ae2c885f7453e4834cff01251a95`.
- **2026-12-27 19:22 UTC · B02.10 / Hypotheses discarded.** It was not an earlier crash (the stack was the handler's, after the error) nor a missing `boot_device`: V3 sets it to 0x205 itself.
- **2026-12-27 19:22 UTC · B02.10 / DMA QTest.** `check_sdhc.py`: 5 tests passed on sdhclab; gpiolab fails the first, as expected. GPIO, AP APB, I2C and GPIO-off regressions passed.
- **2026-12-27 19:22 UTC · B02.10 / V3 trace.** Absent, blank and GPT on 1 and 4 vCPUs: all passed. With a GPT, V3 writes only the value 4 in the empty `sysdumpdb` header; the GPT and the other sectors are unchanged.
- **2026-12-27 19:22 UTC · B02.10 / Probe fixes.** The console was cut at 320 bytes and hid the eMMC error. The printed QEMU hash was that of the previous binary: it is now the one that runs. The build hashes in the logbook come from the build step and remain valid.
- **2026-12-27 19:22 UTC · B02.10 / Limits.** Patch 0007 not tested with Android or on the portable QEMU tree. No push. Next step B02.11.
- **2026-12-27 21:20 UTC · DOC03 / Confidentiality.** At the owner's request, removed the firmware digests and the Pi paths from the audit. Fix published in `2804b6c`, documentation only; earlier revisions remain in the Git history. Table kept in `Local/evidence/`, excluded from Git.
- **2026-12-27 21:20 UTC · DOC03 / Authorization.** The owner authorized the use of the QEMU tree already present on the Pi for the next builds.
- **2026-12-27 21:26 UTC · B02.11 / Build PASS.** keylab SHA-256 `ecba13e960af9c7914331d224a7985f846cdf7439580c28f9dfbff30756a9cbd`.
- **2026-12-27 21:26 UTC · B02.11 / Trace.** Released: mode 2. 124 or 88 low: 3. 125 low: 17. 124 and 125 low: 3. Same on 1 and 4 vCPUs. Invalid, repeated or out-of-range values rejected at startup.
- **2026-12-27 21:26 UTC · B02.11 / Limits.** Levels chosen by the operator, not measured on the radio. Entering a mode does not mean it has booted. Local changes, no push.
- **2026-12-27 22:23 UTC · DOC04 / Confidentiality.** At the owner's request, removed the digests from the firmware inventory and from `probe_uboot.py`. Published in `ea38fb8`, these two files only; earlier revisions remain in the Git history.
- **2026-12-27 22:23 UTC · DOC04 / Tests on the Pi.** Public script: same result as before (FAR `0x327d00d0`). Local script: mode 2, FAR `0x3208023c`. Seven cases per version with a missing, wrong or incomplete file: it always stops before starting QEMU.
- **2026-12-27 22:35 UTC · B02.12 / First result discarded.** A permissive window of the Android profile at `0x32260000` covered the PWM model: QTest failed and no writes were recorded. Excluded only with `v3pwm=on`.
- **2026-12-27 22:35 UTC · B02.12 / Build PASS.** pwmlab SHA-256 `08496126b94471eaafcfcb75d93b36093e7861f098dacd82f1066ff62ae6c356`.
- **2026-12-27 22:35 UTC · B02.12 / Trace.** 26 MHz clock, PRESCALE 3, 170/255, enabled. 12 runs out of 12 passed; PWM, AP APB and I2C QTests passed.
- **2026-12-27 22:35 UTC · B02.12 / Correction.** Not every unknown access stops: 100 registers before the display, 127 in total, were accepted without a check. The probe now lists them on every run.
- **2026-12-27 22:35 UTC · B02.12 / Limits.** PWM1 is VCOM, not the backlight as written in chat. No voltage or image tested. Local changes, no push.
- **2026-12-27 22:54 UTC · DOC05 / Publication.** At the owner's request, published the B01–B02.12 work. Checked beforehand: no serial number, vbmeta digest, address, login, key or firmware digest in the outgoing text.
- **2026-12-27 22:54 UTC · DOC05 / Public suite.** It had been failing since commit `d974f11` of 26 December: two text checks had not followed the new UART check and the I2C file. Fixed; 64 tests out of 64 passed, two negative controls failed as expected.
- **2026-12-27 22:54 UTC · DOC05 / Other tests.** MCU and vehicle: 7 passed, 5 skipped because they need the private MCU firmware. Full lab suite not run again.
- **2026-12-27 22:54 UTC · DOC05 / Compilation.** The repository variant passes the compiler check with the Windows build options; it was not linked or started.
- **2026-12-27 22:54 UTC · DOC05 / Pi.** No longer reachable on the network during publication; cause unknown. No test was running at that moment.
- **2026-12-28 09:04 UTC · DOC06 / Translation.** At the owner's request, translated this logbook from Italian to English. Source: `0cdaf83`, 364 lines, same order. Numbers, dates, commits, hashes, addresses, commands, links and recorded traces compared line by line with the Italian text: no differences. Local change, not published.
- **2026-12-28 09:04 UTC · DOC06 / Pi.** Reachable again on the network; no managed VM active.

### 2026-12-28 09:06 UTC · B04 · ChatGPT · original boot chain, plan point 1

- **09:06 UTC · 01 / Decision of the owner.** Go on without asking for confirmation until the end of the first point of the plan. Work moved to the PC, where a build takes seconds; the Pi is used for the final check. The seven points of the plan: 1 boot chain, 2 memory and partitions, 3 recovery and backup, 4 MCU, 5 original peripherals, 6 power states, 7 comparison of RoCo and carOS.
- **10:01 UTC · 02 / Method.** Instead of one register at a time, run the original images in their real order. A survey device (`scout=on`) logs unknown accesses and lets them pass; what it shows is never evidence. First kernel console reached this way.
- **10:09 UTC · 03 / Models.** Cryptographic engine, secure fuses, secure AON registers, timers, CPU power domains, D-PHY PLL, RPMB image. Sources and limits in the audit. The original SML starts CPUs 1-7 through the PMU.
- **10:13 UTC · 04 / Chain without the survey device — PASS.** SML, TrustOS, U-Boot and kernel on 1 and 8 CPUs. TrustOS accepts 14 partitions in the `locked` state.
- **10:19 UTC · 05 / Device tree.** Equal to the one captured on the radio, except the serial number and, until step 10, the PMIC model.
- **10:28 UTC · 06 / Wrong assumptions corrected.** TrustOS is at `0x94040000`, not `0x94100000`. Bit 0 of `0x32880010` is the firewall gate, not the engine clock. The GPIO model refused harmless writes. SPL runs at `0x5700`, not at `0xd000 + n`.
- **10:32 UTC · 07 / SPL loads and verifies the images — PASS.** It hung on the first long read: its DMA status was lost at a buffer boundary. First fix, a simulated bus delay, discarded: a pause of the host brought the fault back. Second fix, wait for the status enable (patch 0010): stable.
- **10:48 UTC · 08 / SPL from its own entry — PASS.** Only the DRAM training function is replaced, in the RAM copy. RC100M calibration ends when it is started; UART1 and the CPU timestamp gate are open when SPL starts, because nobody opens them.
- **10:50 UTC · 09 / Simplification.** `chain=on` now switches on all the blocks it needs; about twenty laboratory options are no longer necessary.
- **10:50 UTC · 10 / Device tree.** Only `serial-number` differs. PMIC model `0x2730` added, as in the radio's boot arguments.
- **11:00 UTC · 11 / Controls, first attempt discarded.** The altered disk had been overwritten by the standard one before the start: the false PASS was noticed because an altered TrustOS booted. Repeated with separate files: SPL and TrustOS refuse what they must refuse.
- **11:20 UTC · 12 / Device checks.** 23 QTests, with standard vectors and Python as the reference. They found two defects in saved states: a wrong section name in the DSI model and a repeated name in QEMU's own RPMB code. A running chain moves to a second process and goes on.
- **11:35 UTC · 13 / Comparison with the radio.** Its `uboot_log` partition holds the text of real starts: 143 of 158 lines are identical. It revealed that U-Boot's uptime counter always read 0; fixed.
- **11:40 UTC · 14 / Final tests — PASS.** Official Windows build SHA-256 `6942cf60df1d242896a46be2e5d1bc4d7a0de1bd76ffdd1c856560c96946acb6`. `boot_chain.py verify` 10 of 10; `check_boot_chain.py` 23 of 23; `k706qemu.py test` passed; public suite 68 of 68; MCU 7 passed, 5 skipped.
- **11:40 UTC · 15 / Pi 4 — PASS.** Build from the authorized tree, then the previous sources were put back; SHA-256 `8c1768e04c6fa8cacc210335ebadd27e9d201756d13fed79af0187cc5a491107`. Same console text as on the PC; kernel after 41 s with 1 and 8 CPUs; 23 of 23 device checks. `verify` not run there: the small image has no backup copies.
- **11:46 UTC · 16 / Limits.** Not a native boot: no mask ROM, no DRAM training, laboratory keys, 495 registers that only keep their value. The Android launchers of the Pi still use their previous binaries.
- **12:20 UTC · 17 / Regressions — PASS.** STOCK profile on the PC with this build: original kernel up to the `boot` action of init in 170 s, no blocker (the launcher was not awaited). On the Pi all the earlier register checks (`check_aon_gates.py`, eight option sets) and `check_sdhc.py` pass with the single new binary. One expectation changed: writing back an input bit of a GPIO bank is ignored, not refused. The twenty or so older laboratory builds on the Pi, about 2.3 GB, are therefore no longer needed for tests; nothing was deleted.
- **12:20 UTC · 18 / Pi launcher.** `./boot-chain` in the bench folder shows the original boot text in the terminal; tested.
- **12:20 UTC · 19 / State.** Local commits, nothing published. No managed VM active on the Pi. Next: plan point 2, then CoreSight `0x3c002000` and the PMIC ADC and fuel gauge.
