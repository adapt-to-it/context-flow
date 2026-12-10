# Progetto del fold nel proxy

Scritto il 25 novembre 2026. Parte da `startfromhere.md` (soluzione A) e dalle misure del proxy
passante (`proxy/passante.py`, in servizio dal 24 novembre 2026). Del fold esiste solo il modulo di
prova usato per l'esperimento del punto 3; il proxy in servizio oggi non modifica nulla.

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
  dichiarati Claude Code compatta). In discesa non è provato: vedi il punto 4.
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
- **Thinking** prima della frontiera: tolti, sempre gli stessi. Provato: l'API lo accetta (punto 3).
- **Non si tocca:** testo dell'utente e dell'assistente, prompt di sistema, definizioni dei tool,
  promemoria di sistema. Gli elenchi di tool ripetuti sono un candidato per dopo, solo se il passo 0
  dice che pesano davvero.

Nessun modello nella v1: è coerente con "Jev spento di default" e non aggiunge attese. I riassunti
di Haiku fuori banda (1.688 token di mediana, 4–14 secondi) sono la v2: il proxy li prepara dopo
aver risposto e li usa al primo avanzamento della frontiera.

### Rileggere un fold

Il puntatore indica un file locale: il modello lo rilegge con il tool `Read` che ha già, senza tool
nuovi. Se `Read` fuori dalla cartella di lavoro fa comparire una richiesta di permesso, si passa a un
server MCP con un tool `unfold` (soluzione G). Nella prova la rilettura è riuscita; nell'app va ancora vista (punto 4).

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

### Com'è fatto in servizio (30 novembre 2026)

`proxy/fold.py` è il modulo che il proxy carica (al posto di `ombra.py`, che continua a misurare da dentro):
`proxy/fold_nucleo.py` ha le funzioni pure, `proxy/fold_tipi.py` le costanti. Rispetto al progetto sopra:

- **Si piegano i risultati dei tool oltre 800 caratteri e si tolgono i thinking** prima della frontiera. Gli
  input dei tool grandi non si toccano ancora: l'esperimento non li aveva provati.
- **Conversazione** = modello più primo messaggio; la frontiera è un indice di messaggio con l'impronta del
  messaggio che la precede. Se l'impronta non torna (compattazione, cronologia riscritta) si riparte da zero.
- **Stato:** `~/.claude/context-flow/fold/<sessione>/stato.json` (frontiera, impronta, token per carattere,
  ultima richiesta) e `originali/<tool_use_id>.txt`. Niente `mappa.jsonl`: il sostituto è una funzione del
  solo originale, quindi basta la frontiera.
- **404 provocato:** il proxy non risponde da sé, guasta il `previous_message_id` del `continue` e lascia
  che sia l'API a dare il suo 404 vero. Al più uno ogni 10 minuti per conversazione.
- **Comandi** in `~/.claude/context-flow/fold.json`, riletto a ogni modifica, senza riavvii:
  `{"sessioni": ["<id>"], "asciutto": true}`. Nelle sessioni elencate il fold è vero; con `asciutto` le altre
  sono seguite con gli stessi conti ma partono com'è. Soglie predefinite in `fold_tipi.py`: la politica scelta
  al punto 3.
- **Interruttore:** `touch ~/.claude/context-flow/fold-spento` ferma tutto all'istante. Per tornare alla sola
  misura: `sh proxy/installa.sh ombra`.
