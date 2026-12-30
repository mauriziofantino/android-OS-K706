/*
 * Secure-world and always-on blocks of the UNISOC UMS512 used by the original
 * SML, TrustOS and U-Boot (K706 NEXT boot-chain laboratory, chain=on).
 *
 * Names and enable bits come from the clock table inside the original TrustOS
 * image; register layouts from its drivers and, where one exists, from the
 * public Linux driver.
 *
 *   k706-aon-sec    0x32880000  secure AON control. Register n has a set alias
 *                   at n + 0x1000 and a clear alias at n + 0x2000 (public
 *                   header aon_sec_apb.h). SEC_EB 0x10: bit 0 TZPC, bits 1-2
 *                   timer 0; AON_SEC_EB 0x1c: bit 0 eFuse; RVBARADDR0-7
 *                   0x40-0x5c: reset vectors, address divided by four (SML
 *                   writes 2 and copies its wake-up stub to address 8).
 *   sprd-timer      one down counter at 32768 Hz with its interrupt (Linux
 *                   drivers/clocksource/timer-sprd.c): the secure timer at
 *                   0x32840000, which TrustOS loads with 0xffff00000000 and
 *                   reads as its clock, and AON timer channels 0 and 1 at
 *                   0x32050000 and 0x32050020, used by the original kernel.
 *   sprd-sec-efuse  0x32240000  one-time programmable words at 0x1000 behind a
 *                   public and a secure register bank (Linux
 *                   drivers/nvmem/sprd-efuse.c, BSP sec_efuse_sharkl5pro.c).
 *                   The contents of the real part are not in any backup: every
 *                   word is zero unless "blocks" gives a laboratory value, and
 *                   each read is logged. Blocks 24-31 hold the unique key that
 *                   only the cryptographic engine can use.
 *   k706-word-latch  registers that only hold what the firmware wrote: clock
 *                   selectors, PLL and voltage-scaling settings and the wake-up
 *                   interrupt masks. "alias-step" adds a set alias at that offset
 *                   and a clear alias at twice that offset, as the original kernel
 *                   uses them (0x1000 for the global blocks, 0x100 for the audio
 *                   ones); "bytes" allows accesses of 8 and 16 bits; "handoff" gives
 *                   words that are not zero when SPL starts.
 *   k706-firewall   0x32800000  bus and memory firewall. The DRAM segment is
 *                   enforced: the pages that the original loaders close are
 *                   withdrawn from the non-secure view of memory. The rules for
 *                   on-chip memory, peripherals and single registers only keep
 *                   their value.
 *
 * Reset values are not known: zero is a laboratory choice. Accesses with a closed
 * clock gate and unknown registers are bus errors.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "hw/misc/sprd_efuse.h"
#include "system/memory.h"
#include "migration/vmstate.h"
#include "qapi/error.h"
#include "qemu/bswap.h"
#include "qemu/cutils.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/timer.h"

/* ---------------------------------------------------------------- AON secure control */
#define TYPE_K706_AON_SEC "k706-aon-sec"
OBJECT_DECLARE_SIMPLE_TYPE(K706AonSec, K706_AON_SEC)

#define AON_SEC_REGS        (0x78 / 4)
#define AON_SEC_EB          0x10
#define AON_SEC_EB_TZPC     BIT(0)
#define AON_SEC_EB_TIMER    (BIT(1) | BIT(2))
#define AON_SEC_EFUSE_EB    0x1c

enum { AON_SEC_GATE_FIREWALL, AON_SEC_GATE_TIMER, AON_SEC_GATE_EFUSE, AON_SEC_GATES };

struct K706AonSec {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq gate[AON_SEC_GATES];
    uint32_t regs[AON_SEC_REGS];
};

/* Registers named in the public header chip_sharkl5pro/aon_sec_apb.h. */
static bool aon_sec_known(hwaddr offset)
{
    return offset < sizeof(((K706AonSec *)0)->regs) && offset != 0x34 &&
           !(offset > 0x60 && offset < 0x70);
}

static void aon_sec_update(K706AonSec *s)
{
    uint32_t enable = s->regs[AON_SEC_EB / 4];

    qemu_set_irq(s->gate[AON_SEC_GATE_FIREWALL], (enable & AON_SEC_EB_TZPC) != 0);
    qemu_set_irq(s->gate[AON_SEC_GATE_TIMER],
                 (enable & AON_SEC_EB_TIMER) == AON_SEC_EB_TIMER);
    qemu_set_irq(s->gate[AON_SEC_GATE_EFUSE], s->regs[AON_SEC_EFUSE_EB / 4] & 1);
}

static bool aon_sec_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                            MemTxAttrs attrs)
{
    bool valid = !(addr & 3) && addr < 0x3000 && aon_sec_known(addr & 0xfff) &&
                 (is_write || addr < 0x1000);

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "AON SEC: unknown %s 0x%x\n",
                      is_write ? "write" : "read", (unsigned)addr);
    }
    return valid;
}

