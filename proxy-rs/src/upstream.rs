//! Connessioni all'API (upstream, apri, scalda, nuova di passante.py): TLS verso api.anthropic.com, riuso delle
//! connessioni ferme per RIUSO secondi, ripiego sull'ultimo indirizzo buono quando il DNS cade.
use bytes::Bytes;
use http_body_util::{BodyExt, Full};
use hyper::body::Incoming;
use hyper::header::HOST;
use hyper::{Method, Request};
use hyper_util::rt::TokioIo;
use rustls_pki_types::ServerName;
use std::net::{IpAddr, SocketAddr};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use tokio::net::TcpStream;
use tokio_rustls::client::TlsStream;
use tokio_rustls::TlsConnector;

pub const RIUSO: Duration = Duration::from_secs(90);
pub const CONNETTI: Duration = Duration::from_secs(15);
pub const LETTURA: Duration = Duration::from_secs(900);

#[derive(Clone, Debug)]
pub struct Conf {
    /// nome per SNI, certificato e intestazione Host: api.anthropic.com
    pub host: String,
    pub porta: u16,
    /// solo per le prove: si connette qui invece di risolvere host
    pub indirizzo: Option<SocketAddr>,
    /// solo per le prove: CA in PEM accettata oltre alle radici di webpki-roots
    pub ca_extra: Option<String>,
}

impl Conf {
    pub fn api() -> Conf {
        Conf { host: "api.anthropic.com".into(), porta: 443, indirizzo: None, ca_extra: None }
    }
}

/// Una connessione HTTP/1.1 aperta verso l'API.
pub type Conn = hyper::client::conn::http1::SendRequest<Full<Bytes>>;

/// Esito di invia(): la connessione va restituita col metodo restituisci() quando il corpo della risposta è finito.
pub struct Esito {
    pub conn: Conn,
    pub risposta: hyper::Response<Incoming>,
    pub riusata: bool,
    /// tentativi falliti, "fase:errore" (fase: invio o risposta)
    pub falliti: Vec<String>,
}

pub struct Upstream {
    pub conf: Conf,
    /// connettore TLS costruito una volta; se il PEM di ca_extra non si legge, l'errore esce a ogni connessione
    tls: Result<TlsConnector, String>,
    /// ultimo indirizzo buono dell'API, per quando il DNS cade
    ultimo: Mutex<Option<IpAddr>>,
    /// connessioni ferme, con il momento in cui sono state parcheggiate (l'ultima è in coda)
    idle: Mutex<Vec<(Conn, Instant)>>,
}

impl Upstream {
    pub fn nuovo(conf: Conf) -> Arc<Upstream> {
        let tls = costruisci_tls(conf.ca_extra.as_deref());
        Arc::new(Upstream { conf, tls, ultimo: Mutex::new(None), idle: Mutex::new(Vec::new()) })
    }
    /// Connessioni ferme pronte al riuso (len(IDLE)).
    pub fn inattive(&self) -> usize {
        blocca(&self.idle).len()
    }
    /// Apre in sottofondo una connessione e la mette tra le ferme.
    pub fn scalda(self: &Arc<Self>) {
        let up = Arc::clone(self);
        tokio::spawn(async move {
            if let Ok(conn) = up.nuova_conn().await {
                up.restituisci(conn);
            }
        });
    }
    /// upstream() del Python.
    pub async fn invia(&self, req: Request<Full<Bytes>>) -> Result<Esito, String> {
        let (mut parti, corpo) = req.into_parts();
        let corpo = match corpo.collect().await {
            Ok(raccolto) => raccolto.to_bytes(),
            Err(impossibile) => match impossibile {},
        };
        if !parti.headers.contains_key(HOST) {
            let host = hyper::header::HeaderValue::from_str(&self.conf.host).map_err(|e| e.to_string())?;
            parti.headers.insert(HOST, host);
        }
        let mut falliti = Vec::new();
        loop {
            let (mut conn, riusata) = match self.prendi_idle() {
                Some(conn) => (conn, true),
                None => (self.nuova_conn().await.map_err(|e| e.to_string())?, false),
            };
            // la richiesta si ricostruisce a ogni tentativo: un tentativo già spedito non si recupera altrimenti
            let mut richiesta = Request::new(Full::new(corpo.clone()));
            *richiesta.method_mut() = parti.method.clone();
            *richiesta.uri_mut() = parti.uri.clone();
            *richiesta.version_mut() = parti.version;
            *richiesta.headers_mut() = parti.headers.clone();
            let (fase, errore) = match tokio::time::timeout(LETTURA, conn.try_send_request(richiesta)).await {
                Ok(Ok(risposta)) => return Ok(Esito { conn, risposta, riusata, falliti }),
                Ok(Err(mut rifiutata)) => {
                    // il messaggio torna indietro solo se non è stato spedito
                    let fase = if rifiutata.take_message().is_some() { "invio" } else { "risposta" };
                    (fase, rifiutata.into_error().to_string())
                }
                Err(_) => ("risposta", "timeout".to_string()),
            };
            let ripetibile = fase == "invio" || matches!(parti.method, Method::GET | Method::HEAD);
            if !riusata || !ripetibile {
                return Err(errore);
            }
            falliti.push(format!("{fase}:{errore}"));
        }
    }
    /// Rimette tra le ferme una connessione la cui risposta è finita.
    pub fn restituisci(&self, conn: Conn) {
        blocca(&self.idle).push((conn, Instant::now()));
    }
    /// TLS grezzo verso l'API, per gli upgrade (WebSocket).
    pub async fn tls(&self) -> std::io::Result<tokio_rustls::client::TlsStream<tokio::net::TcpStream>> {
        let connettore = self.tls.as_ref().map_err(|e| std::io::Error::other(e.clone()))?;
        let nome = ServerName::try_from(self.conf.host.clone())
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidInput, e.to_string()))?;
        let tcp = match self.conf.indirizzo {
            Some(addr) => connetti(addr).await?,
            None => apri(&self.conf.host, self.conf.porta, &self.ultimo).await?,
        };
        connettore.connect(nome, tcp).await
    }

    /// Apre una connessione HTTP/1.1 nuova e ne spedisce il driver in sottofondo.
    async fn nuova_conn(&self) -> std::io::Result<Conn> {
        let flusso: TlsStream<TcpStream> = self.tls().await?;
        let (mittente, connessione) = hyper::client::conn::http1::handshake(TokioIo::new(flusso))
            .await
            .map_err(std::io::Error::other)?;
        tokio::spawn(async move {
            // la chiusura della connessione arriva al mittente come is_closed(): qui non serve altro
            let _ = connessione.await;
        });
        Ok(mittente)
    }

    /// Prende la connessione parcheggiata più di recente, scartando quelle scadute o chiuse.
    fn prendi_idle(&self) -> Option<Conn> {
        let mut idle = blocca(&self.idle);
        while let Some((conn, parcheggiata)) = idle.pop() {
            if parcheggiata.elapsed() <= RIUSO && conn.is_ready() && !conn.is_closed() {
                return Some(conn);
            }
        }
        None
    }
}

