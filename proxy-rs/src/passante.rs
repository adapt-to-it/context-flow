//! Il proxy HTTPS_PROXY: porta di proxy/passante.py (CONNECT, TLS locale, inoltro, ritento, log JSONL).
use crate::pyjson;
use crate::upstream::{self, Conn, Esito, Upstream};
use crate::{adesso, Piega, Rec};
use bytes::Bytes;
use flate2::read::GzDecoder;
use http_body_util::combinators::UnsyncBoxBody;
use http_body_util::{BodyExt, Full};
use hyper::body::{Body, Frame, Incoming};
use hyper::header::{
    HeaderMap, HeaderName, HeaderValue, ACCEPT_ENCODING, CONNECTION, CONTENT_ENCODING, CONTENT_LENGTH, UPGRADE,
    USER_AGENT,
};
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper::{Method, Request, Response, StatusCode, Version};
use hyper_util::rt::TokioIo;
use regex::Regex;
use rustls_pki_types::{CertificateDer, PrivateKeyDer};
use serde::de::IgnoredAny;
use serde_json::value::RawValue;
use serde_json::{json, Value};
use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap};
use std::convert::Infallible;
use std::io;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::pin::Pin;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::task::{Context, Poll};
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::process::Command;
use tokio::sync::mpsc;
use tokio_rustls::TlsAcceptor;

const UPSTREAM: &str = "api.anthropic.com";
/// intestazioni di tratta (HOP di passante.py): non si inoltrano
const HOP: [&str; 9] = [
    "host",
    "content-length",
    "accept-encoding",
    "connection",
    "transfer-encoding",
    "keep-alive",
    "expect",
    "proxy-connection",
    "proxy-authorization",
];
const CONNETTI_TUNNEL: Duration = Duration::from_secs(30);
const NOMI_MAX: usize = 2000;
const RIFIUTO_MAX: usize = 20000;
/// lunghezza di seen in describe: testa e coda di 4000 byte
const VISTO: usize = 4000;
/// scrittura del log: una alla volta, come LOCK di passante.py
static SCRITTURA: Mutex<()> = Mutex::new(());
static USAGE: OnceLock<Regex> = OnceLock::new();
static STOP: OnceLock<Regex> = OnceLock::new();
static ERR_TIPO: OnceLock<Regex> = OnceLock::new();
static ERR_MSG: OnceLock<Regex> = OnceLock::new();

type Corpo = UnsyncBoxBody<Bytes, io::Error>;
type Pezzo = Result<Frame<Bytes>, io::Error>;

pub struct Config {
    pub porta: u16,
    pub log: PathBuf,
    /// cartella con leaf.pem e leaf.key; senza, tunnel cieco per tutti
    pub certificati: PathBuf,
    pub piega: Option<Arc<dyn Piega>>,
    pub upstream: upstream::Conf,
}

/// Stato condiviso da tutte le connessioni.
struct Stato {
    up: Arc<Upstream>,
    piega: Option<Arc<dyn Piega>>,
    log: PathBuf,
    tls: Option<TlsAcceptor>,
    porta: u16,
    id: AtomicU64,
    /// pid -> eseguibili del client e del padre (letti una volta sola)
    nomi: Mutex<HashMap<u32, Vec<String>>>,
}

impl Stato {
    async fn nomi_di(&self, pid: u32) -> Vec<String> {
        let trovati = blocca(&self.nomi).get(&pid).cloned();
        if let Some(nomi) = trovati {
            return nomi;
        }
        let nomi = chi(pid).await;
        let mut cache = blocca(&self.nomi);
        if cache.len() > NOMI_MAX {
            cache.clear();
        }
        cache.insert(pid, nomi.clone());
        nomi
    }
}

/// Ciò che serve a chiudere il rec di una richiesta: dove scrivere, da quando, corpo e intestazioni della richiesta.
struct Fine {
    log: PathBuf,
    t0: f64,
    raw: Bytes,
    hdr: HeaderMap,
}

/// Serve per sempre sul listener già aperto.
pub async fn servi(conf: Config, listener: TcpListener) -> std::io::Result<()> {
    let tls = carica_tls(&conf.certificati)?;
    let porta = listener.local_addr()?.port();
    let st = Arc::new(Stato {
        up: Upstream::nuovo(conf.upstream),
        piega: conf.piega,
        log: conf.log,
        tls,
        porta,
        id: AtomicU64::new(0),
        nomi: Mutex::new(HashMap::new()),
    });
    loop {
        let (tcp, peer) = match listener.accept().await {
            Ok(c) => c,
            Err(_) => {
                tokio::time::sleep(Duration::from_millis(50)).await;
                continue;
            }
        };
        let st = Arc::clone(&st);
        tokio::spawn(async move {
            let svc = service_fn(move |req: Request<Incoming>| {
                let st = Arc::clone(&st);
                async move { Ok::<_, Infallible>(gestisci(req, st, peer, false).await) }
            });
            let _ = http1::Builder::new().serve_connection(TokioIo::new(tcp), svc).with_upgrades().await;
        });
    }
}

