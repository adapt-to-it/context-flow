"""Fold in servizio: piega i risultati dei tool nelle sessioni attive (fold.json in BASE).

passante.py lo carica al posto di ombra.py: richiesta(rec, plain) prima dell'inoltro, risposta(rec, pezzo) per ogni
pezzo dello stream. Un'eccezione fa partire l'originale. Le richieste fuori dal fold passano com'è, e l'ombra
misura comunque i create.
"""
import json
import os
import re
import sys
import threading
import time

QUI = os.path.dirname(os.path.abspath(__file__))
if QUI not in sys.path:
    sys.path.insert(0, QUI)
import fold_nucleo as nucleo  # noqa: E402
import ombra  # noqa: E402
from fold_tipi import FINESTRA_BASE, ID_VALIDO, K_INIZIALE, K_MAX, K_MIN, PREDEFINITI, PUNTI_MAX, SCALATE, TTL_CACHE  # noqa: E402

BASE = os.environ.get("CF_FOLD") or os.path.expanduser("~/.claude/context-flow")
MAX_IDS = 20000  # identificativi di messaggio ricordati per ritrovare la conversazione di un continue
RECENTI = 4  # ultimi identificativi di ogni conversazione su disco: l'ultimo può essere di una risposta troncata
# dall'arresto del proxy, che Claude Code non ha visto e ripete col precedente (4 dic: due conversazioni perse così)
MAX_SEGUITE = 64  # richieste seguite in attesa della fine dello stream
MAX_BUFFER = 65536  # byte di stream accumulati per una richiesta seguita; oltre si rinuncia alla taratura
USO = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
RE_ID = re.compile(rb'"id":"(msg_[A-Za-z0-9_-]{1,128})"')
RE_USO = {n: re.compile(rb'"%s":(\d+)[,}]' % n.encode("ascii")) for n in USO}

_lock = threading.Lock()  # stato, mappe e file di stato
_cfg = None  # (mtime di fold.json, impostazioni)
_sessioni = {}  # sessione -> {chiave: conversazione}
_ids = {}  # identificativo di messaggio -> (sessione, conversazione)
_seguite = {}  # id(rec) -> richiesta seguita in attesa della fine dello stream


def ora():
    return time.time()


def _conv(chiave, F=0, impronta=None, k=K_INIZIALE, t=None):
    return {"chiave": chiave, "F": F, "impronta": impronta, "k": k, "t": t, "ctx": None, "car": [], "ris": [],
            "forza": False, "t_provoca": None, "P": None, "rotta": False, "L2": [0, 0, []], "senza_l2": False,
            "A": None, "tA": None, "L3": []}


def _impostazioni():
    # con _lock tenuto: fold.json sopra PREDEFINITI, riletto quando cambia mtime
    global _cfg
    percorso = os.path.join(BASE, "fold.json")
    try:
        mtime = os.stat(percorso).st_mtime
    except FileNotFoundError:
        mtime = None
    if _cfg is None or _cfg[0] != mtime:
        cfg = dict(PREDEFINITI)
        if mtime is not None:
            with open(percorso, encoding="utf-8") as f:
                cfg.update((k, v) for k, v in json.load(f).items() if k in PREDEFINITI)
        _cfg = (mtime, cfg)
    return _cfg[1]


def _reale(sessione, cfg):
    # fold vero solo nelle sessioni elencate ("*" = tutte)
    return sessione in cfg["sessioni"] or "*" in cfg["sessioni"]


def _attiva(sessione, cfg):
    # le sessioni elencate hanno il fold vero; con "asciutto" le altre sono seguite senza toccare le richieste
    if not isinstance(sessione, str) or not ID_VALIDO.match(sessione):
        return False
    if not _reale(sessione, cfg) and not cfg["asciutto"]:
        return False
    return not os.path.exists(os.path.join(BASE, "fold-spento"))


def _cartella(sessione):
    return os.path.join(BASE, "fold", sessione)


