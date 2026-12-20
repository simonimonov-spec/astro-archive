//! ECSV reports as Backend/Preparation/artifacts.py wrote them with astropy's Table (MaskedColumn
//! per key, table.meta['limitations'], format='ascii.ecsv'): numpy's column types, str() of each
//! value, "" for a missing one, the CSV quoting of astropy's writer and the YAML header of PyYAML
//! (width 130, non-ASCII text in double quotes with \u escapes). A limitation in plain ASCII text,
//! a value that is not plain text or a number, or an unusual column name answers {"fallback"}
//! and stays with astropy (against it see Workspace/ecsv-parity.py).
use serde_json::{Value,json};

const WIDTH:usize=130;
const INDENT:usize=6;

#[derive(PartialEq)]
enum Kind { Bool, Int, Float, Text }

/// Python's repr of a float (shortest round trip; exponent form below 1e-4 or from 1e16).
fn py_float(x:f64)->String {
    if x.is_nan() { return "nan".into(); }
    if x.is_infinite() { return if x>0.0 { "inf".into() } else { "-inf".into() }; }
    if x==0.0 { return if x.is_sign_negative() { "-0.0".into() } else { "0.0".into() }; }
    let sci=format!("{x:e}");
    let (mantissa,exp)=sci.split_once('e').unwrap_or((&sci,"0"));
    let exp:i32=exp.parse().unwrap_or(0);
    let (sign,mantissa)=mantissa.strip_prefix('-').map_or(("",mantissa),|m|("-",m));
    let digits:String=mantissa.chars().filter(|c|*c!='.').collect();
    if !(-4..16).contains(&exp) {
        let m=if digits.len()>1 { format!("{}.{}",&digits[..1],&digits[1..]) } else { digits.clone() };
        return format!("{sign}{m}e{}{:02}",if exp<0 { '-' } else { '+' },exp.abs());
    }
    if exp<0 { return format!("{sign}0.{}{digits}","0".repeat((-exp-1) as usize)); }
    let point=exp as usize+1;
    if digits.len()<=point { format!("{sign}{digits}{}.0","0".repeat(point-digits.len())) } else { format!("{sign}{}.{}",&digits[..point],&digits[point..]) }
}

/// PyYAML's write_double_quoted (allow_unicode=False) starting at `column`; the new column.
fn double_quoted(out:&mut String,text:&str,mut column:usize,whitespace:bool)->usize {
    let chars:Vec<char>=text.chars().collect();
    let mut write=|out:&mut String,column:&mut usize,s:&str|{ out.push_str(s); *column+=s.chars().count(); };
    write(out,&mut column,if whitespace { "\"" } else { " \"" });
    let (mut start,mut end)=(0usize,0usize);
    while end<=chars.len() {
        let ch=chars.get(end).copied();
        if ch.is_none_or(|c|"\"\\\u{85}\u{2028}\u{2029}\u{FEFF}".contains(c) || !(' '..='~').contains(&c)) {
            if start<end { let s:String=chars[start..end].iter().collect(); write(out,&mut column,&s); start=end; }
            if let Some(c)=ch {
                let escaped=match c { '\0'=>"\\0".into(),'\x07'=>"\\a".into(),'\x08'=>"\\b".into(),'\t'=>"\\t".into(),'\n'=>"\\n".into(),'\x0B'=>"\\v".into(),
                    '\x0C'=>"\\f".into(),'\r'=>"\\r".into(),'\x1B'=>"\\e".into(),'"'=>"\\\"".into(),'\\'=>"\\\\".into(),'\u{85}'=>"\\N".into(),'\u{A0}'=>"\\_".into(),
                    '\u{2028}'=>"\\L".into(),'\u{2029}'=>"\\P".into(),
                    c if (c as u32)<=0xFF=>format!("\\x{:02X}",c as u32), c if (c as u32)<=0xFFFF=>format!("\\u{:04X}",c as u32), c=>format!("\\U{:08X}",c as u32) };
                write(out,&mut column,&escaped);
                start=end+1;
            }
        }
        if 0<end && end+1<chars.len() && (ch==Some(' ') || start>=end) && column as isize+end as isize-start as isize>WIDTH as isize {
            let mut s:String=if start<end { chars[start..end].iter().collect() } else { String::new() };
            s.push('\\');
            if start<end { start=end; }
            write(out,&mut column,&s);
            out.push('\n'); out.push_str(&" ".repeat(INDENT)); column=INDENT;
            if chars[start]==' ' { write(out,&mut column,"\\"); }
        }
        end+=1;
    }
    write(out,&mut column,"\"");
    column
}

/// A name PyYAML writes plain and astropy writes bare on the names line.
fn plain_name(name:&str)->bool {
    let b=name.as_bytes();
    !b.is_empty() && b[0].is_ascii_alphabetic() && b.iter().all(|c|c.is_ascii_alphanumeric())
        && !["yes","Yes","YES","no","No","NO","true","True","TRUE","false","False","FALSE","on","On","ON","off","Off","OFF","null","Null","NULL"].contains(&name)
}

/// One CSV field as astropy's writer makes it (strip spaces and tabs, "" when empty, quotes when
/// it holds a space or a quote).
fn field(text:&str)->String {
    let t=text.trim_matches([' ','\t']);
    if t.is_empty() { return "\"\"".into(); }
    if t.contains([' ','"']) { format!("\"{}\"",t.replace('"',"\"\"")) } else { t.to_string() }
}

