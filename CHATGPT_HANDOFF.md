# ROCO K706 NEXT · passaggio di consegne

[Guida pubblica](README.md) · [Roadmap](ROADMAP.md) · [Logbook](LOGBOOK.md) · [Stato](PROJECT_STATUS.md) · [Esiti](Documentation/TEST_RESULTS.md)

## Branch sperimentale `experimental/pi4-kvm-gicv2` (21 dicembre 2026)

Partito da `9f95007`; non unito a `main`. Variante GICv2 della macchina `k706` e profilo
`A10_EMU_PI4_KVM_GICV2` per la Raspberry Pi 4 con KVM: vedi `Documentation/PI4_KVM_GICV2.md` (modifiche,
rischi, trasferimento, compilazione, fasi P0–P4, matrice). Provato solo su Windows con TCG; le fasi KVM sulla Pi
sono tutte da eseguire. GICv3 resta il predefinito; STOCK non può usare GICv2.

## Checkpoint 3p · frequenza DPU, GPU dell'host, ARM64, Android 16 (20 dicembre 2026, sera)

**A10_EMU non è STOCK.** Nessuna operazione sull'autoradio fisica. Autorizzazioni dell'utente del 20 dicembre (sera): frequenza DPU ridotta in A10_EMU senza ulteriore conferma (30/15/10/5 Hz, STOCK invariato, 1280×720), RAM ospite 4 o 6 GiB, analisi GPU NVIDIA, preparazione Mac (AArch32, TCG/HVF), server ARM64 KVM (senza acquisti né trasferimenti), banco Android 16 in parallelo, demo appena c'è un launcher anche a 5–10 FPS.

**Fatto in questo checkpoint (non ancora verificato su una corsa completa):**
- Proprietà QEMU `sprd-dpu-r4p0.refresh-hz` (0 = temporizzazione del pannello), `stock.py --dpu-refresh-hz N` solo A10_EMU (STOCK rifiutato), registrata nel descrittore demo e riapplicata da `Emulation/demo.py`; stadio QEMU `bin-dpu` compilato (exe `3e3b684f…`). Test `StockToolTests.test_dpu_refresh_rate_is_an_a10emu_setting` (W-51).
- `Emulation/bench.py`: marcatori AArch32 (`aarch32-exec`, `aarch32-kernel`, `services32`).
- Documenti nuovi: `Documentation/GPU_ACCELERATION.md` (GPU dell'host: non per A10_EMU; virtio-gpu nel banco Android 16), `Documentation/ANDROID16_BENCH.md` (dipendenze da S9–S12, attività indipendenti I-1…I-8, triage ABI QF eseguito); `Documentation/MACOS_ARM64.md` esteso (prova AArch32 EL0 vs kernel a 32 bit, tabella server ARM64 KVM con costi).

**Sweep DPU (`Local/tmp/dpu_sweep.py`), fermato dopo la prima frequenza:** 15 Hz, stato `a10emu-run8-warm`, `-smp 4 -m 4096`, 2.700 s, ricevuta `a10emu/k706-1797801034801887500/`, campioni `Local/k706-qemu/bench/sweep-r15-samples.json` (lettore `py -3.11 -B Local/tmp/sweep_peek.py 15`; attenzione: i tick USER_HZ 100 per secondo sono già percentuali di una CPU). Risultati: IRQ DPU 11–13/s; prima istanza di system_server crashata a ~1.147 s con `NullPointerException` su `Settings$VersionInfo.fingerprint` in `PackageManagerService.<init>`: **lo stato `a10emu-run8-warm` non contiene `/data/system/packages.xml`** (salvato senza smontaggio pulito, ext4 senza journal), quindi ogni corsa ripete la scansione completa dei pacchetti (`pms_data_scan_start` a 1.734 s) e nessuna corsa da 45 minuti arriva all'interfaccia. Durante la scansione SurfaceFlinger è fermo (0 %) e system_server usa il 20–50 % di una CPU; ciclo `ctl.interface_start` del keymaster ~2/s. MemAvailable riportato ~5,3 GB con `-m 4096`: incoerente, da verificare. Lo sweep come progettato non misura la fase UI: interrotto (stato `a10emu-sweep-r15-2210` salvato, anch'esso senza `packages.xml`).