def _convs(sessione):
    # con _lock tenuto: lo stato della sessione è letto dal disco al primo uso
    if sessione not in _sessioni:
        convs = {}
        try:
            with open(os.path.join(_cartella(sessione), "stato.json"), encoding="utf-8") as f:
                dati = json.load(f)
        except FileNotFoundError:
            dati = {}
        for chiave, s in dati.items():
            convs[chiave] = _conv(chiave, F=s["F"], impronta=s["impronta"], k=s["k"], t=s["t"])
            convs[chiave]["P"] = s.get("P")
            convs[chiave]["rotta"] = bool(s.get("rotta"))
            convs[chiave]["L2"] = s.get("L2") or [0, 0, []]
            convs[chiave]["senza_l2"] = bool(s.get("senza_l2"))
            convs[chiave]["A"], convs[chiave]["tA"] = s.get("A"), s.get("tA")
            convs[chiave]["L3"] = s.get("L3") or []
            convs[chiave]["ctx"], convs[chiave]["lungo_vuoto"] = s.get("ctx"), s.get("lungo_vuoto")
            convs[chiave]["cieca"] = True  # le misure dei messaggi non stanno su disco: le rifà il prossimo create
            # dopo un riavvio il continue che segue una delle ultime risposte si ricollega
            recenti = [i for i in (s.get("recenti") or []) if isinstance(i, str) and i]
            if s.get("id"):
                convs[chiave]["ultimo_id"] = s["id"]
                if s["id"] not in recenti:
                    recenti.append(s["id"])
            convs[chiave]["recenti"] = recenti[-RECENTI:]
            for i in convs[chiave]["recenti"]:
                _ids.setdefault(i, (sessione, convs[chiave]))
        _sessioni[sessione] = convs
    return _sessioni[sessione]


def _salva(sessione):
    # con _lock tenuto: scrittura atomica, cartella 700
    cartella = _cartella(sessione)
    os.makedirs(cartella, mode=0o700, exist_ok=True)
    dati = {c: {"F": v["F"], "impronta": v["impronta"], "k": v["k"], "t": v["t"], "P": v["P"], "rotta": v.get("rotta", False),
                "L2": v.get("L2") or [0, 0, []], "senza_l2": v.get("senza_l2", False),
                "A": v.get("A"), "tA": v.get("tA"), "L3": v.get("L3") or [],
                "id": v.get("ultimo_id"), "ctx": v.get("ctx"), "lungo_vuoto": v.get("lungo_vuoto"),
                "recenti": v.get("recenti") or []}
            for c, v in _sessioni[sessione].items()}
    percorso = os.path.join(cartella, "stato.json")
    tmp = percorso + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dati, f)
    os.replace(tmp, percorso)


def _ricorda(msg_id, sessione, conv):
    # con _lock tenuto
    _ids[msg_id] = (sessione, conv)
    conv["ultimo_id"] = msg_id
    conv["recenti"] = ([i for i in conv.get("recenti") or [] if i != msg_id] + [msg_id])[-RECENTI:]
    while len(_ids) > MAX_IDS:
        del _ids[next(iter(_ids))]


def _segui(rec, sessione, conv, inviati):
    # con _lock tenuto: la richiesta resta in attesa dello stream; rec è tenuto vivo, quindi id(rec) non si riusa
    _seguite[id(rec)] = {"rec": rec, "sessione": sessione, "conv": conv, "inviati": inviati, "buf": b""}
    while len(_seguite) > MAX_SEGUITE:
        del _seguite[next(iter(_seguite))]


def _bytes(body):
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _id_guasto(msg_id):
    # ultimi 6 caratteri → 000000 (111111 se già così): l'API non trova il messaggio e risponde 404
    return msg_id[:-6] + ("111111" if msg_id[-6:] == "000000" else "000000")


def _piu(cfg):
    # cosa si piega oltre a risultati e thinking
    return {k: cfg[k] for k in ("input", "doppi", "ripristinati", "immagini")}


def _inizio_turno(messaggi):
    """Indice del messaggio dell'utente che apre il turno, se questi messaggi finiscono con l'apertura di un turno:
    l'ultimo messaggio non di ruolo system è dell'utente e non porta risultati dei tool. Altrimenti None."""
    for i in range(len(messaggi) - 1, -1, -1):
        m = messaggi[i]
        if m.get("role") == "system":
            continue
        c = m.get("content")
        if m.get("role") != "user" or (isinstance(c, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in c)):
            return None
        return i
    return None


def _ultimo_segnabile(messaggi, fine, tolti):
    """L'ultimo messaggio prima di `fine` che resta dopo il secondo livello e può portare un punto di cache."""
    tolti = set(tolti)
    for i in range(min(fine, len(messaggi)) - 1, max(-1, fine - 12), -1):
        c = messaggi[i].get("content")
        if i in tolti or messaggi[i].get("role") not in ("user", "assistant") or not isinstance(c, list):
            continue
        if any(isinstance(b, dict) and (b.get("type") in ("tool_use", "tool_result")
                                        or (b.get("type") == "text" and b.get("text"))) for b in c):
            return i
    return None


