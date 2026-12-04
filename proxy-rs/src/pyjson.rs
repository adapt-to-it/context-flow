//! JSON scritto byte per byte come json.dumps di Python, e le misure di stringa di Python (code point).
//! serde_json ha preserve_order (Map = IndexMap: per togliere una chiave usare shift_remove, mai remove)
//! e arbitrary_precision (un Number conserva il testo letto).
use serde_json::Value;

/// Opzioni di json.dumps.
#[derive(Clone, Copy, Debug)]
pub struct Opzioni {
    pub ensure_ascii: bool,
    pub sort_keys: bool,
    /// separatore tra elementi, per esempio ", " o ","
    pub voci: &'static str,
    /// separatore tra chiave e valore, per esempio ": " o ":"
    pub chiavi: &'static str,
    /// indent di Python: Some(n) va a capo e rientra di n spazi per livello
    pub rientro: Option<usize>,
}

/// json.dumps(x, ensure_ascii=False, separators=(",", ":")): il corpo inviato all'API (_bytes di fold.py).
pub const COMPATTO: Opzioni = Opzioni { ensure_ascii: false, sort_keys: false, voci: ",", chiavi: ":", rientro: None };
/// json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")): canonico() del nucleo.
pub const CANONICO: Opzioni = Opzioni { ensure_ascii: false, sort_keys: true, voci: ",", chiavi: ":", rientro: None };
/// json.dumps(x, ensure_ascii=False): le lunghezze (_lunghezza_json, ombra) e il file .input.json.
pub const UNICODE: Opzioni = Opzioni { ensure_ascii: false, sort_keys: false, voci: ", ", chiavi: ": ", rientro: None };
/// json.dumps(x): righe di log e stato.json.
pub const ASCII: Opzioni = Opzioni { ensure_ascii: true, sort_keys: false, voci: ", ", chiavi: ": ", rientro: None };
/// json.dumps(x, ensure_ascii=False, indent=1): i file dei turni (turno_*.json, lungo_*.json).
pub const RIENTRO1: Opzioni = Opzioni { ensure_ascii: false, sort_keys: false, voci: ",", chiavi: ": ", rientro: Some(1) };

/// json.dumps(v, ...) di Python.
pub fn dumps(v: &Value, o: &Opzioni) -> String {
    let mut out = String::new();
    scrivi(v, o, 0, &mut out);
    out
}

/// Scrive un valore al livello di annidamento dato.
fn scrivi(v: &Value, o: &Opzioni, livello: usize, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => out.push_str(&numero(n)),
        Value::String(s) => scrivi_stringa(s, o.ensure_ascii, out),
        Value::Array(a) => {
            if a.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push_str(o.voci);
                }
                a_capo(o, livello + 1, out);
                scrivi(x, o, livello + 1, out);
            }
            a_capo(o, livello, out);
            out.push(']');
        }
        Value::Object(m) => {
            if m.is_empty() {
                out.push_str("{}");
                return;
            }
            let mut coppie: Vec<(&String, &Value)> = m.iter().collect();
            if o.sort_keys {
                coppie.sort_by(|a, b| a.0.cmp(b.0));
            }
            out.push('{');
            for (i, (k, x)) in coppie.into_iter().enumerate() {
                if i > 0 {
                    out.push_str(o.voci);
                }
                a_capo(o, livello + 1, out);
                scrivi_stringa(k, o.ensure_ascii, out);
                out.push_str(o.chiavi);
                scrivi(x, o, livello + 1, out);
            }
            a_capo(o, livello, out);
            out.push('}');
        }
    }
}

/// Va a capo e rientra, solo se le opzioni hanno un indent.
fn a_capo(o: &Opzioni, livello: usize, out: &mut String) {
    if let Some(n) = o.rientro {
        out.push('\n');
        out.push_str(&" ".repeat(n * livello));
    }
}

/// Numero come lo scrive json.dumps: il testo letto se è un intero, altrimenti il float_repr.
fn numero(n: &serde_json::Number) -> String {
    let t = n.to_string();
    if !t.contains(|c| matches!(c, '.' | 'e' | 'E')) {
        if t == "-0" {
            "0".to_string()
        } else {
            t
        }
    } else {
        // Un Number contiene sempre testo JSON valido, quindi il parse non fallisce.
        let f: f64 = t.parse().expect("numero JSON valido");
        float_repr(f)
    }
}

