//! FITS headers (archive index, Archive.dll) and where the image pixels are (Imaging.dll).
//! Archive.dll compiles this same file.
use serde_json::{Number,Value,json};
use std::collections::HashSet;
use std::fs::File;
use std::io::{Read,Seek,SeekFrom};
use std::str::FromStr;
use crate::{Reply,deliver};

const BLOCK:u64=2880;
const MAX_HEADER_BLOCKS:usize=1000;
const NO_IMAGE:&str="FITS файлът няма изображение.";

pub(crate) type Cards=Vec<(String,Option<Value>)>;

fn fill(file:&mut File,buf:&mut [u8])->Result<usize,String> {
    let mut n=0;
    while n<buf.len() {
        let k=file.read(&mut buf[n..]).map_err(|e|e.to_string())?;
        if k==0 { break; }
        n+=k;
    }
    Ok(n)
}

/// Raw cards before END and the offset of the data, or None at the end of the file.
fn read_header(file:&mut File,offset:u64)->Result<Option<(Vec<u8>,u64)>,String> {
    file.seek(SeekFrom::Start(offset)).map_err(|e|e.to_string())?;
    let mut cards=Vec::new();
    let mut block=[0u8;BLOCK as usize];
    for blocks in 1..=MAX_HEADER_BLOCKS {
        let n=fill(file,&mut block)?;
        if n==0 && blocks==1 { return Ok(None); }
        if n<block.len() { return Err("FITS заглавието е непълно.".into()); }
        for card in block.chunks(80) {
            if card.starts_with(b"END") && card[3..8].iter().all(|b|*b==b' ') {
                return Ok(Some((cards,offset+blocks as u64*BLOCK)));
            }
            cards.extend_from_slice(card);
        }
    }
    Err("FITS заглавието е твърде голямо.".into())
}

fn string(text:&str)->Option<String> {
    let mut chars=text.trim_start().strip_prefix('\'')?.chars().peekable();
    let mut value=String::new();
    while let Some(c)=chars.next() {
        if c!='\'' { value.push(c); continue; }
        if chars.peek()!=Some(&'\'') { break; }
        chars.next();
        value.push('\'');
    }
    Some(value.trim_end().to_string())
}

fn number(text:&str)->Option<Value> {
    let (sign,digits)=match text.as_bytes().first()? { b'-'=>("-",&text[1..]), b'+'=>("",&text[1..]), _=>("",text) };
    if !digits.is_empty() && digits.bytes().all(|b|b.is_ascii_digit()) {
        let trimmed=digits.trim_start_matches('0');
        return Number::from_str(&format!("{sign}{}",if trimmed.is_empty() {"0"} else {trimmed})).ok().map(Value::Number);
    }
    if !text.bytes().all(|b|b.is_ascii_digit() || b"+-.EeDd".contains(&b)) || !text.bytes().any(|b|b.is_ascii_digit()) { return None; }
    let value:f64=text.replace(['D','d'],"E").parse().ok()?;
    // Python keeps an overflowing literal as the text "inf" in the stored header.
    Some(if value.is_finite() { json!(value) } else { json!(if value>0.0 {"inf"} else {"-inf"}) })
}

fn value(text:&str)->Option<Value> {
    if text.trim_start().starts_with('\'') { return string(text).map(Value::String); }
    match text.split('/').next().unwrap_or("").trim() {
        ""=>None,
        "T"=>Some(Value::Bool(true)),
        "F"=>Some(Value::Bool(false)),
        other=>number(other),
    }
}