def _blocchi_tra(lista, da, a):
    """Blocchi di contenuto dopo il messaggio `da` fino ad `a` compreso, nella lista già chiusa. None se mancano."""
    ids = [id(x) for x in lista]
    if id(da) not in ids or id(a) not in ids or ids.index(id(a)) <= ids.index(id(da)):
        return None
    return sum(len(x["content"]) if isinstance(x.get("content"), list) else 1
               for x in lista[ids.index(id(da)) + 1:ids.index(id(a)) + 1])


def _segno_cc(messaggi):
    """Dove sta l'ultimo punto di cache già nella richiesta (quello di Claude Code): (messaggio, blocco) o None."""
    for i in range(len(messaggi) - 1, -1, -1):
        c = messaggi[i].get("content")
        for b in range(len(c) - 1, -1, -1) if isinstance(c, list) else ():
            if isinstance(c[b], dict) and isinstance(c[b].get("cache_control"), dict):
                return i, b
    return None


def _segna(messaggi, punto, modello):
    """Mette un punto di cache a [messaggio, blocco]; con blocco None sceglie nucleo.segna. Ritorna (messaggio,
    punti aggiunti) o None. Un contenuto a stringa diventa il blocco di testo che Claude Code aveva segnato."""
    i, b = punto
    if b is None:
        return nucleo.segna(messaggi, i, modello)
    c = messaggi[i].get("content")
    if isinstance(c, str) and b == 0 and c:
        c = messaggi[i]["content"] = [{"type": "text", "text": c}]
    if not isinstance(c, list) or b >= len(c) or not isinstance(c[b], dict):
        return None
    if isinstance(c[b].get("cache_control"), dict):
        return i, 0
    c[b]["cache_control"] = dict(modello)
    return i, 1


