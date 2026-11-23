"""Tool results stored as a pointer when they are born: how much of the week's conversation that removes, by tool and size limit."""
import glob, json, os, time, collections
cut = time.time() - 7 * 86400
LIMITS = (4_000, 8_000, 20_000); KEEP = 1_500
total = 0; saved = {L: collections.Counter() for L in LIMITS}; by_tool = collections.Counter(); per_session = []
def chars(c):
    if isinstance(c, str): return len(c)
    n = 0
    for b in c or []:
        t = b.get('type')
        if t == 'text': n += len(b.get('text', ''))
        elif t == 'tool_use': n += len(json.dumps(b.get('input', {})))
        elif t == 'tool_result':
            x = b.get('content'); n += len(x) if isinstance(x, str) else sum(len(y.get('text', '')) for y in x or [] if isinstance(y, dict))
    return n
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    desktop = False; names = {}; tot = 0; sv = collections.Counter()
    for line in open(f, errors='replace'):
        if '"api-request' in line[:30]: continue
        try: r = json.loads(line)
        except Exception: continue
        if r.get('entrypoint') == 'claude-desktop': desktop = True
        if r.get('isSidechain') or r.get('type') not in ('user', 'assistant'): continue
        c = (r.get('message') or {}).get('content'); tot += chars(c)
        for b in c if isinstance(c, list) else []:
            if b.get('type') == 'tool_use': names[b.get('id')] = b.get('name', '?')
            if b.get('type') != 'tool_result': continue
            x = b.get('content'); n = len(x) if isinstance(x, str) else sum(len(y.get('text', '')) for y in x or [] if isinstance(y, dict))
            name = names.get(b.get('tool_use_id'), '?'); name = 'mcp__*' if name.startswith('mcp__') else name
            by_tool[name] += n
            for L in LIMITS:
                if n > L: sv[(L, name)] += n - KEEP
    if not desktop: continue
    total += tot
    for k, v in sv.items(): saved[k[0]][k[1]] += v
    per_session.append((tot, sv))
print('conversazione: %.0fM caratteri' % (total / 1e6))
tools = [t for t, _ in by_tool.most_common(7)]
print('%-10s %8s  ' % ('strumento', 'quota') + '  '.join('oltre %dk' % (L // 1000) for L in LIMITS) + '   (caratteri tolti, in % della conversazione)')
for t in tools: print('%-10s %7.1f%%  ' % (t, 100 * by_tool[t] / total) + '  '.join('%8.1f%%' % (100 * saved[L][t] / total) for L in LIMITS))
print('%-10s %8s  ' % ('tutti', '') + '  '.join('%8.1f%%' % (100 * sum(saved[L].values()) / total) for L in LIMITS))
no_read = lambda L: sum(v for t, v in saved[L].items() if t not in ('Read',))
print('%-10s %8s  ' % ('senza Read', '') + '  '.join('%8.1f%%' % (100 * no_read(L) / total) for L in LIMITS))
