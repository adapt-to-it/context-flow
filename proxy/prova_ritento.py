"""Prova del ritento di passante.py: se l'API rifiuta (400) la richiesta che il modulo ha modificato, riparte
l'originale e il client riceve la risposta buona. L'API è finta. Uso: python3 proxy/prova_ritento.py"""
import json, os, sys, tempfile, threading, types, urllib.error, urllib.request
QUI = os.path.dirname(os.path.abspath(__file__))
d = tempfile.mkdtemp()
open(os.path.join(d, "finto.py"), "w").write(
    "rifiuti, alt = [], [None]\ndef richiesta(rec, plain):\n"
    "    alt[0] = plain.replace(b'originale', b'riserva') if b'conriserva' in plain else None\n"
    "    return plain.replace(b'originale', b'modificata') if b'piega' in plain else None\n"
    "def risposta(rec, chunk):\n    pass\ndef riserva(rec):\n    return alt[0]\n"
    "def rifiutata(rec, livello=1):\n    rifiuti.append(rec['path'] if livello == 1 else 'l2')\n")
PORTA = 47839
sys.argv = ["passante.py", str(PORTA), os.path.join(d, "log"), os.path.expanduser("~/.claude/context-flow/ca"), os.path.join(d, "finto.py")]
src = open(os.path.join(QUI, "passante.py")).read()
avvio = src.rindex("http.server.ThreadingHTTPServer((")
ns = {"__name__": "passante_prova"}
exec(compile(src[:avvio], "passante.py", "exec"), ns)
visti = []


class Risposta:
    will_close = True

    def __init__(self, status, corpo):
        self.status, self.reason, self.corpo = status, "x", corpo

    def getheader(self, k, d=None): return str(len(self.corpo)) if k.lower() == "content-length" else d
    def getheaders(self): return [("content-type", "application/json")]
    def read(self, n=-1): c, self.corpo = self.corpo, b""; return c
    read1 = read
    def close(self): pass


def finta(method, path, body, headers):
    visti.append(body)
    rifiuta = b"modificata" in body and b"sempre" not in body or b"sempre400" in body
    r = Risposta(400, b'{"type":"error","error":{"type":"invalid_request_error","message":"no"}}') if rifiuta else Risposta(200, b'{"ok":true}')
    return types.SimpleNamespace(close=lambda: None), r, False, []


ns["upstream"] = finta
server = ns["http"].server.ThreadingHTTPServer(("127.0.0.1", PORTA), ns["H"])
threading.Thread(target=server.serve_forever, daemon=True).start()


def manda(corpo):
    q = urllib.request.Request("http://127.0.0.1:%d/v1/messages" % PORTA, data=corpo, method="POST")
    try:
        with urllib.request.urlopen(q, timeout=10) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()


assert manda(b'{"x":"originale"}') == (200, b'{"ok":true}') and visti == [b'{"x":"originale"}'], "senza modifica: una sola richiesta"
del visti[:]
assert manda(b'{"x":"originale","piega":1}') == (200, b'{"ok":true}'), "il client riceve la risposta dell'originale"
assert visti == [b'{"x":"modificata","piega":1}', b'{"x":"originale","piega":1}'] and ns["PIEGA"].rifiuti == ["/v1/messages"], visti
del visti[:]
assert manda(b'{"x":"originale","piega":1,"sempre400":1}')[0] == 400 and len(visti) == 2 and len(ns["PIEGA"].rifiuti) == 1, "se anche l'originale è rifiutato la colpa non è del modulo"
del visti[:]
assert manda(b'{"x":"originale","piega":1,"sempre":1}') == (200, b'{"ok":true}') and len(visti) == 1, "modifica accettata: una sola richiesta"
del visti[:]
assert manda(b'{"x":"originale","piega":1,"conriserva":1}') == (200, b'{"ok":true}'), "passa la riserva"
assert visti == [b'{"x":"modificata","piega":1,"conriserva":1}', b'{"x":"riserva","piega":1,"conriserva":1}'] and ns["PIEGA"].rifiuti[-1] == "l2", visti
del visti[:]
c = ns["http"].client.HTTPConnection("127.0.0.1", PORTA, timeout=10)  # due richieste, una sola connessione
for _ in range(2):
    c.request("POST", "/v1/messages", body=b'{"x":"originale"}')
    r = c.getresponse()
    assert (r.status, r.read(), r.will_close) == (200, b'{"ok":true}', False), "la connessione col client resta viva"
c.close()
reali, ns["ADDR"][:] = ns["socket"].create_connection, ["127.0.0.1"]
def cade(addr, *a, **k):
    if addr[0] != "127.0.0.1": raise ns["socket"].gaierror("dns giù")
    return reali(addr, *a, **k)
ns["socket"].create_connection = cade
s2 = ns["apri"](("api.anthropic.com", PORTA)); assert s2.getpeername()[1] == PORTA, "DNS giù: ultimo indirizzo buono"
assert s2.gettimeout() is None, "dopo l'apertura vale il timeout chiesto"
s2.close()
def buco(addr, timeout=None, *a, **k):
    assert timeout == ns["CONNETTI"], "con la rete giù l'apertura ha un limite breve"
    raise TimeoutError
ns["socket"].create_connection = buco
try: ns["apri"](("api.anthropic.com", PORTA), 900); raise AssertionError
except TimeoutError: pass
ns["socket"].create_connection = reali
server.shutdown()
riga = [json.loads(l) for f in os.listdir(os.path.join(d, "log")) for l in open(os.path.join(d, "log", f))]
assert [r.get("fold_rifiuto") for r in riga] == [None, "no", "no", None, "no", None, None], riga
assert [bool(r.get("fold_riserva")) for r in riga] == [False] * 4 + [True, False, False], riga
print("ritento con l'originale: ok")
