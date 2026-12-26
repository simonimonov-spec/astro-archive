//! Storage.dll: the program's data engine. It keeps the catalogue open for the whole session
//! and owns the work on stored data (see docs/PLAN-Rust-storage.md). Phase 1: the schema and its
//! migrations, catalogue writes and reads, and a consistent copy of the catalogue.
//!
//! Commands are JSON with an "op"; answers come back through `reply` as JSON packets, an
//! {"error": ...} packet with status 1 on failure, status 2 when `poll` asked to stop.
#[path="../../Archive/src/store.rs"]
mod store;
#[path="../../Archive/src/sql.rs"]
mod sql;
#[path="../../Imaging/src/fits.rs"]
#[allow(dead_code)]  // the header op and pixel parts are used by Archive.dll and Imaging.dll
mod fits;
mod browse;
mod engine;
mod copy;
#[allow(dead_code)]  // names() is Archive.dll's request
#[path="../../Archive/src/constellation.rs"]
mod constellation;
mod structure;
mod fsops;
mod isodate;
mod meta;
mod pictures;
mod pyfmt;
mod schema;
mod work;

use engine::Engine;
use serde_json::{Value,json};
use std::collections::HashMap;
use std::panic::{AssertUnwindSafe,catch_unwind};
use std::path::Path;
use std::slice;
use std::sync::atomic::{AtomicU64,Ordering};
use std::sync::{Arc,Mutex};

type Reply = extern "C" fn(*const u8, usize) -> u8;
type Poll = extern "C" fn() -> u8;

fn deliver(value: &Value, reply: Reply) -> Result<(), String> {
    let bytes=serde_json::to_vec(value).map_err(|error| error.to_string())?;
    if reply(bytes.as_ptr(),bytes.len())==0 { return Err("cancelled".into()); }
    Ok(())
}

static ENGINES:Mutex<Option<HashMap<u64,Arc<Engine>>>>=Mutex::new(None);
static NEXT:AtomicU64=AtomicU64::new(1);

fn engines()->std::sync::MutexGuard<'static,Option<HashMap<u64,Arc<Engine>>>> {
    ENGINES.lock().unwrap_or_else(|p|p.into_inner())
}

fn status(result:std::thread::Result<Result<(),String>>,reply:Reply)->u8 {
    match result {
        Ok(Ok(()))=>0,
        Ok(Err(err)) if err=="cancelled"=>2,
        Ok(Err(err))=>{ let _=deliver(&json!({"error":err}),reply); 1 },
        Err(_)=>{ let _=deliver(&json!({"error":"Вътрешна грешка в Storage.dll."}),reply); 1 },
    }
}

/// 2: astro_storage_call (work without an open catalogue) and the "index" request.
#[unsafe(no_mangle)]
pub extern "C" fn astro_storage_abi() -> u32 { 2 }

/// Work on files that needs no catalogue: {"op":"metadata"|"hash","paths":[...],"workers":n}.
/// # Safety
/// `ptr` points to `len` readable bytes. Callbacks stay valid until this call returns.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_storage_call(ptr:*const u8,len:usize,reply:Reply,poll:Poll) -> u8 {
    if ptr.is_null() || len>32*1024*1024 { return 1; }
    let bytes=unsafe { slice::from_raw_parts(ptr,len) };
    let result=catch_unwind(AssertUnwindSafe(||{
        let req:Value=serde_json::from_slice(bytes).map_err(|error| error.to_string())?;
        match req["op"].as_str() {
            Some("metadata")=>work::metadata_op(&req,reply,poll),
            Some("hash")=>work::hash_op(&req,reply,poll),
            Some("removeVerified")=>fsops::remove_op(&req,reply),
            Some("move")=>fsops::move_op(&req,reply),
            Some("copy")=>copy::copy_op(&req,reply,poll),
            Some("verify")=>copy::verify_op(&req,reply,poll),
            Some("destinations")=>structure::destinations(&req).and_then(|out|deliver(&out,reply)),
            _=>Err("Invalid storage operation".into()),
        }
    }));
    status(result,reply)
}

/// Opens the catalogue in the data folder `ptr`/`len` (UTF-8). Returns a handle, or 0 after an
/// {"error": ...} packet. The folder must exist; nothing is created outside it.
/// # Safety
/// `ptr` points to `len` readable bytes; `reply` stays valid until this call returns.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_storage_open(ptr:*const u8,len:usize,reply:Reply) -> u64 {
    if ptr.is_null() || len>32*1024 { return 0; }
    let bytes=unsafe { slice::from_raw_parts(ptr,len) };
    let mut handle=0;
    let result=catch_unwind(AssertUnwindSafe(||{
        let folder=std::str::from_utf8(bytes).map_err(|e|e.to_string())?;
        let engine=Engine::open(Path::new(folder))?;
        handle=NEXT.fetch_add(1,Ordering::Relaxed);
        engines().get_or_insert_with(HashMap::new).insert(handle,Arc::new(engine));
        Ok(())
    }));
    if status(result,reply)==0 { handle } else { 0 }
}

/// Closes a handle; requests already running finish first. 1 when the handle was open.
#[unsafe(no_mangle)]
pub extern "C" fn astro_storage_close(handle:u64) -> u8 {
    let engine=engines().as_mut().and_then(|map|map.remove(&handle));
    u8::from(engine.is_some())
}

/// # Safety
/// `ptr` points to `len` readable bytes. Callbacks stay valid until this call returns.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_storage_request(handle:u64,ptr:*const u8,len:usize,reply:Reply,poll:Poll) -> u8 {
    if ptr.is_null() || len>256*1024*1024 { return 1; }
    let bytes=unsafe { slice::from_raw_parts(ptr,len) };
    let result=catch_unwind(AssertUnwindSafe(||{
        let engine=engines().as_ref().and_then(|map|map.get(&handle).cloned()).ok_or("Каталогът не е отворен.")?;
        let req:Value=serde_json::from_slice(bytes).map_err(|error| error.to_string())?;
        engine.request_polled(&req,reply,poll)
    }));
    status(result,reply)
}
