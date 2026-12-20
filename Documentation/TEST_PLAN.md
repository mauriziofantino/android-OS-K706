# Test strategy and scenarios · W-15

Each pass requires an execution receipt; a document or matching DTS string is not a pass. All SIL runs must specify profile, software/commit, kernel, MCU, hardware vs model, test result, limitations and a log. Current profiles have no physical device. Retain negative tests; an expected unsupported access is a successful boundary test, not an operational peripheral.

## Suites

- T-ARCHIVE: compare phase baseline, checksums and GPT readback; cross-check the inherited listing. T-EXTRACT: full LP and OTA execution with hashes, defined-block masks, ext4 inventory, prior analysis and catalog checks.
- T-ARM: no disk or NIC, TCG only, require Linux identity, init, binderfs and real protocol-8 ioctl. T-DISK: check both GPTs through the overlay, create a snapshot inside a disposable generation, rebuild the overlay and compare original seed.
- T-MCU: tests against unmodified payload with explicit strict, alias and simulated-peripheral profiles. T-JAVA: pure Java host codec and D8, verify fixture wire bytes; not interpreted as Android launch. T-REG: grouped tests in `Tests/run.py` including actual loopback HTTP requests. Negative tests expect the specific failure, not uncontrolled success.
- T-BUS: interrupt-driven original application, guest TX/RX and silent/corrupt controls. T-BRIDGE: diagnostic ARM64 serial exchange and static board checks. T-JVM-MCU: host Java channel and original firmware. T-UI: Edge browser flows. T-BSP: provider and source audit. T-CF-INPUT: offline artifact checks, not a launch. Future T-VIRT (remaining guest devices), T-ANDROID, T-END, T-PI, T-PROD, T-GFX, T-AUDIO and T-REVIEW need independent evidence.

