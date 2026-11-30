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
            caratteri di promemoria doppi]. Ripetuti: nei messaggi di ruolo system, le voci (righe o elementi di elenco)
            già comparse in un messaggio di sistema precedente. Doppi: blocchi il cui testo identico ricompare più avanti.
  sistema_tipi: per categoria di promemoria, [blocchi, caratteri, caratteri ripetuti, caratteri doppi, caratteri in
            blocchi oltre 2.000, caratteri nell'ultimo quinto dei messaggi]. Promemoria: i blocchi di testo di ruolo
            system e, con il prefisso "u:", quelli di ruolo user che cominciano con <system-reminder>.
Con il profilo si simula fuori linea qualunque politica di frontiera (studio/), senza toccare di nuovo il proxy.
"""
import collections, json, re, time

BIG_RESULT, BIG_INPUT, POINTER = 800, 2000, 370  # soglie in caratteri; un blocco piegato diventa inizio più puntatore
BIG_BODY = 300_000  # byte del corpo oltre i quali si misura anche una richiesta senza thread
# categoria di un blocco di testo di ruolo system, dal suo inizio: si registra l'etichetta, mai il testo
CATEGORIES = [("tool tolti", r"deferred tools are no longer available"), ("tool annunciati", r"deferred tools? (is|are) (now |again )?available"),
              ("server mcp", r"MCP servers? (require|are|have)|MCP Server Instructions"), ("stile di risposta", r"output style is active"),
              ("ambiente", r"# Environment"), ("hook", r"hook additional context"), ("modello", r"You are powered by the model"),
              ("skill invocate", r"skills were invoked"), ("skill", r"skills are available"), ("agenti", r"Available agent types"),
              ("silenzio", r"hasn't heard from you"), ("file cambiato", r"changed on disk"), ("data", r"The date has changed"),
              ("agente in corso", r"Background agent"), ("istruzioni", r"Codebase and user instructions"),
              ("file ripristinato", r"(Called|Result of calling) the \w+ tool"), ("attribuzione", r"Attribution for git commits"),
              ("riassunto", r"continued from a previous conversation"), ("contesto", r"you can use the following context")]
ITEMS = re.compile(r"\n|, ")


def ripetuti(text, seen):
    """Caratteri delle voci di almeno 12 caratteri già viste in un blocco di sistema precedente; aggiorna le viste."""
    items = {i for i in ITEMS.split(text) if len(i) >= 12}
    n = sum(len(i) for i in items if i in seen)
    seen |= items
    return n


def misura(body):
    kinds, profile, images, seen, sys_kinds, blocks = collections.Counter(), [], 0, set(), {}, []
    for m in body.get("messages") or []:
        role, c = m.get("role", "?"), m.get("content")
        total = removable = thinking = repeated = 0
        for b in c if isinstance(c, list) else [{"type": "text", "text": c or ""}]:
            t = b.get("type", "?")
            if t == "text":
                n = len(b.get("text", ""))
                reminder = role == "user" and b.get("text", "").startswith("<system-reminder>")
                if role == "system" or reminder:
                    r = ripetuti(b["text"], seen) if role == "system" else 0
                    cat = ("u:" if reminder else "") + next((name for name, rx in CATEGORIES if re.search(rx, b["text"][:300])), "altro")
                    e = sys_kinds.setdefault(cat, [0, 0, 0, 0, 0, 0])
                    e[0], e[1], e[2], repeated = e[0] + 1, e[1] + n, e[2] + r, repeated + r
                    e[4] += n if n > 2000 else 0
                    blocks.append((cat, n, b["text"], len(profile)))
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
        profile.append([role[0], total, removable, thinking, repeated, 0])
    last = {text: i for i, (_, _, text, _) in enumerate(blocks)}  # solo in memoria: nel log vanno i caratteri
    for i, (cat, n, text, m) in enumerate(blocks):
        if last[text] > i:
            sys_kinds[cat][3] += n
            profile[m][5] += n
        if m >= 0.8 * len(profile):
            sys_kinds[cat][5] += n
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
