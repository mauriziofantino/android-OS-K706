/*
 * K706 NEXT A10_EMU_KVM_GICV3: bare-metal check of QEMU patch 0008 under KVM - testbench only.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Runs at EL1 with the MMU off on one vCPU of -machine k706,el3=off,pmic-reset=on (Tests/kvm_nisv.py). It
 * executes load/store pair instructions on device registers. A pair has no instruction syndrome, so KVM
 * exits with KVM_EXIT_ARM_NISV and patch 0008 emulates it: STP, LDP, LDPSW, STNP and LDNP on general
 * registers, 32 and 64 bits, signed offset, pre- and post-index with writeback, XZR and SP. Each result is
 * read back with single-register accesses, which KVM decodes itself. A 64-bit pair to a device that takes
 * 32-bit accesses only is split by QEMU's memory core, low word first, as any MMIO access of QEMU is. The
 * other NISV accesses must end in a synchronous external abort: a pair to an address without a device, a
 * pair crossing a 4 KiB page and a SIMD&FP store. The vector table below records them (x25..x28) and steps
 * over the instruction. Pairs to RAM never leave the guest.
 *
 * Registers used: DPU layer 7 (0x20300180..0x203001af, plain storage while the DPU is not running), the
 * word before the GSP block (0x20300ffc), plain ADI controller storage (0x32100100.., 32-bit accesses only)
 * and 0x50000000, where the k706 machine has no device.
 * Output: one line per case on UART1, then "K706-NISV-TEST PASS n/n" or "K706-NISV-TEST FAIL k/n", then
 * PSCI SYSTEM_OFF. Build with -ffixed-x25 -ffixed-x26 -ffixed-x27 -ffixed-x28 (k706_nisv_test.ld).
 */

typedef unsigned long u64;
typedef unsigned int u32;

#define UART1_TXD 0x70100000UL
#define DPU 0x20300000UL
#define LAYER7 (DPU + 0x180)                /* 48 bytes, 16-byte aligned */
#define PAGE_END (DPU + 0xffc)              /* last word of the DPU's first 4 KiB page */
#define ADI_STORE (0x32100000UL + 0x100)    /* ADI controller storage, 4-byte accesses only */
#define NO_DEVICE 0x50000000UL              /* unassigned in the k706 machine */
#define PSCI_SYSTEM_OFF 0x84000008UL

static unsigned passed, failed;

static void uart_put(char c)
{
    __asm__ volatile("str %w0, [%1]" : : "r"((u32)(unsigned char)c), "r"(UART1_TXD) : "memory");
}

static void puts_(const char *s)
{
    while (*s) {
        if (*s == '\n') {
            uart_put('\r');
        }
        uart_put(*s++);
    }
}

static void put_hex(u64 value)
{
    int shift;
    puts_("0x");
    for (shift = 60; shift >= 0; shift -= 4) {
        uart_put("0123456789abcdef"[(value >> shift) & 15]);
    }
}

static void w32(u64 address, u32 value)
{
    __asm__ volatile("str %w0, [%1]" : : "r"(value), "r"(address) : "memory");
}

static u32 r32(u64 address)
{
    u32 value;
    __asm__ volatile("ldr %w0, [%1]" : "=r"(value) : "r"(address) : "memory");
    return value;
}

/* Exception records of the vector table: x25 count, x26 ELR, x27 FAR, x28 ESR. */
static u64 abort_count(void)
{
    u64 v;
    __asm__ volatile("mov %0, x25" : "=r"(v));
    return v;
}

static u64 abort_elr(void)
{
    u64 v;
    __asm__ volatile("mov %0, x26" : "=r"(v));
    return v;
}

static u64 abort_far(void)
{
    u64 v;
    __asm__ volatile("mov %0, x27" : "=r"(v));
    return v;
}

static u64 abort_esr(void)
{
    u64 v;
    __asm__ volatile("mov %0, x28" : "=r"(v));
    return v;
}

static void result(const char *name, int ok, u64 got, u64 want)
{
    puts_(name);
    if (ok) {
        passed++;
        puts_(" PASS\n");
    } else {
        failed++;
        puts_(" FAIL got=");
        put_hex(got);
        puts_(" want=");
        put_hex(want);
        puts_("\n");
    }
}

