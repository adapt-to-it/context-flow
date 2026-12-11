"""Prova di accettazione di proxy/fold_nucleo.py. Uso: python3 proxy/prova_nucleo.py"""
import copy, json, os, stat, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fold_nucleo as n
from fold_tipi import INIZIO, NOTA

d = os.path.join(tempfile.mkdtemp(), "s", "originali")
lungo = "abc " * 500  # 2.000 caratteri


def _solo_proprietario(cartella):
    # Su Windows i bit di modo non esistono: la cartella eredita i permessi del profilo utente
    return os.name == "nt" or stat.S_IMODE(os.stat(cartella).st_mode) == 0o700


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
assert _solo_proprietario(d)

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

# --- secondo livello: dei turni chiusi restano messaggio dell'utente, testata, promemoria e risposta finale
import hashlib
from fold_tipi import NOTA_TURNO, SOGLIA_TURNO
_u = lambda t: {"role": "user", "content": t}
_s = lambda t: {"role": "system", "content": t}
_a = lambda *bl: {"role": "assistant", "content": list(bl)}
_tx = lambda t: {"type": "text", "text": t}
_tu = lambda i, **inp: {"type": "tool_use", "id": i, "name": "Read" if "file_path" in inp else "Bash", "input": inp}
_tr = lambda i, t, *altri: {"role": "user", "content": [{"type": "tool_result", "tool_use_id": i, "content": t}] + list(altri)}
def _storia():
    return [_u("primo"), _s("testata"),                                                             # 0 1
            _a(_tx("guardo"), _tu("t1", command="ls " * 400)), _tr("t1", "x" * 900), _s("a metà"),  # 2 3 4
            _a(_tu("t2", command="pwd")), _tr("t2", "ok"), _a(_tx("risposta finale")),              # 5 6 7
            _u("secondo"), _a(_tu("t3", command="echo " * 500)), _tr("t3", "y" * 2000),             # 8 9 10
            _a(_tx("finale due")), _s("in coda"),                                                   # 11 12
            _u("terzo"), _a(_tu("t4", command="z" * 3000)), _tr("t4", "w" * 3000),                  # 13 14 15: senza finale
            _u("quarto"), _a(_tx("risposta"))]                                                      # 16 17
def _nota(d2, tolti):
    h = hashlib.sha1(n.canonico(tolti).encode()).hexdigest()[:16]
    return os.path.join(d2, "turno_%s.json" % h)
M = _storia(); prima = copy.deepcopy(M)
assert n.inizi_turno(M) == [0, 8, 13, 16]
d2 = os.path.join(tempfile.mkdtemp(), "o")
nuovi, info = n.livello2(M, 0, 16, d2)
assert M == prima, "livello2 non modifica la lista che riceve"
f1, f2 = _nota(d2, [M[2], M[3], M[5], M[6]]), _nota(d2, [M[9], M[10]])
n1, n2 = NOTA_TURNO.format(n=4, path=f1), NOTA_TURNO.format(n=2, path=f2)
attesi = [M[0], M[1], _s(n1), M[4], M[7], M[8], _s(n2), M[11], M[12]] + M[13:]
assert nuovi == attesi, [m["role"] for m in nuovi]
assert all(x is y for x, y in zip(nuovi[:2] + nuovi[3:6] + nuovi[7:], attesi[:2] + attesi[3:6] + attesi[7:])), "stessi oggetti"
assert info == {"turni": 2, "indici": [2, 3, 5, 6, 9, 10], "note": len(n1) + len(n2)}, info
assert json.load(open(f1, encoding="utf-8")) == [M[2], M[3], M[5], M[6]] and json.load(open(f2, encoding="utf-8")) == [M[9], M[10]]
assert _solo_proprietario(d2)
# da e protetti limitano i turni toccati; scrivi False non scrive
assert n.livello2(M, 8, 16, d2)[1]["indici"] == [9, 10] and n.livello2(M, 0, 13, d2, {8})[1]["indici"] == [2, 3, 5, 6]
assert n.livello2(M, 0, 12, d2)[1]["indici"] == [2, 3, 5, 6], "il turno deve stare tutto prima di F2"
d3 = os.path.join(tempfile.mkdtemp(), "o")
assert n.livello2(M, 0, 16, d3, (), False)[1]["indici"] == [2, 3, 5, 6, 9, 10] and not os.path.exists(d3)
# un punto di cache su un intermedio non cambia né la forma né il file
M2 = _storia(); M2[3]["content"][0]["cache_control"] = {"type": "ephemeral"}
assert n.livello2(M2, 0, 16, d2)[0][2] == _s(n1)
# turni che non si chiudono: immagine in un risultato, blocco sconosciuto, testo dell'utente a metà, coppia spezzata, turno piccolo
def _non(cambia):
    X = _storia(); cambia(X)
    return 2 not in n.livello2(X, 0, 16, d2, (), False)[1]["indici"]
