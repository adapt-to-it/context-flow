//! Prova del ritento di passante.py: se l'API rifiuta (400) la richiesta che il modulo ha modificato, riparte
//! l'originale e il client riceve la risposta buona. L'API è finta (TLS su 127.0.0.1, CA di prova).
use bytes::Bytes;
use context_flow_proxy::passante::{self, Config};
use context_flow_proxy::upstream::Conf;
use context_flow_proxy::{Piega, Rec};
use http_body_util::{BodyExt, Full};
use hyper::body::Incoming;
use hyper::client::conn::http1::SendRequest;
use hyper::header::CONTENT_TYPE;
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper::{Request, Response, StatusCode};
use hyper_util::rt::TokioIo;
use rustls_pki_types::{CertificateDer, PrivatePkcs8KeyDer};
use serde_json::Value;
use std::net::SocketAddr;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::net::{TcpListener, TcpStream};
use tokio_rustls::TlsAcceptor;

type Visti = Arc<Mutex<Vec<Vec<u8>>>>;

/// Il modulo finto: stesso comportamento di finto.py (la riserva è un valore solo, come la variabile alt).
#[derive(Default)]
struct Finto {
    rifiuti: Mutex<Vec<String>>,
    alt: Mutex<Option<Vec<u8>>>,
}

impl Piega for Finto {
    fn richiesta(&self, _id: u64, _rec: &mut Rec, plain: &[u8]) -> Result<Option<Vec<u8>>, String> {
        *self.alt.lock().unwrap() =
            if contiene(plain, b"conriserva") { Some(sostituisci(plain, b"originale", b"riserva")) } else { None };
        Ok(if contiene(plain, b"piega") { Some(sostituisci(plain, b"originale", b"modificata")) } else { None })
    }

    fn risposta(&self, _id: u64, _rec: &mut Rec, _pezzo: &[u8]) {}

    fn riserva(&self, _id: u64) -> Option<Vec<u8>> {
        self.alt.lock().unwrap().clone()
    }

    fn rifiutata(&self, _id: u64, rec: &mut Rec, livello: u8) -> Result<(), String> {
        let voce = if livello == 1 {
            rec.get("path").and_then(Value::as_str).unwrap_or("").to_string()
        } else {
            "l2".to_string()
        };
        self.rifiuti.lock().unwrap().push(voce);
        Ok(())
    }
}

fn contiene(testo: &[u8], ago: &[u8]) -> bool {
    testo.windows(ago.len()).any(|w| w == ago)
}

fn sostituisci(testo: &[u8], da: &[u8], a: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(testo.len());
    let mut i = 0;
    while i < testo.len() {
        if testo[i..].starts_with(da) {
            out.extend_from_slice(a);
            i += da.len();
        } else {
            out.push(testo[i]);
            i += 1;
        }
    }
    out
}

/// Finge l'API: rifiuta con 400 le richieste modificate (e quelle con sempre400), come finta() di prova_ritento.py.
async fn gestisci_api(req: Request<Incoming>, visti: Visti) -> Result<Response<Full<Bytes>>, std::convert::Infallible> {
    let corpo = req.into_body().collect().await.map(|c| c.to_bytes().to_vec()).unwrap_or_default();
    let rifiuta = (contiene(&corpo, b"modificata") && !contiene(&corpo, b"sempre")) || contiene(&corpo, b"sempre400");
    visti.lock().unwrap().push(corpo);
    let (stato, testo) = if rifiuta {
        (
            StatusCode::BAD_REQUEST,
            &br#"{"type":"error","error":{"type":"invalid_request_error","message":"no"}}"#[..],
        )
    } else {
        (StatusCode::OK, &br#"{"ok":true}"#[..])
    };
    Ok(Response::builder()
        .status(stato)
        .header(CONTENT_TYPE, "application/json")
        .body(Full::new(Bytes::copy_from_slice(testo)))
        .expect("risposta valida"))
}

/// API finta su 127.0.0.1 con TLS; restituisce l'indirizzo.
async fn api_finta(acceptor: TlsAcceptor, visti: Visti) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("porta libera");
    let indirizzo = listener.local_addr().expect("indirizzo");
    tokio::spawn(async move {
        loop {
            let Ok((tcp, _)) = listener.accept().await else { break };
            let acceptor = acceptor.clone();
            let visti = visti.clone();
            tokio::spawn(async move {
                let Ok(tls) = acceptor.accept(tcp).await else { return };
                let svc = service_fn(move |req: Request<Incoming>| gestisci_api(req, visti.clone()));
                let _ = http1::Builder::new().serve_connection(TokioIo::new(tls), svc).await;
            });
        }
    });
    indirizzo
}

