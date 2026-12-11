# Installazione

Provato su macOS 15 con l'app desktop di Claude Code e con la CLI. Tutto sta nella cartella dell'utente:
niente installazioni di sistema, niente `sudo`.

Linux **non è provato**: il binario si compila e le prove Rust girano nella CI, ma nessuno lo ha fatto girare con
Claude Code. Windows è provato in parte (sezione [Windows](#windows)): prove, avvio a mano, una richiesta della
CLI e l'installazione dell'attività pianificata; non l'avvio dopo un nuovo accesso. Al posto del LaunchAgent (passo 4) ci sono `proxy-rs/installa-linux.sh` (servizio utente
di systemd, `~/.config/systemd/user/it.contextflow.passante.service`) e `proxy-rs/installa-windows.ps1` (attività
pianificata all'accesso, `it.contextflow.passante`); i file di stato sono gli stessi, sotto
`~/.claude/context-flow` (su Windows `%USERPROFILE%\.claude\context-flow`). Il resto di questa guida descrive macOS.

| Percorso | Cosa |
|---|---|
| `~/.claude/context-flow/ca/` | CA locale (`ca.pem`) e certificato del proxy (`leaf.pem`, `leaf.key`) |
| `~/.claude/context-flow/passante-rs` | il binario in servizio (un LaunchAgent non legge `~/Documents`) |
| `~/.claude/context-flow/log/` | log JSONL, un file al giorno |
| `~/.claude/context-flow/fold/` | stato e originali, una cartella per sessione |
| `~/.claude/context-flow/fold.json` | configurazione del fold |
| `~/Library/LaunchAgents/it.contextflow.passante.plist` | avvio automatico e riavvio se il proxy cade |

## 1. Certificati

```bash
sh proxy/crea-certificati.sh
```

Crea una CA che può firmare solo per `api.anthropic.com` e ne distrugge subito la chiave. I certificati valgono
365 giorni. Per rinnovarli si rilancia lo script e poi si riavvia il proxy. Claude Code rilegge la CA solo
all'avvio, quindi va riaperto anche lui.

## 2. Compilare

```bash
cargo build --release --manifest-path proxy-rs/Cargo.toml
```

## 3. Provare su una porta libera

Questa prova non tocca niente di ciò che è in servizio:

```bash
proxy-rs/target/release/passante 47830 /tmp/cf-log ~/.claude/context-flow/ca ombra
```

```bash
curl http://127.0.0.1:47830/context-flow/salute
```

Il quarto argomento sceglie il modulo. Con `fold` il proxy misura e piega; con `ombra` misura soltanto. Se manca,
il proxy non legge nemmeno il corpo.

## 4. LaunchAgent

`sh proxy-rs/installa-rs.sh fold` fa tutto da solo: usa il binario accanto allo script se c'è (pacchetto della
release), altrimenti lo compila; crea il plist la prima volta, poi lo aggiorna; controlla che il proxy risponda e,
se non risponde, rimette la versione di prima. A mano, il plist va scritto con i percorsi assoluti:

```bash
D="$HOME/.claude/context-flow"
mkdir -p "$D/log" && cp proxy-rs/target/release/passante "$D/passante-rs"
cat > ~/Library/LaunchAgents/it.contextflow.passante.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>it.contextflow.passante</string>
	<key>ProgramArguments</key>
	<array>
		<string>$D/passante-rs</string><string>47821</string><string>$D/log</string><string>$D/ca</string><string>fold</string>
	</array>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><true/>
	<key>ThrottleInterval</key><integer>2</integer>
	<key>StandardErrorPath</key><string>$D/passante.err</string>
</dict>
</plist>
EOF
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/it.contextflow.passante.plist
```

## 5. Collegare Claude Code

In `~/.claude/settings.json`, dentro `env`, si aggiungono queste due voci. Il percorso deve essere assoluto:

```json
"HTTPS_PROXY": "http://127.0.0.1:47821",
"NODE_EXTRA_CA_CERTS": "/Users/<utente>/.claude/context-flow/ca/ca.pem"
```

Valgono per le sessioni aperte dopo la modifica, app desktop compresa.

## 6. Accendere il fold

```bash
echo '{"sessioni": ["*"]}' > ~/.claude/context-flow/fold.json
```

Si può partire da una sessione sola, `{"sessioni": ["<id sessione>"], "asciutto": true}`: nelle altre il proxy
calcola tutto ma non cambia niente. Il file si rilegge a ogni modifica, senza riavvii. Le voci sono in
[configurazione.md](configurazione.md).

## Aggiornare, e passare da Python a Rust

```bash
sh proxy-rs/installa-rs.sh          # Rust con fold (oppure: ombra)
```

```bash
sh proxy/installa.sh fold           # torna al prototipo Python
```

Entrambi gli script copiano il proxy nella cartella di servizio, riscrivono gli argomenti del plist e lo
rilanciano. Poi controllano la salute e una richiesta attraverso il TLS. Se il proxy non risponde, rimettono la
versione di prima. Il rilancio interrompe per circa un secondo le richieste in corso di tutte le sessioni. Lo
stato delle conversazioni si conserva nel passaggio, perché i file su disco sono gli stessi.

## Fermare

| Cosa | Come |
|---|---|
| Solo il fold, all'istante | `touch ~/.claude/context-flow/fold-spento` (si riaccende togliendo il file) |
| Solo il fold, per una conversazione | `"rotta": true` nella sua voce di `stato.json` |
| Tutto | togliere le due voci da `settings.json`, **poi** `launchctl bootout gui/$(id -u)/it.contextflow.passante` |

L'ordine conta. Se il proxy si ferma mentre `settings.json` lo indica ancora, le sessioni nuove non raggiungono
l'API. Quelle già aperte restano legate al proxy finché non si chiudono.

## Windows

Provato l'11 dicembre 2026 su Windows 10 Pro 21H2, build 19044 (macchina virtuale), con Git for Windows 2.56,
OpenSSL 4.1, Python 3.12, Rust 1.100 e Claude Code 2.1.345 (CLI). I comandi `sh` vanno lanciati da Git Bash.

| Passo | Esito |
|---|---|
| `cargo build --release`, `cargo test` | verdi (29 prove) |
| `prova_nucleo.py`, `prova_servizio_fold.py`, `prova_ritento.py`, `servizio.sh` | verdi |
| `equivalenza.sh --semi 400` | verde: 400 scenari, 16.000 passi, stessi byte del fold Python |
| `sh proxy/crea-certificati.sh` | CA e certificato validi (`openssl verify`) |
| `passante.exe 47839 <log> <ca> fold`, poi `/context-flow/salute` | `ok` |
| `/api/hello` attraverso il proxy, con la CA locale | 200, certificato emesso dalla CA locale |
| `claude -p` con `HTTPS_PROXY` e `NODE_EXTRA_CA_CERTS` solo per quel comando | risposta corretta in 7 s; `/v1/messages` nel log con stato 200 |
| `installa-windows.ps1 fold` dal pacchetto della 0.3.1 | installato: attività `Running`, `/salute` e TLS locale sulla 47821 rispondono |
| avvio dell'attività dopo un nuovo accesso a Windows | **non provato** |

Fino alla 0.3.1 il binario Windows è un'applicazione console: l'attività pianificata apre sul desktop una finestra
`passante-rs.exe`, e chiuderla ferma il proxy. Dalla 0.3.2 il binario non ha una console propria e non apre
finestre. Lanciato da un terminale, scrive gli errori di avvio nella console di chi lo lancia.

Prova a mano, da Git Bash, senza toccare `settings.json`:

```bash
proxy-rs/target/release/passante.exe 47839 "$TEMP/cf-log" ~/.claude/context-flow/ca fold &
curl http://127.0.0.1:47839/context-flow/salute
HTTPS_PROXY=http://127.0.0.1:47839 NODE_EXTRA_CA_CERTS="$(cygpath -w ~/.claude/context-flow/ca/ca.pem)" \
  claude -p "rispondi solo ok"
```

Differenze rispetto a macOS:

- Il curl di Windows e quello di Git Bash usano Schannel, che chiede lo stato di revoca del certificato. La CA
  locale non lo pubblica: per provare il TLS del proxy con curl serve `--ssl-no-revoke`, oltre a
  `--proxy-header 'User-Agent:' -H 'User-Agent:'` (con uno User-Agent il proxy apre un tunnel cieco). Node, e
  quindi Claude Code, non controlla la revoca.
- Il log non riporta il programma che ha aperto la connessione: `client` si ricava solo su macOS.
- Le cartelle di stato non ricevono i permessi 700: ereditano quelli del profilo utente.
- I percorsi nelle note del fold usano `\`, come `os.path.join` di Python su Windows.
- Il proxy non imposta `SO_REUSEADDR`: su Windows permetterebbe a una seconda istanza di ascoltare sulla stessa
  porta senza errori. Dalla 0.3.2 la seconda istanza esce con l'errore 10048. Il riavvio con connessioni in
  `TIME_WAIT` funziona anche senza.
- Quando `claude -p` termina, i tunnel ciechi ancora aperti (per esempio verso `mcp-proxy.anthropic.com`, uno per
  connettore MCP) finiscono nel log con `ConnectionResetError`. Un client che chiude in modo ordinato non lascia
  errori.

Memoria del proxy Rust con `proxy-rs/prove/carico.py rust 47839` (corpi da 1, 5, 10 e 15 MB, poi 8 da 5 MB in
parallelo, API finta locale):

| | working set | memoria privata |
|---|---|---|
| a riposo | 4,3 MB | 1,1 MB |
| picco | 61,4 MB | 62,6 MB |
| dopo il carico | 11,7 MB | 6,6 MB |

`Get-Process` su un proxy a riposo riporta gli stessi valori: `WorkingSet64` 4,3 MB, `PrivateMemorySize64`
1,1 MB. Tempi: 0,08 s per 1 MB, 0,79 s per 15 MB, 1,86 s per gli 8 corpi in parallelo.

## Dopo la disinstallazione

Gli originali in `~/.claude/context-flow/fold/` non si cancellano mai da soli. Le conversazioni piegate li
citano nelle note e il modello potrebbe ancora chiederli.
