/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * UIS7862S AON HW-I2C (R9P0), ARM channels only. Not the AP FIFO master.
 * Register contract: SPRD Linux 4.14 i2c-sprd-hw.c, also used by K6.04C.
 * Timing, IRQ and unobserved bits are model assumptions, see the boot audit.
 * No autonomous DVFS, regulator programming or connection to a host bus.
 * "channels=on": the original loaders set up the hardware channels of voltage
 * scaling (0x060 to 0x130). Those words are kept and never start a transfer.
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "hw/i2c/i2c.h"
#include "migration/vmstate.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"

#define TYPE_K706_HW_I2C5 "k706-hw-i2c5"
#define TYPE_K706_I2C5_ID "k706-i2c5-id"
OBJECT_DECLARE_SIMPLE_TYPE(K706HwI2C5, K706_HW_I2C5)
OBJECT_DECLARE_SIMPLE_TYPE(K706I2C5Id, K706_I2C5_ID)

/*
 * Board-specific probe target, not a FAN53555 regulator implementation.
 * Only ID1[3:0] and ID2[3:0] are evidenced (six original recovery logs).
 * The other nibbles are unknown, returned as zero. NACK anything else,
 * including the data byte of a write to either identification register.
 */
struct K706I2C5Id {
    I2CSlave parent_obj;
    bool respond;
    uint8_t selector;
};

static int id_event(I2CSlave *dev, enum i2c_event event)
{
    K706I2C5Id *s = K706_I2C5_ID(dev);

    switch (event) {
    case I2C_START_SEND:
        s->selector = 0;
        return !s->respond;
    case I2C_START_RECV:
        return !s->respond || !s->selector;
    case I2C_FINISH:
    case I2C_NACK:
        s->selector = 0;
        return 0;
    default:
        return 1;
    }
}

static int id_send(I2CSlave *dev, uint8_t data)
{
    K706I2C5Id *s = K706_I2C5_ID(dev);

    if (s->selector || (data != 0x03 && data != 0x04)) {
        return 1;
    }
    s->selector = data;
    return 0;
}

static uint8_t id_recv(I2CSlave *dev)
{
    K706I2C5Id *s = K706_I2C5_ID(dev);

    switch (s->selector) {
    case 0x03:
        return 0x0e;
    case 0x04:
        return 0x01;
    default:
        return 0xff;    /* selection normally rejected at START_RECV */
    }
}

static const VMStateDescription id_state = {
    .name = TYPE_K706_I2C5_ID,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_I2C_SLAVE(parent_obj, K706I2C5Id),
        VMSTATE_UINT8(selector, K706I2C5Id),
        VMSTATE_END_OF_LIST()
    }
};

static const Property id_properties[] = {
    DEFINE_PROP_BOOL("respond", K706I2C5Id, respond, true),
};

static void id_class_init(ObjectClass *oc, const void *data)
{
    I2CSlaveClass *ic = I2C_SLAVE_CLASS(oc);
    DeviceClass *dc = DEVICE_CLASS(oc);

    ic->event = id_event;
    ic->send = id_send;
    ic->recv = id_recv;
    dc->vmsd = &id_state;
    dc->user_creatable = false;
    device_class_set_props(dc, id_properties);
}

enum {
    CTL = 0x000, STATUS = 0x014,
    DVD0 = 0x020, DVD1 = 0x024, STA0_DVD = 0x028, FIFO_RST = 0x02c,
    HW_CTL = 0x030, CHNL_PRIL = 0x034, CHNL_PRIH = 0x038,
    CHNL_EN0 = 0x060, CHNL_EN1 = 0x064,
    ARM_CMD_WR = 0x134, ARM_DAT_WR = 0x138,
    ARM_RD_CMD = 0x13c, ARM_RD_DATA = 0x140,
    ARM_DEBUG0 = 0x144, ARM_DEBUG1 = 0x148,

    INT_EN = BIT(1), ENABLE = BIT(2), DVD_OPT = BIT(8),
    BUSY = BIT(0), RX_ACK = BIT(1), INT_FLAG = BIT(2),
    PENDING = BIT(6), READ_CH = BIT(0), HW_ARM_MODE = 0x30,
};

