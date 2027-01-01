//! The side that shares: answers paired programs only, and gives only what is in a published catalogue.
//! A file is asked for by a key from that catalogue, never by a path.
use crate::files::{self, Key, Part};
use crate::identity::{Id, Identity, fingerprint};
use crate::wire::{BLOCK, DATA, FAULT, JSON, PUT, Timed, read_frame, write_frame};
use crate::{Fault, Res, clean, code, disk, fault, glance, hex, key, rice, text, unhex};
use rustls::{ServerConfig, ServerConnection, StreamOwned};
use serde_json::{Value, json};
use std::borrow::Cow;
use std::collections::{HashMap, VecDeque};
use std::fs::{self, File};
use std::io;
use std::net::{Shutdown, SocketAddr, SocketAddrV4, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed};
use std::sync::{Arc, Condvar, Mutex, RwLock};
use std::thread;
use std::time::{Duration, Instant};

pub const PER_PEER: usize = 8;
const TOTAL: usize = 128;
const STRANGERS: usize = 4;
const HANDSHAKES: usize = 32;
const TRIES: u32 = 5;
const UPLOADS: usize = 4;
const HANDSHAKE: Duration = Duration::from_secs(5);
const IDLE: Duration = Duration::from_secs(120);
const KEEP: Duration = Duration::from_millis(500);
const ANSWER: Duration = Duration::from_secs(600);

#[derive(Clone)]
pub struct Entry { pub path: PathBuf, pub size: u64, pub mtime: i64 }
/// An archive as the program published it. `blob` is the catalogue for the other side, packed by catalog.py.
pub struct Archive { pub name: String, pub kind: String, pub revision: String, pub blob: Vec<u8>, pub root: Option<PathBuf>, pub files: HashMap<Key, Entry>, pub bytes: u64 }
struct Invite { secret: [u8; 16], until: Instant, tries: u32 }
struct Peer { name: String, seen: Option<Instant>, sent: Arc<AtomicU64> }
struct Upload { peer: Id, archive: String, name: String, part: Part, folder: PathBuf }
type Ticket = Mutex<Option<Value>>;

#[derive(Default)]
struct State {
    peers: HashMap<Id, Peer>, archives: HashMap<String, Arc<Archive>>, invite: Option<Invite>,
    live: HashMap<u64, (Id, TcpStream)>, events: VecDeque<Value>, tickets: HashMap<u64, Arc<Ticket>>,
}
struct Shared {
    tls: Arc<ServerConfig>, id: Id, name: String, incoming: PathBuf, stop: AtomicBool, writable: AtomicBool,
    state: Mutex<State>, wake: Condvar, next: AtomicU64, handshakes: AtomicUsize, strangers: AtomicUsize,
    open: Mutex<HashMap<PathBuf, (Arc<File>, Instant)>>, uploads: RwLock<HashMap<[u8; 16], Arc<Upload>>>,
}
pub struct Host { shared: Arc<Shared>, pub address: SocketAddrV4 }

/// Counts who is inside and gives the place back at the end, whatever the end is.
struct Place<'a>(&'a AtomicUsize);
impl<'a> Place<'a> {
    fn take(count: &'a AtomicUsize, most: usize) -> Option<Self> {
        count.try_update(Relaxed, Relaxed, |n| (n < most).then_some(n + 1)).ok().map(|_| Self(count))
    }
}
impl Drop for Place<'_> { fn drop(&mut self) { self.0.fetch_sub(1, Relaxed); } }

pub fn random<const N: usize>() -> Res<[u8; N]> {
    let mut bytes = [0; N];
    ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut bytes).map_err(|_| fault("identity", "Windows не даде случайни числа."))?;
    Ok(bytes)
}

