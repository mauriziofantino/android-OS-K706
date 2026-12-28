# Change log

## 0.3.16-kvm3-1 · 2026-12-28 UTC · experimental/cm3588-kvm-gicv3 (firmware digests kept out of the repository)

- The SHA-256 values of the original firmware files, of their copies changed for the test bench and of the carOS
  package are no longer written in programs, tests or documents, neither whole nor shortened. Digests of QEMU
  builds, public downloads, authored programs, the bundle manifest and saved VM states stay. Earlier commits still
  contain the removed values.
- New `Scripts/known_digests.py`: the programs read the expected digest from the private file
  `Local/firmware-digests.json`. Without a valid entry the check stops with the reason; there is no fallback.
  A CM3588 that takes this version needs that file in its `Local/` folder.
- `Scripts/k706_bundle.py export` adds that file to the private bundle and `verify` reports when it is missing;
  `Scripts/Deploy-CM3588.ps1` expects it (20 files).
- Tests on the lab PC: public suites and the checks against the original firmware and the bundle. Not repeated on
  the CM3588 itself.

## 0.3.16-kvm3 · 2026-12-22 UTC · experimental/cm3588-kvm-gicv3 (CM3588 KVM: launcher, restarts, touch)

Branch only, not merged into `main`. Details and numbers in `Documentation/CM3588_KVM_GICV3.md`.

- A10_EMU_KVM_GICV3 boots the original Android 10 to the QF launcher on every boot of a three-boot run (gates
  preflight–p4 PASS from the approved disk and from the clean KVM disk `kvm3-clean-1`, commit daab758): CRNG ready
  under 1 s (testbench entropy UART + `k706-entropy`, was 222 s), userdata check under 6 s (QEMU patch 0010
  `emmc.bulk-io`, was 368 s), `sys.boot_completed` at 53–56 s and the launcher at 57–60 s (first boot from the
  approved disk: 69 s and 243 s, original QF first-boot setup).
- QEMU patch 0009 `hw/misc/sprd_adi.c`: ADI bus and SC2730 PMIC watchdog/reset (`pmic-reset=on`); guest restarts
  reset the machine (`--kvm-guest-reset reboot|stop`); patch 0008 sign-extension fix for LDP/LDNP Wt with the
  bare-metal KVM test `Tests/kvm_nisv.py`.
- Software Keymaster 4.0 service from the original `libkeymaster4.so` (`k706-keymaster`, KVM run overlay only):
  no more system_server crash loop at boot phase 600.
- KVM bootargs pass `androidboot.ddrsize(.range)` for the VM's RAM: the original `init_expand.rc` sizes the ART
  heap (512m/192m) instead of ART's 16 MiB default; the STOCK/TCG whitelist is unchanged (open decision).
- Radio identity for the KVM profile from a Git-ignored local file (`stock.py --kvm-identity`, `cm3588.py
  --identity auto|none`): `androidboot.serialno` and the DT `serial-number` from the captured runtime device tree;
  the original firmware derives `ro.serialno` and `ro.qf.cpu.id` itself; values never enter Git or reports.
  The DT edit list of a run records `androidboot.serialno=<identity file>` instead of the value.
  With it (commit cbfeedf) p4 passes 45/45 from both disks and the QF activation overlay no longer appears.
- Manual session on the CM3588: `bash Scripts/cm3588.sh watch` (after a passing p4 with the same settings, on the
  same commit or one that differs only in documentation) boots the KVM profile with screen and touch on the
  loopback VNC for `Scripts/cm3588_viewer.py`, types only progress probes and runs until Ctrl+C,
  `bash Scripts/cm3588.sh stop` (`stock.py --stop-file`, KVM only) or `--seconds` (default 4 h); report status
  DONE/FAIL, never PASS; each session writes only its own new run overlay, so the next one starts again from the
  unchanged state.
- `Scripts/radio.sh start|stop|restart|status|viewer` for a person at the CM3588's monitor (watch in the background
  plus the viewer); viewer `--screen-only` (key S): only the radio's screen, scaled to the monitor; `--launch` picks
  an interpreter with Tk, Pillow and gi; the picture of a stopped VM is cleared. Commits that change only
  documentation, the viewer or `radio.sh` keep the watch gate of the last p4.
