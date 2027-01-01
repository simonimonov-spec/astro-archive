//! One open catalogue: a single writing connection (writes are serialized through its lock, so
//! two writers never wait on each other inside SQLite) and a small pool of read-only connections
//! (reads never wait for a write: WAL gives each one its own snapshot).
use rusqlite::{Connection,MAIN_DB};
use serde_json::{Value,json};
use std::path::{Path,PathBuf};
use std::sync::Mutex;
use crate::{Poll,Reply,deliver,schema,sql,store,work};

/// Read connections kept open between requests; more are opened when needed and then closed.
const POOLED_READERS:usize=4;

pub(crate) struct Engine {
    pub(crate) folder:PathBuf,
    pub(crate) path:PathBuf,
    writer:Mutex<Connection>,
    readers:Mutex<Vec<Connection>>,
}

fn lock<T>(mutex:&Mutex<T>)->std::sync::MutexGuard<'_,T> { mutex.lock().unwrap_or_else(|p|p.into_inner()) }

impl Engine {
    pub(crate) fn open(folder:&Path)->Result<Engine,String> {
        if !folder.is_dir() { return Err(format!("Папката с данните не е намерена: {}",folder.display())); }
        let path=folder.join("catalog.sqlite3");
        let text=path.to_str().ok_or("Невалиден път на каталога.")?;
        let writer=store::open(text)?;
        writer.pragma_update(None,"journal_mode","WAL").map_err(|e|e.to_string())?;
        // 64 MB of pages for the one long-lived writer: the indexes of a large catalogue stay in
        // memory between batches instead of being read again for every insert.
        writer.pragma_update(None,"cache_size",-65536).map_err(|e|e.to_string())?;
        Ok(Engine{folder:folder.to_path_buf(),path,writer:Mutex::new(writer),readers:Mutex::new(Vec::new())})
    }

    fn reader(&self)->Result<Connection,String> {
        if let Some(db)=lock(&self.readers).pop() { return Ok(db); }
        sql::open_read(self.path.to_str().ok_or("Невалиден път на каталога.")?)
    }

    fn give_back(&self,db:Connection) {
        let mut pool=lock(&self.readers);
        if pool.len()<POOLED_READERS { pool.push(db); }
    }

    #[cfg(test)]
    pub(crate) fn request(&self,req:&Value,reply:Reply)->Result<(),String> {
        extern "C" fn always()->u8 { 1 }
        self.request_polled(req,reply,always)
    }