static uint64_t aon_sec_read(void *opaque, hwaddr addr, unsigned size)
{
    K706AonSec *s = opaque;

    return s->regs[addr / 4];
}

static void aon_sec_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    K706AonSec *s = opaque;
    uint32_t *reg = &s->regs[(addr & 0xfff) / 4];

    switch (addr >> 12) {
    case 1:
        *reg |= value;
        break;
    case 2:
        *reg &= ~value;
        break;
    default:
        *reg = value;
        break;
    }
    qemu_log_mask(LOG_UNIMP, "AON SEC +0x%03x = 0x%08x\n", (unsigned)(addr & 0xfff), *reg);
    aon_sec_update(s);
}

static const MemoryRegionOps aon_sec_ops = {
    .read = aon_sec_read,
    .write = aon_sec_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = aon_sec_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void aon_sec_init(Object *obj)
{
    K706AonSec *s = K706_AON_SEC(obj);

    memory_region_init_io(&s->iomem, obj, &aon_sec_ops, s, TYPE_K706_AON_SEC, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    qdev_init_gpio_out_named(DEVICE(obj), s->gate, "gate", AON_SEC_GATES);
}

static void aon_sec_reset(DeviceState *dev)
{
    K706AonSec *s = K706_AON_SEC(dev);

    memset(s->regs, 0, sizeof(s->regs));
    /* The original SPL programs the firewall without ever opening this gate. */
    s->regs[AON_SEC_EB / 4] = AON_SEC_EB_TZPC;
    aon_sec_update(s);
}

static const VMStateDescription vmstate_aon_sec = {
    .name = TYPE_K706_AON_SEC,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, K706AonSec, AON_SEC_REGS),
        VMSTATE_END_OF_LIST()
    }
};

static void aon_sec_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_aon_sec;
    dc->desc = "UMS512 secure AON control registers";
    device_class_set_legacy_reset(dc, aon_sec_reset);
}

/* ---------------------------------------------------------------- timer channel */
#define TYPE_SPRD_TIMER "sprd-timer"
OBJECT_DECLARE_SIMPLE_TYPE(SprdTimer, SPRD_TIMER)

#define TIMER_LOAD_LO       0x00
#define TIMER_LOAD_HI       0x04
#define TIMER_CTL           0x10
#define TIMER_CTL_PERIOD    BIT(0)
#define TIMER_CTL_ENABLE    BIT(1)
#define TIMER_CTL_64BIT     BIT(16)
#define TIMER_INT           0x14
#define TIMER_INT_EN        BIT(0)
#define TIMER_INT_RAW       BIT(1)
#define TIMER_INT_MASKED    BIT(2)
#define TIMER_INT_CLR       BIT(3)
#define TIMER_HZ            32768
#define TIMER_MAX_TICKS     ((uint64_t)TIMER_HZ << 24)  /* half a year */

struct SprdTimer {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    QEMUTimer *timer;
    char *label;
    uint64_t load;
    uint32_t ctl;
    int64_t started_ns;
    bool int_enable;
    bool int_raw;
    bool gate;
};

static uint64_t sprd_timer_load(SprdTimer *s)
{
    return s->ctl & TIMER_CTL_64BIT ? s->load : (uint32_t)s->load;
}

static uint64_t sprd_timer_ticks(SprdTimer *s)
{
    return muldiv64(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - s->started_ns, TIMER_HZ,
                    NANOSECONDS_PER_SECOND);
}

static uint64_t sprd_timer_value(SprdTimer *s)
{
    uint64_t load = sprd_timer_load(s);
    uint64_t ticks;

    if (!(s->ctl & TIMER_CTL_ENABLE)) {
        return load;
    }
    ticks = sprd_timer_ticks(s);
    return s->ctl & TIMER_CTL_PERIOD ? load - ticks % (load + 1) : load - MIN(ticks, load);
}

static void sprd_timer_update_irq(SprdTimer *s)
{
    qemu_set_irq(s->irq, s->int_enable && s->int_raw);
}

static void sprd_timer_schedule(SprdTimer *s)
{
    uint64_t period = MAX(sprd_timer_load(s), 1);
    uint64_t next = period;

    if (!(s->ctl & TIMER_CTL_ENABLE) || period > TIMER_MAX_TICKS) {
        timer_del(s->timer);
        return;
    }
    if (s->ctl & TIMER_CTL_PERIOD) {
        next = (sprd_timer_ticks(s) / (period + 1) + 1) * (period + 1);
    }
    timer_mod(s->timer, s->started_ns +
              muldiv64_round_up(next, NANOSECONDS_PER_SECOND, TIMER_HZ));
}

static void sprd_timer_expired(void *opaque)
{
    SprdTimer *s = opaque;

    s->int_raw = true;
    sprd_timer_update_irq(s);
    if (s->ctl & TIMER_CTL_PERIOD) {
        sprd_timer_schedule(s);
    }
}

