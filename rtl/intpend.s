; Interrupts that are pending when SWAPI enables them, for tb_fetch_av.py.
;
; SWAPI that enables interrupts takes effect from phase 1 of the next
; instruction: that instruction still executes, and a pending interrupt is
; taken at the instruction boundary after it. Raises the external interrupt
; (source 1) with interrupts disabled, then:
;   - enables interrupts with swapi: one instruction, then the handler;
;   - returns from the handler with swapi while the interrupt is still
;     pending: one instruction, then the handler again.
;
; The run ends with exit code 0 on success, 0x10 + the number of handler
; entries if an interrupt wasn't taken, or 0x1e / 0x1f if the first / second
; entry didn't come after exactly one instruction.
;
; Assemble with the TDM binutils port:
;     as -o intpend.o intpend.s
;     ld -Ttext=0 -e 0 -o intpend.elf intpend.o
;     objcopy -O binary intpend.elf intpend.bin
; then:
;     tb_fetch_av.py intpend.bin

	.set	EXIT, -32		; termination port of tb_cpu.py
	.set	IRQ, -31		; tb_fetch_av.py: bit 0 drives the external interrupt
	.set	INTC, -2		; interrupt controller
	.set	MMU, -1			; MMU control

	.text
	.org	0
	.word	start			; MEM[0]: reset vector
	.word	handler			; MEM[1]: interrupt vector; the interrupt swaps $pc with it
	.word	0			; MEM[2]: scratch for swapi
	.word	0			; MEM[3]: handler entries

	.org	0x1000
start:	mov	$r0, 1
	mov	[MMU], $r0		; MMU off, clear AV (its reset state is unknown; source 0 of the controller)
	mov	$r0, [$pc + (k02ff - .)]
	mov	[INTC], $r0		; enable source 1, clear pending
	mov	$r0, 1
	mov	[IRQ], $r0		; raise the interrupt: pending, interrupts still disabled
	mov	$r0, [$pc + (kmain - .)]
	mov	[2], $r0
	swapi	$pc, [2]		; enable interrupts, continue at main
k02ff:	.word	0x02ff
kmain:	.word	main

main:	mov	$r0, 5			; executes, then the interrupt is taken
	mov	$r0, $r0 + 1		; after the first return: executes, then the interrupt again
	mov	$r0, $r0 + 1
	mov	$r0, $r0 + 1
	mov	$r1, [3]
	add	$r1, 0x10
	mov	[EXIT], $r1		; an interrupt wasn't taken: 0x10 + entries
	mov	$pc, $pc

hret:	swapi	$pc, [1]		; return, enabling interrupts; the next entry starts after it
handler:
	mov	$r1, [3]
	add	$r1, 1
	mov	[3], $r1
	if_eq	$r1, 1
	mov	$pc, $pc + (first - .)
	if_neq	$r0, 6			; second entry
	mov	$pc, $pc + (fail2 - .)
	mov	$r1, 0
	mov	[IRQ], $r1		; lower the interrupt
	mov	$r1, [INTC]		; and acknowledge it
	mov	$r1, 0
	mov	[EXIT], $r1		; success
	mov	$pc, $pc
first:	if_neq	$r0, 5
	mov	$pc, $pc + (fail1 - .)
	mov	$pc, $pc + (hret - .)	; return with the interrupt still pending
fail1:	mov	$r1, 0x1e
	mov	[EXIT], $r1
	mov	$pc, $pc
fail2:	mov	$r1, 0x1f
	mov	[EXIT], $r1
	mov	$pc, $pc
