/*
 * UNISOC (Spreadtrum) ADI controller with the SC2730 PMIC watchdog for the K706 NEXT testbench.
 *
 * The original Linux 4.14.133 kernel of the K706 restarts only through sprd_adi_restart_handler(): it
 * has no PSCI SYSTEM_RESET or SYSTEM_OFF (psci_sys_reset/psci_sys_poweroff are not built). The handler,
 * registered by sprd_adi_probe() for the node "sprd,sharkl5-adi" at 0x32100000, programs the watchdog of
 * the SC2730 PMIC over the ADI bus. The offsets below come from the disassembly of the original
 * sprd_adi_probe(), sprd_adi_read(), sprd_adi_write() and sprd_adi_restart_handler() and from the sharkl5
 * entry of sprd_adi_of_match: slave window +0x20000, RST_STATUS 0x1bac, watchdog 0x40, MODULE_EN 0x1808,
 * CLK_EN 0x1810. The original device tree gives the ADI node no hwlocks, so the driver takes no hardware
 * spinlock, on the radio as here.
 *
 * Controller: REG_ADI_RD_CMD (0x28) takes the physical address of a PMIC register; REG_ADI_RD_DATA (0x2c)
 * then returns bit 31 (busy) clear, bits 30:16 = address bits 16:2 (the driver checks them) and the 16-bit
 * value in bits 15:0. REG_ADI_ARM_FIFO_STS (0x30) reports the write FIFO empty (bit 10) and not full
 * (bit 11): writes to the slave window complete at once. Every other controller register (channel
 * priorities, GSSI configuration, hardware channel addresses and enables) is plain storage.
 *
 * PMIC: a 16-bit register file. The watchdog (LOAD_LOW +0x0, LOAD_HIGH +0x4, CTRL +0x8, LOCK +0x20 from
 * 0x40) is its default behaviour: with its interface and work clocks on (MODULE_EN and CLK_EN bit 2) and
 * unlocked with 0xe551, CTRL with RUN (bit 1) and RST (bit 3) starts a countdown of LOAD ticks at
 * 32768 Hz, and at zero the PMIC resets the system: a guest reset request. RST_STATUS (reboot mode in
 * bits 7:4) survives it, as in the PMIC. Regulators, RTC, fuel gauge, thermal sensor and other PMIC
 * function are not modelled: the derived device tree keeps pmic@0 and its children disabled.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/misc/sprd_adi.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "system/runstate.h"

#define R_RD_CMD            0x28
#define R_RD_DATA           0x2c
#define R_ARM_FIFO_STS      0x30
#define FIFO_EMPTY          (1u << 10)
#define RD_ADDR_SHIFT       16
#define RD_ADDR_MASK        0x7fff          /* bits 30:16 <- address bits 16:2 */

#define PMIC_WDG_BASE       0x40
#define PMIC_WDG_LOAD_LOW   (PMIC_WDG_BASE + 0x0)
#define PMIC_WDG_LOAD_HIGH  (PMIC_WDG_BASE + 0x4)
#define PMIC_WDG_CTRL       (PMIC_WDG_BASE + 0x8)
#define PMIC_WDG_LOCK       (PMIC_WDG_BASE + 0x20)
#define PMIC_CHIP_ID_HIGH   0x1804
#define PMIC_CHIP_MODEL     0x2730          /* the radio boots with pmic.chipid=2730 */
#define PMIC_MODULE_EN      0x1808
#define PMIC_CLK_EN         0x1810
#define PMIC_RST_STATUS     0x1bac
/*
 * Crystal straps of the board, read-only bits of CLK32KLESS_CTRL0: TSX_MODE (15),
 * RTC_MODE (4), OPT_TCXO (3), OPT_26_52 (2). U-Boot passes the register to the
 * kernel as rfhw.id, which the K706 shows as 32800 = TSX_MODE | SLP_XO_LOW_CUR_EN.
 */
#define PMIC_CLK32KLESS_CTRL0   0x1b68
#define PMIC_CLK32KLESS_STRAPS  0x801c
#define WDG_RUN             (1u << 1)
#define WDG_RST             (1u << 3)
#define WDG_EN              (1u << 2)
#define WDG_UNLOCK_KEY      0xe551
#define WDG_HZ              32768

