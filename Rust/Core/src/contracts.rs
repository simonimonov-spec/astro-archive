//! Проверка на данните, които плъгин подава на ядрото: декларативен интерфейс, стойности от него,
//! тема, действия след отговор, блок за автоматизацията и място на допълнение в манифеста.
//! Правилата и текстовете на грешките са тези на Core/plugins/contracts.py преди преместването
//! (сравнени в Workspace/contracts-parity.py). Python остава само за data_only (обектите на Python
//! стават JSON) и за декодирането на PNG изображенията с Pillow.
use serde_json::{Map,Value,json};

type R<T>=Result<T,String>;

fn fail<T>(message:&str)->R<T> { Err(message.to_string()) }

const UI_TYPES:[&str;15]=["button","frames","table","list","text","select","checkbox","number","input","textarea","chart","group","metric","console","image"];
const INSIDE:&[&str]=&["append","prepend","replace"];
const AROUND:&[&str]=&["append","prepend","replace","before","after"];
const SIBLING:&[&str]=&["before","after"];
const ANCHORS:[(&str,&[&str]);13]=[
    ("header.actions",SIBLING),("archive.heading",INSIDE),("archive.actions",AROUND),("archive.layout",SIBLING),
    ("archive.sidebar",INSIDE),("archive.navigation",SIBLING),("archive.summary",AROUND),("archive.toolbar",INSIDE),
    ("archive.empty",INSIDE),("archive.footer",INSIDE),("archive.location",AROUND),
    ("viewer.sidebar",INSIDE),("settings.appearance",INSIDE)];
const PRESENTATIONS:[&str;3]=["panel","inline","bare"];
const THEME_COLORS:[&str;14]=["background","surface","surface-raised","surface-hover","border","text","muted","accent","accent-surface","on-accent","success","warning","error","error-surface"];
const THEME_SIZES:[(&str,i64,i64);3]=[("radius",0,32),("space",2,24),("font-size",10,22)];
const SETTINGS_TABS:[&str;5]=["appearance","customization","plugins","language","diagnostics"];
const TONES:[&str;5]=["normal","primary","warning","success","error"];

// Python-like views of JSON values ------------------------------------------------------------

/// Дължина в знаци, както len() на Python.
fn length(text:&str)->usize { text.chars().count() }

fn text_of(value:Option<&Value>)->Option<&str> { value.and_then(Value::as_str) }

/// type(x) is int: число без точка и степен (bool не е число в JSON).
fn is_int(value:&Value)->bool {
    matches!(value,Value::Number(n) if !n.to_string().contains(['.','e','E']))
}

/// type(x) in (int, float).
fn is_number(value:Option<&Value>)->bool { matches!(value,Some(Value::Number(_))) }

fn number(value:&Value)->f64 { value.as_f64().unwrap_or(f64::NAN) }

/// type(x) in (str, int, float, bool, NoneType); липсваща стойност е None.
fn is_scalar(value:Option<&Value>)->bool { !matches!(value,Some(Value::Array(_)|Value::Object(_))) }

/// str(x) на Python за текстовете на грешките.
fn python_text(value:Option<&Value>)->String {
    match value {
        None|Some(Value::Null)=>"None".into(),
        Some(Value::Bool(true))=>"True".into(),
        Some(Value::Bool(false))=>"False".into(),
        Some(Value::String(text))=>text.clone(),
        Some(other)=>other.to_string(),
    }
}

fn truthy(value:&Value)->bool {
    match value {
        Value::Null=>false,
        Value::Bool(b)=>*b,
        Value::Number(n)=>n.as_f64().is_some_and(|v|v!=0.0),
        Value::String(s)=>!s.is_empty(),
        Value::Array(a)=>!a.is_empty(),
        Value::Object(o)=>!o.is_empty(),
    }
}

/// str.strip() на Python: и разделителите U+001C…U+001F, които Rust не смята за интервал.
fn strip(text:&str)->&str { text.trim_matches(|c:char|c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)) }

fn one_of(value:Option<&Value>,allowed:&[&str])->bool { text_of(value).is_some_and(|t|allowed.contains(&t)) }

/// Ключовете на обекта извън позволените, в реда на обекта.
fn extra<'a>(object:&'a Map<String,Value>,allowed:&[&str])->Vec<&'a str> {
    object.keys().map(String::as_str).filter(|k|!allowed.contains(k)).collect()
}

// Regular expressions of the Python code, as character classes --------------------------------

fn lower(c:char)->bool { c.is_ascii_lowercase() }
fn letter(c:char)->bool { c.is_ascii_alphabetic() }
fn alnum(c:char)->bool { c.is_ascii_alphanumeric() }

/// Първи знак от `first`, после от 0 до `most` знака от `rest`.
fn pattern(text:&str,first:fn(char)->bool,rest:fn(char)->bool,most:usize)->bool {
    let mut chars=text.chars();
    chars.next().is_some_and(first) && { let tail:Vec<char>=chars.collect();tail.len()<=most && tail.into_iter().all(rest) }
}

