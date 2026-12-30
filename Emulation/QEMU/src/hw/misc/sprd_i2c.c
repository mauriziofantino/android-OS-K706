/* SPDX-License-Identifier: GPL-2.0-or-later */
/* K706 SharkL5Pro AP I2C0 to I2C4: R8P0 FIFO master, not a DMA or wire model.
 * Register contract: U-Boot sprd_i2c_v3.c (polling) and Linux i2c-sprd.c
 * (interrupts at the end of a message and at the two FIFO thresholds).
 * The FIFO holds 16 bytes: Linux adds 12 when 4 are left.
 * No built-in responder: address and data ACKs come from QEMU I2CBus.
 */
#include "qemu/osdep.h"
#include "hw/core/sysbus.h"
#include "hw/core/irq.h"
#include "hw/i2c/i2c.h"
#include "qemu/fifo8.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"
#include "migration/vmstate.h"

#define TYPE_K706_I2C "k706-i2c0"    /* the others are k706-i2c1 to k706-i2c4 */
OBJECT_DECLARE_SIMPLE_TYPE(K706I2C, K706_I2C)

enum {
    CTL = 0x00, ADDR = 0x04, COUNT = 0x08, RX = 0x0c, TX = 0x10,
    STATUS = 0x14, DVD0 = 0x20, DVD1 = 0x24, STA0 = 0x28, RST = 0x2c,
    START = BIT(0), INT_EN = BIT(1), ENABLE = BIT(2), READ_MODE = BIT(3),
    EMPTY_INT_EN = BIT(9), FULL_INT_EN = BIT(10), EMPTY_LEVEL = 12, FULL_LEVEL = 16,
    HOLD = BIT(20), BUSY = BIT(0), NACK = BIT(1), DONE = BIT(2),
    EMPTY = BIT(3), FULL = BIT(4), DEPTH = 16,
};

struct K706I2C {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    qemu_irq irq;
    I2CBus *bus;
    QEMUTimer *tick;
    Fifo8 tx, rx;
    uint32_t ctl, addr, count, dvd0, dvd1, sta0, flags, left;
    unsigned port;
    bool gated, reset, addressing, held;
};

/* The driver must take bytes from the FIFO, or give more, to go on. */
static bool fifo_wants_service(K706I2C *s)
{
    if (!(s->flags & BUSY)) {
        return false;
    }
    if (s->ctl & READ_MODE) {
        return (s->ctl & FULL_INT_EN) &&
               fifo8_num_used(&s->rx) >= extract32(s->ctl, FULL_LEVEL, 4);
    }
    return (s->ctl & EMPTY_INT_EN) && fifo8_num_used(&s->tx) < s->left &&
           fifo8_num_used(&s->tx) <= extract32(s->ctl, EMPTY_LEVEL, 4);
}

static void update_irq(K706I2C *s)
{
    qemu_set_irq(s->irq, !s->gated && !s->reset && (s->ctl & INT_EN) &&
                 ((s->flags & DONE) || fifo_wants_service(s)));
}

static void release_bus(K706I2C *s)
{
    if (i2c_bus_busy(s->bus)) {
        i2c_end_transfer(s->bus);
    }
    s->held = false;
}

static void cancel(K706I2C *s)
{
    timer_del(s->tick);
    release_bus(s);
    s->left = 0;
    s->addressing = false;
    s->flags = 0;
    s->ctl &= ~START;
    fifo8_reset(&s->tx);
    fifo8_reset(&s->rx);
    update_irq(s);
}

static void reset_regs(DeviceState *dev)
{
    K706I2C *s = K706_I2C(dev);
    s->ctl = s->addr = s->count = 0;
    s->dvd0 = s->dvd1 = s->sta0 = 0;
    cancel(s);
}

static void ap_control(void *opaque, int line, int level)
{
    K706I2C *s = opaque;
    if (line == 0) {
        s->gated = !level;
        if (s->gated && ((s->flags & BUSY) || s->held)) {
            qemu_log_mask(LOG_GUEST_ERROR, "I2C%u: clock lost during transfer\n", s->port);
            cancel(s);
        }
    } else {
        s->reset = level;
        if (level) {
            reset_regs(DEVICE(s));
        }
    }
    update_irq(s);
}

/* Approximate nine clocks per address/data byte, from the split high/low
 * dividers. No electrical edges, arbitration or external stretching. */
static void schedule_byte(K706I2C *s)
{
    uint64_t hi = (s->dvd1 & 0xffff0000U) | (s->dvd0 >> 16);
    uint64_t lo = ((s->dvd1 & 0xffffU) << 16) | (s->dvd0 & 0xffffU);
    uint64_t cycles = 2 * (hi + lo + 2) * 9;
    int64_t ns = (cycles * 1000 + 25) / 26;

    if (!timer_pending(s->tick)) {
        timer_mod(s->tick, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + ns);
    }
}

