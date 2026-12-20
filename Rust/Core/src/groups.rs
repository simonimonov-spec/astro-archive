//! Подредба и ограничения на групите. Връзките към кадрите остават по ID.
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};

const MAX_DEPTH: usize = 8;
const MAX_GROUPS: usize = 40;
type Result<T> = std::result::Result<T, i64>;

fn name(value: &Value, limit: usize) -> Result<&str> {
    let s = value.as_str().ok_or(-2_i64)?.trim();
    if s.is_empty() || s.chars().count() > limit || s.chars().any(char::is_control) {
        return Err(-2);
    }
    Ok(s)
}

// Избираме целия клон в ред родител преди деца. При копиране имената са уникални.
fn branch(req: &Value) -> Result<Value> {
    let order = tree(req)?;
    let groups = req["groups"].as_array().ok_or(-1_i64)?;
    let root = req["branch"].as_str().ok_or(-5_i64)?;
    let target = req["target"].as_str().unwrap_or("");
    let mut ids = Vec::new();
    for row in order.as_array().ok_or(-1_i64)? {
        let id = row["id"].as_str().ok_or(-5_i64)?;
        let g = groups.iter().find(|g| g["id"]==id).ok_or(-5_i64)?;
        if id==root || ids.contains(&g["parent"].as_str().unwrap_or("")) {
            ids.push(id);
        }
    }
    if ids.is_empty() { return Err(-5); }
    if ids.contains(&target) { return Err(-8); }
    Ok(json!(ids))
}

fn unique_name(req: &Value) -> Result<Value> {
    let limit = if req["planName"]==true { 80 } else { 60 };
    let base = name(&req["unique"],limit)?;
    let taken: HashSet<_> = req["taken"].as_array().ok_or(-1_i64)?.iter()
        .filter_map(Value::as_str).map(|s|s.trim().to_lowercase()).collect();
    if !taken.contains(&base.to_lowercase()) { return Ok(json!(base)); }
    for i in 2..=taken.len()+2 {
        let suffix = format!(" ({i})");
        let prefix: String = base.chars().take(limit-suffix.len()).collect();
        let candidate = format!("{}{suffix}",prefix.trim_end());
        if !taken.contains(&candidate.to_lowercase()) { return Ok(json!(candidate)); }
    }
    Err(-6)
}

fn tree(request: &Value) -> Result<Value> {
    let mut groups = request["groups"].as_array().ok_or(-1_i64)?.clone();
    if groups.len() > MAX_GROUPS { return Err(-3); }
    let mut ids = HashSet::new();
    for g in &groups {
        let id = g["id"].as_str().ok_or(-1_i64)?;
        if id.is_empty() || !ids.insert(id.to_owned()) { return Err(-1); }
        if !matches!(g["kind"].as_str(), Some("manual" | "query")) { return Err(-4); }
        if !g["parent"].is_string() { return Err(-5); }
    }
    if let Some(id) = request["edit"].as_str() {
        let index = groups.iter().position(|g| g["id"] == id).ok_or(-5_i64)?;
        let item = &groups[index];
        let label = name(&item["name"], 60)?;
        if request["checkName"] == true && groups.iter().any(|g| {
            g["id"] != id && g["parent"] == item["parent"]
                && g["name"].as_str().is_some_and(|s| s.trim().to_lowercase() == label.to_lowercase())
        }) { return Err(-6); }
        let direction = request["shift"].as_i64().unwrap_or(0);
        if direction != 0 {
            let siblings: Vec<_> = groups.iter().enumerate()
                .filter(|(_, g)| g["parent"] == item["parent"]).map(|(i,_)| i).collect();
            let pos = siblings.iter().position(|&i| i == index).ok_or(-5_i64)?;
            let next = match direction {
                -1 => pos.checked_sub(1),
                1 => pos.checked_add(1),
                _ => return Err(-1),
            };
            if let Some(&other) = next.and_then(|n| siblings.get(n)) { groups.swap(index, other); }
        }
    }
    let mut children: HashMap<&str, Vec<&Value>> = HashMap::new();
    for g in &groups {
        let parent = g["parent"].as_str().ok_or(-5_i64)?;
        if !parent.is_empty() && !ids.contains(parent) { return Err(-5); }
        children.entry(parent).or_default().push(g);
    }
    let mut stack = vec![("", String::new(), 0_usize)];
    let mut ordered = Vec::with_capacity(groups.len());
    while let Some((id, path, depth)) = stack.pop() {
        if depth > MAX_DEPTH { return Err(-7); }
        if depth > 0 { ordered.push(json!({"id":id,"path":path,"depth":depth})); }
        if let Some(items) = children.get(id) {
            for child in items.iter().rev() {
                let label = child["name"].as_str().ok_or(-2_i64)?;
                let full = if path.is_empty() { label.to_owned() } else { format!("{path} › {label}") };
                stack.push((child["id"].as_str().ok_or(-1_i64)?, full, depth+1));
            }
        }
    }
    if ordered.len() != groups.len() { return Err(-8); }
    Ok(Value::Array(ordered))
}

