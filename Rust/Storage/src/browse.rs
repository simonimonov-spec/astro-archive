//! The browse index of one archive (BrowseIndex.get of Backend/Archive/browse.py): its active
//! records and, for every folder, the totals of the files under it and its direct children.
//! Rows and totals come from one read snapshot. `accumulate` follows browse.py rule for rule;
//! Tools/check_browse.py compares the two. In a big archive reading the rows, adding them up and giving
//! them to Python go on at the same time.
use rusqlite::{Connection,types::ValueRef};
use serde_json::{Map,Value,json};
use std::collections::{BTreeSet,HashMap};
use std::ops::Range;
use std::sync::mpsc;
use std::time::Duration;
use crate::{Reply,deliver,isodate,pyfmt};
use pyfmt::{finite,str_of,truthy};

#[derive(Default)]
struct Group {
    files:i64, frames:i64, exposure:f64, exposure_float:bool, bytes:i64, exposure_unknown:i64, frames_unknown:i64,
    metadata_incomplete:i64, stacks:i64, known_exposure_frames:i64,
    first:Option<String>, last:Option<String>, created:Option<String>,
    info:[BTreeSet<String>;INFO.len()], tag_keys:Vec<String>, tag:Value,  // tag keys in the order first seen, as Python's dict
}

const MANY:i64=5000;  // rows; up to here the work is done sooner than its threads would start (the first ones take up to half a second)
const INFO:[&str;6]=["object","telescope","filter","sensor","resolution","telescopes"];

/// json.dumps(value, sort_keys=True) of Python: ", " and ": " between items, ASCII only.
fn dumps(value:&Value)->String {
    match value {
        Value::Object(map)=>{
            let mut keys:Vec<&String>=map.keys().collect();
            keys.sort();
            format!("{{{}}}",keys.iter().map(|k|format!("{}: {}",dumps(&Value::String((*k).clone())),dumps(&map[*k]))).collect::<Vec<_>>().join(", "))
        },
        Value::Array(items)=>format!("[{}]",items.iter().map(dumps).collect::<Vec<_>>().join(", ")),
        Value::String(text)=>{
            let mut out=String::from('"');
            for c in text.chars() {
                match c {
                    '"'=>out.push_str("\\\""), '\\'=>out.push_str("\\\\"), '\n'=>out.push_str("\\n"), '\r'=>out.push_str("\\r"),
                    '\t'=>out.push_str("\\t"), '\u{8}'=>out.push_str("\\b"), '\u{c}'=>out.push_str("\\f"),
                    c if (c as u32)<0x20 || (c as u32)>0x7e=>{
                        let mut units=[0u16;2];
                        for u in c.encode_utf16(&mut units) { out.push_str(&format!("\\u{u:04x}")); }
                    },
                    c=>out.push(c),
                }
            }
            out.push('"');
            out
        },
        Value::Number(n)=>{
            let text=n.to_string();
            if text.contains(['.','e','E']) { pyfmt::float_repr(text.parse().unwrap_or(f64::NAN)) } else { pyfmt::repr(value) }
        },
        Value::Bool(b)=>if *b {"true".into()} else {"false".into()},
        Value::Null=>"null".into(),
    }
}

