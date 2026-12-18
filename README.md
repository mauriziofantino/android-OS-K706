# ROCO K706 NEXT

**Android moderno per l’autoradio Ossuret ROCO K706** · QF001 non-FYT · UNISOC UIS7862S / UMS512 · ARM64

[Roadmap](ROADMAP.md) · [Diario di lavoro](LOGBOOK.md) · [Stato tecnico](PROJECT_STATUS.md) · [Risultati dei test](Documentation/TEST_RESULTS.md) · [Architettura](Documentation/ARCHITECTURE.md)

Il progetto punta a eseguire Android 16 sulla **scheda originale**, con un kernel Linux moderno e mantenendo il microcontrollore QF05 di fabbrica. Il banco virtuale permette di verificare i componenti prima di qualsiasi prova hardware. Non è il prodotto finale.

> **Stato: prototipo di laboratorio. Non è una ROM installabile.** Linux 6.12 si è avviato in QEMU. Il firmware QF05 non modificato ha risposto al guest Linux e, in una prova separata, al client Java. Il kernel originale 4.14.133, **non modificato**, gira su una macchina QEMU personalizzata (`k706`) con gli indirizzi UMS512: rileva l’eMMC virtuale con la GPT originale, monta le partizioni logiche originali e avvia il second-stage init di Android 10 fino a Zygote, con un monitor EL3 scritto per il banco e una `/data` sintetica. Android 16 non si è ancora avviato. La compatibilità fisica con la K706 non è stata verificata.

## Prova subito, senza autoradio

Servono Git e **Python 3.11**. Il profilo pubblico usa soltanto la libreria standard, non scarica pacchetti e non richiede firmware, driver, privilegi di amministratore o connessioni a dispositivi.

```bash
git clone https://github.com/mauriziofantino/android-OS-K706.git
cd android-OS-K706
python -B Tests/run.py --public
python -B Testbench/lab.py
```

Su Windows puoi sostituire `python` con `py -3.11`; su Linux con `python3.11`. Se stai già lavorando nel repository locale, esegui solo gli ultimi due comandi dalla sua radice.

Apri **[http://127.0.0.1:8706/](http://127.0.0.1:8706/)**. In *Behavioral simulator* attiva **ACC**, invia un volume e osserva il monitor seriale. Seleziona **Corrupt XOR**, premi **Arm fault** e invia un nuovo volume: il decoder deve rifiutare la trama e mantenere il valore precedente. Termina il server con `Ctrl+C`.

Per analizzare una trama nota senza avviare il pannello:

```bash
python -B Automotive/qf.py tx "FF FD FE 03 01 10 00 11 FF"
```

Il risultato atteso è `boot_complete`. Il comando analizza byte in memoria: non apre una porta seriale.

## Cosa funziona

| Ambiente | Risultato misurato | Limite |
|---|---|---|
| Clone senza dati riservati | 22 test su protocollo, modelli, controlli del BSP, profilo di lancio e strumenti kernel (kallsyms, ring printk, DTB, contratto EL3) | È un sottoinsieme dei 60 test di laboratorio, non una suite aggiuntiva |
| Kernel originale 4.14.133 (STOCK) su QEMU | Binario non modificato: eMMC e GPT originali tramite il driver `sprd-sdhcr11`, partizioni logiche del `super` originale, second-stage init e avvio di Zygote sulla macchina `k706`; console sulla UART SPRD | Non è il SoC reale: DT derivato dall’originale con soli dispositivi modellati, monitor EL3 non originale, nessun TEE, GPU o display; System Server non ancora osservato |
| Android 10 originale adattato (A10_EMU, non STOCK) | Strato separato e disattivabile con due adattamenti autorizzati (gralloc lineare, sei servizi senza hardware disattivati); l'animazione di avvio originale arriva a schermo attraverso SurfaceFlinger, HWC e DRM originali; baseline STOCK verificata invariata | Non è STOCK; avvio non ancora completo (trim dell'eMMC emulato come scrittura); vedere `Documentation/A10_EMU.md` |
| Linux ARM64 su QEMU TCG | GKI 6.12.38, PID 1 diagnostico, BinderFS e protocollo Binder 8 | Non è Android init, né un kernel di produzione |
| Applicazione originale QF05 in Unicorn | Avvio senza patch, ADC/DMA, timer e interrupt USART1 | Periferiche modellate, silicio esatto non identificato |
| Collegamento Linux ↔ QF05 | 18 byte letti, 71 trasmessi e 5 risposte valide per avvio e volume | Nessuna prova elettrica o acustica |
| Client Java ↔ QF05 | Verifica di avvio, versione, volume e mute; DEX riprodotto | JVM del PC, non ART su Android |
| BSP K706 | Verificatore ARM64 compilato; 69 proprietà DT, controlli negativi su UART e pannello | Nessun driver UMS512 qualificato sul dispositivo |

### Modalità del pannello

