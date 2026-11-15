/* malloc and free: a binary search tree.  */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

struct node { int key; struct node *l, *r; };

static struct node *insert (struct node *t, int k)
{
  if (!t)
    {
      t = malloc (sizeof *t);
      t->key = k;
      t->l = t->r = 0;
    }
  else if (k < t->key)
    t->l = insert (t->l, k);
  else
    t->r = insert (t->r, k);
  return t;
}

static int depth (struct node *t)
{
  if (!t)
    return 0;
  int a = depth (t->l), b = depth (t->r);
  return 1 + (a > b ? a : b);
}

static long total (struct node *t)
{
  return t ? t->key + total (t->l) + total (t->r) : 0;
}

static void drop (struct node *t)
{
  if (t)
    {
      drop (t->l);
      drop (t->r);
      free (t);
    }
}

int main (void)
{
  struct node *t = 0;
  uint16_t seed = 7;
  for (int i = 0; i < 200; i++)
    {
      seed = (uint16_t) (seed * 25173u + 13849u);
      t = insert (t, (int) (seed % 5000u));
    }
  printf ("depth %d total %ld\n", depth (t), total (t));
  drop (t);
  return 0;
}
