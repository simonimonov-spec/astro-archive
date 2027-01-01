//! The side that uses a foreign archive: catalogues, and files over several connections at once.
//! Every connection keeps a few blocks on the way, so that a distant computer is not waited for block by block.
use crate::files::{self, Key, Part};
use crate::host::{PER_PEER, Packer, decode};
use crate::identity::{Id, Identity};
use crate::rice::SHARED;
use crate::wire::{BLOCK, DATA, FAULT, JSON, LIMIT, PUT, Timed, read_frame, write_frame};
use crate::{Fault, Res, code, disk, fault, hex, unhex};
use rustls::pki_types::ServerName;
use rustls::{ClientConnection, StreamOwned};
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs::File;
use std::io::{self, ErrorKind};
use std::net::{Shutdown, SocketAddrV4, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const DEPTH: usize = 4;
const CONNECT: Duration = Duration::from_secs(5);
const SILENCE: Duration = Duration::from_secs(20);
const POOLED: Duration = Duration::from_secs(100);  // less than IDLE of the other side
const IMPORT: Duration = Duration::from_secs(610);
/// How long to look for a computer that never answered, and for one that was there a moment ago.
const FIRST: Duration = Duration::from_secs(6);
const AGAIN: Duration = Duration::from_secs(30);

#[derive(Clone, Copy)]
pub struct Peer { pub address: SocketAddrV4, pub id: Id }

struct Link { line: StreamOwned<ClientConnection, Timed>, tcp: TcpStream, body: Vec<u8>, packer: Packer }
impl Link {
    fn open(identity: &Identity, peer: &Peer) -> Res<Self> {
        let tcp = TcpStream::connect_timeout(&peer.address.into(), CONNECT)?;
        let copy = tcp.try_clone()?;
        let connection = ClientConnection::new(identity.client(peer.id)?, ServerName::IpAddress((*peer.address.ip()).into())).map_err(|_| fault("identity", "Ключът на програмата е повреден."))?;
        let mut tcp = Timed::new(tcp, CONNECT)?;
        if !tcp.greet()? { return Err(fault("version", "На този адрес няма споделяне със същата версия. Обнови плъгина на двата компютъра.")); }
        let mut line = StreamOwned::new(connection, tcp);
        while line.conn.is_handshaking() {
            line.conn.complete_io(&mut line.sock).map_err(|e| if e.kind() == ErrorKind::InvalidData { fault("identity", "На този адрес отговаря друга програма. Поискай нов код.") } else { e.into() })?;
        }
        line.sock.settle(SILENCE)?;
        Ok(Self { line, tcp: copy, body: Vec::new(), packer: Packer::default() })
    }
    fn say(&mut self, value: &Value) -> Res<()> { Ok(write_frame(&mut self.line, &[JSON], value.to_string().as_bytes())?) }
    /// The next answer: its first byte, with the rest in `body`; what the other side refused is a fault.
    fn hear(&mut self) -> Res<u8> {
        read_frame(&mut self.line, LIMIT, &mut self.body)?;
        if self.body[0] != FAULT { return Ok(self.body[0]); }
        let value: Value = serde_json::from_slice(&self.body[1..]).unwrap_or_default();
        Err(fault(value["code"].as_str().unwrap_or("protocol"), value["error"].as_str().unwrap_or("")))
    }
    fn ask(&mut self, value: &Value) -> Res<Value> {
        self.say(value)?;
        if self.hear()? != JSON { return Err(fault("protocol", "Неочакван отговор от другия компютър.")); }
        serde_json::from_slice(&self.body[1..]).map_err(|_| fault("protocol", "Неочакван отговор от другия компютър."))
    }
}

pub struct Item { pub key: Key, pub size: u64, pub mtime: i64, pub path: PathBuf, pub like: Option<Like> }
/// A frame of the same size that is already here and may share the remainders of its pixels (rice.rs).
#[derive(Clone)]
pub struct Like { pub key: Key, pub mtime: i64, pub path: PathBuf }
pub enum Way { Fetch, Send { archive: String, context: Value } }

/// A file on its way. For Fetch the blocks go into `part`; for Send they come from `source`.
/// `like`: the frame of Item::like, until it turns out to be of no use.
struct Active { index: usize, part: Option<Part>, source: Option<File>, like: Option<File>, useless: AtomicBool, upload: Key, left: AtomicU32, tries: AtomicU32, over: AtomicBool }
enum Work { Open(usize), Block(Arc<Active>, u32), End(Arc<Active>) }
struct Queue { next: usize, busy: usize, ready: VecDeque<Work>, results: Vec<Option<Result<Value, Fault>>> }
struct Job<'a> {
    items: &'a [Item], way: &'a Way, steps: bool, queue: Mutex<Queue>, wake: Condvar, stop: AtomicBool, problem: Mutex<Option<Fault>>,
    live: Mutex<Vec<TcpStream>>, done: AtomicU64, line: AtomicU64, finished: AtomicU64, last: Mutex<(Instant, bool)>,
}

