/*
 * UNISOC (Spreadtrum) SPRD UART model for the K706 NEXT testbench.
 *
 * Register semantics follow the original UMS512 Linux 4.14.133 driver
 * drivers/tty/serial/sprd_serial.c (MotorolaMobilityLLC/kernel-sprd@28b19e34):
 *   0x00 TXD   0x04 RXD   0x08 LSR   0x0c STS1 (RX count [7:0], TX count [15:8])
 *   0x10 IEN   0x14 ICLR  0x18 LCR   0x1c CTL1 (RX timeout threshold [13:9])
 *   0x20 CTL2 (RX full threshold [6:0], TX empty threshold [14:8])
 *   0x24 CLKD0 0x28 CLKD1 (divisor = CLKD0[15:0] | CLKD1[4:0] << 16)
 *   0x2c IMSR (masked interrupt status)
 * Interrupt sources: RX FIFO >= threshold (bit 0), TX FIFO <= threshold (bit 1),
 * break (bit 7), receive timeout (bit 13).
 *
 * Fidelity: behavioural. Transmission drains immediately to the chardev, so the
 * TX FIFO count is always 0 and LSR bit 15 (TX_OVER, polled by the earlycon
 * sprd_putc before each character) is always set; reception uses a 128-byte
 * FIFO; the receive timeout fires after the programmed number of character
 * times at the programmed baud rate (virtual clock). Electrical and bit-level
 * timing are not modelled. Registers are 32 bits wide; byte and halfword
 * accesses are accepted and widened to the register (sprd_putc writes TXD with
 * a byte store). Accesses to offsets the driver does not use are logged as
 * unimplemented and read as zero. ICLR (write-1-to-clear) reads as zero and is logged
 * once: the original driver reads it for a read-modify-write (E-S3-UART-ICLR).
 *
 * Testbench input bridge ("input-bridge", default off; K706 NEXT demo, not a
 * feature of the SoC): the UART registers a QEMU input handler and queues one
 * 8-byte packet per event batch on its own receive side, for the guest daemon
 * Emulation/guest/k706_touchd.c:
 *   0 0xa5
 *   1 type: 1 = pointer, 2 = key
 *   2 pointer: bit 0 = touching (left button held), bit 7 = movement only;
 *     key: 1 = down, 0 = up
 *   3-4 pointer: x, key: Linux key code (big endian)
 *   5-6 pointer: y (big endian); key: 0
 *   7 (sum of bytes 1..6) & 0xff
 * x and y are absolute console coordinates, 0..0x7fff. A pointer packet is
 * sent when the left button changes and for every movement while it is held;
 * the right button is sent as the key KEY_BACK. Packets wait in a 1 KiB
 * buffer while the FIFO is full; when that fills, movement packets are dropped
 * first and counted, button and key packets are kept.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/char/sprd_uart.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "chardev/char-serial.h"
#include "migration/vmstate.h"
#include "qemu/guest-random.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "ui/input.h"

#define R_TXD   0x00
#define R_RXD   0x04
#define R_LSR   0x08
#define R_STS1  0x0c
#define R_IEN   0x10
#define R_ICLR  0x14
#define R_LCR   0x18
#define R_CTL1  0x1c
#define R_CTL2  0x20
#define R_CLKD0 0x24
#define R_CLKD1 0x28
#define R_IMSR  0x2c

#define INT_RX_FULL  (1u << 0)
#define INT_TX_EMPTY (1u << 1)
#define INT_BREAK    (1u << 7)
#define INT_TIMEOUT  (1u << 13)
#define LSR_OE       (1u << 4)
#define LSR_BI       (1u << 7)
#define LSR_TX_OVER  (1u << 15)     /* TX FIFO empty: transmission is over */

#define BRIDGE_SYNC     0xa5
#define BRIDGE_POINTER  1
#define BRIDGE_KEY      2
#define BRIDGE_KEY_BACK 158         /* Linux KEY_BACK */

static void sprd_uart_update(SPRDUARTState *s);
static void sprd_uart_arm_timeout(SPRDUARTState *s);