- **Log:** campo `fold` della riga (frontiera, motivo dell'avanzamento, caratteri tolti, stima del contesto):
  solo numeri. Si legge con `python3 studio/fold_log.py`.
- **Prove:** `proxy/prova_nucleo.py`, `proxy/prova_servizio_fold.py` (una conversazione finta dal primo
  `create` al 404 provocato). Una prova dal vivo separata non è stata possibile: la CLI `claude` non ha un
  accesso valido su questa macchina. In asciutto, sui primi `create` veri: nessun errore, 6 ms l'uno, e su
  una sessione a 279k token il fold avrebbe tolto 255k caratteri (circa 95k token).

### Prima sessione vera (30 novembre 2026, 10:33)

Fold vero attivato sulla sessione di lavoro di questo progetto (`<id sessione>`, Fable 5.2, app desktop), a 294k
token di contesto:

| Cosa | Numero |
| --- | --- |
| Contesto prima e dopo il `create` piegato | 294k → 204k token (−90k, il 31%) |
| Blocchi piegati e thinking tolti | 22 risultati dei tool, 28 thinking, 255k caratteri |
| Costo dell'attivazione | 155k token riscritti in cache, 49k letti (una volta sola) |
| `continue` successivo | 204.042 letti dalla cache: tutta la versione piegata |
| Tempo speso dal proxy | 7,5 ms |
| Rilettura di un originale con `Read` | Riuscita, senza richiesta di permesso (modalità auto) |
| Errori, avvisi nell'app | Nessuno |

Alle 13:00, dopo una pausa di oltre un'ora, il primo avanzamento a freddo: frontiera da 128 a 155 messaggi,
24 risultati piegati e 37 thinking tolti, 211k token scritti (la cache era comunque scaduta) e il `continue`
dopo ne legge 211k. Tre riletture di originali chieste dall'utente: riuscite, circa 4k token rientrati nel
contesto. Un originale che era a sua volta il risultato di un `Read` torna con i numeri di riga doppi: è solo
estetica.

**404 provocato dal vivo (13:03).** Con le soglie abbassate per un minuto (`alta` 100k, `coda` 10k): il
`continue` è tornato 404 (`thread_not_found`), un secondo dopo Claude Code ha rimandato il `create`, il fold
è avanzato da 155 a 213 messaggi con motivo `provocato`, risposta 200. Nel transcript nessun errore, il turno
è proseguito da solo.

**La cache non ha fatto quello che il simulatore assumeva.** Quel `create` ha letto dalla cache solo 49k
token (tool e prompt di sistema) e ne ha riscritti 165k, anche se i primi 155 messaggi erano identici a
quelli del `create` di tre minuti prima. Il motivo: la cache si ritrova solo ai punti segnati con
`cache_control`, e Claude Code segna la fine della conversazione, non la frontiera. Quando la frontiera
avanza, il testo cambia prima dell'ultimo punto segnato e si riscrive tutto ciò che segue tool e prompt.
Rifatti i conti con questa regola su 113 ore di log (10.632 richieste):

| Politica (coda 30k, 404 provocato) | Costo con l'ipotesi vecchia | Costo con la cache vista dal vivo |
| --- | --- | --- |
| Solo a freddo | 97,0% | 97,0% |
| Alta 300k, guadagno 20k | 100,0% | 100,1% |
| Alta 250k, guadagno 20k (in servizio) | 100,9% | 103,0% |
| Alta 250k, guadagno 40k | 100,5% | 101,8% |
| Alta 200k, guadagno 20k | 101,9% | 106,2% |

Le conversazioni oltre 360k scendono da 21 a 4 con tutte le politiche a caldo. Il fold resta quasi gratis,
ma non del tutto: 3% in più con la politica in servizio. Per riportarlo all'1% il proxy dovrebbe segnare con
`cache_control` il messaggio prima della frontiera (al più 4 punti per richiesta: va prima contato quanti
ne usa Claude Code).

**Punto di cache alla frontiera (13:15–13:24).** Claude Code usa 3 punti di cache su 4, tutti da un'ora:
ne resta uno. Il fold lo mette sul messaggio prima della frontiera (`"punti": true`, predefinito).

| Avanzamento provocato | Letti dalla cache | Riscritti |
| --- | --- | --- |
| 13:03, senza punto | 49k | 165k |
| 13:21, punto presente ma voce mai scritta | 49k | 184k |
| 13:23, punto con la voce scritta dall'avanzamento prima | 207k | 29k |

Due cose imparate:

- **Una voce di cache nasce solo quando la richiesta riscrive quel tratto.** Un `create` che rilegge tutto
  da una voce più lunga non ne crea una al punto intermedio: per questo il primo avanzamento dopo
  l'accensione è ancora una riscrittura intera.
- **A ogni avanzamento servirebbero due punti:** quello vecchio per leggere e la frontiera nuova per la
  volta dopo. Con un solo punto libero il fold tiene il punto vecchio finché la frontiera nuova non vale il
  doppio dei caratteri, poi lo sposta (e quella volta riscrive tutto). Il risparmio vero sta quindi tra il
  costo senza punto (103%) e quello ideale (101%); non l'ho ricalcolato nel simulatore.

Se l'API rifiuta una richiesta segnata (`invalid_request_error`), il fold smette di segnare quella
conversazione. Nel log: `punti` (quanti ne aveva la richiesta), `dove` (livello alto, sistema, tool,
messaggi), `segnati` (quanti ne ha aggiunti il fold).

Non ancora visti dal vivo: l'avanzamento a caldo su un `create` spontaneo e la soglia di compattazione di
Claude Code con l'`usage` sceso.

### Studio: frontiera ai confini dei turni e punti di cache (30 novembre 2026)

**Il problema.** A ogni avanzamento servono due punti di cache: uno dove rileggere e uno alla frontiera
nuova per la volta dopo. Claude Code ne usa 3 su 4 (due nel prompt di sistema, uno sull'ultimo messaggio):
ne resta uno.

**La via d'uscita è spostare la frontiera, non trovare un altro punto.** Ogni `create` scrive già da sé
una voce di cache alla sua fine, grazie al punto di Claude Code sull'ultimo messaggio. Quella voce è
riutilizzabile solo se il testo fino a lì non cambia più. Con la coda di 30k token non succede mai: nella
coda ci sono risultati che il prossimo avanzamento piegherà. Se invece si avanza **alla prima richiesta di un
turno e si piega tutto fino al messaggio dell'utente** (coda zero), la fine della richiesta coincide con la
frontiera: la voce che Claude Code scrive lì resta valida, e al prossimo avanzamento basta il nostro unico
punto per rileggerla tutta. Si riscrive solo il turno appena piegato.

**I turni** (transcript di 6 giorni, 1.724 turni):

| Cosa | Numero |
| --- | --- |
| Crescita del contesto in un turno | mediana 3,9k token, p90 52k, p99 169k |
| Turni oltre 30k | il 15% dei turni, il 72% della crescita |
| Turni oltre 100k | il 4% dei turni, il 34% della crescita |
| Pausa prima del turno | 58% sotto 5 minuti, 30% tra 5 e 60, 8% oltre 60 |
| `create` spontanei oltre 100k (log del proxy) | 262 con pausa 5–60 minuti (cache calda), 71 oltre 60 (fredda), 138 sotto 5 minuti |

Sotto i 5 minuti la prima richiesta del turno è un `continue`: per piegare lì serve un 404 provocato, ma
arriva prima che il modello cominci a lavorare.

**Confronto** (`studio/turni.py`: rigioca i transcript con la cache com'è dal vivo; 16.899 richieste):

| Politica | Costo | Contesto medio delle richieste oltre 200k (reale 273k) | 404 provocati |
| --- | --- | --- | --- |
| In servizio: coda 30k, sopra 250k, 1 punto | 100,8% | 221k | 195 a metà turno |
| La stessa con 2 punti (non disponibili) | 100,1% | 221k | 195 a metà turno |
| **Inizio turno, coda zero, guadagno 20k** | **96,5%** | **207k** | 126 a inizio turno, 73 a metà |
| Inizio turno, solo sui `create` spontanei | 97,5% | 211k | 120 a metà |
| Inizio turno, tiene intero l'ultimo turno, 1 punto | 102,4% | 210k | 206 a inizio turno, 99 a metà |
| Inizio turno, tiene intero l'ultimo turno, 2 punti | 99,8% | 210k | 206 a inizio turno, 99 a metà |

- A metà turno resta la regola di oggi (sopra 250k, coda 30k), per i turni lunghi: sono pochi ma fanno un
  terzo della crescita.
- Il guadagno minimo a inizio turno conta poco sul costo (5k, 10k, 20k: 96,9%, 96,7%, 96,5%) e molto sul
  numero di 404 (301, 213, 126).
- **Il prezzo è la qualità, e il modello non la misura.** Con la coda zero, all'inizio di un turno il
  modello non ha più per intero i risultati del turno prima: ne vede i primi 200 caratteri e il puntatore.
  Ogni rilettura riporta token. Il vantaggio sulla politica di oggi si annulla se si rilegge circa metà
  di ciò che si piega (48%).
- Da verificare dal vivo: che la voce scritta dal punto di Claude Code in un `create` si rilegga davvero
  mettendo il nostro punto nello stesso posto. Il 30 novembre si è visto solo con una voce scritta dal
  nostro punto.

Taratura del modello: 0,4 token per carattere; al picco i risultati piegabili tornano con il proxy (66k
contro 69k); i thinking nei transcript sono di più di quelli inviati (76k contro 53k), contati al 70%.
Come sempre, dopo una compattazione reale il transcript non dice come sarebbe cresciuto il contesto.

### Frontiera a inizio turno: in servizio e provata dal vivo (30 novembre 2026, 13:52–13:59)

`proxy/fold.py` ora riconosce l'apertura di un turno (l'ultimo messaggio è dell'utente e non porta risultati
dei tool) e lì piega tutto fino a quel messaggio. Voci nuove di `fold.json`: `turno` (vero), `guadagno_turno`
(20k), `minimo` (150k di contesto stimato: sotto non si piega a inizio turno; nel simulatore costa 0,2 punti
e toglie qualche 404). A metà turno resta la regola di prima. Quando fino al punto di Claude Code non resta
nulla da piegare, quel punto diventa il nostro `P` senza spendere il punto libero.

| Ora | Cosa | Letti dalla cache | Riscritti |
| --- | --- | --- | --- |
| 13:47 | Primo avanzamento a caldo spontaneo (regola vecchia, con il nostro punto) | 207k | 60k |
| 13:57 | Apertura di turno dopo una pausa: `create`, motivo `turno` | 207k | 68k |
| 13:59 | Apertura di turno a thread vivo: 404 provocato, poi `create` | 275k | 3k |

La riga delle 13:59 è la verifica che mancava: i 275.354 token letti sono esattamente la voce scritta dal
punto di Claude Code nel `create` delle 13:57 (207.346 + 68.008). Si rilegge mettendo il nostro punto nello
stesso posto, e si riscrive solo il turno appena piegato. Senza: 49k letti e 165k riscritti.

Per la prova `guadagno_turno` era a 3k, poi rimesso al predefinito. Limiti visti: la stima del contesto
dopo il fold è bassa del 12% (246k stimati, 275k veri), perché il testo piegato ha più token per carattere;
le soglie lavorano su quella stima. E in questa sessione, con quasi tutto il piegabile già piegato, il
contesto è a 278k: il fold senza modello qui ha finito il suo margine.

### Studio: cosa resta dopo il fold, e il secondo livello (30 novembre 2026)

**Messaggi di sistema.** Nelle 107 richieste oltre 250k pesano il 18% del contesto (circa 55k token) e
stanno per l'80% nel primo decimo dei messaggi. Non sono promemoria sparsi: sono quasi tutti il blocco
d'avvio che Claude Code mette in testa alla conversazione.

| Cosa c'è dentro | Peso | Si può togliere senza modello? |
| --- | --- | --- |
| Blocco d'avvio: elenco dei tool differiti (10k token), delle skill (13k), degli agenti (4k), istruzioni e memoria (4k), skill già invocate (8k, solo dopo una compattazione) | circa 40k | No: dice al modello cosa può usare |
| Promemoria brevi ripetuti identici (stile di risposta, "l'utente non ti sente da un po'"): 90–130 per conversazione | circa 5k | Sì: basta l'ultima copia |
| File ripristinati dopo una compattazione | circa 3k | Sì: sono risultati dei tool, si piegano con il puntatore |
| Annunci di tool, ambiente, hook, altro | circa 7k | Solo in parte, e riga per riga: rischioso |

Quindi dai messaggi di sistema escono circa 8k token, non 60k. Il blocco d'avvio più le definizioni dei
tool (29k in questa sessione) fanno il pavimento, e dipendono da quanti plugin, connettori e skill sono
attivi: lì la leva è la configurazione, non il fold. La misura fine è in servizio dal 30 novembre
(`sistema_tipi` con doppi esatti, blocchi grandi, recenti; anche i `<system-reminder>` di ruolo `user`).

**Cosa resta dei turni vecchi dopo il primo livello** (60 picchi oltre 350k, mediane, prima del turno in
corso: 9 turni, 336 passi):

| Cosa | Token |
| --- | --- |
| Input dei tool (comandi, file scritti) | 41k, di cui 18k in 12 input oltre 2.000 caratteri (Bash 46%, Write 24%) |
| Risultati piccoli, sotto la soglia | 7k |
| Sostituti dei risultati piegati (47) | 7k |
| Testo intermedio | 4k |
| Messaggi dell'utente e risposte finali | 6k |

**Secondo livello:** di un turno chiuso restano il messaggio dell'utente e la risposta finale; i passi
intermedi vanno in un file con una nota. Rigiocato in `studio/turni.py`:

| Politica | Costo | Contesto medio oltre 200k | Cima simulata dei tratti compattati |
| --- | --- | --- | --- |
| Primo livello (in servizio) | 97,0% | 208k | mediana 255k, massima 325k |
| + secondo livello a freddo, tiene l'ultimo turno | 93,1% | 199k | mediana 249k, massima 325k |
| + secondo livello a ogni pausa oltre 5 minuti | 112,0% | 185k | mediana 247k, massima 319k |

- **A freddo ha senso per il costo e non per il picco.** Costa 4 punti in meno, perché a freddo si
  riscrive comunque tutto e ciò che si toglie non si rilegge più. Ma chi arriva alla compattazione ci
  arriva in tratti senza pause di un'ora: lì il secondo livello a freddo non passa mai.
- **A caldo così com'è non conviene:** cambia testo prima della voce di cache e fa riscrivere tutto.
- **Meno richiesti:** il proxy vede le riletture (sono `Read` su `originali/`). In questa sessione 50
  originali salvati, 4 riletti, tutti per prova o su richiesta. Quasi tutti sono quindi "poco richiesti",
  e i sostituti pesano solo 7k: il criterio che conta è l'età del turno. La rilettura recente serve come
  freno: non chiudere un turno di cui si è appena riletto un originale.
- **Non provato:** che l'API accetti una cronologia con coppie chiamata–risultato tolte. L'esperimento del
  25 novembre ha provato solo risultati piegati e thinking tolti.

**Ordine proposto.** (1) Piegare nel primo livello gli input dei tool oltre 2.000 caratteri: 18k al picco,
stesso meccanismo, va provato che l'API accetti l'input accorciato. (2) Promemoria doppi e file ripristinati:
8k. (3) Secondo livello a freddo. (4) Solo dopo, il secondo livello a inizio turno sul penultimo turno, che
è l'unico che sposterebbe il picco (fino a 60k): dipende da come la cache ritrova una voce pochi blocchi
prima del punto, cosa che non ho verificato.

### Input dei tool, promemoria doppi, file ripristinati (30 novembre 2026, sera)

Tre pieghe in più nel primo livello, tutte prima della frontiera (`proxy/fold_nucleo.py`, argomento `piu`):

- **Input dei tool** oltre 2.000 caratteri (`soglia_input`): ogni stringa di primo livello diventa inizio di 200
  caratteri più il puntatore a `originali/<tool_use_id>.input.json`, che tiene l'input intero in JSON.
- **Promemoria doppi:** nei messaggi di ruolo `system` un testo identico a uno già comparso si toglie; restano
  la prima copia, i blocchi con un punto di cache e le testate dei turni.
- **File ripristinati** dopo una compattazione: piegati come i risultati, in `originali/r_<impronta>.txt`.

`passante.py` ha ora una rete in più: se l'API risponde 400 a una richiesta che il modulo ha modificato,
rimanda subito l'originale (`ritento` nel log) e il fold smette di toccare quella conversazione. Provato solo
con un'API finta (`proxy/prova_ritento.py`): dal vivo non è mai servito.

Dal vivo su questa sessione, alle 15:32: accettato con 200, 35 input e 4 file ripristinati piegati, 120
promemoria tolti. Il contesto è passato da 345k a 248k. Una parte è il fold ordinario del turno appena chiuso:
alle pieghe nuove vanno tra 65k e 95k, quasi tutti input (161k caratteri di originali: questa sessione è fatta
di comandi lunghi, lo studio stimava 18k al picco per una conversazione tipica). Prima di questa aggiunta la
sessione stava a 315k anche subito dopo un fold, ed era arrivata a 345k, a 22k dalla soglia di compattazione.

Costo, una volta sola: la forma dei messaggi vecchi cambia dall'inizio, quindi 199k token riscritti e 49k
letti; la richiesta dopo ne legge 248k. Succede a ogni conversazione già piegata la prima volta che incontra
le pieghe nuove.

Da tenere d'occhio: il modello vede i propri comandi vecchi troncati con una nota. Se cominciasse a scrivere
comandi troncati o a copiare la nota, la piega degli input va spenta (`"soglia_input": 0` in `fold.json`).

### Secondo livello: i turni vecchi si chiudono (30 novembre 2026, in servizio)

Di un turno chiuso restano il messaggio dell'utente, i promemoria di sistema e la risposta finale. I passi
intermedi (chiamate ai tool e risultati, già piegati dal primo livello) vanno in
`originali/turno_<impronta>.json` e al loro posto entra una nota di ruolo `system` con il percorso.

- **Quando avanza:** solo a freddo (pausa oltre 60 minuti), quando la cache è scaduta e tutto si riscrive
  comunque. Tra un avanzamento e l'altro la forma è fissa (intervallo e turni protetti stanno nello stato):
  il prefisso resta identico e si rilegge dalla cache.
- **Cosa non tocca:** gli ultimi 2 turni chiusi (`tieni2`), i turni di cui si è riletto un originale in
  uno degli ultimi 3 turni (`recenti2`), i turni con passi sotto i 2.000 caratteri, quelli senza risposta
  finale e quelli con blocchi che non sono testo, tool o thinking (immagini, documenti).
- **Rete di sicurezza:** la richiesta col solo primo livello resta da parte (`riserva`); se l'API rifiuta
  con un 400 la versione col secondo livello, il proxy manda la riserva e il secondo livello si spegne per
  quella conversazione (`senza_l2`). Provata solo con un'API finta (`proxy/prova_ritento.py`).
- **Richieste senza thread con la cronologia intera** (la compattazione): Claude Code le manda con tutti
  gli originali, quindi su una conversazione piegata supererebbero la finestra. Il fold vi applica la forma
  già decisa (stessa frontiera, nessun avanzamento). Non ancora vista dal vivo.

Dal vivo su questa sessione (16:09, intervallo forzato a mano sui messaggi 441–507): 3 turni chiusi, 38
messaggi tolti, richiesta accettata (200), nessun errore nel transcript. Il contesto scende di circa 8k
token: poco, perché quei turni erano già piegati dal primo livello. La richiesta dopo rilegge tutti i 258k
dalla cache. Un file `turno_….json` riletto con `Read` arriva intero. La prova ha riscritto 208k token a
cache calda: in servizio non succede, perché il secondo livello avanza solo quando la cache è scaduta.

Si spegne con `"livello2": false` in `fold.json`.

### Secondo livello a inizio turno (30 novembre 2026, 17:03–17:09, provato dal vivo, spento di default)

Voce `livello2_turno` di `fold.json`. All'apertura di un turno si chiude al secondo livello il penultimo turno
(`tieni_turno: 1`: il turno appena finito resta al primo livello) e il punto di cache nostro va alla fine dei
turni chiusi (`A` nello stato), non alla frontiera. Il testo cambia dall'inizio del turno che si chiude, cioè
dal punto `A` di prima: la voce scritta lì la volta precedente si rilegge perché l'API, da un punto, cerca
all'indietro tra i blocchi vicini. Per questo si chiude solo se tra il punto vecchio e il nuovo ci sono al più
`blocchi_turno` (18) blocchi, e se la voce non è prossima alla scadenza.

| Ora | Cosa | Letti | Scritti |
| --- | --- | --- | --- |
| 17:03 | preparazione a freddo (forzata): 5 turni chiusi, punto in `A` = 590 | 49k | 211k |
| 17:09 | apertura di turno: si chiude un turno in più, `A` = 614, 11 blocchi dal punto vecchio | 253.628 | 5.639 |

La voce si ritrova: la verifica che mancava allo studio è riuscita. Il contesto all'apertura è sceso da 270k a
259k, di cui circa 3k dal turno chiuso: in questa sessione i turni sono già quasi vuoti dopo il primo livello.
Rispetto alla sola frontiera a inizio turno (3k scritti alle 13:59) si riscrive in più il turno appena finito,
perché sta dopo `A`.

Non provati dal vivo: un turno chiuso con più di 18 blocchi tra i due punti (la chiusura si rimanda al
prossimo avanzamento a freddo), e l'effetto sul picco di una conversazione tipica, che lo studio stima fino a
60k. Provato con `guadagno_turno` abbassato a 100: con la soglia normale di 20k qui non sarebbe scattato.

### Fold vero su tutte le sessioni (30 novembre 2026, 17:49)

Per decisione dell'utente, per avere log di uso reale: `fold.json` è `{"sessioni": ["*"], "livello2_turno": true}`.
Il fold vero e la chiusura del penultimo turno a inizio turno valgono per ogni sessione che passa dal proxy,
con le soglie predefinite. All'attivazione le altre sessioni attive erano tre (212k, 162k, 141k token).

Da aspettarsi: il primo fold di ogni conversazione già avviata riscrive in cache quasi tutto il contesto, una
volta sola, se non arriva dopo una pausa di oltre un'ora. Da guardare nei log: `fold_error`, `rifiutata`
(l'API ha rifiutato una richiesta modificata e il proxy ha rimandato l'originale), `azzerata`, e nell'app le
richieste di permesso quando un modello rilegge un originale da un progetto diverso da questo.

Per tornare a una sola sessione: `{"sessioni": ["<id sessione>"], "asciutto": true}`.
Per fermare tutto: `touch ~/.claude/context-flow/fold-spento`.

## 3. Cosa ha detto l'esperimento

Fatto il 25 novembre 2026 con una seconda istanza del proxy sulla porta 47822 (`proxy/prova_fold.py`) e
una sessione di prova fuori dalla repo, avviata come fa l'app. Il proxy in servizio non è stato toccato.
Consumo: 604k token scritti in cache (148k su Opus 5.5) e 1,34M letti.

| Prova | Esito |
| --- | --- |
| `create` con 3 risultati dei tool piegati, Fable 5.2 | 200. Contesto da 129k a 98k token |
| `continue` subito dopo | 200. Letti dalla cache 98.025 token: tutta la versione piegata |
| Nuovo `create` con la stessa piega riapplicata | 200. Letti 109.774, scritti 5.827: il prefisso piegato resta in cache |
| Rilettura dell'originale | Il modello ha aperto il file del puntatore e ha risposto giusto (un valore che esisteva solo nel risultato piegato) |
| `continue` guastato a metà turno | L'API risponde 404 `thread_not_found`; Claude Code rimanda subito un `create`, il proxy lo piega, il turno finisce. Nello stream dell'app non compare nessun errore |
| Thinking tolti prima della frontiera, compreso uno ancora valido | 200, nessuna trasformazione segnalata, il modello continua a ragionare |
| `create` piegato e `continue` su Opus 5.5 | 200 entrambi, risposta giusta |

Cose imparate lungo la strada:

- **L'API dice cosa scarta.** La risposta porta `input_transformations`: i thinking nati su un prefisso
  diverso vengono tolti con `thinking_dropped` e motivo `prefix_binding_mismatch`, senza errore. È
  successo anche senza fold, quando tra una prova e l'altra sono cambiati i tool, e Claude Code lo annota
  nei transcript (`thinking_drop`): capita già nelle sessioni vere. I thinking nati **dopo** il fold non
  vengono scartati ai `create` successivi, se la piega è la stessa.
- **Claude Code non si accorge del fold:** dopo un `create` piegato torna a mandare `continue`. La scelta
  tra `create` e `continue` è tutta sua (`thread_presumed_expired`, `transcript_drift`,
  `anchor_rewritten`) e guarda solo la sua cronologia locale.
- **Promemoria ed elenchi di tool viaggiano come messaggi con ruolo `system` dentro la cronologia,** e a
  ogni ripresa se ne aggiunge uno (da 10k a 60k caratteri nella prova). Sono i candidati più grossi dopo
  i risultati dei tool.
- **Corpo esatto del 404,** per poterlo produrre nel proxy senza chiamare l'API:
  `{"type":"error","error":{"type":"not_found_error","message":"No thread state was found for the requested `previous_message_id`. Replay the full conversation with `thread: {\"type\": \"create\"}` to start a new Thread.","details":{"error_code":"thread_not_found"}},"request_id":"..."}`.
- **Per riprodurre l'app con `claude -p`** servono ingresso e uscita `stream-json` e un ambiente pulito
  (`env -i`): con le variabili ereditate da una sessione Claude Code il client non usa i thread.

Limiti della prova: una sessione corta (130k token al massimo), 12 richieste al modello principale, un
solo fold. L'effetto del fold su un thinking ancora valido non è isolato: quelli vecchi erano già
scartati per il cambio dei tool.

### Misure d'ombra (27 novembre 2026, 45,8 ore, 17 con traffico)

110 `create` del modello principale in 29 sessioni: 58 oltre 150k, 24 oltre 250k, 8 oltre 300k; 10 riprese a
freddo, 19 `create` a caldo oltre 250k, 8 compattazioni a soglia. 3.720 richieste al modello, tutte 200,
nessun errore del modulo.

Sui 45 `create` oltre 150k con la misura completa (contesto mediano 239k token):

| Parte | Token (mediana) | Si può piegare? |
| --- | --- | --- |
| Definizioni dei tool | 44k | No: fisse a ogni richiesta |
| Messaggi di ruolo `system` nella cronologia | 50k | Poco: solo 7k sono ripetizioni di un messaggio precedente (15%, tra 3% e 33%) |
| Risultati, input dei tool e thinking, in tutta la cronologia | 82k | Sì |
| di cui prima di una coda di 50k | 43k (23k risultati e input, 20k thinking) | Sì, senza toccare il lavoro recente |

- **Un fold senza modello prima della coda porta il contesto mediano da 229k a 181k (82%),** p90 214k.
- **L'ipotesi delle ripetizioni non regge.** Nella sessione di prova metà dei messaggi di sistema era
  ripetizione, ma lì le riprese erano artificiali. Nelle sessioni vere il primo messaggio di sistema è un
  blocco d'avvio da circa 55k caratteri (ambiente, skill, istruzioni MCP) e gli annunci di tool sono pochi
  e diversi tra loro (5% ripetuto).
- **Circa 80–90k token sono un pavimento che nessun fold tocca:** definizioni dei tool, prompt di sistema e
  blocco d'avvio. Dipende da quanti server MCP e plugin sono collegati, non dalla conversazione.

Conseguenza per il progetto: la v1 resta quella del punto 2 (risultati, input, thinking). Per scendere
sotto i 180k servono una coda più corta o riassunti, e il margine vero sopra il pavimento è di circa 150k.

### Simulazione delle politiche (27 novembre 2026, 46 ore, 4.728 richieste)

`studio/simula.py` rigioca il log del proxy sotto una politica: ricollega ogni `continue` al suo padre
(4.091 su 4.094), riconosce le conversazioni dai profili dei `create` (127) e per ogni richiesta calcola
contesto, token letti e scritti in cache come sarebbero stati con il fold. Il costo è pesato: scrittura 2,
lettura 0,05 (0,025 su Fable). La prova è `studio/prova_simula.py`: un caso calcolato a mano e gli
invarianti sul log vero.

| Politica (coda 30k) | Costo pesato | Conversazioni oltre 360k (reali 8) | Avanzamenti freddo / caldo / provocati |
| --- | --- | --- | --- |
| Nessun fold | 100% | 8 | 0 |
| Solo a freddo (pausa oltre 60 minuti) | 98,3% | 5 | 9 / 0 / 0 |
| A caldo sopra 300k, solo sui `create` spontanei | 99,1% | 2 | 9 / 6 / 0 |
| A caldo sopra 250k, solo sui `create` spontanei | 100,6% | 1 | 8 / 17 / 0 |
| Sopra 300k con 404 provocato, guadagno minimo 20k | 100,3% | 1 | 9 / 2 / 9 |
| **Sopra 250k con 404 provocato, guadagno minimo 20k** | **100,9%** | **1** | **8 / 10 / 11** |
| Sopra 200k con 404 provocato, guadagno minimo 20k | 102,2% | 1 | 8 / 18 / 20 |
| Sopra 200k con 404 provocato, senza guadagno minimo | 122% (145% con coda 50k) | 1 | 7 / 24 / 146 |

Cosa dice:

- **Il fold non costa.** Tutte le politiche sensate stanno tra il 98% e il 103% del costo reale: la cache
  riscritta a ogni avanzamento è pagata dai token che non si rileggono più.
- **Serve il 404 provocato, con un guadagno minimo.** Aspettare i `create` spontanei lascia passare le
  catene lunghe di soli `continue` (una è cresciuta da 100k a 366k senza un solo `create`). Senza guadagno
  minimo, però, sopra la soglia si ripiega a ogni richiesta e il costo sale del 20–45%.
- **Coda 30k contro 50k:** 1–2 punti di costo in meno con 30k, stesso esito sui picchi.
- **La conversazione che resta oltre 360k** è quella catena da 100k a 366k: il simulatore conosce solo il
  profilo dell'ultimo `create`, quindi di ciò che i `continue` hanno aggiunto non sa cosa si piega. Per le
  catene lunghe i numeri con il 404 provocato sono un limite inferiore di quanto si toglie.

Sui 30 `create` oltre 250k (mediana 297k) il fold prima di una coda di 30k toglie 114k token (39%).
Restano: 61k di tool e prompt di sistema, 31k di coda, e prima della coda 47k di messaggi di ruolo
`system`, 29k di messaggi `user` e 17k di `assistant`. Cioè di ciò che sta prima della coda sopravvive
circa il 45%.

**Il fold senza modello raddoppia la vita di una conversazione, non la rende infinita.** Con quel 45% la
soglia di 360k si raggiunge a un contesto grezzo di circa 690k. Delle 7 sessioni arrivate alla
compattazione, 6 avrebbero avuto un contesto grezzo tra 389k e 569k e non avrebbero compattato; una (1.026k,
tre compattazioni) avrebbe compattato una volta. È una stima da mediane, non una simulazione: dopo una
compattazione reale il log non dice più come sarebbe cresciuto il contesto senza.

**Misura al picco (30 novembre 2026, 11 compattazioni in 7 sessioni).** Con la cronologia intera della
richiesta di compattazione il fold prima di una coda di 30k porta il contesto da 366k a 234k (mediana, 64%;
tra 190k e 256k): toglie 131k, di cui 69k risultati e input dei tool e 53k thinking. Restano circa 60k di
tool e prompt, 30k di coda e, prima della coda, 60k di messaggi `system`, 48k `user`, 30k `assistant`: ne
sopravvive il 51%, non il 45% stimato dai `create`. La soglia si sposta quindi a circa 620k di contesto
grezzo: la vita di una conversazione cresce di 1,8 volte. Le due sessioni con tre compattazioni l'una ne
avrebbero avuta circa una.

Politica scelta per il passo 3: coda 30k, soglia alta 250k, 404 provocato, guadagno minimo 20k, a freddo
dopo 60 minuti. Non modellate: le riletture dei puntatori (ogni rilettura riporta token nel contesto) e i
47k di messaggi di ruolo `system` vecchi, che sono il primo candidato per una v2.

### Prime 2,7 ore su tutte le sessioni (30 novembre 2026, 17:49–20:29)

358 richieste in 9 sessioni: nessun errore del fold, nessun rifiuto dell'API, nessun errore nei transcript,
nessuna compattazione. 4 `continue` provocati (404), ognuno seguito un secondo dopo dalla cronologia intera
con 200. Sessione più carica: 137 richieste, picco 248k. Riletture nelle altre sessioni: 3 su 276 originali.
13 richieste senza `thread` del modello principale (risposte di 5–8 token, non compattazioni): 9 hanno
ricevuto la forma piegata e hanno letto tutto dalla cache; è la prima verifica dal vivo di quel ramo. Le
compattazioni vere restano non viste. Costo di attivazione: 81–190k token riscritti una volta, in 5 sessioni.

Il secondo livello non è mai partito fuori dalla sessione di prova: partiva solo a un avanzamento a freddo, e
nessuna sessione ha avuto pause di oltre un'ora. **Dalle 20:36 parte anche alla prima piega di una
conversazione** (frontiera a zero prima dell'avanzamento, anche dopo un azzeramento): lì si riscrive comunque
tutto, quindi chiudere i turni vecchi e preparare il punto di cache `A` non costa nulla in più. Nel log:
`prima2`. Le conversazioni già piegate prima delle 20:36 aspettano ancora la pausa. Limite: se la prima piega
avviene a metà turno (a caldo o provocata) i turni si chiudono ma `A` non si prepara, e la chiusura a inizio
turno aspetta comunque il primo avanzamento a freddo.

### Fold su tutte le sessioni: le prime 20,7 ore (1 dicembre 2026, 14:30)

Dal log del proxy e dai transcript, dalle 17:49 del 30 novembre: 12 ore con traffico, 727 richieste dei modelli
principali in 24 sessioni. Prima = dal 24 novembre all'attivazione (76 ore con traffico, 15.772 richieste).

| | Prima | Dopo |
| --- | --- | --- |
| Richieste oltre 250k / oltre 300k | 22,9% / 11,1% | 1,0% / 0 |
| Contesto mediano, p90, massimo | 186k, 305k, 371k | 152k, 216k, 291k |
| Compattazioni per dimensione (richieste senza thread oltre 350k) | 39 | 0 |
| Token scritti sul traffico | 2,6% | 5,3% |
| Costo pesato per richiesta | 18,3k | 22,8k (17,6k senza le prime pieghe) |

- Errori del fold, rifiuti dell'API, errori nei transcript: 0. 404 provocati: 5, tutti a inizio turno e recuperati.
- Cache: la richiesta dopo un avanzamento riscrive l'1,3% (mediana, 27 casi). Un avanzamento a inizio turno dopo
  la prima piega legge il prefisso e scrive 17–28k. La prima piega di una conversazione scrive 70–190k: 17 casi,
  il 30% dei token scritti. Si paga una volta per conversazione, quando supera `minimo`.
- Stima del contesto contro `usage`: mediana 0,98 (0,89–1,09). Tempo del fold: 12 ms mediana, 131 ms massimo.
- Secondo livello: su questa sessione, a freddo con `da` = 0, chiude 28–30 turni e toglie 181–189k caratteri
  (il contesto alla ripresa è 191–198k invece di circa 270k). Nelle altre sessioni 1–6 turni, 1–47k caratteri.
  La voce `prima2` è comparsa 7 volte. La chiusura a inizio turno (`turno2`) non è mai scattata: dopo la
  preparazione nessuna conversazione ha avuto un altro avanzamento a inizio turno entro 50 minuti.
- Riletture: 7 originali distinti su 786 salvati (4 in questa sessione, 3 input in un'altra).
- **Compattazione precalcolata, non legata alla dimensione.** Sessione `ad155973`: ultima attività 20:43, alle
  21:37 una richiesta senza thread con il contesto intero (222k, uscita 966 token), alla ripresa delle 22:25
  `compact_boundary` con `trigger: auto`, `precomputed: true`, 221k → 30k, 81 ms. Claude Code prepara il riassunto
  a sessione ferma, poco prima che scada la cache, e lo usa alla ripresa. Succedeva anche prima del fold (8 dal
  23 novembre, tra 219k e 337k). Non so quando scatta: questa sessione ha avuto due pause più lunghe senza.
  Il fold non la evita.

### La compattazione a riposo del client (studio del 1 dicembre 2026)

È una funzione di Claude Code (2.1.330), separata dalla compattazione per soglia. Letta nel binario e
confrontata con 7 giorni di log del proxy e con i transcript.

**Come funziona.** A ogni fine turno il client arma un timer al 90% della vita della cache da un'ora:
54 minuti dopo l'ultima attività. Quando scatta, se le condizioni valgono, manda una richiesta senza
`thread` con tutta la conversazione e si fa scrivere un riassunto (circa 900 token di uscita). Il
riassunto resta da parte; al primo messaggio dopo la pausa, anche giorni dopo, il client lo sostituisce
alla cronologia (`compact_boundary` con `precomputed: true`, pochi millisecondi). Nell'app compare
"Compacted using a summary written while you were away".

**Condizioni** (ognuna, se manca, la salta): compattazione automatica attiva; `idleCompaction` e
`precomputeCompactionEnabled` non spenti; cache da un'ora e ancora calda; timer in ritardo di meno di
60 secondi (Mac sveglio); contesto di almeno 200.000 token (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`,
minimo 100.000); nessuna richiesta più recente; stato dei limiti d'uso `allowed`; prefisso della
richiesta invariato; sessione presidiata.

