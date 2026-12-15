# K706 hardware contract · R-04 / R-18

Source order: validated V3 runtime tree and boot arguments (E-DT), system properties from direct image extraction (E-ELF), then static template DTs and third-party reports. Never reuse one board's bring-up assumptions on another. This is the original unit, non-FYT per owner.

|Part|Evidence and consequences|
|---|---|
|Identity|Model `Unisoc UMS512 1H10 board`, root `sprd,ums512`. Boot reports `uis7862s_1h10`, UMS512-AC and T610. These reconcile the earlier T610/T618 speed-bin ambiguity only as bootloader labels. They do not prove that other derivatives, speed bins or board wiring are interchangeable.|
|CPU/interrupts|Six A55 and two A75, GICv3 and PSCI. SharkL5Pro confirmed by clock and pinctrl config. Hardware DVFS is not generic OPP equivalence.|
|RAM|Runtime `memory/reg` has 64-bit size `0x17ffff000`, just under 6 GiB. The base source DT's 2 GiB is not the captured runtime map. Carveouts and usable RAM remain separate.|
|Storage|Nominal 128 GB. Main device 244,252,672 sectors at 512 bytes. GPT, boot regions and exclusions in E-HASH. Runtime reports `sprd,sdhc-r11p1`; ACK sample `sprd,sdhci-r11` is not the same binding.|
|PMIC, power|SC2730, ADI and SC27xx children. Stock regulator config; board-specific rails and wake/reset signals unproven.|
|Serial|`serial0` at `0x70000000` enabled; `serial1` at `0x70100000` is the console per runtime arguments; `serial2` at `0x70200000`. UART0 dual compatible `sprd,ums518-uart` and `sprd,sc9836-uart` despite UMS512 platform. Preserve numbering, clocks, pin ownership, permissions.|
|MCU and external hardware|QF05 V02.13 release archive, not a dump of the installed MCU or its bootloader. BU32107 and TEF6686 consistent with supplied naming and inherited analysis. No direct chip/line measurement. UART2/CAN role on MCU side is distinct from AP numbering.|
|GPU/multimedia|Mali G52 family, `sprd,mali-gondul`, `mali_gondul.ko`, `libGLES_mali.so`; inherited r21p0. Proprietary DPU, GSP, DSI, VAU IOMMU, VSP and camera path. Code presence is not active component selection.|
|AP audio/WCN|`sprd,sharkl5-vbc`, codec SC2730, SIPC voice/effects/BT and AGDSP config. `sprdwl_ng.ko`, `sprdbt_tty.ko`, `sprd_fm.ko` are separate from QF external tuner/audio. QF Bluetooth and GOC serial references require distinct verification.|

## E-PANEL · display contract

The boot arguments select `hx8279_sl101pm32d1720_b06_wuxga`. The panel node defines **720 by 1280 native**. Preserve the owner's **1280 by 720 logical** landscape. The name alone does not specify active pixels or prove orientation. Require a common transform for input, touch edges, rear camera and composition; verify the sign of rotation and whether the HWC already rotates.

- DSI RGB888, four lanes, work mode cell 1, PHY bit-clock field 552000, escape-clock field 20000 (raw vendor units). Pixel clock 76.8 MHz. Horizontal front/sync/back 100/33/100; vertical 20/16/30. \(76{,}800{,}000/(953\times1346)\simeq59.872\;\mathrm{Hz}\).
- Reset-on cells `1 30 0 30 1 120`; reset-off `0 10`. Initial-command size 1,231 bytes, SHA-256 `144b5150a346eb18d9b2de96e9d227a05f7cddc83c73f69cafb675d46d074226`. Keep original commands private. Verify vendor packet encoding, delay units, ESD and power sequencing before porting.
- Runtime tree contains alternative touch candidates. Do not pick Goodix because another Ossuret board uses it. Record touch panel, PMIC rail, brightness and AVDD state as separate gates.

Rebuild the private filtered contract with `python -B BSP/contract.py`. Comparison uses a deliberately bounded set of source files and literal compatible tokens, not register equivalence. It does not prove any physical implementation.
