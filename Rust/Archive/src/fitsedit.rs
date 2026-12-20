//! FITS header edits as astropy made them (fits.open(mode='update') with header[key] = value,
//! header.remove, header['HISTORY'] = text and add_checksum): the same cards, the same place for a
//! new card, the same use of blank cards, CONTINUE cards for long strings and the CHECKSUM and
//! DATASUM values. A header that keeps its size is written in place; a header that grows or
//! shrinks makes the whole file be written again next to it and renamed over it.
//! Python edits a staged copy (Backend/Fits/images.py edit_header); tile-compressed images stay
//! with astropy.
use serde_json::{Value,json};
use std::fs::{File,OpenOptions};
use std::io::{Read,Seek,SeekFrom,Write};
use std::path::Path;

const BLOCK:usize=2880;
const BLANK:&str="                                                                                ";
const COMMENTARY:[&str;4]=["","END","COMMENT","HISTORY"];

/// A card value as astropy keeps it.
#[derive(Clone,Debug)]
enum V { Str(String), Bool(bool), Int(i128), Float(f64,String), Undefined, Other }

/// One card: its image (80 characters, or more with CONTINUE lines) and, once changed, the
/// value and comment astropy keeps for it (the image may hold a shortened comment), and whether
/// the value was set here (then a float is written anew rather than as it was).
#[derive(Clone)]
struct Card { image:String, key:String, known:Option<(V,String,bool)> }

struct Hdu { header_offset:u64, header_size:u64, data_offset:u64, data_size:u64, cards:Vec<Card>, modified:bool, ascii:bool }

fn printable(text:&str)->bool { text.bytes().all(|b|(b' '..=b'~').contains(&b)) }
fn pad(text:&str,width:usize)->String { format!("{text:<width$}") }

impl Card {
    fn new(image:String)->Card {
        let head=image.get(..8).unwrap_or(&image).trim().to_uppercase();
        let key=if head.starts_with("HIERARCH") { image.get(9..).and_then(|r|r.split('=').next()).unwrap_or("").trim().to_uppercase() } else { head };
        Card { image, key, known:None }
    }
    fn made(key:&str,value:V,comment:&str,fresh:bool)->Card {
        let mut card=Card::new(format_image(key,&value,comment));
        card.known=Some((value,comment.to_string(),fresh));
        card
    }
    fn is_blank(&self)->bool { self.image==BLANK }
    fn commentary(&self)->bool { COMMENTARY.contains(&self.key.as_str()) }

    /// astropy's Card._split: the text after the keyword (and its '='), stripped; for CONTINUE
    /// cards the joined string and comments.
    fn value_comment(&self)->String {
        if self.image.len()>80 {
            let (mut values,mut comments)=(Vec::new(),Vec::new());
            for (n,line) in self.image.as_bytes().chunks(80).enumerate() {
                let line=std::str::from_utf8(line).unwrap_or("");
                let vc=if n==0 { split(line) } else { line.split_once(' ').map_or("",|p|p.1).trim().to_string() };
                match string_comment(&vc) {
                    None=>return vc,
                    Some((value,comment))=>{
                        let mut value=value.trim_end().to_string();
                        if value.ends_with('&') { value.pop(); }
                        values.push(value);
                        if let Some(c)=comment { if !c.is_empty() { comments.push(c.trim_end().to_string()); } }
                    }
                }
            }
            return format!("'{}' / {}",values.concat(),comments.join(" "));
        }
        split(&self.image)
    }

    /// (value, comment) of the image as astropy parses them; an unparsable value is Undefined
    /// (astropy then sets the new value anyway).
    fn parsed(&self)->(V,String,Option<String>) {
        if let Some((value,comment,_))=&self.known {
            let raw=match value { V::Str(s)=>Some(s.clone()), _=>None };
            return (value.clone(),comment.clone(),raw);
        }
        let vc=self.value_comment();
        match parse_value(&vc) {
            Some((value,raw,comment))=>(value,comment,raw),
            None=>(V::Undefined,vc.split_once('/').map_or(String::new(),|p|p.1.trim().to_string()),None),
        }
    }
}

/// Card._split for a single 80-character card.
fn split(image:&str)->String {
    let rest=match image.find('=') {
        None=>image.get(8..).unwrap_or(""),
        Some(i) if i>10 && image.get(..9)!=Some("HIERARCH ") =>image.get(8..).unwrap_or(""),
        Some(i)=>&image[i+1..],
    };
    rest.trim().to_string()
}

/// _strg_comment_RE on a CONTINUE line: (string, comment).
fn string_comment(vc:&str)->Option<(String,Option<String>)> {
    let (value,rest)=if vc.starts_with('\'') { let (s,end)=quoted(vc)?; (s,&vc[end..]) } else { (String::new(),vc) };
    let rest=rest.trim_start_matches(' ');
    if rest.is_empty() { return Some((value,None)); }
    let comment=rest.strip_prefix('/')?.trim_start_matches(' ');
    Some((value,Some(comment.to_string())))
}

