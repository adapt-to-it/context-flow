"""Funzioni pure del fold: risparmi, piegatura dei risultati dei tool, impronte e coda.

Nessuno stato di modulo. Solo piega() scrive, e solo gli originali piegati in cartella.
"""
import hashlib
import json
import os

from fold_tipi import ID_VALIDO, INIZIO, NOTA


def _sgombra(x):
    # toglie cache_control a ogni livello: non cambia il contenuto
    if isinstance(x, dict):
        return {k: _sgombra(v) for k, v in x.items() if k != "cache_control"}
    if isinstance(x, list):
        return [_sgombra(v) for v in x]
    return x


def canonico(x):
    return json.dumps(_sgombra(x), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def chiave(body):
    messaggi = body.get("messages")
    if not messaggi:
        return ""
    base = body.get("model", "") + "\n" + canonico(messaggi[0])
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def _e_pensiero(b):
    return isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking")


def _caratteri_pensiero(b):
    return sum(len(b[k]) for k in ("thinking", "signature", "data") if isinstance(b.get(k), str))


def _pensieri_da_togliere(content):
    # se restano solo thinking, non se ne toglie nessuno
    pensieri = [b for b in content if _e_pensiero(b)]
    if not pensieri or len(pensieri) == len(content):
        return []
    return pensieri


def impronta(msg):
    content = msg.get("content")
    if isinstance(content, list):
        msg = dict(msg, content=[b for b in content if not _e_pensiero(b)])
    return hashlib.sha1(canonico(msg).encode("utf-8")).hexdigest()[:16]


def _testo(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(
            isinstance(b, dict) and b.get("type") == "text" and "cache_control" not in b
            and isinstance(b.get("text"), str) for b in content):
        return "".join(b["text"] for b in content)
    return None


def _piegabile(b, soglia, cartella):
    # (testo originale, sostituto) se il blocco si piega, altrimenti None
    if not isinstance(b, dict) or b.get("type") != "tool_result":
        return None
    i = b.get("tool_use_id")
    if not isinstance(i, str) or not ID_VALIDO.match(i):
        return None
    testo = _testo(b.get("content"))
    if testo is None or len(testo) <= soglia:
        return None
    sost = testo[:INIZIO] + NOTA.format(n=len(testo), path=os.path.join(cartella, i + ".txt"))
    if len(sost) >= len(testo):
        return None
    return testo, sost


def _scrivi(cartella, i, testo):
    os.makedirs(cartella, mode=0o700, exist_ok=True)
    try:
        with open(os.path.join(cartella, i + ".txt"), "x", encoding="utf-8") as f:
            f.write(testo)
    except FileExistsError:
        pass


def risparmi(messages, cartella, soglia, thinking):
    esito = []
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            esito.append(0)
            continue
        totale = 0
        if thinking and m.get("role") == "assistant":
            totale += sum(_caratteri_pensiero(b) for b in _pensieri_da_togliere(content))
        for b in content:
            f = _piegabile(b, soglia, cartella)
            if f is not None:
                totale += len(f[0]) - len(f[1])
        esito.append(totale)
    return esito


def piega(messages, F, cartella, soglia, thinking):
    tolti = blocchi = n_pensieri = 0
    for m in messages[:F]:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        if thinking and m.get("role") == "assistant":
            pensieri = _pensieri_da_togliere(content)
            if pensieri:
                tolti += sum(_caratteri_pensiero(b) for b in pensieri)
                n_pensieri += len(pensieri)
                content = [b for b in content if not _e_pensiero(b)]
        nuovo = []
        for b in content:
            f = _piegabile(b, soglia, cartella)
            if f is None:
                nuovo.append(b)
                continue
            testo, sost = f
            _scrivi(cartella, b["tool_use_id"], testo)
            tolti += len(testo) - len(sost)
            blocchi += 1
            nuovo.append(dict(b, content=sost))
        m["content"] = nuovo
    return {"tolti": tolti, "blocchi": blocchi, "thinking": n_pensieri}


def coda(caratteri, k, T):
    if T <= 0:
        return len(caratteri)
    somma = 0
    for i in range(len(caratteri), -1, -1):
        if i < len(caratteri):
            somma += caratteri[i]
        if k * somma >= T:
            return i
    return 0


def punti(body):
    """I cache_control già nella richiesta, nell'ordine: livello alto, sistema, tool, messaggi.
    Prende ogni chiave cache_control a qualunque livello: se sbaglia, sbaglia per eccesso."""
    visti = []

    def visita(x):
        if isinstance(x, dict):
            if isinstance(x.get("cache_control"), dict):
                visti.append(x["cache_control"])
            for v in x.values():
                visita(v)
        elif isinstance(x, list):
            for v in x:
                visita(v)

    if isinstance(body.get("cache_control"), dict):
        visti.append(body["cache_control"])
    for parte in ("system", "tools", "messages"):
        visita(body.get(parte))
    return visti


def segna(messages, indice, modello):
    """Mette una copia di modello come cache_control sull'ultimo blocco adatto del messaggio a indice, o del più
    vicino tra i 5 che lo precedono. Ritorna (indice del messaggio, 1 se ha aggiunto un punto e 0 se c'era già),
    oppure None. I contenuti a stringa non si toccano: cambiarne la forma potrebbe cambiare il prefisso in cache."""
    for i in range(min(indice, len(messages) - 1), max(-1, indice - 6), -1):
        content = messages[i].get("content")
        for b in reversed(content if isinstance(content, list) else []):
            if not isinstance(b, dict):
                continue
            if isinstance(b.get("cache_control"), dict):
                return i, 0
            if b.get("type") in ("tool_use", "tool_result") or (b.get("type") == "text" and b.get("text")):
                b["cache_control"] = dict(modello)
                return i, 1
    return None
