"""Misura di memoria del passante (Rust o Python) con corpi da 1 a 15 MB, contro un'API finta locale.

Uso: python3 proxy-rs/prove/carico.py rust|python [porta]
Su Windows la memoria è il working set e il suo picco (GetProcessMemoryInfo, gli stessi valori di WorkingSet64 e
PeakWorkingSet64 di Get-Process); su macOS RSS campionato con ps e la Physical footprint di vmmap.
Nessuna richiesta esce dal computer: il proxy si connette all'API finta (CA di prova in una cartella temporanea), lo
stato del fold va in una BASE temporanea. Il proxy in servizio sulla 47821 non si tocca.
"""
import json, os, socket, ssl, subprocess, sys, tempfile, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

QUI = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(QUI))
CA_LOCALE = os.path.expanduser("~/.claude/context-flow/ca")  # certificati del proxy: solo letti
quale = sys.argv[1]
PORTA = int(sys.argv[2]) if len(sys.argv) > 2 else 47831
T = tempfile.mkdtemp(prefix="cf-carico-")
WINDOWS = os.name == "nt"


def sh(*a):
    subprocess.run(a, check=True, capture_output=True)


# CA e certificato di prova per l'API finta
sh("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "2",
   "-subj", "/CN=cf prova", "-keyout", T + "/ca.key", "-out", T + "/ca.pem",
   "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign")
sh("openssl", "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-subj", "/CN=api.anthropic.com",
   "-keyout", T + "/api.key", "-out", T + "/api.csr")
open(T + "/ext", "w").write("subjectAltName=DNS:api.anthropic.com\nextendedKeyUsage=serverAuth\n")
sh("openssl", "x509", "-req", "-in", T + "/api.csr", "-CA", T + "/ca.pem", "-CAkey", T + "/ca.key", "-CAcreateserial",
   "-days", "2", "-extfile", T + "/ext", "-out", T + "/api.pem")


class Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        while n:
            n -= len(self.rfile.read(min(n, 1 << 20)))
        uso = '{"input_tokens":1000,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}'
        corpo = ('event: message_start\ndata: {"type":"message_start","message":{"id":"msg_%s","usage":%s}}\n\n'
                 'event: message_stop\ndata: {"type":"message_stop"}\n\n' % (uuid.uuid4().hex[:20], uso)).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *a):
        pass


api = ThreadingHTTPServer(("127.0.0.1", 0), Api)
ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
ctx.load_cert_chain(T + "/api.pem", T + "/api.key")
api.socket = ctx.wrap_socket(api.socket, server_side=True)
threading.Thread(target=api.serve_forever, daemon=True).start()
PORTA_API = api.server_address[1]

os.makedirs(T + "/base/log")
json.dump({"sessioni": ["*"], "livello2_turno": True}, open(T + "/base/fold.json", "w"))
env = dict(os.environ, CF_FOLD=T + "/base", CF_API_INDIRIZZO="127.0.0.1:%d" % PORTA_API, CF_API_CA=T + "/ca.pem")
env.pop("HTTPS_PROXY", None)
if quale == "rust":
    cmd = [REPO + "/proxy-rs/target/release/passante" + (".exe" if WINDOWS else ""), str(PORTA), T + "/base/log", CA_LOCALE, "fold"]
else:  # il Python in servizio, con api.anthropic.com risolto sull'API finta e la sua CA come radice
    env["SSL_CERT_FILE"] = T + "/ca.pem"
    avvio = ("import socket,runpy,sys,ssl;g=socket.getaddrinfo;d=ssl.create_default_context\n"
             "def c(*a,**k):\n x=d(*a,**k); x.load_verify_locations(%r); return x\n"
             "ssl.create_default_context=c;ssl._create_default_https_context=c\n" % (T + "/ca.pem") +
             "import socket;g=socket.getaddrinfo\n"
             "socket.getaddrinfo=lambda h,p,*a,**k: g('127.0.0.1',%d,*a,**k) if h=='api.anthropic.com' else g(h,p,*a,**k)\n"
             "sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')" % PORTA_API)
    cmd = [sys.executable if WINDOWS else "/usr/bin/python3", "-c", avvio, REPO + "/proxy/passante.py", str(PORTA), T + "/base/log", CA_LOCALE,
           REPO + "/proxy/fold.py"]
proc = subprocess.Popen(cmd, env=env, stderr=open(T + "/err", "w"))
import atexit; atexit.register(proc.terminate)
time.sleep(1.5)
# se la porta è occupata il proxy esce subito, e le richieste andrebbero a chi la occupa
assert proc.poll() is None, "il proxy non è partito: " + open(T + "/err", encoding="utf-8", errors="replace").read()[-500:]


