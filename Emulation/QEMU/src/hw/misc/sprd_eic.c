/*
 * External interrupt controller of the UNISOC UMS512: four banks of eight inputs at
 * 0x32020000, 0x32030000, 0x32230000 and 0x32270000, each seen by four sub-blocks,
 * all on one interrupt. Register contract: Linux drivers/gpio/gpio-eic-sprd.c.
 *
 *   + 0x00  debounced inputs, level interrupts armed one at a time (TRIG)
 *   + 0x80  latched power signals, level interrupts, no data register
 *   + 0xa0  asynchronous inputs, level or edge
 *   + 0xc0  synchronous inputs, level or edge
 *
 * What is wired to the lines is known only from the device tree. The levels are
 * constant and come from the board ("high-sync": one bit per line); every other
 * line reads low, and the first use of an unknown one is logged. Constant levels
 * never make an edge. Debounce times are stored and have no effect.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "migration/vmstate.h"
#include "qemu/bitops.h"
#include "qemu/log.h"
#include "qemu/module.h"

#define TYPE_SPRD_EIC "sprd-eic"
OBJECT_DECLARE_SIMPLE_TYPE(SprdEic, SPRD_EIC)

#define BANKS           4
#define LINES           0xffu           /* of one bank */
#define BANK_SIZE       0xe0

/* debounce */
enum { DBNC_DATA = 0x00, DBNC_DMSK = 0x04, DBNC_IEV = 0x14, DBNC_IE = 0x18,
       DBNC_RIS = 0x1c, DBNC_MIS = 0x20, DBNC_IC = 0x24, DBNC_TRIG = 0x28,
       DBNC_CTRL0 = 0x40, DBNC_CTRL7 = 0x5c };
/* latch */
enum { LATCH_INTEN = 0x80, LATCH_RAW = 0x84, LATCH_MSK = 0x88, LATCH_CLR = 0x8c,
       LATCH_POL = 0x90, LATCH_MODE = 0x94 };
/* asynchronous and synchronous, the same layout */
enum { ASYNC = 0xa0, SYNC = 0xc0,
       INTIE = 0x00, INTRAW = 0x04, INTMSK = 0x08, INTCLR = 0x0c, INTMODE = 0x10,
       INTBOTH = 0x14, INTPOL = 0x18, DATA = 0x1c };

typedef struct EicBank {
    MemoryRegion iomem;
    SprdEic *owner;
    uint32_t index;
    uint32_t regs[BANK_SIZE / 4];
} EicBank;

struct SprdEic {
    SysBusDevice parent_obj;
    qemu_irq irq;
    EicBank bank[BANKS];
    uint32_t high_sync;                 /* lines 0-31 of the synchronous block */
    uint32_t known_sync;
    uint32_t reported[3];
};

static uint32_t *eic_reg(EicBank *b, unsigned offset)
{
    return &b->regs[offset / 4];
}

static uint32_t eic_level(EicBank *b, unsigned block)
{
    return block == SYNC ? b->owner->high_sync >> (8 * b->index) & LINES : 0;
}

/* The debounce block raises an interrupt only after TRIG has armed the line. */
static uint32_t eic_debounce_raw(EicBank *b)
{
    return ~(eic_level(b, DBNC_DATA) ^ *eic_reg(b, DBNC_IEV)) & *eic_reg(b, DBNC_TRIG) &
           ~*eic_reg(b, DBNC_RIS) & LINES;
}

static uint32_t eic_latch_raw(EicBank *b)
{
    return (eic_level(b, LATCH_INTEN) ^ *eic_reg(b, LATCH_POL)) & LINES;
}

static uint32_t eic_level_raw(EicBank *b, unsigned block)
{
    return ~(eic_level(b, block) ^ *eic_reg(b, block + INTPOL)) &
           *eic_reg(b, block + INTMODE) & LINES;
}

static uint32_t eic_masked(EicBank *b, unsigned offset)
{
    switch (offset) {
    case DBNC_MIS:
        return eic_debounce_raw(b) & *eic_reg(b, DBNC_IE);
    case LATCH_MSK:
        return eic_latch_raw(b) & *eic_reg(b, LATCH_INTEN);
    case ASYNC + INTMSK:
        return eic_level_raw(b, ASYNC) & *eic_reg(b, ASYNC + INTIE);
    default:
        return eic_level_raw(b, SYNC) & *eic_reg(b, SYNC + INTIE);
    }
}

static void eic_update_irq(SprdEic *s)
{
    static const uint8_t status[] = { DBNC_MIS, LATCH_MSK, ASYNC + INTMSK, SYNC + INTMSK };
    bool pending = false;

    for (unsigned i = 0; i < BANKS; i++) {
        for (unsigned block = 0; block < ARRAY_SIZE(status); block++) {
            pending |= eic_masked(&s->bank[i], status[block]) != 0;
        }
    }
    qemu_set_irq(s->irq, pending);
}