def _create(rec, sessione, cfg, body):
    # con _lock tenuto
    t0 = ora()
    messaggi = body.get("messages") or []
    misura = ombra.misura(body)
    car = [p[1] for p in misura["profilo"]]
    fissi = misura["sistema"] + misura["tool"]
    cartella = os.path.join(_cartella(sessione), "originali")
    soglia, thinking = cfg["soglia"], cfg["thinking"]
    chiave = nucleo.chiave(body)
    convs = _convs(sessione)
    conv = convs.get(chiave)
    if conv is None:
        conv = convs[chiave] = _conv(chiave)
    if conv.get("rotta"):  # l'API ha rifiutato una richiesta piegata di questa conversazione: passa com'è
        rec["fold"] = {"conv": chiave[:8], "rotta": True}
        return None
    conv["car"] = car
    conv["cieca"] = False
    conv["ris"] = nucleo.risparmi(messaggi, cartella, soglia, thinking, _piu(cfg))
    ris, F, k = conv["ris"], conv["F"], conv["k"]
    azzerata = F > len(messaggi) or (F > 0 and nucleo.impronta(messaggi[F - 1]) != conv["impronta"])
    if azzerata:  # cronologia riscritta (o due conversazioni con lo stesso primo messaggio): si riparte da zero
        F, conv["P"], conv["L2"], conv["A"] = 0, None, [0, 0, []], None
        conv["L3"] = []
    adesso = ora()
    pausa = adesso - conv["t"] if conv["t"] is not None else 0
    primo = F == 0  # nulla di piegato finora: il primo avanzamento riscrive comunque tutta la conversazione
    # A inizio turno la frontiera è il messaggio dell'utente (coda zero): così la fine della richiesta coincide
    # con la frontiera e la voce di cache che Claude Code scrive lì resta valida. A metà turno: coda in token.
    inizio = _inizio_turno(messaggi) if cfg["turno"] else None
    C = inizio if inizio is not None else nucleo.coda(car, k, cfg["coda"])
    motivo = None
    if C > F:
        libera = k * sum(ris[F:C]) >= (cfg["guadagno"] if inizio is None else cfg["guadagno_turno"])
        prima = k * (fissi + sum(car) - sum(ris[:F]))
        if conv["forza"] and libera:
            motivo = "provocato"
        elif conv["t"] is not None and adesso - conv["t"] >= cfg["freddo"]:
            motivo = "freddo"
        elif inizio is not None:
            motivo = "turno" if libera and prima >= cfg["minimo"] else None
        elif libera and prima >= cfg["alta"]:
            motivo = "caldo"
        if motivo:
            F = C
    # l'impronta si prende prima di piegare: piega() modifica i messaggi in place
    impronta = nucleo.impronta(messaggi[F - 1]) if F > 0 else None
    asciutto = not _reale(sessione, cfg)  # in asciutto non si piega e non si scrive: si conta soltanto
    piegato = ({"tolti": sum(ris[:F]), "blocchi": None, "thinking": None} if asciutto
               else nucleo.piega(messaggi, F, cartella, soglia, thinking, _piu(cfg)))
    tolti = piegato["tolti"]
    dopo = fissi + sum(car) - tolti
    inviati = fissi + sum(car) if asciutto else dopo
    # Punti di cache: la cache si ritrova solo dove c'è un cache_control, e Claude Code segna la fine della
    # conversazione. Un punto P prima della frontiera fa rileggere il prefisso fino a P all'avanzamento
    # successivo, ma solo se la voce è stata scritta: succede quando la richiesta riscrive quel tratto, cioè
    # a un avanzamento, non quando tutto si rilegge da una voce più lunga. A un avanzamento servirebbero
    # quindi due punti: il vecchio P (per leggere) e la frontiera nuova (per la volta dopo). Claude Code ne
    # usa 3 su 4: con un solo punto libero si tiene P finché la frontiera nuova non vale il doppio.
    # Se l'API rifiuta una richiesta segnata, quella conversazione non si segna più (vedi risposta).
    # Voce riusabile: se fino al punto di Claude Code (l'ultimo messaggio) non resta nulla da piegare, la voce
    # che questa richiesta scrive lì non cambierà più. Diventa P senza spendere il nostro punto, che così
    # basta per rileggere il P di prima. Succede quando si piega a inizio turno.
    pa = None
    cc = _segno_cc(messaggi)
    riusabile = cc is not None and not any(ris[F:cc[0] + 1])
    presenti = nucleo.punti(body)
    dove = [len(nucleo.punti({p: body.get(p)})) for p in ("cache_control", "system", "tools", "messages")]
    esistenti, modello, segnati = len(presenti), (presenti[-1] if presenti else None), 0
    # Secondo livello: dei turni chiusi prima di F2 restano messaggio dell'utente, promemoria e risposta finale.
    # Tra un avanzamento e l'altro la forma è fissa (da, F2 e i turni protetti stanno nello stato): il prefisso
    # resta identico e si rilegge dalla cache. Avanza a freddo, quando tutto si riscrive comunque. Con
    # `livello2_turno` avanza anche a inizio turno: allora il nostro punto di cache sta sull'ultimo messaggio dei
    # turni chiusi (A). All'avanzamento dopo il punto si sposta alla fine dei turni chiusi nuovi: la voce scritta
    # in A si ritrova solo se l'API la cerca anche qualche blocco prima del punto, e un turno chiuso ne ha pochi.
    puo = bool(not asciutto and cfg["punti"] and F > 0 and modello and not conv.get("senza_punti")
               and PUNTI_MAX - esistenti > 0)
    L2 = list(conv.get("L2") or [0, 0, []])
    attivo2 = cfg["livello2"] and not conv.get("senza_l2")
    A, blocchi2 = None, None
    # Il secondo livello riparte quando tutto si riscrive comunque: a freddo, e alla prima piega della
    # conversazione. Senza la prima piega, chi lavora di fila senza pause di un'ora non lo vedrebbe mai.
    rifa = motivo == "freddo" or bool(primo and motivo)
    if attivo2 and rifa:
        inizi = [i for i in nucleo.inizi_turno(messaggi) if i <= F]
        F2n = inizi[-1 - cfg["tieni2"]] if len(inizi) > cfg["tieni2"] else 0
        # da torna a zero solo se la cache è scaduta davvero; con `freddo` più corto di un'ora si avanza soltanto
        L2 = [0 if pausa >= TTL_CACHE or primo else L2[0], max(L2[1], F2n),
              sorted(nucleo.riletti(messaggi, cartella, cfg["recenti2"]))]
    elif (attivo2 and cfg["livello2_turno"] and puo and motivo and inizio is not None and conv.get("A") is not None
          and conv["A"] < len(messaggi) and adesso - (conv.get("tA") or 0) < TTL_CACHE - 600):
        inizi = [i for i in nucleo.inizi_turno(messaggi) if i <= F]
        F2n = inizi[-1 - cfg["tieni_turno"]] if len(inizi) > cfg["tieni_turno"] else 0
        if F2n > L2[1]:
            protetti = sorted(set(L2[2]) | {i for i in nucleo.riletti(messaggi, cartella, cfg["recenti2"]) if i >= L2[1]})
            prova, d = nucleo.livello2(messaggi, L2[0], F2n, cartella, set(protetti), False)
            a = _ultimo_segnabile(messaggi, F2n, d["indici"])
            blocchi2 = _blocchi_tra(prova, messaggi[conv["A"]], messaggi[a]) if a is not None else None
            if blocchi2 is not None and blocchi2 <= cfg["blocchi_turno"]:
                L2, A = [L2[0], F2n, protetti], a
    due, nuovi = None, None
    if attivo2 and min(L2[1], F) > L2[0]:
        nuovi, due = nucleo.livello2(messaggi, L2[0], min(L2[1], F), cartella, set(L2[2]), not asciutto)
    # Fold lungo: sopra `soglia_lungo` i turni chiusi vecchi, interi, vanno in un file e ne resta una riga.
    # Si sceglie dal più vecchio, saltando il primo turno, gli ultimi `tieni_lungo` e quelli che toccano gli stessi
    # file dei turni recenti (segnale di argomento ancora vivo), finché la stima scende a `obiettivo_lungo`.
    # Un turno archiviato resta archiviato. Si decide quando si riscrive comunque (c'è un motivo) oppure a inizio turno:
    # lì il fold lungo può essere il motivo stesso, se libera almeno `guadagno_turno`.
    via2 = set(due["indici"]) if due else set()
    inizi_t = nucleo.inizi_turno(messaggi)
    fine_t = {s: (inizi_t[j + 1] if j + 1 < len(inizi_t) else len(messaggi)) for j, s in enumerate(inizi_t)}
    peso = lambda s: sum(car[i] - (ris[i] if i < F else 0) for i in range(s, fine_t[s]) if i not in via2)
    lim = max(F, inizio) if inizio is not None else F  # a inizio turno sono chiusi tutti i turni prima del messaggio
    L3 = [s for s in (conv.get("L3") or []) if s in fine_t and fine_t[s] <= lim]
    nuovi3, vivi3, tre, tolti3 = [], 0, None, 0
    attivo3 = attivo2 and cfg["lungo"]
    if attivo3 and (motivo or inizio is not None):
        chiusi = [s for s in inizi_t if fine_t[s] <= lim]
        recenti = chiusi[-cfg["tieni_lungo"]:] if cfg["tieni_lungo"] > 0 else []
        da_recenti = recenti[0] if recenti else lim
        stima3 = k * (dopo - sum(car[i] - ris[i] for i in via2) - sum(peso(s) for s in L3))
        if stima3 >= cfg["soglia_lungo"]:
            vivi = nucleo.file_toccati(messaggi, da_recenti, len(messaggi))
            for s in chiusi[1:]:
                if s >= da_recenti or stima3 <= cfg["obiettivo_lungo"]:
                    break
                if s in L3:
                    continue
                if vivi & nucleo.file_toccati(messaggi, s, fine_t[s]):
                    vivi3 += 1
                    continue
                nuovi3.append(s)
                stima3 -= k * peso(s)
        if nuovi3 and not motivo:
            if k * sum(peso(s) for s in nuovi3) >= cfg["guadagno_turno"]:
                motivo = "lungo"
            else:
                nuovi3 = []
        if nuovi3:
            conv["lungo_vuoto"] = None
        elif inizio is not None and k * dopo >= cfg["soglia_lungo"]:
            conv["lungo_vuoto"] = int(k * dopo)  # nulla da archiviare: il 404 per il fold lungo aspetta altra crescita
        L3 = sorted(set(L3) | set(nuovi3))
    if attivo3 and L3:
        dentro = lambda i: i is not None and any(s <= i < fine_t[s] for s in L3)
        if isinstance(conv["P"], list) and dentro(conv["P"][0]):
            conv["P"] = None  # il punto stava in un turno archiviato: non si ritroverebbe più
        if dentro(conv.get("A")):
            conv["A"] = None
        base = nuovi if nuovi is not None else messaggi
        nuovi, tre = nucleo.livello3(base, [messaggi[s] for s in L3], cartella, not asciutto)
        if tre["turni"]:
            tolti3 = sum(peso(s) for s in L3) - tre["note"]
    if not asciutto and cfg["punti"] and F > 0 and modello and not conv.get("senza_punti"):
        liberi = PUNTI_MAX - esistenti
        P = [conv["P"], None] if isinstance(conv["P"], int) else conv["P"]  # [messaggio, blocco]
        if P is not None and (P[0] >= len(messaggi) or tuple(P) == cc):
            P = None
        pos = lambda i: sum(car[:i + 1]) - sum(ris[:i + 1])  # caratteri piegati fino al messaggio i compreso
        f = [F - 1, None]
        pa = None
        if A is None and riusabile and rifa and attivo2 and cfg["livello2_turno"]:
            A = _ultimo_segnabile(messaggi, min(L2[1], F), due["indici"] if due else ())  # si prepara la voce in A
        if A is not None:
            pa = [A, None]
            ordine = [pa]
        elif riusabile:
            ordine = [P] if P else []
        elif P is None:
            ordine = [f]
        elif not motivo:
            ordine = [P]
        else:
            ordine = [P, f] if pos(F - 1) < 2 * pos(P[0]) else [f, P]
        for punto in ordine:
            fatto = _segna(messaggi, punto, modello) if liberi > 0 else None
            if fatto:
                liberi, segnati = liberi - fatto[1], segnati + fatto[1]
                if punto is f:
                    conv["P"] = [fatto[0], None]
                if punto is pa:
                    conv["A"], conv["tA"] = fatto[0], adesso
        if riusabile:
            conv["P"] = list(cc)
    riserva, inviati1, tolti2 = None, inviati, 0
    if due and due["turni"]:
        tolti2 = sum(car[i] - ris[i] for i in due["indici"]) - due["note"]
        dopo -= tolti2
    if tolti3:
        dopo -= tolti3
    if (due and due["turni"]) or tolti3:
        if not asciutto:
            riserva = _bytes(body)  # la stessa richiesta col solo primo livello, se l'API rifiutasse il secondo
            body["messages"] = nuovi
            inviati = dopo
    conv["L2"] = L2
    if attivo3:
        conv["L3"] = L3
    conv["F"], conv["impronta"], conv["forza"], conv["t"] = F, impronta, False, adesso
    _salva(sessione)
    _segui(rec, sessione, conv, inviati)
    _seguite[id(rec)].update(segnati=segnati, riserva=riserva, inviati1=inviati1)
    rec["fold"] = {"conv": chiave[:8], "F": F, "motivo": motivo, "tolti": tolti, "blocchi": piegato["blocchi"],
                   "thinking": piegato["thinking"], "stima": int(k * dopo), "ms": round((ora() - t0) * 1000, 1)}
    rec["fold"]["punti"], rec["fold"]["segnati"] = esistenti, segnati
    rec["fold"]["ttl"] = [str(c.get("ttl") or "5m")[:4] for c in presenti][:8]
    for voce in ("input", "doppi", "ripristinati", "immagini"):
        if piegato.get(voce):
            rec["fold"][voce] = piegato[voce]
    rec["fold"]["dove"] = dove  # punti già presenti: livello alto, sistema, tool, messaggi
    if due:
        rec["fold"].update(turni2=due["turni"], tolti2=int(tolti2), L2=L2[:2])
    if tre or vivi3:
        rec["fold"].update(turni3=tre["turni"] if tre else 0, tolti3=int(tolti3), L3=len(L3), nuovi3=len(nuovi3), vivi3=vivi3)
    if conv.get("A") is not None:
        rec["fold"]["A"] = conv["A"]
    if blocchi2 is not None:
        rec["fold"]["blocchi2"] = blocchi2
    if pa is not None and not rifa:
        rec["fold"]["turno2"] = True
    if primo and motivo and motivo != "freddo" and attivo2:
        rec["fold"]["prima2"] = True  # secondo livello partito alla prima piega
    rec["fold"]["P"] = conv["P"][0] if isinstance(conv["P"], list) else conv["P"]
    if inizio is not None:
        rec["fold"]["turno"] = True
    if azzerata:
        rec["fold"]["azzerata"] = True
    if asciutto:
        rec["fold"]["asciutto"] = True
    return _bytes(body) if (tolti or segnati or riserva) and not asciutto else None


