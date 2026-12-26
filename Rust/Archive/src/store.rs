//! Writing indexed frames into the catalogue, many in one transaction.
use rusqlite::{Connection,OptionalExtension,TransactionBehavior,params};
use serde_json::{Map,Value,json};
use std::time::Duration;
use crate::{Reply,deliver};

/// Kept from the previous record while the file itself (size and time) did not change.
const CARRIED:[&str;8]=["sourceFiles","sourceNights","provenanceOverride","sourceStackCount","telescopes","sourceStacks","combination","processing"];

fn truthy(value:Option<&Value>)->bool {
    match value {
        None|Some(Value::Null)=>false,
        Some(Value::Bool(v))=>*v,
        Some(Value::Number(v))=>v.as_f64().is_some_and(|n|n!=0.0),
        Some(Value::String(v))=>!v.is_empty(),
        Some(Value::Array(v))=>!v.is_empty(),
        Some(Value::Object(v))=>!v.is_empty(),
    }
}

fn finite(value:Option<&Value>)->Option<f64> {
    match value? {
        Value::Number(v)=>v.as_f64(),
        Value::Bool(v)=>Some(f64::from(u8::from(*v))),
        Value::String(v)=>v.trim().parse().ok(),
        _=>None,
    }.filter(|n:&f64|n.is_finite())
}

