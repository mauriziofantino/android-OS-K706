/*
 * UNISOC (Spreadtrum) global register block (syscon) for the K706 NEXT testbench.
 *
 * UMS512 APB/AHB global register blocks are 32-bit register files that the
 * original Linux 4.14.133 kernel reaches through syscon regmaps. Its
 * sprd_regmap_mmio_update_bits() writes the bits to set at reg + 0x1000 and
 * the bits to clear at reg + 0x2000 (for registers below 0x1000).
 *
 * This model provides:
 *  - storage for every 32-bit register (reset value 0, see "pd-ctrl-reset");
 *  - the set (+0x1000) and clear (+0x2000) aliases; reading an alias returns
 *    the register;
 *  - optionally one power-domain rule: the state field of the status register
 *    reads 0 (on) while the force-shutdown bit of the control register is
 *    clear and 7 (off) while it is set. The codes come from the original
 *    sprd_cam_pw_on(), which waits for 0, and sprd_cam_pw_off(), which waits
 *    for 7 << ctz(mask). Transitions are instantaneous.
 * Registers without a rule are plain storage. The first access to each of
 * them is logged as unimplemented, so a driver that relies on a hardware side
 * effect of such a register is visible in the log instead of silently
 * reading back its own write.
 * The register file is migrated (savevm / migrate), so a saved testbench state
 * resumes with the clock, reset and power-domain bits the kernel programmed;
 * the log of first accesses is host-side bookkeeping and is not.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/misc/sprd_glb.h"
#include "hw/misc/ums512_aon_regs.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/clock.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-clock.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/cutils.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/main-loop.h"
#include "qemu/module.h"
#include "qemu/timer.h"

static bool sprd_glb_has_pd(SPRDGlbState *s)
{
    return s->pd_ctrl != UINT32_MAX;
}

static bool sprd_glb_modelled(SPRDGlbState *s, uint32_t reg)
{
    return sprd_glb_has_pd(s) && (reg == s->pd_ctrl || reg == s->pd_status);
}

static void sprd_glb_report(SPRDGlbState *s, uint32_t reg, bool write,
                            uint32_t value)
{
    if (sprd_glb_modelled(s, reg) || test_and_set_bit(reg / 4, s->reported)) {
        return;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-glb %s: register 0x%04x has no model: "
                  "first %s 0x%08x (plain storage, no side effects)\n",
                  s->label, reg, write ? "write" : "read", value);
}

/*
 * CPU power domains of the UMS512 PMU, as the original SML drives them. The names
 * are those of the public header chip_sharkl5pro/pmu_apb.h: PD_APCPU_Cn_CFG has
 * FORCE_SHUTDOWN and AUTO_SHUTDOWN_EN, and APCU_PWR_STATE0/1/FIG return one state
 * byte per CPU, 0 when powered and 7 when off. The original U-Boot sets
 * FORCE_SHUTDOWN for CPUs 1-7; SML waits for state 7 and clears both bits, and the
 * CPU starts at its reset vector.
 *
 * Idle CPU, idle state "core_pd" of the device tree: SML sets WAKEUP_EN, DSLP_ENA
 * and AUTO_SHUTDOWN_EN for the CPU, asks the core to give up its power
 * (CPUPWRCTLR_EL1), waits until LOW_POWER_STATE is 2, 6 or 15 and executes WFI. The
 * CPU is then off until an interrupt reaches its sleeping redistributor, and starts
 * at its reset vector. Which of the three values the hardware shows is not known:
 * the model gives 2 while the CPU is prepared and 0 otherwise. Delays are not
 * modelled, and the cluster never loses its power.
 */
#define CPU_FORCE_SHUTDOWN      BIT(25)
#define CPU_AUTO_SHUTDOWN_EN    BIT(24)
#define PMU_CORE_WAKEUP_EN      0x174
#define PMU_APCU_PWR_STATE0     0x378
#define PMU_APCU_PWR_STATE1     0x37c
#define PMU_APCU_PWR_STATE_FIG  0x820
#define PMU_APCU_MODE_STATE0    0x3d8
#define PMU_APCU_MODE_STATE1    0x3dc
#define PMU_APCU_MODE_STATE_FIG 0x840
#define LOW_POWER_PREPARED      2

static const uint16_t cpu_cfg_offset[SPRD_GLB_MAX_CPUS] = {
    0x004, 0x008, 0x00c, 0x7d8, 0x7dc, 0x7e0, 0x814, 0x370
};

static const uint16_t cpu_dslp_offset[SPRD_GLB_MAX_CPUS] = {
    0x348, 0x34c, 0x350, 0x808, 0x80c, 0x810, 0x800, 0x1e8
};

static bool sprd_glb_cpu_prepared(SPRDGlbState *s, unsigned cpu)
{
    return (s->regs[cpu_cfg_offset[cpu] / 4] & CPU_AUTO_SHUTDOWN_EN) &&
           (s->regs[cpu_dslp_offset[cpu] / 4] & 1);
}

static uint32_t sprd_glb_cpu_mode(SPRDGlbState *s, unsigned cpu)
{
    return sprd_glb_cpu_prepared(s, cpu) ? LOW_POWER_PREPARED : 0;
}

static bool sprd_glb_cpu_wanted(SPRDGlbState *s, unsigned cpu)
{
    return s->cpu_wake & s->regs[PMU_CORE_WAKEUP_EN / 4] & (1u << cpu);
}

static uint32_t sprd_glb_cpu_state(SPRDGlbState *s, unsigned cpu)
{
    return s->cpu_off & (1u << cpu) ? SPRD_GLB_PD_OFF : 0;
}

static bool sprd_glb_cpu_value(SPRDGlbState *s, uint32_t reg, uint32_t *value)
{
    switch (s->cpu_domains ? reg : UINT32_MAX) {
    case PMU_APCU_PWR_STATE0:           /* bits 7:0: the cluster itself, powered */
        *value = sprd_glb_cpu_state(s, 0) << 8 | sprd_glb_cpu_state(s, 1) << 16 |
                 sprd_glb_cpu_state(s, 2) << 24;
        return true;
    case PMU_APCU_PWR_STATE1:
        *value = sprd_glb_cpu_state(s, 7);
        return true;
    case PMU_APCU_PWR_STATE_FIG:
        *value = sprd_glb_cpu_state(s, 3) << 24 | sprd_glb_cpu_state(s, 4) << 16 |
                 sprd_glb_cpu_state(s, 5) << 8 | sprd_glb_cpu_state(s, 6);
        return true;
    case PMU_APCU_MODE_STATE0:
        *value = sprd_glb_cpu_mode(s, 0) | sprd_glb_cpu_mode(s, 1) << 8 |
                 sprd_glb_cpu_mode(s, 2) << 16;
        return true;
    case PMU_APCU_MODE_STATE1:          /* bits 15:8: the cluster */
        *value = sprd_glb_cpu_mode(s, 7);
        return true;
    case PMU_APCU_MODE_STATE_FIG:
        *value = sprd_glb_cpu_mode(s, 3) | sprd_glb_cpu_mode(s, 4) << 8 |
                 sprd_glb_cpu_mode(s, 5) << 16 | sprd_glb_cpu_mode(s, 6) << 24;
        return true;
    default:
        return false;
    }
}

bool sprd_glb_cpu_sleep(SPRDGlbState *s, unsigned cpu)
{
    uint32_t bit = 1u << cpu;

    if (cpu >= s->cpu_domains || !sprd_glb_cpu_prepared(s, cpu)) {
        qemu_log_mask(LOG_UNIMP, "PMU: CPU %u asks to lose its power, not prepared\n", cpu);
        return false;
    }
    s->cpu_off |= bit;
    s->cpu_idle |= bit;
    if (sprd_glb_cpu_wanted(s, cpu)) {
        /* An interrupt came first: off and on again, once this CPU has stopped. */
        qemu_bh_schedule(s->cpu_wake_bh);
    }
    return true;
}

static void sprd_glb_cpu_wake_up(void *opaque)
{
    SPRDGlbState *s = opaque;

    for (unsigned cpu = 0; cpu < s->cpu_domains; cpu++) {
        uint32_t bit = 1u << cpu;

        if ((s->cpu_idle & bit) && sprd_glb_cpu_wanted(s, cpu)) {
            s->cpu_idle &= ~bit;
            s->cpu_off &= ~bit;
            qemu_set_irq(s->cpu_power[cpu], 1);
        }
    }
}

static void sprd_glb_cpu_wake(void *opaque, int cpu, int level)
{
    SPRDGlbState *s = opaque;
    uint32_t bit = 1u << cpu;

    s->cpu_wake = level ? s->cpu_wake | bit : s->cpu_wake & ~bit;
    if (s->cpu_idle & s->cpu_wake & bit) {
        qemu_bh_schedule(s->cpu_wake_bh);
    }
}

static void sprd_glb_cpu_update(SPRDGlbState *s, uint32_t reg)
{
    for (unsigned cpu = 0; cpu < s->cpu_domains; cpu++) {
        uint32_t cfg = s->regs[cpu_cfg_offset[cpu] / 4];
        uint32_t bit = 1u << cpu;
        bool off;

        if (reg != cpu_cfg_offset[cpu]) {
            continue;
        }
        /* AUTO_SHUTDOWN_EN keeps the present state: it acts on an idle CPU. */
        off = cfg & CPU_FORCE_SHUTDOWN ||
              ((s->cpu_off & bit) && (cfg & CPU_AUTO_SHUTDOWN_EN));
        if (off == !!(s->cpu_off & bit)) {
            return;
        }
        s->cpu_off ^= bit;
        s->cpu_idle &= ~bit;
        qemu_log_mask(LOG_UNIMP, "PMU: CPU %u power %s\n", cpu, off ? "off" : "on");
        qemu_set_irq(s->cpu_power[cpu], !off);
        return;
    }
}

static uint32_t sprd_glb_value(SPRDGlbState *s, uint32_t reg)
{
    uint32_t value = s->regs[reg / 4];

    if (sprd_glb_cpu_value(s, reg, &value)) {
        return value;
    }
    if (sprd_glb_has_pd(s) && reg == s->pd_status) {
        bool off = s->regs[s->pd_ctrl / 4] & s->pd_force;
        uint32_t state = off ? SPRD_GLB_PD_OFF << ctz32(s->pd_status_mask) : 0;

        value = (value & ~s->pd_status_mask) | (state & s->pd_status_mask);
    }
    return value;
}

static uint64_t sprd_glb_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDGlbState *s = SPRD_GLB(opaque);
    uint32_t reg = offset;
    uint32_t value;

    if (offset >= SPRD_GLB_SET_ALIAS && offset < SPRD_GLB_CLR_ALIAS + 0x1000) {
        reg = offset & 0xfff;
    }
    value = sprd_glb_value(s, reg);
    sprd_glb_report(s, reg, false, value);
    return value;
}

