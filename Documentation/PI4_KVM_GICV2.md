# A10_EMU su Raspberry Pi 4 con KVM e GICv2 (SPERIMENTALE)

Branch `experimental/pi4-kvm-gicv2`, partito dal commit `9f95007a692c8375ebbc0b4bfa96f0197ceafd31`
(checkpoint 3p di `main`). Non unito a `main`. Profilo: **`A10_EMU_PI4_KVM_GICV2`**, mai STOCK.
Nessuna operazione sull'autoradio fisica.

**Stato: implementato e provato su Windows con TCG; NON ancora provato con KVM sulla Raspberry.** Nulla di
quanto segue va considerato verificato con KVM/GICv2 finché le fasi P0–P5 non sono state eseguite sulla
Raspberry Pi 4.

## Prima prova, senza firmware né compilazione K706

Sulla Pi 4 con Linux ARM64, Python 3 e `/dev/kvm` accessibile all'utente, usa `qemu-system-aarch64`
di sistema (per esempio dal pacchetto `qemu-system-arm` su Raspberry Pi OS/Debian).
Dal clone del ramo Pi, anche via SSH:

```bash
bash Scripts/pi4_kvm.sh host-smoke
```

La prova inizializza `virt` con GICv2 e quattro vCPU KVM, verifica via QMP che KVM sia attivo e che
la VM sia in pausa, poi la chiude. Nessuna rete, nessun disco, nessun codice guest eseguito e nessun
ripiego su TCG. Se passa, compila il QEMU del progetto e lancia `smoke` per ripetere la prova sulla
macchina `k706`. Solo dopo passa a `preflight` con il bundle e poi al boot Android 10.

## Perché serve una variante GICv2

Il BCM2711 della Pi 4 ha un GIC-400 (GICv2). KVM su quell'host offre solo il vGIC v2: `gic-version=3` viene
rifiutato sia in kernel (`KVM does not support GICv3 emulation`) sia con `kernel-irqchip=off` (prove
dell'utente con la macchina `virt`). La macchina `k706` usa il GICv3 degli indirizzi originali, quindi su Pi 4
serve una variante GICv2 della sola macchina di banco. Il kernel originale 4.14.133 contiene entrambi i driver
(`CONFIG_ARM_GIC=y`, `CONFIG_ARM_GIC_V3=y`; nei kallsyms del binario originale `gic_of_init` compare due volte e
la stringa `arm,gic-400` è presente) e non ha il supporto GICv2m (nessun simbolo `gicv2m`).

## Cosa cambia (rispetto al checkpoint 9f95007)

| Elemento | File | Modifica |
|---|---|---|
| Macchina | `Emulation/QEMU/src/hw/arm/k706.c` | proprietà `gic-version` (3 predefinito, 2 sperimentale). Con 2: GICv2 di QEMU (`arm_gic` con TCG, vGIC in kernel tramite `kvm-arm-gic` con KVM, come la macchina `virt` di QEMU 11.1.4), distributore 0x12000000 (4 KiB), interfaccia CPU 0x12010000 (8 KiB, dentro la finestra GIC originale, non usata da altri nodi), nessun redistributore, nessuna estensione di sicurezza o virtualizzazione, nessun interrupt di manutenzione (il segnale `gicv3-maintenance-interrupt` è collegato solo con GICv3). Rifiuti espliciti: `gic-version` diverso da 2/3, `gic-version=2` con `el3=on` (il monitor EL3 scritto dal progetto programma l'interfaccia GICv3 sicura), più di 8 CPU. Sotto KVM la PMU delle vCPU è spenta (il DTB derivato disabilita `/pmu`; KVM rifiuta `KVM_RUN` se la PMU è richiesta ma non inizializzata) — vale anche per KVM con GICv3 |
| DTB | `Emulation/stock.py` (`k706_gicv2_node`, `k706_kvm_cpu_ids`, `check_k706_dtb`) | solo per il profilo: il nodo `/interrupt-controller@12000000` diventa `arm,gic-400` con `reg` GICD+GICC; rimossi `redistributor-stride`, `#redistributor-regions` e l'interrupt di manutenzione (PPI 9); conservati nome, phandle, `#interrupt-cells = 3` e tutti gli specificatori SPI/PPI originali (stessa numerazione e stessi flag; il driver 4.14 ignora il byte della maschera CPU delle PPI). Il figlio `v2m@0` resta disabilitato com'è (il kernel non ha GICv2m). Con KVM: i nodi CPU `cpu@N00` diventano `cpu@N` con `reg = N`, perché KVM assegna MPIDR Aff0 = indice della vCPU (QEMU lo rilegge e non può sceglierlo) e il PSCI di KVM cerca il bersaglio di `CPU_ON` con quel valore |
| Validazione | `check_k706_dtb` | contratti separati `STOCK/GICv3`, `A10_EMU/GICv3`, `A10_EMU/KVM/GICv2`, `A10_EMU/TCG/GICv2`; ogni corsa valida il proprio DTB prima di avviarsi. Il contratto dell'hardware originale (`BSP/k706_board.c`, `k706_preflight`, solo GICv3 sul DTB originale) è invariato e non indebolito |
| Avvio | `Emulation/stock.py` | `--gic-version 2` (solo A10_EMU; rifiutato per STOCK, con EL3, con più di 8 CPU), `--vnc 127.0.0.1:N` (solo loopback, per un tunnel SSH); la ricevuta registra `gic_version`, `profile_variant`, `dtb_profile`, e il descrittore demo `gic_version` e `accel`. Nessun ripiego automatico su TCG: `--accel kvm` passa un solo `-accel kvm` |
| Benchmark | `Emulation/bench.py` | `--gic-version`, `--dpu-refresh-hz` |
| Compilazione | `Emulation/QEMU/build-unix.sh` | `K706_SDL=0` (senza finestra), `K706_VNC=1` (server VNC), al massimo 2 job su host con meno di 6 GiB di RAM |
| Avvio progressivo | `Scripts/pi4_kvm.sh` | fasi `preflight`, `p1`, `p3`, `p4`, monitor dell'host (carico, RAM, swap, temperatura, throttling) |
| Test | `Tests/run.py` | `Pi4GicV2SourceTests` (pubblici) e `Pi4GicV2LabTests` (privati: DTB dal DTB originale, registri GIC del QEMU sperimentale con qtest, rifiuti) |

Il DTB derivato predefinito (GICv3, senza KVM) è identico byte per byte a quello del checkpoint 9f95007
(verificato: stesso SHA-256); il DTB originale resta invariato (impronta nel registro privato).

## Rischi noti prima della prova su Raspberry

1. **Accessi MMIO senza sindrome (ISV=0).** Con KVM un accesso ai registri emulati fatto con LDP/STP o
   istruzioni SIMD non è decodificabile; QEMU inietta un abort nell'ospite. Da cercare nel registro del kernel
   (`Unhandled fault`, `SError`) soprattutto nei driver DPU/GSP/SDHC.
2. **CPU host.** L'ospite vede un Cortex-A72 (MIDR dell'host), non A55/A75; frequenza del contatore 54 MHz.
3. **Tempi.** Lo strato A10_EMU `a2d954a5` contiene i moltiplicatori 20× (Watchdog, PermissionController) pensati
   per TCG: sotto KVM allungano solo i limiti e non cambiano il comportamento finché non c'è un blocco reale;
   uno strato con moltiplicatori 1 va preparato su Windows (`stock.py --adapt ... --watchdog-multiplier 1
   --permctrl-multiplier 1`) se la prova lo giustifica.
4. **RAM.** 3,5 GiB liberi sull'host: ospite 2048 MiB (gli adattamenti A10_EMU registrano `system_server_lowmem` a
   2 GiB su TCG), più QEMU e l'emulatore MCU (Unicorn) in Python.
