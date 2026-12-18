/*
 * UNISOC MIPI DSI host r3p1 and its D-PHY window (UMS512 / sharkl5Pro) for the
 * K706 NEXT testbench.
 *
 * The original vendor Linux 4.14 kernel (drivers/gpu/drm/sprd/sprd_dsi.c,
 * dsi/core/dsi_ctrl_r1p0.c, sprd_dphy.c) maps the DSI host and the D-PHY at
 * 0x20400000. On the first encoder enable the original kernel does not program
 * the DSI host, the D-PHY or the panel: it assumes the boot loader left them
 * running (sprd_dsi_encoder_enable.is_enabled). Only a later power cycle of the
 * display initialises them.
 *
 * This first model is therefore deliberately small: every register is plain
 * 32-bit storage and the first access to each register is logged as
 * unimplemented, so a driver path that needs a status bit (PHY lock, FIFO
 * state, read data from the panel) shows up in the log instead of receiving an
 * invented answer. The two interrupt outputs exist and are never raised. The
 * packet engine, the D-PHY PLL test interface and the panel side are not
 * modelled yet.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/display/sprd_dsi.h"
#include "hw/core/irq.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/bitops.h"
#include "qemu/log.h"
#include "qemu/module.h"

static void sprd_dsi_report(SPRDDSIState *s, uint32_t off, bool write,
                            uint32_t value)
{
    if (test_and_set_bit(off / 4, s->reported)) {
        return;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-dsi: register 0x%03x has no model: first %s "
                  "0x%08x (plain storage, no side effects)\n", off,
                  write ? "write" : "read", value);
}

static uint64_t sprd_dsi_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDDSIState *s = SPRD_DSI(opaque);
    uint32_t off = offset & ~3u;
    uint32_t value = s->regs[off / 4];

    sprd_dsi_report(s, off, false, value);
    return extract32(value, (offset & 3) * 8, size * 8);
}

static void sprd_dsi_write(void *opaque, hwaddr offset, uint64_t data,
                           unsigned size)
{
    SPRDDSIState *s = SPRD_DSI(opaque);
    uint32_t off = offset & ~3u;

    s->regs[off / 4] = deposit32(s->regs[off / 4], (offset & 3) * 8, size * 8,
                                 data);
    sprd_dsi_report(s, off, true, s->regs[off / 4]);
}

static const MemoryRegionOps sprd_dsi_ops = {
    .read = sprd_dsi_read,
    .write = sprd_dsi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    /* As for the DPU: 64-bit accesses (merged struct stores) are split into two 32-bit accesses. */
    .valid = {
        .min_access_size = 1,
        .max_access_size = 8,
    },
    .impl = {
        .min_access_size = 1,
        .max_access_size = 4,
    },
};

static void sprd_dsi_reset(DeviceState *dev)
{
    SPRDDSIState *s = SPRD_DSI(dev);

    memset(s->regs, 0, sizeof(s->regs));
}

static void sprd_dsi_realize(DeviceState *dev, Error **errp)
{
    SPRDDSIState *s = SPRD_DSI(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    memory_region_init_io(&s->iomem, OBJECT(dev), &sprd_dsi_ops, s,
                          TYPE_SPRD_DSI, SPRD_DSI_MMIO_SIZE);
    sysbus_init_mmio(sbd, &s->iomem);
    sysbus_init_irq(sbd, &s->irq[0]);
    sysbus_init_irq(sbd, &s->irq[1]);
    s->reported = bitmap_new(SPRD_DSI_MMIO_SIZE / 4);
}

static void sprd_dsi_unrealize(DeviceState *dev)
{
    g_free(SPRD_DSI(dev)->reported);
}

static const VMStateDescription vmstate_sprd_dsi = {
    .name = TYPE_SPRD_DSI,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, SPRDDSIState, SPRD_DSI_MMIO_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

static void sprd_dsi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_dsi_realize;
    dc->unrealize = sprd_dsi_unrealize;
    dc->vmsd = &vmstate_sprd_dsi;
    device_class_set_legacy_reset(dc, sprd_dsi_reset);
    set_bit(DEVICE_CATEGORY_DISPLAY, dc->categories);
}

static const TypeInfo sprd_dsi_info = {
    .name = TYPE_SPRD_DSI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDDSIState),
    .class_init = sprd_dsi_class_init,
};

static void sprd_dsi_register_types(void)
{
    type_register_static(&sprd_dsi_info);
}

type_init(sprd_dsi_register_types)
