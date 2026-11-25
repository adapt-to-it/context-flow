# Progetto del fold nel proxy

Scritto il 25 novembre 2026. Parte da `startfromhere.md` (soluzione A) e dalle misure del proxy
passante (`proxy/passante.py`, in servizio dal 24 novembre 2026). È un progetto: nessuna riga di
questo documento è ancora codice, e il proxy in servizio oggi non modifica nulla.

## In breve

Il proxy piega la cronologia **solo sulle richieste che la portano intera** (`thread: create`), in
modo ripetibile, e tiene così il contesto sotto la soglia di compattazione di Claude Code. Claude
Code non sa nulla: la sua cronologia locale resta intatta, nell'app non compare niente, nessun hook.

## 1. Fatti su cui poggia

Misurati sul log del proxy, 30,8 ore dal 24 novembre 10:36, 52 sessioni, 4.512 richieste al modello.

| Fatto | Numero |
| --- | --- |
| Richieste con solo il delta (`continue`) | 3.762 |
| Richieste con cronologia intera (`create`) | 236 (163 sul modello principale) |
| `create` del modello principale con contesto oltre 150k / 250k / 300k | 97 / 54 / 30 |
| Quando arriva un `create` | dopo ogni pausa oltre circa 5 minuti, dopo una compattazione, dopo un 404 dell'API |
| Corpo di un `create` | mediana 407 kB, p90 1,1 MB, massimo 2,3 MB |
| Compattazioni a soglia | 8, tra 365k e 371k token, 1,1–1,8 minuti l'una, in 4 sessioni |
| Riprese dopo più di 60 minuti | 20, con l'86–92% del contesto riscritto in cache: 4,6M token su 19,2M scritti |
| Riprese entro 60 minuti | 1% riscritto |
| Picco di contesto per sessione | 39 su 52 oltre 200k, 12 oltre 300k, 4 oltre 360k |

Altri fatti verificati:

- **In tutte e 8 le compattazioni il proxy aveva ricevuto almeno un `create` tra 200k e la soglia.**
  Un fold su quei `create` sarebbe arrivato in tempo senza provocare nulla.
- **Dopo un 404 "No thread state was found" Claude Code rimanda da solo la richiesta come `create`**
  (visto 3 volte, sessioni proseguite).
- **Le richieste `count_tokens` non contano la conversazione:** 2.925 su 2.925 portano 1 messaggio
  (mediana 623 byte). La decisione di compattare non passa da lì; non vanno piegate.
- **La soglia di compattazione segue i `usage` delle risposte** (provato in salita: con 990k
  dichiarati Claude Code compatta). In discesa non è provato: vedi il punto 3.
- **Di cosa è fatto un contesto grande** (`studio/picco.py`, 91 sessioni con picco oltre 200k, stima):
  nella parte vecchia i risultati dei tool sono il 31% dei token spiegati e il 93% dei loro caratteri
  sta in risultati oltre 800 caratteri; i thinking il 12%; gli elenchi di tool e skill che Claude Code
  inietta come promemoria (`deferred_tools_delta`, `skill_listing`) il 27%. **Il 40% del contesto al
  picco non è spiegato dai transcript**, e la calibrazione ha un errore mediano del 36%. Con questa
  stima un fold dei soli risultati e input dei tool vecchi porta il picco mediano da 338k a 248k;
  il numero vero può stare tra il 44% e l'82% del contesto di partenza. Va misurato sui corpi veri
  (passo 0).
- **I thinking nei transcript sono quasi solo firma** (15,5M caratteri di firma, 69k di testo): non si
  possono riassumere, solo tenere o togliere.

## 2. Come funziona

### Dove interviene

Solo sui `create`. Un `continue` porta 2–3 messaggi e si appoggia allo stato che l'API tiene per
quell'`id`: lì non c'è nulla da piegare. Dopo un `create` piegato i `continue` successivi continuano
dalla versione piegata, perché è quella che l'API ha ricevuto.

