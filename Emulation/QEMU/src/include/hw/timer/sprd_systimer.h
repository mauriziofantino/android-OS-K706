/*
 * UNISOC (Spreadtrum) AON system counters for the K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_TIMER_SPRD_SYSTIMER_H
#define HW_TIMER_SPRD_SYSTIMER_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_SPRD_SYSTIMER "sprd-systimer"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDSysTimerState, SPRD_SYSTIMER)

#define SPRD_SYSTIMER_SIZE 0x10

struct SPRDSysTimerState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    uint32_t freq_hz;       /* property "frequency" */
    bool wide;              /* property "wide": 64-bit sysfrt layout */
    uint32_t latched_high;  /* high word latched by a low-word read (wide) */
};

#endif