/// log() del Python: una riga json.dumps(rec) in <log>/passante-AAAAMMGG.jsonl (data locale).
pub fn scrivi_log(cartella: &Path, rec: &Rec) {
    let riga = format!("{}\n", pyjson::dumps(&Value::Object(rec.clone()), &pyjson::ASCII));
    let _tieni = blocca(&SCRITTURA);
    let file = cartella.join(format!("passante-{}.jsonl", data_locale()));
    let esito = std::fs::create_dir_all(cartella).and_then(|_| {
        let mut f = std::fs::OpenOptions::new().create(true).append(true).open(&file)?;
        std::io::Write::write_all(&mut f, riga.as_bytes())
    });
    if let Err(e) = esito {
        eprintln!("passante: log non scritto: {e}");
    }
}

fn data_locale() -> String {
    let ora = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as libc::time_t);
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    // SAFETY: puntatori a variabili locali valide per tutta la chiamata
    #[cfg(unix)]
    unsafe {
        libc::localtime_r(&ora, &mut tm)
    };
    #[cfg(windows)]
    unsafe {
        libc::localtime_s(&mut tm, &ora)
    };
    format!("{:04}{:02}{:02}", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday)
}

fn carica_tls(cartella: &Path) -> io::Result<Option<TlsAcceptor>> {
    if !cartella.join("leaf.pem").exists() {
        return Ok(None);
    }
    let mut lettore = io::BufReader::new(std::fs::File::open(cartella.join("leaf.pem"))?);
    let catena: Vec<CertificateDer<'static>> = rustls_pemfile::certs(&mut lettore).collect::<Result<_, _>>()?;
    let mut lettore = io::BufReader::new(std::fs::File::open(cartella.join("leaf.key"))?);
    let chiave: PrivateKeyDer<'static> = rustls_pemfile::private_key(&mut lettore)?
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "chiave mancante"))?;
    let mut cfg = rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(io::Error::other)?
        .with_no_client_auth()
        .with_single_cert(catena, chiave)
        .map_err(io::Error::other)?;
    cfg.alpn_protocols = vec![b"http/1.1".to_vec()];
    Ok(Some(TlsAcceptor::from(Arc::new(cfg))))
}

async fn gestisci(req: Request<Incoming>, st: Arc<Stato>, peer: SocketAddr, tls: bool) -> Response<Corpo> {
    if req.method() == Method::CONNECT {
        return connect(req, st, peer).await;
    }
    if req.uri().path() == "/context-flow/salute" {
        return Response::new(corpo_fisso(Bytes::from_static(b"ok")));
    }
    richiesta(req, st, tls).await
}

/// Rompe il ciclo gestisci -> connect -> servizio TLS -> gestisci: il futuro è type-erased e Send.
fn gestisci_boxed(
    req: Request<Incoming>,
    st: Arc<Stato>,
    peer: SocketAddr,
    tls: bool,
) -> Pin<Box<dyn std::future::Future<Output = Response<Corpo>> + Send>> {
    Box::pin(gestisci(req, st, peer, tls))
}

