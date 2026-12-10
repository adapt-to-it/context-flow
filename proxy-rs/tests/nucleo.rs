//! Prova di accettazione di src/nucleo.rs: porta di proxy/prova_nucleo.py, stesse asserzioni e stessi valori attesi.
use context_flow_proxy::nucleo::*;
use context_flow_proxy::{pyjson, tipi};
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::path::Path;

/// Cartella unica per ogni prova (processo e nome), ripulita: all'inizio il percorso non esiste.
fn cartella(nome: &str, sotto: &[&str]) -> String {
    let mut p = std::env::temp_dir().join(format!("context-flow-nucleo-{}-{}", std::process::id(), nome));
    let _ = fs::remove_dir_all(&p);
    for s in sotto {
        p = p.join(s);
    }
    p.to_string_lossy().into_owned()
}

#[cfg(unix)]
fn modo(d: &str) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    fs::metadata(d).unwrap().permissions().mode() & 0o777
}

/// Fuori da Unix non ci sono i bit di permesso: basta che la cartella esista.
#[cfg(not(unix))]
fn modo(d: &str) -> u32 {
    assert!(Path::new(d).is_dir());
    0o700
}

fn nomi(d: &str) -> Vec<String> {
    let mut v: Vec<String> = fs::read_dir(d)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    v.sort();
    v
}

fn leggi(p: &str) -> String {
    fs::read_to_string(p).unwrap()
}

fn leggi_json(p: &str) -> Value {
    serde_json::from_str(&leggi(p)).unwrap()
}

fn lunghezza(s: &str) -> i64 {
    pyjson::plen(s) as i64
}

fn lj(x: &Value) -> i64 {
    pyjson::plen(&pyjson::dumps(x, &pyjson::UNICODE)) as i64
}

fn set_usize(v: &[usize]) -> BTreeSet<usize> {
    v.iter().copied().collect()
}

fn set_str(v: &[&str]) -> BTreeSet<String> {
    v.iter().map(|s| s.to_string()).collect()
}

fn testo_lungo() -> String {
    "abc ".repeat(500)
}

fn ris(i: &str, content: Value) -> Value {
    json!({"type": "tool_result", "tool_use_id": i, "content": content})
}

fn con_chiave(mut v: Value, k: &str, x: Value) -> Value {
    v[k] = x;
    v
}

fn sostituto(d: &str, i: &str, testo: &str) -> String {
    format!(
        "{}{}",
        pyjson::testa(testo, tipi::INIZIO),
        tipi::formatta(tipi::NOTA, pyjson::plen(testo), &tipi::percorso(d, &format!("{i}.txt")))
    )
}

fn msgs_piega() -> Vec<Value> {
    let lungo = testo_lungo();
    vec![
        json!({"role": "user", "content": "ciao"}),
        json!({"role": "assistant", "content": [
            {"type": "thinking", "thinking": "p".repeat(300), "signature": "s".repeat(50)},
            {"type": "redacted_thinking", "data": "r".repeat(40)},
            {"type": "text", "text": "ok"},
            {"type": "tool_use", "id": "toolu_a", "name": "Read", "input": {}}]}),
        json!({"role": "user", "content": [
            con_chiave(ris("toolu_a", json!(lungo)), "cache_control", json!({"type": "ephemeral"})),
            ris("toolu_b", json!([{"type": "text", "text": lungo}, {"type": "text", "text": "fine"}])),
            ris("toolu_c", json!("corto")),
            ris("toolu_d", json!([{"type": "text", "text": lungo}, {"type": "image", "source": {}}])),
            ris("../e", json!(lungo)),
            ris("toolu_f", json!([con_chiave(json!({"type": "text", "text": lungo}), "cache_control", json!({"type": "ephemeral"}))]))]}),
        json!({"role": "assistant", "content": [{"type": "thinking", "thinking": "q".repeat(100), "signature": ""}]}),
        json!({"role": "user", "content": [ris("toolu_g", json!(lungo))]}),
    ]
}

