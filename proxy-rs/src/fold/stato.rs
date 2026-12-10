//! Impostazioni (fold.json sopra i PREDEFINITI di fold_tipi.py) e stato per conversazione (stato.json).
//! stato.json resta leggibile dal Python e viceversa: il Rust subentra senza perdere lo stato.
use crate::pyjson::{dumps, ASCII};
use crate::tipi::K_INIZIALE;
use indexmap::IndexMap;
use serde_json::{Map, Number, Value};
use std::fs;
use std::io;
use std::path::Path;
use std::time::SystemTime;

/// FINESTRA_BASE di fold_tipi.py
const FINESTRA_BASE: f64 = 400000.0;

/// PREDEFINITI di fold_tipi.py, stessi nomi. Una voce di fold.json di tipo sbagliato lascia il predefinito.
#[derive(Clone, Debug, PartialEq)]
pub struct Cfg {
    pub sessioni: Vec<String>,
    pub asciutto: bool,
    pub coda: f64,
    pub alta: f64,
    pub guadagno: f64,
    pub freddo: f64,
    pub turno: bool,
    pub guadagno_turno: f64,
    pub minimo: f64,
    pub provoca: bool,
    pub pausa_provoca: f64,
    pub thinking: bool,
    pub punti: bool,
    pub input: usize,
    pub doppi: bool,
    pub ripristinati: bool,
    pub immagini: bool,
    pub livello2: bool,
    pub tieni2: usize,
    pub recenti2: usize,
    pub livello2_turno: bool,
    pub tieni_turno: usize,
    pub blocchi_turno: usize,
    pub lungo: bool,
    pub soglia_lungo: f64,
    pub obiettivo_lungo: f64,
    pub tieni_lungo: usize,
    pub soglia: usize,
    pub urgente: f64,
    /// nell'ordine del dizionario: opus, fable, sonnet, haiku
    pub finestre: Vec<(String, f64)>,
}

