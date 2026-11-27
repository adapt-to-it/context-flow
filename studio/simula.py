"""Simulatore delle politiche di fold sul log del proxy: rigioca le richieste con una frontiera e una coda.
Tipi e costanti in studio/simula_tipi.py. Uso: python3 simula.py [cartella_log=~/.claude/context-flow/log]"""
import glob, json, os, sys
from simula_tipi import INF, PESO_LETTURA, PESO_LETTURA_BASE, PESO_SCRITTURA, SOGLIA, Esito, Politica


def carica(cartella_log):
    """Richieste del log in ordine di t: dalla prima riga con il campo ombra, solo /v1/messages con status 200 e usage."""
    richieste, partito = [], False
    for f in sorted(glob.glob(os.path.join(cartella_log, "passante-*.jsonl"))):
        with open(f, encoding="utf-8") as fh:
            for riga in fh:
                try:
                    r = json.loads(riga)
                except ValueError:  # riga troncata mentre il proxy scrive
                    continue
                if not partito:
                    if "ombra" not in r: continue
                    partito = True
                if r.get("path") != "/v1/messages" or r.get("status") != 200 or not r.get("usage"): continue
                u = json.loads(r["usage"])
                richieste.append({"t": r["t"], "session": r.get("session"), "model": r.get("model"),
                                  "tipo": (r.get("thread") or {}).get("type") or None,
                                  "read": u.get("cache_read_input_tokens") or 0,
                                  "creation": u.get("cache_creation_input_tokens") or 0,
                                  "input": u.get("input_tokens") or 0, "ombra": r.get("ombra")})
    richieste.sort(key=lambda q: q["t"])
    return richieste


class _Stato:
    """Stato del fold di una catena: profilo e k del create che l'ha aperta, frontiera F e i valori che ne derivano."""
    def __init__(self, conv, profilo, fissi, k, ctx0, F):
        self.conv, self.profilo, self.fissi, self.k, self.ctx0 = conv, profilo, fissi, k, ctx0
        self.F = F
        self.R = k * sum(p[2] + p[3] for p in profilo[:F])            # tolti(F)
        self.base = k * fissi
        self.pos = self.base + k * sum(p[1] for p in profilo[:F])     # pos(F)


class _Conv:
    """Conversazione: ultimo profilo, frontiera F, ora dell'ultima richiesta, picchi di contesto."""
    def __init__(self):
        self.profilo, self.F, self.ultima = [], 0, None
        self.picco_reale, self.picco_sim = 0, 0


def _prefisso(vecchio, nuovo):
    return len(vecchio) <= len(nuovo) and all(a[0] == b[0] and a[1] == b[1] for a, b in zip(vecchio, nuovo))


def _coda(profilo, k, T):
    """Il più grande i con k·Σ_{j≥i} caratteri ≥ T; len(profilo) se T ≤ 0, 0 se nessuno."""
    if T <= 0: return len(profilo)
    acc = 0.0
    for i in range(len(profilo) - 1, -1, -1):
        acc += k * profilo[i][1]
        if acc >= T: return i
    return 0


def _libera(s, F1):
    """Token in più che lo stato s toglierebbe portando la frontiera a F1."""
    return s.k * sum(p[2] + p[3] for p in s.profilo[s.F:F1])


def _frazione(read, s):
    if s.pos == s.base: return 1.0
    return min(max((read - s.base) / (s.pos - s.base), 0.0), 1.0)


def _cache(q, s):
    """Letti, scritti e contesto simulati di una richiesta che eredita lo stato s (senza avanzamento)."""
    f = _frazione(q["read"], s)
    return q["read"] - f * s.R, q["creation"] + q["input"] - (1 - f) * s.R, q["read"] + q["creation"] + q["input"] - s.R


def _avanza(q, s, F1):
    """Avanzamento da s alla frontiera F1: ritorna (nuovo stato, letti, scritti, contesto simulato)."""
    ctx = q["read"] + q["creation"] + q["input"]
    f = _frazione(q["read"], s)
    nuovo = _Stato(s.conv, s.profilo, s.fissi, s.k, s.ctx0, F1)
    ctx_sim = ctx - nuovo.R
    letti = min(q["read"] - f * s.R, s.pos - s.R)
    return nuovo, letti, ctx_sim - letti, ctx_sim


def _peso(modello):
    m = modello or ""
    for prefisso, peso in PESO_LETTURA.items():
        if m.startswith(prefisso): return peso
    return PESO_LETTURA_BASE


