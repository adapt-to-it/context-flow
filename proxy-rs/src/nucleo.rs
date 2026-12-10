//! Funzioni del fold: porta di proxy/fold_nucleo.py (il Python è il riferimento, funzione per funzione).
//! Lunghezze e tagli in code point (pyjson::plen, pyjson::testa); i percorsi nelle note con tipi::percorso.
//! Solo piega, livello2 e livello3 scrivono, e solo in cartella (file nuovi, mai sovrascritti).
use crate::{pyjson, tipi};
use serde_json::{json, Map, Value};
use std::borrow::Borrow;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Write};

/// Cosa si piega oltre a risultati e thinking (il dizionario `piu` del Python).
#[derive(Clone, Copy, Debug)]
pub struct Piu {
    pub input: usize,
    pub doppi: bool,
    pub ripristinati: bool,
    pub immagini: bool,
}

/// Esito di piega(): con piu None, input/doppi/ripristinati restano 0 (il Python non ha quelle chiavi).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Piegato {
    pub tolti: i64,
    pub blocchi: usize,
    pub thinking: usize,
    pub input: usize,
    pub doppi: usize,
    pub ripristinati: usize,
    pub immagini: usize,
}

/// Elemento della lista nuova di livello2/livello3: un messaggio della lista originale (per indice, al posto
/// dell'identità degli oggetti in Python) oppure un messaggio nuovo (una nota).
#[derive(Clone, Debug, PartialEq)]
pub enum Elem {
    Orig(usize),
    Nuovo(Value),
}

/// Il secondo valore di livello2/livello3 del Python: {"turni", "indici", "note"}.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Livello {
    pub turni: usize,
    pub indici: Vec<usize>,
    pub note: usize,
}

/// Esito di tratta(): (contenuto nuovo, risparmio, conteggi, file da scrivere come (nome, testo)).
type Esito = (Option<Value>, i64, Piegato, Vec<(String, String)>);

/// I tipi dei blocchi dell'assistente che un turno da chiudere può contenere.
const TIPI_ASSISTENTE: [&str; 4] = ["text", "tool_use", "thinking", "redacted_thinking"];

/// Il valore "role" di un messaggio, se è una stringa.
fn ruolo(m: &Value) -> Option<&str> {
    m.get("role").and_then(Value::as_str)
}

/// Il valore "type" di un blocco, se è un dict con una stringa.
fn tipo(b: &Value) -> Option<&str> {
    b.get("type").and_then(Value::as_str)
}

