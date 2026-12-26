//! The path of a file in an archive: destination() of Backend/Archive/structure.py, with its
//! render(), fields(), the derived fields, manual values, display() of formulas.py and
//! component() of Backend/Fits/images.py, rule for rule (Phase 3, docs/PLAN-Rust-storage.md).
//!
//! What this file does not do the same as Python for certain — arithmetic in a formula
//! ({=...}), date formats ({DATE-OBS:yyyy}), formulas without braces (ast expressions), file
//! names with a folder in them, numbers past what a float holds — is answered "unsupported",
//! and Python computes that file (Backend/Archive/structure.py destinations()). The parity
//! test Tools/check_structure.py compares both on every template and thousands of made-up files.
use serde_json::{Map,Value,json};
use crate::pyfmt::{repr,str_of};

/// Python computes this one.
#[derive(Debug)]
pub(crate) struct Unsupported;
type R<T>=Result<T,Unsupported>;

const FIELDS:&[&str]=&["telescope","realTelescope","object","night","observed","created","filter","sensor","resolution","frames",
    "files","stacks","sourceStackCount","totalExposure","exposure","size","telescopes","kind","filename","basename","extension",
    "camera","imagetype","gain","binning","year","tag","otype","constellation","plan"];
const DERIVED:[&str;10]=["camera","imagetype","gain","binning","year","tag","constellation","otype","plan","kind"];
const GROUPS:&[(&str,&[&str])]=&[
    ("FITS",&[".fit",".fits",".fts",".fz"]),("XISF",&[".xisf"]),
    ("RAW от фотоапарат",&[".cr2",".cr3",".nef",".arw",".dng",".raf",".orf",".rw2"]),
    ("SER видео",&[".ser"]),("Видео",&[".avi",".mov",".mp4",".mkv"]),("TIFF",&[".tif",".tiff"]),
    ("Photoshop (PSD)",&[".psd"]),("JPG, PNG и други снимки",&[".jpg",".jpeg",".png",".webp",".gif"]),
    ("Спектри",&[".spc",".dat",".spec"]),("Фотометрия",&[".csv",".tsv",".aavso"]),
    ("Проекти и скриптове",&[".seq",".ssf",".xpsm",".json"]),("Логове",&[".log",".txt"]),
    ("Решения на полето",&[".wcs",".apm",".ini"]),
    ("Документи",&[".pdf",".docx",".odt",".md",".html",".svg",".xml"])];
const UNKNOWN:&str="Неизвестно";

fn is_field(key:&str)->bool { FIELDS.contains(&key) }

/// Path(name).suffix and .stem (Python 3.13: a dot that is neither first nor last).
fn suffix(name:&str)->&str {
    match name.rfind('.') { Some(i) if i>0 && i<name.len()-1=>&name[i..], _=>"" }
}
fn stem(name:&str)->&str { &name[..name.len()-suffix(name).len()] }

/// formats.group_of: the label of the format group, by the extension.
fn group_label(name:&str)->Option<&'static str> {
    if name.to_lowercase()=="desktop.ini" { return None; }
    let suffix=suffix(name).to_lowercase();
    GROUPS.iter().find(|(_,suffixes)|suffixes.contains(&suffix.as_str())).map(|g|g.0)
}

/// component() of images.py: a safe folder or file name.
pub(crate) fn component(text:&str)->String {
    let replaced:String=text.chars().map(|c|if "<>:\"/\\|?*".contains(c) || (c as u32)<0x20 {'_'} else {c}).collect();
    let value:String=replaced.trim_matches([' ','.']).chars().take(110).collect();
    let value=if value.is_empty() { UNKNOWN.to_string() } else { value };
    let upper=value.to_uppercase();
    let reserved=matches!(upper.as_str(),"CON"|"PRN"|"AUX"|"NUL")
        || ((upper.starts_with("COM") || upper.starts_with("LPT")) && upper.len()==4 && upper.as_bytes()[3].is_ascii_digit());
    if reserved { format!("_{value}") } else { value }
}

