volatile int v;
int out;

__attribute__ ((noipa)) int
callee (int x)
{
  return x + 0x1111;
}

__attribute__ ((noipa)) int
straight (int a)
{
  v = 0x1001; v = 0x1002; v = 0x1003; v = 0x1004; v = 0x1005;
  v = 0x1006; v = 0x1007; v = 0x1008; v = 0x1009; v = 0x100a;
  int r = callee (a + 0x2222);
  v = 0x100b; v = 0x100c; v = 0x100d; v = 0x100e; v = 0x100f;
  v = 0x1010; v = 0x1011; v = 0x1012; v = 0x1013; v = 0x1014;
  return r;
}

__attribute__ ((noipa)) int
loop (int n)
{
  int s = 0;
  for (int i = 0; i < n; i++)
    {
      v = i; s += v ^ 0x0505; v = 0x0606; s -= v & 0x0707;
      v = i; s += v ^ 0x0808; v = 0x0909; s -= v & 0x0a0a;
      v = i; s += v ^ 0x0b0b; v = 0x0c0c; s -= v & 0x0d0d;
    }
  return s;
}

int
main (void)
{
  out = straight (3) + loop (4);
  return 0;
}