/// Keyword cards in order. Like astropy's dict(header), the first card of a repeated
/// keyword wins and CONTINUE joins long strings. Commentary cards (COMMENT, HISTORY, blank)
/// are left out, or with `commentary` kept as one text per keyword, lines joined by a newline.
fn parse(raw:&[u8],commentary:bool)->Cards {
    let list:Vec<&[u8]>=raw.chunks(80).collect();
    let (mut out,mut seen,mut i)=(Cards::new(),HashSet::new(),0);
    while i<list.len() {
        let card=list[i];
        i+=1;
        let word=String::from_utf8_lossy(&card[..8]).trim_end().to_ascii_uppercase();
        if commentary && matches!(word.as_str(),"COMMENT"|"HISTORY"|"") && !card.starts_with(b"HIERARCH ") {
            let line=String::from_utf8_lossy(&card[8..]).trim_end().to_string();
            match out.iter_mut().find(|(k,_)|*k==word) {
                Some((_,Some(Value::String(text))))=>{ text.push('\n'); text.push_str(&line); },
                _=>{ seen.insert(word.clone()); out.push((word,Some(Value::String(line)))); },
            }
            continue;
        }
        let (key,rest)=if card.starts_with(b"HIERARCH ") {
            let body=String::from_utf8_lossy(&card[9..]);
            let Some((key,rest))=body.split_once('=') else { continue };
            (key.trim().to_string(),rest.to_string())
        } else {
            if &card[8..10]!=b"= " { continue; }
            (String::from_utf8_lossy(&card[..8]).trim_end().to_string(),String::from_utf8_lossy(&card[10..]).into_owned())
        };
        let key=key.to_ascii_uppercase();
        if key.is_empty() || matches!(key.as_str(),"COMMENT"|"HISTORY"|"CONTINUE") { continue; }
        let mut parsed=value(&rest);
        if let Some(Value::String(text))=&mut parsed {
            while text.ends_with('&') && i<list.len() && list[i].starts_with(b"CONTINUE") {
                text.pop();
                text.push_str(&string(&String::from_utf8_lossy(&list[i][8..])).unwrap_or_default());
                i+=1;
            }
        }
        if seen.insert(key.clone()) { out.push((key,parsed)); }
    }
    out
}

pub(crate) fn get<'a>(cards:&'a Cards,key:&str)->Option<&'a Value> {
    cards.iter().find(|(k,_)|k==key).and_then(|(_,v)|v.as_ref())
}

pub(crate) fn int(cards:&Cards,key:&str)->Option<i64> { get(cards,key)?.as_i64() }

/// The image header astropy shows for a tile-compressed image stored as a binary table.
fn uncompressed(cards:&Cards)->Cards {
    let renamed=|key:&str|->Option<String> {
        let rest=key.strip_prefix('Z')?;
        match rest {
            "SIMPLE"|"BITPIX"|"NAXIS"|"PCOUNT"|"GCOUNT"|"EXTEND"|"BLOCKED"=>Some(rest.to_string()),
            "TENSION"=>Some("XTENSION".into()),
            "HECKSUM"=>Some("CHECKSUM".into()),
            "DATASUM"=>Some("DATASUM".into()),
            _ if rest.starts_with("NAXIS") && rest[5..].bytes().all(|b|b.is_ascii_digit())=>Some(rest.to_string()),
            _=>None,
        }
    };
    let table=|key:&str|->bool {
        let indexed=|prefix:&str|key.strip_prefix(prefix).is_some_and(|n|!n.is_empty() && n.bytes().all(|b|b.is_ascii_digit()));
        matches!(key,"XTENSION"|"BITPIX"|"NAXIS"|"PCOUNT"|"GCOUNT"|"TFIELDS"|"THEAP"|"CHECKSUM"|"DATASUM"|"ZIMAGE"|"ZCMPTYPE"|"ZQUANTIZ"|"ZDITHER0"|"ZMASKCMP")
            || ["NAXIS","TTYPE","TFORM","TUNIT","TDIM","TSCAL","TZERO","TNULL","TDISP","ZTILE","ZNAME","ZVAL"].iter().any(|p|indexed(p))
    };
    let mut head:Cards=vec![("XTENSION".into(),Some(json!("IMAGE")))];
    let mut rest=Cards::new();
    for (key,value) in cards {
        if let Some(name)=renamed(key) {
            match head.iter_mut().find(|(k,_)|*k==name) {
                Some(slot)=>slot.1=value.clone(),
                None if name=="XTENSION" || name=="BITPIX" || name.starts_with("NAXIS") => head.push((name,value.clone())),
                None=>rest.push((name,value.clone())),
            }
        } else if !table(key) && !(key=="EXTNAME" && value.as_ref().and_then(Value::as_str)==Some("COMPRESSED_IMAGE")) {
            rest.push((key.clone(),value.clone()));
        }
    }
    for (key,default) in [("PCOUNT",0),("GCOUNT",1)] {
        if !rest.iter().any(|(k,_)|k==key) { head.push((key.into(),Some(json!(default)))); }
        else if let Some(at)=rest.iter().position(|(k,_)|k==key) { head.push(rest.remove(at)); }
    }
    head.extend(rest);
    head
}

