# A10_EMU_KVM_GICV3 on the CM3588 — checkpoint 22 December 2026

Branch `experimental/cm3588-kvm-gicv3` (from `main` 9f95007; independent of `experimental/pi4-kvm-gicv2`).
Host: FriendlyElec CM3588 (RK3588: 4x Cortex-A76 + 4x Cortex-A55, no FEAT_S2FWB), Ubuntu 24.04,
kernel 6.1.99, 16 GiB, NVMe at `/mnt/nvme`. QEMU 11.1.4 with the K706 patch series 0001–0010, stage `bin-kvm3`.
Guest: original K706 kernel, ramdisk and runtime DT, A10_EMU disk state `a10emu-start-a2d954a5`, 4 vCPUs pinned on
host CPUs 4–7, 6143 MiB, in-kernel VGICv3. Nothing here is STOCK and no firmware, screenshot or log of the
original system is in Git.

## Where it stands

The original Android 10 of the radio boots to its own QF launcher (`com.android.launcher.city`) on every boot,
restarts itself through the PMIC watchdog model and answers touch input given through QEMU's VNC console.
With the radio's own identity (commit cbfeedf, section "Radio identity") both chains pass p4 45/45 and the QF
activation overlay no longer appears; `bash Scripts/cm3588.sh watch` starts a manual session (section "Manual
session (watch)").

| Phase (commit daab758, two chains on 22 December) | From `a10emu-start-a2d954a5` | From `kvm3-clean-1` |
|---|---|---|
| preflight: paused VGICv3, MPIDR, PMU, affinity; ADI and three SPRD UARTs present | 1797948181065489348 PASS | 1797948839140404809 PASS |
| p1: kernel, PSCI, 4 vCPUs, GICR affinity, timer, entropy credit, CRNG | 1797948192720831233 PASS | 1797948847043314088 PASS |
| p2: eMMC, init, logical partitions, 32-bit ELF, services, ART heap | 1797948269723718139 PASS | 1797948920356456179 PASS |
| p3: SurfaceFlinger, DPU, original bootanimation, zygote/system_server | 1797948305543314894 PASS | 1797948948636121257 PASS |
| p4 `--reboots 2`: three boots, two PMIC restarts, DMA persistence, QF launcher at each boot, tap and back arrow | 1797948367518905934 PASS (42/42) | 1797949003236181901 PASS (42/42) |

Boot times, guest uptime in seconds, three consecutive boots of one p4 run each. From the approved disk
(p4 1797948367518905934), whose userdata was not cleanly unmounted and has never run the QF first-boot setup:

| Milestone | boot 1 (first) | boot 2 (after restart) | boot 3 (after restart) |
|---|---|---|---|
| `random: crng init done` | 0.82 | 0.75 | 0.70 |
| e2fsck of userdata returned | 5.9 (full) | 1.9 (clean) | 2.0 (clean) |
| zygote started | 7.7 | 3.9 | 4.1 |
| system_server seen by its probe | 40.8 | 11.1 | 10.9 |
| `sys.boot_completed` | 69.0 | 54.4 | 54.6 |
| QF launcher resumed (`K3_LAUNCHED`) | 242.6 | 57.2 | 57.2 |
| ended by | guest restart (PMIC watchdog, 'shell') | guest restart (PMIC watchdog, 'shell') | end of run |

From `kvm3-clean-1`, the disk kept after the first boot and a clean guest restart (p4 1797949003236181901):

| Milestone | boot 1 (cold start) | boot 2 (after restart) | boot 3 (after restart) |
|---|---|---|---|
| `random: crng init done` | 0.81 | 0.81 | 0.77 |
| e2fsck of userdata returned | 1.9 (clean) | 1.9 (clean) | 1.9 (clean) |
| zygote started | 3.7 | 3.9 | 3.9 |
| system_server seen by its probe | 36.2 | 10.8 | 10.8 |
| `sys.boot_completed` | 55.8 | 54.0 | 52.8 |
| QF launcher resumed (`K3_LAUNCHED`) | 59.8 | 57.4 | 57.4 |
| ended by | guest restart (PMIC watchdog, 'shell') | guest restart (PMIC watchdog, 'shell') | end of run |

The system_server row is the moment its probe ran (on the first boot of a run the earlier probes come first), not its start.
`kvm3-clean-1` was saved by p4 1797947212555358331 (commit 2bf16af, PASS 40/40, `--guest-reset stop --save-state`): the
KVM-only disk layer after the first boot and a clean guest restart, 498,532,352 bytes, SHA-256 49ca5f50…63fa.

The same milestones on 21 December, before this checkpoint: CRNG ready at 222 s, e2fsck of userdata returned at
405 s, zygote at 426 s, no `sys.boot_completed`; the vendor rescue service restarted the guest at 616 s and the
machine halted (`Reboot failed`).

What a boot does after `sys.boot_completed`: the first boot runs the QF first-boot setup. Settings' FallbackHome
(`QFInstallationWizard`) installs the two APKs of `/system/etc/preload_apps` and waits for them; the second one sits
in installd's queue behind the background dexopt of a product app (one dex2oat of YouTube took 115 s of wall time
for 16 s of CPU). The launcher follows 155–175 s after `sys.boot_completed`. Later boots show the launcher
2–4 s after `sys.boot_completed`. This is the original firmware's own first-boot work, not an emulation delay.

