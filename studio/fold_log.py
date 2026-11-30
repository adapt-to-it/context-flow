"""Riassume per sessione cosa ha fatto il fold (campo `fold` del log del proxy, vedi proxy/fold.py): solo numeri.
Per ogni sessione: progetto, ultimo contesto reale, create visti, avanzamenti per motivo, 404 provocati, frontiere
azzerate, errori, e l'ultimo create (contesto reale, stima dopo il fold, token tolti).
Uso: python3 fold_log.py [ore=6] [cartella_log]"""
import collections, glob, json, os, sys, time

ORE = float(sys.argv[1]) if len(sys.argv) > 1 else 6
LOGDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser('~/.claude/context-flow/log')
progetti = {os.path.basename(p)[:-6]: os.path.basename(os.path.dirname(p))
            for p in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl'))}
S = collections.defaultdict(lambda: {'n': 0, 'create': 0, 'motivi': collections.Counter(), 'provocati': 0, 'azzerate': 0,
                                     'errori': 0, 'asciutto': False, 'ctx': 0, 't': 0, 'ultimo': None, 'modello': ''})
da = time.time() - ORE * 3600
for f in sorted(glob.glob(os.path.join(LOGDIR, 'passante-*.jsonl')))[-2:]:
    for line in open(f):
        try: r = json.loads(line)
        except ValueError: continue
        if r.get('t', 0) < da or r.get('path') != '/v1/messages' or not r.get('thread'): continue
        s = S[r.get('session') or '?']
        u = json.loads(r['usage']) if r.get('usage') else {}
        ctx = sum(u.get(k, 0) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
        s['n'] += 1; s['errori'] += bool(r.get('fold_error'))
        if ctx >= s['ctx'] or r['t'] - s['t'] > 600: s['modello'] = (r.get('model') or '')[7:]
        s['ctx'], s['t'] = ctx or s['ctx'], r['t']
        fo = r.get('fold')
        if not fo: continue
        s['asciutto'] = bool(fo.get('asciutto'))
        if fo.get('provoca'): s['provocati'] += 1; continue
        s['create'] += 1; s['motivi'][fo.get('motivo')] += 1; s['azzerate'] += bool(fo.get('azzerata'))
        s['ultimo'] = (ctx, fo['stima'], fo['F'], fo['tolti'], fo.get('ms'))
for sid, s in sorted(S.items(), key=lambda x: -x[1]['t']):
    m = {k or 'nessuno': v for k, v in s['motivi'].items()}
    print('%s  %-34s %-10s %3d min fa  contesto %4dk  richieste %4d  create col fold %2d %s  provocati %d  azzerate %d  errori %d%s'
          % (sid, progetti.get(sid, '?')[-34:], s['modello'][:10], (time.time() - s['t']) / 60, s['ctx'] / 1000, s['n'], s['create'], m,
             s['provocati'], s['azzerate'], s['errori'], '  (asciutto)' if s['asciutto'] else ''))
    if s['ultimo']:
        print('      ultimo create: contesto reale %dk, stima dopo il fold %dk, frontiera %d, caratteri tolti %d, %s ms' % (
            s['ultimo'][0] / 1000, s['ultimo'][1] / 1000, s['ultimo'][2], s['ultimo'][3], s['ultimo'][4]))