static bool sprd_timer_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                               MemTxAttrs attrs)
{
    SprdTimer *s = opaque;
    bool writable = addr == TIMER_LOAD_LO || addr == TIMER_LOAD_HI || addr == TIMER_CTL ||
                    addr == TIMER_INT;
    bool valid = s->gate && !(addr & (size - 1)) &&
                 (is_write ? size == 4 && writable : addr + size <= 0x20);

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "timer %s: %s 0x%x refused, gate=%d\n", s->label,
                      is_write ? "write" : "read", (unsigned)addr, s->gate);
    }
    return valid;
}

static uint64_t sprd_timer_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdTimer *s = opaque;
    uint64_t value;

    if (addr == TIMER_INT) {
        return (s->int_enable ? TIMER_INT_EN : 0) | (s->int_raw ? TIMER_INT_RAW : 0) |
               (s->int_enable && s->int_raw ? TIMER_INT_MASKED : 0);
    }
    switch (addr & ~7ULL) {
    case TIMER_LOAD_LO:
        value = s->load;
        break;
    case TIMER_CTL:
        value = s->ctl;
        break;
    default:                            /* current value and its shadow */
        value = sprd_timer_value(s);
        break;
    }
    return size == 8 ? value : (uint32_t)(value >> ((addr & 4) * 8));
}

static void sprd_timer_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdTimer *s = opaque;

    switch (addr) {
    case TIMER_LOAD_LO:
        s->load = deposit64(s->load, 0, 32, value);
        return;
    case TIMER_LOAD_HI:
        s->load = deposit64(s->load, 32, 32, value);
        return;
    case TIMER_CTL:
        if (value & ~(uint64_t)(TIMER_CTL_PERIOD | TIMER_CTL_ENABLE | TIMER_CTL_64BIT)) {
            qemu_log_mask(LOG_UNIMP, "timer %s: unknown control bits 0x%x\n", s->label,
                          (unsigned)value);
        }
        if ((value & TIMER_CTL_ENABLE) && !(s->ctl & TIMER_CTL_ENABLE)) {
            s->started_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        }
        s->ctl = value;
        sprd_timer_schedule(s);
        return;
    case TIMER_INT:
        s->int_enable = value & TIMER_INT_EN;
        if (value & TIMER_INT_CLR) {
            s->int_raw = false;
        }
        sprd_timer_update_irq(s);
        return;
    }
}

static const MemoryRegionOps sprd_timer_ops = {
    .read = sprd_timer_read,
    .write = sprd_timer_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 8, .accepts = sprd_timer_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 8 },
};

static void sprd_timer_set_gate(void *opaque, int line, int level)
{
    SPRD_TIMER(opaque)->gate = level;
}

static void sprd_timer_init(Object *obj)
{
    SprdTimer *s = SPRD_TIMER(obj);

    memory_region_init_io(&s->iomem, obj, &sprd_timer_ops, s, TYPE_SPRD_TIMER, 0x20);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    qdev_init_gpio_in_named(DEVICE(obj), sprd_timer_set_gate, "gate", 1);
}

static void sprd_timer_realize(DeviceState *dev, Error **errp)
{
    SprdTimer *s = SPRD_TIMER(dev);

    if (!s->label) {
        s->label = g_strdup("unnamed");
    }
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sprd_timer_expired, s);
}

static void sprd_timer_reset(DeviceState *dev)
{
    SprdTimer *s = SPRD_TIMER(dev);

    timer_del(s->timer);
    s->load = 0;
    s->ctl = 0;
    s->started_ns = 0;
    s->int_enable = s->int_raw = false;
    sprd_timer_update_irq(s);
}

static const VMStateDescription vmstate_sprd_timer = {
    .name = TYPE_SPRD_TIMER,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(timer, SprdTimer),
        VMSTATE_UINT64(load, SprdTimer),
        VMSTATE_UINT32(ctl, SprdTimer),
        VMSTATE_INT64(started_ns, SprdTimer),
        VMSTATE_BOOL(int_enable, SprdTimer),
        VMSTATE_BOOL(int_raw, SprdTimer),
        VMSTATE_BOOL(gate, SprdTimer),
        VMSTATE_END_OF_LIST()
    }
};

static const Property sprd_timer_properties[] = {
    DEFINE_PROP_STRING("label", SprdTimer, label),
};

static void sprd_timer_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sprd_timer_realize;
    dc->vmsd = &vmstate_sprd_timer;
    dc->desc = "UNISOC timer channel, 32768 Hz";
    device_class_set_legacy_reset(dc, sprd_timer_reset);
    device_class_set_props(dc, sprd_timer_properties);
}

