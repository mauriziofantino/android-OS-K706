/*
 * K706 NEXT original boot-chain laboratory: fallback for MMIO without a model.
 *
 * With -machine k706,chain=on,scout=on this region answers every address that no
 * other device claims: 32-bit storage, zero at reset, with each new access logged
 * together with the guest PC. It shows what the original firmware needs next.
 * "scout-force" adds read values for a run: addr=value fixes a word, addr|bits
 * sets bits and addr^bits alternates them. Those are guesses under test.
 *
 * Nothing seen through this region is evidence of hardware behaviour. Without
 * scout=on the region does not exist and an unknown access is a bus error.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "migration/vmstate.h"
#include "qapi/error.h"
#include "accel/tcg/cpu-loop.h"
#include "hw/core/cpu.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "qemu/cutils.h"
#include "qemu/log.h"
#include "qemu/module.h"

#define TYPE_K706_SCOUT "k706-scout"
OBJECT_DECLARE_SIMPLE_TYPE(K706Scout, K706_SCOUT)

#define SCOUT_SIZE      0x80000000ULL   /* everything below DRAM */
#define SCOUT_LINES     400000
#define SCOUT_POLL      2000

typedef struct ScoutWord {
    uint32_t value;
    uint32_t fixed;
    uint32_t set_bits;
    uint32_t toggle_bits;
    uint32_t repeats;
    uint32_t last;
    uint64_t last_pc;
    bool has_fixed;
    bool phase;
    bool last_write;
} ScoutWord;

struct K706Scout {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    GHashTable *words;
    char *force;
    uint32_t lines;
};

static ScoutWord *scout_word(K706Scout *s, hwaddr addr)
{
    gpointer key = GUINT_TO_POINTER((guint)(addr & ~3ULL));
    ScoutWord *word = g_hash_table_lookup(s->words, key);

    if (!word) {
        word = g_new0(ScoutWord, 1);
        g_hash_table_insert(s->words, key, word);
    }
    return word;
}

/* Guest PC of the access being served; read-only, the CPU state is untouched. */
static uint64_t scout_pc(void)
{
    CPUState *cs = current_cpu;
    uint64_t data[8] = { 0 };

    if (!cs || !cs->mem_io_pc || !cpu_unwind_state_data(cs, cs->mem_io_pc, data)) {
        return 0;
    }
    return (cs->cc->get_pc(cs) & ~0xfffULL) | (data[0] & 0xfff);
}

static void scout_log(K706Scout *s, ScoutWord *word, bool write, hwaddr addr,
                      uint32_t value)
{
    uint64_t pc = scout_pc();

    if (word->last_pc == pc && word->last_write == write && word->last == value) {
        if (++word->repeats == SCOUT_POLL) {
            qemu_log("SCOUT POLL 0x%08x = %08x pc=%" PRIx64 "\n",
                     (unsigned)addr, value, pc);
        }
        return;
    }
    word->last_pc = pc;
    word->last_write = write;
    word->last = value;
    word->repeats = 0;
    if (s->lines < SCOUT_LINES) {
        s->lines++;
        qemu_log("SCOUT %c 0x%08x %08x pc=%" PRIx64 "\n", write ? 'W' : 'R',
                 (unsigned)addr, value, pc);
    }
}

static uint64_t scout_read(void *opaque, hwaddr addr, unsigned size)
{
    K706Scout *s = opaque;
    ScoutWord *word = scout_word(s, addr);
    uint32_t value = word->has_fixed ? word->fixed : word->value | word->set_bits;

    if (word->toggle_bits) {
        word->phase = !word->phase;
        value = word->phase ? value | word->toggle_bits : value & ~word->toggle_bits;
    }
    scout_log(s, word, false, addr & ~3ULL, value);
    return value >> ((addr & 3) * 8);
}

static void scout_write(void *opaque, hwaddr addr, uint64_t data, unsigned size)
{
    K706Scout *s = opaque;
    ScoutWord *word = scout_word(s, addr);
    unsigned shift = (addr & 3) * 8;
    uint32_t lanes = size >= 4 ? UINT32_MAX : ((1u << (size * 8)) - 1) << shift;

    word->value = (word->value & ~lanes) | (((uint32_t)data << shift) & lanes);
    scout_log(s, word, true, addr & ~3ULL, word->value);
}

static const MemoryRegionOps scout_ops = {
    .read = scout_read,
    .write = scout_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 8, .unaligned = true },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static void scout_realize(DeviceState *dev, Error **errp)
{
    K706Scout *s = K706_SCOUT(dev);
    g_auto(GStrv) items = g_strsplit(s->force ? s->force : "", ":", -1);

    s->words = g_hash_table_new_full(NULL, NULL, NULL, g_free);
    for (unsigned i = 0; items[i] && items[i][0]; i++) {
        const char *end;
        uint64_t addr, value;
        ScoutWord *word;

        if (qemu_strtou64(items[i], &end, 0, &addr) || !strchr("=|^", *end) || !*end ||
            qemu_strtou64(end + 1, NULL, 0, &value) || addr >= SCOUT_SIZE ||
            (addr & 3) || value > UINT32_MAX) {
            error_setg(errp, "Invalid scout-force entry '%s'", items[i]);
            return;
        }
        word = scout_word(s, addr);
        if (*end == '=') {
            word->fixed = value;
            word->has_fixed = true;
        } else if (*end == '|') {
            word->set_bits |= value;
        } else {
            word->toggle_bits |= value;
        }
        qemu_log("SCOUT FORCE %s\n", items[i]);
    }
    memory_region_init_io(&s->iomem, OBJECT(dev), &scout_ops, s, TYPE_K706_SCOUT, SCOUT_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
}

/* A run with the scout is a survey, never a state to keep. */
static const VMStateDescription vmstate_scout = {
    .name = TYPE_K706_SCOUT,
    .unmigratable = 1,
};

static const Property scout_properties[] = {
    DEFINE_PROP_STRING("force", K706Scout, force),
};

static void scout_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = scout_realize;
    dc->vmsd = &vmstate_scout;
    dc->desc = "K706 boot-chain laboratory: logged storage for unknown MMIO";
    device_class_set_props(dc, scout_properties);
}

static const TypeInfo scout_info = {
    .name = TYPE_K706_SCOUT,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K706Scout),
    .class_init = scout_class_init,
};

static void scout_register_types(void)
{
    type_register_static(&scout_info);
}

type_init(scout_register_types)
