/*
 * Chip monitors of the UNISOC UMS512 for the original boot chain of the K706.
 *
 *   sprd-thermal  0x32200000, 0x32210000, 0x32220000: up to eight temperature
 *                 sensors each (Linux drivers/thermal/sprd_thermal.c). The driver
 *                 computes slope * raw - offset with a calibration from the fuses.
 *                 Every sensor gives the same constant "raw" value, a laboratory
 *                 choice: 406 is about 40 degrees with a neutral calibration. The
 *                 chip never overheats here; a threshold at or below the constant
 *                 is reported in the log because the real part would act on it.
 *   sprd-wdt      0x322f0000: watchdog of the application processors (Linux
 *                 drivers/watchdog/sprd_wdt.c), a down counter at 32768 Hz. At the
 *                 second threshold it raises its interrupt, at zero it resets the
 *                 whole chip. Registers are locked unless LOCK holds the key.
 *
 * Reset values are zero, a laboratory choice. The clock gates are not enforced.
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
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"
#include "system/runstate.h"

/* ---------------------------------------------------------------- temperature */
#define TYPE_SPRD_THERMAL "sprd-thermal"
OBJECT_DECLARE_SIMPLE_TYPE(SprdThermal, SPRD_THERMAL)

#define THM_CTL             0x00
#define THM_CTL_READY_ST    BIT(13)     /* parameters still on their way: never here */
#define THM_CTL_SET_READY   BIT(12)
#define THM_INT_CLR         0x14
#define THM_THRESHOLD0      0x2c        /* bits 19:10 shutdown, bits 9:0 hot */
#define THM_THRESHOLD7      0x48
#define THM_STATUS1         0x54        /* bit 0: first measurement not finished */
#define THM_TEMP0           0x5c
#define THM_TEMP7           0x78
#define THM_WORDS           (0x7c / 4)

struct SprdThermal {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint32_t regs[THM_WORDS];
    uint32_t raw;
};

static bool thermal_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                            MemTxAttrs attrs)
{
    bool valid = !(addr & 3) && addr < THM_WORDS * 4;

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "thermal: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint64_t thermal_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdThermal *s = opaque;

    if (addr >= THM_TEMP0 && addr <= THM_TEMP7) {
        return s->raw & 0x3ff;
    }
    return s->regs[addr / 4];
}

static void thermal_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdThermal *s = opaque;

    if (addr == THM_INT_CLR || addr == THM_STATUS1 || addr >= THM_TEMP0) {
        return;                         /* nothing pending, or read only */
    }
    if (addr == THM_CTL) {
        value &= ~(uint64_t)(THM_CTL_READY_ST | THM_CTL_SET_READY);
    }
    if (addr >= THM_THRESHOLD0 && addr <= THM_THRESHOLD7 && value &&
        extract32(value, 0, 10) <= s->raw) {
        qemu_log_mask(LOG_UNIMP, "thermal: threshold 0x%x not above the constant %u: the "
                      "alarm is not modelled\n", (unsigned)value, s->raw);
    }
    s->regs[addr / 4] = value;
}

static const MemoryRegionOps thermal_ops = {
    .read = thermal_read,
    .write = thermal_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = thermal_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void thermal_reset(DeviceState *dev)
{
    memset(SPRD_THERMAL(dev)->regs, 0, sizeof(SPRD_THERMAL(dev)->regs));
}

static void thermal_init(Object *obj)
{
    SprdThermal *s = SPRD_THERMAL(obj);

    memory_region_init_io(&s->iomem, obj, &thermal_ops, s, TYPE_SPRD_THERMAL, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
}

static const VMStateDescription vmstate_thermal = {
    .name = TYPE_SPRD_THERMAL,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, SprdThermal, THM_WORDS),
        VMSTATE_END_OF_LIST()
    }
};

static const Property thermal_properties[] = {
    DEFINE_PROP_UINT32("raw", SprdThermal, raw, 406),
};

static void thermal_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_thermal;
    dc->desc = "UNISOC temperature sensors, constant value";
    device_class_set_legacy_reset(dc, thermal_reset);
    device_class_set_props(dc, thermal_properties);
}

/* ---------------------------------------------------------------- watchdog */
#define TYPE_SPRD_WDT "sprd-wdt"
OBJECT_DECLARE_SIMPLE_TYPE(SprdWdt, SPRD_WDT)

enum {
    WDT_LOAD_LOW = 0x00, WDT_LOAD_HIGH = 0x04, WDT_CTRL = 0x08, WDT_INT_CLR = 0x0c,
    WDT_INT_RAW = 0x10, WDT_INT_MSK = 0x14, WDT_CNT_LOW = 0x18, WDT_CNT_HIGH = 0x1c,
    WDT_LOCK = 0x20, WDT_IRQ_LOAD_LOW = 0x2c, WDT_IRQ_LOAD_HIGH = 0x30, WDT_END = 0x34,
};

#define WDT_KEY         0xe551
#define WDT_HZ          32768
#define WDT_INT         BIT(0)          /* CTRL enable, INT_RAW status, INT_CLR clear */
#define WDT_RUN         BIT(1)
#define WDT_RESET       BIT(3)

struct SprdWdt {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    QEMUTimer *timer;
    uint32_t load;
    uint32_t irq_load;
    uint32_t ctrl;
    uint32_t raw;
    uint32_t lock;
    int64_t started_ns;
};

static uint32_t wdt_count(SprdWdt *s)
{
    uint64_t ticks;

    if (!(s->ctrl & WDT_RUN)) {
        return s->load;
    }
    ticks = muldiv64(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - s->started_ns, WDT_HZ,
                     NANOSECONDS_PER_SECOND);
    return ticks >= s->load ? 0 : s->load - ticks;
}