/* SC2730 polling path only. The 2 ms delays in V3 are software waits,
 * not measured hardware latencies. Use separate, synthetic lab intervals.
 * These registers share the existing PMIC array and ADI address echo.
 */
#define EFS_EN         (1u << 6)
#define EFS_BASE       0x300
#define EFS_DATA       0x304
#define EFS_INDEX      0x30c
#define EFS_MODE       0x310
#define EFS_STATUS     0x314
#define EFS_START      (1u << 1)
#define EFS_CLEAR      (1u << 2)
#define EFS_BUSY       (1u << 1)
#define EFS_STANDBY    (1u << 2)
#define EFS_DONE       (1u << 4)
#define EFS_WAKE_NS    1000000
#define EFS_READ_NS    500000

static void efs_power(SPRDADIState *s, bool on)
{
    s->pmic[EFS_DATA / 4] = 0;
    s->pmic[EFS_INDEX / 4] = 0;
    s->pmic[EFS_STATUS / 4] = 0;
    s->efs_deadline = on && !s->efs_no_standby ?
        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + EFS_WAKE_NS : 0;
}

/* No IRQ: update at transaction time, never by counting guest polls. */
static void efs_sync(SPRDADIState *s)
{
    uint16_t *status = &s->pmic[EFS_STATUS / 4];

    if (!s->efs_deadline ||
        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) < s->efs_deadline) {
        return;
    }
    s->efs_deadline = 0;
    if (*status & EFS_BUSY) {
        /* Distinct deterministic test words, not factory trim values. */
        s->pmic[EFS_DATA / 4] = 0xa500 | (s->pmic[EFS_INDEX / 4] & 31);
        *status = EFS_STANDBY | EFS_DONE;
    } else {
        *status = EFS_STANDBY;
    }
}

static void efs_write(SPRDADIState *s, uint32_t reg, uint16_t value)
{
    uint16_t *status = &s->pmic[EFS_STATUS / 4];

    efs_sync(s);
    if (!(s->pmic[PMIC_MODULE_EN / 4] & EFS_EN)) {
        qemu_log_mask(LOG_GUEST_ERROR, "SC2730 eFuse: disabled\n");
        return;
    }
    if (reg == EFS_MODE && value == EFS_CLEAR) {
        *status &= ~EFS_DONE;
        return;
    }
    if (*status == EFS_STANDBY && reg == EFS_INDEX && value < 32) {
        s->pmic[EFS_INDEX / 4] = value;
        return;
    }
    if (*status == EFS_STANDBY && reg == EFS_MODE && value == EFS_START) {
        *status = EFS_BUSY;
        s->pmic[EFS_DATA / 4] = 0;
        s->efs_deadline = s->efs_no_data ? 0 :
            qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + EFS_READ_NS;
        return;
    }
    /* Includes programming, data/status writes and conflicting commands. */
    qemu_log_mask(LOG_GUEST_ERROR, "SC2730 eFuse: rejected write at 0x%x\n", reg);
}

/* SC2730 ANA_GLB. Only POWER_PD_SW is gated in this experiment.
 * Store the 15-bit field in the existing migrated/reset PMIC array.
 * Bit 15 is a derived acknowledgement, not a writable latch. No rails,
 * analogue delays or side effects on physical hardware are represented.
 */
#define PMIC_POWER_PD_SW   0x181c
#define PMIC_PWR_WR_PROT   0x1bd0
#define PWR_VALUE_MASK     0x7fffu
#define PWR_ACK            0x8000u
#define PWR_REQUEST        0x6e7fu

static bool pwr_write_enabled(const SPRDADIState *s)
{
    return (s->pmic[PMIC_PWR_WR_PROT / 4] & PWR_VALUE_MASK) == PWR_REQUEST;
}

static uint16_t sprd_adi_pmic(SPRDADIState *s, uint32_t reg)
{
    if (s->pwr_prot_lab && reg == PMIC_PWR_WR_PROT) {
        uint16_t field = s->pmic[reg / 4] & PWR_VALUE_MASK;
        return field | (pwr_write_enabled(s) ? PWR_ACK : 0);
    }
    if (s->efs_present && reg >= EFS_BASE && reg < EFS_BASE + 0x40) {
        efs_sync(s);
    }
    if (reg == PMIC_CHIP_ID_HIGH) {
        return PMIC_CHIP_MODEL;
    }
    if (reg == PMIC_CLK32KLESS_CTRL0) {
        return s->pmic[reg / 4] | (s->clk32kless_status & PMIC_CLK32KLESS_STRAPS);
    }
    return s->pmic[(reg % SPRD_ADI_SLAVE_SIZE) / 4];
}