**Prossimi passi per "continua":**
1. Corsa lunga a 10 Hz (o 15) da `a10emu-run8-warm`, `-m 4096`, 18.000 s, ciclo di campionamento lungo (n < 400 invece di 70) e snapshot demo a fine avvio: base: `Local/tmp/dpu_sweep.py` con `--seconds 18000` e il ciclo allungato. Prima di salvare stati: `sync` dalla console.
2. Confronto delle frequenze **dallo snapshot demo** (stessa macchina in fase UI): riprenderlo con `refresh-hz` 5/10/15/30/0 (serve un'opzione di override in `demo.py start`), 10 minuti ciascuna, misurando CPU di SurfaceFlinger e system_server, IRQ DPU, `dumpsys SurfaceFlinger --latency`, fence/BufferQueue in logcat, tocco.
3. Demo Windows (`Documentation/DEMO.md`, `Scripts/k706-demo.ps1`) appena esiste lo snapshot.
4. Documentare la frequenza scelta in `Documentation/A10_EMU.md`, KI 65/66, evidenze finali; scegliere 4 o 6 GiB dopo la misura di LMKD/swap.
5. Android 16: I-4/I-5/I-6 (transport MCU, modulo `Automotive/`, bozza SELinux); download Cuttlefish e host ARM64 restano da autorizzare.

## Checkpoint 3o · W-47 A e B, corsa 8, preparazione macOS/ARM64 (20 dicembre 2026)

**A10_EMU non è STOCK.** Nessuna operazione sull'autoradio fisica. Decisioni dell'utente del 20 dicembre nel logbook (sessione 3o).

**Fatto e verificato:** adattamenti `permctrl-timeout` (W-47 A) e `bootanim-off` (W-47 B), strato `a2d954a5` (`E-A10-LAYER-W47`); macchina `k706,el3=off` e `stock.py --accel/--no-el3/--stop-marker` (`E-K706-EL3OFF`); inventario ABI (`E-ABI-INVENTORY`, KI 64: HVF non esegue i 18 servizi a 32 bit); analisi HVF dei sorgenti (`E-HVF-SOURCE`); pacchetto portabile `Local/bundle-macos` (stato `a10emu-start-a2d954a5`, `E-BUNDLE-PORTABLE`, provato in una copia separata: `E-BUNDLE-BOOT`); `Emulation/QEMU/build-unix.sh`, `Emulation/bench.py`, guida `Documentation/MACOS_ARM64.md`.

**Corsa 8 in corso** (`Local/tmp/launch_a10emu_run8.py a10emu-demo-2 bin-next 20 18000`, avviata alle 20:30 del 20 dicembre, 18.000 s, snapshot demo `a10emu-demo-2` automatico a fine avvio). Prima istanza: nessun crash dei permessi, prime app avviate; `hwservicemanager` morto per SIGPIPE a 1.980 s → `class_restart main` → nuova istanza (KI 55, `E-A10-BOOT8`). Lettura dello stato: `py -3.11 -B Local/tmp/peek_run8.py` (copia dell'overlay, lettore tollerante), registro console `Local/k706-qemu/runs/a10emu-demo-2.console.log`.

**Automatico durante la notte del 20 dicembre:** `Local/tmp/watch_run9.py` attende la fine della corsa 8 e, se non esiste uno snapshot demo valido `a10emu-demo-2`, avvia la corsa 9 (`Local/tmp/launch_a10emu_run9.py a10emu-demo-3 bin-next 60 18000`: moltiplicatori 60, `-m 4096`); registro in `Local/tmp/a10emu-logs/watch-run9.log`. Seconda istanza della corsa 8: Watchdog a 20× dopo oltre 1.245 s di blocco mentre SurfaceFlinger componeva l'interfaccia con SwiftShader al ~250 % delle vCPU; terza istanza già nella fase dell'interfaccia.

**Prossimi passi per "continua":**
1. Esito delle corse 8 e 9 (ricevuta in `Local/S3.zip`). Se lo snapshot `a10emu-demo-2` esiste: sessione headless (`Emulation/demo.py start a10emu-demo-2 --headless`, `screenshot`, `tap`, `console "dumpsys input"`), finestra SDL, tempo di avvio, sezione «Verifiche» di `Documentation/DEMO.md`; S9–S11 con evidenze.
2. Se `hwservicemanager` muore ancora prima del launcher: analisi del SIGPIPE (richieste `ctl.interface_start` del keymaster disattivato) e proposta all'utente; nessuna estensione autonoma della lista dei servizi.
3. Test W-39 C dedicati: `py -3.11 -B Local/tmp/launch_a10emu_w39c.py` (l'ondata naturale della corsa 8 è già un'evidenza positiva).
4. Benchmark Windows TCG: `py -3.11 -B Emulation/bench.py run --state a10emu-start-a2d954a5 --qemu-stage bin-next --label win-tcg` (e `--no-el3` con lo stadio `bin-el1`).
5. Mac del collega: consegnare il repository e `Local/bundle-macos/Local` (privato), seguire `Documentation/MACOS_ARM64.md`, raccogliere `Local/k706-qemu/bench/*.json` e `Local/S3.zip`.

## Checkpoint 3n · W-45, W-43, W-39 C e demo interattiva (19 dicembre 2026)

Commit `713de77` (3n-a), `740b477` (3n-b) e il checkpoint 3n-c (settima corsa). **A10_EMU non è STOCK.** Nessuna operazione sull'autoradio fisica.

**Decisioni dell'utente (19 dic):** W-43 (Watchdog scalato solo in A10_EMU, moltiplicatore configurabile da 5× in su solo se giustificato, mai disattivato), W-39 opzione C (buffer dei socket di init prima di `/init`, misurato e verificato; test di `class_restart` e raffica da ripetere; difetto non considerato risolto), W-45 (pause dell'host nel relè MCU); priorità a una demo sul PC dell'utente; limite indicativo 24–48 ore, poi analisi dei blocchi residui prima di investire altro tempo su Android 10.

**Fatto e verificato:**
- W-45 VERIFIED (`E-W45-NEG`, `E-W45-POS`): fette del firmware limitate dal tempo CPU del thread; uno stallo di 120 s non cambia byte, istruzioni, registri e SRAM.
- `watchdog-scale` (W-43) e `init-sockbuf` (W-39 C) implementati in `Emulation/adaptations.py`; siti del Watchdog dimostrati da `Scripts/oatinfo.py` (`E-A10-WATCHDOG-SITES`); buffer misurato sul kernel originale 229.376 → 8.388.608 byte, 299 → 10.923 messaggi (`E-A10-SOCKBUF`); l'init originale non imposta mai SO_SNDBUF (`E-A10-SOCKBUF-STATIC`).
- Infrastruttura demo W-46 (SDL, `touch-bridge`, rotazione, migrazione di tutti i dispositivi, `Emulation/demo.py`, `Scripts/k706-demo.ps1`, `Documentation/DEMO.md`): qtest `test-demo` (`E-QEMU-DEMO`) e meccanismo su ospite reale, sessione pronta in 11–15 s (`E-DEMO-MECH`). Avvio senza cambiare la execution policy: `powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 start`.
- Sesta corsa (`E-A10-BOOT6`): init risponde a tutte le 29 sonde in 9 ondate di riavvio; il Watchdog a 327 s uccide ancora system_server mentre il thread principale avanza nella concessione dei permessi predefiniti; il 43 % delle vCPU va alla bootanimation resa in software; a 8.541 s il servizio vendor originale `system_rescue` riavvia (KI 61) e il riavvio si ferma perché il reset del PMIC via ADI non è modellato (KI 62).

**Settima corsa (`E-A10-BOOT7`, ricevuta `a10emu/k706-1797714514275189100/`):** Watchdog a 20× (1.310.720 ms) mai intervenuto; system_server crasha a 1.956 s e 2.924 s per il timeout fisso di 30 s della richiesta al PermissionController (`IllegalStateException: Error granting/upgrading runtime permissions`, crash voluto da Android 10; valore verificato staticamente: `getRemoteRequestMillis()` = `movz x0, #0x7530` nel `boot-framework.oat` originale, `E-A10-PERMCTRL-TIMEOUT`, KI 63). Ogni istanza ripete la concessione, quindi S8 non è raggiungibile con le autorizzazioni attuali. Corsa fermata a mano a ~3.040 s: niente stato salvato né snapshot demo. init stabile in quattro ondate di riavvio.

**Punto di ripresa (20 dicembre):**
1. **Decisione dell'utente W-47** (limite di 24–48 ore raggiunto per S8 su Android 10). Opzioni misurate:
   - A. scalare in A10_EMU anche il timeout di 30 s del PermissionController (una MOVZ nel `boot-framework.oat`, stesso schema e stesse verifiche di `watchdog-scale`; i limiti successivi non sono noti);
   - B. bootanimation spenta in A10_EMU (libera fino al 43 % delle vCPU e ferma il contatore di `system_rescue`; da sola probabilmente non basta per 30 s);
   - C. host più veloce (ARM64 con KVM e GICv3, es. server Ampere/Graviton; la Pi 4/5 ha GICv2, inadatta al kernel originale);
   - D. fermare A10_EMU a S8 parziale e portare S9–S12 sul banco Android 16 (`ro.hw_timeout_multiplier` esiste da Android 12), usando Android 10 solo per analisi statiche e prove mirate dei servizi QF.
2. Test W-39 C autorizzati e ancora da ripetere: `py -3.11 -B Local/tmp/launch_a10emu_w39c.py` (3.600 s, nessuno stato salvato), poi analisi di `k706-probe.txt`, `k706-init-threads.txt`, `k706-q6.txt` nella ricevuta; controllo negativo già disponibile (`E-A10-W41`).
3. Se arriva un'autorizzazione che porta a S8: corsa con snapshot demo (`Local/tmp/launch_a10emu_demo.py NOME bin-next 20 18000`), poi verifica della sessione (`Emulation/demo.py start NOME --headless`, `screenshot`, `tap`, `console "dumpsys input"`), finestra SDL, tempo di avvio, sezione «Verifiche» di `Documentation/DEMO.md`.
4. Strumenti di analisi non versionati in `Local/tmp/`: `peek_run7*.py` (lettura di `/data` da una copia dell'overlay durante una corsa), `analyse_run6.py TOKEN`, `find_rescue.py`, `restart_symbols.py`, `permission_timeout.py`.

## Checkpoint 3m · A10_EMU: correzioni dell'emulatore e corse 2–5 (19 dicembre 2026)

Stato nel commit successivo a `0c299f0` (vedere `git log`). **A10_EMU non è STOCK.** Nessuna operazione sull'autoradio fisica.

**Decisioni dell'utente (19 dic):** stato `a10emu-boot-1` eliminato dopo verifica delle dipendenze (registrato nel logbook); `oneshot` solo in A10_EMU con verifica dinamica; correzione eMMC con test estesi; KI 56 corretto nel modello QEMU senza sopprimere eventi; S8–S12 verificati separatamente (S10 solo con scambi validi di protocollo, S11 con aggiornamento dei fotogrammi, tocco e stabilità); nessun intervento preventivo W-35/W-36; la lista dei sei servizi non si estende senza decisione; obiettivo finale Android 16.

**Fatto e verificato:**
- W-40 (patch QEMU 0004, `E-A10-EMMC-ERASE`), W-42 (GPIO di alimentazione, `E-A10-POWERGPIO-FIX`), W-44 (patch QEMU 0005, `E-A10-EMMC-READ`; in avvio richieste di lettura da 45 KB invece di 0,5 KB, ma con 4 vCPU l'avvio non è più rapido perché legato alla CPU, `E-A10-BOOT4`). Binario QEMU attuale `2bbadc24…`.
- `oneshot` nei sei servizi (strato `…-c2a0944c-…`, `E-A10-LAYER2`); in quattro avvii nessuno dei sei è mai partito. W-41: `oneshot` verificato in una corsa dedicata: dopo un `class_restart` forzato (70 servizi riavviati) ognuno dei sei parte al più una volta e refnotify, uscito, non viene riavviato; ma l'ondata di riavvii porta l'init originale nello stallo di KI 53 in meno di un minuto, indipendentemente dai sei servizi (`E-A10-W41`). Stato PARZIALE: il problema residuo è KI 53 (proposta: opzione C di W-39).
- `stock.py`: testa e coda dei log nella ricevuta (`vault_logs`), `--keep-awake` (KI 59).
- Corse 2–4 (`E-A10-BOOT2…4`): S8 non raggiunto. Con 4 vCPU system_server arriva all'ultima fase di avvio (già prima della patch 0005) e il Watchdog (60 s fissi) lo uccide; 8 vCPU sono 1,7 volte più lente; le ondate di riavvio possono far scattare lo stallo dell'init originale (KI 53) anche senza i sei servizi.
- Baseline STOCK: 0 differenze dopo le corse (`E-A10-BASELINE2`). Regressione: Lab 133/133, 0 skipped; public 46/46; clean clone public 46/46 (`E-S3-REG13`).

**Decisione aperta per l'utente (W-43):**
1. Adattamento A10_EMU che scala il timeout del Watchdog nel codice AOT originale di `services.odex` (pochi immediati, strato separato, disattivabile), come fa `ro.hw_timeout_multiplier` da Android 12 in poi; oppure
2. host più veloce (ARM64 con KVM e GICv3), da valutare; oppure
3. fermare A10_EMU a S8 parziale e passare le verifiche S9–S12 al banco Android 16, dove `ro.hw_timeout_multiplier` esiste.

**Prossimi passi per "continua" (dopo la decisione):** applicare l'opzione scelta in A10_EMU o NEXT; W-45 (ripresa del relè MCU dopo un timeout di Unicorn); poi S8–S12 con i comandi v8 (`Local/tmp/launch_a10emu_run4.py` come modello: progressi e sonda `setprop` ogni 5 minuti, interazioni solo dopo l'avvio completo).

## Checkpoint 3l · A10_EMU: W-37 A e W-39 B (18 dicembre 2026, sera)

Stato nel commit successivo a `300c7c3` (vedere `git log`). **Configurazione A10_EMU = Android 10 originale con adattamenti di emulazione autorizzati: NON è STOCK.** Ricevute sotto `a10emu/` in `Local/S3.zip`, overlay `Local/k706-qemu/runs/last-a10emu.qcow2`, documento `Documentation/A10_EMU.md`.

**Autorizzazione dell'utente (18 dic):** W-37 opzione A e W-39 opzione B con condizioni: baseline STOCK integra e verificata con SHA-256; modifiche solo nel profilo di emulazione, reversibili e disattivabili; ogni modifica documentata con la motivazione; verificare che i sei servizi disattivati non compromettano servizi QF e MCU; risultati A10_EMU separati da STOCK; arrivare a S8, S9, S10, S11 verificati; test e clone pulito; documenti e GitHub aggiornati. Nessuna operazione sull'autoradio. W-35/W-36 solo se le evidenze lo richiedono. Obiettivo finale: Android 16.

**Fatto e verificato:**
- `Emulation/adaptations.py`: strato qcow2 separato (sopra STOCK_SWIFTSHADER o sopra uno stato STOCK) con `gralloc-linear` (capacità GPU 0x188f → 0x188d nelle due copie del gralloc originale: 6 MOVZ A64 + 1 MOVW Thumb-2, un byte ciascuna) e `quiet-services` (`disabled` per i sei servizi); verifica per rilettura dell'intera catena (`E-A10-LAYER`); `baseline` SHA-256 prima/dopo: 0 differenze (`E-A10-BASELINE`). `stock.py --adapt all|gralloc-linear|quiet-services`; gli stati salvati registrano `configuration` e `adaptations`.
- `Emulation/graphics/afbc.py`: decodifica del gralloc a 32 bit (`E-A10-GRALLOC32`) e riscrittura verificata degli immediati.
- Verifica statica della condizione 4 (`E-A10-QF-STATIC`): nessun componente QF né la libreria MCU usa i sei servizi; il system_server QF non crea mai `VibratorService`.
- Prima corsa A10_EMU (`a10emu/k706-1797624085054422400/`, 7200 s da `first-boot-scan`): **primi fotogrammi presentati** (HWC `RGBA8888` fbc N, 122 flip, animazione di avvio originale sullo scan-out DPU, `E-A10-PRESENT`); nessuno dei sei servizi avviato da `class_start`.

**Nuovi blocchi (limiti dell'emulatore, non del firmware):**
1. `E-A10-FSTRIM` / KI 54 / **W-40**: vold esegue il trim di `/data`; il modello eMMC di QEMU (`hw/sd/sd.c`, `sd_erase`) scrive il pattern cancellato in ogni blocco → 48,5 GB scritti, I/O affamato per ore.
2. `E-A10-CLASSRESTART` / KI 55 / **W-41**: alla morte di `hwservicemanager` (SIGPIPE, 4987 s) `class_restart hal` riavvia anche i servizi `disabled`; l'ondata di riavvii ricrea lo stallo di init.

**Prossimi passi per "continua" (in quest'ordine):**
1. W-40: nella serie di patch QEMU (`Emulation/QEMU/`), ERASE/TRIM/DISCARD dell'eMMC con `blk_pwrite_zeroes(..., BDRV_REQ_MAY_UNMAP)` e valore cancellato secondo `ERASED_MEM_CONT` dell'EXT_CSD; test su qcow2 di prova (nessun cluster dati allocato, rilettura corretta); ricompilare con `Emulation/QEMU/k706qemu.py build` solo senza QEMU in esecuzione (cancella e ripopola `Local/k706-qemu/bin`); includere anche la modifica ICLR del modello UART già nel sorgente (KI 48).
2. W-41: aggiungere `oneshot` accanto a `disabled` nei sei servizi (rifinitura dell'opzione B autorizzata: un servizio rianimato da `class_restart` non viene più riavviato); rigenerare lo strato con `--force`, aggiornare `Documentation/A10_EMU.md` e la lista delle modifiche; segnalarlo all'utente.
3. Nuova corsa A10_EMU da `first-boot-scan` (non da `a10emu-boot-1`): `py -3.11 -B Emulation/stock.py --profile k706 --from-state first-boot-scan --adapt all --mcu firmware --seconds 7200 --smp 4 --mem 2048 --mttcg --display dpu --save-state a10emu-boot-2` con le stesse istantanee v6 e screendump (testo esatto nel logbook 3l). Obiettivo: `sys.boot_completed=1` (S8), processi e servizi QF (S9), `ttyS0` aperto con traffico in entrambe le direzioni (S10), launcher QF a schermo (S11); poi la parte dinamica della condizione 4.
4. Spazio: lo stato `Local/k706-qemu/states/k706-state-a10emu-boot-1.qcow2` (48,5 GB, A10_EMU, pieno di pattern di cancellazione) non serve come base; si può eliminare (sola lettura: togliere l'attributo prima) dopo averlo segnalato all'utente.

**Regressione:** 122/122 in laboratorio, 0 saltati; 42/42 nel profilo pubblico (`E-S3-REG12`).

## Checkpoint 3k · causa del blocco S8 (18 dicembre 2026)

Stato nel commit successivo a `74d6247` (vedere `git log`). Stati in `Local/k706-qemu/states/`: `first-boot-scan` → `warm-boot-1` → `warm-boot-2` → `warm-boot-3` → `warm-boot-4` (`E-S3-STATES`).

**Causa di S8 (verificata):** stallo nell'init originale (`E-S3-INIT-DEADLOCK`): il thread principale di init attende la risposta al proprio `property_set` (instradato dal socket del servizio proprietà), mentre il thread del servizio proprietà è bloccato nell'invio di una notifica al thread principale; tutti gli altri processi che impostano proprietà restano in `unix_wait_for_peer`. Lo stallo diventa raggiungibile sotto TCG per i cicli di riavvio dei servizi senza hardware modellato (`E-S3-RESTART-STORM`). Non dipende da audio, servizio audio QF, grafica o MCU.

**Due decisioni dell'utente:** W-37 (client target AFBC, `Documentation/GRAPHICS_PROFILES.md`) e W-39 (mitigazione dello stallo: A modellare l'hardware mancante, B strato di prova che disattiva i sei servizi in ciclo, C shim che alza `net.core.wmem_default` prima di init, D tentativi ripetuti). Nulla è stato modificato in attesa.

**Regressione:** 106/106 in laboratorio, 36/36 nel profilo pubblico (`E-S3-REG11`).

**Strumenti:** `Scripts/dexinfo.py` (lettore DEX), istantanee v5 (stato per thread di init, `/proc/net/unix`, tracce ART con `kill -3` in `/data/anr`, raccolte post-mortem).

## Checkpoint 3j · avvio a caldo W-38 (18 dicembre 2026)

Stato nel commit successivo a `c3031e8` (vedere `git log`). Stati salvati in `Local/k706-qemu/states/`: `first-boot-scan` (dopo la scansione del primo avvio, sha256 `12683f7e…f1be`) e `warm-boot-1` (fine del primo avvio a caldo, `e3a5ae99…bac9`); `emmc.py states` li elenca. Regressione 102 test, 1 saltato con motivo; profilo pubblico 35/35 (`E-S3-REG10`).

**Verificato:** primo avvio di 7200 s con scansione completa (`pms_scan_end` 2713 s, `E-S3-W38-FIRSTBOOT`); avvio a caldo fino a `pms_ready` (1714 s) e InputManagerService (`E-S3-W38-WARM1`). `ttyS0` mai aperto dal guest; audioserver in `unix_wait_for_peer`.

**In corso:** avvio a caldo 2 da `warm-boot-1` (3900 s, salva `warm-boot-2`), con istantanee a ~2400 s e ~3300 s che raccolgono `debuggerd -b` di system_server, audioserver, HAL audio e SurfaceFlinger e `debuggerd -j` di system_server. Comando:

```powershell
py -3.11 -B Emulation/stock.py --profile k706 --seconds 3900 --smp 4 --mem 2048 --mttcg --mcu firmware --from-state warm-boot-1 --save-state warm-boot-2 --display dpu --screendump-at 3800 --console-cmd "rm -f /data/local/tmp/k706-logcat.txt*; logcat -v threadtime -b main,system,events,crash -f /data/local/tmp/k706-logcat.txt -r 4096 -n 8 &" --console-cmd "<snap v3, LOGBOOK 3j>" --console-cmd "sleep 2100; snap 1" --console-cmd "sleep 600; snap 2"
```

**Decisione ancora aperta:** W-37 (client target AFBC), opzioni in `Documentation/GRAPHICS_PROFILES.md`.

## Checkpoint 3h · presentazione W-33 e decisione AFBC (18 dicembre 2026)

Stato nel commit successivo a `726f557` (vedere `git log`). Binario QEMU invariato `ac5c3d58…ed86`. Regressione: 98/98 in laboratorio, 34/34 nel profilo pubblico (`E-S3-REG8`).

**Verificato:** con `ext4-silent` il bootanimation originale resta vivo per 1800 s e SurfaceFlinger compone con SwiftShader (`E-S3-BOOTANIM-SILENT`), ma lo schermo resta nero perché il client target di SurfaceFlinger (uso 0x1a00) è allocato AFBC dal gralloc originale, SwiftShader lo riempie in modo lineare, l'HWC lo invia come layer XFBC e il modello DPU non lo disegna (`E-S3-AFBC-FBTARGET`). Le capacità del gralloc sono costanti di build (GPU 0x188f, DPU 0x807, sei copie inline; `Emulation/graphics/afbc.py`, `E-S3-AFBC-POLICY`); le proprietà `ro.vendor.*.fbc` non hanno lettori (`E-S3-AFBC-PROPS`). Controllo negativo STOCK_MALI dei test isolati: 3 superati, 1 fallito, 4 saltati (`E-S3-GFXTEST-MALI`). Primo avvio lento: a 1800 s system_server è ancora nella scansione dei pacchetti (`E-S3-PMS-FIRSTBOOT`).

**Decisione dell'utente (W-37):** opzioni A–D in `Documentation/GRAPHICS_PROFILES.md` (fase 5). Raccomandata A: nello strato STOCK_SWIFTSHADER, copia del gralloc con le sei immediate GPU 0x188f → 0x188d (AFBC basic disattivato), hash registrati, STOCK_MALI invariato. Nulla è stato modificato in attesa dell'autorizzazione.

**In corso (W-38):** corsa di 2 h STOCK_SWIFTSHADER senza display utile, `--mcu firmware`, `ext4-silent`, istantanee `snap 1…4` ogni 1500 s (processi, servizi binder, `/proc/tty/driver`, descrittori `ttyS*`, dumpsys SurfaceFlinger), screendump a 1800/3600/5400/7000 s. Se la sessione si interrompe: la ricevuta compare in `Local/S3.zip` come `stock/k706-<token>/` al termine; un'interruzione la perde e la corsa va ripetuta con lo stesso comando:

```powershell
py -3.11 -B Emulation/stock.py --profile k706 --seconds 7200 --smp 4 --mem 2048 --mttcg --mcu firmware --userdata ext4-silent --graphics swiftshader --display dpu --screendump-at 1800 --screendump-at 3600 --screendump-at 5400 --screendump-at 7000 --console-cmd "logcat -v threadtime -b all -f /data/local/tmp/k706-logcat.txt &" --console-cmd "<definizione della funzione snap, vedere LOGBOOK 3h>" --console-cmd "sleep 1500; snap 1" --console-cmd "sleep 1500; snap 2" --console-cmd "sleep 1500; snap 3" --console-cmd "sleep 1500; snap 4"
py -3.11 -B Emulation/graphics/afbc.py                        # politica AFBC del gralloc originale (JSON)
```

La funzione `snap` scrive `/data/local/tmp/k706-{props,ps,tty,ttyfd,services,sf}-N.txt`; la console è root (`console:/ #`).

**Avvio a caldo (W-38):** `stock.py … --save-state NOME` congela l'overlay di una corsa finita come stato di sola lettura in `Local/k706-qemu/states/` (SHA-256 dello stato e degli strati sottostanti); `stock.py --profile k706 … --from-state NOME` riparte da quello stato senza ricostruire gli strati (userdata e profilo grafico sono fissati dallo stato). Per l'overlay dell'ultima corsa: `py -3.11 -B Emulation/emmc.py save-state NOME`.

## Checkpoint 3g · W-33 profili grafici (18 dicembre 2026)

Stato nel commit successivo a `e87b9ac` (vedere `git log`). Binario QEMU `ac5c3d58…ed86` (DPU/DSI con accessi a 64 bit e proprietà `boot-running`). Download autorizzato in `Local/gfx/downloads/` (immagine ufficiale `system-images;android-29;default;arm64-v8a` r8, verificata con SHA-1 del manifest e SHA-256 in `Emulation/graphics/swiftshader.lock.json`); librerie estratte, sysroot di link e binario di test in `Local/gfx/` (mai versionati).

**Verificato:** analisi statica di SwiftShader 4.1.0.5 (solo 64 bit; tutti i 736 simboli importati risolti nel namespace sphal originale; percorso gralloc1 LOCK/UNLOCK; selezione del driver) (`E-S3-SWS-*`, `E-S3-EGL-SELECT`); strato `stock-gfx-swiftshader-<userdata>.qcow2` costruito da `Emulation/graphics/profiles.py` e verificato rileggendo la catena qcow2 (`E-S3-GFX-LAYER`): slot 0 dei metadati LP (system ridotto al suo ext4, vendor con una seconda estensione), vendor ext4 ingrandito, 3 librerie + alias 32 bit, 2 righe in `build.prop`; nient'altro cambia. Test isolati `Tests/graphics/k706_gfxtest.c` (compilati con il clang di Visual Studio contro le librerie originali, consegnati con la fixture `ext4-gfxtest`): 7 superati, 0 falliti, 1 saltato (`E-S3-GFXTEST-SWS`). In STOCK_SWIFTSHADER SurfaceFlinger originale rende con SwiftShader, il display si accende con la rotazione QF e system_server parte (`E-S3-SF-SWS`, `E-S3-SWS-BOOT3`).

**Corretti nel banco:** scritture a 64 bit del driver DPU (`E-S3-DPU-STP`); consegna del display dal bootloader: `--display dpu` mantiene il nodo DPU originale e il modello parte già in esecuzione (`E-S3-DPU-HANDOFF`); `--display dpu-reset` riproduce lo stallo del vsync come controllo (`E-S3-VSYNC-STALL`).

**Blocco attuale:** il bootanimation originale carica `/great/bootanimation.zip` (partizione QF `great`, con `audio.wav`); senza modello audio `media.audio_policy` non parte e `audioplay::playClip` dereferenzia una coda NULL (SIGSEGV, causa ricavata con `print-fatal-signals` e le mini debug info, `E-S3-BOOTANIM-AUDIO`). Fixture diagnostica `ext4-silent` (`persist.sys.bootanim.play_sound=0`, interruttore originale). Logd perde molti messaggi sotto carico (KNOWN_ISSUES 44).

**Poi:** corsa `ext4-silent` per il primo fotogramma presentato (screendump periodici), controllo negativo STOCK_MALI dei test isolati, `sys.boot_completed`, servizi QF e S10 con `--mcu firmware`; W-36 (audio minimo), W-35 (SwiftShader 32 bit) solo se servono.

**Comandi:**

```powershell
py -3.11 -B Emulation/graphics/swiftshader.py all            # verifica download, estrazione, analisi ABI
py -3.11 -B Emulation/graphics/profiles.py swiftshader ext4-silent
py -3.11 -B Emulation/graphics/gfxtest.py
py -3.11 -B Emulation/stock.py --profile k706 --seconds 1800 --smp 4 --mem 2048 --mttcg --userdata ext4-silent --graphics swiftshader --display dpu --screendump-at 900 --console-cmd "logcat -v threadtime -b all -f /data/local/tmp/k706-logcat.txt &"
py -3.11 -B Emulation/stock.py --profile k706 --seconds 900 --smp 4 --mem 2048 --mttcg --userdata ext4-gfxtest --console-cmd "/data/k706/gfxtest > /data/local/tmp/k706-gfxtest.txt 2>&1"   # STOCK_MALI
```

Le corse lunghe si lanciano in background con stdin chiuso (`subprocess.Popen(..., stdin=DEVNULL)`), altrimenti il processo resta bloccato prima di avviare QEMU.

## Checkpoint 3f · ripresa con «continua» (17 dicembre 2026)

Stato nel commit successivo a `c294e7c` (vedere `git log`). Nessun processo in esecuzione. Binario QEMU `100f31bb…1ade`, alberi sorgente, eMMC base, layer `userdata` e overlay delle corse restano in `Local/` (non versionati). Sorgenti GPL di riferimento del driver display (Motorola `28b19e34`) scaricati in `Local/tmp/kernel-sprd-ref/` solo per consultazione.

**Verificato:** macchina `k706` con UART SPRD, SDHC r11p1 + eMMC, contatori AON, registri globali (PMU APB, MM AHB, AP AHB), PWM AON e i nuovi modelli `sprd-dpu-r4p0` (DPU + MMU + finestra GSP) e `sprd-dsi-r3p1`. Kernel e ramdisk originali: S3–S6, Zygote, surfaceflinger, dominio camera; con `--display dpu` (predefinito) il driver DRM originale crea `/dev/dri/card0` (`E-S3-DRM-BIND`) e l'HWC 2.1 UNISOC si inizializza senza uscire (`E-S3-HWC-INIT`). Logcat completo scritto dalla shell della console su `/data/local/tmp/k706-logcat.txt` e raccolto post-mortem (`E-S3-LOGCAT-FILE`).

**Blocco attuale (S8):** SurfaceFlinger carica `libGLES_mali.so`; senza GPU il driver Mali non crea il contesto (`Failed creating base context…`) e il processo muore con SIGSEGV; il suo `onrestart` uccide zygote: nessun system_server (`E-S3-SF-MALI`). La Mali-G52 non è emulabile.

**Decisione da prendere con l'utente (W-33):** renderer EGL/GLES software dichiarato come Strategia C. Ipotesi principale: SwiftShader per Android 10 arm64 (binari da un'immagine ufficiale di emulatore API 29 arm64, ~1 GB da scaricare, oppure compilazione con NDK), installato in una copia COW della partizione `vendor` insieme a `ro.hardware.egl=swiftshader`; le partizioni logiche sono montate senza verity (`E-S3-FIRSTSTAGE`). Verificare prima la compatibilità con il gralloc `gralloc.ums512.so`. Mantenere lo stack Mali originale come controllo negativo e la scelta selezionabile per corsa. Nessun download senza autorizzazione.

**Poi:** S8 (`sys.boot_completed`; il DPU riceverà il primo commit: verificare vsync, update-done e lo `screendump` di fine corsa), S9 (servizi QF), S10 (`--mcu firmware`: McuManagerService ↔ `ttyS0` ↔ firmware QF05), S11, S13.

**Distinzioni da mantenere:** kernel e ramdisk originali non modificati; monitor EL3 scritto per il banco; DT derivato con modifiche elencate in ogni ricevuta (`dtb_edits`, incluse le clock fisse del display e `sprd,initial-stop-state`); eMMC = modello QEMU; `/data` sintetica; nessun TEE; nessuna GPU; DSI senza motore di pacchetti né pannello; MTTCG non deterministico; la console tap digita solo i comandi indicati.

**Comandi di ripresa:**

```powershell
py -3.11 -B Emulation/QEMU/k706qemu.py status
py -3.11 -B Emulation/QEMU/k706qemu.py test
py -3.11 -B Emulation/stock.py --profile k706 --seconds 660 --smp 4 --mem 2048 --mttcg --display dpu --console-cmd "logcat -v threadtime -b all -f /data/local/tmp/k706-logcat.txt &"
py -3.11 -B Emulation/stock.py --profile k706 --seconds 90 --smp 4 --mem 2048 --mttcg --display none   # controllo negativo display
py -3.11 -B Emulation/stock.py --profile k706 --seconds 90 --mem 2048 --userdata blank               # controllo negativo /data
py -3.11 -B Emulation/datafs.py
py -3.11 -B Tests/run.py ; py -3.11 -B Tests/run.py --public
```

Le corse lunghe superano il limite di un singolo comando: lanciarle in background (`exec_command`) e leggere poi la ricevuta `stock/k706-*` in `Local/S3.zip` (`console.log`, `data/local/tmp/k706-logcat.txt`, `mmio.log` con gli accessi non modellati, `screen.ppm`). Usare sempre `--mem 2048` per la macchina `k706` (memoria riservata fino a `0xfffc0000`). Dopo modifiche a `Emulation/QEMU/src` o alle patch: `prepare` (incrementale) e `build`; evitare nuovi simboli Kconfig (ricompilazione completa ~30 min).

## Punto di ripresa · sessione 3

Priorità corrente: **baseline STOCK** (milestone MS, checkpoint S0–S13 in [MILESTONES](Documentation/MILESTONES.md)). Mantenere separate le quattro configurazioni STOCK, ANDROID_UPGRADE, KERNEL_UPGRADE e NEXT.

- **W-25, S0–S2 verificati:** `Emulation/stock.py` esegue il kernel 4.14.133 originale e il ramdisk originale, letti da `Local/Firmware.zip` e mai modificati. Usa QEMU `virt,secure=on`, il monitor EL3 del banco `Emulation/k706_vsm.S` e un DTB derivato. Distinguere sempre il binario originale dal monitor scritto per il banco (non è il `sml` UNISOC) e dal DT derivato (albero `virt` più nodo PSCI e `/chosen`, non il DT UMS512).
- **Causa del vecchio blocco:** `sprd_sip_svc_init` esegue la SMC SiP `0x82000100`; senza EL3 diventa istruzione non definita e porta a panic e deadlock. Il profilo `no-monitor` conserva questo controllo negativo.
- **Ostacolo attuale (S3/S4):** il first-stage init originale attende `metadata` e `super` sotto `soc/soc:ap-apb/71400000.sdio`. Il kernel originale ha solo `MMC_SPRD_SDHCR11` e USB EHCI/OHCI di piattaforma; niente virtio-blk né PCI. Serve il modello SDHC r11p1 + eMMC in un QEMU personalizzato (W-26/W-27, toolchain autorizzata in `Local/`).
- **Lettura del log:** il kernel non ha driver PL011, quindi il log si legge dalla RAM tramite `Kernel/kallsyms.py`. Il record UNISOC ha un’intestazione di 20 byte. Con `--icount` l’esecuzione è deterministica.

### Sessione 2 (ancora valido)

Partire da `main`, non dalle ipotesi della prima sessione. Il codice di riferimento della seconda sessione è `6f15c49`. Il profilo pubblico e questa documentazione sono successivi. La cronologia della prima sessione è conservata in Git a `acd1997`; le prove originali restano negli archivi privati del laboratorio.

- **W-11, M4:** l’applicazione QF05 V02.13 originale raggiunge il ciclo principale. Il vecchio arresto ADC è stato superato distinguendo la calibrazione dal campionamento. I profili iniziali restano controlli negativi, non il punto corrente di sviluppo. Il modello F0 non identifica il componente fisico esatto.
- **W-09 e W-12:** il guest Linux GKI 6.12.38 usa PL011 0 come console e PL011 1 per lo scambio con l’ISR USART1 del firmware. Il client Java è stato verificato separatamente sulla JVM del PC. Mancano Android init, framework API 36 e il servizio nel guest. Non dichiarare M3 o M5 concluse.
- **W-22:** con ACK espliciti il primo gruppo di tre ritrasmissioni non compare nella finestra di confronto. Non classificare questo traffico come heartbeat. Indagare perdita del peer e bus esterno, senza assumere una risposta positiva del DSP o del tuner.
- **W-21 e W-24:** usare l’audit locale, i riferimenti bloccati e la patch additiva. Mancano la verifica dei sorgenti C Aidata, la compilazione del DTB e dei moduli, la revisione della memoria riservata e la convalida dei driver reali. Il verificatore ARM64 non è un kernel di prodotto.
- **W-23:** il controllo Cuttlefish è bloccato per assenza di una coppia di input autorizzati. Non attivare un nuovo server, sincronizzare AOSP o installare driver senza approvazione separata.

## Controlli in un clone senza archivi

Dalla radice del clone usare Python 3.11, senza installare pacchetti:

```bash
python -B Tests/run.py --public
python -B Testbench/lab.py
```

Il simulatore è accessibile su `http://127.0.0.1:8706/`. Il pulsante fisico non ha un backend. Le altre modalità richiedono dati locali. Il profilo pubblico copre 22 dei 60 casi: non sommare i conteggi.

## Laboratorio già predisposto · Windows x64

La radice del Git coincide con l’area di sviluppo esistente. Per trovarla anche con la cartella Documenti reindirizzata:

```powershell
$docs = [Environment]::GetFolderPath([Environment+SpecialFolder]::MyDocuments)
$project = Join-Path $docs 'Android Radio Virtualization'
Set-Location -LiteralPath (Join-Path $project 'ROCO_K706_Development')
git status --short --branch
py -3.11 -B Tests/run.py --public
```

Eseguire un solo processo alla volta che scrive registri. Non sovrascrivere le prove iniziali. Per verificare il laboratorio senza aggiungere nuove ricevute storiche:

```powershell
py -3.11 -B -m unittest discover -s Tests -p run.py -v
```

Per rigenerare le prove su una copia di lavoro autorizzata, verificare prima spazio, memoria e dipendenze. Questi comandi scrivono solo su file locali di sviluppo; non servono porte fisiche, ADB o privilegi di amministratore.

```powershell
py -3.11 -B Scripts/verify.py
py -3.11 -B -m Emulation.arm64
py -3.11 -B -m MCU.runtime --steps 4800000
py -3.11 -B -m MCU.runtime --fixture boot_complete --after 1200000
py -3.11 -B -m MCU.runtime --fixture boot_complete --damaged --after 1200000
py -3.11 -B -m MCU.runtime --scenario power
py -3.11 -B -m MCU.runtime --scenario ack
py -3.11 -B -m MCU.runtime --scenario extended
py -3.11 -B -m Emulation.bridge
py -3.11 -B Scripts/android.py --firmware
py -3.11 -B -m Tests.browser
py -3.11 -B Tests/run.py
py -3.11 -B Emulation/stock.py --profile vsm --icount --seconds 20
py -3.11 -B Emulation/stock.py --profile no-monitor --seconds 10
py -3.11 -B Emulation/stock.py --determinism
```

Le esecuzioni STOCK aggiungono ricevute a `Local/S3.zip` (`stock/<profilo>-<ns>/`). Servono il QEMU portabile in `Local/qemu/` e Clang/LLD di Visual Studio (variabile `K706_LLVM` se in un altro percorso) per assemblare il monitor EL3.

Le prove MCU accedono alla copia di riferimento locale tramite hash. Il guest diagnostico usa soltanto un collegamento di loopback per la seconda seriale. Il test nel browser richiede Edge e una registrazione valida del ponte. Il comando `py -3.11 -B Scripts/android.py --preflight` è separato: restituisce codice 2 quando mancano gli input Cuttlefish e non avvia Android.

## Preparazione da zero · solo su una copia separata autorizzata

Conservare le cartelle di riferimento `ROCO_K706_Backup_V3` e `ROCO_Test` come sorelle della radice Git, non come contenuto da versionare. Le OTA 2023 e 2026 restano nelle rispettive posizioni private sotto `Android/Firmware_History`. Non mettere materiale OEM nel clone pubblico. Non eseguire script di acquisizione. Il pacchetto di ricerca preesistente è un input locale distinto: per l’audit serve anche il suo campione della descrizione 1H10 corrispondente al digest ACK.

Dipendenze del laboratorio: CPython 3.11 x64 con pip, Git, 7-Zip, Android Studio JBR, SDK Build Tools 36.0.0, stub API 35, Clang/LLD per ARM64 e Edge per i controlli del pannello. Il percorso LLVM può essere indicato con la variabile di processo `K706_LLVM`. I primi tre comandi seguenti sono facoltativi, richiedono download pubblici e sono da usare solo con autorizzazione su un ambiente che ne è privo. Non ripeterli sopra i pacchetti già preparati. Prevedere almeno 25 GiB liberi per estrazione e strumenti, non per una build AOSP completa.

```powershell
py -3.11 -B Scripts/prepare.py wheels
py -3.11 -B Scripts/prepare.py kernel
py -3.11 -B Scripts/prepare.py qemu
py -3.11 -B Scripts/verify.py
py -3.11 -B Scripts/firmware.py
py -3.11 -B Scripts/inventory.py
py -3.11 -B Scripts/link.py
py -3.11 -B BSP/contract.py
py -3.11 -B Emulation/storage.py
py -3.11 -B MCU/qf05.py passive --steps 5200000
```

Con `$analysis` impostata sulla radice locale della ricerca di riferimento, eseguire `py -3.11 -B Scripts/reconcile.py $analysis` e `py -3.11 -B -m BSP.audit $analysis`. L’opzione `--aidata` accetta un checkout Git locale autorizzato al commit indicato nel [registro fonti](Documentation/SOURCE_REFERENCES.md); non esegue il codice del fornitore. Proseguire con la sequenza del laboratorio, in particolare con le prove necessarie per il replay, prima della suite completa. I controlli che leggono un archivio precedente non sostituiscono una nuova esecuzione.

## Conservazione e limiti

La distribuzione contiene sorgenti, strumenti di verifica, specifiche e sintesi tecniche. Non contiene gli archivi `Local/Session.zip` e `Local/S2.zip`, i dati di acquisizione, i binari o i dischi. Non pubblicare neppure come allegati di release o log di CI. La verifica delle 47 immagini non certifica il ripristino. Userdata e RPMB non sono stati acquisiti; il problema preesistente del modem rimane da chiarire. Nessun comando di questo repository è un’autorizzazione a intervenire sulla radio.
