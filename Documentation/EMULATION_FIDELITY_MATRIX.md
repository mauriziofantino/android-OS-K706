# Fidelity and local API

|Component|Status|What is actually measured|Not represented|
|---|---|---|---|
|ARM64 boot|VERIFIED|GKI, boot serial, private ELF PID1, filesystem mount and Binder ioctl|Framework, CTS, physical clocks or board|
|Common JVM|VERIFIED|Five generated frames, decoder fragmentation, faults; DEX generated|ART or a system service|
|MCU core|PARTIAL|Bounded unmodified application, registers, memory, branches and checkpoints|Exact MCU, bootloader, complete NVIC or real cycles|
|MCU bus|HYPOTHESIS|Passive GPIO reconstruction and trapped contacts|Electrical levels, I²C identity, ACK, SPI or serial timing|
|MCU ↔ Android|NOT TESTED|No live peer|Any bidirectional exchange|
|DSP model|IMPLEMENTED|Requested gain, mute, three logical EQ inputs and route|BU32107 registers, real PCM and acoustic behavior|
|Tuner model|IMPLEMENTED|Power prerequisite, band and raster validation|RF, patch state, seek, RDS and audio output|
|ACC/ignition/reverse/keys|IMPLEMENTED|Model transitions, requests and event sequence|Actual wake wiring, safety or frames|
|Storage|VERIFIED|Synthetic reference geometry and QCOW2 checks|No userdata content, secure state or attached guest disk|
|CAN, speed, thermal, GNSS, Wi-Fi, BT, USB, camera, mic|TODO|No model acceptance|No success responses generated|
|Production connector|NOT SUPPORTED|Intentionally absent|No access to a physical unit|

## Local API v1

Server binds IPv4 loopback only, exact `127.0.0.1` host and same origin. No static file browser or shell. Single interactive session, no persistence; stop with Ctrl+C. `GET /` serves the local panel. `GET /v1/state` returns profile, power, inputs, camera request, DSP/tuner model state, next fault, last 48 events, last CPU reset and archived evidence. `POST /v1/action` takes JSON `{"op":"acc","value":true}`; returns an updated state or 422 for unsupported/invalid, 503 for missing emulator inputs. Maximum 1024 bytes. All operations are simulation, isolated emulator or read-only history. Do not expose the port outside localhost. No automatic restart or remote control.

|Operation|Value and behavior|
|---|---|
|`acc`|boolean; a lab rule sends boot/wake or sleep through the real TX encoder and decoder on a memory wire|
|`ignition`, `illumination`, `reverse`|boolean fixture inputs; reverse reports a request only|
|`volume`, `mute`|integer 0–40 or boolean; requires model power; no hardware acknowledgement|
|`key`|plus, minus, mute; translates to model command|
|`eq`, `route`|three integers −12 to 12, or media/radio/navigation/phone; no UART frames invented|
|`radio_init`, `FM`, `AM`|true, FM 87500–108000 kHz in 100 kHz steps or AM 531–1602 in 9 kHz steps; illustrative region only|
|`fault`|none, corrupt or truncate next TX; decoder errors observable; not a bus acknowledgement|
|`mcu_reset`|strict or alias; run the original release application for at most 10,000 code visits and show registers, a bounded SRAM slice and the trap|
|`evidence`|refresh recorded boot, test and passive trace evidence, not a live kernel stream|
|`reset`|discard bench state only, never perform a hardware reset|

To add a provider keep this schema, require an explicit fidelity profile and expose unsupported actions as errors. No generic frame-to-device endpoint. Planned additions: display stream with touch, logcat and kernel timeline, live UART and register stream, authenticated test execution, snapshot manager and resource telemetry. The current bench does not silently represent them as working.
