# context-flow

A local proxy for Claude Code that **folds** the conversation instead of summarizing it: tool results, thinking
blocks and old turns are replaced by a short line with the path of the original, which stays on disk and which the
model can read back with `Read`. The context stays below the compaction threshold and the API cache keeps working,
because the fold is reproducible byte for byte.

Claude Code knows nothing about it: its local history stays intact, nothing shows up in the app, no hooks. The
proxy only sees Claude Code's requests to `api.anthropic.com`; everything else goes through a blind tunnel.

Status (December 2026): in service on a Mac since late November. Between December 1 and 4 it avoided about 58
compactions in main sessions; since December 3 there have been none. Since December 4 the service runs on the
Rust binary; the Python prototype remains as the reference.

> Personal, experimental project. It depends on how Claude Code talks to the API (`thread` `create`/`continue`,
> shape of the `CONNECT`): a new client version can make it blind.

> **Tested on macOS only.** The binary also builds for Linux and Windows and each release publishes packages for
> them, each with its own install script, but nobody has ever run it with Claude Code on those systems: consider
> it untested, and if you try it, please open an issue telling how it went.

The documentation in `docs/` and the code comments are in Italian.

## How it works, in short

1. Claude Code uses the proxy as `HTTPS_PROXY` and trusts a local CA (`NODE_EXTRA_CA_CERTS`) that can only sign
   for `api.anthropic.com`.
2. The proxy terminates TLS only for Claude Code. On requests that carry the whole history (`create`) it applies
   the fold up to a **frontier**; afterwards, the `continue` requests build on the folded version.
3. The frontier only moves when it pays off: cold (after an hour of pause the cache is already gone), at the start
   of a turn, or warm above a high threshold. If a long turn sends no `create`, the proxy spoils the id of a
   `continue` and the API answers 404: Claude Code then sends the whole history again.
4. Three levels: (1) large tool results and inputs, thinking, repeated reminders; (2) closed turns reduced to
   question and final answer; (3) old turns archived in a file, one line each.
5. If the API rejects a folded request (400) the proxy resends the original, and from then on that conversation
   passes through untouched.

Details in [docs/architettura.md](docs/architettura.md).

## Installation

Four steps: the local CA, the proxy as a per-user service on port 47821, Claude Code pointed at the proxy, the
fold switched on. Details, a manual trial on another port and uninstalling are in
[docs/installazione.md](docs/installazione.md).

| System | Release package | Service | Status |
|---|---|---|---|
| macOS (Apple Silicon and Intel) | `context-flow-v<V>-macos.tar.gz` | LaunchAgent, `installa-rs.sh` | tested, in service |
| Linux x86_64 / arm64 (glibc) | `context-flow-v<V>-linux-x86_64.tar.gz`, `-linux-arm64.tar.gz` | systemd user service, `installa-linux.sh` | **untested** |
| Windows x86_64 | `context-flow-v<V>-windows-x86_64.zip` | scheduled task at logon, `installa-windows.ps1` | **untested** |

