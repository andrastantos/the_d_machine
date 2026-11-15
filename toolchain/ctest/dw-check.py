#!/usr/bin/env python3
"""GDB checks of location expressions that combine C pointers (byte
addresses) and DWARF addresses (words) on TDM.

  dw-check.py [GCC-OPTS...]

Builds dw.c (with crt0.o, see setup.sh), stops at each "BP name" line
in the order main calls them and checks the expressions below.  Values
GDB reports as <optimized out> count as passes: the compiler may drop
them; wrong values fail.  Entry values (marked 'opt') are only checked
when optimizing: without optimization GCC records no call sites.
"""
import os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.expanduser('~/tdm-tools/bin')
GDB = os.environ.get('GDB', os.path.expanduser('~/tdm-build/binutils/gdb/gdb'))
DD = os.path.expanduser('~/tdm-build/binutils/gdb/data-directory')
# The compiler to test: the build tree's.
G = os.path.expanduser('~/tdm-build/gcc/gcc')
CC = [f'{G}/xgcc', f'-B{G}/']

STOPS = [
    ('vla', [('p n', '4'), ('p a', '{7, 8, 9, 10}'), ('p a[2]', '9'),
             ('p sizeof (a)', '8')]),
    ('addr_local', [('p k', '5'), ('p x', '15'), ('p *px', '15'),
                    ('p px == &x', '1')]),
    ('byval', [('p b.a[5]', '6'), ('p b', '{a = {1, 2, 3, 4, 5, 6}}')]),
    ('callee', [('p x', '41'), ('p *s', "99 'c'"), ('p s', r'0x[0-9a-f]+ <gs\+2> "cdefg"'),
                ('p s == &gs[2]', '1'), ('p x@entry', '41', 'opt'),
                ('p s@entry == &gs[2]', '1', 'opt'), ('up', None),
                ('p y', '40')]),
    ('gptr', [('p i', '2'), ('p *p', '30'), ('p p == &garr[2]', '1')]),
]


def main():
    opts = sys.argv[1:] or ['-O0']
    obj, elf = os.path.join(HERE, 'dw.o'), os.path.join(HERE, 'dw.elf')
    subprocess.run([*CC, '-g', *opts, '-c',
                    os.path.join(HERE, 'dw.c'), '-o', obj], check=True)
    subprocess.run([f'{T}/tdm-elf-ld', '-o', elf,
                    os.path.join(HERE, 'crt0.o'), obj,
                    # Byte access helpers (__tdm_load8, __tdm_store8).
                    '-L', os.path.expanduser('~/tdm-build/gcc/tdm-elf/libgcc'),
                    '-lgcc'], check=True)
    run = subprocess.run([f'{T}/tdm-elf-run', elf])
    lines = {}
    for i, l in enumerate(open(os.path.join(HERE, 'dw.c')), 1):
        m = re.search(r'/\* BP (\w+) \*/', l)
        if m:
            lines[m.group(1)] = i
    cmd = [GDB, '-nx', '--data-directory', DD, '-batch',
           '-ex', 'target sim', '-ex', 'load']
    for name, _ in STOPS:
        cmd += ['-ex', f'break dw.c:{lines[name]}']
    cmd += ['-ex', 'run']
    k = 0
    for si, (name, checks) in enumerate(STOPS):
        cmd += ['-ex', f'echo @@stop {name}\\n', '-ex', 'frame']
        for c, *_ in checks:
            cmd += ['-ex', f'echo @@{k}\\n', '-ex', c]
            k += 1
        cmd += ['-ex', 'echo @@cont\\n', '-ex', 'continue']
    cmd += ['-ex', 'echo @@end\\n', elf]
    out = subprocess.run(cmd, capture_output=True, text=True,
                         timeout=120).stdout + '\n'
    parts = re.split(r'^@@(\d+|end|cont|stop \w+)\n', out, flags=re.M)
    got, where = {}, {}
    for j in range(1, len(parts) - 1, 2):
        key = parts[j]
        if key.startswith('stop '):
            where[key[5:]] = parts[j + 1]
        elif key not in ('end', 'cont'):
            got[int(key)] = parts[j + 1].strip()
    npass = total = k = 0
    for name, checks in STOPS:
        here = where.get(name, '')
        at = f'{name} (' in here or f'{name} ()' in here
        for c, want, *only in checks:
            text, k = got.get(k, '<no output>'), k + 1
            if want is None or (only and '-O0' in opts):
                continue
            total += 1
            val = re.sub(r'^\$\d+ = ', '', text.splitlines()[-1] if text else text)
            ok = at and (re.fullmatch(want, val) is not None or val == want
                         or val == '<optimized out>')
            npass += ok
            print(f"{'PASS' if ok else 'FAIL'}: {name:10} {c:24} {val[:50]!r}"
                  + ('' if ok else f'   want {want!r}' + ('' if at else ' (not stopped there)')))
    print(f'{npass}/{total} pass ({" ".join(opts)}; program exit {run.returncode})')


if __name__ == '__main__':
    main()
