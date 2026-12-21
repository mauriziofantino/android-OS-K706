# A10_EMU_KVM_GICV3 on the CM3588 — checkpoint 21 December 2026

Branch `experimental/cm3588-kvm-gicv3` (from `main` 9f95007; independent of `experimental/pi4-kvm-gicv2`).
Host: FriendlyElec CM3588 (RK3588: 4x Cortex-A76 + 4x Cortex-A55, no FEAT_S2FWB), Ubuntu 24.04,
kernel 6.1.99, 16 GiB, NVMe at `/mnt/nvme`. QEMU 11.1.4 with the K706 patch series, stage `bin-kvm3`.
Guest: original K706 kernel, ramdisk and runtime DT (unchanged), A10_EMU disk state `a10emu-start-a2d954a5`,
4 vCPUs pinned on host CPUs 4-7, 6143 MiB, in-kernel VGICv3. Nothing here is STOCK and no firmware is in Git.

## Where it stands

| Evidence | Result |
|---|---|
| preflight 1797867753177312081 (commit ebb9bce) | PASS |
| p1 1797867765413542511 (commit ebb9bce) | PASS: kernel, PSCI over HVC, 4 vCPUs, GICR affinity, arch timer 24 MHz, no NISV |
| p2 1797867840966935998 (commit ebb9bce) | INCOMPLETE: the 120 s window ended inside e2fsck of userdata (see below) |
| observation 1797870296589294388 (commit b262533, QEMU exe b2461c24…) | eMMC, init, /data, zygote, SurfaceFlinger, DPU modeset, **original bootanimation shown over VNC**; halted at 626 s by a vendor reboot request |

Observation runs use the p4 command of `Scripts/cm3588.py` with a long window and a `kvm3-<ns>-watch`
overlay; they are outside the phase gates and are not phase results. p2–p4 still have to pass as phases.

Guest times of the observation run (TCG run10 on Windows in brackets):

| Milestone | Guest time |
|---|---|
| all four vCPUs (SMP) | 0.16 s |
| init second stage | 5.05 s (TCG 16–28 s) |
| `random: crng init done` | 222 s (TCG 230 s) |
| e2fsck of userdata returned | 405 s (TCG 487 s) |
| zygote started | 426 s |
| surfaceflinger started | 448 s |
| bootanim `running` (console probe) | by 587 s |
| `sys.powerctl=reboot,shell` | 616.6 s |

## Causes found and fixed today

1. **Secondary vCPUs and VGICv3 (81f8159).** With `el3=off` only CPU0 was reset; the secondaries kept
   ICC_SRE_EL1 = 0 and KVM refused the VGICv3 state (KVM_SET_DEVICE_ATTR EINVAL). `k706_el1_reset` resets
   every vCPU under KVM before the GIC state is put; secondaries stay powered off until PSCI CPU_ON.
2. **No partition table under KVM (123732b).** QEMU's device models read and write guest RAM through
   cacheable host mappings; without FEAT_S2FWB a non-cacheable guest mapping can see stale lines. The eMMC
   ADMA2 descriptors were read stale: `mmcblk0` without `p1 … p46`, first stage init could not find
   `super`/`metadata`. The derived KVM DT marks `/soc` `dma-coherent` (checked by `validate_tree`); kernel
   and drivers are unchanged. With it: partitions at 0.7 s, second stage at 5 s.
3. **VNC refused (89da9d6).** A build without xkbcommon needs `keymaps/en-us`; `build-unix.sh` stages it
   (hash in the build receipt) and `stock.py` passes `-L <stage>` with `--vnc` on KVM.
4. **DPU scan-out coherency (89da9d6, 6d67b65).** Under KVM on aarch64 Linux the DPU model maps each page
   it scans (IOMMU entries and layers) and runs DC CIVAC before reading it, so write-combine guest buffers
   are not shown from stale host lines. TCG keeps `address_space_read`.
