# ROCO K706 NEXT — diario di viaggio e consegne per le AI

**Regola del progetto: aggiornare questo diario a ogni passo**, compresi tentativi falliti, decisioni, riprese, prove negative e pubblicazioni. Prima di lavorare leggere il punto di ripresa e le ultime voci. Prima di lasciare il lavoro registrare l'esito e indicare da dove ripartire. Non aspettare la fine della sessione o un commit.

## Punto di ripresa · 27 dicembre 2026

| Domanda | Risposta verificabile |
|---|---|
| Dove lavoriamo? | [Repository K706](https://github.com/mauriziofantino/android-OS-K706), ramo `experimental/pi4-kvm-gicv2`, separato da `main`. Ultimo checkpoint del codice al momento di DOC02: `184ede8`. Ricontrollare prima di intervenire. |
| Cosa funziona? | RoCo e carOS avviabili sul banco Pi preparato. Su un banco separato U-Boot originale V3 ha configurato tutti i 18 registri AON matrix, con 1 e 4 vCPU. |
| Dove si ferma? | Primo accesso non gestito: lettura `AUTO_GATE_CTRL0`, FAR `0x327D00D0`, ELR `0x9F00266C`. Riprodotto nei due test a matrice completa. La catena originale **non** avvia ancora Android. |
| Cosa fare ora? | **B01**: verificare il campo letto e l'uso del risultato, riprodurre il controllo negativo e solo dopo aggiungere un modello opzionale. Non modificare le immagini. |
| Stato documentazione | DOC02 riunisce questo diario e la tabella dei 18 registri in un solo commit. Controllare `git status -sb` e il riferimento remoto prima di riprendere. |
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
| **B01 · prossima prova** | `AUTO_GATE_CTRL0`: confrontare header SharkL5Pro, istruzioni V3 e traccia. Definire solo accessi e campi giustificati. | Controllo spento riproduce lo stesso FAR/ELR. Con modello attivo: transazioni e letture verificate, reset e casi negativi superati, primo nuovo arresto o timeout documentato su una e quattro CPU. |
| B02 · dopo B01 | Identificare i successivi accessi o attese. Separare clock, PMIC, pinctrl, interrupt e alimentazione. Misurare le ipotesi con riferimenti passivi autorizzati. | Ogni blocco ha fonte, modello opzionale, confronto positivo/negativo e regressione. Niente risposte inventate per avanzare. |
| B03 · storage | Portare l'inizializzazione eMMC nel percorso U-Boot. Cominciare da supporto sintetico, separato dai profili Android. | Enumerazione e letture ripetibili, tabella partizioni e limiti verificati, errori gestiti, nessuna scrittura sulle basi. Non usare SDHC già provato sotto Linux come prova U-Boot. |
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
4. Per B01 conservare `aonmtx` come controllo. SHA-256 atteso del binario: `57015be4883033e58097721762854712345e2954e3ba748c7b2975c66fbabf4f`. Preparare una variante separata. Non toccare il firmware, non forzare bit di pronto, non aggirare verifiche, non collegare la radio. Registrare hash del binario realmente eseguito e differenze fra sorgenti Pi e repository.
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

6. Per il secondo caso usare `--cpus 1 --aon-id test-b --aon-num 21845` al posto dei tre valori sopra. Confrontare i risultati con l'audit. Conservare il primo evento di errore, non solo l'ultimo PC. Il controllo attuale deve fermarsi a `0x327D00D0`. In assenza del flusso V3 viene eseguito solo QTest: indicarlo come tale.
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

- **01 / Analisi — PASS.** Esaminati 36 commit del ramo fino a `184ede8`, diario storico, roadmap, audit e stato locale. La tabella delle 18 porte era già presente nel worktree; non sovrascriverla.
- **02 / Redazione — PASS.** Creato il diario condiviso con cronologia, obiettivi, criteri di completamento e regola permanente di aggiornamento a ogni passo. La revisione riguarda la documentazione, non un nuovo test di boot. Nessun accesso alla Pi né modifica al firmware in questa attività.
- **03 / Verifica e consegna — PASS · 2026-12-27 14:44 UTC.** Verificati i 19 collegamenti interni, i riferimenti a tutti i 36 commit e la rilettura UTF-8. Diario e integrazione dell’audit locali, non pubblicati. Prossimo passo operativo: B01, riprodurre il primo arresto su AUTO_GATE_CTRL0 prima di cambiare il modello.

### 2026-12-27 14:50 UTC · DOC02 · ChatGPT · pubblicazione del diario e dell’audit

- **Controllo — PASS.** Ramo `experimental/pi4-kvm-gicv2` allineato a `184ede8` prima del commit. Confermate 18 righe con doppio PASS nell’audit, per 4 e 1 vCPU.
- **Consegna richiesta dal proprietario.** Questo commit raccoglie il diario condiviso e la tabella AON matrix. Nessuna modifica al codice né nuova prova sulla Pi. Prossimo passo: B01, controllo negativo su `AUTO_GATE_CTRL0`.
