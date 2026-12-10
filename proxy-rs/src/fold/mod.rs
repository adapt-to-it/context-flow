//! Fold in servizio: porta di proxy/fold.py (richiesta, risposta, riserva, rifiutata; _create, _continue, _intera).
pub mod stato;

use self::stato::{Cfg, Conv, Punto};
use crate::nucleo::{self, Elem, Livello, Piu};
use crate::ombra;
use crate::pyjson::{dumps, COMPATTO};
use crate::tipi::{ID_VALIDO, K_MAX, K_MIN, PUNTI_MAX, TTL_CACHE};
use crate::{Piega, Rec};
use indexmap::IndexMap;
use regex::bytes::Regex;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock, PoisonError};
use std::time::Instant;

const MAX_IDS: usize = 20000; // identificativi di messaggio ricordati per ritrovare la conversazione di un continue
const MAX_SEGUITE: usize = 64; // richieste seguite in attesa della fine dello stream
const MAX_BUFFER: usize = 65536; // byte di stream accumulati per una richiesta seguita; oltre si rinuncia alla taratura

pub struct Fold {
    /// BASE del Python: CF_FOLD o ~/.claude/context-flow
    pub base: String,
    /// orologio finto delle prove (m.ora del Python); None = adesso()
    pub orologio: Mutex<Option<f64>>,
    stato: Mutex<Interno>,
    /// un corpo grande alla volta in memoria come albero JSON: il picco di RAM non cresce con le richieste in volo
    analisi: Mutex<()>,
}

/// Corpi da qui in su si analizzano uno alla volta (sotto, l'albero JSON pesa poco).
const CORPO_IN_FILA: usize = 256 * 1024;

/// Lo stato di modulo del Python (_cfg, _sessioni, _ids, _seguite), sotto un solo lock come _lock.
struct Interno {
    /// _cfg: fold.json sopra PREDEFINITI, riletto quando cambia mtime
    cfg: stato::Impostazioni,
    /// _sessioni: sessione -> {chiave: conversazione}, caricate dal disco al primo uso
    sessioni: HashMap<String, IndexMap<String, Conv>>,
    /// _ids: identificativo di messaggio -> (sessione, chiave della conversazione)
    ids: IndexMap<String, (String, String)>,
    /// _seguite: id della richiesta -> richiesta in attesa della fine dello stream
    seguite: IndexMap<u64, Seguita>,
}

/// Una richiesta seguita (_segui del Python), con i soli dati che servono a risposta, riserva e rifiutata.
struct Seguita {
    sessione: String,
    chiave: String,
    inviati: Option<i64>,
    buf: Vec<u8>,
    segnati: usize,
    riserva: Option<Vec<u8>>,
    inviati1: Option<i64>,
}

/// Esito di piega() con i campi del dizionario Python: blocchi e thinking sono None in asciutto.
struct Pieg {
    tolti: i64,
    blocchi: Option<usize>,
    thinking: Option<usize>,
    input: usize,
    doppi: usize,
    ripristinati: usize,
    immagini: usize,
}

/// Quale punto di cache è in ordine di segnatura (identità del Python: punto is f, punto is pa).
#[derive(Clone, Copy, PartialEq)]
enum Chi {
    P,
    F,
    Pa,
}

impl Fold {
    pub fn nuovo(base: String) -> Fold {
        Fold {
            base,
            orologio: Mutex::new(None),
            stato: Mutex::new(Interno {
                cfg: stato::Impostazioni::default(),
                sessioni: HashMap::new(),
                ids: IndexMap::new(),
                seguite: IndexMap::new(),
            }),
            analisi: Mutex::new(()),
        }
    }

    /// BASE dall'ambiente, come il Python.
    pub fn da_ambiente() -> Fold {
        let base = match std::env::var("CF_FOLD") {
            Ok(v) if !v.is_empty() => v,
            _ => {
                crate::casa().join(".claude").join("context-flow").to_string_lossy().into_owned()
            }
        };
        Fold::nuovo(base)
    }

    /// _impostazioni() del Python, per le prove.
    pub fn impostazioni(&self) -> Result<Cfg, String> {
        let mut guard = self.blocca();
        let st = &mut *guard;
        st.cfg.leggi(&self.base).map(|c| c.clone()).map_err(|e| e.to_string())
    }

    fn blocca(&self) -> MutexGuard<'_, Interno> {
        self.stato.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// ora(): l'orologio finto se c'è, altrimenti l'orologio vero.
    fn ora(&self) -> f64 {
        let o = *self.orologio.lock().unwrap_or_else(PoisonError::into_inner);
        o.unwrap_or_else(crate::adesso)
    }

    /// _convs(sessione) del Python: con il lock tenuto, carica lo stato dal disco al primo uso.
    fn carica_sessione(&self, st: &mut Interno, sessione: &str) -> Result<(), String> {
        if st.sessioni.contains_key(sessione) {
            return Ok(());
        }
        let convs = stato::carica(&to_s(cartella_di(&self.base, sessione))).map_err(|e| e.to_string())?;
        for (chiave, conv) in convs.iter() {
            // dopo un riavvio il continue che segue una delle ultime risposte si ricollega
            for id in &conv.recenti {
                st.ids
                    .entry(id.clone())
                    .or_insert_with(|| (sessione.to_string(), chiave.clone()));
            }
        }
        st.sessioni.insert(sessione.to_string(), convs);
        Ok(())
    }

    /// _salva(sessione) del Python: scrittura atomica in stato.json.
    fn salva_sessione(&self, st: &Interno, sessione: &str) -> Result<(), String> {
        match st.sessioni.get(sessione) {
            Some(convs) => stato::salva(&to_s(cartella_di(&self.base, sessione)), convs).map_err(|e| e.to_string()),
            None => Ok(()),
        }
    }