assert _non(lambda X: X[3]["content"][0].__setitem__("content", [{"type": "image", "source": {}}]))
assert _non(lambda X: X[2]["content"].append({"type": "server_tool_use", "id": "s1"}))
assert _non(lambda X: X[3]["content"].append(_tx("aspetta, cambia strada")))
assert _non(lambda X: X[6]["content"][0].__setitem__("tool_use_id", "altro"))
assert _non(lambda X: (X[2]["content"][1]["input"].__setitem__("command", "ls"), X[3]["content"][0].__setitem__("content", "x")))
assert SOGLIA_TURNO > 100
# ... e quelli che si chiudono lo stesso: promemoria accanto al risultato, thinking tra gli intermedi
assert not _non(lambda X: X[3]["content"].append(_tx("<system-reminder>\nnota\n</system-reminder>")))
assert not _non(lambda X: X[2]["content"].insert(0, {"type": "thinking", "thinking": "mm", "signature": "s"}))
# riletti: i turni di cui un turno recente ha riletto un originale (risultato, input o il file del turno)
def _con(*letture):
    X = _storia()
    for i, percorso in enumerate(letture):
        X += [_u("ancora %d" % i), _a(_tu("r%d" % i, file_path=percorso)), _tr("r%d" % i, "letto"), _a(_tx("ok"))]
    return X
assert n.riletti(_con(os.path.join(d2, "t1.txt")), d2, 3) == {0}
assert n.riletti(_con(os.path.join(d2, "t3.input.json")), d2, 3) == {8}
assert n.riletti(_con(f2, os.path.join(d2, "t4.txt")), d2, 3) == {8, 13}
assert n.riletti(_con(os.path.join(d2, "t1.txt"), "/tmp/altro.txt", "/tmp/b.txt"), d2, 2) == set(), "la rilettura è troppo vecchia"
assert n.riletti(_con("/altrove/t1.txt"), d2, 3) == set()

# --- fold lungo: i turni scelti, interi, vanno in un file; ogni serie di turni consecutivi diventa un messaggio system
from fold_tipi import NOTA_LUNGO, LINEA_LUNGO
def _valida(msgs):
    # la regola dell'API: un messaggio system segue uno user, anche attraverso altri system
    prec = None
    for m in msgs:
        if m["role"] == "system" and prec != "user":
            return False
        if m["role"] != "system":
            prec = m["role"]
    return True
def _lungo(d, msgs):
    return os.path.join(d, "lungo_%s.json" % hashlib.sha1(n.canonico(msgs).encode()).hexdigest()[:16])
M = _storia(); prima = copy.deepcopy(M)
d4 = os.path.join(tempfile.mkdtemp(), "o")
nuovi, info = n.livello3(M, [M[8], M[13]], d4)
assert M == prima, "livello3 non modifica la lista che riceve"
g1, g2 = _lungo(d4, M[8:13]), _lungo(d4, M[13:16])
nota = NOTA_LUNGO + LINEA_LUNGO.format(testo="secondo", path=g1) + LINEA_LUNGO.format(testo="terzo", path=g2)
assert nuovi == M[:8] + [M[16], _s(nota)] + M[17:], [m["role"] for m in nuovi]
assert all(x is y for x, y in zip(nuovi[:9] + nuovi[10:], M[:8] + M[16:])), "stessi oggetti"
assert _valida(nuovi)
assert info == {"turni": 2, "indici": list(range(8, 16)), "note": len(nota)}, info
assert json.load(open(g1, encoding="utf-8")) == M[8:13] and json.load(open(g2, encoding="utf-8")) == M[13:16]
assert _solo_proprietario(d4)
# il primo turno e l'ultimo non si archiviano mai; conta l'identità del messaggio, non l'uguaglianza
assert n.livello3(M, [M[0], M[16]], d4)[1]["turni"] == 0
assert n.livello3(M, [copy.deepcopy(M[8])], d4)[1]["turni"] == 0
# turni non consecutivi: due messaggi system
nuovi, info = n.livello3(M, [M[8]], d4)
assert nuovi == M[:8] + [M[13], _s(NOTA_LUNGO + LINEA_LUNGO.format(testo="secondo", path=g1))] + M[14:] and _valida(nuovi) and info["indici"] == list(range(8, 13))
d5 = os.path.join(tempfile.mkdtemp(), "o")
assert n.livello3(M, [M[8], M[13]], d5, False)[1]["turni"] == 2 and not os.path.exists(d5)
# testo della riga: senza promemoria, spazi compressi, al più TESTO_LUNGO caratteri
X = [_u("primo"), _a(_tx("r")),
     {"role": "user", "content": [_tx("<system-reminder>\nx\n</system-reminder>"), _tx("  riga uno\n\n riga   due " + "k" * 200)]},
     _a(_tx("ok")), _u("ultimo"), _a(_tx("fine"))]
