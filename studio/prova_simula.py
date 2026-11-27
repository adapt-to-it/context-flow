"""Prova di accettazione di studio/simula.py: un caso calcolato a mano e gli invarianti sul log vero del proxy.
Uso: python3 studio/prova_simula.py [cartella_log]"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import simula
from simula_tipi import INF, Politica


def r(t, tipo, read, creation, ombra=None):
    return {"t": t, "session": "s", "model": "claude-opus-5-5", "tipo": tipo, "read": read, "creation": creation, "input": 0, "ombra": ombra}


def vicino(a, b):
    return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


# Caso a mano: 20.000 caratteri e 10.000 token al primo create, quindi 0,5 token per carattere.
p1 = [["u", 1000, 0, 0, 0], ["a", 1000, 0, 400, 0], ["u", 10000, 9000, 0, 0], ["a", 2000, 0, 0, 0], ["u", 1000, 0, 0, 0]]
p2 = p1 + [["a", 1000, 0, 0, 0], ["u", 6000, 5000, 0, 0], ["a", 2000, 0, 0, 0]]
caso = [r(0, "create", 0, 10000, {"sistema": 3000, "tool": 2000, "profilo": p1}),      # a caldo: frontiera 3, tolti 4.700
        r(10, "continue", 10000, 500),                                                # figlio del primo
        r(5000, "create", 2500, 12000, {"sistema": 3000, "tool": 2000, "profilo": p2})]  # a freddo: frontiera 7, tolti 7.200
e = simula.simula(caso, Politica(coda=1000, alta=8000))
attesi = [(10000, 5300, 0, 5300), (10500, 5800, 5300, 500), (14500, 7300, 2500, 4800)]
assert len(e.per_richiesta) == 3, e.per_richiesta
for visto, atteso in zip(e.per_richiesta, attesi):
    assert all(vicino(a, b) for a, b in zip(visto, atteso)), (visto, atteso)
assert (e.collegate, e.non_collegate, e.avanzamenti_caldo, e.avanzamenti_freddo, e.provocati) == (1, 0, 1, 1, 0), e
assert vicino(e.letti_reali, 12500) and vicino(e.scritti_reali, 22500) and vicino(e.letti_sim, 7800) and vicino(e.scritti_sim, 10600), e
assert vicino(e.peso_reale, 45625) and vicino(e.peso_sim, 21590), (e.peso_reale, e.peso_sim)
assert e.picchi_reali == [14500] and vicino(e.picchi_sim[0], 7300), (e.picchi_reali, e.picchi_sim)
fermo = simula.simula(caso, Politica(coda=1000, alta=INF, freddo=INF))
assert all(vicino(x[0], x[1]) for x in fermo.per_richiesta) and vicino(fermo.peso_sim, fermo.peso_reale), fermo
print("caso a mano: ok")

# Invarianti sul log vero.
richieste = simula.carica(sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.claude/context-flow/log"))
assert len(richieste) > 1000, len(richieste)
fermo = simula.simula(richieste, Politica(coda=50000, alta=INF, freddo=INF))
assert fermo.collegate >= 0.99 * (fermo.collegate + fermo.non_collegate), (fermo.collegate, fermo.non_collegate)
assert vicino(fermo.peso_sim, fermo.peso_reale) and fermo.avanzamenti_freddo == fermo.avanzamenti_caldo == fermo.provocati == 0
for pol in (Politica(coda=50000), Politica(coda=50000, alta=250000), Politica(coda=30000, alta=200000, provoca=True)):
    e = simula.simula(richieste, pol)
    assert len(e.per_richiesta) == e.richieste == fermo.richieste and len(e.picchi_reali) == len(e.picchi_sim)
    for ctx, ctx_sim, letti, scritti in e.per_richiesta:
        assert ctx_sim <= ctx + 1 and letti >= -1 and scritti >= -1 and abs(letti + scritti - ctx_sim) <= 1, (pol, ctx, ctx_sim, letti, scritti)
    assert vicino(e.peso_reale, fermo.peso_reale) and e.letti_sim <= e.letti_reali + 1, pol
    assert (e.provocati > 0) <= pol.provoca and (e.avanzamenti_caldo > 0) <= (pol.alta < INF), pol
    print(pol, "peso %.1f%%" % (100 * e.peso_sim / e.peso_reale), "avanzamenti", e.avanzamenti_freddo, e.avanzamenti_caldo, e.provocati)
print("invarianti sul log: ok")