    /// _create(rec, sessione, cfg, body) del Python. Ritorna i byte da inviare, o None.
    fn crea(
        &self,
        st: &mut Interno,
        id: u64,
        rec: &mut Rec,
        sessione: &str,
        cfg: &Cfg,
        body: &mut Value,
    ) -> Result<Option<Vec<u8>>, String> {
        let t0 = self.ora();
        let misura = ombra::misura(body)?;
        let car: Vec<i64> = misura.profilo.iter().map(|p| p.1).collect();
        let fissi = (misura.sistema + misura.tool) as i64;
        let cartella = to_s(cartella_di(&self.base, sessione).join("originali"));
        let soglia = cfg.soglia;
        let thinking = cfg.thinking;
        let chiave = nucleo::chiave(body);
        let mut messaggi = prendi_msgs(body);
        self.carica_sessione(st, sessione)?;
        let convs = st
            .sessioni
            .get_mut(sessione)
            .ok_or_else(|| "sessione non caricata".to_string())?;
        let conv = convs.entry(chiave.clone()).or_insert_with(|| Conv::nuova(&chiave));
        if conv.rotta {
            // l'API ha rifiutato una richiesta piegata di questa conversazione: passa com'è
            rec.insert("fold".to_string(), json!({"conv": chiave8(&chiave), "rotta": true}));
            return Ok(None);
        }
        conv.car = car.clone();
        conv.cieca = false;
        let ris = nucleo::risparmi(&messaggi, &cartella, soglia, thinking, Some(&piu_di(cfg)));
        conv.ris = ris.clone();
        let k = conv.k;
        let mut f = conv.f;
        let azzerata = f > messaggi.len()
            || (f > 0 && conv.impronta.as_ref() != Some(&nucleo::impronta(&messaggi[f - 1])));
        if azzerata {
            // cronologia riscritta (o due conversazioni con lo stesso primo messaggio): si riparte da zero
            f = 0;
            conv.p = Punto::Nessuno;
            conv.l2 = (0, 0, Vec::new());
            conv.a = None;
            conv.l3 = Vec::new();
        }
        let adesso = self.ora();
        let pausa = conv.t.map_or(0.0, |t| adesso - t);
        let primo = f == 0;
        // a inizio turno la frontiera è il messaggio dell'utente
        let inizio = if cfg.turno { inizio_turno(&messaggi) } else { None };
        let c_fine = match inizio {
            Some(i) => i,
            None => nucleo::coda(&car, k, cfg.coda),
        };
        let mut motivo: Option<&'static str> = None;
        if c_fine > f {
            let soglia_libera = if inizio.is_none() { cfg.guadagno } else { cfg.guadagno_turno };
            let libera = k * somma(fetta(&ris, f, c_fine)) as f64 >= soglia_libera;
            let prima = k * ((fissi + somma(&car) - somma(fetta(&ris, 0, f))) as f64);
            if conv.forza && libera {
                motivo = Some("provocato");
            } else if matches!(conv.t, Some(t) if adesso - t >= cfg.freddo) {
                motivo = Some("freddo");
            } else if inizio.is_some() {
                motivo = if libera && prima >= cfg.minimo { Some("turno") } else { None };
            } else if libera && prima >= cfg.alta {
                motivo = Some("caldo");
            }
            if motivo.is_some() {
                f = c_fine;
            }
        }
        // l'impronta si prende prima di piegare: piega() modifica i messaggi in place
        let impronta_nuova: Option<String> = if f > 0 {
            Some(nucleo::impronta(
                messaggi
                    .get(f - 1)
                    .ok_or_else(|| "frontiera fuori dalla lista".to_string())?,
            ))
        } else {
            None
        };
        let asciutto = !reale(sessione, cfg);
        let piegato = if asciutto {
            Pieg {
                tolti: somma(fetta(&ris, 0, f)),
                blocchi: None,
                thinking: None,
                input: 0,
                doppi: 0,
                ripristinati: 0,
                immagini: 0,
            }
        } else {
            piega_msgs(&mut messaggi, f, &cartella, cfg)?
        };
        let tolti = piegato.tolti;
        let mut dopo = fissi + somma(&car) - tolti;
        let mut inviati = if asciutto { fissi + somma(&car) } else { dopo };
        // Punti di cache: il punto di Claude Code è l'ultimo cache_control della richiesta
        let cc = segno_cc(&messaggi);
        // il body vede i messaggi piegati, come il Python che li modifica in place: li si rende per leggere e poi li si riprende
        rendi_msgs(body, std::mem::take(&mut messaggi));
        let presenti = nucleo::punti(body);
        let dove: Vec<usize> = conta_per_sezione(body);
        messaggi = prendi_msgs(body);
        let esistenti = presenti.len();
        let modello: Option<Value> = presenti.last().cloned();
        let modello_ok = modello.as_ref().map_or(false, vero);
        let mut segnati: usize = 0;
        let puo = !asciutto
            && cfg.punti
            && f > 0
            && modello_ok
            && !conv.senza_punti
            && (PUNTI_MAX as i64 - esistenti as i64) > 0;
        let mut l2 = conv.l2.clone();
        let attivo2 = cfg.livello2 && !conv.senza_l2;
        let mut a_loc: Option<usize> = None;
        let mut blocchi2: Option<usize> = None;
        // il secondo livello riparte quando tutto si riscrive comunque
        let rifa = motivo == Some("freddo") || (primo && motivo.is_some());
        let mut due: Option<Livello> = None;
        let mut nuovi: Option<Vec<Elem>> = None;
        if attivo2 && rifa {
            let inizi: Vec<usize> = nucleo::inizi_turno(&messaggi).into_iter().filter(|&i| i <= f).collect();
            let f2n = if inizi.len() > cfg.tieni2 { inizi[inizi.len() - 1 - cfg.tieni2] } else { 0 };
            let riletti: Vec<usize> = nucleo::riletti(&messaggi, &cartella, cfg.recenti2).into_iter().collect();
            l2 = (
                if pausa >= TTL_CACHE || primo { 0 } else { l2.0 },
                l2.1.max(f2n),
                riletti,
            );
        } else if attivo2
            && cfg.livello2_turno
            && puo
            && motivo.is_some()
            && inizio.is_some()
            && conv.a.map_or(false, |a| a < messaggi.len())
            && adesso - conv.t_a.unwrap_or(0.0) < TTL_CACHE - 600.0
        {
            let inizi: Vec<usize> = nucleo::inizi_turno(&messaggi).into_iter().filter(|&i| i <= f).collect();
            let f2n = if inizi.len() > cfg.tieni_turno { inizi[inizi.len() - 1 - cfg.tieni_turno] } else { 0 };
            if f2n > l2.1 {
                let mut protetti: BTreeSet<usize> = l2.2.iter().copied().collect();
                protetti.extend(
                    nucleo::riletti(&messaggi, &cartella, cfg.recenti2)
                        .into_iter()
                        .filter(|&i| i >= l2.1),
                );
                let (prova, d) = nucleo::livello2(&messaggi, l2.0, f2n, &cartella, &protetti, false)
                    .map_err(|e| e.to_string())?;
                let a = ultimo_segnabile(&messaggi, f2n, &d.indici);
                blocchi2 = match (a, conv.a) {
                    (Some(a), Some(ca)) => blocchi_tra(&prova, &messaggi, ca, a),
                    _ => None,
                };
                if let (Some(b), Some(a)) = (blocchi2, a) {
                    if b <= cfg.blocchi_turno {
                        l2 = (l2.0, f2n, protetti.into_iter().collect());
                        a_loc = Some(a);
                    }
                }
            }
        }
        if attivo2 && l2.1.min(f) > l2.0 {
            let protetti: BTreeSet<usize> = l2.2.iter().copied().collect();
            let (el, d) = nucleo::livello2(&messaggi, l2.0, l2.1.min(f), &cartella, &protetti, !asciutto)
                .map_err(|e| e.to_string())?;
            nuovi = Some(el);
            due = Some(d);
        }
        // Fold lungo: sopra soglia_lungo i turni chiusi vecchi vanno in un file e ne resta una riga
        let via2: BTreeSet<usize> = due
            .as_ref()
            .map(|d| d.indici.iter().copied().collect())
            .unwrap_or_default();
        let inizi_t = nucleo::inizi_turno(&messaggi);
        let fine_t: BTreeMap<usize, usize> = inizi_t
            .iter()
            .enumerate()
            .map(|(j, &s)| (s, inizi_t.get(j + 1).copied().unwrap_or(messaggi.len())))
            .collect();
        let lim = match inizio {
            Some(i) => f.max(i),
            None => f,
        };
        let peso = |s: usize| -> i64 {
            let fine = fine_t.get(&s).copied().unwrap_or(s);
            (s..fine)
                .filter(|i| !via2.contains(i))
                .map(|i| ottieni(&car, i) - if i < f { ottieni(&ris, i) } else { 0 })
                .sum()
        };
        let mut l3: Vec<usize> = conv
            .l3
            .iter()
            .copied()
            .filter(|s| fine_t.get(s).map_or(false, |&fi| fi <= lim))
            .collect();
        let mut nuovi3: Vec<usize> = Vec::new();
        let mut vivi3: usize = 0;
        let mut tre: Option<Livello> = None;
        let mut tolti3: i64 = 0;
        let attivo3 = attivo2 && cfg.lungo;
        if attivo3 && (motivo.is_some() || inizio.is_some()) {
            let chiusi: Vec<usize> = inizi_t.iter().copied().filter(|s| fine_t[s] <= lim).collect();
            let recenti: &[usize] = if cfg.tieni_lungo > 0 {
                &chiusi[chiusi.len().saturating_sub(cfg.tieni_lungo)..]
            } else {
                &[]
            };
            let da_recenti = recenti.first().copied().unwrap_or(lim);
            let sottratti: i64 = via2.iter().map(|&i| ottieni(&car, i) - ottieni(&ris, i)).sum();
            let pesi_l3: i64 = l3.iter().map(|&s| peso(s)).sum();
            let mut stima3 = k * ((dopo - sottratti - pesi_l3) as f64);
            if stima3 >= cfg.soglia_lungo {
                let vivi = nucleo::file_toccati(&messaggi, da_recenti, messaggi.len());
                for &s in chiusi.iter().skip(1) {
                    if s >= da_recenti || stima3 <= cfg.obiettivo_lungo {
                        break;
                    }
                    if l3.contains(&s) {
                        continue;
                    }
                    let altri = nucleo::file_toccati(&messaggi, s, fine_t[&s]);
                    if vivi.intersection(&altri).next().is_some() {
                        vivi3 += 1;
                        continue;
                    }
                    nuovi3.push(s);
                    stima3 -= k * (peso(s) as f64);
                }
            }
            if !nuovi3.is_empty() && motivo.is_none() {
                let libera: i64 = nuovi3.iter().map(|&s| peso(s)).sum();
                if k * (libera as f64) >= cfg.guadagno_turno {
                    motivo = Some("lungo");
                } else {
                    nuovi3.clear();
                }
            }
            if !nuovi3.is_empty() {
                conv.lungo_vuoto = None;
            } else if inizio.is_some() && k * (dopo as f64) >= cfg.soglia_lungo {
                conv.lungo_vuoto = Some((k * (dopo as f64)) as i64);
            }
            let mut uniti: BTreeSet<usize> = l3.iter().copied().collect();
            uniti.extend(nuovi3.iter().copied());
            l3 = uniti.into_iter().collect();
        }
        if attivo3 && !l3.is_empty() {
            let dentro = |i: Option<usize>| {
                i.map_or(false, |i| {
                    l3.iter()
                        .any(|&s| s <= i && i < fine_t.get(&s).copied().unwrap_or(0))
                })
            };
            if let Punto::Coppia(a, _) = conv.p {
                if dentro(Some(a)) {
                    conv.p = Punto::Nessuno;
                }
            }
            if dentro(conv.a) {
                conv.a = None;
            }
            let base = nuovi.take();
            let chiudi: BTreeSet<usize> = l3.iter().copied().collect();
            let (el, t) = nucleo::livello3(&messaggi, base, &chiudi, &cartella, !asciutto)
                .map_err(|e| e.to_string())?;
            nuovi = Some(el);
            if t.turni > 0 {
                let pesi: i64 = l3.iter().map(|&s| peso(s)).sum();
                tolti3 = pesi - t.note as i64;
            }
            tre = Some(t);
        }
        let mut pa: Option<(usize, Option<usize>)> = None;
        let riusabile = cc.map_or(false, |(i, _)| !fetta(&ris, f, i + 1).iter().any(|&x| x != 0));
        if !asciutto && cfg.punti && f > 0 && modello_ok && !conv.senza_punti {
            let mut liberi: i64 = PUNTI_MAX as i64 - esistenti as i64;
            let mut p: Option<(usize, Option<usize>)> = match conv.p {
                Punto::Nessuno => None,
                Punto::Indice(i) => Some((i, None)),
                Punto::Coppia(a, b) => Some((a, b)),
            };
            if let Some(q) = p {
                let uguale_cc = cc.map(|(i, b)| (i, Some(b))) == Some(q);
                if q.0 >= messaggi.len() || uguale_cc {
                    p = None;
                }
            }
            let pos = |i: usize| somma(fetta(&car, 0, i + 1)) - somma(fetta(&ris, 0, i + 1));
            let f_pt: (usize, Option<usize>) = (f - 1, None);
            if a_loc.is_none() && riusabile && rifa && attivo2 && cfg.livello2_turno {
                let d_indici: &[usize] = due.as_ref().map(|d| d.indici.as_slice()).unwrap_or(&[]);
                a_loc = ultimo_segnabile(&messaggi, l2.1.min(f), d_indici);
            }
            let mut ordine: Vec<(Chi, (usize, Option<usize>))> = Vec::new();
            if let Some(a) = a_loc {
                pa = Some((a, None));
                ordine.push((Chi::Pa, (a, None)));
            } else if riusabile {
                if let Some(q) = p {
                    ordine.push((Chi::P, q));
                }
            } else {
                match p {
                    None => ordine.push((Chi::F, f_pt)),
                    Some(q) if motivo.is_none() => ordine.push((Chi::P, q)),
                    Some(q) => {
                        if pos(f - 1) < 2 * pos(q.0) {
                            ordine.push((Chi::P, q));
                            ordine.push((Chi::F, f_pt));
                        } else {
                            ordine.push((Chi::F, f_pt));
                            ordine.push((Chi::P, q));
                        }
                    }
                }
            }
            let modello_v = modello.clone().unwrap_or(Value::Null);
            for (chi, punto) in ordine {
                let fatto = if liberi > 0 {
                    segna_punto(&mut messaggi, punto, &modello_v)
                } else {
                    None
                };
                if let Some((idx, n)) = fatto {
                    liberi -= n as i64;
                    segnati += n;
                    match chi {
                        Chi::F => conv.p = Punto::Coppia(idx, None),
                        Chi::Pa => {
                            conv.a = Some(idx);
                            conv.t_a = Some(adesso);
                        }
                        Chi::P => {}
                    }
                }
            }
            if riusabile {
                if let Some((i, b)) = cc {
                    conv.p = Punto::Coppia(i, Some(b));
                }
            }
        }
        // i messaggi possono essere cambiati dal segnare: il body li rivede prima di serializzare
        let mut riserva: Option<Vec<u8>> = None;
        let inviati1 = inviati;
        let mut tolti2: i64 = 0;
        if let Some(d) = due.as_ref().filter(|d| d.turni > 0) {
            tolti2 = d.indici.iter().map(|&i| ottieni(&car, i) - ottieni(&ris, i)).sum::<i64>() - d.note as i64;
            dopo -= tolti2;
        }
        if tolti3 != 0 {
            dopo -= tolti3;
        }
        let mut body_nuovo = false;
        let due_turni = due.as_ref().map_or(false, |d| d.turni > 0);
        if due_turni || tolti3 != 0 {
            if !asciutto {
                rendi_msgs(body, std::mem::take(&mut messaggi));
                // la stessa richiesta col solo primo livello, se l'API rifiutasse il secondo
                riserva = Some(bytes_di(body));
                let msgs = prendi_msgs(body);
                let finali = match nuovi.take() {
                    Some(el) => nucleo::materializza(msgs, el),
                    None => msgs,
                };
                body["messages"] = Value::Array(finali);
                body_nuovo = true;
                inviati = dopo;
            }
        }
        let riserva_presente = riserva.is_some();
        conv.l2 = l2.clone();
        if attivo3 {
            conv.l3 = l3.clone();
        }
        conv.f = f;
        conv.impronta = impronta_nuova;
        conv.forza = false;
        conv.t = Some(adesso);
        let conv_a = conv.a;
        let conv_p = conv.p;
        self.salva_sessione(st, sessione)?;
        segui(
            st,
            id,
            Seguita {
                sessione: sessione.to_string(),
                chiave: chiave.clone(),
                inviati: Some(inviati),
                buf: Vec::new(),
                segnati,
                riserva,
                inviati1: Some(inviati1),
            },
        );

        let ora_fine = self.ora();
        let mut fold = Map::new();
        fold.insert("conv".into(), json!(chiave8(&chiave)));
        fold.insert("F".into(), json!(f));
        fold.insert("motivo".into(), json!(motivo));
        fold.insert("tolti".into(), json!(tolti));
        fold.insert("blocchi".into(), json!(piegato.blocchi));
        fold.insert("thinking".into(), json!(piegato.thinking));
        fold.insert("stima".into(), json!((k * (dopo as f64)) as i64));
        fold.insert("ms".into(), json!(round1((ora_fine - t0) * 1000.0)));
        fold.insert("punti".into(), json!(esistenti));
        fold.insert("segnati".into(), json!(segnati));
        let ttl: Vec<String> = presenti
            .iter()
            .take(8)
            .map(|c| {
                let t = c
                    .get("ttl")
                    .filter(|v| vero(v))
                    .map(|v| match v {
                        Value::String(s) => s.clone(),
                        altro => altro.to_string(),
                    })
                    .unwrap_or_else(|| "5m".to_string());
                t.chars().take(4).collect()
            })
            .collect();
        fold.insert("ttl".into(), json!(ttl));
        for (voce, val) in [
            ("input", piegato.input),
            ("doppi", piegato.doppi),
            ("ripristinati", piegato.ripristinati),
            ("immagini", piegato.immagini),
        ] {
            if val > 0 {
                fold.insert(voce.into(), json!(val));
            }
        }
        fold.insert("dove".into(), json!(dove));
        if due.is_some() {
            if let Some(d) = &due {
                fold.insert("turni2".into(), json!(d.turni));
            }
            fold.insert("tolti2".into(), json!(tolti2));
            fold.insert("L2".into(), json!([l2.0, l2.1]));
        }
        if tre.is_some() || vivi3 > 0 {
            fold.insert("turni3".into(), json!(tre.as_ref().map_or(0, |t| t.turni)));
            fold.insert("tolti3".into(), json!(tolti3));
            fold.insert("L3".into(), json!(l3.len()));
            fold.insert("nuovi3".into(), json!(nuovi3.len()));
            fold.insert("vivi3".into(), json!(vivi3));
        }
        if let Some(a) = conv_a {
            fold.insert("A".into(), json!(a));
        }
        if let Some(b) = blocchi2 {
            fold.insert("blocchi2".into(), json!(b));
        }
        if pa.is_some() && !rifa {
            fold.insert("turno2".into(), json!(true));
        }
        if primo && motivo.is_some() && motivo != Some("freddo") && attivo2 {
            fold.insert("prima2".into(), json!(true));
        }
        let p_out: Option<usize> = match conv_p {
            Punto::Nessuno => None,
            Punto::Indice(i) => Some(i),
            Punto::Coppia(a, _) => Some(a),
        };
        fold.insert("P".into(), json!(p_out));
        if inizio.is_some() {
            fold.insert("turno".into(), json!(true));
        }
        if azzerata {
            fold.insert("azzerata".into(), json!(true));
        }
        if asciutto {
            fold.insert("asciutto".into(), json!(true));
        }
        rec.insert("fold".to_string(), Value::Object(fold));
        if !body_nuovo {
            rendi_msgs(body, messaggi);
        }
        if (tolti != 0 || segnati > 0 || riserva_presente) && !asciutto {
            Ok(Some(bytes_di(body)))
        } else {
            Ok(None)
        }
    }

