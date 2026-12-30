/*
 * K706 direct Linux lab: SharkL5Pro RPLL -> AP EMMC_2X -> SDHC R11P1.
 * Also expose the AP UART0-2 crystal dividers used by the same DT provider.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Layout and rate formula: Linux drivers/clk/sprd/{ums512-clk,pll}.c
 * and the matching SharkL5Pro clock description. The 390 MHz in the
 * captured 4.14 logs is an observation, not a dump of the PLL registers.
 * The handoff below is one synthesized encoding. The 240 us lock model
 * uses the driver's settling delay, not a measurement of analog hardware.
 * Only ext-26m and RPLL drive this lab mux. An absent source stops the
 * output; notably the SPL selector 3 is NOT a fabricated TWPLL clock.
 */
#include "qemu/osdep.h"
#include "hw/core/sysbus.h"
#include "hw/core/qdev-clock.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/bitops.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"

#define TYPE_K706_EMMC_CLOCK "k706-emmc-clock"
OBJECT_DECLARE_SIMPLE_TYPE(K706EmmcClock, K706_EMMC_CLOCK)

#define REF_HZ           26000000ULL
#define SETTLE_NS        240000LL
#define RPLL_LOCK        BIT(18)
#define RPLL_DIV_S       BIT(0)
#define RPLL_SDM         BIT(1)
#define RPLL_POSTDIV     BIT(13)
#define RPLL_KINT_MASK   0x7fffffU
#define RPLL_FRAC_ONE    (1ULL << 23)
#define MUX_EXT26        1
#define MUX_RPLL         4

struct K706EmmcClock {
    SysBusDevice parent_obj;
    MemoryRegion pll_mmio;
    MemoryRegion mux_mmio;
    Clock *out;
    MemoryRegion uart_mmio;
    Clock *uart_out[3];
    uint32_t uart_cfg[3];
    QEMUTimer settle;
    int64_t remaining_ns;      /* migration: -1 when no lock is pending */
    uint32_t cfg[3];
    uint32_t mux;
    uint8_t boot_nint;
    bool locked;
    bool gate;
};

/* DIV_S, SDM_EN, ICP, N; KINT and NINT; MOD_EN and POSTDIV. */
static const uint32_t cfg_mask[] = { 0xffffU, 0x3fffffffU, BIT(3) | RPLL_POSTDIV };

static unsigned rpll_hz(const K706EmmcClock *s)
{
    uint64_t vco;

    if (s->cfg[0] & RPLL_DIV_S) {
        uint32_t n = extract32(s->cfg[1], 23, 7);
        uint32_t k = s->cfg[0] & RPLL_SDM ? s->cfg[1] & RPLL_KINT_MASK : 0;

        vco = REF_HZ * n + (REF_HZ * k + RPLL_FRAC_ONE / 2) / RPLL_FRAC_ONE;
    } else {
        vco = REF_HZ * 10 * extract32(s->cfg[0], 5, 11);
    }
    /* Conservative lab range: FVCO threshold and last published bias row. */
    if (vco < 750000000 || vco > 1600000000) {
        return 0;
    }
    return s->cfg[2] & RPLL_POSTDIV ? vco / 2 : vco;
}

static void emmc_clock_sync(K706EmmcClock *s)
{
    unsigned hz = 0;

    if (s->gate) {
        if (s->mux == MUX_EXT26) {
            hz = REF_HZ;
        } else if (s->mux == MUX_RPLL && s->locked) {
            hz = rpll_hz(s);
        }
    }
    if (clock_get_hz(s->out) != hz) {
        qemu_log_mask(LOG_UNIMP, "K706 CLK: mux=%u gate=%d lock=%d out=%u Hz\n",
                      s->mux, s->gate, s->locked, hz);
    }
    clock_update_hz(s->out, hz);
}

static void emmc_gate(void *opaque, int n, int level)
{
    K706EmmcClock *s = opaque;

    s->gate = level != 0;
    emmc_clock_sync(s);
}

static void rpll_settled(void *opaque)
{
    K706EmmcClock *s = opaque;

    s->locked = rpll_hz(s) != 0;
    qemu_log_mask(LOG_UNIMP, "K706 RPLL: lock=%d rate=%u Hz\n",
                  s->locked, rpll_hz(s));
    emmc_clock_sync(s);
}

static void rpll_relock(K706EmmcClock *s)
{
    timer_del(&s->settle);
    s->locked = false;
    emmc_clock_sync(s);
    if (rpll_hz(s)) {
        timer_mod(&s->settle, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + SETTLE_NS);
    }
}