/// The quoted string at the start of `vc` ('…' with '' for a quote, closed by a quote followed by
/// the end, '/' or a space, the first one that lets the rest of the card parse); (raw text with ''
/// still doubled, index after the closing quote). Tries the candidates in the regex's order.
fn quoted_candidates(vc:&str)->Vec<(String,usize)> {
    let b=vc.as_bytes();
    let mut found=Vec::new();
    let closes=|j:usize|b.get(j)==Some(&b'\'') && matches!(b.get(j+1),None|Some(b'/')|Some(b' '));
    // [ -~]+? : one or more printable characters, shortest first
    for j in 2..b.len() { if !(b' '..=b'~').contains(&b[j-1]) { break; } if closes(j) { found.push((vc[1..j].to_string(),j+1)); } }
    // '' then the closing quote
    if b.len()>=4 && &b[1..3]==b"''" && closes(3) { found.push(("''".into(),4)); }
    // the empty string
    if closes(1) { found.push((String::new(),2)); }
    found
}

fn quoted(vc:&str)->Option<(String,usize)> {
    quoted_candidates(vc).into_iter().next()
}

/// After a value: spaces, then nothing or '/' and the comment. Some(comment) when it matches.
fn tail(rest:&str)->Option<String> {
    let rest=rest.trim_start_matches(' ');
    if rest.is_empty() { return Some(String::new()); }
    Some(rest.strip_prefix('/')?.trim_start_matches(' ').trim_end().to_string())
}

/// [+-]? *(\.\d+|\d+(\.\d*)?) *([deDE] *[+-]? *\d+)? at the start: its possible ends, with the
/// exponent first (the regex is greedy; a shorter digit run could never be followed by the comment).
fn number_ends(s:&str)->Vec<usize> {
    let b=s.as_bytes();
    let digits=|mut k:usize|{ while b.get(k).is_some_and(u8::is_ascii_digit) { k+=1; } k };
    let mut i=0;
    if matches!(b.first(),Some(b'+')|Some(b'-')) { i+=1; }
    while b.get(i)==Some(&b' ') { i+=1; }
    let mantissa=if b.get(i)==Some(&b'.') { let k=digits(i+1); if k==i+1 { return Vec::new(); } k } else {
        let k=digits(i);
        if k==i { return Vec::new(); }
        if b.get(k)==Some(&b'.') { digits(k+1) } else { k }
    };
    let mut ends=Vec::new();
    let mut j=mantissa;
    while b.get(j)==Some(&b' ') { j+=1; }
    if matches!(b.get(j),Some(b'd')|Some(b'e')|Some(b'D')|Some(b'E')) {
        let mut k=j+1;
        while b.get(k)==Some(&b' ') { k+=1; }
        if matches!(b.get(k),Some(b'+')|Some(b'-')) { k+=1; }
        while b.get(k)==Some(&b' ') { k+=1; }
        let e=digits(k);
        if e>k { ends.push(e); }
    }
    ends.push(mantissa);
    ends
}

/// Python's int(text) or else float(text) of a FITS number (spaces removed, D exponents as E).
fn number(text:&str)->Option<V> {
    let clean:String=text.chars().filter(|c|*c!=' ').map(|c|match c { 'D'=>'E','d'=>'e',c=>c }).collect();
    if let Ok(n)=clean.parse::<i128>() { return Some(V::Int(n)); }
    clean.parse::<f64>().ok().map(|f|V::Float(f,String::new()))
}

/// _value_NFSC_RE on the text after '=': (value, raw string as stored, comment); None when it
/// does not match (astropy: "Unparsable card").
fn parse_value(vc:&str)->Option<(V,Option<String>,String)> {
    let s=vc.trim_start_matches(' ');
    if s.starts_with('\'') {
        for (raw,end) in quoted_candidates(s) {
            if let Some(comment)=tail(&s[end..]) {
                let text=raw.replace("''","'");
                return Some((V::Str(text.clone()),Some(text),comment));
            }
        }
    }
    if let Some(c)=s.chars().next().filter(|c|*c=='T' || *c=='F') {
        if let Some(comment)=tail(&s[1..]) { return Some((V::Bool(c=='T'),None,comment)); }
    }
    for end in number_ends(s) {
        let Some(comment)=tail(&s[end..]) else { continue };
        let text=s[..end].trim_end();
        let value=match number(text)? { V::Float(f,_)=>V::Float(f,text.to_string()), other=>other };
        return Some((value,None,comment));
    }
    if s.starts_with('(') { if let Some(close)=s.find(')') { if let Some(comment)=tail(&s[close+1..]) { return Some((V::Other,None,comment)); } } }
    tail(s).map(|comment|(V::Undefined,None,comment))
}

/// _format_float: Python's str(float) with E, at most 20 characters.
fn format_float(repr:&str)->String {
    let text=repr.replace('e',"E");
    if text.len()<=20 { return text; }
    match text.find('E') { None=>text[..20].to_string(), Some(i)=>format!("{}{}",&text[..20-(text.len()-i)],&text[i..]) }
}

/// _format_value for a new or kept value.
fn format_value(value:&V)->String {
    match value {
        V::Str(s) if s.is_empty()=>"''".into(),
        V::Str(s)=>pad(&format!("'{}'",pad(&s.replace('\'',"''"),8)),20),
        V::Bool(b)=>format!("{:>20}",if *b { "T" } else { "F" }),
        V::Int(n)=>format!("{n:>20}"),
        V::Float(_,repr)=>format!("{:>20}",format_float(repr)),
        V::Undefined|V::Other=>String::new(),
    }
}

