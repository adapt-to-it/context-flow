//! Misure di forma per il log: porta di proxy/ombra.py. Solo dimensioni ed etichette, mai testo.
use crate::pyjson::{dumps, plen, testa, UNICODE};
use crate::{Piega, Rec};
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;
use std::time::Instant;

pub const BIG_RESULT: usize = 800;
pub const BIG_INPUT: usize = 2000;
pub const POINTER: usize = 370;
pub const BIG_BODY: usize = 300_000;
/// BIG_BODY in uso: le prove lo abbassano come ombra.BIG_BODY in Python.
static CORPO_GRANDE: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(BIG_BODY);
pub fn corpo_grande() -> usize {
    CORPO_GRANDE.load(std::sync::atomic::Ordering::Relaxed)
}
pub fn imposta_corpo_grande(n: usize) {
    CORPO_GRANDE.store(n, std::sync::atomic::Ordering::Relaxed)
}

/// Il dizionario di misura() del Python. `tipi` e `sistema_tipi` nell'ordine di inserimento del Python.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Misura {
    pub sistema: usize,
    pub tool: usize,
    pub tipi: Vec<(String, usize)>,
    pub sistema_tipi: Vec<(String, [usize; 6])>,
    pub immagini: usize,
    /// [ruolo[0], totale, togliibili, thinking, ripetuti, doppi] per messaggio
    pub profilo: Vec<(String, i64, i64, i64, i64, i64)>,
}

impl Misura {
    /// Le chiavi del Python, nel suo ordine: sistema, tool, tipi, sistema_tipi, immagini, profilo.
    pub fn a_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("sistema".to_string(), Value::from(self.sistema));
        m.insert("tool".to_string(), Value::from(self.tool));
        let mut tipi = Map::new();
        for (k, v) in &self.tipi {
            tipi.insert(k.clone(), Value::from(*v));
        }
        m.insert("tipi".to_string(), Value::Object(tipi));
        let mut sistema_tipi = Map::new();
        for (k, v) in &self.sistema_tipi {
            sistema_tipi.insert(k.clone(), Value::Array(v.iter().map(|x| Value::from(*x)).collect()));
        }
        m.insert("sistema_tipi".to_string(), Value::Object(sistema_tipi));
        m.insert("immagini".to_string(), Value::from(self.immagini));
        let profilo: Vec<Value> = self
            .profilo
            .iter()
            .map(|(r, a, b, c, d, e)| json!([r, a, b, c, d, e]))
            .collect();
        m.insert("profilo".to_string(), Value::Array(profilo));
        Value::Object(m)
    }
}

/// Le categorie di promemoria di Python, in ordine: la prima che trova un match vince.
const CATEGORIE: &[(&str, &str)] = &[
    ("tool tolti", r"deferred tools are no longer available"),
    ("tool annunciati", r"deferred tools? (is|are) (now |again )?available"),
    ("server mcp", r"MCP servers? (require|are|have)|MCP Server Instructions"),
    ("stile di risposta", r"output style is active"),
    ("ambiente", r"# Environment"),
    ("hook", r"hook additional context"),
    ("modello", r"You are powered by the model"),
    ("skill invocate", r"skills were invoked"),
    ("skill", r"skills are available"),
    ("agenti", r"Available agent types"),
    ("silenzio", r"hasn't heard from you"),
    ("file cambiato", r"changed on disk"),
    ("data", r"The date has changed"),
    ("agente in corso", r"Background agent"),
    ("istruzioni", r"Codebase and user instructions"),
    ("file ripristinato", r"(Called|Result of calling) the \w+ tool"),
    ("attribuzione", r"Attribution for git commits"),
    ("riassunto", r"continued from a previous conversation"),
    ("contesto", r"you can use the following context"),
];

fn categorie() -> &'static [(&'static str, Regex)] {
    static CAT: OnceLock<Vec<(&'static str, Regex)>> = OnceLock::new();
    CAT.get_or_init(|| {
        CATEGORIE
            .iter()
            .map(|(nome, rx)| (*nome, Regex::new(rx).expect("regex di categoria")))
            .collect()
    })
}

fn elenco_re() -> &'static Regex {
    static ELENCO: OnceLock<Regex> = OnceLock::new();
    ELENCO.get_or_init(|| Regex::new(r"\n|, ").expect("regex delle voci"))
}