/* One synchronous external abort at `pc` (EC 0x25 data abort from EL1, DFSC 0x10), nothing else. */
static void expect_abort(const char *name, u64 before, u64 pc, int unchanged)
{
    u64 esr = abort_esr();
    int ok = abort_count() == before + 1 && abort_elr() == pc && (esr >> 26) == 0x25 && (esr & 0x3f) == 0x10 &&
             unchanged;
    result(name, ok, esr, (0x25UL << 26) | 0x10);
    puts_("    elr=");
    put_hex(abort_elr());
    puts_(" far=");
    put_hex(abort_far());
    puts_(" esr=");
    put_hex(esr);
    puts_(unchanged ? " registers unchanged\n" : " REGISTERS CHANGED\n");
}

static void test_pairs(void)
{
    u64 base, x0, x1, pc, before;
    u32 a = 0x11223344, b = 0x55667788;
    u64 lo = 0x0123456789abcdefUL, hi = 0xfedcba9876543210UL;

    /* STP W, signed offset: two 32-bit writes in order. */
    __asm__ volatile("stp %w1, %w2, [%0, #8]" : : "r"(LAYER7), "r"(a), "r"(b) : "memory");
    result("T01 stp w offset", r32(LAYER7 + 8) == a && r32(LAYER7 + 12) == b,
           ((u64)r32(LAYER7 + 12) << 32) | r32(LAYER7 + 8), ((u64)b << 32) | a);

    /* LDP W, signed offset: zero-extended into the X registers (garbage above bit 31 before). */
    w32(LAYER7 + 16, 0xa1a2a3a4);
    w32(LAYER7 + 20, 0xb1b2b3b4);
    x0 = 0xdeadbeefdeadbeefUL;
    x1 = 0xdeadbeefdeadbeefUL;
    __asm__ volatile("ldp %w0, %w1, [%2, #16]" : "+r"(x0), "+r"(x1) : "r"(LAYER7) : "memory");
    result("T02 ldp w offset", x0 == 0xa1a2a3a4UL && x1 == 0xb1b2b3b4UL, x0, 0xa1a2a3a4UL);

    /* STP X: each 64-bit write reaches the 32-bit register file low word first. */
    __asm__ volatile("stp %1, %2, [%0, #24]" : : "r"(LAYER7), "r"(lo), "r"(hi) : "memory");
    result("T03 stp x offset", r32(LAYER7 + 24) == (u32)lo && r32(LAYER7 + 28) == (u32)(lo >> 32) &&
           r32(LAYER7 + 32) == (u32)hi && r32(LAYER7 + 36) == (u32)(hi >> 32),
           ((u64)r32(LAYER7 + 28) << 32) | r32(LAYER7 + 24), lo);

    /* LDP X. */
    __asm__ volatile("ldp %0, %1, [%2, #24]" : "=&r"(x0), "=&r"(x1) : "r"(LAYER7) : "memory");
    result("T04 ldp x offset", x0 == lo && x1 == hi, x0, lo);

    /* LDPSW: sign extension of both words. */
    w32(LAYER7, 0x80000001);
    w32(LAYER7 + 4, 0x7ffffffe);
    __asm__ volatile("ldpsw %0, %1, [%2]" : "=&r"(x0), "=&r"(x1) : "r"(LAYER7) : "memory");
    result("T05 ldpsw", x0 == 0xffffffff80000001UL && x1 == 0x7ffffffeUL, x0, 0xffffffff80000001UL);

    /* STP W pre-index: base written back before the next instruction. */
    base = LAYER7;
    __asm__ volatile("stp %w1, %w2, [%0, #8]!" : "+r"(base) : "r"(b), "r"(a) : "memory");
    result("T06 stp w pre-index", base == LAYER7 + 8 && r32(LAYER7 + 8) == b && r32(LAYER7 + 12) == a, base,
           LAYER7 + 8);

    /* LDP W post-index, negative immediate: loads from the old base. */
    base = LAYER7 + 8;
    __asm__ volatile("ldp %w1, %w2, [%0], #-8" : "+r"(base), "=&r"(x0), "=&r"(x1) : : "memory");
    result("T07 ldp w post-index", base == LAYER7 && x0 == b && x1 == a, base, LAYER7);

    /* STP X pre-index, negative immediate. */
    base = LAYER7 + 40;
    __asm__ volatile("stp %1, %2, [%0, #-16]!" : "+r"(base) : "r"(hi), "r"(lo) : "memory");
    result("T08 stp x pre-index", base == LAYER7 + 24 && r32(LAYER7 + 24) == (u32)hi &&
           r32(LAYER7 + 36) == (u32)(lo >> 32), base, LAYER7 + 24);

    /* XZR as a source writes zero; as a destination the value is discarded. */
    __asm__ volatile("stp wzr, %w1, [%0, #8]" : : "r"(LAYER7), "r"(a) : "memory");
    x1 = 0;
    __asm__ volatile("ldp xzr, %0, [%1, #24]" : "=&r"(x1) : "r"(LAYER7) : "memory");
    result("T09 xzr store and load", r32(LAYER7 + 8) == 0 && r32(LAYER7 + 12) == a && x1 == lo, x1, lo);

    /* SP as the base, pre-index store and post-index load (SP 16-byte aligned throughout). */
    {
        u64 r0, r1, after;
        __asm__ volatile("mov x9, sp\n"
                         "mov sp, %[top]\n"
                         "stp %[lo], %[hi], [sp, #-16]!\n"
                         "ldp %[r0], %[r1], [sp], #16\n"
                         "mov %[after], sp\n"
                         "mov sp, x9\n"
                         : [r0] "=&r"(r0), [r1] "=&r"(r1), [after] "=&r"(after)
                         : [top] "r"(LAYER7 + 16), [lo] "r"(lo), [hi] "r"(hi)
                         : "x9", "memory");
        result("T10 sp base with writeback", r0 == lo && r1 == hi && after == LAYER7 + 16 &&
               r32(LAYER7) == (u32)lo && r32(LAYER7 + 12) == (u32)(hi >> 32), after, LAYER7 + 16);
    }

    /* STNP X and LDNP W (non-temporal forms, signed offset). */
    __asm__ volatile("stnp %1, %2, [%0, #24]" : : "r"(LAYER7), "r"(hi), "r"(lo) : "memory");
    __asm__ volatile("ldnp %w0, %w1, [%2, #24]" : "=&r"(x0), "=&r"(x1) : "r"(LAYER7) : "memory");
    result("T11 stnp x and ldnp w", x0 == (u32)hi && x1 == (u32)(hi >> 32) && r32(LAYER7 + 32) == (u32)lo, x0,
           (u32)hi);

    /* A 32-bit-only device takes W pairs. */
    __asm__ volatile("stp %w1, %w2, [%0]" : : "r"(ADI_STORE), "r"(a), "r"(b) : "memory");
    __asm__ volatile("ldp %w0, %w1, [%2]" : "=&r"(x0), "=&r"(x1) : "r"(ADI_STORE) : "memory");
    result("T12 w pair on a 32-bit device", r32(ADI_STORE) == a && r32(ADI_STORE + 4) == b && x0 == a && x1 == b,
           x0, a);

    /* Pairs to RAM are ordinary memory accesses (no exit). */
    {
        u64 buffer[2] __attribute__((aligned(16))) = {0, 0};
        before = abort_count();
        __asm__ volatile("stp %1, %2, [%0]" : : "r"(buffer), "r"(lo), "r"(hi) : "memory");
        __asm__ volatile("ldp %0, %1, [%2]" : "=&r"(x0), "=&r"(x1) : "r"(buffer) : "memory");
        result("T13 pair to RAM", buffer[0] == lo && buffer[1] == hi && x0 == lo && x1 == hi &&
               abort_count() == before, x0, lo);
    }

    /* An X pair on the 32-bit-only device: QEMU splits each 64-bit access, low word first. */
    __asm__ volatile("stp %1, %2, [%0, #8]" : : "r"(ADI_STORE), "r"(lo), "r"(hi) : "memory");
    result("T14 x pair on a 32-bit device", r32(ADI_STORE + 8) == (u32)lo && r32(ADI_STORE + 12) == (u32)(lo >> 32)
           && r32(ADI_STORE + 16) == (u32)hi && r32(ADI_STORE + 20) == (u32)(hi >> 32),
           ((u64)r32(ADI_STORE + 12) << 32) | r32(ADI_STORE + 8), lo);

    /* No device: the bus rejects the first access, the pair is not completed: abort. */
    before = abort_count();
    __asm__ volatile("adr %0, 1f\n1: stp %1, %2, [%3]" : "=&r"(pc) : "r"(lo), "r"(hi), "r"(NO_DEVICE)
                     : "memory");
    expect_abort("T15 pair without a device aborts", before, pc, 1);

    /* A pair crossing a 4 KiB page is not emulated: abort, neither word written. */
    {
        u32 next = r32(PAGE_END + 4);
        w32(PAGE_END, 0x5a5a0005);
        before = abort_count();
        __asm__ volatile("adr %0, 1f\n1: stp %w1, %w2, [%3]" : "=&r"(pc) : "r"(a), "r"(b), "r"(PAGE_END)
                         : "memory");
        expect_abort("T16 pair across a page aborts", before, pc,
                     r32(PAGE_END) == 0x5a5a0005 && r32(PAGE_END + 4) == next);
    }

    /* Not a pair: a SIMD&FP store has no syndrome either and is not emulated. */
    {
        register u64 target __asm__("x10") = LAYER7 + 32;
        w32(LAYER7 + 32, 0x5a5a0006);
        before = abort_count();
        __asm__ volatile("adr %0, 1f\n"
                         "1: .inst 0x3d800140\n"                 /* str q0, [x10] */
                         : "=&r"(pc) : "r"(target) : "memory");
        expect_abort("T17 simd store aborts", before, pc, r32(LAYER7 + 32) == 0x5a5a0006);
    }
}