#define RD_NOT_READY (1U << 31)
#define CHANNEL_WORDS ((ARM_CMD_WR - CHNL_EN0) / 4)
#define COMMAND_MASK 0x1fffcU  /* bits [16:10] 7-bit address, [9:2] selector */

/* At most one outstanding transfer. ACK/NAK is evaluated at each byte. */
enum {
    IDLE, SEND_ADDRESS, SEND_SELECTOR, RESTART_READ, RECEIVE_DATA, SEND_DATA,
};

struct K706HwI2C5 {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    qemu_irq irq;
    I2CBus *bus;
    QEMUTimer *tick;
    int64_t deadline;
    int64_t remaining_ns;  /* save intervals, not the source timer epoch */
    int64_t byte_ns;
    uint32_t ctl, status, dvd0, dvd1, sta0, hw_ctl, priority;
    uint32_t wr_cmd, rd_cmd, rd_data;
    uint8_t wr_data, phase;
    bool reading, armed, hold_bus;
    bool channels;
    uint32_t channel[CHANNEL_WORDS];
};

static void update_irq(K706HwI2C5 *s)
{
    /* SPI 68 is level-high. The ARM driver polls rather than servicing it. */
    qemu_set_irq(s->irq, (s->ctl & INT_EN) && (s->status & INT_FLAG));
}

static void cancel_transfer(K706HwI2C5 *s)
{
    timer_del(s->tick);
    if (i2c_bus_busy(s->bus)) {
        i2c_end_transfer(s->bus);
    }
    s->phase = IDLE;
    s->reading = false;
    s->armed = false;
    s->status = 0;
    s->rd_data = RD_NOT_READY;
    s->wr_data = 0;
    s->wr_cmd = s->rd_cmd = 0;
    s->byte_ns = s->deadline = 0;
    update_irq(s);
}

static void reset_regs(DeviceState *dev)
{
    K706HwI2C5 *s = K706_HW_I2C5(dev);

    s->ctl = s->dvd0 = s->dvd1 = s->sta0 = 0;
    s->hw_ctl = s->priority = 0;
    memset(s->channel, 0, sizeof(s->channel));
    cancel_transfer(s);
}

static uint32_t active_cmd(K706HwI2C5 *s)
{
    return s->reading ? s->rd_cmd : s->wr_cmd;
}

static void finish(K706HwI2C5 *s, bool nack)
{
    uint32_t cmd = active_cmd(s);

    if (i2c_bus_busy(s->bus)) {
        i2c_end_transfer(s->bus);
    }
    /* A failed read must not return previous or invented regulator data. */
    s->status = INT_FLAG | (nack ? RX_ACK : 0);
    qemu_log_mask(LOG_UNIMP,
                  "K706 I2C5 %s addr=%02x reg=%02x phase=%u %s data=%08x\n",
                  s->reading ? "read" : "write", cmd >> 10, (cmd >> 2) & 255,
                  s->phase, nack ? "NACK" : "ACK",
                  s->reading ? s->rd_data : (uint32_t)s->wr_data);
    s->phase = IDLE;
    timer_del(s->tick);
    update_irq(s);
}

static void do_byte(K706HwI2C5 *s)
{
    uint32_t cmd = active_cmd(s);
    uint8_t addr = cmd >> 10;

    switch (s->phase) {
    case SEND_ADDRESS:
        /* No general call, reserved address or 10-bit protocol on ARM. */
        if (addr < 8 || addr >= 0x78 || i2c_start_send(s->bus, addr)) {
            finish(s, true);
            return;
        }
        s->phase = SEND_SELECTOR;
        break;
    case SEND_SELECTOR:
        if (i2c_send(s->bus, (cmd >> 2) & 255)) {
            finish(s, true);
            return;
        }
        s->phase = s->reading ? RESTART_READ : SEND_DATA;
        break;
    case RESTART_READ:
        if (i2c_start_recv(s->bus, addr)) {
            finish(s, true);
            return;
        }
        s->phase = RECEIVE_DATA;
        break;
    case RECEIVE_DATA:
        s->rd_data = i2c_recv(s->bus);
        i2c_nack(s->bus);    /* master terminates the one-byte read */
        finish(s, false);
        return;
    case SEND_DATA:
        finish(s, i2c_send(s->bus, s->wr_data) != 0);
        return;
    default:
        g_assert_not_reached();
    }
    s->deadline += s->byte_ns;
}