static void sprd_uart_entropy_arm(SPRDUARTState *s);

static unsigned sprd_uart_rx_threshold(SPRDUARTState *s)
{
    unsigned threshold = s->ctl2 & 0x7f;

    return threshold ? threshold : 1;
}

static uint32_t sprd_uart_raw(SPRDUARTState *s)
{
    uint32_t raw = s->latched & (INT_BREAK | INT_TIMEOUT);

    if (fifo8_num_used(&s->rx_fifo) >= sprd_uart_rx_threshold(s)) {
        raw |= INT_RX_FULL;
    }
    /* TX drains immediately: count 0 is always <= the empty threshold. */
    raw |= INT_TX_EMPTY;
    return raw;
}

static void sprd_uart_update(SPRDUARTState *s)
{
    qemu_set_irq(s->irq, (sprd_uart_raw(s) & s->ien) != 0);
}

static uint32_t sprd_uart_divisor(SPRDUARTState *s)
{
    return (s->clkd0 & 0xffff) | ((s->clkd1 & 0x1f) << 16);
}

static int64_t sprd_uart_char_ns(SPRDUARTState *s)
{
    uint32_t divisor = sprd_uart_divisor(s);
    uint64_t baud = divisor ? s->clock_hz / divisor : 115200;

    if (!baud) {
        baud = 115200;
    }
    return (int64_t)(10ULL * NANOSECONDS_PER_SECOND / baud);
}

static void sprd_uart_params(SPRDUARTState *s)
{
    QEMUSerialSetParams params;
    uint32_t divisor = sprd_uart_divisor(s);

    if (!divisor) {
        return;
    }
    params.speed = s->clock_hz / divisor;
    params.data_bits = 5 + ((s->lcr >> 2) & 3);
    params.stop_bits = ((s->lcr >> 4) & 3) == 3 ? 2 : 1;
    if (s->lcr & 0x2) {
        params.parity = (s->lcr & 0x1) ? 'O' : 'E';
    } else {
        params.parity = 'N';
    }
    qemu_chr_fe_ioctl(&s->chr, CHR_IOCTL_SERIAL_SET_PARAMS, &params);
}

static void sprd_uart_arm_timeout(SPRDUARTState *s)
{
    unsigned chars = (s->ctl1 >> 9) & 0x1f;

    timer_mod(s->rx_timeout, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
              (int64_t)(chars ? chars : 1) * sprd_uart_char_ns(s));
}

static void sprd_uart_timeout(void *opaque)
{
    SPRDUARTState *s = SPRD_UART(opaque);

    if (!fifo8_is_empty(&s->rx_fifo)) {
        s->latched |= INT_TIMEOUT;
        sprd_uart_update(s);
    }
}

/* ---------------------------------------------------------------- entropy source */

/*
 * Like a line that carries random bytes: one byte of the host's generator per character time while the
 * receive FIFO has room, within the budget of this reset. A full FIFO pauses the stream and a guest read
 * resumes it, so the driver's flush at startup and its interrupt handler see an ordinary serial line.
 */
static void sprd_uart_entropy_arm(SPRDUARTState *s)
{
    if (s->entropy_timer && s->entropy_left && !fifo8_is_full(&s->rx_fifo) &&
        !timer_pending(s->entropy_timer)) {
        timer_mod(s->entropy_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + sprd_uart_char_ns(s));
    }
}

static void sprd_uart_entropy_tick(void *opaque)
{
    SPRDUARTState *s = SPRD_UART(opaque);
    uint8_t byte;

    if (!s->entropy_left || fifo8_is_full(&s->rx_fifo)) {
        return;
    }
    qemu_guest_getrandom_nofail(&byte, 1);
    fifo8_push(&s->rx_fifo, byte);
    byte = 0;
    s->entropy_left--;
    s->entropy_bytes++;
    s->rx_bytes++;
    sprd_uart_arm_timeout(s);
    sprd_uart_update(s);
    sprd_uart_entropy_arm(s);
}

/* ---------------------------------------------------------------- input bridge */

