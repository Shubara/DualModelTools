.syntax unified
.arm

.section .text.header,"ax"
.global plugin_start
plugin_start:
    .word 0
    .word plugin_mod0 - plugin_start
    .space 0x78

.section .rodata.mod0,"a"
plugin_mod0:
    .ascii "MOD0"
    .word __dynamic_start - plugin_mod0
    .word __bss_start - plugin_mod0
    .word __bss_end - plugin_mod0
    .word 0
    .word 0
    .word module_runtime - plugin_mod0

.bss
.balign 4
module_runtime:
    .space 0xd0

.section .note.GNU-stack,"",%progbits