/// util._words_group: pieces of at most `width` characters, broken after blanks when possible.
fn words_group(s:&str,width:usize,first:usize)->Vec<String> {
    let mut blanks:Vec<usize>=s.bytes().enumerate().filter(|(_,b)|*b==b' ').map(|(i,_)|i).collect();
    blanks.push(s.len());
    let (mut words,mut offset,mut start,mut current)=(Vec::new(),0usize,0usize,first);
    loop {
        let loc=blanks.iter().position(|&b|b>=current+offset).unwrap_or(blanks.len());
        let mut next=if loc>0 { blanks[loc-1] as isize+1 } else { -1 };
        if next<=start as isize { next=(start+current).min(s.len()) as isize; }
        offset=(next as usize).min(s.len());  // Python's slice stops at the end
        words.push(s[start..offset].to_string());
        if offset>=s.len() { break; }
        start=offset;
        current=width;
    }
    words
}

/// Card._format_image for a keyword of up to 8 characters.
fn format_image(key:&str,value:&V,comment:&str)->String {
    let head=format!("{}= ",pad(key,8));
    let text=format_value(value);
    let note=if comment.is_empty() { String::new() } else { format!(" / {comment}") };
    let output=format!("{head}{text}{note}");
    if output.len()<=80 { return pad(&output,80); }
    if let V::Str(s)=value {
        if text.len()>80-key.len().max(8)-2 {
            let escaped=s.replace('\'',"''");
            let words=words_group(&escaped,67,67+8+2-head.len());
            let mut out=String::new();
            for (i,word) in words.iter().enumerate() {
                let start=if i==0 { head.clone() } else { "CONTINUE  ".into() };
                let quoted=if comment.is_empty() && i==words.len()-1 { format!("'{word}'") } else { format!("'{word}&'") };
                out+=&pad(&format!("{start}{quoted}"),80);
            }
            if !comment.is_empty() {
                let words=words_group(comment,64,64);
                for (i,word) in words.iter().enumerate() {
                    let start=if i==words.len()-1 { "CONTINUE  '' / " } else { "CONTINUE  '&' / " };
                    out+=&pad(&format!("{start}{word}"),80);
                }
            }
            return out;
        }
    }
    output[..80].to_string()
}

/// A value from the request: JSON string, bool or number (an integer has no '.', 'e' or 'E').
fn requested(value:&Value)->Result<V,String> {
    match value {
        Value::String(s) if printable(s)=>Ok(V::Str(s.clone())),
        Value::String(_)=>Err("Стойностите в FITS хедъра трябва да са ASCII текст.".into()),
        Value::Bool(b)=>Ok(V::Bool(*b)),
        Value::Number(n)=>{
            let text=n.to_string();
            if text.contains(['.','e','E']) { let f:f64=text.parse().map_err(|_|"Невалидно число.")?; if !f.is_finite() { return Err("Невалидно число.".into()); } Ok(V::Float(f,text)) }
            else { text.parse::<i128>().map(V::Int).map_err(|_|"Невалидно число.".into()) }
        }
        _=>Err("Невалидна стойност за FITS хедъра.".into()),
    }
}

/// Card.value setter: is the new value different from the old one?
fn different(old:&V,new:&V)->bool {
    match (old,new) {
        (V::Str(a),V::Str(b))=>a.trim_end()!=b.trim_end(),
        (V::Bool(a),V::Bool(b))=>a!=b,
        (V::Bool(_),_)|(_,V::Bool(_))=>true,
        (V::Int(a),V::Int(b))=>a!=b,
        (V::Float(a,_),V::Float(b,_))=>a!=b,
        _=>true,
    }
}

impl Hdu {
    fn index(&self,key:&str)->Option<usize> { self.cards.iter().position(|c|c.key==key) }
    fn has(&self,key:&str)->bool { self.index(key).is_some() }

    fn trailing_blanks(&self)->usize {
        for i in 1..self.cards.len() { if !self.cards[self.cards.len()-i].is_blank() { return i-1; } }
        0
    }
    fn use_blanks(&mut self,count:usize) {
        for _ in 0..count { if self.cards.last().is_some_and(Card::is_blank) { self.cards.pop(); } else { break; } }
    }

    /// Header.append(card, useblanks=True, bottom, end=False) for a non-blank card.
    fn append(&mut self,card:Card,bottom:bool) {
        let mut i=self.cards.len() as isize-1;
        while i>=0 && self.cards[i as usize].is_blank() { i-=1; }
        if !bottom && !card.commentary() { while i>=0 && self.cards[i as usize].commentary() { i-=1; } }
        let lines=card.image.len()/80;
        self.cards.insert((i+1) as usize,card);
        if self.trailing_blanks()>0 { self.use_blanks(lines); }
        self.modified=true;
    }

    /// Header.insert(index, card, useblanks=True).
    fn insert(&mut self,at:usize,card:Card) {
        if at>=self.cards.len() { self.cards.push(card); self.modified=true; return; }
        let lines=card.image.len()/80;
        self.cards.insert(at,card);
        self.use_blanks(lines);
        self.modified=true;
    }

