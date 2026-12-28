/*
 * UNISOC MIPI DSI host r3p1 (UMS512 / sharkl5Pro) for the K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_DISPLAY_SPRD_DSI_H
#define HW_DISPLAY_SPRD_DSI_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_SPRD_DSI "sprd-dsi-r3p1"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDDSIState, SPRD_DSI)

#define SPRD_DSI_MMIO_SIZE  0x1000
#define SPRD_DSI_PAYLOAD_MAX 256

struct SPRDDSIState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    qemu_irq irq[2];            /* GIC SPI 30 and 31 on UMS512; never raised */
    uint32_t regs[SPRD_DSI_MMIO_SIZE / 4];
    unsigned long *reported;    /* registers whose first access was logged */

    bool link_status;           /* answer version, FIFO and D-PHY status */
    bool reading;
    uint8_t phy_addr;
    uint8_t phy_regs[256];      /* behind the D-PHY test interface */
    uint8_t payload[SPRD_DSI_PAYLOAD_MAX];
    uint32_t payload_len;
};

#endif
