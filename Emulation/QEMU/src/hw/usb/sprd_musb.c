/*
 * UNISOC SharkL5 MUSB host subset for the K706 recovery bench.
 * Contract: the recovery DT, musb_regs.h, musb_sprd.c and sprd_musbhsdma.h
 * (drivers/usb/musb). USB packets go to the QEMU USB core, not a simulated
 * list of device descriptors or a board-level disk shortcut.
 *
 * One high-speed port, EP0 PIO and serialized bulk-only transport with the
 * SPRD V3 linked-list DMA. No hubs, gadget, isochronous or offload engine.
 * The role is software-forced by the guest, not selected by connecting a
 * drive. PHY power, clock gating and exact bus delays are not modelled.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "hw/usb/usb.h"
#include "migration/vmstate.h"
#include "qemu/bitops.h"
#include "qemu/bswap.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/rcu.h"
#include "qemu/timer.h"
#include "system/address-spaces.h"

#define TYPE_SPRD_MUSB "sprd-musb"
OBJECT_DECLARE_SIMPLE_TYPE(SprdMusb, SPRD_MUSB)

enum {
    FADDR = 0x00, POWER = 0x01, INTRTX = 0x02, INTRRX = 0x04,
    INTRTXE = 0x06, INTRRXE = 0x08, INTRUSB = 0x0a, INTRUSBE = 0x0b,
    FRAME = 0x0c, EPINDEX = 0x0e, INDEXED = 0x10, FIFO = 0x20,
    DEVCTL = 0x60, FIFO_CFG = 0x62, HWVERS = 0x6c, EPINFO = 0x78,
    RAMINFO = 0x79, TARGET = 0x80, FLAT = 0x100, OTG_EXT = 0x34b,
    DMA_PAUSE = 0x1000, DMA_RAW = 0x1008, DMA_MASK = 0x100c,
    CH_BASE = 0x1c00, DMA_HOLD = BIT(0), DMA_QUIET = BIT(16),
    CH_STRIDE = 0x20, CH_COUNT = 30, BANK_SIZE = 0x2000,
};

enum {
    TXMAXP = 0, TXCSR = 2, RXMAXP = 4, RXCSR = 6, RXCOUNT = 8,
    TXTYPE = 10, RXTYPE = 12, CONFIGDATA = 15,
    POWER_RESET = 8, POWER_HSMODE = 16, POWER_HSENAB = 32,
    CONNECT = 0x10, DISCONNECT = 0x20, SESSION = 1, FORCE_HOST = 1,
    HOST_MODE = 4, VBUS_VALID = 0x18, FSDEV = 0x40, BDEVICE = 0x80,
    EP0_RX = 1, EP0_TX = 2, EP0_STALL = 4, EP0_SETUP = 8, EP0_ERR = 16,
    EP0_REQ = 32, EP0_STATUS = 64, EP0_FLUSH = 0x100, EP0_BYTES = 64,
    BULK_BYTES = 512, HS_PACKETS = 13, HS_UFRAMES = 8,
    HS_FRAME_BYTES = BULK_BYTES * HS_PACKETS * HS_UFRAMES,
};

enum {
    CH_PAUSE = 0, CH_CFG = 4, CH_INT = 8, CH_LEN = 16, CH_LIST = 20,
    CH_HIGH = 24, CH_EN = 1, CH_CLEAR = 0x8000, LL_END = 4, RX_LAST = 16,
    CLR_DONE = 32, NODE_BYTES = 16, MAX_NODES = 64,
};

#define EP(n) (FLAT + (n) * 16)
#define CH(n) (CH_BASE + ((n) - 1) * CH_STRIDE)

typedef struct SprdSegment {
    uint64_t addr;
    unsigned len;
} SprdSegment;

struct SprdMusb {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    USBBus bus;
    USBPort port;
    USBPacket packet;
    QEMUTimer *connect_timer;
    QEMUTimer *packet_timer;
    bool diagnostics;
    bool hs_burst; /* opt-in bulk IN aggregation for large recovery media */
    unsigned records;
    uint64_t sequence;
    int64_t queued_us;
    unsigned timed_events;

    uint8_t reg[BANK_SIZE];
    uint8_t fifo_cfg[16][6];
    uint8_t fifo[EP0_BYTES];
    unsigned head, used;
    bool connected, reset_done;
    bool busy;
    unsigned channel; /* 0 means EP0, not a DMA channel */
    unsigned target, endpoint, pid, length, retries;
    uint8_t data[HS_FRAME_BYTES];
    SprdSegment list[MAX_NODES];
    unsigned nseg, total, done, maxp;
};