/// Categoria di un blocco di sistema, dal suo inizio (primi 300 code point); "altro" se nessuna.
fn categoria(testo: &str) -> &'static str {
    let inizio = testa(testo, 300);
    categorie()
        .iter()
        .find(|(_, rx)| rx.is_match(inizio))
        .map(|(nome, _)| *nome)
        .unwrap_or("altro")
}

/// Caratteri delle voci di almeno 12 caratteri già viste in un blocco di sistema precedente; aggiorna le viste.
fn ripetuti(testo: &str, viste: &mut HashSet<String>) -> usize {
    let voci: HashSet<&str> = elenco_re().split(testo).filter(|v| plen(v) >= 12).collect();
    let mut n = 0;
    for v in &voci {
        if viste.contains(*v) {
            n += plen(v);
        }
    }
    for v in voci {
        viste.insert(v.to_string());
    }
    n
}

/// La voce con quella chiave, in ordine di primo inserimento (come i dict di Python).
fn voce<'v, T>(v: &'v mut Vec<(String, T)>, chiave: &str, vuoto: T) -> &'v mut T {
    let i = match v.iter().position(|(k, _)| k == chiave) {
        Some(i) => i,
        None => {
            v.push((chiave.to_string(), vuoto));
            v.len() - 1
        }
    };
    &mut v[i].1
}

/// Falso in Python: null, false, 0, stringa, lista o dict vuoti.
fn falso(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::Bool(b) => !*b,
        Value::Number(n) => n.as_f64() == Some(0.0),
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(o) => o.is_empty(),
    }
}

/// len(json.dumps(v, ensure_ascii=False)) in code point.
fn lunghezza_json(v: &Value) -> usize {
    plen(&dumps(v, &UNICODE))
}

/// len() di un campo di testo: assente vale 0, una stringa i suoi code point, altro è un errore.
fn lunghezza_testo(v: Option<&Value>) -> Result<usize, String> {
    match v {
        None => Ok(0),
        Some(Value::String(s)) => Ok(plen(s)),
        Some(_) => Err("campo di testo non è una stringa".into()),
    }
}

