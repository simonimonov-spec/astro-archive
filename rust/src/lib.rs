//! Share.dll: sharing archives between copies of Astro Archive. One program can share and use at the same time.
//! engine.py talks to it with JSON, as the program does with Storage.dll. Nothing here knows about a window or
//! about the tools, so that another program can build the same sharing in.
mod client;
mod code;
mod files;
mod glance;
mod host;
mod identity;
mod rice;
mod wire;
#[cfg(test)]
mod tests;

use client::{Client, Item, Like, Peer, Way};
use host::{Archive, Entry, Host};
use identity::Identity;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io;
use std::net::SocketAddrV4;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, LazyLock, Mutex};
use std::time::Duration;

const ABI: u32 = 1;

/// What went wrong: a short code for the program and a sentence for the person.
#[derive(Clone, Debug)]
pub struct Fault { pub code: String, pub text: String }
pub type Res<T> = Result<T, Fault>;
pub fn fault(code: &str, text: &str) -> Fault { Fault { code: code.into(), text: text.into() } }
/// Trouble with a local file, not with the connection.
pub fn disk(error: io::Error) -> Fault {
    match error.kind() {
        io::ErrorKind::StorageFull => fault("full", "Няма място на диска."),
        io::ErrorKind::NotFound => fault("disk", "Файлът липсва."),
        _ => fault("disk", "Файлът не може да се прочете или запише."),
    }
}
pub fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b| format!("{b:02x}")).collect() }
pub fn unhex<const N: usize>(text: &str) -> Option<[u8; N]> {
    if text.len() != 2 * N || !text.bytes().all(|b| b.is_ascii_hexdigit()) { return None; }
    let mut out = [0; N];
    for (i, byte) in out.iter_mut().enumerate() { *byte = u8::from_str_radix(&text[2 * i..2 * i + 2], 16).ok()?; }
    Some(out)
}
pub fn key(text: &str) -> files::Key { blake3::hash(text.as_bytes()).as_bytes()[..16].try_into().unwrap() }
pub fn text(value: &Value, name: &str) -> Res<String> { value[name].as_str().map(str::to_string).ok_or_else(|| fault("protocol", &format!("Липсва {name}."))) }
/// A name of a computer, as short and plain text.
pub fn clean(name: &str) -> String {
    let name: String = name.chars().filter(|c| !c.is_control()).take(64).collect();
    if name.trim().is_empty() { "Компютър".into() } else { name.trim().into() }
}

/// [key, path here, size, time of the last change], and for some [key, path here, time] of a frame like it that is here
fn item(row: &Value) -> Option<Item> {
    let like = || { let row = &row[4]; Some(Like { key: unhex(row[0].as_str()?)?, path: row[1].as_str()?.into(), mtime: row[2].as_i64()? }) };
    Some(Item { key: unhex(row[0].as_str()?)?, path: row[1].as_str()?.into(), size: row[2].as_u64()?, mtime: row[3].as_i64()?, like: like() })
}

struct Program { identity: Arc<Identity>, client: Client, host: Mutex<Option<Arc<Host>>> }
static PROGRAMS: LazyLock<Mutex<HashMap<u64, Arc<Program>>>> = LazyLock::new(Default::default);
static NEXT: AtomicU64 = AtomicU64::new(1);

