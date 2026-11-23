"""Real requests whose history was edited (not a pure append): how much of the context was read from cache, by how many positions changed at the end."""
import glob, json, os, time, collections
cut = time.time() - 7 * 86400
def positions(msgs):
    n = 0; prev = None
    for m in msgs:
        c = m.get('content'); blocks = [{'type': 'text'}] if isinstance(c, str) else (c or [])
        for b in blocks:
            t = b.get('type'); run = t if t in ('tool_use', 'tool_result') else None
            if run is None or run != prev: n += 1
            prev = run
    return n
rows = []; appends = collections.Counter()
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    blobs = {}; prev_total = None; pend = None; seen = set(); prev_ctx = None
    for line in open(f, errors='replace'):
        head = line[:40]
        if 'api-request-blob' in head:
            try: r = json.loads(line); blobs[r['hash']] = r.get('message') or {}
            except Exception: pass
            continue
        if '"api-request"' in head:
            try: r = json.loads(line)
            except Exception: continue
            if not str(r.get('querySource')).startswith(('sdk', 'repl_main')): continue
            keep = r.get('keep', 0); tail = r.get('tail') or []
            pend = {'keep': keep, 'tail': len(tail), 'pos': positions([blobs.get(h, {}) for h in tail]), 'edited': prev_total is not None and keep < prev_total, 'model': r['params'].get('model'), 'dropped': (prev_total or 0) - keep}
            prev_total = keep + len(tail); continue
        if '"usage"' not in line or pend is None: continue
        try: r = json.loads(line)
        except Exception: continue
        if r.get('isSidechain') or r.get('type') != 'assistant': continue
        m = r.get('message') or {}; u = m.get('usage') or {}
        if m.get('id') in seen or m.get('model') == '<synthetic>' or m.get('model') != pend['model']: continue
        seen.add(m.get('id'))
        rd, wr = u.get('cache_read_input_tokens', 0) or 0, (u.get('cache_creation_input_tokens', 0) or 0) + (u.get('input_tokens', 0) or 0)
        if pend['edited'] and pend['keep'] > 0: rows.append((pend['pos'], pend['tail'], pend['keep'], rd, wr, pend['model']))
        elif not pend['edited']:
            b = 'fino a 20' if pend['pos'] <= 20 else 'oltre 20'; appends[b] += 1; appends[b + ' letti'] += rd; appends[b + ' scritti'] += wr
        pend = None
print('richieste con cronologia modificata e prefisso intatto (keep > 0):', len(rows))
for lo, hi in ((0, 10), (11, 20), (21, 40), (41, 10**6)):
    g = [r for r in rows if lo <= r[0] <= hi]
    if not g: continue
    share = [r[3] / (r[3] + r[4]) for r in g]; share.sort()
    print('  posizioni in coda %3d-%-7s n=%3d  quota letta dalla cache: mediana %.0f%%  minimo %.0f%%  casi sotto il 50%%: %d' % (lo, hi if hi < 10**6 else 'oltre', len(g), 100 * share[len(share) // 2], 100 * share[0], sum(s < .5 for s in share)))
for b in ('fino a 20', 'oltre 20'):
    if appends[b]: print('sole aggiunte, coda %s posizioni: n=%d, quota letta %.1f%%' % (b, appends[b], 100 * appends[b + ' letti'] / (appends[b + ' letti'] + appends[b + ' scritti'])))
low = sorted((r for r in rows if r[0] <= 20 and r[3] / (r[3] + r[4]) < .5), key=lambda r: r[0])[:8]
print('casi a coda corta ma poco letti (posizioni, messaggi coda, keep, letti, scritti):', [(r[0], r[1], r[2], r[3], r[4]) for r in low])
