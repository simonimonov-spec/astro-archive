//! The catalogue metadata of one image file: `metadata` of Backend/Fits/images.py, value for
//! value (Tools/check_metadata.py compares the two on real and made-up files).
use serde_json::{Map,Value,json};
use std::fs;
use std::path::Path;
use std::time::{SystemTime,UNIX_EPOCH};
use crate::{fits,isodate,pictures,pyfmt};
use pyfmt::{finite,str_of,truthy};

pub(crate) const METADATA_VERSION:i64=5;
const FITS:[&str;4]=["fit","fits","fts","fz"];  // .fz: tile-compressed, "name.fit.fz"
const DATA_PREFIX:&str="astroarchive";
const LEGACY_DATA_PREFIX:&str="photosorter";
/// Keys a companion file may set, in the order images.py copies them.
const COMPANION_KEYS:[&str;22]=["object","telescope","night","observed","created","filter","sensor","exposure","totalExposure",
    "frames","sourceStackCount","telescopes","sourceFiles","sourceNights","kind","provenanceOverride","sourceStacks",
    "combination","processing","tag","manual","manualSort"];

fn nanos(time:SystemTime)->i128 {
    match time.duration_since(UNIX_EPOCH) { Ok(d)=>d.as_nanos() as i128, Err(e)=>-(e.duration().as_nanos() as i128) }
}

/// str.isspace() of Python, which also counts the separators U+001C..U+001F.
fn py_space(c:char)->bool { c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c) }

/// datetime.fromtimestamp(seconds, timezone.utc).isoformat() for a file time, through the same
/// float and half-even rounding to microseconds as CPython.
fn utc_iso(time:SystemTime)->String {
    let ns=nanos(time);
    let (sec,nsec)=(ns.div_euclid(1_000_000_000) as i64,ns.rem_euclid(1_000_000_000) as i64);
    let seconds=sec as f64+nsec as f64*1e-9;
    let whole=seconds.trunc();
    let mut micro=((seconds-whole)*1e6).round_ties_even();
    let mut whole=whole as i64;
    if micro>=1e6 { micro-=1e6; whole+=1; } else if micro<0.0 { micro+=1e6; whole-=1; }
    let (days,rest)=(whole.div_euclid(86_400),whole.rem_euclid(86_400));
    let (y,m,d)=isodate::from_ordinal(days+719_163);
    let micro=micro as i64;
    let fraction=if micro!=0 { format!(".{micro:06}") } else { String::new() };
    format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}{fraction}+00:00",rest/3600,rest%3600/60,rest%60)
}

/// base64.urlsafe_b64decode of CPython (not strict): other characters are skipped, padding ends it.
/// `int(v)` of Python for a whole float, exact at any size (arbitrary_precision keeps the digits).
fn whole(v:f64)->Value { serde_json::from_str(&format!("{:.0}",v.trunc()+0.0)).unwrap_or(Value::Null) }

/// A companion file with Python's NaN, Infinity and -Infinity literals (json.load accepts them)
/// is read with null in their place: a value that is not a number is not kept, the rest is.
fn without_nonfinite(bytes:&[u8])->std::borrow::Cow<'_,[u8]> {
    if !bytes.windows(3).any(|w|w==b"NaN") && !bytes.windows(8).any(|w|w==b"Infinity") { return bytes.into(); }
    let (mut out,mut i,mut text,mut escaped)=(Vec::with_capacity(bytes.len()),0,false,false);
    while i<bytes.len() {
        let b=bytes[i];
        if text {
            if escaped { escaped=false; } else if b==b'\\' { escaped=true; } else if b==b'"' { text=false; }
        } else if b==b'"' { text=true; } else {
            let word=[&b"-Infinity"[..],b"Infinity",b"NaN"].into_iter().find(|w|bytes[i..].starts_with(w));
            if let Some(word)=word { out.extend_from_slice(b"null"); i+=word.len(); continue; }
        }
        out.push(b);i+=1;
    }
    out.into()
}