impl Job<'_> {
    /// The next piece of work. Only a connection with nothing on the way waits, opens a file for sending or ends one.
    fn take(&self, alone: bool) -> Option<Work> {
        let mut queue = self.queue.lock().unwrap();
        loop {
            if self.stop.load(Relaxed) { return None; }
            queue.ready.retain(|w| !matches!(w, Work::Block(a, _) | Work::End(a) if a.over.load(Relaxed)));
            let ready = queue.ready.iter().position(|w| alone || matches!(w, Work::Block(..)));
            if let Some(at) = ready { return queue.ready.remove(at); }
            if queue.next < self.items.len() && (alone || matches!(self.way, Way::Fetch)) {
                queue.next += 1; queue.busy += 1;
                return Some(Work::Open(queue.next - 1));
            }
            if !alone || (queue.busy == 0 && queue.next == self.items.len()) { return None; }
            queue = self.wake.wait_timeout(queue, Duration::from_millis(200)).unwrap().0;
        }
    }
    fn add(&self, work: impl IntoIterator<Item = Work>) { self.queue.lock().unwrap().ready.extend(work); self.wake.notify_all(); }
    fn again(&self, work: Work) { self.queue.lock().unwrap().ready.push_front(work); self.wake.notify_all(); }
    fn close(&self, index: usize, result: Result<Value, Fault>) {
        let mut queue = self.queue.lock().unwrap();
        queue.results[index] = Some(result); queue.busy -= 1;
        self.finished.fetch_add(1, Relaxed);
        self.wake.notify_all();
    }
    fn end(&self, active: &Active, result: Result<Value, Fault>) { if !active.over.swap(true, Relaxed) { self.close(active.index, result); } }
    fn moved(&self, bytes: usize, line: usize) {
        self.done.fetch_add(bytes as u64, Relaxed); self.line.fetch_add(line as u64, Relaxed);
        *self.last.lock().unwrap() = (Instant::now(), true);
    }
    fn halt(&self, problem: Fault) {
        self.problem.lock().unwrap().get_or_insert(problem);
        self.stop.store(true, Relaxed);
        for tcp in self.live.lock().unwrap().iter() { let _ = tcp.shutdown(Shutdown::Both); }
        self.wake.notify_all();
    }
    /// A lost connection is looked for again for a while; anything else about the connection ends the job.
    fn lost(&self, problem: Fault) {
        let (last, answered) = *self.last.lock().unwrap();
        if !matches!(problem.code.as_str(), "offline" | "busy") || last.elapsed() > if answered { AGAIN } else { FIRST } { self.halt(problem); }
    }
}
/// Faults of one file: the others go on.
fn of_file(fault: &Fault) -> bool { matches!(fault.code.as_str(), "gone" | "changed" | "read" | "name" | "import" | "disk" | "timeout") }

