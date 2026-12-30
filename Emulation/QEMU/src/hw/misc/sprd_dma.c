/*
 * DMA controller of the UNISOC UMS512 (0x20000000, 28 channels) for the original boot
 * chain of the K706. Register contract: Linux drivers/dma/sprd-dma.c.
 *
 * A channel moves TRSC_LEN bytes in elements of the two data widths; the address of a
 * device does not advance (step 0). Channels tied to a request number of the device
 * tree are served as follows:
 *   memory to device   at once: the UART models always take what they are given;
 *   device to memory   never: no model raises a receive request. The channel stays
 *                      enabled, as on the radio while nothing arrives.
 * Software requests copy at once. Link lists, wrapping and two-stage transfers are not
 * modelled: such a channel is reported in the log and stays idle.
 *
 * Status bits show only enabled interrupts: the driver expects exactly one of them.
 * That a finished channel clears its enable bit is an assumption.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/sysbus.h"
#include "migration/vmstate.h"
#include "qemu/bitops.h"
#include "qemu/log.h"
#include "qemu/main-loop.h"
#include "qemu/module.h"
#include "system/address-spaces.h"

#define TYPE_SPRD_DMA "sprd-dma"
OBJECT_DECLARE_SIMPLE_TYPE(SprdDma, SPRD_DMA)

#define CHANNELS        28
#define CHANNEL_REGS    0x1000
#define CHANNEL_SIZE    0x40
#define REQUEST_REGS    0x2000
#define REQUESTS        64
#define GLOBAL_REGS     (0x30 / 4)

enum { GLB_PAUSE = 0x00, GLB_RAW = 0x10, GLB_MASKED = 0x14, GLB_ENABLED = 0x1c };

enum {
    PAUSE = 0x00 / 4, REQ = 0x04 / 4, CFG = 0x08 / 4, INTC = 0x0c / 4, SRC = 0x10 / 4,
    DST = 0x14 / 4, FRAGMENT = 0x18 / 4, BLOCK = 0x1c / 4, LENGTH = 0x20 / 4,
    STEP = 0x24 / 4, WRAP_PTR = 0x28 / 4, WRAP_TO = 0x2c / 4,
    CHANNEL_WORDS = CHANNEL_SIZE / 4,
};

#define PAUSE_EN        BIT(0)
#define PAUSE_STATUS    BIT(2)
#define CFG_ENABLE      BIT(0)
#define CFG_LINK_LIST   BIT(4)
#define FRAGMENT_WRAP   BIT(22)
#define INT_MASK        0x1fu
#define INT_FRAGMENT    BIT(0)
#define INT_BLOCK       BIT(1)
#define INT_TRANSACTION BIT(2)
#define INT_STATUS      16
#define INT_CLEAR       24
#define LENGTH_MASK     0x0fffffffu

struct SprdDma {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    QEMUBH *bh;
    uint32_t global[GLOBAL_REGS];
    uint32_t request[REQUESTS];         /* channel number plus one */
    uint32_t channel[CHANNELS][CHANNEL_WORDS];
    uint32_t software;                  /* channels with a software request */
};

static uint32_t dma_pending(SprdDma *s)
{
    uint32_t pending = 0;

    for (unsigned n = 0; n < CHANNELS; n++) {
        pending |= (s->channel[n][INTC] >> INT_STATUS & INT_MASK) ? BIT(n) : 0;
    }
    return pending;
}

static uint32_t dma_enabled(SprdDma *s)
{
    uint32_t enabled = 0;

    for (unsigned n = 0; n < CHANNELS; n++) {
        enabled |= (s->channel[n][CFG] & CFG_ENABLE) ? BIT(n) : 0;
    }
    return enabled;
}

static int dma_request_of(SprdDma *s, unsigned n)
{
    for (unsigned line = 0; line < REQUESTS; line++) {
        if (s->request[line] == n + 1) {
            return line + 1;
        }
    }
    return 0;
}

/* The high four bits of both addresses are in the wrap registers. */
static hwaddr dma_address(const uint32_t *regs, unsigned low, unsigned high)
{
    return regs[low] | (hwaddr)(regs[high] >> 28) << 32;
}

static bool dma_copy(SprdDma *s, unsigned n)
{
    uint32_t *regs = s->channel[n];
    unsigned source_width = 1u << (regs[FRAGMENT] >> 30);
    unsigned target_width = 1u << (regs[FRAGMENT] >> 28 & 3);
    unsigned width = MIN(source_width, target_width);
    uint32_t source_step = regs[STEP] & 0xffff, target_step = regs[STEP] >> 16;
    hwaddr source = dma_address(regs, SRC, WRAP_PTR);
    hwaddr target = dma_address(regs, DST, WRAP_TO);
    uint32_t left = regs[LENGTH] & LENGTH_MASK;
    uint8_t data[8];

    if (source_width != target_width) {
        return false;                   /* packing order not established */
    }
    for (; left >= width; left -= width) {
        if (address_space_read(&address_space_memory, source, MEMTXATTRS_UNSPECIFIED,
                               data, width) ||
            address_space_write(&address_space_memory, target, MEMTXATTRS_UNSPECIFIED,
                                data, width)) {
            qemu_log_mask(LOG_GUEST_ERROR, "sprd-dma: channel %u bus error, 0x%"
                          HWADDR_PRIx " to 0x%" HWADDR_PRIx "\n", n, source, target);
            return false;
        }
        source += source_step;
        target += target_step;
    }
    regs[SRC] = source;
    regs[DST] = target;
    return true;
}

