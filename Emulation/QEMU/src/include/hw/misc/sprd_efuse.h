/*
 * UNISOC secure eFuse controller of the UMS512 (K706 NEXT boot-chain laboratory).
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef HW_MISC_SPRD_EFUSE_H
#define HW_MISC_SPRD_EFUSE_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_SPRD_SEC_EFUSE "sprd-sec-efuse"
OBJECT_DECLARE_SIMPLE_TYPE(SprdSecEfuse, SPRD_SEC_EFUSE)

/*
 * Private path from the fuses to the cryptographic engine: software cannot read
 * the hardware unique key. Returns false while the key was never programmed.
 */
bool sprd_efuse_get_key(SprdSecEfuse *s, unsigned byte_offset, uint8_t *key,
                        unsigned len);

/* The engine burns a random hardware unique key (TrustOS efuse_huk_program). */
bool sprd_efuse_burn_huk(SprdSecEfuse *s, const uint8_t *key);

#endif