static void sprd_glb_write(void *opaque, hwaddr offset, uint64_t data,
                           unsigned size)
{
    SPRDGlbState *s = SPRD_GLB(opaque);
    uint32_t value = data;
    uint32_t reg = offset & 0xfff;

    if (offset >= SPRD_GLB_SET_ALIAS && offset < SPRD_GLB_CLR_ALIAS) {
        s->regs[reg / 4] |= value;
    } else if (offset >= SPRD_GLB_CLR_ALIAS && offset < SPRD_GLB_CLR_ALIAS + 0x1000) {
        s->regs[reg / 4] &= ~value;
    } else {
        reg = offset;
        s->regs[reg / 4] = value;
    }
    sprd_glb_report(s, reg, true, s->regs[reg / 4]);
    sprd_glb_cpu_update(s, reg);
}

static const MemoryRegionOps sprd_glb_ops = {
    .read = sprd_glb_read,
    .write = sprd_glb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {
        .min_access_size = 1,
        .max_access_size = 4,
    },
    .impl = {
        .min_access_size = 4,
        .max_access_size = 4,
    },
};

static void sprd_glb_reset(DeviceState *dev)
{
    SPRDGlbState *s = SPRD_GLB(dev);

    memset(s->regs, 0, s->size);
    if (sprd_glb_has_pd(s)) {
        s->regs[s->pd_ctrl / 4] = s->pd_ctrl_reset;
    }
    /* After reset only CPU 0 has power; the others wait for the firmware. */
    s->cpu_off = s->cpu_domains ? MAKE_64BIT_MASK(0, SPRD_GLB_MAX_CPUS) & ~1u : 0;
    s->cpu_idle = 0;
}

static void sprd_glb_realize(DeviceState *dev, Error **errp)
{
    SPRDGlbState *s = SPRD_GLB(dev);

    if (!s->label) {
        s->label = g_strdup("unnamed");
    }
    if (s->size < 0x3000 || s->size & 0xfff) {
        error_setg(errp, "sprd-glb %s: size must be a multiple of 4 KiB and "
                   "cover the set/clear aliases", s->label);
        return;
    }
    if (sprd_glb_has_pd(s) && (s->pd_ctrl >= 0x1000 || s->pd_status >= 0x1000 ||
                               (s->pd_ctrl | s->pd_status) & 3 ||
                               !s->pd_force || !s->pd_status_mask)) {
        error_setg(errp, "sprd-glb %s: invalid power-domain rule", s->label);
        return;
    }
    if (s->cpu_domains > SPRD_GLB_MAX_CPUS) {
        error_setg(errp, "sprd-glb %s: at most %d CPU domains", s->label,
                   SPRD_GLB_MAX_CPUS);
        return;
    }
    qdev_init_gpio_out_named(dev, s->cpu_power, "cpu-power", SPRD_GLB_MAX_CPUS);
    qdev_init_gpio_in_named(dev, sprd_glb_cpu_wake, "cpu-wake", SPRD_GLB_MAX_CPUS);
    s->cpu_wake_bh = qemu_bh_new(sprd_glb_cpu_wake_up, s);
    s->nregs = s->size / 4;
    s->regs = g_new0(uint32_t, s->nregs);
    s->reported = bitmap_new(s->size / 4);
    memory_region_init_io(&s->iomem, OBJECT(dev), &sprd_glb_ops, s,
                          TYPE_SPRD_GLB, s->size);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
}

static void sprd_glb_finalize(Object *obj)
{
    SPRDGlbState *s = SPRD_GLB(obj);

    if (s->cpu_wake_bh) {
        qemu_bh_delete(s->cpu_wake_bh);
    }
    g_free(s->regs);
    g_free(s->reported);
}

static bool sprd_glb_cpu_needed(void *opaque)
{
    return SPRD_GLB(opaque)->cpu_domains;
}

static int sprd_glb_cpu_post_load(void *opaque, int version_id)
{
    qemu_bh_schedule(SPRD_GLB(opaque)->cpu_wake_bh);
    return 0;
}

static const VMStateDescription vmstate_sprd_glb_cpu = {
    .name = "sprd-glb/cpu",
    .version_id = 2,
    .minimum_version_id = 1,
    .needed = sprd_glb_cpu_needed,
    .post_load = sprd_glb_cpu_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(cpu_off, SPRDGlbState),
        VMSTATE_UINT32_V(cpu_idle, SPRDGlbState, 2),
        VMSTATE_UINT32_V(cpu_wake, SPRDGlbState, 2),
        VMSTATE_END_OF_LIST()
    },
};

static const VMStateDescription vmstate_sprd_glb = {
    .name = TYPE_SPRD_GLB,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_EQUAL(nregs, SPRDGlbState),
        VMSTATE_VARRAY_UINT32(regs, SPRDGlbState, nregs, 0, vmstate_info_uint32, uint32_t),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &vmstate_sprd_glb_cpu,
        NULL
    },
};

static const Property sprd_glb_properties[] = {
    DEFINE_PROP_STRING("label", SPRDGlbState, label),
    DEFINE_PROP_UINT32("size", SPRDGlbState, size, 0x10000),
    DEFINE_PROP_UINT32("pd-ctrl", SPRDGlbState, pd_ctrl, UINT32_MAX),
    DEFINE_PROP_UINT32("pd-force", SPRDGlbState, pd_force, 0),
    DEFINE_PROP_UINT32("pd-status", SPRDGlbState, pd_status, 0),
    DEFINE_PROP_UINT32("pd-status-mask", SPRDGlbState, pd_status_mask, 0),
    DEFINE_PROP_UINT32("pd-ctrl-reset", SPRDGlbState, pd_ctrl_reset, 0),
    DEFINE_PROP_UINT32("cpu-domains", SPRDGlbState, cpu_domains, 0),
};

static void sprd_glb_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_glb_realize;
    dc->vmsd = &vmstate_sprd_glb;
    device_class_set_legacy_reset(dc, sprd_glb_reset);
    device_class_set_props(dc, sprd_glb_properties);
}

static const TypeInfo sprd_glb_info = {
    .name = TYPE_SPRD_GLB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDGlbState),
    .instance_finalize = sprd_glb_finalize,
    .class_init = sprd_glb_class_init,
};

/* UMS512 AON APB clock gates. Keep this separate from the permissive
 * syscon register file: an unimplemented AON register is a bus error.
 * Source: Linux drivers/clk/sprd/ums512-clk.c, ums512_aon_gate.
 * Only the latch state is modelled, not the downstream clock tree.
 */
#define TYPE_K706_AON_GATES "k706-aon-gates"
OBJECT_DECLARE_SIMPLE_TYPE(K706AonGates, K706_AON_GATES)

static const struct {
    uint16_t offset;
    uint32_t mask;
} aon_gates[] = {
    { 0x000, 0x001bdafd }, /* debug, AUX, MM, GPU, SDPHY */
    { 0x004, 0x001e1f7f }, /* GPIO, system timers, OTG, pin, ANA */
    { 0x008, 0xffc3ff8f }, /* ADI, interrupt controllers, AP timers, PWM */
    { 0x018, 0x0003ffff }, /* RTC gates */
    { 0x138, 0x0007ff00 }, /* reference clocks */
    { 0x13c, 0x0004c3ff }, /* SDIO, eMMC, AXI, debug */
    { 0x14c, 0x00000001 }, /* audio access */
};

/*
 * One bank of 16 GPIO lines, Linux drivers/gpio/gpio-sprd.c. U-Boot uses the first
 * three registers only. INEN enables the input buffer: whether DATA follows the
 * pin without it is not known, so it is stored and has no effect here.
 */
enum {
    GPIO_DATA, GPIO_DMSK, GPIO_DIR, GPIO_IS, GPIO_IBE, GPIO_IEV, GPIO_IE,
    GPIO_RIS, GPIO_MIS, GPIO_IC, GPIO_INEN, GPIO_REGS,
    GPIO_BANKS = 17, GPIO_BANK_SIZE = 0x80,
};

struct K706AonGates {
    SysBusDevice parent_obj;
    MemoryRegion regs;
    uint32_t latch[ARRAY_SIZE(aon_gates)];
    MemoryRegion ts0_regs;
    Clock *ts0_out;
    bool ts0_present;
    bool ts0_handoff;
    bool ts0_request;
    uint32_t ts0_rate;
    uint32_t ts0_output_hz;
    uint32_t rst1;
    MemoryRegion tmr2_regs;
    MemoryRegion pin_trace;
    MemoryRegion v3gpio_regs;
    bool v3gpio_present;
    uint32_t v3gpio[GPIO_BANKS][GPIO_REGS]; /* saved with chain=on; the V3 lab cannot move */
    qemu_irq gpio_irq;
    char *gpio_inputs;
    uint16_t gpio_driven[GPIO_BANKS];
    uint16_t gpio_level[GPIO_BANKS];
    MemoryRegion pwm_clk_regs;
    MemoryRegion pwm_regs;
    uint32_t pwm_sel[4];
    uint32_t pwm_reg[4][8]; /* the same */
    uint32_t pwm_out[4][2]; /* applied MOD, DUTY */
    bool tmr2_present;
    bool atb_lab;
    bool cluster_lab;
    uint16_t lpc_initial_num;
    bool rc100m_lab;
    uint32_t rc100m_initial;
    uint32_t rc100m_cfg;
    bool auto_gate3_lab;
    uint32_t auto_gate3_initial;
    uint32_t auto_gate3;
    bool auto_gate1_lab;
    uint32_t auto_gate1_initial;
    uint32_t auto_gate1;
    bool auto_gate0_lab;
    uint32_t auto_gate0_initial;
    uint32_t auto_gate0;
    bool aon_m0_lab;
    bool aon_matrix_lab;
    uint16_t aon_matrix_initial_num;
    uint32_t aon_matrix[18];
    bool top_mtx_lab;
    uint16_t top_mtx_initial_num;
    uint32_t top_mtx_ctrl;
    bool debug_pwr_lab;
    bool debug_group_lab;
    uint32_t cluster_lpc[8];
    bool freq_lab;
    bool lp_sel_lab;
    uint32_t freq_ctrl;
    uint32_t lp_sel;
    uint32_t master_busy;
    bool id_lab;
    uint32_t id_low;
    uint32_t id_high;
    uint32_t id_version;
    bool tmr2_run;
    uint32_t tmr2_load;
    int64_t tmr2_stamp;
    int64_t tmr2_units;
    qemu_irq efuse_gate;        /* EB1 bit 0 */
    qemu_irq timer_gate;        /* AON timer block, as channel 2 */
    bool documented_latch;      /* chain=on, see ums512_aon_regs.h */
    uint32_t documented[0x1000 / 4];
    uint32_t bond_opt0;         /* read-only package options; bit 5 selects T610 */
};

#define AON_BOND_OPT0 0x83c

/* Index in ums512_aon_regs of a documented register, or -1. */
static int aon_documented_index(hwaddr addr)
{
    for (unsigned i = 0; i < ARRAY_SIZE(ums512_aon_regs); i++) {
        if (ums512_aon_regs[i].offset == (addr & 0xfff)) {
            return i;
        }
    }
    return -1;
}