fn urlsafe_b64decode(text:&str)->Option<Vec<u8>> {
    if !text.is_ascii() { return None; }
    let (mut out,mut quad,mut left,mut pads)=(Vec::new(),0u8,0u32,0);
    for b in text.bytes() {
        if b==b'=' {
            if quad>=2 { pads+=1; if quad as i32+pads>=4 { return Some(out); } }
            continue;
        }
        let v=match b { b'A'..=b'Z'=>b-b'A', b'a'..=b'z'=>b-b'a'+26, b'0'..=b'9'=>b-b'0'+52, b'-'|b'+'=>62, b'_'|b'/'=>63, _=>continue } as u32;
        pads=0;
        match quad {
            0=>{ quad=1; left=v; },
            1=>{ quad=2; out.push(((left<<2)|(v>>4)) as u8); left=v&0x0f; },
            2=>{ quad=3; out.push(((left<<4)|(v>>2)) as u8); left=v&0x03; },
            _=>{ quad=0; out.push(((left<<6)|v) as u8); left=0; },
        }
    }
    (quad==0).then_some(out)
}

/// datetime.strptime(text, '%Y:%m:%d %H:%M:%S').isoformat(), or None where Python raises.
/// The pattern is the regular expression _strptime builds, matched the same way (first match,
/// then the whole text must be used).
fn exif_iso(text:&str)->Option<String> {
    let chars:Vec<char>=text.chars().collect();
    type Class=(char,char);
    const D:Class=('0','9');
    let groups:[&[&[Class]];6]=[
        &[&[D,D,D,D]],
        &[&[('1','1'),('0','2')],&[('0','0'),('1','9')],&[('1','9')]],
        &[&[('3','3'),('0','1')],&[('1','2'),D],&[('0','0'),('1','9')],&[('1','9')],&[(' ',' '),('1','9')]],
        &[&[('2','2'),('0','3')],&[('0','1'),D],&[D]],
        &[&[('0','5'),D],&[D]],
        &[&[('6','6'),('0','1')],&[('0','5'),D],&[D]],
    ];
    // Between the groups: ':' ':' whitespace ':' ':'
    fn go(chars:&[char],pos:usize,group:usize,groups:&[&[&[(char,char)]];6],found:&mut [String;6])->Option<usize> {
        if group==6 { return Some(pos); }
        let mut starts=vec![];
        if group==0 { starts.push(pos); }
        else if group==3 {
            // \s+ greedily, then fewer
            let mut end=pos;
            while end<chars.len() && py_space(chars[end]) { end+=1; }
            if end==pos { return None; }
            starts.extend((pos+1..=end).rev());
        } else {
            if chars.get(pos)!=Some(&':') { return None; }
            starts.push(pos+1);
        }
        for start in starts {
            for alternative in groups[group] {
                let end=start+alternative.len();
                if end>chars.len() { continue; }
                if alternative.iter().zip(&chars[start..end]).all(|((lo,hi),c)|lo<=c && c<=hi) {
                    found[group]=chars[start..end].iter().collect();
                    if let Some(done)=go(chars,end,group+1,groups,found) { return Some(done); }
                }
            }
        }
        None
    }
    let mut found:[String;6]=Default::default();
    let end=go(&chars,0,0,&groups,&mut found)?;
    if end!=chars.len() { return None; }
    let n:Vec<i64>=found.iter().map(|t|t.trim().parse().unwrap_or(-1)).collect();
    let (y,m,d,hh,mm,ss)=(n[0],n[1],n[2],n[3],n[4],n[5]);
    if y<1 || d>isodate::days_in_month(y,m) || ss>59 { return None; }
    Some(format!("{y:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}"))
}

