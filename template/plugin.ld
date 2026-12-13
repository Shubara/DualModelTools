OUTPUT_FORMAT(elf32-littlearm)
ENTRY(plugin_start)

PHDRS {
    text PT_LOAD FLAGS(5);
    rodata PT_LOAD FLAGS(4);
    data PT_LOAD FLAGS(6);
    dynamic PT_DYNAMIC FLAGS(6);
}

SECTIONS {
    . = 0;
    .text : { KEEP(*(.text.header)) *(.text .text.*) } :text
    .plt : { *(.plt .plt.*) } :text

    . = ALIGN(0x1000);
    .rodata : { *(.rodata .rodata.*) } :rodata
    .hash : { *(.hash) } :rodata
    .dynsym : { *(.dynsym) } :rodata
    .dynstr : { *(.dynstr) } :rodata
    .rel.dyn : { *(.rel.dyn .rel.got .rel.data .rel.data.*) } :rodata
    .rel.plt : { *(.rel.plt) } :rodata

    . = ALIGN(0x1000);
    .data : { *(.data .data.*) } :data
    .got : { *(.got .got.plt) } :data
    .dynamic : { HIDDEN(__dynamic_start = .); *(.dynamic) } :data :dynamic
    .bss (NOLOAD) : {
        HIDDEN(__bss_start = .);
        *(.bss .bss.*)
        HIDDEN(__bss_end = .);
    } :data

    /DISCARD/ : { *(.ARM.exidx* .ARM.extab*) }
}