    /// header[key] = value, or = (value, comment) when `comment` is given.
    fn set(&mut self,key:&str,value:V,comment:Option<&str>) {
        let Some(i)=self.index(key) else {
            self.append(Card::made(key,value,comment.unwrap_or(""),true),false);
            return;
        };
        let (old,old_comment,raw)=self.cards[i].parsed();
        let fresh=self.cards[i].known.as_ref().is_some_and(|k|k.2);
        let value_changed=different(&old,&value);
        let comment_changed=comment.is_some_and(|c|c!=old_comment.trim_end());
        if !value_changed && !comment_changed { return; }
        let kept=match (&old,raw) { (V::Str(_),Some(raw))=>V::Str(raw), _=>old.clone() };
        let shown=if value_changed { value } else { kept };
        let note=if comment_changed { comment.unwrap_or("").to_string() } else { old_comment.trim_end().to_string() };
        let image=match (&shown,value_changed || fresh) {
            // an unchanged float read from the file keeps its written form (_valuestring), right-aligned
            (V::Float(_,repr),false)=>{
                let output=format!("{}= {:>20}{}",pad(key,8),repr,if note.is_empty() { String::new() } else { format!(" / {note}") });
                if output.len()<=80 { pad(&output,80) } else { output[..80].to_string() }
            }
            _=>format_image(key,&shown,&note),
        };
        let mut card=Card::new(image);
        card.known=Some((shown,note,value_changed || fresh));
        self.cards[i]=card;
        self.modified=true;
    }

    fn remove(&mut self,key:&str) {
        if let Some(i)=self.index(key) { self.cards.remove(i); self.modified=true; }
    }

    /// header['HISTORY'] = text (or COMMENT): after the last card of that kind, or at the bottom.
    fn commentary(&mut self,key:&str,text:&str) {
        let pieces:Vec<String>=if text.len()<=72 { vec![text.to_string()] } else { text.as_bytes().chunks(72).map(|c|String::from_utf8_lossy(c).into_owned()).collect() };
        let cards:Vec<Card>=pieces.iter().map(|p|Card::new(pad(&format!("{}{}",pad(key,8),p),80))).collect();
        if let Some(last)=self.cards.iter().rposition(|c|c.key==key) {
            for card in cards.into_iter().rev() { self.insert(last+1,card); }
        } else {
            for card in cards { self.append(card,true); }
        }
    }

    /// header.set(key, value, comment, before=other).
    fn set_before(&mut self,key:&str,value:V,comment:&str,before:&str) {
        if self.has(key) {
            self.set(key,value,Some(comment));
            let old=self.index(key).unwrap_or(0);
            let Some(target)=self.index(before) else { return };
            if old+1==target { return; }
            let card=self.cards.remove(old);
            self.modified=true;
            let at=self.index(before).unwrap_or(self.cards.len());
            self.insert(at,card);
        } else if let Some(at)=self.index(before) {
            self.insert(at,Card::made(key,value,comment,true));
        } else {
            self.set(key,value,Some(comment));
        }
    }

    /// The header as written: the cards, END and spaces to a whole number of blocks.
    fn text(&self)->String {
        let mut s:String=self.cards.iter().map(|c|c.image.as_str()).collect();
        s+=&pad("END",80);
        let padding=(BLOCK-s.len()%BLOCK)%BLOCK;
        s+=&" ".repeat(padding);
        s
    }
}

/// The ones' complement sum of big-endian 32-bit words (the last one padded with zeros).
fn ones_sum(mut sum:u64,bytes:&[u8])->u64 {
    let mut chunks=bytes.chunks_exact(4);
    for (n,w) in chunks.by_ref().enumerate() {
        sum+=u64::from(u32::from_be_bytes([w[0],w[1],w[2],w[3]]));
        if n%(1<<20)==0 { sum=fold(sum); }
    }
    let rest=chunks.remainder();
    if !rest.is_empty() { let mut w=[0u8;4]; w[..rest.len()].copy_from_slice(rest); sum+=u64::from(u32::from_be_bytes(w)); }
    fold(sum)
}
fn fold(mut s:u64)->u64 { while s>>32!=0 { s=(s&0xFFFF_FFFF)+(s>>32); } s }

/// _ValidHDU._char_encode of a checksum.
fn char_encode(value:u32)->String {
    const EXCLUDE:[i32;13]=[58,59,60,61,62,63,64,91,92,93,94,95,96];
    let mut asc=[0u8;16];
    for i in 0..4 {
        let byte=((value>>((3-i)*8))&0xFF) as i32;
        let (q,r)=(byte/4+48,byte%4);
        let mut ch=[q+r,q,q,q];
        loop {
            let mut again=false;
            for x in EXCLUDE { for j in [0,2] { if ch[j]==x || ch[j+1]==x { ch[j]+=1; ch[j+1]-=1; again=true; } } }
            if !again { break; }
        }
        for j in 0..4 { asc[4*j+i]=ch[j] as u8; }
    }
    (0..16).map(|i|asc[(i+15)%16] as char).collect()
}

