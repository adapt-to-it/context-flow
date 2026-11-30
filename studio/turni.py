"""Confronta sui transcript di Claude Code le politiche di frontiera del fold, con la cache com'è dal vivo: una voce
si rilegge solo se c'è un punto (cache_control) dove è stata scritta e il testo fino a lì non è cambiato. Ogni create
che avanza scrive da sé una voce alla sua fine (il punto di Claude Code sull'ultimo messaggio); il fold ha `punti`
punti liberi per rileggerne una e, se avanzano, per scriverne una alla frontiera nuova.
Token dai caratteri a K fisso; tool e prompt valgono BASE. Uso: python3 turni.py [giorni=6]"""
import bisect, datetime, glob, json, os, sys, time
K, BASE, W, INF = 0.4, 45000, 2.0, float('inf')
NOTA2 = 300  # caratteri della nota che sostituisce i passi intermedi di un turno piegato al secondo livello
TH = 0.7  # quota dei thinking del transcript che arriva all'API: al picco il proxy ne misura 53k, il transcript 76k
GIORNI = float(sys.argv[1]) if len(sys.argv) > 1 else 6


def conversazioni():
    """Per ogni tratto tra due compattazioni: messaggi (caratteri, piegabili, inizio di turno) e richieste."""
    for p in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
        if os.stat(p).st_mtime < time.time() - GIORNI * 86400: continue
        M, Q, visti, prima = [], [], set(), 0
        for riga in open(p, errors='replace'):
            try: r = json.loads(riga)
            except ValueError: continue
            if r.get('isSidechain') or r.get('type') not in ('user', 'assistant') or 'timestamp' not in r: continue
            m = r.get('message') or {}; c = m.get('content')
            B = [b for b in (c if isinstance(c, list) else [{'type': 'text', 'text': c or ''}]) if isinstance(b, dict)]
            car = fold = txt = inp = small = stub = 0
            for b in B:
                if b.get('type') == 'tool_result':
                    x = b.get('content'); n = len(x) if isinstance(x, str) else sum(len(y.get('text', '')) for y in x or [] if isinstance(y, dict))
                    fold += n - 370 if n > 800 else 0
                    if n > 800: stub += 370
                    else: small += n
                elif b.get('type') == 'thinking': n = TH * (len(b.get('thinking', '')) + len(b.get('signature', ''))); fold += n
                elif b.get('type') == 'tool_use': n = len(json.dumps(b.get('input', {}))); inp += n
                else: n = len(b.get('text', '')); txt += n
                car += n
            if r['type'] == 'assistant' and m.get('id') not in visti:
                visti.add(m.get('id')); u = m.get('usage') or {}
                rd, wr = u.get('cache_read_input_tokens') or 0, (u.get('cache_creation_input_tokens') or 0) + (u.get('input_tokens') or 0)
                t = datetime.datetime.fromisoformat(r['timestamp'].replace('Z', '+00:00')).timestamp()
                if prima >= 100000 and 0 < rd + wr < 0.6 * prima:  # compattazione (anche non marcata): tratto nuovo
                    yield M, Q
                    M, Q = [], []
                if rd + wr: Q.append((t, len(M), rd, wr, 0.025 if 'fable' in (m.get('model') or '') else 0.05)); prima = rd + wr
            M.append((car, fold, r['type'] == 'user' and not r.get('isMeta') and not any(b.get('type') == 'tool_result' for b in B), (txt, inp, small, stub), r['type']))
        if Q: yield M, Q


