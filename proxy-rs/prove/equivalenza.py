"""Equivalenza: a parità di scenario il fold Rust (proxy/fold_rs.py) produce gli stessi byte del fold Python (proxy/fold.py).
Uso: python3 proxy-rs/prove/equivalenza.py [--semi N] [--passi M] [--seme S] [--reali]
Lo lancia proxy-rs/prove/equivalenza.sh, che costruisce prima il driver Rust."""
import base64
import argparse, copy, glob, importlib.util, json, os, random, shutil, sys, tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROXY = os.path.join(REPO, "proxy")
sys.path.insert(0, PROXY)
BASE = tempfile.mkdtemp()
os.environ["CF_FOLD"] = BASE
import ombra

S = "11111111-2222-3333-4444-555555555555"
MODELLI = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
TESTI = ["ok", "perché è già fatto", "🙂 fatto ✅", "日本語 テキスト", "tab\tnuova\nriga\x01\x1b[0m",
         " nbsp x", "virgolette \"doppie\" e \\ barra"]
CC = {"type": "ephemeral", "ttl": "1h"}
T0 = 1_000_000.0
MT0 = 1_700_000_000
RELOGIO = [T0]


# ---------- generazione degli scenari (deterministica dal seme) ----------

def ident(n):
    return "msg_01Prova%014dAbCdEf" % n


def fold_casuale(rng):
    """Configurazione fold con soglie piccole e valori casuali."""
    cfg = {"sessioni": [S] if rng.random() < 0.7 else ["*"]}
    for k in ("coda", "alta", "minimo", "guadagno", "guadagno_turno", "soglia_lungo", "obiettivo_lungo", "urgente"):
        cfg[k] = rng.randint(50, 6000)
    for k in ("tieni2", "tieni_lungo", "recenti2"):
        cfg[k] = rng.randint(0, 6)
    for k in ("livello2_turno", "lungo", "asciutto", "punti", "provoca", "turno"):
        cfg[k] = rng.random() < 0.5
    cfg["freddo"] = rng.choice([0, 600, 3600])
    cfg["pausa_provoca"] = rng.choice([0, 60, 600])
    cfg["immagini"] = rng.random() < 0.8
    return cfg


def sistema_msg(rng):
    return {"role": "system", "content": "Concise output style is active.\n" * rng.randint(2, 12)}


def blocco_utente(rng, tag):
    r = rng.random()
    if r < 0.45:
        return {"role": "user", "content": "%s %s" % (rng.choice(TESTI), tag)}
    if r < 0.75:
        return {"role": "user", "content": [{"type": "text", "text": "%s %s" % (rng.choice(TESTI), tag)}]}
    return {"role": "user", "content": [{"type": "text",
                                         "text": "<system-reminder>\nResult of calling the Read tool " + "x" * rng.randint(780, 1200)}]}


def ingresso(rng):
    d = {"file_path": "/progetto/src/f%d.py" % rng.randint(0, 99), "limit": rng.randint(0, 5000),
         "rapporto": rng.random() * 1000, "piccolo": 1e-7 * rng.randint(1, 9), "nota": rng.choice(TESTI)}
    if rng.random() < 0.3:
        d["command"] = "echo " + "x" * rng.randint(1990, 2600)
    return d


def assistente(rng, ids):
    blocchi = [{"type": "thinking", "thinking": "t" * rng.randint(0, 600), "signature": "s" * rng.randint(0, 100)},
               {"type": "text", "text": rng.choice(TESTI) * rng.randint(1, 3)}]
    for id_ in ids:
        blocchi.append({"type": "tool_use", "id": id_, "name": rng.choice(["Read", "Bash", "Edit"]), "input": ingresso(rng)})
    return {"role": "assistant", "content": blocchi}


def immagini_casuali(rng):
    """Un risultato con screenshot: png e jpeg, a volte con cache_control, un tipo ignoto o un base64 guasto."""
    out = [{"type": "text", "text": "schermata"}] if rng.random() < 0.6 else []
    for _ in range(rng.randint(1, 3)):
        tipo = rng.choice(["image/png", "image/jpeg", "image/png", "image/tiff"])
        dati = base64.b64encode(bytes(rng.randint(0, 255) for _ in range(rng.randint(1, 300)))).decode()
        if rng.random() < 0.1:
            dati = "guasto!" + dati
        b = {"type": "image", "source": {"type": "base64", "media_type": tipo, "data": dati}}
        if rng.random() < 0.1:
            b["cache_control"] = {"type": "ephemeral"}
        out.append(b)
    return out