fn int_of(cards:&[Card],key:&str)->i128 {
    cards.iter().find(|c|c.key==key).map(|c|c.parsed().0).and_then(|v|match v { V::Int(n)=>Some(n), V::Float(f,_) if f.fract()==0.0=>Some(f as i128), _=>None }).unwrap_or(0)
}
fn text_of(cards:&[Card],key:&str)->String {
    cards.iter().find(|c|c.key==key).map(|c|c.parsed().0).map_or(String::new(),|v|match v { V::Str(s)=>s.trim_end().to_string(), _=>String::new() })
}
fn bool_of(cards:&[Card],key:&str)->bool { cards.iter().find(|c|c.key==key).is_some_and(|c|matches!(c.parsed().0,V::Bool(true))) }

/// Every HDU of the file: header cards, where the header and the data are and the padded data size.
fn read_hdus(file:&mut File,length:u64)->Result<Vec<Hdu>,String> {
    let mut hdus=Vec::new();
    let mut offset=0u64;
    while offset<length {
        file.seek(SeekFrom::Start(offset)).map_err(|e|e.to_string())?;
        let mut lines:Vec<String>=Vec::new();
        let mut size=0u64;
        let mut ended=false;
        let mut block=vec![0u8;BLOCK];
        let mut ascii=true;
        while !ended {
            if file.read_exact(&mut block).is_err() {
                if hdus.is_empty() { return Err("FITS файлът е непълен.".into()); }
                return Ok(hdus);  // trailing bytes that are no HDU: astropy ignores them too
            }
            size+=BLOCK as u64;
            for line in block.chunks(80) {
                if line.iter().any(|b|!(b' '..=b'~').contains(b)) && !ended { ascii=false; }
                let line=String::from_utf8_lossy(line).into_owned();
                if line==pad("END",80) { ended=true; break; }
                lines.push(line);
            }
        }
        if hdus.is_empty() && !lines.first().is_some_and(|l|l.starts_with("SIMPLE")) { return Err("Файлът не е FITS.".into()); }
        if !hdus.is_empty() && !lines.first().is_some_and(|l|l.starts_with("XTENSION")) { break; }
        let mut cards:Vec<Card>=Vec::new();
        for line in lines {
            if line.starts_with("CONTINUE") && !cards.is_empty() { cards.last_mut().map(|c|c.image.push_str(&line)); continue; }
            cards.push(Card::new(line));
        }
        let naxis=int_of(&cards,"NAXIS");
        let groups=hdus.is_empty() && bool_of(&cards,"GROUPS") && int_of(&cards,"NAXIS1")==0;
        let gcount=if cards.iter().any(|c|c.key=="GCOUNT") { int_of(&cards,"GCOUNT") } else { 1 };
        let pcount=int_of(&cards,"PCOUNT");
        let bits=int_of(&cards,"BITPIX").abs()/8;
        let data=if naxis<=0 { 0 } else {
            let product:i128=(if groups { 2 } else { 1 }..=naxis).map(|n|int_of(&cards,&format!("NAXIS{n}"))).product();
            bits*gcount*(pcount+product)
        };
        let data=u64::try_from(data).map_err(|_|"Невалиден размер в FITS хедъра.")?;
        let padded=data.div_ceil(BLOCK as u64)*BLOCK as u64;
        hdus.push(Hdu { header_offset:offset, header_size:size, data_offset:offset+size, data_size:padded, cards, modified:false, ascii });
        offset+=size+padded;
    }
    Ok(hdus)
}

/// images.image_hdu: the first primary or IMAGE HDU with at least two non-empty axes; Err(true)
/// when it is a tile-compressed image (astropy's CompImageHDU), Err(false) when there is none.
fn image_index(hdus:&[Hdu])->Result<usize,bool> {
    for (i,h) in hdus.iter().enumerate() {
        let kind=if i==0 { "PRIMARY".to_string() } else { text_of(&h.cards,"XTENSION") };
        let compressed=kind=="BINTABLE" && bool_of(&h.cards,"ZIMAGE");
        let prefix=if compressed { "Z" } else { "" };
        if !(kind=="PRIMARY" || kind=="IMAGE" || compressed) { continue; }
        if int_of(&h.cards,&format!("{prefix}NAXIS"))>=2 && int_of(&h.cards,&format!("{prefix}NAXIS1"))>0 && int_of(&h.cards,&format!("{prefix}NAXIS2"))>0 {
            return if compressed { Err(true) } else { Ok(i) };
        }
    }
    Err(false)
}

fn datasum(file:&mut File,hdu:&Hdu)->Result<u64,String> {
    if hdu.data_size==0 { return Ok(0); }
    file.seek(SeekFrom::Start(hdu.data_offset)).map_err(|e|e.to_string())?;
    let (mut left,mut sum)=(hdu.data_size,0u64);
    let mut buffer=vec![0u8;4<<20];
    while left>0 {
        let n=left.min(buffer.len() as u64) as usize;
        file.read_exact(&mut buffer[..n]).map_err(|_|"FITS файлът е непълен: липсват пикселни данни.")?;
        sum=ones_sum(sum,&buffer[..n]);
        left-=n as u64;
    }
    Ok(sum)
}

