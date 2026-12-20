# Accelerazione grafica con la GPU dell'host

Stato: **analisi di fattibilità (nessuna implementazione).** Richiesta dell'utente del 20/12/2026: valutare se la
GPU NVIDIA del PC Windows può sostituire la composizione software (SwiftShader) del profilo A10_EMU, senza
sostituire arbitrariamente l'architettura grafica originale, e quanto del lavoro è riutilizzabile su Android 16.

Host misurato: Windows x86-64, 12 thread, 31,6 GB di RAM, NVIDIA RTX A500 Laptop (4 GB). QEMU personalizzato
11.1.4 compilato con MSYS2 (`Emulation/QEMU/`).

## Perché oggi la composizione pesa sulla CPU

Nel profilo `STOCK_SWIFTSHADER` (vedi `Documentation/GRAPHICS_PROFILES.md`) il percorso è quello originale:
SurfaceFlinger con le modifiche QF → HWC UNISOC 2.1 → gralloc Mali originale (buffer ION lineari) → driver DRM
`sprd` del kernel 4.14.133 → modello QEMU del DPU (`sprd-dpu-r4p0`). Solo il renderer EGL/GLES è sostituito da
SwiftShader (software). Nella corsa 8 SurfaceFlinger ha usato il 232–254 % di CPU mentre system_server, in
attesa, è stato fermato dal Watchdog (E-A10-BOOT8). Il modello DPU genera un VSYNC per ogni periodo del pannello
(~60 Hz): ogni VSYNC può causare una composizione GLES completa a 1280×720 eseguita da SwiftShader.

## Vincoli che decidono la fattibilità

1. **Il kernel originale non ha un driver per una GPU virtuale.** La configurazione del 4.14.133 originale non
   contiene `CONFIG_DRM_VIRTIO_GPU` né il supporto PCI; ha `CONFIG_VIRTIO_MMIO`, ION, `SYNC_FILE` e il DRM `sprd`.
   Tutte le soluzioni di accelerazione con l'host (virgl, venus, gfxstream, rutabaga) presuppongono un
   dispositivo `virtio-gpu` nell'ospite. Per A10_EMU servirebbe quindi un modulo kernel aggiuntivo compilato per
   il 4.14.133 originale (ABI dei simboli e `vermagic` del binario originale), caricato a runtime: è una modifica
   al kernel che il progetto ha finora evitato (il binario originale è preservato).
2. **Gralloc e HWC dovrebbero cambiare.** Con virtio-gpu i buffer devono essere risorse del dispositivo virtuale
   (minigbm/`gralloc.minigbm` o il gralloc di gfxstream) e l'HWC deve presentare tramite il DRM virtio (drm_hwcomposer
   o ranchu HWC). Il gralloc Mali e l'HWC UNISOC originali non conoscono queste risorse. Sostituirli è proprio la
   "sostituzione dell'architettura grafica originale" che richiede un'autorizzazione separata (vedi W-33,
   condizioni utente). Anche SurfaceFlinger QF userebbe un HWC diverso.