/// Bytes of data after a header, before padding to whole blocks.
fn data_size(cards:&Cards)->Result<u64,String> {
    let naxis=int(cards,"NAXIS").unwrap_or(0);
    if naxis<=0 { return Ok(0); }
    let groups=get(cards,"GROUPS")==Some(&Value::Bool(true)) && int(cards,"NAXIS1")==Some(0);
    let mut product=1_u64;
    for axis in (if groups {2} else {1})..=naxis {
        let n=u64::try_from(int(cards,&format!("NAXIS{axis}")).unwrap_or(0)).map_err(|_|"Невалидни размери в FITS заглавието.")?;
        product=product.checked_mul(n).ok_or("Невалидни размери в FITS заглавието.")?;
    }
    let bytes=int(cards,"BITPIX").unwrap_or(8).unsigned_abs()/8;
    let pcount=u64::try_from(int(cards,"PCOUNT").unwrap_or(0)).unwrap_or(0);
    let gcount=u64::try_from(int(cards,"GCOUNT").unwrap_or(1)).unwrap_or(1);
    pcount.checked_add(product).and_then(|n|n.checked_mul(gcount)).and_then(|n|n.checked_mul(bytes))
        .ok_or_else(||"Невалидни размери в FITS заглавието.".into())
}

fn pairs(cards:Cards)->Value { Value::Array(cards.into_iter().map(|(k,v)|json!([k,v])).collect()) }

/// The first image with two non-empty axes: its header, the primary header when the image is an
/// extension, and where its pixels start (None for a tile-compressed image).
pub(crate) struct Located { pub primary:Option<Cards>, pub image:Cards, pub data:Option<u64> }

pub(crate) fn locate(path:&str,commentary:bool)->Result<Located,String> {
    let mut file=File::open(path).map_err(|e|e.to_string())?;
    let length=file.metadata().map_err(|e|e.to_string())?.len();
    let mut offset=0;
    let mut primary:Option<Cards>=None;
    while let Some((raw,start))=read_header(&mut file,offset)? {
        let cards=parse(&raw,commentary);
        let first=cards.first().map(|(k,_)|k.as_str());
        if primary.is_none() && first!=Some("SIMPLE") { return Err("Файлът не е FITS.".into()); }
        if primary.is_some() && first!=Some("XTENSION") { break; }
        let kind=get(&cards,"XTENSION").and_then(Value::as_str).map(str::trim_end).unwrap_or("");
        let compressed=kind=="BINTABLE" && get(&cards,"ZIMAGE")==Some(&Value::Bool(true));
        let image=if compressed { uncompressed(&cards) } else { cards.clone() };
        let usable=(primary.is_none() || kind=="IMAGE" || compressed)
            && int(&image,"NAXIS").unwrap_or(0)>=2
            && int(&image,"NAXIS1").unwrap_or(0)>0 && int(&image,"NAXIS2").unwrap_or(0)>0;
        let size=data_size(&cards)?;
        if usable {
            if !compressed && start+size>length { return Err("FITS файлът е непълен: липсват пикселни данни.".into()); }
            return Ok(Located{primary,image,data:(!compressed).then_some(start)});
        }
        if primary.is_none() { primary=Some(cards); }
        offset=start+size.div_ceil(BLOCK)*BLOCK;
        if offset>=length { break; }
    }
    Err(NO_IMAGE.into())
}