static int aon_gate_index(hwaddr addr)
{
    for (int i = 0; i < ARRAY_SIZE(aon_gates); i++) {
        if (aon_gates[i].offset == (addr & 0xfff)) {
            return i;
        }
    }
    return -1;
}

/* SharkL5Pro AON_APB_EB1 and RST1 each assign bit 17 to APCPU_TS0.
 * Model the output clock, not the CPU's independent generic timer.
 * Gate-off access errors, retained request and reset semantics are strict
 * testbench hypotheses, not measured behavior of the shipping hardware.
 */
#define TS0_BIT       (1U << 17)
/* Arm generic counter frame: CNTCV and CNTFID0, written once by the original SML */
#define TS0_COUNT_LO  0x08
#define TS0_COUNT_HI  0x0c
#define TS0_FREQUENCY 0x20
#define GPIO_EB       BIT(1)
#define TS0_EB1       0x004
#define TS0_RST1      0x010

/* AON R4P0 channel 2: V3 uses the 32-bit, polled one-shot path.
 * Keep 1000 units/tick, 26 units/ns across gate transitions.
 * No IRQ in this subset, so no host timer callback is needed. Requiring both
 * gates, freezing while gated and rejecting gated MMIO are lab assumptions.
 */
#define TMR2_EB        (1U << 6)
#define TMR2_RTC_EB    (1U << 4)
#define TMR2_RST       (1U << 6)
#define TMR2_RUN       2U
#define TMR2_LOAD      0x00
#define TMR2_VALUE     0x08
#define TMR2_CTL       0x10
#define TMR2_SHADOW    0x18

static bool tmr2_enabled(K706AonGates *s)
{
    return (s->latch[aon_gate_index(0x004)] & TMR2_EB) &&
           (s->latch[aon_gate_index(0x018)] & TMR2_RTC_EB) &&
           !(s->rst1 & TMR2_RST);
}

static void tmr2_reset(K706AonGates *s)
{
    s->tmr2_load = 0;
    s->tmr2_run = false;
    s->tmr2_units = 0;
    s->tmr2_stamp = 0;
}

static void tmr2_update(K706AonGates *s, int64_t now)
{
    if (s->tmr2_run && tmr2_enabled(s) && now > s->tmr2_stamp) {
        int64_t elapsed = now - s->tmr2_stamp;

        if (elapsed >= DIV_ROUND_UP(s->tmr2_units, 26)) {
            s->tmr2_units = 0;
        } else {
            s->tmr2_units -= elapsed * 26;
        }
    }
    s->tmr2_stamp = now;
}

static MemTxResult tmr2_read(void *opaque, hwaddr addr, uint64_t *data,
                             unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    *data = 0;
    if (!tmr2_enabled(s)) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON TMR2: read blocked\n");
        return MEMTX_ERROR;
    }
    switch (addr) {
    case TMR2_LOAD:
        *data = s->tmr2_load;
        return MEMTX_OK;
    case TMR2_CTL:
        *data = s->tmr2_run ? TMR2_RUN : 0;
        return MEMTX_OK;
    case TMR2_VALUE:
    case TMR2_SHADOW:
        tmr2_update(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
        *data = DIV_ROUND_UP(s->tmr2_units, 1000);
        return MEMTX_OK;
    default:
        qemu_log_mask(LOG_GUEST_ERROR, "AON TMR2: unsupported read +0x%x\n",
                      (unsigned)addr);
        return MEMTX_ERROR;
    }
}

static MemTxResult tmr2_write(void *opaque, hwaddr addr, uint64_t data,
                              unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    if (!tmr2_enabled(s)) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON TMR2: write blocked\n");
        return MEMTX_ERROR;
    }
    if (addr == TMR2_LOAD && !s->tmr2_run) {
        s->tmr2_load = data;
        s->tmr2_units = data * 1000;
    } else if (addr == TMR2_CTL && (data == 0 || data == TMR2_RUN)) {
        tmr2_update(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
        if (!s->tmr2_run && data) {
            s->tmr2_units = (int64_t)s->tmr2_load * 1000;
        }
        s->tmr2_run = data != 0;
    } else {
        qemu_log_mask(LOG_GUEST_ERROR, "AON TMR2: unsupported write +0x%x\n",
                      (unsigned)addr);
        return MEMTX_ERROR;
    }
    qemu_log_mask(LOG_UNIMP, "AON TMR2 +0x%02x <- %08x\n",
                  (unsigned)addr, (unsigned)data);
    return MEMTX_OK;
}

static const MemoryRegionOps tmr2_ops = {
    .read_with_attrs = tmr2_read,
    .write_with_attrs = tmr2_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static bool ts0_enabled(K706AonGates *s)
{
    return (s->latch[aon_gate_index(TS0_EB1)] & TS0_BIT) && !(s->rst1 & TS0_BIT);
}

static void ts0_sync(K706AonGates *s, bool propagate)
{
    uint32_t hz = ts0_enabled(s) && s->ts0_request ? s->ts0_rate : 0;

    if (propagate) {
        clock_update_hz(s->ts0_out, hz);
    } else {
        clock_set_hz(s->ts0_out, hz);
    }
    s->ts0_output_hz = clock_get_hz(s->ts0_out);
}

static MemTxResult ts0_write(void *opaque, hwaddr addr, uint64_t data,
                             unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    if (addr && s->documented_latch && ts0_enabled(s) &&
        (addr == TS0_COUNT_LO || addr == TS0_COUNT_HI || addr == TS0_FREQUENCY)) {
        qemu_log_mask(LOG_UNIMP, "APCPUTS0 +0x%02x = %08x (CPU counters not restarted)\n",
                      (unsigned)addr, (unsigned)data);
        return MEMTX_OK;
    }
    if (addr || !ts0_enabled(s) || data > 1) {
        qemu_log_mask(LOG_GUEST_ERROR,
                      "APCPUTS0 rejected: EB1=%08x RST1=%08x value=%08x\n",
                      s->latch[aon_gate_index(TS0_EB1)], s->rst1,
                      (unsigned)data);
        return MEMTX_ERROR;
    }
    s->ts0_request = data;
    ts0_sync(s, true);
    qemu_log_mask(LOG_UNIMP, "APCPUTS0 request=%u output=%u Hz (model only)\n",
                  (unsigned)data, s->ts0_output_hz);
    return MEMTX_OK;
}

static MemTxResult ts0_read(void *opaque, hwaddr addr, uint64_t *data,
                            unsigned size, MemTxAttrs attrs)
{
    *data = 0;
    qemu_log_mask(LOG_GUEST_ERROR, "APCPUTS0 readback not established\n");
    return MEMTX_ERROR;
}

static const MemoryRegionOps ts0_ops = {
    .read_with_attrs = ts0_read,
    .write_with_attrs = ts0_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* Explicit lab inputs, not a claim about physical silicon. Only the three
 * read-only offsets used at V3 0x9f0027c8 are exposed, never SET/CLR.
 */
static bool aon_id_offset(hwaddr addr)
{
    return addr == 0xe0 || addr == 0xe4 || addr == 0xf8;
}

/* V3 0x9f001fa0: direct word accesses only. Keep these outside the
 * gate arrays: neither SET/CLR aliases nor clock rates are established.
 * MASTER_BUSY is a fixed lab input; never derive it from host load.
 */
#define AON_FREQ_CTRL       0x400
#define AON_LP_CLK_SEL      0x080
#define AON_FREQ_ENABLES    0x03u
#define AON_BUSY_BITS       0xfcu
#define AON_LP_MASK         0x07u

static bool aon_freq_reg(K706AonGates *s, hwaddr addr)
{
    return (addr == AON_FREQ_CTRL && s->freq_lab) ||
           (addr == AON_LP_CLK_SEL && s->lp_sel_lab);
}

static uint32_t aon_freq_value(K706AonGates *s, hwaddr addr)
{
    return addr == AON_FREQ_CTRL ?
        s->freq_ctrl | ((s->master_busy << 2) & AON_BUSY_BITS) : s->lp_sel;
}

static MemTxResult aon_freq_write(K706AonGates *s, hwaddr addr, uint32_t bits)
{
    bool ctrl = addr == AON_FREQ_CTRL;
    uint32_t mask = ctrl ? (AON_FREQ_ENABLES | AON_BUSY_BITS) : AON_LP_MASK;

    if (bits & ~mask) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON freq: reserved bits +0x%04x\n",
                      (unsigned)addr);
        return MEMTX_ERROR;
    }
    if (ctrl) {
        s->freq_ctrl = bits & AON_FREQ_ENABLES;
    } else {
        s->lp_sel = bits;
    }
    qemu_log_mask(LOG_UNIMP, "AON freq write +0x%04x %08x now %08x\n",
                  (unsigned)addr, bits, aon_freq_value(s, addr));
    return MEMTX_OK;
}

/* V3 0x9f001fcc: cluster ATB, APB, GIC and SCU. Configuration only;
 * no physical clock transitions, counter timing or interrupt side effects.
 */
#define LPC_ENABLE  1u
#define LPC_NUM     (0xffffu << 1)
/* Preserve the first four v5 slots. V3 then sets LP_EB on DEBUG_PWR,
 * GIC_COL, GIC600_GIC and DDR_AB, with the same LP_NUM field. */
static const uint16_t cluster_offsets[] = {
    0x28c, 0x290, 0x294, 0x320, 0x284, 0x288, 0x298, 0x324,
};

static bool cluster_present(const K706AonGates *s, unsigned index)
{
    if (index >= 4) {
        return s->debug_pwr_lab && (index == 4 || s->debug_group_lab);
    }
    return s->atb_lab && (index == 0 || s->cluster_lab);
}

static int cluster_index(const K706AonGates *s, hwaddr addr)
{
    for (unsigned i = 0; i < ARRAY_SIZE(cluster_offsets); i++) {
        if (addr == cluster_offsets[i] && cluster_present(s, i)) {
            return i;
        }
    }
    return -1;
}

static void cluster_reset(K706AonGates *s)
{
    for (unsigned i = 0; i < ARRAY_SIZE(cluster_offsets); i++) {
        s->cluster_lpc[i] = cluster_present(s, i) ? s->lpc_initial_num << 1 : 0;
    }
}

/* APCPU_TOP_MTX_M0_LPC_CTRL: V3 sets nine enables in one RMW.
 * Unlike the single-port LPCs, LP_NUM occupies [24:9]. Configuration
 * readback only; no interconnect throttling or low-power timing. */
#define TOP_MTX_CTRL     0x300
#define TOP_MTX_ENABLES  0x1ffu  /* M0..3, S0..3 and main */
#define TOP_MTX_NUM      (0xffffu << 9)
#define TOP_MTX_VALID    (TOP_MTX_NUM | TOP_MTX_ENABLES)

static void top_mtx_reset(K706AonGates *s)
{
    s->top_mtx_ctrl = s->top_mtx_lab ? (uint32_t)s->top_mtx_initial_num << 9 : 0;
}