5. **Display never initialised (91dd0aa, patch 0008).** The original `dpu_init` writes PANEL_SIZE and
   BLEND_SIZE (0x20/0x24) with one STP. A pair has no instruction syndrome: KVM exited with NISV, QEMU
   injected an external abort and SurfaceFlinger's first commit stayed stuck. Patch 0008 decodes STP, LDP,
   LDPSW, STNP and LDNP on general registers, performs both MMIO accesses in order with writeback and steps
   the PC; anything else keeps the logged abort without the synced registers undoing it. Seen in the run:
   `emulated STP 2x32` at 0x20300020 and 0x20300008. `stock.kvm_nisv()` counts emulated pairs apart; only
   aborted NISV fail a run.
6. **Bootanimation (123732b, ebb9bce).** W-47 B `bootanim-off` was a TCG measure. KVM runs comment its rc
   line in the fresh run overlay (one byte; read back; every other allocated byte compared with the
   backing), so `debug.sf.nobootanimation` stays unset as in the original firmware. `--bootanimation off`
   keeps W-47 B. p3/p4 probe `K3_BOOTANIM` and check it. Logical partitions are mapped across all LP
   extents (vendor has several).
7. **Viewer (123732b … this commit).** `Scripts/cm3588_viewer.py` shows, full screen on the CM3588 desktop,
   the console mirror with boot milestones, the radio screen from QEMU's loopback VNC (shared session;
   mouse forwarded) and the phase report; it only reads. The 720x1280 panel is turned 90° counter-clockwise
   as on the radio (QF composes with `persist.sys.qf.sf.hwrotation=90`); `O` toggles. Start from SSH:
   `python3 Scripts/cm3588_viewer.py --launch`, stop with `--stop`.

## Open issues, in order

1. **Entropy wait, about 210 s.** e2fsck (and every early `getrandom()` caller) blocks until crng init.
   The original kernel has no hw_random driver, no `rng-seed`, no `random.trust_cpu`; per-CPU timer
   interrupts (percpu_devid) feed no entropy, so `nohz=off` (b262533) changed nothing and was removed.
   Candidates: an early interrupt source the original kernel already handles, or a seed path it supports.
2. **Forced e2fsck of userdata, about 180 s after crng init.** The start state was saved with userdata not
   cleanly unmounted (`fs_mgr` forces `-f`). A KVM state after a clean shutdown would avoid it; `stock.py`
   currently treats a stopped KVM guest as an error, so this needs an explicit, gated clean-poweroff path.
3. **Vendor rescue reboot at 616.6 s.** `system_rescue` (original vendor service) requested
   `reboot,shell` while the boot was not complete; the k706 machine has no reset model, so the kernel
   printed `Reboot failed -- System halted`. With the two waits above the boot does not complete in time.
4. **Phase windows.** p2 (120 s) and p3 (420 s) are shorter than the current path to SurfaceFlinger.
5. **Rotation for touch.** VNC runs could use `sprd-dpu-r4p0.console-rotation=90` (as `Emulation/demo.py`)
   so that pointer coordinates are the logical 1280x720 display the touch-bridge expects.
6. **Audit flood.** Permissive SELinux denials (`audit: backlog limit exceeded`) fill the console; each
   console byte is an MMIO exit under KVM.
7. **Linux public tests.** `Tests/run.py --public` on the CM3588 has two pre-existing Windows-only
   failures (`ctypes.windll`, abbreviated layer name); 57/57 on Windows.
8. Unchanged from before: full Pi 4 regression of 69d77f3 and the follow-up of the Windows TCG run 10.

## Reproduce on the CM3588

```bash
cd /mnt/nvme/android-OS-K706
git switch experimental/cm3588-kvm-gicv3
K706_JOBS=7 bash Scripts/cm3588.sh build          # stage bin-kvm3 with patches 0001-0008 and the keymap
bash Scripts/cm3588.sh preflight && bash Scripts/cm3588.sh p1
python3 Scripts/cm3588_viewer.py --launch         # on the desktop session of the CM3588
python3 -B Tests/kvm_gicv3.py --bundle . --qemu-img Local/k706-qemu/bin-kvm3/qemu-img
```

Observation run with display (outside the gates): build the p4 command with
`Scripts.cm3588.make_command(cli(['p4', '--seconds', '1800']), 'kvm3-<ns>-watch.qcow2')` and run it; the
receipt is `Local/k706-qemu/runs/kvm3-<ns>-watch.zip`, the console `…-watch.console.log`.
