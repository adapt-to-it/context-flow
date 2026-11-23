"""Replays the week's real request sequences: today's fold (rewrites all) against a chain of blocks (earlier folds untouched)."""
import sys
exec(open(''+__import__('os').path.dirname(__import__('os').path.abspath(__file__))+'/flow.py').read().split('def run(')[0])
ENGINE = 367_000

def run(policy, at=150_000, grow_min=30_000, G=60_000, block=2_500, tail=4_000, limit=120_000, mid_turn=False, prefix_read=True):
    read = written = folds = engine = merges = 0; ctxs = []
    for s in sessions:
        base = s['base']; ctx = max(base, s['reqs'][0][3] - s['reqs'][0][1]); pending = ctx - base; cur = -1
        floor = base            # context right after the last fold: everything above it is raw
        last = ctx              # context at the last fold of today's policy
        def chain(c):           # fold the raw part into one block plus a short tail; returns context, tokens to write
            res = min(c - floor, block + tail)
            return floor + res, (res if prefix_read else floor + res - base)
        for t, grow, cold, _ in s['reqs']:
            ended = t != cur and cur >= 0; cur = t
            if policy == 'today' and ended and at and ctx > at and ctx - last >= grow_min:
                ctx = base + 0.25 * (ctx - base); pending = ctx - base; last = ctx; folds += 1
            if policy == 'chain' and (ended or mid_turn) and ctx - floor >= G:
                if floor - base > limit:                       # too many blocks: merge them, all written again
                    ctx = base + 0.25 * (floor - base) + block + tail; pending = ctx - base; merges += 1
                else: ctx, pending = chain(ctx)
                floor = ctx; folds += 1
            if ctx + grow > ENGINE and ctx > base + 20_000:    # the engine's own threshold, mid-turn
                engine += 1
                if policy == 'chain' and ctx - floor > 20_000: ctx, pending = chain(ctx); floor = ctx
                else: ctx = base + 0.25 * (ctx - base); pending = ctx - base; floor = last = ctx
            if cold: written += ctx + grow
            else: read += ctx - pending; written += pending + grow
            pending = 0; ctx += grow; ctxs.append(ctx)
    ctxs.sort()
    return read / 1e6, written / 1e6, folds, engine, merges, ctxs[len(ctxs) // 2] / 1e3

rows = [('nessun fold a fine turno', run('none')), ('oggi 0.10.5: a 150k, riscrive tutto', run('today')), ('oggi, soglia 100k', run('today', at=100_000))]
for G in (30_000, 60_000, 100_000): rows.append(('blocchi: ogni %dk di crescita' % (G // 1000), run('chain', G=G)))
rows.append(('blocchi 60k, coda 10k', run('chain', G=60_000, tail=10_000)))
rows.append(('blocchi 60k, prefisso NON letto', run('chain', G=60_000, prefix_read=False)))
rows.append(('blocchi 60k anche a metà turno (proxy)', run('chain', G=60_000, mid_turn=True)))
b = rows[0][1]
print('%-40s %7s %8s %6s %7s %6s %8s  %s' % ('politica', 'letti', 'scritti', 'fold', 'motore', 'fusi', 'mediana', 'peso vs nessun fold (scrittura = 40x | 80x lettura)'))
for name, r in rows:
    w = lambda k: 100 * (r[0] + k * r[1]) / (b[0] + k * b[1])
    print('%-40s %6.0fM %7.1fM %6d %7d %6d %7.0fk  %4.0f%% | %4.0f%%' % (name, *r, w(40), w(80)))