static void dma_run(void *opaque)
{
    SprdDma *s = opaque;

    for (unsigned n = 0; n < CHANNELS; n++) {
        uint32_t *regs = s->channel[n];
        int request = dma_request_of(s, n);
        bool to_device = !(regs[STEP] >> 16) && (regs[STEP] & 0xffff);

        if (!(regs[CFG] & CFG_ENABLE) || (regs[PAUSE] & PAUSE_EN) ||
            (s->global[GLB_PAUSE / 4] & 1) ||
            !(request ? to_device : s->software & BIT(n))) {
            continue;
        }
        s->software &= ~BIT(n);
        if ((regs[CFG] & CFG_LINK_LIST) || (regs[FRAGMENT] & FRAGMENT_WRAP) ||
            !dma_copy(s, n)) {
            qemu_log_mask(LOG_UNIMP, "sprd-dma: channel %u, request %d, cfg 0x%x fragment "
                          "0x%x: no model for this transfer, it never ends\n", n, request,
                          regs[CFG], regs[FRAGMENT]);
            regs[CFG] &= ~CFG_ENABLE;
            continue;
        }
        regs[CFG] &= ~CFG_ENABLE;
        regs[INTC] |= (regs[INTC] & (INT_FRAGMENT | INT_BLOCK | INT_TRANSACTION)) << INT_STATUS;
    }
    qemu_set_irq(s->irq, dma_pending(s) != 0);
}

static bool dma_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                        MemTxAttrs attrs)
{
    bool valid = !(addr & 3) &&
                 (addr < GLOBAL_REGS * 4 ||
                  (addr >= CHANNEL_REGS && addr < CHANNEL_REGS + CHANNELS * CHANNEL_SIZE) ||
                  (addr >= REQUEST_REGS && addr < REQUEST_REGS + REQUESTS * 4));

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-dma: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint64_t dma_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdDma *s = opaque;
    uint32_t *regs;
    unsigned reg;

    if (addr >= REQUEST_REGS) {
        return s->request[(addr - REQUEST_REGS) / 4];
    }
    if (addr < CHANNEL_REGS) {
        switch (addr) {
        case GLB_RAW:
        case GLB_MASKED:
            return dma_pending(s);
        case GLB_ENABLED:
            return dma_enabled(s);
        default:
            return s->global[addr / 4];
        }
    }
    regs = s->channel[(addr - CHANNEL_REGS) / CHANNEL_SIZE];
    reg = addr % CHANNEL_SIZE / 4;
    if (reg == PAUSE) {
        return regs[PAUSE] | (regs[PAUSE] & PAUSE_EN ? PAUSE_STATUS : 0);
    }
    return regs[reg];
}

static void dma_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdDma *s = opaque;
    unsigned n = (addr - CHANNEL_REGS) / CHANNEL_SIZE;
    unsigned reg = addr % CHANNEL_SIZE / 4;

    if (addr >= REQUEST_REGS) {
        s->request[(addr - REQUEST_REGS) / 4] = value;
    } else if (addr < CHANNEL_REGS) {
        if (addr < GLB_RAW || addr > GLB_ENABLED) {
            s->global[addr / 4] = value;
        }
    } else if (reg == INTC) {
        uint32_t status = s->channel[n][INTC] >> INT_STATUS & INT_MASK & ~(value >> INT_CLEAR);

        s->channel[n][INTC] = (value & INT_MASK) | status << INT_STATUS;
    } else if (reg == PAUSE) {
        s->channel[n][PAUSE] = value & PAUSE_EN;
    } else if (reg == REQ) {
        s->software |= value & 1 ? BIT(n) : 0;
    } else {
        s->channel[n][reg] = value;
    }
    qemu_set_irq(s->irq, dma_pending(s) != 0);
    qemu_bh_schedule(s->bh);
}

static const MemoryRegionOps dma_ops = {
    .read = dma_read,
    .write = dma_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = dma_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void dma_reset(DeviceState *dev)
{
    SprdDma *s = SPRD_DMA(dev);

    memset(s->global, 0, sizeof(s->global));
    memset(s->request, 0, sizeof(s->request));
    memset(s->channel, 0, sizeof(s->channel));
    s->software = 0;
    qemu_set_irq(s->irq, 0);
}

static void dma_init(Object *obj)
{
    SprdDma *s = SPRD_DMA(obj);

    memory_region_init_io(&s->iomem, obj, &dma_ops, s, TYPE_SPRD_DMA, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    s->bh = qemu_bh_new(dma_run, s);
}

static void dma_finalize(Object *obj)
{
    qemu_bh_delete(SPRD_DMA(obj)->bh);
}

static int dma_post_load(void *opaque, int version_id)
{
    qemu_bh_schedule(SPRD_DMA(opaque)->bh);
    return 0;
}

static const VMStateDescription vmstate_dma = {
    .name = TYPE_SPRD_DMA,
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = dma_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(global, SprdDma, GLOBAL_REGS),
        VMSTATE_UINT32_ARRAY(request, SprdDma, REQUESTS),
        VMSTATE_UINT32_2DARRAY(channel, SprdDma, CHANNELS, CHANNEL_WORDS),
        VMSTATE_UINT32(software, SprdDma),
        VMSTATE_END_OF_LIST()
    }
};

static void dma_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_dma;
    dc->desc = "UNISOC DMA controller, no receive requests";
    device_class_set_legacy_reset(dc, dma_reset);
}

static const TypeInfo dma_info = {
    .name = TYPE_SPRD_DMA,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SprdDma),
    .instance_init = dma_init,
    .instance_finalize = dma_finalize,
    .class_init = dma_class_init,
};

static void dma_register_types(void)
{
    type_register_static(&dma_info);
}

type_init(dma_register_types)