/// CA e foglia per api.anthropic.com: restituisce la CA in PEM e l'acceptor della foglia.
fn certificati_finti() -> (String, TlsAcceptor) {
    let chiave_ca = rcgen::KeyPair::generate().expect("chiave CA");
    let mut par_ca = rcgen::CertificateParams::new(Vec::<String>::new()).expect("parametri CA");
    par_ca.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let ca = par_ca.self_signed(&chiave_ca).expect("CA");
    let chiave_foglia = rcgen::KeyPair::generate().expect("chiave foglia");
    let par_foglia = rcgen::CertificateParams::new(vec!["api.anthropic.com".to_string()]).expect("parametri foglia");
    let foglia = par_foglia.signed_by(&chiave_foglia, &ca, &chiave_ca).expect("foglia");
    let cfg = rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .expect("versioni TLS")
        .with_no_client_auth()
        .with_single_cert(
            vec![CertificateDer::from(foglia.der().to_vec())],
            PrivatePkcs8KeyDer::from(chiave_foglia.serialize_der()).into(),
        )
        .expect("certificato di prova");
    (ca.pem(), TlsAcceptor::from(Arc::new(cfg)))
}

type Client = SendRequest<Full<Bytes>>;

async fn connetti(indirizzo: SocketAddr) -> Client {
    let tcp = TcpStream::connect(indirizzo).await.expect("connessione al passante");
    let (tx, conn) = hyper::client::conn::http1::handshake(TokioIo::new(tcp)).await.expect("handshake");
    tokio::spawn(async move {
        let _ = conn.await;
    });
    tx
}

/// Una POST /v1/messages sulla connessione data: stato e corpo della risposta.
async fn invia(tx: &mut Client, corpo: &'static [u8]) -> (u16, Vec<u8>) {
    let req = Request::builder()
        .method("POST")
        .uri("/v1/messages")
        .body(Full::new(Bytes::from_static(corpo)))
        .expect("richiesta");
    let risposta = tx.send_request(req).await.expect("risposta del passante");
    let stato = risposta.status().as_u16();
    let testo = risposta.into_body().collect().await.expect("corpo").to_bytes().to_vec();
    (stato, testo)
}

/// Righe del log finora scritte (il log è scritto dopo la risposta al client).
fn righe_log(cartella: &Path) -> Vec<Value> {
    let mut out = Vec::new();
    let Ok(elenco) = std::fs::read_dir(cartella) else { return out };
    for file in elenco.flatten() {
        let testo = std::fs::read_to_string(file.path()).unwrap_or_default();
        out.extend(testo.lines().filter_map(|l| serde_json::from_str::<Value>(l).ok()));
    }
    out
}