3. **Lato host Windows.** virglrenderer su Windows esiste solo tramite compilazioni MSYS2 con `gl=on`
   (`-display sdl,gl=on`), è sperimentale e ha avuto regressioni (QEMU issue #2490, MSYS2 #20280). gfxstream
   tramite `virtio-gpu-rutabaga` in QEMU non ha un percorso supportato su Windows né su macOS. L'Android Emulator
   (fork QEMU di Google) usa gfxstream su Windows, ma esegue immagini ARM64 solo su host ARM64: non è un'opzione
   per questo banco x86-64.
4. **Modello del DPU.** La presentazione reale passa dal modello DPU QEMU, che legge lo scanout dalla RAM
   dell'ospite: anche con il rendering accelerato, la presentazione tramite il DPU originale richiederebbe di
   copiare i fotogrammi dalla GPU dell'host alla memoria dell'ospite.

## Alternative valutate

| Opzione | Cosa cambia nell'ospite | Lavoro stimato | Fedeltà A10_EMU | Riuso su Android 16 |
|---|---|---|---|---|
| A. Frequenza DPU ridotta (W-51) | nulla nell'ospite; solo il periodo VSYNC del modello | fatto (proprietà `refresh-hz`) | invariata salvo il ritmo dei fotogrammi | sì, come opzione del banco |
| B. Più vCPU / host più veloce / ARM64 KVM | nulla | nessuno | invariata | sì |
| C. virtio-gpu + virgl con kernel 4.14 originale | modulo `virtio_gpu` costruito per il 4.14.133, gralloc minigbm, drm_hwcomposer, Mesa virgl GLES per Android 10 | 3–6 settimane, esito incerto (Mesa per API 29, ABI kernel) | **bassa**: gralloc/HWC/renderer non originali | minimo: Android 16 usa componenti più recenti |
| D. virtio-gpu + gfxstream (ospite goldfish) | come C, con le librerie gfxstream dell'emulatore Android | 3–6 settimane, host Windows non supportato da QEMU upstream | bassa | parziale (Cuttlefish/emulatore) |
| E. Passthrough della GPU NVIDIA | — | non applicabile: la RTX A500 non è una GPU ARM, nessun driver Android | — | — |
| F. Android 16 su NEXT/KERNEL_UPGRADE con virtio-gpu | kernel 6.12 con `virtio_gpu`, gralloc/HWC AOSP (Cuttlefish: gfxstream o drm_hwcomposer + minigbm) | integrato nel piano Android 16 | non pertinente (configurazione diversa) | **completo** |

## Raccomandazione

- **A10_EMU: nessuna accelerazione con la GPU dell'host.** Costa settimane, sostituisce proprio i componenti che il
  profilo vuole conservare (gralloc Mali, HWC UNISOC, kernel originale) e il risultato servirebbe solo ad Android 10.
  Il carico si riduce con la frequenza DPU configurabile (W-51, misure in `Documentation/A10_EMU.md`) e, quando
  disponibile, con un host ARM64 KVM con AArch32 (vedi `Documentation/MACOS_ARM64.md`).
- **Android 16 (NEXT):** progettare il banco con `virtio-gpu` fin dall'inizio. Ordine consigliato degli host:
  1. Linux x86-64 o ARM64 con QEMU + virglrenderer (virgl GLES o venus Vulkan) oppure Cuttlefish con gfxstream:
     percorso più maturo.
  2. macOS Apple Silicon: gfxstream con MoltenVK (via Cuttlefish/emulatore), o SwiftShader.
  3. Windows: virgl tramite MSYS2 è sperimentale; SwiftShader (guest) resta il ripiego.
  Il gralloc e l'HWC del banco Android 16 saranno quelli AOSP/Cuttlefish (minigbm, drm_hwcomposer/ranchu):
  sono componenti del banco, separati dal BSP di produzione (Mali-G52 con il DDK o Panfrost/PanVK, W-14).
- **Produzione K706:** accelerazione hardware Mali-G52; nessuno dei componenti virtuali sopra va nel prodotto.

## Da verificare se si sceglie in futuro l'opzione C o D

- compilabilità di `drivers/gpu/drm/virtio` 4.14 come modulo esterno contro i simboli esportati dal kernel
  originale (`Module.symvers` non disponibile: si ricava dai kallsyms) e `vermagic`;
- Mesa con il driver `virgl` per Android 10 (API 29) a 64 e 32 bit (i processi a 32 bit, `zygote_secondary`,
  usano EGL);
- un HWC che presenti sul DRM virtio rispettando i ganci QF di SurfaceFlinger;
- lato Windows: virglrenderer compilato con MSYS2 nel QEMU personalizzato e l'opzione `gl=on` di SDL.

Queste verifiche non sono state eseguite e non sono pianificate senza una decisione esplicita.
