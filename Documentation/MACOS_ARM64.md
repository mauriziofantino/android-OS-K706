# Banco K706 su macOS Apple Silicon e Linux ARM64

Stato: **preparato, non ancora eseguito su un Mac o su un host ARM64.** Tutto ciò che segue è stato verificato su
Windows (compilazione, percorso di avvio senza EL3 con TCG, inventario del firmware) o letto nei sorgenti di
QEMU 11.1.4; le prove su macOS/Linux ARM64 restano da fare (W-49). Nessuna operazione sull'autoradio fisica.

## In breve

| Host | Acceleratore | Fedeltà rispetto al banco Windows | Note |
|---|---|---|---|
| Windows x86-64 | TCG | riferimento | stato attuale |
| macOS Apple Silicon | TCG | completa (stesso modello CPU Cortex-A55, EL3 autorizzato, 32 bit) | velocità da misurare |
| macOS Apple Silicon | HVF | **parziale**: i core Apple non eseguono codice AArch32 | quasi nativa per i processi a 64 bit |
| Linux ARM64 con KVM e GICv3 | KVM | completa se i core eseguono AArch32 a EL0 (Neoverse N1: Ampere Altra, AWS Graviton2) | quasi nativa |
| Raspberry Pi 4/5 | KVM | richiede un DT con GICv2 (il GIC-400 non offre GICv3) | deviazione da autorizzare |

**Il limite di HVF è strutturale, non del modello.** Apple M1–M4 non hanno AArch32. L'inventario del firmware
originale (`Scripts/abi_inventory.py`) trova 25 servizi init con eseguibile ELF a 32 bit, 18 dei quali non sono `disabled` e
partono con la loro classe: `zygote_secondary`, l'HAL audio (`android.hardware.audio@2.0-service`), `mediaserver`,
`cameraserver`, `mediadrmserver`, gli HAL camera/DRM/OMX/CAS, i demoni Bluetooth QF `gocsdk_lt` e `gocsdk_zj`,
`connmgr` (Wi-Fi/BT), `engpc`, `factorytest`. Undici APK hanno solo librerie a 32 bit, tra cui `QF_CarSettings`.
Con HVF questi processi non possono essere eseguiti (exec format error) e init li riavvia in ciclo. Restano a 64
bit system_server, zygote64, `QF_Framework` (anche `libmcuserialport.so` arm64, il percorso MCU), i launcher QF
(nessun codice nativo), SurfaceFlinger, HWC e gralloc a 64 bit. HVF è quindi adatto a: misure, Android 16
(build solo 64 bit), prove mirate dei servizi QF a 64 bit; non a una baseline A10_EMU equivalente. Per quella
servono TCG oppure KVM su core con AArch32.

## Cosa è stato preparato

| Elemento | File | Stato |
|---|---|---|
| Macchina `k706` senza EL3 (`-machine k706,el3=off`) | `Emulation/QEMU/src/hw/arm/k706.c` | compilata su Windows (`bin-el1`); kernel originale avviato con TCG fino al second-stage init |
| Opzioni `--accel tcg|hvf|kvm`, `--no-el3`, `--stop-marker` | `Emulation/stock.py` | implementate; HVF/KVM non provati |
| Compilazione macOS/Linux | `Emulation/QEMU/build-unix.sh` | scritta; da eseguire sul Mac |
| Pacchetto portabile degli stati | `Scripts/k706_bundle.py` | `start-state`, `export`, `verify`; provato su Windows in una copia separata del progetto (E-BUNDLE-BOOT) |
| Benchmark riproducibile | `Emulation/bench.py` | `run`, `report` |
| Inventario ABI | `Scripts/abi_inventory.py` | eseguito sul firmware originale |

### Modalità `el3=off`

