# Architettura

## Il percorso di una richiesta

```
Claude Code ──CONNECT──▶ proxy 127.0.0.1:47821 ──TLS──▶ api.anthropic.com
                │
                ├─ altro host, o client che non è Claude Code: tunnel cieco, byte per byte
                └─ Claude Code verso api.anthropic.com: TLS locale, il proxy legge la richiesta
                       ├─ /v1/messages: misura d'ombra + fold, poi inoltro
                       └─ tutto il resto: inoltro com'è
```

- **Proxy `HTTPS_PROXY`.** Claude Code manda `CONNECT api.anthropic.com:443`. Il proxy riconosce Claude Code
  dalla forma del `CONNECT`: c'è `Proxy-Connection` e manca `User-Agent`. Solo a lui presenta il certificato
  locale. curl, git, Python e ogni altro programma ricevono un tunnel intatto. Se una versione nuova di Claude
  Code cambia la forma del `CONNECT`, il proxy smette di vedere le richieste: nel log restano solo righe
  `CONNECT`, ma le sessioni continuano a funzionare.
- **CA locale.** `proxy/crea-certificati.sh` crea una CA che può firmare solo per `api.anthropic.com` e ne
  distrugge subito la chiave. Resta solo la chiave del certificato del proxy.
- **Connessioni all'API.** Sono riusate per 90 s quando restano ferme e hanno 15 s di limite per aprirsi. Se il
  DNS cade (succede con Tailscale), il proxy ripiega sull'ultimo indirizzo che ha funzionato.
- **Corpo.** Se è compresso, il proxy lo decomprime una volta. Lo legge una volta sola per misura e fold e
  inoltra il corpo nuovo. Le intestazioni passano com'erano, tranne quelle di trasporto. La risposta torna in
  streaming, pezzo per pezzo. Il proxy la legge solo per tarare la stima dei token e registrare `usage`.
- **Ritento.** Se l'API risponde 400 a una richiesta modificata, il proxy riprova prima con la *riserva*, cioè
  la stessa richiesta col solo primo livello. Se l'API la rifiuta ancora, rimanda l'originale. Se passa la
  riserva, la conversazione perde il secondo livello (`senza_l2`). Se passa solo l'originale, la conversazione
  è `rotta` e da lì in poi passa intatta.
- **Salute.** `GET http://127.0.0.1:47821/context-flow/salute` risponde 200.

## Il fold

### Dove interviene

Solo sui `create`, le richieste con `thread.type = "create"` che portano la cronologia intera. Un `continue`
porta 2–3 messaggi e si appoggia allo stato che l'API tiene per il `previous_message_id`. Dopo un `create`
piegato i `continue` proseguono dalla versione piegata, perché è quella che l'API ha ricevuto.

### Conversazione e stato

Una **conversazione** è la coppia modello + primo messaggio, dentro una sessione di Claude Code (intestazione
`x-claude-code-session-id`). Il suo stato sta in `~/.claude/context-flow/fold/<sessione>/stato.json`. Le
voci principali sono la frontiera `F` (un indice di messaggio), l'impronta del messaggio prima della frontiera,
la stima dei token per carattere `k` e l'ora dell'ultima richiesta. Se l'impronta non torna, la frontiera
riparte da zero: succede dopo una compattazione o quando la cronologia viene riscritta. Il formato è in
[file-su-disco.md](file-su-disco.md).

### La regola che protegge la cache

Il fold è una **funzione pura dell'originale e della frontiera**: a ogni `create` il proxy riapplica gli
stessi sostituti agli stessi blocchi, byte per byte. Il prefisso inviato è quindi identico a quello già in
cache. La frontiera avanza solo in avanti e solo in questi momenti:

| Momento | Quando | Perché costa poco |
|---|---|---|
| A freddo | `create` dopo più di `freddo` secondi (3600) di pausa | la cache è già scaduta |
| A inizio turno | primo `create` di un turno, se libera almeno `guadagno_turno` token e il contesto è oltre `minimo` | la frontiera va fino al messaggio dell'utente |
| A caldo | contesto stimato oltre `alta` (250k) | una riscrittura della coda, poi l'isteresi |

Dopo la frontiera resta intatta una coda di `coda` token recenti. Le soglie in token si riducono in proporzione
alla finestra del modello: le cifre sono pensate per 400k (Opus, Fable) e scendono per Sonnet e Haiku. Se c'è
un punto di cache libero, la frontiera ne riceve uno (`punti`).

### I tre livelli