## Causes found and fixed in this checkpoint

1. **Entropy wait (222 s → under 1 s).** The original kernel has no hw_random driver and no seed path, and per-CPU
   timer interrupts credit nothing, so `getrandom()` (e2fsck first) blocked until 222 s. A second SPRD UART at
   0x70e00000 (SPI 16, machine option `entropy-bridge=on`) delivers host random bytes; the guest program
   `Emulation/guest/k706_entropy.c` runs first from an appended ramdisk archive (`rdinit=/k706-entropy`), reads
   128 bytes, credits 512 bits with `RNDADDENTROPY` and executes the original init chain. `crng init done` at
   0.70–0.91 s in every boot. The kernel and the original ramdisk bytes are unchanged.
2. **Guest restart (patch 0009).** The vendor `system_rescue` service and `reboot` restart through the SC2730
   PMIC watchdog behind the ADI bus; the machine had no model and halted. `hw/misc/sprd_adi.c` models the ADI
   controller and the PMIC watchdog/reset registers (`pmic-reset=on`); the derived DT keeps the ADI node with the
   other PMIC children disabled. A KVM run resets the machine on a guest restart (`--kvm-guest-reset reboot`) or
   stops (`stop`, for a disk saved after a clean shutdown). The reboot reason (mode 0x40 'shell') survives the
   reset; userdata is clean afterwards (e2fsck 'clean' in under 2 s).
3. **Patch 0008 bug.** LDP/LDNP of two 32-bit registers sign-extended the loaded words (`ldl_le_p` returns int).
   Fixed with `(uint32_t)`; found by the new bare-metal KVM test `Tests/kvm_nisv.py` (17 cases at EL1 with the MMU
   off: pairs emulated, no-device, page-crossing and SIMD accesses aborted with ESR 0x96000010). 17/17 PASS.
4. **eMMC throughput (patch 0010).** Profiling QEMU (`Scripts/kvm_profile.py`, ptrace sampling) showed CMD18/CMD25
   moving one byte per call, each through `blk_is_inserted()` and a coroutine under the BQL: 512 coroutines per
   block. The eMMC property `bulk-io` (default off; KVM sets `-global emmc.bulk-io=on`) transfers whole blocks and
   gathers CMD25 writes (flushed at the end of the CMD23 count, at 1 MiB, on any other command, reset and
   migration). e2fsck of userdata 368 s → 3.8 s, `mount_all` 374 s → 4.3 s.
5. **system_server crash loop at boot phase 600.** The original Keymaster HAL needs the Trusty TEE (not modelled,
   its services are quieted), so keystore never registered and `TrustManagerService` dereferenced a null
   `IKeystoreService` every ~25 s. `Emulation/guest/k706_keymaster.c` (a small dynamic bionic program) loads
   `keymaster::V4_0::ng::CreateKeymasterDevice` from the original `/vendor/lib64/libkeymaster4.so` at
   SecurityLevel::SOFTWARE and registers it as `IKeymasterDevice/default`; the KVM run overlay adds it as
   `vendor.k706.keymaster-4-0` (class early_hal). Keys are software keys: not a security claim.
