# Roadmap · ROCO K706 NEXT

[Panoramica](README.md) · [Logbook](LOGBOOK.md) · [Attività e dipendenze](Documentation/TASK_MATRIX.csv) · [Requisiti](Documentation/REQUIREMENTS_MATRIX.csv) · [Evidenze](Documentation/EVIDENCE_REGISTER.csv)

**Traguardo di prodotto:** Android moderno sulla scheda originale UMS512, con Linux successivo alla serie 4.x, funzioni essenziali dell’autoradio e microcontrollore originale. Il banco virtuale riduce i rischi; non sostituisce la convalida della scheda. Il candidato iniziale è Android 16 con Linux 6.12 mantenuto, non la vecchia revisione del kernel usata per la prova ripetibile.

## Prossimo ciclo di lavoro

La linea **S** ha la priorità: separa i difetti dell’emulazione da quelli dovuti all’aggiornamento di Android e del kernel. Le linee A, B e C proseguono in parallelo dove non dipendono da S. Nessuna richiede di collegare la K706. Non è necessario acquistare una Raspberry Pi per proseguire.

### S · Baseline STOCK con il firmware originale — W-25…W-30

Configurazioni mantenute: **STOCK** (Android 10 + Linux 4.14.133 originali), **ANDROID_UPGRADE** (Android 16 + 4.14), **KERNEL_UPGRADE** (Android 10 + 6.12) e **NEXT** (Android 16 + 6.12), con overlay separati.