/// ^[a-zA-Z][a-zA-Z0-9_-]{0,63}$
fn element_id(text:&str)->bool { pattern(text,letter,|c|alnum(c)||c=='_'||c=='-',63) }
/// [a-z][a-z0-9_.-]{0,119}
fn command(text:&str)->bool { pattern(text,lower,|c|lower(c)||c.is_ascii_digit()||"_.-".contains(c),119) }
/// [a-zA-Z0-9_-]{1,120}
fn archive_id(text:&str)->bool { (1..=120).contains(&length(text)) && text.chars().all(|c|alnum(c)||c=='_'||c=='-') }
/// #[0-9a-fA-F]{6}
fn colour(text:&str)->bool { text.len()==7 && text.starts_with('#') && text[1..].chars().all(|c|c.is_ascii_hexdigit()) }
/// [a-f0-9]{64}
fn asset_id(text:&str)->bool { text.len()==64 && text.chars().all(|c|c.is_ascii_digit()||('a'..='f').contains(&c)) }

// Theme, actions, automation block, manifest placement -------------------------------------------

/// theme_tokens: само токени на дизайна, никога селектори или CSS.
pub(crate) fn theme(value:&Value,scope:&Value)->R<Value> {
    let scope=match scope.as_str() { Some(s@("plugin"|"app"))=>s, _=>return fail("Темата е за „plugin“ или „app“.") };
    let Some(tokens)=value.as_object().filter(|t|t.len()<=THEME_COLORS.len()+THEME_SIZES.len()) else { return fail("Темата трябва да е обект с токени."); };
    let mut result=Map::new();
    for (name,token) in tokens {
        if THEME_COLORS.contains(&name.as_str()) {
            match token.as_str() { Some(t) if colour(t)=>{ result.insert(name.clone(),json!(t.to_lowercase())); }, _=>return Err(format!("Цветът на темата трябва да е #rrggbb: {name}")) }
        } else if let Some(&(_,low,high))=THEME_SIZES.iter().find(|s|s.0==name) {
            if !is_int(token) || !(low as f64..=high as f64).contains(&number(token)) { return Err(format!("Размерът {name} трябва да е цяло число {low}–{high}.")); }
            result.insert(name.clone(),token.clone());
        } else { return Err(format!("Непознат токен на темата: {name}")); }
    }
    Ok(json!({"scope":scope,"tokens":result}))
}

/// ui_actions: определените действия, които отговорът на плъгин може да поиска от интерфейса.
pub(crate) fn actions(value:&Value)->R<Value> {
    let Some(list)=value.as_array().filter(|l|l.len()<=16) else { return fail("UI действията трябва да са списък до 16 елемента."); };
    let text=|v:Option<&Value>,limit:usize|->R<()> { match text_of(v) { Some(t) if length(t)<=limit=>Ok(()), _=>fail("Невалиден текст в UI действие.") } };
    for action in list {
        let Some((a,kind))=action.as_object().and_then(|a|a.get("type").and_then(Value::as_str).map(|k|(a,k))) else { return fail("Невалидно UI действие."); };
        let allowed:&[&str]=match kind {
            "message"|"copy"=>&["text"],"navigate"=>&["route"],"open-archive"=>&["archiveId","relativePath"],
            "open-settings"=>&["tab"],"open-contribution"=>&["contributionId"],"refresh"=>&["target"],"choose-archive-source"=>&["archiveId"],
            "create-archive"=>&["template"],"open-work"=>&["session","relative","title"],
            _=>return Err(format!("Непознато UI действие: {kind}")),
        };
        if a.keys().any(|k|k!="type" && !allowed.contains(&k.as_str())) { return fail("Непозволени свойства на UI действие."); }
        match kind {
            "message"=>text(a.get("text"),500)?,
            "copy"=>text(a.get("text"),100_000)?,
            "navigate" if !one_of(a.get("route"),&["archive","plans","tools"])=>return fail("Непознат изглед."),
            "open-archive"|"choose-archive-source"=>{
                if !text_of(a.get("archiveId")).is_some_and(archive_id) { return fail("Невалиден архив."); }
                if kind=="open-archive" { text(Some(a.get("relativePath").unwrap_or(&json!(""))),2000)?; }
            }
            "create-archive" if !text_of(a.get("template")).is_some_and(archive_id)=>return fail("Невалиден шаблон за архив."),
            "open-work"=>{
                if !text_of(a.get("session")).is_some_and(|t|t.len()==32 && t.chars().all(|c|c.is_ascii_digit()||('a'..='f').contains(&c))) { return fail("Невалидна работна сесия."); }
                text(a.get("relative"),500)?;text(a.get("title"),200)?;
            }
            "open-settings" if !one_of(a.get("tab"),&SETTINGS_TABS)=>return fail("Непознат раздел с настройки."),
            "open-contribution" if !text_of(a.get("contributionId")).is_some_and(|t|pattern(t,lower,|c|lower(c)||c.is_ascii_digit()||c=='_'||c=='-',63))=>return fail("Невалидно поле."),
            "refresh" if !one_of(a.get("target"),&["archive","plugins"])=>return fail("Непознато опресняване."),
            _=>{}
        }
    }
    Ok(value.clone())
}

