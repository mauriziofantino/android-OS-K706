# QF automotive transport v0.1

## Static evidence, not a live capture

E-DEX (`link/5064` in the private session) is from the QF framework privileged APK (`com.qf.framework`). `McuManagerService.<clinit>` initializes `/dev/ttyS0`. `initSerialPort` selects other paths for other `QFApi.getCustomPlatform()` values: 6125 → HS3; a333 → AS6; 8581, 9863, 7861 and 7865/7870 prefixes → S2; 786212yk → SPRD0. Prior documentation gives 7862 as the default. At bytecode location `0x05d724` the constant `0x0001c200` is passed to `QFSerialUtils.openSerialPort`. 115200 baud is supported independently by MCU startup. Serial0 enabled in runtime DT, serial1 used for console. The default port and baud are strongly supported, but not a live port selection measurement.

**Native distinction.** `McuSerialPort` references `mcuserialport` and the 32/64-bit library is present. The observed service path instead calls **android.qf.os.QFSerialUtils**. The ARM64 Android runtime includes that class string and an `open` JNI entry with the right descriptor at function `0x1b4cfc`. Calls in the function include tcgetattr, cfmakeraw, cfsetispeed, cfsetospeed and tcsetattr. Prior attribution to the standalone library alone is not established for the active path. Raw 8-bit/no parity is consistent with this code; stop and flow flags can be inherited. Treat 8N1 as a strong profile hypothesis, not a physical measurement.

## Wire grammar

|Field|Android → MCU|MCU → Android|
|---|---|---|
|Three-byte synchronization|`FF FD FE`|`FF FE FD`|
|Length|One byte, TYPE, CID and payload byte count|Same reading in Android receiver|
|Body|TYPE, CID, payload, minimum two bytes|Opaque except for validated semantic handlers|
|Check and end|XOR8 over body only, then `FF`|Android verifies same XOR and trailer|

For payload length \(p\), \(L=p+2\), total bytes \(L+6\). No escape scheme inferred, so do not split at interior `FF`. Reference: `CarsysoMCUBaseCmdFactory.toMCUCommand` (DEX offset `0x05f5e0`), `CarsysoMCUProtocolImpl.transformTerminalData` (`0x05f698`), `sendDataToMCU`, `McuManagerService.readMcuMessageInBuf` (`0x05ba24`), `isValidCheckSum` (`0x05b2dc`). Machine-readable fixtures are calculated from factory logic, not captures. Maximum length 127 is a **bench bound**, not a claim about the silicon. Decoder logs invalid lengths, noise, checksum or terminator errors; preserves a split header and explicitly expires partial input. Never open a hardware port from this library.

|Observed Android operation|Body hex|Evidence / limits|
|---|---|---|
|Boot complete|`01 10 00`|`CarsysoSystemFactory.armBootComplete`|
|Enter sleep|`01 10 01`|`armGotoSleep`, not an assertion of actual standby|
|Wake|`01 10 02`|`armGotoWakeupFromSleep`|
|Volume|`01 83 vv`|`requestSetVolume`, one octet; the UI's range is a simulator choice|
|Mute|`01 82 mm 00`|`requestSystemMute` stores the boolean, increments an internal count but does not insert that count into the new two-byte buffer in this path|
|ACK candidate|`02 xx`|`sendAckSuccess` uses its argument, with exclusions `B0 B1 C1 29`. Other filters exist. Do not auto-ACK.|

Earlier evidence labels TYPE 0 control, 1 request, 2 ACK. The static service API contains separate resend and readiness logic, e.g. `UartSerialGurantee`. No global sequence number, universal retry count, capture interval, full error map, heartbeat schema, response latency, real ACK rules or wake timing claimed. Only the factory subset above is emitted by the simulator. New hardware captures would require separate explicit permission. No update path or new commands implemented.

## Interface limits

`Automotive/qf.py` provides the streaming reference, monitor and byte FIFO; `QfChannel` provides the common service-side Java boundary. Unknown RX remains opaque. Keep framing separate from state, deadline policy and serial backend. Command success in a memory fixture is not a customer action, a real acknowledgement, a power state or proof of synchronized Android and MCU operation.