/* SHARKL5PRO AON matrix: MAIN, M0..M6, S0..S9 in address order.
 * Direct word accesses only. V3 sets LP_EB, preserving LP_NUM[16:1].
 * These are independent configuration latches, not timed power states.
 */
#define AON_MATRIX_BASE 0x384
#define AON_MATRIX_M0   1

static bool aon_matrix_present(const K706AonGates *s, unsigned i)
{
    return s->aon_m0_lab && (i == AON_MATRIX_M0 || s->aon_matrix_lab);
}

static int aon_matrix_index(const K706AonGates *s, hwaddr addr)
{
    if (addr < AON_MATRIX_BASE || (addr & 3) ||
        addr >= AON_MATRIX_BASE + sizeof(s->aon_matrix)) {
        return -1;
    }
    int i = (addr - AON_MATRIX_BASE) / 4;
    return aon_matrix_present(s, i) ? i : -1;
}

static void aon_matrix_reset(K706AonGates *s)
{
    for (unsigned i = 0; i < ARRAY_SIZE(s->aon_matrix); i++) {
        s->aon_matrix[i] = aon_matrix_present(s, i) ?
                           (uint32_t)s->aon_matrix_initial_num << 1 : 0;
    }
}

/* AUTO_GATE_CTRL0: all 32 bits named in the SharkL5Pro header.
 * Only direct word access and storage are established for this lab.
 * The guest, not the model, chooses the select and force-enable bits.
 */
#define AON_AUTO_GATE_CTRL0 0x00d0

static void auto_gate0_reset(K706AonGates *s)
{
    s->auto_gate0 = s->auto_gate0_lab ? s->auto_gate0_initial : 0;
}

/* AUTO_GATE_CTRL1: DVFS root force/select, DMC reference select and
 * PUB analog IO APB enable. Unsupported bits reject the whole write.
 * This is a digital readback model, not a clock or voltage source. */
#define AON_AUTO_GATE_CTRL1 0x00d4
#define AUTO_GATE1_VALID    0x3cu

static void auto_gate1_reset(K706AonGates *s)
{
    s->auto_gate1 = s->auto_gate1_lab ?
                    s->auto_gate1_initial & AUTO_GATE1_VALID : 0;
}

/* AUTO_GATE_CTRL3: CORE0..7 [7:0], SCU, ACE, AXI_PERIPH, ACP,
 * GIC and PERIPH [13:8]. Configuration only, independent of vCPU count.
 * Do not turn this register into an always-enabled status response. */
#define AON_AUTO_GATE_CTRL3 0x0118
#define AUTO_GATE3_VALID    0x3fffu

static void auto_gate3_reset(K706AonGates *s)
{
    s->auto_gate3 = s->auto_gate3_lab ?
                    s->auto_gate3_initial & AUTO_GATE3_VALID : 0;
}

/* RC100M_CFG: V3 changes AUTO_GATE_EN and FORCE_EN only. Retain the
 * divider and RTC calibration parameters, without inventing a measured
 * oscillator, analog reset sequence or calibration completion event. */
#define AON_RC100M_CFG    0x0134
#define RC100M_ENABLES    0x00000003u
#define RC100M_PARAMS     0x1fffff80u /* DIV and RTC fields [28:7] */
#define RC100M_CONFIG     (RC100M_ENABLES | RC100M_PARAMS)
#define RC100M_CAL_START  BIT(5)
#define RC100M_CAL_DONE   BIT(6)

static void rc100m_reset(K706AonGates *s)
{
    s->rc100m_cfg = s->rc100m_lab ? s->rc100m_initial & RC100M_CONFIG : 0;
}

/*
 * Registers of the original chain that no model above claims: configuration and
 * reset bits of co-processors and PHYs that QEMU does not have. They keep the
 * documented bits, with the usual set and clear aliases, and cause nothing.
 */
static bool aon_documented_only(K706AonGates *s, hwaddr addr)
{
    hwaddr offset = addr & 0xfff;

    if (!s->documented_latch || aon_documented_index(addr) < 0) {
        return false;
    }
    return offset != TS0_RST1 && aon_gate_index(offset) < 0 &&
           !aon_freq_reg(s, offset) && cluster_index(s, offset) < 0 &&
           aon_matrix_index(s, offset) < 0 &&
           !(s->auto_gate0_lab && offset == AON_AUTO_GATE_CTRL0) &&
           !(s->auto_gate1_lab && offset == AON_AUTO_GATE_CTRL1) &&
           !(s->auto_gate3_lab && offset == AON_AUTO_GATE_CTRL3) &&
           !(s->rc100m_lab && offset == AON_RC100M_CFG) &&
           !(s->top_mtx_lab && offset == TOP_MTX_CTRL) &&
           !(s->id_lab && aon_id_offset(offset));
}

static MemTxResult aon_documented_write(K706AonGates *s, hwaddr addr, uint32_t bits)
{
    int index = aon_documented_index(addr);
    uint32_t *reg = &s->documented[(addr & 0xfff) / 4];

    if ((addr & 0xfff) == AON_BOND_OPT0) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON latch BOND_OPT0 is read-only\n");
        return MEMTX_OK;
    }
    if (bits & ~ums512_aon_regs[index].mask) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON latch %s: undocumented bits %08x\n",
                      ums512_aon_regs[index].name, bits & ~ums512_aon_regs[index].mask);
        return MEMTX_ERROR;
    }
    if (addr >= SPRD_GLB_CLR_ALIAS) {
        *reg &= ~bits;
    } else if (addr >= SPRD_GLB_SET_ALIAS) {
        *reg |= bits;
    } else {
        *reg = bits;
    }
    if ((addr & 0xfff) == AON_RC100M_CFG && (*reg & RC100M_CAL_START)) {
        /* The original SPL starts one calibration and waits for its end. */
        *reg |= RC100M_CAL_DONE;
    }
    qemu_log_mask(LOG_UNIMP, "AON latch %s +0x%04x now %08x (no effect)\n",
                  ums512_aon_regs[index].name, (unsigned)addr, *reg);
    return MEMTX_OK;
}

static bool aon_gate_accepts(void *opaque, hwaddr addr, unsigned size,
                             bool write, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    bool rst1 = (s->ts0_present || s->tmr2_present) && (addr & 0xfff) == TS0_RST1;

    /* Do not invent readback semantics for write aliases. */
    bool valid = size == 4 && addr < (write ? 0x3000 : 0x1000) &&
                 (rst1 || aon_gate_index(addr) >= 0 || aon_freq_reg(s, addr) ||
                  aon_documented_only(s, addr) ||
                  cluster_index(s, addr) >= 0 ||
                  aon_matrix_index(s, addr) >= 0 ||
                  (s->auto_gate0_lab && addr == AON_AUTO_GATE_CTRL0) ||
                  (s->auto_gate1_lab && addr == AON_AUTO_GATE_CTRL1) ||
                  (s->auto_gate3_lab && addr == AON_AUTO_GATE_CTRL3) ||
                  (s->rc100m_lab && addr == AON_RC100M_CFG) ||
                  (s->top_mtx_lab && addr == TOP_MTX_CTRL) ||
                  (s->id_lab && !write && aon_id_offset(addr)));
    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON APB: unsupported %s +0x%04x/%u\n",
                      write ? "write" : "read", (unsigned)addr, size);
    }
    return valid;
}

static uint64_t aon_gate_read(void *opaque, hwaddr addr, unsigned size)
{
    K706AonGates *s = opaque;
    int index = cluster_index(s, addr);
    int port = aon_matrix_index(s, addr);

    if (aon_documented_only(s, addr)) {
        qemu_log_mask(LOG_UNIMP, "AON latch %s read %08x\n",
                      ums512_aon_regs[aon_documented_index(addr)].name,
                      s->documented[addr / 4]);
        return s->documented[addr / 4];
    }
    if (s->rc100m_lab && addr == AON_RC100M_CFG) {
        qemu_log_mask(LOG_UNIMP, "RC100M read %08x\n", s->rc100m_cfg);
        return s->rc100m_cfg;
    }
    if (s->auto_gate3_lab && addr == AON_AUTO_GATE_CTRL3) {
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE3 read %08x\n", s->auto_gate3);
        return s->auto_gate3;
    }
    if (s->auto_gate1_lab && addr == AON_AUTO_GATE_CTRL1) {
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE1 read %08x\n", s->auto_gate1);
        return s->auto_gate1;
    }
    if (s->auto_gate0_lab && addr == AON_AUTO_GATE_CTRL0) {
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE0 read %08x\n", s->auto_gate0);
        return s->auto_gate0;
    }
    if (port >= 0) {
        qemu_log_mask(LOG_UNIMP, "AON MTX read +0x%04x %08x\n",
                      (unsigned)addr, s->aon_matrix[port]);
        return s->aon_matrix[port];
    }
    if (s->top_mtx_lab && addr == TOP_MTX_CTRL) {
        qemu_log_mask(LOG_UNIMP, "Top MTX read %08x\n", s->top_mtx_ctrl);
        return s->top_mtx_ctrl;
    }
    if (index >= 0) {
        qemu_log_mask(LOG_UNIMP, "Cluster LPC read +0x%04x %08x\n",
                      (unsigned)addr, s->cluster_lpc[index]);
        return s->cluster_lpc[index];
    }
    if (aon_freq_reg(s, addr)) {
        uint32_t value = aon_freq_value(s, addr);
        qemu_log_mask(LOG_UNIMP, "AON freq read +0x%04x %08x\n",
                      (unsigned)addr, value);
        return value;
    }
    if (s->id_lab && aon_id_offset(addr)) {
        uint32_t value = addr == 0xe0 ? s->id_low :
                         addr == 0xe4 ? s->id_high : s->id_version;
        qemu_log_mask(LOG_UNIMP, "AON ID lab +0x%04x = %08x\n",
                      (unsigned)addr, value);
        return value;
    }
    if (addr == TS0_RST1) {
        return s->rst1;
    }
    return s->latch[aon_gate_index(addr)];
}

static void gpio_update_irq(K706AonGates *s);

