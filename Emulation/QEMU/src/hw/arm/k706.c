/*
 * ROCO K706 (UNISOC UMS512 / UIS7862S) testbench machine for K706 NEXT.
 *
 * Purpose: run the ORIGINAL, unmodified vendor Linux 4.14.133 kernel with the
 * original UMS512 addresses of the devices that have a model. Every other
 * address is left unassigned, so an access raises an external abort in the
 * guest instead of returning an invented value.
 *
 *   0x00000000  secure boot ROM 1 MiB (-bios): authored K706 VSM (EL3)      secure
 *   0x0e000000  secure RAM 16 MiB (VSM stacks, mailboxes)                    secure
 *   0x0f000000  PL011, VSM log (serial 2)                                     secure
 *   0x0f010000  PL061 -> gpio-pwr (pin 0 power-off, pin 1 reset)              secure
 *   0x12000000  GICv3 distributor; 0x12040000 redistributors (0x20000 each)   original
 *               gic-version=2 (EXPERIMENTAL, A10_EMU on GICv2-only KVM hosts
 *               such as the Raspberry Pi 4): GICv2 distributor 0x12000000
 *               (4 KiB) and CPU interface 0x12010000 (8 KiB, inside the
 *               original GIC window, unused by any other node); no
 *               redistributors. The original SoC has no GICv2.            TESTBENCH
 *   0x20100000  AP AHB global registers (syscon: DPU/DSI reset, D-PHY enable) original
 *   0x20300000  DPU r4p0 + DPU MMU (+0x800) + GSP r8p0 (+0x1000), SPI 27/26  original
 *   0x20400000  MIPI DSI host r3p1 + D-PHY window (storage), SPI 30/31       original
 *   0x32040000  AON sysfrt counter, 32768 Hz, 64 bits ("sprd,sysfrt-timer")  original
 *   0x32060000  AON HW-I2C5, ARM channel, SPI 68 (direct lab only)        original
 *   0x322e0000  AON syst counter, 1 kHz, 32 bits ("sprd,syst-timer")         original
 *   0x32260000  AON PWM (backlight, VCOM), registers as storage               original
 *   0x327e0000  PMU APB global registers (syscon) + MM power-domain rule      original
 *   0x62200000  MM AHB global registers (syscon)                              original
 *   0x70000000  SPRD UART0, ttyS0 (MCU link, serial 0), GIC SPI 2             original
 *   0x70100000  SPRD UART1, ttyS1 (console, serial 1), GIC SPI 3              original
 *   0x70f00000  SPRD UART with input bridge, GIC SPI 9, only with             TESTBENCH
 *               -machine k706,touch-bridge=on (K706 NEXT demo: mouse and
 *               keyboard of the QEMU window for a guest uinput daemon; the
 *               address and interrupt are unused by the original device tree)
 *   0x71400000  UNISOC SDHC r11p1 (eMMC: -drive if=sd,index=0), GIC SPI 10    original
 *               vendor registers at 0x71400200
 *   0x80000000  DRAM (-m)                                                     original
 *
 * CPUs: the selected type (default cortex-a55; the SoC has 6 x A55 + 2 x A75),
 * MPIDR Aff1 = core number as in the original DynamIQ topology, EL3 present,
 * EL2 absent, CNTFRQ 26 MHz. PSCI is provided by the EL3 firmware, not by QEMU.
 * The kernel, initrd and DTB are placed with -device loader; the EL3 firmware
 * enters the kernel. No board DT is generated: the caller supplies a DTB
 * derived from the original runtime tree.
 *
 * el3=off (needed for HVF and KVM, which run no EL3; also usable with TCG):
 * no secure ROM/RAM/UART/GPIO and no EL3 firmware; QEMU (or the hypervisor)
 * answers PSCI on the SMC conduit of the original DT and returns -1 to other
 * SMCCC calls, as the authored monitor does; CPU 0 enters the kernel at EL1
 * (kernel-entry, x0 = dtb-addr) and the others stay off until PSCI CPU_ON;
 * the GIC has no security extensions; CNTFRQ is set to 26 MHz only under TCG
 * (a hardware accelerator uses the host counter).
 *
 * Under KVM the hypervisor assigns MPIDR (Aff0 = vCPU index) and answers PSCI
 * itself, so the caller's DTB must use those CPU ids; the vCPU PMU is off (the
 * derived DTB disables /pmu, and KVM refuses to run a vCPU whose PMU was
 * requested but never initialised).
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/units.h"
#include "qemu/datadir.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "qapi/visitor.h"
#include "system/system.h"
#include "system/blockdev.h"
#include "hw/core/boards.h"
#include "hw/core/loader.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-clock.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "hw/arm/bsa.h"
#include "hw/arm/machines-qom.h"
#include "hw/char/pl011.h"
#include "hw/char/sprd_uart.h"
#include "hw/display/sprd_dpu.h"
#include "hw/display/sprd_dsi.h"
#include "hw/i2c/i2c.h"
#include "hw/intc/arm_gic.h"
#include "hw/intc/arm_gicv3_common.h"
#include "hw/misc/sprd_adi.h"
#include "hw/misc/sprd_glb.h"
#include "hw/misc/unimp.h"
#include "hw/sd/sd.h"
#include "hw/sd/sdhci.h"
#include "hw/timer/sprd_systimer.h"
#include "hw/core/split-irq.h"
#include "migration/vmstate.h"
#include "qobject/qlist.h"
#include "qom/object.h"
#include "system/reset.h"
#include "system/kvm.h"
#include "system/qtest.h"
#include "system/tcg.h"
#include "target/arm/cpu.h"
#include "target/arm/cpu-qom.h"
#include "target/arm/arm-powerctl.h"
#include "target/arm/cpregs.h"
#include "target/arm/gtimer.h"

#define TYPE_K706_MACHINE MACHINE_TYPE_NAME("k706")
OBJECT_DECLARE_SIMPLE_TYPE(K706MachineState, K706_MACHINE)

#define K706_MAX_CPUS           8
#define K706_MPIDR_MT           (1ULL << 24)
#define K706_IMP_REGS           7

struct K706MachineState {
    MachineState parent_obj;
    DeviceState *gic;
    bool touch_bridge;
    bool aon_gates;
    bool apcputs0;
    bool aon_tmr2;
    bool pin_trace;
    bool v3_regs;
    bool v3gpio;
    bool v3pwm;
    bool ap_apb;
    bool emmc_clocks;          /* direct 6.12 lab, not the original chain */
    bool i2c0;
    bool i2c4;
    bool hw_i2c5;              /* explicit direct-boot ARM channel only */
    bool spl_scratch;
    bool pmic_reset;            /* ADI controller with the SC2730 model */
    bool chain;                 /* original boot chain, from SPL on */
    bool recovery_usb;          /* opt-in MUSB host for recovery trials */
    bool scout;                 /* chain only: log unknown MMIO, no bus errors */
    bool tee_guard;             /* no chain: close the DRAM of SML and TrustOS */
    char *scout_force;
    uint64_t imp_regs[K706_MAX_CPUS][K706_IMP_REGS]; /* chain only */
    DeviceState *pmu;           /* chain only: it owns the power of the CPUs */
    DeviceState *ap_controller;
    DeviceState *ap_clocks;
    DeviceState *aon_controller;
    bool el3;                   /* authored EL3 firmware (-bios); off for HVF/KVM */
    uint32_t gic_version;       /* 3 (default, original) or 2 (experimental) */
    uint64_t kernel_entry;      /* el3=off: PC of CPU 0 at reset */
    uint64_t dtb_addr;          /* el3=off: x0 of CPU 0 at reset */
};

#define K706_KERNEL_ENTRY       0x80080000  /* DRAM base + text_offset */
#define K706_DTB_ADDR           0x83000000

#define K706_ONCHIP_RAM_SIZE    0x1d000         /* chain only */
#define K706_SECURE_ROM         0x00000000
#define K706_SECURE_ROM_SIZE    (1 * MiB)
#define K706_SECURE_RAM         0x0e000000
#define K706_SECURE_RAM_SIZE    (16 * MiB)
#define K706_SECURE_UART        0x0f000000
#define K706_SECURE_GPIO        0x0f010000
#define K706_GICD               0x12000000
#define K706_GICR               0x12040000
#define K706_GICR_SIZE          0x100000
#define K706_GICC_V2            0x12010000      /* gic-version=2 only, testbench */
#define K706_GICV2_MAX_CPUS     8               /* GIC_NCPU: GICv2 CPU interfaces */
#define K706_AP_AHB             0x20100000
#define K706_AP_AHB_SIZE        0x10000
#define K706_DPU                0x20300000
#define K706_DSI                0x20400000
#define K706_AON_PWM            0x32260000
#define K706_AON_PWM_SIZE       0x10000
/*
 * Pixel clock of the original panel (lcds/hx8279_sl101pm32d1720_b06_wuxga,
 * timing0 clock-frequency), which the original driver requests with
 * clk_set_rate(clk_dpu_dpi); it only sets the DPU frame period here.
 */
#define K706_DPI_CLOCK_HZ       76800000
#define K706_AON_SYSFRT         0x32040000
#define K706_AON_SYST           0x322e0000
#define K706_PMU_APB            0x327e0000
#define K706_PMU_APB_SIZE       0x10000
#define K706_MM_AHB             0x62200000
#define K706_MM_AHB_SIZE        0x100000
/*
 * MM (camera/ISP) power domain as used by the original sprd_cam_pw_on/off
 * through the mm_domain node: force_shutdown = PMU 0x24 bit 25, state field =
 * PMU 0x10c bits 23:16. The domain starts off (force_shutdown set).
 */