static uint64_t rpll_read(void *opaque, hwaddr offset, unsigned size)
{
    K706EmmcClock *s = opaque;
    uint32_t val = s->cfg[offset / 4];

    if (!offset && s->locked) {
        val |= RPLL_LOCK;
    }
    qemu_log_mask(LOG_UNIMP, "K706 RPLL: read +%u = %08x\n", (unsigned)offset, val);
    return val;
}

static MemTxResult rpll_write(void *opaque, hwaddr offset, uint64_t val,
                              unsigned size, MemTxAttrs attrs)
{
    K706EmmcClock *s = opaque;
    unsigned reg = offset / 4;

    if (!reg) {
        val &= ~RPLL_LOCK; /* status can be read back but cannot be asserted */
    }
    if (val & ~(uint64_t)cfg_mask[reg]) {
        qemu_log_mask(LOG_GUEST_ERROR, "K706 RPLL: unmodelled field +%u\n",
                      (unsigned)offset);
        return MEMTX_ERROR;
    }
    if (s->cfg[reg] != val) {
        s->cfg[reg] = val;
        rpll_relock(s);
    }
    return MEMTX_OK;
}

static uint64_t emmc_mux_read(void *opaque, hwaddr offset, unsigned size)
{
    return K706_EMMC_CLOCK(opaque)->mux;
}

static MemTxResult emmc_mux_write(void *opaque, hwaddr offset, uint64_t val,
                                  unsigned size, MemTxAttrs attrs)
{
    K706EmmcClock *s = opaque;

    if (val > 5) {
        qemu_log_mask(LOG_GUEST_ERROR, "K706 EMMC_2X: invalid selector\n");
        return MEMTX_ERROR;
    }
    qemu_log_mask(LOG_UNIMP, "K706 EMMC_2X: mux %u -> %u\n", s->mux, (unsigned)val);
    s->mux = val;
    emmc_clock_sync(s);
    return MEMTX_OK;
}