/* Bounded, opt-in diagnostics. No FIFO payload, disk data or DMA addresses. */
#define NOTE(s, fmt, ...) do {                                            \
    if ((s)->diagnostics && (s)->records < ((s)->hs_burst ? 1048576 : 4096)) {                        \
        (s)->records++;                                                   \
        qemu_log("sprd-musb: " fmt "\n", ## __VA_ARGS__);                \
    }                                                                     \
} while (0)

/* Virtual timestamps, never addresses or packet contents. A scheduled
 * microframe and the time at which the main loop actually serves it may
 * differ substantially on a loaded TCG host. Do not adjust the guest clock. */
static void timestamp(SprdMusb *s, const char *event)
{
    if (s->diagnostics && s->timed_events < 2048) {
        int64_t now = qemu_clock_get_us(QEMU_CLOCK_VIRTUAL);

        s->timed_events++;
        qemu_log("sprd-musb-time: %s us=%" PRId64 " ch=%u dt=%" PRId64 "\n",
                 event, now, s->channel, now - s->queued_us);
    }
}

static void update_irq(SprdMusb *s)
{
    uint8_t *r = s->reg;

    qemu_set_irq(s->irq, (r[INTRUSB] & r[INTRUSBE]) ||
                 (lduw_le_p(r + INTRTX) & lduw_le_p(r + INTRTXE)) ||
                 (lduw_le_p(r + INTRRX) & lduw_le_p(r + INTRRXE)) ||
                 ldl_le_p(r + DMA_MASK));
}

static void endpoint_irq(SprdMusb *s, unsigned ep, bool rx)
{
    uint8_t *pending = s->reg + (rx ? INTRRX : INTRTX);

    stw_le_p(pending, lduw_le_p(pending) | BIT(ep));
    update_irq(s);
}

/* Per-channel low byte: enables; second byte: raw; third: masked;
 * high byte: write one to clear. The top-level mask is a channel bitmap. */
static void channel_irq(SprdMusb *s, unsigned ch, unsigned raw, unsigned en)
{
    uint8_t *r = s->reg;
    uint32_t bit = BIT(ch - 1);
    uint32_t rc = ldl_le_p(r + DMA_RAW) & ~bit;
    uint32_t mc = ldl_le_p(r + DMA_MASK) & ~bit;

    stl_le_p(r + CH(ch) + CH_INT, en | (raw << 8) | ((raw & en) << 16));
    stl_le_p(r + DMA_RAW, rc | (raw ? bit : 0));
    stl_le_p(r + DMA_MASK, mc | ((raw & en) ? bit : 0));
    update_irq(s);
}

static void cancel_transfer(SprdMusb *s)
{
    timer_del(s->packet_timer);
    if (usb_packet_is_inflight(&s->packet)) {
        usb_cancel_packet(&s->packet);
    }
    if (s->busy && s->channel) {
        s->reg[CH(s->channel) + CH_CFG] &= ~CH_EN;
    }
    s->busy = false;
}

static bool host_session(SprdMusb *s)
{
    return (s->reg[DEVCTL] & SESSION) && (s->reg[OTG_EXT] & FORCE_HOST);
}

static void connect_ready(void *opaque)
{
    SprdMusb *s = opaque;

    if (host_session(s) && s->port.dev && s->port.dev->attached && !s->connected) {
        s->connected = true;
        s->reg[INTRUSB] |= CONNECT;
        timestamp(s, "connect");
        NOTE(s, "connect mask=%02x", s->reg[INTRUSBE]);
        update_irq(s);
    }
}