static void finish(K706I2C *s, bool failed)
{
    s->held = !failed && (s->ctl & HOLD);
    if (!s->held) {
        release_bus(s);
    }
    if (failed) {
        fifo8_reset(&s->tx);
    }
    s->flags = DONE | (failed ? NACK : 0);
    qemu_log_mask(LOG_UNIMP, "I2C%u addr=%02x %s count=%u %s\n", s->port, s->addr >> 1,
                  (s->ctl & READ_MODE) ? "read" : "write", s->count,
                  failed ? "NACK" : (s->held ? "ACK hold" : "ACK stop"));
    update_irq(s);
}

static void byte_tick(void *opaque)
{
    K706I2C *s = opaque;
    bool read = s->ctl & READ_MODE;

    if (s->addressing) {
        s->addressing = false;
        if (i2c_start_transfer(s->bus, s->addr >> 1, read)) {
            finish(s, true);
            return;
        }
    } else if (read) {
        if (fifo8_is_full(&s->rx)) {
            return;
        }
        fifo8_push(&s->rx, i2c_recv(s->bus));
        if (--s->left == 0) {
            i2c_nack(s->bus);
        }
    } else {
        if (fifo8_is_empty(&s->tx)) {
            return;
        }
        if (i2c_send(s->bus, fifo8_pop(&s->tx))) {
            finish(s, true);
            return;
        }
        s->left--;
    }
    if (!s->left) {
        finish(s, false);
    } else {
        schedule_byte(s);
        update_irq(s);
    }
}

static bool accepts(void *opaque, hwaddr reg, unsigned size,
                    bool write, MemTxAttrs attrs)
{
    K706I2C *s = opaque;
    /* Linux moves the data with byte accesses, U-Boot with words. */
    bool width = size == 4 || (size == 1 && reg == (write ? TX : RX));
    bool valid = !s->gated && !s->reset && width && !(reg & 3) &&
                 (reg <= STATUS || (reg >= DVD0 && reg <= RST)) &&
                 !(write && reg == RX) && !(!write && (reg == TX || reg == RST));
    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "I2C%u blocked %s +0x%02x gate=%d reset=%d\n", s->port,
                      write ? "write" : "read", (unsigned)reg, !s->gated, s->reset);
    }
    return valid;
}

static MemTxResult read_reg(void *opaque, hwaddr reg, uint64_t *value,
                            unsigned size, MemTxAttrs attrs)
{
    K706I2C *s = opaque;
    Fifo8 *fifo = (s->ctl & READ_MODE) ? &s->rx : &s->tx;
    *value = 0;
    switch (reg) {
    case CTL: *value = s->ctl; break;
    case ADDR: *value = s->addr; break;
    case COUNT: *value = s->count; break;
    case DVD0: *value = s->dvd0; break;
    case DVD1: *value = s->dvd1; break;
    case STA0: *value = s->sta0; break;
    case STATUS:
        *value = s->flags | (fifo8_is_empty(fifo) ? EMPTY : 0) |
                 (fifo8_is_full(fifo) ? FULL : 0);
        if (!(s->flags & BUSY) && !s->held) {
            *value |= BIT(20) | BIT(21); /* idle, assumed pull-ups */
        }
        break;
    case RX:
        if (fifo8_is_empty(&s->rx)) {
            return MEMTX_ERROR;
        }
        *value = fifo8_pop(&s->rx);
        if ((s->flags & BUSY) && (s->ctl & READ_MODE)) {
            schedule_byte(s);
        }
        update_irq(s);
        break;
    default: return MEMTX_ERROR;
    }
    return MEMTX_OK;
}