/// misura(body) del Python. Err dove il Python solleverebbe un'eccezione.
pub fn misura(body: &Value) -> Result<Misura, String> {
    let corpo = body.as_object().ok_or("il corpo non è un oggetto JSON")?;
    let messaggi: &[Value] = match corpo.get("messages") {
        None => &[],
        Some(Value::Array(a)) => a,
        Some(v) if falso(v) => &[],
        Some(_) => return Err("messages non è una lista".into()),
    };

    let mut tipi: Vec<(String, usize)> = Vec::new();
    let mut sistema_tipi: Vec<(String, [usize; 6])> = Vec::new();
    let mut profilo: Vec<(String, i64, i64, i64, i64, i64)> = Vec::new();
    let mut immagini = 0usize;
    let mut viste: HashSet<String> = HashSet::new();
    // categoria, caratteri, testo, indice del messaggio
    let mut blocchi: Vec<(String, usize, String, usize)> = Vec::new();

    for m in messaggi {
        let mo = m.as_object().ok_or("messaggio non è un oggetto JSON")?;
        let ruolo = match mo.get("role") {
            None => "?",
            Some(Value::String(s)) => s.as_str(),
            Some(_) => return Err("ruolo non è una stringa".into()),
        };
        let iniziale = ruolo.chars().next().ok_or("ruolo vuoto")?.to_string();

        let contenuto = mo.get("content");
        // Il contenuto non lista è un solo blocco di testo: `c or ""`.
        let sintetico: Vec<Value>;
        let blocchi_msg: &[Value] = match contenuto {
            Some(Value::Array(a)) => a,
            altro => {
                let testo = match altro {
                    Some(v) if !falso(v) => v.clone(),
                    _ => Value::String(String::new()),
                };
                sintetico = vec![json!({"type": "text", "text": testo})];
                &sintetico
            }
        };

        let mut tot = 0usize;
        let mut tog = 0usize;
        let mut pen = 0usize;
        let mut rip = 0usize;

        for b in blocchi_msg {
            let bo = b.as_object().ok_or("blocco non è un oggetto JSON")?;
            let t = match bo.get("type") {
                None => "?",
                Some(Value::String(s)) => s.as_str(),
                Some(_) => return Err("tipo di blocco non è una stringa".into()),
            };
            let n: usize = match t {
                "text" => {
                    let testo = match bo.get("text") {
                        None if ruolo == "system" => return Err("blocco di sistema senza testo".into()),
                        None => "",
                        Some(Value::String(s)) => s.as_str(),
                        Some(_) => return Err("testo non è una stringa".into()),
                    };
                    let n = plen(testo);
                    let promemoria = ruolo == "user" && testo.starts_with("<system-reminder>");
                    if ruolo == "system" || promemoria {
                        let r = if ruolo == "system" { ripetuti(testo, &mut viste) } else { 0 };
                        let cat = format!("{}{}", if promemoria { "u:" } else { "" }, categoria(testo));
                        let e = voce(&mut sistema_tipi, &cat, [0; 6]);
                        e[0] += 1;
                        e[1] += n;
                        e[2] += r;
                        if n > 2000 {
                            e[4] += n;
                        }
                        rip += r;
                        blocchi.push((cat, n, testo.to_string(), profilo.len()));
                    }
                    n
                }
                "tool_use" => {
                    let n = match bo.get("input") {
                        Some(v) => lunghezza_json(v),
                        None => 2, // `b.get("input", {})`: il dict vuoto
                    };
                    if n > BIG_INPUT {
                        tog += n - POINTER;
                    }
                    n
                }
                "tool_result" => {
                    let x = bo.get("content");
                    let n = match x {
                        Some(Value::Array(parti)) => {
                            let mut n = 0;
                            for y in parti {
                                if let Some(yo) = y.as_object() {
                                    n += lunghezza_testo(yo.get("text"))?;
                                    if matches!(yo.get("type"), Some(Value::String(s)) if s == "image") {
                                        immagini += 1;
                                    }
                                }
                            }
                            n
                        }
                        // `x or ""`
                        Some(v) if !falso(v) => lunghezza_testo(Some(v))?,
                        _ => 0,
                    };
                    if n > BIG_RESULT {
                        tog += n - POINTER;
                    }
                    n
                }
                "thinking" | "redacted_thinking" => {
                    let n = lunghezza_testo(bo.get("thinking"))?
                        + lunghezza_testo(bo.get("signature"))?
                        + lunghezza_testo(bo.get("data"))?;
                    pen += n;
                    n
                }
                "image" => {
                    immagini += 1;
                    0
                }
                _ => lunghezza_json(b),
            };
            *voce(&mut tipi, &format!("{}:{}", ruolo, t), 0) += n;
            tot += n;
        }
        profilo.push((iniziale, tot as i64, tog as i64, pen as i64, rip as i64, 0));
    }

    // Doppi: blocchi il cui testo identico ricompare più avanti (ultimo indice per testo).
    let mut ultimo: HashMap<&str, usize> = HashMap::new();
    for (i, (_, _, testo, _)) in blocchi.iter().enumerate() {
        ultimo.insert(testo.as_str(), i);
    }
    let lunghezza = profilo.len() as f64;
    for (i, (cat, n, testo, m)) in blocchi.iter().enumerate() {
        if ultimo[testo.as_str()] > i {
            voce(&mut sistema_tipi, cat, [0; 6])[3] += *n;
            profilo[*m].5 += *n as i64;
        }
        if (*m as f64) >= 0.8 * lunghezza {
            voce(&mut sistema_tipi, cat, [0; 6])[5] += *n;
        }
    }

    // una stringa conta i suoi caratteri anche vuota; altrimenti json.dumps(system or [])
    let sistema = match corpo.get("system") {
        Some(Value::String(s)) => plen(s),
        Some(v) if !falso(v) => lunghezza_json(v),
        _ => 2,
    };
    let tool = match corpo.get("tools").filter(|v| !falso(v)) {
        Some(v) => lunghezza_json(v),
        None => 2, // `tools or []`
    };

    Ok(Misura {
        sistema,
        tool,
        tipi,
        sistema_tipi,
        immagini,
        profilo,
    })
}