/// automation_block: блок, който възможност на плъгин предлага на автоматизацията.
pub(crate) fn block(value:&Value)->R<Value> {
    fn text(item:Option<&Value>,limit:usize,required:bool)->R<String> {
        if !required && matches!(item,None|Some(Value::Null)) { return Ok(String::new()); }
        match text_of(item) { Some(t) if !strip(t).is_empty() && length(t)<=limit=>Ok(strip(t).to_string()), _=>fail("Невалиден текст в блока на плъгина.") }
    }
    let Some(v)=value.as_object().filter(|v|v.keys().all(|k|["name","role","note","settings"].contains(&k.as_str()))) else { return fail("Невалиден блок за автоматизацията."); };
    let role=v.get("role").cloned().unwrap_or(json!(""));
    if truthy(&role) && !role.as_str().is_some_and(|r|pattern(r,lower,|c|lower(c)||c.is_ascii_digit()||c=='-',31)) { return fail("Невалидна роля на блока."); }
    let settings=v.get("settings").cloned().unwrap_or(json!([]));
    let Some(settings)=settings.as_array().filter(|s|s.len()<=6) else { return fail("Блокът има до 6 настройки."); };
    let mut clean=Vec::new();let mut keys=Vec::new();
    for item in settings {
        // str(item.get('key', '')): None, True и False минават шаблона като текст, както преди.
        let valid=item.as_object().filter(|i|{
            let key=match i.get("key") { None=>String::new(), Some(Value::String(s))=>s.clone(), Some(k @ (Value::Null|Value::Bool(_)))=>python_text(Some(k)), Some(_)=>String::new() };
            pattern(&key,letter,alnum,31) && one_of(i.get("type"),&["number","checkbox"])
        });
        let Some(i)=valid else { return fail("Невалидна настройка на блока."); };
        let mut entry=Map::new();
        entry.insert("key".into(),i["key"].clone());
        entry.insert("label".into(),json!(text(i.get("label"),80,true)?));
        entry.insert("type".into(),i["type"].clone());
        if i["type"]=="checkbox" { entry.insert("default".into(),json!(i.get("default")==Some(&Value::Bool(true)))); }
        else {
            let n=[i.get("min"),i.get("max"),i.get("default")];
            if !n.iter().all(|v|is_number(*v)) || !{ let [a,b,c]=n.map(|v|number(v.unwrap()));a<=c && c<=b } { return fail("Числовата настройка иска min ≤ default ≤ max."); }
            for (name,value) in ["min","max","default"].iter().zip(n) { entry.insert((*name).into(),value.unwrap().clone()); }
        }
        keys.push(i["key"].to_string());clean.push(Value::Object(entry));
    }
    keys.sort();keys.dedup();
    if keys.len()!=clean.len() { return fail("Две настройки с едно име."); }
    Ok(json!({"name":text(v.get("name"),60,true)?,"role":role,"note":text(v.get("note"),300,false)?,"settings":clean}))
}

/// contribution_layout: мястото на допълнение от манифеста в интерфейса.
pub(crate) fn layout(c:&Value)->R<Value> {
    let Some(c)=c.as_object() else { return fail("Невалидно визуално допълнение."); };
    if c.get("slot").and_then(Value::as_str)==Some("anchor") {
        let anchor=c.get("anchor");
        let Some(&(name,modes))=text_of(anchor).and_then(|a|ANCHORS.iter().find(|x|x.0==a)) else { return Err(format!("Непозната котва в интерфейса: {}",python_text(anchor))); };
        if !one_of(Some(c.get("mode").unwrap_or(&json!("append"))),modes) { return Err(format!("Котвата {name} приема: {}",modes.join(", "))); }
        if !one_of(Some(c.get("presentation").unwrap_or(&json!("bare"))),&PRESENTATIONS) { return fail("Невалиден изглед на допълнението."); }
    } else if ["anchor","mode","presentation"].iter().any(|k|c.contains_key(*k)) { return fail("anchor, mode и presentation са само за slot „anchor“."); }
    if let Some(ids)=c.get("archiveIds") {
        let good=c.get("slot").and_then(Value::as_str)==Some("anchor") && c.get("anchor").and_then(Value::as_str)==Some("archive.location")
            && ids.as_array().is_some_and(|l|{
                let texts:Vec<&str>=l.iter().filter_map(Value::as_str).collect();
                (1..=100).contains(&l.len()) && texts.len()==l.len() && texts.iter().all(|t|archive_id(t))
                    && { let mut u=texts.clone();u.sort_unstable();u.dedup();u.len()==texts.len() }
            });
        if !good { return fail("archiveIds трябва да е списък с уникални архиви за archive.location."); }
    }
    Ok(Value::Null)
}