    pub(crate) fn request_polled(&self,req:&Value,reply:Reply,poll:Poll)->Result<(),String> {
        match req["op"].as_str() {
            // The changed files of a scan: read on several threads, written in batches.
            Some("index")=>work::index(&self.writer,req,reply,poll),
            Some("migrate")=>{
                let backup=req["backup"].as_str().map(PathBuf::from);
                let version=schema::migrate(&lock(&self.writer),backup.as_deref())?;
                // Readers opened before a rebuilt table would keep the old schema cached.
                lock(&self.readers).clear();
                deliver(&json!({"version":version}),reply)
            },
            Some("put")=>{
                let (archive,items)=store::items(req)?;
                store::put_with(&mut lock(&self.writer),archive,items,reply)
            },
            Some("putAssets")=>{
                let (archive,items)=store::items(req)?;
                store::put_assets_with(&mut lock(&self.writer),archive,items,reply)
            },
            Some("read")=>{
                let mut db=self.reader()?;
                let result=sql::read_with(&mut db,req,reply);
                // A connection left inside a failed snapshot is not reused.
                if db.is_autocommit() { self.give_back(db); }
                result
            },
            Some("backup")=>{
                // A consistent copy of the whole catalogue while the program keeps working.
                let target=PathBuf::from(req["target"].as_str().ok_or("Missing backup target")?);
                if target==self.path { return Err("Копието не може да замени самия каталог.".into()); }
                let partial=target.with_extension("partial");
                let _=std::fs::remove_file(&partial);
                self.reader()?.backup(MAIN_DB,&partial,None::<fn(rusqlite::backup::Progress)>).map_err(|e|e.to_string())?;
                std::fs::rename(&partial,&target).map_err(|e|e.to_string())?;
                deliver(&json!({"target":target}),reply)
            },
            Some("browse")=>{
                let mut db=self.reader()?;
                let result=crate::browse::browse(&mut db,req,reply);
                if db.is_autocommit() { self.give_back(db); }
                result
            },
            Some("info")=>deliver(&json!({"folder":self.folder,"path":self.path,"pooledReaders":lock(&self.readers).len()}),reply),
            _=>Err("Invalid storage operation".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    thread_local! { static OUTPUT: RefCell<Vec<Value>> = const { RefCell::new(Vec::new()) }; }
    extern "C" fn collect(ptr:*const u8,len:usize)->u8 {
        let value=unsafe { std::slice::from_raw_parts(ptr,len) };
        OUTPUT.with(|r|r.borrow_mut().push(serde_json::from_slice(value).unwrap()));
        1
    }
    fn take()->Vec<Value> { OUTPUT.with(|r|r.borrow_mut().split_off(0)) }

    #[test]
    fn writes_reads_and_copies_through_one_engine() {
        let folder=std::env::temp_dir().join(format!("astro-storage-engine-{}",std::process::id()));
        let _=std::fs::remove_dir_all(&folder);
        std::fs::create_dir_all(&folder).unwrap();
        let engine=Engine::open(&folder).unwrap();
        engine.request(&json!({"op":"migrate"}),collect).unwrap();
        assert_eq!(take(),vec![json!({"version":14})]);
        engine.request(&json!({"op":"put","archive":"frames","items":[
            {"relative":"S50/M31/a.fit","id":"one","added":1.0,"fingerprint":"h1",
             "meta":{"object":"M31","telescope":"S50","night":"2026-10-01","size":10,"mtime":5,"totalExposure":10,"width":4,"height":4}}]}),collect).unwrap();
        assert_eq!(take(),vec![json!({"ids":["one"]})]);
        engine.request(&json!({"op":"read","queries":[{"sql":"SELECT id,c_object FROM files WHERE archive=?","args":["frames"]}]}),collect).unwrap();
        assert_eq!(take(),vec![json!({"columns":["id","c_object"]}),json!({"rows":[["one","M31"]]})]);
        // The search index is up to date as soon as the write is committed.
        engine.request(&json!({"op":"read","queries":[{"sql":"SELECT file FROM file_search WHERE file_search MATCH ?","args":["M31"]}]}),collect).unwrap();
        assert_eq!(take(),vec![json!({"columns":["file"]}),json!({"rows":[["one"]]})]);
        engine.request(&json!({"op":"put","archive":"frames","items":[
            {"relative":"S50/M31/a.fit","id":"x","added":1.0,"fingerprint":"h2",
             "meta":{"object":"M42","telescope":"S50","night":"2026-10-01","size":11,"mtime":6,"totalExposure":10,"width":4,"height":4}}]}),collect).unwrap();
        take();
        engine.request(&json!({"op":"read","queries":[
            {"sql":"SELECT count(*) FROM file_search","args":[]},
            {"sql":"SELECT file FROM file_search WHERE file_search MATCH ?","args":["M42"]}]}),collect).unwrap();
        // One search row for the record (the old text replaced, not kept beside the new one).
        assert_eq!(take(),vec![json!({"columns":["count(*)"]}),json!({"rows":[[1]]}),json!({"columns":["file"]}),json!({"rows":[["one"]]})]);
        // A read may not write.
        assert!(engine.request(&json!({"op":"read","queries":[{"sql":"DELETE FROM files","args":[]}]}),collect).is_err());
        take();
        let copy=folder.join("copy.sqlite3");
        engine.request(&json!({"op":"backup","target":copy}),collect).unwrap();
        take();
        let db=Connection::open(&copy).unwrap();
        let count:i64=db.query_row("SELECT count(*) FROM files",[],|r|r.get(0)).unwrap();
        assert_eq!(count,1);
        drop(db);
        drop(engine);
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn a_missing_folder_is_not_created() {
        let folder=std::env::temp_dir().join(format!("astro-storage-missing-{}",std::process::id()));
        assert!(Engine::open(&folder).is_err());
        assert!(!folder.exists());
    }
}
