//! The browse index of one archive (BrowseIndex.get of Backend/Archive/browse.py): its active
//! records and, for every folder, the totals of the files under it and its direct children.
//! Rows and totals come from one read snapshot. `accumulate` follows browse.py rule for rule;
//! Tools/check_browse.py compares the two.
use rusqlite::Connection;
use serde_json::{Map,Value,json};
use std::collections::{BTreeMap,BTreeSet,HashMap};
use crate::{Reply,deliver,isodate,pyfmt};
use pyfmt::{finite,str_of,truthy};

#[derive(Default)]
struct Group {
    files:i64, frames:i64, exposure:f64, exposure_float:bool, bytes:i64, exposure_unknown:i64, frames_unknown:i64,
    metadata_incomplete:i64, stacks:i64, known_exposure_frames:i64,
    first:Option<String>, last:Option<String>, created:Option<String>,
    info:BTreeMap<&'static str,BTreeSet<String>>, tag_keys:Vec<String>, tag:Value,  // tag keys in the order first seen, as Python's dict
}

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
                      dates:Vec<String>, created:String, tag_key:String, tag:Value, info:Vec<(&'static str,String)> }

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
    for key in INFO {
        let values:Vec<&Value>=match meta.get(key) { None=>vec![], Some(Value::Array(items))=>items.iter().collect(), Some(v)=>vec![v] };
        for v in values { if truthy(Some(v)) { info.push((key,str_of(v))); } }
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
    // setdefault in browse.py: every key is there after the first row, also with no value.
    for key in INFO { group.info.entry(key).or_default(); }
    for (key,value) in &c.info { group.info.entry(key).or_default().insert(value.clone()); }
}

fn group_value(g:&Group)->Value {
    // Python's sum starts at the int 0 and max(0, x) keeps that int until a positive exposure comes.
    let exposure=if g.exposure_float { json!(g.exposure) } else { json!(0) };
    json!({
        "files":g.files,"frames":g.frames,"exposure":exposure,"bytes":g.bytes,"exposureUnknown":g.exposure_unknown,
        "framesUnknown":g.frames_unknown,"metadataIncomplete":g.metadata_incomplete,"stacks":g.stacks,
        "knownExposureFrames":g.known_exposure_frames,"firstObservation":g.first,"lastObservation":g.last,"created":g.created,
        // The keys in Python's order (INFO), the values sorted and joined.
        "info":INFO.iter().filter_map(|k|g.info.get(k).map(|v|(k.to_string(),json!(v.iter().cloned().collect::<Vec<_>>().join(", "))))).collect::<Map<String,Value>>(),
        "tagKeys":g.tag_keys.iter().map(|k|(k.clone(),json!(1))).collect::<Map<String,Value>>(),
        "tag":g.tag,
    })
}

/// {"op":"browse","archive","exclude":[shared archive ids]} -> {"rows":[...]} packets (the slim
/// rows of Catalog.query, meta as an object), then {"groups":{folder: totals},"children":{folder:[...]}}.
pub(crate) fn browse(db:&Connection,req:&Value,reply:Reply)->Result<(),String> {
    let archive=req["archive"].as_str().ok_or("Missing archive")?;
    let tx=db.unchecked_transaction().map_err(|e|e.to_string())?;  // one snapshot for rows and totals
    let mut statement=tx.prepare("SELECT f.id,f.archive,f.relative,f.size,f.mtime,f.added,f.fingerprint,json_remove(f.meta,'$.headers','$.sourceFiles'),f.deleted,d.decision
        FROM files f LEFT JOIN decisions d ON d.file=f.id WHERE f.deleted=0 AND f.archive=? ORDER BY f.relative").map_err(|e|e.to_string())?;
    let mut rows=statement.query([archive]).map_err(|e|e.to_string())?;
    let mut groups:HashMap<String,Group>=HashMap::new();
    groups.insert(String::new(),Group::default());
    let mut children:HashMap<String,BTreeSet<String>>=HashMap::new();
    let column=|v:rusqlite::types::ValueRef|->Value { match v {
        rusqlite::types::ValueRef::Null=>Value::Null,
        rusqlite::types::ValueRef::Integer(i)=>json!(i),
        rusqlite::types::ValueRef::Real(f)=>json!(f),
        rusqlite::types::ValueRef::Text(t)=>json!(String::from_utf8_lossy(t)),
        rusqlite::types::ValueRef::Blob(_)=>Value::Null,
    }};
    // A packet is written as text: meta goes in as SQLite gives it (valid JSON, which Python reads
    // the same way Catalog.query does), so it is not built and serialized again.
    let mut packet=String::with_capacity(1<<20);
    let mut count=0usize;
    let send=|packet:&mut String|->Result<(),String> {
        packet.push_str("]}");
        let bytes=std::mem::take(packet).into_bytes();
        if reply(bytes.as_ptr(),bytes.len())==0 { return Err("cancelled".into()); }
        Ok(())
    };
    while let Some(row)=rows.next().map_err(|e|e.to_string())? {
        let relative:String=row.get(2).map_err(|e|e.to_string())?;
        let size:i64=row.get::<_,Option<i64>>(3).map_err(|e|e.to_string())?.unwrap_or(0);
        let mtime:i64=row.get::<_,Option<i64>>(4).map_err(|e|e.to_string())?.unwrap_or(0);
        let text:String=row.get(7).map_err(|e|e.to_string())?;
        let meta:Map<String,Value>=serde_json::from_str(&text).map_err(|e|format!("{relative}: {e}"))?;
        let c=contribution(&meta,size,mtime);
        drop(meta);
        let parts:Vec<&str>=relative.split('/').collect();
        let mut parents=vec![String::new()];
        for i in 1..parts.len() { parents.push(parts[..i].join("/")); }
        for parent in &parents {
            accumulate(groups.entry(parent.clone()).or_default(),&c);
            let tail=if parent.is_empty() { relative.as_str() } else { &relative[parent.len()+1..] };
            let child=if parent.is_empty() { tail.split('/').next().unwrap_or("").to_string() } else { format!("{parent}/{}",tail.split('/').next().unwrap_or("")) };
            children.entry(parent.clone()).or_default().insert(child);
        }
        packet.push_str(if count==0 { "{\"rows\":[{" } else { ",{" });
        for (i,name) in ["id","archive","relative","size","mtime","added","fingerprint","meta","deleted","decision"].into_iter().enumerate() {
            if i>0 { packet.push(','); }
            packet.push('"'); packet.push_str(name); packet.push_str("\":");
            if i==7 { packet.push_str(&text); continue; }
            let value=column(row.get_ref(i).map_err(|e|e.to_string())?);
            packet.push_str(&serde_json::to_string(&value).map_err(|e|e.to_string())?);
        }
        packet.push('}');
        count+=1;
        if count==2000 { send(&mut packet)?; count=0; }
    }
    if count>0 { send(&mut packet)?; }
    drop(rows);
    drop(statement);
    tx.finish().map_err(|e|e.to_string())?;
    deliver(&json!({
        "groups":groups.iter().map(|(k,g)|(k.clone(),group_value(g))).collect::<Map<String,Value>>(),
        "children":children.into_iter().map(|(k,v)|(k,json!(v.into_iter().collect::<Vec<_>>()))).collect::<Map<String,Value>>(),
    }),reply)
}