static void sprd_adi_expire(void *opaque)
{
    SPRDADIState *s = SPRD_ADI(opaque);

    s->guest_resets++;
    s->last_mode = (sprd_adi_pmic(s, PMIC_RST_STATUS) >> 4) & 0xf;
    qemu_log("sprd-adi: PMIC watchdog expired: guest reset %u, reboot mode 0x%x\n",
             s->guest_resets, s->last_mode << 4);
    qemu_system_reset_request(SHUTDOWN_CAUSE_GUEST_RESET);
}

static void sprd_adi_watchdog(SPRDADIState *s, uint16_t ctrl)
{
    uint64_t ticks;

    if (!(ctrl & WDG_RUN) || !(ctrl & WDG_RST)) {
        timer_del(s->wdg_timer);
        return;
    }
    if (!s->wdg_unlocked || !(sprd_adi_pmic(s, PMIC_MODULE_EN) & WDG_EN) ||
        !(sprd_adi_pmic(s, PMIC_CLK_EN) & WDG_EN)) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-adi: watchdog start 0x%04x ignored: %s\n", ctrl,
                      s->wdg_unlocked ? "watchdog clocks off" : "watchdog locked");
        return;
    }
    ticks = ((uint64_t)sprd_adi_pmic(s, PMIC_WDG_LOAD_HIGH) << 16) | sprd_adi_pmic(s, PMIC_WDG_LOAD_LOW);
    timer_mod(s->wdg_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
              muldiv64(MAX(ticks, 1), NANOSECONDS_PER_SECOND, WDG_HZ));
}

static void sprd_adi_pmic_write(SPRDADIState *s, uint32_t reg, uint16_t value)
{
    if (s->pwr_prot_lab) {
        if (reg == PMIC_PWR_WR_PROT) {
            s->pmic[reg / 4] = value & PWR_VALUE_MASK;
            return;
        }
        if (reg == PMIC_POWER_PD_SW && !pwr_write_enabled(s)) {
            qemu_log_mask(LOG_GUEST_ERROR, "SC2730: POWER_PD_SW locked\n");
            return;
        }
    }
    if (s->efs_present) {
        if (reg >= EFS_BASE && reg < EFS_BASE + 0x40) {
            efs_write(s, reg, value);
            return;
        }
        if (reg == PMIC_MODULE_EN && ((s->pmic[reg / 4] ^ value) & EFS_EN)) {
            efs_power(s, value & EFS_EN);
        }
    }
    s->pmic[reg / 4] = value;
    switch (reg) {
    case PMIC_WDG_LOCK:
        s->wdg_unlocked = value == WDG_UNLOCK_KEY;
        break;
    case PMIC_WDG_CTRL:
        sprd_adi_watchdog(s, value);
        break;
    }
}

static bool sprd_adi_in_slave(hwaddr offset)
{
    return offset >= SPRD_ADI_SLAVE_OFFSET && offset < SPRD_ADI_SLAVE_OFFSET + SPRD_ADI_SLAVE_SIZE;
}

static uint64_t sprd_adi_read(void *opaque, hwaddr offset, unsigned size)
{
    SPRDADIState *s = SPRD_ADI(opaque);

    if (sprd_adi_in_slave(offset)) {
        return sprd_adi_pmic(s, offset - SPRD_ADI_SLAVE_OFFSET);
    }
    switch (offset) {
    case R_RD_DATA:
        return s->rd_data;
    case R_ARM_FIFO_STS:
        return FIFO_EMPTY;
    }
    if (offset < SPRD_ADI_CTRL_SIZE) {
        return s->ctrl[offset / 4];
    }
    qemu_log_mask(LOG_UNIMP, "sprd-adi: read of unmodelled offset 0x%" HWADDR_PRIx "\n", offset);
    return 0;
}

