//! Work on files on several threads: metadata, SHA-256 and the indexing of a scan. Answers go to
//! Python from the calling thread only (Python's callbacks are never called from a worker), and
//! the calling thread asks `poll` whether to go on; the workers see a stop flag.
use rusqlite::{Connection,params};
use serde_json::{Map,Value,json};
use sha2::{Digest,Sha256};
use std::io::Read;
use std::sync::atomic::{AtomicBool,AtomicUsize,Ordering};
use std::sync::mpsc;
use std::time::{Duration,Instant,SystemTime,UNIX_EPOCH};
use crate::{Poll,Reply,deliver,meta,pyfmt,store};

const CHUNK:usize=4*1024*1024;

/// Runs `job` for 0..count on `workers` threads; `done` gets each result on the calling thread,
/// in the order they finish. Stops ("cancelled") when `poll` says so or `done` fails.
pub(crate) fn parallel<T:Send>(count:usize,workers:usize,poll:Poll,stop:&AtomicBool,
        job:impl Fn(usize)->T+Sync,mut done:impl FnMut(usize,T)->Result<(),String>)->Result<(),String> {
    if count==0 { return Ok(()); }
    let next=AtomicUsize::new(0);
    let (send,results)=mpsc::channel::<(usize,T)>();
    std::thread::scope(|scope|{
        for _ in 0..workers.clamp(1,64).min(count) {
            let send=send.clone();
            let (next,job)=(&next,&job);
            scope.spawn(move||{
                loop {
                    if stop.load(Ordering::Relaxed) { break; }
                    let i=next.fetch_add(1,Ordering::Relaxed);
                    if i>=count { break; }
                    if send.send((i,job(i))).is_err() { break; }
                }
            });
        }
        drop(send);
        let mut outcome=Ok(());
        loop {
            if poll()==0 { outcome=Err("cancelled".into()); break; }
            match results.recv_timeout(Duration::from_millis(100)) {
                Ok((i,value))=>if let Err(error)=done(i,value) { outcome=Err(error); break; },
                Err(mpsc::RecvTimeoutError::Timeout)=>continue,
                Err(mpsc::RecvTimeoutError::Disconnected)=>break,
            }
        }
        stop.store(true,Ordering::Relaxed);
        // Cancelled: the workers stop after their current file, and what they finished still
        // reaches `done` (a cancelled scan records every file it has read).
        if matches!(&outcome,Err(e) if e=="cancelled") {
            while let Ok((i,value))=results.recv() { if done(i,value).is_err() { break; } }
        }
        outcome
    })
}

/// SHA-256 of a file in 4 MB parts; stops between parts when `stop` is set.
pub(crate) fn sha256(path:&str,stop:&AtomicBool)->Result<String,String> {
    let mut file=std::fs::File::open(path).map_err(|e|e.to_string())?;
    let mut hash=Sha256::new();
    let mut buffer=vec![0u8;CHUNK];
    loop {
        if stop.load(Ordering::Relaxed) { return Err("cancelled".into()); }
        let n=file.read(&mut buffer).map_err(|e|e.to_string())?;
        if n==0 { break; }
        hash.update(&buffer[..n]);
    }
    Ok(hash.finalize().iter().map(|b|format!("{b:02x}")).collect())
}

fn paths(req:&Value)->Result<Vec<String>,String> {
    req["paths"].as_array().ok_or("Missing paths")?.iter()
        .map(|p|p.as_str().map(str::to_string).ok_or_else(||"Invalid path".to_string())).collect()
}

pub(crate) fn workers(req:&Value)->usize { req["workers"].as_u64().unwrap_or(1) as usize }

/// Sends results in packets of up to 256 or every 100 ms, whichever comes first.
pub(crate) struct Packets { reply:Reply, items:Vec<Value>, sent:Instant }

impl Packets {
    pub(crate) fn new(reply:Reply)->Packets { Packets{reply,items:Vec::new(),sent:Instant::now()} }
    pub(crate) fn push(&mut self,item:Value)->Result<(),String> {
        self.items.push(item);
        if self.items.len()>=256 || self.sent.elapsed()>=Duration::from_millis(100) { self.flush()?; }
        Ok(())
    }
    pub(crate) fn flush(&mut self)->Result<(),String> {
        if !self.items.is_empty() { deliver(&json!({"results":std::mem::take(&mut self.items)}),self.reply)?; }
        self.sent=Instant::now();
        Ok(())
    }
}

/// {"op":"metadata","paths":[...],"workers":n} -> {"results":[{"index","meta"}|{"index","error"}]}
pub(crate) fn metadata_op(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let paths=paths(req)?;
    let stop=AtomicBool::new(false);
    let mut out=Packets::new(reply);
    parallel(paths.len(),workers(req),poll,&stop,|i|meta::metadata(&paths[i]),|i,result|out.push(match result {
        Ok(meta)=>json!({"index":i,"meta":meta}),
        Err(error)=>json!({"index":i,"error":error}),
    }))?;
    out.flush()
}

/// {"op":"hash","paths":[...],"workers":n} -> {"results":[{"index","sha256"}|{"index","error"}]}
pub(crate) fn hash_op(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let paths=paths(req)?;
    let stop=AtomicBool::new(false);
    let mut out=Packets::new(reply);
    parallel(paths.len(),workers(req),poll,&stop,|i|sha256(&paths[i],&stop),|i,result|match result {
        Ok(hash)=>out.push(json!({"index":i,"sha256":hash})),
        Err(error) if error=="cancelled"=>Err(error),
        Err(error)=>out.push(json!({"index":i,"error":error})),
    })?;
    out.flush()
}

