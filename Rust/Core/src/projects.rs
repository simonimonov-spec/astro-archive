//! Портативни проекти. Името и старият път не доказват идентичност.
use serde_json::{Value,json};
use std::collections::{HashMap, HashSet};

fn valid_hash(value: &str) -> bool {
    value.len()==64 && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub(crate) fn process(req: &Value) -> Result<Value,i64> {
    if req["version"]!=1 { return Err(-20); }
    let entries = req["entries"].as_array().ok_or(-20_i64)?;
    if entries.len()>20000 { return Err(-21); }
    if let Some(total) = req.get("checkpoint") {
        let total = total.as_u64().ok_or(-20_i64)?;
        if total>20000 || entries.iter().enumerate().any(|(i,e)|
            e["key"].as_u64()!=Some(i as u64) || i as u64>=total) {
            return Err(-20);
        }
    }
    let mut keys = HashSet::new();
    let mut results = Vec::with_capacity(entries.len());
    let mut originals = HashMap::new();
    for file in entries {
        let source = file["source"].as_str().ok_or(-20_i64)?;
        let key = file["key"].as_u64().ok_or(-20_i64)?;
        let hash = file["sha256"].as_str().ok_or(-20_i64)?;
        let name = file["name"].as_str().ok_or(-20_i64)?;
        let size = file["size"].as_u64().ok_or(-20_i64)?;
        if !matches!(source,"files"|"assets") || key>=20000 || !keys.insert(key)
            || !valid_hash(hash) || size>i64::MAX as u64 || name.trim().is_empty()
            || matches!(name,"."|"..") || name.chars().count()>255
            || name.chars().any(|c| c.is_control() || "/\\:*?\"<>|".contains(c)) {
            return Err(-20);
        }
        let mut candidates = Vec::new();
        if let Some(matches) = file["matches"].as_array() {
            for candidate in matches {
                if candidate["sha256"]==hash && candidate["size"]==size && candidate["source"]==source {
                    let id = candidate["id"].as_str().ok_or(-20_i64)?;
                    if !candidates.contains(&id) { candidates.push(id); }
                }
            }
        }
        let status = match candidates.len() { 0=>"missing", 1=>"linked", _=>"ambiguous" };
        if let [id] = candidates.as_slice() {
            if let Some(previous) = originals.insert((source,*id),results.len()) {
                // Не обединяваме две различни наблюдения само защото байтовете съвпадат.
                let earlier: &mut Value = &mut results[previous];
                earlier["status"] = json!("ambiguous");
                results.push(json!({"key":key,"status":"ambiguous","ids":candidates}));
                continue;
            }
        }
        results.push(json!({"key":key,"status":status,"ids":candidates}));
    }
    Ok(Value::Array(results))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn verify_content_and_duplicates() {
        let hash = "a".repeat(64);
        let hit = json!({"id":"one","source":"files","size":12,"sha256":hash});
        let file = json!({"key":0,"name":"кадър.fit","source":"files","size":12,"sha256":hash,"matches":[hit]});
        let mut req = json!({"version":1,"entries":[file]});
        assert_eq!(process(&req).unwrap()[0]["status"],"linked");
        req["entries"][0]["matches"][0]["sha256"] = json!("b".repeat(64));
        assert_eq!(process(&req).unwrap()[0]["status"],"missing");
        req["entries"] = json!([file,file]);
        req["entries"][1]["key"] = json!(1);
        assert!(process(&req).unwrap().as_array().unwrap().iter().all(|r| r["status"]=="ambiguous"));
        req["entries"][1]["name"] = json!("../bad");
        assert_eq!(process(&req),Err(-20));
    }
}