6. **ART heap of 16 MiB (bootloader arguments).** The original `/vendor/etc/init/init_expand.rc` chooses
   `dalvik.vm.heapsize`/`heapgrowthlimit` from `ro.boot.ddrsize.range`, which the original U-Boot passes
   (`androidboot.ddrsize=6144M androidboot.ddrsize.range=[2048,)` in the runtime DT). `stock.K706_BOOTARGS` drops
   both as if they were identity, so every Java process ran with ART's default 16 MiB heap and system_server died
   with `OutOfMemoryError` (growth limit 16777216) during the first boot. The KVM profile passes both for the RAM
   of the VM (`kvm_gicv3.ddr_bootargs`): 512m/192m. No system-process crash and no OutOfMemoryError since.
7. **Console probes: one at a time, across restarts.** The console tap typed one command ahead of the shell and
   `reboot` returns at once, so the probes of the next boot ran in the old system while it shut down, and the
   echo of a probe typed ahead landed inside the output of the running one (twice it hid an evidence line). Two
   opt-in modes of `Emulation/console_tap.py`: `Await` items (`stock.py --console-await TEXT`) stop typing until
   the next kernel banner, and the sequential mode (`--console-done K3_DONE`) types the next probe only after
   the running one has printed `K3_DONE`. cm3588 uses both; TCG runs and the bench keep the type-ahead default.
8. **Launcher evidence.** QF's PackageManager answers a generic HOME query with the chooser or FallbackHome even
   with its launcher in front, and Android 10 prints `mCurrentFocus` under `dumpsys window displays`. The check
   now names the launcher of `persist.sys.qf.launcher` and requires it resumed and focused; `K3_LAUNCHED` records
   when it is in front.
9. **Interaction.** KVM VNC consoles turn the 720x1280 panel to the 1280x720 logical display
   (`sprd-dpu-r4p0.console-rotation=90`, as the Windows demo), so a pointer position is the coordinate the touch
   bridge reports. A VNC client must send SetEncodings first: before it QEMU stays in relative pointer mode and
   the touch arrives at (0, 0). At the end of p4 the host taps the Music tile (370, 594) and then the back arrow
   of the QF status bar (1232, 32) through the loopback VNC server; the probes see the touch in evdev
   (`getevent`), `com.qf.musicplayer/.ui.MainActivity` resumed, and the launcher back. The k706-touchd keys
   (F1 → KEY_HOMEPAGE, Esc → KEY_BACK) do nothing on this firmware: its `Generic.kl` comments out 172 and 158 and
   maps HOME/BACK to 604/606.
10. **Evidence fixes.** Timer interrupts are compared within one boot (counters restart with the kernel); the
    panel scan-out is 720x1280 without console rotation; `boot_table()` gives each boot its entropy credit, CRNG,
    userdata check, zygote, system_server, `sys.boot_completed`, launcher and restart.

Earlier fixes of 21 December (secondary vCPU reset before VGICv3 state, `dma-coherent` /soc, VNC keymap, DPU
scan-out coherency, patch 0008 STP/LDP emulation, original bootanimation, viewer) are unchanged. The DMA path is
verified on every p4: 64 MiB written, read back after dropping the page cache, and read again after each guest
restart with the same SHA-256.

## Open issues, in order

1. **STOCK and TCG profiles still drop `androidboot.ddrsize*`.** Their Java processes run with a 16 MiB heap,
   which likely contributed to the system_server restarts of the TCG runs. Not changed here (STOCK is untouched);
   a decision for the user.
2. **First-boot QF setup.** 155–175 s after `sys.boot_completed` on the first boot from the approved disk
   (original behaviour). The KVM disk `kvm3-clean-1` (above) starts past it.
3. **TXZ voice assistant crash loop.** `com.txznet.txz` (32-bit) aborts in RenderThread every ~2 s
   (`Failed to create context, error = EGL_NOT_INITIALIZED`): the 32-bit EGL path of the graphics profile.
