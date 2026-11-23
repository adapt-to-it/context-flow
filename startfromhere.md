# context-flow: da dove partire

Scritto il 23 novembre 2026 dalla sessione che ha lavorato al plugin `context-fold`.
Questa repo parte vuota di proposito: la sessione precedente continuava a cercare soluzioni
dentro il motore dei plugin di Claude Code, e l'utente ha chiesto di uscirne.

Lingua: l'utente vuole sempre risposte in italiano, comprese le righe di stato tra una chiamata e l'altra.

## 1. Cosa vuole l'utente

Le richieste, in ordine di tempo, rielaborate. Le frasi tra virgolette sono sue.

1. **Piegare la conversazione invece di riassumerla e buttarla.** Le parti vecchie diventano un
   riassunto breve più un puntatore al testo originale, che resta leggibile su richiesta.
   I dati sono separati per sessione, così una sessione non legge quelli di un'altra.
2. **Spendere meno token senza perdere qualità.** "Deve migliorare la logica e ridurre i token
   utilizzati, dobbiamo pensare alla soluzione ottimale."
3. **Non legare il fold alla compattazione.** Già all'inizio: "è sensato legare le funzioni al
   compact, o sarebbe meglio un nuovo hook possibilmente asincrono, [così che] i fold avvengano già
   mentre si chatta?" e "pensa anche alla possibilità di cambiare il motore".
4. **Un motore di flusso.** "Il fold deve funzionare a prescindere dalla soglia di compact; se
   impostato bene non dovremmo mai raggiungere il compact, perché man mano le cose vanno in fold.
   Forse è proprio qui il baco: stiamo ragionando con il motore di compact invece che con un motore
   di flusso." La soglia di compattazione di Claude Code resta alta.
5. **Niente che disturbi la conversazione.** Due lamentele: "ora ogni conversazione mostra compact a
   ogni fine turno" (fold di fine turno) e "spegni il plugin nostro, sta disturbando la
   conversazione" (fold a soglia a fine turno). In entrambi i casi nell'app desktop comparivano la
   bolla `/compact` e la riga "Sessione compattata".
6. **Niente interventi manuali.** "Stiamo ancora comandando tramite hook di compact: questo blocca le
   sessioni che non sono in remote attivo e richiede da parte mia un intervento quando si compattano
   da sole. Dobbiamo ancora trovare e sfruttare un altro trigger."
7. **Guardare cosa fanno gli altri.** Ha fatto studiare `https://github.com/ranxianglei/billion-context`
   e ha chiesto di misurare la loro idea prima di crederci.
8. **Uscire dal motore attuale.** "Ti stai fissando sul motore attuale": da qui questa repo.

Preferenze fissate lungo la strada:

- Jev (il modello di TypeSafe usato all'inizio per decidere cosa tenere) resta spento di default.
- I fold non si cancellano mai.
- Misurare prima di affermare: i numeri vengono da `usage` delle risposte reali, non da stime.

## 2. Cosa è stato fatto dentro il motore, e perché non basta

Il plugin `context-fold` (repo `adapt-to-it/context-fold`, versione 0.10.5, cartella locale
`~/fast-jev-compaction`) fa questo:

- Alla compattazione di Claude Code, Haiku scrive uno stato e una riga per parte; i messaggi
  originali vanno in `~/.claude/context-fold/folds/<sessionId>/` e si rileggono con il tool `unfold`.
- A fine turno, sopra `foldAtTokens` (150.000), chiede una compattazione.

Dal 23 novembre 2026 il plugin è **disattivato** su richiesta dell'utente
(`claude plugin disable context-fold@context-fold`).

I limiti del motore dei plugin, tutti verificati:

- Solo l'evento `session.compact` può riscrivere messaggi già salvati.
- A metà turno un plugin non può avviare una compattazione; può farlo solo la soglia del motore.
- Nell'app desktop un plugin compatta solo con il comando `compact`, che si vede nella finestra.
- Un messaggio si può riscrivere una volta sola, alla nascita (`session.append`, `tool.call`).
- Il plugin non decide dove vanno i breakpoint di cache.

Conseguenza: ogni variante provata o disturba (comando visibile), o agisce troppo tardi (fine
turno, mentre il 57% della crescita avviene dentro turni che aggiungono più di 60.000 token), o
vale poco (puntatori alla nascita: costo pesato al 92–96%).

Il blocco del punto 6 **non è stato capito**: nei transcript non si vede in modo affidabile, e nel
codice una compattazione automatica non invia alcun prompt. La prima cosa da chiedere all'utente è
cosa vede esattamente quando una sessione si ferma.

## 3. Fatti misurati da riusare

Misurati sui transcript dell'utente (`~/.claude/projects/*/*.jsonl`), ultimi 7 giorni al
23 novembre 2026: 101 sessioni dell'app desktop, circa 24.000 richieste, Opus 5.5 e Fable 5.2,
Claude Code 2.1.330.

- **Volumi:** 5.153M token letti dalla cache, 114,7M scritti. Contesto mediano per richiesta 216k.
  Crescita per richiesta: mediana 1,2k, media 2,2k.
- **Soglia reale di compattazione:** 367k token (finestra 400k per modello meno 33k).
- **Breakpoint di cache:** Claude Code ne mette uno solo nei messaggi, sull'ultimo, più due sul
  prompt di sistema (6.508 richieste su 6.508). Si legge dalle righe `api-request` dei transcript,
  campo `cacheControl`; il campo `keep` dice quanti messaggi iniziali sono uguali alla richiesta prima.
- **Finestra di 20 posizioni:** le aggiunte fino a 20 posizioni leggono il 98,6% dalla cache; le 10
  aggiunte oltre le 20 posizioni leggono il 14,9%.
- **Prezzi:** tutte le scritture sono a TTL di 1 ora. Una scrittura a 1 ora costa 2 volte l'input,
  una lettura 0,05 volte su Opus 5.5 e 0,025 su Fable 5.2: un token scritto pesa 40 o 80 token letti.
  Nella settimana le scritture pesano quanto le letture. Fonte dei prezzi: la skill `claude-api` di
  Claude Code, dati del 3 novembre 2026.
- **Di cosa è fatta la conversazione:** 58% risultati dei tool, 33% input dei tool, 6% testo
  dell'assistente. Bash è il 37% di tutti i caratteri.
- **Riassunti di Haiku:** 1.688 token di mediana per fold (13 casi), in 4–14 secondi.
- **Cache fredda:** 223 richieste dopo più di un'ora di pausa hanno riscritto 40,9M token, il 36% del
  totale scritto.

Simulazioni sulla stessa settimana (modello grossolano; 100% = nessun fold, motore a 367k; il peso
è letture più scritture moltiplicate per 40 o 80):

| Politica | Peso |
| --- | --- |
| Plugin 0.10.5, fold a fine turno a 150k | 71–74% |
| Blocchi mai riscritti, a fine turno ogni 60k | 62–63% |
| Blocchi mai riscritti, **anche a metà turno**, ogni 60k | 63–66% |
| Blocchi mai riscritti, anche a metà turno, ogni 30k, coda corta | 53–57% |
| Puntatori alla nascita per risultati oltre 4.000 caratteri | 92–94% |

Gli script sono in `studio/`. Leggono i transcript dell'utente; `blocks.py` carica `flow.py`.

## 4. Cosa fa billion-context

Letto il 23 novembre 2026 (commit `328fdeb`). Licenza MIT con obbligo di attribuzione: si prendono
le idee, non il codice. I loro numeri non sono verificati da noi.

- È un proxy HTTP tra l'agente e l'API del modello; per Claude Code si aggancia con `ANTHROPIC_BASE_URL`.
- Aggiunge quattro tool (`compress`, `decompress`, `search_context`, `acp_status`). È il modello
  principale a chiamare `compress` su un intervallo di messaggi e a scrivere il riassunto.
- Ogni compressione piega solo ciò che si è aggiunto dall'ultima; i blocchi precedenti non vengono
  riscritti. In testa i blocchi, in coda circa 50.000 token di messaggi recenti intatti.
- Un promemoria scatta dopo circa 50.000 token di crescita; non dice la percentuale di riempimento
  e il modello può rifiutare.
- Dichiarano: 94,2% di input letto dalla cache sulle chiamate ravvicinate, compressione che costa al
  massimo il 2% di cache, token fatturati ridotti del 31–54%.
- Due loro ammissioni utili: il solo testo di istruzioni più gli identificativi sui messaggi ha dato
  quasi tutta la riduzione delle riletture; i modelli non usano da soli i tool di recupero.

## 5. Soluzioni possibili fuori dal motore

Sono ipotesi. Nessuna è stata provata.

### A. Proxy locale nostro

Un processo locale riceve le richieste di Claude Code (`ANTHROPIC_BASE_URL`) e le inoltra all'API.
L'innesco è la richiesta stessa.

- **Cosa risolve:** agisce a ogni richiesta, quindi anche a metà turno (punto 4); non usa hook né
  comandi, quindi non si vede nulla e nessuna sessione aspetta l'utente (punti 5 e 6); può mettere
  i breakpoint di cache dove servono, cosa che elimina il vincolo delle 20 posizioni.
- **Come potrebbe funzionare:** tiene per sessione una mappa tra i messaggi di Claude Code e ciò che
  invia; sostituisce gli intervalli vecchi con blocchi; i riassunti li scrive Haiku fuori banda, così
  la richiesta non aspetta; un tool `unfold` (aggiunto dal proxy o da un server MCP) rilegge gli
  originali.
- **Incognite da verificare per prime:**
  - Claude Code con abbonamento accetta un `ANTHROPIC_BASE_URL` locale? E l'app desktop, da dove
    prende la variabile (per esempio il blocco `env` di `settings.json`)?
  - Tra i beta inviati c'è `message-threads-2026-08-12`: se le richieste usano davvero il campo
    `thread`, Claude Code invia solo i messaggi nuovi e il proxy non può riscrivere la cronologia
    senza gestire il thread.
  - Fable 5.2 controlla che la cronologia con i blocchi di thinking non sia stata modificata
    (beta `thinking-binding-controls-2026-08-01`): cosa succede ai blocchi dopo un fold?
  - Claude Code conta il contesto dai `usage` delle risposte: se il proxy riduce ciò che invia, la
    soglia del motore si allontana da sola? Va controllato.
- **Rischi:** credenziali e traffico passano dal proxy, che quindi deve essere locale, piccolo e
  senza dipendenze di rete; se il proxy cade, Claude Code non lavora.

### B. Un ciclo nostro sopra l'API

Invece di Claude Code, un harness nostro (Messages API o Claude Agent SDK) in cui i messaggi sono
sotto il nostro controllo. Era già emerso all'inizio come "motore che conserva il prefisso".

- **Cosa risolve:** tutto il punto 4, senza intercettare nulla.
- **Limite:** l'utente lavora nell'app desktop di Claude Code; si perde quell'ambiente. Ha senso
  solo per le sessioni non presidiate o come banco di prova del layout a blocchi.

### C. Funzioni dell'API attivate dal proxy

Il proxy non riscrive nulla ma aggiunge alla richiesta funzioni già esistenti:

- `context_management` con `clear_tool_uses_20250919`: l'API toglie i risultati vecchi dei tool.
  Claude Code oggi invia solo `clear_thinking_20251015`.
- La compattazione lato server (`compact_20260112`, soglia di default 150k).
- **Incognite:** effetto sulla cache, convivenza con la compattazione di Claude Code, e il fatto che
  ciò che viene tolto non è rileggibile: contrasta con il punto 1 se non si salva prima una copia.

### D. Processo affiancato che prepara i fold

Un processo esterno osserva i transcript mentre la sessione lavora, e prepara in anticipo riassunti
e puntatori. Da solo non riduce il contesto: serve a rendere immediato l'intervento di A o di B, e
risponde alla richiesta di un meccanismo asincrono (punto 3).

### E. Sessioni a staffetta

Invece di piegare, chiudere la sessione quando supera una soglia e aprirne una nuova con stato e
puntatori. Il prefisso è nuovo e corto per costruzione.

- **Incognite:** chi avvia la sessione nuova senza l'utente; cosa si perde nel passaggio; come si
  presenta nell'app.

### F. Ridurre la crescita alla fonte

Il 37% dei caratteri è output di Bash. Un wrapper dei comandi o un server MCP che restituisce
estratto più puntatore riduce la crescita senza toccare la cronologia. La misura dice che da solo
vale poco (92–96%), ma si somma alle altre strade.

### G. Memoria come server MCP

Archivio dei fold e tool `unfold` in un server MCP indipendente dal plugin. Non è un innesco, ma
serve a tutte le soluzioni sopra e funziona con qualsiasi agente.

## 6. Come giudicare una soluzione

1. Nessun intervento dell'utente e niente di visibile nella conversazione.
2. Costo pesato: letture più scritture moltiplicate per 40 (Opus 5.5) o 80 (Fable 5.2).
3. Qualità: quante volte il modello deve rileggere un fold. Con il fold di fine turno erano 10
   chiamate a `unfold` in 30 minuti: troppe.
4. Deve agire dentro i turni lunghi: il 73% delle richieste sta in turni con più di 10 richieste.

## 7. Dove sono le cose

- Plugin: `~/fast-jev-compaction` (repo GitHub `adapt-to-it/context-fold`), tipi del motore in
  `types/claude-code.d.ts`.
- Note di memoria della sessione precedente:
  `~/.claude/projects/-Users-<utente>-fast-jev-compaction/memory/`.
- Fold e log del plugin: `~/.claude/context-fold/`.
- Script di misura: `studio/` in questa repo.
- billion-context: `https://github.com/ranxianglei/billion-context`, documenti in `paper/` e
  `kernel/DESIGN.md`.