**Misure (24 novembre – 1 dicembre).**
- 21 richieste di riassunto, tutte tra 53,8 e 54,0 minuti dopo l'ultima attività, con contesti tra 199k
  e 356k. Costano poco: leggono tutto dalla cache (2 casi su 21 l'hanno riscritta intera).
- Su 60 pause oltre 56 minuti con contesto ≥200k e Mac sveglio, il riassunto è partito in 20 (una su
  tre). Dal log non si vede cosa distingue le altre 40: ultima richiesta, stato della cache e traffico
  nella pausa sono uguali. Il motivo sta in una delle condizioni che il proxy non vede (limiti d'uso,
  prefisso, ritardo del timer).
- Dal 17 novembre i transcript hanno 16 compattazioni di questo tipo, tra 207k e 346k: tutte sotto la
  soglia dei 367k.

**Perché ora conta di più.** Il fold tiene le conversazioni tra 150k e 290k: sotto la soglia dei 367k
ma quasi sempre sopra i 200k. Quindi la compattazione a riposo diventa la via principale per cui una
sessione piegata viene comunque compattata (un caso su 24 sessioni nelle prime 20 ore).

**Come si evita.**
1. `"idleCompaction": false` in `~/.claude/settings.json`: è l'interruttore ufficiale, descritto nello
   schema delle impostazioni del client. Non provato dal vivo.
2. `CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS` nell'`env` delle impostazioni, per esempio 300000: la lascia
   come rete solo per i contesti che il fold non riesce a tenere bassi. Non provato che la variabile
   letta dalle impostazioni arrivi al client.
3. Dal proxy non c'è un modo pulito: la richiesta di riassunto si riconosce solo a posteriori e
   rifiutarla farebbe comparire un errore.

**Prezzo.** Senza compattazione a riposo, ogni ripresa dopo più di un'ora riscrive in cache la
conversazione piegata (150–200k token) invece di circa 30k. È ciò che già succede in due pause lunghe
su tre; in cambio la cronologia resta, e alla ripresa il fold avanza a freddo (primo e secondo livello).

**Notato in passata.** `~/.claude/settings.json` ha `autoCompactWindow: 250000` (file modificato il 28
novembre alle 15:34, non da questa sessione). Per ora non ha effetto visibile: le 9 compattazioni per
soglia successive sono tutte a 367–369k. Se entrasse in vigore, la soglia cadrebbe vicino ai 250k
della regola a caldo del fold.

### Compattazione a riposo spenta (1 dicembre 2026, pomeriggio)

Per decisione dell'utente: `"idleCompaction": false` in `~/.claude/settings.json` (copia di prima in
`~/.claude/settings.json.prima-idle`; unica riga cambiata). Il client la legge con
`ll("idleCompaction", true)` a ogni controllo, quindi dovrebbe valere anche per le sessioni aperte, ma non
è verificato: vale di sicuro per le sessioni avviate dopo. Verifica nel log: dopo una pausa oltre 54
minuti con contesto ≥200k non deve più comparire la richiesta senza `thread` con uscita di qualche
migliaio di token, e alla ripresa il fold deve avanzare a freddo. Per riaccenderla: togliere la riga.

