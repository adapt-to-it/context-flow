"""Al picco di contesto di ogni sessione desktop: di cosa è fatto il contesto, per tipo di blocco ed età, e quanto
ne resta dopo un fold deterministico (senza modello) di ciò che sta prima di una coda recente.
I token per carattere sono calibrati sugli `output_tokens` reali delle risposte (minimi quadrati su caratteri visibili
e caratteri di firma dei thinking); ai risultati dei tool e al testo dell'utente si applica il coefficiente del visibile.
Le righe di allegato (promemoria di sistema, elenchi di tool e skill) sono contate per intero e mai piegate.
Ciò che i transcript non spiegano (prompt, tool, immagini, errore di calibrazione) resta nel conto come "resto".
Non stampa contenuti. Uso: python3 picco.py [giorni=7] [coda_token=50000]"""
import collections, glob, json, os, statistics as st, sys, time

DAYS, TAIL = (int(a) for a in (sys.argv[1:] + ['7', '50000'][len(sys.argv) - 1:]))
BIG_RESULT, BIG_INPUT, POINTER = 800, 2000, 300  # oltre queste soglie (caratteri) il blocco diventa un puntatore


SKIP = ('prompt_snapshot',)


def blocks(r):
    """(tipo, caratteri) di ogni blocco di una riga di transcript."""
    if r.get('type') == 'attachment':
        a = r.get('attachment') or {}
        return [] if a.get('type') in SKIP else [('allegati: ' + str(a.get('type')), len(json.dumps(a, ensure_ascii=False)))]
    c = (r.get('message') or {}).get('content')
    if isinstance(c, str): return [('testo utente', len(c))]
    out = []
    for b in c or []:
        t = b.get('type')
        if t == 'text': out.append(('testo ' + ('assistente' if r['type'] == 'assistant' else 'utente'), len(b.get('text', ''))))
        elif t == 'tool_use': out.append(('input dei tool', len(json.dumps(b.get('input', {})))))
        elif t == 'thinking': out.append(('thinking', len(b.get('thinking', '')) + len(b.get('signature', ''))))
        elif t == 'tool_result':
            x = b.get('content')
            out.append(('risultati dei tool', len(x) if isinstance(x, str) else sum(len(y.get('text', '')) for y in x or [] if isinstance(y, dict))))
    return out


def folded(kind, n):
    if kind == 'thinking': return 0
    if kind == 'risultati dei tool' and n > BIG_RESULT: return POINTER
    if kind == 'input dei tool' and n > BIG_INPUT: return POINTER
    return n


peaks, replies = [], {}  # replies: id della risposta -> [caratteri visibili, caratteri di thinking, output_tokens]
cut = time.time() - DAYS * 86400
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    desktop, hist, seen, best = False, [], set(), None
    for line in open(f, errors='replace'):
        try: r = json.loads(line)
        except Exception: continue
        if r.get('entrypoint') == 'claude-desktop': desktop = True
        if r.get('isSidechain'): continue
        if r.get('subtype') == 'compact_boundary': hist = []; continue
        if r.get('type') not in ('user', 'assistant', 'attachment'): continue
        m = r.get('message') or {}; u = m.get('usage'); row = blocks(r)
        if r['type'] == 'assistant' and u and m.get('model') != '<synthetic>':
            if m.get('id') not in seen:
                seen.add(m['id'])
                ctx = sum(u.get(k, 0) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
                if not best or ctx > best[0]: best = (ctx, list(hist))  # il contesto di questa richiesta è la cronologia fino a qui
            e = replies.setdefault(m.get('id'), [0, 0, 0])
            for kind, n in row: e[kind == 'thinking'] += n
            e[2] = max(e[2], u.get('output_tokens', 0) or 0)
        hist.append(row)
    if desktop and best and best[0] >= 200_000: peaks.append(best)
if not peaks: sys.exit('nessuna sessione desktop con picco oltre 200k negli ultimi %d giorni' % DAYS)

# output_tokens = a * visibile + b * thinking, minimi quadrati senza intercetta
pts = [e for e in replies.values() if e[2] > 0]
sxx, sxy, syy = sum(v * v for v, _, _ in pts), sum(v * t for v, t, _ in pts), sum(t * t for _, t, _ in pts)
sxo, syo = sum(v * o for v, _, o in pts), sum(t * o for _, t, o in pts); det = sxx * syy - sxy * sxy
A, B = (sxo * syy - syo * sxy) / det, (syo * sxx - sxo * sxy) / det
err = st.median(abs(A * v + B * t - o) / o for v, t, o in pts)
print('calibrazione su %d risposte: %.3f token per carattere visibile, %.3f per carattere di thinking (errore mediano %.0f%%)' % (len(pts), A, B, 100 * err))
tok = lambda kind, n: n * (B if kind == 'thinking' else A)

old, tail, sizes, out = collections.Counter(), collections.Counter(), collections.Counter(), []
for ctx, hist in peaks:
    t, i = 0, len(hist)
    while i > 0 and t < TAIL: i -= 1; t += sum(tok(k, n) for k, n in hist[i])
    saved = 0
    for row in hist[:i]:
        for kind, n in row:
            old[kind] += tok(kind, n); saved += tok(kind, n - folded(kind, n))
            if kind == 'risultati dei tool': sizes['oltre soglia' if n > BIG_RESULT else 'sotto soglia'] += n
    for row in hist[i:]:
        for kind, n in row: tail[kind] += tok(kind, n)
    explained = sum(tok(k, n) for row in hist for k, n in row)
    out.append((ctx, ctx - saved, (ctx - explained) / ctx))
pct = lambda c: {k: '%.0f%%' % (100 * v / sum(c.values())) for k, v in c.most_common(8)}
print('sessioni con picco oltre 200k: %d | resto non spiegato dai transcript: mediana %.0f%% del contesto' % (len(out), 100 * st.median(o[2] for o in out)))
print('parte vecchia (prima della coda di %dk token), in token stimati:' % (TAIL // 1000), pct(old))
print('coda:', pct(tail))
print('risultati dei tool vecchi, per dimensione:', pct(sizes))
res = sorted(o[1] for o in out)
print('contesto al picco: mediana %dk | dopo il fold: mediana %dk, p90 %dk, massimo %dk' % (st.median(o[0] for o in out) / 1000, st.median(res) / 1000, res[int(.9 * (len(res) - 1))] / 1000, res[-1] / 1000))
print('rapporto dopo/prima: mediana %.0f%%' % (100 * st.median(o[1] / o[0] for o in out)))
