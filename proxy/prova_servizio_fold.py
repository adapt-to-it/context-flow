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
print("fold in servizio: ok")