/* ---------------------------------------------------------------- secure eFuse */
/* Public bank at 0x20, secure bank at 0x40, one window of fuse words. */
#define EFUSE_BANK(s)       ((s) ? 0x40 : 0x20)
#define EFUSE_ENABLE        0x00
#define EFUSE_VDD_EN        BIT(0)
#define EFUSE_LOCK_WR_EN    BIT(4)
#define EFUSE_ERR_FLAG      0x04
#define EFUSE_ERR_CLR       0x08
#define EFUSE_MAGIC         0x0c
#define EFUSE_MAGIC_WRITE   0x8810
#define EFUSE_PW_SWT        0x54            /* secure bank only */
#define EFUSE_PW_WRITE      (BIT(0) | BIT(2))
#define EFUSE_MEM           0x1000
#define EFUSE_BLOCKS        256
#define EFUSE_LOCK_BLOCKS   4               /* two lock bits per block */
#define EFUSE_HUK_BLOCK     24              /* BSP sec_efuse_sharkl5pro.c */
#define EFUSE_HUK_WORDS     8

enum { EFUSE_PUBLIC, EFUSE_SECURE, EFUSE_BANKS };

struct SprdSecEfuse {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    char *blocks_text;
    uint32_t fuse[EFUSE_BLOCKS];
    uint32_t enable[EFUSE_BANKS];
    uint32_t error[EFUSE_BANKS];
    uint32_t magic[EFUSE_BANKS];
    uint32_t power;
    bool gate[EFUSE_BANKS];
};

static int efuse_bank(hwaddr addr)
{
    return addr >= 0x20 && addr < 0x30 ? EFUSE_PUBLIC :
           addr >= 0x40 && addr < 0x50 ? EFUSE_SECURE : -1;
}

static bool efuse_powered(SprdSecEfuse *s, int bank)
{
    return s->gate[bank] && (s->enable[bank] & EFUSE_VDD_EN);
}

static bool efuse_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                          MemTxAttrs attrs)
{
    SprdSecEfuse *s = opaque;
    int bank = efuse_bank(addr);
    bool valid;

    if (addr >= EFUSE_MEM) {
        valid = addr < EFUSE_MEM + 4 * EFUSE_BLOCKS && (s->gate[0] || s->gate[1]);
    } else {
        valid = bank >= 0 ? s->gate[bank] : addr == EFUSE_PW_SWT && s->gate[EFUSE_SECURE];
    }
    if (!valid || (addr & 3)) {
        qemu_log_mask(LOG_GUEST_ERROR, "eFuse: %s 0x%x refused, gates=%d/%d\n",
                      is_write ? "write" : "read", (unsigned)addr, s->gate[0], s->gate[1]);
        return false;
    }
    return true;
}

static uint64_t efuse_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdSecEfuse *s = opaque;
    int bank = efuse_bank(addr);
    unsigned block;

    if (addr == EFUSE_PW_SWT) {
        return s->power;
    }
    if (bank >= 0) {
        switch (addr & 0xf) {
        case EFUSE_ENABLE:
            return s->enable[bank];
        case EFUSE_ERR_FLAG:
            return s->error[bank];
        case EFUSE_MAGIC:
            return s->magic[bank];
        default:
            return 0;
        }
    }
    block = (addr - EFUSE_MEM) / 4;
    if (!efuse_powered(s, EFUSE_PUBLIC) && !efuse_powered(s, EFUSE_SECURE)) {
        qemu_log_mask(LOG_GUEST_ERROR, "eFuse: block %u read without power\n", block);
        return 0;
    }
    if (block >= EFUSE_HUK_BLOCK && block < EFUSE_HUK_BLOCK + EFUSE_HUK_WORDS) {
        qemu_log_mask(LOG_GUEST_ERROR, "eFuse: unique key block %u is not readable\n", block);
        return 0;
    }
    qemu_log_mask(LOG_UNIMP, "eFuse: read block %u = 0x%08x (laboratory contents)\n",
                  block, s->fuse[block]);
    return s->fuse[block];
}

static void efuse_burn(SprdSecEfuse *s, unsigned block, uint32_t value, bool lock)
{
    if (value & ~s->fuse[block]) {
        /* The same word as for the eMMC: tools look for it after every run. */
        qemu_log_mask(LOG_GUEST_ERROR, "eFuse: PERMANENT change of block %u: "
                      "it cannot be undone on the radio\n", block);
    }
    s->fuse[block] |= value;            /* a fuse can only change from 0 to 1 */
    if (lock && block >= EFUSE_LOCK_BLOCKS && block < 16 * EFUSE_LOCK_BLOCKS) {
        s->fuse[block / 16] |= 3u << (2 * (block % 16));
    }
}

static void efuse_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdSecEfuse *s = opaque;
    int bank = efuse_bank(addr);
    unsigned block;
    bool armed;

    if (addr == EFUSE_PW_SWT) {
        s->power = value;
        return;
    }
    if (bank >= 0) {
        switch (addr & 0xf) {
        case EFUSE_ENABLE:
            s->enable[bank] = value;
            break;
        case EFUSE_ERR_CLR:
            s->error[bank] &= ~value;
            break;
        case EFUSE_MAGIC:
            s->magic[bank] = value;
            break;
        }
        return;
    }
    block = (addr - EFUSE_MEM) / 4;
    armed = efuse_powered(s, EFUSE_SECURE) && s->magic[EFUSE_SECURE] == EFUSE_MAGIC_WRITE &&
            (s->power & EFUSE_PW_WRITE) == EFUSE_PW_WRITE;
    qemu_log_mask(LOG_UNIMP, "eFuse: program block %u |= 0x%08x %s\n", block, (unsigned)value,
                  armed ? "(kept until QEMU ends)" : "ignored, not armed");
    if (armed) {
        efuse_burn(s, block, value, s->enable[EFUSE_SECURE] & EFUSE_LOCK_WR_EN);
    }
}