- Console tap: opt-in `Await` items (`stock.py --console-await`) and sequential mode (`--console-done`), used by
  the KVM probes only; `Scripts/cm3588.py` p4 `--reboots N`,
  `--save-state`, `--tap X,Y`, per-boot table with launcher time, VNC tap/back interaction test, input-path and
  heap probes; VNC consoles of KVM runs turned to 1280x720 (`console-rotation=90`).

## 0.3.15 · 2026-12-20 UTC · checkpoint 3p (DPU rate, accelerated hosts, Android 16 plan)

- QEMU `sprd-dpu-r4p0.refresh-hz` (0 = panel timing); `stock.py --dpu-refresh-hz N` for A10_EMU only (refused for
  STOCK), recorded in the demo descriptor and reapplied by `Emulation/demo.py` (W-51).
- `Emulation/bench.py`: AArch32 probe markers (`aarch32-exec`, `aarch32-kernel`, `services32`).
- New `Documentation/GPU_ACCELERATION.md`, `Documentation/ANDROID16_BENCH.md`; `Documentation/MACOS_ARM64.md`
  extended (AArch32 EL0 checks, ARM64 KVM server table).
- First DPU sweep run (15 Hz): the warm state lacks `packages.xml` (KI 65); sweep stopped, method revised.

## 0.3.14 · 2026-12-20 UTC · checkpoint 3o-a (W-47 A and B, accelerated-host preparation)

- A10_EMU `permctrl-timeout` (W-47 A): the MOVZ of `PermissionControllerManager$RemoteService.getRemoteRequestMillis()`
  in the AOT code of the original arm64 boot image loads 30 s x multiplier (`--permctrl-multiplier`, default 20:
  655,360 ms); jar, dex bytecode and the eight AOT bytes are checked first. A10_EMU `bootanim-off` (W-47 B): one new
  vendor rc sets `debug.sf.nobootanimation`, which the original bootanimation honours (it exits at once).
- Adaptation layers whose path would exceed the Windows limit use short adaptation codes in the file name.
- `k706` machine property `el3=off`: no secure world, PSCI from QEMU or the hypervisor on the SMC conduit, CPU 0
  entered at EL1, secondaries off until CPU_ON, GIC without security extensions, CNTFRQ only under TCG; required for
  HVF and KVM, verified with TCG on the original kernel. `stock.py --accel tcg|hvf|kvm`, `--no-el3`, `--stop-marker`;
  portable QEMU and qemu-img paths; `--keep-awake` on macOS through `caffeinate`.
- Portability: `Scripts/k706_bundle.py` (start state, export with relative backing chain and `qemu-img compare`,
  verify), portable state descriptions in `Emulation/emmc.py`, the archive subset (GPT sectors, QF05 archive) in
  `Scripts/verify.py` and `MCU/qf05.py`, cached guest programs without LLVM; `Emulation/QEMU/build-unix.sh`;
  `Emulation/bench.py`; `Scripts/abi_inventory.py`; `Documentation/MACOS_ARM64.md`.
- KNOWN_ISSUES 64 (Apple Silicon has no AArch32: the 32-bit services of the original firmware cannot run under HVF);
  61, 63 and 55 updated. Eighth A10_EMU boot in progress (E-A10-BOOT8).

## 0.3.13 · 2026-12-19 UTC · checkpoint 3n-c (seventh A10_EMU boot, PermissionController timeout)

- Seventh A10_EMU warm boot (all five adaptations, Watchdog multiplier 20, E-A10-BOOT7): no Watchdog report at all;
  system_server crashed at 1,956 s and 2,924 s on the fixed 30 s request timeout of the PermissionController
  (`IllegalStateException: Error granting/upgrading runtime permissions`, a deliberate crash of Android 10);
  init stayed responsive through four restart waves. Run stopped by hand at about 3,040 s (no saved state, no demo
  snapshot). KNOWN_ISSUES 63; static proof of the 30 s value in `framework.jar` and `boot-framework.oat`
  (E-A10-PERMCTRL-TIMEOUT). Continuing toward S8 needs the user's decision (W-47).
- Tests: lab test of the original timeout and receipt test of the seventh run; lab 149/149, public 52/52; STOCK
  baseline 0 differences (E-A10-BASELINE4).