impl Program {
    fn host(&self) -> Res<Arc<Host>> { self.host.lock().unwrap().clone().ok_or_else(|| fault("stopped", "Споделянето е изключено.")) }
    fn run(&self, p: &Value, report: &mut dyn FnMut(Value) -> bool) -> Res<Value> {
        let number = |name: &str| p[name].as_u64().ok_or_else(|| fault("protocol", &format!("Липсва {name}.")));
        let id = |value: &Value| value.as_str().and_then(unhex::<32>).ok_or_else(|| fault("protocol", "Невалиден компютър."));
        let address = |value: &Value| value.as_str().and_then(|a| a.parse::<SocketAddrV4>().ok()).ok_or_else(|| fault("address", "Невалиден адрес."));
        let peer = || Ok::<_, Fault>(Peer { id: id(&p["peer"]["id"])?, address: address(&p["peer"]["address"])? });
        let empty = |_| json!({});
        match p["do"].as_str().unwrap_or("") {
            "host.start" => {
                let mut slot = self.host.lock().unwrap();
                if let Some(old) = slot.take() { old.stop(); }
                let peers = p["peers"].as_array().into_iter().flatten().map(|v| Ok((id(&v["id"])?, clean(v["name"].as_str().unwrap_or(""))))).collect::<Res<_>>()?;
                let host = Host::start(&self.identity, &text(p, "name")?, address(&p["address"])?, &PathBuf::from(text(p, "incoming")?), peers)?;
                host.allow_writing(p["writable"] == true);
                let status = host.status();
                *slot = Some(Arc::new(host));
                Ok(status)
            }
            "host.stop" => { if let Some(host) = self.host.lock().unwrap().take() { host.stop(); } Ok(json!({})) }
            "host.publish" => {
                let blob = std::fs::read(text(p, "catalog")?).map_err(disk)?;
                let revision = blake3::hash(&blob).to_hex().to_string();
                let files: HashMap<_, _> = p["files"].as_array().into_iter().flatten().map(|row| {
                    let entry = Entry { path: row[1].as_str()?.into(), size: row[2].as_u64()?, mtime: row[3].as_i64()? };
                    Some((unhex(row[0].as_str()?)?, entry))
                }).collect::<Option<_>>().ok_or_else(|| fault("protocol", "Невалиден каталог."))?;
                let bytes = files.values().map(|e: &Entry| e.size).sum();
                let root = p["root"].as_str().filter(|r| !r.is_empty()).map(PathBuf::from);
                self.host()?.publish(&text(p, "archive")?, Archive { name: text(p, "name")?, kind: text(p, "kind")?, revision: revision.clone(), blob, root, files, bytes });
                Ok(json!({"revision": revision}))
            }
            "host.withdraw" => self.host()?.withdraw(&text(p, "archive")?).pipe(empty),
            "host.allow" => self.host()?.allow_writing(p["writable"] == true).pipe(empty),
            "host.invite" => Ok(json!({"code": self.host()?.invite(Duration::from_secs(number("seconds")?))?})),
            "host.remove" => self.host()?.remove(&id(&p["id"])?).pipe(empty),
            "host.status" => Ok(self.host()?.status()),
            "host.events" => Ok(json!({"events": self.host()?.events(Duration::from_millis(number("wait")?.min(1000)))})),
            "host.answer" => self.host()?.answer(number("ticket")?, p["result"].clone()).pipe(empty),
            "pair" => self.client.pair(&text(p, "code")?, &clean(p["name"].as_str().unwrap_or(""))),
            "hello" => self.client.hello(&peer()?),
            "forget" => { self.client.forget(&peer()?); Ok(json!({})) }
            "catalog" => {
                let blob = self.client.catalog(&peer()?, &text(p, "archive")?, &text(p, "revision")?, number("size")? as usize)?;
                std::fs::write(text(p, "target")?, blob).map_err(disk)?;
                Ok(json!({}))
            }
            "glance" => {  // a small copy of one file, for the first look
                let item = item(&p["file"]).ok_or_else(|| fault("protocol", "Невалиден файл."))?;
                std::fs::write(&item.path, self.client.glance(&peer()?, &item)?).map_err(disk)?;
                Ok(json!({}))
            }
            way @ ("fetch" | "send") => {
                let items = p["files"].as_array().into_iter().flatten().map(item).collect::<Option<Vec<_>>>().ok_or_else(|| fault("protocol", "Невалиден списък с файлове."))?;
                let way = if way == "fetch" { Way::Fetch } else { Way::Send { archive: text(p, "archive")?, context: p["context"].clone() } };
                Ok(self.client.transfer(&peer()?, &items, &way, number("workers")? as usize, report))
            }
            _ => Err(fault("protocol", "Непозната заявка.")),
        }
    }
}
trait Pipe: Sized { fn pipe(self, then: impl FnOnce(Self) -> Value) -> Res<Value> { Ok(then(self)) } }
impl Pipe for () {}

