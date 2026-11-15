/* Soft-float arithmetic, printed as integers.  */
#include <stdio.h>

static float fsqrt (float x)
{
  float r = x > 1 ? x / 2 : 1;
  for (int i = 0; i < 20; i++)
    r = 0.5f * (r + x / r);
  return r;
}

static double poly (double x)
{
  return ((2.5 * x - 1.25) * x + 0.75) * x - 3.0;
}

int main (void)
{
  printf ("sqrt %ld\n", (long) (fsqrt (2.0f) * 10000));
  long s = 0;
  for (int i = -10; i <= 10; i++)
    s += (long) (poly (i / 4.0) * 1000);
  printf ("poly %ld\n", s);
  float a = 1e-3f, b = 0;
  for (int i = 0; i < 1000; i++)
    b += a;
  printf ("sum %ld cmp %d\n", (long) (b * 1e6f), b > 0.9f && b < 1.1f);
  return 0;
}
