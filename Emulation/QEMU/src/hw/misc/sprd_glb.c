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

static void sprd_glb_register_types(void)
{
    type_register_static(&sprd_glb_info);
}

type_init(sprd_glb_register_types)