riga = n.livello3(X, [X[2]], d5, False)[0][3]["content"]
assert riga == NOTA_LUNGO + LINEA_LUNGO.format(testo=("riga uno riga due " + "k" * 200)[:100], path=_lungo(d5, X[2:4])), riga
# i messaggi che aggiungono o tolgono strumenti restano in contesto, dopo la nota, nel loro ordine
add = {"role": "system", "content": [_tx("<system-reminder>nuovi</system-reminder>"), {"type": "tool_addition", "tool": {"type": "custom", "definition": {"name": "T"}}}]}
rem = {"role": "system", "content": [{"type": "tool_removal", "tool_name": "T"}]}
Z = [_u("primo"), _a(_tx("r")), _u("secondo"), add, _a(_tx("ok")), _u("terzo"), rem, _a(_tx("ok")), _u("quarto"), _a(_tx("fine"))]
nuovi, info = n.livello3(Z, [Z[2]], d5, False)
assert nuovi == Z[:2] + [Z[5], _s(NOTA_LUNGO + LINEA_LUNGO.format(testo="secondo", path=_lungo(d5, Z[2:5]))), add] + Z[6:], [m["role"] for m in nuovi]
assert nuovi[4] is add and _valida(nuovi) and info["indici"] == [2, 4], info
# file toccati: i percorsi negli input dei tool, tra due indici
Y = [_u("a"), _a(_tu("r1", file_path="/p/a.py")), _tr("r1", "ok"), _a(_tx("ok")),
     _u("b"), _a(_tu("r2", path="/p/b"), _tu("r3", notebook_path="/p/c.ipynb"), _tu("r4", command="ls /p/z")), _tr("r2", "ok"), _a(_tx("ok"))]
assert n.file_toccati(Y, 0, 4) == {"/p/a.py"} and n.file_toccati(Y, 4, 8) == {"/p/b", "/p/c.ipynb"}
assert n.file_toccati(Y, 0, 8) == {"/p/a.py", "/p/b", "/p/c.ipynb"} and n.file_toccati(Y, 2, 4) == set()
# immagini dei risultati dei tool: ognuna diventa una nota, il file decodificato resta su disco
import base64
from fold_tipi import NOTA_IMMAGINE
d6 = os.path.join(tempfile.mkdtemp(), "s", "originali")
png, jpg = b"\x89PNG\r\n\x1a\nfinto", b"\xff\xd8finto"
_img = lambda tipo, dati, **altro: dict({"type": "image", "source": {"type": "base64", "media_type": tipo, "data": base64.b64encode(dati).decode()}}, **altro)
I = [{"role": "user", "content": "guarda"},
     {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_img1", "name": "shot", "input": {}}]},
     {"role": "user", "content": [ris("toolu_img1", [{"type": "text", "text": "fatto"}, _img("image/png", png), _img("image/jpeg", jpg),
                                                   _img("image/png", png, cache_control={"type": "ephemeral"}), _img("image/tiff", png)])]},
     {"role": "assistant", "content": [{"type": "text", "text": "visto"}]}]
I0 = copy.deepcopy(I)
nota1, nota2 = (NOTA_IMMAGINE.format(path=os.path.join(d6, "toolu_img1_%d.%s" % x)) for x in ((1, "png"), (2, "jpg")))
PIU_I = dict(PIU, immagini=True)
assert n.risparmi(I, d6, 800, True, PIU_I) == [0, 0, -len(nota1) - len(nota2), 0] and I == I0
assert n.risparmi(I, d6, 800, True, PIU) == [0, 0, 0, 0]  # senza la voce immagini non si piegano
esito = n.piega(I, 3, d6, 800, True, PIU_I)
assert esito == {"tolti": -len(nota1) - len(nota2), "blocchi": 0, "thinking": 0, "input": 0, "doppi": 0, "ripristinati": 0, "immagini": 2}, esito
c = I[2]["content"][0]["content"]
assert c == [I0[2]["content"][0]["content"][0], {"type": "text", "text": nota1}, {"type": "text", "text": nota2}] + I0[2]["content"][0]["content"][3:], c
assert open(os.path.join(d6, "toolu_img1_1.png"), "rb").read() == png and open(os.path.join(d6, "toolu_img1_2.jpg"), "rb").read() == jpg
assert sorted(os.listdir(d6)) == ["toolu_img1_1.png", "toolu_img1_2.jpg"]
# base64 guasto: la nota resta, il file no (non si scrive spazzatura)
G = copy.deepcopy(I0)
G[2]["content"][0]["content"][1]["source"]["data"] = "non base64!"
d7 = os.path.join(tempfile.mkdtemp(), "s", "originali")
n.piega(G, 3, d7, 800, True, PIU_I)
assert G[2]["content"][0]["content"][1] == {"type": "text", "text": NOTA_IMMAGINE.format(path=os.path.join(d7, "toolu_img1_1.png"))}
assert sorted(os.listdir(d7)) == ["toolu_img1_2.jpg"]
print("nucleo del fold: ok")