/// CONNECT: TLS locale per Claude Code (api.anthropic.com), tunnel cieco per gli altri host.
async fn connect(req: Request<Incoming>, st: Arc<Stato>, peer: SocketAddr) -> Response<Corpo> {
    let t0 = adesso();
    let autorita = req.uri().authority().map_or(String::new(), |a| a.as_str().to_string());
    let (host, porta) = match autorita.rsplit_once(':') {
        Some((h, p)) => (h.to_string(), p.to_string()),
        None => (String::new(), autorita.clone()),
    };
    let ua = req.headers().get(USER_AGENT).and_then(|v| v.to_str().ok()).map(str::to_string);
    let pc = req.headers().get("proxy-connection").and_then(|v| v.to_str().ok()).map(str::to_string);
    let mut rec = Rec::new();
    put(&mut rec, "t", json!(r3(t0)));
    put(&mut rec, "method", json!("CONNECT"));
    put(&mut rec, "host", json!(host));
    put(&mut rec, "ua", json!(ua));
    put(&mut rec, "pc", json!(pc));
    // Il TLS si apre solo a Claude Code: apre il tunnel con Proxy-Connection e senza User-Agent.
    let mine = pc.is_some() && ua.as_deref().unwrap_or("").is_empty();

    let acceptor = st.tls.clone().filter(|_| mine && host == UPSTREAM);
    if let Some(acceptor) = acceptor {
        if st.up.inattive() < 2 {
            st.up.scalda();
        }
        let pid = peer_pid(peer.port(), st.porta).await;
        let client = match pid {
            Some(p) => st.nomi_di(p).await,
            None => Vec::new(),
        };
        let log = st.log.clone();
        tokio::spawn(async move {
            let Ok(upgraded) = hyper::upgrade::on(req).await else { return };
            match acceptor.accept(TokioIo::new(upgraded)).await {
                Ok(flusso) => {
                    let svc = service_fn(move |req: Request<Incoming>| {
                        let st = Arc::clone(&st);
                        async move { Ok::<_, Infallible>(gestisci_boxed(req, st, peer, true).await) }
                    });
                    let _ = http1::Builder::new()
                        .serve_connection(TokioIo::new(flusso), svc)
                        .with_upgrades()
                        .await;
                }
                Err(_) => {
                    put(&mut rec, "pid", json!(pid));
                    put(&mut rec, "client", json!(client));
                    put(&mut rec, "error", json!("SSLError"));
                    put(&mut rec, "dur", json!(r3(adesso() - t0)));
                    registra(rec, log).await;
                }
            }
        });
        return Response::new(corpo_fisso(Bytes::new()));
    }

    let risultato = match porta.parse::<u16>() {
        Ok(p) => apri_tunnel(host.trim_matches(|c: char| c == '[' || c == ']'), p).await,
        Err(_) => Err("ValueError"),
    };
    match risultato {
        Ok(mut verso) => {
            let log = st.log.clone();
            tokio::spawn(async move {
                let Ok(upgraded) = hyper::upgrade::on(req).await else { return };
                let mut cliente = TokioIo::new(upgraded);
                match tokio::io::copy_bidirectional(&mut cliente, &mut verso).await {
                    Ok((a, b)) => put(&mut rec, "bytes", json!(a + b)),
                    Err(e) => put(&mut rec, "error", json!(nome_errore(&e))),
                }
                put(&mut rec, "dur", json!(r3(adesso() - t0)));
                registra(rec, log).await;
            });
            Response::new(corpo_fisso(Bytes::new()))
        }
        Err(nome) => {
            put(&mut rec, "error", json!(nome));
            put(&mut rec, "dur", json!(r3(adesso() - t0)));
            registra(rec, st.log.clone()).await;
            errore(StatusCode::BAD_GATEWAY, "context-flow: host non raggiungibile")
        }
    }
}

