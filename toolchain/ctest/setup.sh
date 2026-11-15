cat > crt0.s <<'EOF'
	.text
	.global	_start
_start:
	mov	$sp, [$pc+(.Lsp-.)]
	mov	$r0, [$pc+(.Lc3-.)]
	mov	$mr3, $r0
	mov	$r0, [$pc+(.Lc4-.)]
	mov	$mr4, $r0
	mov	$r0, [$pc+(.Lc5-.)]
	mov	$mr5, $r0
	mov	$r1, [$pc+(.Lmain-.)]
	mov	[$sp], $r1
	swap	$pc, [$sp]
	mov	[-32], $r0
	brk
.Lsp:	.word	0x3ff0
.Lc3:	.word	0x00ff
.Lc4:	.word	0xff00
.Lc5:	.word	0x7fff
.Lmain:	.word	main
EOF
cat > m.c <<'EOF'
extern int add (int, int), neg (int), sum (int), call3 (int), shifts (int), deref (int *);
extern unsigned umax (unsigned, unsigned);
extern long ladd (long, long);
extern void store (int *, int);
extern int fp (int (*) (int, int));
extern char lc (char);
extern int g, arr[4];
extern struct s { char c; int i; } st;

static int fail;
static void check (int n, long got, long want) { if (got != want && !fail) fail = n; }

int main (void)
{
  int loc[4] = { 10, 20, 30, 40 };
  check (1, add (3, 4), 7);
  check (2, neg (5), -5);
  check (3, sum (6), 1 + 2 + 3 + 4 + 1 + 2);
  check (4, umax (3, 0xfff0), 0xfff0);
  check (5, umax (0xfff0, 3), 0xfff0);
  check (6, call3 (10), 10 + 7 + 5);
  check (7, shifts (-300), (-300 << 3) ^ ((unsigned) -300 >> 2) ^ (-300 >> 5));
  check (8, ladd (0x1234ffffL, 0x00010001L), 0x12360000L);
  check (9, deref (loc), 20 + 3);
  store (loc, 99);
  check (10, loc[2], 99);
  check (11, fp (add), 3);
  check (12, lc (41), 42);
  check (13, st.i, 300);
  check (14, st.c, 'x');
  return fail;
}
EOF