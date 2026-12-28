# K706 — checkpoint Pi 4, KVM/GICv2, carOS 1.40

Profilo da banco, non un firmware da installare sulla radio. Questi sorgenti
sono un delta sul banco locale Pi già predisposto, non un installatore.
Non pubblicare immagini, configurazioni OEM, credenziali o log grezzi.

- Build ARM64 4.14.133: kernel.sh in ambiente Linux con toolchain AOSP
  r353983c, config gzip della radio e directory di build nuova. Attiva
  VirtIO-GPU/TTM; il pannello SPRD resta card0. I moduli vendor FM e BT
  Unisoc non sono compatibili con get_wcn_bus_ops. Non forzarli.
- Per QEMU servono il build tree 11.1.4, gli oggetti K706 adattati con OHCI
  e HID, gli header e le librerie EGL, GBM, epoxy e VirGL del banco.
  Copiare le sottocartelle nella radice del banco, mantenendo la struttura.
  Preparare prima v3d140/build.py poi uart2/build.py con le dipendenze locali.
  Il test GLES nel guest Linux ha verificato i pixel su virgl/V3D. Android
  utilizza ancora SwiftShader nelle app, V3D per l'uscita compatibile.
- uart2/test.sh richiede il kernel lab414, il DTB gl140 e BusyBox K13-gpu.
  Il test isolato ha trasferito correttamente i 256 valori di un byte.
  UART2 usa SPI 4, FIFO e interrupt, senza DMA. Il socket Unix k706bt è
  separato dalla MCU su UART0. RoCo e carOS selezionano sd8761, 115200 baud
  e trasmettono H5 SYNC. Nessun controller Bluetooth o pairing emulato.
- Avvio dal banco Pi: bash uart2/start.sh NUOVA_SESSIONE BASE_SPENTA.
  Servono anche il profilo carOS già preparato, i moduli Python Emulation
  del banco, il relay MCU, le utility locali di avvio/QMP e controllo spazio.
  La base deve essere spenta in modo ordinato e rimanere invariata.
  VNC solo loopback. Non usare una base stock con questo launcher.
- Dopo il boot, recover.py controlla una sola volta il controller virtuale
  OHCI e il servizio della barra ID9. Rebind solo con HC died e HID assenti;
  riavvio del solo BarService se attivo, senza finestre e a schermo sbloccato.
  Non cambia la preferenza di auto-hide. Ripristino manuale verificato in VM;
  il controllo automatico ha confermato tablet e barra presenti a caldo.
  Da verificare il recupero completo al prossimo avvio a freddo.

## Pi 4 launcher (existing lab only)

Run `./start-radio` from the prepared `~/caros-pi4-cm` lab on the Pi.
These scripts do not provision a new system or flash a physical radio.
Keep the local environment, QEMU build, MCU modules (`model08`, `runner08`,
`Automotive.qf`), V08 payload and powered-off base images outside Git.
The profiles use `RoCoUART2` and `C140g2` respectively. The launcher creates
and reuses separate `Radio-roco` and `Radio-caros` working disks.

```sh
./start-radio check
./start-radio status
./start-radio roco       # or: ./start-radio caros
./start-radio stop
```

Start an X server on the client and use a trusted SSH session with X11
forwarding. TigerVNC runs on the Pi; QEMU listens only on 127.0.0.1:5902.
Closing the viewer leaves Android running. Repeat the same profile to
reconnect. Stop the current VM before switching profiles. If Android has
already shut down and QEMU reports `shutdown`, `stop` closes QEMU without
sending another guest shutdown command. A paused VM is not a shutdown.

`relay140.py` connects the carOS MCU. `space-caros.py` uses `qmp.py` to pause
QEMU on low space. The default `start-radio` path does not launch the input
recovery helper. `./start-radio caros --recover-input` explicitly permits USB
rebind and bar restart on a new session. This is assisted diagnostics only.
The older one-shot UART2 launcher still requests recovery; do not mix results.

`--hdmi` and `--fast` require separately prepared Pi binaries. Neither changes
what can be inferred about the physical board. Keep `--fast` out of reference
runs. Reconnecting a viewer does not start a clean run or reset a working disk.
See [bench limits](../../../Documentation/EMULATION_FIDELITY_MATRIX.md).

## Original boot chain

`./boot-chain` shows the original SPL, SML, TrustOS and U-Boot starting the
original kernel, as text in the terminal, in about 40 seconds. It is a separate
machine without a screen: Android does not start on this path, and the working
disks of `start-radio` are not used. It runs with TCG, because KVM has no EL3.
Add `--cpus 8 --thread multi` for eight processors.

It needs `boot_chain.py` and a private eMMC image in
`~/k706-pi4-lab/Local/boot-chain`, and `qemu-bootchain` and `qemu-img` in
`~/caros-pi4-cm/bootchain`. The image on the present bench holds only the 33 MiB
that the chain reads. Results and limits: section B04 of the
[boot audit](../../../Documentation/BOOT_CHAIN_AUDIT.md).

## Display troubleshooting

Use the standard engine first. For a reported black screen, try `./start-radio
caros --safe-view` over working SSH X11. This selects a windowed TigerVNC
client with raw full-color pixels over local loopback; not an HDMI mode or
a speed guarantee. It can reconnect to a standard VM only. To change engines
save guest work, stop the VM cleanly, and restart. Closing the viewer alone
does not change engines. An engine mismatch is now reported in both directions.

Synthetic opaque, rotated and blended test images matched byte for byte for
both engines, including initial and repeat raw VNC connections via a private
socket. This does not test the Android compositor, X11 or the physical HDMI
viewer. The reported black screen has not been reproduced. The deployed Pi
launcher retains its previous automatic carOS input recovery behavior, unlike
the repository launcher's explicit recovery option. Do not mix these results.