### Compattazione con archivio unico (2 dicembre 2026, proposta)

Dal 1° dicembre alle 9: 3.652 richieste, nessun errore del fold, 46 404 provocati tutti recuperati, nessuna
compattazione a riposo. Due compattazioni per soglia: `c0439538` (fold attivo, 1,36M caratteri tolti, ma 367k
lo stesso: turni lunghissimi senza risposta finale, il secondo livello ne chiude uno) e `e236918c` (mai piegata,
da capire). La richiesta di compattazione di `c0439538` ha mandato 318k token non in cache e ha impiegato 101 s.

Su 265 compattazioni dal 17 novembre: durata mediana 40 s, riassunto mediano 14k caratteri (circa 4k token).
Il tempo va per lo più nello scrivere il riassunto, il resto nel rileggere il contesto senza cache.

Proposta in due passi:
1. **Archivio unico.** Sulla richiesta di compattazione il proxy sostituisce tutto tranne l'ultimo turno con un
   indice dei turni (messaggio dell'utente e inizio della risposta finale) e il percorso di un file `archivio_<n>.md`
   che contiene la parte tolta, con i fold dentro. Il riassunto del modello copre solo la coda. Nel primo `create`
   dopo la compattazione il proxy aggiunge indice e percorso al messaggio di riassunto, così non dipendono dal modello.
   Stima: input da ~300k a ~90k (tool e sistema restano), durata forse a metà. Non misurato.
2. **Compattazione senza modello.** Il proxy risponde da sé con indice, percorso e ultimo turno: istantanea.
   Richiede di sintetizzare una risposta in stream nel formato che Claude Code si aspetta; più rischioso.

### Fold lungo (2 dicembre 2026, in servizio)

Decisioni prese con l'utente: i turni vecchi non devono lasciare in contesto né messaggio né risposta (2–3k token
a turno si accumulano); Haiku non parte sotto 200–220k, e per ora non parte affatto: si prova un segnale meccanico.