// Двете граници на един интервал са едно условие и при режим „поне едно“.
fn membership(req: &Value) -> Result<Value> {
    let group = &req["group"];
    let manual = group["kind"] == "manual";
    let mode = group["match"].as_str().unwrap_or("all");
    if !matches!(mode, "all" | "any") { return Err(-10); }
    let intake = req["intake"].as_str().unwrap_or("auto");
    if !matches!(intake, "auto" | "manual" | "new") { return Err(-10); }
    let targets = &req["targets"];
    let automatic = !manual && intake != "manual" && targets.as_array().is_some_and(|t| !t.is_empty());
    let mut clauses = Vec::new();
    if group["kind"] == "query" {
        let filters = group["filters"].as_object().ok_or(-10_i64)?;
        let mut dates = json!({});
        let mut exposure = json!({});
        for (field, value) in filters {
            match field.as_str() {
                "nightFrom" | "nightTo" => dates[field] = value.clone(),
                "exposureMin" | "exposureMax" => exposure[field] = value.clone(),
                "category" | "filter" | "night" | "telescope" | "kind" | "text" | "tag" =>
                    clauses.push(json!({(field):value})),
                _ => return Err(-10),
            }
        }
        for range in [dates, exposure] {
            if range != json!({}) { clauses.push(range); }
        }
    }
    let mut policy = json!({"plan":req["id"], "group":group["id"].as_str().unwrap_or(""),
        "manual":manual, "any":mode=="any", "clauses":clauses});
    if automatic {
        policy["objects"] = targets.clone();
        if intake == "new" {
            policy["after"] = req["intakeSince"].clone();
            if !policy["after"].is_number() { return Err(-10); }
        }
    }
    Ok(policy)
}

/// Паузата и приключването пазят състава независимо от ръчното фиксиране.
pub(crate) fn accepts(group: &Value) -> bool {
    group["status"].as_str().unwrap_or("active")=="active"
        && group["locked"]!=true && group["snapshotAt"].is_null()
}

fn lifecycle(req: &Value) -> Result<Value> {
    let old = req["previous"].as_str().unwrap_or("active");
    let mut status = req["status"].as_str().ok_or(-9_i64)?;
    if !matches!(status, "active" | "paused" | "done") || (old=="done" && status=="paused") {
        return Err(-9);
    }
    let reopened = old=="done" && status=="active";
    let fixed = req["fixed"]==true;
    let end = &req["end"];
    let value = end["value"].as_f64().unwrap_or(f64::INFINITY);
    let automatic = status=="active" && !fixed && !reopened && req["type"]=="auto"
        && match end["kind"].as_str() {
            Some("frames") => req["frames"].as_f64().is_some_and(|n| n >= value),
            Some("hours") => req["seconds"].as_f64().is_some_and(|n| n >= value * 3600.0),
            Some("date") => matches!((req["today"].as_str(),end["value"].as_str()),
                                      (Some(today),Some(last)) if today > last),
            Some("goals") => req["goals"].as_array().is_some_and(|goals| !goals.is_empty()
                && goals.iter().all(|g| g["complete"]==true)),
            _ => false,
        };
    if automatic { status = "done"; }
    Ok(json!({"status":status,"snapshot":fixed || status!="active",
              "reopened":reopened,"automatic":automatic}))
}

// Не показваме 100% преди последния кадър. Излишъкът по един филтър
// не може да запълни липсващата експозиция по друг.
fn percent(fraction: f64) -> u64 {
    if fraction >= 1.0 { 100 } else { (fraction * 100.0).round().clamp(0.0,99.0) as u64 }
}