/* Move whole waiting packets into the receive FIFO while they fit. */
static void sprd_uart_bridge_flush(SPRDUARTState *s)
{
    uint32_t moved = 0;

    while (s->bridge_len - moved >= SPRD_UART_BRIDGE_PACKET &&
           fifo8_num_free(&s->rx_fifo) >= SPRD_UART_BRIDGE_PACKET) {
        fifo8_push_all(&s->rx_fifo, s->bridge_buf + moved, SPRD_UART_BRIDGE_PACKET);
        s->rx_bytes += SPRD_UART_BRIDGE_PACKET;
        moved += SPRD_UART_BRIDGE_PACKET;
    }
    if (moved) {
        s->bridge_len -= moved;
        memmove(s->bridge_buf, s->bridge_buf + moved, s->bridge_len);
        sprd_uart_arm_timeout(s);
        sprd_uart_update(s);
    }
}

/* Keep only button and key packets (movement is superseded by later packets). */
static void sprd_uart_bridge_compact(SPRDUARTState *s)
{
    uint32_t in, out = 0;

    for (in = 0; in + SPRD_UART_BRIDGE_PACKET <= s->bridge_len; in += SPRD_UART_BRIDGE_PACKET) {
        uint8_t *packet = s->bridge_buf + in;
        bool motion = packet[1] == BRIDGE_POINTER && (packet[2] & 0x80);

        if (motion) {
            s->bridge_dropped++;
            continue;
        }
        memmove(s->bridge_buf + out, packet, SPRD_UART_BRIDGE_PACKET);
        out += SPRD_UART_BRIDGE_PACKET;
    }
    s->bridge_len = out;
}

static void sprd_uart_bridge_send(SPRDUARTState *s, uint8_t type, uint8_t flags,
                                  uint16_t a, uint16_t b, bool motion)
{
    uint8_t packet[SPRD_UART_BRIDGE_PACKET] = {
        BRIDGE_SYNC, type, flags, a >> 8, a & 0xff, b >> 8, b & 0xff, 0
    };
    int i;

    for (i = 1; i < 7; i++) {
        packet[7] += packet[i];
    }
    if (s->bridge_len + SPRD_UART_BRIDGE_PACKET > sizeof(s->bridge_buf)) {
        if (motion) {
            s->bridge_dropped++;
            return;
        }
        sprd_uart_bridge_compact(s);
        if (s->bridge_len + SPRD_UART_BRIDGE_PACKET > sizeof(s->bridge_buf)) {
            s->bridge_dropped++;
            return;
        }
    }
    /* bit 7 of the flags only marks movement inside the waiting buffer */
    memcpy(s->bridge_buf + s->bridge_len, packet, SPRD_UART_BRIDGE_PACKET);
    if (motion) {
        s->bridge_buf[s->bridge_len + 2] |= 0x80;
        s->bridge_buf[s->bridge_len + 7] += 0x80;
    }
    s->bridge_len += SPRD_UART_BRIDGE_PACKET;
    s->bridge_packets++;
    sprd_uart_bridge_flush(s);
}

static void sprd_uart_bridge_event(DeviceState *dev, QemuConsole *src,
                                   QemuInputEvent *evt)
{
    SPRDUARTState *s = SPRD_UART(dev);

    switch (evt->type) {
    case INPUT_EVENT_KIND_ABS:
        if (evt->abs.axis == INPUT_AXIS_X) {
            s->bridge_x = evt->abs.value;
        } else if (evt->abs.axis == INPUT_AXIS_Y) {
            s->bridge_y = evt->abs.value;
        }
        s->bridge_moved = true;
        break;
    case INPUT_EVENT_KIND_BTN:
        if (evt->btn.button == INPUT_BUTTON_LEFT && evt->btn.down != s->bridge_touch) {
            s->bridge_touch = evt->btn.down;
            s->bridge_changed = true;
        } else if (evt->btn.button == INPUT_BUTTON_RIGHT) {
            sprd_uart_bridge_send(s, BRIDGE_KEY, evt->btn.down, BRIDGE_KEY_BACK, 0, false);
        }
        break;
    case INPUT_EVENT_KIND_KEY:
        sprd_uart_bridge_send(s, BRIDGE_KEY, evt->key.down, evt->key.key, 0, false);
        break;
    default:
        break;
    }
}