    /// _continue(rec, sessione, cfg, body) del Python.
    fn continua(
        &self,
        st: &mut Interno,
        id: u64,
        rec: &mut Rec,
        sessione: &str,
        cfg: &Cfg,
        body: &mut Value,
    ) -> Result<Option<Vec<u8>>, String> {
        let prec: Option<String> = body
            .get("thread")
            .and_then(|t| t.get("previous_message_id"))
            .and_then(Value::as_str)
            .map(str::to_string);
        let mut noto = prec.as_ref().and_then(|p| st.ids.get(p).cloned());
        if noto.is_none() && prec.is_some() && !st.sessioni.contains_key(sessione) {
            self.carica_sessione(st, sessione)?;
            noto = prec.as_ref().and_then(|p| st.ids.get(p).cloned());
        }
        let chiave = match noto {
            Some((s, c)) if s == sessione => c,
            _ => return Ok(None),
        };
        let messaggi = messaggi_di(body);
        let nuovi_car: Vec<i64> = ombra::misura(body)?.profilo.iter().map(|p| p.1).collect();
        let cartella = to_s(cartella_di(&self.base, sessione).join("originali"));
        let ris_nuovi = nucleo::risparmi(&messaggi, &cartella, cfg.soglia, cfg.thinking, Some(&piu_di(cfg)));
        let convs = st
            .sessioni
            .get_mut(sessione)
            .ok_or_else(|| "sessione non caricata".to_string())?;
        let conv = match convs.get_mut(&chiave) {
            Some(c) => c,
            None => return Ok(None),
        };
        conv.car.extend(nuovi_car);
        conv.ris.extend(ris_nuovi);
        let adesso = self.ora();
        let f = conv.f;
        let k = conv.k;
        // se il delta apre un turno si piegherebbe tutto ciò che lo precede; altrimenti ciò che sta prima della coda
        let inizio = if cfg.turno { inizio_turno(&messaggi) } else { None };
        let c_fine = match inizio {
            Some(_) => (conv.car.len() as i64 - messaggi.len() as i64).max(0) as usize,
            None => nucleo::coda(&conv.car, k, cfg.coda),
        };
        let mut risparmio = k * (somma(fetta(&conv.ris, f, c_fine)) as f64);
        let asciutto = !reale(sessione, cfg);
        let sottratto = if asciutto { k * (somma(fetta(&conv.ris, 0, f)) as f64) } else { 0.0 };
        let ctx = conv.ctx.unwrap_or(0) as f64 - sottratto;
        let soglie = if inizio.is_some() {
            (cfg.minimo, cfg.guadagno_turno)
        } else {
            (cfg.alta, cfg.guadagno)
        };
        if conv.cieca {
            // dopo un riavvio la cronologia prima del delta non è misurata: sopra soglia si provoca comunque
            risparmio = risparmio.max(soglie.1);
        }
        let n = messaggi.len();
        let coda_car: &[i64] = if n == 0 {
            &conv.car[..]
        } else {
            &conv.car[conv.car.len().saturating_sub(n)..]
        };
        let soglia_min = cfg.soglia_lungo.max(conv.lungo_vuoto.unwrap_or(0) as f64 + cfg.guadagno_turno);
        let lungo = inizio.is_some()
            && cfg.livello2
            && cfg.lungo
            && !conv.senza_l2
            && ctx + k * (somma(coda_car) as f64) >= soglia_min;
        let provoca = cfg.provoca
            && !conv.rotta
            && ctx >= soglie.0
            && (risparmio >= soglie.1 || lungo)
            && conv.t_provoca.map_or(true, |t| adesso - t >= cfg.pausa_provoca || ctx >= cfg.urgente);
        if provoca {
            conv.t_provoca = Some(adesso);
            let mut fold = Map::new();
            fold.insert("conv".into(), json!(chiave8(&conv.chiave)));
            fold.insert("provoca".into(), json!(true));
            fold.insert("stima".into(), json!(ctx as i64));
            fold.insert("guadagno".into(), json!(risparmio as i64));
            if conv.cieca {
                fold.insert("cieca".into(), json!(true));
            }
            if lungo {
                fold.insert("lungo".into(), json!(true));
            }
            if inizio.is_some() {
                fold.insert("turno".into(), json!(true));
            }
            if asciutto {
                fold.insert("asciutto".into(), json!(true));
            }
            rec.insert("fold".to_string(), Value::Object(fold));
            if !asciutto {
                conv.forza = true;
                let guasto = guasto(prec.as_deref().unwrap_or(""));
                body["thread"]["previous_message_id"] = Value::String(guasto);
            }
        }
        // la pausa è già stata usata sopra: t si aggiorna solo ora
        conv.t = Some(adesso);
        self.salva_sessione(st, sessione)?;
        segui(
            st,
            id,
            Seguita {
                sessione: sessione.to_string(),
                chiave,
                inviati: None,
                buf: Vec::new(),
                segnati: 0,
                riserva: None,
                inviati1: None,
            },
        );
        Ok(if provoca && !asciutto { Some(bytes_di(body)) } else { None })
    }

