# Banco Android 16: dipendenze da A10_EMU e attività indipendenti

Stato: **piano (20/12/2026).** Nessuna immagine Android 16 scaricata o avviata. Configurazioni interessate:
NEXT (Android 16 + Linux 6.12) e ANDROID_UPGRADE (Android 16 + kernel 4.14.133). Scelte di base in
`Documentation/ANDROID_SELECTION.md` (ADR-02: AOSP 16 / API 36, prodotto Cuttlefish ARM64), accelerazione grafica
in `Documentation/GPU_ACCELERATION.md`, host ARM64 in `Documentation/MACOS_ARM64.md`.

Indicazione dell'utente: il banco Android 16 parte in parallelo, senza attendere la chiusura delle milestone
Android 10; Android 10 (A10_EMU) resta la piattaforma di riferimento per capire il comportamento dell'autoradio.

## Che cosa Android 16 eredita dalle tappe S9–S12

| Tappa A10_EMU | Evidenza che serve ad Android 16 | Uso in Android 16 | Dipendenza |
|---|---|---|---|
| S8 boot completato | tempi e servizi del framework, avvio di `QF_Framework` nel processo di sistema | confronto dei tempi, ordine di avvio | debole: lo statico basta per iniziare |
| S9 servizi QF | nomi dei servizi Binder registrati (`qfaudio`, servizi MCU), proprietà, permessi, contesti SELinux usati a runtime, sequenza di avvio | definizione del modulo `Automotive/` e della policy SELinux per Android 16 | **forte** per la policy e i nomi; lo statico (services.jar, rc, file_contexts) copre la struttura |
| S10 Android ↔ MCU QF05 | tracce reali di trama (handshake, ACK, ritrasmissioni, volume, sleep/wake) generate dal firmware originale e dal `McuManagerService` originale | tracce di riferimento ("golden") per la regressione differenziale del transport Android 16 | **forte**: senza S10 il transport Android 16 si prova solo contro il codec e l'emulatore |
| S11 launcher QF e touch | orientamento, configurazione input, comportamento del launcher | scenari UI e configurazione del pannello virtuale | media |
| S12 funzioni automotive | radio, ACC, volume/mute, tasti volante come scenari | casi di test comuni alle quattro configurazioni | forte per i test, non per il bring-up |

## Attività indipendenti, avviabili subito