static void sprd_uart_bridge_sync(DeviceState *dev)
{
    SPRDUARTState *s = SPRD_UART(dev);
    bool changed = s->bridge_changed;
    bool motion = s->bridge_moved && s->bridge_touch && !changed;

    if (changed || motion) {
        sprd_uart_bridge_send(s, BRIDGE_POINTER, s->bridge_touch ? 1 : 0,
                              MIN(MAX(s->bridge_x, 0), INPUT_EVENT_ABS_MAX),
                              MIN(MAX(s->bridge_y, 0), INPUT_EVENT_ABS_MAX), motion);
    }
    s->bridge_changed = false;
    s->bridge_moved = false;
}

static const QemuInputHandler sprd_uart_bridge_handler = {
    .name  = "K706 testbench touch bridge (sprd-uart)",
    .mask  = INPUT_EVENT_MASK_ABS | INPUT_EVENT_MASK_BTN | INPUT_EVENT_MASK_KEY,
    .event = sprd_uart_bridge_event,
    .sync  = sprd_uart_bridge_sync,
};

static uint64_t sprd_uart_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDUARTState *s = SPRD_UART(opaque);
    uint32_t value = 0;

    switch (offset) {
    case R_RXD:
        if (!fifo8_is_empty(&s->rx_fifo)) {
            value = fifo8_pop(&s->rx_fifo);
            qemu_chr_fe_accept_input(&s->chr);
            if (s->input_bridge) {
                sprd_uart_bridge_flush(s);
            }
            sprd_uart_entropy_arm(s);
        } else {
            qemu_log_mask(LOG_GUEST_ERROR, "sprd-uart: RXD read with empty FIFO\n");
        }
        sprd_uart_update(s);
        break;
    case R_LSR:
        value = s->lsr | LSR_TX_OVER;
        s->lsr = 0;
        break;
    case R_STS1:
        value = fifo8_num_used(&s->rx_fifo) & 0xff;      /* TX count is 0 */
        break;
    case R_IEN:
        value = s->ien;
        break;
    case R_LCR:
        value = s->lcr;
        break;
    case R_CTL1:
        value = s->ctl1;
        break;
    case R_CTL2:
        value = s->ctl2;
        break;
    case R_CLKD0:
        value = s->clkd0;
        break;
    case R_CLKD1:
        value = s->clkd1;
        break;
    case R_IMSR:
        value = sprd_uart_raw(s) & s->ien;
        break;
    case R_ICLR:
        /*
         * The original sprd_stop_tx/sprd_stop_rx read ICLR for a read-modify-write before writing the
         * bits they acknowledge (E-S3-UART-ICLR). What the silicon returns is not documented: the model
         * returns 0, so the write-back acknowledges exactly the bits the driver sets. Logged once.
         */
        if (!s->iclr_read_logged) {
            qemu_log_mask(LOG_UNIMP, "sprd-uart: ICLR read (driver read-modify-write) returns 0; "
                          "silicon value unverified, logged once\n");
            s->iclr_read_logged = true;
        }
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "sprd-uart: read of unmodelled offset 0x%" HWADDR_PRIx "\n",
                      offset);
        break;
    }
    return value;
}

