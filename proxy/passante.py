"""Proxy passante di context-flow: inoltra a api.anthropic.com senza modificare nulla.

Uso: python3 passante.py [porta] [cartella_log]
Registra per ogni richiesta solo forma, tempi e usage: mai intestazioni di autorizzazione, mai testo.
"""
import collections, http.client, http.server, json, os, re, sys, threading, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47821
LOGDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/.claude/context-flow/log")
UPSTREAM = "api.anthropic.com"
HOP = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding", "keep-alive"}
IDLE, LOCK = collections.deque(), threading.Lock()  # connessioni all'API pronte al riuso: (connessione, ora)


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
    body = json.loads(raw)
    msgs = body.get("messages") or []
    rec.update(model=body.get("model"), n_messages=len(msgs), n_tools=len(body.get("tools") or []),
               thread=body.get("thread"), thinking=body.get("thinking"), keys=sorted(body),
               context_management=body.get("context_management"), betas=headers.get("anthropic-beta"))


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path == "/context-flow/salute":
            return self.send_error(200, "ok")
        t0 = time.time()
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        hdrs["Accept-Encoding"] = "identity"
        rec = {"t": round(t0, 3), "method": self.command, "path": self.path.split("?")[0],
               "session": self.headers.get("x-claude-code-session-id"), "bytes": len(raw)}
        seen = b""
        try:
            conn, r, rec["reused"] = upstream(self.command, self.path, raw or None, hdrs)
        except Exception as e:
            rec.update(status=502, error=type(e).__name__)
            self.send_error(502, "context-flow: API non raggiungibile")
        else:
            rec.update(status=r.status, ttfb=round(time.time() - t0, 3))
            try:
                self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in HOP:
                        self.send_header(k, v)
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := r.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    seen = seen + chunk if len(seen) < 4000 else seen[:4000] + (seen[4000:] + chunk)[-4000:]
                IDLE.append((conn, time.time())) if not r.will_close else conn.close()
            except OSError:  # il client ha chiuso (stop) o l'API ha tagliato: chiudere ferma la generazione
                conn.close()
                rec["aborted"] = True
        rec["dur"] = round(time.time() - t0, 3)
        try:
            describe(rec, raw, self.headers, seen.decode("utf-8", "ignore"))
        except Exception as e:
            rec["describe_error"] = type(e).__name__
        with LOCK, open(os.path.join(LOGDIR, time.strftime("passante-%Y%m%d.jsonl")), "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.close_connection = True

    do_GET = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_POST

    def log_message(self, *a):
        pass


os.makedirs(LOGDIR, exist_ok=True)
http.server.ThreadingHTTPServer.daemon_threads = True
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
