/*
 * UNISOC DPU r4p0 display processor (UMS512 / sharkl5Pro) for the K706 NEXT testbench.
 *
 * Behaviour derived from the register use of the original vendor Linux 4.14
 * driver (drivers/gpu/drm/sprd/dpu/dpu_r4p0.c, sprd_dpu.c) that runs unmodified
 * in the guest. One 8 KiB window holds three blocks that share the hardware:
 *   0x0000-0x07ff  DPU registers (struct dpu_reg of the driver)
 *   0x0800-0x08ff  DPU MMU ("sprd,iommuvaul5p-dispc" ctrl registers)
 *   0x1000-0x1fff  GSP r8p0 2D engine
 *
 * Modelled:
 *  - DPU_CTRL: RUN (bit 0) starts the timing generator; in DPI mode a frame
 *    period later and every period after that the DPI VSYNC interrupt is
 *    raised. STOP (bit 1) ends the run at the next frame end with the DONE
 *    interrupt. REG_UPDATE (bit 2) is latched at the next frame start with the
 *    UPDATE_DONE interrupt and then reads back as 0. In EDPI mode (CFG0 bit 0)
 *    one RUN produces one frame and DONE.
 *  - INT_EN / INT_CLR (write 1 to clear) / INT_STS (= RAW & EN) / INT_RAW;
 *    the interrupt line is (RAW & EN) != 0.
 *  - frame period = htotal * vtotal / pixel clock, with the totals from
 *    PANEL_SIZE and DPI_H/V_TIMING and the pixel clock from the "dpi-clock-hz"
 *    property (the rate the original driver requests for the original panel);
 *    60 Hz when timings are not programmed.
 *  - scan-out to a QEMU graphic console, only when a display front end asks
 *    for an update: background colour plus enabled layers in index order,
 *    ARGB8888 (byte-swap and R/B swap variants) and RGB565, solid "pallete"
 *    layers, layer/pixel/pre-multiplied alpha, crop and pitch, no scaling or
 *    rotation. Layer addresses go through the DPU MMU: with translation
 *    enabled, PTE = page table[(iova >> 12) - first_vpn], physical address =
 *    PTE << 12 | offset (as written by the original sprd_iommuvau driver);
 *    out-of-range addresses pass through only with the VA-out bypass bit.
 * Not modelled (logged once, never answered with an invented status):
 *  - DPU version register (reads 0), enhancement LUT read-back, checksum,
 *    status registers, write-back (no WB_DONE/WB_FAIL), underflow, TE;
 *    YUV and XFBC-compressed layers, rotation, the SR scaler;
 *  - the GSP engine: a GSP run request is logged and never completes;
 *  - the global reset line from AP AHB.
 * Boot-loader handoff ("boot-running", default off): the original U-Boot brings
 * the display up and leaves the DPU running, and the original device tree has no
 * "sprd,initial-stop-state", so the kernel never starts the DPU itself in DPI
 * mode (dpu_flip only issues REG_UPDATE on a running DPU, and the DSI encoder
 * skips its first enable). With boot-running the model leaves reset in that
 * handed-over state: timing generator running (RUN), every register else zero
 * (black background, no layer, no interrupt enabled), 60 Hz until the kernel
 * programs the panel timing. Without it the model starts stopped, which only
 * matches a kernel booted with "sprd,initial-stop-state".
 * Registers without a rule are plain storage; the first access to each of
 * them is logged as unimplemented.
 * Testbench viewing aids (properties, default off, no effect on the guest):
 * "console-rotation" (0/90/180/270) turns the composed panel image counter-
 * clockwise on the QEMU console: 90 shows the K706's 720x1280 portrait scan-out
 * as the 1280x720 landscape picture the user sees (Android renders landscape
 * and the original SurfaceFlinger turns it into the panel, QF property
 * persist.sys.qf.sf.hwrotation=90). "lazy-redraw" recomposes the console only
 * after a latched register update (at least every SPRD_DPU_LAZY_MAX_SKIPS
 * refreshes), so an interactive window does not recompose idle frames.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/display/sprd_dpu.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/bswap.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"
#include "system/kvm.h"
#include "system/memory.h"
#include "ui/console.h"

enum {
    WARN_VERSION,
    WARN_FORMAT,
    WARN_ROTATION,
    WARN_TRANSLATE,
    WARN_DEPTH,
    WARN_WB,
    WARN_GSP,
    WARN_RO,
};

#define REG(s, off)         ((s)->regs[(off) / 4])
#define LAYER(s, i, off)    REG(s, SPRD_DPU_LAYER0 + (i) * SPRD_DPU_LAYER_STRIDE + (off))
#define MMU(s, off)         REG(s, SPRD_DPU_MMU + (off))
#define SPRD_DPU_LAZY_MAX_SKIPS 15

static void sprd_dpu_warn(SPRDDPUState *s, int which, const char *fmt, ...)
    G_GNUC_PRINTF(3, 4);

static void sprd_dpu_warn(SPRDDPUState *s, int which, const char *fmt, ...)
{
    va_list ap;
    g_autofree char *msg = NULL;

    if (s->warned[which]) {
        return;
    }
    s->warned[which] = true;
    va_start(ap, fmt);
    msg = g_strdup_vprintf(fmt, ap);
    va_end(ap);
    qemu_log_mask(LOG_UNIMP, "sprd-dpu: %s\n", msg);
}

static bool sprd_dpu_modelled(uint32_t off)
{
    if (off >= SPRD_DPU_LAYER0 &&
        off < SPRD_DPU_LAYER0 + SPRD_DPU_LAYERS * SPRD_DPU_LAYER_STRIDE) {
        return true;
    }
    switch (off) {
    case SPRD_DPU_CTRL:
    case SPRD_DPU_CFG0:
    case SPRD_DPU_PANEL_SIZE:
    case SPRD_DPU_BLEND_SIZE:
    case SPRD_DPU_BG_COLOR:
    case SPRD_DPU_INT_EN:
    case SPRD_DPU_INT_CLR:
    case SPRD_DPU_INT_STS:
    case SPRD_DPU_INT_RAW:
    case SPRD_DPU_DPI_CTRL:
    case SPRD_DPU_DPI_H_TIMING:
    case SPRD_DPU_DPI_V_TIMING:
    case SPRD_DPU_MMU + SPRD_MMU_EN:
    case SPRD_DPU_MMU + SPRD_MMU_FIRST_PPN:
    case SPRD_DPU_MMU + SPRD_MMU_DEFAULT_PPN:
    case SPRD_DPU_MMU + SPRD_MMU_FIRST_VPN:
    case SPRD_DPU_MMU + SPRD_MMU_VPN_RANGE:
        return true;
    default:
        return false;
    }
}

static void sprd_dpu_report(SPRDDPUState *s, uint32_t off, bool write,
                            uint32_t value)
{
    if (sprd_dpu_modelled(off) || test_and_set_bit(off / 4, s->reported)) {
        return;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-dpu: register 0x%04x (%s) has no model: "
                  "first %s 0x%08x (plain storage, no side effects)\n", off,
                  off >= SPRD_DPU_GSP ? "gsp" : off >= SPRD_DPU_MMU ? "mmu" : "dpu",
                  write ? "write" : "read", value);
}

static void sprd_dpu_update_irq(SPRDDPUState *s)
{
    qemu_set_irq(s->irq, !!(REG(s, SPRD_DPU_INT_RAW) & REG(s, SPRD_DPU_INT_EN)));
}

static void sprd_dpu_raise(SPRDDPUState *s, uint32_t bits)
{
    REG(s, SPRD_DPU_INT_RAW) |= bits;
    sprd_dpu_update_irq(s);
}

static bool sprd_dpu_edpi(SPRDDPUState *s)
{
    return REG(s, SPRD_DPU_CFG0) & 1;
}

static int64_t sprd_dpu_frame_ns(SPRDDPUState *s)
{
    uint32_t size = REG(s, SPRD_DPU_PANEL_SIZE);
    uint32_t h = REG(s, SPRD_DPU_DPI_H_TIMING);
    uint32_t v = REG(s, SPRD_DPU_DPI_V_TIMING);
    uint64_t width = size & 0xffff, height = size >> 16;
    uint64_t htotal = width + (h & 0xff) + extract32(h, 8, 12) + extract32(h, 20, 12);
    uint64_t vtotal = height + (v & 0xff) + extract32(v, 8, 12) + extract32(v, 20, 12);

    if (s->refresh_hz) {
        /*
         * Testbench option (A10_EMU, not STOCK): a fixed, lower VSYNC rate so that
         * a software renderer composes fewer frames. 0 keeps the panel timing.
         */
        return NANOSECONDS_PER_SECOND / s->refresh_hz;
    }
    if (!s->dpi_clock_hz || !width || !height) {
        return NANOSECONDS_PER_SECOND / 60;
    }
    return muldiv64(htotal * vtotal, NANOSECONDS_PER_SECOND, s->dpi_clock_hz);
}

