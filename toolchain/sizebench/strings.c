/* String handling with the common <string.h> and <ctype.h> calls.  */
#include <stdio.h>
#include <string.h>
#include <ctype.h>

static char buf[128];

static void reverse_words (char *s)
{
  for (char *w = strtok (s, " "); w; w = strtok (NULL, " "))
    {
      size_t n = strlen (w);
      for (size_t i = 0; i < n / 2; i++)
	{
	  char c = w[i];
	  w[i] = w[n - 1 - i];
	  w[n - 1 - i] = c;
	}
      printf ("[%s]", w);
    }
  putchar ('\n');
}

int main (void)
{
  const char *src = "the quick brown fox jumps over the lazy dog";
  strcpy (buf, src);
  for (char *p = buf; *p; p++)
    *p = toupper ((unsigned char) *p);
  puts (buf);
  printf ("cmp %d %d len %u\n", strcmp (buf, src) < 0, strncmp (src, "the", 3),
	  (unsigned) strlen (buf));
  printf ("chr %s\n", strchr (src, 'j'));
  memset (buf, 0, sizeof buf);
  memcpy (buf, src, 9);
  strcat (buf, "!");
  puts (buf);
  strcpy (buf, src);
  reverse_words (buf);
  return 0;
}
