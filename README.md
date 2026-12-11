<!--
context-flow: Claude Code context compression proxy. Stop Claude Code auto-compact, keep the context window small,
keep prompt caching hot, recover every folded tool result from disk. Rust, local, open source (MIT).
-->

# context-flow — stop Claude Code auto-compaction with a local context-folding proxy

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/adapt-to-it/context-flow)](https://github.com/adapt-to-it/context-flow/releases)
![Rust](https://img.shields.io/badge/built%20with-Rust-orange.svg)
![Tested on macOS](https://img.shields.io/badge/tested%20on-macOS-lightgrey.svg)

**context-flow** is a small local proxy for [Claude Code](https://claude.com/claude-code) that keeps long sessions
alive: instead of letting the conversation hit the context limit and get **auto-compacted** into a lossy summary,
it **folds** old tool results, thinking blocks and finished turns into one-line pointers to files on disk. The
context window stays small and clean, **prompt caching keeps working** (reads and writes), and anything folded can
be read back in milliseconds with `Read`.

No summaries, no lost details, no plugin or hook inside Claude Code: point `HTTPS_PROXY` at it and your sessions
simply stop compacting.

## Results, measured

Numbers from the proxy's own logs and the Claude Code transcripts on the machine where it runs every day (macOS,
Opus and Sonnet sessions, November 23 – December 4, 2026). Before = the week without folding (18,706 requests);
after = folding on every session (24,190 requests, 3.18 billion input tokens).

| | Without context-flow | With context-flow |
|---|---|---|
| Auto-compactions in main sessions | 0.44 per session-day (156 in 352) | **0** since Dec 3 (39 session-days) |
| Compactions avoided, Dec 1–4 | — | **~58** |
| Requests above 300k tokens of context | 13.0% | **2.0%** |
| Requests above 250k tokens | 26.9% | **8.4%** |
| Context per request, median / p90 (Opus) | 195k / 313k tokens | **174k / 244k** tokens |
| Input tokens read from the prompt cache | 97.2% | **96.2%** |
| Time added by the fold, median / p99 | — | **5 ms / 98 ms** |
| Memory of the proxy (Rust) | — | **~18 MB** in service |

- **Fewer tokens in every request.** A folded request carries a median of 426k fewer characters, about **157k
  fewer tokens** (up to ~730k on the largest conversations), estimated at 0.37 tokens per character.
- **The cache survives.** Folding is deterministic byte for byte, so the folded prefix is cached and read back like
  any other: 96% of all input tokens still come from cache reads. The price is a cache write when a conversation
  folds for the first time (writes went from 2.7% to 3.7% of input tokens), paid once per conversation.
- **No waiting for compaction.** An auto-compaction takes a median of 40 seconds (one took 101 s, sending 318k
  uncached tokens). The fold takes 5 ms.
- **Folded data is rarely needed, and always there.** Of ~4,700 folded tool results, 1.4% were read back. Every
  original is kept on disk, never deleted.

## Why context-flow

- **Sessions don't compact anymore.** Auto-compact replaces your conversation with a summary written by the model:
  file contents, error messages, decisions and exact outputs get lost, and the work slows down while it happens.
  context-flow keeps the context below the threshold, so compaction never triggers.
- **A cleaner context.** The window holds the current work, not 300k tokens of old logs, build output and file
  dumps. Less stale noise for the model to trip over in long sessions.
- **Nothing is thrown away.** Each folded item leaves the first 200 characters and a line like
  `[context-flow: risultato piegato, 18431 caratteri in tutto. L'originale intero è nel file …/originali/toolu_….txt]`
  ("folded result, 18,431 characters in total; the full original is in the file …"). The model reads it back with
  `Read` when it needs it, at local-disk speed.
- **Prompt caching, read and write.** Folds only move forward at moments that don't break the cache (cold after an
  hour of pause, at the start of a turn, or above a high threshold), so cached prefixes keep being reused.
- **Fast and light.** Written in Rust (tokio, hyper, rustls): 5 ms median per fold, about 18 MB of memory, no
  runtime to install.
- **Invisible to Claude Code.** Its local history stays intact; nothing changes in the app or the CLI. Everything
  that is not a Claude Code request to `api.anthropic.com` goes through a blind tunnel.
- **Safe by design.** The local CA can only sign for `api.anthropic.com` and its key is destroyed right after use.
  The log holds only shapes, sizes and timings: never conversation text, never authorization headers. If the API
  ever rejects a folded request, the proxy resends the original and leaves that conversation untouched.

> Personal, experimental project. It depends on how Claude Code talks to the API (`thread` `create`/`continue`,
> shape of the `CONNECT`): a new client version can make it blind.

> **In service on macOS only.** On Windows 10 the tests pass, the proxy has run by hand with the Claude Code CLI
> (one request, December 11, 2026) and the 0.3.1 installer registers and starts the scheduled task; start after a
> new logon and daily use are untested. Linux builds
> and has its install script, but nobody has run it with Claude Code. If you try either, please open an issue
> telling how it went.

## How it works

1. Claude Code uses the proxy as `HTTPS_PROXY` and trusts a local CA (`NODE_EXTRA_CA_CERTS`) that can only sign
   for `api.anthropic.com`.
2. The proxy terminates TLS only for Claude Code. On requests that carry the whole history (`create`) it applies
   the fold up to a **frontier**; afterwards, the `continue` requests build on the folded version.
3. The frontier only moves when it pays off: cold (after an hour of pause the cache is already gone), at the start
   of a turn, or warm above a high threshold. If a long turn sends no `create`, the proxy spoils the id of a
   `continue` and the API answers 404: Claude Code then sends the whole history again, and it gets folded.
4. Three levels: (1) large tool results and inputs, thinking, repeated reminders; (2) closed turns reduced to
   question and final answer; (3) old turns archived in a file, one line each.
5. Thresholds scale with each model's context window, so sub-agents on smaller windows are folded too.

Details in [docs/architettura.md](docs/architettura.md) (in Italian, like the rest of `docs/` and the code
comments).

## Installation

Four steps: the local CA, the proxy as a per-user service on port 47821, Claude Code pointed at the proxy, the
fold switched on. Details, a manual trial on another port and uninstalling are in
[docs/installazione.md](docs/installazione.md).

| System | Release package | Service | Status |
|---|---|---|---|
| macOS (Apple Silicon and Intel) | `context-flow-v<V>-macos.tar.gz` | LaunchAgent, `installa-rs.sh` | tested, in service |
| Linux x86_64 / arm64 (glibc) | `context-flow-v<V>-linux-x86_64.tar.gz`, `-linux-arm64.tar.gz` | systemd user service, `installa-linux.sh` | **untested** |
| Windows x86_64 | `context-flow-v<V>-windows-x86_64.zip` | scheduled task at logon, `installa-windows.ps1` | tests, a manual run with the CLI and the installer pass; **start at logon untested** |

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

Once installed there is nothing to do: new sessions go through the proxy and the fold works on its own.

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

## FAQ

**How do I stop Claude Code from auto-compacting?**
You can turn auto-compact off, but then a long session simply hits the context limit. context-flow keeps the
context below the threshold by folding what is no longer needed, so the session keeps going and compaction never
fires: zero compactions in main sessions since December 3, 2026, on the machine it runs on.

**Does it break prompt caching?**
No. The fold is deterministic and only advances at cache-friendly moments: 96.2% of input tokens are still read
from cache. A conversation pays one extra cache write the first time it is folded.

**Does the model lose information?**
Nothing is deleted. Each folded item is replaced by a pointer to the original file, which the model reads back
with `Read` when needed (1.4% of folded results were read back in practice). Compaction, by contrast, replaces the
whole conversation with a summary.

**Does a cleaner context reduce hallucinations?**
That is the intent: long sessions full of stale tool output give the model more irrelevant material to get
confused by, and context-flow keeps that material out of the window. We have not measured hallucination rates;
the measured effects are the ones in the table above.

**Does it slow Claude Code down?**
The fold adds 5 ms at the median (98 ms at p99) on top of an API wait of about one second, and it removes the
40-second pauses of auto-compaction.

**Is it safe to put a TLS proxy in front of Claude Code?**
The proxy runs on `127.0.0.1` only. The local CA is restricted by name constraints to `api.anthropic.com` and its
private key is destroyed after signing the proxy's certificate, so it cannot be used to impersonate any other
site. Credentials pass through untouched and are never logged.

**Which platforms are supported?**
macOS is tested and in daily use. On Windows 10 the tests pass, a manual run with the Claude Code CLI works
and the installer starts the scheduled task; start after a new logon is untested. Up to 0.3.1 the task opens a
console window, and closing it stops the proxy; from 0.3.2 there is no window. Linux builds are published but untested.

## Releases

Every pull request merged into `main` produces a release, if the `version` in `proxy-rs/Cargo.toml` doesn't have
one yet: tag `v<version>`, one package per system (binary, install script, `crea-certificati.sh`, README,
license), each with its `sha256`, and release notes with the pull request title and description plus the list of
commits since the previous release. It can also be started by hand, from Actions → release. Every pull request
first goes through the tests: Rust, Python and equivalence of the two folds on macOS, Linux and Windows.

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

MIT: see [LICENSE](LICENSE). context-flow is an independent project, not affiliated with or endorsed by
Anthropic. Claude and Claude Code are trademarks of Anthropic.
