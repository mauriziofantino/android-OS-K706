# Execution receipts · first session

Implementation revision `d3613e3c6873c867f299fa7ffb7ef4699668a41e`. Test runner CPython 3.11.9, Windows x86-64. Private log: Local/Session.zip. Source hashes are captured per test suite or action. Early and failed runs are retained; latest T-REG digests were rechecked against the implementation commit. Reported times are not on-board benchmarks.

|Test|Target / hardware / software|Outcome and evidence|Limits|
|---|---|---|---|
|T-ARCHIVE|Offline Windows; no guest, MCU or physical device|47 images, 5,368 sums with one relocated OTA, 46 partitions and all 10,710 pre-existing files rechecked. Prior 13,639 matching addresses. `discovery` and `prior` records.|Not a restore or firmware-authenticity attestation.|
|T-EXTRACT|Offline LP10, ext4, cpios, Brotli transfer v4; no guest|Five installed partitions; eight reconstructed OTA payloads; 1,059,205 defined 2026 blocks identical. `Firmware.zip` report and `Inventory.zip` catalog.|No live Android ABI validation.|
|T-DISK|QEMU image tool, synthetic GPT; no guest or MCU|Passed mirror readback and reset; base 524,288 bytes, virtual size 244,252,672 sectors. `storage/1797293026419066800.json`.|No partition data, crypto, RPMB or mounted filesystem.|
|T-JAVA|Host JVM 25.0.4.1, D8 8.10.9-dev, memory transport, no guest|Two matching 4,736-byte DEX builds, five fixture lines each. `android/1797293348648559400/result.json` and `android/1797293622973816700/result.json`.|No Soong or ART execution.|
|T-MCU|Unicorn 2.1.4 Cortex-M0 candidate, original release, no OS|4,519-step RAM check; deterministic 4,960-visit alias trap; passive wire and ADC stop. `mcu/20261215T001501Z-18680-adc/trace.json`.|Profiles are progressively hypothetical. No successful UART reply.|
|T-REG|Host component and archived evidence tests, emulated QF and behavioral models; no guest|25 tests, 0 failures, 0 errors, 0 skipped. `test/1797294101382763000/tests.log`.|No integrated Android or HIL. Browser UI not rendered; Node syntax checked and API exercised over loopback.|

## T-ARM · actual boots

Windows TCG x86-64 → AArch64 QEMU virt GICv3, 2 emulated cores, 1024 MiB. Virtual PL011 and initramfs only, no MCU, network or disk. Linux 6.12.38-android16-5. Custom PID 1 via self-generated AArch64 ELF. Same Image and initramfs hashes in both runs. Reached the actual Binder driver, not a string-only boot check.

- `arm64/20261214T235408Z-33324/console.log`: exit 0, host wall time 10.297 s. `guest.config` and `result.json` saved alongside.
- `arm64/20261215T001141Z-26336/console.log`: exit 0, host wall time 10.188 s. `guest.config` and `result.json` saved alongside.

```text
Run /init as init process
K706:INIT-AARCH64
K706:BINDERFS-MOUNTED
K706:BINDER-PROTOCOL-8
K706:success
reboot: Power down
```

## Artifact hashes

Hashes below are SHA-256 of private outputs, not redistribution grants. The log archive is append-only during the session and excluded from self-hashing.

```text
Firmware.zip 12860086802 eb56ef0780033c40badf58f93e2503d0024dde54c1f59a9e6f13450965172622
Inventory.zip 394216 2802e007b9cacde11fb336974cf99e86042a72add77aca4d98f4511b39fb52cc
Image 39959040 77bf0848e2a8d6bf76fadafd8386c608f63f87681adb2c63af41906fa73d7304
geometry.qcow2 524288 8c88b8f80c871e8ec11049bb6a6074b8ae8210843896414ab345b56bd2b131c8
work.qcow2 198656 72acf642878eb82ff6419fde3447641ba80ceaef72176a6b9164565804be452e
qemu/qemu-system-aarch64.exe 31627160 399ac9b06da6f18c88759b8bd7cb92e25af2f10f65cea6be2e9856f361726de4
qemu/qemu-img.exe 1917336 ffcf67d362d9c740b0b72847240ac2d724d58a21053b5c850ee906bce85e5cd9
Generated guest initramfs bdf424c9b0c5428bd2c9fd6310d5ab84780f4f3238c2771745ecb2e73d4a4123
Generated Android DEX e4197052b8aa8ff2671d0ef48a7abacb0874b4704187afe1b875d970194cf4f8
```

## Faults and retries

First generic emulator attempt could not resolve SDK runtime dependencies. With its library search path set only for the child, the SDK still selected the Android frontend. Staged the standalone, hash-checked QEMU instead. Firmware inventory parser and storage trial failures are recorded in the command ledger. T-REG initially required the correct Python ABI and had an HTTP test scope error; see `test/1797293470899652600/results.json`. The successful rerun below used the installed CPython 3.11.9. No change to Windows policy or any source archive.

## Last test-run output

```text
test_loopback (__main__.ApiTests.test_loopback) ... ok
test_catalog (__main__.ImageTests.test_catalog) ... ok
test_defined_blocks (__main__.ImageTests.test_defined_blocks) ... ok
test_gpt (__main__.ImageTests.test_gpt) ... ok
test_lp (__main__.ImageTests.test_lp) ... ok
test_ota_semantics (__main__.ImageTests.test_ota_semantics) ... ok
test_panel_contract (__main__.ImageTests.test_panel_contract) ... ok
test_audio (__main__.ModelTests.test_audio) ... ok
test_bus_unknown (__main__.ModelTests.test_bus_unknown) ... ok
test_fault_model (__main__.ModelTests.test_fault_model) ... ok
test_power_cycles (__main__.ModelTests.test_power_cycles) ... ok
test_radio (__main__.ModelTests.test_radio) ... ok
test_reverse_request (__main__.ModelTests.test_reverse_request) ... ok
test_steering_and_mute (__main__.ModelTests.test_steering_and_mute) ... ok
test_application_base (__main__.OriginalTests.test_application_base) ... ok
test_passive_replay (__main__.OriginalTests.test_passive_replay) ... ok
test_ram_initialization (__main__.OriginalTests.test_ram_initialization) ... ok
test_repeated_reset (__main__.OriginalTests.test_repeated_reset) ... ok
test_unmapped_alias (__main__.OriginalTests.test_unmapped_alias) ... ok
test_corrupt_then_good (__main__.ProtocolTests.test_corrupt_then_good) ... ok
test_every_split (__main__.ProtocolTests.test_every_split) ... ok
test_opaque_rx_and_prefix (__main__.ProtocolTests.test_opaque_rx_and_prefix) ... ok
test_timeout (__main__.ProtocolTests.test_timeout) ... ok
test_transport_contract (__main__.ProtocolTests.test_transport_contract) ... ok
test_tx_fixtures (__main__.ProtocolTests.test_tx_fixtures) ... ok

----------------------------------------------------------------------
Ran 25 tests in 3.829s

OK
```
