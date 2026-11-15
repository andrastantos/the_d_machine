import re,sys,collections
want=sys.argv[2:]; drv=None; buf=[]; seen=collections.OrderedDict()
for l in open(sys.argv[1],errors='replace'):
    l=l.rstrip('\n')
    m=re.match(r'Running .*testsuite/(\S+) \.\.\.',l)
    if m: drv=m.group(1)
    if re.match(r'(FAIL|XPASS):',l):
        if drv in want:
            e=[b for b in buf if re.search(r'error|Error|undefined reference|truncated|abort|internal compiler',b) and 'ld returned' not in b and 'exited with' not in b and 'Excess errors' not in b]
            r=e[0] if e else '-'
            r=re.sub(r'^\S*:\d+:(\d+:)? ','',r); r=re.sub(r'/tmp/\S+','TMP',r); r=re.sub(r'0x[0-9a-f]+|\b[0-9a-f]{6,}\b','N',r)
            t=l.split()[1]
            seen.setdefault((t,r[:140]),0); seen[(t,r[:140])]+=1
        buf=[]
    else:
        buf.append(l); buf=buf[-80:]
for (t,r),n in seen.items(): print(n,t,'|',r)
