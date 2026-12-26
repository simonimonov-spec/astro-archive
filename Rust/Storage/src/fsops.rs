//! File-system steps that must never lose or overwrite a file (Phase 3).
//!
//! `move`: one rename on the same disk (MoveFileExW without REPLACE_EXISTING and without
//! COPY_ALLOWED, written through). An occupied target or another disk is a normal answer, not an
//! error, so the caller can choose its fallback; nothing is copied or replaced here.
use serde_json::{Value,json};
use std::path::Path;
use crate::{Reply,deliver};

const MOVEFILE_WRITE_THROUGH:u32=0x8;
const FILE_ATTRIBUTE_HIDDEN:u32=0x2;
const INVALID_FILE_ATTRIBUTES:u32=u32::MAX;
const ERROR_FILE_EXISTS:i32=80;
const ERROR_ALREADY_EXISTS:i32=183;
const ERROR_NOT_SAME_DEVICE:i32=17;

#[link(name="kernel32")]
unsafe extern "system" {
    fn MoveFileExW(from:*const u16,to:*const u16,flags:u32)->i32;
    fn GetFileAttributesW(path:*const u16)->u32;
    fn SetFileAttributesW(path:*const u16,attributes:u32)->i32;
}

fn wide(path:&Path)->Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    path.as_os_str().encode_wide().chain(std::iter::once(0)).collect()
}

fn text<'a>(req:&'a Value,key:&str)->Result<&'a str,String> {
    req[key].as_str().filter(|s|!s.is_empty()).ok_or_else(||format!("Missing {key}"))
}

/// {"op":"move","from","to","hideParent":bool} -> {"moved":true} | {"moved":false,"reason":"exists"|"otherDisk"}.
/// The target's folders are created first; with hideParent the folder above the target's folder
/// (the trash root) is marked hidden.
pub(crate) fn move_op(req:&Value,reply:Reply)->Result<(),String> {
    let from=Path::new(text(req,"from")?);
    let to=Path::new(text(req,"to")?);
    if !from.is_absolute() || !to.is_absolute() { return Err("Paths must be absolute".into()); }
    if std::fs::symlink_metadata(from).map_err(|e|format!("{}: {e}",from.display()))?.file_type().is_symlink() {
        return Err(format!("{}: a link is never moved",from.display()));
    }
    if std::fs::symlink_metadata(to).is_ok() { return deliver(&json!({"moved":false,"reason":"exists"}),reply); }
    let parent=to.parent().ok_or("Invalid target")?;
    let made=!parent.exists();  // only a folder made here is removed again on failure
    std::fs::create_dir_all(parent).map_err(|e|format!("{}: {e}",parent.display()))?;
    if req["hideParent"].as_bool()==Some(true) {
        if let Some(root)=parent.parent() { hide(root); }
    }
    let ok=unsafe { MoveFileExW(wide(from).as_ptr(),wide(to).as_ptr(),MOVEFILE_WRITE_THROUGH) };
    if ok!=0 { return deliver(&json!({"moved":true}),reply); }
    let error=std::io::Error::last_os_error();
    if made { let _=std::fs::remove_dir(parent); }  // still empty: nothing of anyone else's is in it
    match error.raw_os_error() {
        Some(ERROR_FILE_EXISTS|ERROR_ALREADY_EXISTS)=>deliver(&json!({"moved":false,"reason":"exists"}),reply),
        Some(ERROR_NOT_SAME_DEVICE)=>deliver(&json!({"moved":false,"reason":"otherDisk"}),reply),
        _=>Err(format!("{}: {error}",from.display())),
    }
}

fn hide(path:&Path) {
    let name=wide(path);
    let now=unsafe { GetFileAttributesW(name.as_ptr()) };
    if now!=INVALID_FILE_ATTRIBUTES && now&FILE_ATTRIBUTE_HIDDEN==0 {
        unsafe { SetFileAttributesW(name.as_ptr(),now|FILE_ATTRIBUTE_HIDDEN); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;
    static OUT:Mutex<Vec<Value>>=Mutex::new(Vec::new());
    extern "C" fn keep(ptr:*const u8,len:usize)->u8 {
        OUT.lock().unwrap().push(serde_json::from_slice(unsafe{std::slice::from_raw_parts(ptr,len)}).unwrap()); 1
    }
    #[test]
    fn moves_without_replacing() {
        let dir=std::env::temp_dir().join(format!("astro-move-test-{}",std::process::id()));
        let _=std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let (a,b)=(dir.join("a.fit"),dir.join("trash/x/a.fit"));
        std::fs::write(&a,b"one").unwrap();
        OUT.lock().unwrap().clear();
        move_op(&json!({"from":a,"to":b,"hideParent":true}),keep).unwrap();
        assert_eq!(OUT.lock().unwrap()[0]["moved"],true);
        assert_eq!(std::fs::read(&b).unwrap(),b"one");
        assert!(!a.exists());
        assert!(unsafe{GetFileAttributesW(wide(&dir.join("trash")).as_ptr())}&FILE_ATTRIBUTE_HIDDEN!=0);
        std::fs::write(&a,b"two").unwrap();
        move_op(&json!({"from":a,"to":b}),keep).unwrap();
        assert_eq!(OUT.lock().unwrap()[1]["reason"],"exists");
        assert_eq!(std::fs::read(&b).unwrap(),b"one");
        assert_eq!(std::fs::read(&a).unwrap(),b"two");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
