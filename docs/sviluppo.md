# Sviluppo e prove

Il prototipo Python (`proxy/`) è il **riferimento** del comportamento. Una modifica al fold si scrive prima lì,
poi si porta in Rust, e la prova di equivalenza conferma che le due versioni coincidono byte per byte.

## Prove

Tutte si lanciano dalla radice della repo e non toccano il proxy in servizio né `~/.claude`: usano cartelle
temporanee e porte libere. Su Windows i comandi `sh` vanno lanciati da Git Bash, e al posto di `python3` si usa
`python` o `py`. Gli script `.sh` scelgono da soli il primo interprete che funziona (`proxy-rs/prove/python.sh`):
su Windows `python3` può essere l'alias del Microsoft Store, che non esegue niente.

| Comando | Cosa prova |
|---|---|
| `python3 proxy/prova_nucleo.py` | funzioni pure del fold (Python) |
| `python3 proxy/prova_servizio_fold.py` | il fold Python in servizio: una conversazione finta dal primo `create` al 404 provocato, livelli, rifiuti |
| `python3 proxy/prova_ritento.py` | il passante Python: 400 su richiesta modificata, riserva, originale |
| `cargo test --manifest-path proxy-rs/Cargo.toml` | Rust: nucleo, ritento, JSON come Python, ombra, stato, connessioni |
| `sh proxy-rs/prove/servizio.sh` | la prova di servizio Python eseguita sul fold Rust (`CF_FOLD_RS=1`, ponte `proxy/fold_rs.py`) |
| `sh proxy-rs/prove/equivalenza.sh --reali` | equivalenza Rust contro Python |

### Equivalenza

`proxy-rs/prove/equivalenza.py` genera conversazioni a caso e le fa passare in entrambi i fold, con lo stesso
stato e lo stesso orologio finto: `create`, `continue`, risposte spezzate in due pezzi, 400, riserve, pause
lunghe. A ogni passo confronta i byte inviati e la riga di log; alla fine confronta `stato.json` e ogni file della
cartella, `originali/` compresa. Prova anche il subentro: il Python fa la prima parte della conversazione, poi
sulla stessa cartella proseguono, come dopo un riavvio, un Python appena caricato e il Rust. `--reali` aggiunge
messaggi presi dagli originali in `~/.claude/context-flow` (solo in lettura). `--seme N` ripete uno scenario.

Il ponte fra Python e Rust è `proxy-rs/src/bin/fold_driver.rs`: legge una richiesta per riga su stdin e
risponde su stdout.

### Memoria

```bash
python3 proxy-rs/prove/carico.py rust 47831
```

```bash
python3 proxy-rs/prove/carico.py python 47832
```

Lo script avvia il proxy scelto su una porta libera, con un'API finta locale e una CA di prova: nessuna
richiesta esce dal computer. Manda dei `create` da 1, 5, 10 e 15 MB, poi 8 da 5 MB in parallelo, e misura la RAM
residente e l'impronta fisica (`vmmap --summary`) a riposo, al picco e dopo il carico. Su Windows misura il
working set, il suo picco e la memoria privata (`GetProcessMemoryInfo`, gli stessi contatori di `Get-Process`).
Se la porta scelta è occupata, lo script si ferma: le richieste non devono finire a un altro proxy. Risultati del 4 dicembre
2026 in [progetto-fold.md](../progetto-fold.md), sezione "Il passante in Rust".

## Regole del progetto

- **Nei log mai testo né intestazioni**: solo forma, dimensioni ed etichette.
- **Le credenziali non passano da codice nostro**: il fold vede solo il corpo.
- **I fold non si cancellano mai**: gli originali restano su disco.
- **Misurare prima di affermare**: ogni scelta di soglia ha la sua misura in `progetto-fold.md`.
- **La RAM conta**: il proxy serve molte sessioni in parallelo su un Mac da 16 GB.

## Note sul Rust

- `serde_json` gira con `preserve_order` e `arbitrary_precision`, così l'ordine delle chiavi e i numeri restano
  come nel corpo. `src/pyjson.rs` scrive il JSON come `json.dumps` di Python e misura le stringhe in code
  point, come `len()` di Python.
- I corpi da 256 kB in su si analizzano uno alla volta: il picco di memoria non cresce con le richieste in volo.
  Dopo un corpo grande, le pagine libere tornano al sistema (`malloc_zone_pressure_relief`).
- `CF_API_INDIRIZZO` e `CF_API_CA` puntano il proxy a un'API finta. Servono solo alle prove di carico.

## Strumenti di studio (`studio/`)

Script di misura e simulazione usati per scegliere le soglie: `fold_log.py` (cosa ha fatto il fold, dal log),
`simula.py` e `turni.py` (politiche di frontiera rigiocate sul log e sui transcript), `ombra.py` (misure
d'ombra), `probe_proxy.py` (la sonda dei primi giorni). Leggono il log e i transcript locali e scrivono solo
numeri.