// Declarative interface -------------------------------------------------------------------------

/// ui_document без data_only и без декодирането на PNG (остават в Python, преди и след това).
pub(crate) fn document(elements:&Value)->R<Value> {
    if !elements.is_array() { return fail("UI документът трябва да е списък."); }
    let mut seen=std::collections::HashSet::new();
    validate(elements,0,&mut seen)?;
    Ok(Value::Null)
}

fn validate(items:&Value,depth:usize,seen:&mut std::collections::HashSet<String>)->R<()> {
    if depth>6 { return fail("Прекалено вложен интерфейс."); }
    let Some(items)=items.as_array() else { return fail("UI елементите трябва да са списък."); };
    for item in items {
        let Some(e)=item.as_object() else { return fail("Невалиден UI елемент."); };
        let (Some(kind),Some(id))=(text_of(e.get("type")),text_of(e.get("id"))) else { return fail("Невалиден UI елемент."); };
        if !UI_TYPES.contains(&kind) || !element_id(id) { return fail("Невалиден UI елемент."); }
        if !seen.insert(id.to_string()) { return fail("Повторен UI идентификатор."); }
        if seen.len()>200 { return fail("Максимум 200 UI елемента на поле."); }
        let own:&[&str]=match kind {
            "text"=>&["value","tone"],"metric"=>&["value","unit","tone"],
            "input"|"textarea"=>&["value","placeholder","maxLength","command"],"number"=>&["value","min","max","step","command"],
            "checkbox"=>&["value","command"],"select"=>&["value","options","command","presentation"],
            "button"=>&["command","tone","action","icon"],"group"=>&["children","presentation"],"console"=>&["value"],"image"=>&["value","assetId"],
            "frames"=>&["columns","rows","groups","x","y","value","command"],
            "table"=>&["columns","rows","command"],"chart"=>&["chartType","series","xLabel","yLabel"],
            _=>&["items","command","actionLabel"],
        };
        let mut allowed=vec!["type","id","label","help","visible","disabled","span"];allowed.extend_from_slice(own);
        let unknown=extra(e,&allowed);
        if !unknown.is_empty() { return Err(format!("Непозволени свойства на UI елемент: {}",unknown.join(", "))); }
        for key in ["label","help","placeholder","unit"] {
            if e.get(key).is_some_and(|v|!v.as_str().is_some_and(|t|length(t)<=4000)) { return fail("Невалиден текст в UI."); }
        }
        if e.get("command").is_some_and(|v|!v.as_str().is_some_and(command)) { return fail("Невалидна UI команда."); }
        for key in ["visible","disabled"] {
            if e.get(key).is_some_and(|v|!v.is_boolean()) { return Err(format!("Очаква се булева стойност за {key}")); }
        }
        if e.get("span").is_some_and(|v|!(is_int(v) && (number(v)==1.0 || number(v)==2.0))) { return fail("Невалидна ширина на UI поле."); }
        if e.contains_key("tone") && !one_of(e.get("tone"),&TONES) { return fail("Невалиден стил на поле."); }
        if (kind=="text" || kind=="metric") && !is_scalar(e.get("value")) { return fail("Очаква се текст или число за показване."); }
        if kind=="console" && !e.get("value").map_or(Some(""),Value::as_str).is_some_and(|t|length(t)<=100_000) { return fail("Невалидна конзола."); }
        if kind=="image" {
            if let Some(asset)=e.get("assetId") {
                if e.contains_key("value") || !asset.as_str().is_some_and(asset_id) { return fail("Невалиден ресурс за изображение."); }
                continue;
            }
            let value=e.get("value").map_or(Some(""),Value::as_str);
            if !value.is_some_and(|v|v.starts_with("data:image/png;base64,") && length(v)<=2_000_000) { return fail("Изображението трябва да е PNG данни."); }
        }
        if kind=="input" || kind=="textarea" {
            let most=if kind=="textarea" { 64000.0 } else { 4000.0 };
            let max_length=e.get("maxLength").cloned().unwrap_or(json!(4000));
            if !is_int(&max_length) || !(1.0..=most).contains(&number(&max_length)) { return fail("Невалидна дължина на текстов вход."); }
            if e.get("value").is_some_and(|v|!v.as_str().is_some_and(|t|length(t) as f64<=number(&max_length))) { return fail("Невалиден начален текст."); }
        }
        if kind=="checkbox" && e.get("value").is_some_and(|v|!v.is_boolean()) { return fail("Невалидна начална отметка."); }
        if kind=="number" {
            if ["min","max","step","value"].iter().any(|k|e.contains_key(*k) && !is_number(e.get(*k))) { return fail("Невалидно числово свойство."); }
            let get=|k:&str,d:f64|e.get(k).map_or(d,number);
            let (low,high)=(get("min",f64::NEG_INFINITY),get("max",f64::INFINITY));
            if low>high || get("step",1.0)<=0.0 { return fail("Невалиден числов интервал."); }
            if let Some(v)=e.get("value") { if !(low<=number(v) && number(v)<=high) { return fail("Началната стойност е извън интервала."); } }
        }
        if kind=="group" && !one_of(Some(e.get("presentation").unwrap_or(&json!("stacked"))),&["stacked","row","rail"]) { return fail("Невалиден изглед на група."); }
        if kind=="group" && one_of(e.get("presentation"),&["rail"]) { rail(e,depth)?; }
        if kind=="group" { validate(e.get("children").unwrap_or(&json!([])),depth+1,seen)?; }
        if kind=="select" { select(e)?; }
        if kind=="button" && e.contains_key("action") && (e.contains_key("command") || !one_of(e.get("action"),&["quick-view"])) { return fail("Непознато действие на бутон."); }
        if e.get("icon").is_some_and(|v|!v.as_str().is_some_and(|t|pattern(t,lower,lower,19))) { return fail("Невалидна икона на бутон."); }
        if kind=="table" { table(e)?; }
        if kind=="frames" { frames(e)?; }
        if kind=="list" { list(e)?; }
        if kind=="chart" { chart(e)?; }
    }
    Ok(())
}