static void sprd_dpu_arm(SPRDDPUState *s)
{
    timer_mod(s->frame_timer,
              qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + sprd_dpu_frame_ns(s));
}

static void sprd_dpu_frame(void *opaque)
{
    SPRDDPUState *s = SPRD_DPU(opaque);
    uint32_t ctrl = REG(s, SPRD_DPU_CTRL);
    uint32_t bits = 0;

    if (!s->running) {
        return;
    }
    s->frames++;
    if (ctrl & SPRD_DPU_CTRL_UPDATE) {
        ctrl &= ~SPRD_DPU_CTRL_UPDATE;
        bits |= SPRD_DPU_INT_UPDATE;
        s->updates++;
    }
    if (sprd_dpu_edpi(s) || (ctrl & SPRD_DPU_CTRL_STOP)) {
        ctrl &= ~(SPRD_DPU_CTRL_RUN | SPRD_DPU_CTRL_STOP);
        bits |= SPRD_DPU_INT_DONE;
        s->running = false;
    }
    if (!sprd_dpu_edpi(s)) {
        bits |= SPRD_DPU_INT_VSYNC;
    }
    REG(s, SPRD_DPU_CTRL) = ctrl;
    sprd_dpu_raise(s, bits);
    if (s->running) {
        sprd_dpu_arm(s);
    }
}