| Modalità | Disponibilità | Origine dei dati |
|---|---|---|
| **Behavioral simulator** | Subito dopo il clone | Stato simulato: ACC, comandi, audio, sintonizzatore ed errori |
| **Original QF05 binary** | Solo con il pacchetto originale autorizzato e le dipendenze locali | Istruzioni originali in Unicorn. I byte in uscita provengono dall’ISR del firmware |
| **Trace replay** | Solo con una registrazione locale verificata | Riproduzione in sola lettura; nessuna nuova esecuzione |
| **Physical** | Disabilitata | Nessun collegamento all’autoradio |

Il percorso di prova sul PC separa il log del kernel dalla comunicazione MCU:

```text
Guest Linux ARM64 in QEMU   ── PL011 0 ──► console
                            └─ PL011 1 ◄──► FirmwareLink ◄──► USART1 QF05 in Unicorn
Client Java sul PC          ◄────────────► FirmwareLink     (prova separata)
```

I comandi audio del simulatore non costituiscono una prova del DSP o del tuner. Il firmware MCU e i servizi Android non vengono eseguiti direttamente da Windows.

## Mappa del repository

| Area | Punto di partenza |
|---|---|
| [Automotive](Automotive/) | [Specifica delle trame](Automotive/QF05.json), [codec Python](Automotive/qf.py) e [canale Java](Automotive/QfChannel.java) |
| [MCU](MCU/) | [Runtime ad interrupt](MCU/runtime.py) e [profili diagnostici iniziali](MCU/qf05.py) |
| [Emulation](Emulation/) | [Avvio ARM64](Emulation/arm64.py), [ponte UART](Emulation/bridge.py) e [dischi sintetici](Emulation/storage.py) |
| [BSP](BSP/) | [Verifica della scheda](BSP/k706_board.c), [audit](BSP/audit.py), [revisioni bloccate](BSP/source-lock.json) e [patch da valutare](BSP/ums512-k706.patch) |
| [Testbench](Testbench/) | [Backend locale](Testbench/lab.py), [interfaccia](Testbench/index.html) e [API](Documentation/EMULATION_FIDELITY_MATRIX.md) |
| [Scripts](Scripts/) | Verifica degli input, ricostruzione OTA, inventario, build Java e controllo degli artefatti Android |
| [Tests](Tests/) | [Suite di regressione](Tests/run.py), [controlli Java](Tests/CrossCheck.java) e [test nel browser](Tests/browser.py) |
| [Documentation](Documentation/) | [Requisiti](Documentation/REQUIREMENTS_MATRIX.csv), [attività](Documentation/TASK_MATRIX.csv), [driver](Documentation/DRIVER_COMPATIBILITY_MATRIX.csv), [HAL](Documentation/HAL_COMPATIBILITY_MATRIX.csv) e [fonti](Documentation/SOURCE_REFERENCES.md) |

## Laboratorio esteso

Il profilo completo richiede materiale privato **non incluso nel clone**. Le procedure per un ambiente già predisposto e per un nuovo ambiente autorizzato sono nel [passaggio di consegne](CHATGPT_HANDOFF.md). Non avviare la suite completa in un clone privo di input. I test che rileggono una prova conservata sono distinti dalle esecuzioni dal vivo.

- [Stato dell’emulazione MCU](Documentation/MCU_EMULATION_STATUS.md) e [protocollo seriale](Documentation/MCU_PROTOCOL_SPECIFICATION.md)
- [Scelta del kernel](Documentation/KERNEL_SELECTION.md), [Android](Documentation/ANDROID_SELECTION.md) e [confronto dei target](Documentation/TARGET_COMPATIBILITY_MATRIX.md)
- [Inventario firmware](Documentation/FIRMWARE_INVENTORY.md), [hardware](Documentation/HARDWARE_INVENTORY.md) e [registro delle evidenze](Documentation/EVIDENCE_REGISTER.csv)
- [Criteri delle milestone](Documentation/MILESTONES.md), [piano di test](Documentation/TEST_PLAN.md), [rischi](Documentation/RISK_REGISTER.md) e [problemi aperti](Documentation/KNOWN_ISSUES.md)

## Regole di sviluppo

1. Mantieni separati sorgenti e input riservati. Non aggiungere OTA, immagini, firmware, calibrazioni, identificativi, chiavi, tracce, dump o dischi virtuali. Non forzare l’inclusione di file ignorati.
2. Non collegare, riavviare o modificare la K706. Un backup verificato non dimostra che il ripristino sia possibile. Il progetto non fornisce una procedura di flash.
3. Per ogni modifica indica l’attività `W-xx`, il test eseguito, il tipo di ambiente e il limite della prova. Aggiorna il [logbook](LOGBOOK.md) e, se cambia un criterio di accettazione, la [roadmap](ROADMAP.md) e le matrici esistenti.

I componenti di terzi mantengono le rispettive condizioni d’uso. I riferimenti a progetti esterni non autorizzano la redistribuzione dei loro file.