4. **Media codecs.** The SPRD OMX encoders/decoders abort at initialisation (no VSP model): 15 native crashes
   of `media.codec` in a three-boot run.
5. **Activation overlay without the radio identity.** `QF_Authorize` shows "UUID:unknown / device not activated"
   when the VM is anonymous (`--identity none`, or no identity file): see "Radio identity" below.
6. **No USB device controller.** adbd re-arms FunctionFS about once a second (`read descriptors`) and init fails to
   bind the gadget (`UDC: No such device`).
7. **Console volume.** About 31 KB/s average over a three-boot run, mostly permissive-SELinux audit records; each
   console byte is an MMIO exit under KVM.
8. **Keymaster at software level** (cause 5 above): keys are not hardware-backed.
9. **Linux public tests.** `Tests/run.py --public` on the CM3588 keeps two pre-existing Windows-only failures
   (`ctypes.windll`, abbreviated layer name); 59/59 on Windows.
10. Unchanged from before: full Pi 4 regression of 69d77f3 and the follow-up of the Windows TCG run 10.

## Radio identity (local file, KVM only)

The firmware takes two identifiers from the bootloader, which the testbench replaces:

- `Build.SERIAL` / `ro.serialno` from `androidboot.serialno` on the kernel command line;
- `ro.qf.cpu.id`, which the original `/system/bin/bootanimation` sets from the `Serial` line of `/proc/cpuinfo`
  (first space-separated token of at least 32 characters); the original kernel (`init_machine_late`) prints the
  device-tree root `serial-number` there, or `%08x%08x` of zero without it.

`QF_Authorize` (`com.qf.upgrade.impls.AuthorizeService`) shows `UUID:` + `Build.SERIAL`; `Tools.canMeEnable()`
enables its activation check only for some serial ranges (`int(SERIAL[4:9]) >= 60506` or `SERIAL[2] == '5'`),
and the activation file `/great/protect_dir/authorize` compares the serial and `ro.qf.cpu.id`. With the serial
missing the check is enabled and the overlay appears; the radio's own serial is outside both ranges, and its
`great` partition holds no activation file.

Both values are in the runtime device tree that the radio's U-Boot produced (captured earlier: `ROCO_Test`,
`ROCO_K706_Backup_V3/Kernel`, `Firmware.zip boot/runtime.dtb`, five identical copies; the serial is also the
phasecheck SN1 of `miscdata` and appears in the recovery logs of `cache`). They are kept in
`Local/identity/k706-identity.json` (Git-ignored, mode 600 on the CM3588), never in Git. `Scripts/cm3588.py`
passes the file with `--identity auto` (default) when it exists: `stock.py --kvm-identity FILE` adds
`androidboot.serialno` and sets the DT root `serial-number` (KVM profile only). Receipts and reports keep the
file fingerprint and what was set, not the values (the DT edit list records `androidboot.serialno=<identity file>`);
p4 checks `ro.serialno` and `ro.qf.cpu.id` through sha256
prefixes printed by the guest, and that the overlay area of the final scan-out is not white. The kernel prints its
command line on the console, so the serial is in the local console logs and receipts of the CM3588 (not in Git).
The firmware's authorization logic is not modified: it runs unchanged on the radio's own identity.

Results with the identity file applied (commit cbfeedf, 22 December; the 42 checks of the anonymous runs plus
`radio identity: ro.serialno`, `radio identity: ro.qf.cpu.id` and `QF activation overlay absent`):

| Phase | From `a10emu-start-a2d954a5` | From `kvm3-clean-1` |
|---|---|---|
| preflight | 1797958831473640455 PASS | 1797959443829176920 PASS |
| p1 | 1797958842883241177 PASS | 1797959451413111896 PASS |
| p2 | 1797958919567809628 PASS | 1797959524333225507 PASS |
| p3 | 1797958955431429969 PASS | 1797959553577732529 PASS |
| p4 `--reboots 2` | 1797959016308759903 PASS (45/45) | 1797959607442447180 PASS (45/45) |
| `sys.boot_completed` / launcher, boots 1–3 (s) | 74.5 / 197.9, 54.4 / 57.3, 55.5 / 58.2 | 53.1 / 55.9, 55.6 / 58.3, 57.0 / 59.6 |