/// A string that Python's float() might read with digits Rust does not (Arabic, Devanagari...).
fn foreign_digits(text:&str)->bool { text.chars().any(|c|!c.is_ascii() && c.is_numeric()) }

/// float(value) of Python, or None where Python raises; Unsupported where unsure.
fn float_of(value:Option<&Value>)->R<Option<f64>> {
    Ok(match value {
        Some(Value::Number(n))=>{
            let text=n.to_string();
            if !text.contains(['.','e','E']) && text.trim_start_matches('-').len()>300 { return Err(Unsupported); }
            text.parse::<f64>().ok()
        },
        Some(Value::Bool(b))=>Some(f64::from(u8::from(*b))),
        Some(Value::String(text))=>{
            if foreign_digits(text) { return Err(Unsupported); }
            // crate::pyfmt::finite drops inf and nan; float() itself gives them.
            let t=text.trim().to_ascii_lowercase().replace('_',"");
            match t.trim_start_matches(['+','-']) {
                "inf"|"infinity"|"nan"=>Some(f64::NAN),
                _=>crate::pyfmt::finite(value),
            }
        },
        _=>None,
    })
}

/// _number(): an integer without its ".0", else the general format with 6 digits.
fn number(value:Option<&Value>)->R<Option<String>> {
    let Some(x)=float_of(value)? else { return Ok(None) };
    if !x.is_finite() { return Ok(None); }
    if x==x.trunc() { return Ok(Some(format!("{:.0}",x.trunc()+0.0))); }
    Ok(Some(general(x)))
}

/// f'{x:g}' for a finite float.
fn general(x:f64)->String {
    let sci=format!("{x:.5e}");
    let (mantissa,exponent)=sci.split_once('e').unwrap();
    let exponent:i32=exponent.parse().unwrap();
    if !(-4..6).contains(&exponent) {
        let mantissa=strip_zeros(mantissa);
        return format!("{mantissa}e{}{:02}",if exponent<0 {'-'} else {'+'},exponent.abs());
    }
    let decimals=(5-exponent).max(0) as usize;
    strip_zeros(&format!("{x:.decimals$}")).to_string()
}
fn strip_zeros(text:&str)->&str {
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.') } else { text }
}

/// Python's "\d" (Unicode Nd) for the night: only ASCII digits are answered here.
fn year_month(night:&str)->R<Option<String>> {
    let chars:Vec<char>=night.chars().take(7).collect();
    if chars.len()<7 { return Ok(None).and_then(|n:Option<String>|if foreign_digits(night) {Err(Unsupported)} else {Ok(n)}); }
    let digit=|c:char|->R<bool>{ if c.is_ascii_digit() {Ok(true)} else if !c.is_ascii() && c.is_numeric() {Err(Unsupported)} else {Ok(false)} };
    for i in [0,1,2,3,5,6] { if !digit(chars[i])? { return Ok(None); } }
    if chars[4]!='-' { return Ok(None); }
    Ok(Some(format!("{}{}{}{}-{}{}",chars[0],chars[1],chars[2],chars[3],chars[5],chars[6])))
}

/// Python's str(x).lower() is Unicode; so is Rust's to_lowercase (the special cases agree).
fn imagetype(values:&Map<String,Value>,meta:&Map<String,Value>)->String {
    for raw in [values.get("IMAGETYP"),values.get("FRAME"),meta.get("kind")] {
        let text=if crate::pyfmt::truthy(raw) { str_of(raw.unwrap()).to_lowercase() } else { String::new() };
        for word in ["light","dark","flat","bias"] {
            if text.contains(word) { let mut w=word.to_string(); w[..1].make_ascii_uppercase(); return w; }
        }
    }
    String::new()
}

/// Python's re.split on [\s:hdms°'"]+ with \s of Unicode.
fn split_angle(text:&str)->Vec<String> {
    text.split(|c:char|c.is_whitespace() || ":hdms°'\"".contains(c)).filter(|p|!p.is_empty()).map(String::from).collect()
}