/// `steps`: the computers that know all codecs of rice.rs; they say so when they are greeted.
pub struct Client { identity: Arc<Identity>, pool: Mutex<HashMap<(Id, SocketAddrV4), Vec<(Instant, Link)>>>, steps: Mutex<HashSet<Id>> }
impl Client {
    pub fn new(identity: Arc<Identity>) -> Self { Self { identity, pool: Default::default(), steps: Default::default() } }
    fn link(&self, peer: &Peer) -> Res<(Link, bool)> {
        if let Some(links) = self.pool.lock().unwrap().get_mut(&(peer.id, peer.address)) {
            links.retain(|(since, _)| since.elapsed() < POOLED);
            if let Some((_, link)) = links.pop() { return Ok((link, true)); }
        }
        Ok((Link::open(&self.identity, peer)?, false))
    }
    fn keep(&self, peer: &Peer, link: Link) {
        let mut pool = self.pool.lock().unwrap();
        let links = pool.entry((peer.id, peer.address)).or_default();
        if links.len() < PER_PEER - 2 { links.push((Instant::now(), link)); }
    }
    pub fn forget(&self, peer: &Peer) { self.pool.lock().unwrap().remove(&(peer.id, peer.address)); }
    fn with<T>(&self, peer: &Peer, work: impl Fn(&mut Link) -> Res<T>) -> Res<T> {
        loop {
            let (mut link, old) = self.link(peer)?;
            match work(&mut link) {
                Err(e) if e.code == "offline" && old => self.forget(peer),  // it was closed while nobody used it
                result => { if result.is_ok() { self.keep(peer, link); } return result; }
            }
        }
    }
    pub fn pair(&self, text: &str, name: &str) -> Res<Value> {
        let invite = code::decode(text)?;
        if invite.pin == self.identity.id() { return Err(fault("code", "Това е кодът на същата програма. Постави го в другата.")); }
        let peer = Peer { address: invite.address, id: invite.pin };
        let answer = Link::open(&self.identity, &peer)?.ask(&json!({"do": "pair", "secret": hex(&invite.secret), "name": name}))?;
        Ok(json!({"id": hex(&peer.id), "address": peer.address.to_string(), "name": crate::clean(answer["name"].as_str().unwrap_or(""))}))
    }
    pub fn hello(&self, peer: &Peer) -> Res<Value> {
        self.with(peer, |link| {
            let begun = Instant::now();
            let mut answer = link.ask(&json!({"do": "hello"}))?;
            let mut steps = self.steps.lock().unwrap();
            if answer["steps"] == true { steps.insert(peer.id); } else { steps.remove(&peer.id); }
            answer["ms"] = json!((begun.elapsed().as_secs_f64() * 1e4).round() / 10.0);
            Ok(answer)
        })
    }
    pub fn catalog(&self, peer: &Peer, archive: &str, revision: &str, size: usize) -> Res<Vec<u8>> {
        if size > 1 << 30 { return Err(fault("protocol", "Каталогът е твърде голям.")); }
        let blob = self.with(peer, |link| {
            let mut blob = Vec::new();
            while blob.len() < size {
                link.say(&json!({"do": "catalog", "archive": archive, "revision": revision, "from": blob.len()}))?;
                if link.hear()? != DATA || link.body.len() == 1 { return Err(fault("changed", "Каталогът е обновен.")); }
                blob.extend(&link.body[1..]);
            }
            Ok(blob)
        })?;
        if blake3::hash(&blob).to_hex().as_str() != revision { return Err(fault("damaged", "Каталогът пристигна повреден.")); }
        Ok(blob)
    }

    /// A small copy of a file, for the first look. What the other side answers, a refusal too, leaves the connection good.
    pub fn glance(&self, peer: &Peer, item: &Item) -> Res<Vec<u8>> {
        self.with(peer, |link| {
            link.say(&json!({"do": "glance", "key": hex(&item.key), "size": item.size, "mtime": item.mtime}))?;
            match link.hear() { Err(e) if e.code != "offline" => return Ok(Err(e)), heard => heard? };
            let (head, data) = link.body.split_at_checked(38).ok_or_else(|| fault("damaged", ""))?;
            let length = u32::from_le_bytes(head[34..].try_into().unwrap()) as usize;
            Ok(if length > LIMIT { Err(fault("damaged", "")) } else { decode(head[1], data, length, head[2..34].try_into().unwrap(), None).map(|d| d.into_owned()) })
        })?
    }

