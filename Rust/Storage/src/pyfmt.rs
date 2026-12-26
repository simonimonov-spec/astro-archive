//! Python's own rules where metadata depends on them: str() of a value, float() of a value
//! (`finite` in Backend/Fits/images.py) and truthiness. Values are serde_json Values as Python
//! would have them after json.loads.
use serde_json::{Number,Value};

/// repr(float) / str(float): the shortest digits that read back the same, in exponent form
/// below 1e-4 and from 1e16 up ("1e-05", "1e+16"), else with at least one decimal ("30.0").
pub(crate) fn float_repr(x:f64)->String {
    if x.is_nan() { return "nan".into(); }
    if x.is_infinite() { return if x>0.0 {"inf".into()} else {"-inf".into()}; }
    if x==0.0 { return if x.is_sign_negative() {"-0.0".into()} else {"0.0".into()}; }
    // Rust's {:e} gives the same shortest digits: "1.5e-7", "3e1".
    let sci=format!("{x:e}");
    let (mantissa,exponent)=sci.split_once('e').unwrap_or((&sci,"0"));
    let exponent:i32=exponent.parse().unwrap_or(0);
    if !(-4..16).contains(&exponent) {
        let sign=if exponent<0 {'-'} else {'+'};
        return format!("{mantissa}e{sign}{:02}",exponent.abs());
    }
    let (negative,mantissa)=match mantissa.strip_prefix('-') { Some(m)=>(true,m), None=>(false,mantissa) };
    let digits:String=mantissa.chars().filter(|c|*c!='.').collect();
    let point=exponent+1;  // digits before the decimal point
    let mut text=if point<=0 {
        format!("0.{}{}","0".repeat((-point) as usize),digits)
    } else if point as usize>=digits.len() {
        format!("{}{}.0",digits,"0".repeat(point as usize-digits.len()))
    } else {
        format!("{}.{}",&digits[..point as usize],&digits[point as usize..])
    };
    if negative { text.insert(0,'-'); }
    text
}

/// True when a JSON number is an integer for Python (no point, no exponent).
fn is_int(number:&Number)->bool { !number.to_string().contains(['.','e','E']) }

/// Python's str() of a value from json.loads.
pub(crate) fn str_of(value:&Value)->String {
    match value {
        Value::String(text)=>text.clone(),
        _=>repr(value),
    }
}

/// Python's repr() of a value from json.loads (strings in single quotes, as in str(list)).
pub(crate) fn repr(value:&Value)->String {
    match value {
        Value::Null=>"None".into(),
        Value::Bool(true)=>"True".into(),
        Value::Bool(false)=>"False".into(),
        Value::Number(n) if is_int(n)=>{
            let text=n.to_string();
            let (sign,digits)=match text.strip_prefix('-') { Some(d)=>("-",d), None=>("",text.as_str()) };
            let digits=digits.trim_start_matches('0');
            if digits.is_empty() { "0".into() } else { format!("{sign}{digits}") }
        },
        Value::Number(n)=>float_repr(n.to_string().parse().unwrap_or(f64::NAN)),
        Value::String(text)=>{
            let quote=if text.contains('\'') && !text.contains('"') {'"'} else {'\''};
            let mut out=String::from(quote);
            for c in text.chars() {
                match c {
                    '\\'=>out.push_str("\\\\"),
                    '\n'=>out.push_str("\\n"),
                    '\r'=>out.push_str("\\r"),
                    '\t'=>out.push_str("\\t"),
                    c if c==quote=>{ out.push('\\'); out.push(c); },
                    c if (c as u32)<0x20 || c as u32==0x7f=>out.push_str(&format!("\\x{:02x}",c as u32)),
                    c=>out.push(c),
                }
            }
            out.push(quote);
            out
        },
        Value::Array(items)=>format!("[{}]",items.iter().map(repr).collect::<Vec<_>>().join(", ")),
        Value::Object(map)=>format!("{{{}}}",map.iter().map(|(k,v)|format!("{}: {}",repr(&Value::String(k.clone())),repr(v))).collect::<Vec<_>>().join(", ")),
    }
}

/// float(text) for a str: surrounding whitespace, a sign, digits with single underscores between
/// them, inf/infinity/nan in any case.
fn parse_float(text:&str)->Option<f64> {
    let text=text.trim();
    if text.is_empty() { return None; }
    let bytes=text.as_bytes();
    let mut clean=String::with_capacity(text.len());
    for (i,c) in text.char_indices() {
        if c=='_' {
            let before=i>0 && bytes[i-1].is_ascii_digit();
            let after=bytes.get(i+1).is_some_and(u8::is_ascii_digit);
            if !(before && after) { return None; }
            continue;
        }
        clean.push(c);
    }
    let lower=clean.to_ascii_lowercase();
    let body=lower.trim_start_matches(['+','-']);
    if lower.len()-body.len()>1 { return None; }
    if matches!(body,"inf"|"infinity"|"nan") { return lower.parse().ok(); }
    // Rust accepts the same decimal and exponent forms; refuse what Python refuses.
    if !body.bytes().all(|b|b.is_ascii_digit() || b"+-.e".contains(&b)) { return None; }
    lower.parse().ok()
}

/// `finite` of images.py: float(value) when it is finite, else None.
pub(crate) fn finite(value:Option<&Value>)->Option<f64> {
    let number=match value? {
        Value::Number(n)=>n.to_string().parse::<f64>().ok(),
        Value::Bool(b)=>Some(f64::from(u8::from(*b))),
        Value::String(text)=>parse_float(text),
        _=>None,
    }?;
    number.is_finite().then_some(number)
}

/// Python's truthiness of a value.
pub(crate) fn truthy(value:Option<&Value>)->bool {
    match value {
        None|Some(Value::Null)=>false,
        Some(Value::Bool(b))=>*b,
        Some(Value::Number(n))=>n.to_string().parse::<f64>().is_ok_and(|x|x!=0.0),
        Some(Value::String(s))=>!s.is_empty(),
        Some(Value::Array(a))=>!a.is_empty(),
        Some(Value::Object(o))=>!o.is_empty(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn floats_print_as_python() {
        for (x,text) in [(30.0,"30.0"),(1e-5,"1e-05"),(1e16,"1e+16"),(1e15,"1000000000000000.0"),(0.0015,"0.0015"),
                         (-2.5,"-2.5"),(123456.789,"123456.789"),(1.5e-7,"1.5e-07"),(0.0001,"0.0001"),(2.0f64.powi(60),"1.152921504606847e+18")] {
            assert_eq!(float_repr(x),text);
        }
    }

    #[test]
    fn float_parses_as_python() {
        assert_eq!(finite(Some(&json!(" 30 "))),Some(30.0));
        assert_eq!(finite(Some(&json!("1_000"))),Some(1000.0));
        assert_eq!(finite(Some(&json!("1__0"))),None);
        assert_eq!(finite(Some(&json!("inf"))),None);
        assert_eq!(finite(Some(&json!(".5"))),Some(0.5));
        assert_eq!(finite(Some(&json!("abc"))),None);
        assert_eq!(finite(Some(&json!(true))),Some(1.0));
        assert_eq!(finite(Some(&json!([1]))),None);
        assert_eq!(repr(&json!(["a",1,2.5,null])),"['a', 1, 2.5, None]");
    }
}