5. **MicroSD.** Overlay e stati scrivono sulla microSD: la latenza eMMC dell'ospite ne dipende (misura P5).
6. **AArch32 nell'ospite.** L'host la supporta (`32-bit EL0 Support`); nell'ospite va dimostrata eseguendo un
   ELF32 originale (`/system/bin/dhcpcd --version`) e osservando i servizi a 32 bit (`zygote_secondary`, HAL audio).
7. **Snapshot.** Nessuno snapshot RAM/dispositivi TCG va trasferito: sulla Pi si parte da uno stato disco.

## Trasferimento (Windows → Raspberry)

Il pacchetto portabile `Local/bundle-macos` (stato disco `a10emu-start-a2d954a5`, catena con percorsi relativi,
file di avvio, programmi ospite compilati, settori GPT, archivio QF05; circa 4,7 GB) serve anche alla Pi. Contiene
firmware proprietario: solo uso privato, mai su GitHub. In PowerShell sul PC:

```powershell
$K = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Android Radio Virtualization\ROCO_K706_Development'
$PI = 'utente@indirizzo-della-pi'    # sostituire con il proprio utente e host SSH
$REPO = '~/android-OS-K706'          # cartella del clone sulla Raspberry (adattare se diversa)
ssh $PI "mkdir -p $REPO/Local && df -h $REPO"
scp "$K\Local\bundle-macos\k706-bundle.json" "${PI}:$REPO/"
scp -r "$K\Local\bundle-macos\Local\*" "${PI}:$REPO/Local/"
```

Spazio sulla microSD: pacchetto ~4,7 GB, sorgenti e build QEMU ~2,5 GB, overlay di prova 1–4 GB: circa 10 GB
dei 22 liberi.