/// Same rules as missing_fields in Backend/Fits/images.py.
fn missing_fields(meta:&Map<String,Value>)->Value {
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

struct Previous { id:String, added:Option<f64>, size:Option<i64>, mtime:Option<i64>, meta:String }

fn merge(meta:&mut Map<String,Value>,previous:Option<&Previous>,reference:bool)->Result<(),String> {
    let old=|p:&Previous|serde_json::from_str::<Map<String,Value>>(&p.meta).map_err(|e|e.to_string());
    // Reference archives keep import choices in the database instead of a companion file.
    let mut context=meta.get("importContext").filter(|v|!v.is_null()).cloned();
    if let (None,true,Some(p))=(&context,reference,previous) {
        context=old(p)?.get("importContext").filter(|v|!v.is_null()).cloned();
    }
    if truthy(context.as_ref()) {
        meta.insert("importContext".into(),context.clone().unwrap_or_default());
        if let Some(Value::Object(fields))=context { meta.extend(fields); }
    }
    let same=|key:&str,stored:Option<i64>|meta.get(key).and_then(Value::as_i64)==stored;
    if let Some(p)=previous.filter(|p|same("size",p.size) && same("mtime",p.mtime)) {
        for (key,value) in old(p)?.into_iter().filter(|(k,_)|CARRIED.contains(&k.as_str())) {
            meta.entry(key).or_insert(value);
        }
    }
    if let Some(Value::Object(fields))=meta.get("provenanceOverride").cloned() {
        let frames=fields.contains_key("frames");
        meta.extend(fields);
        if frames { meta.insert("framesKnown".into(),Value::Bool(true)); }
    }
    let missing=missing_fields(meta);
    meta.insert("missingFields".into(),missing);
    Ok(())
}

fn sql_err(error:rusqlite::Error)->String { error.to_string() }

/// DRAIN_SEARCH of Backend/Foundation/runtime.py (written there by Tools/export_schema.py).
const DRAIN_SEARCH:&str=include_str!("../../Storage/schema/drain_search.sql");

/// Brings the search index up to date with the records queued by the catalogue's triggers, in
/// bulk, inside the caller's transaction (see DRAIN_SEARCH in runtime.py for why).
pub(crate) fn drain_search(db:&Connection)->Result<(),String> {
    let queued=db.query_row("SELECT 1 FROM file_search_pending LIMIT 1",[],|_|Ok(())).optional();
    match queued {
        Ok(Some(()))=>db.execute_batch(DRAIN_SEARCH).map_err(sql_err),
        Ok(None)=>Ok(()),
        // A catalogue from before the queue (schema step 14) keeps its index through its own triggers.
        Err(rusqlite::Error::SqliteFailure(_,Some(message))) if message.contains("no such table")=>Ok(()),
        Err(error)=>Err(sql_err(error)),
    }
}

/// Archive id and 1..=5000 items of a write request.
pub(crate) fn items(req:&Value)->Result<(&str,&Vec<Value>),String> {
    let archive=req["archive"].as_str().ok_or("Missing archive")?;
    let items=req["items"].as_array().filter(|v|!v.is_empty() && v.len()<=5000).ok_or("Invalid file batch")?;
    Ok((archive,items))
}

/// A writing connection to the catalogue, with the settings every writer uses.
#[allow(dead_code)]  // Storage.dll keeps its own long-lived connection
pub(crate) fn open(path:&str)->Result<Connection,String> {
    let db=Connection::open(path).map_err(sql_err)?;
    db.busy_timeout(Duration::from_secs(30)).map_err(sql_err)?;
    db.pragma_update(None,"foreign_keys",true).map_err(sql_err)?;
    // A verified import must survive a power loss after the journal is retired.
    db.pragma_update(None,"synchronous","FULL").map_err(sql_err)?;
    // The catalogue's triggers make SQLite keep a statement journal for every insert; on disk that
    // is a temporary file each time (measured: 3x slower writes). In memory it costs nothing.
    db.pragma_update(None,"temp_store","MEMORY").map_err(sql_err)?;
    Ok(db)
}

#[allow(dead_code)]
fn batch(req:&Value)->Result<(Connection,&str,&Vec<Value>),String> {
    let path=req["path"].as_str().ok_or("Missing catalogue path")?;
    let (archive,items)=items(req)?;
    Ok((open(path)?,archive,items))
}

/// Insert or update frames of one archive; every item or none is written.
#[allow(dead_code)]
pub(crate) fn put(req:&Value,reply:Reply)->Result<(),String> {
    let (mut db,archive,items)=batch(req)?;
    put_with(&mut db,archive,items,reply)
}

/// [`put`] on a connection the caller already has open.
pub(crate) fn put_with(db:&mut Connection,archive:&str,items:&[Value],reply:Reply)->Result<(),String> {
    let tx=db.transaction_with_behavior(TransactionBehavior::Immediate).map_err(sql_err)?;
    let mut ids=Vec::with_capacity(items.len());
    {
        let mut find=tx.prepare_cached("SELECT id,added,size,mtime,meta,deleted FROM files WHERE archive=? AND relative=?").map_err(sql_err)?;
        let mut write=tx.prepare_cached("INSERT INTO files VALUES(?,?,?,?,?,?,?,?,0) ON CONFLICT(archive,relative) DO UPDATE SET
             size=excluded.size,mtime=excluded.mtime,meta=excluded.meta,deleted=0,
             fingerprint=COALESCE(excluded.fingerprint,files.fingerprint)").map_err(sql_err)?;
        for item in items {
            let relative=item["relative"].as_str().ok_or("Missing relative path")?;
            // A scan's file (its "path" given) that is gone by now, inside this transaction, is not
            // recorded again: moved to the trash after it was read, it must stay deleted.
            if let Some(path)=item["path"].as_str() { if std::fs::symlink_metadata(path).is_err() { continue; } }
            let mut meta=item["meta"].as_object().cloned().ok_or("Missing metadata")?;
            let old=find.query_row(params![archive,relative],|r|Ok((r.get::<_,bool>(5)?,Previous{
                id:r.get(0)?,added:r.get(1)?,size:r.get(2)?,mtime:r.get(3)?,meta:r.get(4)?}))).optional().map_err(sql_err)?;
            // A new occupant of a recycled path must not inherit decisions or project membership.
            let previous=match old {
                Some((true,p))=>{
                    tx.execute("UPDATE files SET relative='.astroarchive-retired/'||id WHERE id=? AND deleted=1",[p.id]).map_err(sql_err)?;
                    None
                }
                Some((false,p))=>Some(p),
                None=>None,
            };
            merge(&mut meta,previous.as_ref(),item["reference"].as_bool().unwrap_or(false))?;
            let id=match &previous { Some(p)=>p.id.clone(), None=>item["id"].as_str().ok_or("Missing new id")?.to_string() };
            let added=previous.as_ref().map_or(item["added"].as_f64(),|p|p.added);
            write.execute(params![id,archive,relative,meta.get("size").and_then(Value::as_i64),meta.get("mtime").and_then(Value::as_i64),
                added,item["fingerprint"].as_str(),serde_json::to_string(&meta).map_err(|e|e.to_string())?]).map_err(sql_err)?;
            ids.push(id);
        }
    }
    drain_search(&tx)?;
    tx.commit().map_err(sql_err)?;
    deliver(&json!({"ids":ids}),reply)
}

/// Insert or update materials (videos, tables, documents) of one archive, like put_asset in catalog.py:
/// a known file keeps its id and date added; metadata-only scans preserve the trusted fingerprint.
#[allow(dead_code)]
pub(crate) fn put_assets(req:&Value,reply:Reply)->Result<(),String> {
    let (mut db,archive,items)=batch(req)?;
    put_assets_with(&mut db,archive,items,reply)
}

/// [`put_assets`] on a connection the caller already has open.
pub(crate) fn put_assets_with(db:&mut Connection,archive:&str,items:&[Value],reply:Reply)->Result<(),String> {
    let tx=db.transaction_with_behavior(TransactionBehavior::Immediate).map_err(sql_err)?;
    let mut ids=Vec::with_capacity(items.len());
    {
        let mut find=tx.prepare_cached("SELECT id,added,deleted FROM assets WHERE archive=? AND relative=?").map_err(sql_err)?;
        let mut write=tx.prepare_cached("INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(archive,relative) DO UPDATE SET
             category=excluded.category,size=excluded.size,mtime=excluded.mtime,meta=excluded.meta,deleted=0,
             fingerprint=COALESCE(excluded.fingerprint,assets.fingerprint)").map_err(sql_err)?;
        for item in items {
            let relative=item["relative"].as_str().ok_or("Missing relative path")?;
            let meta=item["meta"].as_object().ok_or("Missing metadata")?;
            let size=meta.get("size").and_then(Value::as_i64).ok_or("Missing size")?;
            let mtime=meta.get("mtime").and_then(Value::as_i64).ok_or("Missing mtime")?;
            let previous:Option<(String,Option<f64>,bool)>=find.query_row(params![archive,relative],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional().map_err(sql_err)?;
            let (id,added)=match previous {
                Some((id,added,false))=>(id,added),
                other=>{
                    if let Some((id,_,true))=other {
                        tx.execute("UPDATE assets SET relative='.astroarchive-retired/'||id WHERE id=? AND deleted=1",[id]).map_err(sql_err)?;
                    }
                    (item["id"].as_str().ok_or("Missing new id")?.to_string(),item["added"].as_f64())
                }
            };
            let category=meta.get("category").and_then(Value::as_str).unwrap_or("document");
            write.execute(params![id,archive,relative,category,size,mtime,added,item["fingerprint"].as_str(),
                serde_json::to_string(meta).map_err(|e|e.to_string())?]).map_err(sql_err)?;
            ids.push(id);
        }
    }
    drain_search(&tx)?;
    tx.commit().map_err(sql_err)?;
    deliver(&json!({"ids":ids}),reply)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn meta(v:Value)->Map<String,Value> { v.as_object().unwrap().clone() }

    #[test]
    fn merge_follows_the_python_rules() {
        let mut m=meta(json!({"object":"M31","telescope":"Неизвестен телескоп","night":"2026-01-01","size":10,"mtime":5,
            "width":4,"height":0,"totalExposure":"12.5","framesKnown":false,"provenanceOverride":{"frames":3}}));
        let old=Previous{id:"a".into(),added:Some(1.0),size:Some(10),mtime:Some(5),meta:json!({"sourceFiles":["x"],"importContext":{"filter":"L"}}).to_string()};
        merge(&mut m,Some(&old),true).unwrap();
        assert_eq!(m["sourceFiles"],json!(["x"]));
        assert_eq!(m["filter"],json!("L"));
        assert_eq!(m["frames"],json!(3));
        assert_eq!(m["framesKnown"],json!(true));
        assert_eq!(m["missingFields"],json!(["telescope","dimensions"]));
        let mut changed=meta(json!({"size":11,"mtime":5}));
        merge(&mut changed,Some(&old),false).unwrap();
        assert!(!changed.contains_key("sourceFiles") && !changed.contains_key("importContext"));
        assert_eq!(changed["missingFields"],json!(["object","telescope","night","totalExposure","dimensions"]));
    }

    extern "C" fn ignore(_:*const u8,_:usize)->u8 { 1 }

    #[test]
    fn assets_keep_id_added_and_unchanged_fingerprint() {
        let path=std::env::temp_dir().join(format!("astro-rust-assets-{}.sqlite3",std::process::id()));
        let db=Connection::open(&path).unwrap();
        db.execute_batch("CREATE TABLE assets(id TEXT PRIMARY KEY,archive TEXT,relative TEXT,category TEXT,size INTEGER,mtime INTEGER,added REAL,fingerprint TEXT,meta TEXT,deleted INTEGER,UNIQUE(archive,relative));").unwrap();
        let put=|meta:Value,id:&str,added:f64,fingerprint:Value|put_assets(&json!({"path":path,"archive":"a","items":[
            {"relative":"Нощ/v.ser","meta":meta,"id":id,"added":added,"fingerprint":fingerprint}]}),ignore).unwrap();
        put(json!({"category":"video","size":10,"mtime":5}),"first",1.0,json!("h1"));
        put(json!({"category":"video","size":10,"mtime":5}),"second",2.0,Value::Null);
        let row:(String,f64,String,i64)=db.query_row("SELECT id,added,fingerprint,deleted FROM assets",[],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?))).unwrap();
        assert_eq!(row,("first".into(),1.0,"h1".into(),0));
        put(json!({"size":11,"mtime":5}),"third",3.0,Value::Null);
        let row:(String,Option<String>,String)=db.query_row("SELECT category,fingerprint,id FROM assets",[],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).unwrap();
        assert_eq!(row,("document".into(),Some("h1".into()),"first".into()));
        db.execute("UPDATE assets SET deleted=1",[]).unwrap();
        put(json!({"size":11,"mtime":5}),"new",4.0,json!("h2"));
        let live:String=db.query_row("SELECT id FROM assets WHERE deleted=0",[],|r|r.get(0)).unwrap();
        assert_eq!(live,"new");
        let retired:String=db.query_row("SELECT fingerprint FROM assets WHERE id='first' AND deleted=1",[],|r|r.get(0)).unwrap();
        assert_eq!(retired,"h1");
        assert!(put_assets(&json!({"path":path,"archive":"a","items":[{"relative":"x","meta":{}}]}),ignore).is_err());
        drop(db);
        std::fs::remove_file(path).unwrap();
    }
}