static void sprd_dpu_ctrl_write(SPRDDPUState *s, uint32_t value)
{
    REG(s, SPRD_DPU_CTRL) = value;
    if ((value & SPRD_DPU_CTRL_RUN) && !s->running) {
        s->running = true;
        sprd_dpu_arm(s);
    }
}

static void sprd_dpu_gsp_write(SPRDDPUState *s, uint32_t off, uint32_t value)
{
    if (off == SPRD_DPU_GSP + SPRD_GSP_GLB_CFG && (value & 1)) {
        sprd_dpu_warn(s, WARN_GSP, "GSP r8p0 run requested (GLB_CFG 0x%08x): the "
                      "2D engine is not modelled, no completion interrupt", value);
    }
}

static uint64_t sprd_dpu_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDDPUState *s = SPRD_DPU(opaque);
    uint32_t off = offset & ~3u;
    uint32_t value;

    switch (off) {
    case SPRD_DPU_VERSION:
        sprd_dpu_warn(s, WARN_VERSION, "DPU version register read: value not "
                      "known for the original part, returning 0");
        value = 0;
        break;
    case SPRD_DPU_INT_STS:
        value = REG(s, SPRD_DPU_INT_RAW) & REG(s, SPRD_DPU_INT_EN);
        break;
    case SPRD_DPU_INT_CLR:
        value = 0;
        break;
    default:
        value = REG(s, off);
        sprd_dpu_report(s, off, false, value);
        break;
    }
    return extract32(value, (offset & 3) * 8, size * 8);
}

static void sprd_dpu_write(void *opaque, hwaddr offset, uint64_t data,
                           unsigned size)
{
    SPRDDPUState *s = SPRD_DPU(opaque);
    uint32_t off = offset & ~3u;
    uint32_t value = data;

    if (size < 4) {
        value = deposit32(REG(s, off), (offset & 3) * 8, size * 8, data);
    }
    switch (off) {
    case SPRD_DPU_CTRL:
        sprd_dpu_ctrl_write(s, value);
        break;
    case SPRD_DPU_INT_EN:
        REG(s, off) = value;
        sprd_dpu_update_irq(s);
        break;
    case SPRD_DPU_INT_CLR:
        REG(s, SPRD_DPU_INT_RAW) &= ~value;
        sprd_dpu_update_irq(s);
        break;
    case SPRD_DPU_INT_STS:
    case SPRD_DPU_INT_RAW:
        sprd_dpu_warn(s, WARN_RO, "write 0x%08x to read-only interrupt status "
                      "0x%03x ignored", value, off);
        break;
    case SPRD_DPU_WB_CTRL:
        if (value & 1) {
            sprd_dpu_warn(s, WARN_WB, "write-back requested (WB_CTRL 0x%08x): not "
                          "modelled, no WB_DONE/WB_FAIL interrupt", value);
        }
        REG(s, off) = value;
        sprd_dpu_report(s, off, true, value);
        break;
    default:
        REG(s, off) = value;
        sprd_dpu_report(s, off, true, value);
        if (off >= SPRD_DPU_GSP) {
            sprd_dpu_gsp_write(s, off, value);
        }
        break;
    }
}