impl Cfg {
    pub fn predefiniti() -> Cfg {
        Cfg {
            sessioni: Vec::new(),
            asciutto: false,
            coda: 30000.0,
            alta: 250000.0,
            guadagno: 20000.0,
            freddo: 3600.0,
            turno: true,
            guadagno_turno: 20000.0,
            minimo: 150000.0,
            provoca: true,
            pausa_provoca: 600.0,
            thinking: true,
            punti: true,
            input: 2000,
            doppi: true,
            ripristinati: true,
            immagini: true,
            livello2: true,
            tieni2: 2,
            recenti2: 3,
            livello2_turno: false,
            tieni_turno: 1,
            blocchi_turno: 18,
            lungo: true,
            soglia_lungo: 210000.0,
            obiettivo_lungo: 150000.0,
            tieni_lungo: 3,
            soglia: 800,
            urgente: 300000.0,
            finestre: vec![
                ("opus".to_string(), 400000.0),
                ("fable".to_string(), 400000.0),
                ("sonnet".to_string(), 250000.0),
                ("haiku".to_string(), 200000.0),
            ],
        }
    }
    /// cfg.update(voci di fold.json che stanno nei PREDEFINITI)
    pub fn aggiorna(&mut self, json: &Map<String, Value>) {
        for (chiave, v) in json {
            match chiave.as_str() {
                "sessioni" => {
                    if let Some(a) = v.as_array() {
                        let stringhe: Option<Vec<String>> =
                            a.iter().map(|x| x.as_str().map(str::to_string)).collect();
                        if let Some(s) = stringhe {
                            self.sessioni = s;
                        }
                    }
                }
                "asciutto" => in_bool(v, &mut self.asciutto),
                "coda" => in_f64(v, &mut self.coda),
                "alta" => in_f64(v, &mut self.alta),
                "guadagno" => in_f64(v, &mut self.guadagno),
                "freddo" => in_f64(v, &mut self.freddo),
                "turno" => in_bool(v, &mut self.turno),
                "guadagno_turno" => in_f64(v, &mut self.guadagno_turno),
                "minimo" => in_f64(v, &mut self.minimo),
                "provoca" => in_bool(v, &mut self.provoca),
                "pausa_provoca" => in_f64(v, &mut self.pausa_provoca),
                "thinking" => in_bool(v, &mut self.thinking),
                "punti" => in_bool(v, &mut self.punti),
                "input" => in_usize(v, &mut self.input),
                "doppi" => in_bool(v, &mut self.doppi),
                "ripristinati" => in_bool(v, &mut self.ripristinati),
                "immagini" => in_bool(v, &mut self.immagini),
                "livello2" => in_bool(v, &mut self.livello2),
                "tieni2" => in_usize(v, &mut self.tieni2),
                "recenti2" => in_usize(v, &mut self.recenti2),
                "livello2_turno" => in_bool(v, &mut self.livello2_turno),
                "tieni_turno" => in_usize(v, &mut self.tieni_turno),
                "blocchi_turno" => in_usize(v, &mut self.blocchi_turno),
                "lungo" => in_bool(v, &mut self.lungo),
                "soglia_lungo" => in_f64(v, &mut self.soglia_lungo),
                "obiettivo_lungo" => in_f64(v, &mut self.obiettivo_lungo),
                "tieni_lungo" => in_usize(v, &mut self.tieni_lungo),
                "soglia" => in_usize(v, &mut self.soglia),
                "urgente" => in_f64(v, &mut self.urgente),
                "finestre" => {
                    if let Some(o) = v.as_object() {
                        let finestre: Option<Vec<(String, f64)>> = o
                            .iter()
                            .map(|(nome, w)| w.as_f64().map(|w| (nome.clone(), w)))
                            .collect();
                        if let Some(f) = finestre {
                            self.finestre = f;
                        }
                    }
                }
                _ => {}
            }
        }
    }
    /// Il dizionario del Python, chiavi nell'ordine dei PREDEFINITI; un f64 intero si scrive come intero.
    pub fn a_json(&self) -> Value {
        let mut m = Map::new();
        m.insert(
            "sessioni".to_string(),
            Value::Array(self.sessioni.iter().map(|s| Value::String(s.clone())).collect()),
        );
        m.insert("asciutto".to_string(), Value::Bool(self.asciutto));
        m.insert("coda".to_string(), f64_intero(self.coda));
        m.insert("alta".to_string(), f64_intero(self.alta));
        m.insert("guadagno".to_string(), f64_intero(self.guadagno));
        m.insert("freddo".to_string(), f64_intero(self.freddo));
        m.insert("turno".to_string(), Value::Bool(self.turno));
        m.insert("guadagno_turno".to_string(), f64_intero(self.guadagno_turno));
        m.insert("minimo".to_string(), f64_intero(self.minimo));
        m.insert("provoca".to_string(), Value::Bool(self.provoca));
        m.insert("pausa_provoca".to_string(), f64_intero(self.pausa_provoca));
        m.insert("thinking".to_string(), Value::Bool(self.thinking));
        m.insert("punti".to_string(), Value::Bool(self.punti));
        m.insert("input".to_string(), Value::from(self.input));
        m.insert("doppi".to_string(), Value::Bool(self.doppi));
        m.insert("ripristinati".to_string(), Value::Bool(self.ripristinati));
        m.insert("immagini".to_string(), Value::Bool(self.immagini));
        m.insert("livello2".to_string(), Value::Bool(self.livello2));
        m.insert("tieni2".to_string(), Value::from(self.tieni2));
        m.insert("recenti2".to_string(), Value::from(self.recenti2));
        m.insert("livello2_turno".to_string(), Value::Bool(self.livello2_turno));
        m.insert("tieni_turno".to_string(), Value::from(self.tieni_turno));
        m.insert("blocchi_turno".to_string(), Value::from(self.blocchi_turno));
        m.insert("lungo".to_string(), Value::Bool(self.lungo));
        m.insert("soglia_lungo".to_string(), f64_intero(self.soglia_lungo));
        m.insert("obiettivo_lungo".to_string(), f64_intero(self.obiettivo_lungo));
        m.insert("tieni_lungo".to_string(), Value::from(self.tieni_lungo));
        m.insert("soglia".to_string(), Value::from(self.soglia));
        m.insert("urgente".to_string(), f64_intero(self.urgente));
        m.insert(
            "finestre".to_string(),
            Value::Object(
                self.finestre
                    .iter()
                    .map(|(nome, w)| (nome.clone(), f64_intero(*w)))
                    .collect(),
            ),
        );
        Value::Object(m)
    }
    /// _per_modello: None se la finestra del modello è FINESTRA_BASE (il Python ritorna lo stesso cfg).
    pub fn per_modello(&self, modello: Option<&str>) -> Option<Cfg> {
        let modello = modello?;
        let w = self
            .finestre
            .iter()
            .find(|(nome, _)| modello.contains(nome.as_str()))
            .map_or(FINESTRA_BASE, |(_, w)| *w);
        if w == FINESTRA_BASE {
            return None;
        }
        let scala = |v: f64| (v * w / FINESTRA_BASE).trunc();
        let mut c = self.clone();
        c.alta = scala(c.alta);
        c.minimo = scala(c.minimo);
        c.soglia_lungo = scala(c.soglia_lungo);
        c.obiettivo_lungo = scala(c.obiettivo_lungo);
        c.urgente = scala(c.urgente);
        Some(c)
    }
}