1. **Primo livello**, sempre prima della frontiera. I risultati dei tool oltre `soglia` caratteri (800)
   diventano i primi 200 caratteri più una nota con il percorso dell'originale in `originali/`. Gli input dei
   tool oltre `input` caratteri ricevono lo stesso trattamento. I thinking si tolgono. I promemoria identici a
   uno già visto si tolgono (`doppi`). Si piegano anche i file rimessi nel contesto dopo una compattazione
   (`ripristinati`). Le immagini dei risultati dei tool (gli screenshot) diventano una nota con il percorso del
   file decodificato, che il modello può riaprire con Read (`immagini`).
2. **Secondo livello**, a freddo e, se `livello2_turno` è acceso, a inizio turno. I turni chiusi si riducono al
   messaggio dell'utente e alla risposta finale; il turno intero va in `originali/turno_*.json`. Restano al
   primo livello gli ultimi `tieni2` turni e quelli di cui si è riletto un originale da poco.
3. **Fold lungo**, oltre `soglia_lungo` (210k). I turni chiusi vecchi, interi, vanno in un file
   `originali/lungo_*.json` e nel contesto resta una riga ciascuno, finché la stima non scende a
   `obiettivo_lungo`.

Testo dell'utente e dell'assistente, prompt di sistema e definizioni dei tool non si toccano mai. Non c'è
nessun modello nel giro: il fold è meccanico e dura pochi millisecondi (5 ms di mediana).

### Rileggere un fold

La nota indica un file locale. Il modello lo rilegge con il tool `Read` che ha già, senza tool nuovi.

### Quando un `create` non arriva

Dentro un turno lungo arrivano solo `continue`. Sopra `alta` il proxy guasta il `previous_message_id` di un
`continue` e lascia che sia l'API a rispondere con il suo 404 vero. Claude Code rimanda allora la cronologia
intera come `create`, e il proxy la piega. Nella stessa conversazione passa al più un 404 ogni `pausa_provoca`
secondi, tranne oltre `urgente`, quando la compattazione è vicina. Dopo un riavvio del proxy la conversazione è
"cieca", perché le misure dei messaggi non stanno su disco: sopra soglia il 404 parte lo stesso.

## Sicurezza del servizio

- Qualunque errore nel fold, o un corpo che il proxy non riconosce, fa partire la richiesta com'è arrivata. Il
  log registra `fold_error`.
- `~/.claude/context-flow/fold-spento` ferma il fold all'istante, senza riavvii.
- `fold.json` elenca le sessioni in cui il fold è vero; con `asciutto` le altre sono solo misurate.
- Il codice del fold vede solo il corpo. Le intestazioni non si registrano mai.

## Due implementazioni

| | `proxy-rs/` (in servizio) | `proxy/` (prototipo) |
|---|---|---|
| Linguaggio | Rust: tokio, hyper, rustls, serde_json | Python 3.9 della libreria standard, un thread per connessione |
| Ruolo | servizio | riferimento del comportamento |
| Memoria (prova con corpi da 1–15 MB) | 1,3 MB a riposo, picco 50–66 MB | 16 MB a riposo, picco 106–109 MB |

Le misure della tabella sono su macOS. Su Windows 10 il Rust ha un working set di 4,3 MB a riposo e un picco di
61,4 MB nella stessa prova ([installazione.md](installazione.md#windows)).

Le due versioni producono gli stessi byte e leggono e scrivono gli stessi file. Possono subentrare l'una
all'altra senza perdere lo stato delle conversazioni: lo verifica `proxy-rs/prove/equivalenza.py`. Moduli Rust:

| File | Porta di | Ruolo |
|---|---|---|
| `src/passante.rs` | `passante.py` | server, CONNECT, TLS locale, inoltro, ritento, log |
| `src/upstream.rs` | `passante.py` | connessioni all'API, riuso, ripiego DNS |
| `src/fold/mod.rs` | `fold.py` | `create`, `continue`, frontiera, 404, riserva |
| `src/fold/stato.rs` | `fold.py`, `fold_tipi.py` | `fold.json` e `stato.json` |
| `src/nucleo.rs` | `fold_nucleo.py` | funzioni pure del fold |
| `src/ombra.rs` | `ombra.py` | misure di forma per il log |
| `src/pyjson.rs` | — | JSON scritto come `json.dumps` di Python, lunghezze in code point |
| `src/tipi.rs` | `fold_tipi.py` | costanti e testi delle note |

Storia, esperimenti e misure: [progetto-fold.md](../progetto-fold.md).