static const MemoryRegionOps sprd_dpu_ops = {
    .read = sprd_dpu_read,
    .write = sprd_dpu_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    /*
     * The original driver writes registers through a plain struct (no writel), so its compiler merges
     * adjacent 32-bit stores into one 64-bit STP (dpu_init: panel_size and blend_size at 0x20/0x24); the
     * SoC interconnect accepts that. 64-bit accesses are therefore valid and are split by the memory core
     * into two 32-bit register accesses, low word first; the register file itself stays 32-bit.
     */
    .valid = {
        .min_access_size = 1,
        .max_access_size = 8,
    },
    .impl = {
        .min_access_size = 1,
        .max_access_size = 4,
    },
};

/* ---------------------------------------------------------------- scan-out */

/*
 * Under KVM the guest can write a layer or the IOMMU table through a non-cacheable mapping (ION
 * write-combine buffers) straight to memory, while this model reads guest RAM through QEMU's
 * cacheable mapping. Without FEAT_S2FWB (RK3588: Cortex-A76/A55) a line read for an earlier frame
 * can still be cached and stale, so clean and invalidate the host lines to the point of coherency
 * first (EL0 may: Linux sets SCTLR_EL1.UCI). The model never writes these buffers. TCG: unchanged.
 */
static MemTxResult sprd_dpu_dma_read(SPRDDPUState *s, hwaddr pa, void *buf, hwaddr len)
{
#if defined(__aarch64__) && defined(__linux__)
    if (kvm_enabled()) {
        hwaddr mapped = len;
        uint8_t *host = address_space_map(&s->dma_as, pa, &mapped, false, MEMTXATTRS_UNSPECIFIED);

        if (host && mapped == len) {
            static uintptr_t line;
            uintptr_t p, end = (uintptr_t)host + len;

            if (!line) {
                uint64_t ctr;

                asm volatile("mrs %0, ctr_el0" : "=r"(ctr));
                line = 4u << ((ctr >> 16) & 0xf);     /* DminLine, in words */
            }
            for (p = (uintptr_t)host & ~(line - 1); p < end; p += line) {
                asm volatile("dc civac, %0" : : "r"(p) : "memory");
            }
            asm volatile("dsb sy" : : : "memory");
            memcpy(buf, host, len);
            address_space_unmap(&s->dma_as, host, mapped, false, len);
            return MEMTX_OK;
        }
        if (host) {
            address_space_unmap(&s->dma_as, host, mapped, false, 0);
        }
    }
#endif
    return address_space_read(&s->dma_as, pa, MEMTXATTRS_UNSPECIFIED, buf, len);
}

static bool sprd_dpu_translate(SPRDDPUState *s, uint32_t iova, hwaddr *pa)
{
    uint32_t en = MMU(s, SPRD_MMU_EN);
    uint32_t first = MMU(s, SPRD_MMU_FIRST_VPN);
    uint32_t vpn = iova >> 12;
    uint32_t pte;

    if (!(en & 1)) {
        *pa = iova;
        return true;
    }
    if (vpn < first || vpn - first > MMU(s, SPRD_MMU_VPN_RANGE)) {
        if (en & (1u << 4)) {
            *pa = iova;
            return true;
        }
        return false;
    }
    if (sprd_dpu_dma_read(s, ((hwaddr)MMU(s, SPRD_MMU_FIRST_PPN) << 12) +
                          (hwaddr)(vpn - first) * 4, &pte, sizeof(pte)) != MEMTX_OK) {
        return false;
    }
    *pa = ((hwaddr)le32_to_cpu(pte) << 12) | (iova & 0xfff);
    return true;
}