static const MemoryRegionOps efuse_ops = {
    .read = efuse_read,
    .write = efuse_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = efuse_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* Byte order inside a word is not observable from software; big-endian here. */
bool sprd_efuse_get_key(SprdSecEfuse *s, unsigned byte_offset, uint8_t *key, unsigned len)
{
    unsigned block = byte_offset / 4;
    uint32_t any = 0;

    if ((byte_offset & 3) || (len & 3) || block + len / 4 > EFUSE_BLOCKS) {
        return false;
    }
    for (unsigned i = 0; i < len / 4; i++) {
        any |= s->fuse[block + i];
        stl_be_p(key + 4 * i, s->fuse[block + i]);
    }
    return any != 0;
}

bool sprd_efuse_burn_huk(SprdSecEfuse *s, const uint8_t *key)
{
    bool armed = efuse_powered(s, EFUSE_SECURE) &&
                 s->magic[EFUSE_SECURE] == EFUSE_MAGIC_WRITE &&
                 (s->power & EFUSE_PW_WRITE) == EFUSE_PW_WRITE;

    qemu_log_mask(LOG_UNIMP, "eFuse: hardware unique key %s\n",
                  armed ? "programmed with a random value" : "not programmed, not armed");
    for (unsigned i = 0; armed && i < EFUSE_HUK_WORDS; i++) {
        efuse_burn(s, EFUSE_HUK_BLOCK + i, ldl_be_p(key + 4 * i), true);
    }
    return armed;
}

/* Line 0: AON APB EB1 "efuse_eb". Line 1: secure AON "efuse_sec". */
static void efuse_set_gate(void *opaque, int line, int level)
{
    SPRD_SEC_EFUSE(opaque)->gate[line] = level;
}

static void efuse_reset(DeviceState *dev)
{
    SprdSecEfuse *s = SPRD_SEC_EFUSE(dev);

    memset(s->enable, 0, sizeof(s->enable));
    memset(s->error, 0, sizeof(s->error));
    memset(s->magic, 0, sizeof(s->magic));
    s->power = 0;
}

static void efuse_realize(DeviceState *dev, Error **errp)
{
    SprdSecEfuse *s = SPRD_SEC_EFUSE(dev);
    g_auto(GStrv) items = g_strsplit(s->blocks_text ? s->blocks_text : "", ":", -1);

    for (unsigned i = 0; items[i] && items[i][0]; i++) {
        const char *end;
        uint64_t block, value;

        if (qemu_strtou64(items[i], &end, 0, &block) || *end != '=' ||
            qemu_strtou64(end + 1, NULL, 0, &value) || block >= EFUSE_BLOCKS ||
            value > UINT32_MAX) {
            error_setg(errp, "sprd-sec-efuse: invalid entry '%s'", items[i]);
            return;
        }
        s->fuse[block] = value;
    }
    memory_region_init_io(&s->iomem, OBJECT(dev), &efuse_ops, s, TYPE_SPRD_SEC_EFUSE, 0x2000);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
    qdev_init_gpio_in_named(dev, efuse_set_gate, "gate", EFUSE_BANKS);
}

static const VMStateDescription vmstate_efuse = {
    .name = TYPE_SPRD_SEC_EFUSE,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(fuse, SprdSecEfuse, EFUSE_BLOCKS),
        VMSTATE_UINT32_ARRAY(enable, SprdSecEfuse, EFUSE_BANKS),
        VMSTATE_UINT32_ARRAY(error, SprdSecEfuse, EFUSE_BANKS),
        VMSTATE_UINT32_ARRAY(magic, SprdSecEfuse, EFUSE_BANKS),
        VMSTATE_UINT32(power, SprdSecEfuse),
        VMSTATE_BOOL_ARRAY(gate, SprdSecEfuse, EFUSE_BANKS),
        VMSTATE_END_OF_LIST()
    }
};

static const Property efuse_properties[] = {
    DEFINE_PROP_STRING("blocks", SprdSecEfuse, blocks_text),
};

static void efuse_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = efuse_realize;
    dc->vmsd = &vmstate_efuse;
    dc->desc = "UNISOC eFuse controller, laboratory contents";
    device_class_set_legacy_reset(dc, efuse_reset);
    device_class_set_props(dc, efuse_properties);
}

/* ---------------------------------------------------------------- firewall and latches */
#define TYPE_K706_WORD_LATCH "k706-word-latch"
OBJECT_DECLARE_TYPE(K706WordLatch, K706WordLatchClass, K706_WORD_LATCH)