1. **W-26 · QEMU personalizzato:** toolchain MSYS2 portabile in `Local/`, sorgente QEMU fissato, serie di patch versionata e binario separato da quello standard. Valutare una macchina dedicata `k706` invece di modifiche non documentate alla macchina `virt`.
2. **W-27 · Storage originale:** modello del controller UNISOC SDHC r11p1 a `0x71400000` con eMMC virtuale costruita sulla geometria GPT originale e copie di lavoro delle partizioni. Gate STOCK S3 (rilevamento), S4 (`metadata` e `super`), S5 (montaggio delle partizioni logiche).
3. **W-28 · UART SPRD:** console originale su `ttyS1` e canale MCU su `ttyS0` collegato al firmware QF05 in Unicorn, senza risposte sintetiche.
4. **W-29 · Quattro configurazioni:** selettore nel pannello, overlay indipendenti e classificazione differenziale dei guasti.
5. **W-30 · Kernel 4.14 ricostruito:** solo come ripiego dichiarato, se il binario originale non può proseguire.
6. **W-32 · Sottosistema display:** DPU, DSI, D-PHY, pannello e IOMMU del display agli indirizzi originali, perché il driver DRM originale crei `/dev/dri/card0` e l’HWC UNISOC si inizializzi.
7. **W-33 · EGL/GLES senza GPU:** la Mali-G52 non ha un modello di emulazione; un renderer software è una modifica di Strategia C, selezionabile e con lo stack originale come controllo negativo. Profili `STOCK_MALI` (originale) e `STOCK_SWIFTSHADER` (SwiftShader 4.1.0.5 a 64 bit in una copia usa e getta della vendor, ogni modifica elencata e verificata), vedi [profili grafici](Documentation/GRAPHICS_PROFILES.md).
8. **W-34 · Consegna del display dal bootloader:** il DPU esce dal reset già in esecuzione, come lo lascia U-Boot originale; il nodo DPU originale resta invariato (`--display dpu`), `--display dpu-reset` resta il controllo che riproduce lo stallo del vsync.
9. **W-35 · SwiftShader a 32 bit:** compilazione da sorgente (AOSP android10) solo se i client GL a 32 bit servono per S9–S12; richiede un host Linux.
10. **W-36 · Percorso audio minimo:** `media.audio_policy` pubblicato senza il codec fisico, così che il bootanimation originale non cada nel suo percorso di errore audio (oggi aggirato con la fixture diagnostica `ext4-silent`).
11. **W-37 · Client target AFBC (opzione A autorizzata, attuata in A10_EMU):** adattamento `gralloc-linear` (capacità GPU 0x188d nelle due copie del gralloc originale) in uno strato separato, non STOCK; l'animazione di avvio originale arriva a schermo (HWC RGBA8888 senza fbc). Dettagli in [A10_EMU](Documentation/A10_EMU.md).
12. **W-38 · Primo avvio completo senza display:** `sys.boot_completed`, servizi QF e `ttyS0` con il firmware QF05 originale, in corse lunghe con istantanee periodiche.
13. **W-39 · Stallo dell'init originale (opzioni B e C autorizzate, attuate in A10_EMU):** sei servizi senza hardware modellato marcati `disabled` e `oneshot` (B); buffer di invio dei socket di init portato a 8 MiB prima di `/init` (C, `init-sockbuf`: 10.923 messaggi accodabili invece di 299). Nella sesta corsa init ha risposto in nove ondate di riavvio; restano da ripetere la raffica di proprietà e il `class_restart` forzato. Il difetto dell'init originale non si considera risolto.
14. **W-40 · Erase dell'eMMC (fatto):** patch QEMU 0004, trim/erase/discard senza scrivere i blocchi; suite qtest estesa.
15. **W-41 · `oneshot` nei sei servizi (A10_EMU):** `oneshot` verificato in una corsa dedicata: dopo un `class_restart` forzato (70 servizi riavviati) ognuno dei sei parte al più una volta e refnotify, uscito, non viene riavviato; ma l'ondata di riavvii porta l'init originale nello stallo di KI 53 in meno di un minuto, indipendentemente dai sei servizi (`E-A10-W41`). Stato PARZIALE: il problema residuo è KI 53 (proposta: opzione C di W-39).
16. **W-42 · GPIO di alimentazione del `k706` (fatto):** pin del PL061 tirati in basso come su `virt`; le richieste PSCI di spegnimento e riavvio arrivano a QEMU.
17. **W-43 · Watchdog di Android contro la velocità di TCG (autorizzato, attuato in A10_EMU):** adattamento `watchdog-scale`, due MOVZ nel codice AOT di `services.odex`, moltiplicatore configurabile, Watchdog mai disattivato. A 5× (327 s) system_server viene ancora ucciso mentre avanza nella concessione dei permessi del primo avvio; settima corsa a 20×.
18. **W-44 · Throughput dell'eMMC (fatto):** patch QEMU 0005, una richiesta per trasferimento multiblocco (richieste medie da 45 KB invece di 0,5 KB); con 4 vCPU l'avvio resta legato alla CPU.
19. **W-45 · Relè MCU e sospensione dell'host (fatto):** `--keep-awake` e fette del firmware limitate dal tempo CPU del thread; uno stallo dell'host non altera byte, istruzioni né stato del firmware.
20. **W-46 · Demo interattiva sul PC dell'utente:** infrastruttura verificata (finestra SDL 1280×720, tocco tramite UART del banco e uinput, stato ripristinabile, `Scripts/k706-demo.ps1`, [guida](Documentation/DEMO.md)); manca lo stato salvato al launcher QF, che richiede S8.
21. **W-47 · Limiti di tempo residui di A10_EMU (opzioni A e B autorizzate e attuate il 20 dicembre):** con il Watchdog a 20× system_server crasha sul timeout fisso di 30 s della richiesta al PermissionController (KI 63); il servizio vendor originale `system_rescue` riavvia dopo ~2 h di bootanimation sul banco (KI 61); la bootanimation resa in software usa il 43 % delle vCPU. Opzioni: scalare anche quel timeout in A10_EMU, bootanimation spenta, host più veloce, oppure S9–S12 sul banco Android 16.
22. **W-48 · Riavvio tramite PMIC:** il kernel originale riavvia attraverso SC2730/ADI, non modellato (KI 62); solo se una corsa ne avrà bisogno.
23. **W-49 · Banco accelerato su ARM64 (preparato):** macchina `k706,el3=off`, `stock.py --accel hvf|kvm`, compilazione per macOS/Linux, pacchetto portabile degli stati, [guida](Documentation/MACOS_ARM64.md). Apple Silicon non esegue i servizi a 32 bit del firmware originale (KI 64): fedeltà completa solo con TCG o con KVM su core ARM64 con AArch32.
24. **W-50 · Benchmark riproducibile tra host:** `Emulation/bench.py`; prima misura su Windows dopo la corsa 8.

**Criterio di uscita:** ogni checkpoint da S0 a S13 della [milestone STOCK](Documentation/MILESTONES.md) è dimostrato da una ricevuta. Il first-stage init da solo **non** completa la baseline.