type Reply = extern "C" fn(*const u8, usize) -> u8;
type Poll = extern "C" fn() -> u8;
fn tell(reply: Reply, value: &Value) -> bool { let text = value.to_string(); reply(text.as_ptr(), text.len()) != 0 }
/// # Safety: `data` is null or points to `length` readable bytes for the time of the call.
unsafe fn request<'a>(data: *const u8, length: usize) -> Res<Value> {
    if data.is_null() { return Err(fault("protocol", "Празна заявка.")); }
    let bytes: &'a [u8] = unsafe { std::slice::from_raw_parts(data, length) };
    serde_json::from_slice(bytes).map_err(|_| fault("protocol", "Невалидна заявка."))
}
/// A fault or a panic becomes an answer with `error`: it never ends the program.
fn guard(reply: Reply, work: impl FnOnce() -> Res<Value>) -> Option<Value> {
    let result = catch_unwind(AssertUnwindSafe(work)).unwrap_or_else(|_| Err(fault("panic", "Вътрешна грешка в споделянето.")));
    match result { Ok(value) => Some(value), Err(e) => { tell(reply, &json!({"error": e.text, "code": e.code})); None } }
}

#[unsafe(no_mangle)]
pub extern "C" fn astro_share_abi() -> u32 { ABI }

/// Starts with the program's certificate and key, or makes them and gives them back when there are none. 0 is a failure.
/// # Safety: see `request`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_share_open(data: *const u8, length: usize, reply: Reply) -> u64 {
    let mut number = 0;
    let answer = guard(reply, || {
        let p = unsafe { request(data, length) }?;
        let given = |name: &str| -> Option<Vec<u8>> { let t = p[name].as_str()?; (0..t.len() / 2).map(|i| u8::from_str_radix(t.get(2 * i..2 * i + 2)?, 16).ok()).collect() };
        let identity = if p["key"].is_null() { Identity::create()? } else { Identity { cert: given("cert").unwrap_or_default(), key: given("key").unwrap_or_default() } };
        identity.server()?;  // a damaged key is told now
        let answer = json!({"id": hex(&identity.id()), "cert": hex(&identity.cert), "key": if p["key"].is_null() { json!(hex(&identity.key)) } else { Value::Null }});
        let identity = Arc::new(identity);
        number = NEXT.fetch_add(1, Relaxed);
        PROGRAMS.lock().unwrap().insert(number, Arc::new(Program { client: Client::new(identity.clone()), identity, host: Mutex::new(None) }));
        Ok(answer)
    });
    match answer { Some(answer) if tell(reply, &answer) => number, _ => 0 }
}

/// One request; `reply` gets progress while files are moving and then the answer. 0 is success.
/// # Safety: see `request`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_share_request(number: u64, data: *const u8, length: usize, reply: Reply, active: Poll) -> u8 {
    let answer = guard(reply, || {
        let p = unsafe { request(data, length) }?;
        let program = PROGRAMS.lock().unwrap().get(&number).cloned().ok_or_else(|| fault("stopped", "Споделянето е изключено."))?;
        program.run(&p, &mut |state| active() != 0 && tell(reply, &json!({"progress": state})))
    });
    match answer { Some(answer) => u8::from(!tell(reply, &answer)), None => 1 }
}

#[unsafe(no_mangle)]
pub extern "C" fn astro_share_close(number: u64) -> u8 {
    let program = PROGRAMS.lock().unwrap().remove(&number);
    let done = program.is_some();
    if let Some(program) = program { let _ = catch_unwind(AssertUnwindSafe(|| if let Some(host) = program.host.lock().unwrap().take() { host.stop(); })); }
    u8::from(done)
}
