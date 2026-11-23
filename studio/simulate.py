"""Replays the real request sequences under other compaction thresholds and strategies."""
import pickle, statistics as st
sessions = pickle.load(open('/tmp/fjc-study/sessions.pkl', 'rb'))

def sequence(s):
    """Per request: tokens appended since the previous one, and whether the cache was cold."""
    reqs = s['reqs']; base = min(60_000, min(r['ctx'] for r in reqs))
    deltas = [b['ctx'] - a['ctx'] for a, b in zip(reqs, reqs[1:]) if not b['after'] and b['ctx'] >= a['ctx']]
    typical = st.median(deltas) if deltas else 1500
    seq = [(reqs[0]['ctx'] - base, True)]
    for a, b in zip(reqs, reqs[1:]):
        if b['after'] or b['ctx'] < a['ctx']: seq.append((typical, False))       # a real compaction hides the growth here
        else: seq.append((b['ctx'] - a['ctx'], b['read'] < 0.5 * a['ctx'] and a['ctx'] > 60_000))
    return base, seq

def run(threshold, keep):
    read = written = compactions = folded_in = 0
    for s in sessions:
        base, seq = sequence(s); c = base
        for grow, cold in seq:
            if c + grow > threshold and c > base + 20_000:
                folded_in += (c - base) * (1 - keep)                             # what the summary model reads
                c = base + keep * (c - base); compactions += 1
                read += base; written += c - base + grow                         # all but the system part is written again
            elif cold: written += c + grow
            else: read += c; written += grow
            c += grow
    return read, written, compactions, folded_in

real_read = sum(r['read'] for s in sessions for r in s['reqs']); real_written = sum(r['written'] for s in sessions for r in s['reqs'])
print('real, 7 days:            read %7.0fM  written %6.1fM  compactions %d' % (real_read / 1e6, real_written / 1e6, sum(len(s['comps']) for s in sessions)))
rows = []
for name, keep in (('shorten only (keeps ~50%)', 0.5), ('fold (keeps ~25%)', 0.25)):
    for t in (367_000, 300_000, 250_000, 200_000, 170_000, 140_000):
        rows.append((name, t, *run(t, keep)))
base_r, base_w = next((r[2], r[3]) for r in rows if r[0].startswith('shorten') and r[1] == 367_000)
print('%-26s %7s %9s %9s %6s %10s   cost vs today (write = 12.5x read | 20x read)' % ('strategy', 'compact', 'read', 'written', 'n', 'Haiku in'))
for name, t, rd, wr, n, fi in rows:
    rel = lambda w: 100 * (rd + w * wr) / (base_r + w * base_w)
    print('%-26s %6dk %8.0fM %8.1fM %6d %9.1fM   %5.0f%% | %5.0f%%' % (name, t // 1000, rd / 1e6, wr / 1e6, n, fi / 1e6 if name.startswith('fold') else 0, rel(12.5), rel(20)))
