/* GDB through functions whose callee-saved registers are saved out of
   line (__tdm_save_N / __tdm_restore_N).  */
#define NOIPA __attribute__ ((noipa))
volatile int sink;
NOIPA int leaf (int x) { sink = x; return x + 1; /* BP leaf */ }
NOIPA int b (int x)
{
  int p = leaf (x + 10), q = leaf (x + 20), r = leaf (x + 30);
  int s = leaf (p + q + r);
  return p * 2 + q * 3 + r * 5 + s;
}
NOIPA int a (int x)
{
  int u = leaf (x + 1), v = leaf (x + 2), w = leaf (x + 3);
  int y = b (u + v + w);
  return u + v + w + y;
}
int main (void) { return a (1) == 0; }