/// _angle(): degrees from a number or an "h m s" / "d m s" text (with `hours` a text of several parts is in hours).
fn angle(value:Option<&Value>,hours:bool)->R<Option<f64>> {
    let number=match value {
        Some(Value::Number(n))=>match n.to_string().parse::<f64>() { Ok(x)=>x, Err(_)=>return Ok(None) },
        Some(Value::String(text)) if !text.trim().is_empty()=>{
            if foreign_digits(text) { return Err(Unsupported); }
            let parts=split_angle(&text.trim().replace(',',"."));
            let mut numbers=Vec::new();
            for part in parts.iter().take(3) {
                match float_of(Some(&Value::String(part.clone())))? { Some(x)=>numbers.push(x), None=>return Ok(None) }
            }
            if numbers.is_empty() || parts.len()>3 || numbers[1..].iter().any(|n| !(0.0..60.0).contains(n)) {
                return Ok(None);
            }
            let sign=if parts[0].starts_with('-') {-1.0} else {1.0};
            let mut total=0.0;
            for (i,n) in numbers.iter().enumerate() { total+=n.abs()/60f64.powi(i as i32); }
            let degrees=sign*total;
            if hours && (parts.len()>1 || text.contains('h')) && !text.contains(['d','°']) {
                if !(0.0..=24.0).contains(&degrees) { return Ok(None); }
                degrees*15.0
            } else { degrees }
        },
        _=>return Ok(None),
    };
    Ok(number.is_finite().then_some(number))
}

/// round(x, 2) of Python: the nearest of the two-decimal numbers, from the exact value.
fn round2(x:f64)->f64 { format!("{x:.2}").parse().unwrap_or(x) }

/// constellation(): the full name from RA/DEC (degrees) or OBJCTRA/OBJCTDEC, "" when unknown.
fn constellation(values:&Map<String,Value>)->R<String> {
    let (mut ra,mut dec)=(angle(values.get("RA"),true)?,angle(values.get("DEC"),false)?);
    if ra.is_none() || dec.is_none() { ra=angle(values.get("OBJCTRA"),true)?; dec=angle(values.get("OBJCTDEC"),false)?; }
    let (Some(ra),Some(dec))=(ra,dec) else { return Ok(String::new()) };
    if !(-90.0..=90.0).contains(&dec) { return Ok(String::new()); }
    let ra=round2(ra.rem_euclid(360.0));
    // Python's % gives 360 % 360 = 0 and a result with the divisor's sign, as rem_euclid here.
    Ok(crate::constellation::name(ra,round2(dec)).to_string())
}

fn text(value:String)->Value { Value::String(value) }

/// _derived(): the values of the new fields, from the headers and the record.
fn derived(values:&Map<String,Value>,meta:&Map<String,Value>,name:&str,with_constellation:bool)->R<Map<String,Value>> {
    let gain=number(values.get("GAIN"))?;let temp=number(values.get("CCD-TEMP"))?;
    let bx=number(values.get("XBINNING"))?;let by=number(values.get("YBINNING"))?;
    let night=match meta.get("night") { v if crate::pyfmt::truthy(v)=>str_of(v.unwrap()), _=>String::new() };
    let year=year_month(&night)?;
    let camera=[values.get("INSTRUME"),meta.get("sensor")].into_iter().find(|v|crate::pyfmt::truthy(*v)).flatten().map(str_of).unwrap_or_default();
    let tag=match meta.get("tag") {
        Some(Value::Object(tag))=>match tag.get("kind") { v if crate::pyfmt::truthy(v)=>str_of(v.unwrap()), _=>String::new() },
        _=>String::new(),
    };
    let plain=|key:&str|match meta.get(key) { v if crate::pyfmt::truthy(v)=>str_of(v.unwrap()), _=>String::new() };
    let gain_text=[gain.as_ref().filter(|g|!g.is_empty()).map(|g|format!("G{g}")),temp.as_ref().filter(|t|!t.is_empty()).map(|t|format!("{t}C"))]
        .into_iter().flatten().collect::<Vec<_>>().join(" ");
    let mut out=Map::new();
    out.insert("camera".into(),text(camera));
    out.insert("imagetype".into(),text(imagetype(values,meta)));
    out.insert("gain".into(),text(gain_text));
    out.insert("binning".into(),text(match (bx,by) { (Some(x),Some(y)) if !x.is_empty() && !y.is_empty()=>format!("{x}x{y}"), _=>String::new() }));
    out.insert("year".into(),text(year.unwrap_or_default()));
    out.insert("tag".into(),text(tag));
    out.insert("constellation".into(),text(if with_constellation { constellation(values)? } else { String::new() }));
    out.insert("otype".into(),text(plain("otype")));
    out.insert("plan".into(),text(plain("plan")));
    if let Some(label)=group_label(name) { out.insert("kind".into(),text(label.into())); }
    Ok(out)
}

