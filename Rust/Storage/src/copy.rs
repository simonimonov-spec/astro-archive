//! Copying files into an archive (Phase 3, the import): every file is read once, and its SHA-256
//! is computed from the very bytes that are written. The copy goes to a hidden
//! `.astroarchive-<id>.partial` beside its target, is written to the disk (fsync), read back
//! from the disk without the cache and compared, and only then renamed to its name without
//! replacing anything (MoveFileExW without REPLACE_EXISTING). An occupied name gets the next
//! free one, "name (2).fit", as free_name of catalog.py. A failed or stopped copy leaves nothing
//! behind; the source is only read.
use serde_json::{Value,json};
use sha2::{Digest,Sha256};
use std::fs::{File,OpenOptions};
use std::io::{Read,Write};
use std::os::windows::fs::OpenOptionsExt;
use std::path::{Path,PathBuf};
use std::sync::atomic::{AtomicBool,Ordering};
use std::time::UNIX_EPOCH;
use crate::{Poll,Reply,work};

const CHUNK:usize=4*1024*1024;
const ALIGN:usize=4096;
const FILE_FLAG_NO_BUFFERING:u32=0x2000_0000;
const FILE_FLAG_SEQUENTIAL_SCAN:u32=0x0800_0000;
const MOVEFILE_WRITE_THROUGH:u32=0x8;
const ERROR_FILE_EXISTS:i32=80;
const ERROR_ALREADY_EXISTS:i32=183;
const ERROR_DISK_FULL:i32=112;
const ERROR_HANDLE_DISK_FULL:i32=39;

#[link(name="kernel32")]
unsafe extern "system" {
    fn MoveFileExW(from:*const u16,to:*const u16,flags:u32)->i32;
}

fn wide(path:&Path)->Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    path.as_os_str().encode_wide().chain(std::iter::once(0)).collect()
}

/// The message of a failed step, with a plain sentence for a full disk.
fn failure(path:&Path,error:std::io::Error)->String {
    match error.raw_os_error() {
        Some(ERROR_DISK_FULL|ERROR_HANDLE_DISK_FULL)=>format!("Няма място на диска за {}.",path.display()),
        _=>format!("{}: {error}",path.display()),
    }
}

/// Removes the temporary copy unless it was published.
struct Partial { path:PathBuf, kept:bool }
impl Drop for Partial {
    fn drop(&mut self) { if !self.kept { let _=std::fs::remove_file(&self.path); } }
}

fn hex(hash:Sha256)->String { hash.finalize().iter().map(|b|format!("{b:02x}")).collect() }

/// SHA-256 of a file as it is on the disk: read without the system cache where the disk allows it.
fn disk_hash(path:&Path,stop:&AtomicBool)->Result<String,String> {
    let unbuffered=OpenOptions::new().read(true).custom_flags(FILE_FLAG_NO_BUFFERING|FILE_FLAG_SEQUENTIAL_SCAN).open(path);
    let (mut file,aligned)=match unbuffered {
        Ok(file)=>(file,true),
        // Some disks (network, some USB) refuse unbuffered reads: read normally there.
        Err(_)=>(File::open(path).map_err(|e|failure(path,e))?,false),
    };
    let mut raw=vec![0u8;CHUNK+ALIGN];
    let offset=raw.as_ptr().align_offset(ALIGN);
    let buffer=&mut raw[offset..offset+CHUNK];
    let mut hash=Sha256::new();
    loop {
        if stop.load(Ordering::Relaxed) { return Err("cancelled".into()); }
        let n=match file.read(buffer) {
            Ok(n)=>n,
            Err(_) if aligned=>return disk_hash_buffered(path,stop),
            Err(e)=>return Err(failure(path,e)),
        };
        if n==0 { break; }
        hash.update(&buffer[..n]);
    }
    Ok(hex(hash))
}

fn disk_hash_buffered(path:&Path,stop:&AtomicBool)->Result<String,String> {
    let mut file=File::open(path).map_err(|e|failure(path,e))?;
    handle_hash(&mut file,path,stop)
}

pub(crate) fn handle_hash(file:&mut File,path:&Path,stop:&AtomicBool)->Result<String,String> {
    let mut buffer=vec![0u8;CHUNK];
    let mut hash=Sha256::new();
    loop {
        if stop.load(Ordering::Relaxed) { return Err("cancelled".into()); }
        let n=file.read(&mut buffer).map_err(|e|failure(path,e))?;
        if n==0 { break; }
        hash.update(&buffer[..n]);
    }
    Ok(hex(hash))
}

