// K706 virtual secure monitor (VSM) for QEMU "virt,secure=on".
//
// Authored for the K706 NEXT testbench; this is NOT the original UNISOC secure monitor
// (sml/BL31). It provides the minimum EL3 services the unmodified stock Linux 4.14.133
// kernel requests through SMC, and makes every request observable:
//   * EL3 bring-up of the non-secure world (SCR_EL3, CPTR_EL3, GICv3 Group-1NS routing),
//   * PSCI 1.0 subset over the SMC conduit (VERSION, FEATURES, CPU_ON/OFF, AFFINITY_INFO,
//     MIGRATE_INFO_TYPE, SYSTEM_OFF/RESET through the secure PL061 -> gpio-pwr, pin 0 off, pin 1 reset),
//   * every other function ID (UNISOC SiP, OEM, Trusted OS, SMCCC arch) answers the
//     architectural SMC_UNK (-1) and is logged; no vendor success is fabricated.
// Every SMC is printed on the secure PL011 as one "VSM ..." line (request and result).
// The parameter block at offset 0x40 (layout K706VSM2) holds the non-secure entry point, the DTB
// address and the platform description: secure PL011, secure PL061 (gpio-pwr), GICv3 distributor and
// redistributor bases, and the MPIDR shift selecting the CPU number (0: Aff0 as on QEMU virt,
// 8: Aff1 as on the UMS512 DynamIQ cluster). Defaults are the QEMU virt addresses.

        .equ STACKS,        0x0e080000      // secure RAM: 8 x 16 KiB stacks below this
        .equ MAILBOX,       0x0e080000      // secure RAM: 8 x 32-byte CPU records
        .equ LOCK,          0x0e081000
        .equ MAX_CPUS,      8
        .equ SMC_UNK,       -1
        .equ PSCI_INVALID,  -2
        .equ PSCI_ALREADY,  -4
        .equ PSCI_PENDING,  -5

        .text
        .global _start
_start:
        b       reset

        .balign 64
params:                                     // offset 0x40, patched by Emulation/stock.py
        .ascii  "K706VSM2"
ns_entry:
        .quad   0x40080000                  // 0x48
ns_dtb:
        .quad   0x44000000                  // 0x50
uart_base:
        .quad   0x09040000                  // 0x58 secure PL011 (log)
gpio_base:
        .quad   0x090b0000                  // 0x60 secure PL061 -> gpio-pwr (pin 0 off, pin 1 reset)
gicd_base:
        .quad   0x08000000                  // 0x68
gicr_base:
        .quad   0x080a0000                  // 0x70
cpu_shift:
        .quad   0                           // 0x78 MPIDR bit position of the CPU number

reset:
        mrs     x0, mpidr_el1
        bl      cpu_number                  // x19 = CPU number
        cmp     x19, #MAX_CPUS
        b.hs    park
        ldr     x2, =STACKS
        lsl     x3, x19, #14
        sub     x2, x2, x3
        mov     sp, x2
        adr     x0, vectors
        msr     vbar_el3, x0
        msr     cptr_el3, xzr
        msr     mdcr_el3, xzr
        mov     x0, #((1 << 10) | (1 << 5) | (1 << 4) | 1)     // RW, RES1, NS; SMC enabled
        msr     scr_el3, x0
        mov     x0, #0xf                    // ICC_SRE_EL3: SRE, DFB, DIB, Enable
        msr     S3_6_C12_C12_5, x0
        isb
        bl      gic_redistributor
        mov     x0, #1                      // ICC_IGRPEN1_EL3: Group-1 NS enable
        msr     S3_6_C12_C12_7, x0
        isb
        cbnz    x19, secondary

        ldr     x0, =LOCK
        str     wzr, [x0]
        ldr     x0, =MAILBOX
        mov     x1, #(MAX_CPUS * 4)
1:      str     xzr, [x0], #8
        subs    x1, x1, #1
        b.ne    1b
        dsb     sy
        bl      uart_init
        bl      gic_distributor
        adr     x0, banner
        bl      puts
        ldr     x0, ns_entry
        bl      hex64
        adr     x0, dtb_text
        bl      puts
        ldr     x0, ns_dtb
        bl      hex64
        bl      newline
        bl      record_self_on
        ldr     x1, ns_entry
        ldr     x0, ns_dtb
        b       enter_ns

secondary:
        bl      mailbox_of_self             // x0 = record