#[test]
fn risparmi_e_piega() {
    let d = cartella("risparmi", &["s", "originali"]);
    let lungo = testo_lungo();
    let mut msgs = msgs_piega();
    let orig = msgs.clone();
    let sa = 2000 - lunghezza(&sostituto(&d, "toolu_a", &lungo));
    let sb = 2004 - lunghezza(&sostituto(&d, "toolu_b", &format!("{lungo}fine")));
    assert!(sa > 1000 && sa == 2000 - lunghezza(&sostituto(&d, "toolu_g", &lungo)));

    assert_eq!(risparmi(&msgs, &d, 800, true, None), vec![0, 390, sa + sb, 0, sa]);
    assert_eq!(risparmi(&msgs, &d, 800, false, None), vec![0, 0, sa + sb, 0, sa]);
    assert_eq!(risparmi(&msgs, &d, 5000, true, None), vec![0, 390, 0, 0, 0]);
    assert!(msgs == orig && !Path::new(&d).exists(), "risparmi non deve modificare né scrivere");

    let esito = piega(&mut msgs, 3, &d, 800, true, None).unwrap();
    assert_eq!(esito, Piegato { tolti: 390 + sa + sb, blocchi: 2, thinking: 2, ..Default::default() });
    assert!(msgs[0] == orig[0] && msgs[3..] == orig[3..]);
    let c1 = orig[1]["content"].as_array().unwrap();
    assert_eq!(msgs[1]["content"], Value::Array(c1[2..].to_vec()));
    let c2 = msgs[2]["content"].as_array().unwrap().clone();
    let a = con_chiave(
        ris("toolu_a", json!(sostituto(&d, "toolu_a", &lungo))),
        "cache_control",
        json!({"type": "ephemeral"}),
    );
    assert_eq!(c2[0], a);
    assert_eq!(c2[1], ris("toolu_b", json!(sostituto(&d, "toolu_b", &format!("{lungo}fine")))));
    let o2 = orig[2]["content"].as_array().unwrap();
    assert_eq!(c2[2..], o2[2..]);
    assert_eq!(nomi(&d), vec!["toolu_a.txt", "toolu_b.txt"]);
    assert_eq!(leggi(&tipi::percorso(&d, "toolu_b.txt")), format!("{lungo}fine"));
    assert_eq!(modo(&d), 0o700);

    let piegati = msgs.clone();
    assert!(
        piega(&mut msgs, 3, &d, 800, true, None).unwrap() == Piegato::default() && msgs == piegati,
        "piegare due volte non cambia nulla"
    );
    let mut altra = orig.clone();
    piega(&mut altra, 3, &d, 800, true, None).unwrap();
    assert!(altra == piegati, "stesso ingresso, stessa uscita");
    fs::write(tipi::percorso(&d, "toolu_g.txt"), "già scritto").unwrap();
    piega(&mut orig.clone(), 5, &d, 800, false, None).unwrap();
    assert_eq!(leggi(&tipi::percorso(&d, "toolu_g.txt")), "già scritto", "un originale esistente non si riscrive");
}

#[test]
fn chiave_impronta_coda_e_punti() {
    let d = cartella("chiave", &["s", "originali"]);
    let orig = msgs_piega();
    let mut piegati = orig.clone();
    piega(&mut piegati, 3, &d, 800, true, None).unwrap();

    let corpo = json!({"model": "m1", "messages": orig.clone()});
    let mut segnato = corpo.clone();
    segnato["messages"][0] = json!({"role": "user", "content": [{"type": "text", "text": "ciao", "cache_control": {"type": "ephemeral"}}]});
    let testo = json!({"model": "m1", "messages": [{"role": "user", "content": [{"type": "text", "text": "ciao"}]}]});
    let mut corpo_m2 = corpo.clone();
    corpo_m2["model"] = json!("m2");
    assert!(chiave(&corpo).len() == 16 && chiave(&corpo) == chiave(&json!({"model": "m1", "messages": [orig[0].clone()]})));
    assert!(chiave(&segnato) == chiave(&testo) && chiave(&corpo_m2) != chiave(&corpo));
    assert_ne!(chiave(&json!({"model": "m1", "messages": [{"role": "user", "content": "altro"}]})), chiave(&corpo));
    assert_eq!(chiave(&json!({"model": "m1", "messages": []})), "");
    assert!(impronta(&orig[1]) == impronta(&piegati[1]) && impronta(&orig[1]).len() == 16, "l'impronta ignora i thinking");
    assert!(
        impronta(&orig[2]) != impronta(&piegati[2]) && impronta(&segnato["messages"][0]) == impronta(&testo["messages"][0])
    );

    assert!(coda(&[100, 100, 100, 100], 1.0, 150.0) == 2 && coda(&[100, 100, 100, 100], 0.5, 150.0) == 1);
    assert!(coda(&[100, 100, 100, 100], 1.0, 1000.0) == 0 && coda(&[100, 100, 100, 100], 1.0, 0.0) == 4 && coda(&[], 1.0, 10.0) == 0);

    // punti di cache
    let cc = json!({"type": "ephemeral", "ttl": "1h"});
    let mut body = json!({
        "system": [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}],
        "tools": [{"name": "t", "input_schema": {}}],
        "messages": [
            {"role": "user", "content": "stringa"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"}, {"type": "thinking", "thinking": "x", "signature": ""}]},
            {"role": "user", "content": [{"type": "image", "source": {}}]},
            {"role": "user", "content": [{"type": "text", "text": "fine", "cache_control": cc.clone()}]}]});
    assert!(punti(&body) == vec![json!({"type": "ephemeral"}), cc.clone()] && punti(&json!({"messages": []})).is_empty());
    assert_eq!(segna(body["messages"].as_array_mut().unwrap(), 2, &cc), Some((1, 1)), "immagine e stringa si saltano, il thinking pure");
    let msgs = body["messages"].as_array_mut().unwrap();
    assert_eq!(msgs[1]["content"][0]["cache_control"], cc);
    assert!(msgs[1]["content"][1].get("cache_control").is_none() && msgs[0]["content"] == json!("stringa"));
    assert_eq!(segna(msgs, 2, &cc), Some((1, 0)));
    assert_eq!(segna(msgs, 0, &cc), None);
    assert_eq!(punti(&body).len(), 3);
}