/// datetime.fromtimestamp(mtime/1e9, timezone.utc).isoformat(), the float division included.
fn mtime_iso(mtime:i64)->String {
    let seconds=mtime as f64/1e9;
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

fn keep_min(slot:&mut Option<String>,value:&str) { if slot.as_deref().is_none_or(|v|value<v) { *slot=Some(value.to_string()); } }
fn keep_max(slot:&mut Option<String>,value:&str) { if slot.as_deref().is_none_or(|v|value>v) { *slot=Some(value.to_string()); } }

/// What one row adds to a group: the values `accumulate` computes from it.
struct Contribution { frames:i64, exposure:Option<f64>, size:i64, stack:bool, frames_unknown:bool, incomplete:bool,
                      dates:Vec<String>, created:String, tag_key:String, tag:Value, info:Vec<(usize,String)> }  // info: (place in INFO, value)

fn contribution(meta:&Map<String,Value>,size:i64,mtime:i64)->Contribution {
    let frames=(finite(meta.get("frames")).unwrap_or(1.0).trunc() as i64).max(1);
    let exposure=finite(meta.get("totalExposure"));
    let observed=meta.get("observed").map(|o|str_of(o).chars().take(10).collect::<String>()).unwrap_or_default();
    let dates:Vec<String>=match meta.get("sourceNights") {
        Some(Value::Array(nights)) if !nights.is_empty()=>nights.iter().filter(|n|truthy(Some(n))).map(str_of).collect(),
        // Python iterates any other value: a text by its characters, an object by its keys.
        Some(Value::String(text)) if !text.is_empty()=>text.chars().map(String::from).collect(),
        Some(Value::Object(keys)) if !keys.is_empty()=>keys.keys().filter(|k|!k.is_empty()).cloned().collect(),
        Some(v) if truthy(Some(v))=>vec![],  // a number or true: Python could not iterate it
        _=>{
            let night=meta.get("night").filter(|n|truthy(Some(n))).map(str_of).unwrap_or(observed);
            if night.is_empty() { vec![] } else { vec![night] }
        },
    };
    let created=meta.get("created").filter(|c|truthy(Some(c))).map(str_of).unwrap_or_else(||mtime_iso(mtime));
    let tag=meta.get("tag").cloned().unwrap_or(Value::Null);
    let tag_key=if truthy(Some(&tag)) { dumps(&tag) } else { String::new() };
    let mut info=Vec::new();
    for (at,key) in INFO.into_iter().enumerate() {
        let values:Vec<&Value>=match meta.get(key) { None=>vec![], Some(Value::Array(items))=>items.iter().collect(), Some(v)=>vec![v] };
        for v in values { if truthy(Some(v)) { info.push((at,str_of(v))); } }
    }
    Contribution{ frames,exposure,size,stack:meta.get("kind").and_then(Value::as_str)==Some("stack"),
        frames_unknown:meta.get("framesKnown")==Some(&Value::Bool(false)),
        incomplete:truthy(meta.get("missingFields")) || truthy(meta.get("indexProblem")),
        dates,created,tag_key,tag,info }
}

fn accumulate(group:&mut Group,c:&Contribution) {
    group.files+=1;
    group.frames+=c.frames;
    group.bytes+=c.size;
    group.stacks+=i64::from(c.stack);
    if let Some(e)=c.exposure.filter(|e|*e>0.0) { group.exposure+=e; group.exposure_float=true; }
    group.exposure_unknown+=i64::from(c.exposure.is_none());
    group.frames_unknown+=i64::from(c.frames_unknown);
    group.metadata_incomplete+=i64::from(c.incomplete);
    if c.exposure.is_some() { group.known_exposure_frames+=c.frames; }
    for stamp in &c.dates { keep_min(&mut group.first,stamp); keep_max(&mut group.last,stamp); }
    keep_max(&mut group.created,&c.created);
    if !group.tag_keys.contains(&c.tag_key) { group.tag_keys.push(c.tag_key.clone()); }
    group.tag=c.tag.clone();
    for (at,value) in &c.info { if !group.info[*at].contains(value) { group.info[*at].insert(value.clone()); } }
}

fn group_value(g:&Group)->Value {
    // Python's sum starts at the int 0 and max(0, x) keeps that int until a positive exposure comes.
    let exposure=if g.exposure_float { json!(g.exposure) } else { json!(0) };
    json!({
        "files":g.files,"frames":g.frames,"exposure":exposure,"bytes":g.bytes,"exposureUnknown":g.exposure_unknown,
        "framesUnknown":g.frames_unknown,"metadataIncomplete":g.metadata_incomplete,"stacks":g.stacks,
        "knownExposureFrames":g.known_exposure_frames,"firstObservation":g.first,"lastObservation":g.last,"created":g.created,
        // The keys in Python's order (INFO), the values sorted and joined. setdefault in browse.py: every key is there after the first row, also with no value.
        "info":INFO.iter().zip(&g.info).filter(|_|g.files>0).map(|(k,v)|(k.to_string(),json!(v.iter().cloned().collect::<Vec<_>>().join(", ")))).collect::<Map<String,Value>>(),
        "tagKeys":g.tag_keys.iter().map(|k|(k.clone(),json!(1))).collect::<Map<String,Value>>(),
        "tag":g.tag,
    })
}

/// Some rows as Python gets them, and what the totals need of each: relative, size, mtime, where its meta is in `text`.
struct Packet { text:String, rows:Vec<(String,i64,i64,Range<usize>)> }

/// The slim rows of Catalog.query, from one snapshot, `size` at a time.
fn read(db:&Connection,archive:&str,size:usize,mut send:impl FnMut(Packet)->Result<(),String>)->Result<(),String> {
    let tx=db.unchecked_transaction().map_err(|e|e.to_string())?;
    let mut statement=tx.prepare("SELECT f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,json_remove(f.meta,'$.headers','$.sourceFiles'),f.deleted,d.decision
        FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.deleted=0 AND f.archive=? ORDER BY f.relative").map_err(|e|e.to_string())?;
    let mut found=statement.query([archive]).map_err(|e|e.to_string())?;
    let column=|v:ValueRef|match v {
        ValueRef::Null | ValueRef::Blob(_)=>Value::Null,
        ValueRef::Integer(i)=>json!(i),
        ValueRef::Real(f)=>json!(f),
        ValueRef::Text(t)=>json!(String::from_utf8_lossy(t)),
    };
    // A packet is written as text: meta goes in as SQLite gives it (valid JSON, which Python reads
    // the same way Catalog.query does), so it is not built and serialized again.
    let mut packet=Packet{text:String::new(),rows:Vec::new()};
    loop {
        let row=found.next().map_err(|e|e.to_string())?;
        if packet.rows.len()==size || row.is_none() && !packet.rows.is_empty() {
            packet.text.push_str("]}");
            send(std::mem::replace(&mut packet,Packet{text:String::with_capacity(size*1200),rows:Vec::with_capacity(size)}))?;
        }
        let Some(row)=row else { return Ok(()) };
        let text=&mut packet.text;
        text.push_str(if packet.rows.is_empty() { "{\"rows\":[{" } else { ",{" });
        let mut meta=0..0;
        for (i,name) in ["id","archive","relative","size","mtime","added","fingerprint","meta","deleted","decision"].into_iter().enumerate() {
            if i>0 { text.push(','); }
            text.push('"'); text.push_str(name); text.push_str("\":");
            let value=row.get_ref(i).map_err(|e|e.to_string())?;
            let start=text.len();
            if i==7 { text.push_str(value.as_str().map_err(|e|e.to_string())?); meta=start..text.len(); }
            else { text.push_str(&column(value).to_string()); }
        }
        text.push('}');
        let number=|i|row.get::<_,Option<i64>>(i).map(Option::unwrap_or_default).map_err(|e|e.to_string());
        packet.rows.push((row.get(2).map_err(|e|e.to_string())?,number(3)?,number(4)?,meta));
    }
}

/// The totals of every folder and its direct children.
#[derive(Default)]
struct Folders(HashMap<String,(Group,BTreeSet<String>)>);
impl Folders {
    fn new()->Self { Self(HashMap::from([(String::new(),Default::default())])) }  // the archive itself is there also when it is empty

    fn add(&mut self,packet:&Packet)->Result<(),String> {
        for (relative,size,mtime,meta) in &packet.rows {
            let meta=serde_json::from_str(&packet.text[meta.clone()]).map_err(|e|format!("{relative}: {e}"))?;
            self.add_row(relative,&contribution(&meta,*size,*mtime));
        }
        Ok(())
    }

    fn add_row(&mut self,relative:&str,row:&Contribution) {
        let mut parent="";
        for end in relative.match_indices('/').map(|(at,_)|at).chain([relative.len()]) {
            let child=&relative[..end];
            if !self.0.contains_key(parent) { self.0.insert(parent.to_string(),Default::default()); }
            let (group,children)=self.0.get_mut(parent).unwrap();
            accumulate(group,row);
            if !children.contains(child) { children.insert(child.to_string()); }
            parent=child;
        }
    }
}

/// {"op":"browse","archive"} -> {"rows":[...]} packets (meta as an object), then {"groups":{folder: totals},"children":{folder:[...]}}.
pub(crate) fn browse(db:&mut Connection,req:&Value,reply:Reply)->Result<(),String> {
    let archive=req["archive"].as_str().ok_or("Missing archive")?;
    let many=db.query_row("SELECT count(*)>? FROM files WHERE deleted=0 AND archive=?",(MANY,archive),|row|row.get(0)).map_err(|e|e.to_string())?;
    let folders=if many { together(db,archive,reply) } else { alone(db,archive,reply) }?;
    let (mut groups,mut children)=(Map::new(),Map::new());
    for (folder,(group,names)) in folders.0 {
        if group.files>0 { children.insert(folder.clone(),json!(names)); }
        groups.insert(folder,group_value(&group));
    }
    deliver(&json!({"groups":groups,"children":children}),reply)
}

fn give(text:&str,reply:Reply)->Result<(),String> {
    if reply(text.as_ptr(),text.len())==0 { Err("cancelled".into()) } else { Ok(()) }
}

fn alone(db:&Connection,archive:&str,reply:Reply)->Result<Folders,String> {
    let mut folders=Folders::new();
    read(db,archive,2000,|packet|{ folders.add(&packet)?; give(&packet.text,reply) })?;
    Ok(folders)
}

fn together(db:&mut Connection,archive:&str,reply:Reply)->Result<Folders,String> {
    std::thread::scope(|scope|{
        let (send,rows)=mpsc::sync_channel::<Packet>(4);
        let (pass,added)=mpsc::sync_channel(4);
        let reading=scope.spawn(move||read(db,archive,100,|packet|send.send(packet).map_err(|_|"cancelled".into())));
        let adding=scope.spawn(move||{
            let mut folders=Folders::new();
            for packet in rows {
                folders.add(&packet)?;
                pass.send(packet.text).map_err(|_|"cancelled")?;
            }
            Ok::<_,String>(folders)
        });
        for text in added {  // when one of the three stops, its channel closes and the others stop too
            give(&text,reply)?;
            std::thread::sleep(Duration::from_millis(1));  // Python does one thing at a time: without a pause its window would not get a turn
        }
        let folders=adding.join().unwrap()?;
        reading.join().unwrap()?;
        Ok(folders)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    thread_local! { static ROWS:RefCell<Vec<Value>>=const { RefCell::new(Vec::new()) }; }
    extern "C" fn collect(ptr:*const u8,len:usize)->u8 {
        let packet:Value=serde_json::from_slice(unsafe { std::slice::from_raw_parts(ptr,len) }).unwrap();
        ROWS.with(|r|r.borrow_mut().extend(packet["rows"].as_array().unwrap().clone()));
        1
    }
    extern "C" fn nobody(_:*const u8,_:usize)->u8 { 0 }

    fn archive(broken:bool)->Connection {
        let db=Connection::open_in_memory().unwrap();
        db.execute_batch("CREATE TABLE files(id,archive,relative,size,mtime,added,fingerprint,meta,deleted);CREATE TABLE decisions(file,decision);").unwrap();
        for i in 0..2345 {
            let meta=if broken && i==1700 { "[]".into() } else { json!({"object":format!("M{}",i%7),"night":format!("2026-10-{:02}",1+i%28),"totalExposure":i%3*10,"headers":{"A":1}}).to_string() };
            db.execute("INSERT INTO files VALUES(?1,'a',?2,?1,5,1.5,NULL,?3,0)",(i,format!("S50/M{}/{i:05}.fit",i%7),meta)).unwrap();
        }
        db
    }

    #[test]
    fn a_big_archive_is_read_like_a_small_one() {
        let mut db=archive(false);
        let take=|folders:Folders|(ROWS.with(|r|r.borrow_mut().split_off(0)),folders.0.into_iter().map(|(k,(g,names))|(k,(group_value(&g),names))).collect::<HashMap<_,_>>());
        let small=take(alone(&db,"a",collect).unwrap());
        assert_eq!((small.0.len(),small.1.len()),(2345,9));
        assert!(small==take(together(&mut db,"a",collect).unwrap()));
    }

    #[test]
    fn both_ways_end_when_a_row_is_broken_or_nobody_listens() {
        let mut db=archive(true);
        let why=alone(&db,"a",collect).err().unwrap();
        assert!(why.starts_with("S50/"),"{why}");
        assert_eq!(together(&mut db,"a",collect).err(),Some(why));
        assert_eq!(alone(&db,"a",nobody).err().as_deref(),Some("cancelled"));
        assert_eq!(together(&mut db,"a",nobody).err().as_deref(),Some("cancelled"));
    }
}