/// The name `target` or, when taken, "stem (2).ext", "stem (3).ext"...: the rename never replaces.
fn publish(temporary:&Path,target:&Path)->Result<PathBuf,String> {
    let mut stem=target.file_stem().map(|s|s.to_string_lossy().into_owned()).unwrap_or_default();
    let mut suffix=target.extension().map(|e|format!(".{}",e.to_string_lossy())).unwrap_or_default();
    if suffix.eq_ignore_ascii_case(".fz") {  // "name.fit.fz" becomes "name (2).fit.fz", as numbered of images.py
        if let Some(at)=stem.rfind('.').filter(|at|["fit","fits","fts"].contains(&stem[at+1..].to_lowercase().as_str())) {
            suffix=format!("{}{suffix}",&stem[at..]);
            stem.truncate(at);
        }
    }
    let mut candidate=target.to_path_buf();
    for number in 2..100_000 {
        if std::fs::symlink_metadata(&candidate).is_err() {
            if unsafe { MoveFileExW(wide(temporary).as_ptr(),wide(&candidate).as_ptr(),MOVEFILE_WRITE_THROUGH) }!=0 {
                return Ok(candidate);
            }
            let error=std::io::Error::last_os_error();
            if !matches!(error.raw_os_error(),Some(ERROR_FILE_EXISTS|ERROR_ALREADY_EXISTS)) { return Err(failure(&candidate,error)); }
        }
        candidate=target.with_file_name(format!("{stem} ({number}){suffix}"));
    }
    Err(format!("{}: няма свободно име.",target.display()))
}

/// `target` lies in `root`, and no folder between them is a link (symlink or junction) to
/// somewhere else: within() of runtime.py, for a target that may not exist yet.
fn inside(root:&Path,target:&Path)->Result<(),String> {
    let outside=||format!("{}: път извън разрешената папка.",target.display());
    let relative=target.strip_prefix(root).map_err(|_|outside())?;
    let parts:Vec<_>=relative.components().collect();
    if parts.is_empty() || parts.iter().any(|c|!matches!(c,std::path::Component::Normal(_))) { return Err(outside()); }
    let mut path=root.to_path_buf();
    for part in &parts[..parts.len()-1] {
        path.push(part);
        match std::fs::symlink_metadata(&path) {
            Ok(info) if info.file_type().is_symlink()=>return Err(format!("{}: връзки към други папки не се следват.",path.display())),
            Ok(info) if !info.is_dir()=>return Err(format!("{}: не е папка.",path.display())),
            _=>{}
        }
    }
    Ok(())
}

fn nanos(time:std::time::SystemTime)->i64 {
    time.duration_since(UNIX_EPOCH).map_or(0,|d|d.as_nanos() as i64)
}

/// One file: copy with its hash, check against `expected` (the hash read before), write to the
/// disk, read back from the disk, publish.
fn copy_one(source:&Path,target:&Path,root:Option<&Path>,expected:Option<&str>,name:&str,verify:bool,stop:&AtomicBool)->Result<Value,String> {
    let info=std::fs::symlink_metadata(source).map_err(|e|failure(source,e))?;
    if info.file_type().is_symlink() || !info.is_file() { return Err(format!("{}: не е обикновен файл.",source.display())); }
    let parent=target.parent().ok_or("Invalid target")?;
    if let Some(root)=root { inside(root,target)?; }
    std::fs::create_dir_all(parent).map_err(|e|failure(parent,e))?;
    if let Some(root)=root { inside(root,target)?; }  // a folder made meanwhile by someone else
    let mut input=OpenOptions::new().read(true).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN).open(source).map_err(|e|failure(source,e))?;
    let temporary=parent.join(format!(".astroarchive-{name}.partial"));
    let mut output=OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(|e|failure(&temporary,e))?;
    let mut partial=Partial{path:temporary.clone(),kept:false};
    // The whole size at once: a full disk shows before any data is written, and the file is in one piece.
    output.set_len(info.len()).map_err(|e|failure(&temporary,e))?;
    let mut buffer=vec![0u8;CHUNK];
    let mut hash=Sha256::new();
    let mut written=0u64;
    loop {
        if stop.load(Ordering::Relaxed) { return Err("cancelled".into()); }
        let n=input.read(&mut buffer).map_err(|e|failure(source,e))?;
        if n==0 { break; }
        hash.update(&buffer[..n]);
        output.write_all(&buffer[..n]).map_err(|e|failure(&temporary,e))?;
        written+=n as u64;
    }
    if written!=info.len() { return Err(format!("{}: файлът се промени по време на копирането.",source.display())); }
    let sha=hex(hash);
    if expected.is_some_and(|e|e!=sha) { return Err(format!("{}: файлът се промени след прочитането му. Не е внесен.",source.display())); }
    // The date of the original, as shutil.copy2.
    let times=std::fs::FileTimes::new()
        .set_modified(info.modified().map_err(|e|failure(source,e))?)
        .set_accessed(info.accessed().map_err(|e|failure(source,e))?);
    output.set_times(times).map_err(|e|failure(&temporary,e))?;
    output.sync_all().map_err(|e|failure(&temporary,e))?;
    drop(output);
    drop(input);
    if verify && disk_hash(&temporary,stop)?!=sha { return Err(format!("{}: копието на диска не съвпада с оригинала.",target.display())); }
    if info.permissions().readonly() {
        std::fs::set_permissions(&temporary,info.permissions()).map_err(|e|failure(&temporary,e))?;
    }
    let published=publish(&temporary,target)?;
    partial.kept=true;
    let stored=std::fs::metadata(&published).map_err(|e|failure(&published,e))?;
    Ok(json!({"target":published,"sha256":sha,"size":stored.len(),"verified":verify,
              "mtime":nanos(stored.modified().map_err(|e|failure(&published,e))?)}))
}

