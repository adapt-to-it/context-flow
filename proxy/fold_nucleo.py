"""Funzioni pure del fold: risparmi, piegatura dei risultati dei tool, impronte e coda.

Nessuno stato di modulo. Solo piega() e livello2() scrivono, e solo in cartella: gli originali piegati o i turni chiusi.
"""
import base64
import binascii
import hashlib
import json
import os

from fold_tipi import ESTENSIONI_IMMAGINE, ID_VALIDO, INIZIO, LINEA_LUNGO, NOTA, NOTA_IMMAGINE, NOTA_INPUT, NOTA_LUNGO, NOTA_TURNO, RIPETIBILE, RIPRISTINATO, SEGNO, SOGLIA_TURNO, STRUMENTI, TESTO_LUNGO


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


def _immagini(b, cartella):
    # (blocco nuovo, file da scrivere, caratteri aggiunti) se un tool_result contiene immagini in base64, altrimenti None.
    # Ogni immagine diventa una nota col percorso del file; un'immagine con cache_control resta com'è.
    if not isinstance(b, dict) or b.get("type") != "tool_result" or not isinstance(b.get("content"), list):
        return None
    i = b.get("tool_use_id")
    if not isinstance(i, str) or not ID_VALIDO.match(i):
        return None
    nuovo, scritture, aggiunti = [], [], 0
    for n, x in enumerate(b["content"]):
        s = x.get("source") if isinstance(x, dict) and x.get("type") == "image" and "cache_control" not in x else None
        tipo = s.get("media_type") if isinstance(s, dict) and s.get("type") == "base64" and isinstance(s.get("data"), str) else None
        est = ESTENSIONI_IMMAGINE.get(tipo) if isinstance(tipo, str) else None
        if est is None:
            nuovo.append(x)
            continue
        nome = "%s_%d.%s" % (i, n, est)
        nota = NOTA_IMMAGINE.format(path=os.path.join(cartella, nome))
        scritture.append((nome, s["data"]))
        nuovo.append({"type": "text", "text": nota})
        aggiunti += len(nota)
    if not scritture:
        return None
    return dict(b, content=nuovo), scritture, aggiunti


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
    conta = {"blocchi": 0, "thinking": 0, "input": 0, "doppi": 0, "ripristinati": 0, "immagini": 0}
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
            f = _immagini(b, cartella) if piu.get("immagini") else None
            if f is not None:
                blocco, imm, aggiunti = f
                scritture += imm
                tolti -= aggiunti  # nel profilo un'immagine vale 0 caratteri: la nota li aggiunge
                conta["immagini"] += len(imm)
                nuovo.append(blocco)
                continue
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
    if nome.rsplit(".", 1)[-1] in ESTENSIONI_IMMAGINE.values():  # testo è il base64 dell'immagine
        try:
            dati = base64.b64decode(testo, validate=True)
        except (binascii.Error, ValueError):
            return
        try:
            with open(os.path.join(cartella, nome), "xb") as f:
                f.write(dati)
        except FileExistsError:
            pass
        return
    try:
        # newline="": l'originale si scrive com'è; su Windows il modo testo cambierebbe "\n" in "\r\n"
        with open(os.path.join(cartella, nome), "x", encoding="utf-8", newline="") as f:
            f.write(testo)
    except FileExistsError:
        pass


def risparmi(messages, cartella, soglia, thinking, piu=None):
    return [tolti for _, tolti, _, _ in _scorri(messages, cartella, soglia, thinking, piu)]


def piega(messages, F, cartella, soglia, thinking, piu=None):
    chiavi = ["blocchi", "thinking"] + (["input", "doppi", "ripristinati"] if piu is not None else [])
    chiavi += ["immagini"] if piu is not None and piu.get("immagini") else []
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


# --- secondo livello: i turni vecchi si chiudono, restano messaggio dell'utente, testata, promemoria e finale

_TIPI_ASSISTENTE = ("text", "tool_use", "thinking", "redacted_thinking")


def inizi_turno(messages):
    return [i for i, m in enumerate(messages) if _apre_turno(m)]


def _turni(messages):
    # (inizio, fine esclusa) di ogni turno; i messaggi prima del primo inizio non stanno in nessun turno
    inizi = inizi_turno(messages)
    return [(s, inizi[k + 1] if k + 1 < len(inizi) else len(messages)) for k, s in enumerate(inizi)]