fn u(t: &str) -> Value {
    json!({"role": "user", "content": t})
}

fn sis(t: &str) -> Value {
    json!({"role": "system", "content": t})
}

fn asst(bl: Vec<Value>) -> Value {
    json!({"role": "assistant", "content": bl})
}

fn tx(t: &str) -> Value {
    json!({"type": "text", "text": t})
}

fn tu(i: &str, inp: Value) -> Value {
    let nome = if inp.get("file_path").is_some() { "Read" } else { "Bash" };
    json!({"type": "tool_use", "id": i, "name": nome, "input": inp})
}

fn tr(i: &str, t: &str) -> Value {
    json!({"role": "user", "content": [{"type": "tool_result", "tool_use_id": i, "content": t}]})
}

#[test]
fn input_doppi_e_ripristinati() {
    let d2 = cartella("input", &["s", "originali"]);
    let piu = Piu { input: 2000, doppi: true, ripristinati: true, immagini: false };
    let r = "Concise output style is active. Be concise.";
    let z = "The user hasn't heard from you in a while";
    let ae = "The following deferred tools are now available";
    let cmd = format!("echo {}", "x".repeat(3000));
    let rip = format!("<system-reminder>\nResult of calling the Read tool:\n{}</system-reminder>", "riga\n".repeat(400));
    let chiamata = json!({"type": "text", "text": "<system-reminder>\nCalled the Read tool with the following input: {}\n</system-reminder>"});
    let ix = json!({"command": cmd, "description": "prova", "timeout": 5});
    let mut m2 = vec![
        json!({"role": "user", "content": [chiamata.clone(), {"type": "text", "text": rip}, {"type": "text", "text": "vai"}]}),
        sis(r),
        json!({"role": "assistant", "content": [
            {"type": "text", "text": "ok"},
            {"type": "tool_use", "id": "toolu_x", "name": "Bash", "input": ix.clone()},
            {"type": "tool_use", "id": "toolu_y", "name": "Edit", "input": {"edits": ["e".repeat(3000)]}},
            {"type": "tool_use", "id": "toolu_z", "name": "Read", "input": {"file_path": "/x"}}]}),
        json!({"role": "user", "content": [ris("toolu_x", json!("fatto")), ris("toolu_y", json!("fatto")), ris("toolu_z", json!("fatto"))]}),
        sis(r),
        json!({"role": "system", "content": [{"type": "text", "text": z}, {"type": "text", "text": r}, {"type": "text", "text": "altro"}]}),
        json!({"role": "system", "content": [{"type": "text", "text": r}, {"type": "text", "text": z}]}),
        json!({"role": "system", "content": [{"type": "text", "text": r, "cache_control": {"type": "ephemeral"}}]}),
        sis(ae),
        sis(ae),
        u("nuovo turno"),
        sis(r),
        json!({"role": "system", "content": [{"type": "text", "text": r}]}),
        asst(vec![tx("fine")]),
        sis(r),
    ];
    let o2 = m2.clone();
    let hash = sha1_smol::Sha1::from(rip.as_bytes()).digest().to_string();
    let nome_r = format!("r_{}.txt", &hash[..16]);
    let fr = tipi::percorso(&d2, &nome_r);
    let srip = format!(
        "{}{}\n</system-reminder>",
        pyjson::testa(&rip, tipi::INIZIO),
        tipi::formatta(tipi::NOTA, pyjson::plen(&rip), &fr)
    );
    let mut ix2 = ix.clone();
    ix2["command"] = json!(format!(
        "{}{}",
        pyjson::testa(&cmd, tipi::INIZIO),
        tipi::formatta(tipi::NOTA_INPUT, pyjson::plen(&cmd), &tipi::percorso(&d2, "toolu_x.input.json"))
    ));
    let attesi: Vec<i64> = vec![
        lunghezza(&rip) - lunghezza(&srip),
        0,
        lj(&ix) - lj(&ix2),
        0,
        lunghezza(r) - lunghezza(tipi::SEGNO),
        lunghezza(r),
        lunghezza(r) + lunghezza(z) - lunghezza(tipi::SEGNO),
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        lunghezza(r) - lunghezza(tipi::SEGNO),
    ];
    assert_eq!(risparmi(&m2, &d2, 800, true, Some(&piu)), attesi);
    assert!(risparmi(&m2, &d2, 800, true, None) == vec![0; 15] && m2 == o2 && !Path::new(&d2).exists());
    let esito = piega(&mut m2, 15, &d2, 800, true, Some(&piu)).unwrap();
    assert_eq!(
        esito,
        Piegato { tolti: attesi.iter().sum(), blocchi: 0, thinking: 0, input: 1, doppi: 5, ripristinati: 1, immagini: 0 }
    );
    assert_eq!(
        m2[0]["content"],
        json!([chiamata.clone(), {"type": "text", "text": srip}, {"type": "text", "text": "vai"}])
    );
    let c2 = m2[2]["content"].as_array().unwrap().clone();
    let oc2 = o2[2]["content"].as_array().unwrap().clone();
    assert!(c2[1]["input"] == ix2 && c2[2..] == oc2[2..] && c2[0] == oc2[0]);
    assert!(m2[4]["content"] == json!(tipi::SEGNO) && m2[14]["content"] == json!(tipi::SEGNO));
    assert_eq!(m2[6]["content"], json!([{"type": "text", "text": tipi::SEGNO}]));
    assert_eq!(m2[5]["content"], json!([{"type": "text", "text": z}, {"type": "text", "text": "altro"}]));
    for i in [1, 3, 7, 8, 9, 10, 11, 12, 13] {
        assert_eq!(m2[i], o2[i]);
    }
    assert_eq!(leggi_json(&tipi::percorso(&d2, "toolu_x.input.json")), ix);
    assert_eq!(leggi(&fr), rip);
    let mut attesi_nomi = vec!["toolu_x.input.json".to_string(), nome_r.clone()];
    attesi_nomi.sort();
    assert_eq!(nomi(&d2), attesi_nomi);
    let p2 = m2.clone();
    assert!(piega(&mut m2, 15, &d2, 800, true, Some(&piu)).unwrap().tolti == 0 && m2 == p2, "piegare due volte non cambia nulla");
    let mut meta = o2.clone();
    piega(&mut meta, 5, &d2, 800, true, Some(&piu)).unwrap();
    assert!(
        meta[..5] == p2[..5] && meta[5..] == o2[5..],
        "ciò che sta prima della frontiera non dipende da dove sta la frontiera"
    );

    // ciò che non si deve toccare: testi dell'utente e dell'assistente, riassunti, blocchi segnati, promemoria lunghi
    let lungo_r = format!("{}{}", "x".repeat(400), r);
    let mut m3 = vec![
        sis(r),
        u(r),
        asst(vec![tx(r), tx(&rip)]),
        json!({"role": "user", "content": [tx(&format!("riassunto {rip}")), {"type": "text", "text": rip, "cache_control": {"type": "ephemeral"}}]}),
        asst(vec![tx("ok")]),
        sis(&lungo_r),
        sis(&lungo_r),
    ];
    let o3 = m3.clone();
    assert_eq!(risparmi(&m3, &d2, 800, true, Some(&piu)), vec![0; 7]);
    assert!(piega(&mut m3, 7, &d2, 800, true, Some(&piu)).unwrap().tolti == 0 && m3 == o3);
}