static void sprd_adi_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    SPRDADIState *s = SPRD_ADI(opaque);
    uint32_t reg;

    if (sprd_adi_in_slave(offset)) {
        sprd_adi_pmic_write(s, offset - SPRD_ADI_SLAVE_OFFSET, value);
        return;
    }
    switch (offset) {
    case R_RD_CMD:
        /* The driver writes the physical address; the slave window is 0x20000-aligned. */
        reg = value % SPRD_ADI_SLAVE_SIZE;
        s->ctrl[R_RD_CMD / 4] = value;
        s->rd_data = (((reg >> 2) & RD_ADDR_MASK) << RD_ADDR_SHIFT) | sprd_adi_pmic(s, reg);
        return;
    case R_RD_DATA:
    case R_ARM_FIFO_STS:
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-adi: write 0x%" PRIx64 " to read-only register 0x%"
                      HWADDR_PRIx " ignored\n", value, offset);
        return;
    }
    if (offset < SPRD_ADI_CTRL_SIZE) {
        s->ctrl[offset / 4] = value;
        return;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-adi: write of unmodelled offset 0x%" HWADDR_PRIx "\n", offset);
}

static const MemoryRegionOps sprd_adi_ops = {
    .read = sprd_adi_read,
    .write = sprd_adi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {
        .min_access_size = 4,
        .max_access_size = 4,
    },
};

static void sprd_adi_reset(DeviceState *dev)
{
    SPRDADIState *s = SPRD_ADI(dev);
    uint16_t status = sprd_adi_pmic(s, PMIC_RST_STATUS);

    timer_del(s->wdg_timer);
    memset(s->ctrl, 0, sizeof(s->ctrl));
    memset(s->pmic, 0, sizeof(s->pmic));
    s->pmic[PMIC_RST_STATUS / 4] = status;      /* the PMIC keeps the reboot mode */
    s->efs_deadline = 0;
    s->rd_data = 0;
    s->wdg_unlocked = false;
}

static void sprd_adi_init(Object *obj)
{
    SPRDADIState *s = SPRD_ADI(obj);

    memory_region_init_io(&s->iomem, obj, &sprd_adi_ops, s, TYPE_SPRD_ADI, SPRD_ADI_MMIO_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
    s->wdg_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sprd_adi_expire, s);
}

static void sprd_adi_finalize(Object *obj)
{
    timer_free(SPRD_ADI(obj)->wdg_timer);
}

static const VMStateDescription vmstate_sprd_adi = {
    .name = TYPE_SPRD_ADI,
    .version_id = 2,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(ctrl, SPRDADIState, SPRD_ADI_CTRL_SIZE / 4),
        VMSTATE_UINT16_ARRAY(pmic, SPRDADIState, SPRD_ADI_PMIC_REGS),
        VMSTATE_UINT32(rd_data, SPRDADIState),
        VMSTATE_BOOL(wdg_unlocked, SPRDADIState),
        VMSTATE_TIMER_PTR(wdg_timer, SPRDADIState),
        VMSTATE_UINT32(guest_resets, SPRDADIState),
        VMSTATE_UINT32(last_mode, SPRDADIState),
        VMSTATE_INT64_V(efs_deadline, SPRDADIState, 2),
        VMSTATE_END_OF_LIST()
    }
};

static const Property adi_properties[] = {
    DEFINE_PROP_BOOL("pwr-prot-lab", SPRDADIState, pwr_prot_lab, false),
    DEFINE_PROP_BOOL("efs-lab", SPRDADIState, efs_present, false),
    DEFINE_PROP_BOOL("efs-no-standby", SPRDADIState, efs_no_standby, false),
    DEFINE_PROP_BOOL("efs-no-data", SPRDADIState, efs_no_data, false),
    DEFINE_PROP_UINT16("clk32kless-status", SPRDADIState, clk32kless_status, 0),
};

static void sprd_adi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    device_class_set_props(dc, adi_properties);
    dc->vmsd = &vmstate_sprd_adi;
    device_class_set_legacy_reset(dc, sprd_adi_reset);
}

static const TypeInfo sprd_adi_info = {
    .name = TYPE_SPRD_ADI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SPRDADIState),
    .instance_init = sprd_adi_init,
    .instance_finalize = sprd_adi_finalize,
    .class_init = sprd_adi_class_init,
};

static void sprd_adi_register_types(void)
{
    type_register_static(&sprd_adi_info);
}

type_init(sprd_adi_register_types)