impl Host {
    pub fn start(identity: &Identity, name: &str, address: SocketAddrV4, incoming: &Path, peers: Vec<(Id, String)>) -> Res<Self> {
        if address.ip().is_unspecified() || address.ip().is_multicast() || address.ip().is_broadcast() { return Err(fault("address", "Избери един адрес за споделяне.")); }
        let listener = TcpListener::bind(address).map_err(|e| match e.kind() {
            io::ErrorKind::AddrInUse => fault("port", "Портът е зает от друга програма."),
            _ => fault("address", "Избраната мрежа не е включена."),
        })?;
        let SocketAddr::V4(address) = listener.local_addr().map_err(Fault::from)? else { unreachable!("an IPv4 address was bound") };
        let peers = peers.into_iter().map(|(id, name)| (id, Peer { name, seen: None, sent: Default::default() })).collect();
        let shared = Arc::new(Shared {
            tls: identity.server()?, id: identity.id(), name: clean(name), incoming: incoming.into(), stop: false.into(), writable: false.into(),
            state: Mutex::new(State { peers, ..Default::default() }), wake: Condvar::new(), next: 1.into(), handshakes: 0.into(), strangers: 0.into(),
            open: Default::default(), uploads: Default::default(),
        });
        let accept = shared.clone();
        thread::spawn(move || for tcp in listener.incoming() {
            if accept.stop.load(Relaxed) { break; }
            let Ok(tcp) = tcp else { thread::sleep(Duration::from_millis(50)); continue };
            let shared = accept.clone();
            let _ = thread::Builder::new().spawn(move || { let _ = shared.meet(tcp); });
        });
        // Files are kept open only between the blocks of one transfer, so that sharing never holds the owner's files.
        let sweep = shared.clone();
        thread::spawn(move || while !sweep.stop.load(Relaxed) { thread::sleep(KEEP / 2); sweep.open.lock().unwrap().retain(|_, (_, used)| used.elapsed() < KEEP); });
        Ok(Self { shared, address })
    }
    pub fn stop(&self) {
        if self.shared.stop.swap(true, Relaxed) { return; }
        for (_, tcp) in self.shared.state.lock().unwrap().live.values() { let _ = tcp.shutdown(Shutdown::Both); }
        self.shared.wake.notify_all();
        let _ = TcpStream::connect_timeout(&self.address.into(), Duration::from_secs(1));  // lets the accepting thread see the end
        self.shared.open.lock().unwrap().clear();
    }
    pub fn publish(&self, id: &str, archive: Archive) { self.shared.state.lock().unwrap().archives.insert(id.into(), Arc::new(archive)); }
    pub fn withdraw(&self, id: &str) { self.shared.state.lock().unwrap().archives.remove(id); }
    pub fn allow_writing(&self, allowed: bool) { self.shared.writable.store(allowed, Relaxed); }
    /// A new code; the one before it is no longer good.
    pub fn invite(&self, life: Duration) -> Res<String> {
        let secret = random()?;
        self.shared.state.lock().unwrap().invite = Some(Invite { secret, until: Instant::now() + life, tries: 0 });
        Ok(code::encode(&code::Invite { address: self.address, secret, pin: self.shared.id }))
    }
    pub fn remove(&self, id: &Id) {
        let mut state = self.shared.state.lock().unwrap();
        state.peers.remove(id);
        for (peer, tcp) in state.live.values() { if peer == id { let _ = tcp.shutdown(Shutdown::Both); } }
    }
    pub fn status(&self) -> Value {
        let state = self.shared.state.lock().unwrap();
        let peers: Vec<_> = state.peers.iter().map(|(id, peer)| json!({"id": hex(id), "name": peer.name, "sent": peer.sent.load(Relaxed),
            "connected": state.live.values().any(|(p, _)| p == id), "seen": peer.seen.map(|t| t.elapsed().as_secs())})).collect();
        json!({"address": self.address.to_string(), "peers": peers, "invited": state.invite.as_ref().is_some_and(|i| i.until > Instant::now())})
    }
    /// What happened: `paired`, `incoming` (with a ticket that needs `answer`).
    pub fn events(&self, wait: Duration) -> Vec<Value> {
        let state = self.shared.state.lock().unwrap();
        let (mut state, _) = self.shared.wake.wait_timeout_while(state, wait, |s| s.events.is_empty() && !self.shared.stop.load(Relaxed)).unwrap();
        state.events.drain(..).collect()
    }
    pub fn answer(&self, ticket: u64, result: Value) {
        let state = self.shared.state.lock().unwrap();
        if let Some(waiting) = state.tickets.get(&ticket) { *waiting.lock().unwrap() = Some(result); }
        self.shared.wake.notify_all();
    }
}
impl Drop for Host { fn drop(&mut self) { self.stop(); } }

