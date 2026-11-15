/* Bit manipulation: a sieve in a bit array, bitfields, popcount.  */
#include <stdio.h>
#include <stdint.h>

#define N 4000
static uint8_t sieve[N / 8 + 1];

struct flags { unsigned a : 3, b : 5, c : 4, d : 4; };

int main (void)
{
  for (unsigned i = 2; i * i < N; i++)
    if (!(sieve[i >> 3] & (1u << (i & 7))))
      for (unsigned j = i * i; j < N; j += i)
	sieve[j >> 3] |= 1u << (j & 7);
  unsigned count = 0, last = 0;
  for (unsigned i = 2; i < N; i++)
    if (!(sieve[i >> 3] & (1u << (i & 7))))
      count++, last = i;
  printf ("primes %u last %u\n", count, last);
  struct flags f = { 5, 17, 9, 3 };
  f.b += f.a;
  f.c ^= f.d;
  printf ("flags %u %u %u %u\n", f.a, f.b, f.c, f.d);
  uint16_t w = 0xb6a5;
  printf ("pop %d ctz %d\n", __builtin_popcount (w), __builtin_ctz (w & 0xfff0u));
  return 0;
}
