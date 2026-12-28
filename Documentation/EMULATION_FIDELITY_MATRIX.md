# Fidelity and local API

## Pi 4: limits of hardware validation

The Pi is a regression bench, not a release target. Earlier rows below describe
separate experiments, not a single machine with all capabilities enabled.
Neither RoCoUART2 nor C140g2 is an unmodified hardware reference.

| Area | Evidence available on the Pi | Still unverified on the K706 |
|---|---|---|
| Boot | Android profiles: direct kernel, DTB and ramdisk loading; KVM with four CPUs, GICv2 and EL3 off. Separately, the original chain from SPL to the kernel console with TCG, eight CPUs and GICv3 | Mask ROM, DRAM training, real keys; Android started through the original chain |
| Storage | Working QCOW2 layer over a prepared base; bulk eMMC transfers | Real controller timing, tuning, sudden power loss, protected state and device-specific restore |
| Display and input | Emulated scanout at 12 Hz; host V3D or NEON; USB HID or touch bridge | Mali driver, panel timing, actual touch controller and wake path |
| MCU | carOS UART0 connected to V08 firmware in the lab; RoCo UART0 logged only in the observed profile | Physical pin map, timing, supplies, DSP output and reverse video |
| Shutdown | Host QMP state and guest shutdown markers | ACC power sequence, regulator rails, watchdog and brownout behavior |

For each test, record the exact guest and host revisions, DT changes, base and
working disk identities, input stimulus, and expected result from the original
unit. Repeat from the same starting state. Record missing hardware evidence as
**unverified**, not a pass. Keep the first fault even if a retry succeeds.
A controller death, launcher crash, forced restart, manual repair or timeout
extension invalidates the affected clean run. A host-induced timing failure is
not proof of a fault on the real radio. Report assisted and accelerated runs
separately. A slower host is not by itself a more accurate clock model.

**Deployment remains blocked.** No Pi result proves firmware acceptance or
recoverability. See [recovery and stop conditions](RISK_REGISTER.md).

## Evidence by experiment