def _continue(rec, sessione, cfg, body):
    # con _lock tenuto
    prec = (body.get("thread") or {}).get("previous_message_id")
    noto = _ids.get(prec) if isinstance(prec, str) else None
    if noto is None and isinstance(prec, str) and sessione not in _sessioni:
        _convs(sessione)  # stato letto dal disco: registra l'ultimo id di ogni conversazione
        noto = _ids.get(prec)
    if noto is None or noto[0] != sessione:
        return None
    conv = noto[1]
    messaggi = body.get("messages") or []
    conv["car"] = conv["car"] + [p[1] for p in ombra.misura(body)["profilo"]]
    conv["ris"] = conv["ris"] + nucleo.risparmi(messaggi, os.path.join(_cartella(sessione), "originali"),
                                                 cfg["soglia"], cfg["thinking"], _piu(cfg))
    adesso = ora()
    F, k = conv["F"], conv["k"]
    # se il delta apre un turno si piegherebbe tutto ciò che lo precede; altrimenti ciò che sta prima della coda
    inizio = _inizio_turno(messaggi) if cfg["turno"] else None
    C = len(conv["car"]) - len(messaggi) if inizio is not None else nucleo.coda(conv["car"], k, cfg["coda"])
    risparmio = k * sum(conv["ris"][F:C])
    asciutto = not _reale(sessione, cfg)  # in asciutto l'API ha la versione intera: il contesto piegato si stima
    ctx = (conv["ctx"] or 0) - (k * sum(conv["ris"][:F]) if asciutto else 0)
    soglie = (cfg["minimo"], cfg["guadagno_turno"]) if inizio is not None else (cfg["alta"], cfg["guadagno"])
    if conv.get("cieca"):
        # dopo un riavvio la cronologia prima del delta non è misurata e il risparmio sembrerebbe nullo: sopra
        # soglia si provoca comunque il 404, il create che segue rimisura tutto (2 dic: compattata a 364k così)
        risparmio = max(risparmio, soglie[1])
    # a inizio turno anche il fold lungo è un motivo: sopra soglia_lungo, se dall'ultima volta che non ha trovato
    # turni da archiviare il contesto è cresciuto di almeno guadagno_turno
    lungo = (inizio is not None and cfg["livello2"] and cfg["lungo"] and not conv.get("senza_l2")
             and ctx + k * sum(conv["car"][-len(messaggi):]) >= max(cfg["soglia_lungo"], (conv.get("lungo_vuoto") or 0) + cfg["guadagno_turno"]))
    provoca = (cfg["provoca"] and not conv.get("rotta") and ctx >= soglie[0] and (risparmio >= soglie[1] or lungo)
               and (conv["t_provoca"] is None or adesso - conv["t_provoca"] >= cfg["pausa_provoca"] or ctx >= cfg["urgente"]))
    if provoca:
        conv["t_provoca"] = adesso
        rec["fold"] = {"conv": conv["chiave"][:8], "provoca": True, "stima": int(ctx), "guadagno": int(risparmio)}
        if conv.get("cieca"):
            rec["fold"]["cieca"] = True
        if lungo:
            rec["fold"]["lungo"] = True
        if inizio is not None:
            rec["fold"]["turno"] = True
        if asciutto:
            rec["fold"]["asciutto"] = True
        else:
            conv["forza"] = True
            body["thread"]["previous_message_id"] = _id_guasto(prec)
    # la pausa è già stata usata sopra: t si aggiorna solo ora
    conv["t"] = adesso
    _salva(sessione)
    _segui(rec, sessione, conv, None)
    return _bytes(body) if provoca and not asciutto else None