fn storia() -> Vec<Value> {
    vec![
        u("primo"),
        sis("testata"),
        asst(vec![tx("guardo"), tu("t1", json!({"command": "ls ".repeat(400)}))]),
        tr("t1", &"x".repeat(900)),
        sis("a metà"),
        asst(vec![tu("t2", json!({"command": "pwd"}))]),
        tr("t2", "ok"),
        asst(vec![tx("risposta finale")]),
        u("secondo"),
        asst(vec![tu("t3", json!({"command": "echo ".repeat(500)}))]),
        tr("t3", &"y".repeat(2000)),
        asst(vec![tx("finale due")]),
        sis("in coda"),
        u("terzo"),
        asst(vec![tu("t4", json!({"command": "z".repeat(3000)}))]),
        tr("t4", &"w".repeat(3000)),
        u("quarto"),
        asst(vec![tx("risposta")]),
    ]
}

fn nota_turno(d2: &str, tolti: &[Value]) -> String {
    let h = sha1_smol::Sha1::from(canonico(&Value::Array(tolti.to_vec())).as_bytes()).digest().to_string();
    tipi::percorso(d2, &format!("turno_{}.json", &h[..16]))
}

/// true se il turno 0 non si chiude (il suo primo intermedio, indice 2, non è tra i tolti)
fn non_si_chiude(d2: &str, cambia: impl Fn(&mut Vec<Value>)) -> bool {
    let mut x = storia();
    cambia(&mut x);
    !livello2(&x, 0, 16, d2, &BTreeSet::new(), false).unwrap().1.indici.contains(&2)
}

