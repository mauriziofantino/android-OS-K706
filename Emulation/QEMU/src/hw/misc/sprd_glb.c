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
#include "hw/core/qdev-properties.h"
#include "hw/core/clock.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-clock.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"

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

static uint32_t sprd_glb_value(SPRDGlbState *s, uint32_t reg)
{
    uint32_t value = s->regs[reg / 4];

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

    g_free(s->regs);
    g_free(s->reported);
}

static const VMStateDescription vmstate_sprd_glb = {
    .name = TYPE_SPRD_GLB,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_EQUAL(nregs, SPRDGlbState),
        VMSTATE_VARRAY_UINT32(regs, SPRDGlbState, nregs, 0, vmstate_info_uint32, uint32_t),
        VMSTATE_END_OF_LIST()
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
    uint32_t ts0_rst1;
};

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
#define TS0_EB1       0x004
#define TS0_RST1      0x010

static bool ts0_enabled(K706AonGates *s)
{
    return (s->latch[aon_gate_index(TS0_EB1)] & TS0_BIT) && !s->ts0_rst1;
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

    if (!ts0_enabled(s) || data > 1) {
        qemu_log_mask(LOG_GUEST_ERROR,
                      "APCPUTS0 rejected: EB1=%08x RST1=%08x value=%08x\n",
                      s->latch[aon_gate_index(TS0_EB1)], s->ts0_rst1,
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

static bool aon_gate_accepts(void *opaque, hwaddr addr, unsigned size,
                             bool write, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    bool rst1 = s->ts0_present && (addr & 0xfff) == TS0_RST1;

    /* Do not invent readback semantics for write aliases. */
    bool valid = size == 4 && addr < (write ? 0x3000 : 0x1000) &&
                 (rst1 || aon_gate_index(addr) >= 0);
    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON APB: unsupported %s +0x%04x/%u\n",
                      write ? "write" : "read", (unsigned)addr, size);
    }
    return valid;
}

static uint64_t aon_gate_read(void *opaque, hwaddr addr, unsigned size)
{
    K706AonGates *s = opaque;
    if (addr == TS0_RST1) {
        return s->ts0_rst1;
    }
    return s->latch[aon_gate_index(addr)];
}

static MemTxResult aon_gate_write(void *opaque, hwaddr addr, uint64_t data,
                                  unsigned size, MemTxAttrs attrs)
{
    K706AonGates *s = opaque;
    int i = aon_gate_index(addr);
    bool rst1 = (addr & 0xfff) == TS0_RST1;
    uint32_t *reg = rst1 ? &s->ts0_rst1 : &s->latch[i];
    uint32_t mask = rst1 ? TS0_BIT : aon_gates[i].mask;
    uint32_t old = *reg;
    uint32_t bits = data;

    if (bits & ~mask) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON APB: unknown bits +0x%04x: %08x\n",
                      (unsigned)addr, bits & ~mask);
        return MEMTX_ERROR;
    }
    if (addr >= SPRD_GLB_CLR_ALIAS) {
        *reg &= ~bits;
    } else if (addr >= SPRD_GLB_SET_ALIAS) {
        *reg |= bits;
    } else {
        *reg = bits;
    }
    if (s->ts0_present && (rst1 || (addr & 0xfff) == TS0_EB1)) {
        if (s->ts0_rst1) {
            s->ts0_request = false;
        }
        ts0_sync(s, true);
    }
    qemu_log_mask(LOG_UNIMP, "AON APB +0x%04x: %08x -> %08x (latch only)\n",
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

static void aon_gate_init(Object *obj)
{
    K706AonGates *s = K706_AON_GATES(obj);
    memory_region_init_io(&s->regs, obj, &aon_gate_ops, s,
                          TYPE_K706_AON_GATES, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->regs);
    memory_region_init_io(&s->ts0_regs, obj, &ts0_ops, s, "apcputs0", 4);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->ts0_regs);
    s->ts0_out = qdev_init_clock_out(DEVICE(obj), "ts0-out");
    object_property_add_uint32_ptr(obj, "ts0-output-hz", &s->ts0_output_hz,
                                   OBJ_PROP_FLAG_READ);
}

static void aon_gate_reset(DeviceState *dev)
{
    K706AonGates *s = K706_AON_GATES(dev);
    /* Explicit lab baseline. The SPL handoff values are not captured. */
    memset(s->latch, 0, sizeof(s->latch));
    s->ts0_request = false;
    s->ts0_rst1 = 0;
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
        s->ts0_rst1 = 0;
        s->ts0_request = false;
    }
    if ((s->ts0_rst1 & ~TS0_BIT) || (s->ts0_request && s->ts0_rst1) ||
        (!s->ts0_present && (s->ts0_rst1 || s->ts0_request))) {
        return -EINVAL;
    }
    ts0_sync(s, false);
    return 0;
}

static const VMStateDescription vmstate_aon_gates = {
    .name = TYPE_K706_AON_GATES,
    .post_load = ts0_post_load,
    .version_id = 2,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(latch, K706AonGates, ARRAY_SIZE(aon_gates)),
        VMSTATE_UINT32_V(ts0_rst1, K706AonGates, 2),
        VMSTATE_BOOL_V(ts0_request, K706AonGates, 2),
        VMSTATE_END_OF_LIST()
    },
};

static const Property ts0_properties[] = {
    DEFINE_PROP_BOOL("ts0-present", K706AonGates, ts0_present, false),
    DEFINE_PROP_BOOL("ts0-handoff", K706AonGates, ts0_handoff, false),
    DEFINE_PROP_UINT32("ts0-rate", K706AonGates, ts0_rate, 26000000),
};

static void aon_gate_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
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
 * UARTs are wired. Other fields store state only, not peripheral models.
 * The zero handoff and errors on unmodelled accesses are lab policy.
 */
#define TYPE_K706_AP_APB "k706-ap-apb"
OBJECT_DECLARE_SIMPLE_TYPE(K706ApApb, K706_AP_APB)

struct K706ApApb {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    uint32_t eb;
    uint32_t rst;
    qemu_irq uart_gate[3];
    qemu_irq uart_reset[3];
    qemu_irq i2c0_control[2];
};

#define AP_RST_MASK 0x007fffffU

static void ap_apb_sync(K706ApApb *s)
{
    qemu_set_irq(s->i2c0_control[1], (s->rst >> 8) & 1);
    qemu_set_irq(s->i2c0_control[0], (s->eb >> 9) & 1);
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
    s->eb = 0;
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
    qdev_init_gpio_out_named(DEVICE(obj), s->i2c0_control, "i2c0-control", 2);
    qdev_init_gpio_out_named(DEVICE(obj), s->uart_gate, "uart-gate", 3);
    qdev_init_gpio_out_named(DEVICE(obj), s->uart_reset, "uart-reset", 3);
}

static void ap_apb_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->vmsd = &vmstate_ap_apb;
    device_class_set_legacy_reset(dc, ap_apb_reset);
}

static const TypeInfo ap_apb_info = {
    .name = TYPE_K706_AP_APB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706ApApb),
    .instance_init = ap_apb_init,
    .class_init = ap_apb_class_init,
};

static void sprd_glb_register_types(void)
{
    type_register_static(&sprd_glb_info);
    type_register_static(&aon_gate_info);
    type_register_static(&ap_apb_info);
}

type_init(sprd_glb_register_types)
