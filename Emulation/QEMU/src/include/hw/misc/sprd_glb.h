/*
 * UNISOC (Spreadtrum) global register block (syscon) for the K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_MISC_SPRD_GLB_H
#define HW_MISC_SPRD_GLB_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_SPRD_GLB "sprd-glb"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDGlbState, SPRD_GLB)

#define SPRD_GLB_SET_ALIAS  0x1000      /* write: register |= value  */
#define SPRD_GLB_CLR_ALIAS  0x2000      /* write: register &= ~value */
#define SPRD_GLB_PD_OFF     7           /* power-domain state code "off" */
#define SPRD_GLB_MAX_CPUS   8

struct SPRDGlbState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    char *label;
    uint32_t size;
    uint32_t nregs;             /* size / 4: length of regs, migrated */
    uint32_t *regs;
    unsigned long *reported;    /* registers whose first access was logged */

    /* Optional power-domain rule (pd-ctrl == UINT32_MAX: none). */
    uint32_t pd_ctrl;           /* control register offset */
    uint32_t pd_force;          /* force-shutdown bit(s) in the control register */
    uint32_t pd_status;         /* status register offset */
    uint32_t pd_status_mask;    /* state field in the status register */
    uint32_t pd_ctrl_reset;     /* control register value at reset */

    /* UMS512 PMU only: power domains of the application CPUs (0: none). */
    uint32_t cpu_domains;
    uint32_t cpu_off;           /* bit n: CPU n is without power */
    uint32_t cpu_idle;          /* bit n: switched off by itself, an interrupt wakes it */
    uint32_t cpu_wake;          /* bit n: level of the "cpu-wake" input */
    QEMUBH *cpu_wake_bh;
    qemu_irq cpu_power[SPRD_GLB_MAX_CPUS];
};

/*
 * CPU n executes WFI after asking for the removal of its power. True when the
 * power controller switches it off now; "cpu-power" rises again when it wakes.
 */
bool sprd_glb_cpu_sleep(SPRDGlbState *s, unsigned cpu);

#endif