#define K706_PD_MM_CTRL         0x24
#define K706_PD_MM_FORCE        0x02000000
#define K706_PD_MM_STATUS       0x10c
#define K706_PD_MM_STATUS_MASK  0x00ff0000
#define K706_UART0              0x70000000
#define K706_UART1              0x70100000
#define K706_UART_BRIDGE        0x70f00000      /* testbench only, see touch-bridge */
#define K706_ADI                0x32100000      /* original: sprd,sharkl5-adi */
#define K706_SDHC_EMMC          0x71400000
#define K706_SDHC_VENDOR        (K706_SDHC_EMMC + 0x200)
/* chain=on only: blocks of the secure world and of the original loaders */
#define K706_CE                 0x71600000
#define K706_AP_UART1_EB        BIT(15)
#define K706_SEC_EFUSE          0x32240000
#define K706_FIREWALL           0x32800000
#define K706_TEE_FIRST_PAGE     0x14000     /* 0x94000000: sml-mem, tos-mem */
#define K706_TEE_LAST_PAGE      0x17fff     /* 0x97ffffff */
#define K706_A55_MIDR           0x411fd050  /* r1p0 */
#define K706_SEC_TIMER          0x32840000
#define K706_AON_SEC            0x32880000
#define K706_RVBARADDR0         0x40
#define K706_MUSB               0x5fff0000
#define K706_HW_I2C5            0x32060000
#define K706_AON_TIMER          0x32050000      /* channels 0 and 1, 0x20 apart */
#define K706_I2C0               0x70300000      /* ports 0 to 4, 1 MiB apart */
#define K706_SDHC_CARD          0x71100000      /* removable card, empty here */
#define K706_SDHC_WLAN          0x71200000      /* radio module, absent here */
#define K706_MAILBOX            0x320a0000
#define K706_HWSPINLOCK         0x327f0000
#define K706_DMA                0x20000000
#define K706_GPU                0x60000000
#define K706_GPU_SIZE           0x100000
#define K706_PM_RAM             0x00800000      /* memory of the power-management CPU */
#define K706_PM_RAM_SIZE        0x4e000
#define K706_THERMAL            0x32200000      /* three blocks, 64 KiB apart */
#define K706_WATCHDOG           0x322f0000
#define K706_EIC_CARD_DETECT    19              /* synchronous line, low with a card */
#define K706_EMMC_DLL_COUNT     21              /* radio log: "dll count 42", 5 starts of 6 */
#define K706_WLAN_DLL_COUNT     18              /* radio log: "dll count 36", all six */
#define K706_DRAM               0x80000000ULL
#define K706_DRAM_MAX           (0x17ffff000ULL)    /* original memory node */

#define K706_NUM_SPIS           256
#define K706_SPI_UART0          2
#define K706_SPI_UART1          3
#define K706_SPI_UART_BRIDGE    9               /* unused by the original device tree */
#define K706_SPI_SDHC_EMMC      10
#define K706_SPI_I2C0           11
#define K706_SPI_SDHC_CARD      19
#define K706_SPI_SDHC_WLAN      20
#define K706_SPI_CE             22
#define K706_SPI_GPIO           61
#define K706_SPI_MAILBOX        82              /* inbox, outbox, sensor outbox */
#define K706_SPI_WATCHDOG       79
#define K706_SPI_EIC            72
#define K706_SPI_DMA            24
#define K706_SPI_MUSB           69              /* INTID 101, level high */
#define K706_SPI_HW_I2C5        68              /* INTID 100, level high */
#define K706_SPI_AON_TIMER0     71              /* original device tree */
#define K706_SPI_GSP            26
#define K706_SPI_DPU            27
#define K706_SPI_DSI0           30
#define K706_SPI_DSI1           31

#define K706_CNTFRQ_HZ          26000000
#define K706_EMMC_BOOT_PART     (4 * MiB)
#define K706_EMMC_RPMB_PART     (4 * MiB)       /* EXT_CSD[168] of the original part: 0x20 */

/*
 * gic-version=2 (experimental): QEMU's GICv2 (arm_gic under TCG, the in-kernel
 * vGIC through kvm-arm-gic under KVM), as the virt machine creates it: no
 * security or virtualization extensions (EL3 and EL2 are absent in el3=off),
 * distributor and CPU interface only; no maintenance interrupt.
 */
static SysBusDevice *k706_create_gicv2_device(K706MachineState *kms)
{
    unsigned int smp_cpus = MACHINE(kms)->smp.cpus;
    SysBusDevice *gicbus;

    kms->gic = qdev_new(gic_class_name());
    qdev_prop_set_uint32(kms->gic, "revision", 2);
    qdev_prop_set_uint32(kms->gic, "num-cpu", smp_cpus);
    qdev_prop_set_uint32(kms->gic, "num-irq", K706_NUM_SPIS + GIC_INTERNAL);
    if (!kvm_irqchip_in_kernel()) {
        qdev_prop_set_bit(kms->gic, "has-security-extensions", false);
        qdev_prop_set_bit(kms->gic, "has-virtualization-extensions", false);
    }
    gicbus = SYS_BUS_DEVICE(kms->gic);
    sysbus_realize_and_unref(gicbus, &error_fatal);
    sysbus_mmio_map(gicbus, 0, K706_GICD);
    sysbus_mmio_map(gicbus, 1, K706_GICC_V2);
    return gicbus;
}

static SysBusDevice *k706_create_gicv3_device(K706MachineState *kms,
                                              MemoryRegion *sysmem)
{
    unsigned int smp_cpus = MACHINE(kms)->smp.cpus;
    SysBusDevice *gicbus;
    QList *redist_region_count;

    kms->gic = qdev_new(gicv3_class_name());
    qdev_prop_set_uint32(kms->gic, "revision", 3);
    qdev_prop_set_uint32(kms->gic, "num-cpu", smp_cpus);
    qdev_prop_set_uint32(kms->gic, "num-irq", K706_NUM_SPIS + GIC_INTERNAL);
    qdev_prop_set_bit(kms->gic, "has-security-extensions", kms->el3);
    redist_region_count = qlist_new();
    qlist_append_int(redist_region_count, smp_cpus);
    qdev_prop_set_array(kms->gic, "redist-region-count", redist_region_count);
    object_property_set_link(OBJECT(kms->gic), "sysmem", OBJECT(sysmem),
                             &error_fatal);
    gicbus = SYS_BUS_DEVICE(kms->gic);
    sysbus_realize_and_unref(gicbus, &error_fatal);
    sysbus_mmio_map(gicbus, 0, K706_GICD);
    sysbus_mmio_map(gicbus, 1, K706_GICR);
    return gicbus;
}

static void k706_create_gic(K706MachineState *kms, MemoryRegion *sysmem)
{
    unsigned int smp_cpus = MACHINE(kms)->smp.cpus;
    SysBusDevice *gicbus;
    unsigned int i;

    gicbus = kms->gic_version == 2 ? k706_create_gicv2_device(kms)
                                   : k706_create_gicv3_device(kms, sysmem);

    for (i = 0; i < smp_cpus; i++) {
        DeviceState *cpudev = DEVICE(qemu_get_cpu(i));
        int intidbase = K706_NUM_SPIS + i * GIC_INTERNAL;
        const int timer_irq[] = {
            [GTIMER_PHYS] = ARCH_TIMER_NS_EL1_IRQ,
            [GTIMER_VIRT] = ARCH_TIMER_VIRT_IRQ,
            [GTIMER_HYP]  = ARCH_TIMER_NS_EL2_IRQ,
            [GTIMER_SEC]  = ARCH_TIMER_S_EL1_IRQ,
            [GTIMER_HYPVIRT] = ARCH_TIMER_NS_EL2_VIRT_IRQ,
            [GTIMER_S_EL2_PHYS] = ARCH_TIMER_S_EL2_IRQ,
            [GTIMER_S_EL2_VIRT] = ARCH_TIMER_S_EL2_VIRT_IRQ,
        };
        int irq;

        for (irq = 0; irq < ARRAY_SIZE(timer_irq); irq++) {
            qdev_connect_gpio_out(cpudev, irq,
                                  qdev_get_gpio_in(kms->gic,
                                                   intidbase + timer_irq[irq]));
        }
        if (kms->gic_version == 3) {
            /* GICv3 CPU interface only: no such signal on a GICv2 */
            qdev_connect_gpio_out_named(cpudev, "gicv3-maintenance-interrupt", 0,
                                        qdev_get_gpio_in(kms->gic,
                                                         intidbase + ARCH_GIC_MAINT_IRQ));
        }
        qdev_connect_gpio_out_named(cpudev, "pmu-interrupt", 0,
                                    qdev_get_gpio_in(kms->gic,
                                                     intidbase + VIRTUAL_PMU_IRQ));
        sysbus_connect_irq(gicbus, i, qdev_get_gpio_in(cpudev, ARM_CPU_IRQ));
        sysbus_connect_irq(gicbus, i + smp_cpus,
                           qdev_get_gpio_in(cpudev, ARM_CPU_FIQ));
        sysbus_connect_irq(gicbus, i + 2 * smp_cpus,
                           qdev_get_gpio_in(cpudev, ARM_CPU_VIRQ));
        sysbus_connect_irq(gicbus, i + 3 * smp_cpus,
                           qdev_get_gpio_in(cpudev, ARM_CPU_VFIQ));
    }
}

