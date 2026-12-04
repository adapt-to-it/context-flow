//! Proxy passante di context-flow in Rust: porta di proxy/passante.py, fold.py, fold_nucleo.py, fold_tipi.py e ombra.py.
//! Il Python resta il riferimento: stessi file su disco (stato.json, originali/, fold.json) e stesso formato del log.
pub mod fold;
pub mod nucleo;
pub mod ombra;
pub mod passante;
pub mod pyjson;
pub mod tipi;
pub mod upstream;

/// La riga di log di una richiesta (rec di passante.py): chiavi nell'ordine di inserimento.
pub type Rec = serde_json::Map<String, serde_json::Value>;

/// Modulo che vede il corpo delle richieste (quarto argomento di passante.py): ombra o fold.
/// `id` identifica la richiesta (al posto di id(rec) in Python): unico per tutta la vita del processo.
pub trait Piega: Send + Sync {
    /// Prima dell'inoltro, col corpo in chiaro. Ok(Some(byte)) da inviare al posto dell'originale, Ok(None) parte
    /// l'originale; Err(messaggio) va in rec["fold_error"] e parte l'originale (come un'eccezione in Python).
    fn richiesta(&self, id: u64, rec: &mut Rec, plain: &[u8]) -> Result<Option<Vec<u8>>, String>;
    /// Per ogni pezzo dello stream di risposta.
    fn risposta(&self, id: u64, rec: &mut Rec, pezzo: &[u8]);
    /// Dopo un 400 sulla richiesta modificata: una forma meno spinta da provare, se c'è (una volta sola).
    fn riserva(&self, id: u64) -> Option<Vec<u8>>;
    /// L'API ha rifiutato la richiesta modificata (400) e accettato l'originale (livello 1) o la riserva (livello 2).
    fn rifiutata(&self, id: u64, rec: &mut Rec, livello: u8) -> Result<(), String>;
}

/// La cartella di casa: HOME, su Windows USERPROFILE.
pub fn casa() -> std::path::PathBuf {
    std::env::var_os("HOME")
        .filter(|v| !v.is_empty())
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(std::path::PathBuf::from)
        .unwrap_or_default()
}

/// os.makedirs(cartella, mode=0o700, exist_ok=True): solo il proprietario. Su Windows valgono i permessi ereditati
/// dal profilo dell'utente.
pub fn crea_cartella_privata(cartella: impl AsRef<std::path::Path>) -> std::io::Result<()> {
    let mut b = std::fs::DirBuilder::new();
    b.recursive(true);
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut b, 0o700);
    b.create(cartella)
}

/// Secondi dall'epoca, come time.time().
pub fn adesso() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}