def risultati(rng, ids):
    blocchi = []
    for id_ in ids:
        r = rng.random()
        if r < 0.5:
            contenuto = ("riga %d " % rng.randint(0, 9)) * rng.randint(1, 500)
        elif r < 0.7:
            contenuto = "ok"
        elif r < 0.85:
            contenuto = immagini_casuali(rng)
        else:
            contenuto = [{"type": "text", "text": rng.choice(TESTI) * rng.randint(1, 400)}]
        blocchi.append({"type": "tool_result", "tool_use_id": id_, "content": contenuto})
    return {"role": "user", "content": blocchi}


def grosso():
    """Messaggio che porta il corpo oltre ombra.BIG_BODY."""
    return {"role": "user", "content": "é" + "x" * ombra.BIG_BODY}


def sistema(rng):
    if rng.random() < 0.5:
        return ""
    return [{"type": "text", "text": "Concise output style is active.\n" * rng.randint(1, 5)}]


class Fonte:
    """Messaggi reali (da ~/.claude/context-flow), a blocchi consecutivi."""

    def __init__(self, lista):
        self.lista = lista
        self.p = 0

    def prossimi(self, rng):
        blocco = []
        for _ in range(rng.randint(2, 6)):
            blocco.append(self.lista[self.p % len(self.lista)])
            self.p += 1
        while blocco and blocco[0]["role"] != "user":
            blocco.pop(0)
        return copy.deepcopy(blocco)


def pezzo(rng, st, fonte):
    """Messaggi di un turno, che iniziano con l'utente e finiscono con l'utente."""
    if fonte is not None:
        blocco = fonte.prossimi(rng)
        if blocco:
            return blocco
    st["t"] += 1
    tag = str(st["t"])
    msgs = [blocco_utente(rng, tag)]
    for j in range(rng.randint(0, 2)):
        usi = rng.randint(0, 3)
        ids = ["toolu_%s_%d_%d" % (tag, j, q) for q in range(usi)]
        msgs.append(assistente(rng, ids))
        msgs.append(risultati(rng, ids) if usi else blocco_utente(rng, tag + "b"))
    if rng.random() < 0.25:
        msgs.insert(rng.randint(1, len(msgs)), sistema_msg(rng))
    return msgs


def richiesta_gen(rng, st, fonte, tipo):
    prev = None
    if tipo == "create":
        msgs = pezzo(rng, st, fonte)
        st["storia"] = list(msgs)
    elif tipo == "continua":
        msgs = pezzo(rng, st, fonte)
        st["storia"] += msgs
        prev = st["ultimo"]
    else:
        if not st["storia"]:
            st["storia"] = pezzo(rng, st, fonte)
        msgs = list(st["storia"])
        if rng.random() < 0.3:
            msgs.append(grosso())
    return {"op": "pedi", "tipo": tipo, "modello": rng.choice(MODELLI), "messaggi": msgs, "prev": prev,
            "sistema": sistema(rng), "cache": rng.random() < 0.3, "cache_sistema": rng.random() < 0.3}


def genera(seme, passi, fonte=None):
    """Restituisce (configurazione iniziale, mtime iniziale, passi). Gli stessi dati servono ai due lati."""
    rng = random.Random(seme)
    cfg0 = fold_casuale(rng)
    st = {"n": 0, "mt": MT0, "t": 0, "ultimo": None, "storia": []}
    out = []
    while len(out) < passi:
        r = rng.random()
        if r < 0.06:
            out.append({"op": "tempo", "s": rng.choice([10, 700, 4000])})
        elif r < 0.12:
            st["mt"] += 100
            out.append({"op": "fold", "cfg": fold_casuale(rng), "mt": st["mt"]})
        else:
            if st["ultimo"] is None or rng.random() < 0.08:
                tipo = "create"
            elif rng.random() < 0.7:
                tipo = "continua"
            else:
                tipo = "intera"
            out.append(richiesta_gen(rng, st, fonte, tipo))
            r2 = rng.random()
            if r2 < 0.6:
                st["n"] += 1
                out.append({"op": "rispondi", "id": ident(st["n"]), "cut": rng.randint(10, 200)})
                st["ultimo"] = ident(st["n"])
            elif r2 < 0.8:
                out.append({"op": "riserva"})
                out.append({"op": "rifiuta", "livello": rng.choice([2, None])})
    return cfg0, MT0, out[:passi]


# ---------- esecuzione ----------

def carica(lato):
    """Carica fold.py (python) o fold_rs.py (rust) con CF_FOLD già impostato e l'orologio di RELOGIO."""
    os.environ["CF_FOLD"] = BASE
    nome = "fold.py" if lato == "python" else "fold_rs.py"
    spec = importlib.util.spec_from_file_location("piega_" + lato, os.path.join(PROXY, nome))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.ora = lambda: RELOGIO[0]
    return m


def pulisci():
    if os.path.isdir(BASE):
        shutil.rmtree(BASE)
    os.makedirs(BASE)


