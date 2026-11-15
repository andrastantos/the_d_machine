import re,sys,collections
log=open(sys.argv[1],errors='replace').read().split('\n')
drv=None; buf=[]; out=collections.defaultdict(list)
for l in log:
    m=re.match(r'Running .*testsuite/(\S+) \.\.\.',l)
    if m: drv=m.group(1)
    m=re.match(r'(FAIL|XPASS): (\S+)(.*)',l)
    if m:
        name,rest=m.group(2),m.group(3)
        if 'excess errors' in rest:
            errs=[b for b in buf if re.search(r'(error|internal compiler error|undefined reference|relocation truncated|Error|overflow)',b) and 'ld returned' not in b and 'compiler exited' not in b]
            r=errs[0] if errs else '?'
            r=re.sub(r'^.*?((internal compiler )?error|undefined reference|relocation truncated|Error)',r'\1',r)
            r=re.sub(r"value of \S+","value of X",r); r=re.sub(r" at \S+","",r); r=re.sub(r"'[^']*'|`[^']*'|\d+","_",r)[:110]
        elif 'execution test' in rest: r='execution test'
        else: r='other: '+re.sub(r'\d+','_',rest)[:80]
        out[(drv,r)].append(name)
        buf=[]
    else:
        buf.append(l)
        if len(buf)>60: buf.pop(0)
want=sys.argv[2:]
rows=sorted(((len(v),k,v) for k,v in out.items() if not want or k[0] in want),reverse=True)
for n,k,v in rows[:int(1e9)]:
    print(n,k[0],'|',k[1],'|',' '.join(sorted(set(x.split('/')[-1] for x in v))[:6]))