static void k706_create_sprd_uart(K706MachineState *kms, hwaddr base, int spi,
                                  Chardev *chr)
{
    DeviceState *dev = qdev_new(TYPE_SPRD_UART);
    int port = (base - K706_UART0) >> 20;

    if (kms->ap_clocks) {
        static const char *const names[] = { "uart0", "uart1", "uart2" };

        qdev_connect_clock_in(dev, "ap-uart",
                              qdev_get_clock_out(kms->ap_clocks, names[port]));
    }
    qdev_prop_set_chr(dev, "chardev", chr);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, base);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, qdev_get_gpio_in(kms->gic, spi));
    if (kms->ap_controller) {
        qdev_connect_gpio_out_named(kms->ap_controller, "uart-gate", port,
                                    qdev_get_gpio_in_named(dev, "ap-control", 0));
        qdev_connect_gpio_out_named(kms->ap_controller, "uart-reset", port,
                                    qdev_get_gpio_in_named(dev, "ap-control", 1));
    }
}

/*
 * Testbench input UART (touch-bridge=on): the model's input bridge turns the
 * pointer and keyboard of the QEMU window into packets on its receive side.
 * The original K706 has an I2C touch controller instead, which has no model.
 */
static void k706_create_touch_bridge(K706MachineState *kms)
{
    DeviceState *dev = qdev_new(TYPE_SPRD_UART);

    qdev_prop_set_bit(dev, "input-bridge", true);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, K706_UART_BRIDGE);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                       qdev_get_gpio_in(kms->gic, K706_SPI_UART_BRIDGE));
}

/* ADI controller at its original address with the SC2730 PMIC (pmic-reset=on). */
static void k706_create_adi(void)
{
    DeviceState *dev = qdev_new(TYPE_SPRD_ADI);

    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, K706_ADI);
}

/*
 * AON free-running counters. The original kernel's sprd_systimer_init maps them
 * with of_iomap even though their nodes carry no platform driver.
 */
static void k706_create_systimer(hwaddr base, uint32_t freq_hz, bool wide)
{
    DeviceState *dev = qdev_new(TYPE_SPRD_SYSTIMER);

    qdev_prop_set_uint32(dev, "frequency", freq_hz);
    qdev_prop_set_bit(dev, "wide", wide);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, base);
}

/*
 * Global register blocks reached through syscon regmaps; only the registers
 * with a rule have behaviour, every other register is logged storage.
 */
static DeviceState *k706_create_glb(hwaddr base, uint32_t size, const char *label,
                                    bool mm_power_domain, unsigned cpu_domains)
{
    DeviceState *dev = qdev_new(TYPE_SPRD_GLB);

    qdev_prop_set_string(dev, "label", label);
    qdev_prop_set_uint32(dev, "size", size);
    if (mm_power_domain) {
        qdev_prop_set_uint32(dev, "pd-ctrl", K706_PD_MM_CTRL);
        qdev_prop_set_uint32(dev, "pd-force", K706_PD_MM_FORCE);
        qdev_prop_set_uint32(dev, "pd-status", K706_PD_MM_STATUS);
        qdev_prop_set_uint32(dev, "pd-status-mask", K706_PD_MM_STATUS_MASK);
        qdev_prop_set_uint32(dev, "pd-ctrl-reset", K706_PD_MM_FORCE);
    }
    qdev_prop_set_uint32(dev, "cpu-domains", cpu_domains);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, base);
    return dev;
}

/*
 * chain=on: the PMU switches a CPU on or off. It starts in EL3 at the reset vector
 * that SML wrote in the secure AON registers (RVBARADDRn, address / 4).
 */
static void k706_cpu_power(void *opaque, int n, int level)
{
    K706MachineState *kms = opaque;
    uint64_t mpidr = K706_MPIDR_MT | (uint64_t)n << 8;

    if (n >= MACHINE(kms)->smp.cpus) {
        qemu_log_mask(LOG_UNIMP, "k706: CPU %d does not exist here (-smp)\n", n);
    } else if (level) {
        uint32_t vector = address_space_ldl_le(&address_space_memory,
                                               K706_AON_SEC + K706_RVBARADDR0 + 4 * n,
                                               MEMTXATTRS_UNSPECIFIED, NULL);

        /* The core comes out of reset, its power-down request with it. */
        memset(kms->imp_regs[n], 0, sizeof(kms->imp_regs[n]));
        arm_set_cpu_on(mpidr, (uint64_t)vector << 2, 0, 3, true);
    } else {
        arm_set_cpu_off(mpidr);
    }
}

/*
 * Display path of the original kernel: DPU (with its MMU and the GSP engine in
 * the same window) and the DSI host. The panel itself has no model.
 */
static void k706_create_display(K706MachineState *kms, MemoryRegion *sysmem)
{
    DeviceState *dpu = qdev_new(TYPE_SPRD_DPU);
    DeviceState *dsi = qdev_new(TYPE_SPRD_DSI);

    qdev_prop_set_uint32(dpu, "dpi-clock-hz", K706_DPI_CLOCK_HZ);
    object_property_set_link(OBJECT(dpu), "memory", OBJECT(sysmem), &error_fatal);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dpu), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dpu), 0, K706_DPU);
    sysbus_connect_irq(SYS_BUS_DEVICE(dpu), 0, qdev_get_gpio_in(kms->gic, K706_SPI_DPU));
    sysbus_connect_irq(SYS_BUS_DEVICE(dpu), 1, qdev_get_gpio_in(kms->gic, K706_SPI_GSP));

    qdev_prop_set_bit(dsi, "link-status", kms->chain);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dsi), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dsi), 0, K706_DSI);
    sysbus_connect_irq(SYS_BUS_DEVICE(dsi), 0, qdev_get_gpio_in(kms->gic, K706_SPI_DSI0));
    sysbus_connect_irq(SYS_BUS_DEVICE(dsi), 1, qdev_get_gpio_in(kms->gic, K706_SPI_DSI1));
}

/* Registers that only keep their value. */
typedef struct K706Latch {
    hwaddr base;
    uint32_t size;
    const char *label;
    uint32_t alias_step;        /* set and clear aliases, one and two steps away */
    const char *handoff;        /* words that are not zero when SPL starts */
    bool bytes;                 /* accesses of 8 and 16 bits */
} K706Latch;

static void k706_create_latch(const K706Latch *latch)
{
    DeviceState *dev = qdev_new("k706-word-latch");

    qdev_prop_set_string(dev, "label", latch->label);
    qdev_prop_set_uint32(dev, "size", latch->size);
    qdev_prop_set_uint32(dev, "alias-step", latch->alias_step);
    qdev_prop_set_bit(dev, "bytes", latch->bytes);
    if (latch->handoff) {
        qdev_prop_set_string(dev, "handoff", latch->handoff);
    }
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, latch->base);
}

/* One AP I2C port with its clock gate and reset; returns its bus. */
static I2CBus *k706_create_i2c(K706MachineState *kms, unsigned port)
{
    g_autofree char *type = g_strdup_printf("k706-i2c%u", port);
    g_autofree char *control = g_strdup_printf("i2c%u-control", port);
    DeviceState *dev = sysbus_create_simple(type, K706_I2C0 + port * MiB,
                                            qdev_get_gpio_in(kms->gic, K706_SPI_I2C0 + port));

    for (int line = 0; line < 2; line++) {
        qdev_connect_gpio_out_named(kms->ap_controller, control, line,
                                    qdev_get_gpio_in_named(dev, "ap-control", line));
    }
    return I2C_BUS(qdev_get_child_bus(dev, type));
}

/* Trace components listed by the original device tree, Arm part numbers. */
static void k706_create_coresight(void)
{
    enum { FUNNEL = 0x908, TRACE_MEMORY = 0x961, ETM_A55 = 0xd05, ETM_A75 = 0xd0a };
    static const struct {
        hwaddr base;
        uint32_t part;
        uint32_t device_id;     /* trace memory: 0 buffer (ETB), 0x80 FIFO (ETF) */
    } components[] = {
        { 0x3c002000, FUNNEL }, { 0x3c003000, TRACE_MEMORY, 0 },
        { 0x3e001000, FUNNEL }, { 0x3e002000, TRACE_MEMORY, 0x80 },
        { 0x3e003000, TRACE_MEMORY, 0x80 },
        { 0x3e004000, FUNNEL }, { 0x3e005000, FUNNEL },
        { 0x3f040000, ETM_A55 }, { 0x3f140000, ETM_A55 }, { 0x3f240000, ETM_A55 },
        { 0x3f340000, ETM_A55 }, { 0x3f440000, ETM_A55 }, { 0x3f540000, ETM_A55 },
        { 0x3f640000, ETM_A75 }, { 0x3f740000, ETM_A75 },
    };

    for (unsigned i = 0; i < ARRAY_SIZE(components); i++) {
        DeviceState *dev = qdev_new("k706-coresight");

        qdev_prop_set_uint32(dev, "part", components[i].part);
        qdev_prop_set_uint32(dev, "device-id", components[i].device_id);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, components[i].base);
    }
}

/*
 * What the original kernel uses on its way to the eMMC and the loaders do not: the
 * other I2C ports, the mailbox, the temperature sensors, the watchdog, the trace
 * components and two empty card slots.
 */
