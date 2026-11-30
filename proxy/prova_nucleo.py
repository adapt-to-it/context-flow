"""Prova di accettazione di proxy/fold_nucleo.py. Uso: python3 proxy/prova_nucleo.py"""
import copy, json, os, stat, sys, tempfile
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

# input dei tool grandi, promemoria doppi, file ripristinati
import hashlib
from fold_tipi import NOTA_INPUT, SEGNO
d2 = os.path.join(tempfile.mkdtemp(), "s", "originali")
PIU = {"input": 2000, "doppi": True, "ripristinati": True}
R, Z, A = "Concise output style is active. Be concise.", "The user hasn't heard from you in a while", "The following deferred tools are now available"
cmd = "echo " + "x" * 3000
rip = "<system-reminder>\nResult of calling the Read tool:\n" + "riga\n" * 400 + "</system-reminder>"
chiamata = {"type": "text", "text": "<system-reminder>\nCalled the Read tool with the following input: {}\n</system-reminder>"}
ix = {"command": cmd, "description": "prova", "timeout": 5}
m2 = [
    {"role": "user", "content": [chiamata, {"type": "text", "text": rip}, {"type": "text", "text": "vai"}]},   # 0: apre un turno
    {"role": "system", "content": R},                                                                        # 1: testata, primo visto
    {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                      {"type": "tool_use", "id": "toolu_x", "name": "Bash", "input": ix},
                                      {"type": "tool_use", "id": "toolu_y", "name": "Edit", "input": {"edits": ["e" * 3000]}},  # nessuna stringa di primo livello
                                      {"type": "tool_use", "id": "toolu_z", "name": "Read", "input": {"file_path": "/x"}}]},   # 2
    {"role": "user", "content": [ris("toolu_x", "fatto"), ris("toolu_y", "fatto"), ris("toolu_z", "fatto")]},  # 3
    {"role": "system", "content": R},                                                                        # 4: doppio
    {"role": "system", "content": [{"type": "text", "text": Z}, {"type": "text", "text": R}, {"type": "text", "text": "altro"}]},  # 5
    {"role": "system", "content": [{"type": "text", "text": R}, {"type": "text", "text": Z}]},                # 6: tutti doppi
    {"role": "system", "content": [{"type": "text", "text": R, "cache_control": {"type": "ephemeral"}}]},     # 7: segnato, resta
    {"role": "system", "content": A},                                                                        # 8
    {"role": "system", "content": A},                                                                        # 9: non ripetibile, resta
    {"role": "user", "content": "nuovo turno"},                                                              # 10: apre un turno
    {"role": "system", "content": R},                                                                        # 11: testata, resta
    {"role": "system", "content": [{"type": "text", "text": R}]},                                             # 12: testata in fila, resta
    {"role": "assistant", "content": [{"type": "text", "text": "fine"}]},                                     # 13
    {"role": "system", "content": R},                                                                        # 14: doppio
]
o2 = copy.deepcopy(m2)
fr = os.path.join(d2, "r_" + hashlib.sha1(rip.encode("utf-8")).hexdigest()[:16] + ".txt")
srip = rip[:INIZIO] + NOTA.format(n=len(rip), path=fr) + "\n</system-reminder>"
ix2 = dict(ix, command=cmd[:INIZIO] + NOTA_INPUT.format(n=len(cmd), path=os.path.join(d2, "toolu_x.input.json")))
lj = lambda x: len(json.dumps(x, ensure_ascii=False))
attesi = [len(rip) - len(srip), 0, lj(ix) - lj(ix2), 0, len(R) - len(SEGNO), len(R), len(R) + len(Z) - len(SEGNO), 0, 0, 0, 0, 0, 0, 0, len(R) - len(SEGNO)]
assert n.risparmi(m2, d2, 800, True, PIU) == attesi, (n.risparmi(m2, d2, 800, True, PIU), attesi)
assert n.risparmi(m2, d2, 800, True) == [0] * 15 and m2 == o2 and not os.path.exists(d2)
esito = n.piega(m2, 15, d2, 800, True, PIU)
assert esito == {"tolti": sum(attesi), "blocchi": 0, "thinking": 0, "input": 1, "doppi": 5, "ripristinati": 1}, esito
assert m2[0]["content"] == [chiamata, {"type": "text", "text": srip}, {"type": "text", "text": "vai"}], m2[0]
assert m2[2]["content"][1]["input"] == ix2 and m2[2]["content"][2:] == o2[2]["content"][2:] and m2[2]["content"][0] == o2[2]["content"][0]
assert m2[4]["content"] == SEGNO and m2[14]["content"] == SEGNO and m2[6]["content"] == [{"type": "text", "text": SEGNO}]
assert m2[5]["content"] == [{"type": "text", "text": Z}, {"type": "text", "text": "altro"}]
assert all(m2[i] == o2[i] for i in (1, 3, 7, 8, 9, 10, 11, 12, 13))
assert json.load(open(os.path.join(d2, "toolu_x.input.json"), encoding="utf-8")) == ix and open(fr, encoding="utf-8").read() == rip
assert sorted(os.listdir(d2)) == sorted(["toolu_x.input.json", os.path.basename(fr)])
p2 = copy.deepcopy(m2)
assert n.piega(m2, 15, d2, 800, True, PIU)["tolti"] == 0 and m2 == p2, "piegare due volte non cambia nulla"
meta = copy.deepcopy(o2)
n.piega(meta, 5, d2, 800, True, PIU)
assert meta[:5] == p2[:5] and meta[5:] == o2[5:], "ciò che sta prima della frontiera non dipende da dove sta la frontiera"
# ciò che non si deve toccare: testi dell'utente e dell'assistente, riassunti, blocchi segnati, promemoria lunghi
lungo_r = "x" * 400 + R
m3 = [{"role": "system", "content": R}, {"role": "user", "content": R},
      {"role": "assistant", "content": [{"type": "text", "text": R}, {"type": "text", "text": rip}]},
      {"role": "user", "content": [{"type": "text", "text": "riassunto " + rip}, {"type": "text", "text": rip, "cache_control": {"type": "ephemeral"}}]},
      {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}, {"role": "system", "content": lungo_r}, {"role": "system", "content": lungo_r}]
o3 = copy.deepcopy(m3)
assert n.risparmi(m3, d2, 800, True, PIU) == [0] * 7, n.risparmi(m3, d2, 800, True, PIU)
assert n.piega(m3, 7, d2, 800, True, PIU)["tolti"] == 0 and m3 == o3
print("nucleo del fold: ok")
