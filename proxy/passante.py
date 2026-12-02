"""Proxy passante di context-flow: inoltra a api.anthropic.com senza modificare nulla.

Uso: python3 passante.py [porta] [cartella_log] [cartella_certificati] [modulo_di_prova]
Il quarto argomento carica un modulo che vede il corpo delle richieste: ombra.py misura senza modificare
(in servizio), prova_fold.py riscrive (solo istanze di prova). Senza, il corpo non viene nemmeno letto.
Si usa come HTTPS_PROXY: apre il TLS solo di api.anthropic.com (certificato locale, vedi crea-certificati.sh)
e per ogni altro host fa da tunnel cieco. Senza certificato è un tunnel cieco per tutti.
Registra per ogni richiesta solo forma, tempi e usage: mai intestazioni di autorizzazione, mai testo.
"""
import collections, gzip, http.client, http.server, json, os, re, select, socket, ssl, subprocess, sys, threading, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47821
LOGDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/.claude/context-flow/log")
CERTS = sys.argv[3] if len(sys.argv) > 3 else os.path.expanduser("~/.claude/context-flow/ca")
UPSTREAM = "api.anthropic.com"
HOP = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding", "keep-alive", "expect",
       "proxy-connection", "proxy-authorization"}
IDLE, LOCK = collections.deque(), threading.Lock()  # connessioni all'API pronte al riuso: (connessione, ora)
RIUSO = 90  # secondi in cui una connessione all'API ferma resta buona (prima 20: troppe aperture nuove)
CONNETTI = 15  # secondi per aprire una connessione all'API
ADDR = []  # ultimo indirizzo risolto dell'API, per quando il DNS cade (Tailscale)
NAMES = {}  # pid -> eseguibili del client e di suo padre, letti una volta sola per processo
TLS = None
if os.path.exists(os.path.join(CERTS, "leaf.pem")):
    TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    TLS.load_cert_chain(os.path.join(CERTS, "leaf.pem"), os.path.join(CERTS, "leaf.key"))
    TLS.set_alpn_protocols(["http/1.1"])
PIEGA = None  # modulo facoltativo che vede il corpo delle richieste (quarto argomento): ombra.py o prova_fold.py
if len(sys.argv) > 4:
    import importlib.util
    _spec = importlib.util.spec_from_file_location("piega", sys.argv[4])
    PIEGA = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(PIEGA)


def log(rec):
    with LOCK, open(os.path.join(LOGDIR, time.strftime("passante-%Y%m%d.jsonl")), "a") as f:
        f.write(json.dumps(rec) + "\n")