/// manual(): the valid manual placement values of a record.
fn manual(meta:&Map<String,Value>)->Map<String,Value> {
    let mut out=Map::new();
    if let Some(Value::Object(chosen))=meta.get("manual") {
        for (key,value) in chosen {
            if let Value::String(text)=value { if is_field(key) && !text.trim().is_empty() { out.insert(key.clone(),value.clone()); } }
        }
    }
    out
}

/// fields(): the values a formula of a layout sees.
fn fields(meta:&Map<String,Value>,name:&str,styled:bool,formula:&str)->R<Map<String,Value>> {
    let mut values=match meta.get("headers") { Some(Value::Object(h))=>h.clone(), None=>Map::new(), Some(_)=>return Err(Unsupported) };
    // {}.get(telescope, ...) of Python raises for a list or a dict.
    if matches!(meta.get("telescope"),Some(Value::Array(_)|Value::Object(_))) { return Err(Unsupported); }
    for (key,value) in meta { if key!="headers" { values.insert(key.clone(),value.clone()); } }
    values.insert("filename".into(),text(name.into()));
    values.insert("basename".into(),text(stem(name).into()));
    values.insert("extension".into(),text(suffix(name).into()));
    values.insert("realTelescope".into(),meta.get("telescope").cloned().unwrap_or(text(String::new())));
    values.insert("size".into(),meta.get("size").cloned().unwrap_or(json!(0)));
    if styled { for (k,v) in derived(&values,meta,name,formula.contains("constellation"))? { values.insert(k,v); } }
    values.insert("telescope".into(),meta.get("telescope").cloned().unwrap_or(text("Неизвестен телескоп".into())));
    for (k,v) in manual(meta) { values.insert(k,v); }
    if styled { for value in values.values_mut() { if value.as_str()==Some("") { *value=Value::Null; } } }
    Ok(values)
}

/// The text of a value in display(): None is "—", numbers by format "0.00" / "0.##".
fn shown(key:&str,format:&str,value:Option<&Value>)->R<String> {
    let value=match value { None|Some(Value::Null)=>return Ok("—".into()), Some(v)=>v };
    let numeric=match value {
        Value::Bool(b)=>Some((f64::from(u8::from(*b)),None)),
        Value::Number(n)=>{
            let text=n.to_string();
            let int=!text.contains(['.','e','E']);
            if int && text.trim_start_matches('-').len()>300 { return Err(Unsupported); }
            Some((text.parse::<f64>().map_err(|_|Unsupported)?,Some(int)))
        },
        _=>None,
    };
    if let Some((x,_))=numeric {
        if !x.is_finite() { return Ok("—".into()); }
        if let Some(decimals)=number_format(format) {
            let text=format!("{x:.decimals$}");
            return Ok(if format.contains('#') && text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_string() } else { text });
        }
        return Ok(match value { Value::Bool(b)=>if *b {"True"} else {"False"}.into(), _=>repr(value) });
    }
    if !format.is_empty() && key.starts_with("DATE") { return Err(Unsupported); }
    match value { Value::Array(_)|Value::Object(_)=>Err(Unsupported), _=>Ok(str_of(value)) }
}