struct K706WordLatchClass {
    SysBusDeviceClass parent_class;
    /* Called after every change of the stored words. */
    void (*changed)(K706WordLatch *s);
};

struct K706WordLatch {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    char *label;
    char *handoff;              /* "offset=value" joined by colons */
    uint32_t size;
    uint32_t alias_step;
    bool bytes;
    bool gated;
    bool gate;
    uint32_t *words;
    uint32_t *initial;
    uint32_t count;
};

static void latch_changed(K706WordLatch *s)
{
    K706WordLatchClass *klass = K706_WORD_LATCH_GET_CLASS(s);

    if (klass->changed) {
        klass->changed(s);
    }
}

static bool latch_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                          MemTxAttrs attrs)
{
    K706WordLatch *s = opaque;
    /* The aliases are for writes; what lies between them belongs to no register. */
    bool valid = !(addr & (size - 1)) && (size == 4 || s->bytes) &&
                 (!s->gated || s->gate) &&
                 (addr < s->size || (s->alias_step && is_write && addr >= s->alias_step &&
                                     addr % s->alias_step < s->size));

    if (!valid) {
        qemu_log_mask(LOG_GUEST_ERROR, "%s: %s 0x%x refused, gate=%d\n", s->label,
                      is_write ? "write" : "read", (unsigned)addr, s->gate);
    }
    return valid;
}

static uint64_t latch_read(void *opaque, hwaddr addr, unsigned size)
{
    K706WordLatch *s = opaque;

    qemu_log_mask(LOG_UNIMP, "%s: read 0x%04x = 0x%08x (stored, no effect)\n", s->label,
                  (unsigned)addr, s->words[addr / 4]);
    return extract32(s->words[addr / 4], 8 * (addr & 3), 8 * size);
}

static void latch_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    K706WordLatch *s = opaque;
    hwaddr reg = s->alias_step ? addr % s->alias_step : addr;
    uint32_t *word = &s->words[reg / 4];

    if (reg == addr) {
        *word = deposit32(*word, 8 * (addr & 3), 8 * size, value);
    } else if (addr < 2 * s->alias_step) {
        *word |= value;
    } else {
        *word &= ~value;
    }
    qemu_log_mask(LOG_UNIMP, "%s: write 0x%04x = 0x%08x (stored, no effect)\n", s->label,
                  (unsigned)reg, *word);
    latch_changed(s);
}

static const MemoryRegionOps latch_ops = {
    .read = latch_read,
    .write = latch_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4, .accepts = latch_accepts },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static void latch_set_gate(void *opaque, int line, int level)
{
    K706_WORD_LATCH(opaque)->gate = level;
}

static void latch_reset(DeviceState *dev)
{
    K706WordLatch *s = K706_WORD_LATCH(dev);

    memcpy(s->words, s->initial, s->size);
    latch_changed(s);
}

static bool latch_parse_handoff(K706WordLatch *s, Error **errp)
{
    g_auto(GStrv) items = g_strsplit(s->handoff ? s->handoff : "", ":", -1);

    for (unsigned i = 0; items[i] && items[i][0]; i++) {
        const char *end;
        unsigned offset, value;

        if (qemu_strtoui(items[i], &end, 0, &offset) || *end != '=' ||
            qemu_strtoui(end + 1, NULL, 0, &value) || offset >= s->size || offset & 3) {
            error_setg(errp, "%s: invalid handoff entry '%s'", s->label, items[i]);
            return false;
        }
        s->initial[offset / 4] = value;
    }
    return true;
}

static void latch_realize(DeviceState *dev, Error **errp)
{
    K706WordLatch *s = K706_WORD_LATCH(dev);

    if (!s->label || !s->size || (s->size & 3) ||
        (s->alias_step && (s->size > s->alias_step || s->bytes))) {
        error_setg(errp, "k706-word-latch needs a label and a size in words, "
                   "no larger than alias-step");
        return;
    }
    s->count = s->size / 4;
    s->words = g_new0(uint32_t, s->count);
    s->initial = g_new0(uint32_t, s->count);
    if (!latch_parse_handoff(s, errp)) {
        return;
    }
    memory_region_init_io(&s->iomem, OBJECT(dev), &latch_ops, s, s->label,
                          s->alias_step ? 3 * s->alias_step : s->size);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
    qdev_init_gpio_in_named(dev, latch_set_gate, "gate", 1);
}

static void latch_unrealize(DeviceState *dev)
{
    g_free(K706_WORD_LATCH(dev)->words);
    g_free(K706_WORD_LATCH(dev)->initial);
}

static int latch_post_load(void *opaque, int version_id)
{
    latch_changed(opaque);
    return 0;
}

static const VMStateDescription vmstate_latch = {
    .name = TYPE_K706_WORD_LATCH,
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = latch_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_BOOL(gate, K706WordLatch),
        VMSTATE_VARRAY_UINT32(words, K706WordLatch, count, 0, vmstate_info_uint32, uint32_t),
        VMSTATE_END_OF_LIST()
    }
};