fn in_bool(v: &Value, campo: &mut bool) {
    if let Some(b) = v.as_bool() {
        *campo = b;
    }
}

fn in_f64(v: &Value, campo: &mut f64) {
    if let Some(x) = v.as_f64() {
        *campo = x;
    }
}

fn in_usize(v: &Value, campo: &mut usize) {
    if let Some(n) = intero(v) {
        *campo = n;
    }
}

/// Un intero non negativo; accetta anche un float con valore intero.
fn intero(v: &Value) -> Option<usize> {
    if let Some(n) = v.as_u64() {
        return usize::try_from(n).ok();
    }
    let f = v.as_f64()?;
    if f >= 0.0 && f.fract() == 0.0 && f < usize::MAX as f64 {
        Some(f as usize)
    } else {
        None
    }
}

/// Un f64 intero si scrive come intero, come il dizionario del Python con i valori interi.
fn f64_intero(f: f64) -> Value {
    if f.fract() == 0.0 && f.abs() < 9.0e15 {
        Value::from(f as i64)
    } else {
        da_f64(f)
    }
}

/// Un float come lo scrive json.dumps (la forma la dà pyjson::numero).
fn da_f64(f: f64) -> Value {
    Number::from_f64(f).map_or(Value::Null, Value::Number)
}

/// fold.json riletto quando cambia mtime (_impostazioni).
#[derive(Debug, Default)]
pub struct Impostazioni {
    pub letta: Option<(Option<SystemTime>, Cfg)>,
}

impl Impostazioni {
    pub fn leggi(&mut self, base: &str) -> io::Result<&Cfg> {
        let percorso = Path::new(base).join("fold.json");
        let mtime = match fs::metadata(&percorso) {
            Ok(m) => Some(m.modified()?),
            Err(e) if e.kind() == io::ErrorKind::NotFound => None,
            Err(e) => return Err(e),
        };
        let ricarica = match &self.letta {
            None => true,
            Some((vecchio, _)) => *vecchio != mtime,
        };
        if ricarica {
            let mut cfg = Cfg::predefiniti();
            if mtime.is_some() {
                let testo = fs::read_to_string(&percorso)?;
                let dati: Value = serde_json::from_str(&testo).map_err(invalido)?;
                let oggetto = dati
                    .as_object()
                    .ok_or_else(|| non_valido("fold.json non è un oggetto"))?;
                cfg.aggiorna(oggetto);
            }
            self.letta = Some((mtime, cfg));
        }
        match &self.letta {
            Some((_, cfg)) => Ok(cfg),
            None => Err(non_valido("impostazioni non caricate")),
        }
    }
}