static MemTxResult aon_gate_write(void *opaque, hwaddr addr, uint64_t data,
                                  unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    int index = cluster_index(s, addr);
    int port = aon_matrix_index(s, addr);

    if (aon_documented_only(s, addr)) {
        return aon_documented_write(s, addr, data);
    }
    if (s->rc100m_lab && addr == AON_RC100M_CFG) {
        /* Reject unsupported calibration/reset and reserved bits atomically. */
        if (data & ~(uint64_t)RC100M_CONFIG) {
            qemu_log_mask(LOG_GUEST_ERROR, "RC100M: unsupported bits\n");
            return MEMTX_ERROR;
        }
        s->rc100m_cfg = (uint32_t)data;
        qemu_log_mask(LOG_UNIMP, "RC100M write %08x\n", s->rc100m_cfg);
        return MEMTX_OK;
    }
    if (s->auto_gate3_lab && addr == AON_AUTO_GATE_CTRL3) {
        if (data & ~(uint64_t)AUTO_GATE3_VALID) {
            qemu_log_mask(LOG_GUEST_ERROR, "AUTO_GATE3: unsupported bits\n");
            return MEMTX_ERROR;
        }
        s->auto_gate3 = (uint32_t)data;
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE3 write %08x\n", s->auto_gate3);
        return MEMTX_OK;
    }
    if (s->auto_gate1_lab && addr == AON_AUTO_GATE_CTRL1) {
        if (data & ~(uint64_t)AUTO_GATE1_VALID) {
            qemu_log_mask(LOG_GUEST_ERROR, "AUTO_GATE1: unsupported bits\n");
            return MEMTX_ERROR;
        }
        s->auto_gate1 = (uint32_t)data;
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE1 write %08x\n", s->auto_gate1);
        return MEMTX_OK;
    }
    if (s->auto_gate0_lab && addr == AON_AUTO_GATE_CTRL0) {
        s->auto_gate0 = (uint32_t)data;
        qemu_log_mask(LOG_UNIMP, "AUTO_GATE0 write %08x\n", s->auto_gate0);
        return MEMTX_OK;
    }
    if (port >= 0) {
        if (data & ~(uint64_t)(LPC_ENABLE | LPC_NUM)) {
            qemu_log_mask(LOG_GUEST_ERROR, "AON MTX: reserved bits +0x%04x\n",
                          (unsigned)addr);
            return MEMTX_ERROR;
        }
        s->aon_matrix[port] = data;
        qemu_log_mask(LOG_UNIMP, "AON MTX write +0x%04x %08x\n",
                      (unsigned)addr, s->aon_matrix[port]);
        return MEMTX_OK;
    }
    if (s->top_mtx_lab && addr == TOP_MTX_CTRL) {
        if (data & ~(uint64_t)TOP_MTX_VALID) {
            qemu_log_mask(LOG_GUEST_ERROR, "Top MTX: reserved bits\n");
            return MEMTX_ERROR;
        }
        s->top_mtx_ctrl = data;
        qemu_log_mask(LOG_UNIMP, "Top MTX write %08x\n", s->top_mtx_ctrl);
        return MEMTX_OK;
    }
    if (index >= 0) {
        if (data & ~(uint64_t)(LPC_ENABLE | LPC_NUM)) {
            qemu_log_mask(LOG_GUEST_ERROR, "Cluster LPC: reserved bits +0x%04x\n",
                          (unsigned)addr);
            return MEMTX_ERROR;
        }
        s->cluster_lpc[index] = data;
        qemu_log_mask(LOG_UNIMP, "Cluster LPC write +0x%04x %08x\n",
                      (unsigned)addr, s->cluster_lpc[index]);
        return MEMTX_OK;
    }
    if (aon_freq_reg(s, addr)) {
        return aon_freq_write(s, addr, data);
    }
    int i = aon_gate_index(addr);
    bool rst1 = (addr & 0xfff) == TS0_RST1;
    uint32_t *reg = rst1 ? &s->rst1 : &s->latch[i];
    uint32_t rst_mask = (s->ts0_present ? TS0_BIT : 0) |
                        (s->tmr2_present ? TMR2_RST : 0) |
                        (s->v3gpio_present ? GPIO_EB : 0) |
                        (s->documented_latch ?
                         ums512_aon_regs[aon_documented_index(TS0_RST1)].mask : 0);
    uint32_t mask = rst1 ? rst_mask : aon_gates[i].mask;

    if (s->documented_latch && !rst1) {
        /* The header also names bits that the Linux clock driver leaves alone. */
        mask |= ums512_aon_regs[aon_documented_index(addr)].mask;
    }
    uint32_t old = *reg;
    uint32_t bits = data;

    if (bits & ~mask) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON APB: unknown bits +0x%04x: %08x\n",
                      (unsigned)addr, bits & ~mask);
        return MEMTX_ERROR;
    }
    if (s->tmr2_present) {
        tmr2_update(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    }
    if (addr >= SPRD_GLB_CLR_ALIAS) {
        *reg &= ~bits;
    } else if (addr >= SPRD_GLB_SET_ALIAS) {
        *reg |= bits;
    } else {
        *reg = bits;
    }
    qemu_set_irq(s->efuse_gate, s->latch[aon_gate_index(TS0_EB1)] & 1);
    qemu_set_irq(s->timer_gate, tmr2_enabled(s));
    if (s->v3gpio_present && (s->rst1 & GPIO_EB)) {
        memset(s->v3gpio, 0, sizeof(s->v3gpio));
        gpio_update_irq(s);
    }
    if (s->tmr2_present && (s->rst1 & TMR2_RST)) {
        tmr2_reset(s);
    }
    if (s->ts0_present && (rst1 || (addr & 0xfff) == TS0_EB1)) {
        if (s->rst1 & TS0_BIT) {
            s->ts0_request = false;
        }
        ts0_sync(s, true);
    }
    qemu_log_mask(LOG_UNIMP, "AON APB +0x%04x: %08x -> %08x\n",
                  (unsigned)addr, old, *reg);
    return MEMTX_OK;
}

static const MemoryRegionOps aon_gate_ops = {
    .read = aon_gate_read,
    .write_with_attrs = aon_gate_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4,
               .accepts = aon_gate_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* V3 table observation only: do not synthesize latch or electrical state. */
static bool pin_trace_accepts(void *opaque, hwaddr addr, unsigned size,
                              bool write, MemTxAttrs attrs)
{
    bool ok = write && size == 4 && !(addr & 3) &&
              ((addr >= 4 && addr <= 0x2c4) ||
               (addr >= 0x434 && addr <= 0x6c4));
    if (!ok) {
        qemu_log_mask(LOG_GUEST_ERROR, "PIN trace: rejected %s +0x%04x\n",
                      write ? "write" : "read", (unsigned)addr);
    }
    return ok;
}

static void pin_trace_write(void *opaque, hwaddr addr, uint64_t data,
                            unsigned size)
{
    qemu_log_mask(LOG_UNIMP, "PIN trace +0x%04x %08x\n",
                  (unsigned)addr, (uint32_t)data);
}

static const MemoryRegionOps pin_trace_ops = {
    .write = pin_trace_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4,
               .accepts = pin_trace_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* 17 digital banks from the V3 table at 0x9f075c24. Do not invent levels for external inputs. */
static bool v3gpio_accepts(void *opaque, hwaddr addr, unsigned size,
                          bool write, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    bool enabled = (s->latch[aon_gate_index(TS0_EB1)] & GPIO_EB) &&
                   !(s->rst1 & GPIO_EB);
    unsigned reg = (addr % GPIO_BANK_SIZE) / 4;
    bool known = s->documented_latch ?
                 reg < GPIO_REGS && !(write && (reg == GPIO_RIS || reg == GPIO_MIS)) :
                 reg <= GPIO_DIR;
    bool valid = enabled && size == 4 && !(addr & 3) && known &&
                 addr < GPIO_BANKS * GPIO_BANK_SIZE;
    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "V3GPIO blocked +%x\n", (unsigned)addr);
    }
    return valid;
}

/* Input lines, as far as their level is known. */
static uint32_t gpio_inputs_high(K706AonGates *s, unsigned index)
{
    return s->gpio_level[index] & s->gpio_driven[index] & ~s->v3gpio[index][GPIO_DIR];
}

/*
 * A level interrupt follows the line; an edge interrupt stays until it is cleared.
 * The external levels are fixed here, so an edge never happens on its own.
 */
static uint32_t gpio_pending(K706AonGates *s, unsigned index)
{
    uint32_t *bank = s->v3gpio[index];
    uint32_t known = s->gpio_driven[index] & ~bank[GPIO_DIR];
    uint32_t active = ~(gpio_inputs_high(s, index) ^ bank[GPIO_IEV]) & known;

    return (bank[GPIO_IS] & active) | (bank[GPIO_RIS] & ~bank[GPIO_IS]);
}

static void gpio_update_irq(K706AonGates *s)
{
    bool pending = false;

    for (unsigned index = 0; index < GPIO_BANKS; index++) {
        pending |= (gpio_pending(s, index) & s->v3gpio[index][GPIO_IE]) != 0;
    }
    qemu_set_irq(s->gpio_irq, pending);
}

static MemTxResult v3gpio_read(void *opaque, hwaddr addr, uint64_t *value,
                              unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    unsigned index = addr / GPIO_BANK_SIZE;
    unsigned reg = (addr % GPIO_BANK_SIZE) / 4;
    uint32_t *bank = s->v3gpio[index];

    *value = bank[reg];
    if (reg == GPIO_RIS || reg == GPIO_MIS) {
        *value = gpio_pending(s, index) & (reg == GPIO_MIS ? bank[GPIO_IE] : UINT32_MAX);
        return MEMTX_OK;                /* read for all banks at every interrupt */
    }
    if (reg == GPIO_DATA) {
        uint32_t inputs = bank[1] & ~bank[2] & ~s->gpio_driven[index];
        if (inputs) {
            qemu_log_mask(LOG_GUEST_ERROR, "V3GPIO unknown inputs +%x %04x\n",
                          (unsigned)addr, inputs);
            *value = 0;
            return MEMTX_ERROR;
        }
        *value = ((bank[0] & bank[2]) | (s->gpio_level[index] & ~bank[2])) & bank[1];
    }
    qemu_log_mask(LOG_UNIMP, "V3GPIO R %x %04x\n", (unsigned)addr, (unsigned)*value);
    return MEMTX_OK;
}

static MemTxResult v3gpio_write(void *opaque, hwaddr addr, uint64_t value,
                               unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    uint32_t *bank = s->v3gpio[addr / GPIO_BANK_SIZE];
    uint32_t mask = (addr % GPIO_BANK_SIZE) ? 0xffff : bank[1] & bank[2];
    uint32_t *reg = &bank[(addr % GPIO_BANK_SIZE) / 4];
    if (value & ~0xffffULL) {
        qemu_log_mask(LOG_GUEST_ERROR, "V3GPIO invalid bits +%x\n", (unsigned)addr);
        return MEMTX_ERROR;
    }
    if (value & ~mask) {
        /*
         * The original driver, like Linux gpio-sprd.c, changes one line by
         * reading the whole DATA word and writing it back, input levels
         * included. Only lines selected as outputs take the new value.
         */
        qemu_log_mask(LOG_UNIMP, "V3GPIO input bits ignored +%x %04x\n",
                      (unsigned)addr, (unsigned)(value & ~mask));
    }
    if (reg == &bank[GPIO_IC]) {
        bank[GPIO_RIS] &= ~value;       /* clears edges, holds nothing itself */
    } else {
        *reg = (*reg & ~mask) | (value & mask);
    }
    gpio_update_irq(s);
    qemu_log_mask(LOG_UNIMP, "V3GPIO W %x %04x\n", (unsigned)addr, (unsigned)value);
    return MEMTX_OK;
}

