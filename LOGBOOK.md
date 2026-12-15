# Logbook · ROCO K706 NEXT

[README](README.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Risultati](Documentation/TEST_RESULTS.md)

Diario in ordine cronologico inverso. Le date delle prove seguono i registri UTC del laboratorio. I riferimenti `E-…` rimandano al [registro delle evidenze](Documentation/EVIDENCE_REGISTER.csv). I dati grezzi restano locali: un riferimento a una traccia non indica che l’archivio sia distribuito da GitHub.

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