static MemTxResult write_reg(void *opaque, hwaddr reg, uint64_t value,
                             unsigned size, MemTxAttrs attrs)
{
    K706I2C *s = opaque;
    uint32_t v = value;
    /* While a message runs CTL can stop it or change what raises an interrupt. */
    bool ctl_ok = !(v & START) ||
                  !((v ^ s->ctl) & ~(INT_EN | EMPTY_INT_EN | FULL_INT_EN));

    if ((s->flags & BUSY) && reg != TX && reg != STATUS && reg != RST &&
        !(reg == CTL && ctl_ok)) {
        qemu_log_mask(LOG_GUEST_ERROR, "I2C%u write +0x%02x during a message\n", s->port,
                      (unsigned)reg);
        return MEMTX_ERROR;
    }
    switch (reg) {
    case CTL:
        /* Never report completion for DMA or high-speed mode. */
        if ((v & ~0x1ff7cfU) || ((v & START) && !(v & ENABLE))) {
            qemu_log_mask(LOG_GUEST_ERROR, "I2C%u unsupported CTL %08x\n", s->port, v);
            return MEMTX_ERROR;
        }
        if (!(v & ENABLE) || ((s->flags & BUSY) && !(v & START))) {
            cancel(s);
        }
        if ((v & START) && !(s->ctl & START)) {
            s->left = s->count;
            s->flags = BUSY;
            s->addressing = true;
            schedule_byte(s);
        }
        s->ctl = v;
        break;
    case ADDR:
        if (v & ~0xfeU) {
            return MEMTX_ERROR;
        }
        s->addr = v;
        break;
    case COUNT: s->count = v; break;
    case TX:
        if (fifo8_is_full(&s->tx) || v > 255) {
            return MEMTX_ERROR;
        }
        fifo8_push(&s->tx, v);
        if ((s->flags & BUSY) && !(s->ctl & READ_MODE)) {
            schedule_byte(s);
        }
        break;
    case STATUS: s->flags &= v | BUSY; break; /* clear INT/ACK by writing zero */
    case DVD0: s->dvd0 = v; break;
    case DVD1: s->dvd1 = v; break;
    case STA0: s->sta0 = v; break;
    case RST:
        if (v != 1) {
            return MEMTX_ERROR;
        }
        cancel(s);
        break;
    default: return MEMTX_ERROR;
    }
    if (reg != TX && reg != STATUS) {
        qemu_log_mask(LOG_UNIMP, "I2C%u +0x%02x <- %08x\n", s->port, (unsigned)reg, v);
    }
    update_irq(s);
    return MEMTX_OK;
}

static const MemoryRegionOps i2c0_ops = {
    .read_with_attrs = read_reg,
    .write_with_attrs = write_reg,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4, .accepts = accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void i2c0_init(Object *obj)
{
    K706I2C *s = K706_I2C(obj);
    const char *name = object_get_typename(obj);

    s->port = name[strlen(name) - 1] - '0';
    s->gated = true;
    memory_region_init_io(&s->mmio, obj, &i2c0_ops, s, object_get_typename(obj), 0x100);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mmio);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    qdev_init_gpio_in_named(DEVICE(obj), ap_control, "ap-control", 2);
    s->bus = i2c_init_bus(DEVICE(obj), object_get_typename(obj));
    s->tick = timer_new_ns(QEMU_CLOCK_VIRTUAL, byte_tick, s);
    fifo8_create(&s->rx, DEPTH);
    fifo8_create(&s->tx, DEPTH);
}

static void i2c0_finalize(Object *obj)
{
    K706I2C *s = K706_I2C(obj);
    timer_free(s->tick);
    fifo8_destroy(&s->rx);
    fifo8_destroy(&s->tx);
}

/* The bus saves its own current address; both FIFOs and the byte timer are here. */
static const VMStateDescription i2c0_vmstate = {
    .name = TYPE_K706_I2C,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_FIFO8(tx, K706I2C),
        VMSTATE_FIFO8(rx, K706I2C),
        VMSTATE_TIMER_PTR(tick, K706I2C),
        VMSTATE_UINT32(ctl, K706I2C),
        VMSTATE_UINT32(addr, K706I2C),
        VMSTATE_UINT32(count, K706I2C),
        VMSTATE_UINT32(dvd0, K706I2C),
        VMSTATE_UINT32(dvd1, K706I2C),
        VMSTATE_UINT32(sta0, K706I2C),
        VMSTATE_UINT32(flags, K706I2C),
        VMSTATE_UINT32(left, K706I2C),
        VMSTATE_BOOL(gated, K706I2C),
        VMSTATE_BOOL(reset, K706I2C),
        VMSTATE_BOOL(addressing, K706I2C),
        VMSTATE_BOOL(held, K706I2C),
        VMSTATE_END_OF_LIST()
    }
};

static void i2c0_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->vmsd = &i2c0_vmstate;
    device_class_set_legacy_reset(dc, reset_regs);
}

static const TypeInfo i2c0_info = {
    .name = TYPE_K706_I2C,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706I2C),
    .instance_init = i2c0_init,
    .instance_finalize = i2c0_finalize,
    .class_init = i2c0_class_init,
};

/* The same engine, each with its own bus, interrupt, FIFOs and virtual timer. */
static const TypeInfo other_ports[] = {
    { .name = "k706-i2c1", .parent = TYPE_K706_I2C },
    { .name = "k706-i2c2", .parent = TYPE_K706_I2C },
    { .name = "k706-i2c3", .parent = TYPE_K706_I2C },
    { .name = "k706-i2c4", .parent = TYPE_K706_I2C },
};

static void i2c0_register(void)
{
    type_register_static(&i2c0_info);
    type_register_static_array(other_ports, ARRAY_SIZE(other_ports));
}

type_init(i2c0_register)