## 0.3.12 · 2026-12-19 UTC · checkpoint 3n-b (sixth A10_EMU boot, vendor rescue, registers)

- Sixth A10_EMU warm boot with `watchdog-scale` (5x) and `init-sockbuf` (E-A10-BOOT6): both adaptations verified in
  the guest (Watchdog words read back with `od`, `services.odex` mapped by system_server; the shim's before/after
  line); init answered all 29 setprop probes through nine restart waves (runs 3 and 4 deadlocked at the first
  ones); S8 not reached: the Watchdog at 327 s still killed system_server nine times while its main thread progressed
  through the first-boot default permission grant; SurfaceFlinger and bootanimation (SwiftShader) used 43 % of the
  four vCPUs. Multiplier raised to 20 for the seventh run.
- KNOWN_ISSUES 61: the original vendor service `system_rescue` reboots after "10 minutes" of boot animation counted
  in 5 s passes, about two hours under TCG (E-A10-RESCUE). KNOWN_ISSUES 62: the original kernel restarts through
  `sprd_adi_restart_handler` (SC2730 over ADI), not PSCI; the bench halts on a guest restart (E-A10-RESTART-HALT).
- `init-sockbuf` restores the measured kernel default 229376 on early-init (was an assumed 212992).
- `stock.py`: the demo descriptor records the settings the layer was built with (defaults filled in).
- `Scripts/k706-demo.ps1` and `Documentation/DEMO.md`: start with `powershell -ExecutionPolicy Bypass -File …`
  (no change to the Windows execution policy).
- Registers: tasks W-39, W-41, W-43 updated, W-45 VERIFIED, new W-46 (demo), W-47 (remaining time limits, decision),
  W-48 (PMIC restart); evidence E-W45-NEG/POS, E-A10-SOCKBUF(-STATIC), E-A10-WATCHDOG-SITES, E-A10-BOOT6,
  E-A10-RESCUE, E-A10-RESTART-HALT, E-QEMU-DEMO, E-DEMO-MECH; tests T-MCU-HOSTSTALL, T-A10EMU-WATCHDOG,
  T-A10EMU-SOCKBUF, T-QEMU-DEMO, T-DEMO-SESSION; lab receipt test of the sixth run.

## 0.3.11 · 2026-12-19 UTC · checkpoint 3n-a (W-45, W-43, W-39 C, interactive demo infrastructure)

- W-45 (KNOWN_ISSUES 59, fixed): `MCU/runtime.py` runs the firmware in slices bounded by the CPU time of the
  emulation thread instead of a wall-clock timeout, so a suspended host only pauses the original QF05 firmware; host
  stalls are recorded (`host_stalls` in the relay summary). Negative control on the old code (ends `host timeout`,
  relay connection lost) and positive tests: identical TX bytes, instruction counts, registers and SRAM with a
  simulated 120 s stall; the relay survives the stall.
- A10_EMU `watchdog-scale` (W-43, authorised 19 Dec): in the original `services.odex` the two A64 MOVZ that load
  `Watchdog.DEFAULT_TIMEOUT` (`Watchdog.<init>()` for its seven HandlerCheckers and `addThread(Handler)`) load
  60 s x multiplier rounded up to one MOVZ (`--watchdog-multiplier`, default 5: 327,680 ms); 6 bytes in 2 blocks of
  the system partition; CHECK_INTERVAL, WAITED_HALF and the kill are unchanged. `Scripts/oatinfo.py` (OAT 170 reader)
  proves the sites lie in those methods and are the only MOVZ #60000 of the class.
- A10_EMU `init-sockbuf` (W-39 option C, authorised 19 Dec): `/k706-sockbuf` (freestanding AArch64,
  `Emulation/guest/k706_sockbuf.c`, built reproducibly by `Emulation/guest/build.py` with LLVM) runs as rdinit before
  the original `/init` from a second gzip cpio appended to the original ramdisk; it raises `net.core.wmem_default`
  to 8 MiB, measures and logs the effect and executes `/init`; a vendor rc restores the original default on
  early-init. Measured on the original kernel: default 229376, a SEQPACKET pair queues 299 messages of 128 bytes,
  with 8 MiB 10,923 (36.5x). Static proof that the original init never sets SO_SNDBUF (one setsockopt, SO_PASSCRED;
  both socket pairs SEQPACKET|CLOEXEC).