Con TCG il banco esegue il monitor EL3 scritto dal progetto (non il `sml` UNISOC). HVF e KVM non eseguono EL3,
quindi la macchina ha una seconda modalità, selezionabile e documentata: nessuna ROM/RAM sicura; PSCI fornito da
QEMU (TCG/HVF) o da KVM sul conduit SMC indicato dal DT originale (`/psci method = "smc"`); le altre chiamate
SMCCC restituiscono −1, come il monitor (`sprd_sip` le tratta allo stesso modo); CPU 0 entra nel kernel a EL1
con x0 = DTB e le altre CPU restano spente fino a `CPU_ON`; GIC senza estensioni di sicurezza; `CNTFRQ` a 26 MHz
solo con TCG (con un acceleratore vale la frequenza dell'host: il nodo `/timer` originale non fissa
`clock-frequency`, quindi il kernel la legge dal registro).

Prova su Windows (TCG, `--no-el3`, stato STOCK `first-boot-scan`): `psci: PSCIv1.1 detected in firmware`,
CPU 1 avviata con PSCI, `GIC system register CPU interface`, `init second stage started` a 17,6 s. Con il
monitor il kernel vede PSCI 1.0: è l'unica differenza osservata nel registro del kernel.

### Rischi da verificare al primo avvio con HVF o KVM

1. **Accessi MMIO senza sindrome (ISV=0).** QEMU 11.1.4 con HVF termina con `assert(isv)` se il kernel accede a un
   registro con LDP/STP o istruzioni SIMD; KVM inietta un abort nell'ospite. I driver originali usano in genere
   `readl`/`writel` (sindrome valida), ma il driver DPU UNISOC accede ai registri anche tramite strutture: va
   provato. Diagnosi: `-trace hvf_data_abort` (HVF) o il registro del kernel (KVM).
2. **GIC.** La macchina usa il GICv3 emulato da QEMU (HVF: `kernel-irqchip` spento, i registri `ICC_*` sono
   gestiti da QEMU) agli indirizzi originali 0x12000000/0x12040000. Il GIC integrato di HVF (macOS 15) è fisso agli
   indirizzi della macchina `virt` e non è usabile. Con KVM il vGIC del kernel accetta indirizzi arbitrari.
3. **CPU.** Con HVF/KVM la CPU è quella dell'host (`-cpu host`): registri ID diversi da Cortex-A55/A75; il kernel
   4.14.133 originale non ha errata per i core Apple. Da osservare.
4. **Tempo.** Le misure di boot cambiano per velocità, non per logica: i limiti di tempo fissi di Android 10
   (Watchdog, PermissionController, `system_rescue`) potrebbero non scattare più senza adattamenti.

### Stati e snapshot

- **Stati disco** (qcow2 di eMMC): portabili tramite `Scripts/k706_bundle.py`. Gli strati registrano percorsi
  Windows assoluti; `export` copia lo stato e tutta la catena, riscrive solo il campo di backing in percorsi
  relativi (`qemu-img rebase -u`), dimostra con `qemu-img compare` che il disco visto dall'ospite è identico e
  scrive una descrizione portabile (percorso sotto `Local/`, dimensione e SHA-256 di ogni strato). Gli originali
  non vengono toccati. Il pacchetto contiene anche i file di avvio del firmware, i programmi ospite già compilati,
  i due settori GPT e l'archivio QF05 originale (`Local/raw-subset/`), perché sull'altro host l'archivio di
  backup V3 non c'è, e il registro privato delle impronte `Local/firmware-digests.json`, con cui i programmi
  riconoscono i file del firmware (`Scripts/known_digests.py`).
- **Snapshot completi della macchina** (RAM e dispositivi, demo): riprendibili solo con TCG, con la stessa build
  QEMU e la stessa configurazione della macchina. **Mai** tra TCG e HVF/KVM (modello CPU, EL3 e stato del GIC
  diversi). Su un host accelerato la demo si prepara con un avvio dallo stato disco e uno snapshot nuovo.

## Istruzioni per il collega (macOS Apple Silicon)