### Stato per sessione

Una cartella per sessione, `~/.claude/context-flow/fold/<id sessione>/`, permessi 700:

- `mappa.jsonl`: una riga per blocco piegato (chiave: `tool_use_id`, o hash del blocco se non ha
  identificativo) con il testo sostitutivo esatto e la posizione della frontiera.
- `originali/<chiave>`: il blocco originale, compresso. Non si cancella mai.

La chiave è l'identificativo di sessione che Claude Code manda in `x-claude-code-session-id`. Una
sessione non legge la cartella di un'altra.

### La regola che protegge la cache

Il fold è una **funzione pura dello stato salvato**: a ogni `create` il proxy riapplica gli stessi
testi sostitutivi agli stessi blocchi, byte per byte. Il prefisso inviato è quindi identico a quello
già in cache, e si paga solo la lettura. La **frontiera** (il punto fino a cui si piega) avanza solo
in avanti e solo in due momenti:

1. **A freddo:** `create` dopo oltre 60 minuti di pausa. La cache è già persa, quindi spostare la
   frontiera non costa niente, e anzi riduce i token da riscrivere (oggi un quarto delle scritture).
2. **A caldo, sopra una soglia alta** (per esempio 250k): si piega in un solo colpo fino a un
   obiettivo basso (per esempio 150k). Costa la riscrittura della coda, una volta; l'isteresi evita
   di farlo spesso. Conto di massima su Opus 5.5: riscrivere 50k di coda pesa quanto 2M token letti;
   togliere 150k fa risparmiare 150k token letti a richiesta, quindi si ripaga in circa 13 richieste
   (27 su Fable 5.2), senza contare la compattazione evitata.

Dopo la frontiera resta una coda di messaggi recenti intatti (50k token come punto di partenza).

### Cosa si piega (v1, senza modello)

- **Risultati dei tool** oltre una soglia: restano le prime e le ultime righe, più un puntatore al
  file dell'originale.
- **Input dei tool** grandi (contenuto di `Write`, `Edit`): stesso trattamento.
- **Thinking** prima della frontiera: tolti, sempre gli stessi. È il punto più incerto (punto 3).
- **Non si tocca:** testo dell'utente e dell'assistente, prompt di sistema, definizioni dei tool,
  promemoria di sistema. Gli elenchi di tool ripetuti sono un candidato per dopo, solo se il passo 0
  dice che pesano davvero.

Nessun modello nella v1: è coerente con "Jev spento di default" e non aggiunge attese. I riassunti
di Haiku fuori banda (1.688 token di mediana, 4–14 secondi) sono la v2: il proxy li prepara dopo
aver risposto e li usa al primo avanzamento della frontiera.

### Rileggere un fold

Il puntatore indica un file locale: il modello lo rilegge con il tool `Read` che ha già, senza tool
nuovi. Se `Read` fuori dalla cartella di lavoro fa comparire una richiesta di permesso, si passa a un
server MCP con un tool `unfold` (soluzione G). Da verificare al passo 1.

### Quando un `create` non arriva

Dentro un turno lungo arrivano solo `continue`. Se il contesto supera la soglia alta senza `create`:

1. **Prima scelta:** il proxy risponde a un `continue` con lo stesso 404 che dà l'API quando non
   trova lo stato del thread. Claude Code rimanda la richiesta come `create` e il proxy la piega.
   Usa la ricostruzione che fa Claude Code, che è la fonte di verità.
2. **Più avanti, se serve:** il proxy tiene la cronologia della sessione e trasforma da sé un
   `continue` in `create`. Niente giro in più, ma deve ricostruire le risposte dallo stream.

### Sicurezza del servizio

- **Passa l'originale se qualcosa va storto:** qualunque errore nel fold, o un corpo che non si
  riconosce, e la richiesta parte com'è arrivata.
- **Interruttore:** un file `~/.claude/context-flow/fold-spento` ferma tutto senza riavvii.
- **Attivazione per sessione:** all'inizio il fold vale solo per gli identificativi elencati in un
  file; tutte le altre sessioni restano passanti.