    /// Moves the files. `report` is told about ten times a second and answers whether to go on.
    /// The answer has a result for every file; one problem of the connection is the result of all that were left.
    pub fn transfer(&self, peer: &Peer, items: &[Item], way: &Way, workers: usize, mut report: impl FnMut(Value) -> bool) -> Value {
        let begun = Instant::now();
        let queue = Queue { next: 0, busy: 0, ready: VecDeque::new(), results: items.iter().map(|_| None).collect() };
        let job = Job { items, way, steps: self.steps.lock().unwrap().contains(&peer.id), queue: Mutex::new(queue), wake: Condvar::new(), stop: false.into(), problem: Mutex::new(None), live: Default::default(),
                        done: 0.into(), line: 0.into(), finished: 0.into(), last: Mutex::new((Instant::now(), false)) };
        let total: u64 = items.iter().map(|i| i.size).sum();
        let blocks: u64 = items.iter().map(|i| files::blocks(i.size).max(1) as u64).sum();
        let workers = workers.clamp(1, PER_PEER).min(blocks as usize).max(1);
        let state = |job: &Job| json!({"done": job.done.load(Relaxed), "total": total, "line": job.line.load(Relaxed), "files": job.finished.load(Relaxed), "count": items.len(), "seconds": begun.elapsed().as_secs_f64()});
        if !items.is_empty() {
            thread::scope(|scope| {
                let threads: Vec<_> = (0..workers).map(|_| scope.spawn(|| self.work(peer, &job))).collect();
                let mut told = Instant::now();
                while !threads.iter().all(|t| t.is_finished()) {
                    thread::sleep(Duration::from_millis(5));
                    if told.elapsed() >= Duration::from_millis(100) {
                        told = Instant::now();
                        if !report(state(&job)) { job.halt(fault("cancelled", "Спряно.")); }
                    }
                }
            });
        }
        let mut answer = state(&job);
        let problem = job.problem.lock().unwrap().take();
        let results = job.queue.into_inner().unwrap().results;
        answer["results"] = results.into_iter().map(|r| match r {
            Some(Ok(value)) => value,
            Some(Err(e)) => json!({"code": e.code, "error": e.text}),
            None => { let e = problem.as_ref(); json!({"code": e.map_or("offline", |e| &e.code), "error": e.map_or("", |e| &e.text)}) }
        }).collect();
        answer
    }
    fn work(&self, peer: &Peer, job: &Job) {
        let (mut link, mut out, mut tries) = (None, VecDeque::new(), 0u32);
        while !job.stop.load(Relaxed) {
            match self.step(peer, job, &mut link, &mut out) {
                Ok(true) => tries = 0,
                Ok(false) => break,
                Err(problem) => {
                    link = None; self.forget(peer);
                    for (active, block) in out.drain(..).rev() { job.again(Work::Block(active, block)); }
                    job.lost(problem);
                    let until = Instant::now() + Duration::from_millis(100 << tries.min(4));
                    tries += 1;
                    while Instant::now() < until && !job.stop.load(Relaxed) { thread::sleep(Duration::from_millis(20)); }
                }
            }
        }
        if let Some(link) = link && out.is_empty() && !job.stop.load(Relaxed) { self.keep(peer, link); }
    }
    /// Asks for as much as fits on the way, then takes one answer. False when there is nothing left to do.
    fn step(&self, peer: &Peer, job: &Job, slot: &mut Option<Link>, out: &mut VecDeque<(Arc<Active>, u32)>) -> Res<bool> {
        if slot.is_none() {
            let (link, _) = self.link(peer)?;
            job.live.lock().unwrap().push(link.tcp.try_clone()?);
            *slot = Some(link);
        }
        let link = slot.as_mut().unwrap();
        while out.len() < DEPTH {
            match job.take(out.is_empty()) {
                None => break,
                Some(Work::Open(index)) => match self.open(job, index, link) {
                    Err(e) if of_file(&e) => job.close(index, Err(e)),
                    Err(e) => { job.again(Work::Open(index)); return Err(e); }
                    Ok((active, blocks)) => {
                        job.done.fetch_add(job.items[index].size - blocks.iter().map(|b| files::length(job.items[index].size, *b) as u64).sum::<u64>(), Relaxed);
                        if blocks.is_empty() { self.complete(job, &active, link)?; }
                        else { job.add(blocks.into_iter().map(|b| Work::Block(active.clone(), b))); }
                    }
                },
                Some(Work::End(active)) => self.complete(job, &active, link)?,
                Some(Work::Block(active, block)) => {
                    out.push_back((active.clone(), block));  // before it is sent: a break gives it back
                    let item = &job.items[active.index];
                    match &active.source {
                        None => {
                            let mut ask = [&[DATA][..], &item.key, &block.to_le_bytes(), &item.size.to_le_bytes(), &item.mtime.to_le_bytes()].concat();
                            if job.steps { ask.push(1); }
                            if let Some(like) = &item.like && job.steps && active.like.is_some() && !active.useless.load(Relaxed) { ask.extend(like.key); ask.extend(like.mtime.to_le_bytes()); }
                            write_frame(&mut link.line, &ask, &[])?;
                        }
                        Some(file) => {
                            let mut data = Vec::new();
                            if let Err(e) = files::read_block(file, item.size, block, &mut data) { job.end(&active, Err(disk(e))); out.pop_back(); continue; }
                            let (codec, packed) = link.packer.encode(&data, job.steps, None);
                            let head = [&[PUT][..], &active.upload, &block.to_le_bytes(), &[codec], blake3::hash(&data).as_bytes()].concat();
                            let begun = Instant::now();
                            write_frame(&mut link.line, &head, &packed)?;
                            link.packer.sent(packed.len(), begun.elapsed());
                            job.line.fetch_add(packed.len() as u64, Relaxed);
                        }
                    }
                }
            }
        }
        let Some((active, block)) = out.front().cloned() else { return Ok(false) };
        let heard = link.hear();
        if let Err(e) = &heard && !of_file(e) && e.code != "damaged" { return Err(e.clone()); }
        out.pop_front();
        let size = files::length(job.items[active.index].size, block);
        let result = heard.and_then(|_| match &active.part {
            None => { job.moved(size, 0); Ok(active.left.fetch_sub(1, Relaxed) == 1) }
            Some(part) => {
                let (head, data) = link.body.split_at_checked(34).ok_or_else(|| fault("damaged", ""))?;
                let hash = head[2..].try_into().unwrap();
                let mut other = Vec::new();
                match &active.like {
                    Some(like) if head[1] == SHARED => { let _ = files::read_block(like, job.items[active.index].size, block, &mut other); }
                    _ if head[1] != 0 => active.useless.store(true, Relaxed),  // the other side packed it without that frame
                    _ => {}
                }
                let whole = decode(head[1], data, size, &hash, Some(&other)).inspect_err(|_| active.useless.store(true, Relaxed))?;
                if active.over.load(Relaxed) { return Ok(false); }
                let last = part.write(block, &whole, &hash).map_err(disk)?;
                job.moved(size, data.len());
                Ok(last)
            }
        });
        match result {
            Ok(false) => {}
            Ok(true) if active.part.is_some() => self.complete(job, &active, link)?,
            Ok(true) => job.add([Work::End(active)]),
            Err(e) if e.code == "damaged" && active.tries.fetch_add(1, Relaxed) < 5 => job.again(Work::Block(active, block)),
            Err(e) if e.code == "full" => job.halt(e),
            Err(e) => job.end(&active, Err(e)),
        }
        Ok(true)
    }
    fn open(&self, job: &Job, index: usize, link: &mut Link) -> Res<(Arc<Active>, Vec<u32>)> {
        let item = &job.items[index];
        let mut active = Active { index, part: None, source: None, like: None, useless: false.into(), upload: item.key, left: 0.into(), tries: 0.into(), over: false.into() };
        let missing = match job.way {
            Way::Fetch => {
                let part = Part::open(&item.path, item.size, item.mtime, &item.key).map_err(disk)?;
                let missing = part.missing();
                active.part = Some(part);
                active.like = item.like.as_ref().and_then(|like| File::open(&like.path).ok()).filter(|like| like.metadata().is_ok_and(|now| now.len() == item.size));
                missing
            }
            Way::Send { archive, .. } => {
                let file = File::open(&item.path).map_err(disk)?;
                let info = file.metadata().map_err(disk)?;
                let name = item.path.file_name().and_then(|n| n.to_str()).unwrap_or("");
                let answer = link.ask(&json!({"do": "put", "archive": archive, "name": name, "size": info.len(), "mtime": files::modified(&info)}))?;
                active.upload = unhex(answer["upload"].as_str().unwrap_or("")).ok_or_else(|| fault("protocol", ""))?;
                active.source = Some(file);
                answer["missing"].as_array().into_iter().flatten().filter_map(|b| b.as_u64()).map(|b| b as u32).filter(|b| files::length(item.size, *b) > 0).collect()
            }
        };
        active.left = (missing.len() as u32).into();
        Ok((Arc::new(active), missing))
    }
    /// All blocks are there: the file takes its name, or the other side takes it into its archive.
    fn complete(&self, job: &Job, active: &Arc<Active>, link: &mut Link) -> Res<()> {
        let result = match (&active.part, job.way) {
            (Some(part), _) => part.finish().map(|_| json!({})).map_err(disk),
            (None, Way::Send { context, .. }) => {
                link.line.sock.settle(IMPORT)?;
                let result = link.ask(&json!({"do": "put-end", "upload": hex(&active.upload), "context": context}));
                link.line.sock.settle(SILENCE)?;
                *job.last.lock().unwrap() = (Instant::now(), true);
                result
            }
            (None, Way::Fetch) => unreachable!("a fetched file has a part"),
        };
        match result {
            Err(e) if !of_file(&e) && e.code != "full" => { job.again(Work::End(active.clone())); Err(e) }
            result => { job.end(active, result); Ok(()) }
        }
    }
}
const _: () = assert!(LIMIT > BLOCK + 64);
impl From<io::Error> for Fault {
    fn from(_: io::Error) -> Self { fault("offline", "Компютърът не е достъпен.") }
}