The white share of the overlay area on the final scan-out is 0.0 in both (0.67 in the anonymous runs, where
`UUID:unknown` and the activation QR code cover the launcher). The same result at commit a849322 (p4
1797957519563400877 and 1797958111722289309, 45/45). `kvm3-clean-1`, saved by an anonymous run, needs nothing
else. No report, chain log or DT edit list of these runs holds either value (checked against the identity file
on the CM3588).

## Reproduce on the CM3588

```bash
cd /mnt/nvme/android-OS-K706
git switch experimental/cm3588-kvm-gicv3
K706_JOBS=7 bash Scripts/cm3588.sh build          # stage bin-kvm3, patches 0001-0010, keymap
bash Scripts/cm3588.sh preflight && bash Scripts/cm3588.sh p1 && bash Scripts/cm3588.sh p2
bash Scripts/cm3588.sh p3 && bash Scripts/cm3588.sh p4 --reboots 2
python3 Scripts/cm3588_viewer.py --launch         # on the desktop session of the CM3588 (shows p3/p4 over VNC)
PYTHONPATH=$PWD/Local/py python3 -B Tests/kvm_gicv3.py --bundle . --qemu-img Local/k706-qemu/bin-kvm3/qemu-img
```

Since 28 December 2026 the digests of the firmware files are not in the repository: `verify` and every phase read
them from the private file `Local/firmware-digests.json` (`Scripts/known_digests.py`) and stop when it is missing.
A bundle deployed earlier does not contain it: copy it once from `Local/` of the lab PC to `Local/` of this
checkout.

A clean KVM disk: `bash Scripts/cm3588.sh p4 --guest-reset stop --save-state kvm3-clean-1` boots, runs the
probes, restarts the guest cleanly and keeps the run's disk layer as state `kvm3-clean-1` (accepted only from a
passing p4 whose guest stopped itself). Later phases take `--state kvm3-clean-1`.

Each phase needs the previous one passed with the same settings and commit. A p4 report lists the boot table,
`guest_input` (the two taps sent through VNC) and every check; the receipt
`Local/k706-qemu/runs/kvm3-<ns>-p4.zip` holds the console, mmio.log and the persistent logcat of the run overlay.

## Manual session (watch)

A session that stays on for a person at the CM3588: the same KVM profile and settings as p4 (identity included
with `--identity auto`), the radio's screen and touch on the loopback VNC, and only console probes that report
progress (`boot_completed`, launcher in front, identity digests). Nothing is tapped, restarted or ended for you.

For a person at the CM3588's monitor, from SSH or a terminal of its desktop, `Scripts/radio.sh` does all of it:

```bash
cd /mnt/nvme/android-OS-K706
bash Scripts/radio.sh start      # VM in the background (kvm3-clean-1) + only the radio's screen, full monitor
bash Scripts/radio.sh restart    # stop, then start again from the unchanged disk state
bash Scripts/radio.sh stop       # VM off (receipt written) and viewer closed
bash Scripts/radio.sh status     # on or off, boot_completed and launcher times; 'viewer' reopens the screen
```

`K706_STATE=<state>` chooses another approved disk state; options after `start` go to `cm3588.sh watch`. The
viewer opens before the VM boots, so the whole boot is seen, and shows a note while there is no picture. The same
by hand:

```bash
cd /mnt/nvme/android-OS-K706
bash Scripts/cm3588.sh watch --state kvm3-clean-1     # launcher after about 1 min; without --state: approved disk
python3 Scripts/cm3588_viewer.py --launch --screen-only    # second terminal or SSH; without: dashboard
bash Scripts/cm3588.sh stop                           # or Ctrl+C in the first terminal
```

- Gate: a passing p4 with the same settings (state, identity, RAM, CPUs, DPU rate…), on the same commit or on one
  that differs from it only in files outside the run (`Documentation/`, `*.md`, the viewer and its tests,
  `Scripts/radio.sh`). Otherwise run the chain first.