**Stato al 20 dicembre (3o):** autorizzati e attuati `permctrl-timeout` e `bootanim-off`; nella corsa 8 la prima istanza di system_server supera la fase dei permessi e avvia le prime app, poi `hwservicemanager` muore per SIGPIPE e il suo `class_restart main` riavvia il framework; init resta reattivo. La corsa prosegue. Preparato il banco per macOS/Linux ARM64 e il benchmark.

**Stato al 19 dicembre (3n):** autorizzati e attuati in A10_EMU W-43 (`watchdog-scale`), W-39 C (`init-sockbuf`) e, per la demo, `touch-bridge`; W-45 corretto e verificato. Sesta corsa: init stabile in nove ondate di riavvio, ma il Watchdog a 5× uccide ancora system_server e il servizio originale `system_rescue` riavvia dopo ~2 h. Settima corsa (Watchdog 20×): il Watchdog non interviene più, ma system_server crasha sul timeout fisso di 30 s del PermissionController; S8 non è raggiungibile senza una nuova decisione (W-47). Baseline STOCK invariata.

**Stato al 19 dicembre (3m):** A10_EMU (non STOCK) con le correzioni dell'emulatore W-40 (erase eMMC), W-42 (GPIO di alimentazione) e W-44 (lettura multiblocco): con 4 vCPU system_server arriva all'ultima fase di avvio, ma il Watchdog di Android (60 s fissi) lo uccide perché sotto TCG quella fase è legata alla CPU; le ondate di riavvio possono far scattare lo stallo latente dell'init originale anche senza i sei servizi. S8 non raggiunto; S9–S12 dipendono da S8. Serve una decisione su W-43. Baseline STOCK invariata (0 differenze).

**Stato al 18 dicembre (3l):** configurazione A10_EMU (Android 10 originale con adattamenti autorizzati, **non STOCK**, baseline STOCK verificata invariata): primi fotogrammi presentati dalla catena grafica originale (animazione di avvio). S8 non ancora raggiunto: il trim di `/data` diventa 48,5 GB di scritture nel modello eMMC di QEMU (W-40) e un riavvio di `hwservicemanager` rianima i servizi disattivati (W-41). Prossimo passo: correzione del modello eMMC, poi nuova corsa verso S8–S11. Istruzioni nel [passaggio di consegne](CHATGPT_HANDOFF.md).

**Stato al 18 dicembre (3k):** W-33: strato STOCK_SWIFTSHADER verificato, test isolati 7/0/1, controllo negativo Mali 3/1/4; schermo nero per il client target AFBC (decisione W-37). W-38: primo avvio con scansione completa e avvii a caldo da stati salvati fino a `pms_ready` e InputManagerService; il blocco di S8 è uno stallo nell'init originale (servizio proprietà), reso raggiungibile dai cicli di riavvio dei servizi senza hardware modellato (decisione W-39). `ttyS0` non ancora aperto. Istruzioni nel [passaggio di consegne](CHATGPT_HANDOFF.md).

### A · Portare Android 16 sul banco — W-09, W-23, W-10

1. Acquisire, previa autorizzazione, una coppia ufficiale di artefatti Cuttlefish ARM64 e strumenti host con lo stesso ID di build. Registrare origine, hash, architettura host, API, dimensione di pagina e compatibilità KMI.
2. Confrontare kernel, moduli, ramdisk e HAL della coppia. Conservare il guest diagnostico funzionante come controllo; non sostituire il suo kernel senza un test separato.
3. Verificare blocchi, rete isolata, grafica, touch, audio, Binder, SELinux e canale seriale dedicato. Una GSI da sola non basta.

**Criterio di uscita:** Android init e framework operativi, API 36 e versione kernel rilevate nel guest, avvio completato, interazione con lo schermo e riavvio controllato del servizio. Conservare timeline e log. In assenza di artefatti adeguati, valutare un builder Linux autorizzato; non usare il PC corrente per una sincronizzazione AOSP completa.

### B · Avanzare il BSP K706 — W-07, W-21, W-24, W-14, W-17