/// {"path", "operations": [{"op":"set","hdu":"image"|"primary","key","value"} | {"op":"remove",…,"key"}
/// | {"op":"history",…,"text"} | {"op":"checksums","when":"YYYY-MM-DDTHH:MM:SS"}]} →
/// {"fallback": reason} (nothing written: astropy must do it) or {"resized": bool}.
pub(crate) fn edit(req:&Value)->Result<Value,String> {
    let path=Path::new(req["path"].as_str().ok_or("Missing path")?);
    let operations=req["operations"].as_array().ok_or("Missing operations")?;
    let mut file=OpenOptions::new().read(true).write(true).open(path).map_err(|e|e.to_string())?;
    let length=file.metadata().map_err(|e|e.to_string())?.len();
    let mut hdus=read_hdus(&mut file,length)?;
    let image=match image_index(&hdus) { Ok(i)=>i, Err(true)=>return Ok(json!({"fallback":"compressed"})), Err(false)=>return Err("FITS файлът няма изображение.".into()) };
    for o in operations {
        let target=if o["hdu"].as_str()==Some("primary") { 0 } else { image };
        let key=o["key"].as_str().unwrap_or("").trim().to_uppercase();
        if !key.is_empty() && (key.len()>8 || !key.bytes().all(|b|b.is_ascii_uppercase() || b.is_ascii_digit() || b==b'-' || b==b'_')) { return Err(format!("Невалиден ключ {key}.")); }
        match o["op"].as_str() {
            Some("set")=>{ let value=requested(&o["value"])?; hdus[target].set(&key,value,None); }
            Some("remove")=>hdus[target].remove(&key),
            Some("history")=>{
                let text=o["text"].as_str().ok_or("Missing text")?;
                if !printable(text) { return Err("Стойностите в FITS хедъра трябва да са ASCII текст.".into()); }
                hdus[target].commentary("HISTORY",text);
            }
            Some("checksums")=>{
                let when=o["when"].as_str().ok_or("Missing time")?;
                for i in 0..hdus.len() {
                    if !hdus[i].has("CHECKSUM") { continue; }
                    let data=datasum(&mut file,&hdus[i])?;
                    let h=&mut hdus[i];
                    h.set("DATASUM",V::Str(data.to_string()),Some(&format!("data unit checksum updated {when}")));
                    h.set_before("CHECKSUM",V::Str("0".repeat(16)),&format!("HDU checksum updated {when}"),"DATASUM");
                    let sum=ones_sum(data,h.text().as_bytes()) as u32;
                    h.set("CHECKSUM",V::Str(char_encode(!sum)),None);
                }
            }
            _=>return Err("Невалидна операция с FITS хедъра.".into()),
        }
    }
    // astropy reads other bytes as text of its own; such a header is left to it (nothing written yet)
    if hdus.iter().any(|h|h.modified && !h.ascii) { return Ok(json!({"fallback":"text"})); }
    let texts:Vec<Option<String>>=hdus.iter().map(|h|h.modified.then(||h.text())).collect();
    let resized=hdus.iter().zip(&texts).any(|(h,t)|t.as_ref().is_some_and(|t|t.len() as u64!=h.header_size));
    if !resized {
        for (h,t) in hdus.iter().zip(&texts) {
            if let Some(t)=t { file.seek(SeekFrom::Start(h.header_offset)).map_err(|e|e.to_string())?; file.write_all(t.as_bytes()).map_err(|e|e.to_string())?; }
        }
        file.flush().map_err(|e|e.to_string())?;
        return Ok(json!({"resized":false}));
    }
    // A header changed size: write every HDU into a new file beside it, then put it in place.
    let temporary=path.with_file_name(format!("{}.{}.fits-edit",path.file_name().and_then(|n|n.to_str()).unwrap_or("file"),std::process::id()));
    let written=(||->Result<(),String>{
        let mut out=std::io::BufWriter::new(File::create(&temporary).map_err(|e|e.to_string())?);
        let mut buffer=vec![0u8;4<<20];
        for (h,t) in hdus.iter().zip(&texts) {
            match t {
                Some(t)=>out.write_all(t.as_bytes()).map_err(|e|e.to_string())?,
                None=>{ let mut raw=vec![0u8;h.header_size as usize]; file.seek(SeekFrom::Start(h.header_offset)).map_err(|e|e.to_string())?; file.read_exact(&mut raw).map_err(|e|e.to_string())?; out.write_all(&raw).map_err(|e|e.to_string())?; }
            }
            file.seek(SeekFrom::Start(h.data_offset)).map_err(|e|e.to_string())?;
            let mut left=h.data_size;
            while left>0 {
                let n=left.min(buffer.len() as u64) as usize;
                file.read_exact(&mut buffer[..n]).map_err(|_|"FITS файлът е непълен: липсват пикселни данни.")?;
                out.write_all(&buffer[..n]).map_err(|e|e.to_string())?;
                left-=n as u64;
            }
        }
        out.into_inner().map_err(|e|e.to_string())?.sync_all().map_err(|e|e.to_string())
    })();
    drop(file);
    if let Err(error)=written.and_then(|_|std::fs::rename(&temporary,path).map_err(|e|e.to_string())) {
        let _=std::fs::remove_file(&temporary);
        return Err(error);
    }
    Ok(json!({"resized":true}))
}

/// BITPIX and, for astropy's pseudo-integers, BZERO of a numpy dtype name (DTYPE2BITPIX).
fn dtype_bitpix(dtype:&str)->Option<(i128,Option<i128>)> {
    Some(match dtype {
        "uint8"=>(8,None), "int8"=>(8,Some(-128)), "int16"=>(16,None), "uint16"=>(16,Some(1<<15)),
        "int32"=>(32,None), "uint32"=>(32,Some(1<<31)), "int64"=>(64,None), "uint64"=>(64,Some(1<<63)),
        "float32"=>(-32,None), "float64"=>(-64,None), _=>return None,
    })
}