type Line = StreamOwned<ServerConnection, Timed>;
fn say(line: &mut Line, value: &Value) -> io::Result<()> { write_frame(line, &[JSON], value.to_string().as_bytes()) }
fn refuse(line: &mut Line, fault: &Fault) -> io::Result<()> { write_frame(line, &[FAULT], json!({"code": fault.code, "error": fault.text}).to_string().as_bytes()) }

impl Shared {
    fn meet(self: Arc<Self>, tcp: TcpStream) -> Res<()> {
        let copy = tcp.try_clone()?;
        let handshake = Place::take(&self.handshakes, HANDSHAKES).ok_or_else(|| fault("busy", ""))?;
        let connection = ServerConnection::new(self.tls.clone()).map_err(|_| fault("identity", ""))?;
        let mut tcp = Timed::new(tcp, HANDSHAKE)?;
        if !tcp.greet()? { return Err(fault("version", "")); }
        let mut line = StreamOwned::new(connection, tcp);
        while line.conn.is_handshaking() { line.conn.complete_io(&mut line.sock)?; }
        let id = fingerprint(line.conn.peer_certificates().and_then(|c| c.first()).ok_or_else(|| fault("denied", ""))?);
        let number = self.next.fetch_add(1, Relaxed);
        let known = {
            let mut state = self.state.lock().unwrap();
            if let Some(peer) = state.peers.get_mut(&id) {
                peer.seen = Some(Instant::now());
                let full = state.live.len() >= TOTAL || state.live.values().filter(|(p, _)| *p == id).count() >= PER_PEER;
                if !full { state.live.insert(number, (id, copy)); }
                Some(!full)
            } else { None }
        };
        match known {
            None => {
                let _place = Place::take(&self.strangers, STRANGERS).ok_or_else(|| fault("busy", ""))?;
                drop(handshake);
                self.greet(&mut line, id)
            }
            Some(false) => { drop(handshake); Ok(refuse(&mut line, &fault("busy", "Всички връзки са заети."))?) }
            Some(true) => {
                drop(handshake);
                let result = self.serve(&mut line, id);
                self.state.lock().unwrap().live.remove(&number);
                self.uploads.write().unwrap().retain(|_, u| u.peer != id || self.state.lock().unwrap().live.values().any(|(p, _)| *p == id));
                result
            }
        }
    }
    /// A program that is not paired can do one thing, once: show the secret of the current code.
    fn greet(&self, line: &mut Line, id: Id) -> Res<()> {
        let mut body = Vec::new();
        read_frame(line, 1024, &mut body)?;
        let request: Value = body.strip_prefix(&[JSON]).and_then(|b| serde_json::from_slice(b).ok()).unwrap_or_default();
        if request["do"] != "pair" { return Ok(refuse(line, &fault("denied", "Този компютър не е свързан. Поискай нов код."))?); }
        match self.admit(&request, id) {
            Ok(value) => Ok(say(line, &value)?),
            Err(e) => { thread::sleep(Duration::from_millis(300)); Ok(refuse(line, &e)?) }
        }
    }
    /// The one use of a code. A program that is already paired may use one again: it could have lost its side of the pair.
    fn admit(&self, request: &Value, id: Id) -> Res<Value> {
        let shown = unhex::<16>(request["secret"].as_str().unwrap_or("")).unwrap_or([0; 16]);
        let mut state = self.state.lock().unwrap();
        let good = state.invite.as_mut().is_some_and(|invite| {
            invite.tries += 1;
            let same = invite.secret.iter().zip(&shown).fold(0u8, |d, (a, b)| d | (a ^ b)) == 0;  // the same time for any secret
            same && invite.tries <= TRIES && Instant::now() < invite.until
        });
        if good || state.invite.as_ref().is_some_and(|i| i.tries >= TRIES || Instant::now() >= i.until) { state.invite = None; }
        if !good { return Err(fault("denied", "Кодът е използван, изтекъл или сгрешен. Поискай нов.")); }
        let name = clean(request["name"].as_str().unwrap_or(""));
        state.peers.insert(id, Peer { name: name.clone(), seen: Some(Instant::now()), sent: Default::default() });
        state.events.push_back(json!({"event": "paired", "id": hex(&id), "name": name}));
        self.wake.notify_all();
        Ok(json!({"name": self.name}))
    }
    fn serve(&self, line: &mut Line, id: Id) -> Res<()> {
        line.sock.settle(IDLE)?;
        let sent = match self.state.lock().unwrap().peers.get(&id) { Some(peer) => peer.sent.clone(), None => return Ok(()) };
        let (mut body, mut block, mut other, mut packer) = (Vec::new(), Vec::new(), Vec::new(), Packer::default());
        loop {
            let limit = if self.writable.load(Relaxed) { BLOCK + 256 } else { 64 << 10 };
            read_frame(line, limit, &mut body)?;
            let answer = match body[0] {
                DATA => match self.block(&body[1..], &mut block, packer.wanted().then_some(&mut other)) {
                    Ok(steps) => {
                        let hash = blake3::hash(&block);
                        let (codec, data) = packer.encode(&block, steps, Some(&other));
                        let mut head = [0; 34];
                        head[0] = DATA; head[1] = codec; head[2..].copy_from_slice(hash.as_bytes());
                        let begun = Instant::now();
                        write_frame(line, &head, &data)?;
                        packer.sent(data.len(), begun.elapsed());
                        sent.fetch_add(data.len() as u64, Relaxed);
                        continue;
                    }
                    Err(e) => Err(e),
                },
                PUT => self.put_block(&body[1..], id).map(|_| json!({})),
                JSON => {
                    let request: Value = serde_json::from_slice(&body[1..]).map_err(|_| fault("protocol", ""))?;
                    if request["do"] == "catalog" { self.catalog(line, &request)?; continue; }
                    if request["do"] == "glance" { self.glance(line, &request, &sent)?; continue; }
                    self.request(&request, id)
                }
                _ => return Err(fault("protocol", "")),
            };
            match answer { Ok(value) => say(line, &value)?, Err(e) => refuse(line, &e)? }
        }
    }
    fn request(&self, request: &Value, id: Id) -> Res<Value> {
        match request["do"].as_str().unwrap_or("") {
            "hello" => {
                let state = self.state.lock().unwrap();
                let mut archives: Vec<_> = state.archives.iter().map(|(id, a)| json!({"id": id, "name": a.name, "kind": a.kind, "revision": a.revision, "files": a.files.len(), "bytes": a.bytes, "packed": a.blob.len()})).collect();
                archives.sort_by_key(|a| a["id"].as_str().unwrap_or("").to_string());
                Ok(json!({"name": self.name, "writable": self.writable.load(Relaxed), "archives": archives, "steps": true}))
            }
            "pair" => self.admit(request, id),
            "put" => self.put(request, id),
            "put-end" => self.put_end(request, id),
            _ => Err(fault("protocol", "Другата програма е с различна версия на споделянето.")),
        }
    }
    fn catalog(&self, line: &mut Line, request: &Value) -> Res<()> {
        let found = self.state.lock().unwrap().archives.get(request["archive"].as_str().unwrap_or("")).cloned();
        let Some(archive) = found else { return Ok(refuse(line, &fault("gone", "Този архив вече не се споделя."))?) };
        if request["revision"] != archive.revision.as_str() { return Ok(refuse(line, &fault("changed", "Каталогът е обновен."))?); }
        let from = request["from"].as_u64().unwrap_or(0).min(archive.blob.len() as u64) as usize;
        Ok(write_frame(line, &[DATA], &archive.blob[from..(from + BLOCK).min(archive.blob.len())])?)
    }
    /// A small copy of a file, always packed: it is asked for when the line is slow.
    fn glance(&self, line: &mut Line, request: &Value, sent: &AtomicU64) -> Res<()> {
        let key = unhex(request["key"].as_str().unwrap_or("")).unwrap_or_default();
        let (size, mtime) = (request["size"].as_u64().unwrap_or(0), request["mtime"].as_i64().unwrap_or(0));
        let made = self.known(&key, size, mtime).and_then(|file| match glance::of(&file, size) {
            Ok(Some(small)) if same(&file, size, mtime) => Ok(small),
            _ => Err(fault("kind", "Този файл няма малко копие.")),
        });
        let small = match made { Ok(small) => small, Err(e) => return Ok(refuse(line, &e)?) };
        let (codec, data) = rice::pack(&small, true, None).map_or((0, Cow::from(&small)), |(codec, packed)| (codec, packed.into()));
        sent.fetch_add(data.len() as u64, Relaxed);
        Ok(write_frame(line, &[&[DATA, codec][..], blake3::hash(&small).as_bytes(), &(small.len() as u32).to_le_bytes()].concat(), &data)?)
    }
    /// Request: key, block, and the size and time the other side knows. It is read only while the file is still that one.
    /// Since V-3.1 a byte more when that side knows all codecs (the answer here), and then the key and time of a frame of
    /// the same size that it has: the same block of it goes into `other`, and nothing when that is not possible.
    fn block(&self, request: &[u8], buffer: &mut Vec<u8>, other: Option<&mut Vec<u8>>) -> Res<bool> {
        let (request, more) = request.split_first_chunk::<36>().filter(|(_, more)| [0, 1, 25].contains(&more.len())).ok_or_else(|| fault("protocol", ""))?;
        let key: Key = request[..16].try_into().unwrap();
        let block = u32::from_le_bytes(request[16..20].try_into().unwrap());
        let (size, mtime) = (u64::from_le_bytes(request[20..28].try_into().unwrap()), i64::from_le_bytes(request[28..].try_into().unwrap()));
        let file = self.known(&key, size, mtime)?;
        files::read_block(&file, size, block, buffer).map_err(|_| fault("read", "Файлът не се чете на другия компютър."))?;
        if !same(&file, size, mtime) { return Err(changed()); }
        if let Some(other) = other {
            let read = more.get(1..).and_then(|frame| frame.split_first_chunk::<16>()).and_then(|(key, time)| {
                let file = self.known(key, size, i64::from_le_bytes(time.try_into().ok()?)).ok()?;
                files::read_block(&file, size, block, other).ok()
            });
            if read.is_none() { other.clear(); }
        }
        Ok(!more.is_empty())
    }
    /// A file of a shared archive, while it is the one the other side knows.
    fn known(&self, key: &Key, size: u64, mtime: i64) -> Res<Arc<File>> {
        let found = self.state.lock().unwrap().archives.values().find_map(|a| a.files.get(key).map(|e| (e.clone(), a.root.clone())));
        let (entry, root) = found.ok_or_else(|| fault("gone", "Файлът вече не е в споделения архив."))?;
        if (entry.size, entry.mtime) != (size, mtime) { return Err(changed()); }
        let file = self.file(&entry.path, root.as_deref())?;
        if same(&file, size, mtime) { Ok(file) } else { Err(changed()) }
    }
    fn file(&self, path: &Path, root: Option<&Path>) -> Res<Arc<File>> {
        if let Some((file, used)) = self.open.lock().unwrap().get_mut(path) { *used = Instant::now(); return Ok(file.clone()); }
        let gone = |_| fault("gone", "Файлът липсва на другия компютър.");
        let real = fs::canonicalize(path).map_err(gone)?;  // a link that leads out of the archive is not followed
        if let Some(root) = root && !real.starts_with(fs::canonicalize(root).map_err(gone)?) { return Err(fault("gone", "Файлът е извън споделения архив.")); }
        let file = Arc::new(File::open(&real).map_err(gone)?);
        self.open.lock().unwrap().insert(path.into(), (file.clone(), Instant::now()));
        Ok(file)
    }

