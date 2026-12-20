use serde_json::{Value,json};
use std::collections::HashSet;
use std::fs;
use std::path::{Path,PathBuf};
use std::sync::atomic::{AtomicBool,Ordering};
use std::sync::mpsc;
use std::time::{Duration,UNIX_EPOCH};
use crate::{Poll,Reply,deliver,pool};

enum Found { Files(Vec<Value>), Problem(Value) }

/// One folder: its subfolders go back to the pool, its images and materials to the channel.
fn visit(folder:PathBuf,root:&Path,images:&HashSet<&str>,assets:&HashSet<&str>,stop:&AtomicBool,
         push:&mut dyn FnMut(PathBuf),out:&mpsc::Sender<Found>) {
    let problem=|path:&Path,message:String|{ let _=out.send(Found::Problem(json!({"errorPath":path,"problem":message}))); };
    let iter=match fs::read_dir(&folder) { Ok(iter)=>iter, Err(error)=>return problem(&folder,error.to_string()) };
    let mut rows=Vec::new();
    for (i,item) in iter.enumerate() {
        if i%256==0 && stop.load(Ordering::Relaxed) { return; }
        let entry=match item { Ok(entry)=>entry, Err(error)=>{ problem(&folder,error.to_string()); continue; } };
        let name=entry.file_name();
        let Some(name)=name.to_str() else { problem(&folder,"Invalid Unicode file name".into()); continue; };
        if name.starts_with('.') { continue; }
        let path=entry.path();
        let result=(||->std::io::Result<()>{
            let kind=entry.file_type()?;
            if kind.is_symlink() { return Ok(()); }  // junctions too: never followed
            if kind.is_dir() { push(path.clone()); return Ok(()); }
            if !kind.is_file() { return Ok(()); }
            let lower=name.to_ascii_lowercase();
            if lower.ends_with(".coverage.fits") || lower.ends_with(".astroarchive.json") || lower=="desktop.ini" { return Ok(()); }
            let Some((_,suffix))=lower.rsplit_once('.') else { return Ok(()); };
            let is_image=images.contains(suffix);
            if !is_image && !assets.contains(suffix) { return Ok(()); }
            let info=entry.metadata()?;
            let mtime=match info.modified()?.duration_since(UNIX_EPOCH) {
                Ok(d)=>d.as_nanos() as i128,
                Err(e)=>-(e.duration().as_nanos() as i128),
            };
            // Creation time ("date added" of a new record); None where the system has none.
            let born=info.created().ok().and_then(|t|t.duration_since(UNIX_EPOCH).ok()).map(|d|d.as_secs_f64());
            let relative=path.strip_prefix(root).map_err(std::io::Error::other)?;
            rows.push(json!([relative.to_str().ok_or_else(||std::io::Error::other("Invalid Unicode path"))?.replace('\\',"/"),
                             info.len(),mtime,is_image,born]));
            Ok(())
        })();
        if let Err(error)=result { problem(&path,error.to_string()); }
        if rows.len()==2048 { let _=out.send(Found::Files(std::mem::take(&mut rows))); }
    }
    if !rows.is_empty() { let _=out.send(Found::Files(rows)); }
}

/// Images and materials under the archive folder, read by `workers` threads with work stealing.
/// Packets go to Python from the calling thread only, at most 2048 files each.
pub(crate) fn listing(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let root=Path::new(req["root"].as_str().ok_or("Missing archive path")?);
    let read_extensions=|key:&str|->Result<HashSet<&str>,String>{
        req[key].as_array().ok_or("Missing extension list")?.iter()
            .map(|v|v.as_str().ok_or_else(||"Invalid extension".into())).collect()
    };
    let images=read_extensions("images")?;
    let assets=read_extensions("assets")?;
    let workers=req["workers"].as_u64().unwrap_or(1) as usize;
    let stop=AtomicBool::new(false);
    let (out,found)=mpsc::channel();
    std::thread::scope(|scope|{
        let walker=scope.spawn(||{
            let out=out;  // dropped when the walk ends, which ends the loop below
            pool::run(workers,vec![root.to_path_buf()],&stop,|folder,push|visit(folder,root,&images,&assets,&stop,push,&out))
        });
        let mut packet=Vec::with_capacity(2048);
        let mut outcome=Ok(());
        loop {
            if poll()==0 { outcome=Err("cancelled".to_string()); break; }
            match found.recv_timeout(Duration::from_millis(100)) {
                Ok(Found::Files(rows))=>{
                    packet.extend(rows);
                    if packet.len()>=2048 { outcome=deliver(&json!({"files":packet}),reply); packet.clear(); }
                },
                Ok(Found::Problem(problem))=>outcome=deliver(&problem,reply),
                Err(mpsc::RecvTimeoutError::Timeout)=>continue,
                Err(mpsc::RecvTimeoutError::Disconnected)=>break,
            }
            if outcome.is_err() { break; }
        }
        stop.store(true,Ordering::Relaxed);
        let walked=walker.join().map_err(|_|"Вътрешна грешка при обхождането.".to_string()).and_then(|r|r);
        outcome?;
        walked?;
        if !packet.is_empty() { deliver(&json!({"files":packet}),reply)?; }
        Ok(())
    })
}