1:      wfe
        ldr     x1, [x0]
        cmp     x1, #1
        b.ne    1b
        ldr     x1, [x0, #8]                // entry
        ldr     x2, [x0, #16]               // context id
        mov     x3, #2
        str     x3, [x0]
        dsb     sy
        mov     x0, x2
        b       enter_ns

// x1 = entry, x0 = first argument (DTB or PSCI context id)
enter_ns:
        ldr     x2, =0x30d00800             // SCTLR_EL1 RES1 bits, MMU and caches off
        msr     sctlr_el1, x2
        msr     elr_el3, x1
        mov     x2, #0x3c5                  // EL1h, DAIF masked
        msr     spsr_el3, x2
        mov     x1, xzr
        mov     x2, xzr
        mov     x3, xzr
        isb
        eret

park:
        wfi
        b       park

record_self_on:
        mov     x9, x30
        bl      mailbox_of_self
        mov     x1, #2
        str     x1, [x0]
        mov     x30, x9
        ret

mailbox_of_self:
        ldr     x0, =MAILBOX
        add     x0, x0, x19, lsl #5
        ret

// ---------------------------------------------------------------- GICv3
gic_redistributor:
        ldr     x0, gicr_base
        add     x0, x0, x19, lsl #17        // 128 KiB per redistributor
        ldr     w1, [x0, #0x14]             // GICR_WAKER
        bic     w1, w1, #2                  // ProcessorSleep = 0
        str     w1, [x0, #0x14]
1:      ldr     w1, [x0, #0x14]
        tbnz    w1, #2, 1b                  // ChildrenAsleep
        add     x0, x0, #0x10000            // SGI_base
        mov     w1, #-1
        str     w1, [x0, #0x80]             // GICR_IGROUPR0: Group 1
        str     wzr, [x0, #0xd00]           // GICR_IGRPMODR0: non-secure
        ret

gic_distributor:
        mov     x9, x30
        ldr     x0, gicd_base
        mov     w1, #0x30                   // ARE_S | ARE_NS
        str     w1, [x0]
        bl      gicd_wait
        ldr     w2, [x0, #4]                // GICD_TYPER
        and     w2, w2, #0x1f               // ITLinesNumber
        mov     w3, #1
        mov     w4, #-1
1:      cmp     w3, w2
        b.hi    2f
        add     x5, x0, x3, lsl #2
        str     w4, [x5, #0x80]             // GICD_IGROUPRn
        str     wzr, [x5, #0xd00]           // GICD_IGRPMODRn
        add     w3, w3, #1
        b       1b
2:      mov     w1, #0x32                   // ARE_S | ARE_NS | EnableGrp1NS
        str     w1, [x0]
        bl      gicd_wait
        mov     x30, x9
        ret
gicd_wait:
        ldr     w1, [x0]
        tbnz    w1, #31, gicd_wait          // RWP
        ret

// ---------------------------------------------------------------- secure PL011
uart_init:
        ldr     x0, uart_base
        mov     w1, #0x70                   // LCR_H: 8 bits, FIFO
        str     w1, [x0, #0x2c]
        mov     w1, #0x301                  // CR: UARTEN | TXE | RXE
        str     w1, [x0, #0x30]
        ret

putc:                                       // w0 = character; clobbers x10, x11
        ldr     x10, uart_base
1:      ldr     w11, [x10, #0x18]           // FR
        tbnz    w11, #5, 1b                 // TXFF
        str     w0, [x10]
        ret

puts:                                       // x0 = NUL-terminated string; clobbers x0, x10-x13
        mov     x12, x30
        mov     x13, x0
1:      ldrb    w0, [x13], #1
        cbz     w0, 2f
        bl      putc
        b       1b
2:      mov     x30, x12
        ret

hex64:                                      // x0 = value; clobbers x0, x10-x15
        mov     x14, x30
        mov     x15, x0
        mov     x13, #60
1:      lsr     x0, x15, x13
        and     x0, x0, #0xf
        cmp     x0, #10
        add     x11, x0, #'0'
        add     x0, x0, #('a' - 10)
        csel    x0, x11, x0, lo
        bl      putc
        subs    x13, x13, #4
        b.pl    1b
        mov     x30, x14
        ret

newline:
        mov     x14, x30
        mov     w0, #'\n'
        bl      putc
        mov     x30, x14
        ret

lock:
        ldr     x10, =LOCK
        mov     w11, #1
        sevl
1:      wfe
        ldaxr   w12, [x10]
        cbnz    w12, 1b
        stxr    w12, w11, [x10]
        cbnz    w12, 1b
        ret

unlock:
        ldr     x10, =LOCK
        stlr    wzr, [x10]
        sev
        ret

// ---------------------------------------------------------------- exception vectors
        .balign 2048
vectors:
        .balign 0x80                        // current EL, SP_EL0
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80                        // current EL, SP_ELx
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80                        // lower EL, AArch64: synchronous
        b       smc_entry
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80                        // lower EL, AArch32
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected
        .balign 0x80
        b       unexpected

unexpected:
        bl      lock
        adr     x0, fault_text
        bl      puts
        mrs     x0, esr_el3
        bl      hex64
        adr     x0, elr_text
        bl      puts
        mrs     x0, elr_el3
        bl      hex64
        adr     x0, far_text
        bl      puts
        mrs     x0, far_el3
        bl      hex64
        bl      newline
        bl      unlock
        b       park

smc_entry:
        stp     x4, x5, [sp, #-16]!
        stp     x6, x7, [sp, #-16]!
        stp     x8, x9, [sp, #-16]!
        stp     x10, x11, [sp, #-16]!
        stp     x12, x13, [sp, #-16]!
        stp     x14, x15, [sp, #-16]!
        stp     x16, x17, [sp, #-16]!
        stp     x18, x19, [sp, #-16]!
        stp     x20, x21, [sp, #-16]!
        stp     x22, x23, [sp, #-16]!
        stp     x24, x25, [sp, #-16]!
        stp     x26, x27, [sp, #-16]!
        stp     x28, x29, [sp, #-16]!
        str     x30, [sp, #-16]!
        mrs     x4, esr_el3
        lsr     x4, x4, #26
        cmp     x4, #0x17                   // EC = SMC from AArch64
        b.ne    unexpected
        mov     x20, x0                     // function id
        mov     x21, x1
        mov     x22, x2
        mov     x23, x3
        mrs     x0, mpidr_el1
        bl      cpu_number
        bl      dispatch                    // x0/x1 results, x24 = label
        mov     x25, x0
        mov     x26, x1
        bl      lock
        bl      print_call
        adr     x0, ret_text
        bl      puts
        mov     x0, x25
        bl      hex64
        mov     w0, #' '
        bl      putc
        mov     x0, x24
        bl      puts
        bl      newline
        bl      unlock
        mov     x0, x25
        mov     x1, x26
        mov     x2, xzr
        mov     x3, xzr
        ldr     x30, [sp], #16
        ldp     x28, x29, [sp], #16
        ldp     x26, x27, [sp], #16
        ldp     x24, x25, [sp], #16
        ldp     x22, x23, [sp], #16
        ldp     x20, x21, [sp], #16
        ldp     x18, x19, [sp], #16
        ldp     x16, x17, [sp], #16
        ldp     x14, x15, [sp], #16
        ldp     x12, x13, [sp], #16
        ldp     x10, x11, [sp], #16
        ldp     x8, x9, [sp], #16
        ldp     x6, x7, [sp], #16
        ldp     x4, x5, [sp], #16
        eret

print_call:                                 // caller holds the lock; clobbers x0, x10-x16
        mov     x16, x30
        adr     x0, call_text
        bl      puts
        add     x0, x19, #'0'
        bl      putc
        adr     x0, fid_text
        bl      puts
        mov     x0, x20
        bl      hex64
        adr     x0, a1_text
        bl      puts
        mov     x0, x21
        bl      hex64
        adr     x0, a2_text
        bl      puts
        mov     x0, x22
        bl      hex64
        adr     x0, a3_text
        bl      puts
        mov     x0, x23
        bl      hex64
        mov     x30, x16
        ret

// x20 = function id, x21..x23 = arguments; returns x0/x1 and x24 = label
dispatch:
        mov     x1, xzr
        mov     w9, w20
        ldr     w10, =0x84000000            // PSCI_VERSION
        cmp     w9, w10
        b.eq    psci_version
        ldr     w10, =0x8400000a            // PSCI_FEATURES
        cmp     w9, w10
        b.eq    psci_features
        ldr     w10, =0x84000006            // MIGRATE_INFO_TYPE
        cmp     w9, w10
        b.eq    psci_migrate_info
        ldr     w10, =0x84000008            // SYSTEM_OFF
        cmp     w9, w10
        b.eq    psci_off
        ldr     w10, =0x84000009            // SYSTEM_RESET
        cmp     w9, w10
        b.eq    psci_reset
        ldr     w10, =0xc4000003            // CPU_ON (64)
        cmp     w9, w10
        b.eq    psci_cpu_on
        ldr     w10, =0x84000003            // CPU_ON (32)
        cmp     w9, w10
        b.eq    psci_cpu_on
        ldr     w10, =0x84000002            // CPU_OFF
        cmp     w9, w10
        b.eq    psci_cpu_off
        ldr     w10, =0xc4000004            // AFFINITY_INFO (64)
        cmp     w9, w10
        b.eq    psci_affinity
        ldr     w10, =0x84000004            // AFFINITY_INFO (32)
        cmp     w9, w10
        b.eq    psci_affinity
        mov     x0, #SMC_UNK
        ubfx    w10, w9, #24, #6            // owning entity number
        cmp     w10, #2
        b.eq    1f
        cmp     w10, #4
        b.eq    2f
        adr     x24, other_label
        ret
1:      adr     x24, sip_label
        ret
2:      adr     x24, std_label
        ret

psci_version:
        mov     x0, #0x10000                // PSCI 1.0
        adr     x24, psci_label
        ret

psci_features:
        adr     x24, psci_label
        mov     x0, xzr
        mov     w9, w21
        adr     x10, psci_supported
1:      ldr     w11, [x10], #4
        cbz     w11, 2f
        cmp     w11, w9
        b.eq    3f
        b       1b
2:      mov     x0, #SMC_UNK
3:      ret

psci_migrate_info:
        mov     x0, #2                      // no Trusted OS requiring migration
        adr     x24, psci_label
        ret

psci_off:
        mov     w17, #0x01                  // pin 0 -> gpio-pwr "shutdown" (QEMU SECURE_GPIO_POWEROFF)
        b       gpio_power
psci_reset:
        mov     w17, #0x02                  // pin 1 -> gpio-pwr "reset" (QEMU SECURE_GPIO_RESET)
gpio_power:
        bl      lock
        bl      print_call
        adr     x0, power_text
        bl      puts
        bl      unlock
        ldr     x10, gpio_base
        mov     w12, #0x03
        str     w12, [x10, #0x400]          // GPIODIR: pins 0 and 1 output
        lsl     w12, w17, #2
        add     x12, x10, x12
        str     w17, [x12]                  // GPIODATA[mask] = pin
        b       park

target_index:                               // x21 = MPIDR -> x9 = CPU number
        ldr     x10, cpu_shift
        lsr     x9, x21, x10
        and     x9, x9, #0xff
        ret

cpu_number:                                 // x0 = MPIDR -> x19 = CPU number; clobbers x1
        ldr     x1, cpu_shift
        lsr     x19, x0, x1
        and     x19, x19, #0xff
        ret

psci_cpu_on:
        adr     x24, psci_label
        mov     x15, x30
        bl      target_index
        mov     x30, x15
        mov     x0, #PSCI_INVALID
        cmp     x9, #MAX_CPUS
        b.hs    9f
        ldr     x10, =MAILBOX
        add     x10, x10, x9, lsl #5
        ldr     x11, [x10]
        mov     x0, #PSCI_ALREADY
        cmp     x11, #2
        b.eq    9f
        mov     x0, #PSCI_PENDING
        cmp     x11, #1
        b.eq    9f
        str     x22, [x10, #8]
        str     x23, [x10, #16]
        dsb     sy
        mov     x11, #1
        str     x11, [x10]
        dsb     sy
        sev
        mov     x0, xzr
9:      ret

psci_affinity:
        adr     x24, psci_label
        mov     x15, x30
        bl      target_index
        mov     x30, x15
        mov     x0, #PSCI_INVALID
        cmp     x9, #MAX_CPUS
        b.hs    9f
        ldr     x10, =MAILBOX
        add     x10, x10, x9, lsl #5
        ldr     x11, [x10]
        mov     x0, #1                      // OFF
        cmp     x11, #2
        csel    x0, xzr, x0, eq             // ON
        cmp     x11, #1
        mov     x12, #2
        csel    x0, x12, x0, eq             // ON_PENDING
9:      ret

psci_cpu_off:
        bl      lock
        bl      print_call
        adr     x0, cpu_off_text
        bl      puts
        bl      unlock
        ldr     x10, =MAILBOX
        add     x10, x10, x19, lsl #5
        str     xzr, [x10]
        dsb     sy
        ldr     x2, =STACKS
        lsl     x3, x19, #14
        sub     x2, x2, x3
        mov     sp, x2
        b       secondary

        .balign 4
psci_supported:
        .word   0x84000000, 0x8400000a, 0x84000006, 0x84000008, 0x84000009
        .word   0xc4000003, 0x84000003, 0x84000002, 0xc4000004, 0x84000004, 0

banner:       .asciz "VSM K706 virtual secure monitor v2 (authored; not UNISOC sml) entry="
dtb_text:     .asciz " dtb="
call_text:    .asciz "VSM smc cpu"
fid_text:     .asciz " fid="
a1_text:      .asciz " x1="
a2_text:      .asciz " x2="
a3_text:      .asciz " x3="
ret_text:     .asciz " -> "
psci_label:   .asciz "psci"
sip_label:    .asciz "sip-unmodelled"
std_label:    .asciz "std-unmodelled"
other_label:  .asciz "unmodelled"
power_text:   .asciz " -> system power request via secure gpio-pwr\n"
cpu_off_text: .asciz " -> cpu parked (PSCI CPU_OFF)\n"
fault_text:   .asciz "VSM unexpected exception esr="
elr_text:     .asciz " elr="
far_text:     .asciz " far="
        .balign 8
        .ltorg