/// Il punto di cache "P" del Python: None, un intero (forma vecchia) o [messaggio, blocco].
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Punto {
    Nessuno,
    Indice(usize),
    Coppia(usize, Option<usize>),
}

/// Una conversazione (_conv del Python). Le voci che il Python aggiunge solo a volte hanno qui un valore neutro.
#[derive(Clone, Debug, PartialEq)]
pub struct Conv {
    pub chiave: String,
    pub f: usize,
    pub impronta: Option<String>,
    pub k: f64,
    pub t: Option<f64>,
    pub ctx: Option<i64>,
    pub car: Vec<i64>,
    pub ris: Vec<i64>,
    pub forza: bool,
    pub t_provoca: Option<f64>,
    pub p: Punto,
    pub rotta: bool,
    /// [da, F2, protetti]
    pub l2: (usize, usize, Vec<usize>),
    pub senza_l2: bool,
    pub a: Option<usize>,
    pub t_a: Option<f64>,
    pub l3: Vec<usize>,
    pub cieca: bool,
    pub ultimo_id: Option<String>,
    /// gli ultimi RECENTI identificativi, il più recente in fondo (voce "recenti")
    pub recenti: Vec<String>,
    pub lungo_vuoto: Option<i64>,
    pub senza_punti: bool,
}

impl Conv {
    /// _conv(chiave) del Python
    pub fn nuova(chiave: &str) -> Conv {
        Conv {
            chiave: chiave.to_string(),
            f: 0,
            impronta: None,
            k: K_INIZIALE,
            t: None,
            ctx: None,
            car: Vec::new(),
            ris: Vec::new(),
            forza: false,
            t_provoca: None,
            p: Punto::Nessuno,
            rotta: false,
            l2: (0, 0, Vec::new()),
            senza_l2: false,
            a: None,
            t_a: None,
            l3: Vec::new(),
            cieca: false,
            ultimo_id: None,
            recenti: Vec::new(),
            lungo_vuoto: None,
            senza_punti: false,
        }
    }
}

/// Ultimi identificativi di ogni conversazione su disco (RECENTI di fold.py).
pub const RECENTI: usize = 4;

/// Le conversazioni di una sessione da <cartella>/stato.json (vuoto se il file manca), come _convs: cieca vera,
/// ultimo_id dalla voce "id".
pub fn carica(cartella: &str) -> io::Result<IndexMap<String, Conv>> {
    let percorso = Path::new(cartella).join("stato.json");
    let testo = match fs::read_to_string(&percorso) {
        Ok(t) => t,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(IndexMap::new()),
        Err(e) => return Err(e),
    };
    let dati: Value = serde_json::from_str(&testo).map_err(invalido)?;
    let oggetto = dati
        .as_object()
        .ok_or_else(|| non_valido("stato.json non è un oggetto"))?;
    let mut convs = IndexMap::new();
    for (chiave, s) in oggetto {
        convs.insert(chiave.clone(), conv_da_json(chiave, s)?);
    }
    Ok(convs)
}

