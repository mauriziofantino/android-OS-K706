/*
 * CoreSight components of the K706 (UMS512): identification registers only.
 *
 * The device tree lists 15 of them. When the kernel creates a device it reads the
 * peripheral and component identifiers at the end of its 4 KiB window and gives up
 * with "amba_device_add() failed" if they are not valid. The kernel logs of the
 * radio have no such message and end with "CPUn: ETM v4.2 initialized" for all
 * eight trace units. The numbers here are the public ones of Arm: the ETM table of
 * the Cortex-A55 and Cortex-A75 technical reference manuals (TRCIDR0-5), the part
 * numbers of the kernel's own driver table, and the trace funnel and trace memory
 * controller of SoC-400, which is an assumption. The size of the trace memory
 * reads zero. Every other register is a bus error: no trace is modelled.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "migration/vmstate.h"
#include "qemu/bitops.h"
#include "qemu/log.h"
#include "qemu/module.h"

#define TYPE_K706_CORESIGHT "k706-coresight"
OBJECT_DECLARE_SIMPLE_TYPE(K706Coresight, K706_CORESIGHT)

#define TMC_SIZE        0x004
#define ETM_ID0         0x1e0           /* TRCIDR0 to TRCIDR5 */
#define ETM_ID5         0x1f4
#define ETM_OS_LOCK     0x300           /* TRCOSLAR */
#define SOFTWARE_LOCK   0xfb0           /* TRCLAR */
#define DEVICE_ID       0xfc8           /* trace memory: bits 7:6 give its kind */
#define PERIPHERAL_ID4  0xfd0
#define PERIPHERAL_ID0  0xfe0
#define COMPONENT_ID0   0xff0
#define PART_TMC        0x961
#define PART_ETM_A55    0xd05
#define PART_ETM_A75    0xd0a

static const uint32_t etm_a55_id[] = {
    0x28000ea1, 0x41001422, 0x20001048, 0x0d7b0004, 0x11170004, 0x2883842f
};
static const uint32_t etm_a75_id[] = {
    0x28000ea1, 0x4100f422, 0x20001088, 0x0d7b0004, 0x11170004, 0x28c70820
};

struct K706Coresight {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint32_t part;                      /* 12-bit part number, designer Arm */
    uint32_t device_id;
};

static bool coresight_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                              MemTxAttrs attrs)
{
    K706Coresight *s = opaque;
    bool etm = s->part == PART_ETM_A55 || s->part == PART_ETM_A75;
    bool known = is_write ?
                 etm && (addr == ETM_OS_LOCK || addr == SOFTWARE_LOCK) :
                 addr >= PERIPHERAL_ID0 || addr == PERIPHERAL_ID4 || addr == DEVICE_ID ||
                 (addr == TMC_SIZE && s->part == PART_TMC) ||
                 (etm && addr >= ETM_ID0 && addr <= ETM_ID5);

    if (!known) {
        qemu_log_mask(LOG_GUEST_ERROR, "coresight %03x: %s 0x%03x has no model\n", s->part,
                      is_write ? "write" : "read", (unsigned)addr);
        return false;
    }
    return true;
}

static uint64_t coresight_read(void *opaque, hwaddr addr, unsigned size)
{
    static const uint8_t component[] = { 0x0d, 0x90, 0x05, 0xb1 };
    K706Coresight *s = opaque;

    switch (addr) {
    case ETM_ID0 ... ETM_ID5:
        return (s->part == PART_ETM_A55 ? etm_a55_id : etm_a75_id)[(addr - ETM_ID0) / 4];
    case DEVICE_ID:
        return s->device_id;
    case PERIPHERAL_ID0:
        return s->part & 0xff;
    case PERIPHERAL_ID0 + 4:            /* low digit of the designer, then the part */
        return 0xb0 | s->part >> 8;
    case PERIPHERAL_ID0 + 8:            /* designer code in use, high digits; no revision */
        return 0x0b;
    case PERIPHERAL_ID4:
        return 0x04;
    default:
        return addr >= COMPONENT_ID0 ? component[(addr - COMPONENT_ID0) / 4] : 0;
    }
}

/* The two locks: there is nothing behind them to protect. */
static void coresight_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
}

static const MemoryRegionOps coresight_ops = {
    .read = coresight_read,
    .write = coresight_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = coresight_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void coresight_init(Object *obj)
{
    K706Coresight *s = K706_CORESIGHT(obj);

    memory_region_init_io(&s->iomem, obj, &coresight_ops, s, TYPE_K706_CORESIGHT, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
}

static const Property coresight_properties[] = {
    DEFINE_PROP_UINT32("part", K706Coresight, part, 0),
    DEFINE_PROP_UINT32("device-id", K706Coresight, device_id, 0),
};

/* Constant contents: nothing to save. */
static const VMStateDescription vmstate_coresight = {
    .name = TYPE_K706_CORESIGHT,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_END_OF_LIST()
    }
};

static void coresight_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->vmsd = &vmstate_coresight;
    dc->desc = "CoreSight identification registers of the UMS512";
    device_class_set_props(dc, coresight_properties);
}

static const TypeInfo coresight_info = {
    .name = TYPE_K706_CORESIGHT,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706Coresight),
    .instance_init = coresight_init,
    .class_init = coresight_class_init,
};

static void coresight_register_types(void)
{
    type_register_static(&coresight_info);
}

type_init(coresight_register_types)