static void drop_link(SprdMusb *s)
{
    timer_del(s->connect_timer);
    cancel_transfer(s);
    s->reg[DMA_PAUSE] = 0;
    s->reset_done = false;
    s->reg[POWER] &= ~POWER_HSMODE;
    s->head = s->used = 0;
    if (s->connected) {
        s->connected = false;
        s->reg[INTRUSB] |= DISCONNECT;
        NOTE(s, "disconnect");
        update_irq(s);
    }
}

static void check_link(SprdMusb *s)
{
    if (!host_session(s)) {
        drop_link(s);
    } else if (!s->connected && s->port.dev && s->port.dev->attached &&
               !timer_pending(s->connect_timer)) {
        /* Allow line settling; the Linux hub performs its own debounce. */
        timer_mod(s->connect_timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + 10);
    }
}

static void port_power(SprdMusb *s, uint8_t value)
{
    uint8_t prev = s->reg[POWER];

    value = (value & ~POWER_HSMODE) | (prev & POWER_HSMODE);
    if (value & POWER_RESET) {
        cancel_transfer(s);
        s->reset_done = false;
        value &= ~POWER_HSMODE;
        s->head = s->used = 0;
    } else if ((prev & POWER_RESET) && s->connected) {
        usb_device_reset(s->port.dev);
        if ((value & POWER_HSENAB) && s->port.dev->speed == USB_SPEED_HIGH) {
            s->reset_done = true;
            value |= POWER_HSMODE;
        }
        timestamp(s, "reset");
        NOTE(s, "port reset high-speed=%d", s->reset_done);
    }
    s->reg[POWER] = value;
}

/* Never access MMIO, a gap, the K706 secure carve-out or on-chip RAM.
 * The memory-only attribute also applies to the actual, later transaction. */
static bool ordinary_ram(uint64_t addr, unsigned len)
{
    MemoryRegion *mr;
    hwaddr offset, span = len;
    RCU_READ_LOCK_GUARD();

    if (!len || addr < 0x80000000ULL || addr > (1ULL << 36) - len ||
        (addr < 0x98000000ULL && addr + len > 0x94000000ULL)) {
        return false;
    }
    /* K706 nests system memory under a secure container. Looking up the
     * outermost container is not equivalent to translating a bus address
     * on the non-secure interconnect and could select the wrong view. */
    mr = address_space_translate(&address_space_memory, addr, &offset, &span,
                                 true, (MemTxAttrs) { .memory = true });
    return mr && memory_region_is_ram(mr) && !memory_region_is_rom(mr) &&
           span == len && offset == addr - 0x80000000ULL;
}

static bool dma_bytes(uint64_t addr, void *buf, unsigned len, bool write)
{
    return ordinary_ram(addr, len) &&
           address_space_rw(&address_space_memory, addr,
                            (MemTxAttrs) { .memory = true }, buf, len,
                            write) == MEMTX_OK;
}

static bool fetch_list(SprdMusb *s, uint8_t *ch)
{
    /* ldl_le_p returns int. Zero-extend the low word before adding the
     * upper nibble: K706 DRAM starts exactly at bit 31, not at zero. */
    uint64_t ptr = (uint32_t)ldl_le_p(ch + CH_LIST) |
                   ((uint64_t)(ch[CH_HIGH] >> 4) << 32);
    uint8_t node[NODE_BYTES];

    s->done = s->total = s->nseg = 0;
    if (ptr & 3) {
        return false;
    }
    while (s->nseg < MAX_NODES) {
        SprdSegment *b = &s->list[s->nseg++];
        uint32_t flags;

        if (!dma_bytes(ptr, node, sizeof(node), false)) {
            NOTE(s, "list read refused node=%u ram=%d", s->nseg,
                 ordinary_ram(ptr, sizeof(node)));
            return false;
        }
        flags = ldl_le_p(node + 8);
        b->addr = (uint32_t)ldl_le_p(node) |
                  ((uint64_t)extract32(flags, 8, 4) << 32);
        b->len = lduw_le_p(node + 6);
        if (!ordinary_ram(b->addr, b->len)) {
            NOTE(s, "buffer refused node=%u size=%u", s->nseg, b->len);
            return false;
        }
        s->total += b->len;
        if (flags & 1) {
            if (!(flags & 4)) {
                NOTE(s, "unsupported list without completion interrupt");
                return false;
            }
            return true;
        }
        ptr += NODE_BYTES;
    }
    return false;
}

