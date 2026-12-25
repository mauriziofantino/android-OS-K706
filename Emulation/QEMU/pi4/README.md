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
