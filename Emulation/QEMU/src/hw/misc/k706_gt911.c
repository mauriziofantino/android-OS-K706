/*
 * Goodix GT911 touch controller of the K706, as far as the kernel log of the radio
 * shows it: "I2C Addr is 5d", "IC Version: 911_1060".
 *
 * Register file behind a 16-bit address (big endian, then automatic increment);
 * registers from the public Linux driver drivers/input/touchscreen/goodix.c.
 * Known contents: the product name and the firmware version. The configuration of
 * the real part (0x8047-0x80ff) is in no backup: it reads zero until the driver
 * writes it, and the first read of each unknown register is logged. No finger ever
 * touches this panel: the status register stays zero and the interrupt line, which
 * idles high because the board uses it active low, is a declared GPIO level.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/i2c/i2c.h"
#include "migration/vmstate.h"
#include "qemu/bitmap.h"
#include "qemu/log.h"
#include "qemu/module.h"

#define TYPE_K706_GT911 "k706-gt911"
OBJECT_DECLARE_SIMPLE_TYPE(K706Gt911, K706_GT911)

#define FIRST_REGISTER  0x8000
#define REGISTERS       0x0200
#define PRODUCT_ID      0x8140          /* "911", then the version, low byte first */

static const uint8_t identity[] = { '9', '1', '1', 0, 0x60, 0x10 };

struct K706Gt911 {
    I2CSlave parent_obj;
    uint8_t regs[REGISTERS];
    unsigned long reported[BITS_TO_LONGS(REGISTERS)];
    uint16_t pointer;
    uint8_t address_bytes;
};

static bool gt911_known(uint16_t reg)
{
    return reg >= PRODUCT_ID && reg < PRODUCT_ID + sizeof(identity);
}

static int gt911_event(I2CSlave *dev, enum i2c_event event)
{
    if (event == I2C_START_SEND) {
        K706_GT911(dev)->address_bytes = 0;
    }
    return 0;
}

static int gt911_send(I2CSlave *dev, uint8_t data)
{
    K706Gt911 *s = K706_GT911(dev);
    unsigned index;

    if (s->address_bytes < 2) {
        s->pointer = s->pointer << 8 | data;
        s->address_bytes++;
        return 0;
    }
    index = s->pointer - FIRST_REGISTER;
    if (index < REGISTERS && !gt911_known(s->pointer)) {
        s->regs[index] = data;
    }
    s->pointer++;
    return 0;
}

static uint8_t gt911_recv(I2CSlave *dev)
{
    K706Gt911 *s = K706_GT911(dev);
    uint16_t reg = s->pointer++;
    unsigned index = reg - FIRST_REGISTER;

    if (index >= REGISTERS) {
        qemu_log_mask(LOG_UNIMP, "gt911: register 0x%04x has no model, reads 0\n", reg);
        return 0;
    }
    if (!gt911_known(reg) && !test_and_set_bit(index, s->reported)) {
        qemu_log_mask(LOG_UNIMP, "gt911: first read of 0x%04x = 0x%02x, contents of the "
                      "real part not known\n", reg, s->regs[index]);
    }
    return s->regs[index];
}

static void gt911_reset(DeviceState *dev)
{
    K706Gt911 *s = K706_GT911(dev);

    memset(s->regs, 0, sizeof(s->regs));
    memcpy(s->regs + PRODUCT_ID - FIRST_REGISTER, identity, sizeof(identity));
    s->pointer = 0;
    s->address_bytes = 0;
}

static const VMStateDescription vmstate_gt911 = {
    .name = TYPE_K706_GT911,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_I2C_SLAVE(parent_obj, K706Gt911),
        VMSTATE_UINT8_ARRAY(regs, K706Gt911, REGISTERS),
        VMSTATE_UINT16(pointer, K706Gt911),
        VMSTATE_UINT8(address_bytes, K706Gt911),
        VMSTATE_END_OF_LIST()
    }
};

static void gt911_class_init(ObjectClass *oc, const void *data)
{
    I2CSlaveClass *slave = I2C_SLAVE_CLASS(oc);
    DeviceClass *dc = DEVICE_CLASS(oc);

    slave->event = gt911_event;
    slave->send = gt911_send;
    slave->recv = gt911_recv;
    dc->vmsd = &vmstate_gt911;
    dc->desc = "Goodix GT911 identity of the K706, no touch input";
    device_class_set_legacy_reset(dc, gt911_reset);
}

static const TypeInfo gt911_info = {
    .name = TYPE_K706_GT911,
    .parent = TYPE_I2C_SLAVE,
    .instance_size = sizeof(K706Gt911),
    .class_init = gt911_class_init,
};

static void gt911_register_types(void)
{
    type_register_static(&gt911_info);
}

type_init(gt911_register_types)