/* Descriptors may cross USB packet boundaries. */
static bool move_packet(SprdMusb *s, unsigned length, bool to_guest)
{
    unsigned skip = s->done, copied = 0;

    for (unsigned i = 0; i < s->nseg && copied < length; i++) {
        SprdSegment *b = &s->list[i];
        unsigned bytes;

        if (skip >= b->len) {
            skip -= b->len;
            continue;
        }
        bytes = MIN(length - copied, b->len - skip);
        if (!dma_bytes(b->addr + skip, s->data + copied, bytes, to_guest)) {
            return false;
        }
        copied += bytes;
        skip = 0;
    }
    return copied == length;
}

/* One BOT transaction at a time. Advance on a virtual bus tick, never from
 * inside the callback which still owns the previous packet's queue. */
static void schedule_packet(SprdMusb *s)
{
    if (s->channel && (s->reg[DMA_PAUSE] & DMA_HOLD)) {
        return; /* Resume here at the next packet boundary upon release. */
    }
    s->queued_us = qemu_clock_get_us(QEMU_CLOCK_VIRTUAL);
    timer_mod(s->packet_timer, s->queued_us + 125);
}

/* SPRD fixup_ep0fifo (musb_core.c): pause DMA while the CPU moves FIFO
 * bytes. Bit 16 is a hardware acknowledgement, NOT a writable latch. An
 * accepted async USB transaction finishes first; queued work is parked
 * before touching a descriptor or issuing another packet. EP0 is PIO.
 * Serial BOT subset: no claim about concurrent independent DMA channels. */
static bool bulk_inflight(SprdMusb *s)
{
    return s->busy && s->channel && usb_packet_is_inflight(&s->packet);
}

static void dma_pause_write(SprdMusb *s, uint32_t value)
{
    uint8_t request = value & DMA_HOLD;

    if (request == s->reg[DMA_PAUSE]) {
        return;
    }
    s->reg[DMA_PAUSE] = request;
    timestamp(s, request ? "pause-request" : "pause-release");
    if (s->busy && s->channel && !bulk_inflight(s)) {
        if (request) {
            timer_del(s->packet_timer);
        } else {
            schedule_packet(s);
        }
    }
}

static void endpoint_error(SprdMusb *s, unsigned channel, int status)
{
    bool rx = channel > 15;
    unsigned ep = rx ? channel - 15 : channel;
    bool stall = status == USB_RET_STALL;
    uint8_t *csr = s->reg + EP(ep) + (rx ? RXCSR : TXCSR);

    NOTE(s, "error channel=%u status=%d", channel, status);
    if (!channel) {
        stw_le_p(csr, stall ? EP0_STALL : EP0_ERR);
        s->used = s->head = 0;
    } else {
        s->reg[CH(channel) + CH_CFG] &= ~CH_EN;
        *csr &= ~(rx ? 0x20 : 1);
        *csr |= stall ? (rx ? 0x40 : 0x20) : 4;
    }
    endpoint_irq(s, ep, rx);
}

