# ROCO K706 NEXT · Stato tecnico 0.3

[README](README.md) · [Roadmap](ROADMAP.md) · [Logbook](LOGBOOK.md) · [Evidenze](Documentation/EVIDENCE_REGISTER.csv)

**Banco operativo, prodotto non installabile.** La revisione tecnica `6f15c49` verifica il collegamento con l’applicazione QF05 originale. La sessione 3 porta il kernel 4.14.133 originale, non modificato, sulla macchina QEMU personalizzata `k706`: eMMC e GPT originali rilevate dal driver originale, partizioni logiche montate, second-stage init di Android 10, Zygote e surfaceflinger avviati, logcat dell'Android originale, driver DRM e HWC originali operativi sui modelli DPU/DSI (baseline STOCK, S0–S6 verificati, S7 parziale). Con il profilo grafico dichiarato STOCK_SWIFTSHADER (W-33, Strategia C: EGL/GLES software a 64 bit in una copia usa e getta della vendor) SurfaceFlinger originale rende con SwiftShader e system_server si avvia per la prima volta (S8 e S11 parziali); STOCK_MALI resta il controllo negativo, bloccato dalla GPU non emulabile. Nella configurazione A10_EMU (adattamenti autorizzati in uno strato separato, non STOCK) l'animazione di avvio originale arriva a schermo e l'init originale resta reattivo anche nelle ondate di riavvio; S8 non è ancora raggiunto perché sotto TCG la fase finale di avvio di system_server supera i limiti di tempo fissi del firmware (Watchdog di Android, servizio vendor `system_rescue`). L'infrastruttura della demo interattiva è pronta e verificata; manca lo stato al launcher. Non è ancora stato avviato Android 16. Nessuna prova sull’autoradio fisica.

| Filone | Risultato | Prossimo passaggio |
|---|---|---|
| STOCK | Macchina `k706` (QEMU 11.1.4 personalizzato); profili grafici STOCK_MALI e STOCK_SWIFTSHADER; primo avvio con scansione completa e avvii a caldo da stati verificati fino a `pms_ready` e InputManagerService; causa del blocco S8 individuata (stallo nell'init originale); test grafici 7/0/1 e controllo negativo 3/1/4 | STOCK resta il riferimento invariato (SHA-256); i progressi verso S8–S12 passano da A10_EMU |
| A10_EMU (non STOCK) | Android 10 originale + adattamenti autorizzati in uno strato separato: `gralloc-linear` (W-37 A), `quiet-services` (W-39 B), `watchdog-scale` (W-43), `init-sockbuf` (W-39 C), `touch-bridge` (W-46); baseline STOCK invariata (SHA-256); animazione di avvio originale a schermo. Sesta corsa: init risponde in nove ondate di riavvio, ma il Watchdog a 5× uccide ancora system_server mentre avanza; il 43 % delle vCPU va alla bootanimation software; `system_rescue` originale riavvia dopo ~2 h (KI 61) | Settima corsa (Watchdog 20×, snapshot demo automatico); se S8 resta fuori portata, decisione W-47 |
| Demo (W-46) | Infrastruttura verificata: finestra SDL 1280×720, tocco tramite UART del banco e uinput, stato RAM+dispositivi ripristinabile, sessione pronta in 11–15 s su uno stato di prova; script `Scripts/k706-demo.ps1` e guida `Documentation/DEMO.md` | Stato salvato al launcher QF (richiede S8) |
| Guest ARM64 | Linux 6.12.38 in QEMU TCG, Binder 8, console e seconda PL011 separata per la MCU | W-09 / W-23: modulo e immagini Cuttlefish compatibili prima dell’avvio Android |
| MCU | Applicazione QF05 invariata, IRQ16 e IRQ27, avvio, versione, volume, mute e risposte a sleep/wake | W-22: distinguere heartbeat e ritrasmissioni, comportamento in assenza del peer e periferiche esterne |
| Android | Java su JVM e DEX riproducibile. Il guest diagnostico e la JVM hanno parlato separatamente con il firmware | W-10 / W-12: framework API 36, servizio in ART e recupero dagli errori |
| BSP | Verificatore ARM64 per 69 proprietà della scheda; patch preliminare e 58 dipendenze del Device Tree risolte | W-21 / W-24: controllare sorgenti Aidata, KMI e build del DTB su un albero Linux completo |
| Banco e prove | Tre modalità del pannello. 147 test di laboratorio, 52 dei quali eseguibili con il solo codice del repository | W-13 / W-15: DSP e tuner a livello di bus, display e diagnostica Android |

## Tracciabilità

- [63 requisiti](Documentation/REQUIREMENTS_MATRIX.csv): 19 VERIFIED, 5 IMPLEMENTED, 27 PARTIAL, 5 BLOCKED, 5 TODO, 1 NOT TESTED e 1 NOT SUPPORTED.
- [48 attività](Documentation/TASK_MATRIX.csv): 13 VERIFIED, 2 IMPLEMENTED, 19 PARTIAL, 7 BLOCKED, 6 TODO e 1 NOT TESTED.
- [103 righe BSP](Documentation/DRIVER_COMPATIBILITY_MATRIX.csv) e [117 righe HAL e applicazioni](Documentation/HAL_COMPATIBILITY_MATRIX.csv): nessuna certifica l’hardware di produzione.

I numeri descrivono le prove e i vincoli, non una percentuale di completamento. Per il dettaglio consultare [milestone](Documentation/MILESTONES.md), [esiti](Documentation/TEST_RESULTS.md) e [rischi](Documentation/RISK_REGISTER.md).
