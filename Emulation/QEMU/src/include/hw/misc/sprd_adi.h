/*
 * UNISOC (Spreadtrum) ADI controller with the SC2730 PMIC watchdog, K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_MISC_SPRD_ADI_H
#define HW_MISC_SPRD_ADI_H

#include "hw/core/sysbus.h"
#include "qemu/timer.h"
#include "qom/object.h"

#define TYPE_SPRD_ADI "sprd-adi"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDADIState, SPRD_ADI)

#define SPRD_ADI_MMIO_SIZE      0x100000    /* original node: reg <0x32100000 0x100000> */
#define SPRD_ADI_CTRL_SIZE      0x400       /* controller registers 0x000..0x3ff */
#define SPRD_ADI_SLAVE_OFFSET   0x20000     /* sharkl5 match data: 15-bit address mode */
#define SPRD_ADI_SLAVE_SIZE     0x20000
#define SPRD_ADI_PMIC_REGS      (SPRD_ADI_SLAVE_SIZE / 4)

struct SPRDADIState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    QEMUTimer *wdg_timer;

    uint32_t ctrl[SPRD_ADI_CTRL_SIZE / 4];  /* controller registers: plain storage */
    uint16_t pmic[SPRD_ADI_PMIC_REGS];      /* 16-bit PMIC registers of the slave window */
    uint32_t rd_data;                       /* REG_ADI_RD_DATA after the last RD_CMD */
    /* Optional SC2730 read-only fixture. No physical OTP backing. */
    bool efs_present;
    uint16_t clk32kless_status;
    bool pwr_prot_lab; /* Optional SC2730 digital handshake only. */
    bool efs_no_standby;
    bool efs_no_data;
    int64_t efs_deadline;
    bool wdg_unlocked;
    uint32_t guest_resets;                  /* resets requested by the PMIC watchdog */
    uint32_t last_mode;                     /* RST_STATUS bits 7:4 at the last request */
};

#endif
