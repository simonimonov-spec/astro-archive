//! Two programs in one process, over real sockets. `Between` is a network that is slow, breaks or damages.
use crate::client::{Client, Item, Like, Peer, Way};
use crate::files::{self, Key};
use crate::host::{Archive, Entry, Host};
use crate::identity::{Id, Identity, fingerprint};
use crate::rice::tests::{Random, sky, stepped};
use crate::wire::{BLOCK, JSON, Timed, read_frame, write_frame};
use crate::{code, hex, key};
use rustls::pki_types::{CertificateDer, PrivatePkcs8KeyDer, ServerName};
use rustls::sign::CertifiedKey;
use rustls::{ClientConnection, StreamOwned};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{Shutdown, SocketAddr, SocketAddrV4, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering::SeqCst};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub struct Folder(pub PathBuf);
impl Folder {
    pub fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!("astro-share-{}-{}", std::process::id(), NEXT.fetch_add(1, SeqCst)));
        fs::create_dir_all(&path).unwrap();
        Self(path)
    }
}
impl Drop for Folder { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }

struct Pair { folder: Folder, host: Host, id: Id, client: Client, peer: Peer, files: Vec<Item> }
fn published(root: &Path, names: &[&str]) -> (Archive, Vec<(Key, u64, i64)>) {
    let mut files = HashMap::new();
    let mut rows = Vec::new();
    for name in names {
        let info = fs::metadata(root.join(name)).unwrap();
        let row = (key(name), info.len(), files::modified(&info));
        files.insert(row.0, Entry { path: root.join(name), size: row.1, mtime: row.2 });
        rows.push(row);
    }
    let bytes = rows.iter().map(|r| r.1).sum();
    let blob = names.join("\n").into_bytes();
    (Archive { name: "Кадри".into(), kind: "frames".into(), revision: blake3::hash(&blob).to_hex().to_string(), blob, root: Some(root.into()), files, bytes }, rows)
}
fn joined(host: &Host, name: &str) -> (Client, Peer) {
    let client = Client::new(Arc::new(Identity::create().unwrap()));
    let answer = client.pair(&host.invite(Duration::from_secs(60)).unwrap(), name).unwrap();
    let peer = Peer { address: answer["address"].as_str().unwrap().parse().unwrap(), id: crate::unhex(answer["id"].as_str().unwrap()).unwrap() };
    (client, peer)
}
/// A host with these files, and a program paired with it.
fn pair(contents: &[(&str, Vec<u8>)]) -> Pair {
    let folder = Folder::new();
    let (root, here) = (folder.0.join("there"), folder.0.join("here"));
    fs::create_dir_all(&root).unwrap(); fs::create_dir_all(&here).unwrap();
    for (name, data) in contents { fs::write(root.join(name), data).unwrap(); }
    let identity = Identity::create().unwrap();
    let host = Host::start(&identity, "Обсерватория", "127.0.0.1:0".parse().unwrap(), &folder.0.join("incoming"), vec![]).unwrap();
    let names: Vec<_> = contents.iter().map(|c| c.0).collect();
    let (archive, rows) = published(&root, &names);
    host.publish("frames", archive);
    let (client, peer) = joined(&host, "Лаптоп");
    let files = rows.iter().zip(&names).map(|(r, name)| Item { key: r.0, size: r.1, mtime: r.2, path: here.join(name), like: None }).collect();
    Pair { folder, id: identity.id(), host, client, peer, files }
}
fn code_of(answer: &Value, file: usize) -> &str { answer["results"][file]["code"].as_str().unwrap_or("ok") }

