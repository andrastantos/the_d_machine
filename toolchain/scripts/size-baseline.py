#!/usr/bin/env python3
"""Code size baseline for the TDM constant-island work (step 8).

  size-baseline.py run LABEL     measure, write ~/tdm-build/size/LABEL/
  size-baseline.py cmp OLD NEW   compare two runs

Uses the build-tree compiler (~/tdm-build/gcc/gcc/xgcc) so a rebuilt
compiler can be measured without installing it.  Runs one job at a time.

What it measures, at -O2 and -Os:
  * every gcc.c-torture/execute/*.c compiled to assembly, then assembled:
    .text size in words, and counts of the inline-literal patterns that
    pools will replace:
      const   OP D, [$pc+2] / mov $pc, $pc+2 / .word W     3 words
      fjump   mov $pc, [$pc+1] / .word .L                  2 words
      fcbr    mov $pc, $pc+3 / mov $pc, [$pc+1] / .word .L  (after if_)
      ljump   mov $pc, [$pc+1] / .word SYM (not a .L label)
      pcrel   any other [$pc+N] operand (should stay 0 until pools)
  * the execute tests that failed in the baseline (exec5.sum), linked
    with the default layout: does the link succeed, and the text size.
  * .text size of libgcc.a and of the installed libc.a / libm.a (newlib
    is only remeasured if it was rebuilt and reinstalled).
  * the programs in ~/tcomp/toolchain/sizebench, linked with the default link
    (and -lm): .text size of the program in words, of its own code
    (its object file) in words, and whether it runs on the simulator
    with the output in NAME.out (recorded from the host compiler).
"""

import os, re, subprocess, sys, gzip, collections

HOME = os.path.expanduser('~')
G = f'{HOME}/tdm-build/gcc/gcc'
T = f'{HOME}/tdm-tools'
SRC = f'{HOME}/tdm-gcc/gcc/testsuite/gcc.c-torture/execute'
OUT = f'{HOME}/tdm-build/size'
# The execute.exp failures before step 8, whose links it checks.
EXEC_SUM = os.environ.get('TDM_EXEC_SUM',
                          f'{HOME}/tdm-handoff-2026-11-13/results/exec5.sum.gz')
LIBGCC = f'{HOME}/tdm-build/gcc/tdm-elf/libgcc/libgcc.a'
BENCH = f'{HOME}/tcomp/toolchain/sizebench'
OPTS = ['-O2', '-Os']
KINDS = ['const', 'fjump', 'fcbr', 'ljump', 'pcrel']
CC = [f'{G}/xgcc', f'-B{G}/', '-isystem', f'{T}/tdm-elf/include',
      f'-B{T}/tdm-elf/lib/', f'-L{T}/tdm-elf/lib', '-w']

INSN = re.compile(r'^\s+([a-z_]+)\s*(.*?)\s*(;.*)?$')
WORD = re.compile(r'^\s+\.word\s+(.*?)\s*(;.*)?$')


def classify(asm):
    """Count the literal patterns in an assembly listing."""
    lines = []
    for l in asm.splitlines():
        m = WORD.match(l)
        if m:
            lines.append(('.word', m.group(1)))
            continue
        m = INSN.match(l)
        if m:
            lines.append((m.group(1), m.group(2)))
    n = collections.Counter()
    i = 0
    while i < len(lines):
        op, args = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ('', '')
        nxt2 = lines[i + 2] if i + 2 < len(lines) else ('', '')
        if (args.endswith('[$pc+2]') and nxt == ('mov', '$pc, $pc+2')
                and nxt2[0] == '.word'):
            n['const'] += 1
            i += 3
            continue
        if (op, args) == ('mov', '$pc, $pc+3') and \
                nxt == ('mov', '$pc, [$pc+1]') and nxt2[0] == '.word':
            n['fcbr'] += 1
            i += 3
            continue
        if (op, args) == ('mov', '$pc, [$pc+1]') and nxt[0] == '.word':
            n['fjump' if nxt[1].startswith('.L') else 'ljump'] += 1
            i += 2
            continue
        if '[$pc' in args:
            n['pcrel'] += 1
        i += 1
    return n


DGOPT = re.compile(r'\{\s*dg-(?:additional-)?options\s+"([^"]*)"\s*\}')


def test_options(path):
    """The test's own dg-options/dg-additional-options, if they apply to
    every target (no target selector)."""
    return [w for m in DGOPT.finditer(open(path, errors='replace').read())
            for w in m.group(1).split()]


def text_words(obj):
    """.text size (all text sections) of an object or archive, in words."""
    r = subprocess.run([f'{T}/bin/tdm-elf-size', '-t', obj],
                       capture_output=True, text=True)
    if r.returncode:
        return None
    total = r.stdout.strip().splitlines()[-1].split()
    return int(total[0]) // 2          # tdm-elf-size reports octets


def failing_tests():
    tests = set()
    with gzip.open(EXEC_SUM, 'rt') as f:
        for l in f:
            m = re.match(r'(FAIL|UNRESOLVED): gcc\.c-torture/execute/(\S+\.c)', l)
            if m and '/' not in m.group(2):
                tests.add(m.group(2))
    return sorted(tests)