fn contiene(corpo: &[u8], cerca: &[u8]) -> bool {
    corpo.windows(cerca.len()).any(|w| w == cerca)
}

/// Il controllo sui byte di ombra.richiesta, prima di leggere il JSON (percorso compreso).
pub fn da_leggere(path: &str, plain: &[u8]) -> bool {
    if path != "/v1/messages" {
        return false;
    }
    if contiene(plain, br#""thread":{"type":"create"}"#) {
        return true;
    }
    plain.len() >= corpo_grande() && !contiene(plain, br#""thread":{"#)
}

/// Il resto di ombra.richiesta, col corpo già letto: se va misurato mette rec["ombra"] (con "ms" in coda, misurati
/// da `inizio`) e ritorna la misura, che il fold riusa nel create.
pub fn registra(rec: &mut Rec, plain_len: usize, body: &Value, inizio: std::time::Instant) -> Result<Option<Misura>, String> {
    let corpo = body.as_object().ok_or("il corpo non è un oggetto JSON")?;
    let tipo = match corpo.get("thread").filter(|v| !falso(v)) {
        None => None,
        Some(v) => v.as_object().ok_or("thread non è un oggetto")?.get("type"),
    }
    .filter(|t| !t.is_null());
    let da_misurare = match tipo {
        Some(Value::String(s)) => s == "create",
        None => plain_len >= corpo_grande(),
        Some(_) => false,
    };
    if !da_misurare {
        return Ok(None);
    }
    let misurato = misura(body)?;
    let ms = (inizio.elapsed().as_secs_f64() * 1000.0 * 10.0).round() / 10.0;
    let mut voce_log = misurato.a_json();
    if let Value::Object(o) = &mut voce_log {
        o.insert("ms".to_string(), Value::from(ms));
    }
    rec.insert("ombra".to_string(), voce_log);
    Ok(Some(misurato))
}

/// Il modulo d'ombra da solo: misura e non modifica mai nulla.
pub struct Ombra;

impl Piega for Ombra {
    fn richiesta(&self, _id: u64, rec: &mut Rec, plain: &[u8]) -> Result<Option<Vec<u8>>, String> {
        let path = rec.get("path").and_then(Value::as_str).unwrap_or("");
        if !da_leggere(path, plain) {
            return Ok(None);
        }
        let inizio = Instant::now();
        let body: Value = serde_json::from_slice(plain).map_err(|e| e.to_string())?;
        registra(rec, plain.len(), &body, inizio)?;
        Ok(None)
    }
    fn risposta(&self, _id: u64, _rec: &mut Rec, _pezzo: &[u8]) {}
    fn riserva(&self, _id: u64) -> Option<Vec<u8>> {
        None
    }
    fn rifiutata(&self, _id: u64, _rec: &mut Rec, _livello: u8) -> Result<(), String> {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pyjson::ASCII;

    #[test]
    fn misura_come_python() {
        let corpo: Value = serde_json::from_str(include_str!("../tests/dati/ombra_corpo.json")).expect("corpo di test");
        let attesa = include_str!("../tests/dati/ombra_attesa.json");
        let m = misura(&corpo).expect("misura del corpo di test");
        assert_eq!(dumps(&m.a_json(), &ASCII), attesa);
    }

    #[test]
    fn da_leggere_solo_i_casi_giusti() {
        assert!(!da_leggere("/v1/other", br#"{"thread":{"type":"create"}}"#));
        assert!(!da_leggere("/v1/messages", br#"{"thread":{"type":"continue"}}"#));
        assert!(da_leggere("/v1/messages", br#"{"thread":{"type":"create"}}"#));
    }

    #[test]
    fn registra_create_mette_ms_in_coda() {
        let body: Value = json!({"thread": {"type": "create"}, "messages": []});
        let mut rec = Rec::new();
        let misurato = registra(&mut rec, 40, &body, Instant::now()).expect("registra");
        assert!(misurato.is_some());
        let ombra = rec.get("ombra").and_then(Value::as_object).expect("ombra nel rec");
        assert_eq!(ombra.keys().last().map(String::as_str), Some("ms"));
    }
}