static void k706_create_kernel_devices(K706MachineState *kms)
{
    static const struct {
        hwaddr base;
        int spi;
        uint8_t dll_count;
    } slots[] = {
        { K706_SDHC_CARD, K706_SPI_SDHC_CARD, 0 },
        { K706_SDHC_WLAN, K706_SPI_SDHC_WLAN, K706_WLAN_DLL_COUNT },
    };
    static const hwaddr eic_banks[] = { 0x32020000, 0x32030000, 0x32230000, 0x32270000 };
    DeviceState *eic = qdev_new("sprd-eic");
    DeviceState *hw_i2c = qdev_new("k706-hw-i2c5");
    MemoryRegion *pm_ram = g_new0(MemoryRegion, 1);
    I2CBus *touch_bus;

    /* Android loads the firmware of that processor here. Nothing executes it. */
    memory_region_init_ram(pm_ram, NULL, "k706.pm-ram", K706_PM_RAM_SIZE, &error_fatal);
    memory_region_add_subregion(get_system_memory(), K706_PM_RAM, pm_ram);
    sysbus_create_simple("sprd-dma", K706_DMA, qdev_get_gpio_in(kms->gic, K706_SPI_DMA));

    k706_create_i2c(kms, 1);
    k706_create_i2c(kms, 2);
    touch_bus = k706_create_i2c(kms, 3);
    i2c_slave_create_simple(touch_bus, "k706-gt911", 0x5d);

    qdev_prop_set_bit(hw_i2c, "channels", true);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(hw_i2c), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(hw_i2c), 0, K706_HW_I2C5);
    sysbus_connect_irq(SYS_BUS_DEVICE(hw_i2c), 0,
                       qdev_get_gpio_in(kms->gic, K706_SPI_HW_I2C5));
    i2c_slave_create_simple(I2C_BUS(qdev_get_child_bus(hw_i2c, "k706-i2c5")),
                            "k706-i2c5-id", 0x60);

    sysbus_create_varargs("sprd-mailbox", K706_MAILBOX,
                          qdev_get_gpio_in(kms->gic, K706_SPI_MAILBOX),
                          qdev_get_gpio_in(kms->gic, K706_SPI_MAILBOX + 1),
                          qdev_get_gpio_in(kms->gic, K706_SPI_MAILBOX + 2), NULL);
    sysbus_create_simple("sprd-hwspinlock", K706_HWSPINLOCK, NULL);
    qdev_connect_gpio_out_named(kms->aon_controller, "gpio-irq", 0,
                                qdev_get_gpio_in(kms->gic, K706_SPI_GPIO));
    /* No memory card in the slot: its detect line is active low in the device tree. */
    qdev_prop_set_uint32(eic, "known-sync", BIT(K706_EIC_CARD_DETECT));
    qdev_prop_set_uint32(eic, "high-sync", BIT(K706_EIC_CARD_DETECT));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(eic), &error_fatal);
    for (unsigned i = 0; i < ARRAY_SIZE(eic_banks); i++) {
        sysbus_mmio_map(SYS_BUS_DEVICE(eic), i, eic_banks[i]);
    }
    sysbus_connect_irq(SYS_BUS_DEVICE(eic), 0, qdev_get_gpio_in(kms->gic, K706_SPI_EIC));

    for (unsigned i = 0; i < 3; i++) {
        sysbus_create_simple("sprd-thermal", K706_THERMAL + i * 0x10000, NULL);
    }
    sysbus_create_simple("sprd-wdt", K706_WATCHDOG,
                         qdev_get_gpio_in(kms->gic, K706_SPI_WATCHDOG));
    k706_create_coresight();
    for (unsigned i = 0; i < ARRAY_SIZE(slots); i++) {
        DeviceState *sdhc = qdev_new(TYPE_SPRD_SDHC_R11);
        SysBusDevice *bus = SYS_BUS_DEVICE(sdhc);

        qdev_prop_set_uint8(sdhc, "dll-count", slots[i].dll_count);
        sysbus_realize_and_unref(bus, &error_fatal);
        sysbus_mmio_map(bus, 0, slots[i].base);
        sysbus_mmio_map(bus, 1, slots[i].base + 0x200);
        sysbus_connect_irq(bus, 0, qdev_get_gpio_in(kms->gic, slots[i].spi));
    }
}

/*
 * Firewall. With the original loaders the rules come from them; a machine that
 * starts a kernel directly can close the same DRAM from reset (tee-guard=on).
 */
static DeviceState *k706_create_firewall(bool chain)
{
    DeviceState *dev = qdev_new("k706-firewall");

    qdev_prop_set_string(dev, "label", "firewall");
    qdev_prop_set_uint32(dev, "size", 0x10000);
    qdev_prop_set_bit(dev, "gated", chain);
    object_property_set_link(OBJECT(dev), "memory", OBJECT(get_system_memory()),
                             &error_abort);
    if (!chain) {
        qdev_prop_set_uint32(dev, "first", K706_TEE_FIRST_PAGE);
        qdev_prop_set_uint32(dev, "last", K706_TEE_LAST_PAGE);
    }
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    if (chain) {
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, K706_FIREWALL);
    }
    return dev;
}

static DeviceState *k706_create_timer(hwaddr base, const char *label, qemu_irq irq)
{
    DeviceState *dev = qdev_new("sprd-timer");

    qdev_prop_set_string(dev, "label", label);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, base);
    if (irq) {
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, irq);
    }
    return dev;
}

/*
 * Secure-world devices of the original boot chain (chain=on). The interrupt of
 * the cryptographic engine is the one TrustOS registers: INTID 54.
 */
static void k706_create_chain_devices(K706MachineState *kms, MemoryRegion *secure_sysmem)
{
    /*
     * Configured by the original loaders and kernel; no effect here. The PLL words
     * are not in any backup. These give the rates that all six kernel logs of the
     * radio print (256, 307.2 and 384 MHz from TWPLL, 409.6 MHz from LPLL, 390 MHz
     * from RPLL), in the encoding of the public driver drivers/clk/sprd/pll.c. The
     * other PLLs have left no trace in the logs and read zero.
     *
     * The legacy USB latch remains the default. Only recovery-usb opts into a
     * host controller, using the original interrupt and address, not an extra bus.
     */
    static const K706Latch latches[] = {
        { 0x20200000, 0x1000, "ap-clk" },
        { 0x32080000, 0x1000, "aon-clk" },
        { 0x62100000, 0x1000, "mm-clk" },
        { 0x60100000, 0x1000, "gpu-apb", 0x1000 },
        { 0x60110000, 0x1000, "gpu-dvfs", 0x1000 },
        { 0x32310000, 0x10, "ap-intc0", 0x1000 },
        { 0x32320000, 0x10, "ap-intc1", 0x1000 },
        { 0x32330000, 0x10, "ap-intc2", 0x1000 },
        { 0x32340000, 0x10, "ap-intc3", 0x1000 },
        { 0x32350000, 0x10, "ap-intc4", 0x1000 },
        { 0x32360000, 0x10, "ap-intc5", 0x1000 },
        { 0x32390000, 0x1000, "analog-g0", 0x1000 },
        { 0x323a0000, 0x1000, "analog-g1", 0x1000 },
        { 0x323b0000, 0x1000, "analog-g2", 0x1000 },
        { 0x323c0000, 0x1000, "analog-g3", 0x1000, "0x00=3:0x04=0x0f000000:0x08=0x2000" },
        { 0x323d0000, 0x1000, "analog-g4", 0x1000 },
        { 0x323e0000, 0x1000, "analog-gc", 0x1000,
          "0x00=3:0x04=0x1d89d89e:0x18=3:0x1c=0x17a17a18" },
        { 0x323f0000, 0x1000, "analog-g10", 0x1000 },
        { 0x322a0000, 0x1000, "top-dvfs", 0x1000 },
        { 0x322a8000, 0x1000, "cpu-dvfs" },
        { 0x71700000, 0x1000, "ap-dvfs" },
        { 0x3350d000, 0x100, "audio-apb", 0x100 },
        { 0x335e0000, 0x100, "audio-ahb", 0x100 },
        { 0x33750000, 0x1000, "audio-codec" },
    };
    DeviceState *aon = sysbus_create_simple("k706-aon-sec", K706_AON_SEC, NULL);
    DeviceState *timer = k706_create_timer(K706_SEC_TIMER, "secure", NULL);
    DeviceState *timer0 = k706_create_timer(K706_AON_TIMER, "aon0",
                                            qdev_get_gpio_in(kms->gic, K706_SPI_AON_TIMER0));
    DeviceState *timer1 = k706_create_timer(K706_AON_TIMER + 0x20, "aon1", NULL);
    DeviceState *gate = qdev_new(TYPE_SPLIT_IRQ);
    DeviceState *efuse = sysbus_create_simple("sprd-sec-efuse", K706_SEC_EFUSE, NULL);
    DeviceState *firewall = k706_create_firewall(true);
    DeviceState *ce = qdev_new("sprd-ce");

    object_property_set_link(OBJECT(ce), "efuse", OBJECT(efuse), &error_fatal);
    /* It verifies TrustOS after the firewall has closed that memory. */
    object_property_set_link(OBJECT(ce), "memory", OBJECT(secure_sysmem), &error_fatal);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(ce), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(ce), 0, K706_CE);
    sysbus_connect_irq(SYS_BUS_DEVICE(ce), 0, qdev_get_gpio_in(kms->gic, K706_SPI_CE));
    qdev_connect_gpio_out_named(aon, "gate", 0, qdev_get_gpio_in_named(firewall, "gate", 0));
    qdev_connect_gpio_out_named(aon, "gate", 1, qdev_get_gpio_in_named(timer, "gate", 0));
    qdev_connect_gpio_out_named(aon, "gate", 2, qdev_get_gpio_in_named(efuse, "gate", 1));
    qdev_connect_gpio_out_named(kms->aon_controller, "efuse-gate", 0,
                                qdev_get_gpio_in_named(efuse, "gate", 0));
    for (int line = 0; line < 2; line++) {
        qdev_connect_gpio_out_named(kms->ap_controller, "ce-control", line,
                                    qdev_get_gpio_in_named(ce, "ap-control", line));
    }
    qdev_prop_set_uint32(gate, "num-lines", 2);
    qdev_realize_and_unref(gate, NULL, &error_fatal);
    qdev_connect_gpio_out(gate, 0, qdev_get_gpio_in_named(timer0, "gate", 0));
    qdev_connect_gpio_out(gate, 1, qdev_get_gpio_in_named(timer1, "gate", 0));
    qdev_connect_gpio_out_named(kms->aon_controller, "timer-gate", 0,
                                qdev_get_gpio_in(gate, 0));
    for (unsigned i = 0; i < ARRAY_SIZE(latches); i++) {
        k706_create_latch(&latches[i]);
    }
    if (kms->recovery_usb) {
        sysbus_create_simple("sprd-musb", K706_MUSB,
                             qdev_get_gpio_in(kms->gic, K706_SPI_MUSB));
    } else {
        static const K706Latch usb = { K706_MUSB, 0x2000, "usb", .bytes = true };

        k706_create_latch(&usb);
    }
    /*
     * The Mali-G52 has no model. Its registers read zero, so the original driver finds
     * no GPU that it knows and gives up instead of stopping the kernel.
     */
    create_unimplemented_device("mali-g52", K706_GPU, K706_GPU_SIZE);
    k706_create_kernel_devices(kms);
}