def _blocchi(m):
    content = m.get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _e_finale(m):
    # assistant con un text e senza tool_use: la risposta che resta del turno
    content = m.get("content")
    if m.get("role") != "assistant":
        return False
    if isinstance(content, str):
        return True
    return (isinstance(content, list) and not any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content)
            and any(isinstance(b, dict) and b.get("type") == "text" for b in content))


def _solo_testo(content):
    return isinstance(content, str) or (
        isinstance(content, list) and all(isinstance(b, dict) and b.get("type") == "text" for b in content))


def _chiudibile(intermedi):
    # ogni intermedio è di un tipo noto, e ogni tool_use ha il suo tool_result tra gli intermedi e viceversa
    usi, risultati = [], []
    for m in intermedi:
        content = m.get("content")
        if m.get("role") == "system":
            continue
        if m.get("role") == "assistant":
            if isinstance(content, str):
                continue
            if not isinstance(content, list):
                return False
            for b in content:
                if not isinstance(b, dict) or b.get("type") not in _TIPI_ASSISTENTE:
                    return False
                if b["type"] == "tool_use":
                    if not isinstance(b.get("id"), str):
                        return False
                    usi.append(b["id"])
            continue
        if m.get("role") == "user" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    if not isinstance(b.get("tool_use_id"), str) or not _solo_testo(b.get("content")):
                        return False
                    risultati.append(b["tool_use_id"])
                elif not (isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
                          and b["text"].startswith("<system-reminder>")):
                    return False
            continue
        return False
    return sorted(usi) == sorted(risultati)


def _chiusura(messages, s, e):
    # (fine della testata, indice del finale, indici dei tolti, nome del file del turno) se il turno [s, e) si chiude
    t = s + 1
    while t < e and messages[t].get("role") == "system":
        t += 1
    f = e - 1
    while f >= t and messages[f].get("role") == "system":
        f -= 1
    if f < t or not _e_finale(messages[f]) or not _chiudibile(messages[t:f]):
        return None
    tolti = [i for i in range(t, f) if messages[i].get("role") != "system"]
    if not tolti:
        return None
    canonico_tolti = canonico([messages[i] for i in tolti])
    if len(canonico_tolti) <= SOGLIA_TURNO:
        return None
    h = hashlib.sha1(canonico_tolti.encode("utf-8")).hexdigest()[:16]
    return t, f, tolti, "turno_%s.json" % h


def livello2(messages, da, F2, cartella, protetti=(), scrivi=True):
    """Chiude i turni interi in [da, F2) che non iniziano in protetti: restano testata, promemoria e finale.
    Ritorna (lista nuova con gli stessi oggetti, {"turni", "indici" dei tolti, "note": caratteri delle note}).
    Non tocca messages. Con scrivi il dettaglio di ogni turno va in cartella, come file nuovo."""
    nuovi, indici, note, turni = [], [], 0, 0
    fine = 0
    for s, e in _turni(messages):
        if s < da or e > F2 or s in protetti:
            continue
        c = _chiusura(messages, s, e)
        if c is None:
            continue
        t, f, tolti, nome = c
        testo = json.dumps(_sgombra([messages[i] for i in tolti]), ensure_ascii=False, indent=1)
        nota = NOTA_TURNO.format(n=len(tolti), path=os.path.join(cartella, nome))
        if scrivi:
            _scrivi(cartella, nome, testo)
        nuovi.extend(messages[fine:t])
        nuovi.append({"role": "system", "content": nota})
        nuovi.extend(m for m in messages[t:f] if m.get("role") == "system")
        fine = f
        indici.extend(tolti)
        note += len(nota)
        turni += 1
    nuovi.extend(messages[fine:])
    return nuovi, {"turni": turni, "indici": indici, "note": note}


def riletti(messages, cartella, recenti):
    """Gli inizi dei turni di cui uno degli ultimi `recenti` turni ha riletto un file del fold: un risultato,
    un input o il file di un turno chiuso."""
    turni = _turni(messages)
    origine = {}
    for s, e in turni:
        for m in messages[s:e]:
            for b in _blocchi(m):
                if b.get("type") == "tool_use" and isinstance(b.get("id"), str):
                    origine[os.path.join(cartella, b["id"] + ".txt")] = s
                    origine[os.path.join(cartella, b["id"] + ".input.json")] = s
        c = _chiusura(messages, s, e)
        if c is not None:
            origine[os.path.join(cartella, c[3])] = s
    ultimi = turni[max(0, len(turni) - recenti):] if recenti > 0 else []
    letti = set()
    for s, e in ultimi:
        for m in messages[s:e]:
            for b in _blocchi(m):
                if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                    for v in b["input"].values():
                        if isinstance(v, str) and v in origine:
                            letti.add(origine[v])
    return letti


