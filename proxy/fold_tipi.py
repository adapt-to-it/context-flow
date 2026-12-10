"""Costanti condivise del fold in servizio (proxy/fold.py e proxy/fold_nucleo.py)."""
import re

INIZIO = 200  # caratteri dell'originale che restano in testa al sostituto
NOTA = ("\n[context-flow: risultato piegato, {n} caratteri in tutto. "
        "L'originale intero è nel file {path}: rileggilo con Read se ti serve.]")
NOTA_INPUT = "\n[context-flow: input piegato, {n} caratteri in tutto. L'originale intero è nel file {path}.]"
NOTA_IMMAGINE = "[context-flow: immagine piegata. L'originale è nel file {path}: aprilo con Read se ti serve.]"
ESTENSIONI_IMMAGINE = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
NOTA_TURNO = ("[context-flow: i passi intermedi di questo turno ({n} messaggi: chiamate ai tool e risultati) sono stati "
              "tolti dalla cronologia; resta la risposta finale. Il dettaglio è nel file {path}: rileggilo con Read "
              "se ti serve.]")
SOGLIA_TURNO = 1500  # caratteri (canonici) degli intermedi sotto i quali un turno non si chiude
TTL_CACHE = 3600     # secondi di vita della cache: oltre, tutto si riscrive comunque
SEGNO = "…"  # ciò che resta di un messaggio di sistema fatto solo di promemoria già visti
# promemoria che Claude Code ripete identici: ne basta una copia (restano la prima e quelle in testa ai turni).
# Mai gli annunci che cambiano uno stato.
RIPETIBILE = re.compile(r"output style is active|hasn't heard from you")
RIPRISTINATO = re.compile(r"Result of calling the \w+ tool")  # file rimessi nel contesto dopo una compattazione
ID_VALIDO = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")  # tool_use_id e sessioni usati come nomi di file

# fold.json nella cartella di base sovrascrive queste voci; le soglie sono in token
PREDEFINITI = {
    "sessioni": [],        # identificativi di sessione in cui il fold è vero; "*" = tutte
    "asciutto": False,     # vero: nelle altre sessioni calcola e registra tutto, ma la richiesta parte com'è
    "coda": 30000,         # token recenti che il fold non tocca
    "alta": 250000,        # a caldo si avanza quando il contesto stimato arriva qui
    "guadagno": 20000,     # a caldo (anche provocato) si avanza solo se libera almeno questi token
    "freddo": 3600,        # secondi di pausa oltre i quali avanzare non costa cache
    "turno": True,         # alla prima richiesta di un turno piega tutto fino al messaggio dell'utente (coda zero)
    "guadagno_turno": 20000,  # ... solo se libera almeno questi token
    "minimo": 150000,      # ... e solo se il contesto stimato arriva qui
    "provoca": True,       # guasta il previous_message_id di un continue sopra `alta`: l'API risponde 404
    "pausa_provoca": 600,  # secondi minimi tra due 404 provocati nella stessa conversazione
    "thinking": True,      # toglie i thinking prima della frontiera
    "punti": True,         # segna la frontiera con un punto di cache, se la richiesta ne ha di liberi
    "input": 2000,         # caratteri oltre i quali l'input di un tool si piega; 0 = mai
    "doppi": True,         # toglie i promemoria identici a uno già visto (fuori dalla testata dei turni)
    "ripristinati": True,  # piega i file rimessi nel contesto dopo una compattazione
    "immagini": True,      # piega le immagini dei risultati dei tool (gli screenshot): il file resta su disco
    "livello2": True,      # a freddo chiude i turni vecchi: restano messaggio dell'utente e risposta finale
    "tieni2": 2,           # ... tranne gli ultimi turni chiusi, che restano al primo livello
    "recenti2": 3,         # ... e quelli di cui si è riletto un originale in uno degli ultimi turni
    "livello2_turno": False,  # chiude i turni anche a ogni inizio turno, uno alla volta (serve un punto di cache)
    "tieni_turno": 1,      # ... tranne gli ultimi turni chiusi: 1 = resta al primo livello il turno appena finito
    "blocchi_turno": 18,   # ... e solo se dal punto di cache vecchio al nuovo ci sono al più questi blocchi
    "lungo": True,         # fold lungo: sopra soglia_lungo i turni chiusi vecchi, interi, vanno in un file (una riga ciascuno)
    "soglia_lungo": 210000,   # ... quando la stima del contesto arriva qui
    "obiettivo_lungo": 150000,  # ... finché la stima non scende qui
    "tieni_lungo": 3,      # ... tranne gli ultimi turni chiusi e quelli che toccano i loro stessi file
    "soglia": 800,         # caratteri oltre i quali un risultato dei tool si piega
    "urgente": 300000,     # sopra questo contesto la pausa tra due 404 provocati non vale: la compattazione è vicina
    # finestra di contesto per famiglia di modello: le soglie in token (SCALATE) sono pensate per FINESTRA_BASE e
    # si riducono in proporzione. Claude Code compatta circa 33k sotto la finestra: 367k Opus e Fable, 217k Sonnet,
    # 167k Haiku (misurati sul log, 2 dic 2026). I sotto-agenti Sonnet salgono da 74k a 217k in due minuti.
    "finestre": {"opus": 400000, "fable": 400000, "sonnet": 250000, "haiku": 200000},
}
FINESTRA_BASE = 400000
SCALATE = ("alta", "minimo", "soglia_lungo", "obiettivo_lungo", "urgente")
PUNTI_MAX = 4  # punti di cache (cache_control) che l'API accetta in una richiesta
K_INIZIALE, K_MIN, K_MAX = 0.4, 0.2, 0.8  # token per carattere: stima di partenza e limiti della taratura

# fold lungo (terzo livello): i turni vecchi interi vanno in un file, al loro posto una riga per turno
NOTA_LUNGO = ("[context-flow: turni precedenti archiviati, uno per riga. Ogni file contiene il turno intero, "
              "con i suoi fold: rileggilo con Read se ti serve.]")
STRUMENTI = ("tool_addition", "tool_removal")  # blocchi dei messaggi system che cambiano gli strumenti
LINEA_LUNGO = "\n- {testo} → {path}"
TESTO_LUNGO = 100  # caratteri della richiesta dell'utente che restano nella riga
