# Logbook · ROCO K706 NEXT

[README](README.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Risultati](Documentation/TEST_RESULTS.md)

Diario in ordine cronologico inverso. Le date delle prove seguono i registri UTC del laboratorio. I riferimenti `E-…` rimandano al [registro delle evidenze](Documentation/EVIDENCE_REGISTER.csv). I dati grezzi restano locali: un riferimento a una traccia non indica che l’archivio sia distribuito da GitHub.

## 2026-12-24 · W-54 — smoke test Pi 4 senza firmware

- Due prove in pausa via QMP: `host-smoke` con QEMU di sistema e `virt`, poi `smoke` con il QEMU del progetto e `k706`. Entrambe richiedono GICv2 e KVM, senza dischi, rete o ripiego TCG. Il preflight completo si ferma se il bundle locale non passa la verifica.
- Test pubblici: argomenti di avvio e risposte QMP simulate (KVM disabilitato, VM non in pausa, dialogo incompleto e timeout). Controllo negativo con QEMU 11.1.4 su Windows: dialogo QMP completato sia su `virt` sia su `k706`, TCG rifiutato in entrambi i casi. La connessione SSH alla Pi è scaduta: nessuna prova KVM o Android eseguita sulla scheda.

## 2026-12-21 · Branch experimental/pi4-kvm-gicv2 — A10_EMU con KVM su Raspberry Pi 4 (GICv2)

- Richiesta dell'utente: variante sperimentale GICv2 per la Pi 4 (BCM2711, GIC-400; KVM rifiuta GICv3), worktree e branch separati, nessuna interruzione della corsa TCG in esecuzione su Windows, nessun merge su `main`.
- Analisi: kernel originale con driver GICv2 (`gic_of_init` ×2, `arm,gic-400`) e senza GICv2m; `/pmu` già disabilitato nel DTB derivato; sotto KVM l'MPIDR è assegnato dall'hypervisor (Aff0 = vCPU) e QEMU lo rilegge.
- Implementato: `gic-version` della macchina, nodo GICv2 e ID CPU KVM nel DTB, contratti DTB, opzioni di avvio, build headless con VNC, script di avvio a fasi, test pubblici e di laboratorio, documentazione.
- Verificato su Windows (TCG, QEMU `bin-gicv2`): registri GIC e rifiuti con qtest; kernel originale con GICv2: PSCI, 4 CPU, timer, eMMC, second-stage init, avvio degli HAL vendor.

## 2026-12-20 (sera) · Sessione 3p — frequenza DPU, GPU dell'host, ARM64, Android 16

- Autorizzazioni dell'utente: riduzione della frequenza DPU in A10_EMU senza nuova conferma; RAM ospite 4/6 GiB; analisi GPU NVIDIA; preparazione Mac; server ARM64 KVM (nessun acquisto o trasferimento); banco Android 16 in parallelo; demo anche a 5–10 FPS.
- Implementato: proprietà `refresh-hz` del modello DPU, `stock.py --dpu-refresh-hz` (solo A10_EMU), ripresa demo con la stessa frequenza; marcatori AArch32 nel benchmark; test pubblici.
- Host: 31,6 GB RAM, 12 thread, RTX A500 4 GB → ospite da 4 GiB (6 GiB troppo stretti con il resto del banco).
- Sweep DPU a 15 Hz (ricevuta `a10emu/k706-1797801034801887500/`): IRQ DPU 11–13/s; lo stato `a10emu-run8-warm` non ha `packages.xml` → NPE in `PackageManagerService`, nuova scansione completa, nessuna fase UI in 2.700 s; SurfaceFlinger fermo durante la scansione. Sweep interrotto; nuovo metodo: confronto delle frequenze riprendendo uno snapshot in fase UI.
- Documenti: `Documentation/GPU_ACCELERATION.md`, `Documentation/ANDROID16_BENCH.md` (triage ABI QF: 29 APK QF senza codice nativo, 7 con arm64, solo `QF_CarSettings` a 32 bit; `gocsdk_lt/zj` a 32 bit), `Documentation/MACOS_ARM64.md` (AArch32, server KVM).

## 2026-12-20 · Sessione 3o — W-47 A e B, corsa 8, preparazione macOS/ARM64 (A10_EMU, non STOCK)

**Base:** `cb183d0` · **Attività:** W-47, W-49, W-50, W-39 C · **Milestone:** MS (tabella A10_EMU).

**Decisioni dell'utente (20 dic):** autorizzate le opzioni A e B di W-47 (timeout di 30 s configurabile e bootanimation spenta, solo in A10_EMU), Watchdog a 20×, verifica che `system_rescue` non riavvii, test W-39 C; in parallelo preparazione del banco su macOS Apple Silicon (HVF) e Linux ARM64 (KVM), benchmark riproducibile, demo per Windows e macOS appena raggiunto il launcher; nessuna rinuncia automatica ad A10_EMU se emergono altri timeout, prima va valutata l'accelerazione hardware.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| W-47 A `permctrl-timeout` | Una sola MOVZ nel codice AOT di `boot-framework.oat` arm64 (`getRemoteRequestMillis()`, 30.000 → 655.360 ms a 20×), con controllo di jar, bytecode dex e otto byte AOT originali; letta nell'ospite (`d2a00140`) | Implementato, configurabile (`--permctrl-multiplier`) |
| W-47 B `bootanim-off` | Un rc vendor nuovo con `setprop debug.sf.nobootanimation 1`; la bootanimation originale legge la proprietà ed esce (corsa 8: avviata a 570 s, uscita con stato 0 a 633 s); il contatore di `system_rescue` resta a 0 | Implementato, nessun binario modificato |
| Strato a 7 adattamenti | `a2d954a5`, verificato rileggendo la catena; il nome lungo supera il limite di 260 caratteri di Windows: codici brevi (`gl+qs+wd+sb+tb+pc+ba`) solo quando serve | Corretto `layer_paths` |
| Corsa 8 (in corso) | Zygote a 362 s (corsa 7: 528 s). La prima istanza di system_server **supera la fase dei permessi** e avvia le prime app (Bluetooth, PermissionController, Settings/CryptKeeper, telefono, GMS, tastiera); SurfaceFlinger rende l'interfaccia (fino al 251 % di CPU). A 1.980 s `hwservicemanager` muore per SIGPIPE mentre chiede ancora a init di avviare il keymaster mancante: il suo `class_restart main/hal/early_hal` riavvia zygote e system_server. **Init resta reattivo durante tutta l'ondata** (nella corsa W-41 senza `init-sockbuf` si bloccava in meno di un minuto) (`E-A10-BOOT8`) | La corsa prosegue. Seconda istanza: arriva alla fase dell'interfaccia (systemui, sfondo, Settings, tastiera), ma il Watchdog la uccide anche a 20× (thread principale bloccato oltre 1.245 s) mentre SurfaceFlinger compone l'interfaccia con SwiftShader al 232–254 % delle vCPU e system_server ha circa il 15 %; segnalata memoria scarsa (2 GiB) |
| W-49, macchina `k706` senza EL3 | Proprietà `el3=off`: niente mondo sicuro, PSCI da QEMU/hypervisor sul conduit SMC del DT originale, CPU0 nel kernel a EL1, secondarie spente fino a `CPU_ON`, GIC senza estensioni di sicurezza, `CNTFRQ` solo con TCG. Con TCG il kernel originale trova PSCI 1.1, avvia la seconda CPU e arriva al second-stage init (`E-K706-EL3OFF`) | È il percorso di HVF e KVM; `stock.py --accel tcg|hvf|kvm`, `--no-el3` |
| W-49, analisi HVF | Nei sorgenti QEMU 11.1.4: SMC non PSCI → −1 come il nostro monitor; `assert(isv)` sugli accessi MMIO senza sindrome (rischio per il driver DPU UNISOC); `assert` su `CNTFRQ`; il GIC integrato di macOS 15 è fisso agli indirizzi di `virt` (`E-HVF-SOURCE`). **Apple Silicon non esegue AArch32**: 18 servizi a 32 bit del firmware originale (tra cui `zygote_secondary`, HAL audio, `mediaserver`, demoni Bluetooth QF) e 11 app (tra cui `QF_CarSettings`) non possono girare con HVF; il percorso MCU (`QF_Framework`, `libmcuserialport.so` arm64) e i launcher sì (`E-ABI-INVENTORY`, KI 64) | Su Mac: TCG per la fedeltà, HVF per misure, prove a 64 bit e Android 16; KVM su core ARM64 con AArch32 (Neoverse N1) è l'unica accelerazione fedele |
| W-49, portabilità | `build-unix.sh` (stesse patch e sorgenti, tarball verificato); pacchetto portabile `Scripts/k706_bundle.py`: catena con backing relativi, `qemu-img compare` identico, descrizioni portabili, file di avvio, programmi ospite, settori GPT e archivio QF05 originale; provato in una copia separata del progetto: avvio A10_EMU riuscito dopo aver corretto tre difetti di portabilità (`E-BUNDLE-PORTABLE`, `E-BUNDLE-BOOT`) | Pacchetto in `Local/bundle-macos` (4,6 GB, privato) |
| W-50 benchmark | `Emulation/bench.py`: stessi ingressi su ogni host; CPU, latenza e throughput del modello eMMC, tappe del boot, risposta del framework; termina su un marcatore (`stock.py --stop-marker`) | Misure da fare dopo la corsa 8 |