static const Property latch_properties[] = {
    DEFINE_PROP_STRING("label", K706WordLatch, label),
    DEFINE_PROP_STRING("handoff", K706WordLatch, handoff),
    DEFINE_PROP_UINT32("size", K706WordLatch, size, 0),
    DEFINE_PROP_UINT32("alias-step", K706WordLatch, alias_step, 0),
    DEFINE_PROP_BOOL("bytes", K706WordLatch, bytes, false),
    DEFINE_PROP_BOOL("gated", K706WordLatch, gated, false),
};

static void latch_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = latch_realize;
    dc->unrealize = latch_unrealize;
    dc->vmsd = &vmstate_latch;
    dc->desc = "UMS512 registers that only hold their value";
    device_class_set_legacy_reset(dc, latch_reset);
    device_class_set_props(dc, latch_properties);
}

/* ---------------------------------------------------------------- memory firewall */
#define TYPE_K706_FIREWALL "k706-firewall"
OBJECT_DECLARE_SIMPLE_TYPE(K706Firewall, K706_FIREWALL)

/*
 * DRAM segment, as the original SPL programs it: first and last 4 KiB page counted
 * from 0x80000000, then four words each, one bit per bus master, for secure reads,
 * non-secure reads, secure writes and non-secure writes. SPL closes 0x94000000 to
 * 0x9403ffff before it loads SML and extends the segment to 0x97ffffff before it
 * verifies TrustOS: exactly sml-mem and tos-mem of the device tree. What the real
 * bus answers to a refused access is not known; here it is a bus error.
 */
#define FIREWALL_DRAM_SEGMENT   (0xc000 / 4)
#define FIREWALL_DRAM_WORDS     (0x48 / 4)
#define FIREWALL_PAGE           4096
#define FIREWALL_DRAM_BASE      0x80000000ULL

enum { SEGMENT_FIRST, SEGMENT_LAST, SEGMENT_SECURE_READ, SEGMENT_READ = 6,
       SEGMENT_SECURE_WRITE = 10, SEGMENT_WRITE = 14, SEGMENT_LIST = 4 };

/*
 * Register segments, 16 for each block: the address of a register and those of its bits
 * that only the secure world may change. From the code of the original TrustOS: it
 * takes a segment whose address reads all ones as free, frees one by writing ones to
 * both words, and compares the address that it reads back with the low bits only. So
 * the address word does not keep the others, and both words are all ones after reset.
 * With other values TrustOS reports an error that the radio does not have in its logs.
 */
#define REGISTER_SEGMENTS       16

static const struct {
    uint16_t address;
    uint16_t bits;
    uint16_t kept;              /* of the address */
} register_segments[] = {
    { 0x4030, 0x4070, 0xffff }, /* AON APB */
    { 0x5058, 0x5098, 0xffff }, /* PMU APB */
    { 0x6030, 0x6070, 0x3fff }, /* pin registers */
    { 0x9008, 0x9048, 0xffff }, /* AP APB */
    { 0xa010, 0xa050, 0xffff }, /* AP AHB */
};

struct K706Firewall {
    K706WordLatch parent_obj;
    MemoryRegion *memory;       /* what non-secure masters see */
    MemoryRegion guard;
    uint32_t first;             /* segment closed from reset, for machines */
    uint32_t last;              /* that start without the original loaders */
};

static MemTxResult guard_read(void *opaque, hwaddr addr, uint64_t *value, unsigned size,
                              MemTxAttrs attrs)
{
    K706Firewall *s = opaque;

    qemu_log_mask(LOG_GUEST_ERROR, "firewall: non-secure read of protected DRAM 0x%"
                  HWADDR_PRIx " refused\n", s->guard.addr + addr);
    *value = 0;
    return MEMTX_ERROR;
}

static MemTxResult guard_write(void *opaque, hwaddr addr, uint64_t value, unsigned size,
                               MemTxAttrs attrs)
{
    K706Firewall *s = opaque;

    qemu_log_mask(LOG_GUEST_ERROR, "firewall: non-secure write to protected DRAM 0x%"
                  HWADDR_PRIx " refused\n", s->guard.addr + addr);
    return MEMTX_ERROR;
}

static const MemoryRegionOps guard_ops = {
    .read_with_attrs = guard_read,
    .write_with_attrs = guard_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 8, .unaligned = true },
    .impl = { .min_access_size = 1, .max_access_size = 8, .unaligned = true },
};

static bool segment_list_empty(const uint32_t *segment, unsigned list)
{
    return !(segment[list] | segment[list + 1] | segment[list + 2] | segment[list + 3]);
}

