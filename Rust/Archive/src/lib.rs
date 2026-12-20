//! Native filesystem discovery, FITS headers and SQLite catalogue reads.
mod files;
#[path="../../Imaging/src/fits.rs"]
#[allow(dead_code)]  // the pixel parts are used by Imaging.dll
mod fits;
#[path="../../Imaging/src/pool.rs"]
mod pool;
mod constellation;
mod ecsv;
mod fitsedit;
mod store;
mod sql;

use serde_json::{Value,json};
use std::panic::{AssertUnwindSafe,catch_unwind};
use std::slice;

type Reply = extern "C" fn(*const u8, usize) -> u8;
type Poll = extern "C" fn() -> u8;

fn deliver(value: &Value, reply: Reply) -> Result<(), String> {
    let bytes=serde_json::to_vec(value).map_err(|error| error.to_string())?;
    if reply(bytes.as_ptr(),bytes.len())==0 { return Err("cancelled".into()); }
    Ok(())
}

#[unsafe(no_mangle)]
pub extern "C" fn astro_archive_abi() -> u32 { 1 }

/// # Safety
/// `ptr` points to `len` readable bytes. Callbacks stay valid until this call returns.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_archive_request(ptr:*const u8,len:usize,reply:Reply,poll:Poll) -> u8 {
    if ptr.is_null() || len>32*1024*1024 { return 1; }
    let bytes=unsafe { slice::from_raw_parts(ptr,len) };
    let result=catch_unwind(AssertUnwindSafe(|| {
        let req:Value=serde_json::from_slice(bytes).map_err(|error| error.to_string())?;
        match req["op"].as_str() {
            Some("listing") => files::listing(&req,reply,poll),
            Some("searchArea") => files::search_area(&req,reply,poll),
            Some("read") => sql::read(&req,reply),
            Some("fits") => fits::header(&req,reply),
            Some("fitsEdit") => deliver(&fitsedit::edit(&req)?,reply),
            Some("ecsv") => deliver(&ecsv::ecsv(&req)?,reply),
            Some("fitsNew") => deliver(&fitsedit::new_headers(&req)?,reply),
            Some("put") => store::put(&req,reply),
            Some("putAssets") => store::put_assets(&req,reply),
            Some("constellation") => deliver(&constellation::names(&req)?,reply),
            _ => Err("Invalid archive operation".into()),
        }
    }));
    match result {
        Ok(Ok(())) => 0,
        Ok(Err(err)) if err=="cancelled" => 2,
        Ok(Err(err)) => { let _=deliver(&json!({"error":err}),reply); 1 },
        Err(_) => 1,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::RefCell,fs};

    thread_local! { static OUTPUT: RefCell<Vec<Value>> = const { RefCell::new(Vec::new()) }; }

    extern "C" fn collect(ptr:*const u8,len:usize)->u8 {
        let value=unsafe { slice::from_raw_parts(ptr,len) };
        OUTPUT.with(|results|results.borrow_mut().push(serde_json::from_slice(value).unwrap()));
        1
    }

    extern "C" fn active()->u8 { 1 }
    extern "C" fn cancelled()->u8 { 0 }

    #[test]
    fn reads_bound_values_and_preserves_nulls() {
        let path=std::env::temp_dir().join(format!("astro-rust-catalog-{}.sqlite3",std::process::id()));
        let db=rusqlite::Connection::open(&path).unwrap();
        db.execute_batch("CREATE TABLE sample(id INTEGER PRIMARY KEY, label TEXT, missing TEXT); INSERT INTO sample VALUES(42, 'М31', NULL);").unwrap();
        drop(db);
        sql::read(&json!({"path":path,"queries":[{"sql":"SELECT label,missing FROM sample WHERE id=?","args":[42]}]}),collect).unwrap();
        assert_eq!(OUTPUT.with(|r|r.borrow_mut().split_off(0)),vec![
            json!({"columns":["label","missing"]}),json!({"rows":[["М31",null]]})]);
        assert!(sql::read(&json!({"path":path,"queries":[{"sql":"DELETE FROM sample","args":[]}]}),collect).is_err());
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn discovers_images_and_materials_and_honors_cancel() {
        let root=std::env::temp_dir().join(format!("astro-rust-list-{}",std::process::id()));
        fs::create_dir_all(root.join("Нощ")).unwrap();
        fs::write(root.join("Нощ/a.FITS"),[0;12]).unwrap();
        fs::write(root.join("Нощ/b.csv"),[0;8]).unwrap();
        fs::write(root.join(".hidden.fit"),[]).unwrap();
        let request=json!({"root":root,"images":["fits","fit"],"assets":["csv"],"workers":4});
        files::listing(&request,collect,active).unwrap();
        let packets=OUTPUT.with(|r|r.borrow_mut().split_off(0));
        let rows=packets[0]["files"].as_array().unwrap();
        assert_eq!(rows.len(),2);
        assert!(rows.iter().any(|r|r[0]=="Нощ/a.FITS" && r[1]==12 && r[3]==true && r[4].is_f64()));
        assert!(rows.iter().any(|r|r[0]=="Нощ/b.csv" && r[1]==8 && r[3]==false));
        assert!(files::listing(&request,collect,cancelled).is_err());
        fs::remove_file(root.join("Нощ/a.FITS")).unwrap();
        fs::remove_file(root.join("Нощ/b.csv")).unwrap();
        fs::remove_file(root.join(".hidden.fit")).unwrap();
        fs::remove_dir(root.join("Нощ")).unwrap();
        fs::remove_dir(root).unwrap();
    }
    #[test]
    fn search_area_skips_hidden_folders_and_dot_files() {
        let root=std::env::temp_dir().join(format!("astro-rust-area-{}",std::process::id()));
        for folder in ["Нощ/2","AppData","$Recycle.Bin",".git"] { fs::create_dir_all(root.join(folder)).unwrap(); }
        for (file,size) in [("a.fit",5),("Нощ/b.fit",7),("Нощ/2/c.fit",5),("AppData/d.fit",9),(".git/e",1),(".f",2)] { fs::write(root.join(file),vec![0;size]).unwrap(); }
        files::search_area(&json!({"folder":root,"recursive":true,"workers":3}),collect,active).unwrap();
        let found=OUTPUT.with(|r|r.borrow_mut().split_off(0)).remove(0);
        let names:Vec<(String,u64)>=found["files"].as_array().unwrap().iter()
            .map(|f|(f[0].as_str().unwrap().strip_prefix(root.to_str().unwrap()).unwrap().replace('\\',"/"),f[1].as_u64().unwrap())).collect();
        assert_eq!(names,vec![("/a.fit".to_string(),5),("/Нощ/2/c.fit".to_string(),5),("/Нощ/b.fit".to_string(),7)]);
        assert_eq!(found["complete"],true);
        files::search_area(&json!({"folder":root,"recursive":false,"workers":1}),collect,active).unwrap();
        assert_eq!(OUTPUT.with(|r|r.borrow_mut().split_off(0))[0]["files"].as_array().unwrap().len(),1);
        assert!(files::search_area(&json!({"folder":root,"recursive":true}),collect,cancelled).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