static void wdt_update_irq(SprdWdt *s)
{
    qemu_set_irq(s->irq, (s->raw & s->ctrl & WDT_INT) != 0);
}

/* Next event: the interrupt threshold, then zero. */
static void wdt_schedule(SprdWdt *s)
{
    uint32_t count = wdt_count(s);
    uint32_t target = s->irq_load < count ? s->irq_load : 0;

    if (!(s->ctrl & WDT_RUN) || !count) {
        timer_del(s->timer);
        return;
    }
    timer_mod(s->timer, s->started_ns +
              muldiv64_round_up(s->load - target, NANOSECONDS_PER_SECOND, WDT_HZ));
}

static void wdt_expired(void *opaque)
{
    SprdWdt *s = opaque;

    if (wdt_count(s) <= s->irq_load && !(s->raw & WDT_INT)) {
        s->raw |= WDT_INT;
        wdt_update_irq(s);
    }
    if (!wdt_count(s) && (s->ctrl & WDT_RESET)) {
        s->raw |= WDT_RESET;
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-wdt: application watchdog expired: guest reset\n");
        qemu_system_reset_request(SHUTDOWN_CAUSE_GUEST_RESET);
        return;
    }
    wdt_schedule(s);
}

static bool wdt_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                        MemTxAttrs attrs)
{
    bool valid = !(addr & 3) && addr < WDT_END && (addr <= WDT_LOCK || addr >= WDT_IRQ_LOAD_LOW);

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-wdt: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint64_t wdt_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdWdt *s = opaque;

    switch (addr) {
    case WDT_LOAD_LOW:
        return s->load & 0xffff;
    case WDT_LOAD_HIGH:
        return s->load >> 16;
    case WDT_CTRL:
        return s->ctrl;
    case WDT_INT_RAW:                   /* bit 4, "load busy", is over at once */
        return s->raw;
    case WDT_INT_MSK:
        return s->raw & s->ctrl;
    case WDT_CNT_LOW:
        return wdt_count(s) & 0xffff;
    case WDT_CNT_HIGH:
        return wdt_count(s) >> 16;
    case WDT_LOCK:
        return s->lock;
    case WDT_IRQ_LOAD_LOW:
        return s->irq_load & 0xffff;
    case WDT_IRQ_LOAD_HIGH:
        return s->irq_load >> 16;
    default:
        return 0;
    }
}

static void wdt_restart(SprdWdt *s)
{
    s->started_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    wdt_schedule(s);
}

static void wdt_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdWdt *s = opaque;
    uint32_t half = value & 0xffff;

    if (addr == WDT_LOCK) {
        s->lock = half;
        return;
    }
    if (s->lock != WDT_KEY) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-wdt: write 0x%x while locked\n", (unsigned)addr);
        return;
    }
    switch (addr) {
    case WDT_LOAD_LOW:                  /* the driver writes this half last */
        s->load = deposit32(s->load, 0, 16, half);
        wdt_restart(s);
        break;
    case WDT_LOAD_HIGH:
        s->load = deposit32(s->load, 16, 16, half);
        break;
    case WDT_IRQ_LOAD_LOW:
        s->irq_load = deposit32(s->irq_load, 0, 16, half);
        wdt_schedule(s);
        break;
    case WDT_IRQ_LOAD_HIGH:
        s->irq_load = deposit32(s->irq_load, 16, 16, half);
        break;
    case WDT_CTRL: {
        bool starts = (value & WDT_RUN) && !(s->ctrl & WDT_RUN);

        s->ctrl = value & 0xf;
        if (starts) {
            wdt_restart(s);
        } else {
            wdt_schedule(s);
        }
        break;
    }
    case WDT_INT_CLR:
        s->raw &= ~value;
        break;
    }
    wdt_update_irq(s);
}

static const MemoryRegionOps wdt_ops = {
    .read = wdt_read,
    .write = wdt_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = wdt_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void wdt_reset(DeviceState *dev)
{
    SprdWdt *s = SPRD_WDT(dev);

    timer_del(s->timer);
    s->load = s->irq_load = s->ctrl = s->raw = s->lock = 0;
    s->started_ns = 0;
    wdt_update_irq(s);
}

static void wdt_init(Object *obj)
{
    SprdWdt *s = SPRD_WDT(obj);

    memory_region_init_io(&s->iomem, obj, &wdt_ops, s, TYPE_SPRD_WDT, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, wdt_expired, s);
}

static void wdt_finalize(Object *obj)
{
    timer_free(SPRD_WDT(obj)->timer);
}

static const VMStateDescription vmstate_wdt = {
    .name = TYPE_SPRD_WDT,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(timer, SprdWdt),
        VMSTATE_UINT32(load, SprdWdt),
        VMSTATE_UINT32(irq_load, SprdWdt),
        VMSTATE_UINT32(ctrl, SprdWdt),
        VMSTATE_UINT32(raw, SprdWdt),
        VMSTATE_UINT32(lock, SprdWdt),
        VMSTATE_INT64(started_ns, SprdWdt),
        VMSTATE_END_OF_LIST()
    }
};

static void wdt_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_wdt;
    dc->desc = "UNISOC application watchdog";
    device_class_set_legacy_reset(dc, wdt_reset);
}

static const TypeInfo monitor_types[] = {
    {
        .name = TYPE_SPRD_THERMAL,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdThermal),
        .instance_init = thermal_init,
        .class_init = thermal_class_init,
    },
    {
        .name = TYPE_SPRD_WDT,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdWdt),
        .instance_init = wdt_init,
        .instance_finalize = wdt_finalize,
        .class_init = wdt_class_init,
    },
};

DEFINE_TYPES(monitor_types)