def run(label):
    d = f'{OUT}/{label}'
    tmp = f'{d}/tmp'
    os.makedirs(tmp, exist_ok=True)
    files = sorted(f for f in os.listdir(SRC) if f.endswith('.c'))
    tot = {o: collections.Counter() for o in OPTS}
    with open(f'{d}/execute.tsv', 'w') as tsv:
        tsv.write('file\topt\twords\t' + '\t'.join(KINDS) + '\n')
        for o in OPTS:
            for f in files:
                s, obj = f'{tmp}/t.s', f'{tmp}/t.o'
                r = subprocess.run(CC + [o] + test_options(f'{SRC}/{f}') +
                                   ['-S', f'{SRC}/{f}', '-o', s],
                                   capture_output=True)
                if r.returncode or subprocess.run(
                        [f'{T}/bin/tdm-elf-as', s, '-o', obj],
                        capture_output=True).returncode:
                    tot[o]['compile_fail'] += 1
                    tsv.write(f'{f}\t{o}\tFAIL\n')
                    continue
                n = classify(open(s).read())
                w = text_words(obj)
                tot[o]['words'] += w
                tot[o]['files'] += 1
                tot[o].update(n)
                tsv.write(f'{f}\t{o}\t{w}\t' +
                          '\t'.join(str(n[k]) for k in KINDS) + '\n')
    big = {o: collections.Counter() for o in OPTS}
    with open(f'{d}/failing.tsv', 'w') as tsv:
        tsv.write('file\topt\tlink\twords\n')
        for o in OPTS:
            for f in failing_tests():
                elf = f'{tmp}/t.elf'
                r = subprocess.run(CC + [o] + test_options(f'{SRC}/{f}') +
                                   [f'{SRC}/{f}', '-o', elf, '-lm'],
                                   capture_output=True)
                ok = r.returncode == 0
                w = text_words(elf) if ok else ''
                big[o]['linked' if ok else 'link_fail'] += 1
                tsv.write(f'{f}\t{o}\t{"ok" if ok else "FAIL"}\t{w}\n')
    bench = {o: collections.Counter() for o in OPTS}
    progs = sorted(f[:-2] for f in os.listdir(BENCH) if f.endswith('.c'))
    with open(f'{d}/bench.tsv', 'w') as tsv:
        tsv.write('program\topt\twords\town\trun\n')
        for o in OPTS:
            for b in progs:
                src, obj, elf = f'{BENCH}/{b}.c', f'{tmp}/b.o', f'{tmp}/b.elf'
                own = words = ''
                ok = 0
                if subprocess.run(CC + [o, '-c', src, '-o', obj],
                                  capture_output=True).returncode == 0:
                    own = text_words(obj)
                if subprocess.run(CC + [o, src, '-o', elf, '-lm'],
                                  capture_output=True).returncode == 0:
                    words = text_words(elf)
                    try:
                        r = subprocess.run([f'{T}/bin/tdm-elf-run', elf],
                                           capture_output=True, timeout=300)
                        ok = int(r.returncode == 0 and r.stdout ==
                                 open(f'{BENCH}/{b}.out', 'rb').read())
                    except subprocess.TimeoutExpired:
                        pass
                bench[o][b] = (words, own, ok)
                tsv.write(f'{b}\t{o}\t{words}\t{own}\t{ok}\n')
    libs = {'libgcc.a': LIBGCC, 'libc.a': f'{T}/tdm-elf/lib/libc.a',
            'libm.a': f'{T}/tdm-elf/lib/libm.a'}
    with open(f'{d}/summary.txt', 'w') as s:
        for o in OPTS:
            t = tot[o]
            s.write(f'execute {o}: files {t["files"]} words {t["words"]} '
                    f'compile_fail {t["compile_fail"]} ' +
                    ' '.join(f'{k} {t[k]}' for k in KINDS) + '\n')
        for o in OPTS:
            s.write(f'failing {o}: linked {big[o]["linked"]} '
                    f'link_fail {big[o]["link_fail"]}\n')
        for name, p in libs.items():
            s.write(f'lib {name}: words {text_words(p)}\n')
        for o in OPTS:
            t = bench[o]
            s.write(f'bench {o}: programs {len(t)} '
                    f'ok {sum(v[2] for v in t.values())} '
                    f'words {sum(v[0] or 0 for v in t.values())} '
                    f'own {sum(v[1] or 0 for v in t.values())}\n')
            for b, (w, own, ok) in sorted(t.items()):
                s.write(f'bench {b} {o}: words {w} own {own} ok {ok}\n')
    print(open(f'{d}/summary.txt').read(), end='')


def cmp(old, new):
    def load(label):
        r = {}
        for l in open(f'{OUT}/{label}/summary.txt'):
            key, rest = l.split(':', 1)
            v = rest.split()
            r[key] = dict(zip(v[::2], (int(x) if x.isdigit() else x
                                       for x in v[1::2])))
        return r
    a, b = load(old), load(new)
    for key in a:
        parts = []
        for k, x in a[key].items():
            y = b.get(key, {}).get(k)
            if isinstance(x, int) and isinstance(y, int) and x != y:
                pct = f' ({100.0 * (y - x) / x:+.1f}%)' if x else ''
                parts.append(f'{k} {x} -> {y}{pct}')
        print(f'{key}: ' + ('; '.join(parts) if parts else 'unchanged'))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'run':
        run(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == 'cmp':
        cmp(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