    /// _intera(rec, sessione, cfg, body) del Python: richiesta senza thread con la cronologia intera.
    fn intera(
        &self,
        st: &mut Interno,
        rec: &mut Rec,
        sessione: &str,
        cfg: &Cfg,
        body: &mut Value,
    ) -> Result<Option<Vec<u8>>, String> {
        let chiave = nucleo::chiave(body);
        let mut messaggi = prendi_msgs(body);
        self.carica_sessione(st, sessione)?;
        let convs = st
            .sessioni
            .get(sessione)
            .ok_or_else(|| "sessione non caricata".to_string())?;
        let mut conv: Option<&Conv> = convs.get(&chiave).filter(|c| c.f > 0);
        let mut come: Option<&str> = conv.map(|_| "chiave");
        if conv.is_none() {
            // il primo messaggio può essere diverso: si cerca la frontiera per impronta
            for c in convs.values() {
                if c.f > 0
                    && c.f <= messaggi.len()
                    && c.impronta.as_deref() == Some(nucleo::impronta(&messaggi[c.f - 1]).as_str())
                {
                    conv = Some(c);
                    come = Some("impronta");
                    break;
                }
            }
        }
        rec.insert(
            "fold".to_string(),
            json!({"intera": true, "conv": conv.map(|c| chiave8(&c.chiave)), "come": come}),
        );
        let c = match conv {
            Some(c) if !c.rotta => c,
            _ => return Ok(None),
        };
        let f = c.f;
        if f > messaggi.len() || c.impronta.as_deref() != Some(nucleo::impronta(&messaggi[f - 1]).as_str()) {
            fold_set(rec, "diversa", json!(true));
            return Ok(None);
        }
        let cartella = to_s(cartella_di(&self.base, sessione).join("originali"));
        fold_set(rec, "F", json!(f));
        if !reale(sessione, cfg) {
            let ris = nucleo::risparmi(&messaggi, &cartella, cfg.soglia, cfg.thinking, Some(&piu_di(cfg)));
            fold_set(rec, "tolti", json!(somma(fetta(&ris, 0, f))));
            fold_set(rec, "asciutto", json!(true));
            return Ok(None);
        }
        let l2 = c.l2.clone();
        let senza_l2 = c.senza_l2;
        let l3 = c.l3.clone();
        let piegato = piega_msgs(&mut messaggi, f, &cartella, cfg)?;
        fold_set(rec, "tolti", json!(piegato.tolti));
        // cur: i messaggi della richiesta come elenco di elementi, se il secondo o terzo livello li ha cambiati
        let mut cur: Option<Vec<Elem>> = None;
        if cfg.livello2 && !senza_l2 && l2.1.min(f) > l2.0 {
            let protetti: BTreeSet<usize> = l2.2.iter().copied().collect();
            let (el, d) = nucleo::livello2(&messaggi, l2.0, l2.1.min(f), &cartella, &protetti, false)
                .map_err(|e| e.to_string())?;
            fold_set(rec, "turni2", json!(d.turni));
            cur = Some(el);
        }
        let l3_sel: Vec<usize> = l3.into_iter().filter(|&s| s < messaggi.len()).collect();
        if cfg.livello2 && cfg.lungo && !senza_l2 && !l3_sel.is_empty() {
            let chiudi: BTreeSet<usize> = l3_sel.iter().copied().collect();
            let (el, t) = nucleo::livello3(&messaggi, cur.take(), &chiudi, &cartella, false)
                .map_err(|e| e.to_string())?;
            fold_set(rec, "turni3", json!(t.turni));
            cur = Some(el);
        }
        if piegato.tolti != 0 {
            let finali = match cur {
                Some(el) => nucleo::materializza(std::mem::take(&mut messaggi), el),
                None => messaggi,
            };
            body["messages"] = Value::Array(finali);
            Ok(Some(bytes_di(body)))
        } else {
            Ok(None)
        }
    }
}

