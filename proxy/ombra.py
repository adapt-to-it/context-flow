"""Modulo d'ombra per passante.py (quarto argomento): misura i `create`, non modifica mai nulla.

Per ogni richiesta con cronologia intera aggiunge alla riga di log `ombra`: solo dimensioni in caratteri, mai contenuti.
Cronologia intera: i `create` e le richieste senza `thread` con corpo oltre BIG_BODY (le compattazioni, che portano
la conversazione al suo picco); nel log le seconde si riconoscono dal campo `thread` nullo.
  sistema, tool: caratteri del prompt di sistema e delle definizioni dei tool
  tipi:     caratteri per "ruolo:tipo di blocco" su tutta la cronologia
  immagini: numero di immagini
  profilo:  una voce per messaggio, [ruolo, caratteri, caratteri che un fold senza modello toglierebbe, caratteri di thinking,
            caratteri ripetuti]. Ripetuti: nei messaggi di ruolo system, le voci (righe o elementi di elenco) già comparse
            in un messaggio di sistema precedente della stessa richiesta.
  sistema_tipi: per categoria di messaggio di sistema, [blocchi, caratteri, caratteri ripetuti]
Con il profilo si simula fuori linea qualunque politica di frontiera (studio/), senza toccare di nuovo il proxy.
"""
import collections, json, re, time

BIG_RESULT, BIG_INPUT, POINTER = 800, 2000, 370  # soglie in caratteri; un blocco piegato diventa inizio più puntatore
BIG_BODY = 300_000  # byte del corpo oltre i quali si misura anche una richiesta senza thread
# categoria di un blocco di testo di ruolo system, dal suo inizio: si registra l'etichetta, mai il testo
CATEGORIES = [("tool tolti", r"deferred tools are no longer available"), ("tool annunciati", r"deferred tools are (now )?available"),
              ("server mcp", r"MCP servers? (require|are|have)|MCP Server Instructions"), ("stile di risposta", r"output style is active"),
              ("ambiente", r"^# Environment"), ("hook", r"hook additional context"), ("modello", r"You are powered by the model"),
              ("skill", r"skills are available")]
ITEMS = re.compile(r"\n|, ")


def ripetuti(text, seen):
    """Caratteri delle voci di almeno 12 caratteri già viste in un blocco di sistema precedente; aggiorna le viste."""
    items = {i for i in ITEMS.split(text) if len(i) >= 12}
    n = sum(len(i) for i in items if i in seen)
    seen |= items
    return n


def misura(body):
    kinds, profile, images, seen, sys_kinds = collections.Counter(), [], 0, set(), {}
    for m in body.get("messages") or []:
        role, c = m.get("role", "?"), m.get("content")
        total = removable = thinking = repeated = 0
        for b in c if isinstance(c, list) else [{"type": "text", "text": c or ""}]:
            t = b.get("type", "?")
            if t == "text":
                n = len(b.get("text", ""))
                if role == "system":
                    r = ripetuti(b["text"], seen)
                    cat = next((name for name, rx in CATEGORIES if re.search(rx, b["text"][:300])), "altro")
                    e = sys_kinds.setdefault(cat, [0, 0, 0])
                    e[0], e[1], e[2], repeated = e[0] + 1, e[1] + n, e[2] + r, repeated + r
            elif t == "tool_use":
                n = len(json.dumps(b.get("input", {}), ensure_ascii=False))
                removable += n - POINTER if n > BIG_INPUT else 0
            elif t == "tool_result":
                x = b.get("content")
                parts = x if isinstance(x, list) else [{"type": "text", "text": x or ""}]
                n = sum(len(y.get("text", "")) for y in parts if isinstance(y, dict))
                images += sum(1 for y in parts if isinstance(y, dict) and y.get("type") == "image")
                removable += n - POINTER if n > BIG_RESULT else 0
            elif t in ("thinking", "redacted_thinking"):
                n = len(b.get("thinking", "")) + len(b.get("signature", "")) + len(b.get("data", ""))
                thinking += n
            elif t == "image":
                n, images = 0, images + 1
            else:
                n = len(json.dumps(b, ensure_ascii=False))
            kinds[f"{role}:{t}"] += n
            total += n
        profile.append([role[0], total, removable, thinking, repeated])
    system = body.get("system")
    return {"sistema": len(system) if isinstance(system, str) else len(json.dumps(system or [], ensure_ascii=False)),
            "tool": len(json.dumps(body.get("tools") or [], ensure_ascii=False)),
            "tipi": dict(kinds), "sistema_tipi": sys_kinds, "immagini": images, "profilo": profile}


def richiesta(rec, plain):
    """Chiamata da passante.py prima dell'inoltro. Ritorna sempre None: la richiesta parte com'è arrivata."""
    if rec["path"] != "/v1/messages":
        return None
    if b'"thread":{"type":"create"}' not in plain and (len(plain) < BIG_BODY or b'"thread":{' in plain):
        return None
    t0 = time.time()
    body = json.loads(plain)
    kind = (body.get("thread") or {}).get("type")  # la stessa sequenza può comparire dentro un testo
    if kind == "create" or (kind is None and len(plain) >= BIG_BODY):
        rec["ombra"] = misura(body)
        rec["ombra"]["ms"] = round((time.time() - t0) * 1000, 1)
    return None


def risposta(rec, chunk):
    pass