async fn attendi_log(cartella: &Path, n: usize) {
    for _ in 0..400 {
        if righe_log(cartella).len() >= n {
            return;
        }
        tokio::time::sleep(Duration::from_millis(25)).await;
    }
    panic!("il log non ha {n} righe");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ritento_con_originale() {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("orologio")
        .as_nanos();
    let base = std::env::temp_dir().join(format!("ritento-{}-{nanos}", std::process::id()));
    let log = base.join("log");
    // nessun leaf.pem qui: il passante non apre TLS locale, serve solo le richieste in chiaro
    let senza_tls = base.join("ca");

    let (ca_pem, acceptor) = certificati_finti();
    let visti: Visti = Arc::new(Mutex::new(Vec::new()));
    let api = api_finta(acceptor, visti.clone()).await;

    let finto = Arc::new(Finto::default());
    let piega: Arc<dyn Piega> = finto.clone();
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("porta del passante");
    let porta = listener.local_addr().expect("indirizzo").port();
    let conf = Config {
        porta,
        log: log.clone(),
        certificati: senza_tls,
        piega: Some(piega),
        upstream: Conf {
            host: "api.anthropic.com".into(),
            porta: 443,
            indirizzo: Some(api),
            ca_extra: Some(ca_pem),
        },
    };
    tokio::spawn(passante::servi(conf, listener));
    let indirizzo = SocketAddr::from(([127, 0, 0, 1], porta));

    let mut tx = connetti(indirizzo).await;
    let mut attesi = 0;

    // senza modifica: una sola richiesta
    let (stato, testo) = invia(&mut tx, b"{\"x\":\"originale\"}").await;
    attesi += 1;
    attendi_log(&log, attesi).await;
    assert_eq!((stato, testo.as_slice()), (200, &b"{\"ok\":true}"[..]));
    assert_eq!(*visti.lock().unwrap(), vec![b"{\"x\":\"originale\"}".to_vec()], "senza modifica: una sola richiesta");
    visti.lock().unwrap().clear();

    // il client riceve la risposta dell'originale
    let (stato, testo) = invia(&mut tx, b"{\"x\":\"originale\",\"piega\":1}").await;
    attesi += 1;
    attendi_log(&log, attesi).await;
    assert_eq!((stato, testo.as_slice()), (200, &b"{\"ok\":true}"[..]));
    assert_eq!(
        *visti.lock().unwrap(),
        vec![b"{\"x\":\"modificata\",\"piega\":1}".to_vec(), b"{\"x\":\"originale\",\"piega\":1}".to_vec()],
    );
    assert_eq!(*finto.rifiuti.lock().unwrap(), vec!["/v1/messages".to_string()]);
    visti.lock().unwrap().clear();

    // se anche l'originale è rifiutato la colpa non è del modulo
    let (stato, _) = invia(&mut tx, b"{\"x\":\"originale\",\"piega\":1,\"sempre400\":1}").await;
    attesi += 1;
    attendi_log(&log, attesi).await;
    assert_eq!(stato, 400, "se anche l'originale è rifiutato la colpa non è del modulo");
    assert_eq!(visti.lock().unwrap().len(), 2);
    assert_eq!(finto.rifiuti.lock().unwrap().len(), 1);
    visti.lock().unwrap().clear();

    // modifica accettata: una sola richiesta
    let (stato, testo) = invia(&mut tx, b"{\"x\":\"originale\",\"piega\":1,\"sempre\":1}").await;
    attesi += 1;
    attendi_log(&log, attesi).await;
    assert_eq!((stato, testo.as_slice()), (200, &b"{\"ok\":true}"[..]));
    assert_eq!(visti.lock().unwrap().len(), 1, "modifica accettata: una sola richiesta");
    visti.lock().unwrap().clear();

    // passa la riserva
    let (stato, testo) = invia(&mut tx, b"{\"x\":\"originale\",\"piega\":1,\"conriserva\":1}").await;
    attesi += 1;
    attendi_log(&log, attesi).await;
    assert_eq!((stato, testo.as_slice()), (200, &b"{\"ok\":true}"[..]), "passa la riserva");
    assert_eq!(
        *visti.lock().unwrap(),
        vec![
            b"{\"x\":\"modificata\",\"piega\":1,\"conriserva\":1}".to_vec(),
            b"{\"x\":\"riserva\",\"piega\":1,\"conriserva\":1}".to_vec(),
        ],
    );
    assert_eq!(finto.rifiuti.lock().unwrap().last().map(String::as_str), Some("l2"));
    visti.lock().unwrap().clear();
    drop(tx);

    // due richieste, una sola connessione col client
    let mut tx = connetti(indirizzo).await;
    for _ in 0..2 {
        let (stato, testo) = invia(&mut tx, b"{\"x\":\"originale\"}").await;
        attesi += 1;
        attendi_log(&log, attesi).await;
        assert_eq!((stato, testo.as_slice()), (200, &b"{\"ok\":true}"[..]));
        tx.ready().await.expect("la connessione col client resta viva");
    }
    drop(tx);

    let righe = righe_log(&log);
    assert_eq!(righe.len(), 7, "una riga di log per richiesta");
    let rifiuti: Vec<Option<&str>> = righe.iter().map(|r| r.get("fold_rifiuto").and_then(Value::as_str)).collect();
    assert_eq!(rifiuti, vec![None, Some("no"), Some("no"), None, Some("no"), None, None]);
    let riserve: Vec<bool> = righe.iter().map(|r| r.get("fold_riserva").and_then(Value::as_bool).unwrap_or(false)).collect();
    assert_eq!(riserve, vec![false, false, false, false, true, false, false]);

    let _ = std::fs::remove_dir_all(&base);
}
