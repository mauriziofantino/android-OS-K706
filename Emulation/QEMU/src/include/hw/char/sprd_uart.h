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
#define SPRD_UART_BRIDGE_BUF 1024   /* input-bridge packets waiting for FIFO room */
#define SPRD_UART_BRIDGE_PACKET 8

struct QemuInputHandlerState;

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

    /*
     * Testbench input bridge (property "input-bridge", K706 NEXT demo; not a
     * SoC feature): QEMU pointer and keyboard events become 8-byte packets on
     * the receive side of this UART, read by a guest daemon.
     */
    bool input_bridge;
    struct QemuInputHandlerState *bridge_hs;
    int32_t bridge_x;       /* last absolute position, 0..INPUT_EVENT_ABS_MAX */
    int32_t bridge_y;
    bool bridge_touch;      /* left button held */
    bool bridge_moved;      /* not migrated: within one event batch */
    bool bridge_changed;    /* not migrated: within one event batch */
    uint8_t bridge_buf[SPRD_UART_BRIDGE_BUF];
    uint32_t bridge_len;
    uint64_t bridge_packets;
    uint64_t bridge_dropped;

    /*
     * Testbench entropy source (property "entropy-source", A10_EMU_KVM_GICV3; not a SoC feature): after
     * every reset the receive side carries up to "entropy-budget" bytes of the host's random generator
     * (qemu_guest_getrandom) at the line rate, paused while the FIFO is full; then nothing until the next
     * reset. A restored state discards the bytes it carried and receives fresh ones.
     */
    QEMUTimer *entropy_timer;
    bool entropy_source;
    uint32_t entropy_budget;
    uint32_t entropy_left;
    uint64_t entropy_bytes;
};

#endif