/// Una richiesta in chiaro (do_POST di passante.py): inoltro all'API, ritento col modulo, risposta in streaming.
async fn richiesta(req: Request<Incoming>, st: Arc<Stato>, tls: bool) -> Response<Corpo> {
    let t0 = adesso();
    let (parti, corpo) = req.into_parts();
    let raw = match corpo.collect().await {
        Ok(c) => c.to_bytes(),
        Err(_) => return errore(StatusCode::BAD_REQUEST, "context-flow: corpo non letto"),
    };
    let req = Request::from_parts(parti, ());
    let mut rec = Rec::new();
    put(&mut rec, "t", json!(r3(t0)));
    put(&mut rec, "method", json!(req.method().as_str()));
    put(&mut rec, "path", json!(req.uri().path()));
    put(&mut rec, "session", json!(req.headers().get("x-claude-code-session-id").and_then(|v| v.to_str().ok())));
    put(&mut rec, "bytes", json!(raw.len()));
    put(&mut rec, "tls", json!(tls));
    let fine = Fine { log: st.log.clone(), t0, raw: raw.clone(), hdr: req.headers().clone() };
    if req.headers().contains_key(UPGRADE) {
        return aggiornamento(req, raw, rec, st, fine).await;
    }

    let pq = req.uri().path_and_query().map_or("/".to_string(), |p| p.as_str().to_string());
    let metodo = req.method().clone();
    let gzip = req.headers().get(CONTENT_ENCODING).is_some_and(|v| v.as_bytes() == b"gzip");
    let mut originali = senza_hop(req.headers());
    originali.insert(ACCEPT_ENCODING, HeaderValue::from_static("identity"));
    let mut hdrs = originali.clone();
    let mut inviata = raw.clone();
    let mut modificata = false;
    let id = st.id.fetch_add(1, Ordering::Relaxed);

    // il modulo vede solo il corpo; se sbaglia parte l'originale
    if let Some(p) = st.piega.clone() {
        let entrata = raw.clone();
        let (r, (esito_piega, durata)) = in_blocco(rec, move |rec| {
            let tf = Instant::now();
            let esito = piega_richiesta(p.as_ref(), id, rec, &entrata, gzip);
            (esito, tf.elapsed())
        })
        .await;
        rec = r;
        match esito_piega {
            Ok(Some(nuova)) => {
                inviata = Bytes::from(nuova);
                hdrs = senza(&originali, CONTENT_ENCODING);
                modificata = true;
            }
            Ok(None) => {}
            Err(e) => put(&mut rec, "fold_error", json!(tronca(&e))),
        }
        put(&mut rec, "t_fold", json!(r3(durata.as_secs_f64())));
    }

    let mut esito = match invia(&st.up, &metodo, &pq, &hdrs, inviata).await {
        Ok(e) => e,
        Err(_) => return fallisci(rec, "OSError", fine).await,
    };
    put(&mut rec, "reused", json!(esito.riusata));
    if !esito.falliti.is_empty() {
        put(&mut rec, "retried", json!(esito.falliti));
    }

    if modificata && esito.risposta.status() == StatusCode::BAD_REQUEST {
        // L'API ha rifiutato la richiesta modificata: riparte l'originale e il client non se ne accorge.
        let rifiuto = leggi_fino(esito.risposta.body_mut(), RIFIUTO_MAX).await;
        put(&mut rec, "fold_rifiuto", json!(messaggio_rifiuto(&rifiuto)));
        let riserva = st.piega.as_ref().and_then(|p| p.riserva(id));
        let mut riuscita = None;
        if let Some(alt) = riserva {
            match invia(&st.up, &metodo, &pq, &hdrs, Bytes::from(alt)).await {
                Ok(e2) => {
                    put(&mut rec, "reused", json!(e2.riusata));
                    if e2.risposta.status() != StatusCode::BAD_REQUEST {
                        riuscita = Some(e2);
                    }
                }
                Err(e) => put(&mut rec, "fold_error", json!(tronca(&e))),
            }
        }
        match riuscita {
            Some(e2) => {
                esito = e2;
                put(&mut rec, "fold_riserva", json!(true));
                if let Some(p) = st.piega.clone() {
                    let (r, res) = in_blocco(rec, move |rec| p.rifiutata(id, rec, 2)).await;
                    rec = r;
                    if let Err(e) = res {
                        put(&mut rec, "fold_error", json!(tronca(&e)));
                    }
                }
            }
            None => {
                esito = match invia(&st.up, &metodo, &pq, &originali, raw.clone()).await {
                    Ok(e) => e,
                    Err(_) => return fallisci(rec, "OSError", fine).await,
                };
                put(&mut rec, "reused", json!(esito.riusata));
                if esito.risposta.status() != StatusCode::BAD_REQUEST {
                    if let Some(p) = st.piega.clone() {
                        let (r, res) = in_blocco(rec, move |rec| p.rifiutata(id, rec, 1)).await;
                        rec = r;
                        if let Err(e) = res {
                            put(&mut rec, "fold_error", json!(tronca(&e)));
                        }
                    }
                }
            }
        }
    }

    put(&mut rec, "status", json!(esito.risposta.status().as_u16()));
    put(&mut rec, "ttfb", json!(r3(adesso() - t0)));
    let Esito { conn, risposta, .. } = esito;
    let fechiudi = risposta.headers().get(CONNECTION).is_some_and(|v| v.as_bytes().eq_ignore_ascii_case(b"close"))
        || risposta.version() == Version::HTTP_10;
    let lunghezza = risposta
        .headers()
        .get(CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    let mut intestazioni = senza_hop(risposta.headers());
    if let Some(l) = risposta.headers().get(CONTENT_LENGTH) {
        intestazioni.insert(CONTENT_LENGTH, l.clone());
    }
    let stato = risposta.status();
    let corpo_up = risposta.into_body();

    let (tx, rx) = mpsc::channel::<Pezzo>(8);
    let mut uscita = Response::new(Canale(rx).boxed_unsync());
    *uscita.status_mut() = stato;
    *uscita.headers_mut() = intestazioni;
    tokio::spawn(trasmetti(
        corpo_up,
        conn,
        tx,
        rec,
        Arc::clone(&st),
        fine,
        id,
        lunghezza,
        metodo == Method::HEAD,
        fechiudi,
    ));
    uscita
}

/// Invia il corpo della risposta dell'API al client a pezzi; a fine corpo chiude il rec e lo scrive nel log.
#[allow(clippy::too_many_arguments)]
async fn trasmetti(
    mut corpo: Incoming,
    conn: Conn,
    tx: mpsc::Sender<Pezzo>,
    mut rec: Rec,
    st: Arc<Stato>,
    fine: Fine,
    id: u64,
    lunghezza: Option<u64>,
    head: bool,
    fechiudi: bool,
) {
    let mut visto: Vec<u8> = Vec::new();
    let mut mandati: u64 = 0;
    let mut interrotta = false;
    while let Some(quadro) = corpo.frame().await {
        let quadro = match quadro {
            Ok(q) => q,
            Err(_) => {
                interrotta = true;
                break;
            }
        };
        let Ok(pezzo) = quadro.into_data() else { continue };
        mandati += pezzo.len() as u64;
        if let Some(p) = &st.piega {
            p.risposta(id, &mut rec, &pezzo);
        }
        accoda(&mut visto, &pezzo);
        if tx.send(Ok(Frame::data(pezzo))).await.is_err() {
            interrotta = true;
            break;
        }
    }
    if interrotta {
        put(&mut rec, "aborted", json!(true));
        let _ = tx.send(Err(io::Error::other("risposta interrotta"))).await;
        drop(conn);
    } else {
        if let Some(l) = lunghezza {
            if !head && mandati != l {
                let _ = tx.send(Err(io::Error::other("corpo più corto del dichiarato"))).await;
            }
        }
        if fechiudi {
            drop(conn);
        } else {
            st.up.restituisci(conn);
        }
    }
    drop(tx);
    let testo = String::from_utf8_lossy(&visto).into_owned();
    chiudi(rec, fine, testo).await;
}

/// Richiesta con Upgrade (WebSocket e simili): dopo le intestazioni i byte passano così come sono.
async fn aggiornamento(req: Request<()>, raw: Bytes, mut rec: Rec, st: Arc<Stato>, fine: Fine) -> Response<Corpo> {
    let mut testa = Vec::new();
    testa.extend_from_slice(req.method().as_str().as_bytes());
    testa.push(b' ');
    testa.extend_from_slice(req.uri().path_and_query().map_or("/", |p| p.as_str()).as_bytes());
    testa.extend_from_slice(b" HTTP/1.1\r\n");
    for (nome, valore) in req.headers() {
        testa.extend_from_slice(nome.as_str().as_bytes());
        testa.extend_from_slice(b": ");
        testa.extend_from_slice(valore.as_bytes());
        testa.extend_from_slice(b"\r\n");
    }
    testa.extend_from_slice(b"\r\n");
    let mut verso = match st.up.tls().await {
        Ok(v) => v,
        Err(_) => return fallisci(rec, "OSError", fine).await,
    };
    if verso.write_all(&testa).await.is_err() || verso.write_all(&raw).await.is_err() || verso.flush().await.is_err() {
        return fallisci(rec, "OSError", fine).await;
    }
    let mut buf: Vec<u8> = Vec::new();
    let fine_testa = loop {
        if let Some(p) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break p + 4;
        }
        if buf.len() > 65536 {
            return fallisci(rec, "OSError", fine).await;
        }
        let mut tmp = [0u8; 8192];
        match verso.read(&mut tmp).await {
            Ok(n) if n > 0 => buf.extend_from_slice(&tmp[..n]),
            _ => return fallisci(rec, "OSError", fine).await,
        }
    };
    let testa_risposta = String::from_utf8_lossy(&buf[..fine_testa]).into_owned();
    let stato_up = testa_risposta.split_whitespace().nth(1).and_then(|s| s.parse::<u16>().ok());
    if stato_up != Some(101) {
        return fallisci(rec, "OSError", fine).await;
    }
    let mut risposta = Response::builder().status(StatusCode::SWITCHING_PROTOCOLS);
    for riga in testa_risposta.lines().skip(1) {
        if let Some((nome, valore)) = riga.split_once(':') {
            if let (Ok(n), Ok(v)) = (HeaderName::from_bytes(nome.trim().as_bytes()), HeaderValue::from_str(valore.trim())) {
                risposta = risposta.header(n, v);
            }
        }
    }
    let risposta = risposta.body(corpo_fisso(Bytes::new())).expect("intestazioni valide");

    let resto = buf[fine_testa..].to_vec();
    let letti = buf.len() as u64;
    tokio::spawn(async move {
        let Ok(upgraded) = hyper::upgrade::on(req).await else { return };
        let mut cliente = TokioIo::new(upgraded);
        let esito = match cliente.write_all(&resto).await {
            Ok(()) => tokio::io::copy_bidirectional(&mut cliente, &mut verso).await.map(|(a, b)| a + b),
            Err(e) => Err(e),
        };
        match esito {
            Ok(n) => put(&mut rec, "relayed", json!(n + letti)),
            Err(e) => put(&mut rec, "error", json!(nome_errore(&e))),
        }
        put(&mut rec, "dur", json!(r3(adesso() - fine.t0)));
        registra(rec, fine.log).await;
    });
    risposta
}

