"""Riassume le misure d'ombra del proxy (campo `ombra` delle righe `create`, vedi proxy/ombra.py): di cosa sono fatti
i contesti veri e quanto ne toglierebbe un fold senza modello di ciò che sta prima di una coda recente.
I token si ricavano dai caratteri con il rapporto della richiesta stessa (token di ingresso / caratteri del corpo).
Uso: python3 ombra.py [coda_token=50000] [contesto_minimo=150000] [cartella_log]"""
import collections, glob, json, os, statistics as st, sys

args = sys.argv[1:] + ['50000', '150000', os.path.expanduser('~/.claude/context-flow/log')][len(sys.argv) - 1:]
TAIL, MIN_CTX, LOGDIR = int(args[0]), int(args[1]), args[2]

rows = []
for f in sorted(glob.glob(os.path.join(LOGDIR, 'passante-*.jsonl'))):
    for line in open(f):
        if '"ombra"' not in line: continue
        r = json.loads(line)
        u = json.loads(r['usage']) if r.get('usage') else {}
        ctx = sum(u.get(k, 0) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
        if r.get('status') == 200 and ctx: rows.append((r, r['ombra'], ctx))
if not rows: sys.exit('nessuna riga d\'ombra nel log')

kinds, ratios, big = collections.Counter(), [], []
for r, o, ctx in rows:
    chars = o['sistema'] + o['tool'] + sum(p[1] for p in o['profilo'])
    k = ctx / chars; ratios.append(k)
    kinds['prompt di sistema'] += o['sistema']; kinds['definizioni dei tool'] += o['tool']
    for name, n in o['tipi'].items(): kinds[name] += n
    if ctx < MIN_CTX: continue
    t, i = 0, len(o['profilo'])
    while i > 0 and t < TAIL: i -= 1; t += o['profilo'][i][1] * k
    old = o['profilo'][:i]
    big.append({'ctx': ctx, 'dopo': ctx - sum(p[2] + p[3] for p in old) * k, 'risultati_input': sum(p[2] for p in old) * k,
                'thinking': sum(p[3] for p in old) * k, 'system': sum(p[1] for p in old if p[0] == 's') * k, 'modello': r.get('model')})

t0, t1 = rows[0][0]['t'], rows[-1][0]['t']
print('create misurati: %d in %d sessioni, %.1f ore | token per carattere: mediana %.3f' % (len(rows), len({r['session'] for r, _, _ in rows}), (t1 - t0) / 3600, st.median(ratios)))
tot = sum(kinds.values())
print('composizione (caratteri):', {k: '%.0f%%' % (100 * v / tot) for k, v in kinds.most_common(9)})
if not big: sys.exit('nessun create oltre %dk token' % (MIN_CTX // 1000))
med = lambda key: st.median(b[key] for b in big) / 1000
dopo = sorted(b['dopo'] for b in big)
print('create oltre %dk: %d | contesto mediano %dk | dopo il fold: mediana %dk, p90 %dk | rapporto mediano %.0f%%' % (MIN_CTX // 1000, len(big), med('ctx'), st.median(dopo) / 1000, dopo[int(.9 * (len(dopo) - 1))] / 1000, 100 * st.median(b['dopo'] / b['ctx'] for b in big)))
print('  tolti prima della coda di %dk (mediane): risultati e input dei tool %dk, thinking %dk' % (TAIL // 1000, med('risultati_input'), med('thinking')))
print('  non toccati ma candidati: messaggi di ruolo system prima della coda, mediana %dk' % med('system'))
