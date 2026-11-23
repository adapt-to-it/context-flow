"""Reads the main-loop requests of recent desktop sessions from their transcripts: context size, cache read/written, compactions."""
import glob, json, os, pickle, statistics as st, time

cut = time.time() - 7 * 86400
sessions = []
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    reqs, seen, desktop, pending_compact, comps = [], set(), False, None, []
    for line in open(f, errors='replace'):
        if '"usage"' not in line and 'compact_boundary' not in line: continue
        try: r = json.loads(line)
        except Exception: continue
        if r.get('entrypoint') == 'claude-desktop': desktop = True
        if r.get('isSidechain'): continue
        if r.get('subtype') == 'compact_boundary':
            m = r.get('compactMetadata') or {}
            pending_compact = m.get('trigger') or 'unknown'
            comps.append((pending_compact, m.get('preTokens')))
            continue
        if r.get('type') != 'assistant': continue
        m = r.get('message') or {}
        if m.get('id') in seen or not m.get('usage') or m.get('model') == '<synthetic>': continue
        seen.add(m['id']); u = m['usage']
        rd, wr, inp = u.get('cache_read_input_tokens', 0) or 0, u.get('cache_creation_input_tokens', 0) or 0, u.get('input_tokens', 0) or 0
        reqs.append({'ctx': rd + wr + inp, 'read': rd, 'written': wr + inp, 'out': u.get('output_tokens', 0) or 0, 'after': pending_compact, 'ts': r.get('timestamp', ''), 'model': m.get('model', '')})
        pending_compact = None
    if desktop and len(reqs) >= 30: sessions.append({'file': f, 'reqs': reqs, 'comps': comps})
pickle.dump(sessions, open('/tmp/fjc-study/sessions.pkl', 'wb'))

allr = [r for s in sessions for r in s['reqs']]
print('sessions', len(sessions), 'requests', len(allr), 'models', {m: sum(1 for r in allr if r['model'] == m) for m in sorted({r['model'] for r in allr})})
ctx = sorted(r['ctx'] for r in allr)
q = lambda p: ctx[int(p * (len(ctx) - 1))]
print('context per request: p10 %d  median %d  p75 %d  p90 %d  max %d' % (q(.1), q(.5), q(.75), q(.9), ctx[-1]))
for lim in (150_000, 200_000, 250_000, 300_000): print('  requests above %dk: %.0f%%' % (lim // 1000, 100 * sum(c > lim for c in ctx) / len(ctx)))
print('tokens read %.1fM  written %.1fM  output %.1fM' % (sum(r['read'] for r in allr) / 1e6, sum(r['written'] for r in allr) / 1e6, sum(r['out'] for r in allr) / 1e6))
# growth per request, cold-cache requests, compactions
grow, cold, cold_tokens, after_tokens = [], 0, 0, 0
for s in sessions:
    prev = None
    for r in s['reqs']:
        if prev is not None and not r['after']:
            d = r['ctx'] - prev['ctx']
            if d >= 0: grow.append(d)
            if r['read'] < 0.5 * prev['ctx'] and prev['ctx'] > 60_000: cold += 1; cold_tokens += r['written']
        if r['after']: after_tokens += r['written']
        prev = r
grow.sort()
print('growth per request: median %d  mean %d  p90 %d' % (grow[len(grow) // 2], st.mean(grow), grow[int(.9 * len(grow))]))
comps = [c for s in sessions for c in s['comps']]
print('compactions', len(comps), {t: sum(1 for c in comps if c[0] == t) for t in sorted({c[0] for c in comps})})
auto = sorted(c[1] for c in comps if c[0] == 'auto' and c[1])
if auto: print('auto compaction preTokens: min %d  median %d  max %d (n=%d)' % (auto[0], auto[len(auto) // 2], auto[-1], len(auto)))
print('written right after a compaction: %.1fM  | cold-cache requests: %d, written %.1fM' % (after_tokens / 1e6, cold, cold_tokens / 1e6))