/// Stringa JSON come json.dumps, con \uXXXX per i caratteri fuori da 0x20..=0x7e se ensure_ascii.
fn scrivi_stringa(s: &str, ascii: bool, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 || (ascii && !(0x20..=0x7e).contains(&(c as u32))) => {
                let cp = c as u32;
                if cp > 0xffff {
                    let v = cp - 0x10000;
                    let alto = 0xd800 + (v >> 10);
                    let basso = 0xdc00 + (v & 0x3ff);
                    out.push_str(&format!("\\u{:04x}\\u{:04x}", alto, basso));
                } else {
                    out.push_str(&format!("\\u{:04x}", cp));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// repr(float) di Python, come lo scrive json.dumps (inf → Infinity, nan → NaN).
pub fn float_repr(f: f64) -> String {
    if f.is_nan() {
        return "NaN".to_string();
    }
    if f.is_infinite() {
        return if f > 0.0 { "Infinity" } else { "-Infinity" }.to_string();
    }
    // Notazione scientifica con la rappresentazione più corta che torna indietro, per esempio "-1.5e-7".
    let scientifica = format!("{:e}", f);
    let (mantissa, esponente) = scientifica
        .split_once('e')
        .expect("notazione scientifica di f64");
    let x: i32 = esponente.parse().expect("esponente di f64");
    let (negativo, mantissa) = match mantissa.strip_prefix('-') {
        Some(m) => (true, m),
        None => (false, mantissa),
    };
    let cifre: String = mantissa.chars().filter(|c| *c != '.').collect();

    let mut out = String::new();
    if negativo {
        out.push('-');
    }
    if (-4..16).contains(&x) {
        if x >= 0 {
            let k = x as usize + 1;
            if cifre.len() <= k {
                out.push_str(&cifre);
                out.push_str(&"0".repeat(k - cifre.len()));
                out.push_str(".0");
            } else {
                out.push_str(&cifre[..k]);
                out.push('.');
                out.push_str(&cifre[k..]);
            }
        } else {
            out.push_str("0.");
            out.push_str(&"0".repeat((-x - 1) as usize));
            out.push_str(&cifre);
        }
    } else {
        out.push_str(&cifre[..1]);
        if cifre.len() > 1 {
            out.push('.');
            out.push_str(&cifre[1..]);
        }
        out.push('e');
        out.push(if x < 0 { '-' } else { '+' });
        out.push_str(&format!("{:02}", x.abs()));
    }
    out
}

/// len(s) di Python: code point.
pub fn plen(s: &str) -> usize {
    s.chars().count()
}

/// s[:n] di Python: i primi n code point.
pub fn testa(s: &str, n: usize) -> &str {
    match s.char_indices().nth(n) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

/// " ".join(s.split()) di Python: spazi di Python (str.isspace), parole unite da uno spazio.
pub fn comprimi_spazi(s: &str) -> String {
    s.split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .filter(|p| !p.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(s: &str) -> Value {
        serde_json::from_str(s).expect("JSON di test valido")
    }

    #[test]
    fn float_repr_come_python() {
        assert_eq!(float_repr(1e16), "1e+16");
        assert_eq!(float_repr(1e15), "1000000000000000.0");
        assert_eq!(float_repr(1.5e-7), "1.5e-07");
        assert_eq!(float_repr(0.0001), "0.0001");
        assert_eq!(float_repr(1e-05), "1e-05");
        assert_eq!(float_repr(-0.0), "-0.0");
        assert_eq!(float_repr(1.0), "1.0");
        assert_eq!(float_repr(0.1 + 0.2), "0.30000000000000004");
        assert_eq!(float_repr(f64::INFINITY), "Infinity");
        assert_eq!(float_repr(f64::NEG_INFINITY), "-Infinity");
        assert_eq!(float_repr(f64::NAN), "NaN");
    }

    #[test]
    fn numeri_interi_e_float() {
        let v = parse("[123456789012345678901234, -0, 1E2]");
        assert_eq!(dumps(&v, &ASCII), "[123456789012345678901234, 0, 100.0]");
    }

    #[test]
    fn ascii_escape_stringhe() {
        let v = parse(r#"{"a":"è\u0001\u007f😀\"\\\n","b":[],"c":{}}"#);
        assert_eq!(
            dumps(&v, &ASCII),
            "{\"a\": \"\\u00e8\\u0001\\u007f\\ud83d\\ude00\\\"\\\\\\n\", \"b\": [], \"c\": {}}"
        );
    }

    #[test]
    fn compatto_lascia_il_grezzo() {
        let v = parse(r#"{"a":"è\u0001\u007f😀\"\\\n","b":[],"c":{}}"#);
        assert_eq!(
            dumps(&v, &COMPATTO),
            "{\"a\":\"è\\u0001\u{7f}😀\\\"\\\\\\n\",\"b\":[],\"c\":{}}"
        );
    }

    #[test]
    fn rientro1_come_python_indent() {
        let v = parse(r#"{"z":[1,{"a":"è"}],"b":[]}"#);
        assert_eq!(
            dumps(&v, &RIENTRO1),
            "{\n \"z\": [\n  1,\n  {\n   \"a\": \"è\"\n  }\n ],\n \"b\": []\n}"
        );
    }

    #[test]
    fn sort_keys_per_byte() {
        let v = parse(r#"{"b":1,"a":{"d":2,"c":3}}"#);
        assert_eq!(dumps(&v, &CANONICO), r#"{"a":{"c":3,"d":2},"b":1}"#);
    }

    #[test]
    fn misure_di_python() {
        assert_eq!(plen("a😀è"), 3);
        assert_eq!(testa("a😀è", 2), "a😀");
        assert_eq!(testa("a😀è", 9), "a😀è");
        assert_eq!(testa("abc", 0), "");
    }

    #[test]
    fn comprimi_spazi_come_python() {
        assert_eq!(comprimi_spazi("a\x1cb\u{a0}c\u{200b}d"), "a b c\u{200b}d");
        assert_eq!(comprimi_spazi("  uno \n\t due  "), "uno due");
    }
}