/// Chiude una richiesta col 502 (errore prima della risposta dell'API).
async fn fallisci(mut rec: Rec, nome: &'static str, fine: Fine) -> Response<Corpo> {
    put(&mut rec, "status", json!(502));
    put(&mut rec, "error", json!(nome));
    chiudi(rec, fine, String::new()).await;
    errore(StatusCode::BAD_GATEWAY, "context-flow: API non raggiungibile")
}

/// Fine del rec: durata, forma e usage (describe) e riga di log.
async fn chiudi(mut rec: Rec, fine: Fine, testo: String) {
    put(&mut rec, "dur", json!(r3(adesso() - fine.t0)));
    in_blocco(rec, move |rec| {
        if let Err(nome) = descrivi(rec, &fine.raw, &fine.hdr, &testo) {
            put(rec, "describe_error", json!(nome));
        }
        scrivi_log(&fine.log, rec);
        let grande = fine.raw.len() >= 256 * 1024;
        drop(fine);
        if grande {
            rilascia_memoria();
        }
    })
    .await;
}

/// Dopo un corpo grande: le pagine libere tornano al sistema (libmalloc le terrebbe per il riuso).
#[cfg(target_os = "macos")]
fn rilascia_memoria() {
    extern "C" {
        fn malloc_zone_pressure_relief(zona: *mut libc::c_void, obiettivo: libc::size_t) -> libc::size_t;
    }
    // SAFETY: zona nulla = tutte le zone; la funzione libera solo pagine già libere
    unsafe {
        malloc_zone_pressure_relief(std::ptr::null_mut(), 0);
    }
}

