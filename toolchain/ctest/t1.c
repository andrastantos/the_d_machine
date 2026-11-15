int g = 5;
int arr[4] = { 1, 2, 3, 4 };
int *gp = &arr[2];
const char msg[] = "hello";
struct s { char c; int i; } st = { 'x', 300 };

int add (int a, int b) { return a + b; }
int neg (int a) { return -a; }

int sum (int n)
{
  int s = 0;
  for (int i = 0; i < n; i++)
    s += arr[i & 3];
  return s;
}

unsigned umax (unsigned a, unsigned b) { return a > b ? a : b; }

int call3 (int x) { return add (x, 7) + add (g, x) + neg (x); }

int shifts (int x) { return (x << 3) ^ ((unsigned) x >> 2) ^ (x >> 5); }

long ladd (long a, long b) { return a + b; }

int deref (int *p) { return p[1] + *gp; }
void store (int *p, int v) { p[2] = v; }

int fp (int (*f) (int, int)) { return f (1, 2); }
char lc (char c) { char x = c; return x + 1; }
