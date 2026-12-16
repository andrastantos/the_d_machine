; ISTAT, for tb_fetch_av.py: the interrupt status (bit 0: interrupt pending, bit 1: interrupts disabled) and
; nothing else, to a register and to memory.
;
; INT_STAT reaches the ALU's A input on the l_bus_d leg of the lowest mux board (bits 3:0), gated by its own
; select, so nothing of l_bus_d may leak into the result:
;   - to a register: l_bus_d holds the ISTAT word itself (loaded with the fetch), then whatever the data bus has
;     in phase 2 (unknown in simulation, so a leak would make the result X);
;   - to memory: l_bus_d holds the old destination word, 0xffff, when the result is computed.
; A leak shows up as bits 3:0 set (or X).
;
; With interrupts disabled throughout:
;   0x11, 0x12   no interrupt pending: ISTAT to a register / to memory must give 2
;   0x13, 0x14   external interrupt (source 1) pending: must give 3
;   0x15         after lowering and acknowledging it: must give 2
; The run ends with exit code 0 on success, or the code of the failing check.
;
; Assemble with the TDM binutils port:
;     as -o istat.o istat.s
;     ld -Ttext=0 -e 0 -o istat.elf istat.o
;     objcopy -O binary istat.elf istat.bin
; then:
;     tb_fetch_av.py istat.bin

	.set	EXIT, -32		; termination port of tb_cpu.py
	.set	IRQ, -31		; tb_fetch_av.py: bit 0 drives the external interrupt
	.set	INTC, -2		; interrupt controller
	.set	MMU, -1			; MMU control

	.text
	.org	0
	.word	start			; MEM[0]: reset vector
	.word	0			; MEM[1]: interrupt vector (unused: interrupts stay disabled)
	.word	0
	.word	0
	.word	0xffff			; MEM[4]: destination of the first ISTAT to memory
	.word	0xffff			; MEM[5]: destination of the second

	.org	0x1000
start:	mov	$r0, 1
	mov	[MMU], $r0		; MMU off, clear AV (its reset state is unknown; source 0 of the controller)

	mov	$r1, 0x11
	istat	$r0
	if_neq	$r0, 2
	mov	[EXIT], $r1
	mov	$r1, 0x12
	istat	[4]
	mov	$r0, [4]
	if_neq	$r0, 2
	mov	[EXIT], $r1

	mov	$r0, [$pc + (k02ff - .)]
	mov	[INTC], $r0		; enable source 1, clear pending
	mov	$r0, 1
	mov	[IRQ], $r0		; raise the interrupt: pending, interrupts still disabled
	mov	$r0, 0
	mov	$r0, 0

	mov	$r1, 0x13
	istat	$r0
	if_neq	$r0, 3
	mov	[EXIT], $r1
	mov	$r1, 0x14
	istat	[5]
	mov	$r0, [5]
	if_neq	$r0, 3
	mov	[EXIT], $r1

	mov	$r0, 0
	mov	[IRQ], $r0		; lower the interrupt
	mov	$r0, [INTC]		; and acknowledge it
	mov	$r0, 0
	mov	$r1, 0x15
	istat	$r0
	if_neq	$r0, 2
	mov	[EXIT], $r1

	mov	$r1, 0
	mov	[EXIT], $r1		; success
	mov	$pc, $pc

k02ff:	.word	0x02ff