static const MemoryRegionOps v3gpio_ops = {
    .read_with_attrs = v3gpio_read,
    .write_with_attrs = v3gpio_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = v3gpio_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/*
 * PWM0-3: clock selectors 0x32080238-0x32080244 (SEL[2:0], five documented
 * sources) and four channels at 0x32260000, stride 0x20. MOD and DUTY reach the
 * output together when DUTY is written; clearing ENABLE stops it at once.
 * Sources: Linux drivers/pwm/pwm-sprd.c, drivers/clk/sprd/ums512-clk.c, BSP
 * sprd_bl.c. Only words read by those drivers are readable. No waveform, pad
 * level or panel voltage. Zero after reset, and errors while the EB2 gate is
 * off, are lab policy.
 */
#define PWM_EB2       0x008
#define PWM_EB(n)     BIT(25 + (n))
#define PWM_PRESCALE  0x00
#define PWM_MOD       0x04
#define PWM_DUTY      0x08
#define PWM_PAT_LOW   0x10
#define PWM_PAT_HIGH  0x14
#define PWM_ENABLE    0x18

static const uint32_t pwm_clk_hz[] = { 32768, 26000000, 4000000, 25000000, 48000000 };

static MemTxResult pwm_clk_read(void *opaque, hwaddr addr, uint64_t *value,
                                unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    *value = s->pwm_sel[addr / 4];
    qemu_log_mask(LOG_UNIMP, "V3PWMCLK R %u %x\n", (unsigned)addr / 4, (unsigned)*value);
    return MEMTX_OK;
}

static MemTxResult pwm_clk_write(void *opaque, hwaddr addr, uint64_t value,
                                 unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    if (value >= ARRAY_SIZE(pwm_clk_hz)) {
        qemu_log_mask(LOG_GUEST_ERROR, "V3PWMCLK rejected %u %x\n",
                      (unsigned)addr / 4, (unsigned)value);
        return MEMTX_ERROR;
    }
    s->pwm_sel[addr / 4] = value;
    qemu_log_mask(LOG_UNIMP, "V3PWMCLK W %u %x\n", (unsigned)addr / 4, (unsigned)value);
    return MEMTX_OK;
}

static const MemoryRegionOps pwm_clk_ops = {
    .read_with_attrs = pwm_clk_read,
    .write_with_attrs = pwm_clk_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static uint32_t pwm_reg_mask(hwaddr reg, bool write)
{
    switch (reg) {
    case PWM_PRESCALE:
    case PWM_DUTY:
        return 0xffff;
    case PWM_ENABLE:
        return 1;
    case PWM_MOD:
        return write ? 0x3ff : 0;       /* U-Boot counts to 255, Linux to 1023 */
    case PWM_PAT_LOW:
    case PWM_PAT_HIGH:
        return write ? 0xffff : 0;
    default:
        return 0; /* DIV and VERSION: contents not established */
    }
}

static bool pwm_accepts(void *opaque, hwaddr addr, unsigned size, bool write,
                        MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    bool enabled = s->latch[aon_gate_index(PWM_EB2)] & PWM_EB(addr / 0x20);

    if (enabled && size == 4 && !(addr & 3) && pwm_reg_mask(addr % 0x20, write)) {
        return true;
    }
    qemu_log_mask(LOG_GUEST_ERROR, "V3PWM blocked %s +%x gate=%d\n",
                  write ? "write" : "read", (unsigned)addr, enabled);
    return false;
}

static MemTxResult pwm_read(void *opaque, hwaddr addr, uint64_t *value,
                            unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;

    *value = s->pwm_reg[addr / 0x20][(addr % 0x20) / 4];
    qemu_log_mask(LOG_UNIMP, "V3PWM R %x %04x\n", (unsigned)addr, (unsigned)*value);
    return MEMTX_OK;
}

static MemTxResult pwm_write(void *opaque, hwaddr addr, uint64_t value,
                             unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    unsigned channel = addr / 0x20;
    hwaddr reg = addr % 0x20;
    uint32_t *regs = s->pwm_reg[channel];

    if (value & ~(uint64_t)pwm_reg_mask(reg, true)) {
        qemu_log_mask(LOG_GUEST_ERROR, "V3PWM invalid bits +%x %x\n",
                      (unsigned)addr, (unsigned)value);
        return MEMTX_ERROR;
    }
    regs[reg / 4] = value;
    qemu_log_mask(LOG_UNIMP, "V3PWM W %x %04x\n", (unsigned)addr, (unsigned)value);
    if (reg == PWM_DUTY) {
        s->pwm_out[channel][0] = regs[PWM_MOD / 4];
        s->pwm_out[channel][1] = regs[PWM_DUTY / 4];
    }
    if (reg == PWM_DUTY || reg == PWM_ENABLE) {
        qemu_log_mask(LOG_UNIMP, "V3PWM output %u enable=%u duty=%u/%u prescale=%u clock=%u Hz\n",
                      channel, regs[PWM_ENABLE / 4], s->pwm_out[channel][1],
                      s->pwm_out[channel][0], regs[PWM_PRESCALE / 4],
                      pwm_clk_hz[s->pwm_sel[channel]]);
    }
    return MEMTX_OK;
}

static const MemoryRegionOps pwm_ops = {
    .read_with_attrs = pwm_read,
    .write_with_attrs = pwm_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = pwm_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void aon_gate_init(Object *obj)
{
    K706AonGates *s = K706_AON_GATES(obj);
    memory_region_init_io(&s->regs, obj, &aon_gate_ops, s,
                          TYPE_K706_AON_GATES, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->regs);
    memory_region_init_io(&s->ts0_regs, obj, &ts0_ops, s, "apcputs0", 0x24);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->ts0_regs);
    memory_region_init_io(&s->tmr2_regs, obj, &tmr2_ops, s, "aon-tmr2", 0x20);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->tmr2_regs);
    memory_region_init_io(&s->pin_trace, obj, &pin_trace_ops, s,
                          "k706-pin-trace", 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->pin_trace);
    memory_region_init_io(&s->v3gpio_regs, obj, &v3gpio_ops, s, "k706-v3gpio",
                          GPIO_BANKS * GPIO_BANK_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->v3gpio_regs);
    memory_region_init_io(&s->pwm_clk_regs, obj, &pwm_clk_ops, s, "k706-pwm-clk", 0x10);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->pwm_clk_regs);
    memory_region_init_io(&s->pwm_regs, obj, &pwm_ops, s, "k706-pwm", 0x80);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->pwm_regs);
    for (unsigned i = 0; i < ARRAY_SIZE(s->pwm_out); i++) {
        g_autofree char *mod = g_strdup_printf("pwm%u-mod", i);
        g_autofree char *duty = g_strdup_printf("pwm%u-duty", i);

        object_property_add_uint32_ptr(obj, mod, &s->pwm_out[i][0], OBJ_PROP_FLAG_READ);
        object_property_add_uint32_ptr(obj, duty, &s->pwm_out[i][1], OBJ_PROP_FLAG_READ);
    }
    s->ts0_out = qdev_init_clock_out(DEVICE(obj), "ts0-out");
    qdev_init_gpio_out_named(DEVICE(obj), &s->efuse_gate, "efuse-gate", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->timer_gate, "timer-gate", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->gpio_irq, "gpio-irq", 1);
    object_property_add_uint32_ptr(obj, "ts0-output-hz", &s->ts0_output_hz,
                                   OBJ_PROP_FLAG_READ);
}

static void aon_gate_reset(DeviceState *dev)
{
    K706AonGates *s = K706_AON_GATES(dev);

    memset(s->documented, 0, sizeof(s->documented));
    s->documented[AON_BOND_OPT0 / 4] = s->bond_opt0;
    /* Explicit lab baseline. The SPL handoff values are not captured. */
    memset(s->latch, 0, sizeof(s->latch));
    memset(s->v3gpio, 0, sizeof(s->v3gpio));
    gpio_update_irq(s);
    memset(s->pwm_sel, 0, sizeof(s->pwm_sel));
    memset(s->pwm_reg, 0, sizeof(s->pwm_reg));
    memset(s->pwm_out, 0, sizeof(s->pwm_out));
    rc100m_reset(s);
    auto_gate3_reset(s);
    auto_gate1_reset(s);
    auto_gate0_reset(s);
    aon_matrix_reset(s);
    top_mtx_reset(s);
    cluster_reset(s);
    s->freq_ctrl = 0;
    s->lp_sel = 0;
    tmr2_reset(s);
    s->ts0_request = false;
    s->rst1 = 0;
    if (s->ts0_present && s->ts0_handoff) {
        s->latch[aon_gate_index(TS0_EB1)] = TS0_BIT;
    }
    ts0_sync(s, true);
    qemu_log_mask(LOG_UNIMP, "AON APB: synthetic reset EB1=%08x\n",
                  s->latch[aon_gate_index(TS0_EB1)]);
}

static int ts0_post_load(void *opaque, int version)
{
    K706AonGates *s = opaque;

    if (version < 2) {
        s->rst1 = 0;
        s->ts0_request = false;
    }
    if (version < 3) {
        tmr2_reset(s);
    }
    if (version < 12) {
        rc100m_reset(s);
    }
    if ((s->rc100m_cfg & ~RC100M_CONFIG) ||
        (!s->rc100m_lab && s->rc100m_cfg)) {
        return -EINVAL;
    }
    if (version < 11) {
        auto_gate3_reset(s);
    }
    if ((s->auto_gate3 & ~AUTO_GATE3_VALID) ||
        (!s->auto_gate3_lab && s->auto_gate3)) {
        return -EINVAL;
    }
    if (version < 10) {
        auto_gate1_reset(s);
    }
    if ((s->auto_gate1 & ~AUTO_GATE1_VALID) ||
        (!s->auto_gate1_lab && s->auto_gate1)) {
        return -EINVAL;
    }
    if (version < 9) {
        auto_gate0_reset(s);
    }
    if (!s->auto_gate0_lab && s->auto_gate0) {
        return -EINVAL;
    }
    if (version < 8) {
        aon_matrix_reset(s);
    }
    for (unsigned i = 0; i < ARRAY_SIZE(s->aon_matrix); i++) {
        if ((s->aon_matrix[i] & ~(LPC_ENABLE | LPC_NUM)) ||
            (!aon_matrix_present(s, i) && s->aon_matrix[i])) {
            return -EINVAL;
        }
    }
    if (version < 7) {
        top_mtx_reset(s);
    }
    if ((s->top_mtx_ctrl & ~TOP_MTX_VALID) ||
        (!s->top_mtx_lab && s->top_mtx_ctrl)) {
        return -EINVAL;
    }
    if (version < 5) {
        cluster_reset(s);
    } else if (version < 6) {
        for (unsigned i = 4; i < ARRAY_SIZE(cluster_offsets); i++) {
            s->cluster_lpc[i] = cluster_present(s, i) ? s->lpc_initial_num << 1 : 0;
        }
    }
    for (unsigned i = 0; i < ARRAY_SIZE(cluster_offsets); i++) {
        if ((s->cluster_lpc[i] & ~(LPC_ENABLE | LPC_NUM)) ||
            (!cluster_present(s, i) && s->cluster_lpc[i])) {
            return -EINVAL;
        }
    }
    if (version < 4) {
        s->freq_ctrl = 0;
        s->lp_sel = 0;
    }
    if ((s->freq_ctrl & ~AON_FREQ_ENABLES) || (s->lp_sel & ~AON_LP_MASK) ||
        (!s->freq_lab && s->freq_ctrl) || (!s->lp_sel_lab && s->lp_sel)) {
        return -EINVAL;
    }
    if ((s->rst1 & ~(TS0_BIT | TMR2_RST)) ||
        (s->ts0_request && (s->rst1 & TS0_BIT)) ||
        (!s->ts0_present && ((s->rst1 & TS0_BIT) || s->ts0_request)) ||
        (!s->tmr2_present && ((s->rst1 & TMR2_RST) || s->tmr2_load ||
                              s->tmr2_run)) ||
        ((s->rst1 & TMR2_RST) && (s->tmr2_load || s->tmr2_run)) ||
        s->tmr2_stamp < 0 || s->tmr2_units < 0 ||
        s->tmr2_units > (int64_t)s->tmr2_load * 1000) {
        return -EINVAL;
    }
    ts0_sync(s, false);
    return 0;
}