## 2026-12-19 · Sessione 3n — W-45, W-43, W-39 C e demo interattiva (A10_EMU, non STOCK)

**Base:** `b847a20` · **Commit:** `713de77` (3n-a) e successivi · **Attività:** W-39, W-43, W-45, W-46 · **Milestone:** MS (tabella A10_EMU).

**Decisioni dell'utente (19 dic):** W-43 autorizzato solo in A10_EMU con moltiplicatore configurabile e reversibile (partenza 5×, aumento solo se giustificato dalle misure, Watchdog mai disattivato, verificare che system_server avanzi); W-39 opzione C autorizzata (misurare il buffer, verificare che la modifica sia applicata, ripetere i test di `class_restart`, property service e riavvii; il difetto non si considera risolto per una corsa riuscita); W-45 autorizzato (nessuna perdita di dati, sequenza e sincronizzazione del protocollo intatte); priorità a una demo eseguibile sul PC dell'utente (stato salvato al launcher, script PowerShell, 1280×720, mouse, istruzioni, tempo di avvio misurato); limite indicativo di 24–48 ore per questa fase, poi analisi dei blocchi residui prima di investire altro tempo su Android 10.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| W-45, relè MCU | Il firmware QF05 gira a fette limitate dal tempo CPU del thread di emulazione invece che da un timeout di orologio: un host sospeso mette solo in pausa il firmware. Controllo negativo sul codice vecchio (`host timeout`, poi `unsupported`, connessione persa, `E-W45-NEG`); con la correzione uno stallo simulato di 120 s lascia identici byte trasmessi, istruzioni, registri e SRAM e il relè mantiene il collegamento (`E-W45-POS`) | W-45 VERIFIED (KI 59) |
| W-43, siti del Watchdog | `Scripts/oatinfo.py` legge l'OAT 170 di `services.odex` e individua le due sole MOVZ #60000 della classe `Watchdog` (`<init>()` a 0x156e580, `addThread(Handler)` a 0x156f0e4), con i sette `mWaitMax` e i cinque CHECK_INTERVAL; l'adattamento `watchdog-scale` cambia 6 byte in 2 blocchi della partizione system, moltiplicatore `--watchdog-multiplier` (`E-A10-WATCHDOG-SITES`) | Implementato, configurabile, Watchdog sempre attivo |
| W-39 C, buffer di init | Programma `/k706-sockbuf` (AArch64 autonomo, clang 22.1.3) eseguito come rdinit prima di `/init` da un secondo archivio cpio accodato al ramdisk originale; misura sul kernel originale: default 229.376 byte, la coppia di socket accoda 299 messaggi da 128 byte; con 8 MiB 10.923 (36,5×) (`E-A10-SOCKBUF`). Prova statica che l'init originale non imposta mai SO_SNDBUF (`E-A10-SOCKBUF-STATIC`) | Implementato; il valore ripristinato a early-init corretto da 212.992 (ipotizzato) a 229.376 (misurato) |
| Demo interattiva (W-46) | QEMU con SDL; UART di ingresso del banco e demone uinput `k706-touchd` (adattamento `touch-bridge`); rotazione della console DPU 1280×720; stato di migrazione per ogni dispositivo `k706` (patch 0006); lo stato RAM passa da un socket locale perché `file:` non funziona su Windows (KI 60); `stock.py --demo-snapshot`, `Emulation/demo.py`, `Scripts/k706-demo.ps1`, `Documentation/DEMO.md`. Test qtest `test-demo` superato (`E-QEMU-DEMO`); meccanismo verificato su un ospite reale: snapshot di 129 MB in 5,6 s, sessione utilizzabile in 11–15 s, Android continua l'avvio, `ttyS3` registrato (`E-DEMO-MECH`) | Manca lo stato al launcher, che richiede S8 |
| Sesta corsa A10_EMU (Watchdog 5×, buffer di init) | Parole del Watchdog lette nell'ospite, `services.odex` mappato da system_server; shim applicato. **init ha risposto a tutte le 29 sonde in 9 ondate di riavvio** (le corse 3 e 4 si bloccavano alla prima o alla seconda). S8 non raggiunto: dieci istanze di system_server, il Watchdog (327 s) uccide durante la concessione dei permessi predefiniti del primo avvio mentre il thread principale avanza (10–43 % di una vCPU); bootanimation e SurfaceFlinger in rendering software usano il 43 % delle quattro vCPU (`E-A10-BOOT6`) | Moltiplicatore portato a 20 (1.310.720 ms) per la settima corsa, giustificato dalle misure |
| Fine della sesta corsa | A 8.541 s il servizio vendor originale `system_rescue` riavvia l'ospite: lo script conta passaggi da «5 s» e sotto TCG ognuno dura ~62 s, quindi i suoi «10 minuti» di bootanimation diventano ~2 ore (`E-A10-RESCUE`, KI 61). Il kernel riavvia tramite `sprd_adi_restart_handler` (PMIC via ADI, non modellato) e si ferma con `Reboot failed -- System halted` (`E-A10-RESTART-HALT`, KI 62) | Nessuna modifica: silenziare `system_rescue` estenderebbe la lista dei servizi disattivati (decisione dell'utente, W-47) |
| Ripetizione dei test W-39 C | Raffica di proprietà e `class_restart` forzato erano in coda dopo l'attesa dell'avvio, mai terminata | Da ripetere |
| Settima corsa (Watchdog 20×, cinque adattamenti) | Ripristino del buffer a 229.376, `ttyS3` e `k706-touchd` presenti. **Il Watchdog non interviene più** e la prima istanza di system_server supera la fase in cui la corsa 6 la perdeva. Nuovo blocco: system_server crasha a 1.956 s e 2.924 s con `IllegalStateException: Error granting/upgrading runtime permissions`, lanciata apposta da Android 10 quando la richiesta all'app PermissionController supera il timeout fisso di **30 s** (`getRemoteRequestMillis()`, `movz x0, #0x7530` nel `boot-framework.oat` originale); solo la creazione del processo dell'app richiede 28,2 s. init resta reattivo in quattro ondate di riavvio (`E-A10-BOOT7`, `E-A10-PERMCTRL-TIMEOUT`, KI 63) | Corsa fermata a mano a ~3.040 s (nessuno stato salvato, nessuno snapshot demo); terzo limite di tempo fisso dopo Watchdog e `system_rescue`: serve una decisione (W-47) |
| Corsa W-39 C | Lanciatore pronto (`Local/tmp/launch_a10emu_w39c.py`: raffica di 4 × 250 `setprop`, `ctl.restart hwservicemanager`, sonde per 15 minuti, seconda raffica) | Da eseguire alla ripresa |

## 2026-12-19 · Sessione 3m — W-40, W-41, W-42, W-44 e corse A10_EMU 2–5 (non STOCK)

**Base:** `0c299f0` · **Attività:** W-40, W-41, KI 56, verifiche S8–S12 in A10_EMU · **Milestone:** MS (tabella A10_EMU).

**Decisioni dell'utente (19 dic):** eliminare lo stato `a10emu-boot-1` dopo verifica delle dipendenze; `oneshot` confermato solo in A10_EMU con verifica dinamica; correzione eMMC confermata con test estesi; correzione KI 56 nel modello QEMU senza sopprimere gli eventi di spegnimento; S8–S12 verificati separatamente (S10 solo con scambi validi a livello di protocollo, S11 con aggiornamento dei fotogrammi, interazione e stabilità); nessun intervento preventivo W-35/W-36; lista dei sei servizi non estendibile autonomamente.