static void packet_done(SprdMusb *s, int status, unsigned len)
{
    unsigned ch = s->channel;
    bool in = s->pid == USB_TOKEN_IN;
    uint8_t *reg = s->reg;

    timestamp(s, "complete");
    if (status == USB_RET_NAK && ++s->retries < 128) {
        schedule_packet(s);
        return;
    }
    s->busy = false;
    if (status != USB_RET_SUCCESS || len > s->length || (!in && len != s->length)) {
        endpoint_error(s, ch, status);
        return;
    }
    if (!ch) {
        s->head = 0;
        s->used = in ? len : 0;
        memcpy(s->fifo, s->data, s->used);
        stw_le_p(reg + EP(0) + RXCOUNT, s->used);
        stw_le_p(reg + EP(0) + TXCSR, in ? EP0_RX : 0);
        NOTE(s, "ep0 pid=%02x len=%u", s->pid, len);
        endpoint_irq(s, 0, false);
        return;
    }

    if (in && !move_packet(s, len, true)) {
        endpoint_error(s, ch, USB_RET_IOERROR);
        return;
    }
    s->done += len;
    if (s->done < s->total && len == s->length) {
        s->busy = true;
        s->retries = 0;
        schedule_packet(s);
        return;
    }

    /* The SPRD host path accounts bytes via CH_LEN[31:16] and expects
     * exactly one list interrupt, not a second TX/RX IRQ for the packet. */
    uint8_t *c = reg + CH(ch);
    unsigned ep = in ? ch - 15 : ch;
    unsigned left = s->total - s->done;
    unsigned bits = LL_END | ((in && left) ? RX_LAST : 0);

    c[CH_CFG] &= ~CH_EN;
    stw_le_p(c + CH_LEN + 2, MIN(left, UINT16_MAX));
    if (in) {
        reg[EP(ep) + RXCSR] &= ~0x21; /* request and packet ready */
    } else {
        reg[EP(ep) + TXCSR] &= ~3;
    }
    NOTE(s, "bulk %s ep=%u bytes=%u left=%u", in ? "in" : "out",
         s->endpoint, s->done, left);
    channel_irq(s, ch, c[CH_INT + 1] | bits, c[CH_INT]);
}

static void issue_packet(void *opaque)
{
    SprdMusb *s = opaque;
    USBPacket *p = &s->packet;
    USBDevice *dev;
    USBEndpoint *ep;

    if (!s->busy) {
        return;
    }
    dev = s->connected && s->reset_done ? usb_find_device(&s->port, s->target) : NULL;
    if (!dev || dev->state != USB_STATE_DEFAULT) {
        packet_done(s, USB_RET_NODEV, 0);
        return;
    }
    ep = usb_ep_get(dev, s->pid, s->endpoint);
    if (!ep || (s->channel && ep->type != USB_ENDPOINT_XFER_BULK)) {
        packet_done(s, USB_RET_STALL, 0);
        return;
    }
    if (s->channel) {
        /* Fetch once on the first bus tick, never while PAUSE is granted. */
        if (!s->nseg && !fetch_list(s, s->reg + CH(s->channel))) {
            packet_done(s, USB_RET_IOERROR, 0);
            return;
        }
        s->length = MIN(s->maxp, s->total - s->done);
        /* Bulk-only mass storage: optionally aggregate contiguous IN data
         * within this list, never across endpoints, requests or the CSW.
         * Account up to 13 high-speed 512-byte transactions per 125 us
         * microframe and at most one frame per dispatch. The timer still
         * runs on guest virtual time. Before dispatch the pause/abort path
         * can park or discard the pending work without copying data. */
        if (s->hs_burst && s->pid == USB_TOKEN_IN && s->maxp == BULK_BYTES) {
            unsigned ticks;
            int64_t deadline;

            s->length = MIN(HS_FRAME_BYTES, s->total - s->done);
            ticks = DIV_ROUND_UP(s->length, BULK_BYTES * HS_PACKETS);
            deadline = s->queued_us + ticks * 125;
            if (qemu_clock_get_us(QEMU_CLOCK_VIRTUAL) < deadline) {
                timer_mod(s->packet_timer, deadline);
                return;
            }
        }
        if (s->pid == USB_TOKEN_OUT && !move_packet(s, s->length, false)) {
            packet_done(s, USB_RET_IOERROR, 0);
            return;
        }
    }
    timestamp(s, "dispatch");
    usb_packet_setup(p, s->pid, ep, 0, ++s->sequence, false, true);
    usb_packet_addbuf(p, s->data, s->length);
    usb_handle_packet(dev, p);
    if (p->status != USB_RET_ASYNC) {
        packet_done(s, p->status, p->actual_length);
    }
}

