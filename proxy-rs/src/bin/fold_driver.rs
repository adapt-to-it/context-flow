//! Driver del fold Rust per proxy/fold_rs.py: una richiesta JSON per riga su stdin, una risposta JSON per riga su stdout.
//! I byte viaggiano in base64 standard. Un panic dentro una chiamata torna come errore e il driver continua.
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use context_flow_proxy::fold::Fold;
use context_flow_proxy::{Piega, Rec};
use serde_json::{json, Map, Value};
use std::any::Any;
use std::io::{self, BufRead, Write};
use std::panic::{catch_unwind, AssertUnwindSafe};

fn testo<'a>(r: &'a Map<String, Value>, campo: &str) -> Result<&'a str, String> {
    r.get(campo).and_then(Value::as_str).ok_or_else(|| format!("campo \"{campo}\" mancante o non testo"))
}

fn numero_id(r: &Map<String, Value>) -> Result<u64, String> {
    r.get("id").and_then(Value::as_u64).ok_or_else(|| "campo \"id\" mancante o non intero".to_string())
}

fn rec_di(r: &Map<String, Value>) -> Rec {
    match r.get("rec") {
        Some(Value::Object(rec)) => rec.clone(),
        _ => Map::new(),
    }
}

fn byte_di(r: &Map<String, Value>, campo: &str) -> Result<Vec<u8>, String> {
    STANDARD.decode(testo(r, campo)?).map_err(|e| format!("base64 non valido in \"{campo}\": {e}"))
}

fn base64_o_null(out: Option<Vec<u8>>) -> Value {
    out.map_or(Value::Null, |b| Value::String(STANDARD.encode(b)))
}

// "ora" di una richiesta qualsiasi: orologio finto delle prove (m.ora del Python)
fn imposta_ora(fold: &Fold, r: &Map<String, Value>) -> Result<(), String> {
    if let Some(n) = r.get("big_body").and_then(Value::as_u64) {
        context_flow_proxy::ombra::imposta_corpo_grande(n as usize);
    }
    if let Some(v) = r.get("ora") {
        let ora = v.as_f64().ok_or_else(|| "\"ora\" non è un numero".to_string())?;
        *fold.orologio.lock().unwrap_or_else(|e| e.into_inner()) = Some(ora);
    }
    Ok(())
}

fn tratta(fold: &Fold, r: &Map<String, Value>) -> Result<Value, String> {
    let op = testo(r, "op")?;
    imposta_ora(fold, r)?;
    match op {
        "richiesta" => {
            let id = numero_id(r)?;
            let mut rec = rec_di(r);
            let plain = byte_di(r, "plain")?;
            Ok(match fold.richiesta(id, &mut rec, &plain) {
                Ok(out) => json!({"rec": rec, "out": base64_o_null(out)}),
                Err(errore) => json!({"errore": errore, "rec": rec}),
            })
        }
        "risposta" => {
            let id = numero_id(r)?;
            let mut rec = rec_di(r);
            let pezzo = byte_di(r, "pezzo")?;
            fold.risposta(id, &mut rec, &pezzo);
            Ok(json!({"rec": rec}))
        }
        "riserva" => Ok(json!({"out": base64_o_null(fold.riserva(numero_id(r)?))})),
        "rifiutata" => {
            let id = numero_id(r)?;
            let mut rec = rec_di(r);
            let livello = match r.get("livello").and_then(Value::as_u64) {
                Some(l @ (1 | 2)) => l as u8,
                _ => return Err("\"livello\" dev'essere 1 o 2".to_string()),
            };
            Ok(match fold.rifiutata(id, &mut rec, livello) {
                Ok(()) => json!({"rec": rec}),
                Err(errore) => json!({"errore": errore, "rec": rec}),
            })
        }
        "impostazioni" => Ok(json!({"cfg": fold.impostazioni()?.a_json()})),
        "per_modello" => {
            let modello = match r.get("modello") {
                None | Some(Value::Null) => None,
                Some(v) => Some(v.as_str().ok_or_else(|| "\"modello\" non è testo o null".to_string())?),
            };
            let cfg = fold.impostazioni()?.per_modello(modello);
            Ok(json!({"cfg": cfg.map(|c| c.a_json())}))
        }
        altro => Err(format!("operazione sconosciuta: {altro}")),
    }
}

fn testo_panic(p: &(dyn Any + Send)) -> String {
    if let Some(s) = p.downcast_ref::<&str>() {
        s.to_string()
    } else if let Some(s) = p.downcast_ref::<String>() {
        s.clone()
    } else {
        "senza messaggio".to_string()
    }
}

fn risposta_riga(fold: &Fold, riga: &str) -> Value {
    let r: Map<String, Value> = match serde_json::from_str(riga) {
        Ok(r) => r,
        Err(e) => return json!({"errore": format!("richiesta non valida: {e}")}),
    };
    match catch_unwind(AssertUnwindSafe(|| tratta(fold, &r))) {
        Ok(Ok(v)) => v,
        Ok(Err(errore)) => json!({"errore": errore}),
        Err(p) => json!({"errore": format!("panic: {}", testo_panic(p.as_ref()))}),
    }
}

fn main() {
    let fold = Fold::da_ambiente();
    let mut uscita = io::stdout().lock();
    for riga in io::stdin().lock().lines() {
        let riga = match riga {
            Ok(r) => r,
            Err(_) => break,
        };
        let risposta = risposta_riga(&fold, &riga);
        if writeln!(uscita, "{risposta}").is_err() || uscita.flush().is_err() {
            break;
        }
    }
}