    // Importing into the shared archive: only when its owner allowed it, and only into the plugin's own folder.
    fn may_write(&self) -> Res<()> { if self.writable.load(Relaxed) { Ok(()) } else { Err(fault("denied", "Другият компютър не е разрешил внасяне.")) } }
    fn put(&self, request: &Value, id: Id) -> Res<Value> {
        self.may_write()?;
        let (archive, name) = (text(request, "archive")?, text(request, "name")?);
        if !self.state.lock().unwrap().archives.contains_key(&archive) { return Err(fault("gone", "Този архив вече не се споделя.")); }
        if !plain(&name) { return Err(fault("name", "Невалидно име на файл.")); }
        let (size, mtime) = (request["size"].as_u64().unwrap_or(0), request["mtime"].as_i64().unwrap_or(0));
        if size == 0 || size > 1 << 40 { return Err(fault("name", "Невалиден размер на файл.")); }
        let upload = key(&format!("{}\0{archive}\0{name}\0{size}\0{mtime}", hex(&id)));  // the same after a break
        let mut uploads = self.uploads.write().unwrap();
        if let Some(known) = uploads.get(&upload) { return Ok(json!({"upload": hex(&upload), "missing": known.part.missing()})); }
        if uploads.values().filter(|u| u.peer == id).count() >= UPLOADS { return Err(fault("busy", "Твърде много файлове наведнъж.")); }
        let folder = self.incoming.join(hex(&upload));
        fs::create_dir_all(&folder).map_err(disk)?;
        let part = Part::open(&folder.join(&name), size, mtime, &upload).map_err(disk)?;
        let missing = part.missing();
        uploads.insert(upload, Arc::new(Upload { peer: id, archive, name, part, folder }));
        Ok(json!({"upload": hex(&upload), "missing": missing}))
    }
    fn upload(&self, upload: &[u8], id: Id) -> Res<Arc<Upload>> {
        self.may_write()?;
        self.uploads.read().unwrap().get(upload).filter(|u| u.peer == id).cloned().ok_or_else(|| fault("gone", "Качването е прекъснато."))
    }
    fn put_block(&self, body: &[u8], id: Id) -> Res<()> {
        let (head, data) = body.split_at_checked(16 + 4 + 1 + 32).ok_or_else(|| fault("protocol", ""))?;
        let upload = self.upload(&head[..16], id)?;
        let (block, hash) = (u32::from_le_bytes(head[16..20].try_into().unwrap()), head[21..].try_into().unwrap());
        let data = decode(head[20], data, files::length(upload.part.size, block), &hash, None)?;
        upload.part.write(block, &data, &hash).map_err(disk)?;
        Ok(())
    }
    fn put_end(&self, request: &Value, id: Id) -> Res<Value> {
        let key = unhex::<16>(request["upload"].as_str().unwrap_or("")).unwrap_or_default();
        let upload = self.upload(&key, id)?;
        upload.part.finish().map_err(disk)?;
        self.uploads.write().unwrap().remove(&key);
        let (ticket, waiting) = (self.next.fetch_add(1, Relaxed), Arc::new(Ticket::default()));
        let mut state = self.state.lock().unwrap();
        state.tickets.insert(ticket, waiting.clone());
        state.events.push_back(json!({"event": "incoming", "ticket": ticket, "peer": hex(&id), "archive": upload.archive, "file": upload.folder.join(&upload.name), "context": request["context"]}));
        self.wake.notify_all();
        let (mut state, _) = self.wake.wait_timeout_while(state, ANSWER, |_| waiting.lock().unwrap().is_none() && !self.stop.load(Relaxed)).unwrap();
        state.tickets.remove(&ticket);
        drop(state);
        let result = waiting.lock().unwrap().take().ok_or_else(|| fault("timeout", "Другият компютър не потвърди внасянето."))?;
        match result["error"].as_str() { Some(error) => Err(fault("import", error)), None => Ok(result) }
    }
}