/// {"op":"copy","items":[{"source","target","root"?,"sha256"?}],"workers":n,"verify"?:bool,"journal"?}
/// With "root" the target must lie in it with no link on the way.
/// -> {"results":[{"index","target","sha256","size","mtime"} | {"index","error"}]}.
/// Files are copied on `workers` threads, the largest first. When stopped, the files already
/// published are still answered (the caller records them) before "cancelled".
pub(crate) fn copy_op(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let items=req["items"].as_array().ok_or("Missing items")?;
    let mut order:Vec<usize>=(0..items.len()).collect();
    let size=|i:&usize|std::fs::metadata(items[*i]["source"].as_str().unwrap_or("")).map_or(0,|m|m.len());
    order.sort_by_key(|i|std::cmp::Reverse(size(i)));
    // Without "verify": false the copy is written to the disk and read back before it is published.
    let verify=req["verify"].as_bool()!=Some(false);
    // The temporary copies are named after the journal of the import (Backend/Archive/journal.py),
    // which removes those of a stopped process: .astroarchive-<journal>-<index>.partial.
    let journal=match req["journal"].as_str() {
        Some(j) if !j.is_empty() && j.chars().all(|c|c.is_ascii_alphanumeric())=>j.to_string(),
        Some(_)=>return Err("Invalid journal".into()),
        None=>work::new_id()?,
    };
    let stop=AtomicBool::new(false);
    let mut out=work::Packets::new(reply);
    let outcome=work::parallel(order.len(),work::workers(req),poll,&stop,|n|{
        let item=&items[order[n]];
        match (item["source"].as_str(),item["target"].as_str()) {
            (Some(source),Some(target)) if Path::new(source).is_absolute() && Path::new(target).is_absolute()=>
                copy_one(Path::new(source),Path::new(target),item["root"].as_str().map(Path::new),item["sha256"].as_str(),
                         &format!("{journal}-{}",order[n]),verify,&stop),
            _=>Err("Paths must be absolute".into()),
        }
    },|n,result|match result {
        Ok(mut value)=>{ value["index"]=json!(order[n]); out.push(value) },
        Err(error) if error=="cancelled"=>Ok(()),
        Err(error)=>out.push(json!({"index":order[n],"error":error})),
    });
    out.flush()?;
    outcome
}