static void ep0_command(SprdMusb *s, uint16_t csr)
{
    uint8_t *reg = s->reg;
    bool in = csr & EP0_REQ;

    if (csr & EP0_FLUSH) {
        if (s->busy && !s->channel) {
            cancel_transfer(s);
        }
        s->head = s->used = 0;
        stw_le_p(reg + EP(0) + TXCSR, 0);
        return;
    }
    if (!(csr & (EP0_REQ | EP0_TX))) {
        if (!(csr & EP0_RX)) {
            s->head = s->used = 0;
        }
        return;
    }
    if (s->busy || !s->reset_done ||
        ((csr & EP0_SETUP) && (in || s->used != 8))) {
        endpoint_error(s, 0, USB_RET_IOERROR);
        return;
    }
    s->channel = s->endpoint = 0;
    s->target = reg[TARGET] & 0x7f; /* multipoint TXFUNCADDR, also for EP0 IN */
    s->pid = in ? USB_TOKEN_IN : (csr & EP0_SETUP) ? USB_TOKEN_SETUP : USB_TOKEN_OUT;
    s->length = (csr & EP0_STATUS) ? 0 : in ? EP0_BYTES : s->used;
    if (!in && s->length) {
        memcpy(s->data, s->fifo + s->head, s->length);
    }
    s->used = s->head = s->retries = 0;
    s->busy = true;
    schedule_packet(s);
}

static void start_dma(SprdMusb *s, unsigned ch)
{
    bool in = ch > 15;
    unsigned ep = in ? ch - 15 : ch;
    uint8_t *r = s->reg + EP(ep);
    unsigned type = r[in ? RXTYPE : TXTYPE];
    unsigned maxp = lduw_le_p(r + (in ? RXMAXP : TXMAXP)) & 0x7ff;
    uint8_t *c = s->reg + CH(ch);

    if (s->busy || !s->reset_done || (ldl_le_p(c + CH_PAUSE) & CH_CLEAR) ||
        (type & 0x30) != 0x20 || !(type & 15) || !maxp || maxp > BULK_BYTES) {
        NOTE(s, "invalid DMA channel=%u type=%02x maxp=%u busy=%d",
             ch, type, maxp, s->busy);
        endpoint_error(s, ch, USB_RET_IOERROR);
        return;
    }
    s->nseg = 0;
    s->channel = ch;
    s->pid = in ? USB_TOKEN_IN : USB_TOKEN_OUT;
    s->target = s->reg[TARGET + ep * 8 + (in ? 4 : 0)] & 0x7f;
    s->endpoint = type & 15;
    s->maxp = maxp;
    s->retries = 0;
    s->busy = true;
    schedule_packet(s);
}

static void channel_write(SprdMusb *s, unsigned addr, uint32_t value)
{
    unsigned ch = (addr - CH_BASE) / CH_STRIDE + 1;
    unsigned off = addr - CH(ch);
    uint8_t *r = s->reg + CH(ch);
    unsigned raw = r[CH_INT + 1];
    unsigned en = r[CH_INT];

    switch (off) {
    case CH_INT:
        if (raw & (value >> 24) & LL_END) {
            timestamp(s, "dma-irq");
        }
        channel_irq(s, ch, raw & ~(value >> 24), value & 0x3f);
        break;
    case CH_PAUSE:
        if (value & CH_CLEAR) {
            if (s->busy && s->channel == ch) {
                cancel_transfer(s);
            }
            r[CH_CFG] &= ~CH_EN;
            stl_le_p(r + off, CH_CLEAR | BIT(31));
            channel_irq(s, ch, CLR_DONE, en);
        } else {
            stl_le_p(r + off, value & ~BIT(31));
            channel_irq(s, ch, raw & ~CLR_DONE, en);
        }
        break;
    case CH_CFG:
        if (!(value & CH_EN) && s->busy && s->channel == ch) {
            cancel_transfer(s);
        }
        stl_le_p(r + off, value);
        if (value & CH_EN) {
            start_dma(s, ch);
        }
        break;
    default:
        stl_le_p(r + off, value);
    }
}

static unsigned flat_offset(SprdMusb *s, unsigned addr)
{
    if (addr >= INDEXED && addr < FIFO) {
        return EP(s->reg[EPINDEX] & 15) + (addr - INDEXED);
    }
    return addr;
}

