#!/usr/bin/env python3
"""GDB checks of C data pointers (LSB byte addresses) on TDM.

  ptr-check.py [GCC-OPTS...]

Builds ptr.c (with crt0.o, see setup.sh) at -O0 by default, stops at the
"Break here" line and checks each expression below against the value it
should print.  Prints PASS/FAIL per check and a summary.
"""
import os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.expanduser('~/tdm-tools/bin')
# The GDB to test: the build tree's unless $GDB says otherwise.
GDB = os.environ.get('GDB', os.path.expanduser('~/tdm-build/binutils/gdb/gdb'))

# (gdb command, expected output after "$N = ", or a regex for x/ output)
CHECKS = [
    ('p *pc', "100 'd'"),
    ('p *pc2', "97 'a'"),
    ('p *pi', '20'),
    ('p ps->i', '300'),
    ('p *pd', "121 'y'"),
    ('p *ps', "{c = 120 'x', d = 121 'y', i = 300}"),
    ('p pc[1]', "101 'e'"),
    ('p *(pc + 1)', "101 'e'"),
    ('p pc - pc2', '3'),
    ('p pi[1]', '30'),
    ('p *(pi + 1)', '30'),
    ('p pi - &garr[0]', '1'),
    ('p &gs[3] == pc', '1'),
    ('p &gst.d == pd', '1'),
    ('p &garr[1] == pi', '1'),
    ('p *&gs[5]', "102 'f'"),
    ('p sizeof (*pc)', '1'),
    ('p pc - 3 == pc2', '1'),
    ('p *(pd - 1)', "120 'x'"),
    ('p &gs[3] - &gs[0]', '3'),
    ('p &gs[2] < &gs[3]', '1'),
    ('p pc > pc2', '1'),
    ('p (char *) pi + 2 == (char *) &garr[2]', '1'),
    ('p *(int *) ((char *) pi + 2)', '30'),
    ('p (void *) pc + 1 == (void *) (pc + 1)', '1'),
    ('p *(char *) ((void *) pc2 + 5)', "102 'f'"),
    ('p ps + 1 == (struct st *) ((char *) ps + sizeof (*ps))', '1'),
    ('p pc2', '0x[0-9a-f]+ <gs> "abcdefg"'),
    ('p $_strlen (pc2)', '7'),
    ('x/s pc2', '0x[0-9a-f]+ <gs>:\\s+"abcdefg"'),
    ('p pc', '0x[0-9a-f]+ <gs\\+3> "defg"'),
    ('p two + 3', '0x[0-9a-f]+ <two\\+3> "cde"'),
    ('p $_strlen (pc)', '4'),
    ('x/s pc', '0x[0-9a-f]+\\+1 <gs\\+3>:\\s+"defg"'),
    ('x/c pc', '0x[0-9a-f]+\\+1 <gs\\+3>:\\s+100 \'d\''),
    ('x/4xb &gs', '0x[0-9a-f]+ <gs>:\\s+0x61\\s+0x62\\s+0x63\\s+0x64'),
    ('x/3cb pc', '0x[0-9a-f]+\\+1 <gs\\+3>:\\s+100 \'d\'\\s+101 \'e\'\\s+102 \'f\''),
    ('x/2s two', '0x[0-9a-f]+ <two>:\\s+"ab"\\n0x[0-9a-f]+\\+1 <two\\+3>:\\s+"cde"'),
    ('p fp', r'\(void \(\*\)\(void\)\) 0x[0-9a-f]+ <target>'),
    ("set var *pc = 'Q'", None),
    ('p gs', '"abcQefg"'),
    ('set var *pi = 99', None),
    ('p garr', '{10, 99, 30, 40}'),
    ('set var ps->i = 7', None),
    ('p gst.i', '7'),
]


def main():
    opts = sys.argv[1:] or ['-O0']
    obj, elf = os.path.join(HERE, 'ptr.o'), os.path.join(HERE, 'ptr.elf')
    G = os.path.expanduser('~/tdm-build/gcc/gcc')
    subprocess.run([f'{G}/xgcc', f'-B{G}/', '-g', *opts, '-c',
                    os.path.join(HERE, 'ptr.c'), '-o', obj], check=True)
    subprocess.run([f'{T}/tdm-elf-ld', '-o', elf,
                    os.path.join(HERE, 'crt0.o'), obj,
                    # Byte access helpers (__tdm_load8, __tdm_store8).
                    '-L', os.path.expanduser('~/tdm-build/gcc/tdm-elf/libgcc'),
                    '-lgcc'], check=True)
    line = next(i for i, l in enumerate(open(os.path.join(HERE, 'ptr.c')), 1)
                if 'Break here' in l)
    cmd = [GDB, '-nx', '--data-directory', os.path.expanduser('~/tdm-build/binutils/gdb/data-directory'), '-batch', '-ex', 'target sim',
           '-ex', 'load', '-ex', f'break ptr.c:{line}', '-ex', 'run']
    for i, (c, _) in enumerate(CHECKS):
        cmd += ['-ex', f'echo @@{i}\\n', '-ex', c]
    cmd += ['-ex', 'echo @@end\\n', elf]
    out = subprocess.run(cmd, capture_output=True, text=True,
                         timeout=120).stdout + '\n'
    parts = re.split(r'^@@(\d+|end)\n', out, flags=re.M)
    got = {}
    for k in range(1, len(parts) - 1, 2):
        if parts[k] != 'end':
            got[int(parts[k])] = parts[k + 1].strip()
    npass = 0
    for i, (c, want) in enumerate(CHECKS):
        if want is None:
            continue
        text = got.get(i, '<no output>')
        val = re.sub(r'^\$\d+ = ', '', text)
        ok = re.fullmatch(want, val) is not None or val == want
        npass += ok
        print(f"{'PASS' if ok else 'FAIL'}: {c:22} {val[:60]!r}"
              + ('' if ok else f'   want {want!r}'))
    total = sum(w is not None for _, w in CHECKS)
    print(f'{npass}/{total} pass ({" ".join(opts)})')


if __name__ == '__main__':
    main()