| # | Attività | Prodotto | Bloccata da |
|---|---|---|---|
| I-1 | Scelta e qualifica degli artefatti Cuttlefish (W-23): build `aosp_cf_arm64_only_phone-userdebug` del ramo pubblicato `aosp-android-latest-release` e il `cvd-host_package` della stessa build; verifica di build ID, API 36, hash, pagina 4 KiB, VINTF | `Local/Cuttlefish/` + `provenance.json`; preflight esistente | autorizzazione al download (alcuni GB) |
| I-2 | Host di esecuzione: Cuttlefish ARM64 richiede Linux ARM64 con KVM (l'emulazione TCG su x86-64 è inutilizzabile). Per Android 16 **solo 64 bit** anche Graviton3/4 vanno bene (AArch32 non serve); per il confronto con A10_EMU servono Graviton2/Altra | scelta del server (tabella in `MACOS_ARM64.md`) | autorizzazione a spesa e trasferimento |
| I-3 | **Eseguito (vedi sotto).** Triage ABI dei componenti QF per Android 16 con `Scripts/abi_inventory.py`: `QF_Framework` e `libmcuserialport.so` sono arm64; 11 APK solo 32 bit (tra cui `QF_CarSettings`) richiedono un prodotto multilib (`aosp_cf_arm64_phone`) o una sostituzione | elenco componenti → strategia (riuso, multilib, riscrittura) | nessuno |
| I-4 | Transport MCU nell'ospite Android 16: porta seriale virtuale dedicata (virtio-console/seriale aggiuntiva) collegata al relay esistente verso l'emulatore QF05, separata dalla console | specifica in `Automotive/` e test del relay | nessuno (design); I-1/I-2 per la prova |
| I-5 | Modulo `Automotive/` (codec Java già compilato in DEX, API 35 stub): servizio di sistema minimale e HAL AIDL MCU, senza proprietà veicolo inventate | sorgenti + test host | nessuno |
| I-6 | Bozza di policy SELinux per il dispositivo MCU e il servizio (dominio dedicato, nessun permissive) | `sepolicy` di progetto | S9 per la verifica dei contesti originali |
| I-7 | Grafica del banco: virtio-gpu (virgl/gfxstream su host Linux, SwiftShader come ripiego) | configurazione Cuttlefish/QEMU | I-2 |
| I-8 | Regressione differenziale: stessi scenari MCU e stesse fixture QF05 per A10_EMU e Android 16 | `Tests/` e `Testbench/Scenarios/` | S10 per i dati di riferimento |

## I-3 eseguito: triage ABI dei componenti QF (20/12/2026)

37 APK QF in `/system/priv-app`.

`py -3.11 -B Scripts/abi_inventory.py --json Local/tmp/abi.json` sul firmware originale (sola lettura):

| Gruppo | Numero | Componenti | Conseguenza per Android 16 |
|---|---|---|---|
| APK QF senza codice nativo | 29 | gli 11 launcher QF, `QF_Bluetooth`, `QF_Canbus`, `QF_FMRadioExt`, `QF_CommonFunc`, `QF_KeyStudy`, `QF_PanelKeyStudy`, `QF_RemoteKeyStudy`, `QF_Calibrate`, `QF_FanControl`, `QF_OTAUpgrade`, `QF_Theme`, ... | indipendenti dall'ABI; restano i rischi di API nascoste, permessi privilegiati e firme |
| APK QF con arm64 | 7 | `QF_Framework` (con `libmcuserialport.so`), `QF_DSP`, `QF_BackCar`, `QF_Test`, `QF_Weather2` (arm64 + arm32); `QF_MusicPlayer`, `QF_VideoPlayer` (solo arm64) | eseguibili su un prodotto `arm64_only` |
| APK QF solo 32 bit | 1 | `QF_CarSettings` (`armeabi`, `armeabi-v7a`) | richiede multilib o una sostituzione |
| Servizi QF nativi a 32 bit | 2 | `gocsdk_lt`, `gocsdk_zj` (Bluetooth QF) | richiedono multilib o lo stack Bluetooth AOSP |
| Altri APK solo 32 bit (non QF) | 10 | applicazioni di terze parti preinstallate | non necessarie al bring-up |

Conclusione: il percorso MCU (`QF_Framework` + `libmcuserialport.so`) e la maggior parte dell'interfaccia QF sono
compatibili con un prodotto Android 16 solo 64 bit; `QF_CarSettings` e i demoni Bluetooth QF sono i soli
componenti QF che impongono una decisione multilib. La compatibilità delle API (nascoste/privilegiate) non è
verificata da questa analisi.

## Ordine proposto

1. Subito, sul PC Windows: I-3, I-4 (design), I-5, I-6 (bozza), I-8 (struttura dei test).
2. Con l'autorizzazione al download: I-1 (preflight strutturale locale, senza avvio).
3. Con l'autorizzazione a un host ARM64 KVM: primo avvio Cuttlefish, poi I-7 e il transport MCU (I-4) dal vivo.
4. Quando A10_EMU raggiunge S9/S10: catturare le tracce di riferimento e completare I-6 e I-8.

## Decisioni da prendere

- Download degli artefatti Cuttlefish Android 16 (W-23): dimensione da misurare, indicativamente 2–4 GB.
- Prodotto `arm64_only` (più semplice, nessun APK a 32 bit) oppure `arm64` multilib (compatibilità con gli 11 APK
  QF a 32 bit). Proposta: iniziare con `arm64_only` per il bring-up, valutare multilib quando si portano le
  applicazioni QF.
- Host ARM64 KVM (spesa oraria) per l'esecuzione Cuttlefish.