Il pacchetto contiene firmware proprietario dell'autoradio: uso privato di ingegneria, non pubblicare né
ridistribuire.

1. Prerequisiti (Homebrew): `brew install ninja meson pkg-config glib pixman dtc sdl2 python@3.12`
2. Copiare il repository e, accanto, la cartella `Local/` del pacchetto (stessa struttura del progetto).
3. Dipendenze Python native nella cartella del progetto:
   `python3 -m pip install --target Local/py unicorn==2.1.4 capstone==5.0.6 pyelftools==0.32 brotli==1.2.0 lz4==4.4.5`
4. Compilare QEMU: `bash Emulation/QEMU/build-unix.sh` (circa 10–20 minuti; risultato in
   `Local/k706-qemu/bin/` con `build-receipt.json`; verificare che `-accel help` elenchi `hvf`).
5. Verificare il pacchetto: `python3 Scripts/k706_bundle.py verify --bundle .`
   Se segnala `firmware-digests.json: missing` (pacchetto esportato prima del 28 dicembre 2026), copiare quel file
   da `Local/` del PC di laboratorio.
6. Benchmark, nell'ordine (ognuno termina da solo a fine misura):
   - `python3 Emulation/bench.py run --state NOME --accel tcg --label mac-tcg`
   - `python3 Emulation/bench.py run --state NOME --accel tcg --no-el3 --label mac-tcg-el1`
   - `python3 Emulation/bench.py run --state NOME --accel hvf --label mac-hvf`
7. Restituire `Local/k706-qemu/bench/*.json`, `Local/S3.zip` (ricevute), `Local/k706-qemu/bin/build-receipt.json`
   e, in caso di errore, l'output del comando.

`NOME` è lo stato di partenza indicato nel pacchetto (`k706-bundle.json`, campo `state`).

## Verifica sperimentale di AArch32 (Mac e server ARM64)

Due limiti diversi, da non confondere:

- **AArch32 a EL0** (processi utente a 32 bit sotto un kernel a 64 bit): è ciò che serve ad A10_EMU (25 servizi
  ELF32 del firmware originale, `zygote_secondary`, APK solo 32 bit). Apple M1–M4 non lo hanno; Neoverse N1
  (Ampere Altra, Graviton2) e Cortex-A72 (Graviton1) sì; Neoverse V1/V2 (Graviton3/4) no.
- **Kernel a 32 bit** (AArch32 a EL1): non serve al progetto (il kernel originale è AArch64) e nessuno degli host
  considerati lo usa.

Verifiche, in ordine:

