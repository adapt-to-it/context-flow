//! Avvio del passante: `passante [porta] [log] [certificati] [piega]`, come proxy/passante.py.
use context_flow_proxy::fold::Fold;
use context_flow_proxy::ombra::Ombra;
use context_flow_proxy::passante::{self, Config};
use context_flow_proxy::upstream;
use context_flow_proxy::Piega;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::Arc;
use tokio::net::TcpSocket;

const PORTA: u16 = 47821;

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().collect();
    let casa = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    let porta = match argv.get(1) {
        Some(p) => match p.parse::<u16>() {
            Ok(n) => n,
            Err(_) => {
                eprintln!("passante: porta non valida: {p}");
                return ExitCode::from(2);
            }
        },
        None => PORTA,
    };
    let log = argv.get(2).map(PathBuf::from).unwrap_or_else(|| casa.join(".claude/context-flow/log"));
    let certificati = argv.get(3).map(PathBuf::from).unwrap_or_else(|| casa.join(".claude/context-flow/ca"));
    let piega: Option<Arc<dyn Piega>> = match argv.get(4) {
        None => None,
        Some(p) => {
            let nome = Path::new(p).file_name().and_then(|n| n.to_str()).unwrap_or("");
            if nome.contains("fold") {
                Some(Arc::new(Fold::da_ambiente()))
            } else if nome.contains("ombra") {
                Some(Arc::new(Ombra))
            } else {
                eprintln!("passante: modulo non riconosciuto: {p}");
                return ExitCode::from(2);
            }
        }
    };
    // solo per le prove di carico: un'API finta locale (CF_API_INDIRIZZO=127.0.0.1:porta, CF_API_CA=file PEM)
    let mut api = upstream::Conf::api();
    if let Some(a) = std::env::var("CF_API_INDIRIZZO").ok().and_then(|a| a.parse::<SocketAddr>().ok()) {
        api.indirizzo = Some(a);
        api.ca_extra = std::env::var("CF_API_CA").ok().and_then(|p| std::fs::read_to_string(p).ok());
    }
    let conf = Config { porta, log, certificati, piega, upstream: api };

    let rt = match tokio::runtime::Builder::new_multi_thread().worker_threads(2).enable_all().build() {
        Ok(rt) => rt,
        Err(e) => {
            eprintln!("passante: runtime non avviato: {e}");
            return ExitCode::FAILURE;
        }
    };
    match rt.block_on(avvia(conf)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("passante: {e}");
            ExitCode::FAILURE
        }
    }
}

/// Ascolta su 127.0.0.1 con backlog 128 e serve finché il processo vive.
async fn avvia(conf: Config) -> std::io::Result<()> {
    let indirizzo = SocketAddr::from(([127, 0, 0, 1], conf.porta));
    let socket = TcpSocket::new_v4()?;
    socket.set_reuseaddr(true)?;
    socket.bind(indirizzo)?;
    let listener = socket.listen(128)?;
    passante::servi(conf, listener).await
}