/// tags.normalize: the tag a companion file gives, or None when it is missing or invalid.
fn normalize_tag(value:&Value,stack:bool)->Option<Value> {
    let tag=value.as_object()?;
    let kind=tag.get("kind").and_then(Value::as_str).filter(|k|matches!(*k,"astro"|"photometry"))?;
    let kind_type=if kind=="photometry" && !stack { tag.get("type").cloned().unwrap_or(Value::Null) } else { Value::Null };
    if !kind_type.is_null() && !matches!(kind_type.as_str(),Some("variable"|"exoplanet"|"other")) { return None; }
    let label=if kind_type.as_str()==Some("other") { tag.get("label").cloned().unwrap_or(Value::Null) } else { Value::Null };
    let label=if label.is_null() { Value::Null } else {
        let text:String=str_of(&label).trim_matches(py_space).chars().take(40).collect();
        if text.is_empty() { Value::Null } else { Value::String(text) }
    };
    Some(json!({"kind":kind,"type":kind_type,"label":label}))
}

/// The companion file of a picture (branding.companion): the current name, or the old one
/// when only that exists.
fn companion(path:&Path)->std::path::PathBuf {
    let name=path.file_name().map(|n|n.to_string_lossy().into_owned()).unwrap_or_default();
    let current=path.with_file_name(format!("{name}.{DATA_PREFIX}.json"));
    let previous=path.with_file_name(format!("{name}.{LEGACY_DATA_PREFIX}.json"));
    if !current.exists() && previous.exists() { previous } else { current }
}

/// missing_fields of images.py.
pub(crate) fn missing_fields(meta:&Map<String,Value>)->Value {
    let mut missing=Vec::new();
    for key in ["object","telescope","night"] {
        let value=meta.get(key);
        if !truthy(value) || value.and_then(Value::as_str).is_some_and(|v|v.starts_with("Неизвест")) { missing.push(key); }
    }
    if finite(meta.get("totalExposure")).is_none() { missing.push("totalExposure"); }
    if meta.get("framesKnown")==Some(&Value::Bool(false)) { missing.push("frames"); }
    if !truthy(meta.get("width")) || !truthy(meta.get("height")) { missing.push("dimensions"); }
    json!(missing)
}

fn first(h:&Map<String,Value>,keys:&[&str],keep:impl Fn(f64)->bool)->Option<f64> {
    keys.iter().find_map(|k|finite(h.get(*k)).filter(|v|keep(*v)))
}