**1. The binary.** From the [releases](https://github.com/adapt-to-it/context-flow/releases) (unsigned binaries).
On macOS and Linux, with `P` set to `macos`, `linux-x86_64` or `linux-arm64`:

```bash
V=0.2.0 P=macos   # the latest published version and your system
curl -LO "https://github.com/adapt-to-it/context-flow/releases/download/v$V/context-flow-v$V-$P.tar.gz"
tar -xzf "context-flow-v$V-$P.tar.gz" && cd "context-flow-v$V-$P"
```

On Windows, download and extract the `.zip`. On macOS a binary downloaded with `curl` has no Gatekeeper
quarantine; if you downloaded it with a browser: `xattr -d com.apple.quarantine passante`. Alternatively, build
from source (requires Rust): in the repository the scripts live in `proxy/crea-certificati.sh` and in `proxy-rs/`,
and they build the binary with `cargo` when they don't find one next to them.

**2. Local CA and service.** Requires `openssl` (bundled with macOS and almost every Linux; on Windows, the one
that comes with Git Bash).

```bash
sh crea-certificati.sh          # CA in ~/.claude/context-flow/ca, valid only for api.anthropic.com
sh installa-rs.sh fold          # macOS: creates or updates the LaunchAgent and checks the proxy answers
sh installa-linux.sh fold       # Linux: creates or updates the systemd user service and checks it
```

On Windows: `sh crea-certificati.sh` from Git Bash, then from PowerShell
`powershell -ExecutionPolicy Bypass -File installa-windows.ps1 fold`.

**3. Point Claude Code at the proxy.** In `~/.claude/settings.json`, under `env` (absolute path of your home
folder, on Windows `C:/Users/<user>/...`), then open a new session:

```json
"HTTPS_PROXY": "http://127.0.0.1:47821",
"NODE_EXTRA_CA_CERTS": "/Users/<user>/.claude/context-flow/ca/ca.pem"
```

**4. Switch the fold on.** It applies only to the listed sessions; the file is reloaded automatically, no restart
needed:

```bash
echo '{"sessioni": ["*"]}' > ~/.claude/context-flow/fold.json
```

## Usage

Once installed there is nothing to do: new sessions go through the proxy and the fold works on its own. When a
result is folded, the conversation keeps a line with the path of the original, and the model reads it back with
`Read` when it needs it.

| To | Command |
|---|---|
| check the proxy is alive | `curl http://127.0.0.1:47821/context-flow/salute` |
| watch what it does (shape and sizes only, never text) | `tail -f ~/.claude/context-flow/log/passante-$(date +%Y%m%d).jsonl` |
| stop the fold instantly (the proxy stays, requests pass untouched) | `touch ~/.claude/context-flow/fold-spento` |
| switch it back on | `rm ~/.claude/context-flow/fold-spento` |
| try it on one session only, without changing anything | `{"sessioni": ["<id>"], "asciutto": true}` in `fold.json` |
| update to a new release | download it and run your system's install script again |
| remove the proxy from Claude Code | delete the two entries from `settings.json` |

Folded originals stay in `~/.claude/context-flow/fold/<session>/originali/` and are never deleted. The `fold.json`
settings are described in [docs/configurazione.md](docs/configurazione.md).

Differences outside macOS: the log does not record which program opened the connection (the field is optional)
and, on Windows, the state folders don't get 700 permissions but inherit those of the user profile.

## Releases

Every pull request merged into `main` produces a release, if the `version` in `proxy-rs/Cargo.toml` doesn't have
one yet: tag `v<version>`, one package per system (binary, install script, `crea-certificati.sh`, README,
license), each with its `sha256`, and release notes with the pull request title and description plus the list of
commits since the previous release. It can also be started by hand, from Actions → release. Every pull request
first goes through the tests: Rust on macOS, Linux and Windows; Python and equivalence of the two folds on macOS
and Linux.

## What's in the repository

| Folder | Contents |
|---|---|
| `proxy-rs/` | The proxy in service, in Rust (tokio, hyper, rustls, serde_json) |
| `proxy/` | The Python prototype: reference for behavior and for the equivalence tests |
| `studio/` | Measurement and simulation tools on the proxy log and the transcripts |
| `docs/` | Architecture, installation, configuration, files on disk, development (in Italian) |
| `progetto-fold.md` | Project journal: decisions, experiments and measurements, in chronological order (in Italian) |
| `startfromhere.md` | The starting point: what was wanted and the solutions considered (in Italian) |

## Documentation (in Italian)

- [Architecture](docs/architettura.md): proxy, fold, frontier, cache, provoked 404, retry.
- [Installation](docs/installazione.md): certificates, LaunchAgent, switching Python ↔ Rust, uninstalling.
- [Configuration](docs/configurazione.md): `fold.json` entry by entry.
- [Files on disk and log](docs/file-su-disco.md): `stato.json`, `originali/`, the JSONL log.
- [Development and tests](docs/sviluppo.md): tests, equivalence with the Python, memory measurements.

## Privacy

The log contains only shape, sizes, timings and labels: never conversation text, never authorization headers.
Folded originals stay in the user's folder (`~/.claude/context-flow/fold/`, one folder per session with 700
permissions) and are never deleted. The fold code only sees request bodies, never credentials.

## License

MIT: see [LICENSE](LICENSE).