- Sopra `soglia_lungo` (210k stimati) i turni chiusi vecchi vanno interi in `lungo_<hash>.json` e al loro posto
  resta una nota `system` con una riga per turno (inizio della richiesta, percorso), subito dopo il messaggio
  dell'utente che apre il turno seguente. Si archivia dal più vecchio
  finché la stima scende a `obiettivo_lungo` (150k): isteresi, non scatta a ogni turno.
- Restano interi: il primo turno, gli ultimi `tieni_lungo` (3) chiusi e i turni che toccano gli stessi file
  (`file_path`, `path`, `notebook_path`) dei turni recenti: è il segnale di argomento ancora vivo.
- Si decide quando si riscrive comunque (freddo, provocato, primo) oppure a inizio turno, dove il fold lungo è
  motivo da solo (`lungo`) se libera almeno `guadagno_turno` (20k). Un turno archiviato resta archiviato.
- A inizio turno sono chiusi tutti i turni prima del messaggio dell'utente, anche oltre la frontiera del primo livello.
- La richiesta di compattazione riceve la stessa forma. Se l'API rifiuta, la riserva è il solo primo livello.
- Da misurare nei log: quanto libera, quante volte rileggo un `lungo_`, se il segnale dei file sbaglia (in quel
  caso si passa a Haiku in sottofondo, sopra 200–220k).