static uint64_t musb_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdMusb *s = opaque;
    uint8_t *r = s->reg;
    unsigned a = flat_offset(s, addr);
    uint32_t value;

    if (a >= FIFO && a < DEVCTL) {
        if (a != FIFO || size > s->used) {
            NOTE(s, "empty FIFO read size=%u count=%u", size, s->used);
            return 0;
        }
        value = ldn_le_p(s->fifo + s->head, size);
        s->head += size;
        s->used -= size;
        return value;
    }
    if (a >= FIFO_CFG && a + size <= FIFO_CFG + 6) {
        return ldn_le_p(s->fifo_cfg[r[EPINDEX] & 15] + a - FIFO_CFG, size);
    }
    if (a == DEVCTL) {
        return host_session(s) ? SESSION | HOST_MODE | VBUS_VALID |
               (s->connected ? FSDEV : 0) : BDEVICE | (r[DEVCTL] & SESSION);
    }
    if (a == FRAME) {
        return s->connected ? qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) & 0x7ff : 0;
    }
    if (a >= DMA_PAUSE && a + size <= DMA_PAUSE + 4) {
        value = r[DMA_PAUSE];
        if ((value & DMA_HOLD) && !bulk_inflight(s)) {
            value |= DMA_QUIET;
            if (a <= DMA_PAUSE + 2 && a + size > DMA_PAUSE + 2) {
                timestamp(s, "pause-ack");
            }
        }
        return extract32(value, (a - DMA_PAUSE) * 8, size * 8);
    }
    value = ldn_le_p(r + a, size);
    if (a == INTRTX || a == INTRRX || a == INTRUSB) {
        /* The original interrupt handler samples these registers once. */
        memset(r + a, 0, MIN(size, a == INTRUSB ? 1u : 2u));
        update_irq(s);
        if (value && (a == INTRTX || a == INTRRX)) {
            timestamp(s, "end-irq");
        }
        if (value && a == INTRUSB) {
            NOTE(s, "bus IRQ=%02x", value);
        }
    }
    return value;
}

static void musb_write(void *opaque, hwaddr addr, uint64_t data, unsigned size)
{
    SprdMusb *s = opaque;
    uint8_t *r = s->reg;
    unsigned a = flat_offset(s, addr);
    uint32_t value = data;

    if (a >= FIFO && a < DEVCTL) {
        if (a == FIFO && s->head + s->used + size <= EP0_BYTES) {
            stn_le_p(s->fifo + s->head + s->used, size, value);
            s->used += size;
        } else {
            NOTE(s, "unsupported FIFO write offset=%x size=%u", a, size);
        }
        return;
    }
    if (a >= FIFO_CFG && a + size <= FIFO_CFG + 6) {
        stn_le_p(s->fifo_cfg[r[EPINDEX] & 15] + a - FIFO_CFG, size, value);
        return;
    }
    if (a >= DMA_PAUSE && a < DMA_PAUSE + 4) {
        if (a == DMA_PAUSE) {
            dma_pause_write(s, value);
        }
        return;
    }
    if (a >= CH_BASE && a < CH_BASE + CH_COUNT * CH_STRIDE) {
        if (size == 4) {
            channel_write(s, a, value);
        }
        return;
    }
    if (a == DEVCTL || a == POWER || a == OTG_EXT || a == INTRUSBE) {
        NOTE(s, "write offset=%03x value=%02x", a, value & 0xff);
    }
    switch (a) {
    case POWER:
        port_power(s, value);
        return;
    case DEVCTL:
    case OTG_EXT:
        r[a] = (a == DEVCTL) ? (value & SESSION) : (value & ~0x30);
        check_link(s);
        return;
    case INTRTX:
    case INTRRX:
    case INTRUSB:
    case FRAME:
    case DMA_RAW:
    case DMA_MASK:
    case EP(0) + CONFIGDATA:
    case HWVERS:
    case EPINFO:
    case RAMINFO:
        return;
    case EPINDEX:
        r[a] = value & 15;
        return;
    }
    if (a >= EP(1) && a < EP(16) && size == 2 && host_session(s)) {
        /* Do not latch write-zero-to-clear error bits as new errors. */
        switch (a & 15) {
        case TXCSR:
            value &= ~(0x48 | (0xa6 & ~lduw_le_p(r + a)));
            break;
        case RXCSR:
            value &= ~(0x90 | (0x4e & ~lduw_le_p(r + a)));
            break;
        }
    }
    stn_le_p(r + a, size, value);
    if (a == EP(0) + TXCSR && host_session(s)) {
        ep0_command(s, lduw_le_p(r + a));
    }
    if (a == INTRTXE || a == INTRRXE || a == INTRUSBE) {
        update_irq(s);
    }
}