struct Between { address: SocketAddrV4, passed: Arc<AtomicU64>, rate: f64, cuts: AtomicUsize, cut_after: u64, flip_at: Option<u64>, stop: std::sync::atomic::AtomicBool }
impl Between {
    /// Everything from the host passes at most `rate` bytes a second in all; the first `cuts` connections end after `cut_after` bytes.
    fn start(to: SocketAddrV4, rate: f64, cuts: usize, cut_after: u64, flip_at: Option<u64>) -> Arc<Self> {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let SocketAddr::V4(address) = listener.local_addr().unwrap() else { panic!() };
        let between = Arc::new(Self { address, passed: Default::default(), rate, cuts: cuts.into(), cut_after, flip_at, stop: false.into() });
        let me = between.clone();
        let clock = Arc::new(Mutex::new(Instant::now()));
        thread::spawn(move || for near in listener.incoming() {
            if me.stop.load(SeqCst) { break; }
            let near = near.unwrap();
            let Ok(far) = TcpStream::connect(to) else { continue };
            let (mut from, mut into) = (near.try_clone().unwrap(), far.try_clone().unwrap());
            thread::spawn(move || { let _ = std::io::copy(&mut from, &mut into); let _ = into.shutdown(Shutdown::Both); });
            let (me, clock) = (me.clone(), clock.clone());
            thread::spawn(move || {
                let (mut from, mut into, mut buffer, mut seen) = (far, near, vec![0; 16 << 10], 0u64);
                while let Ok(n @ 1..) = from.read(&mut buffer) {
                    if let Some(at) = me.flip_at && seen <= at && at < seen + n as u64 && me.cuts.try_update(SeqCst, SeqCst, |c| c.checked_sub(1)).is_ok() { buffer[(at - seen) as usize] ^= 1; }
                    seen += n as u64;
                    if me.rate > 0.0 {
                        let until = { let mut next = clock.lock().unwrap(); *next = (*next).max(Instant::now()) + Duration::from_secs_f64(n as f64 / me.rate); *next };
                        thread::sleep(until.saturating_duration_since(Instant::now()));
                    }
                    if into.write_all(&buffer[..n]).is_err() { break; }
                    me.passed.fetch_add(n as u64, SeqCst);
                    if me.flip_at.is_none() && seen > me.cut_after && me.cuts.try_update(SeqCst, SeqCst, |c| c.checked_sub(1)).is_ok() { break; }
                }
                let _ = (into.shutdown(Shutdown::Both), from.shutdown(Shutdown::Both));
            });
        });
        between
    }
}

#[test]
fn files_arrive_the_same_from_several_connections() {
    let mut random = Random(9);
    let noise = |n: usize, r: &mut Random| (0..n).map(|_| r.next() as u8).collect::<Vec<_>>();
    let contents = [("a.fit", sky(5 * BLOCK + 2880, 1)), ("b.fits.fz", noise(3 * BLOCK + 1, &mut random)), ("c.jpg", noise(999, &mut random)), ("d.fit", vec![]), ("e.fit", sky(BLOCK, 2))];
    let p = pair(&contents);
    let hello = p.client.hello(&p.peer).unwrap();
    assert_eq!((hello["name"].as_str(), hello["archives"][0]["files"].as_u64(), hello["writable"].as_bool()), (Some("Обсерватория"), Some(5), Some(false)));
    let archive = &hello["archives"][0];
    let blob = p.client.catalog(&p.peer, "frames", archive["revision"].as_str().unwrap(), archive["packed"].as_u64().unwrap() as usize).unwrap();
    assert_eq!(blob, b"a.fit\nb.fits.fz\nc.jpg\nd.fit\ne.fit");
    assert_eq!(p.client.catalog(&p.peer, "frames", "old", 5).unwrap_err().code, "changed");
    let answer = p.client.transfer(&p.peer, &p.files, &Way::Fetch, 6, |_| true);
    for (i, (name, data)) in contents.iter().enumerate() {
        assert_eq!(code_of(&answer, i), "ok", "{name}");
        assert!(fs::read(&p.files[i].path).unwrap() == *data, "{name}");
        assert_eq!(files::modified(&fs::metadata(&p.files[i].path).unwrap()), p.files[i].mtime);
    }
    assert_eq!(answer["done"], answer["total"]);
    assert_eq!(fs::read_dir(p.folder.0.join("here")).unwrap().count(), 5);
    let status = p.host.status();
    assert_eq!((status["peers"][0]["name"].as_str(), status["peers"][0]["connected"].as_bool()), (Some("Лаптоп"), Some(true)));
}