impl Piega for Fold {
    /// richiesta(rec, plain) del Python: la parte di ombra prima, poi il fold sotto il lock.
    fn richiesta(&self, id: u64, rec: &mut Rec, plain: &[u8]) -> Result<Option<Vec<u8>>, String> {
        let path = rec.get("path").and_then(Value::as_str).unwrap_or("").to_string();
        let _in_fila = if plain.len() >= CORPO_IN_FILA && path == "/v1/messages" {
            Some(self.analisi.lock().unwrap_or_else(PoisonError::into_inner))
        } else {
            None
        };
        let mut letto: Option<Value> = None;
        if ombra::da_leggere(&path, plain) {
            let inizio = Instant::now();
            let body: Value = serde_json::from_slice(plain).map_err(|e| e.to_string())?;
            ombra::registra(rec, plain.len(), &body, inizio)?;
            letto = Some(body);
        }
        if path != "/v1/messages" {
            return Ok(None);
        }
        if !contiene(plain, b"\"thread\":{\"type\":\"c")
            && (plain.len() < ombra::corpo_grande() || contiene(plain, b"\"thread\":{"))
        {
            return Ok(None);
        }
        let mut guard = self.blocca();
        let st = &mut *guard;
        let cfg_base: Cfg = st.cfg.leggi(&self.base).map_err(|e| e.to_string())?.clone();
        let sessione: Option<String> = rec.get("session").and_then(Value::as_str).map(str::to_string);
        if !attiva(sessione.as_deref(), &self.base, &cfg_base) {
            return Ok(None);
        }
        let sessione = sessione.unwrap_or_default();
        let mut body = match letto {
            Some(b) => b,
            None => serde_json::from_slice(plain).map_err(|e| e.to_string())?,
        };
        if !body.is_object() {
            return Err("il corpo non è un oggetto JSON".to_string());
        }
        let cfg = cfg_base
            .per_modello(body.get("model").and_then(Value::as_str))
            .unwrap_or_else(|| cfg_base.clone());
        let tipo = body
            .get("thread")
            .and_then(|t| t.get("type"))
            .and_then(Value::as_str)
            .map(str::to_string);
        match tipo.as_deref() {
            Some("create") => self.crea(st, id, rec, &sessione, &cfg, &mut body),
            Some("continue") => self.continua(st, id, rec, &sessione, &cfg, &mut body),
            _ if !body.as_object().map_or(false, |o| o.contains_key("thread")) => {
                self.intera(st, rec, &sessione, &cfg, &mut body)
            }
            _ => Ok(None),
        }
    }