def scrivi_fold(cfg, mt):
    percorso = os.path.join(BASE, "fold.json")
    with open(percorso, "w") as h:
        json.dump(cfg, h)
    os.utime(percorso, (mt, mt))


def senza_ms(v):
    if isinstance(v, dict):
        return {k: senza_ms(w) for k, w in v.items() if k != "ms"}
    if isinstance(v, list):
        return [senza_ms(w) for w in v]
    return v


def normalizza(x):
    return senza_ms(json.loads(json.dumps(x, default=repr)))


def cattura(x):
    if isinstance(x, (bytes, bytearray)):
        return bytes(x)
    if x is None:
        return None
    return normalizza(x)


def costruisci(p):
    msgs = copy.deepcopy(p["messaggi"])
    if p["cache"] and msgs:
        ultimo = msgs[-1]
        if isinstance(ultimo["content"], str):
            ultimo["content"] = [{"type": "text", "text": ultimo["content"]}]
        ultimo["content"][-1]["cache_control"] = dict(CC)
    sis = copy.deepcopy(p["sistema"])
    if p["cache_sistema"] and isinstance(sis, list) and sis:
        sis[-1]["cache_control"] = dict(CC)
    d = {"model": p["modello"], "system": sis, "tools": [], "messages": msgs}
    if p["tipo"] == "create":
        d["thread"] = {"type": "create"}
    elif p["tipo"] == "continua":
        d["thread"] = {"type": "continue", "previous_message_id": p["prev"]}
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()


def esegui(m, p, st):
    ris = {"out": None, "riserva": None, "rec": None, "exc": None}
    op = p["op"]
    try:
        if op == "pedi":
            st["rec"] = {"path": "/v1/messages", "session": S}
            st["inviato"] = None
            st["inviato"] = m.richiesta(st["rec"], costruisci(p))
            ris["out"] = cattura(st["inviato"])
        elif op == "rispondi":
            rec, inviato = st["rec"], st["inviato"]
            o = ombra.misura(json.loads(inviato))
            ctx = int(0.4 * (o["sistema"] + o["tool"] + sum(x[1] for x in o["profilo"])))
            b = ('event: message_start\ndata: {"type":"message_start","message":{"model":"claude-opus-5-5","id":"%s","type":"message",'
                 '"role":"assistant","content":[],"usage":{"input_tokens":3,"cache_creation_input_tokens":%d,'
                 '"cache_read_input_tokens":0,"output_tokens":1}}}\n\n' % (p["id"], ctx - 3)).encode()
            ris["out"] = [cattura(m.risposta(rec, b[:p["cut"]])), cattura(m.risposta(rec, b[p["cut"]:]))]
        elif op == "riserva":
            ris["riserva"] = cattura(m.riserva(st["rec"]))
        elif op == "rifiuta":
            if p["livello"] is None:
                ris["out"] = cattura(m.rifiutata(st["rec"]))
            else:
                ris["out"] = cattura(m.rifiutata(st["rec"], p["livello"]))
        elif op == "tempo":
            RELOGIO[0] += p["s"]
        elif op == "fold":
            scrivi_fold(p["cfg"], p["mt"])
    except Exception as e:
        ris["exc"] = "%s: %s" % (type(e).__name__, e)
    if op in ("pedi", "rispondi", "riserva", "rifiuta") and st.get("rec") is not None:
        ris["rec"] = normalizza(st["rec"])
    return ris


def corri(m, passi, st=None):
    st = {} if st is None else st
    return [esegui(m, p, st) for p in passi]


def fotografia():
    foto = {}
    for dp, _, nomi in os.walk(BASE):
        for nome in nomi:
            percorso = os.path.join(dp, nome)
            with open(percorso, "rb") as h:
                dati = h.read()
            if nome == "stato.json":
                try:
                    dati = json.loads(dati)
                except ValueError:
                    pass
            foto[os.path.relpath(percorso, BASE)] = dati
    return foto


def lato_esegui(lato, cfg0, passi):
    pulisci()
    scrivi_fold(cfg0, MT0)
    RELOGIO[0] = T0
    m = carica(lato)
    res = corri(m, passi)
    return res, fotografia()


# ---------- confronto ----------

def primo_diverso(a, b):
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return min(len(a), len(b))