def _intera(rec, sessione, cfg, body):
    # con _lock tenuto. Richiesta senza thread con la cronologia intera: di solito la compattazione. Claude Code
    # la manda con tutti gli originali: se la conversazione è piegata, senza fold supererebbe la finestra del
    # modello. Si applica la forma già decisa: stessa frontiera, nessun avanzamento, nessuno stato nuovo.
    messaggi = body.get("messages") or []
    convs = _convs(sessione)
    conv, come = convs.get(nucleo.chiave(body)), "chiave"
    if conv is None or not conv["F"]:
        conv, come = None, None
        for c in convs.values():  # il primo messaggio può essere diverso: si cerca la frontiera per impronta
            if 0 < c["F"] <= len(messaggi) and nucleo.impronta(messaggi[c["F"] - 1]) == c["impronta"]:
                conv, come = c, "impronta"
                break
    rec["fold"] = {"intera": True, "conv": conv["chiave"][:8] if conv else None, "come": come}
    if conv is None or conv.get("rotta"):
        return None
    F = conv["F"]
    if F > len(messaggi) or nucleo.impronta(messaggi[F - 1]) != conv["impronta"]:
        rec["fold"]["diversa"] = True
        return None
    cartella = os.path.join(_cartella(sessione), "originali")
    rec["fold"]["F"] = F
    if not _reale(sessione, cfg):
        ris = nucleo.risparmi(messaggi, cartella, cfg["soglia"], cfg["thinking"], _piu(cfg))
        rec["fold"].update(tolti=sum(ris[:F]), asciutto=True)
        return None
    piegato = nucleo.piega(messaggi, F, cartella, cfg["soglia"], cfg["thinking"], _piu(cfg))
    rec["fold"]["tolti"] = piegato["tolti"]
    L2 = conv.get("L2") or [0, 0, []]
    if cfg["livello2"] and not conv.get("senza_l2") and min(L2[1], F) > L2[0]:
        body["messages"], due = nucleo.livello2(messaggi, L2[0], min(L2[1], F), cartella, set(L2[2]))
        rec["fold"]["turni2"] = due["turni"]
    L3 = [s for s in (conv.get("L3") or []) if s < len(messaggi)]
    if cfg["livello2"] and cfg["lungo"] and not conv.get("senza_l2") and L3:
        body["messages"], tre = nucleo.livello3(body["messages"], [messaggi[s] for s in L3], cartella)
        rec["fold"]["turni3"] = tre["turni"]
    return _bytes(body) if piegato["tolti"] else None


