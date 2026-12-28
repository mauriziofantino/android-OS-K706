# carOS 1.39 sulla CM3588 — banco KVM, non firmware da installare

È il sistema di carOS del pacchetto completo HeadUnitRomBuilder per K706, non una skin su Android 10.
Lo `build.prop` di system e la console userdebug riportano Android 16 (SDK 36); il vendor resta basato su
Android 10. Il profilo non è un aggiornamento per l'autoradio fisica. Non installare questi dischi su hardware.

## Uso sul banco già predisposto

Da una shell SSH sulla CM3588, nella cartella `/mnt/nvme/android-OS-K706`:

```sh
bash Local/caros.sh start
bash Local/caros.sh status
bash Local/caros.sh viewer
bash Local/caros.sh stop
bash Local/caros.sh restart
```

* `start` avvia il processo separato dal terminale e il visore a schermo intero sul display locale `:0`.
  SSH si può chiudere. La connessione video resta sulla CM3588, non viene pubblicata in rete.
* `F11` cambia modalità; `Q` chiude **solo il visore**. `viewer` lo riapre. Il pannello Android è
  1280 × 720, mostrato sul monitor 1920 × 1080. Il mouse simula un dito anche durante un trascinamento.
* `status` distingue processo, avvio Android e prima osservazione del launcher ID8. Conta i cambi di PID del
  processo di sistema osservati dalla sonda; non è un test esaustivo delle applicazioni.
* `stop` chiede ad Android di sincronizzare i dati e spegnersi. Se non riceve conferma entro 50 s, chiude QEMU
  segnalando il timeout. `restart` è un avvio a freddo: conserva i dati, **non** ripristina la RAM.
* `Local/caros/user.qcow2` è il disco modificabile, creato al primo avvio. Usa i livelli indicati sotto:
  non spostarli e non copiare il solo disco superiore per un backup. Non viene formattato a ogni riavvio.
* Prima di cambiare sistema usare lo `stop` del sistema in uso. Il profilo Android 10 usa ancora
  `bash Scripts/radio.sh start` e `bash Scripts/radio.sh stop`. Le VM si escludono tramite `Local/cm3588/lock`.

## Preparazione da sorgente

Richiede una CM3588 Linux ARM64 con KVM accessibile all'utente, il bundle K706 privato già verificato, le
utility di `Scripts/cm3588.sh`, un **build KVM completo** QEMU 11.1.4 in `Local/k706-qemu-unix-kvm3/build`,
il visore del banco e spazio sul volume di progetto (consigliati almeno 20 GiB liberi). Servono inoltre
`e2fsck`, `resize2fs`, `debugfs`, `patch`, `ninja`, i compilatori nativo `g++` e `arm-linux-gnueabihf-gcc` e
il modulo Python `brotli` del banco. Nessun accesso root, installazione di servizi o collegamento USB reale.

Posizionare i seguenti input sotto `Local/caros`, mai in Git. Il costruttore non effettua download:

