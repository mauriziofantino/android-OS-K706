/*
 * Blocks that the processors of the UNISOC UMS512 share, for the original boot chain
 * of the K706: the mailbox (0x320a0000) and the hardware locks (0x327f0000).
 *
 * Mailbox.
 * Seven processors share it: 0 is the application side, where Linux runs; in the
 * device tree 1 is the power-management processor and 2 the modem. A sender has one
 * inbox at 0x1000 * sender; every processor receives from an outbox at
 * 0x8000 + 0x1000 * receiver, a FIFO of 64-bit messages.
 * Register contract: Linux drivers/staging/sprd/mailbox/sprd_mailbox_r1p2.c.
 *
 * Only Linux runs on this bench. The other processors have no model, so what is
 * sent to them stays in their outbox: when it is full the inbox reports "blocked",
 * as the real one does with a stopped receiver. Nothing ever answers.
 *
 * Laboratory choices: a FIFO of 64 messages (the driver's constant for version 2;
 * the real depth is read from FIFO_DEPTH) and version 3 (the device tree value).
 *
 * Locks: 32 tokens. Reading a free token takes it and gives zero, reading a taken one
 * gives something else, and writing 0x55aa10c5 frees it (Linux drivers/hwspinlock/
 * sprd_hwspinlock.c). The other processors do not run, so a lock is never busy here
 * for long. The number of the owner is not known and reads zero.
 *
 * The clock gates are not enforced.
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
#include "qemu/module.h"

#define TYPE_SPRD_MAILBOX "sprd-mailbox"
OBJECT_DECLARE_SIMPLE_TYPE(SprdMailbox, SPRD_MAILBOX)

#define BOXES           7       /* sprd,core-cnt */
#define LINUX_BOX       0
#define SENSOR_BOX      6       /* sprd,sensor: a second outbox read by Linux */
#define DEPTH           64
#define VERSION         3
#define BOX_SIZE        0x1000
#define OUTBOX          0x8000
#define MAILBOX_SIZE    0x10000

enum {
    ID = 0x00, MSG_L = 0x04, MSG_H = 0x08, TRI = 0x0c, FIFO_RST = 0x10,
    FIFO_STS = 0x14, IRQ_STS = 0x18, IRQ_MSK = 0x1c, LOCK = 0x20,
    FIFO_DEPTH = 0x24, BOX_VERSION = 0x28, BOX_REGS = 0x2c,
};

/* FIFO_STS and IRQ_MSK of an outbox */
#define NOT_EMPTY       BIT(0)
#define IS_EMPTY        BIT(1)
#define IS_FULL         BIT(2)
/* IRQ_MSK of an inbox */
#define IRQ_BLOCK       BIT(0)
#define IRQ_OVERFLOW    BIT(1)
#define IRQ_DELIVERED   BIT(2)

enum { INBOX_IRQ, OUTBOX_IRQ, SENSOR_IRQ, MAILBOX_IRQS };

typedef struct Outbox {
    uint64_t message[DEPTH];
    uint8_t sender[DEPTH];
    uint32_t used;
    uint32_t read;              /* oldest message */
    uint32_t mask;
} Outbox;

typedef struct Inbox {
    uint32_t target;
    uint32_t low;
    uint32_t high;
    uint32_t mask;
    uint32_t blocked;           /* one bit per receiver */
    uint32_t overflow;
    uint32_t delivered;
} Inbox;

struct SprdMailbox {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq[MAILBOX_IRQS];
    Inbox in[BOXES];
    Outbox out[BOXES];
};

static void mailbox_update(SprdMailbox *s)
{
    Inbox *in = &s->in[LINUX_BOX];
    uint32_t events = (in->blocked ? IRQ_BLOCK : 0) | (in->overflow ? IRQ_OVERFLOW : 0) |
                      (in->delivered ? IRQ_DELIVERED : 0);

    qemu_set_irq(s->irq[INBOX_IRQ], (events & ~in->mask) != 0);
    qemu_set_irq(s->irq[OUTBOX_IRQ],
                 s->out[LINUX_BOX].used && !(s->out[LINUX_BOX].mask & NOT_EMPTY));
    qemu_set_irq(s->irq[SENSOR_IRQ],
                 s->out[SENSOR_BOX].used && !(s->out[SENSOR_BOX].mask & NOT_EMPTY));
}

static void mailbox_send(SprdMailbox *s, unsigned sender)
{
    Inbox *in = &s->in[sender];
    unsigned target = in->target;
    Outbox *out;
    unsigned slot;

    if (target >= BOXES) {
        qemu_log_mask(LOG_GUEST_ERROR, "mailbox: no receiver %u\n", target);
        return;
    }
    out = &s->out[target];
    if (out->used == DEPTH) {
        if (in->blocked & BIT(target)) {
            in->overflow |= BIT(target);
        }
        in->blocked |= BIT(target);
        qemu_log_mask(LOG_UNIMP, "mailbox: %u to %u blocked, nobody reads\n", sender, target);
        return;
    }
    slot = (out->read + out->used) % DEPTH;
    out->message[slot] = (uint64_t)in->high << 32 | in->low;
    out->sender[slot] = sender;
    out->used++;
    in->delivered |= BIT(target);
    qemu_log_mask(LOG_UNIMP, "mailbox: %u to %u, %08x%08x, %u waiting, no model answers\n",
                  sender, target, in->high, in->low, out->used);
}