/// Лентата вляво на инструмент: бутони с икона и дума под нея, най-отгоре в документа.
fn rail(e:&Map<String,Value>,depth:usize)->R<()> {
    let buttons=e.get("children").map_or(Some(&[][..]),|c|c.as_array().map(Vec::as_slice));
    let good=buttons.is_some_and(|b|b.iter().all(|b|b.get("type").and_then(Value::as_str)==Some("button")
        && b.get("label").and_then(Value::as_str).is_some_and(|t|(1..=12).contains(&length(t))) && (b.get("icon").is_some() || b.get("action").is_some())));
    if depth>0 || !good { return fail("Лентата е най-отгоре и има само бутони с икона и дума до 12 знака."); }
    Ok(())
}

fn select(e:&Map<String,Value>)->R<()> {
    if !one_of(Some(e.get("presentation").unwrap_or(&json!("dropdown"))),&["dropdown","segments","beside"]) { return fail("Невалиден изглед на поле за избор."); }
    let options=e.get("options").cloned().unwrap_or(json!([]));
    let values:Option<Vec<&str>>=options.as_array().filter(|o|o.len()<=1000).and_then(|o|o.iter().map(|o|{
        let o=o.as_object()?;
        (o.keys().all(|k|k=="value"||k=="label") && o.get("label").is_some_and(Value::is_string)).then(||text_of(o.get("value")))?
    }).collect());
    let Some(values)=values else { return fail("Невалидни опции за избор."); };
    let mut unique=values.clone();unique.sort_unstable();unique.dedup();
    if unique.len()!=values.len() || e.get("value").is_some_and(|v|!v.as_str().is_some_and(|v|values.contains(&v))) { return fail("Повторена опция или невалиден начален избор."); }
    Ok(())
}

fn table(e:&Map<String,Value>)->R<()> {
    let columns=e.get("columns").cloned().unwrap_or(json!([]));
    let keys:Option<Vec<&str>>=columns.as_array().filter(|c|(1..=40).contains(&c.len())).and_then(|c|c.iter().map(|c|{
        let c=c.as_object()?;
        let key=text_of(c.get("key")).filter(|k|element_id(k))?;
        (c.get("label").is_some_and(Value::is_string) && one_of(Some(c.get("format").unwrap_or(&json!("text"))),&["text","number","exposure"])
            && c.keys().all(|k|["key","label","format"].contains(&k.as_str()))).then_some(key)
    }).collect());
    let Some(keys)=keys else { return fail("Невалидни колони на таблица."); };
    let mut unique=keys.clone();unique.sort_unstable();unique.dedup();
    if unique.len()!=keys.len() { return fail("Повторена колона."); }
    let rows=e.get("rows").cloned().unwrap_or(json!([]));
    let Some(rows)=rows.as_array().filter(|r|r.len()<=10000 && r.iter().all(Value::is_object)) else { return fail("Невалидни редове на таблица."); };
    if rows.iter().any(|r|keys.iter().any(|k|!is_scalar(r.get(*k)))) { return fail("Клетките на таблицата трябва да съдържат текст или числа."); }
    Ok(())
}