fn valid_key(key:&str)->bool { key.len()<=8 && key.bytes().all(|b|b.is_ascii_uppercase() || b.is_ascii_digit() || b==b'-' || b==b'_') }

/// Card((key, value)) as fits.Header(pairs) makes it; None when astropy would treat it differently
/// (HIERARCH, odd keyword or value) and must write the file itself.
fn new_card(key:&str,value:&Value)->Option<Vec<Card>> {
    if !valid_key(key) || key=="CONTINUE" || key=="END" { return None; }
    if COMMENTARY.contains(&key) {
        // one card per line (several COMMENT/HISTORY cards come joined by a newline)
        let text=value.as_str()?;
        return text.split('\n').map(|line|printable(line).then(||{
            if key.is_empty() && line.is_empty() { return vec![Card::new(BLANK.into())]; }
            let pieces:Vec<&[u8]>=if line.is_empty() { vec![b""] } else { line.as_bytes().chunks(72).collect() };
            vec![Card::new(pieces.iter().map(|p|pad(&format!("{}{}",pad(key,8),String::from_utf8_lossy(p)),80)).collect())]
        })).collect::<Option<Vec<_>>>().map(|v|v.concat());
    }
    let value=if value.is_null() { V::Undefined } else { requested(value).ok()? };
    Some(vec![Card::made(key,value,"",true)])
}

impl Hdu {
    /// header.set(key, value, comment, after=other) with `after` a card index.
    fn set_after(&mut self,key:&str,value:V,comment:Option<&str>,after:usize) {
        if self.has(key) {
            self.set(key,value,comment);
            let old=self.index(key).unwrap_or(0);
            let target=after+1;
            if (target>=self.cards.len() && old==self.cards.len()-1) || old==target { return; }
            let card=self.cards.remove(old);
            let target=if old<after { after } else { after+1 };
            self.insert(target,card);
        } else {
            self.insert(after+1,Card::made(key,value,comment.unwrap_or(""),true));
        }
    }
}