def _memoria_windows():
    # PROCESS_MEMORY_COUNTERS_EX di GetProcessMemoryInfo, in MB
    import ctypes
    from ctypes import wintypes

    class Contatori(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                           "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]
    k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000 | 0x0010, False, proc.pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    c = Contatori()
    c.cb = ctypes.sizeof(c)
    ok = psapi.GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(c), c.cb)
    k32.CloseHandle(wintypes.HANDLE(h))
    assert ok, "GetProcessMemoryInfo"
    mb = lambda x: round(x / 1048576, 1)
    return {"working_set": mb(c.WorkingSetSize), "picco_working_set": mb(c.PeakWorkingSetSize),
            "privata": mb(c.PrivateUsage), "picco_privata": mb(c.PeakPagefileUsage)}


def rss():
    if WINDOWS:
        return _memoria_windows()["working_set"]
    return int(subprocess.run(["ps", "-o", "rss=", "-p", str(proc.pid)], capture_output=True, text=True).stdout or 0) // 1024


def impronta():
    if WINDOWS:
        return _memoria_windows()
    out = subprocess.run(["vmmap", "--summary", str(proc.pid)], capture_output=True, text=True).stdout
    return {r.split(":")[0].strip(): r.split(":")[1].strip() for r in out.splitlines() if r.startswith("Physical footprint")}


picco = [0]


def campiona(fine):
    while not fine.is_set():
        picco[0] = max(picco[0], rss())
        time.sleep(0.05)


def corpo(mb, sessione):
    # una cronologia di turni con risultati grandi: il fold li piega (create, a freddo)
    messaggi, i, dim = [{"role": "user", "content": "inizio"}], 0, 0
    while dim < mb * 1_000_000:
        testo = ("riga %d di un risultato lungo di prova " % i) * 400
        messaggi += [{"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_%06d" % i, "name": "Read", "input": {"file_path": "/x"}}]},
                     {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_%06d" % i, "content": testo}]}]
        i, dim = i + 1, dim + len(testo) + 150
    messaggi += [{"role": "assistant", "content": [{"type": "text", "text": "fatto"}]}, {"role": "user", "content": "avanti"}]
    return json.dumps({"model": "claude-opus-5-5", "thread": {"type": "create"}, "system": "prova", "messages": messaggi}).encode()


def manda(b, sessione):
    s = socket.create_connection(("127.0.0.1", PORTA))
    # come Claude Code: Proxy-Connection e niente User-Agent, altrimenti il proxy apre un tunnel cieco verso l'API vera
    s.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\nHost: api.anthropic.com:443\r\nProxy-Connection: Keep-Alive\r\n\r\n")
    assert s.recv(4096).startswith(b"HTTP/1.1 200"), "CONNECT rifiutato"
    cc = ssl.create_default_context(cafile=CA_LOCALE + "/ca.pem")
    cc.verify_flags &= ~ssl.VERIFY_X509_STRICT  # la CA locale non ha le estensioni che il Python 3.13+ pretende
    c = cc.wrap_socket(s, server_hostname="api.anthropic.com")
    c.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: api.anthropic.com\r\ncontent-type: application/json\r\n"
              b"x-claude-code-session-id: %s\r\ncontent-length: %d\r\nconnection: close\r\n\r\n" % (sessione.encode(), len(b)) + b)
    r = b""
    while True:
        x = c.recv(65536)
        if not x:
            break
        r += x
    c.close()
    assert b" 200 " in r.split(b"\r\n")[0], r[:200]
    assert b"msg_" in r, "risposta non dall'API finta"


sessione = str(uuid.uuid4())
riposo = (rss(), impronta())
fine = threading.Event()
threading.Thread(target=campiona, args=(fine,), daemon=True).start()
risultati = []
for mb in (1, 5, 10, 15):
    b = corpo(mb, sessione)
    t = time.time(); manda(b, str(uuid.uuid4())); risultati.append((mb, round(time.time() - t, 2)))
corpi = [corpo(5, sessione) for _ in range(8)]  # otto da 5 MB insieme, come più sessioni attive
t = time.time()
fili = [threading.Thread(target=manda, args=(b, str(uuid.uuid4()))) for b in corpi]
[f.start() for f in fili]; [f.join() for f in fili]
risultati.append(("8x5", round(time.time() - t, 2)))
time.sleep(1)
fine.set()
dopo = (rss(), impronta())
righe = [json.loads(l) for f in os.listdir(T + "/base/log") for l in open(os.path.join(T + "/base/log", f), encoding="utf-8")]
fold = [r.get("fold", {}).get("tolti") for r in righe if r.get("path") == "/v1/messages"]
print(json.dumps({"proxy": quale, "rss_riposo_mb": riposo[0], "impronta_riposo": riposo[1], "rss_picco_mb": picco[0],
                  "rss_dopo_mb": dopo[0], "impronta_dopo": dopo[1], "secondi": risultati, "fold_tolti": fold,
                  "errori": [r.get("error") or r.get("fold_error") for r in righe if r.get("error") or r.get("fold_error")]}, indent=1))
proc.terminate()
api.shutdown()