#[test]
fn secondo_livello() {
    let d2 = cartella("livello2", &["o"]);
    let m = storia();
    let prima = m.clone();
    assert_eq!(inizi_turno(&m), vec![0, 8, 13, 16]);
    let (nuovi, info) = livello2(&m, 0, 16, &d2, &BTreeSet::new(), true).unwrap();
    assert!(m == prima, "livello2 non modifica la lista che riceve");
    let f1 = nota_turno(&d2, &[m[2].clone(), m[3].clone(), m[5].clone(), m[6].clone()]);
    let f2 = nota_turno(&d2, &[m[9].clone(), m[10].clone()]);
    let n1 = tipi::formatta(tipi::NOTA_TURNO, 4, &f1);
    let n2 = tipi::formatta(tipi::NOTA_TURNO, 2, &f2);
    let mut attesi = vec![
        Elem::Orig(0),
        Elem::Orig(1),
        Elem::Nuovo(sis(&n1)),
        Elem::Orig(4),
        Elem::Orig(7),
        Elem::Orig(8),
        Elem::Nuovo(sis(&n2)),
        Elem::Orig(11),
        Elem::Orig(12),
    ];
    attesi.extend((13..m.len()).map(Elem::Orig));
    assert_eq!(nuovi, attesi);
    let mut attesi_msgs = vec![m[0].clone(), m[1].clone(), sis(&n1), m[4].clone(), m[7].clone(), m[8].clone(), sis(&n2), m[11].clone(), m[12].clone()];
    attesi_msgs.extend(m[13..].iter().cloned());
    assert_eq!(materializza(m.clone(), nuovi.clone()), attesi_msgs);
    assert_eq!(
        info,
        Livello { turni: 2, indici: vec![2, 3, 5, 6, 9, 10], note: pyjson::plen(&n1) + pyjson::plen(&n2) }
    );
    assert_eq!(leggi_json(&f1), Value::Array(vec![m[2].clone(), m[3].clone(), m[5].clone(), m[6].clone()]));
    assert_eq!(leggi_json(&f2), Value::Array(vec![m[9].clone(), m[10].clone()]));
    assert_eq!(modo(&d2), 0o700);

    // da e protetti limitano i turni toccati; scrivi false non scrive
    assert_eq!(livello2(&m, 8, 16, &d2, &BTreeSet::new(), true).unwrap().1.indici, vec![9, 10]);
    assert_eq!(livello2(&m, 0, 13, &d2, &set_usize(&[8]), true).unwrap().1.indici, vec![2, 3, 5, 6]);
    assert_eq!(livello2(&m, 0, 12, &d2, &BTreeSet::new(), true).unwrap().1.indici, vec![2, 3, 5, 6], "il turno deve stare tutto prima di F2");
    let d3 = cartella("livello2_senza_scrittura", &["o"]);
    assert!(
        livello2(&m, 0, 16, &d3, &BTreeSet::new(), false).unwrap().1.indici == vec![2, 3, 5, 6, 9, 10] && !Path::new(&d3).exists()
    );

    // un punto di cache su un intermedio non cambia né la forma né il file
    let mut m2 = storia();
    m2[3]["content"][0]["cache_control"] = json!({"type": "ephemeral"});
    let (nuovi2, _) = livello2(&m2, 0, 16, &d2, &BTreeSet::new(), true).unwrap();
    assert_eq!(nuovi2[2], Elem::Nuovo(sis(&n1)));

    // turni che non si chiudono: immagine in un risultato, blocco sconosciuto, testo dell'utente a metà, coppia spezzata
    assert!(non_si_chiude(&d2, |x| x[3]["content"][0]["content"] = json!([{"type": "image", "source": {}}])));
    assert!(non_si_chiude(&d2, |x| x[2]["content"].as_array_mut().unwrap().push(json!({"type": "server_tool_use", "id": "s1"}))));
    assert!(non_si_chiude(&d2, |x| x[3]["content"].as_array_mut().unwrap().push(tx("aspetta, cambia strada"))));
    assert!(non_si_chiude(&d2, |x| x[6]["content"][0]["tool_use_id"] = json!("altro")));
    assert!(non_si_chiude(&d2, |x| {
        x[2]["content"][1]["input"]["command"] = json!("ls");
        x[3]["content"][0]["content"] = json!("x");
    }));
    assert!(tipi::SOGLIA_TURNO > 100);
    // ... e quelli che si chiudono lo stesso: promemoria accanto al risultato, thinking tra gli intermedi
    assert!(!non_si_chiude(&d2, |x| x[3]["content"].as_array_mut().unwrap().push(tx("<system-reminder>\nnota\n</system-reminder>"))));
    assert!(!non_si_chiude(&d2, |x| x[2]["content"].as_array_mut().unwrap().insert(0, json!({"type": "thinking", "thinking": "mm", "signature": "s"}))));
}

