; Access violation test for tb_fetch_av.py: an interrupt handler that returns to user mode with the MMU's AV flag
; still set.
;
; User code fetches from page 9 (above the limit): AV. On its first entry the handler re-arms the interrupt vector
; and returns with SWAPI to USER2 without clearing the AV flag. The CPU must not run USER2 (exit code 9): the AV
; cancels it and the interrupt is taken again. On its second entry the handler clears the flag and exits with the
; saved PC: 0x1111 (USER2 + 1, the cancelled instruction).
;
; av only changes at the start of a phase (rtl/cpu.py, Mmu): here it rises at the start of the phase-0 fetch after
; the SWAPI, so that fetch is cancelled too (before, it rose in phase 1 and cut short the fetch's write-back).
;
; Assemble with the TDM binutils port:
;     as -o av_noclear.o av_noclear.s
;     ld -Ttext=0 -e 0 -o av_noclear.elf av_noclear.o
;     objcopy -O binary av_noclear.elf av_noclear.bin
	.set	USER, 0x1100
	.set	USER2, 0x1110
	.set	EXIT, -32
	.text
	.org	0
	.word	start
	.word	handler
	.word	0
	.word	0			; MEM[3]: entry count

	.org	0x1000
start:	mov	$r0, [$pc + (kmmu - .)]
	mov	[-1], $r0
	mov	$r0, [$pc + (k01ff - .)]
	mov	[-2], $r0
	mov	$r0, [$pc + (kuser - .)]
	mov	[2], $r0
	swapi	$pc, [2]
k01ff:	.word	0x01ff
kmmu:	.word	(8 << 2) | (1 << 1) | 1
kuser:	.word	USER

	.org	0x1040
handler:
	mov	$sp, [1]		; saved PC
	mov	$r0, [3]
	if_neq	$r0, 0
	mov	$pc, $pc + (second - .)
	mov	$r0, 1
	mov	[3], $r0
	mov	$r0, [$pc + (khandler - .)]
	mov	[1], $r0		; re-arm the interrupt vector
	mov	$r0, [$pc + (kuser2 - .)]
	mov	[2], $r0
	swapi	$pc, [2]		; back to user mode, AV still set
second:	mov	$r0, 1
	mov	[-1], $r0		; clear AV
	mov	[EXIT], $sp		; exit code = saved PC of the second entry
	mov	$pc, $pc
khandler: .word	handler
kuser2:	.word	USER2

	.org	USER
	mov	$sp, [$pc + (k1200 - .)]
	mov	$pc, $sp		; fetch from page 9: AV
k1200:	.word	0x1200
	.org	USER2
	mov	$r0, 9
	mov	[EXIT], $r0		; must not run
	mov	$pc, $pc
	.org	0x1200
	mov	$r0, 5
	mov	[EXIT], $r0
	mov	$pc, $pc