- Interactive demo infrastructure (W-46): QEMU build with SDL (sdl2-compat + SDL3 staged); `k706` machine option
  `touch-bridge` (testbench input UART at 0x70f00000, SPI 9) with the `sprd-uart` input bridge; DPU console
  rotation (1280x720 landscape) and lazy redraw; migration state for `sprd-glb` and the SDHC r11p1 (patch 0006), so
  every k706 device migrates; A10_EMU `touch-bridge` (`k706-touchd`: uinput touchscreen + keys); `stock.py
  --demo-snapshot` (RAM and device state through a loopback socket into a file: QEMU's `file:` URI fails on Windows,
  KNOWN_ISSUES 60), `--qemu-stage`, `--run-overlay`, live console mirror; `Emulation/demo.py` and
  `Scripts/k706-demo.ps1` (start, stop, restore, status). Mechanism verified on a real guest (snapshot of 129 MB in
  5.7 s, session ready in 14.6 s, Android boot continues; `ttyS3` registered by the original kernel).
- Tests: public 52/52 (MOVZ timeout encoding, newc entries, rc contents, bridge protocol on both sides, patch 0006
  contract, vmstate file round trip, PNG writer, boot arguments); lab: Watchdog sites in the original odex, new vendor
  files, ramdisk unpacking as the kernel does it, original init send-buffer premise, QEMU demo-device receipt.

## 0.3.10 · 2026-12-19 UTC · checkpoint 3m (A10_EMU runs 2–5, QEMU eMMC and power fixes)