static void k706_create_emmc(K706MachineState *kms, MemoryRegion *secure_sysmem)
{
    DeviceState *sdhc = qdev_new(TYPE_SPRD_SDHC_R11);
    SysBusDevice *bus = SYS_BUS_DEVICE(sdhc);
    DriveInfo *di = drive_get(IF_SD, 0, 0);

    if (kms->ap_clocks) {
        qdev_connect_clock_in(sdhc, "emmc-2x",
                              qdev_get_clock_out(kms->ap_clocks, "emmc-2x"));
    }
    if (kms->chain) {
        /*
         * The original SPL copies TrustOS with this DMA after the firewall has closed
         * the memory to non-secure masters, so on the radio it is a secure master.
         */
        object_property_set_link(OBJECT(sdhc), "dma", OBJECT(secure_sysmem), &error_fatal);
        qdev_prop_set_uint8(sdhc, "dll-count", K706_EMMC_DLL_COUNT);
    }
    sysbus_realize_and_unref(bus, &error_fatal);
    sysbus_mmio_map(bus, 0, K706_SDHC_EMMC);
    sysbus_mmio_map(bus, 1, K706_SDHC_VENDOR);
    sysbus_connect_irq(bus, 0, qdev_get_gpio_in(kms->gic, K706_SPI_SDHC_EMMC));

    if (di) {
        DeviceState *card = qdev_new(TYPE_EMMC);

        qdev_prop_set_drive_err(card, "drive", blk_by_legacy_dinfo(di),
                                &error_fatal);
        qdev_prop_set_uint64(card, "boot-partition-size", K706_EMMC_BOOT_PART);
        if (kms->chain) {
            qdev_prop_set_bit(card, "k706-card", true);
        }
        di = drive_get(IF_SD, 0, 1);
        if (di) {
            /* Optional second image: RPMB partition with its key and counter. */
            qdev_prop_set_uint64(card, "rpmb-partition-size", K706_EMMC_RPMB_PART);
            qdev_prop_set_drive_err(card, "rpmb-drive", blk_by_legacy_dinfo(di),
                                    &error_fatal);
        }
        qdev_realize_and_unref(card, qdev_get_child_bus(sdhc, "sd-bus"),
                               &error_fatal);
    }
}

static void k706_create_secure_devices(MemoryRegion *secure_sysmem,
                                       const char *firmware)
{
    MemoryRegion *rom = g_new(MemoryRegion, 1);
    MemoryRegion *ram = g_new(MemoryRegion, 1);
    DeviceState *uart, *gpio, *pwr;
    char *fname;

    memory_region_init_rom(rom, NULL, "k706.secure-rom", K706_SECURE_ROM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(secure_sysmem, K706_SECURE_ROM, rom);
    if (!firmware) {
        error_report("k706: an EL3 firmware image is required (-bios)");
        exit(1);
    }
    fname = qemu_find_file(QEMU_FILE_TYPE_BIOS, firmware);
    if (!fname || load_image_mr(fname, rom) < 0) {
        error_report("k706: could not load EL3 firmware '%s'", firmware);
        exit(1);
    }
    g_free(fname);

    memory_region_init_ram(ram, NULL, "k706.secure-ram", K706_SECURE_RAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(secure_sysmem, K706_SECURE_RAM, ram);

    uart = qdev_new(TYPE_PL011);
    qdev_prop_set_chr(uart, "chardev", serial_hd(2));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(uart), &error_fatal);
    memory_region_add_subregion(secure_sysmem, K706_SECURE_UART,
                                sysbus_mmio_get_region(SYS_BUS_DEVICE(uart), 0));

    gpio = qdev_new("pl061");
    /*
     * The power lines idle low, as on QEMU's virt machine: pull every pin down.
     * With the PL061 default pull-ups the reset hold drives pin 0 (power off)
     * high, so QEMU stops at once unless -no-shutdown is given, and a later
     * request of the EL3 firmware (PSCI SYSTEM_OFF / SYSTEM_RESET through this
     * GPIO) is no edge and is lost (K706 NEXT known issue 56).
     */
    qdev_prop_set_uint8(gpio, "pullups", 0);
    qdev_prop_set_uint8(gpio, "pulldowns", 0xff);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(gpio), &error_fatal);
    memory_region_add_subregion(secure_sysmem, K706_SECURE_GPIO,
                                sysbus_mmio_get_region(SYS_BUS_DEVICE(gpio), 0));
    pwr = sysbus_create_simple("gpio-pwr", -1, NULL);
    qdev_connect_gpio_out(gpio, 0, qdev_get_gpio_in_named(pwr, "shutdown", 0));
    qdev_connect_gpio_out(gpio, 1, qdev_get_gpio_in_named(pwr, "reset", 0));
}

/*
 * Implementation-defined Cortex-A55 r2p0 registers that the original SML writes
 * and QEMU's CPU model lacks (Arm Cortex-A55 and DSU technical reference
 * manuals). They hold what the firmware wrote: core and cluster power-down
 * requests, and the instruction patch registers of erratum 1221012, whose
 * effect (a barrier added to some instructions) has no counterpart in TCG.
 */
#define K706_CPUPWRCTLR         4       /* slot below */
#define K706_CORE_PWRDN_EN      BIT(0)

static unsigned k706_imp_slot(const ARMCPRegInfo *ri)
{
    if (ri->crm == 8) {
        return ri->opc2;                /* CPUPSELR, CPUPCR, CPUPOR, CPUPMR */
    }
    return ri->crm == 2 ? 4 : ri->opc2; /* CPUPWRCTLR, CLUSTERPWRCTLR, CLUSTERPWRDN */
}

static uint64_t *k706_imp_reg(CPUARMState *env, const ARMCPRegInfo *ri)
{
    K706MachineState *kms = K706_MACHINE(qdev_get_machine());

    return &kms->imp_regs[env_cpu(env)->cpu_index][k706_imp_slot(ri)];
}

static uint64_t k706_imp_read(CPUARMState *env, const ARMCPRegInfo *ri)
{
    return *k706_imp_reg(env, ri);
}

static void k706_imp_write(CPUARMState *env, const ARMCPRegInfo *ri, uint64_t value)
{
    *k706_imp_reg(env, ri) = value;
}

#define K706_IMP_REG(NAME, OPC1, CRM, OPC2, ACCESS)                            \
    { .name = NAME, .state = ARM_CP_STATE_AA64, .opc0 = 3, .opc1 = OPC1,       \
      .crn = 15, .crm = CRM, .opc2 = OPC2, .access = ACCESS,                   \
      .type = ARM_CP_NO_RAW, .readfn = k706_imp_read, .writefn = k706_imp_write }

static const ARMCPRegInfo k706_imp_cp_reginfo[] = {
    K706_IMP_REG("CPUPWRCTLR_EL1", 0, 2, 7, PL1_RW),
    K706_IMP_REG("CLUSTERPWRCTLR_EL1", 0, 3, 5, PL1_RW),
    K706_IMP_REG("CLUSTERPWRDN_EL1", 0, 3, 6, PL1_RW),
    K706_IMP_REG("CPUPSELR_EL3", 6, 8, 0, PL3_RW),
    K706_IMP_REG("CPUPCR_EL3", 6, 8, 1, PL3_RW),
    K706_IMP_REG("CPUPOR_EL3", 6, 8, 2, PL3_RW),
    K706_IMP_REG("CPUPMR_EL3", 6, 8, 3, PL3_RW),
    /*
     * Architectural, but missing in QEMU 11.1.4: a debugger asks here that the core
     * keeps its power. SML clears it before a power-down; there is no debugger.
     */
    { .name = "DBGPRCR_EL1", .state = ARM_CP_STATE_AA64, .opc0 = 2, .opc1 = 0,
      .crn = 1, .crm = 4, .opc2 = 4, .access = PL1_RW, .type = ARM_CP_CONST,
      .resetvalue = 0 },
};

/* A core that has asked for it loses its power in WFI, if the PMU is prepared. */
static bool k706_wfi(ARMCPU *cpu)
{
    K706MachineState *kms = K706_MACHINE(qdev_get_machine());
    int n = CPU(cpu)->cpu_index;

    return (kms->imp_regs[n][K706_CPUPWRCTLR] & K706_CORE_PWRDN_EN) &&
           sprd_glb_cpu_sleep(SPRD_GLB(kms->pmu), n);
}

