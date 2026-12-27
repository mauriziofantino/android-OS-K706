# ROCO K706 NEXT — diario di viaggio e consegne per le AI

**Regola del progetto: aggiornare questo diario a ogni passo**, compresi tentativi falliti, decisioni, riprese, prove negative e pubblicazioni. Prima di lavorare leggere il punto di ripresa e le ultime voci. Prima di lasciare il lavoro registrare l'esito e indicare da dove ripartire. Non aspettare la fine della sessione o un commit.

## Punto di ripresa · 27 dicembre 2026

| Domanda | Risposta verificabile |
|---|---|
| Dove lavoriamo? | [Repository K706](https://github.com/mauriziofantino/android-OS-K706), ramo `experimental/pi4-kvm-gicv2`, separato da `main`. Ultimo checkpoint del codice al momento di DOC02: `184ede8`. Ricontrollare prima di intervenire. |
| Cosa funziona? | RoCo e carOS avviabili sul banco Pi preparato. V3 supera RC100M, 16 registri aggiuntivi, tre inizializzazioni I2C4 e 12 operazioni GPIO su 1 e 4 vCPU. |
| Dove si ferma? | V3 sceglie la modalità di avvio, accende il VCOM (PWM1) e inizia ad avviare il pannello. Arresto sul GPIO 50 senza sorgente: FAR `0x32070180`, ELR `0x9f035538`. Boot originale incompleto. |
| Limite importante | V3 usa 127 registri in finestre che accettano tutto senza controllo (100 prima del display). Non sono comportamento verificato. Elenco nell'audit, sezione B02.12. |
| Cosa fare ora? | **B02.13**: sostituire le finestre permissive PMU APB e AP AHB con modelli controllati. Poi **B02.14**: linee di alimentazione del pannello e DSI. |
| Stato documentazione | DOC02 pubblicato in `6ce1607`, DOC03 in `2804b6c`, DOC04 in `ea38fb8`. B01–B02.12 pubblicati: modello in `7f94942`, test in `cda700a`, diario e audit nel commit successivo. Verificare Git prima di riprendere. |
| Cosa non toccare? | Radio fisica, immagini base, chiavi, dati originali e sessioni altrui. Installazione e ripristino **bloccati**. Lo schermo nero con `--fast` **non è risolto**. |

### Dove cercare le prove

- [Audit del boot e tabella dei 18 registri](Documentation/BOOT_CHAIN_AUDIT.md): indirizzi, confronti, hash e istruzioni per build successive. [Banco Pi](Emulation/QEMU/pi4/README.md): requisiti e launcher.
- [Diario storico](LOGBOOK.md), [passaggio di consegne precedente](CHATGPT_HANDOFF.md), [cronologia](CHANGELOG.md), [roadmap](ROADMAP.md). Sono documenti datati: distinguere sempre profilo, revisione e data. Questo diario li collega, non li sostituisce.
- [Matrice di fedeltà](Documentation/EMULATION_FIDELITY_MATRIX.md), [risultati](Documentation/TEST_RESULTS.md), [registro delle evidenze](Documentation/EVIDENCE_REGISTER.csv), [attività](Documentation/TASK_MATRIX.csv), [requisiti](Documentation/REQUIREMENTS_MATRIX.csv), [rischi](Documentation/RISK_REGISTER.md).
- [Configurazione Pi/KVM](Documentation/PI4_KVM_GICV2.md), [profilo A10_EMU](Documentation/A10_EMU.md), [piano Android 16](Documentation/ANDROID16_BENCH.md), [MCU](Documentation/MCU_EMULATION_STATUS.md), [protocollo](Documentation/MCU_PROTOCOL_SPECIFICATION.md), [driver](Documentation/DRIVER_COMPATIBILITY_MATRIX.csv) e [HAL](Documentation/HAL_COMPATIBILITY_MATRIX.csv).

## Obiettivo e confini delle prove

L'obiettivo di prodotto è Android moderno sulla K706 UMS512/UIS7862S, con un kernel Linux successivo alla serie 4.x, MCU originale e funzioni essenziali dell'autoradio. La Pi serve a scoprire errori prima di intervenire sul prodotto. Non è il prodotto. Un test passa solo per il profilo e il comportamento effettivamente osservati.

| Percorso | Cosa esegue | Cosa non dimostra |
|---|---|---|
| Android operativo | Pi 4 ARM64, KVM/GICv2, quattro CPU, EL3 disattivato. RoCoUART2 usa il kernel V3; C140g2 usa un kernel adattato. Caricamento diretto di kernel, DTB e ramdisk; dischi QCOW2 separati. | Non attraversa BootROM, SPL, U-Boot, selezione overlay o verifiche di avvio della radio. Non è la topologia fisica a otto core con GICv3. |
| Ricostruzione V3 | QEMU K706, TCG, senza rete né dischi. Esecuzione di porzioni originali SPL e del codice U-Boot 2015.07 SHARKL5PRO. Dati di ingresso e periferiche sintetiche dichiarati. | Non misura addestramento DDR, tempi elettrici, consumi, identità effettiva del silicio o sicurezza del boot. Non basta superare un accesso MMIO per validare un dispositivo. |
| STOCK e A10_EMU storici | Prove distinte con kernel originale 4.14.133, sottoprofili grafici e adattamenti dichiarati. | Non trasferire un PASS tra STOCK, SwiftShader, A10_EMU, RoCo, carOS o NEXT. |
| NEXT / Android 16 | Piano AOSP 16 / API 36 e Linux 6.12, con alternativa di studio sul 4.14.133. | Un nome commerciale, una UI o il nome di una VM non verificano versione, ABI, compatibilità BSP né un avvio NEXT. |

## Diario storico ricostruito

Le date qui sotto sono quelle dei checkpoint e delle prove documentate, non nuove esecuzioni. Per i dettagli usare gli hash Git e i riferimenti sopra. PASS indica un controllo superato; PARZIALE delimita il risultato; BLOCCATO identifica la condizione che impedisce il passo successivo.

### 14–24 dicembre 2026 · Dall'inventario al ramo Pi

| Data / riferimenti | Lavoro, risultato e decisione |
|---|---|
| 14–15 · `d3613e3`, `acd1997`, `6f15c49`, `929fe1a` | Inventario offline, controllo iniziale di 47 immagini, contratti hardware, banco ARM64/Binder, test senza firmware. Applicazione QF05 originale con IRQ/UART e collegamenti Linux/JVM separati. Identità del microcontrollore e circuito elettrico restano ipotesi. |
| 15–16 · `92c0529`, `78117b6`, `b5de7e5`, `7ec8924` | Kernel originale fino a first-stage init; macchina `k706`, UART, SDHC/eMMC, GPT e partizioni logiche. STOCK S0–S6, Zygote e poi SurfaceFlinger osservati; strumenti di analisi post-mortem. Non equivale a un'interfaccia utilizzabile. |
| 17–18 · `c294e7c`, `d831a30`, `5c84cad`, `e87b9ac`, `726f557`, `8e40a9b` | Dominio camera, logcat, DPU/DSI, DRM/HWC, controlli negativi, gralloc e AFBC. Mali originale non riprodotta. SwiftShader isolato dal profilo stock. |
| 18–20 · `c3031e8`, `74d6247`, `300c7c3`, `0c299f0`, `5c19cd5`, `b847a20`, `713de77`, `740b477`, `cb183d0` | Analisi di avvii a freddo e a caldo, scansione pacchetti, blocco del servizio proprietà, livello A10_EMU separato, eMMC e GPIO. Corretto il precedente giudizio sulle prestazioni: nessun guadagno misurabile con quattro vCPU. Registrati riavvio di soccorso e timeout PermissionController. |
| 20–21 · `e5d460f`, `74b949d`, `b4402db`, `9f95007`, `69d77f3` | Preparazione ARM64, EL3 opzionale, frequenza DPU configurabile, passaggi di consegne e piano GPU/Android 16. Ramo separato GICv2 per la Pi 4. Una prova in coda non è un esito. |
| 24 · `97fe886` | Test QMP senza dischi e senza firmware. Il controllo Windows ha rifiutato TCG come previsto; SSH scaduto allora, nessuna conferma Pi in quella sessione. I test Pi successivi riguardano profili specifici. |

### 26 dicembre · Banco, firmware e affidabilità

- `362ad8f`, `d3b5a59`, `d974f11`: banco Pi, avvio e arresto RoCo/carOS, MCU e periferiche. Storage di lavoro separato dalle basi. L'avvio diretto lascia molti nodi DT disabilitati. La variante Pi della scheda non va sovrascritta con il sorgente generico.
- Grafica: test GLES Linux con pixel verificati su VirGL/V3D; applicazioni Android ancora prevalentemente SwiftShader. USB OHCI/HID e barra ID9: recupero assistito possibile, affidabilità a freddo non dimostrata. UART2 isolata: trasferiti tutti i 256 valori di un byte; osservato H5 SYNC a 115200 baud, non pairing Bluetooth.
- carOS collegata alla MCU V08 su UART0; RoCo, nel profilo osservato, registra il traffico. Distinguere il banco storico QF05 dai test del relay V08. Volume, mute, EQ, tuner, ACC, retromarcia e tasti sono modelli o funzioni parziali, non prove di audio, RF o video reali.
- Audit V3: 19 immagini corrispondono ai riferimenti registrati. Questo insieme non coincide con l'inventario iniziale. Controllati layout, DTB/DTBO e sei confronti di hash dei payload; non provano accettazione, firme o recuperabilità. Mancano userdata e RPMB nel backup. Anomalia modem preesistente non risolta.
- **STOP recovery:** carOS OTA `QF001.20261224.072939` dichiara la tabella a 25.974.784 byte, ma il riscontro è a 25.937.920 byte. Scarto di 36.864 byte, distinto dal boot normale. Non correggere né installare il pacchetto: ottenere una versione autorizzata corretta e ripetere le verifiche.
- Manutenzione host: compattazione WSL della distribuzione AOSP con riduzione osservata di 19 GiB. Non è un test di compilazione né un avvio K706.

### 26–27 dicembre · Sequenza di boot V3

| Tappa / build | Evidenza sul banco e limite |
|---|---|
| AON APB, TS0, AP APB | 100 bit di clock, SET/CLEAR e reset; controllo negativo TS0 spento a `0x32610000`. UART1 mostra il banner originale. Non sono ricostruiti tutti i clock fisici. |
| I2C0 e SPL | Polling, FIFO, ACK/NACK, START ripetuto e EEPROM volatile solo in QTest. SPL parziale produce il descrittore DDR, U-Boot registra `0x17ffff000` con rank sintetici. Controllo vuoto a `0x7f8edfe0`. Indicazione di 1 GiB sulla console ancora da riconciliare. |
| `tmr2` · `2a86f5e` | Timer AON R4P0 a 26 MHz virtuali, one-shot a 32 bit. Verificati confini e reset. Due timeout PMIC aprono l'indagine ADI. |
| `efuse` · `fefb47b` | SC2730: 32 parole sintetiche di 16 bit, sola lettura. STANDBY e DONE separati. Due letture riuscite anziché due avvisi alla riga 160. Senza standby nessuna selezione; senza completamento due selezioni ma nessun dato. Nessun OTP fisico. |
| `chipid` e `pinlab` | ID0, ID1 e VER_ID in sola lettura con due combinazioni di prova; non identificano la revisione reale. Verificate 342 scritture pinctrl per indirizzo, valore e ordine. Nessuna simulazione elettrica. |
| `wrprot` | Acknowledgement digitale SC2730 a `0x32121bd0`, scrittura POWER_PD_SW e ripristino della protezione. Controllo disattivato: attesa riprodotta. Non è una misura delle tensioni. |
| `aonfreq` | `0x327d0400` IDLE_EN e `0x327d0080` selettore LP. MASTER_BUSY sintetico conservato. Nessun effetto fisico sulla frequenza. |
| `clusterlpc`, `debuglpc` | ATB, APB, GIC, SCU, DEBUG_PWR, GIC_COL, GIC600_GIC e DDR_AB: otto registri indipendenti. Corretta incompatibilità iniziale di compilazione VMState; migrazione a caldo non provata. |
| `topmtx` | A `0x327d0300` impostati i nove enable, preservato LP_NUM nei bit 24:9. Primo accesso successivo a `0x327d0388`. |
| `aonmtx` · `184ede8` | M0–M6, MAIN, S0–S9: 18 coppie lettura/scrittura in ordine con una e quattro CPU. LP_EB impostato, LP_NUM preservato. Corretto il test che resettava prima di controllare l'isolamento. Primo arresto successivo: AUTO_GATE_CTRL0. |

### 27 dicembre · Display e pubblicazione

- X11: il server Windows era attivo, ma mancava DISPLAY prima di SSH. Test remoto `xdpyinfo` riuscito. Non impostare manualmente DISPLAY sul lato Pi.
- Segnalati schermo nero o lentezza con `--fast`. Tre immagini sintetiche identiche fra i due motori; pixel VNC verificati anche alla riconnessione. Non riprodotto il problema reale Android/X11/HDMI. Evento USB `HC died` osservato con entrambi i motori: nessun nesso causale dimostrato.
- `01722f6`: controllo del motore alla riconnessione e `--safe-view` in finestra. Il launcher installato sulla Pi conserva il recupero automatico input carOS precedente; nel repository è esplicito. Non considerare una riparazione assistita come avvio pulito.
- `184ede8`: pubblicati modello e prove fino alla matrice AON. Successivamente aggiunta in locale la tabella delle 18 porte nell'audit. Nessun nuovo risultato di boot dedotto dalla sola documentazione.

## Piano operativo e criteri di completamento

Gli ID qui sotto sono locali a questo diario; non rinumerare le attività storiche W, M o S. Le attività indipendenti possono procedere in parallelo su copie separate. Un solo operatore alla volta usa la Pi.

| ID / priorità | Lavoro da fare | Quando si può dichiarare concluso |
|---|---|---|
| **B01 · PASS sul banco** | `AUTO_GATE_CTRL0`: confrontare header SharkL5Pro, istruzioni V3 e traccia. Definire solo accessi e campi giustificati. | Controllo spento riproduce lo stesso FAR/ELR. Con modello attivo: transazioni e letture verificate, reset e casi negativi superati, primo nuovo arresto o timeout documentato su una e quattro CPU. |
| **B02.1 · PASS sul banco** | `AUTO_GATE_CTRL1`: automatico DVFS abilitato, forzatura disattivata, bit 4 e 5 conservati. | Controlli negativo e positivi verificati. Vedi audit B02. |
| **B02.2 · PASS sul banco** | `AUTO_GATE_CTRL3`: V3 imposta i 14 bit documentati su 1 e 4 vCPU. | Controllo negativo e tre prove attive verificati. Vedi audit B02.2. |
| **B02.3 · PASS sul banco** | `RC100M_CFG`: attivato il controllo automatico, conservati i parametri RTC e DIV. | Controllo negativo e tre prove attive. Nessuna richiesta di calibrazione nella sequenza osservata. |
| **B02.4–7 · PASS sul banco** | 14 parole DVFS, OVERHEAT_CTRL e CGM_EMMC_2X_CFG. | Verificate 22 transazioni; nessuna frequenza o tensione fisica simulata. |
| **B02.8 · PASS sul banco** | Tre inizializzazioni I2C4. | Bus indipendenti, test di NACK con EEPROM solo su I2C0. |
| **B02.9 · PASS sul banco** | QTest su 17 banchi GPIO. V3 configura i banchi 7 e 5. | Nessun ingresso fisico simulato. |
| **B02.10 · PASS sul banco** | Base nulla causata dalla eMMC assente sul banco. Corretto l'indirizzo SDMA v4 del modello (patch 0007). | Tre casi (assente, vuota, GPT) su 1 e 4 vCPU; QTest DMA superato, binario precedente fallito come atteso. |
| **B02.11 · PASS sul banco** | Tasti GPIO 125, 124, 88 come ingressi dichiarati. | Modalità 2, 3 e 17 verificate su 1 e 4 vCPU; ingressi non dichiarati ancora in errore. Comandi fisici non identificati. |
| **B02.12 · PASS sul banco** | Clock e controller PWM. V3 imposta il VCOM del pannello su PWM1 a 170/255; la retroilluminazione è PWM2. | QTest sui 4 canali; 12 prove V3 su 1 e 4 vCPU, modalità 2, 3 e 17, modello acceso e spento. |
| **B02.13 · prossima prova** | Finestre permissive: 66 registri PMU APB, 36 AP AHB, 1 MM AHB. | Nel profilo V3 ogni registro ha campi giustificati da una fonte oppure si ferma con errore; profili Android invariati. |
| **B02.14 · dopo** | Linee GPIO 46, 28, 86, 51, 50 del pannello e 24 registri DSI/D-PHY. | Livelli esterni dichiarati, versione DSI e aggancio PLL giustificati da fonti, nessun bit di pronto forzato. |
| B03 · storage · iniziato in B02.10 | Inizializzazione, lettura GPT e una scrittura provate su supporto sintetico. Restano GPT originale su overlay, limiti ed errori. | Enumerazione e letture ripetibili, tabella partizioni e limiti verificati, errori gestiti, nessuna scrittura sulle basi. Non usare SDHC già provato sotto Linux come prova U-Boot. |
| B04 · convergenza | Riconciliare indicazione DDR, fixup e DT/overlay; verificare passaggio al kernel tramite percorso originale autorizzato. Documentare BootROM, SPL completo, firmware intermedi e funzioni non rappresentate. | Traccia continua fino alla prima console kernel con origine delle immagini e differenze esplicite. Mantenere le verifiche originali. Non dichiarare boot nativo partendo dal caricamento diretto. |
| D01 · in parallelo | Riprodurre il nero `--fast` con stesso stato iniziale, stesso carico e identica uscita. Confrontare frame QEMU, VNC, X11 e HDMI separatamente. | Identificato il primo punto in cui il fotogramma diventa nero, oppure esito documentato come non riprodotto. Confrontare tempi a parità di percorso e ripetere dopo l'eventuale correzione. |
| D02 · stabilità | Indagare `HC died`, HID/touch, barra ID9, avvio, riconnessione e spegnimento. Distinguere prove pulite e assistite. | Serie concordata di avvii a freddo e a caldo con input e barra funzionanti, nessun recupero manuale, arresto confermato. Registrare anche il primo fallimento. |
| D03 · grafica | Identificare il renderer realmente usato dalle app Android, verificare composizione, accelerazione e latenza. | Output e tempi misurati sul guest Android, non solo test GLES Linux. Confronto con la modalità standard riproducibile. |
| V01 · MCU | Verificare servizio Android in ART ↔ UART0 ↔ firmware emulato, heartbeat, timeout e recupero. Distinguere i profili MCU. | Comandi e risposte bidirezionali riproducibili, compresa perdita e ripresa del collegamento; stato osservabile. |
| V02 · audio e radio | PCM, mute, instradamento, DSP, equalizzatore, FM/RDS; controller BT, pairing e riconnessione. | Test funzionali end-to-end distinti per percorso. Non forzare moduli vendor incompatibili né equiparare una risposta seriale all'audio. |
| V03 · veicolo | ACC, sospensione, wake, tasti, CAN, telecamera, perdita segnale, termica e alimentazione. | Sequenze, tempi, errori e stato sicuro documentati. Un comando di retromarcia non equivale a un fotogramma valido. |
| N01 · piattaforma | Rivedere il piano AOSP 16/Cuttlefish ARM64, host KVM, spazio, ABI 32/64 bit, QF_CarSettings e servizi Bluetooth. | Decisione motivata su multilib, artefatti compatibili e primo boot ripetibile in profilo dedicato. Download esterni o costi richiedono autorizzazione. |
| N02 · prodotto | Linux moderno, BSP, DT, HAL, servizi privilegiati, permessi e driver. Confronto con hardware originale e topologia CPU/GIC. | Build riproducibile, matrice compatibilità aggiornata, verifiche separate dei requisiti essenziali e delle differenze residue. |
| I01 · infrastruttura | Verificare spazio Pi prima di nuove build. Ultima misura storica: circa 4,5 GB disponibili. Preparare supporto esterno e ricetta di provisioning; allineare documentazione e varianti Pi. | Banco ricostruibile su copia pulita con dipendenze e versioni dichiarate. Nessuna eliminazione automatica di immagini o prove. |
| R01 · bloccante | Ottenere recovery corretta, prove di compatibilità e ripristino, inventario delle lacune del backup. | Revisione indipendente delle evidenze e dei rischi. Nessuna installazione automatica: serve comunque autorizzazione separata del proprietario. |

## Procedura di ripresa per il prossimo operatore

1. Verificare ramo, worktree e differenze con `git status -sb`, `git log -3 --oneline`, `git diff --stat` e `git diff --cached --stat`. Non sovrascrivere modifiche altrui. Se due AI lavorano contemporaneamente, assegnare ID e ambiti diversi e concordare chi integra il diario.
2. Leggere il registro attività in fondo e la sezione pertinente dell'audit. Su Pi verificare `./start-radio status` e `df -h .` dalla radice del banco predisposto `~/caros-pi4-cm`. Stato storico diverso dallo stato corrente: non interrompere VM attive, non rimuovere PID o lock. Non avviare test concorrenti al launcher.
3. Un clone Git da solo non contiene firmware, dump privati, immagini base, oggetti di build, toolchain né tutte le dipendenze della Pi. Verificare manifest e hash. Se manca un prerequisito, fermarsi e registrarlo. Usare solo dati autorizzati; non scrivere credenziali, identificativi privati, log grezzi o payload OEM nel diario o su Git.
4. Per B02.13 usare `pwmlab` con `--emmc gpt --gpio-inputs 88=1:124=1:125=1 --v3pwm on` (sezioni B02.10–B02.12 dell'audit), atteso FAR `0x32070180`; con `--v3pwm off` FAR `0x3208023c`. **V3 scrive in `sysdumpdb`: mai collegare un'immagine base.** Per il controllo B02.9 usare `gpiolab` (SHA-256 `bad4711bf5236c8ef7834ae9881ef36d6cc7212fb561a1b09b5a40c4ccb85d11`). Nei comandi sotto sostituire `aonmtx` con `gpiolab` e aggiungere `--auto-gate0 on --auto-gate1 on --auto-gate3 on --rc100m on --v3-stage 16 --i2c4 on --v3gpio on` prima della redirezione. Atteso FAR `0x8`. Controllo con `--v3gpio off`: FAR `0x32070384`. Per le varianti precedenti consultare l’audit. Non modificare il firmware, forzare risposte o collegare la radio.
   `probe_uboot.py` controlla i dump con le impronte in `Local/firmware-digests.json` (campi `uboot` e `boot0`), file privato già presente sul banco Pi ed escluso da Git. Se manca o non è valido lo script si ferma: non aggirare il controllo.
5. Prima delle prove firmware, eseguire QTest. Usare un solo banco libero, lock di avvio condiviso e controlli PID. Questi esempi sono per la Pi già predisposta, non per un PC Windows né per la radio. Il secondo comando richiede in ingresso i byte V3 autorizzati, U-Boot seguito da boot0 come descritto nell'audit; non è un download o un'installazione.

```bash
# Pi, dalla radice del banco. Fermarsi se il launcher è occupato.
(
    set -eu
    umask 077
    exec 9>.start-radio.lock
    flock -n 9 || exit 3
    if ls */vm.pid >/dev/null 2>&1; then
        echo 'Bench busy: stop here.'
        exit 4
    fi
    ulimit -c 0
    python3 -B aonmtx/check_aon_gates.py --aon-id on --pin-trace \
        --pwr-prot on --aon-freq pair --cluster-lpc all --debug-lpc group \
        --top-mtx on --aon-matrix all
    # Solo se l'operatore ha predisposto l'ingresso V3 privato.
    if [ -n "${V3_STDIN:-}" ]; then
        python3 -B aonmtx/probe_uboot.py --chipram 2+4 --ts0 on --cpus 4 \
            --efuse synthetic --aon-id test-a --pin-trace --pwr-prot on \
            --aon-freq pair --cluster-lpc all --debug-lpc group --top-mtx on \
            --aon-matrix all --aon-num 0 < "$V3_STDIN"
    fi
)
```

6. Per il secondo caso usare `--cpus 1 --aon-id test-b --aon-num 21845` al posto dei tre valori sopra. Confrontare i risultati con l'audit. Conservare il primo evento di errore, non solo l'ultimo PC. Il controllo storico `aonmtx` deve fermarsi a `0x327D00D0`. In assenza del flusso V3 viene eseguito solo QTest: indicarlo come tale.
7. Per il ramo grafico, controllare il motore prima di riconnettersi. Modalità standard o `./start-radio caros --safe-view` con X11 già operativo. Chiudere la finestra non spegne Android. Non cambiare motore a caldo e non arrestare il lavoro di un altro operatore. VNC locale soltanto. Nessun automatismo di recupero in una prova dichiarata pulita.
8. Dopo ogni passo annotare stato e prove qui. Aggiornare anche l'audit o le matrici pertinenti se il comportamento è cambiato. Verificare differenze e documenti. Committare e pubblicare soltanto quando richiesto; verificare il remoto prima di indicare «pubblicato».

## Patto di aggiornamento tra collaboratori

- **Prima di iniziare:** leggere questo diario, scegliere l'ID del piano e aprire una voce IN CORSO. Se l'attività non esiste aggiungere un ID e un criterio di uscita. Se l'agente non carica automaticamente il diario, chiedergli esplicitamente di leggerlo.
- **A ogni passo significativo:** aggiungere una riga datata per analisi, modifica, compilazione, test, errore, correzione, decisione o consegna. Aggiornare in alto il punto di ripresa quando cambia. Non aspettare il push. Una correzione non cancella il tentativo precedente.
- **Prima di fermarsi:** indicare cosa è rimasto in esecuzione o non verificato, cosa è locale e chi può procedere. In caso di conflitto preservare entrambe le cronologie. Non inventare risultati, hash o approvazioni. Citare l'eventuale commit al passo successivo, senza tentare di includere nel commit il proprio hash.
- **Come interpretare lo stato:** PASS solo per prova eseguita; FAIL per aspettativa non soddisfatta; PARZIALE per copertura incompleta; BLOCCATO per dipendenza mancante; NON PROVATO quando manca un'esecuzione. L'aggiornamento è responsabilità di chi opera; nessun monitor automatico osserva altre sessioni.

### Modello da copiare per ogni passo

```text
AAAA-MM-GG HH:MM UTC | ID attività / progressivo | autore | stato
Scopo e criterio di uscita:
Ambiente, profilo, ramo e revisione di partenza:
Azione o decisione / componenti toccati:
Prova e controllo negativo / risultati attesi e osservati:
Evidenza ripetibile, primo errore, limiti:
Stato Git e banco lasciato al termine:
Prossima azione / responsabile / eventuale autorizzazione:
```

## Registro attività condiviso · aggiungere in fondo

### 2026-12-27 14:44 UTC · DOC01 · ChatGPT · passaggio di consegne

- **01 / Analisi — PASS.** Letti i titoli di 36 commit del ramo fino a `184ede8` (non i singoli diff), diario storico, roadmap, audit e stato locale. La tabella delle 18 porte era già presente nel worktree; non sovrascriverla.
- **02 / Redazione — PASS.** Creato il diario condiviso con cronologia, obiettivi, criteri di completamento e regola permanente di aggiornamento a ogni passo. La revisione riguarda la documentazione, non un nuovo test di boot. Nessun accesso alla Pi né modifica al firmware in questa attività.
- **03 / Verifica e consegna — PASS · 2026-12-27 14:44 UTC.** Verificati i 19 collegamenti interni, i riferimenti ai 36 commit e la rilettura UTF-8. Diario e integrazione dell’audit locali, non pubblicati. Prossimo passo operativo: B01, riprodurre il primo arresto su AUTO_GATE_CTRL0 prima di cambiare il modello.

### 2026-12-27 14:50 UTC · DOC02 · ChatGPT · pubblicazione del diario e dell’audit

- **Controllo — PASS.** Ramo `experimental/pi4-kvm-gicv2` allineato a `184ede8` prima del commit. Confermate 18 righe con doppio PASS nell’audit, per 4 e 1 vCPU.
- **Consegna richiesta dal proprietario.** Questo commit raccoglie il diario condiviso e la tabella AON matrix. Nessuna modifica al codice né nuova prova sulla Pi. Prossimo passo: B01, controllo negativo su `AUTO_GATE_CTRL0`.

### 2026-12-27 14:55 UTC · B01 · ChatGPT · AUTO_GATE_CTRL0

- **2026-12-27 14:55 UTC · 01 / IN CORSO.** Partenza dal ramo sperimentale pulito `6ce1607`. Verificare la lettura V3 a `0x327d00d0` con controllo negativo, modello opzionale e regressioni. Solo Pi TCG senza dischi.
- **2026-12-27 14:56 UTC · 02 / Preflight PASS.** Pi libera; build di controllo `aonmtx` conforme al SHA-256 registrato, 4,4 GB disponibili. Il riferimento SHARKL5PRO assegna tutti i 32 bit del registro.
- **2026-12-27 14:56 UTC · 03 / Controllo negativo PASS.** Riprodotto con 4 vCPU/test-a su `aonmtx` il primo errore a FAR `0x327d00d0`, ELR `0x9f00266c`, dopo le 18 coppie di accessi.
- **2026-12-27 14:56 UTC · 04 / Analisi PASS.** V3 legge a `0x9f00266c` e `0x9f002690`; scrive a `0x9f002684` e `0x9f0026a4`. Seleziona i bit 31, 11 e 2; toglie i force-enable 12 e 1. Modello opzionale della sola configurazione, senza frequenze inventate.
- **2026-12-27 14:56 UTC · 05 / Implementazione.** Variante isolata `autogate0`: parola a 32 bit, valore iniziale di prova configurabile, reset, VMState v9 e tracciamento. Build precedente non sostituita.
- **2026-12-27 14:56 UTC · 06 / Build PASS.** QEMU Pi compilato, SHA-256 `c26848caa2509b744e54d64b0116c00d911f0f9ae892c817f5d7d6a3fc302e05`. Migrazione non provata.
- **2026-12-27 14:57 UTC · 07 / Test predisposti.** Aggiunti controlli su tutti i bit e verifica indipendente delle quattro transazioni attese dal guest, con configurazione disabilitata o inizializzazione sintetica.
- **2026-12-27 14:57 UTC · 08 / QTest PASS.** Sei configurazioni: controllo spento, valori iniziali zero, tutti uno e misto, pin trace, AP APB e I2C0. Verificati i 32 bit, reset, isolamento e rifiuto degli alias non documentati.
- **2026-12-27 14:57 UTC · 09 / Traccia V3 PASS.** 4 vCPU, test-a, off, iniziale `0x00000000`: ...with FAR 0x327d00d0 · ...with ELR 0x9f00266c · AUTO_GATE_CTRL0 events: []
- **2026-12-27 14:57 UTC · 09 / Traccia V3 PASS.** 4 vCPU, test-a, on, iniziale `0x00000000`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read 00000000', 'AUTO_GATE0 write 80000804', 'AUTO_GATE0 read 80000804', 'AUTO_GATE0 write 80000804']
- **2026-12-27 14:58 UTC · 09 / Traccia V3 PASS.** 1 vCPU, test-b, on, iniziale `0x55aa55aa`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read 55aa55aa', 'AUTO_GATE0 write d5aa5dae', 'AUTO_GATE0 read d5aa5dae', 'AUTO_GATE0 write d5aa4dac']
- **2026-12-27 14:58 UTC · 09 / Traccia V3 PASS.** 4 vCPU, test-a, on, iniziale `0xffffffff`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL0 events: ['AUTO_GATE0 read ffffffff', 'AUTO_GATE0 write ffffffff', 'AUTO_GATE0 read ffffffff', 'AUTO_GATE0 write ffffeffd']
- **2026-12-27 14:58 UTC · 10 / Risultati salvati.** Sorgenti e test locali confrontati con la build Pi. Audit aggiornato. B01 PASS per la configurazione digitale, non per i clock fisici.
- **2026-12-27 14:58 UTC · 11 / Consegna.** Controlli Git superati, modifiche non pubblicate. Nessuna VM gestita attiva. Prossimo obiettivo B02: `AUTO_GATE_CTRL1` a `0x327d00d4`.

### 2026-12-27 15:00 UTC · B01 · ChatGPT · revisione audit

- **IN CORSO.** Verifica del verdetto esplicito e delle maschere contro le quattro tracce già acquisite.
- **PASS.** Audit completato con esito B01, maschere e conservazione degli altri 27 bit. Confermate tre prove attive e controllo negativo dai log esistenti. Nessuna nuova esecuzione sulla Pi. B02 invariata; modifica locale.

### 2026-12-27 15:29 UTC · B02 · ChatGPT · AUTO_GATE_CTRL1

- **2026-12-27 15:29 UTC · 01 / IN CORSO.** Base Git `6ce1607` più B01 locale. Riprodurre il primo arresto e verificare il comportamento del registro a `0x327d00d4` senza dischi Android.
- **2026-12-27 15:30 UTC · 02 / Preflight PASS.** Pi libera, 4,3 GB disponibili. Hash della build B01 conforme. Riferimento SHARKL5PRO: campi documentati nei bit 2, 3, 4 e 5.
- **2026-12-27 15:30 UTC · 03 / Controllo negativo PASS.** Riprodotta la lettura non gestita su B01: FAR `0x327d00d4`, ELR `0x9f0026b0`, 4 vCPU/test-a.
- **2026-12-27 15:30 UTC · 04 / Analisi PASS.** V3 legge a `0x9f0026b0`, azzera i bit 2 e 3 e imposta il bit 3 prima della scrittura a `0x9f0026c4`. Modello limitato ai bit documentati 5:2. Nessuna simulazione del clock fisico.
- **2026-12-27 15:30 UTC · 05 / Implementazione.** Variante Pi `autogate1` separata. Accessi diretti a 32 bit, maschera `0x3c`, stato iniziale sintetico, reset, traccia e VMState v10. La compilazione precedente resta disponibile.
- **2026-12-27 15:30 UTC · 06 / Build PASS.** QEMU Pi compilato, SHA-256 `874daca3bd401d8ff6bcb91522b7767c3c49259ba03c8c93b5f8800155b474f0`. Migrazione non provata.
- **2026-12-27 15:31 UTC · 07 / Test predisposti.** QTest copre tutte le combinazioni documentate e gli accessi non supportati; il monitor V3 verifica indirizzo, sequenza e valore senza cambiare lo stato del guest.
- **2026-12-27 15:31 UTC · 08 / QTest PASS.** Sedici combinazioni, 28 bit esclusi, isolamento da CTRL0, reset, alias e controllo disabilitato. Regressioni pin, AP APB e I2C0 superate.
- **2026-12-27 15:31 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, off, iniziale `0x00`: ...with FAR 0x327d00d4 · ...with ELR 0x9f0026b0 · AUTO_GATE_CTRL1 events: []
- **2026-12-27 15:31 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x00`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 00000000', 'AUTO_GATE1 write 00000008']
- **2026-12-27 15:31 UTC · 09 / Prova V3 PASS.** 1 vCPU, test-b, on, iniziale `0x34`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 00000034', 'AUTO_GATE1 write 00000038']
- **2026-12-27 15:31 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x3c`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL1 events: ['AUTO_GATE1 read 0000003c', 'AUTO_GATE1 write 00000038']
- **2026-12-27 15:32 UTC · 10 / Verifica PASS.** Hash dei sorgenti e script locali confrontati con la Pi. Audit aggiornato. PASS per CTRL1 a livello di registro; effetti sul clock fisico e migrazione non verificati.
- **2026-12-27 15:32 UTC · 11 / Consegna.** B02.1 conclusa; modifiche locali non pubblicate. Stato al controllo finale: No managed VM is active. Prossimo passo B02.2: AUTO_GATE_CTRL3.

### 2026-12-27 15:48 UTC · B02.2 · ChatGPT · AUTO_GATE_CTRL3

- **2026-12-27 15:48 UTC · 01 / IN CORSO.** Base `6ce1607` più B01 e B02.1 locali. Riprodurre il primo arresto a `0x327d0118`, identificare i campi e verificare la sequenza V3 su Pi TCG senza dischi.
- **2026-12-27 15:49 UTC · 02 / Preflight PASS.** Banco libero, 4,1 GB disponibili. Hash dei sorgenti e del binario di controllo B02.1 conformi. SHARKL5PRO documenta 14 bit, da CORE0 a PERIPH.
- **2026-12-27 15:49 UTC · 03 / Controllo negativo PASS.** Su `autogate1` 4 vCPU/test-a: FAR `0x327d0118`, ELR `0x9f0026d0` confermati dopo CTRL1.
- **2026-12-27 15:49 UTC · 04 / Analisi PASS.** V3 legge a `0x9f0026d0`, OR con `0x3fff` e scrive a `0x9f0026e0`. Solo memorizzazione digitale dei bit 13:0, senza attivazione reale di clock o core.
- **2026-12-27 15:49 UTC · 05 / Implementazione.** Variante isolata `autogate3`: accesso diretto a 32 bit, controllo degli ingressi, reset sintetico, traccia e VMState v11. B02.1 non sostituita.
- **2026-12-27 15:50 UTC · 06 / Build PASS.** QEMU Pi compilato, SHA-256 `d7c40b74d4accb2dc6d31bb4dd51dd31e34888b14c1f41b99c32c976fdbc3b0b`. Migrazione non provata.
- **2026-12-27 15:50 UTC · 07 / Test predisposti.** QTest controlla le abilitazioni singole e complementari e il monitor V3 confronta la sequenza effettiva con lettura iniziale e scrittura attesa.
- **2026-12-27 15:50 UTC · 08 / QTest PASS.** Quattordici bit e relativi complementi, 18 posizioni alte non supportate, alias, reset e isolamento da CTRL0/1. Regressioni pin, AP APB e I2C0 superate.
- **2026-12-27 15:50 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, off, iniziale `0x0000`: ...with FAR 0x327d0118 · ...with ELR 0x9f0026d0 · AUTO_GATE_CTRL3 events: []
- **2026-12-27 15:51 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x0000`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00000000', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 09 / Prova V3 PASS.** 1 vCPU, test-b, on, iniziale `0x1555`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00001555', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x3fff`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · AUTO_GATE_CTRL3 events: ['AUTO_GATE3 read 00003fff', 'AUTO_GATE3 write 00003fff']
- **2026-12-27 15:51 UTC · 10 / Verifica PASS.** Hash dei sorgenti, script e binario confrontati con la Pi. Audit aggiornato con i quattro casi. PASS sul registro, non sulla gestione fisica dei clock.
- **2026-12-27 15:51 UTC · 11 / Consegna.** Modifiche locali non pubblicate. B02.3: `RC100M_CFG` a `0x327d0134`. Controllo Pi: No managed VM is active.

### 2026-12-27 15:57 UTC · B02.3 · ChatGPT · RC100M_CFG

- **2026-12-27 15:57 UTC · 01 / IN CORSO.** Base `6ce1607` più B01–B02.2 locali. Verificare il primo arresto V3 a `0x327d0134` su banco Pi TCG senza dischi.
- **2026-12-27 15:57 UTC · 02 / Preflight PASS.** Banco libero, 4,0 GB disponibili. Binario autogate3 e sorgenti conformi a B02.2.
- **2026-12-27 15:57 UTC · 03 / Controllo negativo PASS.** Con 4 vCPU/test-a, confermato su autogate3 il primo errore FAR `0x327d0134`, ELR `0x9f0026ec`.
- **2026-12-27 15:57 UTC · 04 / Analisi PASS.** V3 legge a `0x9f0026ec`, azzera i bit 1:0 e imposta il bit 0 prima della scrittura a `0x9f002700`. Non richiede né attende la calibrazione. Modello limitato al percorso di configurazione.
- **2026-12-27 15:57 UTC · 05 / Implementazione.** Variante `rc100m` isolata. Memorizzati i bit 28:7 e 1:0. Rifiutati comandi analogici non modellati, scrittura di CAL_DONE e bit riservati. VMState v12, reset configurabile.
- **2026-12-27 15:58 UTC · 06 / Build PASS.** QEMU 11.1.4 Pi, SHA-256 `87ae39162b83b8a830fd46c31ececeeab18ede8cac47a46ee40a6ba48beec4ba`. Migrazione non provata.
- **2026-12-27 15:58 UTC · 07 / Test predisposti.** QTest copre conservazione dei campi DIV e RTC, quattro stati dei bit di abilitazione, accessi non supportati e reset. Il monitor verifica le due transazioni esatte di V3.
- **2026-12-27 15:59 UTC · 08 / QTest PASS.** Verificati i 24 bit supportati, 12 combinazioni parametri/abilitazioni, 8 bit esclusi, alias, isolamento e reset. Regressioni pin, AP APB e I2C0 superate.
- **2026-12-27 15:59 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, off, iniziale `0x00000000`: ...with FAR 0x327d0134 · ...with ELR 0x9f0026ec · RC100M_CFG events: []
- **2026-12-27 15:59 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x00000000`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 00000000', 'RC100M write 00000001']
- **2026-12-27 15:59 UTC · 09 / Prova V3 PASS.** 1 vCPU, test-b, on, iniziale `0x15aaab02`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 15aaab02', 'RC100M write 15aaab01']
- **2026-12-27 15:59 UTC · 09 / Prova V3 PASS.** 4 vCPU, test-a, on, iniziale `0x1fffff83`: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · RC100M_CFG events: ['RC100M read 1fffff83', 'RC100M write 1fffff81']
- **2026-12-27 16:00 UTC · 10 / Identificazione.** Il nodo DT topdvfsctrl e il riferimento SHARKL5PRO confermano `TOP_DVFS_CLK_CTRL` a `0x322a00a4`, prima lettura non gestita nei tre casi attivi.
- **2026-12-27 16:00 UTC · 11 / Verifica PASS.** Sorgenti e test salvati localmente, hash verificati con la Pi. Audit aggiornato. Verificato il percorso digitale V3, non la calibrazione fisica.
- **2026-12-27 16:00 UTC · 12 / Consegna.** Modifiche locali non pubblicate. B02.4: `TOP_DVFS_CLK_CTRL` a `0x322a00a4`. Ultimo controllo Pi: No managed VM is active.

### 2026-12-27 16:33 UTC · B02.4 · ChatGPT · DVFS e periferiche successive

- **2026-12-27 16:33 UTC · 01 / IN CORSO.** Su richiesta di Maurizio proseguire per gruppi senza fermarsi a ogni registro. Partenza da `6ce1607` con B01–B02.3 locali, conservare il controllo rc100m. Solo TCG senza dischi.
- **2026-12-27 16:33 UTC · 02 / Preflight PASS.** Pi libera, 3,9 GB disponibili, hash dei sorgenti e del binario rc100m confermati.
- **2026-12-27 16:34 UTC · 03 / Controllo negativo PASS.** Con 4 vCPU e test-a riprodotto il primo accesso non gestito 0x322a00a4 a 0x9f00270c.
- **2026-12-27 16:35 UTC · 04 / Analisi.** Confronto tra sequenza V3 0x9f002704..0x9f002760 e header TOP, APCPU, AP. Tre parole indipendenti, bit 0 automatico, 1 forzatura, 2 solo su TOP per RCO. Nessun effetto su tensioni e frequenze.
- **2026-12-27 16:35 UTC · 05 / Implementazione.** Dispositivo opzionale a finestre da una parola, disabilitato per default e non migrabile. Varianti Pi e repository della scheda tenute distinte.
- **2026-12-27 16:35 UTC · Build PASS.** Variante isolata `v3regs`, SHA-256 `b5aedc79b7ce7379e629718e31d47e588f37401858e72b306df6adae855578c4`.
- **2026-12-27 16:36 UTC · 06 / Prove predisposte.** Controlli per stadi 0–3, confronto RMW ed isolamento da RC100M. Nessuna immagine persistente.
- **2026-12-27 16:36 UTC · 07 / QTest PASS.** Tre finestre DVFS con valori iniziali sintetici 6, 2, 2. Proseguo con i controlli V3 per stadi.
- **2026-12-27 16:37 UTC · 08 / Controllo respinto.** Stadio 0 con iniziale non nulla rifiutato dal parser, come previsto. Ripetizione con zero.
- **2026-12-27 16:37 UTC · Traccia V3.** Stadio 0, 4 vCPU, iniziale 0: Invalid read at addr 0x322A00A4, size 4, region '(null)', reason: rejected · ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c
- **2026-12-27 16:37 UTC · Traccia V3.** Stadio 1, 4 vCPU, iniziale 6: Invalid read at addr 0x322A802C, size 4, region '(null)', reason: rejected · ...with FAR 0x322a802c · ...with ELR 0x9f00272c
- **2026-12-27 16:37 UTC · Traccia V3.** Stadio 2, 4 vCPU, iniziale 6: Invalid read at addr 0x7170003C, size 4, region '(null)', reason: rejected · ...with FAR 0x7170003c · ...with ELR 0x9f00274c
- **2026-12-27 16:37 UTC · Traccia V3.** Stadio 3, 4 vCPU, iniziale 6: Invalid write at addr 0x322A0128, size 4, region '(null)', reason: rejected · Invalid write at addr 0x128, size 4, region '(null)', reason: rejected · ...with FAR 0x322a0128
- **2026-12-27 16:39 UTC · Traccia V3.** Stadio 3, 1 vCPU, iniziale 0: Invalid write at addr 0x322A0128, size 4, region '(null)', reason: rejected · Invalid write at addr 0x128, size 4, region '(null)', reason: rejected · ...with FAR 0x322a0128
- **2026-12-27 16:39 UTC · B02.4 / Esito.** Con 1 e 4 vCPU il primo store successivo è 0x322a0128 da 0x9f001e44. In esame la sequenza 0x9f001e34..0x9f001f38.
- **2026-12-27 16:41 UTC · B02.5 / Fonti.** Trovata la corrispondenza di 11 parole: TOP DCDC, MPLL2 SCU indici 7–3, APCPU update e indici. ANLG_PHY_G3 confermato da header e syscon 0x323c0000 nel DT originale (phandle 0x8d).
- **2026-12-27 16:42 UTC · Build PASS.** Variante isolata `v3regs`, SHA-256 `ce6d70aa33db031f0bb9ac3ae895188ef6b20c32da445139217d52b18f2ec763`.
- **2026-12-27 16:42 UTC · QTest PASS.** Stadio 14, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:42 UTC · Traccia V3.** Stadio 14, 4 vCPU, iniziale 6: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:43 UTC · B02.6 / OVERHEAT_CTRL.** V3 imposta 0x70 via helper OR da 0x9f003510; 0x777 documentato. Solo configurazione allarmi, non un modello termico.
- **2026-12-27 16:43 UTC · Build PASS.** Variante isolata `v3regs`, SHA-256 `37410fe26891d5c75d85f91c11ee1d13fddec9afcbdafd337e2027eb4ac67094`.
- **2026-12-27 16:43 UTC · QTest PASS.** Stadio 15, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:43 UTC · Traccia V3.** Stadio 15, 4 vCPU, iniziale 6: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:44 UTC · B02.7 / eMMC.** Tabella U-Boot a 0x9f075dd0: CGM_EMMC_2X_CFG a 0x20200090, valore 3, maschera 7. Clock AON a 0x327d013c già modellato. Prova senza supporto collegato.
- **2026-12-27 16:44 UTC · Build PASS.** Variante isolata `v3regs`, SHA-256 `e9ec944b0f224e53debb52ba3e498d8ffea64edfd2861919517e59e2e42bdfbe`.
- **2026-12-27 16:44 UTC · Traccia V3.** Stadio 16, 4 vCPU, iniziale 6: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:47 UTC · B02.7 / Salvataggio.** Salvati i 16 registri e i due strumenti nel worktree, conservate le differenze della board Pi. SHA della build e stato inattivo della VM ricontrollati.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 0, default.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 3, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 5, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 10, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 14, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 15, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · QTest PASS.** Stadio 16, --dvfs-initial 6 --pin-trace.
- **2026-12-27 16:47 UTC · B02.7 / Asserzione del banco.** Il wrapper cerca il marcatore DVFS anche in modalità separata --ap-apb. Controllo direttamente gli esiti dei test dedicati.
- **2026-12-27 16:48 UTC · B02.7 / Regressione.** --ap-apb: PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:48 UTC · B02.7 / Regressione.** --i2c0: PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 0, 4 vCPU, iniziale 0: ...with FAR 0x322a00a4 · ...with ELR 0x9f00270c · Verified V3 transactions: 0
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 3, 4 vCPU, iniziale 6: ...with FAR 0x322a0128 · ...with ELR 0x9f001e44 · Verified V3 transactions: 6
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 5, 4 vCPU, iniziale 6: ...with FAR 0x323c00d8 · ...with ELR 0x9f001e6c · Verified V3 transactions: 8
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 10, 4 vCPU, iniziale 6: ...with FAR 0x322a82cc · ...with ELR 0x9f001ee0 · Verified V3 transactions: 13
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 14, 4 vCPU, iniziale 6: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 15, 4 vCPU, iniziale 6: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:48 UTC · Traccia V3.** Stadio 16, 4 vCPU, iniziale 6: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:49 UTC · Traccia V3.** Stadio 14, 1 vCPU, iniziale 0: ...with FAR 0x327d022c · ...with ELR 0x9f02e2a4 · Verified V3 transactions: 19
- **2026-12-27 16:49 UTC · Traccia V3.** Stadio 15, 1 vCPU, iniziale 0: ...with FAR 0x20200090 · ...with ELR 0x9f037748 · Verified V3 transactions: 21
- **2026-12-27 16:49 UTC · Traccia V3.** Stadio 16, 1 vCPU, iniziale 0: ...with FAR 0x70700000 · ...with ELR 0x9f035f5c · Verified V3 transactions: 22
- **2026-12-27 16:50 UTC · B02.8 / I2C4.** DT V3 e AP APB: porta 4 a 0x70700000, SPI 15, EB 13, RST 12. Prova su un bus separato usando il master polling esistente, con confronto I2C0. Nessun ACK aggiunto.
- **2026-12-27 16:50 UTC · B02.8 / Preparazione.** Separati MMIO, linee di controllo, IRQ e bus per I2C4. Directory i2c4lab sulla Pi, v3regs conservata per confronto.
- **2026-12-27 16:51 UTC · B02.8 / Build PASS.** i2c4lab SHA-256 `8986a70847758f128ebf2a1906b98ead5d3d42835c3c17c71c159296397be554`.
- **2026-12-27 16:51 UTC · B02.8 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:51 UTC · B02.8 / Traccia.** off 4 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['AP APB EB +0x0000: 00000000 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 00008200 (UARTs wired)', 'AP APB EB +0x0000: 00008200 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 02008000 (UARTs wired)', 'AP APB EB +0x0000: 02008000
- **2026-12-27 16:51 UTC · B02.8 / Traccia.** on 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['AP APB EB +0x0000: 00000000 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 00008200 (UARTs wired)', 'AP APB EB +0x0000: 00008200 -> 00008000 (UARTs wired)', 'AP APB EB +0x0000: 00008000 -> 02008000 (UARTs wired)', 'AP APB EB +0x0000: 02008000
- **2026-12-27 16:53 UTC · B02.8 / Traccia.** off 1 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['enable']
- **2026-12-27 16:53 UTC · B02.8 / Traccia.** off 4 vCPU: Invalid read at addr 0x70700000, size 4, region '(null)', reason: rejected ...with FAR 0x70700000 ...with ELR 0x9f035f5c I2C4 trace: ['enable']
- **2026-12-27 16:53 UTC · B02.8 / Traccia.** on 1 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00000000', 'I2C4 +0x28 <- 00000068', 'I2C4 +0x2c <- 00000001', 'I2C4 +0x00 <- 00082006', 'disable', 'enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00
- **2026-12-27 16:53 UTC · B02.8 / Traccia.** on 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c I2C4 trace: ['enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00000000', 'I2C4 +0x28 <- 00000068', 'I2C4 +0x2c <- 00000001', 'I2C4 +0x00 <- 00082006', 'disable', 'enable', 'I2C4 +0x00 <- 00082002', 'I2C4 +0x20 <- 0033004c', 'I2C4 +0x24 <- 00
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --pin-trace --dvfs-initial 6: PASS: RC100M_CFG on 0x0 / PASS: V3 DVFS isolated windows: 16
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --ap-apb: PASS: TS0 clock, gate dependency, retained request, invalid accesses, soft and machine reset / PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:53 UTC · B02.8 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:53 UTC · B02.8 / QTest.** off --i2c0: PASS: 100 clock bits, SET, CLEAR, replacement, bank isolation, reset, four negative cases / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:53 UTC · B02.8 / Salvataggio.** Porta 4 verificata e salvata. Tre cicli di clock e configurazione su 1 e 4 vCPU. Il nuovo accesso a 0x32070384 è nel banco GPIO 7.
- **2026-12-27 16:54 UTC · B02.9 / GPIO.** La richiesta del file GPIO in drivers/gpio ha restituito HTTP 404. Verifica dell’indice BSP e del codice V3, senza assumere che un ingresso sia basso o alto.
- **2026-12-27 16:55 UTC · B02.9 / Modello.** Header BSP include/gpio_reg_v0.h e tabella gpio_phy: DATA, DMSK, DIR. Prova con sole uscite, bit 1 EB1/RST1, errore per ingressi senza sorgente.
- **2026-12-27 16:55 UTC · B02.9 / Build PASS.** gpio7lab SHA-256 `cb7946b52f4fa143cd0e6f6b9ec9260dc180ced2d0212250f2933a32be568da7`.
- **2026-12-27 16:56 UTC · B02.9 / Traccia.** on 4 vCPU: Invalid read at addr 0x32070284, size 4, region '(null)', reason: rejected Invalid read at addr 0x284, size 4, region '(null)', reason: rejected ...with FAR 0x32070284 ...with ELR 0x9f03572c GPIO7 events: ['GPIO7 R 4 0000', 'GPIO7 W 4 1000', 'GPIO7 R 8 0000', 'GPIO7 W 8 0000', 'GPIO7 R 4 1000', 'GPIO7 W 4 3000', 'GPIO7 R 8 0000', 'GPIO7 W 8 0000']
- **2026-12-27 16:56 UTC · B02.9 / Tabella V3.** Con solo il banco 7 V3 imposta DMSK 0x3000 e DIR 0, poi accede a 0x32070284. A 0x9f075c24 risultano 17 banchi digitali con 16 linee ciascuno e passo 0x80. Estendo solo le tre parole con semantica nota.
- **2026-12-27 16:57 UTC · B02.9 / Build PASS.** gpiolab SHA-256 `bad4711bf5236c8ef7834ae9881ef36d6cc7212fb561a1b09b5a40c4ccb85d11`.
- **2026-12-27 16:57 UTC · B02.9 / Traccia completa.** on 4 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:58 UTC · B02.9 / Limite MMIO.** A 0x9f029524 V3 esegue LDRB W3,[X0,#8], FAR 8. Base nulla, non un indirizzo periferica. Non mappare la pagina zero.
- **2026-12-27 16:58 UTC · B02.9 / QTest interrotto.** on --pin-trace --dvfs-initial 6 : 1
- **2026-12-27 16:58 UTC · B02.9 / Correzione QTest.** Timeout durante i controlli finali: sostituito il pipe stderr letto a fine test con memfd anonimo. Stesse asserzioni, nessuna modifica al guest.
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --pin-trace --dvfs-initial 6: PASS: V3 DVFS isolated windows: 16 / PASS: V3 GPIO 17 banks, gate, mask, isolation, unknown inputs and resets
- **2026-12-27 16:58 UTC · B02.9 / QTest.** off --pin-trace: PASS: RC100M_CFG on 0x0 / PASS: V3 DVFS isolated windows: 16
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --ap-apb: PASS: TS0 clock, gate dependency, retained request, invalid accesses, soft and machine reset / PASS: AP APB 32 EB and 23 RST bits; UART0-2 gating, reset and isolation
- **2026-12-27 16:58 UTC · B02.9 / QTest.** on --i2c0: PASS: I2C4 independent gate, reset, timing and NACK at I2C0 EEPROM address / PASS: I2C0 gates, resets, timing, three missing targets, ACK, repeated START, FIFO and RAM-only EEPROM readback
- **2026-12-27 16:58 UTC · B02.9 / Traccia completa.** off 1 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c V3GPIO events: []
- **2026-12-27 16:59 UTC · B02.9 / Traccia completa.** off 4 vCPU: Invalid read at addr 0x32070384, size 4, region '(null)', reason: rejected ...with FAR 0x32070384 ...with ELR 0x9f03572c V3GPIO events: []
- **2026-12-27 16:59 UTC · B02.9 / Traccia completa.** on 1 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:59 UTC · B02.9 / Traccia completa.** on 4 vCPU: Invalid read at addr 0x8, size 1, region '(null)', reason: rejected ...with FAR 0x8 ...with ELR 0x9f029524 V3GPIO events: ['V3GPIO R 384 0000', 'V3GPIO W 384 1000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 384 1000', 'V3GPIO W 384 3000', 'V3GPIO R 388 0000', 'V3GPIO W 388 0000', 'V3GPIO R 284 0000', 'V3GPIO W 284 0100', 'V3GPIO R 288 0000', 'V3GPIO W 288 0000']
- **2026-12-27 16:59 UTC · B02.9 / Salvataggio.** Salvati il modello dei 17 banchi e i test. Le 12 operazioni V3 sui banchi 7 e 5 sono identiche con una e quattro CPU.
- **2026-12-27 17:00 UTC · B02.9 / Audit.** Aggiornato l’audit in inglese con tabella registri, sequenze, hash, limiti e istruzioni di ripetizione. Confermati hash sorgenti Pi e stato inattivo.
- **2026-12-27 17:00 UTC · Consegna.** Aggiornato il punto di ripresa B02.10. git diff --check pulito. Nessun push. Nessuna VM gestita attiva; arresto ripetibile su base nulla, boot originale incompleto.
- **2026-12-27 19:15 UTC · B02.10 / Causa e correzione.** Puntatore nullo = eMMC sintetica assente (mmc_init -17). Con scheda: SDMA v4 usava il conteggio blocchi come indirizzo. Build isolata sdhclab SHA-256 `3f9eb59b674adae591f090525fc971141d62ae2c885f7453e4834cff01251a95`.
- **2026-12-27 19:22 UTC · B02.10 / Ipotesi scartate.** Non era un crash precedente (lo stack era quello del gestore, dopo l'errore) né un `boot_device` mancante: V3 lo imposta da sé a 0x205.
- **2026-12-27 19:22 UTC · B02.10 / QTest DMA.** `check_sdhc.py`: 5 prove superate su sdhclab; gpiolab fallisce alla prima, come atteso. Regressioni GPIO, AP APB, I2C e GPIO off superate.
- **2026-12-27 19:22 UTC · B02.10 / Traccia V3.** Assente, vuota e GPT su 1 e 4 vCPU: tutte superate. Con GPT V3 scrive solo il valore 4 nell'intestazione vuota di `sysdumpdb`; GPT e altri settori invariati.
- **2026-12-27 19:22 UTC · B02.10 / Correzioni alla sonda.** La console era tagliata a 320 byte e nascondeva l'errore eMMC. L'hash QEMU stampato era quello del binario precedente: ora è quello eseguito. Gli hash delle build nel diario provengono dal passo di build e restano validi.
- **2026-12-27 19:22 UTC · B02.10 / Limiti.** Patch 0007 non provata con Android né sull'albero QEMU portabile. Nessun push. Prossimo passo B02.11.
- **2026-12-27 21:20 UTC · DOC03 / Riservatezza.** Su richiesta del proprietario, rimosse dall'audit le impronte dei firmware e i percorsi della Pi. Correzione pubblicata in `2804b6c`, solo documentazione; le revisioni precedenti restano nella cronologia Git. Tabella conservata in `Local/evidence/`, esclusa da Git.
- **2026-12-27 21:20 UTC · DOC03 / Autorizzazione.** Il proprietario ha autorizzato l'uso dell'albero QEMU già presente sulla Pi per le prossime build.
- **2026-12-27 21:26 UTC · B02.11 / Build PASS.** keylab SHA-256 `ecba13e960af9c7914331d224a7985f846cdf7439580c28f9dfbff30756a9cbd`.
- **2026-12-27 21:26 UTC · B02.11 / Traccia.** Rilasciati: modalità 2. 124 o 88 bassi: 3. 125 basso: 17. 124 e 125 bassi: 3. Uguali su 1 e 4 vCPU. Valori non validi, ripetuti o fuori intervallo rifiutati all'avvio.
- **2026-12-27 21:26 UTC · B02.11 / Limiti.** Livelli scelti dall'operatore, non misurati sulla radio. Entrare in una modalità non significa averla avviata. Modifiche locali, nessun push.
- **2026-12-27 22:23 UTC · DOC04 / Riservatezza.** Su richiesta del proprietario, tolte le impronte dall'inventario del firmware e da `probe_uboot.py`. Pubblicato in `ea38fb8`, solo questi due file; le revisioni precedenti restano nella cronologia Git.
- **2026-12-27 22:23 UTC · DOC04 / Prove sulla Pi.** Script pubblico: stesso risultato di prima (FAR `0x327d00d0`). Script locale: modalità 2, FAR `0x3208023c`. Sette casi per versione con file mancante, errato o incompleto: sempre arresto prima di avviare QEMU.
- **2026-12-27 22:35 UTC · B02.12 / Primo risultato scartato.** Una finestra permissiva del profilo Android a `0x32260000` copriva il modello PWM: QTest fallito e nessuna scrittura registrata. Esclusa solo con `v3pwm=on`.
- **2026-12-27 22:35 UTC · B02.12 / Build PASS.** pwmlab SHA-256 `08496126b94471eaafcfcb75d93b36093e7861f098dacd82f1066ff62ae6c356`.
- **2026-12-27 22:35 UTC · B02.12 / Traccia.** Clock 26 MHz, PRESCALE 3, 170/255, attivo. 12 prove su 12 superate; QTest PWM, AP APB e I2C superati.
- **2026-12-27 22:35 UTC · B02.12 / Correzione.** Non tutti gli accessi sconosciuti si fermano: 100 registri prima del display, 127 in totale, erano accettati senza controllo. La sonda ora li elenca a ogni prova.
- **2026-12-27 22:35 UTC · B02.12 / Limiti.** PWM1 è il VCOM, non la retroilluminazione come scritto in chat. Nessuna tensione o immagine provata. Modifiche locali, nessun push.
- **2026-12-27 22:54 UTC · DOC05 / Pubblicazione.** Su richiesta del proprietario, pubblicato il lavoro B01–B02.12. Controllati prima: nessun seriale, digest vbmeta, indirizzo, login, chiave o impronta del firmware nel testo in uscita.
- **2026-12-27 22:54 UTC · DOC05 / Suite pubblica.** Era fallita dal commit `d974f11` del 26 dicembre: due controlli testuali non seguivano la nuova verifica della UART e il file I2C. Corretti; 64 prove su 64 superate, due controlli negativi falliti come atteso.
- **2026-12-27 22:54 UTC · DOC05 / Altre prove.** MCU e veicolo: 7 superate, 5 saltate perché richiedono il firmware MCU privato. Suite completa di laboratorio non rieseguita.
- **2026-12-27 22:54 UTC · DOC05 / Compilazione.** La variante del repo supera il controllo del compilatore con le opzioni della build Windows; non è stata collegata né avviata.
- **2026-12-27 22:54 UTC · DOC05 / Pi.** Non più raggiungibile in rete durante la pubblicazione; causa non nota. Nessuna prova in corso in quel momento.