def _per_modello(cfg, modello):
    # le soglie in token valgono per FINESTRA_BASE: con una finestra più piccola (Sonnet, Haiku) si riducono in proporzione
    w = next((w for nome, w in (cfg.get("finestre") or {}).items() if isinstance(modello, str) and nome in modello), FINESTRA_BASE)
    if w == FINESTRA_BASE:
        return cfg
    return dict(cfg, **{c: int(cfg[c] * w / FINESTRA_BASE) for c in SCALATE})


def richiesta(rec, plain):
    """Chiamata da passante.py prima dell'inoltro: ritorna i byte da inviare, o None se la richiesta parte com'è."""
    ombra.richiesta(rec, plain)
    if rec["path"] != "/v1/messages":
        return None
    if b'"thread":{"type":"c' not in plain and (len(plain) < ombra.BIG_BODY or b'"thread":{' in plain):
        return None
    with _lock:
        cfg = _impostazioni()
        sessione = rec.get("session")
        if not _attiva(sessione, cfg):
            return None
        body = json.loads(plain)
        cfg = _per_modello(cfg, body.get("model"))
        tipo = (body.get("thread") or {}).get("type")
        if tipo == "create":
            return _create(rec, sessione, cfg, body)
        if tipo == "continue":
            return _continue(rec, sessione, cfg, body)
        if "thread" not in body:
            return _intera(rec, sessione, cfg, body)
    return None