/// Appende quattro messaggi per ogni rilettura del file dato: il turno che rilegge sta in coda.
fn con(letture: &[&str]) -> Vec<Value> {
    let mut x = storia();
    for (i, p) in letture.iter().enumerate() {
        x.push(u(&format!("ancora {i}")));
        x.push(asst(vec![tu(&format!("r{i}"), json!({"file_path": p}))]));
        x.push(tr(&format!("r{i}"), "letto"));
        x.push(asst(vec![tx("ok")]));
    }
    x
}

#[test]
fn riletti_dei_turni() {
    let d2 = cartella("riletti", &["o"]);
    let m = storia();
    let f2 = nota_turno(&d2, &[m[9].clone(), m[10].clone()]);
    let t1 = tipi::percorso(&d2, "t1.txt");
    let t3_in = tipi::percorso(&d2, "t3.input.json");
    let t4 = tipi::percorso(&d2, "t4.txt");
    assert_eq!(riletti(&con(&[t1.as_str()]), &d2, 3), set_usize(&[0]));
    assert_eq!(riletti(&con(&[t3_in.as_str()]), &d2, 3), set_usize(&[8]));
    assert_eq!(riletti(&con(&[f2.as_str(), t4.as_str()]), &d2, 3), set_usize(&[8, 13]));
    assert_eq!(riletti(&con(&[t1.as_str(), "/tmp/altro.txt", "/tmp/b.txt"]), &d2, 2), set_usize(&[]), "la rilettura è troppo vecchia");
    assert_eq!(riletti(&con(&["/altrove/t1.txt"]), &d2, 3), set_usize(&[]));
}

fn valida(msgs: &[Value]) -> bool {
    // la regola dell'API: un messaggio system segue uno user, anche attraverso altri system
    let mut prec: Option<&str> = None;
    for m in msgs {
        let r = m["role"].as_str();
        if r == Some("system") && prec != Some("user") {
            return false;
        }
        if r != Some("system") {
            prec = r;
        }
    }
    true
}

fn lungo_file(d: &str, msgs: &[Value]) -> String {
    let h = sha1_smol::Sha1::from(canonico(&Value::Array(msgs.to_vec())).as_bytes()).digest().to_string();
    tipi::percorso(d, &format!("lungo_{}.json", &h[..16]))
}

fn linea(testo: &str, path: &str) -> String {
    tipi::LINEA_LUNGO.replace("{testo}", testo).replace("{path}", path)
}

