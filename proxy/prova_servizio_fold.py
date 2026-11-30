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
    spec = importlib.util.spec_from_file_location("piega", os.path.join(QUI, "fold.py"))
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
print("fold in servizio: ok")