#[test]
fn a_small_copy_comes_before_the_file() {
    let frame = crate::glance::tests::fits(1920, 1080, 1, true, |x, y, _| (x * 7 % 64 + y * 5 % 32) as i16);
    let p = pair(&[("a.fit", frame.clone()), ("b.txt", vec![7; 5000])]);
    let small = p.client.glance(&p.peer, &p.files[0]).unwrap();
    assert!(small.starts_with(b"SIMPLE  =") && small.len() * 6 < frame.len());
    assert_eq!(p.client.glance(&p.peer, &p.files[1]).unwrap_err().code, "kind");
    let other = |key: Key, mtime: i64| Item { key, mtime, size: p.files[0].size, path: p.files[0].path.clone(), like: None };
    assert_eq!(p.client.glance(&p.peer, &other([9; 16], p.files[0].mtime)).unwrap_err().code, "gone");
    assert_eq!(p.client.glance(&p.peer, &other(p.files[0].key, 5)).unwrap_err().code, "changed");
    assert!(p.client.glance(&p.peer, &p.files[0]).unwrap() == small);  // a refusal did not end the connection
    assert_eq!(p.host.status()["peers"][0]["connected"].as_bool(), Some(true));
    let stranger = Client::new(Arc::new(Identity::create().unwrap()));
    assert_eq!(stranger.glance(&p.peer, &p.files[0]).unwrap_err().code, "denied");
}

#[test]
fn a_stranger_gets_nothing() {
    let p = pair(&[("a.fit", sky(BLOCK, 1))]);
    let stranger = Client::new(Arc::new(Identity::create().unwrap()));
    assert_eq!(stranger.hello(&p.peer).unwrap_err().code, "denied");
    let answer = stranger.transfer(&p.peer, &p.files, &Way::Fetch, 4, |_| true);
    assert_eq!(code_of(&answer, 0), "denied");
    assert!(!p.files[0].path.exists());
}

#[test]
fn a_code_works_once_and_for_a_while() {
    let p = pair(&[]);
    let new = || Client::new(Arc::new(Identity::create().unwrap()));
    let used = p.host.invite(Duration::from_secs(60)).unwrap();
    assert!(new().pair(&used, "x").is_ok());
    assert_eq!(new().pair(&used, "x").unwrap_err().code, "denied");
    let late = p.host.invite(Duration::from_millis(30)).unwrap();
    thread::sleep(Duration::from_millis(60));
    assert_eq!(new().pair(&late, "x").unwrap_err().code, "denied");
    let (old, _) = (p.host.invite(Duration::from_secs(60)).unwrap(), p.host.invite(Duration::from_secs(60)).unwrap());
    assert_eq!(new().pair(&old, "x").unwrap_err().code, "denied");  // a newer code replaces the older one
    assert_eq!(p.host.status()["peers"].as_array().unwrap().len(), 2);
}

#[test]
fn guessing_a_code_ends_it() {
    let p = pair(&[]);
    let good = p.host.invite(Duration::from_secs(60)).unwrap();
    let mut wrong = code::decode(&good).unwrap();
    wrong.secret[15] ^= 1;
    for _ in 0..5 { assert_eq!(Client::new(Arc::new(Identity::create().unwrap())).pair(&code::encode(&wrong), "x").unwrap_err().code, "denied"); }
    assert_eq!(Client::new(Arc::new(Identity::create().unwrap())).pair(&good, "x").unwrap_err().code, "denied");
}

