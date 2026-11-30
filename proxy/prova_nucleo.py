"""Prova di accettazione di proxy/fold_nucleo.py. Uso: python3 proxy/prova_nucleo.py"""
import copy, os, stat, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fold_nucleo as n
from fold_tipi import INIZIO, NOTA

d = os.path.join(tempfile.mkdtemp(), "s", "originali")
lungo = "abc " * 500  # 2.000 caratteri


def ris(i, content, **altro):
    return dict({"type": "tool_result", "tool_use_id": i, "content": content}, **altro)


def sostituto(i, testo):
    return testo[:INIZIO] + NOTA.format(n=len(testo), path=os.path.join(d, i + ".txt"))


msgs = [
    {"role": "user", "content": "ciao"},
    {"role": "assistant", "content": [{"type": "thinking", "thinking": "p" * 300, "signature": "s" * 50},
                                      {"type": "redacted_thinking", "data": "r" * 40}, {"type": "text", "text": "ok"},
                                      {"type": "tool_use", "id": "toolu_a", "name": "Read", "input": {}}]},
    {"role": "user", "content": [
        ris("toolu_a", lungo, cache_control={"type": "ephemeral"}),                      # si piega, cache_control resta
        ris("toolu_b", [{"type": "text", "text": lungo}, {"type": "text", "text": "fine"}]),  # lista di soli testi: si piega
        ris("toolu_c", "corto"),                                                          # sotto soglia
        ris("toolu_d", [{"type": "text", "text": lungo}, {"type": "image", "source": {}}]),  # con immagine: resta
        ris("../e", lungo),                                                               # id non valido: resta
        ris("toolu_f", [{"type": "text", "text": lungo, "cache_control": {"type": "ephemeral"}}])]},  # cache_control dentro: resta
    {"role": "assistant", "content": [{"type": "thinking", "thinking": "q" * 100, "signature": ""}]},  # soli thinking: resta
    {"role": "user", "content": [ris("toolu_g", lungo)]},
]
orig = copy.deepcopy(msgs)
sa, sb = 2000 - len(sostituto("toolu_a", lungo)), 2004 - len(sostituto("toolu_b", lungo + "fine"))
assert sa > 1000 and sa == 2000 - len(sostituto("toolu_g", lungo))

assert n.risparmi(msgs, d, 800, True) == [0, 390, sa + sb, 0, sa], n.risparmi(msgs, d, 800, True)
assert n.risparmi(msgs, d, 800, False) == [0, 0, sa + sb, 0, sa]
assert n.risparmi(msgs, d, 5000, True) == [0, 390, 0, 0, 0]
assert msgs == orig and not os.path.exists(d), "risparmi non deve modificare né scrivere"

esito = n.piega(msgs, 3, d, 800, True)
assert esito == {"tolti": 390 + sa + sb, "blocchi": 2, "thinking": 2}, esito
assert msgs[0] == orig[0] and msgs[3:] == orig[3:]
assert msgs[1]["content"] == orig[1]["content"][2:]
a, b = msgs[2]["content"][:2]
assert a == ris("toolu_a", sostituto("toolu_a", lungo), cache_control={"type": "ephemeral"}), a
assert b == ris("toolu_b", sostituto("toolu_b", lungo + "fine")), b
assert msgs[2]["content"][2:] == orig[2]["content"][2:]
assert sorted(os.listdir(d)) == ["toolu_a.txt", "toolu_b.txt"]
assert open(os.path.join(d, "toolu_b.txt"), encoding="utf-8").read() == lungo + "fine"
assert stat.S_IMODE(os.stat(d).st_mode) == 0o700

piegati = copy.deepcopy(msgs)
assert n.piega(msgs, 3, d, 800, True) == {"tolti": 0, "blocchi": 0, "thinking": 0} and msgs == piegati, "piegare due volte non cambia nulla"
altra = copy.deepcopy(orig)
n.piega(altra, 3, d, 800, True)
assert altra == piegati, "stesso ingresso, stessa uscita"
with open(os.path.join(d, "toolu_g.txt"), "w") as f:
    f.write("già scritto")
n.piega(copy.deepcopy(orig), 5, d, 800, False)
assert open(os.path.join(d, "toolu_g.txt")).read() == "già scritto", "un originale esistente non si riscrive"

corpo = {"model": "m1", "messages": orig}
segnato = copy.deepcopy(corpo)
segnato["messages"][0] = {"role": "user", "content": [{"type": "text", "text": "ciao", "cache_control": {"type": "ephemeral"}}]}
testo = {"model": "m1", "messages": [{"role": "user", "content": [{"type": "text", "text": "ciao"}]}]}
assert len(n.chiave(corpo)) == 16 and n.chiave(corpo) == n.chiave({"model": "m1", "messages": orig[:1]})
assert n.chiave(segnato) == n.chiave(testo) and n.chiave(dict(corpo, model="m2")) != n.chiave(corpo)
assert n.chiave({"model": "m1", "messages": [{"role": "user", "content": "altro"}]}) != n.chiave(corpo)
assert n.chiave({"model": "m1", "messages": []}) == ""
assert n.impronta(orig[1]) == n.impronta(piegati[1]) and len(n.impronta(orig[1])) == 16, "l'impronta ignora i thinking"
assert n.impronta(orig[2]) != n.impronta(piegati[2]) and n.impronta(segnato["messages"][0]) == n.impronta(testo["messages"][0])

assert n.coda([100, 100, 100, 100], 1.0, 150) == 2 and n.coda([100, 100, 100, 100], 0.5, 150) == 1
assert n.coda([100] * 4, 1.0, 1000) == 0 and n.coda([100] * 4, 1.0, 0) == 4 and n.coda([], 1.0, 10) == 0

# punti di cache
cc = {"type": "ephemeral", "ttl": "1h"}
body = {"system": [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}], "tools": [{"name": "t", "input_schema": {}}],
        "messages": [{"role": "user", "content": "stringa"},
                     {"role": "assistant", "content": [{"type": "text", "text": "ok"}, {"type": "thinking", "thinking": "x", "signature": ""}]},
                     {"role": "user", "content": [{"type": "image", "source": {}}]},
                     {"role": "user", "content": [{"type": "text", "text": "fine", "cache_control": cc}]}]}
assert n.punti(body) == [{"type": "ephemeral"}, cc] and n.punti({"messages": []}) == []
assert n.segna(body["messages"], 2, cc) == (1, 1), "immagine e stringa si saltano, il thinking pure"
assert body["messages"][1]["content"][0]["cache_control"] == cc and body["messages"][1]["content"][0]["cache_control"] is not cc
assert "cache_control" not in body["messages"][1]["content"][1] and body["messages"][0]["content"] == "stringa"
assert n.segna(body["messages"], 2, cc) == (1, 0) and n.segna(body["messages"], 0, cc) is None and len(n.punti(body)) == 3
print("nucleo del fold: ok")