/// Su Linux con glibc: malloc_trim restituisce le pagine libere in cima e nelle arene.
#[cfg(all(target_os = "linux", target_env = "gnu"))]
fn rilascia_memoria() {
    // SAFETY: nessun puntatore; libera solo memoria già libera
    unsafe {
        libc::malloc_trim(0);
    }
}

/// Altrove ci pensa l'allocatore del sistema.
#[cfg(not(any(target_os = "macos", all(target_os = "linux", target_env = "gnu"))))]
fn rilascia_memoria() {}

async fn registra(rec: Rec, log: PathBuf) {
    in_blocco(rec, move |rec| scrivi_log(&log, rec)).await;
}

/// Invia all'API una richiesta con questi byte e queste intestazioni (upstream() di passante.py).
async fn invia(up: &Upstream, metodo: &Method, pq: &str, hdrs: &HeaderMap, corpo: Bytes) -> Result<Esito, String> {
    let mut req = Request::builder()
        .method(metodo.clone())
        .uri(pq)
        .body(Full::new(corpo))
        .map_err(|e| e.to_string())?;
    *req.headers_mut() = hdrs.clone();
    up.invia(req).await
}

/// Il modulo piega il corpo; gzip decodificato solo qui e in describe.
fn piega_richiesta(p: &dyn Piega, id: u64, rec: &mut Rec, raw: &[u8], gzip: bool) -> Result<Option<Vec<u8>>, String> {
    let plain: Cow<[u8]> = if gzip { Cow::Owned(decomprimi(raw)?) } else { Cow::Borrowed(raw) };
    p.richiesta(id, rec, &plain)
}

fn decomprimi(raw: &[u8]) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    let mut dec = GzDecoder::new(raw);
    std::io::Read::read_to_end(&mut dec, &mut out).map_err(|e| e.to_string())?;
    Ok(out)
}

