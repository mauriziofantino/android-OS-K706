# Test strategy and scenarios · W-15

Each pass requires an execution receipt; a document or matching DTS string is not a pass. All SIL runs must specify profile, software/commit, kernel, MCU, hardware vs model, test result, limitations and a log. Current profiles have no physical device. Retain negative tests; an expected unsupported access is a successful boundary test, not an operational peripheral.

## Suites

- T-ARCHIVE: compare phase baseline, checksums and GPT readback; cross-check the inherited listing. T-EXTRACT: full LP and OTA execution with hashes, defined-block masks, ext4 inventory, prior analysis and catalog checks.
- T-ARM: no disk or NIC, TCG only, require Linux identity, init, binderfs and real protocol-8 ioctl. T-DISK: check both GPTs through the overlay, create a snapshot inside a disposable generation, rebuild the overlay and compare original seed.
- T-MCU: tests against unmodified payload with explicit strict, alias and simulated-peripheral profiles. T-JAVA: pure Java host codec and D8, verify fixture wire bytes; not interpreted as Android launch. T-REG: grouped tests in `Tests/run.py` including actual loopback HTTP requests. Negative tests expect the specific failure, not uncontrolled success.
- Future T-VIRT (guest devices and debugger), T-ANDROID (framework boot and APIs), T-BUS (real firmware UART, interrupts and peripherals), T-END (integrated test), T-PI (optional ARM host), T-PROD (offline BSP and future qualified hardware), T-GFX (composition and rotation), T-AUDIO (PCM and routes), T-REVIEW (independent recovery and readiness). No automatic hardware launch or test permission.

|Case|Scenario|Status|Receipt / next suite|Scope of measurement|
|---|---|---|---|---|
|S-01|Cold boot|PARTIAL|T-ARM: PID 1 and Binder only|Android ready, GPU and audio readiness; boot timeline|
|S-02|Warm boot|NOT TESTED|T-VIRT|Reboot VM, preserve intended state, detect stale service|
|S-03|MCU reset|VERIFIED|OriginalTests.test_repeated_reset|Recreated CPU and deterministic alias checkpoint only|
|S-04|MCU initialization|PARTIAL|OriginalTests.test_ram_initialization|Memory matches, UART and periodic service required|
|S-05|Android–MCU handshake|NOT TESTED|T-END|Peer frames in both directions and readiness transition|
|S-06|Heartbeat|BLOCKED|T-BUS|Characterize behavior first, then delayed and lost samples|
|S-07|UART communication|PARTIAL|ProtocolTests; T-JAVA|Memory bytes only, measure emulated IRQ and TX latency separately|
|S-08|ACC activation|VERIFIED|ApiTests.test_loopback|Model-only on and boot TX|
|S-09|ACC removal|VERIFIED|ModelTests.test_power_cycles|Model-only standby and sleep TX|
|S-10|Standby|PARTIAL|ModelTests.test_power_cycles|Simulated state, not real power consumption|
|S-11|Resume|PARTIAL|ModelTests.test_power_cycles|Observe real resume and retained state later|
|S-12|Radio initialization|PARTIAL|ModelTests.test_radio|Fixture prerequisite, require real patch and bus state|
|S-13|FM and AM tuning|PARTIAL|ModelTests.test_radio|Raster and state only, RF and RDS outstanding|
|S-14|Audio routing|PARTIAL|ModelTests.test_audio|Fixture only, real PCM and focus measurement required|
|S-15|Volume|VERIFIED|ApiTests.test_loopback; T-JAVA|Static factory frame and fixture effect only|
|S-16|Mute|VERIFIED|ModelTests.test_steering_and_mute|Model signal; test actual amplifier mute independently|
|S-17|Equalization|PARTIAL|ModelTests.test_audio|Modeled 3-band input only|
|S-18|Steering wheel input|VERIFIED|ModelTests.test_steering_and_mute|Synthetic plus and mute controls only|
|S-19|Reverse activation|PARTIAL|ModelTests.test_reverse_request|Request only; no video frame|
|S-20|Reverse deactivation|PARTIAL|ModelTests.test_reverse_request|Request only; restore real foreground and audio later|
|S-21|GNSS sample availability|NOT TESTED|T-END|Location, invalid fixes, resume and timebase|
|S-22|Bluetooth initialization|NOT TESTED|T-END|HCI vs GOC and HFP/A2DP operation|
|S-23|Wi-Fi initialization|NOT TESTED|T-END|Discovery, data and suspend|
|S-24|USB detection|NOT TESTED|T-END|Virtual hot-plug then board-specific role tests|
|S-25|MCU communication timeout|PARTIAL|ProtocolTests.test_timeout|Expired parser buffer, not the service heartbeat|
|S-26|Corrupt frame|VERIFIED|ProtocolTests.test_corrupt_then_good|XOR, trailer and length rejection followed by valid frame|
|S-27|Unexpected MCU reset|NOT TESTED|T-END|Reset during exchange; no stale acknowledgement|
|S-28|Android service termination|NOT TESTED|T-END|Rebind and restore state without repeating stale commands|
|S-29|Low-memory condition|NOT TESTED|T-END|Guest-only pressure, retain safe behavior, do not stress host|
|S-30|Repeated power transitions|VERIFIED|ModelTests.test_power_cycles|100 simulated cycles; no HIL inference|
|S-31|Missing I2C slave|PARTIAL|OriginalTests.test_passive_replay|Prior passive trace and high ninth bit; test register state later|
|S-32|Invalid bus transaction|VERIFIED|ModelTests.test_bus_unknown|Unsupported request is logged and rejected without a success response|

Measure cold and warm boot and resume with guest monotonic milestones, host wall time separately. Record p50/p95/p99 frame/response latency, dropped frames, audio underruns, capture-to-output delay, first valid rear frame, RSS and CPU sampling, crashes, watchdog events and reconnect time. For longer tests tag each run with model revision, clock, load, random seed and duration; publish a result only after raw evidence is available. Budget targets require production data; no performance limits inferred from TCG. Replay the same cases against later targets with an explicit capability filter; never silently turn unknown capability into success.
