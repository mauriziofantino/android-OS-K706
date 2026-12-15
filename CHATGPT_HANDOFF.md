# ROCO K706 NEXT · passaggio di consegne

[Guida pubblica](README.md) · [Roadmap](ROADMAP.md) · [Logbook](LOGBOOK.md) · [Stato](PROJECT_STATUS.md) · [Esiti](Documentation/TEST_RESULTS.md)

## Punto di ripresa · sessione 2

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

Il simulatore è accessibile su `http://127.0.0.1:8706/`. Il pulsante fisico non ha un backend. Le altre modalità richiedono dati locali. Il profilo pubblico copre 17 dei 50 casi: non sommare i conteggi.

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
```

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