static const VMStateDescription vmstate_k706_imp = {
    .name = "k706-imp-regs",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT64_2DARRAY(imp_regs, K706MachineState, K706_MAX_CPUS, K706_IMP_REGS),
        VMSTATE_END_OF_LIST()
    }
};

/*
 * el3=off: CPU 0 enters the kernel as the arm64 boot protocol requires (EL1,
 * MMU off, x0 = DTB, x1-x3 = 0), the same state the authored EL3 firmware
 * leaves; the other CPUs stay powered off until PSCI CPU_ON.
 */
static void k706_el1_reset(void *opaque)
{
    K706MachineState *kms = opaque;
    CPUState *cs = qemu_get_cpu(0);
    ARMCPU *cpu = ARM_CPU(cs);

    cpu_reset(cs);
    cpu->env.xregs[0] = kms->dtb_addr;
    cpu->env.xregs[1] = 0;
    cpu->env.xregs[2] = 0;
    cpu->env.xregs[3] = 0;
    cpu_set_pc(cs, kms->kernel_entry);
}

static void k706_init(MachineState *machine)
{
    K706MachineState *kms = K706_MACHINE(machine);
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *secure_sysmem = g_new(MemoryRegion, 1);
    DeviceState *pmu;
    unsigned int n;

    if (machine->ram_size > K706_DRAM_MAX) {
        error_report("k706: at most 0x%llx bytes of DRAM (original memory node)",
                     (unsigned long long)K706_DRAM_MAX);
        exit(1);
    }

    if (kms->recovery_usb && (!kms->chain || !(tcg_enabled() || qtest_enabled()))) {
        error_report("k706: recovery-usb requires chain=on and TCG or qtest");
        exit(EXIT_FAILURE);
    }
    if (kms->hw_i2c5 &&
        (kms->chain || kms->v3_regs || kms->el3 || kms->gic_version != 3 ||
         !(tcg_enabled() || qtest_enabled()))) {
        error_report("k706: hw-i2c5 requires direct TCG/qtest, el3=off, "
                     "gic-version=3, no chain or v3-regs");
        exit(1);
    }
    if (kms->emmc_clocks &&
        (!kms->ap_apb || kms->chain || kms->v3_regs || kms->el3 ||
         kms->gic_version != 3 || !(tcg_enabled() || qtest_enabled()))) {
        error_report("k706: emmc-clocks requires direct TCG/qtest, el3=off, "
                     "gic-version=3, ap-apb=on, no chain or v3-regs");
        exit(1);
    }
    if (!kms->el3 && machine->firmware) {
        error_report("k706: el3=off runs no EL3 firmware; remove -bios");
        exit(1);
    }
    if (kms->v3pwm && !kms->v3gpio) {
        error_report("k706: v3pwm requires v3gpio=on");
        exit(1);
    }
    if (kms->chain) {
        /* The original loaders use all of these blocks. */
        kms->aon_gates = kms->apcputs0 = kms->ap_apb = true;
        kms->i2c0 = kms->i2c4 = kms->aon_tmr2 = kms->pin_trace = true;
        kms->v3gpio = kms->v3pwm = kms->pmic_reset = true;
    }
    if (kms->v3gpio && !kms->v3_regs && !kms->chain) {
        error_report("k706: v3gpio requires v3-regs=on");
        exit(1);
    }
    if (kms->v3_regs && !kms->aon_tmr2) {
        error_report("k706: v3-regs requires the timer lab");
        exit(1);
    }
    if (kms->pin_trace && !kms->aon_tmr2) {
        error_report("k706: pin-trace requires the TCG timer lab");
        exit(1);
    }
    if (kms->aon_tmr2 && (!kms->aon_gates || kvm_enabled())) {
        error_report("k706: aon-tmr2 needs aon-gates=on; no KVM");
        exit(1);
    }
    if (kms->apcputs0 && (!kms->aon_gates || !(tcg_enabled() || qtest_enabled()))) {
        error_report("k706: apcputs0 needs aon-gates=on and TCG");
        exit(1);
    }
    if (kms->chain && (!kms->el3 || machine->firmware || kms->gic_version != 3)) {
        error_report("k706: chain=on needs el3=on, gic-version=3 and no -bios");
        exit(1);
    }
    if (kms->chain && kms->v3_regs) {
        error_report("k706: chain=on has its own registers; no v3-regs");
        exit(1);
    }
    if ((kms->scout || kms->scout_force) && !kms->chain) {
        error_report("k706: scout needs chain=on");
        exit(1);
    }
    if (kms->tee_guard && kms->chain) {
        error_report("k706: with chain=on the original loaders program the firewall; "
                     "no tee-guard");
        exit(1);
    }
    if (kms->spl_scratch && (kms->el3 || !tcg_enabled())) {
        error_report("k706: spl-scratch needs el3=off and TCG");
        exit(1);
    }
    if (kms->el3 && !tcg_enabled() && !qtest_enabled()) {
        error_report("k706: hardware acceleration has no EL3; use el3=off");
        exit(1);
    }
    if (kms->gic_version == 2 && kms->el3) {
        /* the authored EL3 monitor programs the GICv3 secure interface */
        error_report("k706: gic-version=2 needs el3=off");
        exit(1);
    }
    if (kms->gic_version == 2 && machine->smp.cpus > K706_GICV2_MAX_CPUS) {
        error_report("k706: gic-version=2 supports at most %d CPUs",
                     K706_GICV2_MAX_CPUS);
        exit(1);
    }

    /* Secure view: system memory at low priority plus secure-only devices. */
    memory_region_init(secure_sysmem, OBJECT(machine), "k706.secure-memory",
                       UINT64_MAX);
    memory_region_add_subregion_overlap(secure_sysmem, 0, sysmem, -1);

    for (n = 0; n < machine->smp.cpus; n++) {
        Object *cpuobj = object_new(machine->cpu_type);

        /* The original SML finds the core number in Aff1 only with MPIDR.MT set. */
        object_property_set_int(cpuobj, "mp-affinity",
                                (kms->chain ? K706_MPIDR_MT : 0) | (uint64_t)n << 8,
                                &error_abort);
        if (object_property_find(cpuobj, "has_el3")) {
            object_property_set_bool(cpuobj, "has_el3", kms->el3, &error_fatal);
        }
        if (object_property_find(cpuobj, "has_el2")) {
            object_property_set_bool(cpuobj, "has_el2", kms->chain, &error_fatal);
        }
        if (tcg_enabled()) {
            object_property_set_int(cpuobj, "cntfrq", K706_CNTFRQ_HZ,
                                    &error_abort);
        }
        if (kms->chain && !strcmp(machine->cpu_type, ARM_CPU_TYPE_NAME("cortex-a55"))) {
            /* Revision in the radio's own kernel log (CPUs 6-7 there are A75 r3p1). */
            object_property_set_int(cpuobj, "midr", K706_A55_MIDR, &error_abort);
        }
        if (kvm_enabled() && object_property_find(cpuobj, "pmu")) {
            /* /pmu is disabled in the derived DTB; an uninitialised KVM PMU stops KVM_RUN */
            object_property_set_bool(cpuobj, "pmu", false, &error_fatal);
        }
        object_property_set_link(cpuobj, "memory", OBJECT(sysmem), &error_abort);
        if (kms->el3) {
            object_property_set_link(cpuobj, "secure-memory",
                                     OBJECT(secure_sysmem), &error_abort);
            if (kms->chain) {
                /* EL3 entry of the image that the mask ROM would start. */
                object_property_set_int(cpuobj, "rvbar", kms->kernel_entry,
                                        &error_abort);
                object_property_set_bool(cpuobj, "start-powered-off", n > 0,
                                         &error_abort);
            }
        } else {
            object_property_set_int(cpuobj, "psci-conduit",
                                    QEMU_PSCI_CONDUIT_SMC, &error_abort);
            object_property_set_bool(cpuobj, "start-powered-off", n > 0,
                                     &error_abort);
        }
        qdev_realize(DEVICE(cpuobj), NULL, &error_fatal);
        if (kms->chain) {
            define_arm_cp_regs(ARM_CPU(cpuobj), k706_imp_cp_reginfo);
            ARM_CPU(cpuobj)->wfi_hook = k706_wfi;
        }
        object_unref(cpuobj);
    }

    memory_region_add_subregion(sysmem, K706_DRAM, machine->ram);
    if (kms->chain) {
        /* The secure world sees all the DRAM, also what the firewall closes to others. */
        MemoryRegion *secure_dram = g_new0(MemoryRegion, 1);

        memory_region_init_alias(secure_dram, OBJECT(machine), "k706.secure-dram",
                                 machine->ram, 0, memory_region_size(machine->ram));
        memory_region_add_subregion_overlap(secure_sysmem, K706_DRAM, secure_dram, 0);
    }
    if (kms->tee_guard) {
        k706_create_firewall(false);
    }
    if (kms->chain) {
        /*
         * On-chip RAM at the reset address: SML puts the wake-up stub of the
         * CPUs at 0, the firewall list goes to 0x2000, SPL keeps the DRAM
         * capacity mirror at 0x3000 and runs at 0x5500 (its header says so).
         * The size of the real memory is not known.
         */
        MemoryRegion *onchip = g_new0(MemoryRegion, 1);

        memory_region_init_ram(onchip, NULL, "k706.onchip-ram",
                               K706_ONCHIP_RAM_SIZE, &error_fatal);
        memory_region_add_subregion(sysmem, 0, onchip);
    } else if (kms->el3) {
        k706_create_secure_devices(secure_sysmem, machine->firmware);
    } else {
        qemu_register_reset(k706_el1_reset, kms);
    }
    if (kms->spl_scratch) {
        /* SPL experiment only. Do not initialize the DDR descriptor here.
         * These windows back the two-word capacity mirror and code/BSS;
         * they are not a model of the BootROM or the complete on-chip RAM.
         */
        MemoryRegion *mirror = g_new0(MemoryRegion, 1);
        MemoryRegion *scratch = g_new0(MemoryRegion, 1);

        memory_region_init_ram(mirror, NULL, "k706.spl-mirror",
                               8, &error_fatal);
        memory_region_add_subregion(sysmem, 0x3000, mirror);
        memory_region_init_ram(scratch, NULL, "k706.spl-scratch",
                               64 * KiB, &error_fatal);
        memory_region_add_subregion(sysmem, 0xd000, scratch);
    }
    k706_create_gic(kms, sysmem);
    k706_create_systimer(K706_AON_SYSFRT, 32768, true);
    k706_create_systimer(K706_AON_SYST, 1000, false);
    if (kms->i2c0 && !kms->ap_apb) {
        error_report("k706: i2c0 needs ap-apb=on");
        exit(1);
    }
    if (kms->i2c4 && !kms->ap_apb) {
        error_report("k706: i2c4 needs ap-apb=on");
        exit(1);
    }
    if (kms->ap_apb) {
        kms->ap_controller = qdev_new("k706-ap-apb");
        /* The SPL and diagnostic Linux early console both use UART1. */
        qdev_prop_set_uint32(kms->ap_controller, "boot-eb",
                             (kms->chain || kms->emmc_clocks) ? K706_AP_UART1_EB : 0);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(kms->ap_controller), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(kms->ap_controller), 0, 0x71000000);
    }
    if (kms->hw_i2c5) {
        DeviceState *master = sysbus_create_simple("k706-hw-i2c5", K706_HW_I2C5,
            qdev_get_gpio_in(kms->gic, K706_SPI_HW_I2C5));
        I2CBus *bus = I2C_BUS(qdev_get_child_bus(master, "k706-i2c5"));

        /* Only 5-0060 has an observed reply. Do not invent one for 5-0062. */
        i2c_slave_create_simple(bus, "k706-i2c5-id", 0x60);
    }
    if (kms->i2c0) {
        k706_create_i2c(kms, 0);
    }
    if (kms->i2c4) {
        k706_create_i2c(kms, 4);
    }
    if (kms->aon_gates) {
        DeviceState *aon = qdev_new("k706-aon-gates");
        SysBusDevice *bus = SYS_BUS_DEVICE(aon);

        kms->aon_controller = aon;

        qdev_prop_set_bit(aon, "v3gpio-present", kms->v3gpio);
        qdev_prop_set_bit(aon, "tmr2-present", kms->aon_tmr2);
        qdev_prop_set_bit(aon, "ts0-present", kms->apcputs0);
        qdev_prop_set_uint32(aon, "ts0-rate", K706_CNTFRQ_HZ);
        qdev_prop_set_bit(aon, "documented-latch", kms->chain);
        if (kms->chain) {
            /* Open when SPL starts: SML uses the block and nobody opens it. */
            qdev_prop_set_bit(aon, "ts0-handoff", true);
        }
        sysbus_realize_and_unref(bus, &error_fatal);
        sysbus_mmio_map(bus, 0, 0x327d0000);
        if (kms->aon_tmr2) {
            sysbus_mmio_map(bus, 2, 0x32050040);
            if (kms->v3gpio) {
                sysbus_mmio_map(bus, 4, 0x32070000);
            }
            if (kms->v3pwm) {
                sysbus_mmio_map(bus, 5, 0x32080238);
                sysbus_mmio_map(bus, 6, 0x32260000);
            }
            if (kms->pin_trace) {
                sysbus_mmio_map(bus, 3, 0x32450000);
            }
        }
        if (kms->apcputs0) {
            sysbus_mmio_map(bus, 1, 0x32610000);
        }
    }
    if (kms->v3_regs) {
        DeviceState *regs = qdev_new("k706-v3-regs");
        sysbus_realize_and_unref(SYS_BUS_DEVICE(regs), &error_fatal);
    }
    pmu = k706_create_glb(K706_PMU_APB, K706_PMU_APB_SIZE, "pmu-apb", true,
                          kms->chain ? K706_MAX_CPUS : 0);
    if (kms->chain) {
        qemu_irq *cpu_power = qemu_allocate_irqs(k706_cpu_power, kms, K706_MAX_CPUS);

        kms->pmu = pmu;
        for (n = 0; n < K706_MAX_CPUS; n++) {
            qdev_connect_gpio_out_named(pmu, "cpu-power", n, cpu_power[n]);
        }
        for (n = 0; n < machine->smp.cpus; n++) {
            qdev_connect_gpio_out_named(kms->gic, "wake-request", n,
                                        qdev_get_gpio_in_named(pmu, "cpu-wake", n));
        }
    }
    k706_create_glb(K706_MM_AHB, K706_MM_AHB_SIZE, "mm-ahb", false, 0);
    k706_create_glb(K706_AP_AHB, K706_AP_AHB_SIZE, "ap-ahb", false, 0);
    if (!kms->v3pwm) {
        /* Android profiles: storage only. The V3 lab maps a checked model. */
        k706_create_glb(K706_AON_PWM, K706_AON_PWM_SIZE, "aon-pwm", false, 0);
    }
    if (kms->emmc_clocks) {
        DeviceState *clk = qdev_new("k706-emmc-clock");

        sysbus_realize_and_unref(SYS_BUS_DEVICE(clk), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(clk), 0, 0x323c0000); /* RPLL 0..2 */
        sysbus_mmio_map(SYS_BUS_DEVICE(clk), 1, 0x20200090); /* EMMC_2X */
        sysbus_mmio_map(SYS_BUS_DEVICE(clk), 2, 0x20200028); /* AP_UART0..2 */
        qdev_connect_gpio_out_named(kms->ap_controller, "emmc-eb", 0,
                                    qdev_get_gpio_in_named(clk, "emmc-eb", 0));
        kms->ap_clocks = clk;
    }
    k706_create_display(kms, sysmem);
    k706_create_sprd_uart(kms, K706_UART0, K706_SPI_UART0, serial_hd(0));
    k706_create_sprd_uart(kms, K706_UART1, K706_SPI_UART1, serial_hd(1));
    if (kms->ap_apb) {
        k706_create_sprd_uart(kms, 0x70200000, 4, serial_hd(3));
    }
    if (kms->touch_bridge) {
        k706_create_touch_bridge(kms);
    }
    if (kms->pmic_reset) {
        k706_create_adi();
    }
    if (kms->chain) {
        k706_create_chain_devices(kms, secure_sysmem);
        vmstate_register(NULL, 0, &vmstate_k706_imp, kms);
    }
    if (kms->scout) {
        DeviceState *dev = qdev_new("k706-scout");

        if (kms->scout_force) {
            qdev_prop_set_string(dev, "force", kms->scout_force);
        }
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev), 0, 0, -2000);
    }
    k706_create_emmc(kms, secure_sysmem);
}