def simula(convs, turno=False, tieni=0, coda=30000, alta=250000, G=20000, Gt=10000, freddo=3600, punti=1, provoca_turno=True, minimo=0,
           tieni2=None, testo2=True):
    """tieni2: a freddo piega al secondo livello i turni chiusi, tranne gli ultimi tieni2. Di ogni turno restano il messaggio
    dell'utente e l'ultimo dell'assistente; chiamate, risultati piccoli e sostituti vanno in un file (una nota di NOTA2
    caratteri). Con testo2 va via anche il testo intermedio."""
    e = dict(tolti=0, tolti2=0, reale=0, sim=0, freddo=0, freddo2=0, turno=0, turno404=0, mezzo=0, picchi=[0, 0], grandi=[0, 0, 0], cime=[])
    for M, Q in convs:
        cc, cf, c2, inizi, fine, cur = [0], [0], [0], [], {}, None
        for i, m in enumerate(M):
            if m[2]: inizi.append(i)
            elif m[4] == 'assistant' and inizi: fine[inizi[-1]] = i  # ultimo messaggio dell'assistente del turno
        for i, (car, fold, ini, (txt, inp, small, stub), role) in enumerate(M):
            cc.append(cc[-1] + K * car); cf.append(cf[-1] + K * fold)
            if ini: cur, nota = i, NOTA2
            via = 0
            if cur is not None and not ini and fine.get(cur) != i:
                via, nota = inp + small + stub + (txt if testo2 else 0) - nota, 0
            c2.append(c2[-1] + K * via)
        F, F2, voci, t0, pr, ps = 0, 0, [], None, 0, 0
        for t, j, rd, wr, wl in Q:
            ctx, pausa, t0 = rd + wr, (t - t0 if t0 else 0), t
            primo = turno and j > 0 and M[j - 1][2]
            Fx = max(0, min(j, bisect.bisect_right(cc, cc[j] - coda) - 1))  # frontiera con la coda in token
            if primo:  # a inizio turno: fino all'inizio del turno corrente, o di `tieni` turni prima
                k = bisect.bisect_right(inizi, j - 1) - 1 - tieni
                Fx = inizi[k] if k >= 0 else 0
            g, tipo = cf[max(Fx, F)] - cf[F], None
            k2 = bisect.bisect_right(inizi, j - 1) - 1 - tieni2 if tieni2 is not None and pausa >= freddo else -1
            n2 = inizi[k2] if k2 >= 0 and inizi[k2] > F2 and c2[inizi[k2]] > c2[F2] else None
            if (g > 0 or n2) and pausa >= freddo: tipo = 'freddo'
            elif primo and g >= Gt and ctx - cf[F] - c2[F2] >= minimo and (pausa >= 300 or provoca_turno): tipo = 'turno' if pausa >= 300 else 'turno404'
            elif g >= G and ctx - cf[F] - c2[F2] >= alta: tipo = 'mezzo'
            if tipo:
                Fx = max(Fx, F)
                if n2: e['tolti2'] += c2[n2] - c2[F2]; e['freddo2'] += 1; F2, voci, Fx = n2, [], max(Fx, n2)
                voci = [(E, FE) for E, FE in voci if cf[min(Fx, E)] == cf[FE]]  # voci il cui testo non cambia
                letti = max(0, min([rd, ctx - cf[Fx] - c2[F2]] + [ctx - (cc[j] - cc[E]) - cf[FE] - c2[min(F2, E)] for E, FE in voci[-1:]] + ([] if voci else [BASE])))
                voci = sorted(voci + [(j, Fx)] + ([(Fx, Fx)] if punti >= 2 or not voci else []))
                e['tolti'] += cf[Fx] - cf[F]; F = Fx; e[tipo] += 1
            else:
                letti = rd - (cf[F] + c2[F2]) * min(1, rd / max(1, ctx - (cc[j] - cc[F])))
            dopo = ctx - cf[F] - c2[F2]
            e['reale'] += wl * rd + W * wr; e['sim'] += wl * letti + W * (dopo - letti)
            pr, ps = max(pr, ctx), max(ps, dopo)
            if ctx >= 200000: e['grandi'] = [a + b for a, b in zip(e['grandi'], (1, ctx, dopo))]
        e['picchi'] = [e['picchi'][0] + (pr >= 360000), e['picchi'][1] + (ps >= 360000)]
        e['cime'].append((pr, ps))
    return e


if __name__ == '__main__':
    C = list(conversazioni())
    print('tratti di conversazione: %d, richieste: %d' % (len(C), sum(len(q) for _, q in C)))
    for nome, pol in [('nessun fold', dict(alta=INF, freddo=INF)), ('in servizio: coda 30k, alta 250k, 1 punto', {}), ('idem, 2 punti', dict(punti=2)),
                      ('inizio turno, coda zero, guadagno 5k', dict(turno=True, Gt=5000)), ('inizio turno, coda zero, guadagno 10k', dict(turno=True)),
                      ('inizio turno, coda zero, guadagno 20k', dict(turno=True, Gt=20000)), ('inizio turno, tiene 1 turno, 1 punto', dict(turno=True, tieni=1)),
                      ('inizio turno, tiene 1 turno, 2 punti', dict(turno=True, tieni=1, punti=2))]:
        e = simula(C, **pol); n = max(1, e['grandi'][0])
        print('%-42s costo %5.1f%%  oltre 360k: %2d→%2d  richieste ≥200k: %dk→%dk  avanzamenti: freddo %d, inizio turno %d (+%d con 404), a metà turno %d'
              % (nome, 100 * e['sim'] / e['reale'], *e['picchi'], e['grandi'][1] / n / 1000, e['grandi'][2] / n / 1000, e['freddo'], e['turno'], e['turno404'], e['mezzo']))