1. Verificare i file C, le dipendenze Kleaf, le licenze, i simboli e i firmware richiesti da ogni modulo Aidata. Un nome in una definizione di build non prova l’esistenza del driver.
2. Compilare il DTB in un albero ACK fissato, controllare la configurazione risultante e gli schemi. Riconciliare memoria riservata, clock, reset, SC2730, alimentazioni, alias UART, eMMC e IOMMU.
3. Integrare per gradi DPU/DSI, pannello, GPU, audio VBC/AGDSP, connettività e video. Conservare la distinzione tra il pannello nativo 720 × 1280 e l’interfaccia logica 1280 × 720.

**Criterio di uscita:** build offline ripetibile per la scheda, elenco motivato dei driver mancanti, verifica dei collegamenti e dei formati. La patch attuale lascia disabilitati dispositivi non qualificati. Non è un DTB di installazione.

### C · Consolidare la comunicazione MCU — W-22, W-12, W-13, W-15

1. Separare heartbeat, ritrasmissioni e traffico periodico. Ripetere le prove con ACK ritardati o mancanti e con riavvio inatteso del peer.
2. Verificare gli indirizzi sul bus e introdurre periferiche virtuali che distinguano operazioni valide, NACK e timeout. Non attribuire una variazione di volume acustica alla sola risposta UART.
3. Dopo l’avvio Android, collegare il servizio nel guest al firmware emulato, usando le stesse prove ora eseguite separatamente con Linux e JVM. Integrare schermo, log e tempi di esecuzione nel pannello.

**Criterio di uscita:** scambio bidirezionale dal servizio Android al firmware originale con recupero dagli errori, test ripetibili e stato osservabile di DSP e sintonizzatore.

## Stato delle milestone

| ID | Stato | Evidenza disponibile o condizione mancante |
|---|---|---|
| MS · Baseline STOCK | Parziale | S0–S6 verificati; S7 parziale; S8 e S11 parziali solo nel profilo dichiarato STOCK_SWIFTSHADER (SurfaceFlinger con SwiftShader, system_server avviato, nessun fotogramma ancora presentato); STOCK_MALI bloccato dalla GPU; S9–S13 aperti |
| M0 · Inventario | **Verificato** | 47 immagini controllate e 10.710 file iniziali invariati |
| M1 · Contratto hardware | Parziale | Estrazione eseguita; restano dipendenze dei servizi, permessi e compatibilità ABI |
| M2 · Linux virtuale | **Verificato** | Avvio ARM64, Binder e UART dedicata; I/O completo per Android ancora aperto |
| M3 · Android 16 | **Bloccato** | Manca una coppia di artefatti compatibili o un ambiente di build adeguato |
| M4 · MCU binaria | **Verificato nel profilo di prova** | Avvio, IRQ e UART del programma originale. Modello elettrico, heartbeat e silicio esatto restano aperti |
| M5 · Integrazione | Parziale | Guest Linux e JVM verificati separatamente; manca il servizio Android in ART |
| M6 · Raspberry Pi 4 | Non provato | Profilo KVM preparato. Verificare sul dispositivo ausiliario se disponibile |
| M7 · Kernel e BSP di prodotto | Parziale | Verifica ARM64 e patch preliminare, non una build completa della K706 |
| M8 · Immagini di prodotto | **Bloccato** | Richiede BSP, HAL e funzioni automotive convalidate |
| M9 · Revisione del rilascio | **Bloccato** | Percorso di installazione legittimo e ripristino affidabile non dimostrati |

## Cosa impedisce un rilascio

- **Recuperabilità:** preservare boot chain, firmware e dati specifici dell’unità. L’anomalia modem preesistente è documentata, non corretta. Userdata e RPMB non fanno parte del backup.
- **Funzioni essenziali:** la retromarcia deve produrre un fotogramma valido e segnalare la perdita di segnale. Audio, mute, accensione, sospensione e controllo termico richiedono verifiche distinte.
- **Compatibilità:** un risultato QEMU, JVM o Pi non certifica un driver UNISOC. Una compilazione non certifica l’hardware.
- **Autorizzazione:** neppure il superamento di M9 autorizza interventi fisici. Qualsiasi attività sulla radio richiede una decisione separata.

Le dipendenze puntuali sono nella [matrice delle attività](Documentation/TASK_MATRIX.csv). Le prove e gli esiti vanno nel [logbook](LOGBOOK.md); non si assegnano percentuali di completamento basate sulle sole attività documentate.