    /// risposta(rec, chunk) del Python: per le richieste seguite cerca identificativo e usage.
    fn risposta(&self, id: u64, rec: &mut Rec, pezzo: &[u8]) {
        let mut guard = self.blocca();
        let st = &mut *guard;
        let Some(seg) = st.seguite.get_mut(&id) else {
            return;
        };
        seg.riserva = None; // la risposta è cominciata: la riserva non serve più
        seg.buf.extend_from_slice(pezzo);
        let primi = seg.buf.len().min(400);
        if seg.segnati > 0 && contiene(&seg.buf[..primi], b"\"invalid_request_error\"") {
            let (sessione, chiave) = (seg.sessione.clone(), seg.chiave.clone());
            st.seguite.shift_remove(&id);
            if let Some(conv) = st.sessioni.get_mut(&sessione).and_then(|c| c.get_mut(&chiave)) {
                conv.senza_punti = true;
            }
            fold_set(rec, "rifiutata", json!(true));
            return;
        }
        let id_m = id_di(&seg.buf);
        let usi = usi_di(&seg.buf);
        let (id_m, usi) = match (id_m, usi) {
            (Some(i), Some(u)) => (i, u),
            _ => {
                if seg.buf.len() > MAX_BUFFER {
                    st.seguite.shift_remove(&id);
                }
                return;
            }
        };
        let Some(seg) = st.seguite.shift_remove(&id) else {
            return;
        };
        let ctx: i64 = usi.iter().sum();
        if let Some(conv) = st.sessioni.get_mut(&seg.sessione).and_then(|c| c.get_mut(&seg.chiave)) {
            conv.ctx = Some(ctx);
        }
        ricorda(st, &id_m, &seg.sessione, &seg.chiave);
        // ultimo id e contesto sopravvivono a un riavvio del proxy
        let _ = self.salva_sessione(st, &seg.sessione);
        if let Some(n) = seg.inviati.filter(|&n| n != 0) {
            let r = ctx as f64 / n as f64;
            if K_MIN <= r && r <= K_MAX {
                if let Some(conv) = st.sessioni.get_mut(&seg.sessione).and_then(|c| c.get_mut(&seg.chiave)) {
                    conv.k = r;
                }
                let _ = self.salva_sessione(st, &seg.sessione);
            }
        }
    }

