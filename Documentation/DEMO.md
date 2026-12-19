# Demo interattiva K706 NEXT (configurazione A10_EMU)

**Stato:** IMPLEMENTED (meccanismo verificato: snapshot di un guest reale salvato e ripreso; vedi
[Verifiche](#verifiche)). Lo stato salvato al launcher QF richiede una corsa di avvio completa (S8) e viene
creato con la procedura in [Creare un nuovo stato demo](#creare-un-nuovo-stato-demo).

## Cos'è (e cosa non è)

La demo riprende, in una finestra a **1280×720**, lo stato salvato nel momento in cui Android 10 originale del
K706 mostrava il launcher QF. Non è il prodotto finale (Android 16, kernel moderno) e non è la configurazione
STOCK: è la configurazione **A10_EMU** — binari originali di Android 10 e Linux 4.14.133 sulla macchina QEMU
`k706`, con gli adattamenti di banco autorizzati e documentati in `Documentation/A10_EMU.md`:

| Adattamento | Perché |
|---|---|
| `gralloc-linear` (W-37 A) | SwiftShader disegna in lineare; senza, lo schermo resta nero |
| `quiet-services` (W-39 B) | sei servizi vendor senza hardware modellato non vengono avviati |
| `watchdog-scale` (W-43) | il Watchdog di Android aspetta 327,68 s invece di 60 s (TCG è lento) |
| `init-sockbuf` (W-39 C) | buffer del socket del property service di init più grande prima di `/init` |
| `touch-bridge` (W-46) | il mouse della finestra arriva ad Android come touchscreen |

Il firmware originale della MCU QF05 gira nell'emulatore Unicorn ed è collegato a `ttyS0` come sull'autoradio.
Il rendering è software (SwiftShader), non la GPU Mali. Nessuna operazione riguarda l'autoradio fisica.

## Requisiti

* Windows 10/11 x64; Python 3.11 con il launcher `py`; circa 4 GB di RAM libera.
* I file locali del progetto sotto `Local\` (QEMU personalizzato, stato salvato): non sono nel repository
  GitHub perché contengono firmware proprietario.
* Nessun privilegio di amministratore, nessuna modifica alle impostazioni di Windows.

## Avvio

Da PowerShell, nella cartella `ROCO_K706_Development` (`-ExecutionPolicy Bypass` vale solo per quel comando: nessuna impostazione di Windows viene cambiata):

```powershell
powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 start
```

Lo script verifica lo stato salvato (SHA-256 di disco, RAM e file di avvio), avvia il firmware MCU emulato e
QEMU, carica lo stato e riprende l'esecuzione; termina quando la finestra è utilizzabile e stampa il tempo
impiegato (vedi [Verifiche](#verifiche)).

## Uso

| Azione | Mouse / tastiera (finestra attiva) |
|---|---|
| Tocco | clic sinistro |
| Scorrimento | trascinamento con il tasto sinistro premuto |
| Indietro | clic destro, oppure Esc |
| Home | F1 |
| App recenti | F2 |
| Volume + / − | PagSu / PagGiù |
| Testo | tastiera del PC (tasti inoltrati ad Android come tastiera fisica) |

Il sistema emulato è molto più lento dell'autoradio: le animazioni e le risposte possono richiedere secondi.

## Chiusura

Chiudere la finestra, oppure:

```powershell
powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 stop
```

## Ripristino

```powershell
powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 restore
```

Chiude la sessione (se attiva) e riparte dallo stato salvato. Ogni sessione scrive su un overlay temporaneo
(`Local\k706-qemu\demo\session\session.qcow2`), quindi lo stato salvato non cambia mai e ogni avvio riparte
dalla stessa schermata.

## Stato e diagnostica

```powershell
powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 status   # fase della sessione, stato della VM
powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 list     # stati demo disponibili
```

File della sessione: `Local\k706-qemu\demo\session\session.json`, `serve.log`, `qemu.log`. Per gli ingegneri:
`py -3.11 -B Emulation\demo.py screenshot FILE.png | tap X Y | key NOME | console "COMANDO"`.

## Limiti noti

* Lentezza (emulazione TCG di 4 core ARM64 su x86).
* L'orologio di Android riparte dall'istante dello snapshot.
* La MCU emulata riparte da zero a ogni sessione (il suo stato non fa parte dello snapshot), come dopo un
  reset della MCU; Android la vede riavviarsi.
* Audio, radio (TEF6686), DSP, Bluetooth, GPS, telecamera e USB non sono modellati.
* Il touch passa dal ponte di banco, non dal controller I2C originale.

## Creare un nuovo stato demo

Corsa di avvio con tutti gli adattamenti e il marcatore di console dopo l'avvio completo:

```powershell
py -3.11 -B Emulation\stock.py --profile k706 --from-state first-boot-scan --adapt all --mcu firmware `
   --smp 4 --mem 2048 --mttcg --display dpu --keep-awake --seconds 9000 `
   --save-state NOME --demo-snapshot NOME --run-overlay NOME.qcow2 `
   --console-cmd "...attesa di sys.boot_completed..." --console-cmd "...; echo K706-DEMO-READY-`$((40+2))"
```

Quando la console stampa `K706-DEMO-READY-42`, `stock.py` ferma il guest, salva RAM e stato dei dispositivi
(`Local\k706-qemu\demo\NOME\ram.vmstate`, flusso di migrazione di QEMU), copia i file di avvio, termina la
corsa e salva il disco come stato `NOME`; `demo.json` descrive tutto ciò che serve per riprenderlo.

## Verifiche

| Verifica | Risultato |
|---|---|
| Dispositivi demo (qtest): ponte touch, rotazione console, migrazione di tutti i dispositivi `k706` | superata (`k706qemu.py test-demo`) |
| Meccanismo su guest reale (1 vCPU, snapshot a 180 s, stato `demo-mech-1`) | flusso 129 MB salvato in 5,7 s; sessione pronta in 14,6 s (verifica 2,4 s, avvio MCU 9,7 s, caricamento 1,8 s); il kernel prosegue l'avvio di Android dopo il ripristino; `ttyS3` registrata dal kernel originale |
| Stato al launcher QF | in attesa della corsa di avvio completa |