/// `{"keys":[…],"columns":[[value,…],…],"limitations":[…],"linesep"}` → `{"text"}` or `{"fallback"}`.
pub(crate) fn ecsv(req:&Value)->Result<Value,String> {
    let keys:Vec<&str>=req["keys"].as_array().ok_or("Missing keys")?.iter().map(|k|k.as_str().unwrap_or("")).collect();
    let columns=req["columns"].as_array().ok_or("Missing columns")?;
    let limitations=req["limitations"].as_array().ok_or("Missing limitations")?;
    let linesep=req["linesep"].as_str().unwrap_or("\n");
    if keys.len()!=columns.len() || keys.is_empty() || !keys.iter().all(|k|plain_name(k)) { return Ok(json!({"fallback":"names"})); }
    let mut kinds=Vec::new();let mut cells:Vec<Vec<String>>=Vec::new();
    for column in columns {
        let values=column.as_array().ok_or("Invalid column")?;
        let present:Vec<&Value>=values.iter().filter(|v|!v.is_null()).collect();
        if present.iter().any(|v|!(v.is_boolean() || v.is_number() || v.is_string())) { return Ok(json!({"fallback":"value"})); }
        let float=|v:&Value|v.is_number() && v.to_string().contains(['.','e','E']);
        // control characters (CSV line breaks) and integers numpy cannot hold as int64: astropy
        if present.iter().any(|v|v.as_str().is_some_and(|s|s.chars().any(|c|c<' ')) || (v.is_number() && !float(v) && v.as_i64().is_none())) { return Ok(json!({"fallback":"value"})); }
        let numeric=!present.is_empty() && present.iter().all(|v|v.is_boolean() || v.is_number());
        let kind=if !numeric { Kind::Text } else if values.len()!=present.len() || present.iter().any(|v|float(v)) { Kind::Float } else if present.iter().all(|v|v.is_boolean()) { Kind::Bool } else { Kind::Int };
        let text=|v:&Value|->String { match (&kind,v) {
            (_,Value::Null)=>String::new(),
            (Kind::Float,Value::Bool(b))=>if *b { "1.0".into() } else { "0.0".into() },
            (Kind::Float,Value::Number(n))=>py_float(n.to_string().parse::<f64>().unwrap_or(f64::NAN)),
            (Kind::Int,Value::Bool(b))=>if *b { "1".into() } else { "0".into() },
            (_,Value::Bool(b))=>if *b { "True".into() } else { "False".into() },
            (_,Value::Number(n))=>{ let t=n.to_string(); if float(v) { py_float(t.parse::<f64>().unwrap_or(f64::NAN)) } else { t } }
            (_,Value::String(s))=>s.clone(),
            _=>String::new(),
        }};
        cells.push(values.iter().map(text).collect());
        kinds.push(kind);
    }
    // the YAML header
    let mut yaml=String::from("%ECSV 1.0\n---\ndatatype:\n");
    for (key,kind) in keys.iter().zip(&kinds) {
        yaml+=&format!("- {{name: {key}, datatype: {}}}\n",match kind { Kind::Bool=>"bool", Kind::Int=>"int64", Kind::Float=>"float64", Kind::Text=>"string" });
    }
    yaml+="meta: !!omap\n- limitations: [";
    let mut column=16;
    for (i,item) in limitations.iter().enumerate() {
        let Some(text)=item.as_str() else { return Ok(json!({"fallback":"limitations"})) };
        // PyYAML writes printable ASCII text plain or in single quotes: left to astropy
        if text.chars().all(|c|c=='\n' || (' '..='~').contains(&c)) { return Ok(json!({"fallback":"limitations"})); }
        let mut whitespace=i==0;
        if i>0 { yaml.push(','); column+=1; }
        if column>WIDTH { yaml.push('\n'); yaml+=&" ".repeat(INDENT); column=INDENT; whitespace=true; }
        column=double_quoted(&mut yaml,text,column,whitespace);
    }
    yaml+="]\nschema: astropy-2.0\n";
    let mut lines:Vec<String>=yaml.lines().map(|l|format!("# {l}")).collect();
    lines.push(keys.join(" "));
    let rows=cells.first().map_or(0,Vec::len);
    if cells.iter().any(|c|c.len()!=rows) { return Err("Invalid columns".into()); }
    for r in 0..rows { lines.push(cells.iter().map(|c|field(&c[r])).collect::<Vec<_>>().join(" ")); }
    let mut text=lines.join(linesep);
    text+=linesep;
    Ok(json!({"text":text}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn floats_print_like_python() {
        for (x,s) in [(2.5,"2.5"),(12.0,"12.0"),(1e16,"1e+16"),(1e-5,"1e-05"),(0.0001,"0.0001"),(123456789.125,"123456789.125"),(-1.5e-7,"-1.5e-07"),(1.2345678901234567e300,"1.2345678901234567e+300")] {
            assert_eq!(py_float(x),s);
        }
    }

    #[test]
    fn report_columns_quotes_and_header() {
        let out=ecsv(&json!({"keys":["id","fwhm","stars","ok","note"],"columns":[["a","b"],[2.5,null],[12,3],[true,false],["кадър 1",""]],
            "limitations":["Я"],"linesep":"\n"})).unwrap();
        assert_eq!(out["text"],"# %ECSV 1.0\n# ---\n# datatype:\n# - {name: id, datatype: string}\n# - {name: fwhm, datatype: float64}\n\
# - {name: stars, datatype: int64}\n# - {name: ok, datatype: bool}\n# - {name: note, datatype: string}\n# meta: !!omap\n\
# - limitations: [\"\\u042F\"]\n# schema: astropy-2.0\nid fwhm stars ok note\na 2.5 12 True \"кадър 1\"\nb \"\" 3 False \"\"\n");
        assert_eq!(ecsv(&json!({"keys":["a"],"columns":[[1]],"limitations":["ascii"]})).unwrap()["fallback"],"limitations");
    }
}