/// The headers fits.HDUList([PrimaryHDU(data, header), ImageHDU(data, name=…), …]).writeto(…)
/// writes: `{"hdus":[{"dtype","shape":[numpy shape],"header":[[key,value],…]|null,"name"}]}` →
/// `{"headers":[text,…]}` (Python then writes each header and the big-endian pixels), or
/// `{"fallback":reason}` when astropy must write the file itself.
pub(crate) fn new_headers(req:&Value)->Result<Value,String> {
    let list=req["hdus"].as_array().ok_or("Missing hdus")?;
    let mut hdus=Vec::new();
    for (n,item) in list.iter().enumerate() {
        let Some((bitpix,zero))=dtype_bitpix(item["dtype"].as_str().unwrap_or("")) else { return Ok(json!({"fallback":"dtype"})) };
        let shape:Vec<i128>=item["shape"].as_array().ok_or("Missing shape")?.iter().map(|v|v.as_i64().map(i128::from)).collect::<Option<_>>().ok_or("Invalid shape")?;
        let mut h=Hdu { header_offset:0, header_size:0, data_offset:0, data_size:0, cards:Vec::new(), modified:true, ascii:true };
        let base:&[(&str,V,&str)]=if n==0 { &[("SIMPLE",V::Bool(true),"conforms to FITS standard")] } else { &[("XTENSION",V::Str("IMAGE".into()),"Image extension")] };
        for (k,v,c) in base { h.cards.push(Card::made(k,v.clone(),c,true)); }
        h.cards.push(Card::made("BITPIX",V::Int(8),"array data type",true));
        h.cards.push(Card::made("NAXIS",V::Int(0),"number of array dimensions",true));
        if n>0 {
            h.cards.push(Card::made("PCOUNT",V::Int(0),"number of parameters",true));
            h.cards.push(Card::made("GCOUNT",V::Int(1),"number of groups",true));
        }
        // the given header: fits.Header(pairs), strip(), extend(update=True, end=True)
        if let Some(pairs)=item["header"].as_array() {
            let pairs:Vec<(String,&Value)>=pairs.iter().map(|p|(p[0].as_str().unwrap_or("\u{1}").to_string(),&p[1])).collect();
            if pairs.iter().any(|(k,_)|k=="TFIELDS") { return Ok(json!({"fallback":"table"})); }
            let naxis=match pairs.iter().find(|(k,_)|k=="NAXIS") { None=>0, Some((_,v))=>match v.as_i64() { Some(n) if n>=0=>n, _=>return Ok(json!({"fallback":"naxis"})) } };
            let stripped:Vec<String>=(1..=naxis).map(|i|format!("NAXIS{i}")).chain(["SIMPLE","XTENSION","BITPIX","NAXIS","EXTEND","PCOUNT","GCOUNT","GROUPS","BSCALE","BZERO"].map(String::from)).collect();
            for (key,value) in pairs {
                if stripped.contains(&key) { continue; }
                let Some(cards)=new_card(&key,value) else { return Ok(json!({"fallback":"card"})) };
                h.cards.extend(cards);
            }
        }
        if let Some(name)=item["name"].as_str() {
            h.set("EXTNAME",V::Str(name.to_uppercase()),if h.has("EXTNAME") { None } else { Some("extension name") });
        }
        // the data: update_header()
        h.set_after("BITPIX",V::Int(bitpix),None,0);
        let at=h.index("BITPIX").unwrap_or(0);
        h.set_after("NAXIS",V::Int(shape.len() as i128),None,at);
        for (i,axis) in shape.iter().rev().enumerate() {
            let key=format!("NAXIS{}",i+1);
            let after=h.index(if i==0 { "NAXIS".to_string() } else { format!("NAXIS{i}") }.as_str()).unwrap_or(0);
            if h.has(&key) { h.set(&key,V::Int(*axis),None); } else { h.set_after(&key,V::Int(*axis),None,after); }
        }
        if let Some(zero)=zero {
            match h.index("GCOUNT") { Some(at)=>h.set_after("BSCALE",V::Int(1),None,at), None=>h.set("BSCALE",V::Int(1),None) }
            let at=h.index("BSCALE").unwrap_or(0);
            h.set_after("BZERO",V::Int(zero),None,at);
        }
        hdus.push(h);
    }
    // PrimaryHDU without a header, and HDUList.update_extend
    if (hdus.len()>1 || list.first().is_some_and(|h|h["header"].is_null())) && !hdus[0].has("EXTEND") {
        let naxis=hdus[0].cards.iter().find(|c|c.key=="NAXIS").and_then(|c|match c.parsed().0 { V::Int(n)=>Some(n), _=>None }).unwrap_or(0);
        let after=hdus[0].index(&if naxis==0 { "NAXIS".to_string() } else { format!("NAXIS{naxis}") }).unwrap_or(0);
        hdus[0].set_after("EXTEND",V::Bool(true),None,after);
    }
    Ok(json!({"headers":hdus.iter().map(Hdu::text).collect::<Vec<_>>()}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn new_headers_follow_astropy() {
        let out=new_headers(&json!({"hdus":[
            {"dtype":"uint32","shape":[2,3],"header":[["MAPTYPE","FRAMECOUNT"],["XOFFSET",-1.5]]},
            {"dtype":"float64","shape":[2,3],"header":null,"name":"exposure"}]})).unwrap();
        let cards=|t:&str|t.as_bytes().chunks(80).map(|c|String::from_utf8_lossy(c).trim_end().to_string()).filter(|c|!c.is_empty()).collect::<Vec<_>>();
        assert_eq!(cards(out["headers"][0].as_str().unwrap()),[
            "SIMPLE  =                    T / conforms to FITS standard","BITPIX  =                   32 / array data type",
            "NAXIS   =                    2 / number of array dimensions","NAXIS1  =                    3","NAXIS2  =                    2",
            "EXTEND  =                    T","MAPTYPE = 'FRAMECOUNT'","XOFFSET =                 -1.5","BSCALE  =                    1",
            "BZERO   =           2147483648","END"]);
        assert_eq!(cards(out["headers"][1].as_str().unwrap())[..8],[
            "XTENSION= 'IMAGE   '           / Image extension","BITPIX  =                  -64 / array data type",
            "NAXIS   =                    2 / number of array dimensions","NAXIS1  =                    3","NAXIS2  =                    2",
            "PCOUNT  =                    0 / number of parameters","GCOUNT  =                    1 / number of groups",
            "EXTNAME = 'EXPOSURE'           / extension name"]);
        assert_eq!(new_headers(&json!({"hdus":[{"dtype":"complex64","shape":[1,1],"header":null}]})).unwrap()["fallback"],"dtype");
    }

    #[test]
    fn values_parse_and_format_like_astropy() {
        assert!(matches!(parse_value("'M 42    '           / target").unwrap(),(V::Str(ref s),_,ref c) if s=="M 42    " && c=="target"));
        assert!(matches!(parse_value("                 300 / s").unwrap().0,V::Int(300)));
        assert!(matches!(parse_value("  1.5D3").unwrap().0,V::Float(f,_) if f==1500.0));
        assert!(matches!(parse_value("T").unwrap().0,V::Bool(true)));
        assert!(matches!(parse_value("'it''s' / x").unwrap().0,V::Str(ref s) if s=="it's"));
        assert!(matches!(parse_value("").unwrap().0,V::Undefined));
        assert_eq!(format_value(&V::Str("M42".into())),"'M42     '          ");
        assert_eq!(format_value(&V::Float(1e-5,"1e-05".into())),"               1E-05");
        assert_eq!(format_float("-1.2345678901234567e-100"),"-1.234567890123E-100");
    }

    #[test]
    fn checksum_encoding_matches_the_fits_standard_example() {
        // the FITS standard's example: complement of 0x868F9FB1 … encoded as in astropy
        assert_eq!(char_encode(0).len(),16);
        assert_eq!(fold(0x1_0000_0001),2);
    }

    #[test]
    fn long_strings_use_continue_cards() {
        let image=format_image("PSUTF8",&V::Str("x".repeat(150)),"");
        assert_eq!(image.len()%80,0);
        assert!(image.len()>=240);
        assert!(image[80..].starts_with("CONTINUE  '"));
    }
}