static void sprd_uart_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    SPRDUARTState *s = SPRD_UART(opaque);
    uint8_t ch;

    switch (offset) {
    case R_TXD:
        ch = value;
        /* Blocking write; the guest-visible TX FIFO never fills. */
        qemu_chr_fe_write_all(&s->chr, &ch, 1);
        s->tx_bytes++;
        break;
    case R_IEN:
        s->ien = value;
        break;
    case R_ICLR:
        s->latched &= ~(value & (INT_BREAK | INT_TIMEOUT));
        break;
    case R_LCR:
        s->lcr = value;
        sprd_uart_params(s);
        break;
    case R_CTL1:
        s->ctl1 = value;
        break;
    case R_CTL2:
        s->ctl2 = value;
        break;
    case R_CLKD0:
        s->clkd0 = value;
        sprd_uart_params(s);
        break;
    case R_CLKD1:
        s->clkd1 = value;
        sprd_uart_params(s);
        break;
    case R_RXD:
    case R_LSR:
    case R_STS1:
    case R_IMSR:
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-uart: write to read-only offset 0x%" HWADDR_PRIx "\n",
                      offset);
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "sprd-uart: write of unmodelled offset 0x%" HWADDR_PRIx
                      " value 0x%" PRIx64 "\n", offset, value);
        break;
    }
    sprd_uart_update(s);
}

static const MemoryRegionOps sprd_uart_ops = {
    .read = sprd_uart_read,
    .write = sprd_uart_write,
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

static int sprd_uart_can_receive(void *opaque)
{
    SPRDUARTState *s = SPRD_UART(opaque);

    return fifo8_num_free(&s->rx_fifo);
}

static void sprd_uart_receive(void *opaque, const uint8_t *buf, int size)
{
    SPRDUARTState *s = SPRD_UART(opaque);
    int i;

    for (i = 0; i < size; i++) {
        if (fifo8_is_full(&s->rx_fifo)) {
            s->lsr |= LSR_OE;
            break;
        }
        fifo8_push(&s->rx_fifo, buf[i]);
        s->rx_bytes++;
    }
    sprd_uart_arm_timeout(s);
    sprd_uart_update(s);
}

static void sprd_uart_event(void *opaque, QEMUChrEvent event)
{
    SPRDUARTState *s = SPRD_UART(opaque);

    if (event == CHR_EVENT_BREAK) {
        s->latched |= INT_BREAK;
        s->lsr |= LSR_BI;
        sprd_uart_update(s);
    }
}

static void sprd_uart_reset(DeviceState *dev)
{
    SPRDUARTState *s = SPRD_UART(dev);

    s->ien = 0;
    s->latched = 0;
    s->lsr = 0;
    s->lcr = 0;
    s->ctl1 = 0;
    s->ctl2 = 0;
    s->clkd0 = 0;
    s->clkd1 = 0;
    s->bridge_len = 0;
    fifo8_reset(&s->rx_fifo);
    timer_del(s->rx_timeout);
    if (s->entropy_timer) {
        timer_del(s->entropy_timer);
        s->entropy_left = s->entropy_budget;
        sprd_uart_entropy_arm(s);
    }
    sprd_uart_update(s);
}

static void sprd_uart_init(Object *obj)
{
    SPRDUARTState *s = SPRD_UART(obj);

    memory_region_init_io(&s->iomem, obj, &sprd_uart_ops, s, "sprd-uart", 0x100);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    fifo8_create(&s->rx_fifo, SPRD_UART_FIFO_SIZE);
    s->rx_timeout = timer_new_ns(QEMU_CLOCK_VIRTUAL, sprd_uart_timeout, s);
}

static void sprd_uart_finalize(Object *obj)
{
    SPRDUARTState *s = SPRD_UART(obj);

    if (s->bridge_hs) {
        qemu_input_handler_unregister(s->bridge_hs);
    }
    timer_free(s->rx_timeout);
    if (s->entropy_timer) {
        timer_free(s->entropy_timer);
    }
    fifo8_destroy(&s->rx_fifo);
}

static void sprd_uart_realize(DeviceState *dev, Error **errp)
{
    SPRDUARTState *s = SPRD_UART(dev);

    qemu_chr_fe_set_handlers(&s->chr, sprd_uart_can_receive, sprd_uart_receive,
                             sprd_uart_event, NULL, s, NULL, true);
    if (s->input_bridge) {
        s->bridge_hs = qemu_input_handler_register(dev, &sprd_uart_bridge_handler);
        qemu_input_handler_activate(s->bridge_hs);
    }
    if (s->entropy_source) {
        s->entropy_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sprd_uart_entropy_tick, s);
    }
}

