/* qsort and bsearch on integers and strings.  */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

static int cmp_int (const void *a, const void *b)
{
  int x = *(const int *) a, y = *(const int *) b;
  return (x > y) - (x < y);
}

static int cmp_str (const void *a, const void *b)
{
  return strcmp (*(const char *const *) a, *(const char *const *) b);
}

int main (void)
{
  int v[64];
  uint16_t seed = 12345;
  for (int i = 0; i < 64; i++)
    {
      seed = (uint16_t) (seed * 25173u + 13849u);
      v[i] = (int) (seed % 1000u);
    }
  qsort (v, 64, sizeof v[0], cmp_int);
  for (int i = 0; i < 64; i += 8)
    printf ("%d ", v[i]);
  putchar ('\n');
  int key = v[37];
  int *hit = bsearch (&key, v, 64, sizeof v[0], cmp_int);
  printf ("found %d\n", hit ? *hit : -1);
  const char *w[] = { "pear", "apple", "fig", "banana", "cherry", "date" };
  qsort (w, 6, sizeof w[0], cmp_str);
  for (int i = 0; i < 6; i++)
    printf ("%s ", w[i]);
  putchar ('\n');
  return 0;
}