static void mailbox_take(SprdMailbox *s, unsigned box)
{
    Outbox *out = &s->out[box];

    if (!out->used) {
        return;
    }
    out->read = (out->read + 1) % DEPTH;
    out->used--;
    for (unsigned sender = 0; sender < BOXES; sender++) {
        s->in[sender].blocked &= ~BIT(box);
    }
}

static bool mailbox_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                            MemTxAttrs attrs)
{
    unsigned box = (addr % OUTBOX) / BOX_SIZE;
    unsigned reg = addr % BOX_SIZE;
    bool valid = !(addr & 3) && box < BOXES && reg < BOX_REGS;

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "mailbox: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint32_t inbox_read(Inbox *in, unsigned reg)
{
    switch (reg) {
    case ID:
        return in->target;
    case MSG_L:
        return in->low;
    case MSG_H:
        return in->high;
    case FIFO_STS:
        return in->blocked | in->overflow << 8 | in->delivered << 16;
    case IRQ_MSK:
        return in->mask;
    default:
        return 0;
    }
}

static uint32_t outbox_read(Outbox *out, unsigned reg)
{
    unsigned slot = out->read;
    uint32_t write = (out->read + out->used) % DEPTH;

    switch (reg) {
    case ID:
        return out->used ? out->sender[slot] : 0;
    case MSG_L:
        return out->used ? out->message[slot] : 0;
    case MSG_H:
        return out->used ? out->message[slot] >> 32 : 0;
    case FIFO_STS:
        /* With equal pointers the driver looks at "full" to tell 64 from none. */
        return out->read << 24 | write << 16 | (out->used ? NOT_EMPTY : IS_EMPTY) |
               (out->used == DEPTH ? IS_FULL : 0);
    case IRQ_STS:
        return out->used ? NOT_EMPTY : 0;
    case IRQ_MSK:
        return out->mask;
    case FIFO_DEPTH:
        return DEPTH - 1;
    case BOX_VERSION:
        return VERSION;
    default:
        return 0;
    }
}

static uint64_t mailbox_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdMailbox *s = opaque;
    unsigned box = (addr % OUTBOX) / BOX_SIZE;
    unsigned reg = addr % BOX_SIZE;

    return addr < OUTBOX ? inbox_read(&s->in[box], reg) : outbox_read(&s->out[box], reg);
}

static void inbox_write(SprdMailbox *s, unsigned box, unsigned reg, uint32_t value)
{
    Inbox *in = &s->in[box];

    switch (reg) {
    case ID:
        in->target = value;
        break;
    case MSG_L:
        in->low = value;
        break;
    case MSG_H:
        in->high = value;
        break;
    case TRI:
        if (value & 1) {
            mailbox_send(s, box);
        }
        break;
    case FIFO_RST:                      /* clears the two histories, bit by bit */
        in->overflow &= ~(value >> 8);
        in->delivered &= ~(value >> 16);
        break;
    case IRQ_MSK:
        in->mask = value;
        break;
    default:                            /* IRQ_STS: the line follows the status */
        break;
    }
}

static void mailbox_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdMailbox *s = opaque;
    unsigned box = (addr % OUTBOX) / BOX_SIZE;
    unsigned reg = addr % BOX_SIZE;

    if (addr < OUTBOX) {
        inbox_write(s, box, reg, value);
    } else if (reg == TRI && (value & 1)) {
        mailbox_take(s, box);
    } else if (reg == IRQ_MSK) {
        s->out[box].mask = value;
    }
    mailbox_update(s);
}

