/* SPDX-License-Identifier: GPL-2.0-or-later
 * P3.5: private Windows TCG diagnostic build only. Included in a disposable
 * translate-a64.c, never linked into the baseline. No writes to guest memory,
 * register changes, GDB stops, UART injection or I/O on the measurement path.
 * The builder generates the labels, PC/opcode matches and RAM locations from
 * the local 4.14 acquisition; those generated files must never be published.
 */
#include "qemu/timer.h"
#include "system/address-spaces.h"
#include "tcg/helper-info.h"
#include "exec/helper-head.h.inc"
#include "p42-sites.h"

typedef struct P42Event {
    int64_t ns;
    unsigned tag, cpu, period, bad;
    uint64_t value, offset, hz;
    uint64_t cd[11], tk[16], sources[4], fast[15], boot_offset;
} P42Event;

static P42Event p42_events[1024];
static unsigned p42_used;
static unsigned p42_active;

static P42Event *p42_slot(unsigned tag, int64_t now)
{
    unsigned n = qatomic_fetch_inc(&p42_used);
    if (n >= ARRAY_SIZE(p42_events)) {
        return NULL;
    }
    P42Event *e = &p42_events[n];
    e->tag = tag;
    e->ns = now;
    return e;
}

static unsigned p42_read(uint64_t where, void *to, size_t len)
{
    /* Only the fixed, validated kernel Image in DDR. Never follow pointers. */
    return address_space_read(&address_space_memory, where,
                              MEMTXATTRS_UNSPECIFIED, to, len) != MEMTX_OK;
}

static void p42_calibrate(P42Event *e)
{
    uint32_t seq, latch, fast_seq;
    e->bad |= p42_read(P42_CD, e->cd, sizeof(e->cd));
    e->bad |= p42_read(P42_TK, e->tk, sizeof(e->tk));
    e->bad |= p42_read(P42_FAST, e->fast, sizeof(e->fast));
    e->bad |= p42_read(P42_TK + 0xa0, &e->boot_offset, 8);
    e->bad |= p42_read(P42_ARCH, &e->sources[0], 8);
    e->bad |= p42_read(P42_PRINT, &e->sources[1], 8);
    e->bad |= p42_read(P42_BASE, &e->sources[2], 8);
    e->bad |= p42_read(P42_CS, &e->sources[3], 8);
    e->bad |= p42_read(P42_TK, &seq, sizeof(seq));
    e->bad |= p42_read(P42_CD, &latch, sizeof(latch));
    e->bad |= p42_read(P42_FAST, &fast_seq, sizeof(fast_seq));
    if (e->bad || fast_seq != (uint32_t)e->fast[0] ||
        seq != (uint32_t)e->tk[0] || (seq & 1) ||
        latch != (uint32_t)e->cd[0]) {
        e->bad = 1;
    }
}

void p42_sector(unsigned done, int64_t when, uint64_t pair);
void p42_sector(unsigned done, int64_t when, uint64_t pair)
{
    P42Event *e = p42_slot(done ? P42_IO_END : P42_IO_BEGIN, when);
    if (e) {
        e->value = pair;
    }
}

static void p42_tick(CPUARMState *env, uint32_t tag)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    P42Event *e;
    if (tag == P42_LOAD || tag == P42_LOADED) {
        /* Only the two get_seconds calls selected by their link register. */
        uint16_t lr = env->xregs[30];
        if (lr == P42_MLR) {
            tag = tag == P42_LOAD ? P42_M_READ : P42_M_VALUE;
        } else if (lr == P42_WLR) {
            tag = tag == P42_LOAD ? P42_W_READ : P42_W_VALUE;
        } else {
            return;
        }
    }
    if (tag == P42_REC_CALL || tag == P42_MOUNT_CALL) {
        qatomic_inc(&p42_active);
    } else if (tag == P42_LOG_CALL || tag == P42_LOG_VALUE ||
               tag == P42_LOG_COUNT || tag == P42_LOG_MONO) {
        if (!qatomic_read(&p42_active)) {
            return;
        }
    } else if (tag == P42_REC_RET || tag == P42_MOUNT_RET) {
        qatomic_dec(&p42_active);
    }
    e = p42_slot(tag, now);
    if (!e) {
        return;
    }
    e->cpu = env_cpu(env)->cpu_index;
    e->period = gt_cntfrq_period_ns(env_archcpu(env));
    e->offset = env->cp15.cntvoff_el2;
    e->hz = env->cp15.c14_cntfrq;
    switch (tag) {
    case P42_M_VALUE:
    case P42_W_VALUE:
    case P42_M_STORE:
    case P42_W_STORE:
    case P42_M_DONE:
    case P42_W_DONE:
    case P42_SYNC_RET:
    case P42_COMMIT_RET:
    case P42_SETUP_RET:
    case P42_LOG_COUNT:
    case P42_LOG_MONO:
    case P42_LOG_VALUE:
        e->value = env->xregs[0];
        break;
    default:
        break;
    }
    if (tag == P42_SETUP_CALL || tag == P42_M_CALL || tag == P42_W_DONE ||
        tag == P42_SYNC_RET || tag == P42_REC_CALL || tag == P42_MOUNT_RET) {
        p42_calibrate(e);
    }
    if (tag == P42_M_READ || tag == P42_W_READ || tag == P42_M_STORE ||
        tag == P42_W_STORE || tag == P42_LOG_CALL) {
        /* Last instruction of the observer before returning to translated code. */
        e->ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    }
}

static TCGHelperInfo p42_info = {
    .func = p42_tick,
    .name = "p42_tick",
    .typemask = dh_typemask(void, 0) | dh_typemask(env, 1) | dh_typemask(i32, 2),
    .flags = TCG_CALL_NO_WG,
};

static void p42_instrument(uint64_t pc, uint32_t insn)
{
    unsigned tag = p42_site(pc, insn);
    if (tag) {
        tcg_gen_call2(p42_tick, &p42_info, NULL, tcgv_ptr_temp(tcg_env),
                      tcgv_i32_temp(tcg_constant_i32(tag)));
    }
}

static void p42_dump(void)
{
    unsigned n = qatomic_read(&p42_used);
    fprintf(stderr, "P42COUNT %u\n", n);
    for (unsigned i = 0; i < MIN(n, ARRAY_SIZE(p42_events)); ++i) {
        const P42Event *e = &p42_events[i];
        fprintf(stderr, "P42 %s %" PRId64 " %u %u %" PRIu64 " %" PRIu64
                " %" PRIu64 " %u", p42_name[e->tag], e->ns, e->cpu,
                e->period, e->offset, e->hz, e->value, e->bad);
        if (e->bad || e->cd[1] || e->cd[2] || e->tk[1]) {
            for (unsigned j = 0; j < ARRAY_SIZE(e->cd); ++j) {
                fprintf(stderr, " %" PRIx64, e->cd[j]);
            }
            for (unsigned j = 0; j < ARRAY_SIZE(e->tk); ++j) {
                fprintf(stderr, " %" PRIx64, e->tk[j]);
            }
            for (unsigned j = 0; j < ARRAY_SIZE(e->sources); ++j) {
                fprintf(stderr, " %" PRIx64, e->sources[j]);
            }
            for (unsigned j = 0; j < ARRAY_SIZE(e->fast); ++j) {
                fprintf(stderr, " %" PRIx64, e->fast[j]);
            }
            fprintf(stderr, " %" PRIx64, e->boot_offset);
        }
        fputc('\n', stderr);
    }
    fflush(stderr);
}

static void __attribute__((constructor)) p42_init(void)
{
    atexit(p42_dump);
}