static const MemoryRegionOps musb_ops = {
    .read = musb_read,
    .write = musb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static void port_attach(USBPort *port)
{
    check_link(port->opaque);
}

static void port_detach(USBPort *port)
{
    drop_link(port->opaque);
}

static void port_complete(USBPort *port, USBPacket *p)
{
    SprdMusb *s = port->opaque;

    if (p->status == USB_RET_REMOVE_FROM_QUEUE) {
        usb_cancel_packet(p);
    }
    if (s->busy && p == &s->packet) {
        packet_done(s, p->status, p->actual_length);
    }
}

static USBPortOps port_ops = {
    .attach = port_attach,
    .detach = port_detach,
    .complete = port_complete,
};

static USBBusOps bus_ops;

static void musb_reset(DeviceState *dev)
{
    SprdMusb *s = SPRD_MUSB(dev);

    drop_link(s);
    memset(s->reg, 0, sizeof(s->reg));
    memset(s->fifo_cfg, 0, sizeof(s->fifo_cfg));
    /* Assumed MUSB 1.9, dynamic FIFO + soft connect; 16 endpoints,
     * RAMBits = 13 in the public SPRD glue, not a silicon ID capture. */
    stw_le_p(s->reg + HWVERS, 0x1900);
    s->reg[EP(0) + CONFIGDATA] = 6;
    s->reg[EPINFO] = 0xff;
    s->reg[RAMINFO] = 13;
    update_irq(s);
}

static void musb_init(Object *obj)
{
    SprdMusb *s = SPRD_MUSB(obj);

    memory_region_init_io(&s->iomem, obj, &musb_ops, s, TYPE_SPRD_MUSB, BANK_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    s->connect_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, connect_ready, s);
    s->packet_timer = timer_new_us(QEMU_CLOCK_VIRTUAL, issue_packet, s);
    usb_packet_init(&s->packet);
}

static void musb_realize(DeviceState *dev, Error **errp)
{
    SprdMusb *s = SPRD_MUSB(dev);

    usb_bus_new(&s->bus, sizeof(s->bus), &bus_ops, dev);
    usb_register_port(&s->bus, &s->port, s, 0, &port_ops, USB_SPEED_MASK_HIGH);
}

static void musb_unrealize(DeviceState *dev)
{
    SprdMusb *s = SPRD_MUSB(dev);

    drop_link(s);
    usb_unregister_port(&s->bus, &s->port);
    usb_bus_release(&s->bus);
}

static void musb_finalize(Object *obj)
{
    SprdMusb *s = SPRD_MUSB(obj);

    timer_free(s->connect_timer);
    timer_free(s->packet_timer);
    usb_packet_cleanup(&s->packet);
}

static const Property musb_properties[] = {
    DEFINE_PROP_BOOL("diagnostics", SprdMusb, diagnostics, false),
    DEFINE_PROP_BOOL("hs-burst", SprdMusb, hs_burst, false),
};

static const VMStateDescription musb_vmstate = {
    .name = TYPE_SPRD_MUSB,
    .unmigratable = 1,
};

static void musb_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->desc = "UNISOC high-speed MUSB recovery host";
    dc->realize = musb_realize;
    dc->unrealize = musb_unrealize;
    dc->vmsd = &musb_vmstate;
    dc->user_creatable = false;
    device_class_set_props(dc, musb_properties);
    device_class_set_legacy_reset(dc, musb_reset);
}

static const TypeInfo musb_info = {
    .name = TYPE_SPRD_MUSB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SprdMusb),
    .instance_init = musb_init,
    .instance_finalize = musb_finalize,
    .class_init = musb_class_init,
};

static void musb_register_types(void)
{
    type_register_static(&musb_info);
}

type_init(musb_register_types)