fn changed() -> Fault { fault("changed", "Файлът е променен на другия компютър.") }
fn same(file: &File, size: u64, mtime: i64) -> bool { file.metadata().is_ok_and(|now| now.is_file() && (now.len(), files::modified(&now)) == (size, mtime)) }

/// A name that stays inside its folder on Windows too.
fn plain(name: &str) -> bool {
    let stem = name.split('.').next().unwrap_or("").to_ascii_uppercase();
    let device = matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL") || (stem.len() == 4 && (stem.starts_with("COM") || stem.starts_with("LPT")));
    !name.is_empty() && name.len() <= 200 && !device && !name.ends_with(['.', ' ']) && !name.starts_with('.')
        && !name.chars().any(|c| c.is_control() || r#"<>:"/\|?*"#.contains(c))
}

/// Compresses only while that brings a block to the other side sooner: on a slow line, for data that gets smaller.
#[derive(Default)]
pub struct Packer { count: u32, line: f64, speed: f64, ratio: f64 }  // line: seconds for a byte, so that one slow block counts more than one that only went into a buffer
impl Packer {
    /// Whether the next block will be packed. The first few too: nothing is known of the line yet, and a single frame is only a few blocks.
    pub fn wanted(&self) -> bool { self.count < 4 || self.count % 64 == 0 || self.worth() }
    /// `steps` and `other` as in rice::pack.
    pub fn encode<'a>(&mut self, block: &'a [u8], steps: bool, other: Option<&[u8]>) -> (u8, Cow<'a, [u8]>) {
        let wanted = self.wanted();
        self.count += 1;
        if !wanted { return (0, block.into()); }
        let begun = Instant::now();
        let packed = rice::pack(block, steps, other);
        let speed = block.len() as f64 / begun.elapsed().as_secs_f64().max(1e-9);
        self.speed = if self.speed == 0.0 { speed } else { self.speed * 0.8 + speed * 0.2 };
        self.ratio = packed.as_ref().map_or(1.0, |(_, p)| p.len() as f64 / block.len() as f64);
        match packed { Some((codec, packed)) => (codec, packed.into()), None => (0, block.into()) }
    }
    pub fn sent(&mut self, bytes: usize, time: Duration) {
        let line = time.as_secs_f64() / bytes.max(1) as f64;
        self.line = if self.line == 0.0 { line } else { self.line * 0.8 + line * 0.2 };
    }
    /// At least 10 % sooner: packing and sending the packed block against sending it as it is.
    fn worth(&self) -> bool { self.speed > 0.0 && 1.0 / self.speed + self.ratio * self.line < 0.9 * self.line }
}

