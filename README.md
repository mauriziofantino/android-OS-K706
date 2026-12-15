# ROCO K706 NEXT

Development target: **a modern Android product on the original non-FYT K706 (UIS7862S/UMS512)**. The virtual machine, MCU harness and optional Pi are engineering instruments. There is **no flashable product**. The physical head unit and captured reference material must stay untouched.

Read `CHATGPT_HANDOFF.md` for the session outcome, `PROJECT_STATUS.md` for active work and `Documentation/ARCHITECTURE.md` for the interface contract and decision records. The main gate ledger is `Documentation/MILESTONES.md`.

## Use the already staged Windows bench

Open a normal PowerShell terminal. No execution-policy change, administrator permission, ADB, Docker, WSL or physical USB device is required. Use CPython **3.11 x64**; do not substitute a different major/minor for the locally pinned wheels.

```powershell
$documents = [Environment]::GetFolderPath([Environment+SpecialFolder]::MyDocuments)
$project = Join-Path $documents 'Android Radio Virtualization'
$dev = Join-Path $project 'ROCO_K706_Development'
Set-Location -LiteralPath $dev
python -B -V
python -B Tests\run.py
python -B Testbench\lab.py
```

The web server listens on **http://127.0.0.1:8706/** only while it runs. Ctrl+C stops it. Choose simulated ACC, then volume, mute, tuning or faults. The strict and alias reset buttons run the original MCU in Unicorn separately. Trace and boot panes show recorded evidence. Reopening the panel does not start Android, an emulator VM or a production endpoint. No server is left running by the first session.

The session ZIP is a **single-writer** log. Run the following commands sequentially, not concurrently. Keep memory headroom for the 1 GiB guest; postpone if the host is under memory pressure.

```powershell
python -B Scripts\verify.py
python -B BSP\contract.py
python -B Emulation\arm64.py
python -B MCU\qf05.py strict
python -B MCU\qf05.py alias --halt 0x08003920
python -B MCU\qf05.py alias
python -B MCU\qf05.py lab --steps 3600000
python -B MCU\qf05.py blank --steps 4000000
python -B MCU\qf05.py nvm --steps 4200000
python -B MCU\qf05.py passive --steps 5200000
python -B MCU\qf05.py adc --steps 3550000
python -B Automotive\qf.py tx 'FF FD FE 03 01 10 00 11 FF'
python -B Scripts\android.py
python -B Tests\run.py
```

Expected stops and limits are in `Documentation/MCU_EMULATION_STATUS.md`. A normal MCU experiment exit is **not** a serial handshake. The ARM64 smoke target requires clean poweroff and Binder protocol 8. It runs a diagnostic ELF, not Android. Each fresh invocation creates new guest RAM. Inspect `Local/Session.zip` for serial, CPU, artifact, API and test receipts. No debugger or guest network listener is automatically enabled.

## Recreate on a separate, approved clean development checkout

Keep the same sibling read-only reference directories and the two pre-existing local OTA inputs at `Android/Firmware_History/{2023,2026}/update.zip`. These files and all other proprietary material are excluded from Git. Use only authorized local copies, **never** copy or check private firmware into a repository. Scripts anchor outputs to this development checkout. Do not replace the active Local directory or rerun create-only scripts over existing outputs.

Requirements: CPython 3.11 x64 with pip, Git, existing 7-Zip reader, Android Studio JBR, Android SDK build tools 36.0.0 and API 35 stubs. Pin receipt in `Documentation/TEST_RESULTS.md`. The first three preparation commands fetch only pinned public tools and GKI, under roughly 300 MB transfer. They do not install QEMU or change system Python. A clean workspace should have at least 25 GiB free for extraction, temporary files and tools. Reserve a separate authorized Linux workspace for AOSP.

```powershell
python -B Scripts\prepare.py wheels
python -B Scripts\prepare.py kernel
python -B Scripts\prepare.py qemu
python -B Scripts\verify.py
python -B Scripts\firmware.py
python -B Scripts\inventory.py
python -B Scripts\link.py
python -B Scripts\reconcile.py "$HOME\Downloads\analysis\analysis"
python -B BSP\contract.py
python -B Emulation\storage.py
python -B Emulation\arm64.py
python -B Scripts\android.py
python -B MCU\qf05.py passive --steps 5200000
python -B Tests\run.py
```

The basis for `Scripts/reconcile.py` is the existing legacy study, not an OEM program; pass its actual directory if it resides elsewhere. The **first-session** archive additionally contains the pre-edit baseline; a clean rerun cannot retroactively prove those timestamps. Optional public-source verification: `python -B BSP\contract.py --fetch-pins` fetches individual pinned public files, not a complete BSP. Normal runs need no network.

## Organization and limitations

- `Automotive`: Java interface/codec, Soong declaration and Python reference vectors. No dependency on Pi or QEMU.
- `BSP`: filtered hardware contract and pinned external file hashes. No product kernel binary.
- `MCU`: isolated application CPU experiment. `Emulation`: diagnostic kernel boot and synthetic disk generation. Do not conflate the two CPU architectures.
- `Testbench`, `Tests`, `Scripts`: local UI, regression and reproducible static analysis. `Documentation`: requirements, tasks, risk, evidence, matrices and decisions.
- `Local`: excluded private staging. `Firmware.zip` stores named images and reports; `Inventory.zip` stores the catalog. `geometry.qcow2` is the empty base. Keep the base and overlay together; no real partition sectors or key material are included. Use a new disposable generation for reset, not deletion of arbitrary working disks. The tested reset is entirely within the storage test's scratch folder.
- Captured firmware, original tool scripts, calibration, identity, AVB data and private logs stay outside Git. No remote is configured. Always review the index before a local commit. Never run original binaries as Windows code.