/// "0", "0.00", "0.##" (re.fullmatch r'0(?:\.[0#]{1,8})?') → its number of decimals.
fn number_format(format:&str)->Option<usize> {
    let rest=format.strip_prefix('0')?;
    if rest.is_empty() { return Some(0); }
    let decimals=rest.strip_prefix('.')?;
    (1..=8).contains(&decimals.len()).then_some(())?;
    decimals.chars().all(|c|c=='0'||c=='#').then_some(decimals.len())
}

/// The values display() of formulas.py sees for a formula rendered by render(): fields() of the
/// record, the record itself over them with the derived and manual values (render's meta), and
/// display's own name fields. Built once per file and kind of formula, then used by every level.
fn shown_fields(meta:&Map<String,Value>,name:&str,styled:bool,with_constellation:bool)->R<Map<String,Value>> {
    let formula=if with_constellation {"constellation"} else {""};
    let mut shown=fields(meta,name,styled,formula)?;
    let mut over=Map::new();  // render's dict(meta, headers=values, **derived), and manual
    if styled { for key in DERIVED { if let Some(v)=shown.get(key) { over.insert(key.into(),v.clone()); } } }
    for (k,v) in manual(meta) { over.insert(k,v); }
    let from=|key:&str|over.get(key).or_else(||meta.get(key)).cloned();
    let (telescope,frames,total)=(from("telescope"),from("frames"),from("totalExposure"));
    for (k,v) in meta { if k!="headers" && !over.contains_key(k) { shown.insert(k.clone(),v.clone()); } }
    for (k,v) in over { shown.insert(k,v); }
    shown.insert("filename".into(),text(name.into()));
    shown.insert("basename".into(),text(stem(name).into()));
    shown.insert("extension".into(),text(suffix(name).into()));
    shown.insert("telescope".into(),telescope.unwrap_or(text(String::new())));
    shown.insert("frames".into(),frames.unwrap_or(Value::Null));
    shown.insert("totalExposure".into(),total.unwrap_or(Value::Null));
    Ok(shown)
}

/// The {key:format} parts of display(): re.sub(r'\{([^{}]{1,200})\}') over the first 512 characters.
fn substitute(formula:&str,fields:&Map<String,Value>)->R<String> {
    let formula:Vec<char>=formula.chars().take(512).collect();
    // From each "{" the shortest run up to "}" with no brace inside, of 1 to 200 characters.
    let mut out=String::new();
    let mut i=0;
    while i<formula.len() {
        if formula[i]=='{' {
            let end=(i+1..formula.len()).find(|&j|formula[j]=='{'||formula[j]=='}');
            if let Some(j)=end.filter(|&j|formula[j]=='}' && (1..=200).contains(&(j-i-1))) {
                let inside:String=formula[i+1..j].iter().collect();
                let (key,format)=inside.split_once(':').unwrap_or((&inside,""));
                if key.starts_with('=') { return Err(Unsupported); }
                out.push_str(&shown(key,format,fields.get(key))?);
                i=j+1;continue;
            }
        }
        out.push(formula[i]);i+=1;
    }
    Ok(out)
}

/// render() for a formula with braces (the others are ast expressions: Python), from the values
/// shown_fields() built for it.
fn render(formula:&str,fields:&Map<String,Value>,styled:bool)->R<String> {
    if !formula.contains('{') { return Err(Unsupported); }
    let text=substitute(formula,fields)?;
    Ok(if styled { text.replace('—',UNKNOWN) } else { text })
}