#[test]
fn another_program_at_the_address_is_noticed() {
    let (one, two) = (pair(&[]), pair(&[]));
    let peer = Peer { address: two.peer.address, id: one.id };
    assert_eq!(one.client.hello(&peer).unwrap_err().code, "identity");
}

/// A certificate is public; the one who only copied it must not pass, in either direction.
#[test]
fn a_copied_certificate_without_its_key_is_refused() {
    #[derive(Debug)] struct Copied(Arc<CertifiedKey>);
    impl rustls::client::ResolvesClientCert for Copied {
        fn resolve(&self, _: &[&[u8]], _: &[rustls::SignatureScheme]) -> Option<Arc<CertifiedKey>> { Some(self.0.clone()) }
        fn has_certs(&self) -> bool { true }
    }
    impl rustls::server::ResolvesServerCert for Copied { fn resolve(&self, _: rustls::server::ClientHello) -> Option<Arc<CertifiedKey>> { Some(self.0.clone()) } }
    let copied = |cert: &[u8]| {
        let other = Identity::create().unwrap();
        let key = rustls::crypto::ring::sign::any_supported_type(&PrivatePkcs8KeyDer::from(other.key).into()).unwrap();
        Arc::new(Copied(Arc::new(CertifiedKey::new(vec![CertificateDer::from(cert.to_vec())], key))))
    };
    // The client shows the certificate of a paired program.
    let p = pair(&[]);
    let victim = Identity::create().unwrap();
    p.client.pair(&p.host.invite(Duration::from_secs(60)).unwrap(), "x").unwrap();  // a second time: a new code works for a known program too
    Client::new(Arc::new(Identity { cert: victim.cert.clone(), key: victim.key.clone() })).pair(&p.host.invite(Duration::from_secs(60)).unwrap(), "victim").unwrap();
    let mut config = (*Identity::create().unwrap().client(p.id).unwrap()).clone();
    config.client_auth_cert_resolver = copied(&victim.cert);
    let hello = |config| -> std::io::Result<Vec<u8>> {
        let line = ClientConnection::new(Arc::new(config), ServerName::try_from("astro-archive").unwrap()).unwrap();
        let mut tcp = Timed::new(TcpStream::connect(p.peer.address)?, Duration::from_secs(5))?;
        assert!(tcp.greet()?);
        let mut line = StreamOwned::new(line, tcp);
        let mut body = Vec::new();
        write_frame(&mut line, &[JSON], br#"{"do":"hello"}"#)?;
        read_frame(&mut line, 1 << 16, &mut body)?;
        Ok(body)
    };
    assert!(hello(config).is_err());
    assert!(hello((*victim.client(p.id).unwrap()).clone()).unwrap().starts_with(b"\0{"));  // the real one gets an answer
    // A server shows the certificate of the host.
    let host = Identity::create().unwrap();
    let mut config = (*Identity::create().unwrap().server().unwrap()).clone();
    config.cert_resolver = copied(&host.cert);
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let SocketAddr::V4(address) = listener.local_addr().unwrap() else { panic!() };
    thread::spawn(move || {
        let mut tcp = Timed::new(listener.accept().unwrap().0, Duration::from_secs(5)).unwrap();
        assert!(tcp.greet().unwrap());
        let mut line = StreamOwned::new(rustls::ServerConnection::new(Arc::new(config)).unwrap(), tcp);
        while line.conn.is_handshaking() { if line.conn.complete_io(&mut line.sock).is_err() { return; } }
    });
    assert_eq!(fingerprint(&host.cert), host.id());
    assert_eq!(p.client.hello(&Peer { address, id: host.id() }).unwrap_err().code, "identity");
}

#[test]
fn older_tls_is_refused() {
    let p = pair(&[]);
    let mut hello = vec![3, 3]; hello.extend([7; 32]); hello.extend([0, 0, 2, 0xc0, 0x2f, 1, 0]);
    let extensions = [&[0, 10, 0, 4, 0, 2, 0, 23][..], &[0, 13, 0, 6, 0, 4, 4, 3, 8, 4]].concat();
    hello.extend((extensions.len() as u16).to_be_bytes()); hello.extend(extensions);
    let mut record = vec![22, 3, 1]; record.extend((hello.len() as u16 + 4).to_be_bytes()); record.extend([1, 0]); record.extend((hello.len() as u16).to_be_bytes()); record.extend(hello);
    let mut tcp = TcpStream::connect(p.peer.address).unwrap();
    tcp.write_all(b"ASTRO-SHARE/3\n").unwrap();
    tcp.write_all(&record).unwrap();
    let mut answer = Vec::new();
    let _ = tcp.read_to_end(&mut answer);
    assert_eq!((answer[14], answer.last()), (21, Some(&70)));  // an alert: protocol_version
}

#[test]
fn another_kind_of_program_is_not_talked_to() {
    let p = pair(&[]);
    let mut tcp = TcpStream::connect(p.peer.address).unwrap();
    tcp.write_all(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n").unwrap();
    let mut answer = Vec::new();
    let _ = tcp.read_to_end(&mut answer);
    assert_eq!(answer, b"ASTRO-SHARE/3\n");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let SocketAddr::V4(address) = listener.local_addr().unwrap() else { panic!() };
    thread::spawn(move || { let mut tcp = listener.accept().unwrap().0; let _ = tcp.read(&mut [0; 64]); let _ = tcp.write_all(b"HTTP/1.1 400 Bad Request\r\n\r\n"); });
    assert_eq!(p.client.hello(&Peer { address, id: p.id }).unwrap_err().code, "version");
}

#[test]
fn only_what_is_in_the_catalogue_is_given() {
    let mut p = pair(&[("a.fit", sky(BLOCK, 1)), ("b.fit", sky(BLOCK, 2)), ("c.fit", sky(BLOCK, 3)), ("d.fit", sky(BLOCK, 4)), ("e.fit", sky(BLOCK, 5))]);
    let there = p.folder.0.join("there");
    fs::write(p.folder.0.join("secret.fit"), sky(BLOCK, 6)).unwrap();
    p.files[1].key = key("../secret.fit");                      // not in the catalogue
    fs::write(there.join("c.fit"), sky(BLOCK, 7)).unwrap();     // another content since the catalogue
    fs::remove_file(there.join("d.fit")).unwrap();              // gone since the catalogue
    let answer = p.client.transfer(&p.peer, &p.files, &Way::Fetch, 4, |_| true);
    assert_eq!([0, 1, 2, 3, 4].map(|i| code_of(&answer, i)), ["ok", "gone", "changed", "gone", "ok"]);
    assert!(!p.files[1].path.exists() && !p.files[2].path.exists());
}

#[cfg(windows)]
#[test]
fn a_link_out_of_the_archive_is_not_followed() {
    let p = pair(&[]);
    let (there, outside) = (p.folder.0.join("there"), p.folder.0.join("outside"));
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("a.fit"), sky(BLOCK, 1)).unwrap();
    assert!(std::process::Command::new("cmd").args(["/c", "mklink", "/J"]).arg(there.join("in")).arg(&outside).output().unwrap().status.success());
    let (archive, rows) = published(&there, &["in/a.fit"]);
    p.host.publish("frames", archive);
    let item = Item { key: rows[0].0, size: rows[0].1, mtime: rows[0].2, path: p.folder.0.join("here/a.fit"), like: None };
    let answer = p.client.transfer(&p.peer, &[item], &Way::Fetch, 1, |_| true);
    fs::remove_dir(there.join("in")).unwrap();  // the link alone
    assert_eq!(code_of(&answer, 0), "gone");
    assert!(outside.join("a.fit").exists());
}

#[test]
fn a_broken_line_continues_and_does_not_start_again() {
    let data = sky(24 * BLOCK, 1);
    let p = pair(&[("a.fit", data.clone())]);
    let between = Between::start(p.peer.address, 0.0, 6, 3 * BLOCK as u64 / 2, None);
    let answer = p.client.transfer(&Peer { address: between.address, id: p.id }, &p.files, &Way::Fetch, 4, |_| true);
    assert_eq!(code_of(&answer, 0), "ok");
    assert!(fs::read(&p.files[0].path).unwrap() == data);
    assert_eq!(between.cuts.load(SeqCst), 0);
    assert_eq!(answer["done"], answer["total"]);  // no block was counted twice
}

#[test]
fn a_flipped_bit_never_reaches_the_file() {
    let data = sky(8 * BLOCK, 1);
    let p = pair(&[("a.fit", data.clone())]);
    let between = Between::start(p.peer.address, 0.0, 3, 0, Some(BLOCK as u64 / 2));
    let answer = p.client.transfer(&Peer { address: between.address, id: p.id }, &p.files, &Way::Fetch, 3, |_| true);
    assert_eq!((code_of(&answer, 0), between.cuts.load(SeqCst)), ("ok", 0));
    assert!(fs::read(&p.files[0].path).unwrap() == data);
}

#[test]
fn stopping_is_quick_and_the_rest_comes_later() {
    let data = sky(40 * BLOCK, 1);
    let p = pair(&[("a.fit", data.clone())]);
    let between = Between::start(p.peer.address, 40e6, 0, 0, None);
    let slow = Peer { address: between.address, id: p.id };
    let mut stopped = None;
    let answer = p.client.transfer(&slow, &p.files, &Way::Fetch, 4, |state| { let on = state["done"].as_u64().unwrap() < 8 * BLOCK as u64; if !on { stopped.get_or_insert(Instant::now()); } on });
    assert!(stopped.unwrap().elapsed() < Duration::from_millis(700));
    assert_eq!(code_of(&answer, 0), "cancelled");
    assert!(!p.files[0].path.exists());
    let mut first = None;
    let answer = p.client.transfer(&p.peer, &p.files, &Way::Fetch, 4, |s| { first.get_or_insert(s["done"].as_u64().unwrap()); true });
    assert_eq!(code_of(&answer, 0), "ok");
    assert!(answer["line"].as_u64().unwrap() <= 34 * BLOCK as u64, "{answer}");  // the first 8 or more were not sent again
    assert!(fs::read(&p.files[0].path).unwrap() == data);
}

#[test]
fn a_slow_line_gets_packed_blocks() {
    let data = sky(24 * BLOCK, 1);
    let p = pair(&[("a.fit", data.clone())]);
    let between = Between::start(p.peer.address, 15e6, 0, 0, None);
    let answer = p.client.transfer(&Peer { address: between.address, id: p.id }, &p.files, &Way::Fetch, 4, |_| true);
    assert!(fs::read(&p.files[0].path).unwrap() == data);
    let (done, line) = (answer["done"].as_u64().unwrap(), answer["line"].as_u64().unwrap());
    assert!(line * 10 < done * 8, "{line} of {done}");
}

#[test]
fn a_frame_that_is_here_makes_one_like_it_smaller() {
    let (a, b, strange) = (stepped(BLOCK * 3 / 2, 3, Some(9)), stepped(BLOCK * 3 / 2, 4, Some(9)), stepped(BLOCK * 3 / 2, 5, Some(77)));
    let p = pair(&[("a.fit", a.clone()), ("b.fit", b.clone()), ("c.fit", strange)]);
    let peer = Peer { address: Between::start(p.peer.address, 5e6, 0, 0, None).address, id: p.id };  // so slow that packing pays on a busy computer too
    assert_eq!(code_of(&p.client.transfer(&peer, &[item(&p, 0, "a", None), item(&p, 2, "c", None)], &Way::Fetch, 1, |_| true), 0), "ok");
    let like = |file: usize, here: &str| Some(Like { key: p.files[file].key, mtime: p.files[file].mtime, path: p.folder.0.join("here").join(here) });
    let line = |name: &str, like| {
        let answer = p.client.transfer(&peer, &[item(&p, 1, name, like)], &Way::Fetch, 1, |_| true);
        assert!(fs::read(p.folder.0.join("here").join(name)).unwrap() == b, "{name}: {answer}");
        answer["line"].as_f64().unwrap() / b.len() as f64
    };
    let old = line("1", like(0, "a"));  // not greeted: nobody knows whether the other side can do more
    assert!(p.client.hello(&peer).unwrap()["steps"] == true);
    let (own, shared, other) = (line("2", None), line("3", like(0, "a")), line("4", like(2, "c")));
    assert!(own < old - 0.05 && shared < own - 0.1 && (other - own).abs() < 0.03, "{old} {own} {shared} {other}");
    line("5", like(0, "c"));       // another file than the other side thinks
    line("6", like(0, "nowhere"));
    line("7", Some(Like { key: [7; 16], mtime: 1, path: p.folder.0.join("here/a") }));
}
/// The file `n` of the pair, to be written under another name here.
fn item(p: &Pair, n: usize, name: &str, like: Option<Like>) -> Item { Item { key: p.files[n].key, size: p.files[n].size, mtime: p.files[n].mtime, path: p.folder.0.join("here").join(name), like } }

#[test]
fn a_removed_computer_is_cut_off_at_once() {
    let p = pair(&[("a.fit", sky(60 * BLOCK, 1))]);
    let between = Between::start(p.peer.address, 40e6, 0, 0, None);
    let id = crate::unhex(p.host.status()["peers"][0]["id"].as_str().unwrap()).unwrap();
    let mut removed = None;
    let answer = p.client.transfer(&Peer { address: between.address, id: p.id }, &p.files, &Way::Fetch, 4, |s| {
        if removed.is_none() && s["done"].as_u64().unwrap() > 0 { p.host.remove(&id); removed = Some(Instant::now()); }
        true
    });
    assert_eq!(code_of(&answer, 0), "denied");
    assert!(removed.unwrap().elapsed() < Duration::from_secs(3));
    assert_eq!(p.client.hello(&p.peer).unwrap_err().code, "denied");
}

#[test]
fn three_programs_at_once_all_get_their_files() {
    let data = sky(12 * BLOCK, 1);
    let p = pair(&[("a.fit", data.clone()), ("b.fit", data.clone())]);
    let others: Vec<_> = (0..3).map(|i| joined(&p.host, &format!("{i}"))).collect();
    thread::scope(|scope| for (i, (client, peer)) in others.iter().enumerate() {
        let (p, data) = (&p, &data);
        scope.spawn(move || {
            let files: Vec<_> = p.files.iter().map(|f| Item { path: p.folder.0.join(format!("here/{i}-{}", f.path.file_name().unwrap().to_str().unwrap())), like: None, ..*f }).collect();
            let answer = client.transfer(peer, &files, &Way::Fetch, 8, |_| true);
            for (n, f) in files.iter().enumerate() { assert_eq!(code_of(&answer, n), "ok"); assert!(fs::read(&f.path).unwrap() == *data); }
        });
    });
}

#[test]
fn importing_needs_permission_and_goes_to_one_folder() {
    let p = pair(&[]);
    let stack = p.folder.0.join("here/stack.fit");
    let data = sky(9 * BLOCK + 5, 1);
    fs::write(&stack, &data).unwrap();
    let info = fs::metadata(&stack).unwrap();
    let items = [Item { key: key("up"), size: info.len(), mtime: files::modified(&info), path: stack, like: None }];
    let way = Way::Send { archive: "frames".into(), context: json!({"kind": "stack"}) };
    assert_eq!(code_of(&p.client.transfer(&p.peer, &items, &way, 4, |_| true), 0), "denied");
    assert!(!p.folder.0.join("incoming").exists());
    p.host.allow_writing(true);
    p.client.forget(&p.peer);
    let _ = p.host.events(Duration::ZERO);  // paired
    let answer = thread::scope(|scope| {
        let sending = scope.spawn(|| p.client.transfer(&p.peer, &items, &way, 4, |_| true));
        let event = loop { if let Some(e) = p.host.events(Duration::from_millis(200)).pop() { break e; } };
        let file = PathBuf::from(event["file"].as_str().unwrap());
        assert!(file.starts_with(p.folder.0.join("incoming")) && fs::read(&file).unwrap() == data);
        assert_eq!((event["archive"].as_str(), event["context"]["kind"].as_str()), (Some("frames"), Some("stack")));
        p.host.answer(event["ticket"].as_u64().unwrap(), json!({"path": "2026/stack.fit"}));
        sending.join().unwrap()
    });
    assert_eq!(answer["results"][0]["path"], "2026/stack.fit");
}

#[test]
fn an_absent_computer_is_told_in_a_few_seconds() {
    let p = pair(&[("a.fit", sky(BLOCK, 1))]);
    p.host.stop();
    let begun = Instant::now();
    let answer = p.client.transfer(&p.peer, &p.files, &Way::Fetch, 4, |_| true);
    assert_eq!(code_of(&answer, 0), "offline");
    assert!(begun.elapsed() < Duration::from_secs(14), "{:?}", begun.elapsed());
    assert_eq!(p.client.hello(&p.peer).unwrap_err().code, "offline");
}

#[test]
fn it_listens_on_one_address_only() {
    let start = |address: &str| Host::start(&Identity::create().unwrap(), "x", address.parse().unwrap(), Path::new("x"), vec![]).map(|h| h.address).map_err(|e| e.code);
    assert_eq!(start("0.0.0.0:0").unwrap_err(), "address");
    assert_eq!(start("203.0.113.5:0").unwrap_err(), "address");  // an address this computer does not have
    assert!(start("127.0.0.1:0").is_ok());
    let p = pair(&[]);
    assert_eq!(start(&p.peer.address.to_string()).unwrap_err(), "port");
    assert_eq!(hex(&p.id).len(), 64);
}

/// cargo test --release speed -- --ignored --nocapture
#[test]
#[ignore]
fn speed() {
    let contents: Vec<(String, Vec<u8>)> = (0..24).map(|i| (format!("{i}.fit"), sky(16_600_000, i + 1))).collect();
    let p = pair(&contents.iter().map(|(n, d)| (n.as_str(), d.clone())).collect::<Vec<_>>());
    let block = &contents[0].1[..BLOCK];
    let begun = Instant::now();
    let packed = (0..50).map(|_| crate::rice::pack(block, true, None).unwrap()).last().unwrap();
    let packing = 50.0 * BLOCK as f64 / begun.elapsed().as_secs_f64() / 1e6;
    let begun = Instant::now();
    for _ in 0..50 { crate::rice::unpack(packed.0, &packed.1, BLOCK, None).unwrap(); }
    println!("rice one thread: {packing:.0} MB/s in, {:.0} MB/s out, size x{:.2}", 50.0 * BLOCK as f64 / begun.elapsed().as_secs_f64() / 1e6, packed.1.len() as f64 / BLOCK as f64);
    for workers in [1, 2, 4, 6, 8, 4, 6] {
        for f in &p.files { let _ = fs::remove_file(&f.path); }
        let answer = p.client.transfer(&p.peer, &p.files, &Way::Fetch, workers, |_| true);
        println!("{workers} connections: {:.0} MB/s", answer["done"].as_f64().unwrap() / answer["seconds"].as_f64().unwrap() / 1e6);
    }
}