// Search areas for lost files (Backend/Archive/locate.py) ------------------------------------------

const HIDDEN:u32=0x2;
const SYSTEM:u32=0x4;
const PLACEHOLDER:u32=0x1000|0x40000|0x400000;  // offline, recall on open, recall on data access: cloud files
const SKIPPED_FOLDERS:[&str;3]=["appdata","$recycle.bin","system volume information"];

#[cfg(windows)]
fn attributes(info:&fs::Metadata)->u32 { std::os::windows::fs::MetadataExt::file_attributes(info) }
#[cfg(not(windows))]
fn attributes(_:&fs::Metadata)->u32 { 0 }

#[derive(Default)]
struct Area { files:Vec<(String,u64)>, placeholders:Vec<u64>, errors:Vec<Value>, complete:bool }

/// One folder of a search area, as _pool in locate.py: hidden and system entries, links,
/// junctions and cloud placeholders are skipped; the sizes of the placeholders are kept.
fn search(folder:PathBuf,recursive:bool,stop:&AtomicBool,push:&mut dyn FnMut(PathBuf),area:&std::sync::Mutex<Area>) {
    let mut local=Area{ complete:true,..Area::default() };
    let failed=|local:&mut Area,path:&Path,error:std::io::Error|{ local.complete=false;local.errors.push(json!({"path":path,"problem":error.to_string()})); };
    match fs::read_dir(&folder) {
        Err(error)=>failed(&mut local,&folder,error),
        Ok(iter)=>for (i,item) in iter.enumerate() {
            if i%256==0 && stop.load(Ordering::Relaxed) { return; }
            let entry=match item { Ok(entry)=>entry, Err(error)=>{ failed(&mut local,&folder,error);continue; } };
            let name=entry.file_name();
            if name.to_string_lossy().starts_with('.') { continue; }
            let Ok(kind)=entry.file_type() else { continue };  // an entry that cannot be classified is not searched
            if kind.is_symlink() { continue; }                    // junctions too
            let info=entry.metadata();
            let flags=info.as_ref().map_or(0,attributes);
            if kind.is_dir() {
                let lower=name.to_string_lossy().to_lowercase();
                if recursive && !SKIPPED_FOLDERS.contains(&lower.as_str()) && flags&(HIDDEN|SYSTEM)==0 { push(entry.path()); }
                continue;
            }
            if flags&PLACEHOLDER!=0 {
                if flags&(HIDDEN|SYSTEM)==0 {
                    match &info { Ok(info)=>local.placeholders.push(info.len()), Err(_)=>local.complete=false }
                }
                continue;
            }
            if flags&(HIDDEN|SYSTEM)!=0 { continue; }
            match info {
                Ok(info)=>match entry.path().into_os_string().into_string() {
                    Ok(path)=>local.files.push((path,info.len())),
                    Err(_)=>failed(&mut local,&entry.path(),std::io::Error::other("Invalid Unicode path")),
                },
                Err(error)=>failed(&mut local,&entry.path(),error),
            }
        }
    }
    let mut all=area.lock().unwrap_or_else(|p|p.into_inner());
    all.complete&=local.complete;all.files.extend(local.files);all.placeholders.extend(local.placeholders);all.errors.extend(local.errors);
}

/// {"folder", "recursive", "workers", "seconds"} → {"files": [[path, size]] sorted by path, "placeholders":
/// [size], "errors": [{"path", "problem"}], "complete", "exhausted"}; "seconds" is what is left of the budget.
pub(crate) fn search_area(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let folder=PathBuf::from(req["folder"].as_str().ok_or("Missing folder")?);
    let recursive=req["recursive"].as_bool().unwrap_or(false);
    let workers=req["workers"].as_u64().unwrap_or(1) as usize;
    let deadline=req["seconds"].as_f64().map(|s|std::time::Instant::now()+Duration::from_secs_f64(s.max(0.0)));
    let stop=AtomicBool::new(false);
    let area=std::sync::Mutex::new(Area{ complete:true,..Area::default() });
    let (mut cancelled,mut exhausted)=(false,false);
    std::thread::scope(|scope|{
        let walker=scope.spawn(||pool::run(workers,vec![folder.clone()],&stop,|f,push|search(f,recursive,&stop,push,&area)));
        while !walker.is_finished() {
            if poll()==0 { cancelled=true; }
            if deadline.is_some_and(|d|std::time::Instant::now()>d) { exhausted=true; }
            if cancelled || exhausted { stop.store(true,Ordering::Relaxed);break; }
            std::thread::sleep(Duration::from_millis(20));
        }
        walker.join().map_err(|_|"Вътрешна грешка при обхождането.".to_string()).and_then(|r|r)
    })?;
    if cancelled || poll()==0 { return Err("cancelled".into()); }
    let mut area=area.into_inner().unwrap_or_else(|p|p.into_inner());
    area.files.sort();area.placeholders.sort_unstable();area.placeholders.dedup();
    deliver(&json!({"files":area.files,"placeholders":area.placeholders,"errors":area.errors,"complete":area.complete,"exhausted":exhausted}),reply)
}