- Prime due prove dal vivo (2 dicembre, 11:50 e 12:01): l'API ha rifiutato entrambe con 400, "role 'system'
  must follow a 'user' message or an 'assistant' message ending in a server tool result". La nota stava subito
  dopo la risposta finale del turno precedente. È passata la riserva (solo primo livello), il secondo livello si è
  spento in quelle conversazioni e questa sessione si è compattata a 383k. Corretto: la nota segue il messaggio
  dell'utente del turno dopo, come già quelle del secondo livello; le prove controllano la regola dei ruoli.
  Stima di quella richiesta prima del rifiuto: 44 turni archiviati, contesto da ~289k a 157k.

## 4. Cosa non so ancora

1. **La soglia segue i `usage` anche in discesa?** Con la cronologia locale intera e `usage` bassi,
   Claude Code potrebbe stimare da sé la dimensione e compattare lo stesso. Si vede solo su una
   sessione lunga vera.
2. **Nell'app, la rilettura del puntatore passa senza richieste di permesso?** Nella prova `Read` e
   `Bash` erano permessi in anticipo; l'app usa la modalità di permesso automatica.
3. **Quante volte il modello rilegge.** Il criterio era: 10 `unfold` in 30 minuti sono troppi.
4. **Cosa si piega di ciò che i `continue` aggiungono in una catena lunga:** fino al 27 novembre il
   proxy misurava solo i `create`. Dal 27 novembre 2026 sera misura anche le richieste senza `thread` con
   corpo oltre 300 kB, cioè le compattazioni: la conversazione al picco. Ne arrivano circa 5 al giorno;
   `studio/ombra.py` le riassume a parte appena ce ne sono.
