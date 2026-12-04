# context-flow

Un proxy locale per Claude Code che **piega** la conversazione invece di riassumerla: i risultati dei tool, i
thinking e i turni vecchi lasciano il posto a una riga breve con il percorso dell'originale, che resta su disco e
che il modello può rileggere con `Read`. Il contesto resta sotto la soglia di compattazione e la cache dell'API
continua a funzionare, perché il fold è ripetibile byte per byte.

Claude Code non sa nulla: la sua cronologia locale resta intatta, nell'app non compare niente, nessun hook. Il
proxy vede solo le richieste di Claude Code verso `api.anthropic.com`; tutto il resto lo attraversa in un tunnel
cieco.

Stato (dicembre 2026): in servizio su un Mac da fine novembre. Tra il 1° e il 4 dicembre ha evitato circa 58
compattazioni nelle sessioni principali; dal 3 dicembre non ce ne sono più state. Dal 4 dicembre il servizio gira
sul binario Rust; il prototipo Python resta come riferimento.

> Progetto personale e sperimentale. Dipende da come Claude Code parla con l'API (`thread` `create`/`continue`,
> forma del `CONNECT`): una versione nuova del client può renderlo cieco. Funziona solo su macOS, l'unico
> sistema provato.

## Come funziona, in breve

1. Claude Code usa il proxy come `HTTPS_PROXY` e si fida di una CA locale (`NODE_EXTRA_CA_CERTS`) che può
   firmare solo per `api.anthropic.com`.
2. Il proxy apre il TLS solo per Claude Code. Sulle richieste che portano la cronologia intera (`create`)
   applica il fold fino a una **frontiera**; dopo, i `continue` proseguono dalla versione piegata.
3. La frontiera avanza solo quando conviene: a freddo (dopo un'ora di pausa la cache è già persa), a inizio
   turno, oppure a caldo sopra una soglia alta. Se un turno lungo non manda `create`, il proxy guasta l'id di un
   `continue` e l'API risponde 404: Claude Code rimanda allora la cronologia intera.
4. Tre livelli: (1) risultati e input dei tool grandi, thinking, promemoria ripetuti; (2) turni chiusi ridotti
   a domanda e risposta finale; (3) turni vecchi archiviati in un file, una riga ciascuno.
5. Se l'API rifiuta una richiesta piegata (400) il proxy rimanda l'originale e quella conversazione da lì in poi
   passa intatta.

Dettagli in [docs/architettura.md](docs/architettura.md).

## Installazione rapida (macOS)

Richiede Rust (`cargo`) e `/usr/bin/openssl`. I passi completi, con il LaunchAgent e il ritorno indietro, sono in
[docs/installazione.md](docs/installazione.md).

```bash
sh proxy/crea-certificati.sh                 # CA locale in ~/.claude/context-flow/ca
cargo build --release --manifest-path proxy-rs/Cargo.toml
proxy-rs/target/release/passante 47821 ~/.claude/context-flow/log ~/.claude/context-flow/ca fold
```

Poi in `~/.claude/settings.json`, sotto `env`:

```json
"HTTPS_PROXY": "http://127.0.0.1:47821",
"NODE_EXTRA_CA_CERTS": "/Users/<utente>/.claude/context-flow/ca/ca.pem"
```

Il fold vale solo nelle sessioni elencate in `~/.claude/context-flow/fold.json` (`{"sessioni": ["*"]}` per
tutte). Per fermarlo all'istante: `touch ~/.claude/context-flow/fold-spento`.

## Cosa c'è nella repo

| Cartella | Contenuto |
|---|---|
| `proxy-rs/` | Il proxy in servizio, in Rust (tokio, hyper, rustls, serde_json) |
| `proxy/` | Il prototipo Python: riferimento del comportamento e delle prove di equivalenza |
| `studio/` | Strumenti di misura e simulazione sul log del proxy e sui transcript |
| `docs/` | Architettura, installazione, configurazione, file su disco, sviluppo |
| `progetto-fold.md` | Diario del progetto: decisioni, esperimenti e misure, in ordine di tempo |
| `startfromhere.md` | Il punto di partenza: cosa si voleva e le soluzioni considerate |

## Documentazione

- [Architettura](docs/architettura.md): proxy, fold, frontiera, cache, 404 provocato, ritento.
- [Installazione](docs/installazione.md): certificati, LaunchAgent, passaggio Python ↔ Rust, disinstallazione.
- [Configurazione](docs/configurazione.md): `fold.json` voce per voce.
- [File su disco e log](docs/file-su-disco.md): `stato.json`, `originali/`, il log JSONL.
- [Sviluppo e prove](docs/sviluppo.md): prove, equivalenza col Python, misure di memoria.

## Privacy

Il log contiene solo forma, dimensioni, tempi ed etichette: mai testo delle conversazioni, mai intestazioni di
autorizzazione. Gli originali piegati restano nella cartella dell'utente (`~/.claude/context-flow/fold/`, una cartella
per sessione con permessi 700) e non si cancellano mai. Il codice del fold vede solo il corpo delle richieste, mai le credenziali.

## Licenza

MIT: vedi [LICENSE](LICENSE).