/// destination(): the path of a file in the archive, "/"-separated.
pub(crate) fn destination(layout:&Map<String,Value>,meta:&Map<String,Value>,name:&str)->R<String> {
    if name.is_empty() || name=="." || name.contains(['/','\\',':']) { return Err(Unsupported); }
    // The values of a formula depend only on the style and on whether it names the constellation.
    let mut built:Vec<((bool,bool),Map<String,Value>)>=Vec::new();
    let mut rendered=|formula:&str,styled:bool|->R<String>{
        let key=(styled,styled && formula.contains("constellation"));
        let index=match built.iter().position(|(k,_)|*k==key) {
            Some(i)=>i,
            None=>{ built.push((key,shown_fields(meta,name,key.0,key.1)?)); built.len()-1 },
        };
        if !formula.contains('{') { return Err(Unsupported); }
        render(formula,&built[index].1,styled)
    };
    let file_formula=match layout.get("fileFormula") { None=>"{filename}", Some(Value::String(f))=>f.as_str(), Some(_)=>return Err(Unsupported) };
    if !file_formula.contains('{') { return Err(Unsupported); }
    let mut file=component(&rendered(file_formula,false)?);
    if suffix(&file).to_lowercase()!=suffix(name).to_lowercase() { file.push_str(suffix(name)); }
    let style=match layout.get("style") { None=>"tree", Some(Value::String(s))=>s.as_str(), Some(_)=>return Err(Unsupported) };
    match style {
        "flat"=>return Ok(file),
        "type"=>return Ok(format!("{}/{file}",component(group_label(name).unwrap_or(UNKNOWN)))),
        _=>{},
    }
    let styled=layout.contains_key("style");
    let Some(Value::Array(levels))=layout.get("levels") else { return Err(Unsupported) };
    let mut parts=Vec::new();
    for level in levels {
        let Some(Value::String(formula))=level.get("formula") else { return Err(Unsupported) };
        parts.push(component(&rendered(formula,styled)?));
    }
    parts.push(file);
    Ok(parts.join("/"))
}

/// {"op":"destinations","layout":{...},"items":[{"meta","name"}]} →
/// {"paths":[path | null]}: null where Python computes the path itself.
pub(crate) fn destinations(req:&Value)->Result<Value,String> {
    let layout=req["layout"].as_object().ok_or("Missing layout")?;
    let items=req["items"].as_array().ok_or("Missing items")?;
    let paths:Vec<Value>=items.iter().map(|item|{
        match (item["meta"].as_object(),item["name"].as_str()) {
            (Some(meta),Some(name))=>destination(layout,meta,name).map(Value::String).unwrap_or(Value::Null),
            _=>Value::Null,
        }
    }).collect();
    Ok(json!({"paths":paths}))
}

#[test]
fn right_ascension_units_and_ranges() {
    for (text,expected) in [("83.5",Some(83.5)),("5h",Some(75.0)),("5 30 00",Some(82.5)),
                           ("45d 30m",Some(45.5)),("45:41:50.24",None),("5:60:00",None),
                           ("5:00:00:00",None),("24:00:01",None)] {
        assert_eq!(angle(Some(&Value::String(text.into())),true).ok(),Some(expected),"{text}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn general_format_as_python() {
        for (x,text) in [(123456.5,"123456"),(1234567.0,"1.23457e+06"),(0.0001,"0.0001"),(0.00001234,"1.234e-05"),
                         (-12.5,"-12.5"),(1.5,"1.5"),(99999.95,"99999.9"),(999999.5,"1e+06")] {
            assert_eq!(general(x),text,"{x}");
        }
    }

    #[test]
    fn components_as_python() {
        assert_eq!(component(" a:b. "),"a_b");
        assert_eq!(component("..."),"Неизвестно");
        assert_eq!(component("com1"),"_com1");
        assert_eq!(component("Com10"),"Com10");
    }

    #[test]
    fn default_frames_layout() {
        let layout=json!({"style":"tree","fileFormula":"{filename}","levels":[
            {"formula":"{telescope}"},{"formula":"{object}"},{"formula":"Наблюдателна нощ {night}"}]});
        let meta=json!({"telescope":"Seestar S50","object":"M42","night":"2026-10-01","headers":{}});
        assert_eq!(destination(layout.as_object().unwrap(),meta.as_object().unwrap(),"a.fit").unwrap(),
                   "Seestar S50/M42/Наблюдателна нощ 2026-10-01/a.fit");
        let meta=json!({"night":"","headers":{}});
        assert_eq!(destination(layout.as_object().unwrap(),meta.as_object().unwrap(),"a.fit").unwrap(),
                   "Неизвестно/Неизвестно/Наблюдателна нощ/a.fit");  // as Python: display() shows the raw "" of the record
    }
}