5. **Condizioni d'uso dell'abbonamento** per un proxy che riscrive le richieste: non verificate.
6. **Il blocco delle sessioni non presidiate:** nelle 8 compattazioni osservate nessuna sessione si
   è fermata. Manca ancora la descrizione di cosa vede l'utente quando succede.

## 5. Passi

Ogni passo ha un'uscita chiara e si può fermare lì.

| Passo | Cosa | Tocca il servizio | Stato |
| --- | --- | --- | --- |
| 1 | Esperimento su una sessione di prova con una seconda istanza del proxy | No | Fatto: l'API e Claude Code accettano il fold |
| 0 | Il proxy registra, per ogni `create`, i caratteri per tipo di blocco e per messaggio (solo dimensioni, mai contenuti) | Sì: copia e rilancio del proxy | In servizio dal 25 novembre 2026 sera (`proxy/ombra.py`); dal 27 sera anche le compattazioni; si legge con `studio/ombra.py` |
| 2 | Fold in ombra: dal profilo per messaggio registrato al passo 0 si simula fuori linea ogni politica di frontiera (quanto toglie, quanta cache riscrive) | No | Fatto il 27 novembre 2026 (`studio/simula.py`): il fold non costa e raddoppia la vita di una conversazione; politica scelta al punto 3 |
| 3 | Fold vero su una sessione scelta dall'utente, poi su tutte | Sì | In servizio dal 30 novembre 2026: fold vero su una sessione (294k → 204k), in asciutto sulle altre |
| 4 | Riassunti di Haiku fuori banda, proxy in Rust | Sì | Da fare |

## 6. Come si giudica

I quattro criteri di `startfromhere.md`, più due numeri che il proxy sa già misurare:

- compattazioni a soglia per giorno (oggi 8 in 30,8 ore): devono andare a zero;
- token riscritti alle riprese a freddo (oggi 4,6M in 30,8 ore): devono scendere quanto il fold.

## Latenza del proxy (2 dic 2026)

Misura sul log di due giorni: il lavoro del proxy è trascurabile, il costo stava nelle connessioni. Con una connessione
all'API già aperta la prima risposta arriva in ~0,25 s, con una nuova in ~0,4–0,55 s; all'avvio di una sessione solo
il 40–70% delle chiamate trovava una connessione pronta. Inoltre ogni richiesta chiudeva il tunnel con Claude Code
(nuovo CONNECT, nuovo TLS locale, netstat). Correzioni in `passante.py`:
- la connessione con Claude Code resta viva (si chiude solo dopo errori, interruzioni, upgrade o 10 minuti fermi);
- una connessione all'API ferma resta buona 90 s invece di 20, e a ogni tunnel nuovo se ne apre una in anticipo;
- se il DNS cade (Tailscale) si usa l'ultimo indirizzo buono dell'API; il certificato si controlla sul nome;
- `t_fold` nel log: tempo del modulo sulla richiesta.
Prova vera con curl via TLS: seconda richiesta sullo stesso tunnel, 0,17 s contro 0,35.

## Strumenti aggiunti a metà conversazione e sotto-agenti (2 dic 2026, sera)

**Rifiuto del fold lungo.** Due 400 dopo la correzione dell'ordine dei ruoli: *tool_addition/tool_removal references
unknown tool*. Claude Code mette in cronologia messaggi system con blocchi `tool_addition` / `tool_removal`; il fold
lungo archiviava l'aggiunta di uno strumento e lasciava in contesto la sua rimozione. Ora quei messaggi restano in
contesto, subito dopo la nota del fold lungo, nel loro ordine (`STRUMENTI` in `fold_tipi.py`).

**Sotto-agenti.** Claude Code compatta circa 33k sotto la finestra del modello: 365–367k Opus e Fable, 216–218k
Sonnet, ~167k Haiku. Le quattro compattazioni del 2 dic erano di sotto-agenti Sonnet partiti in parallelo: da 74k
(sistema e strumenti) a 216k in circa due minuti, in un solo turno, quasi tutto risultati di Read. Il fold li vedeva
ma la soglia a caldo (250k) stava sopra il loro punto di compattazione. Ora le soglie in token (`alta`, `minimo`,
`soglia_lungo`, `obiettivo_lungo`, `urgente`) si scalano sulla finestra del modello (`finestre`, base 400k): per
Sonnet il fold a caldo scatta a 156k. Sopra `urgente` (300k, 187k per Sonnet) la pausa di 10 minuti tra due 404
provocati non vale: un agente che risale in fretta viene piegato di nuovo prima della compattazione. Effetto dal vivo
da misurare.

