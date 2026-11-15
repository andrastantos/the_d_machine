#define NOIPA __attribute__ ((noipa))

volatile int sink;

NOIPA int leaf (int x) { return x + x + x; }

/* Locals and a call: a frame, and callee saved $mr registers.  */
NOIPA int mid (int a, int b, int c)
{
  int v[5];
  for (int i = 0; i < 5; i++)
    v[i] = a + i;
  int t = leaf (v[a & 3]) + b;
  sink = t;
  return t + leaf (c) + v[4];
}

NOIPA int top (int n) { return mid (n, n + 1, n + 2) + 1; }

int main (void) { return top (2) == 3 * 4 + 3 + 3 * 4 + 6 + 1 ? 0 : 1; }
