/* 32-bit integer arithmetic: CRC-32, gcd, integer square root.  */
#include <stdio.h>
#include <stdint.h>

static uint32_t crc32 (const unsigned char *p, unsigned n)
{
  uint32_t c = 0xffffffffu;
  while (n--)
    {
      c ^= *p++;
      for (int k = 0; k < 8; k++)
	c = c & 1 ? (c >> 1) ^ 0xedb88320u : c >> 1;
    }
  return ~c;
}

static uint32_t gcd (uint32_t a, uint32_t b)
{
  while (b)
    {
      uint32_t t = a % b;
      a = b;
      b = t;
    }
  return a;
}

static uint32_t isqrt (uint32_t x)
{
  uint32_t r = 0, bit = 1ul << 30;
  while (bit > x)
    bit >>= 2;
  while (bit)
    {
      if (x >= r + bit)
	{
	  x -= r + bit;
	  r = (r >> 1) + bit;
	}
      else
	r >>= 1;
      bit >>= 2;
    }
  return r;
}

int main (void)
{
  static const unsigned char msg[] = "123456789";
  printf ("crc %08lx\n", (unsigned long) crc32 (msg, 9));
  printf ("gcd %lu\n", (unsigned long) gcd (1071ul * 4096, 462ul * 4096));
  printf ("isqrt %lu\n", (unsigned long) isqrt (3000000000ul));
  int32_t s = 0;
  for (int32_t i = -50000; i < 50000; i += 777)
    s += i / 7 - i % 13;
  printf ("sum %ld\n", (long) s);
  return 0;
}
