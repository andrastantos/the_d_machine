; Memory-destination ALU instructions, for tb_fetch_av.py.
;
; These execute in phase 3 into l_alu_result and copy the result to l_bus_d
; in phase 4 (l_bus_d also holds the memory operand the ALU computes from, so
; it can't load the ALU's output directly). Covers every ALU operation with a
; memory destination, addressed through $r0, $sp and $pc, back to back, and
; mixed with a register destination, predicates and SWAP around them.
;
; The run ends with exit code 0 on success. On a wrong result it ends with
; the address of the expected value that didn't match (0x1110 + n for data
; word n), or, for the PC-relative word, with the address of its check
; (0x10xx). The expected values were checked against the ISA simulator
; (tdm-elf-run).
;
; Assemble with the TDM binutils port:
;     as -o memdest.o memdest.s
;     ld -Ttext=0 -e 0 -o memdest.elf memdest.o
;     objcopy -O binary memdest.elf memdest.bin
; then:
;     tb_fetch_av.py memdest.bin

	.set	EXIT, -32		; termination port of tb_cpu.py / the ISA simulator

	.text
	.org	0
	.word	start			; MEM[0]: reset vector
	.word	0			; MEM[1]: interrupt vector (unused)

	.org	0x1000
start:	mov	$pc, $pc + (go - .)
kdata:	.word	data
k1234:	.word	0x1234
pcell:	.word	0x8001			; PC-relative destination
kpcexp:	.word	0x9235			; its expected value: 0x8001 + 0x1234
go:	mov	$sp, [$pc + (kdata - .)]
	mov	$r0, [$pc + (kdata - .)]
	mov	$r1, [$pc + (k1234 - .)]
	add	[$r0 + 0], $r1
	sub	[$r0 + 1], $r1
	isub	[$r0 + 2], $r1
	and	[$sp + 3], $r1
	or	[$sp + 4], $r1
	xor	[$sp + 5], $r1
	ror	[$r0 + 6]
	rol	[$r0 + 7]
	add	[$r0 + 0], $r1		; twice in a row
	xor	[$r0 + 0], $r0		; the pointer itself as the source
	add	[$pc + (pcell - .)], $r1	; PC-relative
	mov	$r1, [$pc + (pcell - .)]
	if_neq	$r1, [$pc + (kpcexp - .)]
	mov	[EXIT], $pc		; exit code: this instruction's address
	mov	$r1, 5
	add	[$r0 + 8], $r1		; signed overflow: 0x7ffe + 5
	mov	$r1, -3
	sub	[$r0 + 9], $r1
	mov	$r1, [$pc + (k1234 - .)]
	add	$r1, [$r0 + 1]		; register destination right after memory ones
	mov	[$r0 + 10], $r1
	if_neq	$r1, [$r0 + 10]		; predicate right after a store: false, skips the next
	mov	[EXIT], $r1
	if_ltu	$r1, [$r0 + 10]		; false, skips the next
	mov	[EXIT], $r1
	swap	$r1, [$r0 + 11]		; SWAP after the predicates
	xor	[$r0 + 11], $r1
	mov	$sp, $sp + 1
	add	[$sp + 11], $sp		; $sp-relative, $sp as the source

	; check: $sp walks the expected values, $r0 the data
	mov	$sp, $r0 + (expect - data)
	.rept	13
	mov	$r1, [$r0]
	if_neq	$r1, [$sp]
	mov	[EXIT], $sp		; exit code: the address of the expected value
	mov	$r0, $r0 + 1
	mov	$sp, $sp + 1
	.endr
	mov	$r1, 0
	mov	[EXIT], $r1		; success: exit code 0
	mov	$pc, $pc

	.org	0x1100
data:	.word	0x0101, 0x0202, 0x0303, 0xf0f0, 0x0f0f, 0x5555, 0x8001, 0x8001
	.word	0x7ffe, 0x0001, 0, 0xbeef, 0x1111
	.org	0x1110
expect:	.word	0x3469, 0xefce, 0x0f31, 0x1030, 0x1f3f, 0x4761, 0xc000, 0x0003
	.word	0x8003, 0x0004, 0x0202, 0xbced, 0x2212