/// `metadata(path)` of images.py.
pub(crate) fn metadata(path_text:&str)->Result<Map<String,Value>,String> {
    let path=Path::new(path_text);
    let stat=fs::metadata(path).map_err(|e|e.to_string())?;
    let suffix=path.extension().map(|e|e.to_string_lossy().to_lowercase()).unwrap_or_default();
    let is_fits=FITS.contains(&suffix.as_str());
    let mut h=Map::new();
    let (width,height);
    if is_fits {
        let found=fits::locate(path_text,false)?;
        let mut cards=found.primary.unwrap_or_default();
        cards.extend(found.image);
        // dict(primary) updated with the image header: a later value wins, the first place stays.
        for (key,value) in cards {
            if let Some(value)=value { h.insert(key,value); }
        }
        width=h.get("NAXIS1").and_then(Value::as_i64).unwrap_or(0);
        height=h.get("NAXIS2").and_then(Value::as_i64).unwrap_or(0);
        if let Some(Value::String(packed))=h.get("PSUTF8").cloned() {
            if packed.chars().count()<32000 {
                if let Some(Ok(Value::Object(values)))=urlsafe_b64decode(&packed).map(|b|serde_json::from_slice::<Value>(b.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&b))) {
                    for (key,value) in values {
                        if matches!(key.as_str(),"OBJECT"|"TELESCOP"|"FILTER"|"DETECTOR"|"PSTSCOPS") && value.is_string() { h.insert(key,value); }
                    }
                }
            }
        }
    } else {
        let (w,ht,stamp)=pictures::read(path_text)?;
        width=w; height=ht;
        if let Some(stamp)=stamp.filter(|s|s.chars().count()>=19) {
            let head:String=stamp.chars().take(19).collect();
            if let Some(date)=exif_iso(&head) { h.insert("DATE".into(),Value::String(date)); }
        }
    }
    let get=|key:&str|h.get(key);
    let exposure=first(&h,&["EXPTIME","EXPOSURE"],|v|v>=0.0);
    let frame_count=first(&h,&["NCOMBINE","STACKCNT","STACKNUM","NFRAMES","NIMAGES"],|v|v>=1.0 && v.fract()==0.0);
    let frames=frame_count.unwrap_or(1.0);
    const TOTALS:[&str;4]=["TOTEXP","TOTALEXP","EXPTOT","TEXPTIME"];
    let mut total=first(&h,&TOTALS,|v|v>=0.0);
    let assumed=total.is_none() && frames>1.0;
    if total.is_none() { if let Some(e)=exposure { total=Some(e*frames); } }
    let observed=get("DATE-OBS").or_else(||get("DATE-BEG")).map(str_of).unwrap_or_default();
    let mut night:String=observed.chars().take(10).collect();
    if !observed.is_empty() { if let Some(n)=isodate::night(&observed) { night=n; } }
    let stem=path.file_stem().map(|s|s.to_string_lossy().to_lowercase()).unwrap_or_default();
    let mut kind=if frames>1.0 || stem.contains("stack") {"stack"} else if is_fits {"frame"} else {"photo"};
    let calibration=get("IMAGETYP").or_else(||get("FRAME")).map(str_of).unwrap_or_default().to_lowercase();
    for (word,name) in [("offset","bias"),("bias","bias"),("flat","flat"),("dark","dark")] { if calibration.contains(word) { kind=name; } }  // the last one wins: a dark for the flats is a dark
    let frames_known=kind!="stack" || frame_count.is_some();
    if !frames_known && !TOTALS.iter().any(|k|finite(get(k)).is_some_and(|v|v>=0.0)) { total=None; }
    let telescope=get("TELESCOP").or_else(||get("INSTRUME")).map(str_of).unwrap_or_else(||"Неизвестен телескоп".into());
    let born=stat.created().or_else(|_|stat.modified()).map_err(|e|e.to_string())?;
    let mtime=nanos(stat.modified().map_err(|e|e.to_string())?) as i64;
    let number=|v:Option<f64>|v.map_or(Value::Null,|x|json!(x));
    let mut result=Map::new();
    result.insert("object".into(),json!(get("OBJECT").map(str_of).unwrap_or_else(||"Неизвестен обект".into())));
    result.insert("telescope".into(),json!(telescope));
    result.insert("night".into(),json!(get("PSNIGHT").map(str_of).unwrap_or(night)));
    result.insert("observed".into(),json!(observed));
    result.insert("filter".into(),json!(get("FILTER").map(str_of).unwrap_or_default()));
    result.insert("exposure".into(),number(exposure));
    result.insert("totalExposure".into(),number(total));
    result.insert("frames".into(),whole(frames));
    result.insert("kind".into(),json!(kind));
    result.insert("width".into(),json!(width));
    result.insert("height".into(),json!(height));
    result.insert("headers".into(),Value::Object(h.clone()));
    result.insert("exposureAssumed".into(),json!(assumed));
    result.insert("size".into(),json!(stat.len()));
    result.insert("mtime".into(),json!(mtime));
    result.insert("metadataVersion".into(),json!(METADATA_VERSION));
    result.insert("framesKnown".into(),json!(frames_known));
    result.insert("frameCountRecorded".into(),json!(frame_count.is_some()));
    result.insert("sensor".into(),json!(get("DETECTOR").or_else(||get("CAMERA")).or_else(||get("INSTRUME")).map(str_of).unwrap_or_default()));
    result.insert("resolution".into(),json!(format!("{width} × {height}")));
    result.insert("created".into(),json!(get("DATE").map(str_of).unwrap_or_else(||utc_iso(born))));
    result.insert("sourceStackCount".into(),finite(get("PSSTKCNT")).filter(|v|*v>=0.0).map_or(Value::Null,whole));
    result.insert("telescopes".into(),json!(get("PSTSCOPS").map(str_of).unwrap_or_else(||telescope.clone()).split(';').collect::<Vec<_>>()));
    // The portable companion file, also for formats without a FITS header.
    let side=companion(path);
    let (side_mtime,extra)=match fs::metadata(&side) {
        Err(e) if e.kind()==std::io::ErrorKind::NotFound=>(0,Value::Object(Map::new())),
        Err(e)=>return Err(e.to_string()),
        Ok(info)=>{
            let bytes=fs::read(&side).map_err(|e|e.to_string())?;
            let bytes=bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&bytes);
            let extra:Value=serde_json::from_slice(&without_nonfinite(bytes)).map_err(|e|format!("{}: {e}",side.display()))?;
            (nanos(info.modified().map_err(|e|e.to_string())?) as i64,extra)
        },
    };
    result.insert("companionMtime".into(),json!(side_mtime));
    if let Value::Object(extra)=&extra {
        for key in COMPANION_KEYS {
            if let Some(value)=extra.get(key) { result.insert(key.into(),value.clone()); }
        }
        if result.contains_key("tag") {
            let stack=result.get("kind").and_then(Value::as_str)==Some("stack");
            match normalize_tag(&result["tag"],stack) {
                Some(tag)=>{ result.insert("tag".into(),tag); },
                None=>{ result.shift_remove("tag"); },
            }
        }
        if extra.contains_key("frames") {
            result.insert("framesKnown".into(),json!(true));
            result.insert("frameCountRecorded".into(),json!(true));
        }
    }
    let missing=missing_fields(&result);
    result.insert("missingFields".into(),missing);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn whole_numbers_as_python_int() {
        assert_eq!(whole(1e20).to_string(),"100000000000000000000");
        assert_eq!(whole(3.7).to_string(),"3");
        assert_eq!(whole(-0.0).to_string(),"0");
    }

    #[test]
    fn nonfinite_literals_become_null() {
        let read=|text:&str|serde_json::from_slice::<Value>(&without_nonfinite(text.as_bytes())).unwrap();
        assert_eq!(read(r#"{"exposure":NaN,"a":[Infinity,-Infinity,1]}"#),json!({"exposure":null,"a":[null,null,1]}));
        assert_eq!(read(r#"{"object":"NaN \"Infinity\" \\","x":NaN}"#),json!({"object":"NaN \"Infinity\" \\","x":null}));
        assert_eq!(read(r#"{"object":"M31"}"#),json!({"object":"M31"}));
    }

    #[test]
    fn exif_dates_as_strptime() {
        assert_eq!(exif_iso("2026:10:01 22:15:03").as_deref(),Some("2026-10-01T22:15:03"));
        assert_eq!(exif_iso("2026:1:5  2:15:03 ").as_deref(),None);  // a space left over
        assert_eq!(exif_iso("2026:02:30 22:15:03"),None);
        assert_eq!(exif_iso("2026:10:01\t22:15:60"),None);
        assert_eq!(exif_iso("2026:10: 1 22:15:03").as_deref(),Some("2026-10-01T22:15:03"));
    }

    #[test]
    fn base64_as_cpython() {
        assert_eq!(urlsafe_b64decode("eyJhIjoxfQ==").unwrap(),b"{\"a\":1}");
        assert_eq!(urlsafe_b64decode("eyJhIjoxfQ").as_deref(),None);  // Incorrect padding
        assert_eq!(urlsafe_b64decode("eyJh Ijox fQ==").unwrap(),b"{\"a\":1}");
    }

    #[test]
    fn times_as_python() {
        let t=UNIX_EPOCH+std::time::Duration::new(1_790_000_000,123_456_700);
        assert_eq!(utc_iso(t),"2026-09-21T14:13:20.123457+00:00");  // as Python 3.13
        assert_eq!(utc_iso(UNIX_EPOCH+std::time::Duration::from_secs(86_400)),"1970-01-02T00:00:00+00:00");
    }
}