static void firewall_changed(K706WordLatch *latch)
{
    K706Firewall *s = K706_FIREWALL(latch);
    const uint32_t *segment = latch->words + FIREWALL_DRAM_SEGMENT;
    uint64_t first = segment[SEGMENT_FIRST], last = segment[SEGMENT_LAST];
    /* All words are zero after reset: a segment that nobody may use is not a rule. */
    bool rule = first <= last && last < (1 << 21) &&
                !segment_list_empty(segment, SEGMENT_SECURE_READ);
    bool reads = !segment_list_empty(segment, SEGMENT_READ);
    bool writes = !segment_list_empty(segment, SEGMENT_WRITE);

    for (unsigned i = 0; i < ARRAY_SIZE(register_segments); i++) {
        for (unsigned n = 0; n < REGISTER_SEGMENTS; n++) {
            latch->words[register_segments[i].address / 4 + n] &= register_segments[i].kept;
        }
    }
    if (rule && (reads || writes)) {
        /* Never used by this firmware: which bit is the CPU is not known. */
        qemu_log_mask(LOG_UNIMP, "firewall: DRAM segment open to some masters: not enforced\n");
    }
    rule = rule && !reads && !writes;
    memory_region_transaction_begin();
    if (rule) {
        memory_region_set_address(&s->guard, FIREWALL_DRAM_BASE + first * FIREWALL_PAGE);
        memory_region_set_size(&s->guard, (last - first + 1) * FIREWALL_PAGE);
    }
    memory_region_set_enabled(&s->guard, rule);
    memory_region_transaction_commit();
}

static void firewall_reset(DeviceState *dev)
{
    K706WordLatch *latch = K706_WORD_LATCH(dev);
    K706Firewall *s = K706_FIREWALL(dev);
    uint32_t *segment = latch->words + FIREWALL_DRAM_SEGMENT;

    memset(latch->words, 0, latch->size);
    for (unsigned i = 0; i < ARRAY_SIZE(register_segments); i++) {
        memset(latch->words + register_segments[i].address / 4, 0xff, 4 * REGISTER_SEGMENTS);
        memset(latch->words + register_segments[i].bits / 4, 0xff, 4 * REGISTER_SEGMENTS);
    }
    if (s->first <= s->last) {
        segment[SEGMENT_FIRST] = s->first;
        segment[SEGMENT_LAST] = s->last;
        for (unsigned i = 0; i < SEGMENT_LIST; i++) {
            segment[SEGMENT_SECURE_READ + i] = UINT32_MAX;
            segment[SEGMENT_SECURE_WRITE + i] = UINT32_MAX;
        }
    }
    latch_changed(latch);
}

static void firewall_realize(DeviceState *dev, Error **errp)
{
    K706Firewall *s = K706_FIREWALL(dev);
    ERRP_GUARD();

    if (!s->memory || K706_WORD_LATCH(dev)->size < (FIREWALL_DRAM_SEGMENT + FIREWALL_DRAM_WORDS) * 4) {
        error_setg(errp, "k706-firewall needs the memory link and its whole register window");
        return;
    }
    latch_realize(dev, errp);
    if (*errp) {
        return;
    }
    memory_region_init_io(&s->guard, OBJECT(dev), &guard_ops, s, "k706.protected-dram",
                          FIREWALL_PAGE);
    memory_region_set_enabled(&s->guard, false);
    memory_region_add_subregion_overlap(s->memory, FIREWALL_DRAM_BASE, &s->guard, 1);
}

static const Property firewall_properties[] = {
    DEFINE_PROP_LINK("memory", K706Firewall, memory, TYPE_MEMORY_REGION, MemoryRegion *),
    DEFINE_PROP_UINT32("first", K706Firewall, first, 1),
    DEFINE_PROP_UINT32("last", K706Firewall, last, 0),
};

static void firewall_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    K706_WORD_LATCH_CLASS(oc)->changed = firewall_changed;
    dc->realize = firewall_realize;
    dc->desc = "UMS512 firewall (DRAM segment enforced)";
    device_class_set_legacy_reset(dc, firewall_reset);
    device_class_set_props(dc, firewall_properties);
}

static const TypeInfo sprd_secure_types[] = {
    {
        .name = TYPE_K706_AON_SEC,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(K706AonSec),
        .instance_init = aon_sec_init,
        .class_init = aon_sec_class_init,
    },
    {
        .name = TYPE_SPRD_TIMER,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdTimer),
        .instance_init = sprd_timer_init,
        .class_init = sprd_timer_class_init,
    },
    {
        .name = TYPE_SPRD_SEC_EFUSE,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(SprdSecEfuse),
        .class_init = efuse_class_init,
    },
    {
        .name = TYPE_K706_WORD_LATCH,
        .parent = TYPE_SYS_BUS_DEVICE,
        .instance_size = sizeof(K706WordLatch),
        .class_size = sizeof(K706WordLatchClass),
        .class_init = latch_class_init,
    },
    {
        .name = TYPE_K706_FIREWALL,
        .parent = TYPE_K706_WORD_LATCH,
        .instance_size = sizeof(K706Firewall),
        .class_init = firewall_class_init,
    },
};

DEFINE_TYPES(sprd_secure_types)