static bool k706_get_touch_bridge(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->touch_bridge;
}

static void k706_set_touch_bridge(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->touch_bridge = value;
}

static bool k706_get_el3(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->el3;
}

static void k706_set_el3(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->el3 = value;
}

static void k706_get_gic_version(Object *obj, Visitor *v, const char *name,
                                 void *opaque, Error **errp)
{
    uint32_t value = K706_MACHINE(obj)->gic_version;

    visit_type_uint32(v, name, &value, errp);
}

static void k706_set_gic_version(Object *obj, Visitor *v, const char *name,
                                 void *opaque, Error **errp)
{
    uint32_t value;

    if (!visit_type_uint32(v, name, &value, errp)) {
        return;
    }
    if (value != 2 && value != 3) {
        error_setg(errp, "k706: gic-version must be 3 (default, original) or 2 "
                   "(experimental)");
        return;
    }
    K706_MACHINE(obj)->gic_version = value;
}

static bool k706_get_aon_gates(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->aon_gates;
}

static void k706_set_aon_gates(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->aon_gates = value;
}

static bool k706_get_chain(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->chain;
}

static void k706_set_chain(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->chain = value;
}

static bool k706_get_recovery_usb(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->recovery_usb;
}

static void k706_set_recovery_usb(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->recovery_usb = value;
}

static bool k706_get_tee_guard(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->tee_guard;
}

static void k706_set_tee_guard(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->tee_guard = value;
}

static bool k706_get_scout(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->scout;
}

static void k706_set_scout(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->scout = value;
}

static bool k706_get_pmic_reset(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->pmic_reset;
}

static void k706_set_pmic_reset(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->pmic_reset = value;
}

static char *k706_get_scout_force(Object *obj, Error **errp)
{
    return g_strdup(K706_MACHINE(obj)->scout_force);
}

static void k706_set_scout_force(Object *obj, const char *value, Error **errp)
{
    K706MachineState *kms = K706_MACHINE(obj);

    g_free(kms->scout_force);
    kms->scout_force = g_strdup(value);
}

static bool k706_get_v3gpio(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->v3gpio;
}

static void k706_set_v3gpio(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->v3gpio = value;
}

static bool k706_get_v3pwm(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->v3pwm;
}

static void k706_set_v3pwm(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->v3pwm = value;
}

static bool k706_get_v3_regs(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->v3_regs;
}