static void advance(void *opaque)
{
    K706HwI2C5 *s = opaque;
    int64_t now;

    if (s->phase == IDLE || s->hold_bus) {
        return;
    }
    /* Catch up to *virtual* time on MMIO too. Do not charge host timer
     * scheduling latency four times to Linux's short atomic poll. */
    now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    while (s->phase != IDLE && now >= s->deadline) {
        do_byte(s);
    }
    if (s->phase != IDLE) {
        timer_mod(s->tick, s->deadline);
    }
}

static int64_t ticks_to_ns(uint64_t ticks)
{
    /* The captured DT has no source phandle. Both drivers fall back to 26M. */
    return DIV_ROUND_UP(ticks * 1000, 26);
}

static int64_t byte_time_ns(K706HwI2C5 *s)
{
    uint32_t lo = ((s->dvd1 & 0xffff) << 16) | (s->dvd0 & 0xffff);

    /* For the driver's standard/fast/Fm+ branch, LOW equals the prescaler.
     * Approximate nine periods per byte plus the programmed start hold.
     * No 3.4 MHz master code, line simulation or arbitrary stretch model. */
    return ticks_to_ns(9ULL * 4 * (lo + 1ULL));
}

static void start_transfer(K706HwI2C5 *s, bool read)
{
    s->byte_ns = byte_time_ns(s);
    s->deadline = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->byte_ns +
                  ticks_to_ns(s->sta0);
    s->phase = SEND_ADDRESS;
    s->armed = false;
    s->reading = read;
    s->status |= BUSY;
    if (read) {
        s->rd_data = RD_NOT_READY;
    }
    if (s->hold_bus) {
        qemu_log_mask(LOG_UNIMP, "K706 I2C5 injected bus hold\n");
    } else {
        timer_mod(s->tick, s->deadline);
    }
}

static MemTxResult bad_access(hwaddr reg, bool write)
{
    qemu_log_mask(LOG_GUEST_ERROR, "K706 I2C5 rejected %s +0x%03x\n",
                  write ? "write" : "read", (unsigned)reg);
    return MEMTX_ERROR;
}

static MemTxResult read_reg(void *opaque, hwaddr reg, uint64_t *value,
                            unsigned size, MemTxAttrs attrs)
{
    K706HwI2C5 *s = opaque;

    advance(s);
    *value = 0;
    if (s->channels && reg >= CHNL_EN0 && reg < ARM_CMD_WR) {
        *value = s->channel[(reg - CHNL_EN0) / 4];
        return MEMTX_OK;
    }
    switch (reg) {
    case CTL:          *value = s->ctl; break;
    case STATUS:       *value = s->status; break;
    case DVD0:         *value = s->dvd0; break;
    case DVD1:         *value = s->dvd1; break;
    case STA0_DVD:     *value = s->sta0; break;
    case HW_CTL:       *value = s->hw_ctl; break;
    case CHNL_PRIL:    *value = s->priority; break;
    case ARM_CMD_WR:   *value = s->wr_cmd; break;
    case ARM_DAT_WR:   *value = s->wr_data; break;
    case ARM_RD_CMD:   *value = s->rd_cmd; break;
    case ARM_RD_DATA:  *value = s->rd_data; break;
    case ARM_DEBUG1:
        if (s->status & (BUSY | RX_ACK)) {
            *value = PENDING | (s->reading ? READ_CH : 0);
        }
        break;
    case CHNL_PRIH:
    case CHNL_EN0:
    case CHNL_EN1:
    case ARM_DEBUG0:
        /* Unused hardware channels. Only the error dump reads these. */
        qemu_log_mask(LOG_UNIMP, "K706 I2C5 diagnostic +0x%03x not modelled\n",
                      (unsigned)reg);
        break;
    default:
        return bad_access(reg, false);
    }
    return MEMTX_OK;
}