- QEMU patch 0004 (W-40): a block-addressed eMMC erases, trims and discards with `blk_pwrite_zeroes(BDRV_REQ_MAY_UNMAP)` instead of writing every block; extended qtest erase suite in `k706qemu.py test`.
- `k706` machine (W-42, KNOWN_ISSUES 56): the secure PL061 behind QEMU's power GPIO keeps its pins pulled down as on `virt`; before, the power-off line was high from reset and the EL3 monitor's PSCI SYSTEM_OFF/SYSTEM_RESET requests were lost. `k706qemu.py test-power` with a negative control.
- QEMU patch 0005 (W-44, KNOWN_ISSUES 58): READ_MULTIPLE_BLOCK reads the blocks of a transfer with one host request (read-ahead window emptied by every command and by reset); `k706qemu.py test-emmc-read --reference` compares data and status with the unpatched card.
- A10_EMU `quiet-services` (W-41): `oneshot` next to `disabled`; layer names carry the content digest.
- `stock.py`: the evidence vault keeps the head and the tail of every log up to 32 MiB each (`vault_logs`, `long_logs` in the receipt); `--keep-awake` holds a Windows power request for the run (KNOWN_ISSUES 59).
- Findings (A10_EMU, not STOCK): trim fixed (state 45 MB instead of 48.5 GB); the six services never started; 8 vCPUs make TCG 1.7 times slower; early in the 8-vCPU run the guest was storage bound (1,850 reads of 512 bytes per second); with patch 0005 reads arrive in 45 KB requests, but the 4-vCPU boot is not measurably faster (CPU bound); S8 still fails because the Android Watchdog kills system_server in its CPU-bound last start-up phase, and the kill waves can trip the original init's latent deadlock without the six services. W-41: a forced class_restart (ctl.restart hwservicemanager: class_restart main, hal and early_hal, 70 services restarted) started refnotify, vibrator and keymaster once each and the other three not at all, and refnotify, which exited at 1,493 s, was not restarted while init kept starting other services (oneshot works); but the restart wave itself deadlocked the original init (last init message 1,522 s, KNOWN_ISSUES 53 signature at 1,536 s, every later setprop probe killed after 30 s), independently of the six services; the MCU relay was unaffected
- Correction after `5c19cd5`: the comparison "zygote preload 124 s against 1,435 s" paired different zygote instances (logd had dropped the first zygote's end-of-preload line) and is withdrawn; class preloading of the first zygote took 69.0 s with patch 0005 and 74.2 s without, so the 4-vCPU boot is not measurably faster.
- Tests: patch contracts (0004, 0005), vault head and tail, keep-awake (public); QEMU receipts (erase, read-ahead against the reference, power GPIO with negative control); A10_EMU receipts of runs 2–4.

## 0.3.9 · 2026-12-18 UTC · checkpoint 3l (A10_EMU, not STOCK)

- New configuration A10_EMU (`Emulation/adaptations.py`, `Documentation/A10_EMU.md`): the original Android 10 with emulation adaptations authorised by the user, in a separate read-only qcow2 layer above STOCK_SWIFTSHADER or a STOCK device state; never reported as STOCK (receipts `a10emu/`, own run overlay, states classified from the layer stamps). Adaptations: `gralloc-linear` (W-37 A: GPU capability 0x188f -> 0x188d in both original gralloc copies, one byte per immediate) and `quiet-services` (W-39 B: six vendor services whose hardware is not modelled marked `disabled`). `stock.py --adapt`; `adaptations.py build|describe|baseline`.
- STOCK baseline integrity: SHA-256 manifest of every STOCK input before and after the A10_EMU work (0 differences).
- `Emulation/graphics/afbc.py`: static decoding of the 32-bit (Thumb-2) gralloc and verified rewriting of the GPU capability immediates in both ISAs. `ext4edit.rewrite_file` keeps the interior holes of sparse files.
- Findings: first frames presented (HWC RGBA8888 without fbc, the original boot animation on the DPU scan-out); S8 not yet reached because the QEMU eMMC model emulates trim/erase as block-by-block writes (48.5 GB during vold's fstrim, W-40) and `class_restart hal` revives disabled services after a hwservicemanager death (W-41).
- Tests: Thumb-2 decoder, immediate encoders, .rc edit, configuration classification and sparse rewrite (public); 32-bit gralloc, patch, adaptation plan and quiet-service premises (lab); A10_EMU receipts (configuration separation, presentation, trim, class_restart, baseline).

## 0.3.8 · 2026-12-18 UTC · checkpoint 3k (S8 root cause)

- `Scripts/dexinfo.py`: standard-library DEX reader (classes, methods, per-method references: invokes, fields, types, strings) for the original framework and services jars.
- Finding: the S8 blocker is a deadlock in the original init. This Android 10 build carries an Android-11-style split property service; init's main thread sets properties through the property socket and waits for the reply while the property thread is blocked sending it a change notification it does not read; every other property client then hangs. Reached under TCG through restart loops of services whose hardware is not modelled (TEE/Trusty, RPMB, modem, vibrator). Audio, the QF audio service and the MCU are not the cause. Mitigation options are listed as W-39 and wait for the user's decision.
- Console snapshots v4/v5: init per-thread state, syscalls, file descriptors, `/proc/net/unix`, property waiters and ART SIGQUIT traces (written to `/data/anr`, collected post-mortem); `debuggerd -j` is not usable on this build.
- Tests: DEX reader tables (public); the original SystemServer's QF audio step and the original init's property-set routing (lab, static); receipt tests for the init deadlock.

## 0.3.7 · 2026-12-18 UTC · checkpoints 3i–3j (W-38 warm boot)

- Device states for the `k706` STOCK runs (`Emulation/emmc.py`): `save_state()` freezes a finished run overlay as a read-only `Local/k706-qemu/states/k706-state-<name>.qcow2` with a JSON description (SHA-256 of the state and of every layer below it except the verified base, inferred userdata kind and graphics profile, source run); `state_overlay()` creates a fresh run overlay on a state after checking all of it, so a changed or rebuilt layer is refused. CLI: `emmc.py save-state NAME [OVERLAY]`, `emmc.py states`.
- `stock.py --save-state NAME` (after the run, once the evidence is read) and `--from-state NAME` (warm boot; the state fixes `--userdata` and `--graphics`, layers below a state are never rebuilt, the receipt records the state).
- Tests: public state-name and profile-inference test; lab test of save, warm overlay, refusal of a rebuilt layer and of a modified state; the post-mortem reader test accepts state layers in the chain.
- Results (3j): the first boot's package scan ends at 2713 s and writes `packages.xml`; that disk is saved as state `first-boot-scan`; a warm boot from it reaches `pms_ready` at 1714 s and starts the other services up to InputManagerService; its end state is `warm-boot-1`. No process has opened `ttyS0` yet. The bench's own console snapshot loop (one `readlink` per file descriptor) blocked the console for the rest of a run: replaced by a bounded `lsof`; warm runs now start a fresh, rotated logcat.

## 0.3.6 · 2026-12-18 UTC · checkpoint 3h (W-33 presentation analysis)

- `Emulation/graphics/afbc.py`: static decoder of the original Mali gralloc's AFBC policy (small A64 subset: ADRP, MOVZ, ORR immediate, MOV, ADD/LDR/STR/STRB immediate, TST, TBZ/TBNZ, BL; unknown instructions drop register knowledge). Reports the build-constant IP capability words (GPU 0x188f, DPU 0x807, VPU 0x1803; six inlined initialiser copies), their IP mapping, the CPU usage mask 0x66 that forces linear buffers, loader imports and property names, and the internal format predicted for an RGBA8888 GPU-to-DPU buffer (0x300000001).
- Findings: STOCK_SWIFTSHADER composes frames, but SurfaceFlinger's client target (usage 0x1a00, no CPU bits) is allocated AFBC by the original gralloc and filled linearly by SwiftShader; the original HWC commits it as an XFBC layer, which the DPU model does not draw. The UNISOC `ro.vendor.*.fbc` properties have no reader in any image, so no configuration switch exists. Options for the user's decision are in `Documentation/GRAPHICS_PROFILES.md` (Phase 5, W-37). The STOCK_MALI negative control of the isolated graphics test gives 3 PASS / 1 FAIL / 4 SKIP as expected. With `ext4-silent` the original bootanimation survives a 1800 s run; system_server is still in the first-boot package scan after 1800 s. The original UART driver reads ICLR in `sprd_stop_tx`/`sprd_stop_rx` (logged as unmodelled reads; harmless).
- Tests: public decoder test, lab test of the original gralloc policy, receipt tests for the AFBC client target, the surviving bootanimation, the first-boot scan and the STOCK_MALI negative control.

## 0.3.5 · 2026-12-18 UTC · checkpoint 3g (W-33 graphics profiles)

- `Emulation/graphics/`: selectable graphics profiles. `swiftshader.py` pins, verifies, extracts and inspects the official Android 10 arm64 emulator image (lock file `swiftshader.lock.json`; binaries stay in `Local/gfx/`); `lpmeta.py` reads and rewrites super LP metadata; `ext4edit.py` reads and edits ext4 copies (grow in the last group, contiguous files, fast symlinks, consistency check); `profiles.py` builds and independently verifies the `STOCK_SWIFTSHADER` copy-on-write layer; `gfxtest.py` builds the isolated graphics test against the original K706 libraries with the Visual Studio LLVM.
- `stock.py`: `--graphics mali|swiftshader` (default `mali` = original stack), `--display dpu` now keeps the original DPU node and passes the boot-loader handoff to the DPU model (`--display dpu-reset` keeps the 3f stop-state configuration as a control), `--screendump-at T` for periodic DPU captures, userdata fixtures `ext4-gfxtest` (test binary as `/data/k706/gfxtest`) and `ext4-silent` (`persist.sys.bootanim.play_sound=0`, diagnostic).
- QEMU (`sprd_dpu.c`, `sprd_dsi.c`): 8-byte accesses accepted and split into two 32-bit register accesses (the original driver's merged STP stores); DPU property `boot-running`.
- Findings: SwiftShader 4.1.0.5 is 64-bit only, links cleanly in the original sphal namespace and locks buffers through the original gralloc1 module; isolated tests 7 PASS / 0 FAIL / 1 SKIP; with STOCK_SWIFTSHADER the original SurfaceFlinger renders with SwiftShader and system_server starts for the first time; the display is powered on with the QF rotation. The original fstab uses no `avb` for logical partitions (KNOWN_ISSUES 27 explained); LP slot 1 holds an older layout. The original bootanimation crashes on its audio error path because the bench has no audio model (no SwiftShader or gralloc fault).
- Tests: graphics tool tests (public), lab tests for the pinned artifacts, ABI report, profile layer and test binary, receipt tests for the W-33 runs; `test_postmortem_data_reader` follows the extra layer.

## 0.3.4 · 2026-12-17 UTC · checkpoint 3f

- New QEMU devices `sprd-dpu-r4p0` (DPU r4p0 with MMU and GSP window: run/stop/update, interrupts, frame timer, scan-out to a graphic console) and `sprd-dsi-r3p1` (storage), plus AP AHB and AON PWM register blocks on the `k706` machine. No new Kconfig symbol.
- `stock.py --display dpu|none` (default `dpu`): keeps the original display nodes, adds fixed display clocks and `sprd,initial-stop-state`, keeps `lcd_name` in the boot arguments; `none` is the negative control. ION is now enabled in every profile. Display runs end with a `screendump`.
- Result: the original DRM driver binds and creates `/dev/dri/card0`, the panel driver probes and the original HWC 2.1 initialises without exiting. SurfaceFlinger now fails in the original Mali EGL driver (no GPU model) and crashes; this is the next S8 blocker (W-33).
- `datafs` collects `/data/local/tmp/k706-*` so logcat can be written to `/data` by a console command and read post-mortem.
- Tests: 76-test lab suite and 28-test public profile; `--display none` negative control re-run with the same binary.

## 0.3.3 · 2026-12-16 UTC · checkpoint 3e

- New QEMU device `sprd-glb` (`Emulation/QEMU/src/hw/misc/sprd_glb.c`): UNISOC global register block with SET/CLR aliases, an optional power-domain rule and logging of the first access to every unmodelled register. Mapped on `k706` at PMU APB `0x327e0000` (MM power domain) and MM AHB `0x62200000`; built under `CONFIG_K706` without a new Kconfig symbol.
- Derived DT keeps the PMU/MM syscon nodes and `/soc/mm/mm_domain`, with fixed-factor clocks `/k706-clk-mm-ahb` and `/k706-clk-mm-mtx` (the camera power probe stops silently when `clk_get_parent()` is NULL). The vendor camera driver now powers its domain on and off instead of dereferencing NULL.
- New console tap (`Emulation/console_tap.py`): serial 1 goes to a loopback recorder; `stock.py --console-cmd` (repeatable) and `--console-trigger` type commands into the stock shell. First use captured logcat and getprop from the original Android and verified the SPRD UART receive path.
- `Emulation/userdata.py` fixtures (`ext4`, diagnostic `ext4-logcat`); `stock.py --userdata ext4|ext4-logcat|blank`; `/data` collected for every non-blank run.
- Stage classifier also reads the passive console, because long runs wrap the 1 MiB printk ring.
- Finding: STOCK S8 is blocked by graphics. The UNISOC HWC finds no DRM device and its restarts cascade to surfaceflinger and zygote (new tasks W-32 display subsystem model, W-33 labelled EGL/GLES fallback).
- Tests: 73-test lab suite and 28-test public profile.

## 0.3.2 · 2026-12-16 UTC

- Custom QEMU 11.1.4 now configures and builds on Windows below a path with spaces: venv/meson 8.3 mixed paths (patch 0000), `--disable-plugins`, symlink-privilege fallback for `qemu-bundle` (new patch 0003), `windres` wrapper (`Emulation/QEMU/tools/k706-windres.py`), incremental `configure` (objects kept unless `--fresh`), per-device `test` probes.
- `k706` machine executed with the original 4.14.133 kernel. Fixes driven by the original kernel's accesses: SPRD UART byte/halfword accesses and LSR `TX_OVER`; new `sprd-systimer` model (AON `syst` 1 kHz, `sysfrt` 32768 Hz); SDHC r11p1 Auto-CMD23 quirk and combined CMD|DATA software reset; eMMC clocks redirected to the fixed 26 MHz clock and the mailbox node removed in the derived DT (each with evidence).
- STOCK S3–S6 verified: original `sprd-sdhcr11` enumerates the virtual eMMC and the original GPT, the original first stage maps `super`, mounts system/vendor/product and switches root, second-stage init runs. S7 partial: Zygote started.
- New `Emulation/userdata.py`: deterministic empty ext4 for the never-acquired userdata partition, in a qcow2 layer above the unmodified base; `--userdata blank` keeps the negative control.
- `Emulation/mcu_link.py` raw relay to the original QF05 firmware and `--mcu firmware` profile option; relay verified standalone (firmware reply `02 10 02` to `wake`).
- Tests: 71-test lab suite (7 new) and 27-test public profile.
- Checkpoint 3d: `--mttcg` option (4 vCPU run reaches surfaceflinger, then a vendor camera-driver NULL dereference), stage classifier with Zygote/boot/SurfaceFlinger stages and oops location, `Emulation/datafs.py` post-mortem `/data` reader collected into k706 receipts; 72-test lab suite.

## 0.3.1 · 2026-12-15 UTC · checkpoint

- Project-local MSYS2 UCRT64 toolchain (`Emulation/QEMU/k706qemu.py setup`), pinned QEMU 11.1.4 source with SHA-256 and signature check, incremental patch/source preparation proven by reverse checks.
- New QEMU sources and patches: `k706` machine with UMS512 addresses, SPRD UART model, UNISOC SDHC r11p1 variant of SDHCI, configure fix for paths with spaces. **Written, not yet compiled**: configure still lacks offline Python build dependencies.
- `Emulation/emmc.py`: verified virtual eMMC from working copies of the original partitions and GPT, synthetic userdata, per-run overlays.
- VSM v2: platform parameter block; fixed inverted power-off/reset GPIO pins before first use. `Emulation/stock.py --profile k706` added (not yet executed).
- Tests: 64-test lab suite and 24-test public profile.

## 0.3 · 2026-12-15 UTC

- STOCK baseline (Strategy A): executed the **unmodified** original Linux 4.14.133 Image and ramdisk on QEMU `virt` up to original Android 10 first-stage init. The kernel log is read from guest RAM because the stock kernel has no PL011 driver.
- Added `Kernel/kallsyms.py` (ARM64 Image header, compressed kallsyms with 8/256-byte alignment and u32/u64 markers, printk ring with vendor header detection) and `Kernel/fdt.py` (dependency-free DTB reader/writer).
- Added the authored EL3 monitor `Emulation/k706_vsm.S`: PSCI 1.0 subset over SMC, SMP mailboxes, logging of every SMC and `SMC_UNK` for UNISOC SiP and other unmodelled services. It is not the original UNISOC secure monitor.
- Added `Emulation/stock.py` with the `vsm` profile, the `no-monitor` negative control, deterministic `-icount` runs, a two-run determinism check and evidence-based stage and failure classification.
- Corrected the reading of the interrupted probes: the stall was a panic deadlock after an UNDEFINED SMC, not idle. Recorded a bench error in which the DT was dumped in a different QEMU firmware/ACPI mode.
- Tests: 60-test lab suite (50 existing and 10 new) and 22-test public profile. Added the MS STOCK milestone with checkpoints S0–S13, of which S0–S2 are verified.

## 0.2 · 2026-12-15 UTC

- Continued the existing local work without reinitializing the Git history. Added an Italian [entry guide](README.md), [roadmap](ROADMAP.md) and [logbook](LOGBOOK.md), preserving the prior evidence IDs.
- Added actual unmodified QF05 interrupt-driven UART exchanges under an F0-compatible model, ADC/DMA fixtures, deterministic reset, negative controls and matched ACK experiments.
- Exercised the stock firmware through a second virtual PL011 from an ARM64 Linux diagnostic and, separately, through the common Java link on a host JVM. No Android userspace or hardware claim.
- Added a board-specific ARM64 preflight, additive DTS/config review patch, donor audit, module-name comparison and offline Cuttlefish input checks. No production driver build.
- Added distinct behavioral, binary and read-only replay modes with browser tests. The 50-test lab suite includes the 17-test standard-library profile for a clean checkout.

## 0.1 · 2026-12-14/15 UTC

- First local baseline, no prior Git root. Reconciled legacy evidence, raw hashes, firmware archives and the earlier moved-OTA reference. Created private provenance and execution logs. No original assets edited.
- Added direct AArch64 GKI boot and Binder tests, synthetic GPT and QCOW2 overlays. No original Linux 4.x kernel boot required.
- Added an unmodified QF05 application harness, strict fault boundaries, scatter reference and progressively synthetic models. Reconciled the complete resolved disassembly listing. Added independent QF codec, byte FIFO, JVM and DEX checks.
- Added offline LP, boot and OTA reconstruction and ext4/Android catalog. Corrected program-header inspection for ELF objects without readable section names.
- Added production-source lock, board contract extraction, mobile and driver matrices, ten ADRs, three target profiles, evidence register and requirements traceability.
- Added functional loopback HTTP panel and host regressions. No integrated Android framework or physical driver claim.