static bool eic_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                        MemTxAttrs attrs)
{
    bool valid = !(addr & 3) &&
                 (addr <= DBNC_DMSK || (addr >= DBNC_IEV && addr <= DBNC_TRIG) ||
                  (addr >= DBNC_CTRL0 && addr <= DBNC_CTRL7) ||
                  (addr >= LATCH_INTEN && addr <= LATCH_MODE) || addr >= ASYNC);

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "eic: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

/* Say once which lines are read without a known level. */
static uint32_t eic_data(EicBank *b, unsigned block)
{
    SprdEic *s = b->owner;
    unsigned kind = block == SYNC ? 2 : block == ASYNC ? 1 : 0;
    uint32_t known = kind == 2 ? s->known_sync >> (8 * b->index) & LINES : 0;

    if (known != LINES && !(s->reported[kind] & BIT(b->index))) {
        s->reported[kind] |= BIT(b->index);
        qemu_log_mask(LOG_UNIMP, "eic: %s bank %u read, known lines 0x%02x, the others low\n",
                      kind == 2 ? "synchronous" : kind ? "asynchronous" : "debounced",
                      b->index, known);
    }
    return eic_level(b, block);
}

static uint64_t eic_read(void *opaque, hwaddr addr, unsigned size)
{
    EicBank *b = opaque;

    switch (addr) {
    case DBNC_DATA:
        return eic_data(b, DBNC_DATA) & *eic_reg(b, DBNC_DMSK);
    case ASYNC + DATA:
        return eic_data(b, ASYNC);
    case SYNC + DATA:
        return eic_data(b, SYNC);
    case DBNC_RIS:
        return eic_debounce_raw(b);
    case LATCH_RAW:
        return eic_latch_raw(b);
    case ASYNC + INTRAW:
        return eic_level_raw(b, ASYNC);
    case SYNC + INTRAW:
        return eic_level_raw(b, SYNC);
    case DBNC_MIS:
    case LATCH_MSK:
    case ASYNC + INTMSK:
    case SYNC + INTMSK:
        return eic_masked(b, addr);
    default:
        return *eic_reg(b, addr);
    }
}

static void eic_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    EicBank *b = opaque;

    switch (addr) {
    case DBNC_IC:                       /* RIS holds the lines served since TRIG */
        *eic_reg(b, DBNC_RIS) |= value & LINES;
        break;
    case DBNC_TRIG:
        *eic_reg(b, DBNC_RIS) &= ~value;
        *eic_reg(b, DBNC_TRIG) = value & LINES;
        break;
    case DBNC_DATA:
    case DBNC_RIS:
    case DBNC_MIS:
    case LATCH_RAW:
    case LATCH_MSK:
    case LATCH_CLR:
    case ASYNC + INTRAW:
    case ASYNC + INTMSK:
    case ASYNC + INTCLR:
    case ASYNC + DATA:
    case SYNC + INTRAW:
    case SYNC + INTMSK:
    case SYNC + INTCLR:
    case SYNC + DATA:
        break;                          /* read only, or a level that stays */
    default:
        *eic_reg(b, addr) = value;
        break;
    }
    eic_update_irq(b->owner);
}

static const MemoryRegionOps eic_ops = {
    .read = eic_read,
    .write = eic_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = eic_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void eic_reset(DeviceState *dev)
{
    SprdEic *s = SPRD_EIC(dev);

    for (unsigned i = 0; i < BANKS; i++) {
        memset(s->bank[i].regs, 0, sizeof(s->bank[i].regs));
    }
    eic_update_irq(s);
}

static void eic_init(Object *obj)
{
    SprdEic *s = SPRD_EIC(obj);

    for (unsigned i = 0; i < BANKS; i++) {
        EicBank *b = &s->bank[i];

        b->owner = s;
        b->index = i;
        memory_region_init_io(&b->iomem, obj, &eic_ops, b, TYPE_SPRD_EIC, BANK_SIZE);
        sysbus_init_mmio(SYS_BUS_DEVICE(obj), &b->iomem);
    }
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
}

static const VMStateDescription vmstate_eic_bank = {
    .name = "sprd-eic/bank",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, EicBank, BANK_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_eic = {
    .name = TYPE_SPRD_EIC,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_STRUCT_ARRAY(bank, SprdEic, BANKS, 1, vmstate_eic_bank, EicBank),
        VMSTATE_END_OF_LIST()
    }
};

static const Property eic_properties[] = {
    DEFINE_PROP_UINT32("high-sync", SprdEic, high_sync, 0),
    DEFINE_PROP_UINT32("known-sync", SprdEic, known_sync, 0),
};

static void eic_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_eic;
    dc->desc = "UNISOC external interrupt controller, constant inputs";
    device_class_set_legacy_reset(dc, eic_reset);
    device_class_set_props(dc, eic_properties);
}

static const TypeInfo eic_info = {
    .name = TYPE_SPRD_EIC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SprdEic),
    .instance_init = eic_init,
    .class_init = eic_class_init,
};

static void eic_register_types(void)
{
    type_register_static(&eic_info);
}

type_init(eic_register_types)