/// Frames of the archive on a chart and in a table, which the program links with its quick view.
fn frames(e:&Map<String,Value>)->R<()> {
    let known=|v:Option<&Value>,allowed:&[&str]|v.and_then(Value::as_object).filter(|o|o.keys().all(|k|allowed.contains(&k.as_str()))).cloned();
    let list=|key:&str,most:usize|e.get(key).map_or(Some(vec![]),|v|v.as_array().filter(|v|v.len()<=most).cloned());
    let mut keys=std::collections::HashSet::new();
    for c in list("columns",20).ok_or("Невалидни колони на кадрите.")? {
        let ok=known(Some(&c),&["key","label","format","tint"]).is_some_and(|c|text_of(c.get("key")).is_some_and(|k|element_id(k) && keys.insert(k.to_string()))
            && c.get("label").is_some_and(Value::is_string) && c.get("tint").is_none_or(Value::is_boolean) && one_of(Some(c.get("format").unwrap_or(&json!("text"))),&["text","number","exposure","time"]));
        if !ok { return fail("Невалидни колони на кадрите."); }
    }
    let mut groups=std::collections::HashSet::new();
    for g in list("groups",20).ok_or("Невалидни групи на кадрите.")? {
        let ok=known(Some(&g),&["id","label","color","plain"]).is_some_and(|g|text_of(g.get("id")).is_some_and(|k|element_id(k) && groups.insert(k.to_string()))
            && g.get("label").is_some_and(Value::is_string) && text_of(g.get("color")).is_some_and(colour) && g.get("plain").is_none_or(Value::is_boolean));
        if !ok { return fail("Невалидни групи на кадрите."); }
    }
    for axis in ["x","y"] {
        if !known(e.get(axis),&["key","label","format"]).is_some_and(|a|text_of(a.get("key")).is_some_and(element_id) && a.get("label").is_some_and(Value::is_string)
            && one_of(Some(a.get("format").unwrap_or(&json!("number"))),&["number","time"])) { return fail("Невалидна ос на кадрите."); }
    }
    let mut ids=std::collections::HashSet::new();
    for r in list("rows",10000).ok_or("Невалидни редове на кадрите.")? {
        let ok=r.as_object().is_some_and(|r|text_of(r.get("id")).is_some_and(|id|(1..=80).contains(&length(id)) && ids.insert(id.to_string())) && r.get("name").is_some_and(Value::is_string)
            && r.get("group").is_none_or(|g|g.as_str().is_some_and(|g|groups.contains(g))) && r.get("color").is_none_or(|c|c.as_str().is_some_and(colour)) && r.values().all(|v|is_scalar(Some(v))));
        if !ok { return fail("Невалидни редове на кадрите."); }
    }
    if e.get("value").is_some_and(|v|!v.as_str().is_some_and(|v|ids.contains(v))) { return fail("Избраният кадър не е в списъка."); }
    Ok(())
}

fn list(e:&Map<String,Value>)->R<()> {
    let items=e.get("items").cloned().unwrap_or(json!([]));
    let Some(items)=items.as_array().filter(|i|i.len()<=1000) else { return fail("Невалиден списък на плъгин."); };
    let mut ids=std::collections::HashSet::new();
    for item in items {
        let Some(i)=item.as_object().filter(|i|i.keys().all(|k|["id","label","description","status","tone","disabled"].contains(&k.as_str()))) else { return fail("Невалиден ред на списък."); };
        let id=text_of(i.get("id")).filter(|t|pattern(t,alnum,|c|alnum(c)||":_-".contains(c),119));
        if !id.is_some_and(|t|ids.insert(t.to_string())) { return fail("Невалиден или повторен идентификатор в списъка."); }
        for key in ["label","description","status"] {
            if i.get(key).is_some_and(|v|!v.as_str().is_some_and(|t|length(t)<=4000)) { return fail("Невалиден текст в списъка."); }
        }
        if !one_of(Some(i.get("tone").unwrap_or(&json!("normal"))),&["normal","primary","success","warning","error"]) { return fail("Невалиден стил в списъка."); }
        if i.get("disabled").is_some_and(|v|!v.is_boolean()) { return fail("Невалидно състояние на списък."); }
    }
    if e.get("actionLabel").is_some_and(|v|!v.as_str().is_some_and(|t|length(t)<=120)) { return fail("Невалидно действие на списък."); }
    Ok(())
}

fn chart(e:&Map<String,Value>)->R<()> {
    if !one_of(Some(e.get("chartType").unwrap_or(&json!("line"))),&["line","scatter","bar"]) { return fail("Неподдържан вид диаграма."); }
    let series=e.get("series").cloned().unwrap_or(json!([]));
    let Some(series)=series.as_array().filter(|s|s.len()<=12) else { return fail("Прекалено много серии."); };
    for s in series {
        let Some(s)=s.as_object().filter(|s|s.keys().all(|k|["name","color","points"].contains(&k.as_str())) && s.get("name").is_none_or(Value::is_string)) else { return fail("Невалидна серия."); };
        if s.get("color").is_some_and(|c|!c.as_str().is_some_and(colour)) { return fail("Невалиден цвят."); }
        let points=s.get("points").cloned().unwrap_or(json!([]));
        let Some(points)=points.as_array().filter(|p|p.len()<=5000) else { return fail("Максимум 5000 точки на серия."); };
        if points.iter().any(|p|!p.as_object().is_some_and(|p|p.keys().all(|k|["x","y","label"].contains(&k.as_str())) && is_number(p.get("x")) && is_number(p.get("y")))) { return fail("Невалидни координати."); }
    }
    Ok(())
}

