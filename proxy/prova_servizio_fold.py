"""Prova di accettazione di proxy/fold.py: una conversazione finta, dal primo create al 404 provocato.
Soglie piccole (in token) e 0,4 token per carattere. Uso: python3 proxy/prova_servizio_fold.py"""
import importlib.util, json, os, sys, tempfile
QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, QUI)
BASE = tempfile.mkdtemp()
os.environ["CF_FOLD"] = BASE
import ombra

S, ALTRA = "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"
json.dump({"sessioni": [S, "../x"], "coda": 3000, "alta": 10000, "guadagno": 1000, "freddo": 3600, "provoca": True,
           "pausa_provoca": 600, "thinking": True, "soglia": 800}, open(os.path.join(BASE, "fold.json"), "w"))
adesso = [1_000_000.0]


def carica():
    """Carica il modulo come fa passante.py; l'orologio è quello della prova."""
    spec = importlib.util.spec_from_file_location("piega", os.path.join(QUI, "fold_rs.py" if os.environ.get("CF_FOLD_RS") else "fold.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.ora = lambda: adesso[0]
    return m


def coppia(i, n=1):
    """Un messaggio dell'assistente con n chiamate e il messaggio dell'utente con gli n risultati (2.800 caratteri o più l'uno)."""
    usi = [{"type": "tool_use", "id": "toolu_%03d" % (i + j), "name": "Read", "input": {"file_path": "/x"}} for j in range(n)]
    ris = [{"type": "tool_result", "tool_use_id": "toolu_%03d" % (i + j), "content": ("riga %d " % (i + j)) * 400} for j in range(n)]
    return [{"role": "assistant", "content": [{"type": "thinking", "thinking": "t" * 500, "signature": "s" * 100},
                                              {"type": "text", "text": "ok"}] + usi},
            {"role": "user", "content": ris}]


def corpo(messaggi, prev=None):
    thread = {"type": "continue", "previous_message_id": prev} if prev else {"type": "create"}
    return json.dumps({"model": "claude-opus-5-5", "thread": thread, "system": "", "tools": [], "messages": messaggi},
                      ensure_ascii=False, separators=(",", ":")).encode()


def manda(m, plain, sessione=S):
    rec = {"path": "/v1/messages", "session": sessione}
    return rec, m.richiesta(rec, plain)


def ident(n):
    return "msg_01Prova%014dAbCdEf" % n


def rispondi(m, rec, n, inviato, ctx=None):
    """Inizio dello stream di risposta, in due pezzi: identificativo del messaggio e usage."""
    o = ombra.misura(json.loads(inviato))
    ctx = ctx or int(0.4 * (o["sistema"] + o["tool"] + sum(p[1] for p in o["profilo"])))
    b = ('event: message_start\ndata: {"type":"message_start","message":{"model":"claude-opus-5-5","id":"%s","type":"message",'
         '"role":"assistant","content":[],"usage":{"input_tokens":3,"cache_creation_input_tokens":%d,'
         '"cache_read_input_tokens":0,"output_tokens":1}}}\n\n' % (ident(n), ctx - 3)).encode()
    m.risposta(rec, b[:90])
    m.risposta(rec, b[90:])


m = carica()
storia = [{"role": "user", "content": "inizio"}]
for i in range(4): storia += coppia(i)

# 1. sessione non attiva o non valida: solo la misura d'ombra
rec, out = manda(m, corpo(storia), ALTRA)
assert out is None and "fold" not in rec and "ombra" in rec, rec.keys()
rec, out = manda(m, corpo(storia), "../x")
assert out is None and "fold" not in rec

# 2. create piccolo: niente da piegare
p = corpo(storia); rec, out = manda(m, p)
assert out is None and rec["fold"]["F"] == 0 and rec["fold"]["motivo"] is None and "ombra" in rec, rec
rispondi(m, rec, 1, p)

# 3. create oltre la soglia alta: avanza a caldo e piega ciò che sta prima della frontiera
for i in range(4, 10): storia += coppia(i)
rec, out = manda(m, corpo(storia))
F, dopo = rec["fold"]["F"], json.loads(out)["messages"]
assert rec["fold"]["motivo"] == "caldo" and 0 < F < len(storia) and dopo[F:] == storia[F:], rec["fold"]
for a, b in zip(storia[1:F], dopo[1:F]):
    if a["role"] == "assistant":
        assert b["content"] == [x for x in a["content"] if x["type"] != "thinking"]
    else:
        x, y = a["content"][0]["content"], b["content"][0]["content"]
        assert y.startswith(x[:200]) and "context-flow" in y and len(y) < 800, y
assert open(os.path.join(BASE, "fold", S, "originali", "toolu_000.txt"), encoding="utf-8").read() == "riga 0 " * 400
assert rec["fold"]["blocchi"] > 0 and rec["fold"]["thinking"] > 0 and rec["fold"]["tolti"] > 10000, rec["fold"]
assert all(v is None or isinstance(v, (int, float, bool)) or len(v) <= 16 for v in rec["fold"].values()), rec["fold"]
rispondi(m, rec, 2, out)

# 4. create successivo: stesso prefisso piegato, nessun avanzamento
storia += coppia(10)
rec, out = manda(m, corpo(storia))
assert rec["fold"]["motivo"] is None and rec["fold"]["F"] == F and json.loads(out)["messages"][:F] == dopo[:F], rec["fold"]
rispondi(m, rec, 3, out)

# 5. continue con il contesto sotto la soglia: passa com'è
delta = coppia(100, 6); storia += delta
p = corpo(delta[1:], ident(3)); rec, out = manda(m, p)
assert out is None and not (rec.get("fold") or {}).get("provoca"), rec.get("fold")
rispondi(m, rec, 4, p, ctx=11000)

# 6. continue con il contesto sopra la soglia: 404 provocato, e non due volte di fila
delta = coppia(106); storia += delta
p = corpo(delta[1:], ident(4)); rec, out = manda(m, p)
inviato = json.loads(out)
assert rec["fold"]["provoca"] is True and inviato["messages"] == delta[1:], rec["fold"]
assert inviato["thread"]["previous_message_id"] not in (ident(4), None) and len(inviato["thread"]["previous_message_id"]) == len(ident(4))
rec, out = manda(m, p)
assert out is None, "un solo 404 provocato per pausa_provoca"
# 6b. vicino alla compattazione la pausa non vale; le soglie si scalano sulla finestra del modello
cfg0 = json.load(open(os.path.join(BASE, "fold.json")))
json.dump(dict(cfg0, urgente=11000), open(os.path.join(BASE, "fold.json"), "w")); os.utime(os.path.join(BASE, "fold.json"), (1, 1))
rec, out = manda(m, p)
assert out is not None and rec["fold"]["provoca"], "sopra urgente si provoca anche durante la pausa"
json.dump(cfg0, open(os.path.join(BASE, "fold.json"), "w")); os.utime(os.path.join(BASE, "fold.json"), (2, 2))
c = m._impostazioni()
s5 = m._per_modello(c, "claude-sonnet-5-5")
assert s5["alta"] == c["alta"] * 250000 // 400000 and s5["urgente"] == 187500 and s5["guadagno"] == c["guadagno"], s5
assert m._per_modello(c, "claude-opus-5-5") is c and m._per_modello(c, "ignoto") is c and m._per_modello(c, None) is c
assert m._per_modello(c, "claude-haiku-5-5")["soglia_lungo"] == c["soglia_lungo"] // 2

# 7. il create che Claude Code rimanda: avanza perché provocato
rec, out = manda(m, corpo(storia))
assert rec["fold"]["motivo"] == "provocato" and rec["fold"]["F"] > F, rec["fold"]
F = rec["fold"]["F"]
rispondi(m, rec, 5, out)

# 8. dopo una pausa lunga: avanza a freddo
adesso[0] += 4000
for i in range(200, 203): storia += coppia(i)
rec, out = manda(m, corpo(storia))
assert rec["fold"]["motivo"] == "freddo" and rec["fold"]["F"] > F, rec["fold"]
F, ultimo = rec["fold"]["F"], json.loads(out)["messages"]
rispondi(m, rec, 6, out)

# 9. un proxy riavviato ritrova la frontiera sul disco
m = carica()
rec, out = manda(m, corpo(storia))
assert rec["fold"]["motivo"] is None and rec["fold"]["F"] == F and json.loads(out)["messages"] == ultimo, rec["fold"]

# 10. interruttore
open(os.path.join(BASE, "fold-spento"), "w").close()
rec, out = manda(m, corpo(storia))
assert out is None and "fold" not in rec
os.remove(os.path.join(BASE, "fold-spento"))

# 11. cronologia riscritta con lo stesso primo messaggio: la frontiera riparte da zero
riscritta = storia[:1]
for i in range(300, 300 + F): riscritta += coppia(i)
rec, out = manda(m, corpo(riscritta))
assert rec["fold"]["motivo"] == "caldo" and "context-flow" in json.loads(out)["messages"][2]["content"][0]["content"], rec["fold"]
rec, out = manda(m, corpo(riscritta[:5]))
assert out is None and rec["fold"]["F"] == 0, rec["fold"]

# 12. in asciutto (sessioni non elencate): stessi conti, ma la richiesta parte com'è e sul disco non si scrive nulla
json.dump({"sessioni": [S], "asciutto": True, "coda": 3000, "alta": 10000, "guadagno": 1000}, open(os.path.join(BASE, "fold.json"), "w"))
os.utime(os.path.join(BASE, "fold.json"), (adesso[0], adesso[0]))
rec, out = manda(m, corpo(storia), ALTRA)
assert out is None and rec["fold"]["asciutto"] is True and rec["fold"]["motivo"] == "caldo" and rec["fold"]["tolti"] > 10000, rec["fold"]
assert not os.path.exists(os.path.join(BASE, "fold", ALTRA, "originali"))
rec, out = manda(m, corpo(riscritta))
assert out is not None and "asciutto" not in rec["fold"], "la sessione elencata resta col fold vero"

# 13. punti di cache: la frontiera si segna con lo stesso cache_control che Claude Code mette in fondo
CC = {"type": "ephemeral", "ttl": "1h"}
json.dump({"sessioni": [S], "coda": 3000, "alta": 10000, "guadagno": 1000}, open(os.path.join(BASE, "fold.json"), "w"))
os.utime(os.path.join(BASE, "fold.json"), (adesso[0] + 1, adesso[0] + 1))


def segnata(messaggi, sistema=0):
    """Corpo di un create con il segno di Claude Code sull'ultimo blocco e `sistema` blocchi di sistema segnati."""
    b = json.loads(corpo(messaggi))
    b["messages"][-1]["content"][-1]["cache_control"] = CC
    b["system"] = [{"type": "text", "text": "s%d" % i, "cache_control": CC} for i in range(sistema)]
    return json.dumps(b, ensure_ascii=False, separators=(",", ":")).encode()


def segni(out):
    return [i for i, x in enumerate(json.loads(out)["messages"]) if isinstance(x["content"], list)
            and any(isinstance(y, dict) and y.get("cache_control") == CC for y in x["content"])]


nuova = [{"role": "user", "content": "terza conversazione"}]
for i in range(400, 410): nuova += coppia(i)
rec, out = manda(m, segnata(nuova))
F1 = rec["fold"]["F"]
assert rec["fold"]["motivo"] == "caldo" and (rec["fold"]["punti"], rec["fold"]["segnati"]) == (1, 1), rec["fold"]
assert segni(out) == [F1 - 1, len(nuova) - 1], (segni(out), F1)
rispondi(m, rec, 20, out)
adesso[0] += 4000
for i in range(410, 414): nuova += coppia(i)
rec, out = manda(m, segnata(nuova))
F2 = rec["fold"]["F"]
assert rec["fold"]["motivo"] == "freddo" and F2 > F1 and rec["fold"]["segnati"] == 2, rec["fold"]
assert segni(out) == [F1 - 1, F2 - 1, len(nuova) - 1], (segni(out), F1, F2)
rec, out = manda(m, segnata(nuova))
assert rec["fold"]["motivo"] is None and rec["fold"]["segnati"] == 1 and segni(out) == [F2 - 1, len(nuova) - 1], rec["fold"]
rec, out = manda(m, segnata(nuova, sistema=3))
assert (rec["fold"]["punti"], rec["fold"]["segnati"]) == (4, 0) and segni(out) == [len(nuova) - 1], rec["fold"]
for i in range(414, 418): nuova += coppia(i)
adesso[0] += 4000
rec, out = manda(m, segnata(nuova))
assert rec["fold"]["segnati"] == 2 and rec["fold"]["ttl"] == ["1h"], rec["fold"]
m.risposta(rec, b'{"type":"error","error":{"type":"invalid_request_error","message":"x"}}')
F2 = rec["fold"]["F"]
rec, out = manda(m, segnata(nuova))
assert rec["fold"]["segnati"] == 0 and segni(out) == [len(nuova) - 1], "dopo un rifiuto la conversazione non si segna più"
assert any(c.get("P") == [F2 - 1, None] for c in json.load(open(os.path.join(BASE, "fold", S, "stato.json"))).values()), "il punto si salva"

# 14. un solo punto libero: si tiene il punto vecchio finché la frontiera nuova non vale il doppio
quarta = [{"role": "user", "content": "quarta conversazione"}]
for i in range(500, 510): quarta += coppia(i)
rec, out = manda(m, segnata(quarta, sistema=2))
G1 = rec["fold"]["F"]
assert rec["fold"]["dove"] == [0, 2, 0, 1] and segni(out) == [G1 - 1, len(quarta) - 1], rec["fold"]
for i in range(510, 512): quarta += coppia(i)
adesso[0] += 4000
rec, out = manda(m, segnata(quarta, sistema=2))
assert rec["fold"]["F"] > G1 and segni(out) == [G1 - 1, len(quarta) - 1], (rec["fold"], segni(out), G1)
for i in range(512, 530): quarta += coppia(i)
adesso[0] += 4000
rec, out = manda(m, segnata(quarta, sistema=2))
G3 = rec["fold"]["F"]
assert G3 > 2 * G1 and segni(out) == [G3 - 1, len(quarta) - 1], (rec["fold"], segni(out), G1)
rec, out = manda(m, segnata(quarta, sistema=2))
assert rec["fold"]["motivo"] is None and segni(out) == [G3 - 1, len(quarta) - 1], (rec["fold"], segni(out))

# 15. inizio turno: si piega fino al messaggio dell'utente, e il punto di Claude Code diventa quello da rileggere
def imposta(passo, **voci):
    json.dump(dict({"sessioni": [S], "coda": 3000, "alta": 10 ** 9, "guadagno": 1000, "guadagno_turno": 1000, "minimo": 5000}, **voci),
              open(os.path.join(BASE, "fold.json"), "w"))
    os.utime(os.path.join(BASE, "fold.json"), (adesso[0] + passo, adesso[0] + passo))


def turno(testo):
    return [{"role": "assistant", "content": [{"type": "text", "text": "fatto"}]}, {"role": "user", "content": [{"type": "text", "text": testo}]}]


imposta(2)
quinta = turno("quinta conversazione")[1:]
for i in range(600, 606): quinta += coppia(i)
quinta += turno("secondo turno")
rec, out = manda(m, segnata(quinta, sistema=2))
T1, dopo = len(quinta) - 1, json.loads(out)["messages"]
assert rec["fold"]["motivo"] == "turno" and rec["fold"]["F"] == T1 and rec["fold"]["P"] == T1 and rec["fold"]["turno"], rec["fold"]
assert segni(out) == [T1] and rec["fold"]["segnati"] == 0 and "context-flow" in dopo[T1 - 2]["content"][0]["content"], segni(out)
rispondi(m, rec, 30, out)
delta = coppia(606, 3); quinta += delta
p = corpo(delta[1:], ident(30)); rec, out = manda(m, p)
assert out is None and "fold" not in rec, "a metà turno sotto la soglia alta non si provoca"
rispondi(m, rec, 31, p, ctx=9000)
quinta += turno("terzo turno")
rec, out = manda(m, corpo(quinta[-1:], ident(31)))
assert out is not None and rec["fold"]["provoca"] and rec["fold"]["turno"], rec.get("fold")
quinta[T1]["content"] = "secondo turno"  # Claude Code può rimandare a stringa il messaggio che aveva segnato
rec, out = manda(m, segnata(quinta, sistema=2))
T2, dopo = len(quinta) - 1, json.loads(out)["messages"]
assert rec["fold"]["motivo"] == "provocato" and rec["fold"]["F"] == T2 and rec["fold"]["P"] == T2, rec["fold"]
assert segni(out) == [T1, T2] and rec["fold"]["segnati"] == 1, (segni(out), rec["fold"])
assert dopo[T1]["content"] == [{"type": "text", "text": "secondo turno", "cache_control": CC}], dopo[T1]
imposta(3, minimo=10 ** 9)
quinta += coppia(609, 3) + turno("quarto turno")
rec, out = manda(m, segnata(quinta, sistema=2))
assert rec["fold"]["motivo"] is None and rec["fold"]["F"] == T2 and segni(out) == [T2, len(quinta) - 1], (rec["fold"], segni(out))

# 16. input dei tool grandi e promemoria doppi: si piegano, e la testata del turno resta intatta per la cache
imposta(4)
R = "Concise output style is active."


def passo(i):
    """Una coppia con un comando lungo, e un promemoria dopo il risultato."""
    a, u = coppia(i)
    a["content"][-1]["input"] = {"command": "echo " + "x" * 6000, "description": "d"}
    return [a, u, {"role": "system", "content": R}]


sesta = turno("sesta conversazione")[1:] + [{"role": "system", "content": R}]
for i in range(700, 705): sesta += passo(i)
sesta += turno("secondo turno") + [{"role": "system", "content": [{"type": "text", "text": R}]}]
rec, out = manda(m, segnata(sesta, sistema=2))
T, dopo = len(sesta) - 2, json.loads(out)["messages"]
assert rec["fold"]["motivo"] == "turno" and rec["fold"]["F"] == T and rec["fold"]["P"] == T + 1, rec["fold"]
assert rec["fold"]["input"] == 5 and rec["fold"]["doppi"] == 5 and segni(out) == [T + 1] and rec["fold"]["segnati"] == 0, (rec["fold"], segni(out))
assert "context-flow" in dopo[2]["content"][-1]["input"]["command"] and len(dopo[2]["content"][-1]["input"]["command"]) < 700
assert dopo[1]["content"] == R and dopo[4]["content"] == "…" and dopo[T + 1]["content"] == [{"type": "text", "text": R, "cache_control": CC}]
assert json.load(open(os.path.join(BASE, "fold", S, "originali", "toolu_700.input.json")))["command"] == "echo " + "x" * 6000

# 17. l'API rifiuta la richiesta piegata: passante.py rimanda l'originale e quella conversazione non si piega più
rec, out = manda(m, segnata(sesta, sistema=2))
assert out is not None
m.rifiutata(rec)
assert rec["fold"]["rifiutata"] is True
rec, out = manda(m, segnata(sesta, sistema=2))
assert out is None and rec["fold"] == {"conv": rec["fold"]["conv"], "rotta": True}, rec["fold"]
rec, out = manda(carica(), segnata(sesta, sistema=2))
assert out is None and rec["fold"].get("rotta"), "il blocco sopravvive al riavvio"
rec, out = manda(m, segnata(quinta, sistema=2))
assert out is not None and "rotta" not in rec["fold"], "le altre conversazioni continuano"

# 18. secondo livello: a freddo i turni chiusi più vecchi si riducono a messaggio dell'utente e risposta finale
def imposta(**voci):
    percorso = os.path.join(BASE, "fold.json")
    json.dump(dict({"sessioni": [S], "coda": 3000, "alta": 10000, "guadagno": 1000, "guadagno_turno": 1000, "minimo": 0,
                    "freddo": 3600, "soglia": 800}, **voci), open(percorso, "w"))
    imposta.t = getattr(imposta, "t", os.stat(percorso).st_mtime) + 10
    os.utime(percorso, (imposta.t, imposta.t))
def turno(i, testo):
    return ([{"role": "user", "content": testo}] + coppia(i, 2) + coppia(i + 2, 2)
            + [{"role": "assistant", "content": [{"type": "text", "text": "fatto " + testo}]}])
def stato_di(rec):
    return [c for k, c in json.load(open(os.path.join(BASE, "fold", S, "stato.json"))).items() if k.startswith(rec["fold"]["conv"])][0]
imposta()
lunga = []
for j in range(5): lunga += turno(700 + 10 * j, "passo %d" % j)
lunga.append({"role": "user", "content": "passo 5"})
rec, out = manda(m, corpo(lunga))
# prima piega della conversazione: tutto si riscrive comunque, quindi il secondo livello parte subito
assert rec["fold"].get("prima2") and rec["fold"]["turni2"] == 3 and rec["fold"]["L2"] == [0, 18], rec["fold"]
adesso[0] += 4000
risposta_e_domanda = lambda j: [{"role": "assistant", "content": [{"type": "text", "text": "risposta %d" % j}]}, {"role": "user", "content": "passo %d" % (j + 1)}]
lunga2 = lunga + risposta_e_domanda(5)
rec, out = manda(m, corpo(lunga2))
inviati = json.loads(out)["messages"]
assert rec["fold"]["motivo"] == "freddo" and rec["fold"]["turni2"] == 4 and rec["fold"]["L2"] == [0, 24] and rec["fold"]["tolti2"] > 0, rec["fold"]
assert len(inviati) == len(lunga2) - 4 * 4 + 4, (len(inviati), len(lunga2))
assert inviati[0]["content"] == "passo 0" and inviati[1]["role"] == "system" and "turno_" in inviati[1]["content"] and inviati[2]["content"][0]["text"] == "fatto passo 0"
assert os.path.exists(inviati[1]["content"].split("file ")[1].split(": rileggilo")[0]) and stato_di(rec)["L2"] == [0, 24, []]
rispondi(m, rec, 180, out)
# a caldo la forma dei turni chiusi non cambia e F2 non avanza: il prefisso resta identico
lunga3 = lunga2 + risposta_e_domanda(6)
rec, out = manda(m, corpo(lunga3))
assert rec["fold"]["motivo"] != "freddo" and rec["fold"]["turni2"] == 4 and json.loads(out)["messages"][:12] == inviati[:12] and stato_di(rec)["L2"][:2] == [0, 24]
# 19. richiesta senza thread con la cronologia intera (compattazione): stessa forma, nessuno stato nuovo
ombra.BIG_BODY = 1000
def intera(messaggi):
    return json.dumps({"model": "claude-opus-5-5", "system": "riassumi", "messages": messaggi}, ensure_ascii=False, separators=(",", ":")).encode()
riassumi = lunga3 + [{"role": "assistant", "content": [{"type": "text", "text": "risposta 7"}]}, {"role": "user", "content": "riassumi tutto"}]
prima_stato = stato_di(rec)
rec2, out2 = manda(m, intera(riassumi))
assert rec2["fold"]["intera"] and rec2["fold"]["come"] == "chiave" and rec2["fold"]["turni2"] == 4 and out2 is not None and len(out2) < len(intera(riassumi)) / 2, rec2["fold"]
assert json.loads(out2)["messages"][:12] == inviati[:12] and stato_di(rec) == prima_stato
rec2, out2 = manda(m, intera([{"role": "user", "content": "altro inizio"}] + riassumi[1:]))
assert rec2["fold"]["come"] == "impronta" and out2 is not None, rec2["fold"]
rec2, out2 = manda(m, intera([{"role": "user", "content": "mai vista " * 300}]))
assert rec2["fold"] == {"intera": True, "conv": None, "come": None} and out2 is None, rec2["fold"]
ombra.BIG_BODY = 300_000
# 20. l'API rifiuta il secondo livello: passa la riserva (solo primo livello) e si spegne soltanto il secondo
lunga4 = lunga3 + risposta_e_domanda(7)
rec, out = manda(m, corpo(lunga4))
r = m.riserva(rec)
assert rec["fold"]["turni2"] == 4 and r is not None and len(json.loads(r)["messages"]) == len(lunga4) and m.riserva(rec) is None
m.rifiutata(rec, 2)
assert rec["fold"]["rifiutata"] == 2 and stato_di(rec)["senza_l2"] is True and not stato_di(rec).get("rotta")
rec, out = manda(m, corpo(lunga4 + risposta_e_domanda(8)))
assert "turni2" not in rec["fold"] and out is not None and len(json.loads(out)["messages"]) == len(lunga4) + 2, rec["fold"]
# 21. secondo livello a inizio turno: il punto di cache sta alla fine dei turni chiusi e avanza coi turni
def turno_l(i, testo):
    return ([{"role": "user", "content": [{"type": "text", "text": testo}]}] + coppia(i, 2) + coppia(i + 2, 2)
            + [{"role": "assistant", "content": [{"type": "text", "text": "fatto " + testo}]}])
apre = lambda j: [{"role": "user", "content": [{"type": "text", "text": "sesta %d" % j}]}]
canonici = lambda out, n: [m.nucleo.canonico(x) for x in json.loads(out)["messages"][:n]]
imposta(livello2_turno=True)
sesta = []
for j in range(4): sesta += turno_l(900 + 10 * j, "sesta %d" % j)
rec, out = manda(m, segnata(sesta + apre(4), sistema=2))
# è la prima piega della conversazione: si riscrive tutto, quindi il secondo livello parte subito (turni 0-1)
assert rec["fold"]["motivo"] == "turno" and rec["fold"].get("prima2") and rec["fold"]["L2"] == [0, 12] and rec["fold"]["A"] == 11, rec["fold"]
assert rec["fold"]["turni2"] == 2 and "turno2" not in rec["fold"] and stato_di(rec)["A"] == 11, rec["fold"]
rispondi(m, rec, 190, out)
adesso[0] += 4000  # a freddo si chiudono i turni 0-2 e il punto libero va sulla risposta finale del turno 2
sesta += turno_l(940, "sesta 4")
rec, out = manda(m, segnata(sesta + apre(5), sistema=2))
assert rec["fold"]["motivo"] == "freddo" and rec["fold"]["L2"] == [0, 18] and rec["fold"]["A"] == 17 and rec["fold"]["segnati"] == 1, rec["fold"]
assert segni(out) == [8, 21] and "turno2" not in rec["fold"] and stato_di(rec)["A"] == 17, (segni(out), rec["fold"])
fredda = out
rispondi(m, rec, 191, out)
adesso[0] += 10  # inizio del turno dopo: si chiudono anche i turni 3 e 4, il punto passa alla fine del turno 4
sesta += turno_l(950, "sesta 5")
rec, out = manda(m, segnata(sesta + apre(6), sistema=2))
assert rec["fold"]["motivo"] == "turno" and rec["fold"]["turno2"] and rec["fold"]["L2"] == [0, 30] and rec["fold"]["blocchi2"] == 6, rec["fold"]
assert segni(out) == [14, 21] and stato_di(rec)["A"] == 29 and stato_di(rec)["L2"][:2] == [0, 30], (segni(out), stato_di(rec))
assert canonici(out, 9) == canonici(fredda, 9), "il prefisso fino al punto vecchio resta identico"
rispondi(m, rec, 192, out)
imposta(livello2_turno=True, blocchi_turno=1)  # troppi blocchi tra i due punti: il secondo livello aspetta
adesso[0] += 10
sesta += turno_l(960, "sesta 6")
rec, out = manda(m, segnata(sesta + apre(7), sistema=2))
assert rec["fold"]["motivo"] == "turno" and "turno2" not in rec["fold"] and rec["fold"]["blocchi2"] == 3 and stato_di(rec)["L2"][:2] == [0, 30], rec["fold"]
# 22. senza pause: dopo la prima piega, all'inizio del turno dopo si chiude subito un turno in più
imposta(livello2_turno=True)
apre7 = lambda j: [{"role": "user", "content": [{"type": "text", "text": "settima %d" % j}]}]
settima = []
for j in range(4): settima += turno_l(1100 + 10 * j, "settima %d" % j)
rec, out = manda(m, segnata(settima + apre7(4), sistema=2))
assert rec["fold"].get("prima2") and rec["fold"]["L2"] == [0, 12] and stato_di(rec)["A"] == 11, rec["fold"]
prima = out
rispondi(m, rec, 200, out)
adesso[0] += 10
settima += turno_l(1140, "settima 4")
rec, out = manda(m, segnata(settima + apre7(5), sistema=2))
assert rec["fold"]["motivo"] == "turno" and rec["fold"].get("turno2") and "prima2" not in rec["fold"], rec["fold"]
assert rec["fold"]["L2"] == [0, 24] and rec["fold"]["blocchi2"] == 6 and stato_di(rec)["A"] == 23, (rec["fold"], stato_di(rec))
assert canonici(out, 6) == canonici(prima, 6), "il prefisso fino al punto vecchio resta identico"
# 23. fold lungo: sopra soglia i turni chiusi vecchi vanno interi in un file e ne resta una riga
def turno_f(i, testo, f):
    usi = [{"type": "tool_use", "id": "toolu_%03d" % i, "name": "Read", "input": {"file_path": f}}]
    ris = [{"type": "tool_result", "tool_use_id": "toolu_%03d" % i, "content": ("riga %d " % i) * 400}]
    return ([{"role": "user", "content": [{"type": "text", "text": testo}]},
             {"role": "assistant", "content": [{"type": "text", "text": "ok"}] + usi}, {"role": "user", "content": ris},
             {"role": "assistant", "content": [{"type": "text", "text": "fatto " + testo}]}])
imposta(lungo=True, soglia_lungo=1000, obiettivo_lungo=0, tieni_lungo=2)
ottava = []
for j in range(7): ottava += turno_f(1200 + j, "ottava %d" % j, "/f6" if j == 2 else "/f%d" % j)
ottava.append({"role": "user", "content": [{"type": "text", "text": "ottava 7"}]})
rec, out = manda(m, corpo(ottava))
inv = json.loads(out)["messages"]
# il primo turno resta; il 2 tocca lo stesso file dell'ultimo (argomento vivo); restano gli ultimi due chiusi
assert rec["fold"]["turni3"] == 3 and rec["fold"]["vivi3"] == 1 and stato_di(rec)["L3"] == [4, 12, 16], rec["fold"]
testi = [x["content"][0]["text"] for x in inv if x["role"] == "user" and isinstance(x["content"], list) and x["content"][0].get("type") == "text"]
assert testi == ["ottava 0", "ottava 2", "ottava 5", "ottava 6", "ottava 7"], testi
note = [x["content"] for x in inv if x["role"] == "system" and "lungo_" in x["content"]]
assert len(note) == 2 and "ottava 1" in note[0] and "ottava 3" in note[1] and "ottava 4" in note[1], note
prec = None  # regola dell'API: un messaggio system segue uno user, anche attraverso altri system
for x in inv:
    assert x["role"] != "system" or prec == "user", [y["role"] for y in inv]
    prec = prec if x["role"] == "system" else x["role"]
for riga in "\n".join(note).split("\n"):
    if "lungo_" in riga:
        f = riga.split("file ")[-1].split()[0] if "file " in riga else [w for w in riga.split() if "lungo_" in w][0]
        assert os.path.exists(f.strip(":,.;()")), riga
rispondi(m, rec, 210, out)
# a caldo nel turno dopo: niente di nuovo da archiviare, il prefisso resta identico
adesso[0] += 10
rec, out2 = manda(m, corpo(ottava + [{"role": "assistant", "content": [{"type": "text", "text": "fatto ottava 7"}]}, {"role": "user", "content": [{"type": "text", "text": "ottava 8"}]}]))
assert stato_di(rec)["L3"] == [4, 12, 16] and json.loads(out2)["messages"][:len(inv) - 1] == inv[:-1], rec["fold"]
# la richiesta di compattazione riceve la stessa forma
ombra.BIG_BODY = 1000
rec2, out3 = manda(m, intera(ottava))
assert rec2["fold"].get("intera") and json.loads(out3)["messages"][:10] == inv[:10], rec2["fold"]
ombra.BIG_BODY = 300_000
# 24. a inizio turno il fold lungo è motivo da solo, se libera abbastanza; altrimenti non tocca nulla
imposta(lungo=True, soglia_lungo=1000, obiettivo_lungo=0, tieni_lungo=2, guadagno_turno=1)
nona = []
for j in range(6): nona += turno_f(1300 + j, "nona %d" % j, "/g%d" % j)
nona.append({"role": "user", "content": [{"type": "text", "text": "nona 6"}]})
rec, out = manda(m, corpo(nona))  # prima piega: si archivia insieme al resto
assert rec["fold"]["turni3"] == 3 and stato_di(rec)["L3"] == [4, 8, 12], rec["fold"]
rispondi(m, rec, 220, out)
imposta(lungo=True, soglia_lungo=1000, obiettivo_lungo=0, tieni_lungo=2, guadagno_turno=10**9)
adesso[0] += 10
nona += [{"role": "assistant", "content": [{"type": "text", "text": "fatto nona 6"}]}, {"role": "user", "content": [{"type": "text", "text": "nona 7"}]}]
rec, out = manda(m, corpo(nona))
assert rec["fold"]["motivo"] is None and rec["fold"]["nuovi3"] == 0 and stato_di(rec)["L3"] == [4, 8, 12], rec["fold"]
imposta(lungo=True, soglia_lungo=100, obiettivo_lungo=0, tieni_lungo=2, guadagno_turno=1)
rispondi(m, rec, 221, out)
adesso[0] += 10
nona += [{"role": "assistant", "content": [{"type": "text", "text": "fatto nona 7"}]}, {"role": "user", "content": [{"type": "text", "text": "nona 8"}]}]
rec, out = manda(m, corpo(nona))
# a inizio turno sono chiusi anche i turni brevi 24 e 26 (gli ultimi due, intatti): si archiviano 16 e 20
assert rec["fold"]["motivo"] == "lungo" and rec["fold"]["nuovi3"] == 2 and stato_di(rec)["L3"] == [4, 8, 12, 16, 20], rec["fold"]
testi = [x["content"][0]["text"] for x in json.loads(out)["messages"] if x["role"] == "user" and isinstance(x["content"], list) and x["content"][0].get("type") == "text"]
assert testi == ["nona 0", "nona 6", "nona 7", "nona 8"], testi
# 25. a inizio turno con il thread vivo il fold lungo provoca il 404; se poi non c'è nulla da archiviare non riprova
imposta(lungo=True, soglia_lungo=300, obiettivo_lungo=0, tieni_lungo=2, guadagno_turno=1, minimo=0, pausa_provoca=0)
decima = []
for j in range(3): decima += turno_f(1400 + j, "decima %d" % j, "/h%d" % j)
decima.append({"role": "user", "content": [{"type": "text", "text": "decima 3"}]})
rec, out = manda(m, corpo(decima))
assert stato_di(rec)["L3"] == [], rec["fold"]  # 0 è il primo turno, 4 e 8 gli ultimi due chiusi
rispondi(m, rec, 230, out)
adesso[0] += 10
# il resto del turno 3 e il turno 4, poi un turno nuovo apre col thread vivo
delta = turno_f(1403, "decima 3", "/h3")[1:] + turno_f(1404, "decima 4", "/h4") + turno_f(1405, "decima 5", "/h5")[:1]
rec, out = manda(m, corpo(delta, prev=ident(230)))
assert rec["fold"].get("provoca") and rec["fold"].get("lungo") and rec["fold"].get("turno"), rec["fold"]
assert json.loads(out)["thread"]["previous_message_id"] != ident(230)
decima += delta
rec, out = manda(m, corpo(decima))  # Claude Code rimanda la cronologia intera
assert rec["fold"]["motivo"] == "provocato" and rec["fold"]["nuovi3"] == 2 and stato_di(rec)["L3"] == [4, 8], rec["fold"]
rispondi(m, rec, 231, out)
imposta(lungo=True, soglia_lungo=300, obiettivo_lungo=0, tieni_lungo=10, guadagno_turno=1, minimo=0, pausa_provoca=0)
adesso[0] += 10
delta = [{"role": "assistant", "content": [{"type": "text", "text": "fatto decima 5"}]}, {"role": "user", "content": [{"type": "text", "text": "decima 6"}]}]
rec, out = manda(m, corpo(delta, prev=ident(231)))
assert rec["fold"].get("provoca") and rec["fold"].get("lungo"), rec.get("fold")  # non sa ancora che non c'è nulla
decima += delta
rec, out = manda(m, corpo(decima))
assert rec["fold"]["nuovi3"] == 0 and stato_di(rec)["L3"] == [4, 8], rec["fold"]
rispondi(m, rec, 232, out)
adesso[0] += 10
delta = [{"role": "assistant", "content": [{"type": "text", "text": "fatto decima 6"}]}, {"role": "user", "content": [{"type": "text", "text": "decima 7"}]}]
rec, out = manda(m, corpo(delta, prev=ident(232)))
assert not (rec.get("fold") or {}).get("provoca") and out is None, rec.get("fold")  # ora lo sa: niente 404 a vuoto
# 26. dopo un riavvio del proxy il continue che segue l'ultima risposta si ricollega e può provocare il 404
m = carica()
imposta(lungo=True, soglia_lungo=300, obiettivo_lungo=0, tieni_lungo=2, guadagno_turno=1, minimo=0, pausa_provoca=0)
delta = [{"role": "assistant", "content": [{"type": "text", "text": "fatto decima 7"}]}] + turno_f(1408, "decima 8", "/h8") + turno_f(1409, "decima 9", "/h9")[:1]
rec, out = manda(m, corpo(delta, prev=ident(232)))
assert rec["fold"].get("provoca") and rec["fold"].get("lungo"), rec.get("fold")
# 27. dopo un riavvio, a metà turno, le misure della cronologia mancano: sopra alta il 404 parte lo stesso
m = carica()
imposta(alta=1, guadagno=10**9, minimo=10**9, pausa_provoca=0, lungo=False)
delta = [{"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_r27", "name": "Read", "input": {"file_path": "/r27"}}]},
         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_r27", "content": "corto"}]}]
rec, out = manda(m, corpo(delta, prev=ident(232)))
assert rec["fold"].get("provoca") and rec["fold"].get("cieca") and not rec["fold"].get("turno"), rec.get("fold")
# 28. l'arresto del proxy tronca una risposta già iniziata: su disco il suo id è l'ultimo, ma Claude Code non l'ha
# vista e ripete la richiesta col precedente (4 dic, passaggio al Rust). Gli ultimi id su disco la ricollegano.
m = carica()
imposta(alta=10**9, guadagno=10**9, minimo=10**9, pausa_provoca=0, lungo=False)
primo = corpo(delta, prev=ident(232))
rec, out = manda(m, primo)
assert out is None, rec.get("fold")
rispondi(m, rec, 240, primo)
ripetuto = corpo(delta, prev=ident(240))
rec, out = manda(m, ripetuto)
rispondi(m, rec, 241, ripetuto)  # la risposta che l'arresto tronca: il client non la vede
stato = json.load(open(os.path.join(BASE, "fold", S, "stato.json")))
voce = [v for v in stato.values() if v.get("id") == ident(241)]
assert voce and voce[0]["recenti"][-2:] == [ident(240), ident(241)], voce
m = carica()
imposta(alta=1, guadagno=10**9, minimo=10**9, pausa_provoca=0, lungo=False)
rec, out = manda(m, ripetuto)
assert rec["fold"].get("provoca") and rec["fold"].get("cieca"), rec.get("fold")
print("fold in servizio: ok")