def differenza(a, b, via=""):
    """Primo punto in cui a e b differiscono, descritto in breve; None se sono uguali."""
    if isinstance(a, bytes) and isinstance(b, bytes):
        if a == b:
            return None
        i = primo_diverso(a, b)
        return "%s byte %d (lunghezze %d/%d): python %r rust %r" % (
            via or "out", i, len(a), len(b), a[max(0, i - 30):i + 30], b[max(0, i - 30):i + 30])
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                return "%s.%s: manca nel Python" % (via, k)
            if k not in b:
                return "%s.%s: manca nel Rust" % (via, k)
            d = differenza(a[k], b[k], "%s.%s" % (via, k))
            if d:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return "%s: lunghezza %d (python) contro %d (rust)" % (via, len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            d = differenza(x, y, "%s[%d]" % (via, i))
            if d:
                return d
        return None
    if type(a) != type(b) or a != b:
        return "%s: python %r contro rust %r" % (via, str(a)[:200], str(b)[:200])
    return None


def riassunto(p):
    r = {k: v for k, v in p.items() if k not in ("messaggi", "cfg")}
    if "messaggi" in p:
        r["n_messaggi"] = len(p["messaggi"])
    return repr(r)[:300]


def fallisci(seme, passo, p, dettaglio):
    print("DIFFERENZA seme=%s passo=%s" % (seme, passo))
    print("  passo: %s" % (riassunto(p) if p is not None else "snapshot finale di BASE"))
    print("  differenza: %s" % dettaglio)
    sys.exit(1)


def confronta_passi(seme, passi, py, rs, offset=0):
    for i, (a, b) in enumerate(zip(py, rs)):
        d = differenza(a, b)
        if d:
            fallisci(seme, offset + i, passi[i], d)


def confronta_foto(seme, py, rs):
    d = differenza(py, rs)
    if d:
        fallisci(seme, "finale", None, d)


def scenario_intero(seme, cfg0, passi):
    py, foto_py = lato_esegui("python", cfg0, passi)
    rs, foto_rs = lato_esegui("rust", cfg0, passi)
    confronta_passi(seme, passi, py, rs)
    confronta_foto(seme, foto_py, foto_rs)


def scenario_takeover(seme, cfg0, passi, k):
    """Python esegue [0,k), BASE viene copiata; Python e Rust proseguono [k,n) dalla stessa copia."""
    pulisci()
    scrivi_fold(cfg0, MT0)
    RELOGIO[0] = T0
    corri(carica("python"), passi[:k])
    t_k = RELOGIO[0]
    copia = tempfile.mkdtemp()
    try:
        shutil.copytree(BASE, copia, dirs_exist_ok=True)
        RELOGIO[0] = t_k
        py = corri(carica("python"), passi[k:])
        foto_py = fotografia()
        shutil.rmtree(BASE)
        shutil.copytree(copia, BASE)
        RELOGIO[0] = t_k
        rs = corri(carica("rust"), passi[k:])
        foto_rs = fotografia()
    finally:
        shutil.rmtree(copia, ignore_errors=True)
    confronta_passi(seme, passi[k:], py, rs, offset=k)
    confronta_foto(seme, foto_py, foto_rs)


def file_reali():
    cartella = os.path.expanduser("~/.claude/context-flow/fold/*/originali/")
    return sorted(glob.glob(cartella + "turno_*.json") + glob.glob(cartella + "lungo_*.json"))[:30]


def fonte_di(percorso):
    """Messaggi di un file reale, in sola lettura; None se il file non ha messaggi utilizzabili."""
    try:
        with open(percorso, encoding="utf-8") as h:
            dati = json.load(h)
    except (OSError, ValueError) as e:
        print("file reale saltato (%s)" % type(e).__name__, file=sys.stderr)
        return None
    lista = dati.get("messages") if isinstance(dati, dict) else dati
    if not isinstance(lista, list):
        return None
    lista = [x for x in lista if isinstance(x, dict) and x.get("role") in ("user", "assistant", "system")]
    return Fonte(lista) if lista else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--semi", type=int, default=150)
    ap.add_argument("--passi", type=int, default=40)
    ap.add_argument("--seme", type=int, default=None)
    ap.add_argument("--reali", action="store_true")
    a = ap.parse_args()

    scenari = []  # (seme, fonte)
    if a.seme is not None:
        scenari.append((a.seme, None))
    else:
        scenari = [(i, None) for i in range(a.semi)]
        if a.reali:
            for j, f in enumerate(file_reali()):
                fo = fonte_di(f)
                if fo is not None:
                    scenari.append((a.semi + j, fo))

    totale_passi = 0
    for seme, fonte in scenari:
        cfg0, _, passi = genera(seme, a.passi, fonte)
        totale_passi += len(passi)
        candidati = [i for i in range(1, len(passi)) if passi[i]["op"] == "pedi"]
        if seme % 4 == 3 and candidati:
            k = random.Random(seme + 1000003).choice(candidati)
            scenario_takeover(seme, cfg0, passi, k)
        else:
            scenario_intero(seme, cfg0, passi)
    print("equivalenza: ok (%d scenari, %d passi)" % (len(scenari), totale_passi))


if __name__ == "__main__":
    main()
