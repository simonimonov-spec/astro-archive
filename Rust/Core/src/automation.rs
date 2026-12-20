//! Правила и преходи на схемата. Python изпълнява действията по архив и плъгини.
use serde_json::{Value,json};
use std::collections::{HashMap, HashSet};

fn graph(flow: &Value) -> Result<Value,i64> {
    let blocks = flow["blocks"].as_array().ok_or(-22_i64)?;
    let links = flow["links"].as_array().ok_or(-22_i64)?;
    if blocks.len()>40 || links.len()>80 { return Err(-22); }
    let mut ids = HashMap::new();
    let mut inputs = 0;
    for block in blocks {
        let id = block["id"].as_str().filter(|s|!s.is_empty()).ok_or(-22_i64)?;
        let kind = block["type"].as_str().ok_or(-22_i64)?;
        if ids.insert(id,kind).is_some() { return Err(-22); }
        if matches!(kind,"use"|"import") { inputs+=1; }
    }
    if inputs>1 { return Err(-22); }
    let mut incoming = HashMap::new();
    let mut routes = HashMap::new();
    let mut ports = HashSet::new();
    for link in links {
        let from = link["from"].as_str().ok_or(-22_i64)?;
        let to = link["to"].as_str().ok_or(-22_i64)?;
        let port = link["port"].as_str().ok_or(-22_i64)?;
        let kind = ids.get(from).ok_or(-22_i64)?;
        let target = ids.get(to).ok_or(-22_i64)?;
        let valid_port = if matches!(*kind,"if"|"confirm") { matches!(port,"yes"|"no") } else { port=="out" };
        if !valid_port || !ports.insert((from,port)) || matches!(*target,"use"|"import") {
            return Err(-22);
        }
        *incoming.entry(to).or_insert(0_u32)+=1;
        routes.entry(from).or_insert_with(Vec::new).push(to);
    }
    let mut ready: Vec<_> = ids.keys().copied().filter(|id|!incoming.contains_key(id)).collect();
    let mut passed=0;
    while let Some(node)=ready.pop() {
        passed+=1;
        for &to in routes.get(node).into_iter().flatten() {
            if let Some(n)=incoming.get_mut(to) {
                *n-=1;
                if *n==0 { ready.push(to); }
            }
        }
    }
    if passed!=blocks.len() { return Err(-22); }
    Ok(json!(true))
}