/// Una voce di stato.json. Le chiavi assenti o null prendono il default del Python; un valore di tipo sbagliato è un errore.
fn conv_da_json(chiave: &str, s: &Value) -> io::Result<Conv> {
    let o = s
        .as_object()
        .ok_or_else(|| non_valido("voce di stato.json non è un oggetto"))?;
    let mut c = Conv::nuova(chiave);
    c.f = opz(o, "F", intero)?.ok_or_else(|| non_valido("F mancante"))?;
    c.impronta = opz(o, "impronta", |v| v.as_str().map(str::to_string))?;
    c.k = opz(o, "k", Value::as_f64)?.unwrap_or(K_INIZIALE);
    c.t = opz(o, "t", Value::as_f64)?;
    c.p = opz(o, "P", punto)?.unwrap_or(Punto::Nessuno);
    c.rotta = opz(o, "rotta", Value::as_bool)?.unwrap_or(false);
    c.l2 = opz(o, "L2", l2_da_json)?.unwrap_or((0, 0, Vec::new()));
    c.senza_l2 = opz(o, "senza_l2", Value::as_bool)?.unwrap_or(false);
    c.a = opz(o, "A", intero)?;
    c.t_a = opz(o, "tA", Value::as_f64)?;
    c.l3 = opz(o, "L3", lista_usize)?.unwrap_or_default();
    c.ultimo_id = opz(o, "id", |v| v.as_str().map(str::to_string))?.filter(|id| !id.is_empty());
    c.ctx = opz(o, "ctx", Value::as_i64)?;
    c.lungo_vuoto = opz(o, "lungo_vuoto", Value::as_i64)?;
    let mut recenti: Vec<String> = o
        .get("recenti")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_str).filter(|i| !i.is_empty()).map(str::to_string).collect())
        .unwrap_or_default();
    if let Some(id) = &c.ultimo_id {
        if !recenti.contains(id) {
            recenti.push(id.clone());
        }
    }
    let via = recenti.len().saturating_sub(RECENTI);
    c.recenti = recenti.split_off(via);
    c.cieca = true;
    Ok(c)
}

/// Il valore di una chiave se c'è e non è null, letto con `leggi`; un valore che `leggi` non accetta è un errore.
fn opz<T>(
    o: &Map<String, Value>,
    nome: &str,
    leggi: impl Fn(&Value) -> Option<T>,
) -> io::Result<Option<T>> {
    match o.get(nome) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => leggi(v)
            .map(Some)
            .ok_or_else(|| non_valido(&format!("{nome} di tipo sbagliato"))),
    }
}

fn lista_usize(v: &Value) -> Option<Vec<usize>> {
    v.as_array()?.iter().map(intero).collect()
}

/// [da, F2, protetti]
fn l2_da_json(v: &Value) -> Option<(usize, usize, Vec<usize>)> {
    let a = v.as_array()?;
    if a.len() != 3 {
        return None;
    }
    Some((intero(&a[0])?, intero(&a[1])?, lista_usize(&a[2])?))
}

/// None, un intero (forma vecchia) o [messaggio, blocco|null]
fn punto(v: &Value) -> Option<Punto> {
    if let Some(a) = v.as_array() {
        if a.len() != 2 {
            return None;
        }
        let blocco = match &a[1] {
            Value::Null => None,
            x => Some(intero(x)?),
        };
        return Some(Punto::Coppia(intero(&a[0])?, blocco));
    }
    intero(v).map(Punto::Indice)
}

fn punto_a_json(p: Punto) -> Value {
    match p {
        Punto::Nessuno => Value::Null,
        Punto::Indice(i) => Value::from(i),
        Punto::Coppia(i, b) => Value::Array(vec![
            Value::from(i),
            b.map_or(Value::Null, Value::from),
        ]),
    }
}

fn conv_a_json(c: &Conv) -> Value {
    let mut m = Map::new();
    m.insert("F".to_string(), Value::from(c.f));
    m.insert(
        "impronta".to_string(),
        c.impronta.clone().map_or(Value::Null, Value::String),
    );
    m.insert("k".to_string(), da_f64(c.k));
    m.insert("t".to_string(), c.t.map_or(Value::Null, da_f64));
    m.insert("P".to_string(), punto_a_json(c.p));
    m.insert("rotta".to_string(), Value::Bool(c.rotta));
    m.insert(
        "L2".to_string(),
        Value::Array(vec![
            Value::from(c.l2.0),
            Value::from(c.l2.1),
            Value::Array(c.l2.2.iter().map(|&i| Value::from(i)).collect()),
        ]),
    );
    m.insert("senza_l2".to_string(), Value::Bool(c.senza_l2));
    m.insert("A".to_string(), c.a.map_or(Value::Null, Value::from));
    m.insert("tA".to_string(), c.t_a.map_or(Value::Null, da_f64));
    m.insert(
        "L3".to_string(),
        Value::Array(c.l3.iter().map(|&i| Value::from(i)).collect()),
    );
    m.insert(
        "id".to_string(),
        c.ultimo_id.clone().map_or(Value::Null, Value::String),
    );
    m.insert("ctx".to_string(), c.ctx.map_or(Value::Null, Value::from));
    m.insert(
        "lungo_vuoto".to_string(),
        c.lungo_vuoto.map_or(Value::Null, Value::from),
    );
    m.insert(
        "recenti".to_string(),
        Value::Array(c.recenti.iter().cloned().map(Value::String).collect()),
    );
    Value::Object(m)
}

