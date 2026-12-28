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
 * With "link-status" (set by -machine k706,chain=on, where the original U-Boot
 * brings the panel up from reset) some registers answer as the public UNISOC
 * boot loader driver describes them (drivers/video/sprd/dsi and dphy):
 *   - the version register returns r3p1, the value of "sprd,ip" in the original
 *     device tree;
 *   - generic packets leave the FIFOs at once and are logged; there is no panel,
 *     so a read request stays pending;
 *   - the PLL registers behind the D-PHY test interface are decoded, and the PLL
 *     locks only with the PHY enabled and a VCO frequency inside its band.
 * Lock time, lane signals and the panel remain outside the model.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/display/sprd_dsi.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/bitops.h"
#include "qemu/host-utils.h"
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

#define DSI_VERSION             0x000
#define DSI_VERSION_R3P1        0x301
#define DSI_GEN_HDR             0x06c
#define DSI_GEN_PLD_DATA        0x070
#define DSI_CLK_LANE_LP_CTRL    0x074
#define DSI_PHY_CTRL            0x078
#define DSI_PHY_CTRL_ON         0x7         /* shutdownz, reset_n, clk_en */
#define DSI_CMD_MODE_STATUS     0x098
#define DSI_CMD_STATUS_IDLE     (BIT(1) | BIT(3) | BIT(5)) /* read, payload, command FIFO empty */
#define DSI_CMD_STATUS_READING  BIT(0)
#define DSI_PHY_STATUS          0x09c
#define DSI_PHY_LANE_NUM        0x0a4
#define DSI_PHY_TST_CTRL0       0x0f0
#define DSI_PHY_TST_CTRL1       0x0f4
#define DPHY_REF_KHZ            26000

/* FREQ = 26 MHz * (NINT + KINT / 2^20) / OUT_SEL, as in megacores_sharkl5.c. */
static bool sprd_dsi_pll_locked(SPRDDSIState *s)
{
    const uint8_t *r = s->phy_regs;
    uint64_t kint = r[0x09] << 12 | r[0x0a] << 4 | r[0x0b] >> 4;
    uint64_t vco_khz = (DPHY_REF_KHZ * (((uint64_t)(r[0x06] & 0x7f) << 20) + kint)) >> 20;
    bool high_band = r[0x08] & 1;

    return (s->regs[DSI_PHY_CTRL / 4] & DSI_PHY_CTRL_ON) == DSI_PHY_CTRL_ON &&
           ctpop8(r[0x0b] & 0xf) == 1 &&
           vco_khz >= (high_band ? 1799000 : 1249000) &&
           vco_khz <= (high_band ? 2500000 : 1800000);
}

static uint32_t sprd_dsi_phy_status(SPRDDSIState *s)
{
    uint32_t ctrl = s->regs[DSI_PHY_CTRL / 4];
    unsigned lanes = (s->regs[DSI_PHY_LANE_NUM / 4] & 3) + 1;
    uint32_t status = 0;

    if (!sprd_dsi_pll_locked(s)) {
        return 0;
    }
    status |= BIT(1);
    if (!(ctrl & BIT(4))) {             /* clock lane: stop state unless sending */
        status |= BIT(8) | (s->regs[DSI_CLK_LANE_LP_CTRL / 4] & 1 ? 0 : BIT(3));
    }
    if (!(ctrl & BIT(6))) {             /* data lanes, not in ultra-low power */
        status |= MAKE_64BIT_MASK(4, lanes) | MAKE_64BIT_MASK(9, lanes);
    }
    return status;
}

/* Two-wire test interface: testen selects address (falling) or data (rising clock). */
static void sprd_dsi_phy_test(SPRDDSIState *s, uint32_t old_clock)
{
    uint32_t clock = s->regs[DSI_PHY_TST_CTRL0 / 4];
    uint32_t data = s->regs[DSI_PHY_TST_CTRL1 / 4];

    if (clock & BIT(0)) {
        memset(s->phy_regs, 0, sizeof(s->phy_regs));
        return;
    }
    if (data & BIT(16)) {
        if ((old_clock & BIT(1)) && !(clock & BIT(1))) {
            s->phy_addr = data;
        }
    } else if (!(old_clock & BIT(1)) && (clock & BIT(1))) {
        s->phy_regs[s->phy_addr] = data;
    }
}