def simula(richieste, politica):
    e = Esito()
    indice = {}                 # (sessione, modello, read+creation) -> stato della richiesta più recente con quel totale
    per_sessione, convs = {}, []
    for q in sorted(richieste, key=lambda q: q["t"]):
        t, read, creation, inp = q["t"], q["read"], q["creation"], q["input"]
        ctx = read + creation + inp
        scritti_in = creation + inp
        e.richieste += 1
        stato, conv = None, None
        letti, scritti, ctx_sim = read, scritti_in, ctx          # senza stato: sim = reale
        if q["tipo"] == "continue":
            padre = (q["session"], q["model"], read)
            if padre in indice:
                e.collegate += 1
                stato = indice[padre]
            else:
                e.non_collegate += 1
            if stato is not None:
                conv = stato.conv
                letti, scritti, ctx_sim = _cache(q, stato)
                if politica.provoca and ctx - stato.R >= politica.alta:
                    F1 = _coda(stato.profilo, stato.k, politica.coda - (ctx - stato.ctx0))
                    if F1 > stato.F and _libera(stato, F1) >= politica.guadagno:
                        e.provocati += 1
                        stato, letti, scritti, ctx_sim = _avanza(q, stato, F1)
                        conv.F = F1
        elif q["tipo"] == "create" and q["ombra"] is not None:
            om = q["ombra"]
            profilo, fissi = om["profilo"], om["sistema"] + om["tool"]
            lista = per_sessione.setdefault(q["session"], [])
            candidati = [c for c in lista if _prefisso(c.profilo, profilo)]
            if candidati:
                conv = max(candidati, key=lambda c: (len(c.profilo), c.ultima))
                pausa, F = t - conv.ultima, conv.F
            else:
                conv = _Conv()
                lista.append(conv)
                convs.append(conv)
                pausa, F = 0, 0
            conv.profilo = profilo
            chars = fissi + sum(p[1] for p in profilo)
            k = ctx / chars if chars else 0.0
            antico = _Stato(conv, profilo, fissi, k, ctx, F)
            F1 = _coda(profilo, k, politica.coda)
            avanza = False
            if F1 > F and pausa >= politica.freddo:
                e.avanzamenti_freddo += 1
                avanza = True
            elif F1 > F and ctx - antico.R >= politica.alta and _libera(antico, F1) >= politica.guadagno:
                e.avanzamenti_caldo += 1
                avanza = True
            if avanza:
                stato, letti, scritti, ctx_sim = _avanza(q, antico, F1)
                conv.F = F1
            else:
                stato = antico
                letti, scritti, ctx_sim = _cache(q, antico)
        if conv is not None:
            conv.ultima = t
            conv.picco_reale = max(conv.picco_reale, ctx)
            conv.picco_sim = max(conv.picco_sim, ctx_sim)
        peso = _peso(q["model"])
        e.letti_reali += read
        e.scritti_reali += scritti_in
        e.letti_sim += letti
        e.scritti_sim += scritti
        e.peso_reale += read * peso + scritti_in * PESO_SCRITTURA
        e.peso_sim += letti * peso + scritti * PESO_SCRITTURA
        e.per_richiesta.append((ctx, ctx_sim, letti, scritti))
        indice[(q["session"], q["model"], read + creation)] = stato
    e.picchi_reali = [c.picco_reale for c in convs]
    e.picchi_sim = [c.picco_sim for c in convs]
    return e


def etichetta(p):
    return "coda %d alta %s%s%s" % (p.coda, "INF" if p.alta == INF else int(p.alta), " provoca" if p.provoca else "",
                                    " guadagno %d" % p.guadagno if p.guadagno else "")


def politiche():
    yield "nessun fold", Politica(coda=50000, alta=INF, freddo=INF)
    for coda in (30000, 50000):
        for alta in (INF, 300000, 250000, 200000):
            yield etichetta(Politica(coda=coda, alta=alta)), Politica(coda=coda, alta=alta)
    for coda in (30000, 50000):
        for alta in (300000, 250000, 200000):
            for guadagno in (0, 20000):
                p = Politica(coda=coda, alta=alta, provoca=True, guadagno=guadagno)
                yield etichetta(p), p


def main():
    cartella = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/context-flow/log")
    richieste = carica(cartella)
    for nome, p in politiche():
        e = simula(richieste, p)
        peso = 100 * e.peso_sim / e.peso_reale if e.peso_reale else 0.0
        print("%-46s peso sim/reale %5.1f%%  scritti reali %7.1f M sim %7.1f M  letti reali %8.1f M sim %8.1f M  "
              "picchi >= %d: reali %d sim %d  avanzamenti freddo %d caldo %d provocati %d"
              % (nome, peso, e.scritti_reali / 1e6, e.scritti_sim / 1e6, e.letti_reali / 1e6, e.letti_sim / 1e6,
                 SOGLIA, sum(x >= SOGLIA for x in e.picchi_reali), sum(x >= SOGLIA for x in e.picchi_sim),
                 e.avanzamenti_freddo, e.avanzamenti_caldo, e.provocati))


if __name__ == "__main__":
    main()
