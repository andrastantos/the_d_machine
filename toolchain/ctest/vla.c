volatile int sink;
__attribute__ ((noipa)) int
vla (int n, int k)
{
  volatile int before = 100;
  int a[n];
  volatile int after = 200;
  for (int i = 0; i < n; i++)
    a[i] = i + k;
  sink = a[n - 1];		/* Break here */
  return before + after + a[0];
}
int main (void) { return vla (4, 7) != 307; }