static MemTxResult write_reg(void *opaque, hwaddr reg, uint64_t value,
                             unsigned size, MemTxAttrs attrs)
{
    K706HwI2C5 *s = opaque;
    uint32_t v = value;

    advance(s);
    if (s->phase != IDLE && reg != FIFO_RST && reg != STATUS && reg != CTL) {
        return bad_access(reg, true);
    }
    if (s->channels && reg >= CHNL_EN0 && reg < ARM_CMD_WR) {
        s->channel[(reg - CHNL_EN0) / 4] = v;
        qemu_log_mask(LOG_UNIMP, "K706 I2C5 channel +0x%03x = %08x (stored, no "
                      "transfer)\n", (unsigned)reg, v);
        return MEMTX_OK;
    }
    switch (reg) {
    case CTL:
        if (v & ~(DVD_OPT | ENABLE | INT_EN)) {
            return bad_access(reg, true);
        }
        s->ctl = v;
        if (!(s->ctl & ENABLE)) {
            cancel_transfer(s);
        }
        break;
    case STATUS:
        /* W0C. The guest cannot set a NACK/IRQ flag or clear BUSY. */
        s->status &= v | BUSY;
        break;
    case DVD0:
        s->dvd0 = v;
        break;
    case DVD1:
        s->dvd1 = v;
        break;
    case STA0_DVD:
        s->sta0 = v;
        break;
    case FIFO_RST:
        if (v != 1) {
            return bad_access(reg, true);
        }
        cancel_transfer(s);
        break;
    case HW_CTL:
        if (v && v != HW_ARM_MODE) {
            return bad_access(reg, true);
        }
        s->hw_ctl = v;
        if (!v) {
            cancel_transfer(s);
        }
        break;
    case CHNL_PRIL:
        s->priority = v;
        break;
    case ARM_CMD_WR:
    case ARM_RD_CMD:
    case ARM_DAT_WR:
        if (!(s->ctl & ENABLE) || s->hw_ctl != HW_ARM_MODE ||
            (s->status & RX_ACK)) {
            return bad_access(reg, true);
        }
        if (reg == ARM_DAT_WR) {
            if (!s->armed || v > 255) {
                return bad_access(reg, true);
            }
            s->wr_data = v;
            start_transfer(s, false);
        } else if (v & ~COMMAND_MASK) {
            return bad_access(reg, true);
        } else if (reg == ARM_CMD_WR) {
            s->wr_cmd = v;
            s->armed = true;
        } else {
            s->rd_cmd = v;
            start_transfer(s, true);
        }
        break;
    default:
        return bad_access(reg, true);
    }
    qemu_log_mask(LOG_UNIMP, "K706 I2C5 +0x%03x <- %08x\n", (unsigned)reg, v);
    update_irq(s);
    return MEMTX_OK;
}