static void sprd_dsi_send_packet(SPRDDSIState *s, uint32_t header)
{
    g_autoptr(GString) text = g_string_new(NULL);

    for (unsigned i = 0; i < s->payload_len; i++) {
        g_string_append_printf(text, " %02x", s->payload[i]);
    }
    qemu_log_mask(LOG_UNIMP, "sprd-dsi: packet type 0x%02x word count 0x%04x%s%s\n",
                  header & 0x3f, (header >> 8) & 0xffff, s->payload_len ? " data" : "",
                  text->str);
    s->payload_len = 0;
    switch (header & 0x3f) {
    case 0x04: case 0x14: case 0x24:    /* generic reads */
    case 0x06:                          /* DCS read: nobody answers */
        s->reading = true;
        break;
    default:
        s->reading = false;
        break;
    }
}

static uint64_t sprd_dsi_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDDSIState *s = SPRD_DSI(opaque);
    uint32_t off = offset & ~3u;
    uint32_t value = s->regs[off / 4];

    if (s->link_status) {
        switch (off) {
        case DSI_VERSION:
            value = DSI_VERSION_R3P1;
            break;
        case DSI_CMD_MODE_STATUS:
            value = DSI_CMD_STATUS_IDLE | (s->reading ? DSI_CMD_STATUS_READING : 0);
            break;
        case DSI_PHY_STATUS:
            value = sprd_dsi_phy_status(s);
            break;
        case DSI_PHY_TST_CTRL1:
            value = deposit32(value, 8, 8, s->phy_regs[s->phy_addr]);
            break;
        }
    }
    sprd_dsi_report(s, off, false, value);
    return extract32(value, (offset & 3) * 8, size * 8);
}

static void sprd_dsi_write(void *opaque, hwaddr offset, uint64_t data,
                           unsigned size)
{
    SPRDDSIState *s = SPRD_DSI(opaque);
    uint32_t off = offset & ~3u;

    uint32_t old = s->regs[off / 4];

    s->regs[off / 4] = deposit32(s->regs[off / 4], (offset & 3) * 8, size * 8,
                                 data);
    sprd_dsi_report(s, off, true, s->regs[off / 4]);
    if (!s->link_status) {
        return;
    }
    switch (off) {
    case DSI_GEN_PLD_DATA:
        for (unsigned i = 0; i < size && s->payload_len < sizeof(s->payload); i++) {
            s->payload[s->payload_len++] = data >> (8 * i);
        }
        break;
    case DSI_GEN_HDR:
        sprd_dsi_send_packet(s, s->regs[off / 4]);
        break;
    case DSI_PHY_CTRL:
        if (sprd_dsi_pll_locked(s) && !(old & s->regs[off / 4] & DSI_PHY_CTRL_ON & BIT(1))) {
            qemu_log_mask(LOG_UNIMP, "sprd-dsi: D-PHY PLL locked, NINT=%u OUT_SEL=%u\n",
                          s->phy_regs[0x06] & 0x7f, s->phy_regs[0x0b] & 0xf);
        }
        break;
    case DSI_PHY_TST_CTRL0:
        sprd_dsi_phy_test(s, old);
        break;
    }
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
    memset(s->phy_regs, 0, sizeof(s->phy_regs));
    s->phy_addr = 0;
    s->payload_len = 0;
    s->reading = false;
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

static bool sprd_dsi_link_needed(void *opaque)
{
    return SPRD_DSI(opaque)->link_status;
}

static const VMStateDescription vmstate_sprd_dsi_link = {
    .name = TYPE_SPRD_DSI "/link",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = sprd_dsi_link_needed,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8(phy_addr, SPRDDSIState),
        VMSTATE_UINT8_ARRAY(phy_regs, SPRDDSIState, 256),
        VMSTATE_UINT8_ARRAY(payload, SPRDDSIState, SPRD_DSI_PAYLOAD_MAX),
        VMSTATE_UINT32(payload_len, SPRDDSIState),
        VMSTATE_BOOL(reading, SPRDDSIState),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_sprd_dsi = {
    .name = TYPE_SPRD_DSI,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, SPRDDSIState, SPRD_DSI_MMIO_SIZE / 4),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &vmstate_sprd_dsi_link,
        NULL
    }
};

static const Property sprd_dsi_properties[] = {
    DEFINE_PROP_BOOL("link-status", SPRDDSIState, link_status, false),
};

static void sprd_dsi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_dsi_realize;
    dc->unrealize = sprd_dsi_unrealize;
    dc->vmsd = &vmstate_sprd_dsi;
    device_class_set_legacy_reset(dc, sprd_dsi_reset);
    device_class_set_props(dc, sprd_dsi_properties);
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
