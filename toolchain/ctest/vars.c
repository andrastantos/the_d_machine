#define NOIPA __attribute__ ((noipa))

int gi = 1234;
long gl = 0x12345678L;
char gs[8] = "abcdefg";
struct st { char c; char d; int i; } gst = { 'x', 'y', 300 };
int garr[4] = { 10, 20, 30, 40 };
int *gip = &garr[2];
char *gcp = &gs[3];

volatile int sink;

NOIPA int callee (int x) { sink = x; return x + 1; }

NOIPA int frame (int a, int b, long c)
{
  int loc[5];
  char lc[3] = { 'p', 'q', 'r' };
  int keep = (a << 3) - a + b;		/* Lives across the calls.  */
  for (int i = 0; i < 5; i++)
    loc[i] = a + i;
  sink = lc[1];
  int r = callee (loc[2]);	/* Break here.  */
  r += callee (keep);
  return r + keep + (int) c + loc[4] + lc[2];
}

int main (void) { return frame (3, 4, 0x10002L) == 0 ? 1 : 0; }