static const MemoryRegionOps hw_i2c_ops = {
    .read_with_attrs = read_reg,
    .write_with_attrs = write_reg,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void hw_i2c_init(Object *obj)
{
    K706HwI2C5 *s = K706_HW_I2C5(obj);

    memory_region_init_io(&s->mmio, obj, &hw_i2c_ops, s, TYPE_K706_HW_I2C5,
                          0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mmio);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    s->bus = i2c_init_bus(DEVICE(obj), "k706-i2c5");
    s->tick = timer_new_ns(QEMU_CLOCK_VIRTUAL, advance, s);
}

static void hw_i2c_finalize(Object *obj)
{
    timer_free(K706_HW_I2C5(obj)->tick);
}

/* Virtual timer epochs may differ, even between two qtest instances. */
static int hw_i2c_pre_save(void *opaque)
{
    K706HwI2C5 *s = opaque;

    s->remaining_ns = -1;
    if (timer_pending(s->tick)) {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        s->remaining_ns = MAX(s->deadline - now, 0);
    }
    return 0;
}

static int hw_i2c_post_load(void *opaque, int version_id)
{
    K706HwI2C5 *s = opaque;
    bool active = s->phase != IDLE;
    int64_t max_delay = byte_time_ns(s);

    if (s->phase == SEND_ADDRESS) {
        max_delay += ticks_to_ns(s->sta0);
    }
    if (s->phase > SEND_DATA || active != !!(s->status & BUSY) ||
        (active && (!(s->ctl & ENABLE) || s->hw_ctl != HW_ARM_MODE)) ||
        (s->remaining_ns >= 0) != (active && !s->hold_bus) ||
        s->remaining_ns < -1 || s->remaining_ns > max_delay ||
        (s->phase == SEND_DATA && s->reading) ||
        ((s->phase == RESTART_READ || s->phase == RECEIVE_DATA) &&
         !s->reading)) {
        return -EINVAL;
    }
    timer_del(s->tick);
    s->byte_ns = byte_time_ns(s);
    if (s->remaining_ns >= 0) {
        s->deadline = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->remaining_ns;
        timer_mod(s->tick, s->deadline);
    }
    update_irq(s);
    return 0;
}

static bool channels_needed(void *opaque)
{
    return K706_HW_I2C5(opaque)->channels;
}

static const VMStateDescription channel_state = {
    .name = TYPE_K706_HW_I2C5 "/channels",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = channels_needed,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(channel, K706HwI2C5, CHANNEL_WORDS),
        VMSTATE_END_OF_LIST()
    }
};

/* The I2CBus restores the addressed slave; keep the in-flight byte phase. */
static const VMStateDescription hw_i2c_state = {
    .name = TYPE_K706_HW_I2C5,
    .version_id = 1,
    .minimum_version_id = 1,
    .pre_save = hw_i2c_pre_save,
    .post_load = hw_i2c_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_INT64(remaining_ns, K706HwI2C5),
        VMSTATE_UINT32(ctl, K706HwI2C5),
        VMSTATE_UINT32(status, K706HwI2C5),
        VMSTATE_UINT32(dvd0, K706HwI2C5),
        VMSTATE_UINT32(dvd1, K706HwI2C5),
        VMSTATE_UINT32(sta0, K706HwI2C5),
        VMSTATE_UINT32(hw_ctl, K706HwI2C5),
        VMSTATE_UINT32(priority, K706HwI2C5),
        VMSTATE_UINT32(wr_cmd, K706HwI2C5),
        VMSTATE_UINT32(rd_cmd, K706HwI2C5),
        VMSTATE_UINT32(rd_data, K706HwI2C5),
        VMSTATE_UINT8(wr_data, K706HwI2C5),
        VMSTATE_UINT8(phase, K706HwI2C5),
        VMSTATE_BOOL(reading, K706HwI2C5),
        VMSTATE_BOOL(armed, K706HwI2C5),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &channel_state,
        NULL
    }
};

static const Property hw_i2c_properties[] = {
    /* Independent fault injection: never deliver a clock edge until reset. */
    DEFINE_PROP_BOOL("hold-bus", K706HwI2C5, hold_bus, false),
    DEFINE_PROP_BOOL("channels", K706HwI2C5, channels, false),
};

static void hw_i2c_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &hw_i2c_state;
    device_class_set_props(dc, hw_i2c_properties);
    device_class_set_legacy_reset(dc, reset_regs);
}

static const TypeInfo k706_i2c_types[] = {
    {
        .name = TYPE_K706_I2C5_ID,
        .parent = TYPE_I2C_SLAVE,
        .instance_size = sizeof(K706I2C5Id),
        .class_init = id_class_init,
    }, {
        .name = TYPE_K706_HW_I2C5,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(K706HwI2C5),
        .instance_init = hw_i2c_init,
        .instance_finalize = hw_i2c_finalize,
        .class_init = hw_i2c_class_init,
    }
};

DEFINE_TYPES(k706_i2c_types)