/// {"op":"verify","items":[{"path","sha256"}],"workers":n}
/// -> {"results":[{"index","same":bool,"sha256"} | {"index","error"}]}.
/// Reads each file back from the disk without the system cache and compares it with its
/// SHA-256. The caller limits parallelism. Foreground audits and source cleanup
/// must make progress even while unrelated normal-priority disk I/O is active.
pub(crate) fn verify_op(req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
    let items=req["items"].as_array().ok_or("Missing items")?;
    let stop=AtomicBool::new(false);
    let mut out=work::Packets::new(reply);
    let outcome=work::parallel(items.len(),work::workers(req),poll,&stop,|n|{
        let item=&items[n];
        let (Some(path),Some(expected))=(item["path"].as_str(),item["sha256"].as_str()) else { return Err("Missing path".into()) };
        let path=Path::new(path);
        let info=std::fs::symlink_metadata(path).map_err(|e|failure(path,e))?;
        if info.file_type().is_symlink() || !info.is_file() { return Err(format!("{}: не е обикновен файл.",path.display())); }
        let sha=disk_hash(path,&stop)?;
        Ok(json!({"same":sha==expected,"sha256":sha}))
    },|n,result|match result {
        Ok(mut value)=>{ value["index"]=json!(n); out.push(value) },
        Err(error) if error=="cancelled"=>Ok(()),
        Err(error)=>out.push(json!({"index":n,"error":error})),
    });
    out.flush()?;
    outcome
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;
    static OUT:Mutex<Vec<Value>>=Mutex::new(Vec::new());
    extern "C" fn keep(ptr:*const u8,len:usize)->u8 {
        OUT.lock().unwrap().push(serde_json::from_slice(unsafe{std::slice::from_raw_parts(ptr,len)}).unwrap()); 1
    }
    extern "C" fn go()->u8 { 1 }

    #[test]
    fn copies_checks_and_never_replaces() {
        let dir=std::env::temp_dir().join(format!("astro-copy-test-{}",std::process::id()));
        let _=std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let (a,b)=(dir.join("a.fit"),dir.join("b.fit"));
        let data:Vec<u8>=(0..9_000_123u32).map(|i|(i%251) as u8).collect();
        std::fs::write(&a,&data).unwrap();
        std::fs::write(&b,b"small").unwrap();
        let sha=hex(Sha256::new_with_prefix(&data));
        let target=dir.join("archive/M42/a.fit");
        std::fs::create_dir_all(target.parent().unwrap()).unwrap();
        std::fs::write(&target,b"taken").unwrap();
        OUT.lock().unwrap().clear();
        copy_op(&json!({"workers":2,"items":[
            {"source":a,"target":target,"sha256":sha},
            {"source":b,"target":dir.join("archive/b.fit"),"sha256":"0".repeat(64)},
            {"source":dir.join("missing.fit"),"target":dir.join("archive/c.fit")}]}),keep,go).unwrap();
        let results:Vec<Value>=OUT.lock().unwrap().iter().flat_map(|p|p["results"].as_array().unwrap().clone()).collect();
        let of=|i:u64|results.iter().find(|r|r["index"]==i).unwrap().clone();
        // The taken name stays as it was; the copy gets "a (2).fit" with the same bytes and date.
        assert_eq!(of(0)["sha256"],sha);
        assert_eq!(std::fs::read(&target).unwrap(),b"taken");
        let published=dir.join("archive").join("M42").join("a (2).fit");
        assert_eq!(Path::new(of(0)["target"].as_str().unwrap()),published.as_path());
        assert_eq!(std::fs::read(&published).unwrap(),data);
        assert_eq!(std::fs::metadata(&published).unwrap().modified().unwrap(),std::fs::metadata(&a).unwrap().modified().unwrap());
        // A hash that does not match is refused, and nothing is left behind.
        assert!(of(1)["error"].as_str().unwrap().contains("промени"));
        assert!(!dir.join("archive/b.fit").exists());
        // A compressed frame keeps both parts of its extension.
        let packed=dir.join("archive/M42/c.fit.fz");
        std::fs::write(&packed,b"old").unwrap();
        std::fs::write(dir.join("new.tmp"),b"new").unwrap();
        assert_eq!(publish(&dir.join("new.tmp"),&packed).unwrap(),dir.join("archive/M42/c (2).fit.fz"));
        assert!(of(2)["error"].is_string());
        let left:Vec<_>=walk(&dir.join("archive")).into_iter().filter(|p|p.to_string_lossy().ends_with(".partial")).collect();
        assert!(left.is_empty(),"{left:?}");
        // Read back from the disk: the same bytes are the same, a changed byte is found.
        OUT.lock().unwrap().clear();
        let changed=dir.join("changed.fit");
        let mut other=data.clone(); other[4_000_000]^=1;
        std::fs::write(&changed,&other).unwrap();
        verify_op(&json!({"workers":2,"items":[{"path":published,"sha256":sha},{"path":changed,"sha256":sha},
                                               {"path":dir.join("missing.fit"),"sha256":sha}]}),keep,go).unwrap();
        let checked:Vec<Value>=OUT.lock().unwrap().iter().flat_map(|p|p["results"].as_array().unwrap().clone()).collect();
        let of=|i:u64|checked.iter().find(|r|r["index"]==i).unwrap().clone();
        assert_eq!(of(0)["same"],true);
        assert_eq!(of(1)["same"],false);
        assert!(of(2)["error"].is_string());
        assert_eq!(std::fs::read(&a).unwrap(),data);  // the source is only read
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_targets_outside_the_root() {
        let root=Path::new(r"C:\Archive");
        assert!(inside(root,Path::new(r"C:\Archive\M42\a.fit")).is_ok());
        assert!(inside(root,Path::new(r"C:\Other\a.fit")).is_err());
        assert!(inside(root,Path::new(r"C:\Archive\..\a.fit")).is_err());
        assert!(inside(root,Path::new(r"C:\Archive")).is_err());
    }

    fn walk(dir:&Path)->Vec<PathBuf> {
        let mut out=Vec::new();
        for entry in std::fs::read_dir(dir).unwrap() {
            let path=entry.unwrap().path();
            if path.is_dir() { out.extend(walk(&path)); } else { out.push(path); }
        }
        out
    }
}
