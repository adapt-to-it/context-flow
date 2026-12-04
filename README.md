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
> forma del `CONNECT`): una versione nuova del client può renderlo cieco.

> **Provato solo su macOS.** Il binario si compila anche per Linux e Windows e la release ne pubblica i pacchetti,
> con uno script d'installazione per ciascuno, ma su quei sistemi nessuno l'ha mai fatto girare con Claude Code:
> consideralo non provato, e se lo provi apri una issue con com'è andata.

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

## Installazione

Quattro passi: la CA locale, il proxy come servizio dell'utente sulla porta 47821, Claude Code collegato al proxy,
il fold acceso. I dettagli, la prova a mano su un'altra porta e la disinstallazione sono in
[docs/installazione.md](docs/installazione.md).

| Sistema | Pacchetto della release | Servizio | Stato |
|---|---|---|---|
| macOS (Apple Silicon e Intel) | `context-flow-v<V>-macos.tar.gz` | LaunchAgent, `installa-rs.sh` | provato, in servizio |
| Linux x86_64 / arm64 (glibc) | `context-flow-v<V>-linux-x86_64.tar.gz`, `-linux-arm64.tar.gz` | systemd utente, `installa-linux.sh` | **non provato** |
| Windows x86_64 | `context-flow-v<V>-windows-x86_64.zip` | attività pianificata all'accesso, `installa-windows.ps1` | **non provato** |

**1. Il binario.** Dalle [release](https://github.com/adapt-to-it/context-flow/releases) (binari non firmati).
Su macOS e Linux, con `P` uguale a `macos`, `linux-x86_64` o `linux-arm64`:

```bash
V=0.2.0 P=macos   # l'ultima versione pubblicata e il tuo sistema
curl -LO "https://github.com/adapt-to-it/context-flow/releases/download/v$V/context-flow-v$V-$P.tar.gz"
tar -xzf "context-flow-v$V-$P.tar.gz" && cd "context-flow-v$V-$P"
```

Su Windows si scarica e si estrae lo `.zip`. Su macOS, scaricato con `curl` il binario non ha la quarantena di
Gatekeeper; dal browser: `xattr -d com.apple.quarantine passante`. In alternativa si compila dai sorgenti (serve
Rust): nella repo gli script stanno in `proxy/crea-certificati.sh` e in `proxy-rs/`, e compilano da soli con
`cargo` se accanto non trovano il binario.

**2. CA locale e servizio.** Serve `openssl` (di sistema su macOS e su quasi tutti i Linux; su Windows quello di
Git Bash).

```bash
sh crea-certificati.sh          # CA in ~/.claude/context-flow/ca, valida solo per api.anthropic.com
sh installa-rs.sh fold          # macOS: crea o aggiorna il LaunchAgent e controlla che il proxy risponda
sh installa-linux.sh fold       # Linux: crea o aggiorna il servizio utente di systemd e controlla
```

Su Windows: `sh crea-certificati.sh` da Git Bash, poi da PowerShell
`powershell -ExecutionPolicy Bypass -File installa-windows.ps1 fold`.

**3. Collegare Claude Code.** In `~/.claude/settings.json`, sotto `env` (percorso assoluto della tua cartella di
casa, su Windows `C:/Users/<utente>/...`), poi apri una sessione nuova:

```json
"HTTPS_PROXY": "http://127.0.0.1:47821",
"NODE_EXTRA_CA_CERTS": "/Users/<utente>/.claude/context-flow/ca/ca.pem"
```

**4. Accendere il fold.** Vale solo nelle sessioni elencate; il file si rilegge da solo, senza riavvii:

```bash
echo '{"sessioni": ["*"]}' > ~/.claude/context-flow/fold.json
```

## Uso

Una volta installato non c'è niente da fare: le sessioni nuove passano dal proxy e il fold lavora da solo. Quando
un risultato è piegato, nella conversazione resta una riga con il percorso dell'originale e il modello lo rilegge
con `Read` se gli serve.

| Per | Comando |
|---|---|
| sapere se il proxy è vivo | `curl http://127.0.0.1:47821/context-flow/salute` |
| guardare cosa fa (solo forma e dimensioni, mai testo) | `tail -f ~/.claude/context-flow/log/passante-$(date +%Y%m%d).jsonl` |
| spegnere il fold all'istante (il proxy resta, le richieste passano intatte) | `touch ~/.claude/context-flow/fold-spento` |
| riaccenderlo | `rm ~/.claude/context-flow/fold-spento` |
| provarlo su una sessione sola, senza cambiare niente | `{"sessioni": ["<id>"], "asciutto": true}` in `fold.json` |
| aggiornare a una release nuova | scaricarla e rilanciare lo script d'installazione del tuo sistema |
| togliere il proxy da Claude Code | rimuovere le due voci da `settings.json` |

Gli originali piegati restano in `~/.claude/context-flow/fold/<sessione>/originali/` e non vengono mai
cancellati. Le voci di `fold.json` sono in [docs/configurazione.md](docs/configurazione.md).

Differenze fuori da macOS: il log non riporta quale programma ha aperto la connessione (il campo è facoltativo) e,
su Windows, le cartelle dello stato non hanno i permessi 700 ma quelli ereditati dal profilo dell'utente.

## Release

Ogni pull request unita in `main` produce una release, se la `version` di `proxy-rs/Cargo.toml` non ne ha già una:
tag `v<version>`, un pacchetto per sistema (binario, script d'installazione, `crea-certificati.sh`, README,
licenza) ciascuno col suo `sha256`, e nelle note il titolo e il testo della pull request più l'elenco dei commit
dalla release precedente. Si può lanciare anche a mano, da Actions → release. Ogni pull request passa prima dalle
prove: Rust su macOS, Linux e Windows; Python ed equivalenza dei due fold su macOS e Linux.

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
