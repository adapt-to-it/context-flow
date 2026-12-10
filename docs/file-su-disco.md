# File su disco e log

Le due implementazioni (Rust e Python) leggono e scrivono gli stessi file nello stesso formato. Questo è un
contratto: chi cambia un formato deve cambiarlo in entrambe, e la prova di equivalenza lo controlla.

## `fold/<sessione>/`

Una cartella per sessione di Claude Code, con permessi 700.

### `stato.json`

È un oggetto JSON con una voce per conversazione. La chiave è un hash di modello più primo messaggio. Il file si
scrive in modo atomico (`stato.json.tmp`, poi rinomina).

| Voce | Significato |
|---|---|
| `F` | frontiera: indice del primo messaggio non piegato |
| `impronta` | impronta del messaggio `F-1`; se non torna, la frontiera riparte da zero |
| `k` | token per carattere stimati, tarati sull'`usage` delle risposte (tra 0,2 e 0,8) |
| `t` | ora dell'ultima richiesta (secondi dall'epoca) |
| `P` | dove sta il punto di cache della frontiera: `[messaggio, blocco]` |
| `rotta` | l'API ha rifiutato una richiesta piegata: il fold è fermo per questa conversazione |
| `L2`, `senza_l2` | stato del secondo livello; `senza_l2` lo spegne dopo un rifiuto |
| `A`, `tA` | messaggio del punto di cache scritto all'ultimo inizio turno, e quando (per `livello2_turno`) |
| `L3` | turni archiviati dal fold lungo |
| `id` | id dell'ultimo messaggio: dopo un riavvio collega il `continue` alla conversazione |
| `ctx` | ultimo contesto misurato |
| `lungo_vuoto` | stima del contesto quando il fold lungo non aveva niente da archiviare: il prossimo 404 aspetta altra crescita |
| `recenti` | gli ultimi 4 id di risposta: se l'arresto del proxy tronca una risposta già iniziata, Claude Code ripete la richiesta col precedente e la conversazione si ricollega lo stesso |

### `originali/`

Qui stanno i testi originali. **Non si cancellano mai**, perché le note nel contesto li citano.

| File | Contenuto |
|---|---|
| `<tool_use_id>.txt` | risultato di un tool piegato al primo livello |
| `<tool_use_id>.input.json` | input di un tool piegato |
| `<tool_use_id>_<n>.<png\|jpg\|gif\|webp>` | un'immagine di un risultato dei tool, decodificata dal base64; n è la posizione del blocco nel risultato, da 0 |
| `turno_<hash>.json` | un turno chiuso dal secondo livello, intero |
| `lungo_<hash>.json` | un turno archiviato dal fold lungo, intero, con i suoi fold |

## Log: `log/passante-AAAAMMGG.jsonl`

Il proxy scrive una riga JSON per richiesta, in un file al giorno (data locale). Le righe contengono solo
forma, dimensioni, tempi ed etichette: mai testo, mai valori di intestazioni.

Riga di una richiesta inoltrata, con le chiavi in quest'ordine:

| Chiave | Significato |
|---|---|
| `t`, `method`, `path`, `session`, `bytes`, `tls` | ora, metodo, percorso, sessione, dimensione del corpo ricevuto |
| `ombra` | misure di forma della richiesta (caratteri per tipo di blocco, profilo per messaggio) |
| `fold` | cosa ha fatto il fold: conversazione, frontiera, motivo, caratteri tolti, stima, … |
| `t_fold` | secondi spesi nel fold |
| `reused` | la connessione all'API era già aperta |
| `status`, `ttfb`, `dur` | risposta dell'API, tempo al primo byte, durata |
| `usage`, `stop_reason`, `api_error` | dalla risposta dell'API |
| `model`, `n_messages`, `n_tools`, `thread`, `thinking`, `keys`, `context_management`, `betas` | forma della richiesta |

Chiavi che compaiono solo in certi casi: `error` (l'API non è raggiungibile), `fold_error`, `describe_error`,
`retried` (una connessione riusata era caduta e il proxy ne ha aperta un'altra), `fold_riserva` /
`fold_rifiuto` (ritento dopo un 400), `aborted` (il client ha chiuso), `relayed` (byte passati in una
connessione `Upgrade`).

Riga di un `CONNECT`: `host`, `ua`, `pc` (`Proxy-Connection`), `pid` e `client` (gli eseguibili del processo che
si è collegato e di suo padre), `bytes`, `dur`.

Per leggere il log:

```bash
python3 studio/fold_log.py           # cosa ha fatto il fold, per sessione
```
