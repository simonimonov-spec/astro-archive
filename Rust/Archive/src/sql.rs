use rusqlite::{Connection,OpenFlags,params_from_iter,types::{Value as SqlValue,ValueRef}};
use serde_json::{Value,json};
use std::time::Duration;
use crate::{Reply,deliver};

fn bind(value:&Value)->Result<SqlValue,String> {
    match value {
        Value::Null=>Ok(SqlValue::Null),
        Value::Bool(v)=>Ok(SqlValue::Integer(i64::from(*v))),
        Value::String(v)=>Ok(SqlValue::Text(v.clone())),
        Value::Number(v)=>if let Some(n)=v.as_i64() {
            Ok(SqlValue::Integer(n))
        } else if let Some(n)=v.as_f64() {
            Ok(SqlValue::Real(n))
        } else { Err("Invalid SQL number".into()) },
        _=>Err("Invalid SQL parameter".into()),
    }
}

fn column(value:ValueRef)->Result<Value,String> {
    Ok(match value {
        ValueRef::Null=>Value::Null,
        ValueRef::Integer(v)=>json!(v),
        ValueRef::Real(v)=>json!(v),
        ValueRef::Text(v)=>json!(std::str::from_utf8(v).map_err(|e|e.to_string())?),
        ValueRef::Blob(_)=>return Err("Unexpected BLOB in catalogue read".into()),
    })
}

/// A read-only connection to the catalogue.
pub(crate) fn open_read(path:&str)->Result<Connection,String> {
    let sql_err=|e:rusqlite::Error| e.to_string();
    let db=Connection::open_with_flags(path,OpenFlags::SQLITE_OPEN_READ_ONLY|OpenFlags::SQLITE_OPEN_NO_MUTEX).map_err(sql_err)?;
    db.busy_timeout(Duration::from_secs(30)).map_err(sql_err)?;
    Ok(db)
}

#[allow(dead_code)]  // Storage.dll reads on its own pooled connections
pub(crate) fn read(req:&Value,reply:Reply)->Result<(),String> {
    let path=req["path"].as_str().ok_or("Missing catalogue path")?;
    let mut db=open_read(path)?;
    read_with(&mut db,req,reply)
}

/// [`read`] on a read-only connection the caller already has open: every query of the bundle
/// sees one snapshot of the catalogue.
pub(crate) fn read_with(db:&mut Connection,req:&Value,reply:Reply)->Result<(),String> {
    let queries=req["queries"].as_array().filter(|v| !v.is_empty() && v.len()<=8).ok_or("Invalid query bundle")?;
    let sql_err=|e:rusqlite::Error| e.to_string();
    let snapshot=db.transaction().map_err(sql_err)?;
    let mut previous_rows=0_u64;
    for item in queries {
        // A nonempty short page proves the total in this read snapshot.
        if let (Some(limit),Some(offset))=(item["pageLimit"].as_u64(),item["pageOffset"].as_u64()) {
            if previous_rows<limit && (offset==0 || previous_rows>0) {
                deliver(&json!({"columns":["count(*)"]}),reply)?;
                deliver(&json!({"rows":[[offset+previous_rows]]}),reply)?;
                continue;
            }
        }
        let sql=item["sql"].as_str().ok_or("Missing SQL query")?;
        let args=item["args"].as_array().ok_or("Missing SQL arguments")?;
        let args=args.iter().map(bind).collect::<Result<Vec<_>,_>>()?;
        let mut stmt=snapshot.prepare(sql).map_err(sql_err)?;
        if !stmt.readonly() { return Err("Catalogue request attempted a write".into()); }
        let columns:Vec<_>=stmt.column_names().into_iter().map(str::to_owned).collect();
        let mut cursor=stmt.query(params_from_iter(args)).map_err(sql_err)?;
        deliver(&json!({"columns":columns}),reply)?;
        let mut packet=Vec::with_capacity(256);
        previous_rows=0;
        while let Some(row)=cursor.next().map_err(sql_err)? {
            let values=(0..columns.len()).map(|i| column(row.get_ref(i).map_err(sql_err)?)).collect::<Result<Vec<_>,_>>()?;
            packet.push(values);
            previous_rows+=1;
            if packet.len()==256 {
                deliver(&json!({"rows":packet}),reply)?;
                packet.clear();
            }
        }
        if !packet.is_empty() { deliver(&json!({"rows":packet}),reply)?; }
    }
    snapshot.commit().map_err(sql_err)
}