/// _salva: cartella 700, scrittura atomica (stato.json.tmp poi rename), json.dump del Python con le sue chiavi.
pub fn salva(cartella: &str, convs: &IndexMap<String, Conv>) -> io::Result<()> {
    crate::crea_cartella_privata(cartella)?;
    let mut dati = Map::new();
    for (chiave, c) in convs {
        dati.insert(chiave.clone(), conv_a_json(c));
    }
    let cartella = Path::new(cartella);
    let percorso = cartella.join("stato.json");
    let tmp = cartella.join("stato.json.tmp");
    fs::write(&tmp, dumps(&Value::Object(dati), &ASCII))?;
    fs::rename(&tmp, &percorso)
}

fn invalido(e: serde_json::Error) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, e)
}

fn non_valido(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, msg.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, SystemTime};

    fn cartella_prova(nome: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("cf-stato-{}-{}", nome, std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn fixture() -> String {
        fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/dati/stato.json")).unwrap()
    }

    fn imposta_mtime(percorso: &Path, t: SystemTime) {
        fs::OpenOptions::new()
            .write(true)
            .open(percorso)
            .unwrap()
            .set_modified(t)
            .unwrap();
    }

    #[test]
    fn salva_riproduce_il_file_python() {
        let dir = cartella_prova("salva");
        let base = dir.to_str().unwrap();
        fs::write(dir.join("stato.json"), fixture()).unwrap();
        let convs = carica(base).unwrap();
        salva(base, &convs).unwrap();
        assert_eq!(fs::read_to_string(dir.join("stato.json")).unwrap(), fixture());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn predefiniti_in_json() {
        let v = Cfg::predefiniti().a_json();
        assert_eq!(v["alta"].as_i64(), Some(250000));
        assert_eq!(v["finestre"]["opus"].as_i64(), Some(400000));
    }

    #[test]
    fn per_modello_scala_e_base() {
        let c = Cfg::predefiniti();
        let s = c.per_modello(Some("claude-sonnet-5-5")).unwrap();
        assert_eq!(s.alta, 156250.0);
        assert_eq!(s.urgente, 187500.0);
        let h = c.per_modello(Some("claude-haiku-5-5")).unwrap();
        assert_eq!(h.soglia_lungo, 105000.0);
        assert!(c.per_modello(Some("claude-opus-5-5")).is_none());
        assert!(c.per_modello(None).is_none());
        assert!(c.per_modello(Some("ignoto")).is_none());
    }

    #[test]
    fn leggi_rilegge_solo_se_cambia_mtime() {
        let dir = cartella_prova("leggi");
        let base = dir.to_str().unwrap();
        let file = dir.join("fold.json");
        let mut imp = Impostazioni::default();
        assert_eq!(imp.leggi(base).unwrap().alta, 250000.0);
        fs::write(&file, r#"{"alta": 100000}"#).unwrap();
        let t1 = fs::metadata(&file).unwrap().modified().unwrap();
        assert_eq!(imp.leggi(base).unwrap().alta, 100000.0);
        fs::write(&file, r#"{"alta": 90000}"#).unwrap();
        imposta_mtime(&file, t1);
        assert_eq!(imp.leggi(base).unwrap().alta, 100000.0);
        imposta_mtime(&file, t1 + Duration::from_secs(10));
        assert_eq!(imp.leggi(base).unwrap().alta, 90000.0);
        let _ = fs::remove_dir_all(&dir);
    }
}