|Case|Scenario|Status|Receipt / next suite|Scope of measurement|
|---|---|---|---|---|
|S-01|Cold boot|PARTIAL|T-ARM: PID 1 and Binder only|Android ready, GPU and audio readiness; boot timeline|
|S-02|Warm boot|NOT TESTED|T-VIRT|Reboot VM, preserve intended state, detect stale service|
|S-03|MCU reset|VERIFIED|FirmwareTests.test_repeat_reset_full_boot|Fresh emulated CPU, buffers, peripherals and comparable snapshots; no physical reset|
|S-04|MCU initialization|VERIFIED|T-BUS|Original application reaches main loop and interrupt-driven serial under the selected synthetic profile only|
|S-05|Android–MCU handshake|PARTIAL|T-BRIDGE; T-JVM-MCU|Linux diagnostic and JVM peers worked separately, not the Android system service|
|S-06|Heartbeat|PARTIAL|SessionTwoTests.test_ack_controls_recorded|ACK effects on retries demonstrated; no heartbeat classification|
|S-07|UART communication|VERIFIED|T-BUS; T-BRIDGE|Real application handler executed against emulated registers, not physical line timing|
|S-08|ACC activation|VERIFIED|ApiTests.test_loopback|Model-only on and boot TX|
|S-09|ACC removal|VERIFIED|ModelTests.test_power_cycles|Model-only standby and sleep TX|
|S-10|Standby|PARTIAL|ProfileGateTests.test_sleep_wake_wire_receipt|Sleep response only; no electrical power measurement|
|S-11|Resume|PARTIAL|ProfileGateTests.test_sleep_wake_wire_receipt|Wake response only; actual restoration and timing unknown|
|S-12|Radio initialization|PARTIAL|ModelTests.test_radio|Fixture prerequisite, require real patch and bus state|
|S-13|FM and AM tuning|PARTIAL|ModelTests.test_radio|Raster and state only, RF and RDS outstanding|
|S-14|Audio routing|PARTIAL|ModelTests.test_audio|Fixture only, real PCM and focus measurement required|
|S-15|Volume|VERIFIED|T-BRIDGE; T-JVM-MCU|Volume 12 response from original MCU instructions; no acoustic test|
|S-16|Mute|VERIFIED|T-JVM-MCU|Original firmware reply; no amplifier or PCM proof|
|S-17|Equalization|PARTIAL|ModelTests.test_audio|Modeled 3-band input only|
|S-18|Steering wheel input|VERIFIED|ModelTests.test_steering_and_mute|Synthetic plus and mute controls only|
|S-19|Reverse activation|PARTIAL|ModelTests.test_reverse_request|Request only; no video frame|
|S-20|Reverse deactivation|PARTIAL|ModelTests.test_reverse_request|Request only; restore real foreground and audio later|
|S-21|GNSS sample availability|NOT TESTED|T-END|Location, invalid fixes, resume and timebase|
|S-22|Bluetooth initialization|NOT TESTED|T-END|HCI vs GOC and HFP/A2DP operation|
|S-23|Wi-Fi initialization|NOT TESTED|T-END|Discovery, data and suspend|
|S-24|USB detection|NOT TESTED|T-END|Virtual hot-plug then board-specific role tests|
|S-25|MCU communication timeout|PARTIAL|ProtocolTests.test_timeout|Expired parser buffer, not the service heartbeat|
|S-26|Corrupt frame|VERIFIED|ProtocolTests.test_corrupt_then_good; FirmwareTests.test_damaged_boot_no_tx|Corrupted boot fixture consumed without reply during comparison window|
|S-27|Unexpected MCU reset|NOT TESTED|T-END|Reset during exchange; no stale acknowledgement|
|S-28|Android service termination|NOT TESTED|T-END|Rebind and restore state without repeating stale commands|
|S-29|Low-memory condition|NOT TESTED|T-END|Guest-only pressure, retain safe behavior, do not stress host|
|S-30|Repeated power transitions|VERIFIED|ModelTests.test_power_cycles|100 simulated cycles; no HIL inference|
|S-31|Missing I2C slave|PARTIAL|OriginalTests.test_passive_replay|Prior passive trace and high ninth bit; test register state later|
|S-32|Invalid bus transaction|VERIFIED|ModelTests.test_bus_unknown|Unsupported request is logged and rejected without a success response|

Measure cold and warm boot and resume with guest monotonic milestones, host wall time separately. Record p50/p95/p99 frame/response latency, dropped frames, audio underruns, capture-to-output delay, first valid rear frame, RSS and CPU sampling, crashes, watchdog events and reconnect time. For longer tests tag each run with model revision, clock, load, random seed and duration; publish a result only after raw evidence is available. Budget targets require production data; no performance limits inferred from TCG. Replay the same cases against later targets with an explicit capability filter; never silently turn unknown capability into success.

## Source-only profile

`python -B Tests/run.py --public` selects 22 existing tests with no third-party package, VM or archive requirement. This subset covers the streaming codec, model behavior, faults, inaccessible physical mode, parser input checks, a Pi launch template, synthetic kallsyms and printk layouts, DTB round trip, the EL3 monitor contract and the STOCK stage classifier. It is not an additional count on top of the laboratory suite. The default profile still requires original local inputs and archived evidence.

## STOCK checkpoints (milestone MS)

Checkpoint IDs are `STOCK S0`–`STOCK S13` and are distinct from the scenario IDs `S-1`…`S-32` above. Each run records profile, inputs and hashes, QEMU hash, `-icount` flag, stage reached, blocker and failure class: emulator limitation, missing peripheral model, original firmware dependency, Android platform incompatibility, kernel API incompatibility, driver incompatibility, HAL incompatibility, MCU communication failure or unknown.

