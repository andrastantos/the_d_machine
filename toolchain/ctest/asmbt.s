	.text
	.global	_start
_start:
	mov	$sp, [$pc+(.Lsp-.)]
	mov	$r1, [$pc+(.Lf1-.)]
	mov	[$sp], $r1
	swap	$pc, [$sp]
	mov	[-32], $r0
	brk
.Lsp:	.word	0x3ff0
.Lf1:	.word	f1
f1:
	sub	$sp, 3
	mov	$r1, [$pc+(.Lf2-.)]
	mov	[$sp], $r1
	swap	$pc, [$sp]
	add	$sp, 3
	mov	$pc, [$sp]
.Lf2:	.word	f2
f2:
	sub	$sp, 2
	mov	$r0, 0
.Linner:
	add	$sp, 2
	mov	$pc, [$sp]