/* Read len bytes at a device address, page by page; untranslatable bytes read 0. */
static void sprd_dpu_fetch(SPRDDPUState *s, uint32_t iova, uint8_t *buf,
                           uint32_t len)
{
    while (len) {
        uint32_t chunk = MIN(len, 0x1000 - (iova & 0xfff));
        hwaddr pa;

        if (!sprd_dpu_translate(s, iova, &pa) ||
            sprd_dpu_dma_read(s, pa, buf, chunk) != MEMTX_OK) {
            sprd_dpu_warn(s, WARN_TRANSLATE, "layer address 0x%08x cannot be "
                          "translated or read; drawn as black", iova);
            memset(buf, 0, chunk);
        }
        iova += chunk;
        buf += chunk;
        len -= chunk;
    }
}

static inline uint32_t sprd_dpu_blend(uint32_t dst, uint32_t r, uint32_t g,
                                      uint32_t b, uint32_t a, bool premult)
{
    uint32_t dr = (dst >> 16) & 0xff, dg = (dst >> 8) & 0xff, db = dst & 0xff;
    uint32_t inv = 255 - a;

    if (premult) {
        dr = MIN(255, r + dr * inv / 255);
        dg = MIN(255, g + dg * inv / 255);
        db = MIN(255, b + db * inv / 255);
    } else {
        dr = (r * a + dr * inv) / 255;
        dg = (g * a + dg * inv) / 255;
        db = (b * a + db * inv) / 255;
    }
    return 0xff000000u | dr << 16 | dg << 8 | db;
}

static void sprd_dpu_draw_layer(SPRDDPUState *s, int i, uint32_t *fb,
                                int stride, int width, int height)
{
    uint32_t ctrl = LAYER(s, i, SPRD_LAYER_CTRL);
    uint32_t pos = LAYER(s, i, SPRD_LAYER_POS);
    uint32_t size = LAYER(s, i, SPRD_LAYER_SIZE);
    uint32_t crop = LAYER(s, i, SPRD_LAYER_CROP_START);
    uint32_t layer_alpha = LAYER(s, i, SPRD_LAYER_ALPHA) & 0xff;
    int dx = pos & 0xffff, dy = pos >> 16;
    int w = size & 0xffff, h = size >> 16;
    int format = extract32(ctrl, 4, 4);
    bool premult = ctrl & (1u << 16);
    int bpp, row, col;
    g_autofree uint8_t *line = NULL;

    if (ctrl & (1u << 13)) {                        /* pallete (solid) layer */
        uint32_t c = LAYER(s, i, SPRD_LAYER_PALLETE);

        for (row = dy; row < MIN(dy + h, height); row++) {
            for (col = dx; col < MIN(dx + w, width); col++) {
                fb[row * stride + col] = sprd_dpu_blend(fb[row * stride + col],
                    (c >> 16) & 0xff, (c >> 8) & 0xff, c & 0xff, layer_alpha, false);
            }
        }
        return;
    }
    if (extract32(ctrl, 20, 3)) {
        sprd_dpu_warn(s, WARN_ROTATION, "layer %d rotation %u not modelled; layer "
                      "not drawn", i, extract32(ctrl, 20, 3));
        return;
    }
    if (format == 3) {
        bpp = 4;
    } else if (format == 4) {
        bpp = 2;
    } else {
        sprd_dpu_warn(s, WARN_FORMAT, "layer %d format %d (YUV or XFBC) not "
                      "modelled; layer not drawn", i, format);
        return;
    }
    line = g_malloc(w * bpp);
    for (row = 0; row < h && dy + row < height; row++) {
        uint32_t pitch = LAYER(s, i, SPRD_LAYER_PITCH) & 0xffff;
        uint32_t src = LAYER(s, i, SPRD_LAYER_ADDR0) +
                       (((crop >> 16) + row) * pitch + (crop & 0xffff)) * bpp;
        uint32_t *out = &fb[(dy + row) * stride];

        sprd_dpu_fetch(s, src, line, w * bpp);
        for (col = 0; col < w && dx + col < width; col++) {
            uint32_t r, g, b, a;

            if (bpp == 4) {
                uint32_t p = ldl_le_p(line + col * 4);

                if (extract32(ctrl, 8, 2) == 3) {
                    p = bswap32(p);
                }
                a = p >> 24;
                r = (p >> 16) & 0xff;
                g = (p >> 8) & 0xff;
                b = p & 0xff;
                if (ctrl & (1u << 10)) {
                    uint32_t t = r;
                    r = b;
                    b = t;
                }
            } else {
                uint32_t p = lduw_le_p(line + col * 2);

                r = ((p >> 11) & 0x1f) * 255 / 31;
                g = ((p >> 5) & 0x3f) * 255 / 63;
                b = (p & 0x1f) * 255 / 31;
                a = 255;
                if (ctrl & (1u << 12)) {
                    uint32_t t = r;
                    r = b;
                    b = t;
                }
            }
            if (ctrl & (1u << 2)) {                 /* layer alpha only */
                a = layer_alpha;
            } else if (ctrl & (1u << 3)) {          /* combo: pixel * layer */
                a = a * layer_alpha / 255;
            }
            out[dx + col] = sprd_dpu_blend(out[dx + col], r, g, b, a, premult);
        }
    }
}

