"""Replays real sessions under a flow policy: at a turn's end, closed turns older than the last K are folded in a batch once they hold B tokens."""
import glob, json, os, time, statistics as st

NOT_A_REQUEST = ('<command-name>', '<local-command', '[context-fold]', '[fast-jev-compaction]', '<system-reminder', '<task-notification', '<ci-monitor-event')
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

cut = time.time() - 7 * 86400
sessions = []
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    turns, reqs, seen, desktop, prev, after = [], [], set(), False, None, False
    for line in open(f, errors='replace'):
        try: r = json.loads(line)
        except Exception: continue
        if r.get('entrypoint') == 'claude-desktop': desktop = True
        if r.get('isSidechain'): continue
        if r.get('subtype') == 'compact_boundary': after = True; continue
        t = r.get('type'); m = r.get('message') or {}; c = m.get('content')
        if t == 'user':
            is_result = isinstance(c, list) and any(b.get('type') == 'tool_result' for b in c)
            text = c if isinstance(c, str) else ' '.join(b.get('text', '') for b in c or [] if b.get('type') == 'text')
            if not is_result and not r.get('isMeta') and not text.lstrip().startswith(NOT_A_REQUEST):
                turns.append({'total': 0, 'kept': 0, 'calls': 0, 'tail': 0})
            if turns:
                T = turns[-1]; n = chars(c); T['total'] += n
                if not is_result: T['kept'] += n
                T['tail'] = 0
        elif t == 'assistant' and turns:
            T = turns[-1]; n = chars(c); has_use = isinstance(c, list) and any(b.get('type') == 'tool_use' for b in c)
            if m.get('id') not in seen and m.get('usage') and m.get('model') != '<synthetic>':
                seen.add(m['id']); u = m['usage']
                rd, wr, inp = u.get('cache_read_input_tokens', 0) or 0, u.get('cache_creation_input_tokens', 0) or 0, u.get('input_tokens', 0) or 0
                ctx = rd + wr + inp
                grow = None if (prev is None or after or ctx < prev[0]) else ctx - prev[0]
                cold = prev is not None and not after and rd < 0.5 * prev[0] and prev[0] > 60_000
                reqs.append([len(turns) - 1, grow, cold, ctx]); prev = (ctx,); after = False
            T['total'] += n
            if has_use:
                if T['calls'] == 0: T['kept'] += n            # the first call stays
                T['calls'] += sum(1 for b in c if b.get('type') == 'tool_use'); T['tail'] = 0
            else: T['tail'] += n                              # closing answer so far
    if not desktop or len(reqs) < 30: continue
    for T in turns:
        T['kept'] = min(T['total'], T['kept'] + T['tail'] + 200 + 60 * min(T['calls'], 30)) if T['calls'] else T['total']
    known = [g for _, g, _, _ in reqs if g is not None]
    typical = st.median(known) if known else 1500
    for q in reqs:
        if q[1] is None: q[1] = typical
    total_chars = sum(T['total'] for T in turns) or 1
    ratio = sum(q[1] for q in reqs) / total_chars                 # tokens per character in this session
    sessions.append({'turns': [(T['total'] * ratio, T['kept'] * ratio, T['calls'] > 0) for T in turns], 'reqs': reqs, 'base': min(60_000, min(q[3] for q in reqs))})

def run(K, B, flow=True, threshold=367_000):
    read = written = ticks = compactions = 0; ctxs = []
    for s in sessions:
        base, turns = s['base'], s['turns']; ctx = max(base, s['reqs'][0][3] - s['reqs'][0][1]); pending = ctx - base; live = []; cur = -1
        for t, grow, cold, _ in s['reqs']:
            if t != cur:                                          # a turn ended
                if flow and cur >= 0:
                    live.append(cur)
                    cand = [i for i in live[:-K] if turns[i][2]] if K else [i for i in live if turns[i][2]]
                    gain = sum(turns[i][0] - turns[i][1] for i in cand)
                    if cand and gain >= B and gain > 0:
                        first = live.index(cand[0])
                        after_first = sum(turns[i][1] if i in cand else turns[i][0] for i in live[first:])
                        ctx = max(base, ctx - gain); pending = max(pending, min(ctx - base, after_first)); ticks += 1
                        live = [i for i in live if i not in cand]
                cur = t
            if ctx + grow > threshold and ctx > base + 20_000:
                ctx = base + 0.25 * (ctx - base); pending = ctx - base; compactions += 1; live = []
            if cold: written += ctx + grow
            else: read += ctx - pending; written += pending + grow
            pending = 0; ctx += grow; ctxs.append(ctx)
    ctxs.sort()
    return read / 1e6, written / 1e6, ticks, compactions, ctxs[len(ctxs) // 2] / 1e3

print('sessions', len(sessions), 'requests', sum(len(s['reqs']) for s in sessions), 'turns', sum(len(s['turns']) for s in sessions))
tool_turns = [t for s in sessions for t in s['turns'] if t[2]]
print('turns with tools: %d, median size %.0f tokens, mean %.0f, kept after a fold: %.0f%% of their tokens' % (len(tool_turns), st.median(t[0] for t in tool_turns), st.mean(t[0] for t in tool_turns), 100 * sum(t[1] for t in tool_turns) / sum(t[0] for t in tool_turns)))
print('%-34s %8s %9s %7s %12s %11s' % ('policy', 'read', 'written', 'ticks', 'compactions', 'median ctx'))
r = run(0, 0, flow=False); print('%-34s %7.0fM %8.1fM %7d %12d %10.0fk' % ('no flow, fold at 367k', *r))
for K in (1, 2, 3):
    for B in (0, 20_000, 40_000, 80_000):
        r = run(K, B); print('%-34s %7.0fM %8.1fM %7d %12d %10.0fk' % ('keep last %d turns, batch %dk' % (K, B // 1000), *r))
