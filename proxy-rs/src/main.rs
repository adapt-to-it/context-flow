//! Avvio del passante: `passante [porta] [log] [certificati] [piega]`, come proxy/passante.py.
// Su Windows il passante non ha una console propria: l'attività pianificata non apre una finestra, che chiusa
// fermerebbe il proxy. Lanciato da un terminale, gli errori vanno alla console di chi lo lancia (collega_console).
#![cfg_attr(windows, windows_subsystem = "windows")]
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
    #[cfg(windows)]
    collega_console();
    let argv: Vec<String> = std::env::args().collect();
    let casa = context_flow_proxy::casa();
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
    // Su macOS e Linux SO_REUSEADDR permette di riavviare subito, con connessioni ancora in TIME_WAIT. Su Windows
    // permette a un secondo processo di ascoltare sulla stessa porta già occupata, senza errori: lì non si imposta.
    #[cfg(not(windows))]
    socket.set_reuseaddr(true)?;
    socket.bind(indirizzo)?;
    let listener = socket.listen(128)?;
    passante::servi(conf, listener).await
}

/// Senza console propria lo stderr manca, salvo che chi lancia il passante l'abbia rediretto (attività pianificata,
/// prove). Lanciato da un terminale, si collega alla console del processo padre e vi scrive lo stderr.
#[cfg(windows)]
fn collega_console() {
    use std::ffi::c_void;
    use std::os::windows::io::IntoRawHandle;
    #[link(name = "kernel32")]
    extern "system" {
        fn GetStdHandle(quale: u32) -> *mut c_void;
        fn SetStdHandle(quale: u32, handle: *mut c_void) -> i32;
        fn AttachConsole(pid: u32) -> i32;
    }
    const STD_ERROR_HANDLE: u32 = -12i32 as u32;
    const ATTACH_PARENT_PROCESS: u32 = u32::MAX;
    // SAFETY: chiamate di kernel32 senza puntatori in ingresso; l'handle passato a SetStdHandle resta aperto
    // per tutta la vita del processo (into_raw_handle non lo chiude).
    unsafe {
        let attuale = GetStdHandle(STD_ERROR_HANDLE);
        if !attuale.is_null() && attuale as isize != -1 {
            return; // stderr già rediretto da chi ha lanciato il processo
        }
        if AttachConsole(ATTACH_PARENT_PROCESS) == 0 {
            return; // nessuna console nel processo padre
        }
        if let Ok(f) = std::fs::OpenOptions::new().write(true).open("CONOUT$") {
            SetStdHandle(STD_ERROR_HANDLE, f.into_raw_handle());
        }
    }
}
