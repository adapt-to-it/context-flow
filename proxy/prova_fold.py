"""Modulo di prova per passante.py (quarto argomento): piega i `create` e salva i corpi delle richieste e delle risposte.

Solo per un'istanza di prova su un'altra porta, con sessioni di prova: scrive su disco i corpi interi (mai le
intestazioni, che non riceve). Mai sull'istanza in servizio.
I comandi stanno in $CF_PROVA/comandi.json e si rileggono a ogni richiesta:
  {"frontiera": N, "soglia": 800, "thinking": false, "rompi": false}
frontiera: si piegano i primi N messaggi dei `create` (0 = niente). thinking: toglie anche i thinking di quei messaggi.
rompi: guasta il `previous_message_id` del prossimo `continue`, così l'API risponde 404 (poi si spegne da solo).
"""
import itertools, json, os

DIR = os.environ.get("CF_PROVA", "/tmp/cf-prova")
N = itertools.count(1)
for d in ("corpi", "originali"):
    os.makedirs(os.path.join(DIR, d), mode=0o700, exist_ok=True)


def piega(body, cfg, fold):
    """Sostituisce i risultati dei tool grandi con inizio più puntatore. Stesso ingresso, stessa uscita."""
    for m in body["messages"][:cfg["frontiera"]]:
        c = m.get("content")
        if not isinstance(c, list):
            continue
        if cfg.get("thinking") and m["role"] == "assistant":
            kept = [b for b in c if b.get("type") not in ("thinking", "redacted_thinking")]
            if kept and len(kept) < len(c):  # un messaggio di soli thinking resta com'è
                fold["thinking"] = fold.get("thinking", 0) + len(c) - len(kept)
                m["content"] = c = kept
        for b in c:
            x = b.get("content") if b.get("type") == "tool_result" else None
            if isinstance(x, list) and all(y.get("type") == "text" for y in x):
                x = "".join(y["text"] for y in x)
            if not isinstance(x, str) or len(x) <= cfg.get("soglia", 800):
                continue
            path = os.path.join(DIR, "originali", b["tool_use_id"] + ".txt")
            with open(path, "w") as f:
                f.write(x)
            b["content"] = (x[:200] + f"\n[context-flow: risultato piegato, {len(x)} caratteri in tutto. "
                            f"L'originale intero è nel file {path}: rileggilo con Read se ti serve.]")
            fold["piegati"] = fold.get("piegati", 0) + 1


def richiesta(rec, plain):
    """Ritorna il corpo da inviare, o None per lasciarlo com'è."""
    if not rec["path"].startswith("/v1/messages") or "count_tokens" in rec["path"]:
        return None
    body, rec["n"] = json.loads(plain), next(N)
    cfg_path = os.path.join(DIR, "comandi.json")
    cfg, thread, fold = json.load(open(cfg_path)), body.get("thread") or {}, {}
    if cfg.get("rompi") and thread.get("type") == "continue":
        thread["previous_message_id"] = thread["previous_message_id"][:-6] + "000000"
        fold["rotto"], cfg["rompi"] = True, False
        json.dump(cfg, open(cfg_path, "w"))
    if thread.get("type") == "create" and cfg.get("frontiera"):
        piega(body, cfg, fold)
    new = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode() if fold else None
    rec["fold"] = dict(fold, prima=len(plain), dopo=len(new or plain))
    with open(os.path.join(DIR, "corpi", "%03d-req.json" % rec["n"]), "wb") as f:
        f.write(new or plain)
    return new


def risposta(rec, chunk):
    if "n" in rec:
        with open(os.path.join(DIR, "corpi", "%03d-resp.txt" % rec["n"]), "ab") as f:
            f.write(chunk)
