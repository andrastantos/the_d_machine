/* A small stack machine: a switch over opcodes, structs and arrays.  */
#include <stdio.h>

enum op { PUSH, ADD, SUB, MUL, DUP, SWAP, JNZ, DEC, PRINT, HALT };
struct insn { unsigned char op; short arg; };

static int run (const struct insn *prog)
{
  int stack[16], sp = 0, steps = 0;
  for (const struct insn *pc = prog;; pc++, steps++)
    switch (pc->op)
      {
      case PUSH: stack[sp++] = pc->arg; break;
      case ADD: sp--; stack[sp - 1] += stack[sp]; break;
      case SUB: sp--; stack[sp - 1] -= stack[sp]; break;
      case MUL: sp--; stack[sp - 1] *= stack[sp]; break;
      case DUP: stack[sp] = stack[sp - 1]; sp++; break;
      case SWAP: { int t = stack[sp - 1]; stack[sp - 1] = stack[sp - 2]; stack[sp - 2] = t; } break;
      case JNZ: if (stack[sp - 1]) pc = prog + pc->arg - 1; break;
      case DEC: stack[sp - 1]--; break;
      case PRINT: printf ("%d\n", stack[sp - 1]); break;
      case HALT: return steps;
      }
}

int main (void)
{
  /* acc = 1; n = 7; do { acc *= n; } while (--n); print acc  */
  static const struct insn fact[] = {
    { PUSH, 1 }, { PUSH, 7 },			/* acc n */
    { DUP, 0 }, { PUSH, 0 }, { ADD, 0 },	/* 2: acc n n */
    { SWAP, 0 },				/* acc n n -> acc n n */
    { PUSH, 0 }, { SWAP, 0 }, { SUB, 0 },	/* acc n -n */
    { PUSH, 0 }, { SWAP, 0 }, { SUB, 0 },	/* acc n n */
    { SWAP, 0 },				/* acc n n */
    { PUSH, 0 }, { ADD, 0 },
    { SWAP, 0 }, { SWAP, 0 },			/* acc n n */
    { DUP, 0 }, { SUB, 0 },			/* acc n 0 */
    { ADD, 0 },					/* acc n */
    { DUP, 0 },					/* acc n n */
    { PUSH, 0 }, { ADD, 0 },			/* acc n n */
    { SWAP, 0 },				/* acc n n */
    { ADD, 0 }, { PUSH, 2 }, { SWAP, 0 }, { SUB, 0 },	/* acc n-ish */
    { HALT, 0 }
  };
  static const struct insn count[] = {
    { PUSH, 5 }, { PRINT, 0 }, { DEC, 0 }, { JNZ, 1 }, { HALT, 0 }
  };
  static const struct insn mul[] = {
    { PUSH, 6 }, { PUSH, 7 }, { MUL, 0 }, { DUP, 0 }, { ADD, 0 }, { PRINT, 0 }, { HALT, 0 }
  };
  printf ("steps %d\n", run (fact));
  run (count);
  printf ("steps %d\n", run (mul));
  return 0;
}
