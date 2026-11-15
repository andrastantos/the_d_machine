/* Location expressions that combine C pointers (byte addresses) with
   DWARF addresses (words), for dw-check.py.  */
volatile int sink;
int garr[4] = { 10, 20, 30, 40 };
char gs[8] = "abcdefg";
struct big { int a[6]; };

__attribute__ ((noipa)) void use (void *p) { sink = *(char *) p; }

/* -Os copies the struct with memcpy; dw.c links without a C library.  */
void *
memcpy (void *d, const void *s, __SIZE_TYPE__ n)
{
  char *dc = d;
  const char *sc = s;
  while (n--)
    *dc++ = *sc++;
  return d;
}

__attribute__ ((noipa)) int
vla (int n)
{
  int a[n];
  for (int i = 0; i < n; i++)
    a[i] = i + 7;
  use (a);
  return a[n - 1];		/* BP vla */
}

__attribute__ ((noipa)) int
addr_local (int k)
{
  int x = k * 3;
  int *px = &x;
  use (px);
  return *px;			/* BP addr_local */
}

__attribute__ ((noipa)) int
byval (struct big b)
{
  use (&b);
  return b.a[5];		/* BP byval */
}

__attribute__ ((noipa)) int
callee (int x, char *s)
{
  use (s);
  return x + s[1];		/* BP callee */
}

__attribute__ ((noipa)) int
caller (int y)
{
  return callee (y + 1, gs + 2) + 1;
}

__attribute__ ((noipa)) int
gptr (int i)
{
  int *p = &garr[i];
  use (p);
  return *p;			/* BP gptr */
}

int
main (void)
{
  struct big b = { { 1, 2, 3, 4, 5, 6 } };
  int r = vla (4) + addr_local (5) + byval (b) + caller (40) + gptr (2);
  return r != 10 + 15 + 6 + (41 + 'd' + 1) + 30;
}