static const MemoryRegionOps mailbox_ops = {
    .read = mailbox_read,
    .write = mailbox_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = mailbox_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void mailbox_reset(DeviceState *dev)
{
    SprdMailbox *s = SPRD_MAILBOX(dev);

    memset(s->in, 0, sizeof(s->in));
    memset(s->out, 0, sizeof(s->out));
    for (unsigned box = 0; box < BOXES; box++) {
        s->in[box].mask = s->out[box].mask = UINT32_MAX;
    }
    mailbox_update(s);
}

static void mailbox_init(Object *obj)
{
    SprdMailbox *s = SPRD_MAILBOX(obj);

    memory_region_init_io(&s->iomem, obj, &mailbox_ops, s, TYPE_SPRD_MAILBOX, MAILBOX_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    for (unsigned line = 0; line < MAILBOX_IRQS; line++) {
        sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq[line]);
    }
}

static bool mailbox_outbox_valid(void *opaque, int version_id)
{
    Outbox *out = opaque;

    return out->used <= DEPTH && out->read < DEPTH;
}

static const VMStateDescription vmstate_outbox = {
    .name = "sprd-mailbox/outbox",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT64_ARRAY(message, Outbox, DEPTH),
        VMSTATE_UINT8_ARRAY(sender, Outbox, DEPTH),
        VMSTATE_UINT32(used, Outbox),
        VMSTATE_UINT32(read, Outbox),
        VMSTATE_UINT32(mask, Outbox),
        VMSTATE_VALIDATE("fill level", mailbox_outbox_valid),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_inbox = {
    .name = "sprd-mailbox/inbox",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(target, Inbox),
        VMSTATE_UINT32(low, Inbox),
        VMSTATE_UINT32(high, Inbox),
        VMSTATE_UINT32(mask, Inbox),
        VMSTATE_UINT32(blocked, Inbox),
        VMSTATE_UINT32(overflow, Inbox),
        VMSTATE_UINT32(delivered, Inbox),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_mailbox = {
    .name = TYPE_SPRD_MAILBOX,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_STRUCT_ARRAY(in, SprdMailbox, BOXES, 1, vmstate_inbox, Inbox),
        VMSTATE_STRUCT_ARRAY(out, SprdMailbox, BOXES, 1, vmstate_outbox, Outbox),
        VMSTATE_END_OF_LIST()
    }
};

static void mailbox_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_mailbox;
    dc->desc = "UNISOC mailbox; only the Linux side runs";
    device_class_set_legacy_reset(dc, mailbox_reset);
}

/* ---------------------------------------------------------------- hardware locks */
#define TYPE_SPRD_HWSPINLOCK "sprd-hwspinlock"
OBJECT_DECLARE_SIMPLE_TYPE(SprdHwspinlock, SPRD_HWSPINLOCK)

#define LOCKS           32
#define LOCK_CONTROL    0x004
#define LOCK_OWNER      0x080
#define LOCK_TOKEN      0x800
#define LOCK_FREE       0x55aa10c5

struct SprdHwspinlock {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint32_t control;
    uint32_t taken;
};

static bool lock_is_token(hwaddr addr)
{
    return addr >= LOCK_TOKEN && addr < LOCK_TOKEN + 4 * LOCKS;
}

static bool lock_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                         MemTxAttrs attrs)
{
    bool owner = !is_write && addr >= LOCK_OWNER && addr < LOCK_OWNER + 4 * LOCKS;
    bool valid = !(addr & 3) && (addr == LOCK_CONTROL || owner || lock_is_token(addr));

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "hwspinlock: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint64_t lock_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdHwspinlock *s = opaque;
    uint32_t bit;

    if (!lock_is_token(addr)) {
        return addr == LOCK_CONTROL ? s->control : 0;
    }
    bit = 1u << (addr - LOCK_TOKEN) / 4;
    if (s->taken & bit) {
        return 1;
    }
    s->taken |= bit;
    return 0;
}

static void lock_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdHwspinlock *s = opaque;

    if (addr == LOCK_CONTROL) {
        s->control = value;
    } else if (value == LOCK_FREE) {
        s->taken &= ~(1u << (addr - LOCK_TOKEN) / 4);
    } else {
        qemu_log_mask(LOG_GUEST_ERROR, "hwspinlock: 0x%x does not free a lock\n",
                      (unsigned)value);
    }
}

static const MemoryRegionOps lock_ops = {
    .read = lock_read,
    .write = lock_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = lock_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void lock_reset(DeviceState *dev)
{
    SPRD_HWSPINLOCK(dev)->control = 0;
    SPRD_HWSPINLOCK(dev)->taken = 0;
}

static void lock_init(Object *obj)
{
    SprdHwspinlock *s = SPRD_HWSPINLOCK(obj);

    memory_region_init_io(&s->iomem, obj, &lock_ops, s, TYPE_SPRD_HWSPINLOCK, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
}

static const VMStateDescription vmstate_lock = {
    .name = TYPE_SPRD_HWSPINLOCK,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(control, SprdHwspinlock),
        VMSTATE_UINT32(taken, SprdHwspinlock),
        VMSTATE_END_OF_LIST()
    }
};

static void lock_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_lock;
    dc->desc = "UNISOC hardware locks; only the Linux side runs";
    device_class_set_legacy_reset(dc, lock_reset);
}

static const TypeInfo shared_types[] = {
    {
        .name = TYPE_SPRD_MAILBOX,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdMailbox),
        .instance_init = mailbox_init,
        .class_init = mailbox_class_init,
    },
    {
        .name = TYPE_SPRD_HWSPINLOCK,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdHwspinlock),
        .instance_init = lock_init,
        .class_init = lock_class_init,
    },
};

DEFINE_TYPES(shared_types)