def riserva(rec):
    """Chiamata da passante.py dopo un 400 sulla richiesta modificata: la stessa richiesta col solo primo livello,
    se il secondo aveva tolto qualcosa. Altrimenti None, e riparte l'originale."""
    with _lock:
        seguita = _seguite.get(id(rec))
        return seguita.pop("riserva", None) if seguita else None


def rifiutata(rec, livello=1):
    """Chiamata da passante.py quando l'API ha rifiutato (400) la richiesta modificata e poi accettato l'originale:
    in quella conversazione il fold si ferma, finché non si toglie "rotta" da stato.json. Con livello 2 è passata
    la riserva: si spegne solo il secondo livello ("senza_l2")."""
    with _lock:
        if isinstance(rec.get("fold"), dict):
            rec["fold"]["rifiutata"] = True if livello == 1 else livello
        if livello == 2:
            seguita = _seguite.get(id(rec))
            if seguita:
                seguita["conv"]["senza_l2"], seguita["conv"]["L2"] = True, [0, 0, []]
                seguita["conv"]["L3"] = []
                seguita["inviati"] = seguita.get("inviati1", seguita["inviati"])
                _salva(seguita["sessione"])
            return
        seguita = _seguite.pop(id(rec), None)
        if seguita:
            seguita["conv"]["rotta"] = True
            _salva(seguita["sessione"])


def risposta(rec, chunk):
    """Chiamata da passante.py per ogni pezzo dello stream: per le richieste seguite cerca identificativo e usage."""
    if id(rec) not in _seguite:  # quasi tutti i pezzi: nessun lock da aspettare
        return
    with _lock:
        seguita = _seguite.get(id(rec))
        if seguita:
            seguita.pop("riserva", None)  # la risposta è cominciata: la riserva non serve più
        if seguita is None or seguita["rec"] is not rec:
            return
        buf = seguita["buf"] + chunk
        if seguita.get("segnati") and b'"invalid_request_error"' in buf[:400]:
            seguita["conv"]["senza_punti"] = True
            seguita["rec"]["fold"]["rifiutata"] = True
            del _seguite[id(rec)]
            return
        id_m = RE_ID.search(buf)
        usi = [RE_USO[n].search(buf) for n in USO]
        if id_m is None or any(u is None for u in usi):
            if len(buf) > MAX_BUFFER:
                del _seguite[id(rec)]
            else:
                seguita["buf"] = buf
            return
        del _seguite[id(rec)]
        conv = seguita["conv"]
        conv["ctx"] = ctx = sum(int(u.group(1)) for u in usi)
        _ricorda(id_m.group(1).decode("ascii"), seguita["sessione"], conv)
        _salva(seguita["sessione"])  # ultimo id e contesto sopravvivono a un riavvio del proxy
        inviati = seguita["inviati"]
        if inviati and K_MIN <= ctx / inviati <= K_MAX:
            conv["k"] = ctx / inviati
            _salva(seguita["sessione"])
