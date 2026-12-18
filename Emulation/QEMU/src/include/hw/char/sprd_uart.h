/*
 * UNISOC (Spreadtrum) SPRD UART model for the K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_CHAR_SPRD_UART_H
#define HW_CHAR_SPRD_UART_H

#include "hw/core/sysbus.h"
#include "chardev/char-fe.h"
#include "qemu/fifo8.h"
#include "qemu/timer.h"
#include "qom/object.h"

#define TYPE_SPRD_UART "sprd-uart"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDUARTState, SPRD_UART)

#define SPRD_UART_FIFO_SIZE 128

struct SPRDUARTState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    CharFrontend chr;
    qemu_irq irq;
    Fifo8 rx_fifo;
    QEMUTimer *rx_timeout;

    uint32_t ien;
    uint32_t latched;       /* break (bit 7) and receive timeout (bit 13) */
    uint32_t lsr;           /* overrun / break, cleared when read */
    uint32_t lcr;
    uint32_t ctl1;
    uint32_t ctl2;
    uint32_t clkd0;
    uint32_t clkd1;
    uint32_t clock_hz;      /* property: functional clock, 26 MHz on UMS512 */
    uint64_t tx_bytes;
    uint64_t rx_bytes;
    bool iclr_read_logged;  /* not migrated: diagnostic only */
};

#endif
