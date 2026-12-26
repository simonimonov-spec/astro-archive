//! The catalogue schema and its ordered migrations: the SQL of Backend/Foundation/runtime.py,
//! written to ../schema by Tools/export_schema.py (whose --check keeps the two the same).
use rusqlite::{Connection,MAIN_DB};
use std::path::Path;

pub(crate) const SCHEMA:&str=include_str!("../schema/schema.sql");

pub(crate) const MIGRATIONS:[&str;14]=[
    include_str!("../schema/migration_01.sql"),
    include_str!("../schema/migration_02.sql"),
    include_str!("../schema/migration_03.sql"),
    include_str!("../schema/migration_04.sql"),
    include_str!("../schema/migration_05.sql"),
    include_str!("../schema/migration_06.sql"),
    include_str!("../schema/migration_07.sql"),
    include_str!("../schema/migration_08.sql"),
    include_str!("../schema/migration_09.sql"),
    include_str!("../schema/migration_10.sql"),
    include_str!("../schema/migration_11.sql"),
    include_str!("../schema/migration_12.sql"),
    include_str!("../schema/migration_13.sql"),
    include_str!("../schema/migration_14.sql"),
];

fn sql_err(error:rusqlite::Error)->String { error.to_string() }

/// Creates the base tables, then applies the pending steps once, each in its own transaction
/// with its version (PRAGMA user_version), as `migrate` in runtime.py. An existing catalogue
/// that needs steps is first copied to `backup`, so a failed or unwanted change can be undone.
/// Returns the version the catalogue has now.
pub(crate) fn migrate(db:&Connection,backup:Option<&Path>)->Result<u32,String> {
    db.execute_batch(SCHEMA).map_err(sql_err)?;
    let version:u32=db.query_row("PRAGMA user_version",[],|r|r.get(0)).map_err(sql_err)?;
    let total=MIGRATIONS.len() as u32;
    if version>total {
        return Err(format!("Каталогът е от по-нова версия на програмата (схема {version}, тази версия знае до {total})."));
    }
    if let Some(path)=backup.filter(|_|0<version && version<total) {
        db.backup(MAIN_DB,path,None::<fn(rusqlite::backup::Progress)>).map_err(|e|format!("Копието на каталога преди обновяване не беше записано: {e}"))?;
    }
    for (index,step) in MIGRATIONS.iter().enumerate() {
        let number=index as u32+1;
        if number<=version { continue; }
        if let Err(error)=db.execute_batch(&format!("BEGIN;{step}PRAGMA user_version={number};COMMIT;")) {
            let _=db.execute_batch("ROLLBACK;");
            return Err(format!("Стъпка {number} на схемата не беше приложена: {error}"));
        }
    }
    // A rebuilt table leaves its old pages empty in the file; give them back once.
    let free:i64=db.query_row("PRAGMA freelist_count",[],|r|r.get(0)).map_err(sql_err)?;
    let pages:i64=db.query_row("PRAGMA page_count",[],|r|r.get(0)).map_err(sql_err)?;
    if free>1000.max(pages/4) { db.execute_batch("VACUUM").map_err(sql_err)?; }
    // Index statistics only where a table has none or has grown or shrunk a lot.
    db.execute_batch("PRAGMA optimize=0x10002").map_err(sql_err)?;
    Ok(total)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_new_catalogue_gets_every_step_and_a_second_run_changes_nothing() {
        let path=std::env::temp_dir().join(format!("astro-storage-schema-{}.sqlite3",std::process::id()));
        let _=std::fs::remove_file(&path);
        let db=Connection::open(&path).unwrap();
        assert_eq!(migrate(&db,None).unwrap(),14);
        let version:u32=db.query_row("PRAGMA user_version",[],|r|r.get(0)).unwrap();
        assert_eq!(version,14);
        // The stored columns of step 13 and the search table of step 1 work.
        db.execute("INSERT INTO files(id,archive,relative,size,mtime,meta) VALUES('a','x','Нощ/M31_1.fit',1,1,'{\"object\":\"M31\"}')",[]).unwrap();
        let (object,name):(String,String)=db.query_row("SELECT c_object,c_name FROM files",[],|r|Ok((r.get(0)?,r.get(1)?))).unwrap();
        assert_eq!((object.as_str(),name.as_str()),("M31","M31_1.fit"));
        crate::store::drain_search(&db).unwrap();
        let found:i64=db.query_row("SELECT count(*) FROM file_search WHERE file_search MATCH 'M31'",[],|r|r.get(0)).unwrap();
        assert_eq!(found,1);
        let revision:i64=db.query_row("SELECT revision FROM archive_revision WHERE archive='x'",[],|r|r.get(0)).unwrap();
        assert_eq!(revision,1);
        assert_eq!(migrate(&db,None).unwrap(),14);
        drop(db);
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn an_old_catalogue_is_copied_before_it_changes() {
        let base=std::env::temp_dir().join(format!("astro-storage-old-{}",std::process::id()));
        let _=std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        let db=Connection::open(base.join("catalog.sqlite3")).unwrap();
        db.execute_batch(SCHEMA).unwrap();
        db.execute_batch(&format!("BEGIN;{}PRAGMA user_version=1;COMMIT;",MIGRATIONS[0])).unwrap();
        let backup=base.join("catalog.before-update.sqlite3");
        assert_eq!(migrate(&db,Some(&backup)).unwrap(),14);
        let copy=Connection::open(&backup).unwrap();
        let version:u32=copy.query_row("PRAGMA user_version",[],|r|r.get(0)).unwrap();
        assert_eq!(version,1);
        drop(copy);
        drop(db);
        std::fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_newer_catalogue_is_refused() {
        let db=Connection::open_in_memory().unwrap();
        db.execute_batch("PRAGMA user_version=99").unwrap();
        assert!(migrate(&db,None).unwrap_err().contains("по-нова версия"));
    }
}