|Component|Status|What is actually measured|Not represented|
|---|---|---|---|
|ARM64 boot|VERIFIED|GKI, boot serial, private ELF PID1, filesystem mount and Binder ioctl|Framework, CTS, physical clocks or board|
|Common JVM|VERIFIED|Boot, version, volume and mute through FirmwareLink, plus DEX generation|ART, a framework service or Android UI|
|MCU core|VERIFIED|Bounded unpatched application, RAM checks, IRQ16/27, recorded startup and UART|Exact die, bootloader, complete interrupt nesting, ADC analog behavior or timing|
|MCU bus|HYPOTHESIS|Passive GPIO reconstruction and trapped contacts|Electrical levels, I²C identity, ACK, SPI or serial timing|
|Guest ↔ MCU|VERIFIED|Private two-PL011 Linux diagnostic relayed to the original firmware|Android service has not run in the guest|
|MCU ↔ Android framework|NOT TESTED|Linux and JVM each exercised separately|No integration in ART|
|DSP model|IMPLEMENTED|Requested gain, mute, three logical EQ inputs and route|BU32107 registers, real PCM and acoustic behavior|
|Tuner model|IMPLEMENTED|Power prerequisite, band and raster validation|RF, patch state, seek, RDS and audio output|
|ACC/ignition/reverse/keys|IMPLEMENTED|Model transitions, requests and event sequence|Actual wake wiring, safety or frames|
|Storage|VERIFIED|Synthetic reference geometry and QCOW2 checks|No userdata content, secure state or attached guest disk|
|STOCK kernel (original 4.14.133 binary)|VERIFIED to STOCK S6; S7 partial; S8 blocked|Unmodified Image and ramdisk: S0–S2 on `virt`, S3–S6, Zygote, surfaceflinger, camera power domain, DRM display stack and HWC on the `k706` machine; console on the SPRD UART; printk ring through kallsyms; logcat on `/data`; `-icount` determinism (virt)|GPU, audio, modem, secure world, most clock/PMIC drivers; System Server not reached (no GPU for SurfaceFlinger's EGL)|
|Original boot chain (`k706,chain=on`)|VERIFIED to the first kernel console|SPL from its own entry loads and verifies SML, TrustOS and U-Boot; TrustOS verifies 14 partitions; device tree equal to the radio's except the serial number; 143 of 158 U-Boot lines equal to a real start; altered images refused|Mask ROM, DRAM training, real keys and fuses, firewall effect, panel, PMIC ADC and fuel gauge, co-processors, timing; Android on this path|
|EL3 monitor (authored VSM)|IMPLEMENTED|PSCI 1.0 subset over SMC, SMP `CPU_ON`, every SMC logged; SiP, OEM and Trusted OS calls answered `SMC_UNK`|Original UNISOC `sml`, Trusty, DVFS, efuse or any vendor service result|
|STOCK device tree (derived)|IMPLEMENTED|`virt`: QEMU tree + `/psci` + `/chosen`. `k706`: original runtime DT with modelled nodes enabled, fixed 26 MHz clock for UARTs and eMMC, mailbox node removed, 262 nodes disabled; every edit in the receipt|Original clock tree, regulators, pinctrl, power domains|
|SPRD UART (k706)|VERIFIED (console TX and RX)|Original earlycon and `ttyS1` console from boot to userspace; commands typed into the stock shell executed (RX FIFO and IRQ); 1–4 byte accesses; timeout|Bit timing, DMA mode, the value of an ICLR read (driver read-modify-write, returns 0 and is logged, E-S3-UART-ICLR); `ttyS0` guest traffic not yet exercised|
|SDHC r11p1 + eMMC (k706)|VERIFIED to S5|Original `sprd-sdhcr11`: enumeration, GPT, multi-block ADMA2 (128-bit descriptors) with Auto-CMD23, logical partitions mounted|Original eMMC part (QEMU model: CID QEMU!!, HS52 only, no HS200/RPMB), tuning, DLL timing, power/clock gating; erase (also trim and discard, CMD35/36/38) zeroes the range without data writes since patch 0004 (erased value 0 as EXT_CSD ERASED_MEM_CONT of the model and of the original part; before it every block was written, E-A10-FSTRIM); the model declares no TRIM/secure features (SEC_FEATURE_SUPPORT 0x00, original 0x55), EXT_CSD revision 5 (original 8); throughput is a host property: before patch 0005 one host request per 512-byte block (about 1 MB/s on the lab PC, E-A10-IO-BOUND), since then one per multi-block transfer (E-A10-EMMC-READ); no device timing is modelled|
|k706 power GPIO (bench EL3 platform)|VERIFIED|Secure PL061 to QEMU gpio-pwr: pins pulled down; PSCI SYSTEM_OFF/SYSTEM_RESET of the authored monitor reach QEMU as guest-shutdown/guest-reset; no event at reset (E-A10-POWERGPIO-FIX)|The original power path (ATF to the SC2730 PMIC), its timing and power sequencing|
|AON syst/sysfrt counters (k706)|IMPLEMENTED|Counters at the offsets read by `sprd_systimer_init` (1 kHz, 32768 Hz)|Alarm and interrupt registers|
|Global registers `sprd-glb` (k706)|IMPLEMENTED|PMU APB `0x327e0000` and MM AHB `0x62200000`: 32-bit storage, SET/CLR aliases, MM power-domain state follows force-shutdown; original camera power driver powers the domain on and off|Other power domains, clock gates, resets, QoS effects; first access to every unmodelled register is logged, never answered with an invented status|
|Console tap (k706 `ttyS1`)|VERIFIED|Byte-exact recording of the console; optional commands typed after a trigger text, as on a debug UART; logcat and getprop captured|Interactive use beyond the listed commands; it changes no image and adds no service|
|DPU r4p0 + DPU MMU (k706)|IMPLEMENTED; bind VERIFIED; enable VERIFIED|Original DRM driver binds and initialises it; RUN/STOP/REG_UPDATE with DONE/UPDATE_DONE/VSYNC interrupts, frame period from the programmed timing and the panel pixel clock, 8-byte accesses split into 32-bit ones (E-S3-DPU-STP), boot-loader handoff `boot-running` (E-S3-DPU-HANDOFF), scan-out of ARGB8888/RGB565/solid layers through the MMU page table to a QEMU console (`screendump`, also periodic)|No frame drawn yet (S11): the first committed layer is XFBC (AFBC) and is reported as not drawn (E-S3-AFBC-FBTARGET); YUV/XFBC decoding, rotation, scaler, write-back, enhancement read-back, version register, underflow and the AP AHB reset line|
|GSP r8p0 (k706)|NOT SUPPORTED (logged)|Registers as storage in the DPU window; GSP device binds as a DRM component|No 2D engine: a run request is logged and never completes|
|DSI host r3p1 + D-PHY (k706)|IMPLEMENTED (storage)|Registers stored and logged, two interrupt lines; enough for the original driver to bind, because the first enable assumes a boot-loader-initialised link|Packet engine, PHY PLL test interface, panel side (needed for a display power cycle)|
|AON PWM, backlight, VCOM (k706)|IMPLEMENTED (storage)|`sprd-glb` storage; original PWM, backlight and QF VCOM drivers probe and program duty cycles|No waveform, brightness or VCOM effect|
|GPU Mali-G52 (k706)|NOT SUPPORTED|Nothing: no kbase device; in STOCK_MALI the original EGL driver fails (E-S3-SF-MALI)|Any GPU behaviour; the production Mali path belongs to the modern UMS512 kernel|
|Graphics profile STOCK_SWIFTSHADER (k706)|IMPLEMENTED (Strategy C, labelled)|64-bit SwiftShader 4.1.0.5 EGL/GLES 3.0 in a disposable vendor copy selected with `ro.hardware.egl`; original gralloc, HWC, DRM, SurfaceFlinger and kernel unchanged; isolated tests 7/0/1 (E-S3-GFXTEST-SWS); SurfaceFlinger and system_server run (E-S3-SF-SWS); STOCK_MALI negative control 3/1/4 (E-S3-GFXTEST-MALI)|No presentation: SurfaceFlinger's client target is allocated AFBC by the original gralloc and SwiftShader writes it linearly (E-S3-AFBC-FBTARGET, decision W-37); Mali-G52 performance, GPU composition timing, 32-bit GL (alias to Mali), `EGL_ANDROID_native_fence_sync`, GLES 3.1/3.2 (property still says 3.2)|
|A10_EMU adaptations (k706, not STOCK)|IMPLEMENTED|Separate layer above STOCK_SWIFTSHADER or a STOCK state: `gralloc-linear` (GPU capability 0x188d in both original gralloc copies) gives a linear client target that the original HWC commits without fbc and the DPU model shows (E-A10-PRESENT); `quiet-services` keeps six vendor services with unmodelled hardware out of `class_start` and, with `oneshot`, stopped after a `class_restart` revives them (E-A10-LAYER, E-A10-LAYER2, E-A10-BOOT2)|AFBC on the GPU-to-DPU path; keymaster/Trusty storage, TEE supplicant, vibrator HAL and modem notifier; `class_restart` still starts the disabled services (E-A10-CLASSRESTART)|
|Synthetic userdata (k706)|VERIFIED|Deterministic empty ext4 mounted as `/data` by the original fs_mgr; blank negative control|Device user data (never acquired), f2fs, encryption|
|MCU raw relay (k706 `ttyS0`)|VERIFIED standalone|Original QF05 firmware frames over loopback; reply `02 10 02` to `wake`|Guest McuManagerService traffic (S10), time synchronisation between QEMU and Unicorn|
|Virtual eMMC image|VERIFIED|Original GPT and 45 partition working copies byte-identical; userdata synthetic|RPMB, device-unique secure state, electrical/flash timing|
|CAN, speed, thermal, GNSS, Wi-Fi, BT, USB, camera, mic|TODO|No model acceptance|No success responses generated|
|Production connector|NOT SUPPORTED|Intentionally absent|No access to a physical unit|

## Local API v1

Server binds IPv4 loopback only, exact `127.0.0.1` host and same origin. No static file browser or shell. Single interactive session, no persistence; stop with Ctrl+C. `GET /` serves the local panel. `GET /v1/state` returns profile, power, inputs, camera request, DSP/tuner model state, next fault, last 48 events, last CPU reset and archived evidence. `POST /v1/action` takes JSON `{"op":"acc","value":true}`; returns an updated state or 422 for unsupported/invalid, 503 for missing emulator inputs. Maximum 1024 bytes. All operations are simulation, isolated emulator or read-only history. Do not expose the port outside localhost. No automatic restart or remote control.

|Operation|Value and behavior|
|---|---|
|`mode`|`behavioral`, `firmware` or `replay`; starts a new isolated mode session. Physical is unavailable.|
|`acc`|Behavioral only: boolean drives model power and sends boot, sleep or wake through the memory decoder.|
|`ignition`, `illumination`, `reverse`|boolean fixture inputs; reverse reports a request only|
|`volume`, `mute`|Integer 0–40 or boolean. In the simulator, affect model state when powered. In firmware mode, submit an evidenced request and inspect UART output; do not assume a physical gain or mute change.|
|`key`|plus, minus, mute; translates to model command|
|`eq`, `route`|three integers −12 to 12, or media/radio/navigation/phone; no UART frames invented|
|`radio_init`, `FM`, `AM`|true, FM 87500–108000 kHz in 100 kHz steps or AM 531–1602 in 9 kHz steps; illustrative region only|
|`fault`|none, corrupt or truncate next TX; decoder errors observable; not a bus acknowledgement|
|`boot_complete`, `sleep`, `wake`|Firmware only. Each submits one bounded request; actual replies are shown separately from the fixture.|
|`adc`|Firmware only. Supply `{"samples":[60,224,224,224,224,224,224],"factor":31}` to reset with 7 synthetic 8-bit samples and one 7-bit calibration fixture.|
|`step`|Firmware only: advance 32000, 160000 or 330000 code visits. This is a paused experiment, not real-time telemetry.|
|`next`|Replay only, advance the frame cursor. CPU registers are the final captured snapshot. All transmit operations are rejected.|
|`mcu_reset`|Legacy isolated negative controls, strict or alias, available via API only in the behavioral profile.|
|`evidence`|refresh recorded boot, test and passive trace evidence, not a live kernel stream|
|`reset`|Reset the current model, create a fresh emulated CPU or rewind the replay. Never resets hardware.|

For the source-only profile choose the behavioral simulator. Firmware mode requires local authorized inputs and engine dependencies. Replay requires a successful private guest-bridge receipt. No generic hardware endpoint exists. Live Android display, touch, logcat, snapshots and resource telemetry remain separate integration tasks.