/* Copy the composed panel image to the console turned counter-clockwise. */
static void sprd_dpu_rotate(SPRDDPUState *s, const uint32_t *src, int width,
                            int height, DisplaySurface *surface)
{
    uint32_t *dst = surface_data(surface);
    int stride = surface_stride(surface) / 4;
    int out_w = surface_width(surface), out_h = surface_height(surface);
    int x, y, px, py;

    for (y = 0; y < out_h; y++) {
        uint32_t *line = dst + y * stride;

        for (x = 0; x < out_w; x++) {
            switch (s->console_rotation) {
            case 90:
                px = width - 1 - y;
                py = x;
                break;
            case 180:
                px = width - 1 - x;
                py = height - 1 - y;
                break;
            default:                                /* 270 */
                px = y;
                py = height - 1 - x;
                break;
            }
            line[x] = src[py * width + px];
        }
    }
}

static bool sprd_dpu_update_display(void *opaque)
{
    SPRDDPUState *s = SPRD_DPU(opaque);
    uint32_t size = REG(s, SPRD_DPU_PANEL_SIZE);
    int width = size & 0xffff, height = size >> 16;
    bool turned = s->console_rotation == 90 || s->console_rotation == 270;
    int out_w = turned ? height : width, out_h = turned ? width : height;
    DisplaySurface *surface;
    uint32_t *fb;
    int stride, row, col, i;

    if (!width || !height) {
        return true;
    }
    surface = qemu_console_surface(s->con);
    if (!surface || surface_width(surface) != out_w ||
        surface_height(surface) != out_h) {
        qemu_console_resize(s->con, out_w, out_h);
        surface = qemu_console_surface(s->con);
        s->force_redraw = true;
    }
    if (surface_bits_per_pixel(surface) != 32) {
        sprd_dpu_warn(s, WARN_DEPTH, "console surface is not 32 bpp; no scan-out");
        return true;
    }
    if (s->lazy_redraw && !s->force_redraw && s->updates == s->drawn_updates &&
        s->lazy_skips < SPRD_DPU_LAZY_MAX_SKIPS) {
        s->lazy_skips++;
        return true;
    }
    s->force_redraw = false;
    s->lazy_skips = 0;
    s->drawn_updates = s->updates;
    if (s->console_rotation) {
        size_t pixels = (size_t)width * height;

        if (s->panel_fb_pixels != pixels) {
            g_free(s->panel_fb);
            s->panel_fb = g_new(uint32_t, pixels);
            s->panel_fb_pixels = pixels;
        }
        fb = s->panel_fb;
        stride = width;
    } else {
        fb = surface_data(surface);
        stride = surface_stride(surface) / 4;
    }
    for (row = 0; row < height; row++) {
        for (col = 0; col < width; col++) {
            fb[row * stride + col] = 0xff000000u |
                                     (REG(s, SPRD_DPU_BG_COLOR) & 0xffffff);
        }
    }
    if (s->running || s->frames) {
        for (i = 0; i < SPRD_DPU_LAYERS; i++) {
            if (LAYER(s, i, SPRD_LAYER_CTRL) & 1) {
                sprd_dpu_draw_layer(s, i, fb, stride, width, height);
            }
        }
    }
    if (s->console_rotation) {
        sprd_dpu_rotate(s, fb, width, height, surface);
    }
    qemu_console_update(s->con, 0, 0, out_w, out_h);
    return true;
}

static void sprd_dpu_invalidate_display(void *opaque)
{
    SPRD_DPU(opaque)->force_redraw = true;
}