/// Truthiness di Python per un valore opzionale: None, null, false, 0, "", [] e {} sono falsi.
fn vero(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

pub fn sgombra(x: &Value) -> Value {
    match x {
        Value::Object(m) => {
            let mut out = Map::new();
            for (k, v) in m {
                if k.as_str() != "cache_control" {
                    out.insert(k.clone(), sgombra(v));
                }
            }
            Value::Object(out)
        }
        Value::Array(a) => Value::Array(a.iter().map(sgombra).collect()),
        _ => x.clone(),
    }
}

pub fn canonico(x: &Value) -> String {
    pyjson::dumps(&sgombra(x), &pyjson::CANONICO)
}

pub fn chiave(body: &Value) -> String {
    let messaggi = match body.get("messages") {
        Some(Value::Array(a)) if !a.is_empty() => a,
        _ => return String::new(),
    };
    let modello = body.get("model").and_then(Value::as_str).unwrap_or("");
    let base = format!("{}\n{}", modello, canonico(&messaggi[0]));
    sha1_smol::Sha1::from(base.as_bytes()).digest().to_string()[..16].to_string()
}

fn e_pensiero(b: &Value) -> bool {
    matches!(tipo(b), Some("thinking") | Some("redacted_thinking"))
}

fn caratteri_pensiero(b: &Value) -> usize {
    ["thinking", "signature", "data"]
        .iter()
        .filter_map(|k| b.get(*k).and_then(Value::as_str))
        .map(pyjson::plen)
        .sum()
}

fn pensieri_da_togliere(content: &[Value]) -> Vec<&Value> {
    // se restano solo thinking, non se ne toglie nessuno
    let pensieri: Vec<&Value> = content.iter().filter(|b| e_pensiero(b)).collect();
    if pensieri.is_empty() || pensieri.len() == content.len() {
        Vec::new()
    } else {
        pensieri
    }
}

pub fn impronta(msg: &Value) -> String {
    let mut m = msg.clone();
    if let (Some(Value::Array(c)), Some(oggetto)) = (msg.get("content"), m.as_object_mut()) {
        let tenuti: Vec<Value> = c.iter().filter(|b| !e_pensiero(b)).cloned().collect();
        oggetto.insert("content".to_string(), Value::Array(tenuti));
    }
    sha1_smol::Sha1::from(canonico(&m).as_bytes()).digest().to_string()[..16].to_string()
}

fn testo_di(content: Option<&Value>) -> Option<String> {
    match content {
        Some(Value::String(s)) => Some(s.clone()),
        Some(Value::Array(c))
            if c.iter().all(|b| {
                tipo(b) == Some("text") && b.get("cache_control").is_none() && b.get("text").is_some_and(Value::is_string)
            }) =>
        {
            Some(c.iter().filter_map(|b| b["text"].as_str()).collect())
        }
        _ => None,
    }
}

/// _immagini del Python: prende il blocco e lo restituisce com'è (Err) se non ha immagini da piegare, altrimenti
/// (blocco nuovo, file da scrivere come (nome, base64), caratteri aggiunti). Il base64 si sposta, non si copia.
fn immagini(mut b: Value, cartella: &str) -> Result<(Value, Vec<(String, String)>, i64), Value> {
    let id = match b.get("tool_use_id").and_then(Value::as_str) {
        Some(i) if tipo(&b) == Some("tool_result") && tipi::ID_VALIDO.is_match(i) => i.to_string(),
        _ => return Err(b),
    };
    let Some(Value::Array(content)) = b.get_mut("content") else { return Err(b) };
    let mut scritture = Vec::new();
    let mut aggiunti: i64 = 0;
    for (n, x) in content.iter_mut().enumerate() {
        if tipo(x) != Some("image") || x.get("cache_control").is_some() {
            continue;
        }
        let Some(s) = x.get_mut("source") else { continue };
        if s.get("type").and_then(Value::as_str) != Some("base64") || !s.get("data").is_some_and(Value::is_string) {
            continue;
        }
        let mt = s.get("media_type").and_then(Value::as_str);
        let Some(&(_, est)) = tipi::ESTENSIONI_IMMAGINE.iter().find(|(t, _)| Some(*t) == mt) else { continue };
        let nome = format!("{id}_{n}.{est}");
        let nota = tipi::NOTA_IMMAGINE.replace("{path}", &tipi::percorso(cartella, &nome));
        let Value::String(dati) = s["data"].take() else { unreachable!() };
        scritture.push((nome, dati));
        aggiunti += pyjson::plen(&nota) as i64;
        *x = json!({"type": "text", "text": nota});
    }
    if scritture.is_empty() {
        return Err(b);
    }
    Ok((b, scritture, aggiunti))
}

fn piegabile(b: &Value, soglia: usize, cartella: &str) -> Option<(String, String)> {
    // (testo originale, sostituto) se il blocco si piega, altrimenti None
    if tipo(b) != Some("tool_result") {
        return None;
    }
    let i = b.get("tool_use_id").and_then(Value::as_str)?;
    if !tipi::ID_VALIDO.is_match(i) {
        return None;
    }
    let testo = testo_di(b.get("content"))?;
    let n = pyjson::plen(&testo);
    if n <= soglia {
        return None;
    }
    let sost = format!(
        "{}{}",
        pyjson::testa(&testo, tipi::INIZIO),
        tipi::formatta(tipi::NOTA, n, &tipi::percorso(cartella, &format!("{i}.txt")))
    );
    if pyjson::plen(&sost) >= n {
        return None;
    }
    Some((testo, sost))
}

fn lunghezza_json(x: &Value) -> usize {
    pyjson::plen(&pyjson::dumps(x, &pyjson::UNICODE))
}

fn input_da_piegare(b: &Value, soglia: usize, cartella: &str) -> Option<(Value, Value)> {
    // (input originale, input piegato) se un tool_use ha stringhe di primo livello oltre soglia, altrimenti None
    if soglia == 0 || tipo(b) != Some("tool_use") {
        return None;
    }
    let i = b.get("id").and_then(Value::as_str)?;
    if !tipi::ID_VALIDO.is_match(i) {
        return None;
    }
    let inp = b.get("input").filter(|v| v.is_object())?;
    let mut nuovo = Map::new();
    for (k, v) in inp.as_object()? {
        let nv = match v {
            Value::String(s) if pyjson::plen(s) > soglia => Value::String(format!(
                "{}{}",
                pyjson::testa(s, tipi::INIZIO),
                tipi::formatta(
                    tipi::NOTA_INPUT,
                    pyjson::plen(s),
                    &tipi::percorso(cartella, &format!("{i}.input.json"))
                )
            )),
            _ => v.clone(),
        };
        nuovo.insert(k.clone(), nv);
    }
    let nuovo = Value::Object(nuovo);
    if lunghezza_json(&nuovo) >= lunghezza_json(inp) {
        return None;
    }
    Some((inp.clone(), nuovo))
}

fn ripristinato(b: &Value, soglia: usize, cartella: &str) -> Option<(String, String, String)> {
    // (testo originale, sostituto, nome del file) se il testo è un file rimesso nel contesto e si piega, altrimenti None
    // solo un promemoria intero (comincia con <system-reminder>) che dichiara subito di essere un file riletto:
    // mai un testo dell'utente o un riassunto che contiene quella frase più avanti
    if tipo(b) != Some("text") || b.get("cache_control").is_some() {
        return None;
    }
    let testo = b.get("text").and_then(Value::as_str)?;
    if pyjson::plen(testo) <= soglia
        || !testo.starts_with("<system-reminder>")
        || !tipi::RIPRISTINATO.is_match(pyjson::testa(testo, 200))
    {
        return None;
    }
    let hash = sha1_smol::Sha1::from(testo.as_bytes()).digest().to_string();
    let nome = format!("r_{}", &hash[..16]);
    let n = pyjson::plen(testo);
    let mut sost = format!(
        "{}{}",
        pyjson::testa(testo, tipi::INIZIO),
        tipi::formatta(tipi::NOTA, n, &tipi::percorso(cartella, &format!("{nome}.txt")))
    );
    sost.push_str("\n</system-reminder>");
    if pyjson::plen(&sost) >= n {
        return None;
    }
    Some((testo.to_string(), sost, nome))
}

fn doppio(b: &Value, visti: &BTreeSet<String>) -> bool {
    // un testo senza cache_control, già visto in un messaggio precedente
    tipo(b) == Some("text")
        && b.get("cache_control").is_none()
        && b.get("text").and_then(Value::as_str).is_some_and(|t| visti.contains(t))
}

fn ripetibili(content: Option<&Value>) -> BTreeSet<String> {
    // i promemoria ripetibili che un messaggio contiene
    let testi: Vec<&str> = match content {
        Some(Value::String(s)) => vec![s.as_str()],
        Some(Value::Array(c)) => c
            .iter()
            .filter(|b| tipo(b) == Some("text"))
            .filter_map(|b| b.get("text").and_then(Value::as_str))
            .collect(),
        _ => Vec::new(),
    };
    testi
        .into_iter()
        .filter(|t| tipi::RIPETIBILE.is_match(pyjson::testa(t, 300)))
        .map(str::to_string)
        .collect()
}

fn apre_turno(m: &Value) -> bool {
    // messaggio dell'utente senza risultati di tool: apre un turno
    if ruolo(m) != Some("user") {
        return false;
    }
    match m.get("content") {
        Some(Value::String(_)) => true,
        Some(Value::Array(c)) => !c.iter().any(|b| tipo(b) == Some("tool_result")),
        _ => false,
    }
}

fn tratta(
    m: &Value,
    cartella: &str,
    soglia: usize,
    thinking: bool,
    piu: Option<&Piu>,
    visti: &BTreeSet<String>,
    testata: bool,
) -> Esito {
    // Ritorna (contenuto nuovo oppure None, risparmio, conteggi, file da scrivere) di un messaggio, senza toccarlo.
    // visti: i promemoria già visti nei messaggi precedenti; testata: il messaggio sta nella testata di un turno.
    let mut conta = Piegato::default();
    let mut scritture: Vec<(String, String)> = Vec::new();
    let doppi = piu.is_some_and(|p| p.doppi) && !testata && ruolo(m) == Some("system");
    let c = match m.get("content") {
        Some(Value::String(s)) => {
            if doppi && visti.contains(s.as_str()) {
                conta.doppi = 1;
                let tolti = pyjson::plen(s) as i64 - pyjson::plen(tipi::SEGNO) as i64;
                return (Some(Value::String(tipi::SEGNO.to_string())), tolti, conta, scritture);
            }
            return (None, 0, conta, scritture);
        }
        Some(Value::Array(c)) => c,
        _ => return (None, 0, conta, scritture),
    };
    let mut tolti: i64 = 0;
    let mut elementi: Vec<Value> = c.clone();
    if thinking && ruolo(m) == Some("assistant") {
        let pensieri = pensieri_da_togliere(c);
        if !pensieri.is_empty() {
            tolti += pensieri.iter().map(|b| caratteri_pensiero(b)).sum::<usize>() as i64;
            conta.thinking = pensieri.len();
            elementi = c.iter().filter(|b| !e_pensiero(b)).cloned().collect();
        }
    }
    let mut nuovo: Vec<Value> = Vec::new();
    for b in elementi {
        if doppi && doppio(&b, visti) {
            tolti += pyjson::plen(b["text"].as_str().unwrap_or("")) as i64;
            conta.doppi += 1;
            continue;
        }
        if let Some((testo, sost)) = piegabile(&b, soglia, cartella) {
            let id = b["tool_use_id"].as_str().unwrap_or("").to_string();
            tolti += (pyjson::plen(&testo) - pyjson::plen(&sost)) as i64;
            scritture.push((format!("{id}.txt"), testo));
            conta.blocchi += 1;
            let mut o = b.clone();
            o["content"] = Value::String(sost);
            nuovo.push(o);
            continue;
        }
        let b = match piu {
            Some(p) if p.immagini => match immagini(b, cartella) {
                Ok((blocco, imm, aggiunti)) => {
                    tolti -= aggiunti; // nel profilo un'immagine vale 0 caratteri: la nota li aggiunge
                    conta.immagini += imm.len();
                    scritture.extend(imm);
                    nuovo.push(blocco);
                    continue;
                }
                Err(b) => b,
            },
            _ => b,
        };
        if let Some(p) = piu {
            if let Some((inp, nuovo_inp)) = input_da_piegare(&b, p.input, cartella) {
                let id = b["id"].as_str().unwrap_or("").to_string();
                tolti += lunghezza_json(&inp) as i64 - lunghezza_json(&nuovo_inp) as i64;
                scritture.push((format!("{id}.input.json"), pyjson::dumps(&inp, &pyjson::UNICODE)));
                conta.input += 1;
                let mut o = b.clone();
                o["input"] = nuovo_inp;
                nuovo.push(o);
                continue;
            }
            if p.ripristinati && ruolo(m) == Some("user") {
                if let Some((testo, sost, nome)) = ripristinato(&b, soglia, cartella) {
                    tolti += (pyjson::plen(&testo) - pyjson::plen(&sost)) as i64;
                    scritture.push((format!("{nome}.txt"), testo));
                    conta.ripristinati += 1;
                    let mut o = b.clone();
                    o["text"] = Value::String(sost);
                    nuovo.push(o);
                    continue;
                }
            }
        }
        nuovo.push(b);
    }
    if conta.doppi > 0 && nuovo.is_empty() {
        // tutti i blocchi erano promemoria visti: resta un segno, perché il messaggio non resti vuoto
        nuovo.push(json!({"type": "text", "text": tipi::SEGNO}));
        tolti -= pyjson::plen(tipi::SEGNO) as i64;
    }
    (Some(Value::Array(nuovo)), tolti, conta, scritture)
}

fn scorri(messages: &[Value], cartella: &str, soglia: usize, thinking: bool, piu: Option<&Piu>) -> Vec<Esito> {
    // Per ogni messaggio: (contenuto nuovo, risparmio, conteggi, file da scrivere). Non tocca messages.
    // I promemoria visti vengono da tutti i messaggi precedenti, testate comprese, nella forma originale.
    let mut visti: BTreeSet<String> = BTreeSet::new();
    let mut in_testa = false;
    let mut esito = Vec::with_capacity(messages.len());
    for m in messages {
        let testata = in_testa && ruolo(m) == Some("system");
        esito.push(tratta(m, cartella, soglia, thinking, piu, &visti, testata));
        if ruolo(m) == Some("system") {
            visti.extend(ripetibili(m.get("content")));
        }
        in_testa = apre_turno(m) || testata;
    }
    esito
}

fn scrivi_file(cartella: &str, nome: &str, testo: &str) -> io::Result<()> {
    // makedirs(cartella, mode=0o700, exist_ok=True), poi il file come nuovo: un file già presente non si tocca
    crate::crea_cartella_privata(cartella)?;
    let est = nome.rsplit('.').next().unwrap_or("");
    let immagine;
    let dati: &[u8] = if tipi::ESTENSIONI_IMMAGINE.iter().any(|(_, e)| *e == est) {
        // testo è il base64 dell'immagine: come b64decode(validate=True), un base64 guasto non si scrive
        use base64::Engine;
        const B64: base64::engine::GeneralPurpose = base64::engine::GeneralPurpose::new(
            &base64::alphabet::STANDARD,
            base64::engine::GeneralPurposeConfig::new().with_decode_allow_trailing_bits(true),
        );
        match B64.decode(testo) {
            Ok(d) => {
                immagine = d;
                &immagine
            }
            Err(_) => return Ok(()),
        }
    } else {
        testo.as_bytes()
    };
    match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(tipi::percorso(cartella, nome))
    {
        Ok(mut f) => f.write_all(dati),
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => Ok(()),
        Err(e) => Err(e),
    }
}

pub fn risparmi(messages: &[Value], cartella: &str, soglia: usize, thinking: bool, piu: Option<&Piu>) -> Vec<i64> {
    scorri(messages, cartella, soglia, thinking, piu)
        .into_iter()
        .map(|(_, tolti, _, _)| tolti)
        .collect()
}

pub fn piega(
    messages: &mut [Value],
    f: usize,
    cartella: &str,
    soglia: usize,
    thinking: bool,
    piu: Option<&Piu>,
) -> io::Result<Piegato> {
    let f = f.min(messages.len());
    let esito = scorri(&messages[..f], cartella, soglia, thinking, piu);
    let mut totale = Piegato::default();
    for (m, (nuovo, tolti, conta, scritture)) in messages[..f].iter_mut().zip(esito) {
        for (nome, testo) in scritture {
            scrivi_file(cartella, &nome, &testo)?;
        }
        if let Some(c) = nuovo {
            if let Some(oggetto) = m.as_object_mut() {
                oggetto.insert("content".to_string(), c);
            }
        }
        totale.tolti += tolti;
        totale.blocchi += conta.blocchi;
        totale.thinking += conta.thinking;
        totale.input += conta.input;
        totale.doppi += conta.doppi;
        totale.ripristinati += conta.ripristinati;
        totale.immagini += conta.immagini;
    }
    Ok(totale)
}

pub fn coda(caratteri: &[i64], k: f64, t: f64) -> usize {
    if t <= 0.0 {
        return caratteri.len();
    }
    let mut somma: i64 = 0;
    for i in (0..=caratteri.len()).rev() {
        if i < caratteri.len() {
            somma += caratteri[i];
        }
        if k * somma as f64 >= t {
            return i;
        }
    }
    0
}

fn visita(x: &Value, visti: &mut Vec<Value>) {
    match x {
        Value::Object(m) => {
            if let Some(cc) = m.get("cache_control").filter(|v| v.is_object()) {
                visti.push(cc.clone());
            }
            for v in m.values() {
                visita(v, visti);
            }
        }
        Value::Array(a) => {
            for v in a {
                visita(v, visti);
            }
        }
        _ => {}
    }
}

/// I cache_control già nella richiesta (copie), nell'ordine del Python.
pub fn punti(body: &Value) -> Vec<Value> {
    // I cache_control già nella richiesta, nell'ordine: livello alto, sistema, tool, messaggi.
    // Prende ogni chiave cache_control a qualunque livello: se sbaglia, sbaglia per eccesso.
    let mut visti = Vec::new();
    if let Some(cc) = body.get("cache_control").filter(|v| v.is_object()) {
        visti.push(cc.clone());
    }
    for parte in ["system", "tools", "messages"] {
        if let Some(v) = body.get(parte) {
            visita(v, &mut visti);
        }
    }
    visti
}

/// (indice del messaggio, punti aggiunti) o None.
pub fn segna(messages: &mut [Value], indice: usize, modello: &Value) -> Option<(usize, usize)> {
    // Mette una copia di modello come cache_control sull'ultimo blocco adatto del messaggio a indice, o del più
    // vicino tra i 5 che lo precedono. I contenuti a stringa non si toccano.
    let alto = indice.min(messages.len().checked_sub(1)?);
    for i in (indice.saturating_sub(5)..=alto).rev() {
        let Some(elementi) = messages[i].get_mut("content").and_then(Value::as_array_mut) else {
            continue;
        };
        for b in elementi.iter_mut().rev() {
            if !b.is_object() {
                continue;
            }
            if b.get("cache_control").is_some_and(Value::is_object) {
                return Some((i, 0));
            }
            let tipo_b = tipo(b);
            if matches!(tipo_b, Some("tool_use") | Some("tool_result")) || (tipo_b == Some("text") && vero(b.get("text"))) {
                b["cache_control"] = modello.clone();
                return Some((i, 1));
            }
        }
    }
    None
}

// --- secondo livello: i turni vecchi si chiudono, restano messaggio dell'utente, testata, promemoria e finale

pub fn inizi_turno(messages: &[Value]) -> Vec<usize> {
    messages
        .iter()
        .enumerate()
        .filter(|(_, m)| apre_turno(m))
        .map(|(i, _)| i)
        .collect()
}

fn turni<V: Borrow<Value>>(messages: &[V]) -> Vec<(usize, usize)> {
    // (inizio, fine esclusa) di ogni turno; i messaggi prima del primo inizio non stanno in nessun turno
    let inizi: Vec<usize> = messages
        .iter()
        .enumerate()
        .filter(|(_, m)| apre_turno(<V as Borrow<Value>>::borrow(*m)))
        .map(|(i, _)| i)
        .collect();
    inizi
        .iter()
        .enumerate()
        .map(|(k, &s)| (s, inizi.get(k + 1).copied().unwrap_or(messages.len())))
        .collect()
}

fn blocchi(m: &Value) -> Vec<&Value> {
    match m.get("content") {
        Some(Value::Array(c)) => c.iter().filter(|b| b.is_object()).collect(),
        _ => Vec::new(),
    }
}

fn e_finale(m: &Value) -> bool {
    // assistant con un text e senza tool_use: la risposta che resta del turno
    if ruolo(m) != Some("assistant") {
        return false;
    }
    match m.get("content") {
        Some(Value::String(_)) => true,
        Some(Value::Array(c)) => {
            !c.iter().any(|b| tipo(b) == Some("tool_use")) && c.iter().any(|b| tipo(b) == Some("text"))
        }
        _ => false,
    }
}

fn solo_testo(content: Option<&Value>) -> bool {
    match content {
        Some(Value::String(_)) => true,
        Some(Value::Array(c)) => c.iter().all(|b| tipo(b) == Some("text")),
        _ => false,
    }
}

fn chiudibile(intermedi: &[Value]) -> bool {
    // ogni intermedio è di un tipo noto, e ogni tool_use ha il suo tool_result tra gli intermedi e viceversa
    let mut usi: Vec<String> = Vec::new();
    let mut risultati: Vec<String> = Vec::new();
    for m in intermedi {
        match ruolo(m) {
            Some("system") => continue,
            Some("assistant") => {
                let c = match m.get("content") {
                    Some(Value::String(_)) => continue,
                    Some(Value::Array(c)) => c,
                    _ => return false,
                };
                for b in c {
                    let t = tipo(b);
                    if !t.is_some_and(|t| TIPI_ASSISTENTE.contains(&t)) {
                        return false;
                    }
                    if t == Some("tool_use") {
                        match b.get("id").and_then(Value::as_str) {
                            Some(id) => usi.push(id.to_string()),
                            None => return false,
                        }
                    }
                }
            }
            Some("user") => {
                let Some(Value::Array(c)) = m.get("content") else {
                    return false;
                };
                for b in c {
                    if tipo(b) == Some("tool_result") {
                        let Some(id) = b.get("tool_use_id").and_then(Value::as_str) else {
                            return false;
                        };
                        if !solo_testo(b.get("content")) {
                            return false;
                        }
                        risultati.push(id.to_string());
                    } else if !(tipo(b) == Some("text")
                        && b.get("text").and_then(Value::as_str).is_some_and(|t| t.starts_with("<system-reminder>")))
                    {
                        return false;
                    }
                }
            }
            _ => return false,
        }
    }
    usi.sort();
    risultati.sort();
    usi == risultati
}

fn chiusura(messages: &[Value], s: usize, e: usize) -> Option<(usize, usize, Vec<usize>, String)> {
    // (fine della testata, indice del finale, indici dei tolti, nome del file del turno) se il turno [s, e) si chiude
    let mut t = s + 1;
    while t < e && ruolo(&messages[t]) == Some("system") {
        t += 1;
    }
    let mut f = e - 1;
    while f >= t && ruolo(&messages[f]) == Some("system") {
        f -= 1;
    }
    if f < t || !e_finale(&messages[f]) || !chiudibile(&messages[t..f]) {
        return None;
    }
    let tolti: Vec<usize> = (t..f).filter(|&i| ruolo(&messages[i]) != Some("system")).collect();
    if tolti.is_empty() {
        return None;
    }
    let canonico_tolti = canonico(&Value::Array(tolti.iter().map(|&i| messages[i].clone()).collect()));
    if pyjson::plen(&canonico_tolti) <= tipi::SOGLIA_TURNO {
        return None;
    }
    let h = sha1_smol::Sha1::from(canonico_tolti.as_bytes()).digest().to_string();
    Some((t, f, tolti, format!("turno_{}.json", &h[..16])))
}

/// Gli indici di Livello.indici e le Elem::Orig si riferiscono a messages.
pub fn livello2(
    messages: &[Value],
    da: usize,
    f2: usize,
    cartella: &str,
    protetti: &BTreeSet<usize>,
    scrivi: bool,
) -> io::Result<(Vec<Elem>, Livello)> {
    // Chiude i turni interi in [da, f2) che non iniziano in protetti: restano testata, promemoria e finale.
    // Non tocca messages. Con scrivi il dettaglio di ogni turno va in cartella, come file nuovo.
    let mut nuovi: Vec<Elem> = Vec::new();
    let mut info = Livello::default();
    let mut fine = 0;
    for (s, e) in turni(messages) {
        if s < da || e > f2 || protetti.contains(&s) {
            continue;
        }
        let Some((t, f, tolti, nome)) = chiusura(messages, s, e) else {
            continue;
        };
        let elenco = Value::Array(tolti.iter().map(|&i| messages[i].clone()).collect());
        let testo = pyjson::dumps(&sgombra(&elenco), &pyjson::RIENTRO1);
        let nota = tipi::formatta(tipi::NOTA_TURNO, tolti.len(), &tipi::percorso(cartella, &nome));
        if scrivi {
            scrivi_file(cartella, &nome, &testo)?;
        }
        nuovi.extend((fine..t).map(Elem::Orig));
        info.note += pyjson::plen(&nota);
        nuovi.push(Elem::Nuovo(json!({"role": "system", "content": nota})));
        nuovi.extend((t..f).filter(|&i| ruolo(&messages[i]) == Some("system")).map(Elem::Orig));
        fine = f;
        info.indici.extend(tolti);
        info.turni += 1;
    }
    nuovi.extend((fine..messages.len()).map(Elem::Orig));
    Ok((nuovi, info))
}

pub fn riletti(messages: &[Value], cartella: &str, recenti: usize) -> BTreeSet<usize> {
    // Gli inizi dei turni di cui uno degli ultimi `recenti` turni ha riletto un file del fold: un risultato,
    // un input o il file di un turno chiuso.
    let intervalli = turni(messages);
    let mut origine: BTreeMap<String, usize> = BTreeMap::new();
    for &(s, e) in &intervalli {
        for m in &messages[s..e] {
            for b in blocchi(m) {
                if tipo(b) == Some("tool_use") {
                    if let Some(id) = b.get("id").and_then(Value::as_str) {
                        origine.insert(tipi::percorso(cartella, &format!("{id}.txt")), s);
                        origine.insert(tipi::percorso(cartella, &format!("{id}.input.json")), s);
                    }
                }
            }
        }
        if let Some((_, _, _, nome)) = chiusura(messages, s, e) {
            origine.insert(tipi::percorso(cartella, &nome), s);
        }
    }
    let ultimi: &[(usize, usize)] = if recenti > 0 {
        &intervalli[intervalli.len().saturating_sub(recenti)..]
    } else {
        &[]
    };
    let mut letti: BTreeSet<usize> = BTreeSet::new();
    for &(s, e) in ultimi {
        for m in &messages[s..e] {
            for b in blocchi(m) {
                if tipo(b) != Some("tool_use") {
                    continue;
                }
                if let Some(input) = b.get("input").and_then(Value::as_object) {
                    for v in input.values() {
                        if let Some(inizio) = v.as_str().and_then(|p| origine.get(p)) {
                            letti.insert(*inizio);
                        }
                    }
                }
            }
        }
    }
    letti
}

// --- terzo livello: i turni scelti, interi, vanno in un file; al loro posto una riga per turno

fn testo_utente(m: &Value) -> String {
    // il testo dell'utente che apre il turno, senza promemoria, con gli spazi compressi
    let pezzi: Vec<&str> = match m.get("content") {
        Some(Value::String(s)) => vec![s.as_str()],
        _ => blocchi(m)
            .into_iter()
            .filter(|b| tipo(b) == Some("text"))
            .filter_map(|b| b.get("text").and_then(Value::as_str))
            .collect(),
    };
    let testi: Vec<&str> = pezzi.into_iter().filter(|t| !t.starts_with("<system-reminder>")).collect();
    pyjson::testa(&pyjson::comprimi_spazi(&testi.join(" ")), tipi::TESTO_LUNGO).to_string()
}

fn riga_lungo(testo: &str, path: &str) -> String {
    // LINEA_LUNGO con {testo} e {path} sostituiti in un solo passaggio (non a catena)
    let (prima, dopo) = tipi::LINEA_LUNGO.split_once("{testo}").expect("LINEA_LUNGO contiene {testo}");
    let (mezzo, fine) = dopo.split_once("{path}").expect("LINEA_LUNGO contiene {path}");
    format!("{prima}{testo}{mezzo}{path}{fine}")
}

pub fn livello3(
    messages: &[Value],
    base: Option<Vec<Elem>>,
    chiudi: &BTreeSet<usize>,
    cartella: &str,
    scrivi: bool,
) -> io::Result<(Vec<Elem>, Livello)> {
    // Archivia interi i turni che iniziano con un messaggio di chiudi (per indice in messages), tranne il primo e
    // quello che arriva a fine lista. Ogni turno va in un file lungo_<hash>.json; per ogni serie di turni consecutivi
    // resta un messaggio di sistema con una riga per turno, subito dopo il messaggio dell'utente che apre il turno
    // seguente. Non tocca messages. Con scrivi i turni vanno in cartella, come file nuovi.
    let base = base.unwrap_or_else(|| (0..messages.len()).map(Elem::Orig).collect());
    let lista: Vec<&Value> = base
        .iter()
        .map(|e| match e {
            Elem::Orig(i) => &messages[*i],
            Elem::Nuovo(v) => v,
        })
        .collect();
    // (inizio, fine esclusa, nome del file, testo del file, riga) di ogni turno da archiviare
    let mut arch: Vec<(usize, usize, String, String, String)> = Vec::new();
    for (k, (s, e)) in turni(&lista).into_iter().enumerate() {
        if k == 0 || e == lista.len() {
            continue;
        }
        if !matches!(&base[s], Elem::Orig(i) if chiudi.contains(i)) {
            continue;
        }
        let turno = Value::Array(lista[s..e].iter().map(|v| (*v).clone()).collect());
        let h = sha1_smol::Sha1::from(canonico(&turno).as_bytes()).digest().to_string();
        let nome = format!("lungo_{}.json", &h[..16]);
        let testo = pyjson::dumps(&sgombra(&turno), &pyjson::RIENTRO1);
        let riga = riga_lungo(&testo_utente(lista[s]), &tipi::percorso(cartella, &nome));
        arch.push((s, e, nome, testo, riga));
    }
    // gruppi: [inizio, fine esclusa, righe] di ogni serie di turni consecutivi
    let mut gruppi: Vec<(usize, usize, Vec<String>)> = Vec::new();
    for (s, e, _, _, riga) in &arch {
        match gruppi.last_mut() {
            Some(g) if g.1 == *s => {
                g.1 = *e;
                g.2.push(riga.clone());
            }
            _ => gruppi.push((*s, *e, vec![riga.clone()])),
        }
    }
    let mut info = Livello::default();
    let mut nuovi: Vec<Elem> = Vec::new();
    let mut fine = 0;
    for (s, e, righe) in &gruppi {
        let nota = format!("{}{}", tipi::NOTA_LUNGO, righe.concat());
        nuovi.extend((fine..*s).map(|k| base[k].clone()));
        nuovi.push(base[*e].clone());
        info.note += pyjson::plen(&nota);
        nuovi.push(Elem::Nuovo(json!({"role": "system", "content": nota})));
        // i messaggi che aggiungono o tolgono strumenti restano in contesto: l'API rifiuta una tool_removal
        // (o una tool_addition) che nomina uno strumento di cui non vede più l'aggiunta
        nuovi.extend((*s..*e).filter(|&k| strumenti(lista[k])).map(|k| base[k].clone()));
        fine = *e + 1;
    }
    nuovi.extend((fine..base.len()).map(|k| base[k].clone()));
    if scrivi {
        for (_, _, nome, testo, _) in &arch {
            scrivi_file(cartella, nome, testo)?;
        }
    }
    info.indici = arch
        .iter()
        .flat_map(|(s, e, _, _, _)| *s..*e)
        .filter(|&i| !strumenti(lista[i]))
        .collect();
    info.turni = arch.len();
    Ok((nuovi, info))
}

fn strumenti(m: &Value) -> bool {
    // messaggio system che aggiunge o toglie strumenti a metà conversazione
    ruolo(m) == Some("system")
        && blocchi(m)
            .iter()
            .any(|b| tipo(b).is_some_and(|t| tipi::STRUMENTI.contains(&t)))
}

/// Costruisce la lista finale spostando (senza copiare) i messaggi originali citati da Elem::Orig.
pub fn materializza(messages: Vec<Value>, elems: Vec<Elem>) -> Vec<Value> {
    let mut messages = messages;
    elems
        .into_iter()
        .map(|e| match e {
            Elem::Orig(i) => std::mem::take(&mut messages[i]),
            Elem::Nuovo(v) => v,
        })
        .collect()
}

pub fn file_toccati(messages: &[Value], i: usize, j: usize) -> BTreeSet<String> {
    // i percorsi di file negli input dei tool_use tra i e j (j escluso)
    let fine = j.min(messages.len());
    let mut letti: BTreeSet<String> = BTreeSet::new();
    for m in &messages[i.min(fine)..fine] {
        for b in blocchi(m) {
            if tipo(b) != Some("tool_use") {
                continue;
            }
            if let Some(input) = b.get("input").and_then(Value::as_object) {
                for k in ["file_path", "path", "notebook_path"] {
                    if let Some(p) = input.get(k).and_then(Value::as_str) {
                        letti.insert(p.to_string());
                    }
                }
            }
        }
    }
    letti
}
