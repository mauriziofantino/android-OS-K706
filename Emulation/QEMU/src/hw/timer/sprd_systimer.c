/*
 * UNISOC (Spreadtrum) AON system counters for the K706 NEXT testbench.
 *
 * Two free-running counters of the UMS512 AON block, modelled only at the
 * offsets the original Linux 4.14.133 kernel reads (sprd_systimer_init, which
 * maps them with of_iomap even when their DT nodes are disabled) and the one
 * that the original U-Boot reads until it gives the same value twice (0x04):
 *   "sprd,syst-timer"   0x322e0000, 1 kHz, 32 bits (wide = false):
 *                       0x04 SYST_VALUE and 0x0c SYST_VALUE_SHDW return the
 *                       count.
 *   "sprd,sysfrt-timer" 0x32040000, 32768 Hz, 64 bits (wide = true):
 *                       0x04 returns the low word and latches the high word,
 *                       0x0c returns the latched high word.
 * The kernel converts the counts with clocks_calc_mult_shift(1000) and (32768),
 * which fixes the frequencies. Counting follows QEMU's virtual clock, so it is
 * deterministic under -icount. The SYST alarm and interrupt registers and every
 * other offset are not modelled: reads return 0 and writes are ignored, both
 * logged as unimplemented.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/timer/sprd_systimer.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"

#define R_VALUE_LOW     0x04    /* 32-bit: count; wide: low word, latches the high word */
#define R_VALUE_SHDW    0x0c    /* 32-bit: count; wide: latched high word */

static uint64_t sprd_systimer_count(SPRDSysTimerState *s)
{
    return muldiv64(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), s->freq_hz,
                    NANOSECONDS_PER_SECOND);
}

static uint64_t sprd_systimer_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDSysTimerState *s = SPRD_SYSTIMER(opaque);
    uint64_t count;

    switch (offset) {
    case R_VALUE_LOW:
        count = sprd_systimer_count(s);
        s->latched_high = s->wide ? count >> 32 : 0;
        return (uint32_t)count;
    case R_VALUE_SHDW:
        if (s->wide) {
            return s->latched_high;
        }
        return (uint32_t)sprd_systimer_count(s);
    default:
        break;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-systimer (%u Hz): read of unmodelled offset 0x%"
                  HWADDR_PRIx "\n", s->freq_hz, offset);
    return 0;
}

static void sprd_systimer_write(void *opaque, hwaddr offset, uint64_t value,
                                unsigned size)
{
    SPRDSysTimerState *s = SPRD_SYSTIMER(opaque);

    qemu_log_mask(LOG_UNIMP, "sprd-systimer (%u Hz): write 0x%" PRIx64
                  " to unmodelled offset 0x%" HWADDR_PRIx " ignored\n",
                  s->freq_hz, value, offset);
}

static const MemoryRegionOps sprd_systimer_ops = {
    .read = sprd_systimer_read,
    .write = sprd_systimer_write,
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

static void sprd_systimer_init(Object *obj)
{
    SPRDSysTimerState *s = SPRD_SYSTIMER(obj);

    memory_region_init_io(&s->iomem, obj, &sprd_systimer_ops, s,
                          TYPE_SPRD_SYSTIMER, SPRD_SYSTIMER_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
}

static void sprd_systimer_realize(DeviceState *dev, Error **errp)
{
    SPRDSysTimerState *s = SPRD_SYSTIMER(dev);

    if (!s->freq_hz) {
        error_setg(errp, "sprd-systimer: 'frequency' must be non-zero");
    }
}

static const VMStateDescription vmstate_sprd_systimer = {
    .name = TYPE_SPRD_SYSTIMER,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(latched_high, SPRDSysTimerState),
        VMSTATE_END_OF_LIST()
    },
};

static const Property sprd_systimer_properties[] = {
    DEFINE_PROP_UINT32("frequency", SPRDSysTimerState, freq_hz, 1000),
    DEFINE_PROP_BOOL("wide", SPRDSysTimerState, wide, false),
};

static void sprd_systimer_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_systimer_realize;
    dc->vmsd = &vmstate_sprd_systimer;
    device_class_set_props(dc, sprd_systimer_properties);
}

static const TypeInfo sprd_systimer_info = {
    .name = TYPE_SPRD_SYSTIMER,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDSysTimerState),
    .instance_init = sprd_systimer_init,
    .class_init = sprd_systimer_class_init,
};

static void sprd_systimer_register_types(void)
{
    type_register_static(&sprd_systimer_info);
}

type_init(sprd_systimer_register_types)