    /// riserva(rec) del Python: la richiesta col solo primo livello, se il secondo aveva tolto qualcosa.
    fn riserva(&self, id: u64) -> Option<Vec<u8>> {
        let mut guard = self.blocca();
        guard.seguite.get_mut(&id).and_then(|s| s.riserva.take())
    }

    /// rifiutata(rec, livello) del Python: l'API ha rifiutato la richiesta modificata.
    fn rifiutata(&self, id: u64, rec: &mut Rec, livello: u8) -> Result<(), String> {
        let mut guard = self.blocca();
        let st = &mut *guard;
        fold_set(rec, "rifiutata", if livello == 1 { json!(true) } else { json!(livello) });
        if livello == 2 {
            if let Some(seg) = st.seguite.get_mut(&id) {
                let (sessione, chiave) = (seg.sessione.clone(), seg.chiave.clone());
                if let Some(i1) = seg.inviati1 {
                    seg.inviati = Some(i1);
                }
                if let Some(conv) = st.sessioni.get_mut(&sessione).and_then(|c| c.get_mut(&chiave)) {
                    conv.senza_l2 = true;
                    conv.l2 = (0, 0, Vec::new());
                    conv.l3 = Vec::new();
                }
                self.salva_sessione(st, &sessione)?;
            }
            return Ok(());
        }
        if let Some(seg) = st.seguite.shift_remove(&id) {
            if let Some(conv) = st.sessioni.get_mut(&seg.sessione).and_then(|c| c.get_mut(&seg.chiave)) {
                conv.rotta = true;
            }
            self.salva_sessione(st, &seg.sessione)?;
        }
        Ok(())
    }
}

// Funzioni di modulo, come gli helper del Python.

fn to_s(p: PathBuf) -> String {
    p.to_string_lossy().into_owned()
}

fn cartella_di(base: &str, sessione: &str) -> PathBuf {
    Path::new(base).join("fold").join(sessione)
}

fn attiva(sessione: Option<&str>, base: &str, cfg: &Cfg) -> bool {
    let Some(s) = sessione else {
        return false;
    };
    if !ID_VALIDO.is_match(s) {
        return false;
    }
    if !reale(s, cfg) && !cfg.asciutto {
        return false;
    }
    !Path::new(base).join("fold-spento").exists()
}

fn reale(sessione: &str, cfg: &Cfg) -> bool {
    cfg.sessioni.iter().any(|s| s == sessione || s == "*")
}

fn piu_di(cfg: &Cfg) -> Piu {
    Piu {
        input: cfg.input,
        doppi: cfg.doppi,
        ripristinati: cfg.ripristinati,
        immagini: cfg.immagini,
    }
}

fn piega_msgs(messaggi: &mut Vec<Value>, f: usize, cartella: &str, cfg: &Cfg) -> Result<Pieg, String> {
    let piu = piu_di(cfg);
    let p = nucleo::piega(messaggi.as_mut_slice(), f, cartella, cfg.soglia, cfg.thinking, Some(&piu))
        .map_err(|e| e.to_string())?;
    Ok(Pieg {
        tolti: p.tolti,
        blocchi: Some(p.blocchi),
        thinking: Some(p.thinking),
        input: p.input,
        doppi: p.doppi,
        ripristinati: p.ripristinati,
        immagini: p.immagini,
    })
}

fn messaggi_di(body: &Value) -> Vec<Value> {
    match body.get("messages") {
        Some(Value::Array(a)) => a.clone(),
        _ => Vec::new(),
    }
}

/// Toglie la lista dei messaggi dal body senza copiarla.
fn prendi_msgs(body: &mut Value) -> Vec<Value> {
    match body.get_mut("messages") {
        Some(Value::Array(a)) => std::mem::take(a),
        _ => Vec::new(),
    }
}

/// Rimette la lista nel body per spostamento, come il Python che la modifica in place.
fn rendi_msgs(body: &mut Value, messaggi: Vec<Value>) {
    if body.get("messages").map_or(false, |v| v.is_array()) {
        body["messages"] = Value::Array(messaggi);
    }
}

/// Punti di cache per sezione, come nucleo::punti su ogni sezione da sola, senza copiare il body.
fn conta_per_sezione(body: &Value) -> Vec<usize> {
    ["cache_control", "system", "tools", "messages"]
        .iter()
        .map(|p| match body.get(*p) {
            Some(v) if *p == "cache_control" => usize::from(v.is_object()),
            Some(v) => conta_punti(v),
            None => 0,
        })
        .collect()
}

/// Come visita in nucleo: conta gli oggetti con cache_control nel sotto-albero, senza copiarli.
fn conta_punti(x: &Value) -> usize {
    match x {
        Value::Object(m) => {
            usize::from(m.get("cache_control").map_or(false, |v| v.is_object()))
                + m.values().map(conta_punti).sum::<usize>()
        }
        Value::Array(a) => a.iter().map(conta_punti).sum(),
        _ => 0,
    }
}

fn bytes_di(body: &Value) -> Vec<u8> {
    dumps(body, &COMPATTO).into_bytes()
}

fn fold_set(rec: &mut Rec, chiave: &str, valore: Value) {
    if let Some(Value::Object(f)) = rec.get_mut("fold") {
        f.insert(chiave.to_string(), valore);
    }
}

fn chiave8(chiave: &str) -> String {
    chiave.chars().take(8).collect()
}

fn round1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

