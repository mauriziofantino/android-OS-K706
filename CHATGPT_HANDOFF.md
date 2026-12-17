# ROCO K706 NEXT · passaggio di consegne

[Guida pubblica](README.md) · [Roadmap](ROADMAP.md) · [Logbook](LOGBOOK.md) · [Stato](PROJECT_STATUS.md) · [Esiti](Documentation/TEST_RESULTS.md)

## Checkpoint 3e · ripresa con «continua» (16–17 dicembre 2026)

Stato nel commit successivo a `7ec8924` (vedere `git log`). Nessun processo in esecuzione. Binari QEMU (`eb79a2a3…5eaf`), alberi sorgente, eMMC base, layer `userdata` e overlay delle corse restano in `Local/` (non versionati).

**Verificato:** QEMU 11.1.4 personalizzato (patch 0000–0003, wrapper `windres`) e macchina `k706` con UART SPRD, SDHC r11p1 + eMMC, contatori AON e il nuovo modello `sprd-glb` (PMU APB `0x327e0000` con dominio MM, MM AHB `0x62200000`). Con kernel 4.14.133 e ramdisk originali: S3–S6, Zygote e surfaceflinger (S7 parziale, `--mttcg --smp 4`). Dominio camera acceso e spento dal driver originale, nessun Oops (`E-S3-CAMPW`). Console originale su `ttyS1` con percorso RX verificato: `Emulation/console_tap.py` digita comandi dopo `console:/` (`E-S3-UART-RX`); primo logcat (4.958 righe) e getprop (`E-S3-LOGCAT`). Relay verso il firmware QF05 originale verificato da solo.

**Blocco attuale (S8):** l’HWC 2.1 UNISOC cerca `/dev/dri`, che manca perché DPU, DSI, D-PHY e pannello non hanno modello; esce con stato 1, il suo `onrestart` riavvia surfaceflinger e quello di surfaceflinger riavvia zygote ogni 25–40 s, prima che il preload termini: nessun system_server (`E-S3-HWC-DRM`). McuManagerService (pacchetto privilegiato `com.qf.framework`, apre `/dev/ttyS0` al caricamento della classe) dipende da system_server, quindi S10 attende S8/S9.

**Piano:**
1. **W-32** · modello del sottosistema display per il driver DRM originale: leggere nel DT originale i nodi `display-subsystem`, DPU, DSI, D-PHY, pannello e IOMMU del display; ricavare dal binario (kallsyms + disassemblato) i registri letti nel probe e nell’inizializzazione; modellare solo ciò che serve, con `sprd-glb` per i registri globali e log di ogni accesso non modellato. Obiettivo: `/dev/dri/card0` creato dal driver originale e HWC inizializzato senza riavvii; uscita video su una console QEMU se praticabile. Nessuna identità di pannello inventata: usare quella del DT/firmware originale o dichiarare la sostituzione.
2. **W-33** · solo dopo W-32, quando SurfaceFlinger arriva a RenderEngine: la Mali-G52 non è emulabile; un renderer software (per esempio SwiftShader) è una modifica di Strategia C da dichiarare, selezionabile per corsa e con lo stack Mali originale come controllo negativo. Eventuali download vanno autorizzati.
3. S8 (`sys.boot_completed`), S9 (servizi QF), S10 (`--mcu firmware`: McuManagerService ↔ `ttyS0` ↔ firmware QF05), S13.

**Distinzioni da mantenere:** kernel e ramdisk originali non modificati; monitor EL3 scritto per il banco; DT derivato dal DT originale con modifiche elencate in ogni ricevuta (`dtb_edits`); eMMC = modello QEMU con copie delle partizioni originali; `/data` sintetica; nessun TEE (keymaster in abort); MTTCG non deterministico; la console tap digita solo i comandi indicati.

**Comandi di ripresa:**

```powershell
py -3.11 -B Emulation/QEMU/k706qemu.py status
py -3.11 -B Emulation/QEMU/k706qemu.py test
py -3.11 -B Emulation/stock.py --profile k706 --seconds 660 --smp 4 --mttcg --console-cmd "logcat -v threadtime -b all &"
py -3.11 -B Emulation/stock.py --profile k706 --seconds 90 --userdata blank      # controllo negativo /data
py -3.11 -B Emulation/datafs.py                                                  # /data dell'ultima corsa
py -3.11 -B Tests/run.py ; py -3.11 -B Tests/run.py --public
```

Le corse lunghe superano il limite di un singolo comando: lanciarle in background (`exec_command`) e leggere poi la ricevuta `stock/k706-*` in `Local/S3.zip` (`console.log` con logcat, `mmio.log` con gli accessi non modellati, `vsm.log`, `data/…`). Dopo modifiche a `Emulation/QEMU/src` o alle patch: `prepare` (incrementale) e `build`; evitare nuovi simboli Kconfig (ricompilazione completa ~30 min).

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