static const MemoryRegionOps rpll_ops = {
    .read = rpll_read,
    .write_with_attrs = rpll_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static const MemoryRegionOps emmc_mux_ops = {
    .read = emmc_mux_read,
    .write_with_attrs = emmc_mux_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* AP UART_CFG registers 0x28, 0x2c and 0x30: parent [1:0], DIV-1 [10:8].
 * The captured serial nodes select ext-26m. Do not return crystal rates
 * for any TWPLL setting; no TWPLL is present in this diagnostic profile. */
#define UART_DIV_MASK 0x700U
static const char *const uart_names[] = { "uart0", "uart1", "uart2" };

static void uart_clock_sync(K706EmmcClock *s, unsigned i)
{
    unsigned div = 1 + (s->uart_cfg[i] >> 8);
    unsigned hz = (REF_HZ + div - 1) / div;

    clock_update_hz(s->uart_out[i], hz);
}

static uint64_t uart_cfg_read(void *opaque, hwaddr addr, unsigned size)
{
    return K706_EMMC_CLOCK(opaque)->uart_cfg[addr / 4];
}

static MemTxResult uart_cfg_write(void *opaque, hwaddr addr, uint64_t value,
                                  unsigned size, MemTxAttrs attrs)
{
    K706EmmcClock *s = opaque;
    unsigned i = addr / 4;

    if (value & ~(uint64_t)UART_DIV_MASK) {
        qemu_log_mask(LOG_GUEST_ERROR, "K706 UART%u: unsupported AP clock\n", i);
        return MEMTX_ERROR;
    }
    s->uart_cfg[i] = value;
    uart_clock_sync(s, i);
    return MEMTX_OK;
}

static const MemoryRegionOps uart_cfg_ops = {
    .read = uart_cfg_read,
    .write_with_attrs = uart_cfg_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void emmc_clock_reset(DeviceState *dev)
{
    K706EmmcClock *s = K706_EMMC_CLOCK(dev);

    for (unsigned i = 0; i < ARRAY_SIZE(s->uart_cfg); i++) {
        s->uart_cfg[i] = 0;
        uart_clock_sync(s, i);
    }
    s->cfg[0] = RPLL_DIV_S | RPLL_SDM | (2U << 2);
    s->cfg[1] = s->boot_nint < 128 ? (uint32_t)s->boot_nint << 23 : 0;
    s->cfg[2] = RPLL_POSTDIV;
    s->mux = 3; /* last observed original SPL selector; Linux must reparent */
    rpll_relock(s);
}

/* The destination virtual epoch need not be the source's epoch (qtest).
 * Preserve the unfinished portion of the delay, not an absolute deadline. */
static int emmc_clock_pre_save(void *opaque)
{
    K706EmmcClock *s = opaque;

    s->remaining_ns = -1;
    if (timer_pending(&s->settle)) {
        int64_t end = timer_expire_time_ns(&s->settle);
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        s->remaining_ns = MAX(end - now, 0);
    }
    return 0;
}

static int emmc_clock_post_load(void *opaque, int version)
{
    K706EmmcClock *s = opaque;

    for (unsigned i = 0; i < ARRAY_SIZE(cfg_mask); i++) {
        if (s->cfg[i] & ~cfg_mask[i]) {
            return -EINVAL;
        }
    }
    if (s->mux > 5 || s->remaining_ns < -1 || s->remaining_ns > SETTLE_NS ||
        (s->locked && s->remaining_ns >= 0) ||
        ((s->locked || s->remaining_ns >= 0) != (rpll_hz(s) != 0))) {
        return -EINVAL;
    }
    for (unsigned i = 0; i < ARRAY_SIZE(s->uart_cfg); i++) {
        if (s->uart_cfg[i] & ~UART_DIV_MASK) {
            return -EINVAL;
        }
        uart_clock_sync(s, i);
    }
    timer_del(&s->settle);
    if (s->remaining_ns >= 0) {
        timer_mod(&s->settle,
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->remaining_ns);
    }
    emmc_clock_sync(s);
    return 0;
}

static const VMStateDescription emmc_clock_vmstate = {
    .name = TYPE_K706_EMMC_CLOCK,
    .version_id = 2,
    .minimum_version_id = 2,
    .pre_save = emmc_clock_pre_save,
    .post_load = emmc_clock_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(cfg, K706EmmcClock, 3),
        VMSTATE_UINT32(mux, K706EmmcClock),
        VMSTATE_UINT32_ARRAY(uart_cfg, K706EmmcClock, 3),
        VMSTATE_BOOL(locked, K706EmmcClock),
        VMSTATE_INT64(remaining_ns, K706EmmcClock),
        /* The AP APB post-load callback restores the external gate. */
        VMSTATE_END_OF_LIST()
    },
};

static void emmc_clock_init(Object *obj)
{
    K706EmmcClock *s = K706_EMMC_CLOCK(obj);

    memory_region_init_io(&s->pll_mmio, obj, &rpll_ops, s, "k706-rpll", 12);
    memory_region_init_io(&s->mux_mmio, obj, &emmc_mux_ops, s, "k706-emmc-2x", 4);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->pll_mmio);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mux_mmio);
    memory_region_init_io(&s->uart_mmio, obj, &uart_cfg_ops, s,
                          "k706-ap-uart-clocks", sizeof(s->uart_cfg));
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->uart_mmio);
    for (unsigned i = 0; i < ARRAY_SIZE(uart_names); i++) {
        s->uart_out[i] = qdev_init_clock_out(DEVICE(obj), uart_names[i]);
    }
    timer_init_ns(&s->settle, QEMU_CLOCK_VIRTUAL, rpll_settled, s);
    qdev_init_gpio_in_named(DEVICE(obj), emmc_gate, "emmc-eb", 1);
    s->out = qdev_init_clock_out(DEVICE(obj), "emmc-2x");
}

static void emmc_clock_finalize(Object *obj)
{
    K706EmmcClock *s = K706_EMMC_CLOCK(obj);

    timer_del(&s->settle);
    timer_deinit(&s->settle);
}

static const Property emmc_clock_props[] = {
    DEFINE_PROP_UINT8("boot-nint", K706EmmcClock, boot_nint, 30),
};

static void emmc_clock_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &emmc_clock_vmstate;
    device_class_set_props(dc, emmc_clock_props);
    device_class_set_legacy_reset(dc, emmc_clock_reset);
}

static const TypeInfo emmc_clock_info = {
    .name = TYPE_K706_EMMC_CLOCK,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706EmmcClock),
    .instance_init = emmc_clock_init,
    .instance_finalize = emmc_clock_finalize,
    .class_init = emmc_clock_class_init,
};

static void emmc_clock_register_types(void)
{
    type_register_static(&emmc_clock_info);
}

type_init(emmc_clock_register_types)