fn vero(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map_or(true, |x| x != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn contiene(hay: &[u8], ago: &[u8]) -> bool {
    hay.windows(ago.len()).any(|w| w == ago)
}

fn somma(v: &[i64]) -> i64 {
    v.iter().sum()
}

/// Slice Python v[a:b] con gli indici fuori lista che si fermano al bordo.
fn fetta(v: &[i64], a: usize, b: usize) -> &[i64] {
    let n = v.len();
    let a = a.min(n);
    let b = b.min(n).max(a);
    &v[a..b]
}

fn ottieni(v: &[i64], i: usize) -> i64 {
    v.get(i).copied().unwrap_or(0)
}

fn lunghezza(v: &Value) -> usize {
    match v.get("content") {
        Some(Value::Array(a)) => a.len(),
        _ => 1,
    }
}

/// _inizio_turno del Python.
fn inizio_turno(m: &[Value]) -> Option<usize> {
    for i in (0..m.len()).rev() {
        let ruolo = m[i].get("role").and_then(Value::as_str);
        if ruolo == Some("system") {
            continue;
        }
        let tool = match m[i].get("content") {
            Some(Value::Array(b)) => b
                .iter()
                .any(|x| x.get("type").and_then(Value::as_str) == Some("tool_result")),
            _ => false,
        };
        if ruolo != Some("user") || tool {
            return None;
        }
        return Some(i);
    }
    None
}

/// _ultimo_segnabile del Python.
fn ultimo_segnabile(m: &[Value], fine: usize, tolti: &[usize]) -> Option<usize> {
    let hi = fine.min(m.len());
    let lo = fine.saturating_sub(11);
    for i in (lo..hi).rev() {
        if tolti.contains(&i) {
            continue;
        }
        let ruolo = m[i].get("role").and_then(Value::as_str);
        if ruolo != Some("user") && ruolo != Some("assistant") {
            continue;
        }
        let c = match m[i].get("content") {
            Some(Value::Array(c)) => c,
            _ => continue,
        };
        let segnabile = c.iter().any(|b| {
            let t = b.get("type").and_then(Value::as_str);
            t == Some("tool_use")
                || t == Some("tool_result")
                || (t == Some("text") && b.get("text").map_or(false, vero))
        });
        if segnabile {
            return Some(i);
        }
    }
    None
}

/// _blocchi_tra del Python, sulla lista di elementi già chiusa.
fn blocchi_tra(lista: &[Elem], m: &[Value], da: usize, a: usize) -> Option<usize> {
    let pos = |x: usize| lista.iter().position(|e| matches!(e, Elem::Orig(i) if *i == x));
    let ida = pos(da)?;
    let ia = pos(a)?;
    if ia <= ida {
        return None;
    }
    Some(
        lista[ida + 1..=ia]
            .iter()
            .map(|e| match e {
                Elem::Orig(i) => m.get(*i).map_or(0, lunghezza),
                Elem::Nuovo(v) => lunghezza(v),
            })
            .sum(),
    )
}

/// _segno_cc del Python: (messaggio, blocco) dell'ultimo cache_control.
fn segno_cc(m: &[Value]) -> Option<(usize, usize)> {
    for i in (0..m.len()).rev() {
        if let Some(Value::Array(c)) = m[i].get("content") {
            for b in (0..c.len()).rev() {
                if c[b].get("cache_control").map_or(false, |v| v.is_object()) {
                    return Some((i, b));
                }
            }
        }
    }
    None
}

/// _segna del Python: con blocco None sceglie nucleo::segna.
fn segna_punto(m: &mut [Value], punto: (usize, Option<usize>), modello: &Value) -> Option<(usize, usize)> {
    let (i, b) = punto;
    let b = match b {
        None => return nucleo::segna(m, i, modello),
        Some(b) => b,
    };
    let msg = m.get_mut(i)?;
    let testo = match msg.get("content") {
        Some(Value::String(s)) if b == 0 && !s.is_empty() => Some(s.clone()),
        _ => None,
    };
    if let Some(t) = testo {
        msg["content"] = json!([{"type": "text", "text": t}]);
    }
    let c = match msg.get_mut("content") {
        Some(Value::Array(c)) => c,
        _ => return None,
    };
    let blocco = c.get_mut(b)?;
    if !blocco.is_object() {
        return None;
    }
    if blocco.get("cache_control").map_or(false, |v| v.is_object()) {
        return Some((i, 0));
    }
    blocco["cache_control"] = modello.clone();
    Some((i, 1))
}

/// _id_guasto del Python: ultimi 6 caratteri → 000000 (111111 se già così).
fn guasto(msg_id: &str) -> String {
    let chars: Vec<char> = msg_id.chars().collect();
    let split = chars.len().saturating_sub(6);
    let coda: String = chars[split..].iter().collect();
    let prefisso: String = chars[..split].iter().collect();
    prefisso + if coda == "000000" { "111111" } else { "000000" }
}

fn re_id() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| Regex::new(r#""id":"(msg_[A-Za-z0-9_-]{1,128})""#).unwrap())
}

fn usi_res() -> &'static [Regex; 3] {
    static R: OnceLock<[Regex; 3]> = OnceLock::new();
    R.get_or_init(|| {
        [
            re_uso("input_tokens"),
            re_uso("cache_read_input_tokens"),
            re_uso("cache_creation_input_tokens"),
        ]
    })
}

fn re_uso(nome: &str) -> Regex {
    Regex::new(&format!(r#""{}":([0-9]+)[,}}]"#, nome)).unwrap()
}

fn id_di(buf: &[u8]) -> Option<String> {
    let m = re_id().captures(buf)?.get(1)?;
    Some(String::from_utf8_lossy(m.as_bytes()).into_owned())
}

fn usi_di(buf: &[u8]) -> Option<[i64; 3]> {
    let mut out = [0i64; 3];
    for (i, re) in usi_res().iter().enumerate() {
        let m = re.captures(buf)?.get(1)?;
        out[i] = std::str::from_utf8(m.as_bytes()).ok()?.parse().ok()?;
    }
    Some(out)
}

/// _ricorda del Python: ricorda l'identificativo e lo mette nella conversazione.
fn ricorda(st: &mut Interno, msg_id: &str, sessione: &str, chiave: &str) {
    if let Some(conv) = st.sessioni.get_mut(sessione).and_then(|c| c.get_mut(chiave)) {
        conv.ultimo_id = Some(msg_id.to_string());
        conv.recenti.retain(|i| i != msg_id);
        conv.recenti.push(msg_id.to_string());
        let via = conv.recenti.len().saturating_sub(stato::RECENTI);
        conv.recenti.drain(..via);
    }
    st.ids
        .insert(msg_id.to_string(), (sessione.to_string(), chiave.to_string()));
    while st.ids.len() > MAX_IDS {
        match st.ids.keys().next().cloned() {
            Some(k) => {
                st.ids.shift_remove(&k);
            }
            None => break,
        }
    }
}

/// _segui del Python: la richiesta resta in attesa dello stream, con MAX_SEGUITE al massimo.
fn segui(st: &mut Interno, id: u64, seg: Seguita) {
    st.seguite.insert(id, seg);
    while st.seguite.len() > MAX_SEGUITE {
        match st.seguite.keys().next().copied() {
            Some(k) => {
                st.seguite.shift_remove(&k);
            }
            None => break,
        }
    }
}