fn blocca<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn costruisci_tls(ca_extra: Option<&str>) -> Result<TlsConnector, String> {
    let mut radici = rustls::RootCertStore::empty();
    radici.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    if let Some(pem) = ca_extra {
        for cert in rustls_pemfile::certs(&mut pem.as_bytes()) {
            let cert = cert.map_err(|e| e.to_string())?;
            radici.add(cert).map_err(|e| e.to_string())?;
        }
    }
    let mut config = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|e| e.to_string())?
        .with_root_certificates(radici)
        .with_no_client_auth();
    config.alpn_protocols = vec![b"http/1.1".to_vec()];
    Ok(TlsConnector::from(Arc::new(config)))
}

/// Una connessione TCP con il limite CONNETTI.
async fn connetti(addr: SocketAddr) -> std::io::Result<TcpStream> {
    match tokio::time::timeout(CONNETTI, TcpStream::connect(addr)).await {
        Ok(esito) => esito,
        Err(_) => Err(std::io::Error::new(std::io::ErrorKind::TimedOut, "connessione scaduta")),
    }
}

/// Prova in ordine gli indirizzi; il primo che risponde vince e diventa `ultimo`.
async fn tenta(indirizzi: &[SocketAddr], ultimo: &Mutex<Option<IpAddr>>) -> std::io::Result<TcpStream> {
    let mut errore = std::io::Error::new(std::io::ErrorKind::NotFound, "nessun indirizzo");
    for &addr in indirizzi {
        match connetti(addr).await {
            Ok(tcp) => {
                let peer = tcp.peer_addr()?.ip();
                *blocca(ultimo) = Some(peer);
                return Ok(tcp);
            }
            Err(e) => errore = e,
        }
    }
    Err(errore)
}