- **Credenziali:** il codice del fold vede solo il corpo. Le intestazioni passano come oggi e non si
  registrano. Gli originali stanno su disco nella cartella dell'utente, mai nel log.
- **RAM:** il prototipo Python carica il corpo intero (fino a 2,3 MB, parecchie volte tanto una
  volta decodificato). Il proxy finale in Rust deve piegare in streaming e tenere lo stato su disco.

## 3. Cosa non so ancora

In ordine: le prime decidono se il progetto sta in piedi.

1. **L'API accetta un `create` di prima parte piegato?** Con thread e thinking attivi, su Fable 5.2 e
   Opus 5.5. Dietro un host non di prima parte modificare la cronologia non dava errore ma i
   thinking venivano scartati in silenzio; togliere in modo stabile quelli vecchi lo evitava. Sul
   percorso vero non è provato.
2. **Il `continue` dopo un `create` piegato funziona,** e il `create` successivo con la stessa piega
   legge la cache?
3. **Claude Code si accorge della differenza?** Nel binario ci sono le categorie
   `thread_fingerprint_mismatch`, `history_reshaped`, `history_rewound`: non so se confrontano
   qualcosa che il fold altera.
4. **La soglia segue i `usage` anche in discesa?** Con la cronologia locale intera e `usage` bassi,
   Claude Code potrebbe stimare da sé la dimensione e compattare lo stesso.
5. **Il 404 provocato a metà turno** è indolore come i 3 naturali?
6. **Il puntatore a file** si rilegge senza richieste di permesso, e quante volte il modello rilegge?
   Il criterio era: 10 `unfold` in 30 minuti sono troppi.
7. **Quanto libera davvero il fold** (passo 0).
8. **Condizioni d'uso dell'abbonamento** per un proxy che riscrive le richieste: non verificate.
9. **Il blocco delle sessioni non presidiate:** nelle 8 compattazioni osservate nessuna sessione si
   è fermata. Manca ancora la descrizione di cosa vede l'utente quando succede.

## 4. Passi

Ogni passo ha un'uscita chiara e si può fermare lì.

| Passo | Cosa | Tocca il servizio | Uscita |
| --- | --- | --- | --- |
| 0 | Il proxy registra, per ogni `create`, i caratteri per tipo di blocco e per età (solo dimensioni, mai contenuti) | Sì: copia e rilancio del proxy | Composizione vera e token liberabili |
| 1 | Esperimento su una sessione di prova, con una seconda istanza del proxy su un'altra porta: incognite 1–6 | No | Sì o no per tipo di blocco e per modello |
| 2 | Fold in ombra su tutte le sessioni: calcola, non applica, registra quanto avrebbe tolto e quanta cache avrebbe riscritto | Sì | Costo pesato atteso (criterio 2 di `startfromhere.md`) |
| 3 | Fold vero su una sessione scelta dall'utente, poi su tutte | Sì | Zero compattazioni, zero interventi, riletture contate |
| 4 | Riassunti di Haiku fuori banda, proxy in Rust | Sì | RAM e qualità |

L'esperimento del passo 1 parte da una copia di una sessione media (60–80k token) ripresa con
`claude -p --resume <id> --fork-session`, con le variabili che usa l'app
(`CLAUDE_CODE_ENTRYPOINT=claude-desktop`, `ANTHROPIC_BASE_URL=https://api.anthropic.com`): la prima
richiesta è un `create` con cronologia intera. Costa alcune riscritture di cache di quella
dimensione sull'abbonamento.

## 5. Come si giudica

I quattro criteri di `startfromhere.md`, più due numeri che il proxy sa già misurare:

- compattazioni a soglia per giorno (oggi 8 in 30,8 ore): devono andare a zero;
- token riscritti alle riprese a freddo (oggi 4,6M in 30,8 ore): devono scendere quanto il fold.