| File locale | Provenienza | SHA-256 atteso |
|---|---|---|
| `Local/caros/update.zip` | OTA completa fornita dall'utente, non l'APK | nel registro privato |
| `Local/caros/way-arm6418.zip` | [Waydroid ARM64 MAINLINE 18.1, 2025-06-28](https://sourceforge.net/projects/waydroid/files/images/vendor/waydroid_arm64/lineage-18.1-20250628-MAINLINE-waydroid_arm64-vendor.zip/download) | `e3b81b0c7f86d316350081a5d43622dd5dc2f9e028f10a715422133853ba886c` |
| `Local/caros/way-arm6420.zip` | [Waydroid ARM64 MAINLINE 20.0, 2026-10-22](https://sourceforge.net/projects/waydroid/files/images/vendor/waydroid_arm64/lineage-20.0-20261022-MAINLINE-waydroid_arm64-vendor.zip/download) | `89d5fb9a5c977adcc9fc7755483d3762c397b9c8579524f9d1df052b51c83fb3` |

Le impronte dei due insiemi di driver ARMv7/ARM64 sono fissate nel codice. Quelle dell'OTA e delle sue immagini
sono private: il programma le legge da `Local/firmware-digests.json` del banco (`Scripts/known_digests.py`), da
copiare dal PC di laboratorio, e senza quel file si ferma.
Gli indici pubblici sono su [Waydroid OTA](https://ota.waydro.id/vendor/waydroid_arm64/MAINLINE.json).
Non si eseguono gli installer né si estraggono percorsi arbitrari dagli archivi. I binari e le rispettive
licenze restano nei pacchetti di origine; nessun binario proprietario o di terzi viene incluso nel repository.

Nel checkout del codice del profilo, a macchina virtuale spenta:

```sh
bash Scripts/caros.sh prepare
bash Scripts/caros.sh check
bash Scripts/caros.sh start
```

`prepare` verifica il bundle, genera solo gli strati mancanti e compila un eseguibile separato sotto
`Local/caros/release`. L'estrazione supporta esclusivamente questa OTA completa, liste v4 `new`/`zero`/`erase`:
rifiuta delta, sovrapposizioni, buchi e dimensioni o hash inattesi. `check` controlla le dipendenze,
i dischi e i dati di avvio, senza avviare una VM o creare un disco utente.

Installazione isolata su un checkout Android 10 già qualificato: sulla CM3588 si trovano le sole sorgenti
aggiuntive in `Local/caros/app`, con `Local/caros.sh` che punta a `caros/app/Scripts/caros.sh` rispetto a
`Local`. L'installazione usa i moduli K706 invariati del checkout (base verificata `49b0e39`).
Per riprodurla, esportare dal commit di questo profilo i soli percorsi:

```sh
git archive HEAD Scripts/caros.sh Scripts/known_digests.py Emulation/caros.py Emulation/caros_build.py \
    Emulation/guest/caros_mapper.c Emulation/QEMU/caros/caros-hardware.patch
```

Estrarre lo stream tar nella directory `Local/caros/app` del banco fermo e creare il collegamento relativo appena
indicato. Non sovrascrivere una copia esistente senza verificarla. Da quel momento usare `bash Local/caros.sh`
anche per `prepare` e `check`. Questo non cambia il commit qualificato per Android 10. Se si aggiorna invece
il checkout principale della scheda, la catena A10 da preflight a p4 va ripetuta come per ogni modifica al codice;
nessuna eccezione è stata aggiunta al controllo `watch`.

## Cosa cambia nella VM

1. Base `caros16-base.qcow2` su `stock-userdata-ext4-silent.qcow2`, mai su un Android 10 già avviato. La GPT
   e le regioni assenti dall'OTA sono del supporto K706; il filesystem dati iniziale è sintetico, non acquisito
   da una radio. Si ricostruisce `super` da zero con quattro copie dei metadati LP, `product`, `vendor` e `system`.
   I contenuti delle regioni scritte vengono confrontati byte per byte. Le immagini di avvio e i metadati AVB
   del pacchetto sono copiati senza modificarli. Nessuna chiave di firma, patch di validazione o APK di aggiornamento.
2. Il kernel e il ramdisk vengono letti dal boot del pacchetto. L'avvio diretto della VM non è la catena di
   fiducia del dispositivo reale. Il banco calcola dimensione e digest della catena vbmeta nell'ordine dei
   descrittori, verificando prima il risultato sulla base originale. Non cambia le opzioni di verifica. Il
   successo di libfs_avb osservato in VM non certifica la firma dell'OTA per una radio fisica.
3. Uno strato dedicato contiene solo l'adattamento virtuale di vendor. Si ridimensiona una **copia** a 512 MiB,
   con controlli ext4 prima e dopo. Si usano il gralloc lineare, i servizi software per il banco e gli stessi
   helper di inizializzazione ed entropia già verificati. Non si ereditano le modifiche AOT del profilo A10.
   Il Keymaster è software: non vi sono TEE o protezione hardware delle chiavi. SELinux resta attivo.
4. La GPU Mali non è emulata. SwiftShader 4.1.0.7 è il backend GLES a 32 e 64 bit. Per HWUI si usa Skia Vulkan su SwiftShader Pastel, per il compositore Skia GL. La compatibilità del mapper dichiara l'assenza del mapper 4 opzionale,
   così i driver utilizzano il gralloc1 realmente presente. Non si pubblica un adattatore Bluetooth inesistente;
   vengono esclusi i codec video hardware che richiedono la VPU SPRD, non quelli software.
5. La patch è **fuori** dalla serie QEMU standard. Ricompila tre moduli in una directory privata usando i comandi
   Ninja del build esistente e rilinka un altro eseguibile. Il DPU r4p0 compone i livelli RGB ruotati con codice 3
   prima della rotazione del pannello. Un OHCI virtuale nello spazio dell'UART di prova offre un touchscreen HID
   a contatto singolo e una tastiera. La mappatura ID del touchscreen è diretta, senza demone privilegiato.
6. Quattro vCPU KVM sul gruppo 4–7, 6143 MiB RAM, nessuno snapshot della RAM, nessun seriale della radio inserito,
   nessuna interfaccia di rete esterna. I log di salute non salvano l'output arbitrario della console Android.

## Verifiche e limiti

`python -B Tests/caros.py` esegue i test sintetici (OTA, copie LP, catena di metadati, isolamento, sonda e
richiesta di arresto). Le immagini di origine non sono richieste. Sono verifiche distinte da quelle in VM.

In corso.

È un banco per il software e l'interfaccia. Non usare credenziali personali. Il funzionamento di modem, GPS,
Bluetooth, audio fisico, radio FM, telecamere, CAN, proiezione telefonica e servizi Google non è attestato.
L'assenza di rete e delle periferiche reali è intenzionale. Non è un pacchetto flashabile.
