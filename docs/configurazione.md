# Configurazione: `fold.json`

`~/.claude/context-flow/fold.json` si legge sopra i valori predefiniti: basta scrivere le voci che cambiano. Il
proxy lo rilegge quando cambia, senza riavvii. Un file illeggibile non ferma il proxy: il log registra
`fold_error` e le richieste partono com'erano. I predefiniti stanno in `proxy/fold_tipi.py` (`PREDEFINITI`) e,
uguali, in `proxy-rs/src/fold/stato.rs`.

```json
{"sessioni": ["*"], "livello2_turno": true}
```

## Dove vale

| Voce | Predefinito | Significato |
|---|---|---|
| `sessioni` | `[]` | sessioni in cui il fold è vero (`x-claude-code-session-id`); `"*"` = tutte |
| `asciutto` | `false` | nelle altre sessioni il proxy calcola e registra tutto, ma la richiesta parte com'è |

## Frontiera

| Voce | Predefinito | Significato |
|---|---|---|
| `coda` | 30000 | token recenti che il fold non tocca |
| `alta` | 250000 | a caldo si avanza quando il contesto stimato arriva qui |
| `guadagno` | 20000 | a caldo si avanza solo se si liberano almeno questi token |
| `freddo` | 3600 | secondi di pausa oltre i quali avanzare non costa cache |
| `turno` | `true` | alla prima richiesta di un turno piega fino al messaggio dell'utente |
| `guadagno_turno` | 20000 | … solo se libera almeno questi token |
| `minimo` | 150000 | … e solo se il contesto stimato arriva qui |
| `punti` | `true` | segna la frontiera con un punto di cache, se la richiesta ne ha di liberi |

## 404 provocato

| Voce | Predefinito | Significato |
|---|---|---|
| `provoca` | `true` | sopra `alta`, guasta il `previous_message_id` di un `continue`: l'API risponde 404 e Claude Code rimanda tutto |
| `pausa_provoca` | 600 | secondi minimi tra due 404 nella stessa conversazione |
| `urgente` | 300000 | oltre questo contesto la pausa non vale: la compattazione è vicina |

## Primo livello

| Voce | Predefinito | Significato |
|---|---|---|
| `soglia` | 800 | caratteri oltre i quali un risultato dei tool si piega |
| `input` | 2000 | caratteri oltre i quali si piega l'input di un tool; 0 = mai |
| `thinking` | `true` | toglie i thinking prima della frontiera |
| `doppi` | `true` | toglie i promemoria identici a uno già visto |
| `ripristinati` | `true` | piega i file rimessi nel contesto dopo una compattazione |
| `immagini` | `true` | piega le immagini dei risultati dei tool: il file resta in `originali/`, nel contesto una nota |

## Secondo livello

| Voce | Predefinito | Significato |
|---|---|---|
| `livello2` | `true` | a freddo chiude i turni vecchi: restano messaggio dell'utente e risposta finale |
| `tieni2` | 2 | … tranne gli ultimi turni chiusi |
| `recenti2` | 3 | … e quelli di cui si è riletto un originale in uno degli ultimi turni |
| `livello2_turno` | `false` | chiude i turni anche a ogni inizio turno, uno alla volta (serve un punto di cache) |
| `tieni_turno` | 1 | … tranne gli ultimi turni chiusi |
| `blocchi_turno` | 18 | … e solo se dal punto di cache vecchio al nuovo ci sono al più questi blocchi |

## Fold lungo

| Voce | Predefinito | Significato |
|---|---|---|
| `lungo` | `true` | sopra soglia, i turni chiusi vecchi vanno interi in un file, una riga ciascuno nel contesto |
| `soglia_lungo` | 210000 | quando la stima del contesto arriva qui |
| `obiettivo_lungo` | 150000 | … finché la stima non scende qui |
| `tieni_lungo` | 3 | tranne gli ultimi turni chiusi e quelli che toccano i loro stessi file |

## Finestre dei modelli

`finestre` vale `{"opus": 400000, "fable": 400000, "sonnet": 250000, "haiku": 200000}`. Le soglie in token
(`alta`, `minimo`, `soglia_lungo`, `obiettivo_lungo`, `urgente`) sono pensate per una finestra di 400k. Per un
modello con una finestra più piccola scendono in proporzione. Claude Code compatta circa 33k sotto la finestra.

## Interruttori fuori da `fold.json`

- `~/.claude/context-flow/fold-spento`: se esiste, il fold è fermo per tutti.
- `"rotta": true` in una voce di `stato.json`: il fold è fermo per quella conversazione. Il proxy lo scrive da
  solo quando l'API rifiuta una richiesta piegata.