// A parent waits for its children. Each child also inherits its ancestors' prerequisites.
fn work_tasks(tasks: &[Value], req: &Value, goals_met: bool) -> Result<(u64,u64,Value)> {
    if tasks.len()>200 { return Err(-13); }
    let mut ids = HashMap::new();
    for (i,t) in tasks.iter().enumerate() {
        let id = t["id"].as_str().ok_or(-13_i64)?;
        if id.is_empty() || ids.insert(id,i).is_some() { return Err(-13); }
    }
    let mut children = vec![Vec::new();tasks.len()];
    let mut needs = vec![Vec::new();tasks.len()];
    let mut depth = vec![0;tasks.len()];
    for i in 0..tasks.len() {
        let mut node = i;
        loop {
            if let Some(deps) = tasks[node]["depends"].as_array() {
                for dep in deps {
                    let key = dep.as_str().ok_or(-13_i64)?;
                    needs[i].push(*ids.get(key).ok_or(-13_i64)?);
                }
            }
            let parent = tasks[node]["parent"].as_str().unwrap_or("");
            if parent.is_empty() { break; }
            node = *ids.get(parent).ok_or(-13_i64)?;
            if depth[i]==0 { children[node].push(i); }
            depth[i]+=1;
            if depth[i]>=MAX_DEPTH { return Err(-13); }
        }
    }
    let mut states = json!({});
    let mut done = vec![None;tasks.len()];
    let (mut count,mut complete,mut remaining) = (0,0,tasks.len());
    while remaining>0 {
        let before = remaining;
        for (i,t) in tasks.iter().enumerate() {
            if done[i].is_some() || needs[i].iter().chain(&children[i]).any(|&j| done[j].is_none()) {
                continue;
            }
            let blocked = needs[i].iter().any(|&j| done[j]==Some(false));
            let leaf = children[i].is_empty();
            let rule = &t["rule"];
            let ready = if !leaf {
                if !rule.is_null() { return Err(-14); }
                children[i].iter().all(|&j| done[j]==Some(true))
            } else if rule.is_null() {
                t["done"]==true
            } else if rule["goals"]==true {
                goals_met
            } else {
                let filter = rule["filter"].as_str().unwrap_or("");
                let data = if filter.is_empty() { &req["total"] } else { &req["filters"][filter] };
                if let Some(n) = rule["frames"].as_u64() {
                    n>0 && data["frames"].as_u64().unwrap_or(0)>=n
                } else {
                    let hours = rule["hours"].as_f64().ok_or(-14_i64)?;
                    hours>0.0 && data["seconds"].as_f64().unwrap_or(0.0)>=hours*3600.0
                }
            };
            let finished = ready && !blocked;
            done[i] = Some(finished);
            remaining-=1;
            if leaf {
                count+=1;
                complete+=u64::from(finished);
            }
            states[t["id"].as_str().unwrap()] = json!({"done":finished,"blocked":blocked,
                "depth":depth[i],"parent":!leaf,"automatic":!leaf || !rule.is_null()});
        }
        if before==remaining { return Err(-13); }
    }
    Ok((count,complete,states))
}

fn progress(req: &Value) -> Result<Value> {
    let mut goals = req["goals"].as_array().ok_or(-10_i64)?.clone();
    let mut sum = 0.0;
    let mut completed = 0;
    for goal in &mut goals {
        let filter = goal["filter"].as_str().ok_or(-10_i64)?;
        let data = if filter.is_empty() { &req["total"] } else { &req["filters"][filter] };
        let seconds = data["seconds"].as_f64().unwrap_or(0.0);
        let frames = data["frames"].as_u64().unwrap_or(0);
        let (actual, target) = if let Some(n) = goal["frames"].as_u64() {
            (frames as f64, n as f64)
        } else {
            (seconds, goal["hours"].as_f64().ok_or(-10_i64)? * 3600.0)
        };
        if target <= 0.0 || !target.is_finite() { return Err(-10); }
        let fraction = (actual / target).clamp(0.0,1.0);
        sum += fraction;
        if actual >= target { completed += 1; }
        goal["doneHours"] = (seconds/3600.0).into();
        goal["doneFrames"] = frames.into();
        goal["remaining"] = (target-actual).max(0.0).into();
        goal["complete"] = (actual>=target).into();
        goal["percent"] = percent(fraction).into();
    }
    let (tasks,done,states) = if let Some(list) = req["tasks"].as_array() {
        work_tasks(list,req,!goals.is_empty() && completed==goals.len())?
    } else {
        let count = req["tasks"].as_u64().unwrap_or(0);
        (count,req["done"].as_u64().unwrap_or(0).min(count),json!({}))
    };
    let task_progress = (tasks>0).then(|| percent(done as f64/tasks as f64));
    let overall = if goals.is_empty() { task_progress } else {
        Some(percent(sum/goals.len() as f64))
    };
    Ok(json!({"goals":goals,"goalsCompleted":completed,"progress":overall,
              "taskProgress":task_progress,"tasksLeft":tasks-done,"taskStates":states}))
}