static bool aon_documented_needed(void *opaque)
{
    return K706_AON_GATES(opaque)->documented_latch;
}

static int aon_documented_post_load(void *opaque, int version)
{
    gpio_update_irq(opaque);
    return 0;
}

static const VMStateDescription vmstate_aon_documented = {
    .name = "k706-aon-gates/documented",
    .version_id = 2,
    .minimum_version_id = 1,
    .needed = aon_documented_needed,
    .post_load = aon_documented_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(documented, K706AonGates, 0x1000 / 4),
        VMSTATE_UINT32_2DARRAY_V(v3gpio, K706AonGates, GPIO_BANKS, GPIO_REGS, 2),
        VMSTATE_UINT32_ARRAY_V(pwm_sel, K706AonGates, 4, 2),
        VMSTATE_UINT32_2DARRAY_V(pwm_reg, K706AonGates, 4, 8, 2),
        VMSTATE_UINT32_2DARRAY_V(pwm_out, K706AonGates, 4, 2, 2),
        VMSTATE_END_OF_LIST()
    },
};

static const VMStateDescription vmstate_aon_gates = {
    .name = TYPE_K706_AON_GATES,
    .post_load = ts0_post_load,
    .version_id = 12,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(latch, K706AonGates, ARRAY_SIZE(aon_gates)),
        VMSTATE_UINT32_V(rst1, K706AonGates, 2),
        VMSTATE_BOOL_V(ts0_request, K706AonGates, 2),
        VMSTATE_BOOL_V(tmr2_run, K706AonGates, 3),
        VMSTATE_UINT32_V(tmr2_load, K706AonGates, 3),
        VMSTATE_INT64_V(tmr2_stamp, K706AonGates, 3),
        VMSTATE_INT64_V(tmr2_units, K706AonGates, 3),
        VMSTATE_UINT32_V(freq_ctrl, K706AonGates, 4),
        VMSTATE_UINT32_V(lp_sel, K706AonGates, 4),
        VMSTATE_UINT32_V(cluster_lpc[0], K706AonGates, 5),
        VMSTATE_UINT32_V(cluster_lpc[1], K706AonGates, 5),
        VMSTATE_UINT32_V(cluster_lpc[2], K706AonGates, 5),
        VMSTATE_UINT32_V(cluster_lpc[3], K706AonGates, 5),
        VMSTATE_UINT32_V(cluster_lpc[4], K706AonGates, 6),
        VMSTATE_UINT32_V(cluster_lpc[5], K706AonGates, 6),
        VMSTATE_UINT32_V(cluster_lpc[6], K706AonGates, 6),
        VMSTATE_UINT32_V(cluster_lpc[7], K706AonGates, 6),
        VMSTATE_UINT32_V(top_mtx_ctrl, K706AonGates, 7),
        VMSTATE_UINT32_ARRAY_V(aon_matrix, K706AonGates, 18, 8),
        VMSTATE_UINT32_V(auto_gate0, K706AonGates, 9),
        VMSTATE_UINT32_V(auto_gate1, K706AonGates, 10),
        VMSTATE_UINT32_V(auto_gate3, K706AonGates, 11),
        VMSTATE_UINT32_V(rc100m_cfg, K706AonGates, 12),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &vmstate_aon_documented,
        NULL
    },
};

static const Property ts0_properties[] = {
    DEFINE_PROP_BOOL("documented-latch", K706AonGates, documented_latch, false),
    DEFINE_PROP_UINT32("bond-opt0", K706AonGates, bond_opt0, 0),
    DEFINE_PROP_BOOL("rc100m-lab", K706AonGates, rc100m_lab, false),
    DEFINE_PROP_UINT32("rc100m-initial", K706AonGates, rc100m_initial, 0),
    DEFINE_PROP_BOOL("auto-gate3-lab", K706AonGates, auto_gate3_lab, false),
    DEFINE_PROP_UINT32("auto-gate3-initial", K706AonGates, auto_gate3_initial, 0),
    DEFINE_PROP_BOOL("auto-gate1-lab", K706AonGates, auto_gate1_lab, false),
    DEFINE_PROP_UINT32("auto-gate1-initial", K706AonGates, auto_gate1_initial, 0),
    DEFINE_PROP_BOOL("auto-gate0-lab", K706AonGates, auto_gate0_lab, false),
    DEFINE_PROP_UINT32("auto-gate0-initial", K706AonGates, auto_gate0_initial, 0),
    DEFINE_PROP_BOOL("aon-m0-lab", K706AonGates, aon_m0_lab, false),
    DEFINE_PROP_BOOL("aon-matrix-lab", K706AonGates, aon_matrix_lab, false),
    DEFINE_PROP_UINT16("aon-matrix-num", K706AonGates, aon_matrix_initial_num, 0),
    DEFINE_PROP_BOOL("top-mtx-lab", K706AonGates, top_mtx_lab, false),
    DEFINE_PROP_UINT16("top-mtx-num", K706AonGates, top_mtx_initial_num, 0),
    DEFINE_PROP_BOOL("atb-lab", K706AonGates, atb_lab, false),
    DEFINE_PROP_BOOL("cluster-lab", K706AonGates, cluster_lab, false),
    DEFINE_PROP_BOOL("debug-pwr-lab", K706AonGates, debug_pwr_lab, false),
    DEFINE_PROP_BOOL("debug-group-lab", K706AonGates, debug_group_lab, false),
    DEFINE_PROP_UINT16("lpc-initial-num", K706AonGates, lpc_initial_num, 0),
    DEFINE_PROP_BOOL("freq-lab", K706AonGates, freq_lab, false),
    DEFINE_PROP_BOOL("lp-sel-lab", K706AonGates, lp_sel_lab, false),
    DEFINE_PROP_UINT32("master-busy-lab", K706AonGates, master_busy, 0),
    DEFINE_PROP_BOOL("id-lab", K706AonGates, id_lab, false),
    DEFINE_PROP_UINT32("id-low", K706AonGates, id_low, 0),
    DEFINE_PROP_UINT32("id-high", K706AonGates, id_high, 0),
    DEFINE_PROP_UINT32("id-version", K706AonGates, id_version, 0),
    DEFINE_PROP_BOOL("v3gpio-present", K706AonGates, v3gpio_present, false),
    DEFINE_PROP_STRING("gpio-inputs", K706AonGates, gpio_inputs),
    DEFINE_PROP_BOOL("tmr2-present", K706AonGates, tmr2_present, false),
    DEFINE_PROP_BOOL("ts0-present", K706AonGates, ts0_present, false),
    DEFINE_PROP_BOOL("ts0-handoff", K706AonGates, ts0_handoff, false),
    DEFINE_PROP_UINT32("ts0-rate", K706AonGates, ts0_rate, 26000000),
};

/*
 * gpio-inputs: external levels chosen by the operator, "line=level" joined by
 * colons. They are test stimuli, not hardware defaults: reading any input that
 * is not listed stays an error. Resets do not change them.
 */
static void aon_gate_realize(DeviceState *dev, Error **errp)
{
    K706AonGates *s = K706_AON_GATES(dev);
    g_auto(GStrv) items = NULL;

    if (!s->gpio_inputs) {
        return;
    }
    if (!s->v3gpio_present) {
        error_setg(errp, "gpio-inputs requires the V3 GPIO banks");
        return;
    }
    items = g_strsplit(s->gpio_inputs, ":", -1);
    for (unsigned i = 0; items[i]; i++) {
        const char *end;
        unsigned line, level;

        if (qemu_strtoui(items[i], &end, 10, &line) || *end != '=' ||
            qemu_strtoui(end + 1, NULL, 10, &level) || level > 1 ||
            line >= ARRAY_SIZE(s->gpio_driven) * 16 ||
            (s->gpio_driven[line / 16] & BIT(line % 16))) {
            error_setg(errp, "Invalid or repeated gpio-inputs entry '%s'", items[i]);
            return;
        }
        s->gpio_driven[line / 16] |= BIT(line % 16);
        s->gpio_level[line / 16] |= level << (line % 16);
    }
}

static void aon_gate_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->realize = aon_gate_realize;
    device_class_set_props(dc, ts0_properties);
    dc->vmsd = &vmstate_aon_gates;
    device_class_set_legacy_reset(dc, aon_gate_reset);
}

static const TypeInfo aon_gate_info = {
    .name = TYPE_K706_AON_GATES,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706AonGates),
    .instance_init = aon_gate_init,
    .class_init = aon_gate_class_init,
};

/* SharkL5Pro AP APB: EB[31:0], RST[22:0], 32-bit transactions.
 * UARTs, selected I2C and CE, and the optional eMMC clock use actual lines.
 * The zero handoff and errors on unmodelled accesses are lab policy.
 */
#define TYPE_K706_AP_APB "k706-ap-apb"
OBJECT_DECLARE_SIMPLE_TYPE(K706ApApb, K706_AP_APB)

#define AP_I2C_PORTS    5
#define AP_I2C_EB       9       /* I2C0_EB; the other ports follow */
#define AP_I2C_RST      8       /* I2C0_SOFT_RST */

struct K706ApApb {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    uint32_t boot_eb;           /* gates that the mask ROM leaves open */
    uint32_t eb;
    uint32_t rst;
    qemu_irq uart_gate[3];
    qemu_irq uart_reset[3];
    qemu_irq i2c_control[AP_I2C_PORTS][2];  /* I2C0-4: clock gate, reset */
    qemu_irq ce_control[2];
    qemu_irq emmc_eb;         /* bit 25: optional direct-clock model */
};

