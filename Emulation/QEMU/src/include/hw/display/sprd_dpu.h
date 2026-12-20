/*
 * UNISOC DPU r4p0 display processor (UMS512 / sharkl5Pro) for the K706 NEXT testbench.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_DISPLAY_SPRD_DPU_H
#define HW_DISPLAY_SPRD_DPU_H

#include "hw/core/sysbus.h"
#include "qom/object.h"
#include "ui/console.h"

#define TYPE_SPRD_DPU "sprd-dpu-r4p0"
OBJECT_DECLARE_SIMPLE_TYPE(SPRDDPUState, SPRD_DPU)

/* One 8 KiB window: DPU 0x000-0x7ff, DPU MMU 0x800-0x8ff, GSP r8p0 0x1000-0x1fff. */
#define SPRD_DPU_MMIO_SIZE      0x2000
#define SPRD_DPU_LAYERS         8

/* DPU registers (offsets from the original dpu_r4p0 driver's struct dpu_reg). */
#define SPRD_DPU_VERSION        0x000
#define SPRD_DPU_CTRL           0x004
#define SPRD_DPU_CFG0           0x008
#define SPRD_DPU_PANEL_SIZE     0x020
#define SPRD_DPU_BLEND_SIZE     0x024
#define SPRD_DPU_BG_COLOR       0x02c
#define SPRD_DPU_LAYER0         0x030       /* 8 layers of 0x30 bytes */
#define SPRD_DPU_LAYER_STRIDE   0x030
#define SPRD_DPU_WB_BASE        0x1b0
#define SPRD_DPU_WB_CTRL        0x1b4
#define SPRD_DPU_INT_EN         0x1e0
#define SPRD_DPU_INT_CLR        0x1e4
#define SPRD_DPU_INT_STS        0x1e8
#define SPRD_DPU_INT_RAW        0x1ec
#define SPRD_DPU_DPI_CTRL       0x1f0
#define SPRD_DPU_DPI_H_TIMING   0x1f4
#define SPRD_DPU_DPI_V_TIMING   0x1f8

/* Layer registers (offsets inside one layer). */
#define SPRD_LAYER_ADDR0        0x00
#define SPRD_LAYER_CTRL         0x10
#define SPRD_LAYER_SIZE         0x14
#define SPRD_LAYER_PITCH        0x18
#define SPRD_LAYER_POS          0x1c
#define SPRD_LAYER_ALPHA        0x20
#define SPRD_LAYER_PALLETE      0x28
#define SPRD_LAYER_CROP_START   0x2c

/* DPU_CTRL bits as written by dpu_run/dpu_stop/dpu_flip. */
#define SPRD_DPU_CTRL_RUN       (1u << 0)
#define SPRD_DPU_CTRL_STOP      (1u << 1)
#define SPRD_DPU_CTRL_UPDATE    (1u << 2)

/* Interrupt bits (DISPC_INT_* of the original driver). */
#define SPRD_DPU_INT_DONE       (1u << 0)
#define SPRD_DPU_INT_TE         (1u << 1)
#define SPRD_DPU_INT_ERR        (1u << 2)
#define SPRD_DPU_INT_UPDATE     (1u << 4)
#define SPRD_DPU_INT_VSYNC      (1u << 5)
#define SPRD_DPU_INT_WB_DONE    (1u << 6)
#define SPRD_DPU_INT_WB_FAIL    (1u << 7)

/* DPU MMU (iommuvaul5p-dispc), registers at window offset 0x800. */
#define SPRD_DPU_MMU            0x800
#define SPRD_MMU_EN             0x04        /* bit 0: translation enabled */
#define SPRD_MMU_FIRST_PPN      0x10        /* page table physical address >> 12 */
#define SPRD_MMU_DEFAULT_PPN    0x14
#define SPRD_MMU_FIRST_VPN      0x1c        /* first IOVA >> 12 */
#define SPRD_MMU_VPN_RANGE      0x20        /* number of pages - 1 */

/* GSP r8p0 window. */
#define SPRD_DPU_GSP            0x1000
#define SPRD_GSP_GLB_CFG        0x000       /* bit 0: run */

struct SPRDDPUState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    MemoryRegion *dma_mr;       /* property "memory": what the DPU fetches from */
    AddressSpace dma_as;
    qemu_irq irq;               /* DPU interrupt (GIC SPI 27 on UMS512) */
    qemu_irq gsp_irq;           /* GSP interrupt (GIC SPI 26); never raised */
    QEMUTimer *frame_timer;
    QemuConsole *con;

    uint32_t regs[SPRD_DPU_MMIO_SIZE / 4];
    uint32_t dpi_clock_hz;      /* property: pixel clock the kernel programs */
    uint32_t refresh_hz;        /* property: fixed VSYNC rate (testbench, 0 = panel timing) */
    bool boot_running;          /* property: leave reset as the boot loader hands over */
    uint32_t console_rotation;  /* property: degrees the scan-out turns counter-clockwise on the console */
    bool lazy_redraw;           /* property: recompose the console only after a register update */
    bool running;
    uint64_t frames;            /* frame periods completed while running */
    uint64_t updates;           /* register updates latched */
    uint32_t *panel_fb;         /* composition buffer of a rotated console */
    size_t panel_fb_pixels;
    uint64_t drawn_updates;     /* 'updates' at the last composition (lazy redraw) */
    unsigned lazy_skips;
    bool force_redraw;
    unsigned long *reported;    /* registers whose first access was logged */
    bool warned[8];             /* one-time scan-out warnings */
};

#endif