static const GraphicHwOps sprd_dpu_gfx_ops = {
    .invalidate = sprd_dpu_invalidate_display,
    .gfx_update = sprd_dpu_update_display,
};

/* ---------------------------------------------------------------- QOM */

static void sprd_dpu_reset(DeviceState *dev)
{
    SPRDDPUState *s = SPRD_DPU(dev);

    timer_del(s->frame_timer);
    memset(s->regs, 0, sizeof(s->regs));
    s->running = false;
    s->frames = 0;
    s->updates = 0;
    if (s->boot_running) {
        REG(s, SPRD_DPU_CTRL) = SPRD_DPU_CTRL_RUN;
        s->running = true;
        sprd_dpu_arm(s);
    }
    sprd_dpu_update_irq(s);
}

static void sprd_dpu_realize(DeviceState *dev, Error **errp)
{
    SPRDDPUState *s = SPRD_DPU(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    if (!s->dma_mr) {
        error_setg(errp, TYPE_SPRD_DPU ": the 'memory' link must be set");
        return;
    }
    if (s->console_rotation % 90 || s->console_rotation > 270) {
        error_setg(errp, TYPE_SPRD_DPU ": console-rotation must be 0, 90, 180 or 270");
        return;
    }
    address_space_init(&s->dma_as, s->dma_mr, TYPE_SPRD_DPU "-dma");
    memory_region_init_io(&s->iomem, OBJECT(dev), &sprd_dpu_ops, s,
                          TYPE_SPRD_DPU, SPRD_DPU_MMIO_SIZE);
    sysbus_init_mmio(sbd, &s->iomem);
    sysbus_init_irq(sbd, &s->irq);
    sysbus_init_irq(sbd, &s->gsp_irq);
    s->frame_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sprd_dpu_frame, s);
    s->reported = bitmap_new(SPRD_DPU_MMIO_SIZE / 4);
    s->con = qemu_graphic_console_create(dev, 0, &sprd_dpu_gfx_ops, s);
}

static void sprd_dpu_unrealize(DeviceState *dev)
{
    SPRDDPUState *s = SPRD_DPU(dev);

    timer_free(s->frame_timer);
    g_free(s->reported);
    g_free(s->panel_fb);
}

static int sprd_dpu_post_load(void *opaque, int version_id)
{
    SPRD_DPU(opaque)->force_redraw = true;
    return 0;
}

static const VMStateDescription vmstate_sprd_dpu = {
    .name = TYPE_SPRD_DPU,
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = sprd_dpu_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, SPRDDPUState, SPRD_DPU_MMIO_SIZE / 4),
        VMSTATE_BOOL(running, SPRDDPUState),
        VMSTATE_UINT64(frames, SPRDDPUState),
        VMSTATE_UINT64(updates, SPRDDPUState),
        VMSTATE_TIMER_PTR(frame_timer, SPRDDPUState),
        VMSTATE_END_OF_LIST()
    }
};

static const Property sprd_dpu_properties[] = {
    DEFINE_PROP_UINT32("dpi-clock-hz", SPRDDPUState, dpi_clock_hz, 0),
    DEFINE_PROP_UINT32("refresh-hz", SPRDDPUState, refresh_hz, 0),
    DEFINE_PROP_BOOL("boot-running", SPRDDPUState, boot_running, false),
    DEFINE_PROP_UINT32("console-rotation", SPRDDPUState, console_rotation, 0),
    DEFINE_PROP_BOOL("lazy-redraw", SPRDDPUState, lazy_redraw, false),
    DEFINE_PROP_LINK("memory", SPRDDPUState, dma_mr, TYPE_MEMORY_REGION,
                     MemoryRegion *),
};

static void sprd_dpu_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_dpu_realize;
    dc->unrealize = sprd_dpu_unrealize;
    dc->vmsd = &vmstate_sprd_dpu;
    device_class_set_legacy_reset(dc, sprd_dpu_reset);
    device_class_set_props(dc, sprd_dpu_properties);
    set_bit(DEVICE_CATEGORY_DISPLAY, dc->categories);
}

static const TypeInfo sprd_dpu_info = {
    .name = TYPE_SPRD_DPU,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDDPUState),
    .class_init = sprd_dpu_class_init,
};

static void sprd_dpu_register_types(void)
{
    type_register_static(&sprd_dpu_info);
}

type_init(sprd_dpu_register_types)