#define AP_RST_MASK 0x007fffffU

static void ap_apb_sync(K706ApApb *s)
{
    for (int port = 0; port < AP_I2C_PORTS; port++) {
        qemu_set_irq(s->i2c_control[port][1], (s->rst >> (AP_I2C_RST + port)) & 1);
        qemu_set_irq(s->i2c_control[port][0], (s->eb >> (AP_I2C_EB + port)) & 1);
    }
    /* CE_SEC_EB and CE_SEC_SOFT_RST */
    qemu_set_irq(s->ce_control[1], (s->rst >> 20) & 1);
    qemu_set_irq(s->ce_control[0], (s->eb >> 30) & 1);
    qemu_set_irq(s->emmc_eb, (s->eb >> 25) & 1);
    for (int port = 0; port < 3; port++) {
        qemu_set_irq(s->uart_reset[port], (s->rst >> (13 + port)) & 1);
        qemu_set_irq(s->uart_gate[port], (s->eb >> (14 + port)) & 1);
    }
}

static bool ap_apb_accepts(void *opaque, hwaddr addr, unsigned size,
                           bool write, MemTxAttrs attrs)
{
    bool valid = size == 4 && (addr & 0xfff) <= 4 && !(addr & 3) &&
                 addr < (write ? 0x3000 : 0x1000);
    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "AP APB unsupported %s +0x%04x/%u\n",
                      write ? "write" : "read", (unsigned)addr, size);
    }
    return valid;
}

static uint64_t ap_apb_read(void *opaque, hwaddr addr, unsigned size)
{
    K706ApApb *s = opaque;
    return addr == 0 ? s->eb : s->rst;
}

static MemTxResult ap_apb_write(void *opaque, hwaddr addr, uint64_t data,
                                unsigned size, MemTxAttrs attrs)
{
    K706ApApb *s = opaque;
    uint32_t *reg = (addr & 4) ? &s->rst : &s->eb;
    uint32_t old = *reg;
    uint32_t bits = data;

    if (reg == &s->rst && (bits & ~AP_RST_MASK)) {
        qemu_log_mask(LOG_GUEST_ERROR, "AP APB reserved RST bits: %08x\n", bits);
        return MEMTX_ERROR;
    }
    if (addr >= SPRD_GLB_CLR_ALIAS) {
        *reg &= ~bits;
    } else if (addr >= SPRD_GLB_SET_ALIAS) {
        *reg |= bits;
    } else {
        *reg = bits;
    }
    ap_apb_sync(s);
    qemu_log_mask(LOG_UNIMP, "AP APB %s +0x%04x: %08x -> %08x (UARTs wired)\n",
                  reg == &s->eb ? "EB" : "RST", (unsigned)addr, old, *reg);
    return MEMTX_OK;
}

static const MemoryRegionOps ap_apb_ops = {
    .read = ap_apb_read,
    .write_with_attrs = ap_apb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4,
               .accepts = ap_apb_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void ap_apb_reset(DeviceState *dev)
{
    K706ApApb *s = K706_AP_APB(dev);
    s->eb = s->boot_eb;
    s->rst = 0;
    ap_apb_sync(s);
}

static int ap_apb_post_load(void *opaque, int version)
{
    K706ApApb *s = opaque;
    if (s->rst & ~AP_RST_MASK) {
        return -EINVAL;
    }
    ap_apb_sync(s);
    return 0;
}

static const VMStateDescription vmstate_ap_apb = {
    .name = TYPE_K706_AP_APB,
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = ap_apb_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(eb, K706ApApb),
        VMSTATE_UINT32(rst, K706ApApb),
        VMSTATE_END_OF_LIST()
    },
};

static void ap_apb_init(Object *obj)
{
    K706ApApb *s = K706_AP_APB(obj);
    memory_region_init_io(&s->mmio, obj, &ap_apb_ops, s, TYPE_K706_AP_APB, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mmio);
    for (int port = 0; port < AP_I2C_PORTS; port++) {
        g_autofree char *name = g_strdup_printf("i2c%d-control", port);

        qdev_init_gpio_out_named(DEVICE(obj), s->i2c_control[port], name, 2);
    }
    qdev_init_gpio_out_named(DEVICE(obj), s->ce_control, "ce-control", 2);
    qdev_init_gpio_out_named(DEVICE(obj), &s->emmc_eb, "emmc-eb", 1);
    qdev_init_gpio_out_named(DEVICE(obj), s->uart_gate, "uart-gate", 3);
    qdev_init_gpio_out_named(DEVICE(obj), s->uart_reset, "uart-reset", 3);
}

static const Property ap_apb_properties[] = {
    DEFINE_PROP_UINT32("boot-eb", K706ApApb, boot_eb, 0),
};

static void ap_apb_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->vmsd = &vmstate_ap_apb;
    device_class_set_props(dc, ap_apb_properties);
    device_class_set_legacy_reset(dc, ap_apb_reset);
}

static const TypeInfo ap_apb_info = {
    .name = TYPE_K706_AP_APB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706ApApb),
    .instance_init = ap_apb_init,
    .class_init = ap_apb_class_init,
};

/* K706 V3 lab: opt-in word windows. Only OVERHEAT_CTRL overlays AON, no
 * synthesized ready bits. Only the documented configuration masks. */
#define TYPE_K706_V3_REGS "k706-v3-regs"
OBJECT_DECLARE_SIMPLE_TYPE(K706V3Regs, K706_V3_REGS)

static const struct {
    uint32_t addr;
    uint32_t mask;
    const char *name;
} v3_layout[] = {
    { 0x322a00a4, 0x00000007, "TOP_DVFS_CLK_CTRL" },
    { 0x322a802c, 0x00000003, "CGM_APCPU_DVFS_CLK_GATE_CTRL" },
    { 0x7170003c, 0x00000003, "CGM_AP_DVFS_CLK_GATE_CTRL" },
    { 0x322a0128, 0x00ffffff, "DIALOG_DCDC_CPU1_VOL_TUNE_DOWN_CFG" },
    { 0x322a0124, 0x00ffffff, "DIALOG_DCDC_CPU1_VOL_TUNE_UP_CFG" },
    { 0x323c00d8, 0x00007fff, "MPLL2_SCU_DVFS_INDEX7" },
    { 0x323c00d4, 0x00007fff, "MPLL2_SCU_DVFS_INDEX6" },
    { 0x323c00d0, 0x00007fff, "MPLL2_SCU_DVFS_INDEX5" },
    { 0x323c00cc, 0x00007fff, "MPLL2_SCU_DVFS_INDEX4" },
    { 0x323c00c8, 0x00007fff, "MPLL2_SCU_DVFS_INDEX3" },
    { 0x322a82cc, 0x00ffffff, "APCPU_FREQ_UPD_TYPE_CFG" },
    { 0x322a00e8, 0x0003ffff, "DCDC_MM_DVFS_VOLTAGE_VALUE1" },
    { 0x322a8214, 0x0000000f, "ANANKE_DVFS_INDEX_CFG" },
    { 0x322a8224, 0x0000000f, "PROMETHEUS_DVFS_INDEX_CFG" },
    { 0x327d022c, 0x00000777, "OVERHEAT_CTRL" },
    { 0x20200090, 0x00000007, "CGM_EMMC_2X_CFG" },
};

typedef struct V3Port {
    MemoryRegion mmio;
    K706V3Regs *owner;
    unsigned index;
} V3Port;

struct K706V3Regs {
    SysBusDevice parent_obj;
    V3Port ports[ARRAY_SIZE(v3_layout)];
    uint32_t values[ARRAY_SIZE(v3_layout)];
    uint32_t stage;
    uint32_t initial;
};

static uint64_t v3_read(void *opaque, hwaddr off, unsigned size)
{
    V3Port *p = opaque;
    unsigned i = p->index;
    uint32_t value = p->owner->values[i];
    qemu_log_mask(LOG_UNIMP, "V3REG R %08x %08x\n", v3_layout[i].addr, value);
    return value;
}

static MemTxResult v3_write(void *opaque, hwaddr off, uint64_t data,
                            unsigned size, MemTxAttrs attrs)
{
    V3Port *p = opaque;
    unsigned i = p->index;
    if (data & ~(uint64_t)v3_layout[i].mask) {
        qemu_log_mask(LOG_GUEST_ERROR, "V3REG rejected %08x\n", v3_layout[i].addr);
        return MEMTX_ERROR;
    }
    p->owner->values[i] = data;
    qemu_log_mask(LOG_UNIMP, "V3REG W %08x %08x\n", v3_layout[i].addr,
                  (uint32_t)data);
    return MEMTX_OK;
}

static const MemoryRegionOps v3_ops = {
    .read = v3_read,
    .write_with_attrs = v3_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void v3_reset(DeviceState *dev)
{
    K706V3Regs *s = K706_V3_REGS(dev);
    for (unsigned i = 0; i < ARRAY_SIZE(v3_layout); i++) {
        s->values[i] = i < 3 && i < s->stage ? s->initial & v3_layout[i].mask : 0;
    }
}

static void v3_realize(DeviceState *dev, Error **errp)
{
    K706V3Regs *s = K706_V3_REGS(dev);
    if (s->stage > ARRAY_SIZE(v3_layout) || s->initial > 7) {
        error_setg(errp, "Invalid V3 stage or initial field");
        return;
    }
    for (unsigned i = 0; i < s->stage; i++) {
        V3Port *p = &s->ports[i];
        p->owner = s;
        p->index = i;
        memory_region_init_io(&p->mmio, OBJECT(s), &v3_ops, p, v3_layout[i].name, 4);
        sysbus_init_mmio(SYS_BUS_DEVICE(s), &p->mmio);
        if (v3_layout[i].addr == 0x327d022c) {
            /* One documented word inside the existing AON gates aperture. */
            sysbus_mmio_map_overlap(SYS_BUS_DEVICE(s), i, v3_layout[i].addr, 1);
        } else {
            sysbus_mmio_map(SYS_BUS_DEVICE(s), i, v3_layout[i].addr);
        }
    }
}

static const Property v3_props[] = {
    DEFINE_PROP_UINT32("stage", K706V3Regs, stage, 0),
    DEFINE_PROP_UINT32("initial", K706V3Regs, initial, 0),
};

static const VMStateDescription v3_vmstate = {
    .name = TYPE_K706_V3_REGS,
    .unmigratable = 1,
};

static void v3_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->vmsd = &v3_vmstate;
    dc->realize = v3_realize;
    device_class_set_props(dc, v3_props);
    device_class_set_legacy_reset(dc, v3_reset);
}

static const TypeInfo v3_info = {
    .name = TYPE_K706_V3_REGS,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706V3Regs),
    .class_init = v3_class_init,
};

static void sprd_glb_register_types(void)
{
    type_register_static(&sprd_glb_info);
    type_register_static(&aon_gate_info);
    type_register_static(&ap_apb_info);
    type_register_static(&v3_info);
}

type_init(sprd_glb_register_types)