#[test]
fn terzo_livello() {
    let d4 = cartella("livello3", &["o"]);
    let m = storia();
    let prima = m.clone();
    let chiudi = set_usize(&[8, 13]);
    let (nuovi, info) = livello3(&m, None, &chiudi, &d4, true).unwrap();
    assert!(m == prima, "livello3 non modifica la lista che riceve");
    let g1 = lungo_file(&d4, &m[8..13]);
    let g2 = lungo_file(&d4, &m[13..16]);
    let nota = format!("{}{}{}", tipi::NOTA_LUNGO, linea("secondo", &g1), linea("terzo", &g2));
    let mut attesi: Vec<Elem> = (0..8).map(Elem::Orig).collect();
    attesi.extend([Elem::Orig(16), Elem::Nuovo(sis(&nota)), Elem::Orig(17)]);
    assert_eq!(nuovi, attesi);
    assert!(valida(&materializza(m.clone(), nuovi.clone())));
    assert_eq!(info, Livello { turni: 2, indici: (8..16).collect(), note: pyjson::plen(&nota) });
    assert_eq!(leggi_json(&g1), Value::Array(m[8..13].to_vec()));
    assert_eq!(leggi_json(&g2), Value::Array(m[13..16].to_vec()));
    assert_eq!(modo(&d4), 0o700);

    // il primo turno e l'ultimo non si archiviano mai; conta l'indice del messaggio, non l'uguaglianza
    assert_eq!(livello3(&m, None, &set_usize(&[0, 16]), &d4, true).unwrap().1.turni, 0);
    // la copia di m[8] del Python non ha indice: nessun indice di inizio turno, quindi nessun turno
    assert_eq!(livello3(&m, None, &BTreeSet::new(), &d4, true).unwrap().1.turni, 0);

    // turni non consecutivi: due messaggi system
    let (nuovi, info) = livello3(&m, None, &set_usize(&[8]), &d4, true).unwrap();
    let mut attesi: Vec<Elem> = (0..8).map(Elem::Orig).collect();
    attesi.extend([Elem::Orig(13), Elem::Nuovo(sis(&format!("{}{}", tipi::NOTA_LUNGO, linea("secondo", &g1))))]);
    attesi.extend((14..m.len()).map(Elem::Orig));
    assert_eq!(nuovi, attesi);
    assert!(valida(&materializza(m.clone(), nuovi.clone())) && info.indici == (8..13).collect::<Vec<usize>>());

    let d5 = cartella("livello3_senza_scrittura", &["o"]);
    assert_eq!(livello3(&m, None, &chiudi, &d5, false).unwrap().1.turni, 2);
    assert!(!Path::new(&d5).exists());

    // testo della riga: senza promemoria, spazi compressi, al più TESTO_LUNGO caratteri
    let x = vec![
        u("primo"),
        asst(vec![tx("r")]),
        json!({"role": "user", "content": [tx("<system-reminder>\nx\n</system-reminder>"), tx(&format!("  riga uno\n\n riga   due {}", "k".repeat(200)))]}),
        asst(vec![tx("ok")]),
        u("ultimo"),
        asst(vec![tx("fine")]),
    ];
    let (nuovi, _) = livello3(&x, None, &set_usize(&[2]), &d5, false).unwrap();
    let riga = materializza(x.clone(), nuovi)[3]["content"].clone();
    let testo = format!("riga uno riga due {}", "k".repeat(200));
    assert_eq!(riga, json!(format!("{}{}", tipi::NOTA_LUNGO, linea(&testo[..100], &lungo_file(&d5, &x[2..4])))));

    // i messaggi che aggiungono o tolgono strumenti restano in contesto, dopo la nota, nel loro ordine
    let add = json!({"role": "system", "content": [tx("<system-reminder>nuovi</system-reminder>"), {"type": "tool_addition", "tool": {"type": "custom", "definition": {"name": "T"}}}]});
    let rem = json!({"role": "system", "content": [{"type": "tool_removal", "tool_name": "T"}]});
    let zz = vec![
        u("primo"),
        asst(vec![tx("r")]),
        u("secondo"),
        add.clone(),
        asst(vec![tx("ok")]),
        u("terzo"),
        rem.clone(),
        asst(vec![tx("ok")]),
        u("quarto"),
        asst(vec![tx("fine")]),
    ];
    let (nuovi, info) = livello3(&zz, None, &set_usize(&[2]), &d5, false).unwrap();
    let mut attesi: Vec<Elem> = vec![Elem::Orig(0), Elem::Orig(1), Elem::Orig(5)];
    attesi.push(Elem::Nuovo(sis(&format!("{}{}", tipi::NOTA_LUNGO, linea("secondo", &lungo_file(&d5, &zz[2..5]))))));
    attesi.push(Elem::Orig(3));
    attesi.extend((6..zz.len()).map(Elem::Orig));
    assert_eq!(nuovi, attesi);
    let mat = materializza(zz.clone(), nuovi.clone());
    assert!(mat[4] == add && valida(&mat) && info.indici == vec![2, 4], "{info:?}");
}