static bool sprd_uart_bridge_needed(void *opaque)
{
    return SPRD_UART(opaque)->input_bridge;
}

static const VMStateDescription vmstate_sprd_uart_bridge = {
    .name = TYPE_SPRD_UART "/input-bridge",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = sprd_uart_bridge_needed,
    .fields = (const VMStateField[]) {
        VMSTATE_INT32(bridge_x, SPRDUARTState),
        VMSTATE_INT32(bridge_y, SPRDUARTState),
        VMSTATE_BOOL(bridge_touch, SPRDUARTState),
        VMSTATE_UINT32(bridge_len, SPRDUARTState),
        VMSTATE_UINT8_ARRAY(bridge_buf, SPRDUARTState, SPRD_UART_BRIDGE_BUF),
        VMSTATE_UINT64(bridge_packets, SPRDUARTState),
        VMSTATE_UINT64(bridge_dropped, SPRDUARTState),
        VMSTATE_END_OF_LIST()
    },
};

static bool sprd_uart_entropy_needed(void *opaque)
{
    return SPRD_UART(opaque)->entropy_source;
}

/* Never hand out the same random bytes twice: a restored state gets fresh ones. */
static int sprd_uart_entropy_post_load(void *opaque, int version_id)
{
    SPRDUARTState *s = SPRD_UART(opaque);

    fifo8_reset(&s->rx_fifo);
    sprd_uart_entropy_arm(s);
    sprd_uart_update(s);
    return 0;
}

static const VMStateDescription vmstate_sprd_uart_entropy = {
    .name = TYPE_SPRD_UART "/entropy-source",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = sprd_uart_entropy_needed,
    .post_load = sprd_uart_entropy_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(entropy_left, SPRDUARTState),
        VMSTATE_UINT64(entropy_bytes, SPRDUARTState),
        VMSTATE_END_OF_LIST()
    },
};

static const VMStateDescription vmstate_sprd_uart = {
    .name = TYPE_SPRD_UART,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(ien, SPRDUARTState),
        VMSTATE_UINT32(latched, SPRDUARTState),
        VMSTATE_UINT32(lsr, SPRDUARTState),
        VMSTATE_UINT32(lcr, SPRDUARTState),
        VMSTATE_UINT32(ctl1, SPRDUARTState),
        VMSTATE_UINT32(ctl2, SPRDUARTState),
        VMSTATE_UINT32(clkd0, SPRDUARTState),
        VMSTATE_UINT32(clkd1, SPRDUARTState),
        VMSTATE_FIFO8(rx_fifo, SPRDUARTState),
        VMSTATE_TIMER_PTR(rx_timeout, SPRDUARTState),
        VMSTATE_UINT64(tx_bytes, SPRDUARTState),
        VMSTATE_UINT64(rx_bytes, SPRDUARTState),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &vmstate_sprd_uart_bridge,
        &vmstate_sprd_uart_entropy,
        NULL
    },
};

static const Property sprd_uart_properties[] = {
    DEFINE_PROP_CHR("chardev", SPRDUARTState, chr),
    DEFINE_PROP_UINT32("clock-frequency", SPRDUARTState, clock_hz, 26000000),
    DEFINE_PROP_BOOL("input-bridge", SPRDUARTState, input_bridge, false),
    DEFINE_PROP_BOOL("entropy-source", SPRDUARTState, entropy_source, false),
    DEFINE_PROP_UINT32("entropy-budget", SPRDUARTState, entropy_budget, 1024),
};

static void sprd_uart_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_uart_realize;
    dc->vmsd = &vmstate_sprd_uart;
    device_class_set_legacy_reset(dc, sprd_uart_reset);
    device_class_set_props(dc, sprd_uart_properties);
}

static const TypeInfo sprd_uart_info = {
    .name = TYPE_SPRD_UART,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDUARTState),
    .instance_init = sprd_uart_init,
    .instance_finalize = sprd_uart_finalize,
    .class_init = sprd_uart_class_init,
};

static void sprd_uart_register_types(void)
{
    type_register_static(&sprd_uart_info);
}

type_init(sprd_uart_register_types)