## Bilancio del segnale meccanico, Haiku sì o no (3 dic 2026)

Dal 2 dic 18:01 (125d396) al 3 dic mattina: 6539 richieste, 0 errori del fold, 0 rifiuti dell'API, una sola
compattazione (adb13001, Opus, 364k). Causa: il riavvio del proxy alle 18:01 è caduto a metà di un turno a 249k; le
misure dei messaggi (`car`, `ris`) non stanno su disco, quindi nei continue il risparmio risultava 0 e il 404 non
partiva più. Corretto in 9562a9e: dopo un riavvio la conversazione è "cieca" e sopra soglia il 404 parte lo stesso.

Riaperture dei file piegati, sessioni fuori da questo progetto, dal 24 nov: 59 risultati di tool e 7 input su ~4700
piegati (1,4%), 1 turno del fold lungo su 445 archiviati, 0 turni del secondo livello su 198, più 39 ricerche con
Bash dentro `originali/`. Riletture dello stesso file sorgente (Read senza modifiche in mezzo): 27,9% delle Read
nelle sessioni dal 10 al 23 nov, 13,3% in quelle dal 30 nov in poi (carichi diversi: indica solo che il fold non le
ha fatte crescere). Conclusione: il segnale meccanico non sbaglia in modo visibile; i guasti sono stati di tempi e di
forma (ordine dei ruoli, strumenti, riavvio), non di scelta. Haiku resta spento.

## Compattazioni evitate (4 dic 2026)

Dato certo: i `compact_boundary` delle trascrizioni. Sessioni principali, compattazioni automatiche: dal 15 al 29 nov
156 in 352 sessioni-giorno (0,44 a sessione); dal 1 al 4 dic 6 in 127 (0,05); dal 3 dic 0 in 39. Le 6 sono tutte
del 1–2 dic, prima delle correzioni (ruoli, strumenti, soglie per modello, riavvio).
Stima delle evitate: contesto senza fold = contesto reale + 0,37 × caratteri tolti (tre livelli), soglia 367k
(Opus/Fable) e 218k (Sonnet), dopo ogni compattazione si riparte da 40k. Dal 1 al 4 dic 51 sessioni avrebbero
superato la soglia, picchi senza fold fino a 1,25M, per circa 64 compattazioni: tolte le 6 reali, ~58 evitate,
coerente con il tasso di prima (0,44 × 127 ≈ 56). Sotto-agenti: 202 compattazioni su 206 sono dei junior Haiku di
junior-team a 65–73k, un limite del plugin che il fold non tocca.
3–4 dic: 8111 richieste, 0 errori del fold, 0 rifiuti; t_fold mediano 5 ms, massimo 1 s.

## Python o Rust: misure del prototipo (4 dic 2026)

Proxy Python in servizio da 22 h: 35 MB residenti, impronta fisica 103 MB, picco 181 MB, 51 thread, 6 min di CPU
(0,45% medio). Log 1–4 dic: fino a 93 richieste in volo insieme (99° percentile 47), fino a 63 MB di corpi in
transito; corpo di /v1/messages mediano 101 kB, 90° 230 kB, massimo 14,5 MB. Python su un corpo da 1,2 MB: 2,8 MB dopo
il parse, 11,4 MB di picco con copia e serializzazione (circa 9,5 volte il corpo), 16 ms; oggi ogni corpo è letto con
json.loads tre volte (passante, ombra, fold). Tempo del fold: 5 ms mediano, 1 s massimo, contro 0,84 s di attesa
dell'API. L'interprete è /usr/bin/python3, cioè il Python 3.9 di Xcode.

## Il passante in Rust (4 dic 2026)

`proxy-rs/`: tokio, hyper, rustls, serde_json. Porta di passante.py, fold.py, fold_nucleo.py, fold_tipi.py e
ombra.py, con gli stessi file su disco (`stato.json`, `originali/`, `fold.json`) e lo stesso log JSONL, chiavi
nello stesso ordine. Il corpo si legge una volta sola; i corpi da 256 kB in su si analizzano uno alla volta; dopo
un corpo grande le pagine libere tornano al sistema (`malloc_zone_pressure_relief`).
Prove: `cargo test` (nucleo, ritento, unità), la prova di servizio del Python eseguita sul fold Rust
(`proxy-rs/prove/servizio.sh`), equivalenza Rust contro Python byte per byte con lo stesso stato, subentro a metà
conversazione compreso (`proxy-rs/prove/equivalenza.sh --reali`: 180 scenari, 7200 passi, anche messaggi reali).
Misura (`proxy-rs/prove/carico.py`, API finta locale, stesso carico per i due: 12 create da 1, 5, 10 e 15 MB, poi
8 da 5 MB in parallelo, tutti piegati), due giri ciascuno:

| | riposo, impronta | picco impronta | picco RSS | impronta dopo | 15 MB | 8×5 MB |
|---|---|---|---|---|---|---|
| Rust | 1,3 MB | 50–66 MB | 130–149 MB | 4,7–4,9 MB | 0,21–0,27 s | 0,55–0,58 s |
| Python | 16 MB | 106–109 MB | 181–202 MB | 68–74 MB | 0,35–0,42 s | 0,78–0,88 s |

Il picco resta proporzionale ai corpi in transito (il corpo grezzo, l'albero JSON e il corpo nuovo convivono per
un attimo); a riposo e dopo il carico il Rust sta nell'obiettivo dei 10–40 MB. Il Python misurato è lo stesso del servizio
(`/usr/bin/python3`, 3.9 di Xcode). Il LaunchAgent resta sul Python finché non si passa con
`proxy-rs/installa-rs.sh` (indietro: `sh proxy/installa.sh fold`).

## Immagini dei risultati dei tool (10 dicembre 2026)

Misura dalle trascrizioni dal 5 dicembre (20.346 richieste Opus ricostruite, dimensioni lette dalle intestazioni
PNG/JPEG, token con la formula larghezza × altezza / 750): un'immagine vale in mediana 594 token, al p90 1.534.
Il primo livello non piegava i risultati con immagini (`_testo` vuole solo testo), quindi gli screenshot restavano
fino all'archiviazione del turno: 64M token d'immagine nelle sessioni principali dopo il fold (206M prima), più
32M nei sotto-agenti dove il fold non arriva. Circa il 2,6% dei 3.700M token d'ingresso Opus. Il rumore nel testo
dei risultati (ANSI, barre di avanzamento, righe ripetute) vale invece lo 0,3% dei 57,7M caratteri: non conviene.

Ora il primo livello piega anche le immagini, prima della frontiera e solo quando la frontiera si sposta, come
il testo: ogni immagine in base64 di un `tool_result` diventa la nota con il percorso di
`originali/<tool_use_id>_<n>.<estensione>` (n: posizione del blocco nel risultato, da 0), il file decodificato che Read sa aprire. Restano com'erano le immagini
con `cache_control`, i tipi fuori da png/jpeg/gif/webp e il base64 non valido. Nel profilo un'immagine vale 0
caratteri, quindi la nota conta come caratteri aggiunti: il guadagno stimato non cresce e la frontiera non si
sposta per le immagini. Il log ha `immagini` nel campo `fold`. Equivalenza Python/Rust verde su 1000 scenari, 10
con immagini piegate. Il guadagno dal vivo va misurato dopo il riavvio.
