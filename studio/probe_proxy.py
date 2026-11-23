"""Proxy-sonda locale: inoltra a api.anthropic.com e registra solo la FORMA delle richieste.

Uso: python3 studio/probe_proxy.py [porta] [file_log.jsonl]
Non registra mai i valori delle intestazioni (solo i nomi, più anthropic-beta) né il testo dei messaggi.
PROBE_EDIT=1 modifica il primo tool_result vecchio (prova del controllo sui thinking);
PROBE_DROP=1 aggiunge block_binding.prefix_mismatch_behavior=drop_block; PROBE_BETA=<nomi> aggiunge beta.
PROBE_STRIP=1 toglie in modo stabile i thinking nati prima della modifica.
PROBE_DRY=1 non contatta l'API: risponde con un messaggio finto (prove di forma a costo zero).
"""
import http.client, http.server, json, os, re, sys, time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
LOG = sys.argv[2] if len(sys.argv) > 2 else "/tmp/cf-probe.jsonl"
UPSTREAM = "api.anthropic.com"
HOP = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding"}


def shape(body):
    msgs = body.get("messages") or []
    blocks = [b for m in msgs if isinstance(m.get("content"), list) for b in m["content"] if isinstance(b, dict)]
    return {
        "keys": sorted(body), "model": body.get("model"), "thread": body.get("thread"),
        "thinking": body.get("thinking"), "context_management": body.get("context_management"),
        "n_messages": len(msgs), "roles": "".join((m.get("role") or "?")[0] for m in msgs)[-40:],
        "n_thinking": sum(b.get("type") in ("thinking", "redacted_thinking") for b in blocks),
        "n_tool_result": sum(b.get("type") == "tool_result" for b in blocks),
        "msg_cache_control": sum("cache_control" in b for b in blocks),
        "has_system": "system" in body, "n_tools": len(body.get("tools") or []),
        "n_defer": sum(bool(t.get("defer_loading")) for t in body.get("tools") or []),
        "tool_search": [t.get("name") for t in body.get("tools") or [] if "search" in str(t.get("name", "")).lower()][:3],
        "tools_chars": len(json.dumps(body.get("tools") or [])), "system_chars": len(json.dumps(body.get("system") or "")),
        "messages_chars": len(json.dumps(msgs)),
        "last_head": json.dumps(msgs[-1].get("content"))[:160] if msgs and os.environ.get("PROBE_DRY") else None,
        "msg_sizes": [len(json.dumps(m.get("content"))) for m in msgs][-12:],
    }


def dry(handler, body):
    """PROBE_DRY=1: risponde da solo con un messaggio finto, senza contattare l'API (costo zero).
    PROBE_DRY_USAGE=<n> dichiara n token di input; PROBE_DRY_TOOL=1 chiede una volta `echo uno` a Bash."""
    blocks = [b for m in body.get("messages") or [] if isinstance(m.get("content"), list) for b in m["content"]]
    use_tool = os.environ.get("PROBE_DRY_TOOL") and body.get("tools") and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks)
    usage = {"input_tokens": int(os.environ.get("PROBE_DRY_USAGE") or 1), "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0, "output_tokens": 1}
    ev = [("message_start", {"type": "message_start", "message": {"id": "msg_dry", "type": "message", "role": "assistant",
           "model": "dry", "content": [], "stop_reason": None, "stop_sequence": None,
           "usage": usage}}),
          ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
          ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}}),
          ("content_block_stop", {"type": "content_block_stop", "index": 0}),
          ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
           "usage": {"output_tokens": 1}}),
          ("message_stop", {"type": "message_stop"})]
    if use_tool:
        ev[1][1]["content_block"] = {"type": "tool_use", "id": "toolu_dry1", "name": "Bash", "input": {}}
        ev[2][1]["delta"] = {"type": "input_json_delta", "partial_json": json.dumps({"command": "echo uno"})}
        ev[4][1]["delta"]["stop_reason"] = "tool_use"
    out = "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in ev).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(out)


STRIP_UPTO = {}


def edit(body, session=""):
    """Cambia un tool_result già inviato, lasciando intatta la coda: simula un fold."""
    note = {}
    msgs = body.get("messages") or []
    if os.environ.get("PROBE_EDIT") and len(msgs) >= 4:
        for i, m in enumerate(msgs[:-2]):
            for b in m["content"] if isinstance(m.get("content"), list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result" and "edited" not in note:
                    b["content"] = "[fold di prova]"
                    note["edited"] = i
    if os.environ.get("PROBE_STRIP") and "edited" in note:
        n = STRIP_UPTO.setdefault(session, len(msgs))  # confine fissato alla prima modifica, poi sempre uguale
        for m in msgs[:n]:
            if m.get("role") == "assistant" and isinstance(m.get("content"), list):
                m["content"] = [b for b in m["content"] if b.get("type") not in ("thinking", "redacted_thinking")]
        note["stripped_upto"] = n
    if os.environ.get("PROBE_DROP") and isinstance(body.get("thinking"), dict):
        body["thinking"]["block_binding"] = {"prefix_mismatch_behavior": "drop_block"}
        note["drop_block"] = True
    return note


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        rec = {"t": time.time(), "method": self.command, "path": self.path.split("?")[0],
               "header_names": sorted(k.lower() for k in self.headers),
               "anthropic_beta": self.headers.get("anthropic-beta")}
        try:
            body = json.loads(raw)
            rec["req"] = shape(body)
            if self.path.startswith("/v1/messages") and "count_tokens" not in self.path:
                rec["probe"] = edit(body, self.headers.get("x-claude-code-session-id") or "")
                if rec["probe"]:
                    raw = json.dumps(body).encode()
        except Exception:
            rec["req"] = {"bytes": len(raw)}
        if os.environ.get("PROBE_DRY"):
            rec["status"] = "dry"
            if self.command == "POST" and self.path.startswith("/v1/messages"):
                dry(self, body)
            else:
                self.send_response(404)
                self.end_headers()
            with open(LOG, "a") as f:
                f.write(json.dumps(rec) + "\n")
            self.close_connection = True
            return
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        hdrs["Accept-Encoding"] = "identity"
        if os.environ.get("PROBE_BETA") and rec.get("probe"):  # beta aggiunti dal proxy, solo sulle richieste toccate
            key = next((k for k in hdrs if k.lower() == "anthropic-beta"), "anthropic-beta")
            hdrs[key] = ",".join(filter(None, [hdrs.get(key), os.environ["PROBE_BETA"]]))
        up = http.client.HTTPSConnection(UPSTREAM, timeout=600)
        up.request(self.command, self.path, body=raw or None, headers=hdrs)
        r = up.getresponse()
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        seen = b""
        while chunk := r.read1(65536):
            self.wfile.write(chunk)
            self.wfile.flush()
            seen = (seen + chunk)[-400000:]
        text = seen.decode("utf-8", "ignore")
        rec["status"] = r.status
        rec["usage"] = re.findall(r'"usage":(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})', text)[-1:]
        rec["input_transformations"] = re.findall(r'"input_transformations":(\[[^\]]*\])', text)[:1]
        if r.status >= 400:
            rec["error"] = text[:600]
        with open(LOG, "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.close_connection = True

    do_GET = do_POST

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
