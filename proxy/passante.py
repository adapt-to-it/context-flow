"""Proxy passante di context-flow: inoltra a api.anthropic.com senza modificare nulla.

Uso: python3 passante.py [porta] [cartella_log] [cartella_certificati]
Si usa come HTTPS_PROXY: apre il TLS solo di api.anthropic.com (certificato locale, vedi crea-certificati.sh)
e per ogni altro host fa da tunnel cieco. Senza certificato è un tunnel cieco per tutti.
Registra per ogni richiesta solo forma, tempi e usage: mai intestazioni di autorizzazione, mai testo.
"""
import collections, gzip, http.client, http.server, json, os, re, select, socket, ssl, sys, threading, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47821
LOGDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/.claude/context-flow/log")
CERTS = sys.argv[3] if len(sys.argv) > 3 else os.path.expanduser("~/.claude/context-flow/ca")
UPSTREAM = "api.anthropic.com"
HOP = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding", "keep-alive", "expect",
       "proxy-connection", "proxy-authorization"}
IDLE, LOCK = collections.deque(), threading.Lock()  # connessioni all'API pronte al riuso: (connessione, ora)
TLS = None
if os.path.exists(os.path.join(CERTS, "leaf.pem")):
    TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    TLS.load_cert_chain(os.path.join(CERTS, "leaf.pem"), os.path.join(CERTS, "leaf.key"))
    TLS.set_alpn_protocols(["http/1.1"])


def log(rec):
    with LOCK, open(os.path.join(LOGDIR, time.strftime("passante-%Y%m%d.jsonl")), "a") as f:
        f.write(json.dumps(rec) + "\n")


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


def upstream(method, path, body, headers):
    """Invia all'API. Riusa una connessione recente; se quella è morta riprova una volta con una nuova."""
    while True:
        try:
            conn, parked = IDLE.pop()
        except IndexError:
            conn, parked = None, 0
        if conn and time.time() - parked > 20:
            conn.close()
            continue
        reused = conn is not None
        conn = conn or http.client.HTTPSConnection(UPSTREAM, timeout=900)
        try:
            conn.request(method, path, body=body, headers=headers)
            return conn, conn.getresponse(), reused
        except (http.client.HTTPException, OSError):
            conn.close()
            if not reused:
                raise


def describe(rec, raw, headers, text):
    """Forma della richiesta e usage della risposta, per le misure. Nessun contenuto."""
    rec["usage"] = (re.findall(r'"usage":(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})', text) or [None])[-1]
    rec["stop_reason"] = (re.findall(r'"stop_reason":"(\w+)"', text) or [None])[-1]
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
                self.connection.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                opened = True
                self.connection = TLS.wrap_socket(self.connection, server_side=True)
                self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb")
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
        up = ssl.create_default_context().wrap_socket(socket.create_connection((UPSTREAM, 443), timeout=30),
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
        self.close_connection = True
        raw = self.body()
        rec = {"t": round(t0, 3), "method": self.command, "path": self.path.split("?")[0],
               "session": self.headers.get("x-claude-code-session-id"), "bytes": len(raw),
               "tls": isinstance(self.connection, ssl.SSLSocket)}
        seen = b""
        try:
            if self.headers.get("upgrade"):
                rec["relayed"] = self.upgrade(raw)
                rec["dur"] = round(time.time() - t0, 3)
                return log(rec)
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            hdrs["Accept-Encoding"] = "identity"
            conn, r, rec["reused"] = upstream(self.command, self.path, raw or None, hdrs)
        except Exception as e:
            rec.update(status=502, error=type(e).__name__)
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
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := r.read1(65536):
                    self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk) if chunked else chunk)
                    self.wfile.flush()
                    seen = seen + chunk if len(seen) < 4000 else seen[:4000] + (seen[4000:] + chunk)[-4000:]
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")
                IDLE.append((conn, time.time())) if not r.will_close else conn.close()
            except (OSError, http.client.HTTPException):  # stop del client o taglio dell'API: chiudere ferma la generazione
                conn.close()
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