/// apri() del Python: connessione TCP con CONNETTI di limite; se il DNS non risponde usa `ultimo`, che si aggiorna a
/// ogni connessione riuscita.
pub async fn apri(host: &str, porta: u16, ultimo: &std::sync::Mutex<Option<IpAddr>>) -> std::io::Result<tokio::net::TcpStream> {
    let indirizzi: Vec<SocketAddr> = match tokio::net::lookup_host((host, porta)).await {
        Ok(risolti) => risolti.collect(),
        Err(e) => {
            let ultimo_ip = *blocca(ultimo);
            return match ultimo_ip {
                Some(ip) => tenta(&[SocketAddr::new(ip, porta)], ultimo).await,
                None => Err(e),
            };
        }
    };
    tenta(&indirizzi, ultimo).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use hyper::header::CONNECTION;
    use hyper::header::HeaderValue;
    use hyper::server::conn::http1 as server_http1;
    use hyper::service::service_fn;
    use hyper::Response;
    use rustls_pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer};
    use std::convert::Infallible;
    use std::net::Ipv4Addr;
    use tokio::net::TcpListener;
    use tokio_rustls::TlsAcceptor;

    /// certificato autofirmato per api.anthropic.com: (cert DER, chiave DER, cert PEM)
    fn certificato() -> (CertificateDer<'static>, PrivateKeyDer<'static>, String) {
        let ck = rcgen::generate_simple_self_signed(vec!["api.anthropic.com".to_string()]).unwrap();
        let pem = ck.cert.pem();
        let cert = ck.cert.der().clone();
        let chiave = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(ck.key_pair.serialize_der()));
        (cert, chiave, pem)
    }

    /// Server TLS locale: risponde "ok"; con il percorso /chiudi chiude la connessione dopo la risposta.
    async fn avvia_server(cert: CertificateDer<'static>, chiave: PrivateKeyDer<'static>) -> SocketAddr {
        let mut cfg = rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(vec![cert], chiave)
            .unwrap();
        cfg.alpn_protocols = vec![b"http/1.1".to_vec()];
        let acceptor = TlsAcceptor::from(Arc::new(cfg));
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move {
            while let Ok((tcp, _)) = listener.accept().await {
                let acceptor = acceptor.clone();
                tokio::spawn(async move {
                    if let Ok(tls) = acceptor.accept(tcp).await {
                        let _ = server_http1::Builder::new()
                            .serve_connection(TokioIo::new(tls), service_fn(risponde))
                            .await;
                    }
                });
            }
        });
        addr
    }

    async fn risponde(req: Request<Incoming>) -> Result<Response<Full<Bytes>>, Infallible> {
        let mut risposta = Response::new(Full::new(Bytes::from_static(b"ok")));
        if req.uri().path() == "/chiudi" {
            risposta.headers_mut().insert(CONNECTION, HeaderValue::from_static("close"));
        }
        Ok(risposta)
    }

    fn conf_di_prova(addr: SocketAddr, ca: String) -> Conf {
        Conf { host: "api.anthropic.com".into(), porta: addr.port(), indirizzo: Some(addr), ca_extra: Some(ca) }
    }

    fn richiesta(percorso: &str) -> Request<Full<Bytes>> {
        Request::builder().method(Method::GET).uri(percorso).body(Full::new(Bytes::new())).unwrap()
    }

    /// Legge tutto il corpo e restituisce la connessione, come farebbe il chiamante a fine risposta.
    async fn chiudi_risposta(up: &Upstream, esito: Esito) -> bool {
        let Esito { conn, risposta, riusata, .. } = esito;
        assert_eq!(risposta.status(), 200);
        risposta.into_body().collect().await.unwrap();
        up.restituisci(conn);
        riusata
    }

    #[tokio::test]
    async fn apri_senza_dns_e_senza_ultimo_fallisce() {
        let ultimo = Mutex::new(None);
        assert!(apri("nonesiste.invalid", 443, &ultimo).await.is_err());
    }

    #[tokio::test]
    async fn apri_ripiega_sull_ultimo_se_il_dns_cade() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let porta = listener.local_addr().unwrap().port();
        let ultimo = Mutex::new(Some(IpAddr::V4(Ipv4Addr::LOCALHOST)));
        assert!(apri("nonesiste.invalid", porta, &ultimo).await.is_ok());
    }

    #[tokio::test]
    async fn apri_localhost_aggiorna_ultimo() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let porta = listener.local_addr().unwrap().port();
        let ultimo = Mutex::new(None);
        assert!(apri("localhost", porta, &ultimo).await.is_ok());
        let ip = ultimo.lock().unwrap().expect("ultimo non aggiornato");
        assert!(ip.is_loopback());
    }

    #[tokio::test]
    async fn invia_riusa_la_connessione_dopo_restituisci() {
        let (cert, chiave, pem) = certificato();
        let addr = avvia_server(cert, chiave).await;
        let up = Upstream::nuovo(conf_di_prova(addr, pem));

        let primo = up.invia(richiesta("/a")).await.unwrap();
        assert!(!chiudi_risposta(&up, primo).await);
        assert_eq!(up.inattive(), 1);

        let secondo = up.invia(richiesta("/b")).await.unwrap();
        assert!(chiudi_risposta(&up, secondo).await);
    }

    #[tokio::test]
    async fn invia_scarta_la_connessione_chiusa_dal_server() {
        let (cert, chiave, pem) = certificato();
        let addr = avvia_server(cert, chiave).await;
        let up = Upstream::nuovo(conf_di_prova(addr, pem));

        let primo = up.invia(richiesta("/chiudi")).await.unwrap();
        assert!(!chiudi_risposta(&up, primo).await);
        // il server ha chiuso: la connessione parcheggiata non deve essere riusata
        tokio::time::sleep(Duration::from_millis(100)).await;

        let secondo = up.invia(richiesta("/a")).await.unwrap();
        assert!(!chiudi_risposta(&up, secondo).await);
    }
}