/// Primary header and the header of the first image with two non-empty axes.
pub(crate) fn header(req:&Value,reply:Reply)->Result<(),String> {
    if req["primaryOnly"].as_bool()==Some(true) {
        // only the first header, also of a file without any image (as astropy's hdus[0].header)
        let path=req["path"].as_str().ok_or("Missing FITS path")?;
        let mut file=File::open(path).map_err(|e|e.to_string())?;
        let (raw,_)=read_header(&mut file,0)?.ok_or("Файлът не е FITS.")?;
        let cards=parse(&raw,req["commentary"].as_bool().unwrap_or(false));
        if cards.first().map(|(k,_)|k.as_str())!=Some("SIMPLE") { return Err("Файлът не е FITS.".into()); }
        return deliver(&json!({"primary":pairs(cards),"image":[]}),reply);
    }
    let found=locate(req["path"].as_str().ok_or("Missing FITS path")?,req["commentary"].as_bool().unwrap_or(false))?;
    match found.primary {
        Some(head)=>deliver(&json!({"primary":pairs(head),"image":pairs(found.image)}),reply),
        None=>deliver(&json!({"primary":pairs(found.image),"image":[]}),reply),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn block(cards:&[&str])->Vec<u8> {
        let mut out:Vec<u8>=cards.iter().chain(std::iter::once(&"END")).flat_map(|c|format!("{c:<80}").into_bytes()).collect();
        out.resize(out.len().div_ceil(2880)*2880,b' ');
        out
    }

    #[test]
    fn parses_values_like_astropy() {
        let raw=block(&["SIMPLE  =                    T","OBJECT  = 'M 31  ' / galaxy","OBJECT  = 'second'",
            "EXPTIME =                300.0","GAIN    =                 0120","BIG     =   123456789012345678901234",
            "SCALE   =               1.5D-3","LONG    = 'abc&'","CONTINUE  'def'","HIERARCH ESO DET = 'x'",
            "EMPTY   =","COMMENT just text","HISTORY more"]);
        let cards=parse(&raw[..80*13],false);
        let map:std::collections::HashMap<_,_>=cards.iter().cloned().collect();
        assert_eq!(map["OBJECT"],Some(json!("M 31")));
        assert_eq!(map["EXPTIME"],Some(json!(300.0)));
        assert_eq!(map["GAIN"],Some(json!(120)));
        assert_eq!(map["BIG"].as_ref().unwrap().to_string(),"123456789012345678901234");
        assert_eq!(map["SCALE"],Some(json!(0.0015)));
        assert_eq!(map["LONG"],Some(json!("abcdef")));
        assert_eq!(map["ESO DET"],Some(json!("x")));
        assert_eq!(map["EMPTY"],None);
        assert!(!map.contains_key("COMMENT") && !map.contains_key("CONTINUE"));
        let kept:std::collections::HashMap<_,_>=parse(&raw[..80*13],true).into_iter().collect();
        assert_eq!(kept["COMMENT"],Some(json!("just text")));
        assert_eq!(kept["HISTORY"],Some(json!("more")));
    }

    #[test]
    fn finds_image_extension_and_rejects_truncated_data() {
        let dir=std::env::temp_dir().join(format!("astro-fits-{}",std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let mut bytes=block(&["SIMPLE  =                    T","BITPIX  =                    8","NAXIS   =                    0","TELESCOP= 'Seestar'"]);
        bytes.extend(block(&["XTENSION= 'IMAGE   '","BITPIX  =                   16","NAXIS   =                    2","NAXIS1  =                    4","NAXIS2  =                    3","OBJECT  = 'M42'"]));
        bytes.extend(vec![0u8;2880]);
        let good=dir.join("good.fits");
        std::fs::write(&good,&bytes).unwrap();
        let cut=dir.join("cut.fits");
        std::fs::write(&cut,&bytes[..bytes.len()-2880+10]).unwrap();
        thread_local! { static OUT: std::cell::RefCell<Vec<Value>> = const { std::cell::RefCell::new(Vec::new()) }; }
        extern "C" fn keep(ptr:*const u8,len:usize)->u8 {
            let v=unsafe { std::slice::from_raw_parts(ptr,len) };
            OUT.with(|o|o.borrow_mut().push(serde_json::from_slice(v).unwrap()));
            1
        }
        header(&json!({"path":good}),keep).unwrap();
        let reply=OUT.with(|o|o.borrow_mut().pop().unwrap());
        assert_eq!(reply["primary"][3],json!(["TELESCOP","Seestar"]));
        assert_eq!(reply["image"][5],json!(["OBJECT","M42"]));
        assert_eq!(header(&json!({"path":cut}),keep).unwrap_err(),"FITS файлът е непълен: липсват пикселни данни.");
        std::fs::remove_dir_all(dir).unwrap();
    }
}