## Compilazione sulla Raspberry

```bash
cd ~/android-OS-K706
git fetch origin
git switch -c experimental/pi4-kvm-gicv2 --track origin/experimental/pi4-kvm-gicv2   # oppure: git switch experimental/pi4-kvm-gicv2
git log -1 --oneline
sudo apt install build-essential ninja-build pkg-config libglib2.0-dev libpixman-1-dev libfdt-dev \
  python3-venv python3-pip xz-utils curl patch
K706_SDL=0 K706_VNC=1 K706_JOBS=2 bash Emulation/QEMU/build-unix.sh bin-gicv2     # 1-2 ore sulla Pi 4
python3 -m venv Local/venv
Local/venv/bin/pip install --target Local/py unicorn==2.1.4 capstone==5.0.6 pyelftools==0.32 brotli==1.2.0 lz4==4.4.5
python3 Scripts/k706_bundle.py verify --bundle .
```

Il QEMU di sistema (10.0.13) non contiene la macchina `k706`: si usa solo quello compilato in
`Local/k706-qemu/bin-gicv2/`.

## Avvio progressivo e diagnostica

```bash
bash Scripts/pi4_kvm.sh smoke              # K706 GICv2/KVM in pausa, senza firmware
bash Scripts/pi4_kvm.sh preflight          # P0: host, smoke K706 e verifica obbligatoria del bundle locale
bash Scripts/pi4_kvm.sh p1                 # P1/P2: 240 s di boot del kernel originale (GICv2, timer, PSCI, 4 CPU, eMMC)
bash Scripts/pi4_kvm.sh p3                 # P3: 1200 s, init, servizi nativi, prova AArch32, zygote, SurfaceFlinger
bash Scripts/pi4_kvm.sh p4                 # P4: fino a 4 ore, framework e launcher; VNC su 127.0.0.1:5900
```

Registri: `Local/pi4-logs/<fase>-<ora>.log` (uscita di `stock.py`, con il token della ricevuta), `.host.log`
(carico, RAM, swap, temperatura, `vcgencmd get_throttled` ogni 30 s); registro console ospite in
`Local/k706-qemu/runs/pi4-<fase>.console.log`; ricevute in `Local/S3.zip`. Variabili: `K706_SMP`, `K706_MEM`,
`K706_DPU_HZ`, `K706_STATE`, `K706_STAGE`.

Cosa cercare in P1 (`grep -E 'psci|CPU[0-9]: Booted|smp:|arch_timer|GIC|second stage|panic|Unhandled' `):
`psci: PSCIv1.x detected`, `CPU1..3: Booted secondary processor`, `arch_timer: ... running at 54.00MHz`,
`init second stage started`; nessun `Unhandled fault`, `SError` o `rcu_sched detected stalls`.
In `/proc/interrupts` (P3) le righe devono mostrare `GIC-0` invece di `GICv3`.

Schermo da Windows (P4): `ssh -N -L 5900:127.0.0.1:5900 utente@indirizzo-della-pi`, poi un client VNC su
`localhost:5900`. Il mouse arriva all'ospite tramite `touch-bridge`; da verificare.

## Matrice

| Verifica | Windows TCG | Raspberry Pi 4 KVM |
|---|---|---|
| Compilazione `bin-gicv2` (MSYS2) | PASS (exe `b1a49669…ed45`) | NOT TESTED (`build-unix.sh`) |
| GICv3 resta predefinito (sorgente, argv, DTB identico) | PASS | — |
| Registri GICv2/GICv3 del modello (qtest: `GICD_TYPER` 288 IRQ/4 CPU, `GICC_IIDR` arch 2, `GICD_PIDR2` arch 3) | PASS | — |
| Rifiuti (`gic-version=4`, `gic-version=2` con EL3, 9 CPU, STOCK, VNC non loopback) | PASS | NOT TESTED |
| Smoke QMP senza firmware (`virt`, poi `k706`) | Risposte QMP simulate nei test pubblici | NOT TESTED |
| DTB GICv2/KVM derivato e validato, originale invariato | PASS | — |
| Kernel originale con GICv2: PSCI, 4 CPU, timer (PPI 27 su `GIC-0`), eMMC (SPI 42), IPI, second-stage init, zygote, SurfaceFlinger | PASS con TCG (`E-GICV2-TCG`, ricevuta `a10emu/k706-1797854138412675800/`) | NOT TESTED |
| vGIC v2 in kernel, MPIDR KVM, PSCI di KVM | — (solo KVM) | NOT TESTED |
| Esecuzione AArch32 nell'ospite | PASS con TCG (`dhcpcd --version` rc 0; CPU emulata, non indicativo per KVM) | NOT TESTED |
| Framework, launcher, VNC, prestazioni | NOT TESTED | NOT TESTED |
