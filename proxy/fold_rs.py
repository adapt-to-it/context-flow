"""Fold in servizio col fold Rust: stessa interfaccia di fold.py, le chiamate vanno al driver fold-driver.

Il driver legge una richiesta JSON per riga su stdin e risponde con una riga JSON su stdout. Una richiesta alla volta:
_lock tiene in fila le chiamate sulla stessa coppia di pipe.
"""
import atexit
import base64
import itertools
import json
import os
import subprocess
import sys
import threading
import time

QUI = os.path.dirname(os.path.abspath(__file__))
if QUI not in sys.path:
    sys.path.insert(0, QUI)
import fold_nucleo as nucleo  # noqa: E402
import ombra  # noqa: E402  le prove cambiano ombra.BIG_BODY: lo si passa al driver

REPO = os.path.dirname(QUI)
DRIVER = os.environ.get("CF_FOLD_DRIVER") or os.path.join(
    REPO, "proxy-rs", "target", "debug", "fold-driver" + (".exe" if os.name == "nt" else ""))
ora = time.time  # le prove lo sostituiscono: si legge a ogni chiamata

_lock = threading.Lock()  # una richiesta alla volta sul driver
_contatore = itertools.count(1)
_ids = {}  # id(rec) -> (identificativo, rec): rec è tenuto vivo, così id(rec) non si riusa
_driver = subprocess.Popen([DRIVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


@atexit.register
def _chiudi():
    # chiude il driver prima dello smontaggio dell'interprete: su Windows Popen.__del__ a fine processo
    # può trovare l'handle già chiuso e stampare un OSError
    _driver.stdin.close()
    _driver.wait(timeout=10)


def _id(rec):
    # con _lock tenuto: ogni rec ha un identificativo intero, il primo volta che si vede
    voce = _ids.get(id(rec))
    if voce is None:
        voce = _ids[id(rec)] = (next(_contatore), rec)
    return voce[0]


def _chiama(msg, rec=None):
    # con _lock tenuto: manda msg al driver e ne legge la risposta; rec si aggiorna in place, poi un errore alza
    msg["ora"] = ora()
    msg["big_body"] = ombra.BIG_BODY
    _driver.stdin.write(json.dumps(msg).encode("utf-8") + b"\n")
    _driver.stdin.flush()
    riga = _driver.stdout.readline()
    if not riga:
        raise RuntimeError("fold-driver terminato")
    r = json.loads(riga)
    if rec is not None and "rec" in r:
        rec.clear()
        rec.update(r["rec"])
    if "errore" in r:
        raise RuntimeError(r["errore"])
    return r


def _byte(testo):
    return None if testo is None else base64.b64decode(testo)


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _impostazioni():
    with _lock:
        return _chiama({"op": "impostazioni"})["cfg"]


def _per_modello(c, modello):
    with _lock:
        cfg = _chiama({"op": "per_modello", "modello": modello})["cfg"]
    return c if cfg is None else cfg


def richiesta(rec, plain):
    """Ritorna i byte da inviare, o None se la richiesta parte com'è."""
    with _lock:
        r = _chiama({"op": "richiesta", "id": _id(rec), "rec": rec, "plain": _b64(plain)}, rec)
    return _byte(r["out"])


def risposta(rec, chunk):
    with _lock:
        _chiama({"op": "risposta", "id": _id(rec), "rec": rec, "pezzo": _b64(chunk)}, rec)


def riserva(rec):
    with _lock:
        r = _chiama({"op": "riserva", "id": _id(rec)})
    return _byte(r["out"])


def rifiutata(rec, livello=1):
    with _lock:
        _chiama({"op": "rifiutata", "id": _id(rec), "rec": rec, "livello": livello}, rec)
