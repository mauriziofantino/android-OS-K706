/*
 * K706 NEXT A10_EMU_KVM_GICV3: layout of the bare-metal NISV check at the k706 kernel entry (testbench only).
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
ENTRY(_start)
SECTIONS
{
    . = 0x80080000;
    .text : { KEEP(*(.text.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) }
    .data : { *(.data .data.*) }
    .bss : { *(.bss .bss.*) *(COMMON) }
    /DISCARD/ : { *(.comment) *(.note .note.*) *(.eh_frame .eh_frame_hdr) }
}