- Viewer: `--screen-only` (key S switches) shows only the radio's screen, scaled to the monitor (1280x720 to
  1920x1080); the dashboard keeps console and boot milestones beside a smaller picture. `--launch` starts it with an
  interpreter that has Tk, Pillow and gi (`/usr/bin/python3` on the CM3588): the `python3` of the conda
  installation on PATH lacks Pillow, so the picture could only be shrunk by whole factors (640x360), and gi, so the
  desktop blanked the monitor. The picture of a VM that has stopped is cleared, never shown again at the next start.
- Input: a click on the picture in the viewer is a touch at that point (VNC pointer -> touch bridge ->
  `k706-touchd`). There is no HOME or BACK key: the back arrow of the QF status bar (top right) goes back.
- End: Ctrl+C, `bash Scripts/cm3588.sh stop`, or `--seconds N` (default and maximum 14400 s). The launcher stops
  the guest, writes the receipt `Local/k706-qemu/runs/kvm3-<ns>-watch.zip` and the report
  `Local/cm3588/<ns>-watch/report.json` (status DONE or FAIL, never PASS: a session is not a test). From SSH, start
  it detached: `setsid nohup bash Scripts/cm3588.sh watch --state kvm3-clean-1 > Local/cm3588/watch.out 2>&1
  < /dev/null &`. Without `setsid`, closing the SSH window ends the session as Ctrl+C does (the launcher treats
  SIGHUP like SIGINT, also under `nohup`).
  The report gives `ended_by`, the boot table, `identity_reported` (null until the guest has printed the identity
  digests, after `boot_completed`) and `overlay_area_white` of the last scan-out.
- Screen on another computer: `ssh -L 5900:127.0.0.1:5900 pi@<CM3588>` and a VNC viewer (for example TigerVNC) on
  `localhost:5900`. QEMU's VNC server is shared and listens on the CM3588's loopback only; a click is a touch. The
  automation key of this testbench is `restrict`ed in `authorized_keys` (no forwarding), so the tunnel needs another
  login; `sshd` itself does not forbid forwarding.
- Console: after the last probe the guest console keeps kernel messages up to KERN_WARNING (`dmesg -n 5`); the
  permissive SELinux audit records would otherwise fill it at 15–45 KiB/s. The kernel log keeps every message.
- Disk: each session writes only its own new run overlay; the next one starts again from the unchanged state, so
  changes made in a session are not kept. Overlay, console log and receipt of each session stay in
  `Local/k706-qemu/runs` (a few hundred MB for a short session) until removed by hand.
- A guest restart chosen in Android resets the machine as on the radio (`--guest-reset reboot`, default);
  `--guest-reset stop` ends the session there instead.

Verified on 22 December from `kvm3-clean-1` with the identity file: session 1797958463596520671-watch (a849322),
`boot_completed` 53.4 s, launcher 58.2 s, identity reported, overlay area 0.0, ended 6 s after
`cm3588.sh stop` with status DONE; session 1797958624609380527-watch, SIGINT to the process group of the launcher
(what Ctrl+C sends) ended it in 6 s; session 1797960000406915858-watch (cbfeedf), `boot_completed` 53.6 s,
launcher 56.0 s, identity reported, overlay area 0.0, console 3 B/s after the last probe (about 15 KiB/s before),
stop file removed at the end.

On 22 December the CM3588 was switched off during the p4 of the chain at 9a555af. On 23 December, at a036120
(9a555af plus documentation): chain from `kvm3-clean-1` preflight 1798017584918297271, p1 1798017600683882112, p2
1798017673783248686, p3 1798017703065847893, p4 1798017756905344952 PASS 45/45 (boots 53.8 / 57.8, 53.4 / 57.5,
54.5 / 57.5 s, overlay area 0.0). Then `bash Scripts/radio.sh start` from SSH: session
1798018120699001333-watch, `boot_completed` 54.4 s, launcher 58.2 s; the viewer ran under `/usr/bin/python3`
with Pillow, full screen 1920x1080, layout `radio`, picture 1920x1080 at 0,0, screen blanking inhibited; a capture
of its window shows the QF launcher filling the monitor without the activation overlay.
