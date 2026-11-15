char gs[8] = "abcdefg";
char two[7] = "ab\0cde";
int garr[4] = { 10, 20, 30, 40 };
struct st { char c, d; int i; } gst = { 'x', 'y', 300 };
char *pc = &gs[3];
char *pc2 = &gs[0];
int *pi = &garr[1];
struct st *ps = &gst;
char *pd = &gst.d;
void (*fp) (void);

void target (void) {}

int
main (void)
{
  volatile int sink;
  fp = target;
  sink = *pc + *pi + ps->i + *pd;	/* Break here */
  return sink == 0;
}
