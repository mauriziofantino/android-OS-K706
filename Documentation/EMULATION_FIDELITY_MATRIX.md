# Fidelity and local API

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
|STOCK kernel (original 4.14.133 binary)|VERIFIED to STOCK S2|Unmodified Image and ramdisk to original first-stage init; printk ring through kallsyms; `-icount` determinism|UMS512 devices, clocks, PMIC, storage, UART, display, secure world|
|EL3 monitor (authored VSM)|IMPLEMENTED|PSCI 1.0 subset over SMC, SMP `CPU_ON`, every SMC logged; SiP, OEM and Trusted OS calls answered `SMC_UNK`|Original UNISOC `sml`, Trusty, DVFS, efuse or any vendor service result|
|STOCK device tree (derived)|IMPLEMENTED|QEMU `virt` tree dumped in the executed mode, plus original-style `/psci` (`smc`) and `/chosen`; every edit recorded in the receipt|Original UMS512 tree; nodes for the modeled K706 machine come later (W-26)|
|STOCK storage and SPRD UART|TODO|No executed model yet; blocker recorded|SDHC r11p1, eMMC, SPRD UART registers, FIFO and IRQ (W-27, W-28)|
|k706 machine, SPRD UART, SDHC r11p1 (QEMU sources)|IMPLEMENTED, not built|Written against the original 4.14 drivers and QEMU 11.1.4 APIs|Compilation, register-level behaviour under the original kernel, timing|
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