/// ui_values: стойностите, които интерфейсът изпраща на плъгина, срещу вече приетия документ.
pub(crate) fn values(elements:&Value,values:&Value)->R<Value> {
    let Some(values)=values.as_object() else { return fail("Невалидни стойности от UI."); };
    let mut fields=std::collections::HashMap::new();
    fn visit<'a>(items:&'a Value,fields:&mut std::collections::HashMap<&'a str,&'a Map<String,Value>>) {
        for e in items.as_array().into_iter().flatten().filter_map(Value::as_object) {
            match text_of(e.get("type")) {
                Some("group")=>visit(e.get("children").unwrap_or(&Value::Null),fields),
                Some("input"|"textarea"|"number"|"select"|"checkbox")=>{ if let Some(id)=text_of(e.get("id")) { fields.insert(id,e); } }
                _=>{}
            }
        }
    }
    visit(elements,&mut fields);
    if values.keys().any(|k|!fields.contains_key(k.as_str())) { return fail("Непознато поле във входа на плъгин."); }
    for (key,value) in values {
        let field=fields[key.as_str()];
        match text_of(field.get("type")).unwrap_or("") {
            "checkbox" if !value.is_boolean()=>return fail("Очаква се отметка."),
            kind @ ("input"|"textarea")=>{
                let most=(if kind=="textarea" { 64000.0_f64 } else { 4000.0 }).min(field.get("maxLength").map_or(4000.0,number));
                if !value.as_str().is_some_and(|t|length(t) as f64<=most) { return fail("Невалиден текстов вход."); }
            }
            "number"=>{
                let ok=value.is_number() && number(value)>=field.get("min").map_or(f64::NEG_INFINITY,number) && number(value)<=field.get("max").map_or(f64::INFINITY,number);
                if !ok { return fail("Числото е извън разрешените граници."); }
            }
            "select"=>{
                let found=field.get("options").and_then(Value::as_array).into_iter().flatten().any(|o|o.get("value")==Some(value));
                if !found { return fail("Непозната избрана стойност."); }
            }
            _=>{}
        }
    }
    Ok(Value::Object(values.clone()))
}