/// A new record id like uuid.uuid4().hex, from the system's random source.
pub(crate) fn new_id()->Result<String,String> {
    let mut bytes=[0u8;16];
    getrandom::getrandom(&mut bytes).map_err(|e|e.to_string())?;
    bytes[6]=(bytes[6]&0x0f)|0x40;
    bytes[8]=(bytes[8]&0x3f)|0x80;
    Ok(bytes.iter().map(|b|format!("{b:02x}")).collect())
}

extern "C" fn ignore(_:*const u8,_:usize)->u8 { 1 }

fn now()->f64 { SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0,|d|d.as_secs_f64()) }

/// The rule of put_many in catalog.py for an archive of stacks: a frame is recorded as a stack.
fn as_stack(meta:&mut Map<String,Value>) {
    if meta.get("kind").and_then(Value::as_str)!=Some("frame") { return; }
    let known=pyfmt::truthy(meta.get("frameCountRecorded"));
    meta.insert("kind".into(),json!("stack"));
    meta.insert("framesKnown".into(),json!(known));
    let headers=meta.get("headers").and_then(Value::as_object);
    let total=["TOTEXP","TOTALEXP","EXPTOT","TEXPTIME"].iter().any(|k|pyfmt::finite(headers.and_then(|h|h.get(*k))).is_some());
    if !known && !total { meta.insert("totalExposure".into(),Value::Null); }
}

struct Pending { path:String, relative:String, item:Value }

/// A problem of one file: recorded in its row (indexProblem), as FrameWriter.problem does.
fn problem(db:&Connection,archive:&str,file:&Pending,error:&str,problems:&mut Vec<Value>)->Result<(),String> {
    problems.push(json!({"path":file.path,"problem":error}));
    db.execute("UPDATE files SET meta=json_set(meta,'$.indexProblem',?) WHERE archive=? AND relative=? AND json_valid(meta)",
        params![error,archive,file.relative]).map_err(|e|e.to_string())?;
    Ok(())
}

/// Writes a batch in one transaction; a failing batch again file by file (FrameWriter.flush).
fn write(db:&mut Connection,archive:&str,batch:&mut Vec<Pending>,problems:&mut Vec<Value>)->Result<(),String> {
    if batch.is_empty() { return Ok(()); }
    let items:Vec<Value>=batch.iter().map(|p|p.item.clone()).collect();
    if store::put_with(db,archive,&items,ignore).is_err() {
        for file in batch.iter() {
            if let Err(error)=store::put_with(db,archive,std::slice::from_ref(&file.item),ignore) {
                problem(db,archive,file,&error,problems)?;
            }
        }
    }
    batch.clear();
    Ok(())
}

/// The reading and recording of a scan's changed files (the loop of Catalog.scan with its
/// FrameWriter): {"op":"index","archive","stacks","workers","items":[{"path","relative","added"?,"location"?}]}.
/// Files are read on `workers` threads and written up to 1000 at a time or every 10 s; a file
/// that cannot be read or written gets an indexProblem. Answers {"done": n, "problems": [...]}
/// about every 200 ms. When stopped, the files already read are written first.
pub(crate) fn index(writer:&std::sync::Mutex<Connection>,req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let archive=req["archive"].as_str().ok_or("Missing archive")?;
    let stacks=req["stacks"].as_bool().unwrap_or(false);
    let reference=req["reference"].as_bool().unwrap_or(false);
    let files=req["items"].as_array().ok_or("Missing items")?;
    let lock=||writer.lock().unwrap_or_else(|p|p.into_inner());
    let stop=AtomicBool::new(false);
    let (mut batch,mut problems,mut done)=(Vec::<Pending>::new(),Vec::<Value>::new(),0usize);
    let (mut written,mut told)=(Instant::now(),Instant::now());
    let mut tell=|done:usize,problems:&mut Vec<Value>,force:bool|->Result<(),String> {
        if force || told.elapsed()>=Duration::from_millis(200) || problems.len()>=256 {
            deliver(&json!({"done":done,"problems":std::mem::take(problems)}),reply)?;
            told=Instant::now();
        }
        Ok(())
    };
    let outcome=parallel(files.len(),workers(req),poll,&stop,|i|{
        let path=files[i]["path"].as_str().unwrap_or("");
        let added=files[i]["added"].as_f64();
        meta::metadata(path).and_then(|meta|{
            // The date added of a new record: the listing's creation time, else the file's own.
            let added=match added { Some(a) if a!=0.0=>a, _=>std::fs::metadata(path).map_err(|e|e.to_string())?
                .created().ok().and_then(|t|t.duration_since(UNIX_EPOCH).ok()).map_or_else(now,|d|d.as_secs_f64()) };
            Ok((meta,added))
        })
    },|i,result|{
        done+=1;
        let path=files[i]["path"].as_str().unwrap_or("").to_string();
        let relative=files[i]["relative"].as_str().ok_or("Missing relative path")?.to_string();
        match result {
            Ok((mut meta,added))=>{
                if stacks { as_stack(&mut meta); }
                if let Some(location)=files[i]["location"].as_str() { meta.entry("location").or_insert(json!(location)); }
                let item=json!({"relative":relative,"path":path,"meta":meta,"added":added,"fingerprint":null,"reference":reference,"id":new_id()?});
                batch.push(Pending{path,relative,item});
            },
            Err(error)=>{
                let file=Pending{path,relative,item:Value::Null};
                problem(&lock(),archive,&file,&error,&mut problems)?;
            },
        }
        if batch.len()>=1000 || written.elapsed()>=Duration::from_secs(10) {
            write(&mut lock(),archive,&mut batch,&mut problems)?;
            written=Instant::now();
        }
        tell(done,&mut problems,false)
    });
    // Files already read are kept when the scan is cancelled.
    write(&mut lock(),archive,&mut batch,&mut problems)?;
    let told_last=tell(done,&mut problems,true);
    outcome?;
    told_last
}