pub(crate) fn process(req: &Value) -> Result<Value,i64> {
    Ok(match req["op"].as_str().ok_or(-22_i64)? {
        "graph" => return graph(&req["flow"]),
        "tick" => {
            let status = req["status"].as_str().unwrap_or("");
            let manual = req["manual"]==true;
            let action = if !crate::groups::accepts(&req["group"]) {
                "idle"
            } else {
                match status {
                    "checkpoint"|"suspended" => "resume",
                    "error" if req["retryDue"]==true => "retry",
                    "running"|"rating"|"stacking" => "interrupted",
                    "working"|"review" if req["stale"]==true && req["recoverable"]==true => "reattach",
                    "working"|"review" if req["stale"]==true => "interrupted",
                    "working"|"review" => "poll",
                    "confirm"|"program"|"pluginPaused"|"programPaused" => "idle",
                    "error" if !manual => "idle",
                    _ => "schedule",
                }
            };
            json!(action)
        }
        "trigger" => {
            let Some(newest)=req["newest"].as_f64() else { return Ok(json!({"action":"empty"})); };
            let now=req["now"].as_f64().ok_or(-22_i64)?;
            let quiet=req["quiet"].as_f64().ok_or(-22_i64)?;
            let manual=req["manual"]==true;
            let left=quiet-(now-newest);
            if !manual && left>0.0 {
                json!({"action":"quiet","minutes":(left/60.0).ceil() as u64})
            } else if !manual && req["declined"].as_f64().is_some_and(|then|then>=newest) {
                json!({"action":"declined"})
            } else if !manual && req["ask"]==true {
                json!({"action":"confirm"})
            } else {
                json!({"action":"start"})
            }
        }
        "route" => {
            let links=req["links"].as_array().ok_or(-22_i64)?;
            links.iter().find(|l| l["from"]==req["from"] && l["port"]==req["port"])
                .map(|link|link["to"].clone()).unwrap_or(Value::Null)
        }
        "condition" => {
            let total=req["total"].as_u64().ok_or(-22_i64)?;
            let excluded=req["excluded"].as_u64().ok_or(-22_i64)?.min(total);
            let threshold=req["threshold"].as_f64().ok_or(-22_i64)?;
            let matched=match req["kind"].as_str() {
                Some("count") => (total-excluded) as f64>=threshold,
                Some("excluded") => 100.0*excluded as f64/total.max(1) as f64<=threshold,
                _ => return Err(-22),
            };
            json!(if matched {"yes"} else {"no"})
        }
        "recover" => {
            let run=&req["run"];
            let passed=run["passed"].as_array().ok_or(-22_i64)?;
            let phase=run["phase"].as_str().unwrap_or("dispatch");
            let at=&run["at"];
            if !matches!(phase,"ready"|"dispatch") || passed.contains(at)
                || (at.is_null() && phase!="ready") {
                return Err(-22);
            }
            let block=&req["block"];
            if !at.is_null() && block["id"]!=*at { return Err(-22); }
            let kind=block["type"].as_str().unwrap_or("");
            let safe=phase=="ready" || matches!(kind,"use"|"import"|"wait"|"quality"|"filter"|"if"|"confirm")
                || (kind=="output" && block["settings"]["target"]=="archive"
                    && block["settings"]["folder"].as_str().unwrap_or("").is_empty());
            let poll=req["liveTicket"]==true && kind=="plugin";
            let attempts=req["attempts"].as_u64().unwrap_or(0);
            let automatic=(safe || poll) && req["transient"]==true && attempts<3;
            json!({"uncertain":!safe && !poll,"poll":poll,
                "markDone":!safe && matches!(kind,"output"|"log"|"notify"|"tool"),
                "delay":if automatic { Some(15_u64<<attempts) } else { None }})
        }
        _ => return Err(-22),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn recovery_never_reenters_a_passed_block() {
        let mut r=json!({"op":"recover","run":{"at":"a","phase":"dispatch","passed":["a"]},
            "block":{"id":"a","type":"filter"},"transient":true});
        assert_eq!(process(&r),Err(-22));
        r["run"]["passed"]=json!(["previous"]);
        assert_eq!(process(&r).unwrap()["delay"],15);
        r["attempts"]=json!(3);
        assert_eq!(process(&r).unwrap()["delay"],Value::Null);
        r["block"]["type"]=json!("tool");
        let result=process(&r).unwrap();
        assert_eq!(result["uncertain"],true);
        assert_eq!(result["markDone"],true);
    }
    #[test]
    fn rejects_disconnected_cycle() {
        let flow=json!({"blocks":[{"id":"a","type":"filter"},{"id":"b","type":"wait"}],
            "links":[{"from":"a","to":"b","port":"out"},{"from":"b","to":"a","port":"out"}]});
        assert_eq!(graph(&flow),Err(-22));
    }

    #[test]
    fn triggers_respect_group_and_quiet_window() {
        let mut r=json!({"op":"tick","group":{"status":"active","locked":true},"status":"working"});
        assert_eq!(process(&r).unwrap(),"idle");
        r["group"]["locked"]=json!(false);
        r["stale"]=json!(true);
        assert_eq!(process(&r).unwrap(),"interrupted");
        let mut r=json!({"op":"trigger","newest":70,"now":100,"quiet":90,"ask":true});
        assert_eq!(process(&r).unwrap()["action"],"quiet");
        r["now"]=json!(160);
        assert_eq!(process(&r).unwrap()["action"],"confirm");
        r["manual"]=json!(true);
        assert_eq!(process(&r).unwrap()["action"],"start");
    }
}