/// {"kind": "theme" | "actions" | "block" | "layout" | "document" | "values", "value", "scope", "elements"}
/// → {"ok": резултат} или {"error": текст за потребителя}.
pub(crate) fn process(bytes:&[u8])->Result<Vec<u8>,i64> {
    let req:Value=serde_json::from_slice(bytes).map_err(|_|-1_i64)?;
    let value=&req["value"];
    let result=match req["kind"].as_str() {
        Some("theme")=>theme(value,&req["scope"]),
        Some("actions")=>actions(value),
        Some("block")=>block(value),
        Some("layout")=>layout(value),
        Some("document")=>document(value),
        Some("values")=>values(&req["elements"],value),
        _=>return Err(-2),
    };
    let reply=match result { Ok(v)=>json!({"ok":v}), Err(message)=>json!({"error":message}) };
    serde_json::to_vec(&reply).map_err(|_|-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn interface_rules() {
        let good=json!([{"type":"group","id":"g","children":[
            {"type":"number","id":"n","min":1,"max":5,"value":2.5},
            {"type":"select","id":"s","options":[{"value":"a","label":"A"}],"value":"a"},
            {"type":"table","id":"t","columns":[{"key":"c","label":"C"}],"rows":[{"c":1}]}]}]);
        assert!(document(&good).is_ok());
        assert_eq!(document(&json!([{"type":"text","id":"a"},{"type":"text","id":"a"}])).unwrap_err(),"Повторен UI идентификатор.");
        assert_eq!(document(&json!([{"type":"text","id":"a","span":true}])).unwrap_err(),"Невалидна ширина на UI поле.");
        assert_eq!(document(&json!([{"type":"text","id":"a","value":[1]}])).unwrap_err(),"Очаква се текст или число за показване.");
        assert_eq!(document(&json!([{"type":"input","id":"a","maxLength":4000.0}])).unwrap_err(),"Невалидна дължина на текстов вход.");
        assert!(values(&good,&json!({"n":3})).is_ok());
        assert_eq!(values(&good,&json!({"n":9})).unwrap_err(),"Числото е извън разрешените граници.");
        assert_eq!(values(&good,&json!({"x":1})).unwrap_err(),"Непознато поле във входа на плъгин.");
    }

    #[test]
    fn frames_of_a_plugin() {
        let good=json!({"type":"frames","id":"night","command":"choose","value":"f1","x":{"key":"when","label":"Време","format":"time"},"y":{"key":"count","label":"Звезди"},
            "columns":[{"key":"found","label":"Находка","tint":true},{"key":"when","label":"Час","format":"time"}],"groups":[{"id":"cloud","label":"Облак","color":"#ffb454"},{"id":"good","label":"Добри","color":"#5bd08a","plain":true}],
            "rows":[{"id":"f1","name":"a.fit","group":"cloud","found":"Облак","when":1.8e9,"count":697},{"id":"f2","name":"b.fit","group":"good","color":"#ffffff","count":null}]});
        assert!(document(&json!([good])).is_ok());
        assert!(document(&json!([{"type":"button","id":"b","label":"Бърз преглед","action":"quick-view"},{"type":"select","id":"s","options":[{"value":"a","label":"A"}],"value":"a","presentation":"beside"}])).is_ok());
        assert!(document(&json!([{"type":"group","id":"g","presentation":"row","children":[]}])).is_ok());
        assert!(document(&json!([{"type":"group","id":"g","presentation":"grid"}])).is_err());
        assert!(document(&json!([{"type":"button","id":"b","label":"x","action":"format-disk"}])).is_err());
        let rail=|button:Value|document(&json!([{"type":"group","id":"r","presentation":"rail","children":[button]}]));
        assert!(rail(json!({"type":"button","id":"b","label":"Старт","icon":"play","command":"start","help":"Стакова кадрите"})).is_ok());
        assert!(rail(json!({"type":"button","id":"b","label":"Филм","action":"quick-view"})).is_ok());
        assert!(rail(json!({"type":"button","id":"b","label":"Стартирай всичко","icon":"play"})).is_err());
        assert!(rail(json!({"type":"button","id":"b","label":"Старт"})).is_err());
        assert!(rail(json!({"type":"text","id":"b","label":"Старт"})).is_err());
        assert!(document(&json!([{"type":"group","id":"g","children":[{"type":"group","id":"r","presentation":"rail"}]}])).is_err());
        assert_eq!(document(&json!([{"type":"button","id":"b","icon":"../x"}])).unwrap_err(),"Невалидна икона на бутон.");
        let with=|key:&str,value:Value|{ let mut e=good.clone();e[key]=value;document(&json!([e])).unwrap_err() };
        assert_eq!(with("value",json!("f9")),"Избраният кадър не е в списъка.");
        assert_eq!(with("x",json!({"key":"when"})),"Невалидна ос на кадрите.");
        assert_eq!(with("groups",json!([{"id":"cloud","label":"Облак","color":"red"}])),"Невалидни групи на кадрите.");
        for rows in [json!([{"id":"f1"}]),json!([{"id":"f1","name":"a"},{"id":"f1","name":"b"}]),json!([{"id":"f1","name":"a","group":"rain"}]),json!([{"id":"f1","name":"a","list":[1]}])] {
            assert_eq!(with("rows",rows),"Невалидни редове на кадрите.");
        }
    }

    #[test]
    fn theme_actions_block_layout() {
        assert_eq!(theme(&json!({"accent":"#ABCDEF","radius":4}),&json!("app")).unwrap(),json!({"scope":"app","tokens":{"accent":"#abcdef","radius":4}}));
        assert_eq!(theme(&json!({"radius":true}),&json!("plugin")).unwrap_err(),"Размерът radius трябва да е цяло число 0–32.");
        assert_eq!(actions(&json!([{"type":"navigate","route":"plans"}])).unwrap(),json!([{"type":"navigate","route":"plans"}]));
        assert!(actions(&json!([{"type":"create-archive","template":"stacks"},{"type":"open-work","session":"0123456789abcdef0123456789abcdef","relative":"a/b.fit","title":"M 45"}])).is_ok());
        assert_eq!(actions(&json!([{"type":"create-archive"}])).unwrap_err(),"Невалиден шаблон за архив.");
        assert_eq!(actions(&json!([{"type":"open-work","session":"../x","relative":"a","title":""}])).unwrap_err(),"Невалидна работна сесия.");
        assert_eq!(actions(&json!([{"type":"jump"}])).unwrap_err(),"Непознато UI действие: jump");
        let b=block(&json!({"name":" Стак ","settings":[{"key":"n","label":"Брой","type":"number","min":1,"max":9,"default":3}]})).unwrap();
        assert_eq!(b,json!({"name":"Стак","role":"","note":"","settings":[{"key":"n","label":"Брой","type":"number","min":1,"max":9,"default":3}]}));
        assert_eq!(block(&json!({"name":"x","settings":[{"key":null,"label":"a","type":"checkbox"}]})).unwrap()["settings"][0]["key"],Value::Null);
        assert_eq!(layout(&json!({"slot":"anchor","anchor":"archive.actions","mode":"inside"})).unwrap_err(),"Котвата archive.actions приема: append, prepend, replace, before, after");
        assert_eq!(layout(&json!({"slot":"tool","mode":"append"})).unwrap_err(),"anchor, mode и presentation са само за slot „anchor“.");
        assert_eq!(strip("\u{1c} a \u{a0}"),"a");
    }
}
