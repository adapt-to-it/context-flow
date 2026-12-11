//! Costanti condivise del fold: porta di proxy/fold_tipi.py. I predefiniti di fold.json stanno in fold::stato::Cfg.
use regex::Regex;
use std::sync::LazyLock;

pub const INIZIO: usize = 200; // caratteri (code point) dell'originale che restano in testa al sostituto
pub const NOTA: &str = "\n[context-flow: risultato piegato, {n} caratteri in tutto. L'originale intero è nel file {path}: rileggilo con Read se ti serve.]";
pub const NOTA_INPUT: &str = "\n[context-flow: input piegato, {n} caratteri in tutto. L'originale intero è nel file {path}.]";
pub const NOTA_TURNO: &str = "[context-flow: i passi intermedi di questo turno ({n} messaggi: chiamate ai tool e risultati) sono stati tolti dalla cronologia; resta la risposta finale. Il dettaglio è nel file {path}: rileggilo con Read se ti serve.]";
pub const NOTA_IMMAGINE: &str = "[context-flow: immagine piegata. L'originale è nel file {path}: aprilo con Read se ti serve.]";
/// media_type delle immagini che si piegano → estensione del file (ESTENSIONI_IMMAGINE del Python)
pub const ESTENSIONI_IMMAGINE: [(&str, &str); 4] = [("image/png", "png"), ("image/jpeg", "jpg"), ("image/gif", "gif"), ("image/webp", "webp")];
pub const SOGLIA_TURNO: usize = 1500;
pub const TTL_CACHE: f64 = 3600.0;
pub const SEGNO: &str = "…";
pub const FINESTRA_BASE: f64 = 400000.0;
pub const SCALATE: [&str; 5] = ["alta", "minimo", "soglia_lungo", "obiettivo_lungo", "urgente"];
pub const PUNTI_MAX: usize = 4;
pub const K_INIZIALE: f64 = 0.4;
pub const K_MIN: f64 = 0.2;
pub const K_MAX: f64 = 0.8;
pub const NOTA_LUNGO: &str = "[context-flow: turni precedenti archiviati, uno per riga. Ogni file contiene il turno intero, con i suoi fold: rileggilo con Read se ti serve.]";
pub const STRUMENTI: [&str; 2] = ["tool_addition", "tool_removal"];
pub const LINEA_LUNGO: &str = "\n- {testo} → {path}";
pub const TESTO_LUNGO: usize = 100;

/// Da usare con .is_match sui primi 300 code point del testo.
pub static RIPETIBILE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"output style is active|hasn't heard from you").unwrap());
/// Da usare con .is_match sui primi 200 code point del testo.
pub static RIPRISTINATO: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"Result of calling the \w+ tool").unwrap());
/// tool_use_id e sessioni usati come nomi di file: la stringa intera deve corrispondere.
pub static ID_VALIDO: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_-]{1,128}$").unwrap());

/// Sostituisce {n} e {path} in uno dei modelli di nota (come str.format di Python).
pub fn formatta(modello: &str, n: usize, path: &str) -> String {
    modello.replace("{n}", &n.to_string()).replace("{path}", path)
}

/// os.path.join(a, b) per percorsi POSIX: b assoluto vince, nessuna barra doppia.
#[cfg(not(windows))]
pub fn percorso(a: &str, b: &str) -> String {
    if b.starts_with('/') || a.is_empty() {
        b.to_string()
    } else if a.ends_with('/') {
        format!("{a}{b}")
    } else {
        format!("{a}/{b}")
    }
}

/// os.path.join(a, b) su Windows (ntpath): separatore "\", nessun separatore se a finisce con "\", "/" o ":".
/// Path::join della libreria standard segue le stesse regole; le note citano questi percorsi, quindi i byte
/// devono coincidere con quelli del fold Python.
#[cfg(windows)]
pub fn percorso(a: &str, b: &str) -> String {
    std::path::Path::new(a).join(b).to_string_lossy().into_owned()
}