/// SQL подава ограничен брой редове. За нощите взема най-новите първо.
/// Изчисляваме с пълната експозиция, преди да закръглим за етикетите.
// Дневникът пази препратки, без пътища или копия на архивните файлове.
fn journal(entry: &Value) -> Result<Value> {
    let title = name(&entry["title"], 120).map_err(|_| -12_i64)?;
    let body = entry["body"].as_str().ok_or(-12_i64)?.trim();
    let refs = entry["attachments"].as_array().ok_or(-12_i64)?;
    if body.chars().count() > 16000 || body.contains('\0') || refs.len() > 100 {
        return Err(-12);
    }
    let mut seen = HashSet::new();
    let mut attachments = Vec::new();
    for item in refs {
        let source = item["source"].as_str().ok_or(-12_i64)?;
        let id = item["id"].as_str().ok_or(-12_i64)?;
        if !matches!(source, "files" | "assets") || id.len() != 32
            || !id.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()) {
            return Err(-12);
        }
        if seen.insert((source,id)) {
            attachments.push(json!({"source":source,"id":id}));
        }
    }
    Ok(json!({"title":title,"body":body,"attachments":attachments}))
}

fn chart(req: &Value) -> Result<Value> {
    let rows = req["rows"].as_array().ok_or(-11_i64)?;
    let metric = req["metric"].as_str().ok_or(-11_i64)?;
    let nights = req["split"]=="night";
    let cumulative = req["cumulative"]==true;
    if rows.len()>240 || (cumulative && !nights) { return Err(-11); }
    let mut points = Vec::with_capacity(rows.len());
    let mut sum = 0.0;
    for i in 0..rows.len() {
        let row = &rows[if nights { rows.len()-1-i } else { i }];
        let raw = match metric {
            "exposure" => row["exposure"].as_f64(),
            "frames" | "files" => row["count"].as_f64(),
            _ => None,
        }.ok_or(-11_i64)?;
        sum = if cumulative { sum+raw } else { raw };
        let y = if metric=="exposure" { sum/3600.0 } else { sum };
        let key = row["value"].as_str().ok_or(-11_i64)?;
        points.push(json!({"label":if key.is_empty() {"—"} else {key}, "key":key,
            "value":(y*100.0).round()/100.0, "plot":y, "count":row["count"],
            "seconds":row["exposure"]}));
    }
    Ok(Value::Array(points))
}