/// The block as it was at the other side, or a fault: never a damaged block.
pub fn decode<'a>(codec: u8, data: &'a [u8], length: usize, hash: &[u8; 32], other: Option<&[u8]>) -> Res<Cow<'a, [u8]>> {
    let block = if codec == 0 { Some(Cow::from(data)) } else { rice::unpack(codec, data, length, other).map(Cow::from) };
    block.filter(|b| b.len() == length && length > 0 && blake3::hash(b).as_bytes() == hash).ok_or_else(|| fault("damaged", "Получен е повреден блок."))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rice::tests::sky;
    #[test]
    fn compresses_on_a_slow_line_only() {
        let block = sky(BLOCK, 3);
        for (rate, wanted) in [(2e9, false), (2e6, true)] {
            let mut packer = Packer::default();
            let mut packed = 0;
            for _ in 0..3 { packer.encode(&block, false, None); packer.sent(1 << 19, Duration::from_micros(50)); }  // only into the buffer of the connection
            for _ in 0..40 {
                let (codec, data) = packer.encode(&block, false, None);
                packed += codec as u32;
                packer.sent(data.len(), Duration::from_secs_f64(data.len() as f64 / rate));
            }
            assert_eq!(packed > 30, wanted, "{rate}: {packed} of 40");
        }
    }
    #[test]
    fn a_name_cannot_leave_its_folder() {
        for name in ["", ".", "..", "a/b", "a\\b", "C:x", "a.fit:s", "NUL", "nul.fit", "com1.fits", "x.", "x ", "a\nb", ".hidden"] { assert!(!plain(name), "{name:?}"); }
        for name in ["Light_IC 443_10.0s.fit", "стак.fits.fz", "comet.fit"] { assert!(plain(name), "{name:?}"); }
    }
}