/// Forma della richiesta e usage della risposta, per le misure. Nessun contenuto.
fn descrivi(rec: &mut Rec, raw: &[u8], hdr: &HeaderMap, testo: &str) -> Result<(), &'static str> {
    let usage = ricerca(&USAGE, r#""usage":(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})"#)
        .captures_iter(testo)
        .last()
        .and_then(|c| c.get(1))
        .map(|m| m.as_str().to_string());
    let stop = ricerca(&STOP, r#""stop_reason":"(\w+)""#)
        .captures_iter(testo)
        .last()
        .and_then(|c| c.get(1))
        .map(|m| m.as_str().to_string());
    put(rec, "usage", json!(usage));
    put(rec, "stop_reason", json!(stop));
    if rec.get("status").and_then(Value::as_u64).unwrap_or(0) >= 400 {
        let tipo = ricerca(&ERR_TIPO, r#""error":\{.*?"type":"(\w+)""#)
            .captures(testo)
            .and_then(|c| c.get(1))
            .map(|m| m.as_str().to_string());
        let msg = ricerca(&ERR_MSG, r#""message":"((?:[^"\\]|\\.){0,200})"#)
            .captures(testo)
            .and_then(|c| c.get(1))
            .map(|m| m.as_str().to_string());
        put(rec, "api_error", json!([tipo, msg]));
    }
    if !rec.get("path").and_then(Value::as_str).unwrap_or("").starts_with("/v1/messages") {
        return Ok(());
    }
    let gzip = hdr.get(CONTENT_ENCODING).is_some_and(|v| v.as_bytes() == b"gzip");
    let corpo: Cow<[u8]> = if gzip {
        Cow::Owned(decomprimi(raw).map_err(|_| "BadGzipFile")?)
    } else {
        Cow::Borrowed(raw)
    };
    // solo le chiavi di primo livello, ciascuna come testo grezzo: il corpo non viene letto per intero
    // in prestito dal corpo: nessuna copia della cronologia (le chiavi di primo livello non hanno escape)
    let mappa: BTreeMap<&str, &RawValue> = serde_json::from_slice(&corpo).map_err(|_| "JSONDecodeError")?;
    let conta = |chiave: &str| -> usize {
        mappa
            .get(chiave)
            .and_then(|r| serde_json::from_str::<Vec<IgnoredAny>>(r.get()).ok())
            .map_or(0, |v| v.len())
    };
    let campo = |chiave: &str| -> Value {
        mappa
            .get(chiave)
            .and_then(|r| serde_json::from_str::<Value>(r.get()).ok())
            .unwrap_or(Value::Null)
    };
    let betas = hdr.get("anthropic-beta").and_then(|v| v.to_str().ok());
    put(rec, "model", campo("model"));
    put(rec, "n_messages", json!(conta("messages")));
    put(rec, "n_tools", json!(conta("tools")));
    put(rec, "thread", campo("thread"));
    put(rec, "thinking", campo("thinking"));
    put(rec, "keys", json!(mappa.keys().collect::<Vec<_>>()));
    put(rec, "context_management", campo("context_management"));
    put(rec, "betas", json!(betas));
    Ok(())
}

/// Messaggio d'errore dell'API (error.message), al massimo 200 caratteri.
fn messaggio_rifiuto(corpo: &[u8]) -> String {
    serde_json::from_slice::<Value>(corpo)
        .ok()
        .and_then(|v| v.get("error")?.get("message")?.as_str().map(str::to_string))
        .map(|m| tronca(&m))
        .unwrap_or_default()
}

/// Legge al più `max` byte del corpo.
async fn leggi_fino(corpo: &mut Incoming, max: usize) -> Vec<u8> {
    let mut buf = Vec::new();
    while buf.len() < max {
        match corpo.frame().await {
            Some(Ok(q)) => {
                if let Ok(d) = q.into_data() {
                    buf.extend_from_slice(&d);
                }
            }
            _ => break,
        }
    }
    buf.truncate(max);
    buf
}

/// seen di passante.py: prima i primi 4000 byte, poi gli ultimi 4000.
fn accoda(visto: &mut Vec<u8>, pezzo: &[u8]) {
    if visto.len() < VISTO {
        visto.extend_from_slice(pezzo);
        return;
    }
    let mut coda = visto.split_off(VISTO);
    coda.extend_from_slice(pezzo);
    let via = coda.len().saturating_sub(VISTO);
    visto.extend_from_slice(&coda[via..]);
}

/// Esegue un compito bloccante (modulo, log) con il rec, e lo restituisce insieme al risultato.
async fn in_blocco<T, F>(mut rec: Rec, f: F) -> (Rec, T)
where
    T: Send + 'static,
    F: FnOnce(&mut Rec) -> T + Send + 'static,
{
    tokio::task::spawn_blocking(move || {
        let t = f(&mut rec);
        (rec, t)
    })
    .await
    .expect("compito bloccante interrotto")
}

fn ricerca(cella: &'static OnceLock<Regex>, modello: &str) -> &'static Regex {
    cella.get_or_init(|| Regex::new(modello).expect("espressione fissa"))
}

fn put(rec: &mut Rec, chiave: &str, valore: Value) {
    rec.insert(chiave.to_owned(), valore);
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

fn tronca(s: &str) -> String {
    s.chars().take(200).collect()
}

fn senza_hop(h: &HeaderMap) -> HeaderMap {
    let mut out = HeaderMap::new();
    for (nome, valore) in h.iter() {
        if !HOP.contains(&nome.as_str()) {
            out.append(nome.clone(), valore.clone());
        }
    }
    out
}

fn senza(h: &HeaderMap, nome: HeaderName) -> HeaderMap {
    let mut out = h.clone();
    out.remove(nome);
    out
}

fn blocca<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn nome_errore(e: &io::Error) -> &'static str {
    match e.kind() {
        io::ErrorKind::ConnectionRefused => "ConnectionRefusedError",
        io::ErrorKind::TimedOut => "TimeoutError",
        io::ErrorKind::ConnectionReset => "ConnectionResetError",
        _ => "OSError",
    }
}

fn corpo_fisso(b: Bytes) -> Corpo {
    Full::new(b).map_err(|e: Infallible| -> io::Error { match e {} }).boxed_unsync()
}

fn errore(stato: StatusCode, testo: &'static str) -> Response<Corpo> {
    let mut risposta = Response::new(corpo_fisso(Bytes::from_static(testo.as_bytes())));
    *risposta.status_mut() = stato;
    risposta.headers_mut().insert(CONNECTION, HeaderValue::from_static("close"));
    risposta
}

/// Il corpo del client: i pezzi arrivano dal task che legge l'API.
struct Canale(mpsc::Receiver<Pezzo>);

impl Body for Canale {
    type Data = Bytes;
    type Error = io::Error;

    fn poll_frame(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Pezzo>> {
        self.0.poll_recv(cx)
    }
}

/// Connessione TCP per il tunnel cieco, con CONNETTI_TUNNEL di limite; il nome è quello di Python.
async fn apri_tunnel(host: &str, porta: u16) -> Result<TcpStream, &'static str> {
    let indirizzi: Vec<SocketAddr> = match tokio::net::lookup_host((host, porta)).await {
        Ok(i) => i.collect(),
        Err(_) => return Err("gaierror"),
    };
    let mut ultimo = "gaierror";
    for addr in indirizzi {
        match tokio::time::timeout(CONNETTI_TUNNEL, TcpStream::connect(addr)).await {
            Ok(Ok(tcp)) => return Ok(tcp),
            Ok(Err(e)) => ultimo = nome_errore(&e),
            Err(_) => ultimo = "TimeoutError",
        }
    }
    Err(ultimo)
}

/// Altrove il log non porta il processo che ha aperto la connessione (campo facoltativo, come in Python).
#[cfg(not(target_os = "macos"))]
async fn peer_pid(_porta_cliente: u16, _porta_proxy: u16) -> Option<u32> {
    None
}

/// Porta del processo che ha aperto la connessione locale (netstat di macOS, come peer_pid di Python).
#[cfg(target_os = "macos")]
async fn peer_pid(porta_cliente: u16, porta_proxy: u16) -> Option<u32> {
    let uscita = tokio::time::timeout(
        Duration::from_secs(2),
        Command::new("/usr/sbin/netstat").args(["-anv", "-p", "tcp"]).output(),
    )
    .await
    .ok()?
    .ok()?;
    let testo = String::from_utf8_lossy(&uscita.stdout).into_owned();
    let cliente = format!("127.0.0.1.{porta_cliente}");
    let proxy = format!("127.0.0.1.{porta_proxy}");
    testo.lines().find_map(|riga| {
        let f: Vec<&str> = riga.split_whitespace().collect();
        if f.len() > 10 && f[3] == cliente && f[4] == proxy {
            f[10].parse::<u32>().ok()
        } else {
            None
        }
    })
}

/// Eseguibili del processo e di suo padre (who di Python). Mai gli argomenti: possono contenere testo dell'utente.
async fn chi(pid: u32) -> Vec<String> {
    let mut nomi = Vec::new();
    let mut corrente = pid.to_string();
    for _ in 0..2 {
        let uscita = match tokio::time::timeout(
            Duration::from_secs(2),
            Command::new("/bin/ps").args(["-o", "ppid=,comm=", "-p", corrente.as_str()]).output(),
        )
        .await
        {
            Ok(Ok(u)) => u,
            _ => break,
        };
        let testo = String::from_utf8_lossy(&uscita.stdout).trim().to_string();
        let Some((ppid, nome)) = testo.split_once(char::is_whitespace) else { break };
        nomi.push(nome.trim().to_string());
        corrente = ppid.to_string();
    }
    nomi
}