**Stato eliminato: `a10emu-boot-1`** (registrazione prima dell'eliminazione)

| Campo | Valore |
|---|---|
| File | `Local/k706-qemu/states/k706-state-a10emu-boot-1.qcow2` + descrizione `.json` |
| Dimensione, SHA-256 | 48.561.324.032 byte, `9982884bf85a1ded8c7480924c88736d057311039ac0ec2285a0961fc8862304` |
| Configurazione | A10_EMU (`gralloc-linear`, `quiet-services` prima versione, solo `disabled`) |
| Origine | corsa `a10emu/k706-1797624085054422400/` (7200 s da `first-boot-scan`), stadio `android-boot-action`, salvata 2026-12-18T22:04:28Z |
| Catena sottostante | strato `a10emu-gralloc-linear+quiet-services-on-k706-state-first-boot-scan` (`4a93ee69…`) → `first-boot-scan` (`12683f7e…`) → STOCK_SWIFTSHADER `ext4-silent` (`51a1cf29…`) → userdata `ext4-silent` (`3f7d0323…`) → base |
| Contenuto diagnostico | 48,5 GB nella partizione userdata scritti dal vecchio modello eMMC durante il trim di `/data` (pattern 0xff, `E-A10-FSTRIM`); `/data` dopo il riavvio del framework e lo stallo di init (`E-A10-CLASSRESTART`). Le evidenze restano nella ricevuta della corsa in `Local/S3.zip` |
| Verifica dipendenze | 27 immagini qcow2 sotto `Local/` lette con `qemu-img info --backing-chain -U`: nessuna ha questo stato nella catena; unico riferimento testuale il manifesto storico `baseline-after-run1.json` |
| Conservato | lo strato di prima versione (786.432 byte), necessario a ripetere la prima corsa; nessun altro stato eliminato |

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| W-40, eMMC | Patch QEMU 0004: su una eMMC ad indirizzamento a blocchi erase, trim e discard (CMD35/36/38) azzerano l'intervallo con `blk_pwrite_zeroes(BDRV_REQ_MAY_UNMAP)` invece di scrivere ogni blocco. Suite qtest estesa, 14/14: cancellazioni allineate su dati di backing e overlay, singolo blocco, ripetuta, sovrapposta, estremi non allineati; blocchi adiacenti intatti; persistenza dopo riavvio di QEMU, attraverso un ulteriore overlay e dopo il ripristino di uno snapshot interno; valore cancellato coerente con `ERASED_MEM_CONT` del modello e dell'EXT_CSD originale (`E-A10-EMMC-ERASE`) | W-40 VERIFIED |
| KI 56, GPIO di alimentazione | Il PL061 sicuro del `k706` usava i pull-up predefiniti di QEMU: la linea di spegnimento era alta già al reset (QEMU usciva in 0,11 s senza `-no-shutdown`) e le richieste PSCI SYSTEM_OFF/SYSTEM_RESET del monitor EL3 non producevano alcun fronte (controllo negativo, `E-A10-POWERGPIO`) | Correzione nel modello: `pullups=0`, `pulldowns=0xff` come `virt`; sei varianti di avvio restano in esecuzione, pin 0 → `guest-shutdown`, pin 1 → `guest-reset`; nessun evento filtrato (`E-A10-POWERGPIO-FIX`, W-42) |
| W-41 | `oneshot` aggiunto ai sei servizi, solo in A10_EMU; nuovo strato `…-c2a0944c-…` (il nome contiene il digest del contenuto, così uno stato salvato non perde mai il suo strato) | Verifica dinamica con `ctl.restart hwservicemanager` |
| Seconda corsa (4 vCPU, 2 GiB) | Trim di `/data` completato, stato salvato 45 MB invece di 48,5 GB; nessuno dei sei servizi avviato, nessun `class_restart`; init mai in stallo (thread principale occupato dai cicli dell'hardware non modellato: `ctl.interface_start` del keymaster ogni 3,7 s, riassociazione USB ogni 12 s); S8 non raggiunto: il Watchdog di Android uccide system_server nove volte nell'ultima fase di avvio (`E-A10-BOOT2`, `E-A10-WATCHDOG`) | KI 57: velocità di TCG contro il limite fisso di 60 s, non un difetto del firmware |
| Terza corsa (8 vCPU, 4 GiB) | Avvio circa 1,7 volte più lento (zygote 894 s contro 521 s); il Watchdog interviene già nella costruzione di PackageManagerService; nell'ondata di riavvii che segue init entra di nuovo nello stallo di KI 53 a 2190 s, **senza** che i sei servizi siano mai partiti (`E-A10-BOOT3`) | Si resta a 4 vCPU; lo stallo è il difetto latente dell'init originale, raggiungibile da qualunque raffica di proprietà: va tolta la causa delle uccisioni del Watchdog |
| Profilo di I/O | All'inizio della terza corsa QEMU legge circa 1.850 blocchi da 512 byte al secondo usando 2,3 thread su 12: l'ospite attende il modello eMMC, che legge ogni blocco di un trasferimento multiplo con una richiesta separata (`E-A10-IO-BOUND`, KI 58) | W-44 |
| W-44, patch 0005 | READ_MULTIPLE_BLOCK legge i blocchi del trasferimento con una sola richiesta in una finestra svuotata da ogni comando e dal reset, mai oltre la fine della partizione. Suite qtest di 22 passi: dati e stati identici byte per byte al binario senza patch, 21 richieste invece di 3.294 (`E-A10-EMMC-READ`) | Quarta corsa: stessi ingressi della seconda, cambia solo il binario |
| Evidenze | La ricevuta conservava solo i primi 8 MiB della console (29,5 MB nella seconda corsa) | `stock.py` conserva testa e coda di ogni log fino a 32 MiB ciascuna (`vault_logs`), con test |
| Quarta corsa (patch 0005) | Stessi ingressi della seconda: richieste di lettura medie da 45 KB invece di 0,5 KB, ma l'avvio non è più rapido (precaricamento delle classi 69,0 s contro 74,2 s: con 4 vCPU l'avvio è legato alla CPU); system_server riparte sette volte, il Watchdog lo uccide nell'ultima fase (`IVold.remountUid`); init risponde alle sonde in 10–36 s, poi entra in stallo verso 6000 s; il PC entra in Modern Standby e il relè MCU si ferma per il timeout di Unicorn (`E-A10-BOOT4`, `E-A10-HOST-STANDBY`, KI 59) | Con 4 vCPU il limite è la CPU, non l'I/O; la fase finale è legata alla CPU sotto TCG. `stock.py --keep-awake`. Correzione: un primo confronto «1.435 s contro 124 s» accoppiava istanze diverse di zygote (riga di fine precaricamento persa da logd) ed è stato ritirato |
| Corsa W-41 dedicata | `ctl.restart hwservicemanager` a 1406 s: `class_restart main`, `hal`, `early_hal` riavviano 70 servizi; dei sei ne partono tre, una volta ciascuno, e refnotify uscito non viene riavviato (`oneshot` funziona); ma l'ondata stessa porta l'init originale nello stallo di KI 53 in meno di un minuto (`E-A10-W41`) | W-41 PARZIALE: il problema residuo è KI 53; proposta l'opzione C di W-39 (buffer dei socket più ampio prima di init) |
| Baseline STOCK | 34 voci, 0 differenze negli ingressi STOCK dopo le corse (`E-A10-BASELINE2`) | — |

## 2026-12-18 · Sessione 3l — A10_EMU: W-37 opzione A e W-39 opzione B (non STOCK)

**Base:** `300c7c3` · **Attività:** W-37, W-39, nuove W-40 e W-41 · **Milestone:** MS (tabella A10_EMU separata; STOCK invariato).

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Autorizzazione | L'utente autorizza W-37 A e W-39 B con condizioni (baseline integra, profilo separato e disattivabile, modifiche documentate, risultati separati da STOCK) | Nuova configurazione `A10_EMU`, mai classificata come STOCK |
| Baseline STOCK | Manifesto SHA-256 di 28 ingressi STOCK prima del primo strato; dopo la corsa: 0 differenze (`E-A10-BASELINE`) | Ripetere dopo ogni corsa A10_EMU |
| Gralloc a 32 bit | Un solo inizializzatore (0xa5c4, Thumb-2), stessa politica AFBC del 64 bit (`E-A10-GRALLOC32`) | Si modificano entrambe le copie: il mapper di ogni processo ricava di nuovo il formato |
| Strato A10_EMU | 7 file, 11 blocchi; il gralloc a 64 bit è un file sparso (buco al blocco 19): `ext4edit.rewrite_file` ora conserva i buchi interni (`E-A10-LAYER`) | Verifica per rilettura dell'intera catena |
| Condizione 4 (statica) | Nessun componente QF né `libmcuserialport.so` usa i sei servizi; il system_server QF non crea `VibratorService` (`E-A10-QF-STATIC`) | Parte dinamica dopo S8 |
| Prima corsa A10_EMU | Animazione di avvio originale a schermo: HWC `RGBA8888` fbc N, 122 flip, fotogrammi diversi fino a 5700 s (`E-A10-PRESENT`); i sei servizi non partono con `class_start` | W-37 A funziona come previsto |
| Trim di `/data` | vold avvia il trim; il modello eMMC di QEMU scrive il pattern cancellato in ogni blocco: 48,5 GB nell'overlay, I/O affamato (`E-A10-FSTRIM`) | W-40: correggere il modello eMMC (QEMU) |
| `class_restart` | Morte di `hwservicemanager` (SIGPIPE, 4987 s); `class_restart hal` riavvia anche i servizi `disabled`; lo stallo di init ritorna (`E-A10-CLASSRESTART`) | W-41: proporre `oneshot` accanto a `disabled` |

**Regressione:** `E-S3-REG12` (122/122 in laboratorio, 0 saltati; 42/42 pubblico).

**Funzione `snap` v6** (testo esatto):

```sh
snap() { getprop > /data/local/tmp/k706-props-$1.txt; ps -A -o PID,PPID,STAT,TIME,WCHAN,NAME > /data/local/tmp/k706-ps-$1.txt; cat /proc/tty/driver/* > /data/local/tmp/k706-tty-$1.txt 2>&1; timeout -s 9 60 lsof 2>/dev/null | grep -E 'tty(S|GS)' > /data/local/tmp/k706-ttyfd-$1.txt; timeout -s 9 30 service list > /data/local/tmp/k706-services-$1.txt 2>&1; { for t in /proc/1/task/*; do echo "$t $(cat $t/comm) $(cat $t/wchan)"; done; } > /data/local/tmp/k706-init-$1.txt 2>&1; timeout -s 9 60 dumpsys SurfaceFlinger > /data/local/tmp/k706-sf-$1.txt 2>&1; timeout -s 9 60 dumpsys window windows > /data/local/tmp/k706-win-$1.txt 2>&1; sync; echo K706-SNAPSHOT-$1; }
```

Comandi della console: `rm -f /data/local/tmp/k706-*; logcat -v threadtime -b main,system,events,crash -f /data/local/tmp/k706-logcat.txt -r 4096 -n 8 &`, la funzione, poi `sleep 800; snap 1`, `sleep 1000; snap 2` … `sleep 600; snap 6`; screendump a 1500, 2100 … 6900 s.

## 2026-12-18 · Sessione 3k — S8: stallo nell'init originale

**Base:** `74d6247` · **Attività:** W-38, nuova W-39 (decisione) · **Milestone:** MS (S8 bloccato, causa individuata).

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Avvio a caldo 2 | audioserver e HAL audio inizializzati e inattivi; ultimo passo registrato di system_server `StartQFAudioService`, ma `qfaudio` è registrato, quindi il thread lo aveva superato (`E-S3-W38-WARM2`) | Lettore DEX `Scripts/dexinfo.py`: in `SystemServer` originale il passo QF precede InputManager e WindowManager (`E-S3-QF-SYSTEMSERVER`) |
| Colonna WCHAN | In tutti gli avvii a caldo init (PID 1) è in `unix_stream_read_generic` e chi imposta proprietà (audioserver, system_server) in `unix_wait_for_peer` (`E-S3-W38-WARM3`) | Diagnostica mirata su init |
| Avvio a caldo 4 | Thread principale di init in `recvfrom` della risposta al proprio `property_set`; thread del servizio proprietà bloccato in `sendto` verso il thread principale; init tace da circa 1501 s (`E-S3-INIT-DEADLOCK`) | Stallo reciproco nell'init originale |
| Analisi statica di init | Servizio proprietà in stile Android 11 riportato su Android 10: `StartPropertyService` crea la coppia SEQPACKET prima di `init.rc` e alla fine fa passare `property_set` del thread principale dal socket | Difetto latente dell'init originale |
| Cicli di riavvio | rpmbproxy 21, tsupplicant 18, vibrator 16, keymaster 11, refnotify 5, nsproxy 5 riavvii in 1500 s: hardware non modellato (TEE, RPMB, modem, vibrazione) (`E-S3-RESTART-STORM`) | Alimentano lo stallo; opzioni A–D in W-39, decisione dell'utente |

**Regressione:** vedere `E-S3-REG11`.

**Funzione `snap` v5** (testo esatto, diagnostica di init):

```sh
snap() { { echo '== syscall'; cat /proc/1/syscall; echo '== stack'; cat /proc/1/stack; echo '== tasks'; for t in /proc/1/task/*; do echo "$t $(cat $t/comm) $(cat $t/wchan) $(cat $t/syscall)"; done; echo '== fds'; ls -l /proc/1/fd; } > /data/local/tmp/k706-init-$1.txt 2>&1; cat /proc/net/unix > /data/local/tmp/k706-unix-$1.txt 2>&1; ps -A -o PID,PPID,STAT,TIME,WCHAN,NAME > /data/local/tmp/k706-ps-$1.txt; ps -A -o PID,WCHAN | grep unix_wait_for_peer | while read q w; do echo "== $q $(cat /proc/$q/comm)"; cat /proc/$q/syscall; ls -l /proc/$q/fd | grep socket; done > /data/local/tmp/k706-waiters-$1.txt 2>&1; sync; timeout -s 9 120 debuggerd -b 1 > /data/local/tmp/k706-bt-init-$1.txt 2>&1; getprop > /data/local/tmp/k706-props-$1.txt; p=$(pidof system_server); kill -3 $p; sleep 60; ls -l /data/anr > /data/local/tmp/k706-anr-$1.txt 2>&1; sync; echo K706-SNAPSHOT-$1; }
```

## 2026-12-18 · Sessione 3j — W-38: primo avvio completo della scansione e avvio a caldo

**Base:** `c3031e8` · **Attività:** W-38 · **Milestone:** MS (S8 parziale).

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Primo avvio, 7200 s | system_server da 514 s; scansione dei pacchetti 1977 s, `pms_scan_end` a 2713 s, `packages.xml` scritto; dopo SensorService (2887 s) il thread principale non registra altro per 72 minuti, ma logd perde moltissimo (8934 marcatori di perdita) (`E-S3-W38-FIRSTBOOT`) | Il disco dopo la scansione diventa lo stato `first-boot-scan` (`E-S3-STATE-FIRSTBOOT`) |
| Istantanea | `ttyS0`: tx 0, rx 0, nessun processo lo apre; poi la console resta bloccata | Causa: il mio ciclo sui descrittori (un `readlink` per descrittore) non finisce sotto TCG (`E-S3-SNAP-LOOP`); ora `lsof` con `timeout` |
| Avvio a caldo 1 | Da `first-boot-scan`: `pms_ready` a 1714 s (mai raggiunto nel primo avvio), poi UserManager, UsageStats, WebView, EntropyMixer, AccountManager, provider di sistema e InputManagerService verso 2400 s; AlarmManager porta l'orologio al 2025-01-01; audioserver bloccato in `unix_wait_for_peer` (`E-S3-W38-WARM1`) | Il log si interrompe al limite di 8 MiB perché `logcat -f` aveva accodato al file del primo avvio: ora file nuovo e rotazione a 4 MiB |
| MCU | Il relè consegna 33 byte di rapporti del firmware QF05, nessun byte dal guest: nessun servizio QF ha ancora aperto `ttyS0` | S10 dipende dal completamento di S8/S9 |

**In corso:** avvio a caldo 2 da `warm-boot-1` (3900 s) con stack nativi e Java di system_server, audioserver, HAL audio e SurfaceFlinger.

**Funzione `snap` v3** (testo esatto, corse W-38 dal secondo avvio a caldo):

```sh
snap() { getprop > /data/local/tmp/k706-props-$1.txt; ps -A -o PID,PPID,STAT,TIME,WCHAN,NAME > /data/local/tmp/k706-ps-$1.txt; cat /proc/tty/driver/* > /data/local/tmp/k706-tty-$1.txt 2>&1; timeout -s 9 60 lsof 2>/dev/null | grep -E 'tty(S|GS)' > /data/local/tmp/k706-ttyfd-$1.txt; sync; for n in system_server audioserver android.hardware.audio@2.0-service surfaceflinger; do timeout -s 9 90 debuggerd -b $(pidof $n) > /data/local/tmp/k706-bt-$n-$1.txt 2>&1; done; timeout -s 9 120 debuggerd -j $(pidof system_server) > /data/local/tmp/k706-java-system_server-$1.txt 2>&1; timeout -s 9 30 service list > /data/local/tmp/k706-services-$1.txt 2>&1; sync; echo K706-SNAPSHOT-$1; }
```

## 2026-12-18 · Sessione 3i — W-38: stati del dispositivo per l'avvio a caldo

**Base:** `8e40a9b` · **Attività:** W-38.

Ogni corsa STOCK parte da `/data` vuota, quindi ripete la scansione del primo avvio (oltre 30 minuti sotto TCG). `stock.py --save-state NOME` congela l'overlay di una corsa finita come stato di sola lettura (`Local/k706-qemu/states/`), con l'impronta SHA-256 dello stato e di ogni strato sottostante; `--from-state NOME` crea l'overlay della corsa successiva sopra quello stato, rifiuta strati ricostruiti o stati modificati e non ricostruisce mai gli strati sotto uno stato. Test di laboratorio con `qemu-img` reale su immagini temporanee. Il test di lettura post-mortem ora si salta mentre un QEMU `k706` scrive l'overlay: un primo tentativo durante la corsa W-38 aveva letto il disco a metà scrittura (`bad directory`).

**Regressione:** `E-S3-REG9` (100 test, 1 saltato con motivo; profilo pubblico 35/35).

## 2026-12-18 · Sessione 3h — W-33: perché lo schermo resta nero (AFBC) e controllo negativo Mali

**Base:** `726f557` · **Attività:** W-33, nuove W-37 (decisione AFBC) e W-38 (avvio completo senza display) · **Milestone:** MS (S8 parziale; S11 bloccato in attesa di una decisione).

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Corsa `ext4-silent`, 1800 s | bootanimation vivo per tutta la corsa (`E-S3-BOOTANIM-SILENT`); SurfaceFlinger compone (`flips=158`) ma i 14 screendump sono tutti neri | Indagine sul percorso di presentazione |
| Client target | L'unico layer (bootanimation, uso CPU, lineare) è composto in GLES; i buffer del client target (uso 0x1a00, nessun bit CPU) sono registrati dal gralloc originale con `internal_format=300000001` (AFBC); l'HWC riporta `fbc Y` e il DPU riceve un layer XFBC (formato 8) che il modello non disegna (`E-S3-AFBC-FBTARGET`) | SwiftShader scrive pixel lineari in un buffer allocato AFBC: decodificare XFBC nel modello non basterebbe; trattarlo come lineare produrrebbe un'immagine inventata |
| Politica AFBC del gralloc | Decodifica statica (`Emulation/graphics/afbc.py`): capacità costanti di build (GPU 0x188f, DPU 0x807) in sei copie inline dell'inizializzatore; nessun dlopen/dlsym; unica proprietà letta `ro.product.device`; AFBC escluso solo con uso CPU (maschera 0x66) (`E-S3-AFBC-POLICY`) | Corretta un'annotazione precedente che scambiava GPU e DPU |
| Proprietà FBC | `ro.vendor.{gpu,sf,vsp}.fbc=1` sono impostate da `init.common.rc` ed etichettate per l'allocatore, ma nessun binario di vendor, system o product le legge (`E-S3-AFBC-PROPS`) | Nessun interruttore di configurazione: ogni soluzione cambia il comportamento dello stack grafico originale, quindi decide l'utente (W-37, opzioni A–D in `Documentation/GRAPHICS_PROFILES.md`) |
| Controllo negativo STOCK_MALI | Lo stesso `k706_gfxtest` sullo stack originale: gralloc 3 superati, l'EGL Mali non apre il driver (`Failed creating base context…`): 3/1/4, uscita 1; SurfaceFlinger si riavvia e system_server non parte (`E-S3-GFXTEST-MALI`) | La differenza tra i due profili è solo l'EGL |
| S8 | A 1800 s system_server è ancora nella scansione dei pacchetti del primo avvio (51 nomi su 210 in 13 minuti) (`E-S3-PMS-FIRSTBOOT`) | Corsa di 2 h senza display, con il firmware QF05 su `ttyS0` e istantanee periodiche (W-38) |
| UART | Il driver originale legge ICLR (0x14) in `sprd_stop_tx`/`sprd_stop_rx`; il modello registra ogni lettura come non modellata e restituisce 0 (`E-S3-UART-ICLR`) | Innocuo; da rendere esplicito alla prossima ricompilazione di QEMU |

**Regressione:** vedere `E-S3-REG8`.

**Prossimo passo:** decisione dell'utente su W-37; esito della corsa lunga W-38 (S8–S10).

**Funzione `snap` usata nelle corse W-38** (digitata sulla console come un solo comando, testo esatto):

```sh
snap() { getprop > /data/local/tmp/k706-props-$1.txt; ps -A -o PID,PPID,STAT,TIME,NAME > /data/local/tmp/k706-ps-$1.txt; cat /proc/tty/driver/* > /data/local/tmp/k706-tty-$1.txt 2>&1; for p in /proc/[0-9]*; do for f in $p/fd/*; do case $(readlink $f) in /dev/tty[SG]*) echo $p $(cat $p/comm) $(readlink $f);; esac; done; done > /data/local/tmp/k706-ttyfd-$1.txt 2>/dev/null; service list > /data/local/tmp/k706-services-$1.txt 2>&1; timeout 60 dumpsys SurfaceFlinger > /data/local/tmp/k706-sf-$1.txt 2>&1; sync; echo K706-SNAPSHOT-$1; }
```

## 2026-12-18 · Sessione 3g — W-33: profili grafici STOCK_MALI e STOCK_SWIFTSHADER

**Base:** `e87b9ac` · **Attività:** W-33, W-32, nuove W-34, W-35, W-36 · **Milestone:** MS (S8 e S11 parziali solo nel profilo dichiarato).

**Obiettivo:** un renderer EGL/GLES software selezionabile, solo per il banco, che lasci invariati kernel, SurfaceFlinger QF, gralloc Mali, HWC UNISOC, driver display, applicazioni e servizi.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Provenienza | Immagine ufficiale `system-images;android-29;default;arm64-v8a` r8, SHA-1 uguale al manifest Google; SwiftShader 4.1.0.5, "OpenGL ES 3.0"; **solo 64 bit**, nessuna immagine API 29 armeabi-v7a (`E-S3-SWS-PROVENANCE`, `E-S3-SWS-ABI32`) | Tutto fissato in `swiftshader.lock.json`; i binari restano in `Local/gfx/` |
| ABI | NEEDED tutti LL-NDK o VNDK-SP; 736/736 simboli risolti nel namespace sphal originale; `sync_wait@LIBSYNC` si lega alla libsync originale non versionata, come già fanno gralloc e HWC originali (`E-S3-SWS-ABI`) | Analisi riproducibile in `swiftshader.py inspect` |
| Gralloc | SwiftShader usa `hw_get_module` e gralloc1 LOCK/UNLOCK (nessun mapper HIDL né ION); il modulo originale è gralloc1 1.0 con LOCK/UNLOCK; uso CPU ⇒ buffer lineari, niente AFBC (`E-S3-SWS-GRALLOC1`) | Nessun adattatore necessario |
| Selezione | `ro.hardware.egl` non è in `build.prop`: lo imposta `init.common.rc` con `setprop … mali` in early-init (`E-S3-EGL-SELECT`) | La riga in `build.prop` vince (proprietà ro già impostata); `init.common.rc` resta identico |
| Spazio | vendor pieno (230 blocchi liberi), super con 14,3 MiB liberi; le code delle partizioni logiche sono hashtree/FEC/footer AVB, mai letti perché il fstab originale non usa `avb` (`E-S3-VENDOR-SPACE`, `E-S3-AVB-LOGICAL`, spiegato il punto 27) | Strato COW: slot 0 LP (system ridotto al suo ext4, vendor con seconda estensione), vendor ext4 ingrandito, 3 librerie + alias 32 bit, 2 righe in `build.prop`; slot 1 (layout precedente) invariato (`E-S3-LP-SLOTS`, `E-S3-GFX-LAYER`) |
| Test isolati | `k706_gfxtest` (clang di Visual Studio, link contro le librerie originali, fixture `ext4-gfxtest`): gralloc RGBA/RGBX e 720×1280, EGL pbuffer, EGLImage su buffer Mali, window surface su BufferQueue: 7 superati, 0 falliti, 1 saltato (native fence) (`E-S3-GFXTEST-SWS`) | Rendering in memoria verificato; la presentazione resta da vedere |
| Prima corsa | SurfaceFlinger parte e non cade; all'accensione del display il kernel va in panic: STP a 64 bit su `panel_size`, rifiutato dal modello DPU (`E-S3-SWS-BOOT1`) | Accessi a 64 bit divisi in due da 32 bit (`E-S3-DPU-STP`) |
| Seconda corsa | system_server avviato (prima volta in STOCK), bootanimation vivo, SurfaceFlinger con SwiftShader, display acceso con la rotazione QF (`E-S3-SF-SWS`); ma nessun vsync, `flips=0`, schermo nero (`E-S3-VSYNC-STALL`) | Causa: `sprd,initial-stop-state` del DT derivato. Ora il DPU parte in esecuzione come lo lascia U-Boot e il nodo DPU è quello originale (`E-S3-DPU-HANDOFF`, W-34) |
| Terza e quarta corsa | system_server attivo per 1800 s; bootanimation cade con SIGSEGV; con `print-fatal-signals` il fault è `audioplay::playClip+0xa0` (coda OpenSL ES NULL): manca il modello audio, `media.audio_policy` non parte; la clip è in `/great/bootanimation.zip` (`E-S3-SWS-BOOT3`, `E-S3-BOOTANIM-AUDIO`) | Difetto del percorso di errore audio originale, non di SwiftShader. Fixture diagnostica `ext4-silent` (interruttore originale), W-36 per l'audio |

**Regressione:** suite di laboratorio e profilo pubblico estesi con i test grafici (vedere `E-S3-REG7`).

**Prossimo passo:** primo fotogramma presentato con `ext4-silent`, controllo negativo STOCK_MALI dei test isolati, poi `sys.boot_completed`, servizi QF e S10.

## 2026-12-17 · Sessione 3f — Percorso display: DRM e HWC originali sui modelli DPU/DSI

**Base:** `c294e7c` · **Attività:** W-32 (parziale), W-33 · **Milestone:** MS (S8 bloccato dalla GPU).

**Obiettivo:** far creare `/dev/dri/card0` al driver DRM originale e fermare il ciclo di riavvii dell'HWC, senza modificare le immagini originali.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Analisi | Driver DRM UNISOC compilato nel kernel: DPU `dpu-r4p0`, DSI `r3p1`, D-PHY, pannello, IOMMU `iommuvaul5p-dispc`, GSP r8p0 come componente DRM; registri ricavati dal sorgente GPL Motorola 4.14.133 (`28b19e34`) e confrontati col binario | Al primo enable il kernel originale **non** programma DSI, D-PHY e pannello (variabile statica `sprd_dsi_encoder_enable.is_enabled`, verificata nel disassemblato): presuppone il bootloader |
| Modelli | `sprd-dpu-r4p0` (RUN/STOP/REG_UPDATE, interrupt, timer di quadro, scan-out tramite la tabella MMU), `sprd-dsi-r3p1` (solo memoria e log), AP AHB e PWM come `sprd-glb` | Build incrementale 35,6 s, binario `100f31bb…1ade`. Nessun nuovo simbolo Kconfig |
| DT derivato | Nodi display mantenuti, clock fissi (sorgenti DPU, core 384 MHz, DPI 76,8 MHz del pannello originale), `sprd,initial-stop-state` (nessuno splash U-Boot), `lcd_name` tra gli argomenti di boot, ION abilitato | `--display none` resta il controllo negativo |
| Corsa da 50 s | `[drm] Initialized sprd 1.0.0 … on minor 0`, DPU/DSI/GSP legati, `panel driver probe success`, VCOM PWM; nessun abort (`E-S3-DRM-BIND`) | — |
| Corse da 660 s | HWC 2.1: modo 720×1280@60, `SprdDrm:: Init success`, 0 uscite (prima 7) (`E-S3-HWC-INIT`) | Logcat scritto su `/data/local/tmp` e letto post-mortem: niente intreccio con la console (`E-S3-LOGCAT-FILE`) |
| Nuovo blocco S8 | SurfaceFlinger (con le modifiche QF: pannello 720×1280 ruotato, densità 160) carica `libGLES_mali.so`; Mali: `Failed creating base context during opening of kernel driver`; poi SIGSEGV, 4 crash e 4 riavvii di zygote in 660 s; il DPU non viene mai avviato (`E-S3-SF-MALI`) | La Mali-G52 non è emulabile: serve un EGL/GLES software dichiarato come Strategia C (W-33), con lo stack Mali originale come controllo negativo |

**Regressione:** 76 su 76 in laboratorio, 28 su 28 nel profilo pubblico (`E-S3-REG6`); controllo negativo `--display none` con lo stesso binario: niente DRM, HWC di nuovo in uscita (`E-S3-DISPLAY-NEG`).

**Decisione richiesta:** scelta e reperimento del renderer software per W-33 (binari SwiftShader per Android 10 arm64 da un'immagine ufficiale di emulatore, circa 1 GB di download, oppure compilazione con NDK) e modifica tracciata di una copia della partizione vendor (`ro.hardware.egl`, librerie EGL). Senza GPU nessuna strada fedele al 100% porta a S8.

## 2026-12-16 · Sessione 3d — Dominio camera, console e primo logcat

**Base:** `7ec8924` · **Attività:** W-28, W-31, nuove W-32 e W-33 · **Milestone:** MS (S7 parziale, S8 bloccato).

**Obiettivo:** superare l’Oops di `sprd_cam_pw_on`, osservare Zygote e System Server e capire il primo ostacolo verso `sys.boot_completed`.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| Dominio camera | `sprd_campw_init` legge PMU APB `0x327e0000` (force-shutdown `0x24` bit 25, stato `0x10c` maschera `0x00ff0000`) e scrive MM AHB `0x62200000` | Nuovo modello `sprd-glb`: memoria a 32 bit, alias SET/CLR, regola del dominio MM (stato 0 acceso, 7 spento), primo accesso a ogni registro non modellato registrato. Nessun nuovo simbolo Kconfig: build incrementale di 103 s |
| 1ª corsa | Niente Oops, ma `sprd_cam_pw_on … ret -2`: il probe si interrompe in silenzio se `clk_get_parent()` è NULL (`E-S3-CAMPW-CLK`) | Due clock fixed-factor ×1 nel DT derivato per AHB e matrice MM, figli del 26 MHz |
| 2ª corsa | `cam power init end`; a 324 s `sprd_cam_pw_on … Done, uses: 1`, poi `pw_off … Done`; nessun panic in 600 s (`E-S3-CAMPW`) | Problema noto 28 risolto. L’innesco di `logcatd` con la proprietà persistente arriva solo a 428 s: troppo tardi |
| Console | Il servizio `console` dello stock parte a 209 s su `ttyS1` (`console:/`) | Nuovo `console_tap.py`: registra ogni byte e, solo se richiesto, digita comandi dopo il prompt, come su una UART di debug. Nessuna immagine modificata |
| 3ª corsa (660 s) | Comandi ricevuti ed eseguiti tramite il percorso RX dell’UART SPRD (`E-S3-UART-RX`); 4.958 righe di logcat e getprop (`E-S3-LOGCAT`) | Primo logcat dell’Android originale sul banco |
| Diagnosi S8 | HWC 2.1 UNISOC: `Failed to open dri`, `Can't initialize drm object -19`, uscita con stato 1. `onrestart` riavvia surfaceflinger e quindi zygote: 7 uscite HWC e 8 avvii di zygote; il preload non finisce mai, nessun system_server (`E-S3-HWC-DRM`) | Serve il sottosistema display (DPU, DSI, D-PHY, pannello, IOMMU del display): nuova W-32. Dopo, SurfaceFlinger richiederà EGL/GLES: la Mali-G52 non è emulabile, ripiego software dichiarato come Strategia C (W-33) |
| Classificatore | Il ring printk da 1 MiB si riavvolge nelle corse lunghe: una ricevuta ha registrato solo le tappe Android | Tappe lette anche dalla console passiva, mai dall’output dei comandi digitati (`E-S3-CLASSIFY`); ricevuta storica lasciata invariata |

**Osservazioni da non sovrainterpretare:** `ro.debuggable=0` ma `console` attivo e `ro.bootmode=unknown` (manca il parametro di boot-mode nel banco, file rc di calibrazione e fabbrica che avviano la console); keymaster e `vendor.rpmbproxy` falliscono in assenza del TEE. Nessuna conclusione sulla sicurezza dell’unità fisica.

**Regressione:** 73 su 73 in laboratorio, 27 → 28 nel profilo pubblico (`E-S3-REG5`).

**Prossimo passo:** W-32, modello del sottosistema display per il driver DRM originale, così che l’HWC originale si inizializzi senza riavvii; poi la decisione su EGL (W-33) quando SurfaceFlinger arriva a RenderEngine.

## 2026-12-16 · Sessione 3c — Macchina `k706`: Android 10 originale fino a Zygote

**Base:** `78117b6` · **Attività:** W-25, W-26, W-27, W-28, nuova W-31 · **Milestone:** MS (STOCK S3–S6 verificati, S7 parziale).

**Obiettivo:** compilare il QEMU personalizzato, eseguire il kernel 4.14.133 originale sulla macchina `k706` con gli indirizzi UMS512 e superare i gate S3–S5 con il driver eMMC originale.

| Passo | Osservazione | Decisione / correzione |
|---|---|---|
| `configure` sotto un percorso con spazi | Python del venv non eseguibile da meson; `dlltool` dei plugin; symlink del `qemu-bundle` negato (`WinError 1314`); `windres` rompe il preprocessore | Forma 8.3 mista per venv e meson (patch 0000); `--disable-plugins`; ripiego su hard link/copia (patch 0003); wrapper `tools/k706-windres.py`. Nessuna impostazione di Windows modificata (niente Developer Mode) |
| Build | Riuscita; binario separato in `Local/k706-qemu/bin`; `test`: macchina `k706`, `sprd-uart`, `sprd-sdhc-r11p1`, `emmc` | Una modifica Kconfig ricompila quasi tutto (~30 min): i prossimi dispositivi vanno aggiunti senza nuovi simboli |
| 1ª esecuzione | SEA in `sprd_putc+0x3c`: l’earlycon originale scrive TXD con `strb` e attende LSR bit 15 | Modello UART: accessi da 1–4 byte, `TX_OVER` sempre attivo. Il log della console arriva fino allo userspace |
| 2ª esecuzione | SEA in `mbox_init` (initcall che ignora `status = "disabled"`, scrive AON APB `0x327d1004`) | Nodo mailbox rimosso dal DT derivato: nel banco non esistono core remoti. Motivazione e ricevuta in `K706_REMOVE` |
| 3ª esecuzione | SEA a `0x322E000C` in `sprd_systimer_init` | Modellati i contatori AON `syst` (1 kHz) e `sysfrt` (32768 Hz) solo agli offset letti dal kernel |
| **S3** | `mmcblk0: mmc0:0001 QEMU!! 116 GiB`, `mmcblk0boot0/1`, `mmcblk0: p1 … p46` | Driver `sprd-sdhcr11` originale sul modello SDHC r11p1 (ADMA2 a 128 bit) |
| Letture multi-blocco | Tutti i CMD18/CMD25 in timeout; il kernel ripiegava su letture singole | Il driver usa Auto-CMD23 (Transfer Mode `0x3b`), QEMU azzerava il bit 3. Aggiunto il quirk Auto-CMD23: zero errori, second stage da 29,9 s a 14,8 s |
| **S4–S5** | `Created logical partition product/vendor/system` su dm-0/1/2, `metadata` montata, `Switching root to '/system'`, vendor e product montate | Metadati LP del `super` originale letti dal first stage originale |
| **S6** | `init second stage started!`; policy SELinux precompilata del vendor; logd, servicemanager, hwservicemanager, vndservicemanager, vold | — |
| `/data` | `userdata` a zero: `Invalid ext4 superblock`, `mount_all` fallisce, nessuno Zygote | Il fstab originale non cifra `/data`. Generatore ext4 deterministico (`Emulation/userdata.py`) in un layer qcow2 sopra la base invariata; dimensione = partizione meno i 16 KiB riservati da `resize2fs`, altrimenti Android ridimensiona per minuti |
| **S7 (parziale)** | e2fsck di Android: `clean`; `resize2fs`: `Nothing to do`; `/data` ext4 montata; `zygote` e `zygote_secondary` avviati a 72 s; poi gli HAL vendor | Il keymaster UNISOC termina con segnale 6 e riparte: manca il TEE. Avanzamento di Zygote e System Server non ancora osservato (manca la cattura di logcat) |
| Relay MCU | Firmware QF05 originale: frame spontanei `01 B1 …`, `01 B0 40`; a `wake` (`01 10 02`) risponde `02 10 02` (TYPE 2, candidato ACK) | Verificato da solo; il lato guest (`ttyS0` da McuManagerService) dipende da S9 |

**Controlli negativi:** `--userdata blank` riproduce il fallimento di `/data` (`E-S3-USERDATA-NEG`); la prima esecuzione con l’UART a 32 bit resta come prova del SEA (`E-S3-K706-UART`). **Regressione:** 71 su 71 in laboratorio, 27 su 27 nel profilo pubblico (`E-S3-REG3`).

**Dopo il commit `b5de7e5`:** con `--mttcg --smp 4` (600 s) l’init originale esegue le azioni `boot`, avvia le classi HAL e core e **surfaceflinger** (264,9 s); a 311,5 s un Oops per dereferenziazione NULL in `sprd_cam_pw_on` (modulo vendor `sprd_camera`, aperto dall’HAL camera) blocca il kernel: il dominio di alimentazione della camera non è modellato (`E-S3-MTTCG`). Nuovo lettore post-mortem di `/data` dall’overlay qcow2 (`Emulation/datafs.py`): 163 voci scritte da Android, `packages.xml` non ancora presente (`E-S3-DATAFS`). Il classificatore riporta ora tappe Zygote/boot/SurfaceFlinger e il punto dell’Oops.

**Prossimo passo:** superare l’Oops della camera (modello del dominio di alimentazione e dei registri globali PMU/AON necessari, oppure nessuna apertura del dispositivo senza modificare le immagini originali), poi S8 (`sys.boot_completed`), servizi QF (S9) e traffico reale su `ttyS0` (S10).

## 2026-12-15 · Sessione 3b — QEMU personalizzato ed eMMC originale (checkpoint)

**Base:** `92c0529` · **Attività:** W-26, W-27, W-28 · **Milestone:** MS (STOCK S3–S5 in preparazione).

| Passo | Esito | Note |
|---|---|---|
| Toolchain MSYS2 UCRT64 in `Local/msys64` | Riuscito (1,38 GB) | Versioni dei pacchetti fissate in `Emulation/QEMU/toolchain.lock.json`. L’inizializzazione del portachiavi non avviene in modo non interattivo: ora è esplicita |
| Sorgente QEMU 11.1.4 | Riuscito | SHA-256 `2ec793f6…7458`; firma OpenPGP valida, chiave `CEAC…B584` scaricata e non certificata in modo indipendente |
| Macchina `k706`, UART SPRD e SDHC r11p1 | Scritti, **non ancora compilati** | Indirizzi UMS512 originali; indirizzi non modellati senza dispositivo, quindi un accesso produce un abort |
| eMMC virtuale | Verificata | BOOT0/1, GPT originale e 45 partizioni: 49 regioni identiche byte per byte; `userdata` sintetica (zero), RPMB assente |
| `configure` | **Bloccato** | Risolto il problema degli spazi nel percorso (nomi 8.3 e patch 0000). Ora mancano `setuptools`, `wheel` e `pip` per installare offline il pacchetto `qemu.qmp` incluso |
| Regressione | 64 su 64 e 24 su 24 | Monitor EL3 v2 riverificato su `virt` |

**Errori trovati e corretti prima dell’uso:** pin di spegnimento e riavvio del monitor EL3 invertiti; `git apply` saltava in silenzio tutte le patch perché l’albero QEMU sta dentro il repository del progetto (ora `GIT_CEILING_DIRECTORIES` e verifica inversa obbligatoria).

**Ripresa:** vedere il checkpoint in [CHATGPT_HANDOFF](CHATGPT_HANDOFF.md). Prossimo passo: `setup`, poi `configure` e `build`, quindi la prima esecuzione STOCK sulla macchina `k706` (gate S3).

## 2026-12-15 · Sessione 3 — Baseline STOCK: kernel originale fino all’init di Android 10

**Base:** `929fe1a` · **Attività:** W-25 (nuove W-26…W-30) · **Milestone:** MS (STOCK), checkpoint S0–S2.

**Obiettivo:** eseguire il kernel 4.14.133 originale non modificato e il ramdisk originale, individuare il primo ostacolo reale e conservarne le prove.

| Esperimento | Osservazione | Interpretazione |
|---|---|---|
| Sonde interrotte recuperate | Kernel originale su `virt` con KASLR: PC fermo dopo circa 1,8 s, seriale vuota | Il kernel non ha driver PL011: il silenzio era atteso. **Corretta** la lettura iniziale “inattivo”: si trattava di un blocco dopo un panic |
| Lettura di kallsyms e del ring printk | 89.609 simboli decodificati; record del log da 20 byte (`CONFIG_PRINTK_CPUID`) | Il log del kernel si legge dalla RAM del guest, senza console |
| KASLR disattivato con `dtb-randomness=off` | Oops: `PC is at __arm_smccc_smc`, `LR is at sprd_sip_svc_init+0x48`, `x0=0x82000100` | Chiamata SiP UNISOC senza firmware EL3: istruzione non definita, panic, sysdump e deadlock |
| Monitor EL3 del banco (VSM) | PSCI 1.0 via SMC, risposta `SMC_UNK` alla SiP; il kernel stampa `SPRD SIP SVC PERF:v-1.0` | Nessun successo inventato; il monitor non è il `sml` originale |
| DT scaricato in modalità diversa | External abort leggendo l’ID PrimeCell di `pl061@9030000` | Errore del banco: con firmware e ACPI attivo QEMU sostituisce la GPIO. Corretto scaricando il DT nella stessa modalità, con `acpi=off` |
| Avvio corretto | `init: init first stage started!`; attesa di `metadata` e `super`; dopo 10 s `reboot,bootloader`; nessun PSCI `SYSTEM_RESET` | L’Android init originale gira. Manca lo storage: nel kernel ci sono solo SDHC r11p1 e USB EHCI/OHCI di piattaforma |
| SMP | 4 CPU avviate con PSCI `CPU_ON` | Percorso multiprocessore del monitor verificato |
| Determinismo | Due esecuzioni con `-icount`: ring printk da 1 MiB identico byte per byte, stesse chiamate SMC | Base di regressione ripetibile |

**Interruzione:** il PC si è bloccato durante la scrittura dei test. Verifica dopo il riavvio: nessun file a metà; 10.710 file di riferimento (9,33 GiB) con SHA-256 invariato; archivi privati con CRC valido; risultato riprodotto con monitor e DTB identici.

**Test:** 60 su 60 nella suite di laboratorio (50 precedenti e 10 nuovi) e 22 su 22 nel profilo pubblico. Controllo negativo senza monitor EL3 conservato. Riferimenti: `E-S3-PROBE`, `E-S3-SYMBOLS`, `E-S3-UNDEF`, `E-S3-VSM`, `E-S3-DTFIX`, `E-S3-INIT`, `E-S3-SMP`, `E-S3-DET`, `E-S3-REG`, `E-S3-AUDIT`.

**Decisione e prossima prova:** autorizzata la toolchain MSYS2 portabile per un QEMU personalizzato (W-26). Priorità: controller SDHC r11p1 ed eMMC (W-27), poi UART SPRD (W-28). La baseline STOCK resta **parziale**.

## 2026-12-15 · Preparazione del repository GitHub

**Obiettivo:** rendere il lavoro consultabile e permettere una prima esecuzione senza redistribuire il materiale della radio.

- Conservati il Git locale e i commit tecnici, incluse le matrici in lavorazione. Aggiornati i punti di ingresso, gli stati e i collegamenti fra documenti.
- Introdotto il profilo `--public`. Con la sola libreria standard di Python 3.11 sono passati **17 test su 17**. La suite del laboratorio ha confermato **50 test su 50**; i 17 sono un sottoinsieme, non un totale da sommare.
- Controllati i percorsi esclusi, i file tracciati e la cronologia destinata a GitHub. I risultati locali, gli input OEM e i binari generati non fanno parte del repository.

**Prossima verifica:** eseguire il profilo pubblico anche in un clone pulito dopo ogni modifica degli import o dei percorsi. Per i test completi usare il laboratorio privato e conservare separatamente le nuove prove.

## 2026-12-15 · Sessione 2 — UART bidirezionale e BSP

**Base:** `acd1997` · **Implementazione:** [`6f15c49`](https://github.com/mauriziofantino/android-OS-K706/commit/6f15c49fa74129f0157629fa13398c6d49e0ecb7) · **Attività:** W-07, W-09, W-11, W-12, W-14, W-15, W-21–W-24.

### Esperimenti e conclusioni

| Esperimento | Osservazione | Interpretazione |
|---|---|---|
| Superamento del blocco ADC | La lettura successiva alla calibrazione è distinta dai campioni; DMA circolare su sette canali | Il firmware raggiunge il ciclo principale senza patch |
| Controlli UART | Nessuna emissione nella finestra senza input o con checksum errato. La richiesta valida produce 62 byte in quattro trame | L’uscita è generata dal programma originale nella routine IRQ27 |
| Guest Linux ARM64 | La prima prova via standard input/output non ha completato lo scambio. Il collegamento seriale su loopback dedicato ha permesso avvio e volume | 18 byte ricevuti e 71 trasmessi dal firmware. Non è il framework Android |
| Client Java | Verificati avvio, versione, volume e mute attraverso il canale comune. DEX di 4.736 byte riprodotto | Il client gira sulla JVM del PC, non in ART |
| Confronto ACK | I messaggi di avvio con CID `25`, `23`, `22` si ripetono senza ACK. La prima ripetizione non compare nel controllo con ACK | Evidenza di ritrasmissione del gruppo, non identificazione dell’heartbeat |
| Esecuzione prolungata | 15.460.000 visite al codice, 13 trame e 210 byte trasmessi. Arresto al limite programmato | Non è una misura di tempo reale o una prova di durata sul veicolo |
| Contratto della scheda | Compilato un verificatore ARM64. Accettate 69 proprietà selezionate; rifiutati alias UART scambiati e una lunghezza pannello non valida | Nessun kernel di produzione né driver convalidato sulla radio |
| Audit moduli | 239 dei 655 nomi importati dai moduli originali non compaiono nell’inventario BTF del GKI provato | Elenco di verifiche per il porting, non una prova di incompatibilità KMI |
| Pannello locale | Edge ha verificato modalità firmware e replay, con blocco dei comandi durante il replay | Non è una sessione grafica Android |

**Problema corretto:** una prima prova di reset confrontava contatori ancora collegati allo stato vivo. Le istantanee ora sono copie indipendenti. L’asserzione originale è rimasta attiva e il test è passato.

**Esito:** M4 verificata entro il profilo dichiarato. M5 e M7 parziali. Mancano l’avvio Android, i sorgenti Aidata completi verificabili, la chiusura delle dipendenze di piattaforma e la prova di recupero. Riferimenti: `E-S2-UART`, `E-S2-GUEST`, `E-S2-JAVA`, `E-S2-ACK`, `E-S2-BSP`, `E-S2-REG`.

## 2026-12-14/15 · Sessione 1 — Inventario e primo avvio

**Commit:** `d3613e3` e `acd1997` · **Attività:** W-01–W-06.

- Verificati 47 file immagine con i due valori SHA-256 registrati e controllate entrambe le GPT. Una voce storica rimandava a una posizione non più presente; la copia OTA 2026 è risultata identica per hash.
- Ricostruite le partizioni logiche e le due OTA. Corrispondono tutti i 1.059.205 blocchi definiti dell’aggiornamento 2026; le aree cancellate sono state trattate separatamente.
- Avviato due volte il GKI Linux 6.12.38 in QEMU ARM64. Il PID 1 diagnostico ha verificato il protocollo Binder 8. Prima esecuzione del firmware QF05 non modificato; inizializzazione RAM verificata, arresto successivo sulla lettura ADC.
- Prima suite: **25 test su 25**. Il ripristino fisico non è dimostrato. Nessun accesso alla radio.

## Modello per le prossime sessioni

```text
Data UTC · Titolo
Commit di partenza / commit del risultato:
Requisiti R-xx · Attività W-xx · Milestone Mx:
Obiettivo e criterio di accettazione:
Ambiente, versioni, input autorizzati e profilo:
Comando riproducibile e riferimento E-…:
Esito osservato, controllo negativo e limitazioni:
Decisione, ostacolo e prossima prova:
```

Non inserire nei resoconti pubblici identificativi del dispositivo, calibrazioni, dump, percorsi personali o segreti. Un test non eseguito resta tale.
