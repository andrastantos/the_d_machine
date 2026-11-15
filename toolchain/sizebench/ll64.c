/* 64-bit integer arithmetic: hashing and division.  */
#include <stdio.h>
#include <stdint.h>

static uint64_t fnv1a (const char *s)
{
  uint64_t h = 0xcbf29ce484222325ull;
  while (*s)
    {
      h ^= (unsigned char) *s++;
      h *= 0x100000001b3ull;
    }
  return h;
}

static uint64_t splitmix (uint64_t *x)
{
  uint64_t z = (*x += 0x9e3779b97f4a7c15ull);
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
  return z ^ (z >> 31);
}

int main (void)
{
  uint64_t h = fnv1a ("hello, world");
  printf ("fnv %08lx%08lx\n", (unsigned long) (h >> 32), (unsigned long) (uint32_t) h);
  uint64_t x = 1, acc = 0;
  for (int i = 0; i < 10; i++)
    acc += splitmix (&x) % 1000003u;
  printf ("acc %lu\n", (unsigned long) acc);
  int64_t q = -123456789012345ll;
  printf ("div %ld %ld\n", (long) (q / 1000003), (long) (q % 1000003));
  return 0;
}