# --- terzo livello: i turni scelti, interi, vanno in un file; al loro posto una riga per turno

def _testo_utente(m):
    # il testo dell'utente che apre il turno, senza promemoria, con gli spazi compressi
    content = m.get("content")
    pezzi = [content] if isinstance(content, str) else [b.get("text") for b in _blocchi(m) if b.get("type") == "text"]
    testi = [t for t in pezzi if isinstance(t, str) and not t.startswith("<system-reminder>")]
    return " ".join(" ".join(testi).split())[:TESTO_LUNGO]


def livello3(messages, chiudi, cartella, scrivi=True):
    """Archivia interi i turni che iniziano con un messaggio di chiudi (per identità), tranne il primo e quello che
    arriva a fine lista. Ogni turno va in un file lungo_<hash>.json; per ogni serie di turni consecutivi resta un
    messaggio di sistema con una riga per turno, subito dopo il messaggio dell'utente che apre il turno seguente:
    l'API accetta un messaggio system solo dopo uno user (o dopo altri system che seguono uno user). Ritorna (lista nuova con gli stessi oggetti,
    {"turni", "indici" dei tolti, "note": caratteri delle note}). Non tocca messages.
    Con scrivi i turni vanno in cartella, come file nuovi."""
    arch = []  # (inizio, fine esclusa, nome del file, testo del file, riga) di ogni turno da archiviare
    for k, (s, e) in enumerate(_turni(messages)):
        if k == 0 or e == len(messages) or not any(messages[s] is c for c in chiudi):
            continue
        turno = messages[s:e]
        h = hashlib.sha1(canonico(turno).encode("utf-8")).hexdigest()[:16]
        nome = "lungo_%s.json" % h
        testo = json.dumps(_sgombra(turno), ensure_ascii=False, indent=1)
        riga = LINEA_LUNGO.format(testo=_testo_utente(messages[s]), path=os.path.join(cartella, nome))
        arch.append((s, e, nome, testo, riga))
    gruppi = []  # [inizio, fine esclusa, righe] di ogni serie di turni consecutivi
    # i messaggi che aggiungono o tolgono strumenti restano in contesto: l'API rifiuta una tool_removal
    # (o una tool_addition) che nomina uno strumento di cui non vede più l'aggiunta
    for s, e, _, _, riga in arch:
        if gruppi and gruppi[-1][1] == s:
            gruppi[-1][1] = e
            gruppi[-1][2].append(riga)
        else:
            gruppi.append([s, e, [riga]])
    nuovi, fine, note = [], 0, 0
    for s, e, righe in gruppi:
        nota = NOTA_LUNGO + "".join(righe)
        nuovi.extend(messages[fine:s])
        nuovi.append(messages[e])  # apre il turno seguente, che non si archivia: i gruppi finiscono prima di lui
        nuovi.append({"role": "system", "content": nota})
        nuovi.extend(m for m in messages[s:e] if _strumenti(m))
        fine = e + 1
        note += len(nota)
    nuovi.extend(messages[fine:])
    if scrivi:
        for _, _, nome, testo, _ in arch:
            _scrivi(cartella, nome, testo)
    indici = [i for s, e, _, _, _ in arch for i in range(s, e) if not _strumenti(messages[i])]
    return nuovi, {"turni": len(arch), "indici": indici, "note": note}


def _strumenti(m):
    # messaggio system che aggiunge o toglie strumenti a metà conversazione
    return m.get("role") == "system" and any(b.get("type") in STRUMENTI for b in _blocchi(m))


def file_toccati(messages, i, j):
    # i percorsi di file negli input dei tool_use tra i e j (j escluso)
    letti = set()
    for m in messages[i:j]:
        for b in _blocchi(m):
            if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                for k in ("file_path", "path", "notebook_path"):
                    if isinstance(b["input"].get(k), str):
                        letti.add(b["input"][k])
    return letti
