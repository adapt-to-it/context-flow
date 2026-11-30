"""Funzioni pure del fold: risparmi, piegatura dei risultati dei tool, impronte e coda.

Nessuno stato di modulo. Solo piega() scrive, e solo gli originali piegati in cartella.
"""
import hashlib
import json
import os

from fold_tipi import ID_VALIDO, INIZIO, NOTA, NOTA_INPUT, RIPETIBILE, RIPRISTINATO, SEGNO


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


def _lunghezza_json(x):
    return len(json.dumps(x, ensure_ascii=False))


def _input(b, soglia, cartella):
    # (input originale, input piegato) se un tool_use ha stringhe di primo livello oltre soglia, altrimenti None
    if not soglia or not isinstance(b, dict) or b.get("type") != "tool_use":
        return None
    i = b.get("id")
    inp = b.get("input")
    if not isinstance(i, str) or not ID_VALIDO.match(i) or not isinstance(inp, dict):
        return None
    nuovo = {}
    for k, v in inp.items():
        if isinstance(v, str) and len(v) > soglia:
            v = v[:INIZIO] + NOTA_INPUT.format(n=len(v), path=os.path.join(cartella, i + ".input.json"))
        nuovo[k] = v
    if _lunghezza_json(nuovo) >= _lunghezza_json(inp):
        return None
    return inp, nuovo


def _ripristinato(b, soglia, cartella):
    # (testo originale, sostituto, nome del file) se il testo è un file rimesso nel contesto e si piega, altrimenti None
    # solo un promemoria intero (comincia con <system-reminder>) che dichiara subito di essere un file riletto:
    # mai un testo dell'utente o un riassunto che contiene quella frase più avanti
    if not isinstance(b, dict) or b.get("type") != "text" or "cache_control" in b:
        return None
    testo = b.get("text")
    if (not isinstance(testo, str) or len(testo) <= soglia or not testo.startswith("<system-reminder>")
            or not RIPRISTINATO.search(testo[:200])):
        return None
    nome = "r_" + hashlib.sha1(testo.encode("utf-8")).hexdigest()[:16]
    sost = testo[:INIZIO] + NOTA.format(n=len(testo), path=os.path.join(cartella, nome + ".txt"))
    if testo.startswith("<system-reminder>"):
        sost += "\n</system-reminder>"
    if len(sost) >= len(testo):
        return None
    return testo, sost, nome


def _doppio(b, visti):
    # un testo senza cache_control, già visto in un messaggio precedente
    return (isinstance(b, dict) and b.get("type") == "text" and "cache_control" not in b
            and isinstance(b.get("text"), str) and b["text"] in visti)


def _ripetibili(content):
    # i promemoria ripetibili che un messaggio contiene
    if isinstance(content, str):
        testi = [content]
    elif isinstance(content, list):
        testi = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    else:
        testi = []
    return {t for t in testi if isinstance(t, str) and RIPETIBILE.search(t[:300])}


def _apre_turno(m):
    # messaggio dell'utente senza risultati di tool: apre un turno
    content = m.get("content")
    if m.get("role") != "user":
        return False
    return isinstance(content, str) or (
        isinstance(content, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def _tratta(m, cartella, soglia, thinking, piu, visti, testata):
    """Ritorna (contenuto nuovo oppure None, risparmio, conteggi, file da scrivere) di un messaggio, senza toccarlo.
    visti: i promemoria già visti nei messaggi precedenti; testata: il messaggio sta nella testata di un turno."""
    content = m.get("content")
    conta = {"blocchi": 0, "thinking": 0, "input": 0, "doppi": 0, "ripristinati": 0}
    scritture = []
    doppi = piu is not None and piu["doppi"] and not testata and m.get("role") == "system"
    if isinstance(content, str):
        if doppi and content in visti:
            conta["doppi"] = 1
            return SEGNO, len(content) - len(SEGNO), conta, scritture
        return None, 0, conta, scritture
    if not isinstance(content, list):
        return None, 0, conta, scritture
    tolti = 0
    if thinking and m.get("role") == "assistant":
        pensieri = _pensieri_da_togliere(content)
        if pensieri:
            tolti += sum(_caratteri_pensiero(b) for b in pensieri)
            conta["thinking"] = len(pensieri)
            content = [b for b in content if not _e_pensiero(b)]
    nuovo = []
    for b in content:
        if doppi and _doppio(b, visti):
            tolti += len(b["text"])
            conta["doppi"] += 1
            continue
        f = _piegabile(b, soglia, cartella)
        if f is not None:
            testo, sost = f
            scritture.append((b["tool_use_id"] + ".txt", testo))
            tolti += len(testo) - len(sost)
            conta["blocchi"] += 1
            nuovo.append(dict(b, content=sost))
            continue
        if piu is not None:
            f = _input(b, piu["input"], cartella)
            if f is not None:
                inp, nuovo_inp = f
                scritture.append((b["id"] + ".input.json", json.dumps(inp, ensure_ascii=False)))
                tolti += _lunghezza_json(inp) - _lunghezza_json(nuovo_inp)
                conta["input"] += 1
                nuovo.append(dict(b, input=nuovo_inp))
                continue
            if piu["ripristinati"] and m.get("role") == "user":
                f = _ripristinato(b, soglia, cartella)
                if f is not None:
                    testo, sost, nome = f
                    scritture.append((nome + ".txt", testo))
                    tolti += len(testo) - len(sost)
                    conta["ripristinati"] += 1
                    nuovo.append(dict(b, text=sost))
                    continue
        nuovo.append(b)
    if conta["doppi"] and not nuovo:
        # tutti i blocchi erano promemoria visti: resta un segno, perché il messaggio non resti vuoto
        nuovo.append({"type": "text", "text": SEGNO})
        tolti -= len(SEGNO)
    return nuovo, tolti, conta, scritture


def _scorri(messages, cartella, soglia, thinking, piu):
    """Per ogni messaggio: (contenuto nuovo, risparmio, conteggi, file da scrivere). Non tocca messages.
    I promemoria visti vengono da tutti i messaggi precedenti, testate comprese, nella forma originale."""
    visti = set()
    in_testa = False
    esito = []
    for m in messages:
        testata = in_testa and m.get("role") == "system"
        esito.append(_tratta(m, cartella, soglia, thinking, piu, visti, testata))
        if m.get("role") == "system":
            visti.update(_ripetibili(m.get("content")))
        in_testa = _apre_turno(m) or testata
    return esito


def _scrivi(cartella, nome, testo):
    os.makedirs(cartella, mode=0o700, exist_ok=True)
    try:
        with open(os.path.join(cartella, nome), "x", encoding="utf-8") as f:
            f.write(testo)
    except FileExistsError:
        pass


def risparmi(messages, cartella, soglia, thinking, piu=None):
    return [tolti for _, tolti, _, _ in _scorri(messages, cartella, soglia, thinking, piu)]


def piega(messages, F, cartella, soglia, thinking, piu=None):
    chiavi = ["blocchi", "thinking"] + (["input", "doppi", "ripristinati"] if piu is not None else [])
    esito = {"tolti": 0, **{k: 0 for k in chiavi}}
    for m, (nuovo, tolti, conta, scritture) in zip(messages[:F], _scorri(messages[:F], cartella, soglia, thinking, piu)):
        for nome, testo in scritture:
            _scrivi(cartella, nome, testo)
        if nuovo is not None:
            m["content"] = nuovo
        esito["tolti"] += tolti
        for k in chiavi:
            esito[k] += conta[k]
    return esito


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