1. Sull'host Linux: `grep -m1 Features /proc/cpuinfo` mostra `asimd ... ` e, se il kernel lo espone, il campo
   `CPU architecture: 8`; la prova affidabile è eseguire un binario statico armhf
   (`busybox-armv7l --help` deve stampare l'aiuto, non `Exec format error`). Su macOS non esiste una prova host:
   vale la documentazione Apple (nessun AArch32).
2. Nell'ospite, il benchmark `Emulation/bench.py` registra tre marcatori:
   - `aarch32-exec`: codice di uscita di `/system/bin/dhcpcd --version` (ELF32 originale, innocuo; rc 0 o
     l'output di versione indicano EL0 a 32 bit funzionante; `Exec format error`/rc 126 indicano che manca);
   - `aarch32-kernel`: numero di righe `32-bit EL0 Support` nel `dmesg` e il campo `CPU architecture` visto dal
     kernel originale;
   - `services32`: stato init (`running`, `restarting`, ...) di `zygote_secondary`, HAL audio, `media`,
     `cameraserver`, `gocsdk_zj`, `vendor.wcnd` dopo il boot.
3. Interpretazione: con HVF ci si attende `aarch32-exec` fallito e i servizi a 32 bit in `restarting`. I
   risultati HVF si confrontano con TCG **solo** per i processi a 64 bit (system_server, zygote64,
   SurfaceFlinger, `QF_Framework`, percorso MCU `libmcuserialport.so` arm64); il profilo HVF non è mai
   equivalente alla baseline A10_EMU completa. Se i riavvii in ciclo dei servizi a 32 bit disturbano le misure,
   la loro esclusione è una deviazione da autorizzare e da dichiarare, non un'impostazione del banco.

## Server Linux ARM64 con KVM e AArch32 a EL0

Valutazione del 20/12/2026 sui listini pubblici (prezzi on-demand indicativi, IVA esclusa, da riverificare al
momento dell'ordine). Nessun servizio acquistato e nessun firmware trasferito: entrambe le azioni richiedono
l'autorizzazione dell'utente.

| Offerta | CPU | Core / RAM | KVM | AArch32 EL0 | Costo indicativo | Note |
|---|---|---|---|---|---|---|
| AWS `a1.metal` | Graviton1 (Cortex-A72) | 16 / 32 GiB | sì (bare metal) | sì | ~0,41 USD/h | il più economico; core lenti ma senza TCG |
| AWS `c6g.metal` | Graviton2 (Neoverse N1) | 64 / 128 GiB | sì | sì | ~2,18 USD/h | consigliato per velocità |
| AWS `m6g.metal` | Graviton2 (Neoverse N1) | 64 / 256 GiB | sì | sì | ~2,46 USD/h | più RAM |
| Oracle `BM.Standard.A1.160` | Ampere Altra (Neoverse N1) | 160 / 1 TiB | sì | sì | ~3,10 USD/h | sovradimensionato |
| AWS Graviton3/4 (`c7g`, `c8g`) | Neoverse V1/V2 | — | sì | **no** | — | inadatti ad A10_EMU |
| Hetzner Ampere (dedicati) | Ampere Altra | — | sì | sì | — | non ordinabili al momento della verifica |
| Equinix Metal | — | — | — | — | — | servizio chiuso (giugno 2026) |
| VM Azure/Google Ampere | Ampere Altra | — | **no** (niente KVM annidato) | — | — | inadatte |

Predisposizione stimata: avvio dell'istanza in pochi minuti, ~50 GB di disco EBS/blocco (pacchetto 4,6 GB,
compilazione QEMU, overlay e stati), compilazione `build-unix.sh` ~15 minuti, caricamento del pacchetto in
funzione della banda (4,6 GB). Totale tipico 45–90 minuti prima del primo benchmark. Il GIC degli host
Graviton/Altra è GICv3: compatibile con la macchina `k706` (vGIC KVM agli indirizzi originali).

## Linux ARM64 con KVM

Stessi passi con `sudo apt install build-essential ninja-build meson pkg-config libglib2.0-dev libpixman-1-dev
libfdt-dev libsdl2-dev python3-venv` e `--accel kvm` (l'utente deve poter aprire `/dev/kvm`). Verificare prima che
i core eseguano AArch32 a EL0 (il modo affidabile è avviare un binario statico armhf, per esempio
`busybox`) e che il controller sia GICv3 (`dmesg | grep -i gicv3`). Un server esterno richiede l'autorizzazione dell'utente.

## Benchmark

`Emulation/bench.py` usa gli stessi ingressi su ogni host (stato verificato, `-smp 4 -m 2048`, firmware QF05,
stesso script di console) e misura nell'ospite: CPU (`md5sum` di 32 MiB, ciclo shell di 20.000 iterazioni),
latenza del modello eMMC (256 letture da 4 KiB in posizioni sparse) e throughput (16 MiB sequenziali), tappe del
boot (second-stage init, zygote, eventi `boot_progress_*`, `sys.boot_completed`), risposta del framework
(`service list`, `dumpsys activity`, `am start -W` della home); sull'host il tempo reale. I risultati vanno in
`Local/k706-qemu/bench/` e le ricevute in `Local/S3.zip`; `bench.py report` li mette a confronto.