void k706_main(void)
{
    u64 el;
    passed = 0;
    failed = 0;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    puts_("K706-NISV-TEST start: EL");
    uart_put((char)('0' + ((el >> 2) & 3)));
    puts_(", MMU off, one vCPU\n");
    test_pairs();
    puts_(failed ? "K706-NISV-TEST FAIL " : "K706-NISV-TEST PASS ");
    uart_put((char)('0' + (failed ? failed : passed) / 10));
    uart_put((char)('0' + (failed ? failed : passed) % 10));
    uart_put('/');
    uart_put((char)('0' + (passed + failed) / 10));
    uart_put((char)('0' + (passed + failed) % 10));
    puts_("\n");
}

void k706_unexpected(u64 esr, u64 elr, u64 vector)
{
    puts_("K706-NISV-TEST FAIL unexpected exception vector=");
    put_hex(vector);
    puts_(" esr=");
    put_hex(esr);
    puts_(" elr=");
    put_hex(elr);
    puts_("\n");
}

__asm__(".pushsection .text.boot, \"ax\"\n"
        ".global _start\n"
        "_start:\n"
        "    msr daifset, #0xf\n"
        "    ldr x0, =0x80080000\n"             /* stack below the image */
        "    mov sp, x0\n"
        "    mov x0, #(3 << 20)\n"              /* CPACR_EL1.FPEN: SIMD&FP at EL1 (case T17) */
        "    msr cpacr_el1, x0\n"
        "    adr x0, k706_vectors\n"
        "    msr vbar_el1, x0\n"
        "    isb\n"
        "    mov x25, xzr\n"
        "    mov x26, xzr\n"
        "    mov x27, xzr\n"
        "    mov x28, xzr\n"
        "    bl k706_main\n"
        "k706_off:\n"
        "    ldr x0, =0x84000008\n"             /* PSCI SYSTEM_OFF over HVC */
        "    hvc #0\n"
        "1:  wfi\n"
        "    b 1b\n"
        "    .ltorg\n"
        /* Synchronous exception from EL1: record it and step over the instruction. */
        "k706_sync:\n"
        "    mrs x28, esr_el1\n"
        "    mrs x27, far_el1\n"
        "    mrs x26, elr_el1\n"
        "    add x25, x25, #1\n"
        "    add x26, x26, #4\n"
        "    msr elr_el1, x26\n"
        "    sub x26, x26, #4\n"
        "    eret\n"
        "k706_other:\n"
        "    mrs x0, esr_el1\n"
        "    mrs x1, elr_el1\n"
        "    bl k706_unexpected\n"
        "    b k706_off\n"
        ".balign 2048\n"
        "k706_vectors:\n"
        "    b k706_sync\n"                     /* 0x000 current EL, SP0: synchronous */
        ".balign 128\n    mov x2, #0x080\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x100\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x180\n    b k706_other\n"
        ".balign 128\n    b k706_sync\n"        /* 0x200 current EL, SPx: synchronous */
        ".balign 128\n    mov x2, #0x280\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x300\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x380\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x400\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x480\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x500\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x580\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x600\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x680\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x700\n    b k706_other\n"
        ".balign 128\n    mov x2, #0x780\n    b k706_other\n"
        ".popsection\n");