|Test|Checkpoint|Command / check|Acceptance|
|---|---|---|---|
|T-STOCK-NEG|S0 negative|`Emulation/stock.py --profile no-monitor`|UNDEFINED SMC in `sprd_sip_svc_init` preserved; no SMC served|
|T-STOCK-A|S0–S2|`Emulation/stock.py --profile vsm --icount`|First-stage init started; blocker and class derived only from the guest log|
|T-STOCK-DET|S13 (partial)|`Emulation/stock.py --determinism`|Identical inputs, log and SMC trace in two runs|
|T-STOCK-EMMC|S3–S5|custom QEMU, SDHC r11p1 + eMMC (W-27)|`mmcblk` enumerated by the original driver, GPT read, `metadata` and `super` found, logical partitions mounted|
|T-STOCK-UART|S10|SPRD UART model (W-28)|Original console on `ttyS1`; `ttyS0` traffic relayed to and from the QF05 firmware and recorded|
|T-STOCK-EGL|S8 (graphics)|`swiftshader.py inspect`; receipts of `stock.py --graphics swiftshader`|Static: every SwiftShader import resolved in the original sphal namespace, gralloc1 path present. Run: SurfaceFlinger maps the SwiftShader libraries and the original gralloc, reports SwiftShader as EGL implementation and does not crash; STOCK_MALI kept as negative control|
|T-GFX-LAYER|S8 (graphics)|`profiles.py swiftshader <userdata>`|Independent read-back: only planned clusters written, LP slot 1 untouched, every original vendor entry unchanged except `build.prop`, exactly 4 new entries with pinned hashes and labels, ext4 check clean; refuses an unpinned binary|
|T-GFXTEST|S8 (graphics, in memory)|`/data/k706/gfxtest` from the `ext4-gfxtest` fixture|STOCK_SWIFTSHADER: gralloc CPU round trips (RGBA/RGBX, 720×1280), EGL pbuffer, EGLImage on a gralloc buffer and window surface on a BufferQueue PASS; STOCK_MALI (negative control): gralloc PASS, EGL fails (measured: 3 PASS / 1 FAIL / 4 SKIP, E-S3-GFXTEST-MALI)|
|T-STOCK-PRESENT|S11|`stock.py --display dpu --graphics swiftshader --screendump-at …`|With the boot-loader handoff, SurfaceFlinger composes (flips > 0) and the DPU scan-out of the original HWC commit is not uniformly black; `--display dpu-reset` reproduces the vsync stall (control)|
|T-GFX-AFBC-POLICY|S11 (graphics, static)|`Emulation/graphics/afbc.py` on the original vendor gralloc|Capability words, their IP mapping (bit 1 GPU, bit 2 DPU), the six inlined initialiser copies, the CPU usage mask 0x66 and the absence of loader imports and FBC property readers reproduced from the original binary; predicted RGBA8888 GPU-to-DPU internal format equals the one logged at run time|
|T-STOCK-FBTARGET|S11 (graphics)|receipt of `stock.py --graphics swiftshader --display dpu --userdata ext4-silent`|Diagnosis of the client target: FramebufferSurface usage 0x1a00 registered with an AFBC internal format, HWC reports `fbc Y`, the DPU model reports the XFBC layer as not drawn and the scan-out is black; becomes the positive presentation test once W-37 is decided|
|T-STOCK-BOOT|S8–S9|long `stock.py` runs with periodic `snap` console snapshots|`sys.boot_completed=1` or the exact blocker; first-boot duration; QF processes and binder services listed|
|T-STOCK-MCU|S10|`stock.py --mcu firmware` with the snapshots above|Processes holding `/dev/ttyS0` open, UART tx/rx counters from `/proc/tty/driver`, relay byte counts in both directions; decoded frames only from bytes actually exchanged|
|T-STOCK-WARM|S8–S13|`stock.py … --save-state NAME`, then `stock.py … --from-state NAME`|The state and every layer below it match their recorded SHA-256 (else refused); the warm boot starts from the saved `/data` (no first-boot scan when the source had written `packages.xml`); the receipt records the state; cold and warm boot times compared|
|T-STOCK-INIT|S7–S8 (diagnostic)|console snapshot v5: `/proc/1/syscall`, `/proc/1/stack`, `/proc/1/task/*`, `/proc/1/fd`, `/proc/net/unix`, property waiters, ART SIGQUIT trace of system_server|init's main thread not blocked in `recvfrom` on the property socket and its property thread not blocked in `sendto`; no process waiting in `unix_wait_for_peer` for the property socket|
|T-A10EMU-LAYER|A10_EMU (not STOCK)|`adaptations.py build --adapt all --state NAME` or `--userdata KIND`; `AdaptationLabTests`|Only the planned vendor files change (7 for all, 2 for gralloc-linear alone); one byte per patched immediate; the static decoder gives GPU-to-DPU RGBA8888 = 0x1 on both read-back gralloc copies; the six services are disabled in the read-back .rc files; allocation inside the planned clusters; layer read-only with its SHA-256 in the stamp|
|T-A10EMU-BASELINE|A10_EMU (not STOCK)|`adaptations.py baseline --output … --compare baseline-before.json`|0 differences in the STOCK inputs (Firmware.zip, eMMC base, STOCK layers and states, original kernel/ramdisk, original gralloc and .rc files) after every A10_EMU build or run|
|T-A10EMU-BOOT|S8–S10 in A10_EMU|`stock.py --profile k706 --from-state NAME --adapt all --mcu firmware` with console snapshots v6|Receipt under `a10emu/`, configuration A10_EMU; none of the six services started; init responsive at every snapshot; `sys.boot_completed=1`; QF processes and binder services listed; `ttyS0` opened with tx/rx counters > 0 and the relay logging bytes in both directions|
|T-A10EMU-PRESENT|S11 in A10_EMU|screendumps of the same run and `dumpsys SurfaceFlinger`|HWC output RGBA8888 with fbc N; non-black, changing scan-out frames (boot animation, then the QF launcher after S8)|
|T-A10EMU-W41|W-41 in A10_EMU|dedicated run: `setprop ctl.restart hwservicemanager` about 60 s after the console is available, then every minute for 15 minutes the init.svc state of the six quiet services and hwservicemanager, a setprop probe bounded to 30 s and the init thread states|Each of the six starts at most once after the class_restart and stays stopped; no probe fails; no init deadlock signature; QF binder services and the MCU relay as in a run without the restart|
|T-QEMU-EMMC-ERASE|W-40|`k706qemu.py test` (qtest drives the SDHC r11p1 and the eMMC model)|Five erases (aligned across backing and overlay data, single block, repeated, overlapping, unaligned ends) read back as 0 through the card before and after a QEMU restart, adjacent blocks intact, the window equals the expected image, zero clusters and data only in partial clusters, same result through a further overlay, snapshot revert restores the data; erased value consistent with the model's and the original part's EXT_CSD ERASED_MEM_CONT|
|T-QEMU-EMMC-READ|W-44|`k706qemu.py test-emmc-read --reference OLD` and the read-ahead part of `k706qemu.py test` (qtest drives the SDHC r11p1 and the eMMC model)|22 PIO steps (CMD18 with CMD23 up to 2,100 blocks and open-ended, end and past end of the user area, end of boot 1 and across it, boot 2, reads after CMD24, CMD25 and an erase): every read equals the image, every status and byte equals the unpatched card, a 1 MiB request exists, host requests at least 20 times fewer than blocks read|
|T-QEMU-POWER-GPIO|KI 56|`k706qemu.py test-power` (TCG, minimal EL3 programs, QMP events)|Idle firmware keeps running without `-no-shutdown`; firmware driving pin 0 high gives SHUTDOWN `guest-shutdown` and QEMU exits; pin 1 high gives `guest-reset` (SHUTDOWN with `-no-reboot`, RESET otherwise); no event filtered|
|T-MCU-HOSTSTALL|W-45, KI 59|`McuLinkTests.test_host_stall_pauses_firmware_without_loss`, `test_relay_survives_host_stall` (simulated 120 s stall of the emulation thread)|Every slice ends on its instruction budget; transmitted bytes, instruction counts, registers and SRAM equal an unstalled run; the stall is recorded; the raw relay keeps the link and acknowledges the wake frame. Negative control on the old wall-clock timeout: `host timeout`, then `unsupported`, link lost|
|T-A10EMU-WATCHDOG|W-43 in A10_EMU|`AdaptationLabTests.test_watchdog_scale_patches_two_aot_sites`, `AdaptationToolTests.test_watchdog_timeout_encoding`; in the run `od` on `services.odex` and `/proc/<pid>/maps` of system_server|Exactly two MOVZ #60000 sites in the Watchdog class of the original odex, seven `mWaitMax` stores and five CHECK_INTERVAL loads found; only those 6 bytes change; the guest reads the new words and system_server maps the file; the Watchdog still reports (never disabled)|
|T-A10EMU-SOCKBUF|W-39 C in A10_EMU|`AdaptationLabTests.test_original_init_never_sets_the_send_buffer`, `test_ramdisk_with_sockbuf_unpacks_like_the_kernel`; in the run the shim's kernel-log line, the early-init restore line and `k706-sockbuf probe`; then a property burst (300 setprop bounded to 10 s) and a forced `ctl.restart hwservicemanager`|The original init never sets SO_SNDBUF; the shim reports before/after values and `applied`; init's socket pair queues at least 10,000 messages; the restored default equals the measured kernel default; no setprop probe fails and no deadlock signature after the burst and the class_restart|
|T-QEMU-DEMO|W-46|`k706qemu.py test-demo` (qtest)|Touch-bridge packets (hover silent, press/move/release, right button Back, key codes, flood keeps press and release), console rotation 90 gives 1280x720 with the scan-out in place, every k706 device migrates through the loopback state file with its registers and the bridge queue|
|T-DEMO-SESSION|W-46|`stock.py --demo-snapshot NAME`, then `Scripts/k706-demo.ps1 start/stop/restore/status`|The descriptor's disk state, RAM state and boot files match their SHA-256 (else refused); the session reaches `running` and the SDL window opens at 1280x720; touch reaches Android (`getevent`, `dumpsys input`); time from the command to a usable window recorded; every session writes its own temporary overlay, so the saved state is unchanged|
|T-A10EMU-W47|W-47 in A10_EMU|`AdaptationLabTests.test_permctrl_timeout_patches_one_aot_site`, `test_bootanim_off_is_one_new_vendor_file`, `test_original_bootanimation_honours_the_property`; in the run `od` on `boot-framework.oat`, `getprop debug.sf.nobootanimation`, `init.svc.bootanim`, `system_rescue` counters|Only the MOVZ of `getRemoteRequestMillis()` changes (30000 → scaled), the dex bytecode is the expected one; one new vendor rc; in the guest the word is read back, bootanim exits at once and stays stopped, the rescue counter stays 0, no `Error granting/upgrading runtime permissions` crash|
|T-K706-EL3OFF|W-49|`stock.py --no-el3` (TCG) and `StockToolTests.test_accelerated_k706_argv`, `test_k706_el3_off_contract`|No `-bios`; the original kernel finds PSCI in QEMU, starts every CPU through `CPU_ON`, uses the GIC system registers and reaches second-stage init; with `--accel hvf/kvm` the host CPU and `el3=off` are used|
|T-BUNDLE|W-49|`Scripts/k706_bundle.py export` then `verify`, and a run of `stock.py --from-state` in a separate copy of the repository with the bundle as `Local/`|`qemu-img compare` reports identical images; every bundled file matches the manifest; the portable state is accepted and boots|
|T-BENCH|W-50|`Emulation/bench.py run --state NAME --accel …` on each host, then `bench.py report`|Same inputs on every host (state SHA-256, machine size, script); the run ends on its marker; timings, boot milestones and framework response recorded with the receipt token|
|T-DIFF|all|four configurations (W-29)|Same inputs per configuration; differences classified, never hidden|