static void k706_set_v3_regs(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->v3_regs = value;
}

static bool k706_get_pin_trace(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->pin_trace;
}

static void k706_set_pin_trace(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->pin_trace = value;
}

static bool k706_get_aon_tmr2(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->aon_tmr2;
}

static void k706_set_aon_tmr2(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->aon_tmr2 = value;
}

static bool k706_get_apcputs0(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->apcputs0;
}

static void k706_set_apcputs0(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->apcputs0 = value;
}

static bool k706_get_emmc_clocks(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->emmc_clocks;
}

static void k706_set_emmc_clocks(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->emmc_clocks = value;
}

static bool k706_get_ap_apb(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->ap_apb;
}

static void k706_set_ap_apb(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->ap_apb = value;
}

static bool k706_get_hw_i2c5(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->hw_i2c5;
}

static void k706_set_hw_i2c5(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->hw_i2c5 = value;
}

static bool k706_get_i2c0(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->i2c0;
}

static bool k706_get_i2c4(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->i2c4;
}

static void k706_set_i2c0(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->i2c0 = value;
}

static void k706_set_i2c4(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->i2c4 = value;
}

static bool k706_get_spl_scratch(Object *obj, Error **errp)
{
    return K706_MACHINE(obj)->spl_scratch;
}

static void k706_set_spl_scratch(Object *obj, bool value, Error **errp)
{
    K706_MACHINE(obj)->spl_scratch = value;
}

static void k706_instance_init(Object *obj)
{
    K706MachineState *kms = K706_MACHINE(obj);

    kms->el3 = true;
    kms->gic_version = 3;
    kms->kernel_entry = K706_KERNEL_ENTRY;
    kms->dtb_addr = K706_DTB_ADDR;
    object_property_add_uint64_ptr(obj, "kernel-entry", &kms->kernel_entry,
                                   OBJ_PROP_FLAG_READWRITE);
    object_property_set_description(obj, "kernel-entry",
        "el3=off: address CPU 0 starts at (default 0x80080000)");
    object_property_add_uint64_ptr(obj, "dtb-addr", &kms->dtb_addr,
                                   OBJ_PROP_FLAG_READWRITE);
    object_property_set_description(obj, "dtb-addr",
        "el3=off: DTB address passed in x0 (default 0x83000000)");
}

static void k706_class_init(ObjectClass *oc, const void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);
    static const char * const valid_cpu_types[] = {
        ARM_CPU_TYPE_NAME("cortex-a55"),
        ARM_CPU_TYPE_NAME("cortex-a76"),
        ARM_CPU_TYPE_NAME("max"),
        ARM_CPU_TYPE_NAME("host"),
        NULL,
    };

    mc->desc = "ROCO K706 (UNISOC UMS512) testbench: original addresses, "
               "modelled devices only";
    mc->init = k706_init;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a55");
    mc->valid_cpu_types = valid_cpu_types;
    mc->max_cpus = K706_GICR_SIZE / GICV3_REDIST_SIZE;
    mc->default_cpus = 4;
    mc->default_ram_size = 2 * GiB;
    mc->default_ram_id = "k706.ram";
    mc->minimum_page_bits = 12;
    mc->block_default_type = IF_SD;
    mc->no_cdrom = 1;
    object_class_property_add_bool(oc, "spl-scratch", k706_get_spl_scratch,
                                   k706_set_spl_scratch);
    object_class_property_set_description(oc, "spl-scratch",
        "Experimental SPL code and DDR mirror RAM (TCG, el3=off)");
    object_class_property_add_bool(oc, "hw-i2c5", k706_get_hw_i2c5,
                                   k706_set_hw_i2c5);
    object_class_property_set_description(oc, "hw-i2c5",
        "AON ARM I2C5 master and observed 0x60 ID only (direct TCG/qtest)");
    object_class_property_add_bool(oc, "i2c0", k706_get_i2c0, k706_set_i2c0);
    object_class_property_set_description(oc, "i2c0",
        "SharkL5Pro I2C0 polling master; empty bus, requires ap-apb=on");
    object_class_property_add_bool(oc, "i2c4", k706_get_i2c4, k706_set_i2c4);
    object_class_property_set_description(oc, "i2c4",
        "SharkL5Pro I2C4 polling master; empty bus, requires ap-apb=on");
    object_class_property_add_bool(oc, "emmc-clocks", k706_get_emmc_clocks,
                                   k706_set_emmc_clocks);
    object_class_property_set_description(oc, "emmc-clocks",
        "RPLL and AP eMMC clock path for direct Linux TCG with ap-apb=on");
    object_class_property_add_bool(oc, "ap-apb", k706_get_ap_apb, k706_set_ap_apb);
    object_class_property_set_description(oc, "ap-apb",
        "AP EB/RST with UART0-2 gates and resets; synthetic all-off baseline");
    object_class_property_add_bool(oc, "chain", k706_get_chain, k706_set_chain);
    object_class_property_set_description(oc, "chain",
        "Original boot chain: CPU 0 enters EL3 at kernel-entry (SPL: 0x5700)");
    object_class_property_add_bool(oc, "recovery-usb", k706_get_recovery_usb,
                                   k706_set_recovery_usb);
    object_class_property_set_description(oc, "recovery-usb",
        "MUSB host port for virtual recovery media (chain=on, no VM migration)");
    object_class_property_add_bool(oc, "tee-guard", k706_get_tee_guard, k706_set_tee_guard);
    object_class_property_set_description(oc, "tee-guard",
        "direct kernel start: refuse any access to 0x94000000-0x97ffffff, the memory "
        "of SML and TrustOS that the radio closes to Android");
    object_class_property_add_bool(oc, "scout", k706_get_scout, k706_set_scout);
    object_class_property_set_description(oc, "scout",
        "chain=on: log unknown MMIO as storage; results are not evidence");
    object_class_property_add_str(oc, "scout-force", k706_get_scout_force,
                                  k706_set_scout_force);
    object_class_property_set_description(oc, "scout-force",
        "scout=on: guessed read values, addr=value, addr|bits or addr^bits");
    object_class_property_add_bool(oc, "pmic-reset", k706_get_pmic_reset,
                                   k706_set_pmic_reset);
    object_class_property_set_description(oc, "pmic-reset",
        "ADI controller at 0x32100000 with the SC2730 PMIC watchdog");
    object_class_property_add_bool(oc, "v3gpio", k706_get_v3gpio, k706_set_v3gpio);
    object_class_property_set_description(oc, "v3gpio",
        "V3 lab digital GPIO banks, no external input levels");
    object_class_property_add_bool(oc, "v3pwm", k706_get_v3pwm, k706_set_v3pwm);
    object_class_property_set_description(oc, "v3pwm",
        "V3 lab PWM0-3 with clock selectors, digital state only");
    object_class_property_add_bool(oc, "v3-regs", k706_get_v3_regs,
                                   k706_set_v3_regs);
    object_class_property_set_description(oc, "v3-regs",
        "Opt-in V3 register probes; no KVM or physical clock effects");
    object_class_property_add_bool(oc, "pin-trace", k706_get_pin_trace,
                                   k706_set_pin_trace);
    object_class_property_set_description(oc, "pin-trace",
        "V3 pin setup write trace only; no electrical or readback model");
    object_class_property_add_bool(oc, "aon-tmr2", k706_get_aon_tmr2,
                                   k706_set_aon_tmr2);
    object_class_property_set_description(oc, "aon-tmr2",
        "Experimental R4P0 channel 2, 26 MHz one-shot polling (requires aon-gates)");
    object_class_property_add_bool(oc, "apcputs0", k706_get_apcputs0,
                                   k706_set_apcputs0);
    object_class_property_set_description(oc, "apcputs0",
        "Experimental TS0 output clock; no CPU counter gating (requires aon-gates and TCG)");
    object_class_property_add_bool(oc, "aon-gates", k706_get_aon_gates,
                                   k706_set_aon_gates);
    object_class_property_set_description(oc, "aon-gates",
        "UMS512 AON APB clock latches only; synthetic all-off reset (off by default)");
    object_class_property_add_bool(oc, "touch-bridge", k706_get_touch_bridge,
                                   k706_set_touch_bridge);
    object_class_property_set_description(oc, "touch-bridge",
        "Testbench input UART at 0x70f00000 (GIC SPI 9) whose input bridge "
        "carries the QEMU window's mouse and keyboard (K706 NEXT demo; not on "
        "the original SoC)");
    object_class_property_add_bool(oc, "el3", k706_get_el3, k706_set_el3);
    object_class_property_set_description(oc, "el3",
        "on (default): authored EL3 firmware from -bios provides PSCI; off: no "
        "EL3, PSCI from QEMU/the hypervisor on the SMC conduit, kernel entered "
        "at EL1 (required by HVF and KVM)");
    object_class_property_add(oc, "gic-version", "uint32", k706_get_gic_version,
                              k706_set_gic_version, NULL, NULL);
    object_class_property_set_description(oc, "gic-version",
        "3 (default): GICv3 at the original addresses; 2: EXPERIMENTAL GICv2 "
        "(distributor 0x12000000, CPU interface 0x12010000) for GICv2-only KVM "
        "hosts such as the Raspberry Pi 4; needs el3=off and a matching DTB");
}

static const TypeInfo k706_machine_info = {
    .name = TYPE_K706_MACHINE,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(K706MachineState),
    .instance_init = k706_instance_init,
    .class_init = k706_class_init,
    .interfaces = aarch64_machine_interfaces,
};

static void k706_machine_register(void)
{
    type_register_static(&k706_machine_info);
}

type_init(k706_machine_register)