#[test]
fn file_toccati_tra_due_indici() {
    let y = vec![
        u("a"),
        asst(vec![tu("r1", json!({"file_path": "/p/a.py"}))]),
        tr("r1", "ok"),
        asst(vec![tx("ok")]),
        u("b"),
        asst(vec![tu("r2", json!({"path": "/p/b"})), tu("r3", json!({"notebook_path": "/p/c.ipynb"})), tu("r4", json!({"command": "ls /p/z"}))]),
        tr("r2", "ok"),
        asst(vec![tx("ok")]),
    ];
    assert_eq!(file_toccati(&y, 0, 4), set_str(&["/p/a.py"]));
    assert_eq!(file_toccati(&y, 4, 8), set_str(&["/p/b", "/p/c.ipynb"]));
    assert_eq!(file_toccati(&y, 0, 8), set_str(&["/p/a.py", "/p/b", "/p/c.ipynb"]));
    assert_eq!(file_toccati(&y, 2, 4), set_str(&[]));
}

#[test]
fn immagini_dei_risultati() {
    // ognuna diventa una nota, il file decodificato resta su disco; cache_control e tipi ignoti restano
    use base64::Engine;
    let b64 = |d: &[u8]| base64::engine::general_purpose::STANDARD.encode(d);
    let (png, jpg) = (b"\x89PNG\r\n\x1a\nfinto".as_slice(), b"\xff\xd8finto".as_slice());
    let img = |t: &str, d: &[u8]| json!({"type": "image", "source": {"type": "base64", "media_type": t, "data": b64(d)}});
    let d6 = cartella("immagini", &["s", "originali"]);
    let mut con_cc = img("image/png", png);
    con_cc["cache_control"] = json!({"type": "ephemeral"});
    let contenuto = json!([{"type": "text", "text": "fatto"}, img("image/png", png), img("image/jpeg", jpg), con_cc, img("image/tiff", png)]);
    let mut m = vec![
        u("guarda"),
        asst(vec![json!({"type": "tool_use", "id": "toolu_img1", "name": "shot", "input": {}})]),
        json!({"role": "user", "content": [ris("toolu_img1", contenuto.clone())]}),
        asst(vec![json!({"type": "text", "text": "visto"})]),
    ];
    let m0 = m.clone();
    let nota = |d: &str, n: &str| tipi::NOTA_IMMAGINE.replace("{path}", &tipi::percorso(d, n));
    let (n1, n2) = (nota(&d6, "toolu_img1_1.png"), nota(&d6, "toolu_img1_2.jpg"));
    let si = Piu { input: 2000, doppi: true, ripristinati: true, immagini: true };
    let no = Piu { immagini: false, ..si };
    assert_eq!(risparmi(&m, &d6, 800, true, Some(&si)), vec![0, 0, -lunghezza(&n1) - lunghezza(&n2), 0]);
    assert_eq!(risparmi(&m, &d6, 800, true, Some(&no)), vec![0, 0, 0, 0]);
    assert_eq!(m, m0);
    let esito = piega(&mut m, 3, &d6, 800, true, Some(&si)).unwrap();
    assert_eq!(esito, Piegato { tolti: -lunghezza(&n1) - lunghezza(&n2), immagini: 2, ..Default::default() });
    let c = contenuto.as_array().unwrap();
    let atteso = json!([c[0], {"type": "text", "text": n1}, {"type": "text", "text": n2}, c[3], c[4]]);
    assert_eq!(m[2]["content"][0]["content"], atteso);
    assert_eq!(fs::read(tipi::percorso(&d6, "toolu_img1_1.png")).unwrap(), png);
    assert_eq!(fs::read(tipi::percorso(&d6, "toolu_img1_2.jpg")).unwrap(), jpg);
    assert_eq!(nomi(&d6), vec!["toolu_img1_1.png", "toolu_img1_2.jpg"]);
    // base64 guasto: la nota resta, il file no
    let d7 = cartella("immagini-guaste", &["s", "originali"]);
    let mut g = m0.clone();
    g[2]["content"][0]["content"][1]["source"]["data"] = json!("non base64!");
    piega(&mut g, 3, &d7, 800, true, Some(&si)).unwrap();
    assert_eq!(g[2]["content"][0]["content"][1], json!({"type": "text", "text": nota(&d7, "toolu_img1_1.png")}));
    assert_eq!(nomi(&d7), vec!["toolu_img1_2.jpg"]);
}