pub(crate) fn process(bytes: &[u8]) -> Result<Vec<u8>> {
    let req: Value = serde_json::from_slice(bytes).map_err(|_| -1_i64)?;
    let result = if let Some(action) = req.get("automation") {
        crate::automation::process(action)?
    } else if let Some(group) = req.get("accepts") {
        json!(accepts(group))
    } else if let Some(operation) = req.get("trash") {
        crate::trash::check(operation)?
    } else if req.get("branch").is_some() {
        branch(&req)?
    } else if req.get("unique").is_some() {
        unique_name(&req)?
    } else if let Some(entry) = req.get("journal") {
        journal(entry)?
    } else if let Some(data) = req.get("chart") {
        chart(data)?
    } else if let Some(data) = req.get("progress") {
        progress(data)?
    } else if let Some(state) = req.get("lifecycle") {
        lifecycle(state)?
    } else if let Some(scope) = req.get("scope") {
        membership(scope)?
    } else if let Some(plan) = req.get("plan") {
        let label = name(&plan["name"], 80)?;
        if !matches!(plan["type"].as_str(), Some("work" | "simple" | "auto")) { return Err(-4); }
        if !matches!(plan["status"].as_str(), Some("active" | "paused" | "done")) { return Err(-9); }
        json!({"name":label})
    } else { tree(&req)? };
    serde_json::to_vec(&result).map_err(|_| -1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn branch_order_cycles_and_copy_names() {
        let mut req = json!({"branch":"a","groups":[
            {"id":"b","name":"B","parent":"a","kind":"query"},
            {"id":"a","name":"A","parent":"","kind":"manual"},
            {"id":"c","name":"C","parent":"","kind":"manual"}]});
        assert_eq!(branch(&req).unwrap(),json!(["a","b"]));
        req["target"] = json!("b");
        assert_eq!(branch(&req),Err(-8));
        assert_eq!(unique_name(&json!({"unique":"Тест","taken":["тест","Тест (2)"]})).unwrap(),"Тест (3)");
    }

    #[test]
    fn work_order_and_inherited_dependencies() {
        let mut req = json!({"goals":[],"filters":{"Ha":{"frames":2}},"tasks":[
            {"id":"child","parent":"parent","rule":{"filter":"Ha","frames":2}},
            {"id":"parent","depends":["prep"]},{"id":"prep","done":false}]});
        let p = progress(&req).unwrap();
        assert_eq!(p["tasksLeft"],2);
        assert_eq!(p["taskStates"]["child"]["blocked"],true);
        req["tasks"][2]["done"] = true.into();
        let p = progress(&req).unwrap();
        assert_eq!(p["taskProgress"],100);
        assert_eq!(p["taskStates"]["parent"]["done"],true);
        req["tasks"][2]["depends"] = json!(["child"]);
        assert_eq!(progress(&req),Err(-13));
    }

    #[test]
    fn work_rules_are_reversible() {
        let mut req = json!({"goals":[{"filter":"","frames":1}],"total":{"frames":1,"seconds":1800},
            "tasks":[{"id":"a","rule":{"goals":true}},{"id":"b","rule":{"hours":0.5}}]});
        assert_eq!(progress(&req).unwrap()["taskProgress"],100);
        req["total"] = json!({});
        assert_eq!(progress(&req).unwrap()["taskProgress"],0);
        req["tasks"][1]["parent"] = json!("b");
        assert_eq!(progress(&req),Err(-13));
    }

    #[test]
    fn journal_keeps_source_and_rejects_bad_links() {
        let id = "a".repeat(32);
        let file = json!({"source":"files","id":id});
        let mut entry = json!({"title":" M31 ", "body":"a\nb",
            "attachments":[file,file,{"source":"assets","id":id}]});
        let result = journal(&entry).unwrap();
        assert_eq!(result["title"], "M31");
        assert_eq!(result["attachments"].as_array().unwrap().len(), 2);
        entry["attachments"][0]["id"] = json!("../bad");
        assert_eq!(journal(&entry), Err(-12));
        entry["attachments"] = json!([]);
        entry["body"] = json!("ж".repeat(16001));
        assert_eq!(journal(&entry), Err(-12));
    }
    #[test]
    fn chart_preserves_short_exposures_and_time_order() {
        let mut r = json!({"split":"night","metric":"exposure","cumulative":true,
            "rows":[{"value":"02","exposure":3599,"count":3},{"value":"01","exposure":1,"count":1}]});
        let p = chart(&r).unwrap();
        assert_eq!(p[0]["label"],"01");
        assert!(p[0]["plot"].as_f64().unwrap()>0.0);
        assert_eq!(p[1]["plot"].as_f64(),Some(1.0));
        r["split"]="filter".into();
        assert_eq!(chart(&r),Err(-11));
        r["cumulative"]=false.into();
        r["rows"]=Value::Array(vec![json!({"value":"L","exposure":2,"count":1});240]);
        assert_eq!(chart(&r).unwrap().as_array().unwrap().len(),240);
        r["rows"].as_array_mut().unwrap().push(json!({}));
        assert_eq!(chart(&r),Err(-11));
    }
    #[test]
    fn pause_freeze_and_reopen_do_not_auto_finish() {
        let mut r = json!({"status":"active","type":"auto","frames":3,"end":{"kind":"frames","value":3}});
        assert_eq!(lifecycle(&r).unwrap()["status"],"done");
        r["status"]="paused".into();
        assert_eq!(lifecycle(&r).unwrap()["status"],"paused");
        r["status"]="active".into();
        r["fixed"]=true.into();
        assert_eq!(lifecycle(&r).unwrap()["automatic"],false);
        r["fixed"]=false.into();
        r["previous"]="done".into();
        assert_eq!(lifecycle(&r).unwrap()["snapshot"],false);
    }

    #[test]
    fn end_thresholds() {
        let mut r = json!({"status":"active","type":"auto","seconds":3599,
                          "end":{"kind":"hours","value":1}});
        assert_eq!(lifecycle(&r).unwrap()["automatic"],false);
        r["seconds"]=3600.into();
        assert_eq!(lifecycle(&r).unwrap()["automatic"],true);
        r["end"]=json!({"kind":"date","value":"2026-12-16"});
        r["today"]="2026-12-16".into();
        assert_eq!(lifecycle(&r).unwrap()["automatic"],false);
        r["today"]="2026-12-17".into();
        assert_eq!(lifecycle(&r).unwrap()["automatic"],true);
        r["end"]=json!({"kind":"goals"});
        r["goals"]=json!([]);
        assert_eq!(lifecycle(&r).unwrap()["automatic"],false);
        r["goals"]=json!([{"complete":true}]);
        assert_eq!(lifecycle(&r).unwrap()["automatic"],true);
    }

    #[test]
    fn mixed_goals_use_capped_fractions() {
        let r = json!({"goals":[{"filter":"Ha","hours":1},{"filter":"OIII","frames":4}],
            "filters":{"Ha":{"seconds":7200},"OIII":{"frames":1}},"tasks":2,"done":2});
        let p = progress(&r).unwrap();
        assert_eq!(p["progress"],63);
        assert_eq!(p["taskProgress"],100);
        assert_eq!(p["goals"][1]["remaining"].as_f64(),Some(3.0));
        assert_eq!(p["goalsCompleted"],1);
        assert_eq!(percent(0.99999),99);
    }

    #[test]
    fn missing_filter_and_empty_goals() {
        let mut r = json!({"goals":[{"filter":"L","frames":1}],"filters":{}});
        assert_eq!(progress(&r).unwrap()["progress"],0);
        r["goals"]=json!([]);
        assert!(progress(&r).unwrap()["progress"].is_null());
    }
    #[test]
    fn ranges_remain_paired_and_manual_groups_ignore_targets() {
        let mut req = json!({"id":"p","intake":"new","intakeSince":42,"targets":["M31"],
            "group":{"id":"g","kind":"query","match":"any","filters":{
                "nightFrom":"2026-01-01","nightTo":"2026-01-31","filter":"Ha",
                "exposureMin":10,"exposureMax":20}}});
        let scope = membership(&req).unwrap();
        assert_eq!(scope["clauses"].as_array().unwrap().len(),3);
        assert_eq!(scope["after"],42);
        req["group"]["kind"] = "manual".into();
        assert!(membership(&req).unwrap().get("objects").is_none());
        req["group"]["match"] = "bad".into();
        assert_eq!(membership(&req),Err(-10));
    }
    fn node(id: usize, parent: &str) -> Value {
        json!({"id":id.to_string(),"parent":parent,"kind":"manual","name":format!("Група {id}")})
    }
    #[test]
    fn nested_and_reordered() {
        let mut req = json!({"groups":[node(2,"1"),node(1,""),node(3,"")]});
        assert_eq!(tree(&req).unwrap()[1]["path"], "Група 1 › Група 2");
        req["edit"] = "1".into();
        req["shift"] = 1.into();
        let order = tree(&req).unwrap();
        assert_eq!(order[0]["id"], "3");
        assert_eq!(order[2]["id"], "2");
    }
    #[test]
    fn invalid_links_and_limits() {
        assert_eq!(tree(&json!({"groups":[node(1,"2"),node(2,"1")]})),Err(-8));
        assert_eq!(tree(&json!({"groups":[node(1,"2")]})),Err(-5));
        let mut nodes = vec![node(1,"")];
        for i in 2..=9 { nodes.push(node(i,&(i-1).to_string())); }
        assert_eq!(tree(&json!({"groups":nodes})),Err(-7));
        nodes.pop();
        assert!(tree(&json!({"groups":nodes})).is_ok());
        let flat: Vec<_> = (0..41).map(|i|node(i,"")).collect();
        assert!(tree(&json!({"groups":&flat[..40]})).is_ok());
        assert_eq!(tree(&json!({"groups":flat})),Err(-3));
    }
}