def peer_pid(port):
    """Processo che ha aperto la connessione locale da questa porta (netstat, circa 4 ms)."""
    try:
        out = subprocess.run(["/usr/sbin/netstat", "-anv", "-p", "tcp"], capture_output=True, text=True, timeout=2)
        for line in out.stdout.splitlines():
            f = line.split()
            if len(f) > 10 and f[3] == f"127.0.0.1.{port}" and f[4] == f"127.0.0.1.{PORT}":
                return int(f[10])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def who(pid):
    """Eseguibile del processo e di suo padre. Mai gli argomenti: possono contenere testo dell'utente."""
    names = []
    try:
        for _ in range(2):
            out = subprocess.run(["/bin/ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
            pid, name = out.stdout.split(None, 1)
            names.append(name.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return names


def relay(a, b):
    """Inoltra i byte nei due sensi finché uno chiude o per un'ora non passa nulla. Ritorna i byte passati."""
    other, n = {a: b, b: a}, 0
    try:
        while True:
            ready = [s for s in other if getattr(s, "pending", int)()] or select.select(list(other), [], [], 3600)[0]
            if not ready:
                return n
            for s in ready:
                data = s.recv(65536)
                if not data:
                    return n
                other[s].sendall(data)
                n += len(data)
    except OSError:
        return n


def apri(addr, timeout=None, source_address=None, **kw):
    """Come socket.create_connection, ma se il DNS non risponde usa l'ultimo indirizzo buono.
    Il certificato si controlla comunque sul nome dell'API: un indirizzo vecchio sbagliato fallisce, non inganna.
    La connessione ha 15 s per aprirsi (con la rete giù fallisce presto); poi vale il timeout di lettura."""
    try:
        s = socket.create_connection(addr, CONNETTI, source_address, **kw)
        ADDR[:] = [s.getpeername()[0]]
    except socket.gaierror:
        if not ADDR:
            raise
        s = socket.create_connection((ADDR[0], addr[1]), CONNETTI, source_address, **kw)
    s.settimeout(timeout)
    return s


def nuova():
    conn = http.client.HTTPSConnection(UPSTREAM, timeout=900)
    conn._create_connection = apri
    return conn


def scalda():
    """Apre in anticipo una connessione all'API mentre Claude Code fa il suo TLS col proxy."""
    try:
        conn = nuova()
        conn.connect()
        IDLE.append((conn, time.time()))
    except OSError:
        pass


def upstream(method, path, body, headers):
    """Invia all'API. Riusa una connessione recente; se quella è morta riprova con un'altra.

    Una richiesta già spedita non si rimanda mai da qui, salvo GET e HEAD: arriverebbe all'API due volte
    (è successo: la seconda copia di un `continue` riceve 400). In quel caso il client riceve 502 e decide lui.
    Ritorna anche i tentativi falliti (fase ed errore), che finiscono nel log.
    """
    failed = []
    while True:
        try:
            conn, parked = IDLE.pop()
        except IndexError:
            conn, parked = None, 0
        # scaduta, oppure l'API l'ha già chiusa (un socket fermo che diventa leggibile è una chiusura)
        if conn and (time.time() - parked > RIUSO or conn.sock is None or select.select([conn.sock], [], [], 0)[0]):
            conn.close()
            continue
        reused = conn is not None
        conn = conn or nuova()
        phase = "invio"
        try:
            conn.request(method, path, body=body, headers=headers)
            phase = "risposta"
            return conn, conn.getresponse(), reused, failed
        except (http.client.HTTPException, OSError) as e:
            conn.close()
            if not reused or (phase == "risposta" and method not in ("GET", "HEAD")):
                raise
            failed.append(f"{phase}:{type(e).__name__}")


def describe(rec, raw, headers, text):
    """Forma della richiesta e usage della risposta, per le misure. Nessun contenuto."""
    rec["usage"] = (re.findall(r'"usage":(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})', text) or [None])[-1]
    rec["stop_reason"] = (re.findall(r'"stop_reason":"(\w+)"', text) or [None])[-1]
    if (rec.get("status") or 0) >= 400:  # tipo e messaggio dell'errore dell'API: parole dell'API, non dell'utente
        kind = re.search(r'"error":\{.*?"type":"(\w+)"', text)
        msg = re.search(r'"message":"((?:[^"\\]|\\.){0,200})', text)
        rec["api_error"] = [kind and kind.group(1), msg and msg.group(1)]
    if not rec["path"].startswith("/v1/messages"):
        return
    body = json.loads(gzip.decompress(raw) if headers.get("content-encoding") == "gzip" else raw)
    msgs = body.get("messages") or []
    rec.update(model=body.get("model"), n_messages=len(msgs), n_tools=len(body.get("tools") or []),
               thread=body.get("thread"), thinking=body.get("thinking"), keys=sorted(body),
               context_management=body.get("context_management"), betas=headers.get("anthropic-beta"))


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # serve per rispondere a pezzi (chunked) dentro il TLS

    def do_CONNECT(self):
        host, _, port = self.path.rpartition(":")
        self.close_connection, opened = True, False
        rec = {"t": round(time.time(), 3), "method": "CONNECT", "host": host, "ua": self.headers.get("user-agent"),
               "pc": self.headers.get("proxy-connection")}
        # Il TLS si apre solo a Claude Code, che si fida della CA locale: apre il tunnel con Proxy-Connection
        # e senza User-Agent. Gli altri client (curl, git, Python) non conoscono la CA: tunnel intatto.
        # Limite noto: un altro programma Bun ha la stessa forma e fallirebbe sul certificato.
        mine = rec["pc"] is not None and not rec["ua"]
        try:
            if host == UPSTREAM and TLS and mine:  # da qui le richieste arrivano in chiaro a do_POST
                if len(IDLE) < 2:
                    threading.Thread(target=scalda, daemon=True).start()
                pid = peer_pid(self.client_address[1])
                if pid not in NAMES:  # ora, perché un client che rifiuta il certificato esce subito
                    NAMES.clear() if len(NAMES) > 2000 else None
                    NAMES[pid] = who(pid) if pid else []
                self.connection.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                opened = True
                try:
                    self.connection = TLS.wrap_socket(self.connection, server_side=True)
                except OSError:  # il client non si fida del certificato, o ha rinunciato: si annota chi era
                    rec.update(pid=pid, client=NAMES[pid])
                    raise
                self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb")
                self.connection.settimeout(600)  # connessione tenuta viva: ferma da 10 minuti, si chiude
                self.close_connection = False
                return
            up = socket.create_connection((host.strip("[]"), int(port)), timeout=30)
            up.settimeout(None)
            self.connection.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            opened = True
            rec["bytes"] = relay(self.connection, up)
            up.close()
        except (OSError, ValueError) as e:
            rec["error"] = type(e).__name__
            if not opened:
                self.send_error(502, "context-flow: host non raggiungibile")
        rec["dur"] = round(time.time() - rec["t"], 3)
        log(rec)

    def body(self):
        if "chunked" not in (self.headers.get("transfer-encoding") or "").lower():
            return self.rfile.read(int(self.headers.get("content-length") or 0))
        parts = []
        while size := int(self.rfile.readline().split(b";")[0].strip() or b"0", 16):
            parts.append(self.rfile.read(size))
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass  # eventuali intestazioni di coda
        return b"".join(parts)

    def upgrade(self, raw):
        """WebSocket e simili: dopo le intestazioni non è più HTTP, quindi i byte passano così come sono."""
        up = ssl.create_default_context().wrap_socket(socket.create_connection((UPSTREAM, 443), timeout=CONNETTI),
                                                      server_hostname=UPSTREAM)
        up.settimeout(None)
        head = f"{self.command} {self.path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in self.headers.items())
        up.sendall(head.encode("latin1") + b"\r\n" + raw)
        n = relay(self.connection, up)
        up.close()
        return n

    def do_POST(self):
        if self.path == "/context-flow/salute":
            return self.send_error(200, "ok")
        t0 = time.time()
        raw = self.body()
        rec = {"t": round(t0, 3), "method": self.command, "path": self.path.split("?")[0],
               "session": self.headers.get("x-claude-code-session-id"), "bytes": len(raw),
               "tls": isinstance(self.connection, ssl.SSLSocket)}
        seen = b""
        try:
            if self.headers.get("upgrade"):
                self.close_connection = True
                rec["relayed"] = self.upgrade(raw)
                rec["dur"] = round(time.time() - t0, 3)
                return log(rec)
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            hdrs["Accept-Encoding"] = "identity"
            sent, originali = raw, hdrs
            if PIEGA:  # il modulo vede solo il corpo; se sbaglia parte l'originale
                try:
                    tf = time.time()
                    new = PIEGA.richiesta(rec, gzip.decompress(raw) if self.headers.get("content-encoding") == "gzip" else raw)
                    if new is not None:
                        sent, hdrs = new, {k: v for k, v in hdrs.items() if k.lower() != "content-encoding"}
                except Exception as e:
                    rec["fold_error"] = f"{type(e).__name__}: {e}"[:200]
                rec["t_fold"] = round(time.time() - tf, 3)
            conn, r, rec["reused"], failed = upstream(self.command, self.path, sent or None, hdrs)
            if failed:
                rec["retried"] = failed
            if sent is not raw and r.status == 400:
                # L'API ha rifiutato la richiesta modificata: riparte l'originale e il client non se ne accorge.
                # Se l'originale passa, la colpa era della modifica: il modulo smette di piegare quella conversazione.
                try:
                    rec["fold_rifiuto"] = str((json.loads(r.read(20000)).get("error") or {}).get("message", ""))[:200]
                except Exception:
                    rec["fold_rifiuto"] = ""
                conn.close()
                alt = None  # una forma meno spinta della stessa richiesta, se il modulo ne ha una
                try:
                    alt = PIEGA.riserva(rec) if hasattr(PIEGA, "riserva") else None
                    if alt is not None:
                        conn, r, rec["reused"], failed = upstream(self.command, self.path, alt, hdrs)
                        if r.status != 400:
                            rec["fold_riserva"] = True
                            PIEGA.rifiutata(rec, 2)
                        else:
                            conn.close()
                except Exception as e:
                    rec["fold_error"] = f"{type(e).__name__}: {e}"[:200]
                if not rec.get("fold_riserva"):
                    conn, r, rec["reused"], failed = upstream(self.command, self.path, raw or None, originali)
                    if r.status != 400 and hasattr(PIEGA, "rifiutata"):
                        try:
                            PIEGA.rifiutata(rec)
                        except Exception as e:
                            rec["fold_error"] = f"{type(e).__name__}: {e}"[:200]
        except Exception as e:
            rec.update(status=502, error=type(e).__name__)
            self.close_connection = True
            self.send_error(502, "context-flow: API non raggiungibile")
        else:
            rec.update(status=r.status, ttfb=round(time.time() - t0, 3))
            length = r.getheader("content-length")
            chunked = length is None and self.command != "HEAD" and r.status not in (204, 304)
            try:
                self.send_response_only(r.status, r.reason)
                for k, v in r.getheaders():
                    if k.lower() not in HOP:
                        self.send_header(k, v)
                if length is not None:
                    self.send_header("Content-Length", length)
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                mandati = 0
                while chunk := r.read1(65536):
                    mandati += len(chunk)
                    self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk) if chunked else chunk)
                    self.wfile.flush()
                    seen = seen + chunk if len(seen) < 4000 else seen[:4000] + (seen[4000:] + chunk)[-4000:]
                    if PIEGA:
                        PIEGA.risposta(rec, chunk)
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")
                elif length is not None and mandati != int(length) and self.command != "HEAD":
                    self.close_connection = True  # corpo troncato dall'API: solo la chiusura lo dice al client
                # Il corpo è finito: va chiusa la risposta, altrimenti dopo una risposta con Content-Length
                # http.client spedisce la richiesta successiva e solo dopo rifiuta di leggerne la risposta.
                r.close()
                IDLE.append((conn, time.time())) if not r.will_close else conn.close()
            except (OSError, http.client.HTTPException):  # stop del client o taglio dell'API: chiudere ferma la generazione
                conn.close()
                self.close_connection = True
                rec["aborted"] = True
        rec["dur"] = round(time.time() - t0, 3)
        try:
            describe(rec, raw, self.headers, seen.decode("utf-8", "ignore"))
        except Exception as e:
            rec["describe_error"] = type(e).__name__
        log(rec)

    do_GET = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_POST

    def handle(self):
        try:
            super().handle()
        except OSError:
            pass  # il client ha chiuso mentre gli si scriveva

    def finish(self):
        try:
            super().finish()
        except OSError:
            pass
        self.connection.close()  # il socket TLS non è quello che il server chiude da sé

    def log_message(self, *a):
        pass


os.makedirs(LOGDIR, exist_ok=True)
http.server.ThreadingHTTPServer.daemon_threads = True
http.server.ThreadingHTTPServer.request_queue_size = 128
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
