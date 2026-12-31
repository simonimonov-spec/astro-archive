//! Finds which files differ and takes only them out of the published ZIP, by ranges of bytes
//! (as electron-updater does with its block maps).
use crate::{fault::{At, Fault}, inflate::inflate, net::Session, release::{File, Release}};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{collections::HashSet, fs, io::Read, path::{Path, PathBuf}, thread};
use std::sync::{Mutex, atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed}};

pub const GITHUB: &str = "https://api.github.com/repos/simonimonov-spec/astro-archive/releases?per_page=100";
const GAP: u64 = 128 << 10; // bytes read in vain cost less than another request
const RUN: u64 = 16 << 20;
const LINES: usize = 4;

/// Shared with the window, which reads it a few times a second.
#[derive(Default)]
pub struct Progress {
    pub done: AtomicU64,
    pub total: AtomicU64,
    pub stop: AtomicBool,
}

/// A published release that has a description for this installer.
#[derive(Debug, Clone, PartialEq)]
pub struct Listed {
    pub tag: String,
    pub published: String,
    pub description: String,
    pub packages: Vec<(String, String)>, // name, address
}

/// The releases, the newest first.
pub fn listed(session: &Session, source: &str, stop: &AtomicBool) -> Result<Vec<Listed>, Fault> {
    let bytes = session.read(source, 8_000_000, stop)?;
    let value: Value = serde_json::from_slice(&bytes).map_err(|_| Fault::Damaged("releases".into()))?;
    let mut all: Vec<Listed> = value.as_array().into_iter().flatten().filter(|r| r["draft"] != true).filter_map(|r| {
        let assets: Vec<(String, String)> = r["assets"].as_array()?.iter()
            .filter_map(|a| Some((a["name"].as_str()?.to_owned(), a["browser_download_url"].as_str()?.to_owned()))).collect();
        Some(Listed {
            tag: r["tag_name"].as_str()?.to_owned(),
            published: r["published_at"].as_str()?.to_owned(),
            description: assets.iter().find(|a| a.0.ends_with(".files"))?.1.clone(),
            packages: assets,
        })
    }).collect();
    all.sort_by(|a, b| b.published.cmp(&a.published));
    Ok(all)
}

/// The files of the release that are missing in the program's folder or differ. Counts files in `progress`.
pub fn needed(program: &Path, release: &Release, progress: &Progress) -> Result<Vec<usize>, Fault> {
    let (next, found) = (AtomicUsize::new(0), Mutex::new(vec![]));
    progress.done.store(0, Relaxed);
    progress.total.store(release.files.len() as u64, Relaxed);
    thread::scope(|s| {
        for _ in 0..LINES {
            s.spawn(|| {
                let mut buffer = vec![0; 1 << 20];
                loop {
                    let i = next.fetch_add(1, Relaxed);
                    let Some(file) = release.files.get(i).filter(|_| !progress.stop.load(Relaxed)) else { return };
                    if !same(&program.join(&file.path), file, &mut buffer) {
                        found.lock().unwrap().push(i);
                    }
                    progress.done.fetch_add(1, Relaxed);
                }
            });
        }
    });
    if progress.stop.load(Relaxed) {
        return Err(Fault::Stopped);
    }
    let mut found = found.into_inner().unwrap();
    found.sort();
    Ok(found)
}

pub fn same(path: &Path, file: &File, buffer: &mut [u8]) -> bool {
    let Ok(mut open) = fs::File::open(path) else { return false };
    if !open.metadata().is_ok_and(|m| m.is_file() && m.len() == file.size) {
        return false;
    }
    let mut hash = Sha256::new();
    loop {
        match open.read(buffer) {
            Ok(0) => return hash.finalize()[..] == file.sha256,
            Ok(n) => hash.update(&buffer[..n]),
            Err(_) => return false,
        }
    }
}

/// Where the packed bytes of a file wait until everything is here.
pub fn staged(stage: &Path, file: &File) -> PathBuf {
    let name: String = file.sha256.iter().map(|b| format!("{b:02x}")).collect();
    stage.join(if file.deflated { name + ".z" } else { name })
}

/// The contents of a file, checked against the signed description.
pub fn unpack(packed: &[u8], file: &File) -> Result<Vec<u8>, Fault> {
    let wrong = || Fault::Damaged(file.path.clone());
    let plain = if file.deflated { inflate(packed, file.size as usize).map_err(|_| wrong())? } else { packed.to_vec() };
    if Sha256::digest(&plain)[..] == file.sha256 { Ok(plain) } else { Err(wrong()) }
}

#[derive(Debug, PartialEq)]
struct Run {
    from: u64,
    to: u64,
    files: Vec<usize>,
}

/// Neighbouring files go in one request.
fn runs(files: &[File], mut wanted: Vec<usize>) -> Vec<Run> {
    wanted.sort_by_key(|&i| files[i].offset);
    let mut runs: Vec<Run> = vec![];
    for i in wanted {
        let (from, to) = (files[i].offset, files[i].offset + files[i].packed);
        match runs.last_mut() {
            Some(run) if from <= run.to + GAP && to - run.from <= RUN => {
                run.to = run.to.max(to);
                run.files.push(i);
            }
            _ => runs.push(Run { from, to, files: vec![i] }),
        }
    }
    runs
}

/// Brings the packed bytes of the needed files into `stage`. What is already there is not taken again.
pub fn fetch(session: &Session, address: &str, release: &Release, needed: &[usize], stage: &Path, progress: &Progress) -> Result<(), Fault> {
    fs::create_dir_all(stage).at(stage)?;
    let mut seen = HashSet::new(); // equal files are taken once
    let unique: Vec<usize> = needed.iter().copied().filter(|&i| seen.insert(staged(stage, &release.files[i]))).collect();
    let (have, wanted): (Vec<_>, Vec<_>) = unique.into_iter()
        .partition(|&i| fs::metadata(staged(stage, &release.files[i])).is_ok_and(|m| m.len() == release.files[i].packed));
    let sum = |list: &[usize]| list.iter().map(|&i| release.files[i].packed).sum::<u64>();
    progress.done.store(sum(&have), Relaxed);
    progress.total.store(sum(&have) + sum(&wanted), Relaxed);
    let runs = runs(&release.files, wanted);
    let (next, known, failed) = (AtomicUsize::new(0), Mutex::new(address.to_owned()), Mutex::new(None));
    thread::scope(|s| {
        for _ in 0..LINES.min(runs.len()) {
            s.spawn(|| {
                while let Some(run) = runs.get(next.fetch_add(1, Relaxed)) {
                    if failed.lock().unwrap().is_some() {
                        return;
                    }
                    if let Err(fault) = bring(session, address, &known, release, run, stage, progress) {
                        failed.lock().unwrap().get_or_insert(fault);
                        return;
                    }
                }
            });
        }
    });
    failed.into_inner().unwrap().map_or(Ok(()), Err)
}

/// One run, tried again when the connection breaks; the files that already came are kept.
fn bring(session: &Session, origin: &str, known: &Mutex<String>, release: &Release, run: &Run, stage: &Path, progress: &Progress) -> Result<(), Fault> {
    let (mut at, mut address, mut tries) = (0, known.lock().unwrap().clone(), 0);
    while at < run.files.len() {
        let from = release.files[run.files[at]].offset;
        let mut held: Vec<u8> = vec![];
        let got = session.get(&address, Some((from, run.to)), &progress.stop, &mut |part| {
            held.extend_from_slice(part);
            while let Some(file) = run.files.get(at).map(|&i| &release.files[i]) {
                let start = (file.offset - from) as usize;
                let Some(packed) = held.get(start..start + file.packed as usize) else { break };
                unpack(packed, file)?;
                let (target, part) = (staged(stage, file), stage.join(format!("{}.part", file.offset)));
                fs::write(&part, packed).at(&part)?;
                fs::rename(&part, &target).at(&target)?;
                progress.done.fetch_add(file.packed, Relaxed);
                at += 1;
            }
            Ok(())
        });
        match got {
            Ok(answered) => {
                if at < run.files.len() {
                    return Err(Fault::Damaged(release.package.clone())); // the answer was shorter than asked
                }
                *known.lock().unwrap() = answered; // the next requests go there directly
            }
            Err(Fault::Offline | Fault::Server(403 | 429 | 500..)) if tries < 3 => {
                tries += 1;
                address = origin.to_owned(); // the address after a redirect is valid only for a while
                thread::sleep(std::time::Duration::from_millis(if cfg!(test) { 20 } else { 1000 * tries }));
            }
            Err(fault) => return Err(fault),
        }
    }
    Ok(())
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use std::{io::{BufRead, BufReader, Write}, net::TcpListener, sync::Arc};

    const ZIP: &[u8] = include_bytes!("../tests/small.zip");

    pub fn small() -> Release {
        Release::signed_by(include_bytes!("../tests/small.files"), include_str!("../tests/test-key.pub")).unwrap()
    }

    /// An empty folder of this test, with Cyrillic and a space in its name.
    pub fn folder(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("астро архив {} {name}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir_all(&folder).unwrap();
        folder
    }

    /// Serves `data`; `answer(n, asked)` may change the n-th answer: its status and its bytes, shorter than promised to break off.
    fn serve(data: &'static [u8], answer: impl Fn(usize, &[u8]) -> (u32, Vec<u8>) + Send + 'static) -> (String, Arc<AtomicUsize>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let (address, count) = (format!("http://{}/small.zip", listener.local_addr().unwrap()), Arc::new(AtomicUsize::new(0)));
        let counted = count.clone();
        thread::spawn(move || for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            let lines: Vec<String> = BufReader::new(&stream).lines().map_while(Result::ok).take_while(|l| !l.is_empty()).collect();
            let range = lines.iter().find_map(|l| l.strip_prefix("Range: bytes=")?.split_once('-')).unwrap();
            let asked = &data[range.0.parse().unwrap()..=range.1.parse::<usize>().unwrap()];
            let (status, bytes) = answer(counted.fetch_add(1, Relaxed), asked);
            let _ = write!(stream, "HTTP/1.1 {status} x\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", asked.len());
            let _ = stream.write_all(&bytes);
        });
        (address, count)
    }

    fn everything(release: &Release) -> Vec<usize> {
        (0..release.files.len()).collect()
    }

    #[test]
    fn neighbours_share_a_request() {
        let file = |offset, packed| File { path: String::new(), size: 0, sha256: [0; 32], offset, packed, deflated: true };
        let files = [file(0, 100), file(200, 100), file(300 + GAP, 50), file(400 + 2 * GAP, RUN), file(500 + 2 * GAP + RUN, 10)];
        let found = runs(&files, vec![4, 2, 0, 1, 3]);
        assert_eq!(found.iter().map(|r| r.files.clone()).collect::<Vec<_>>(), [vec![0, 1, 2], vec![3], vec![4]]);
        assert_eq!((found[0].from, found[0].to), (0, 350 + GAP));
        assert!(runs(&files, vec![]).is_empty());
    }

    #[test]
    fn brings_and_does_not_bring_twice() {
        let (release, stage, progress) = (small(), folder("fetch"), Progress::default());
        let (address, count) = serve(ZIP, |_, asked| (206, asked.to_vec()));
        let session = Session::new().unwrap();
        fetch(&session, &address, &release, &everything(&release), &stage, &progress).unwrap();
        assert_eq!(count.load(Relaxed), 1);
        for file in &release.files {
            assert_eq!(unpack(&fs::read(staged(&stage, file)).unwrap(), file).unwrap().len() as u64, file.size);
        }
        assert_eq!(progress.done.load(Relaxed), progress.total.load(Relaxed));
        fetch(&session, &address, &release, &everything(&release), &stage, &progress).unwrap();
        assert_eq!(count.load(Relaxed), 1);
        fs::remove_dir_all(stage).unwrap();
    }

    #[test]
    fn goes_on_after_a_broken_connection() {
        let (release, stage, progress) = (small(), folder("broken"), Progress::default());
        let (address, count) = serve(ZIP, |n, asked| (206, if n < 2 { asked[..asked.len() * 2 / 3].to_vec() } else { asked.to_vec() }));
        fetch(&Session::new().unwrap(), &address, &release, &everything(&release), &stage, &progress).unwrap();
        assert_eq!(count.load(Relaxed), 3);
        assert_eq!(progress.done.load(Relaxed), progress.total.load(Relaxed));
        fs::remove_dir_all(stage).unwrap();
    }

    #[test]
    fn believes_nothing_that_does_not_match() {
        let (release, session) = (small(), Session::new().unwrap());
        for (name, status, change, expected) in [("changed", 206, true, None), ("whole", 200, false, Some(Fault::Server(200))), ("missing", 404, false, Some(Fault::Server(404)))] {
            let (stage, progress) = (folder(name), Progress::default());
            let (address, _) = serve(ZIP, move |_, asked| {
                let mut bytes = asked.to_vec();
                if change {
                    bytes.iter_mut().for_each(|b| *b ^= 1);
                }
                (status, bytes)
            });
            let fault = fetch(&session, &address, &release, &everything(&release), &stage, &progress).unwrap_err();
            assert!(expected.map_or(matches!(fault, Fault::Damaged(_)), |e| e == fault), "{name}: {fault}");
            assert_eq!(fs::read_dir(&stage).unwrap().count(), 0, "{name}");
            fs::remove_dir_all(stage).unwrap();
        }
        let (stage, progress) = (folder("stopped"), Progress::default());
        progress.stop.store(true, Relaxed);
        let (address, _) = serve(ZIP, |_, asked| (206, asked.to_vec()));
        assert_eq!(fetch(&session, &address, &release, &everything(&release), &stage, &progress), Err(Fault::Stopped));
        fs::remove_dir_all(stage).unwrap();
    }

    #[test]
    fn nobody_answers() {
        let (release, stage, progress) = (small(), folder("offline"), Progress::default());
        let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port(); // free again at once
        let fault = fetch(&Session::new().unwrap(), &format!("http://127.0.0.1:{port}/a"), &release, &[0], &stage, &progress);
        assert_eq!(fault, Err(Fault::Offline));
        fs::remove_dir_all(stage).unwrap();
    }

    #[test]
    fn finds_only_what_differs() {
        let (release, program, progress) = (small(), folder("needed"), Progress::default());
        assert_eq!(needed(&program, &release, &progress).unwrap(), everything(&release));
        for file in &release.files {
            let to = program.join(&file.path);
            fs::create_dir_all(to.parent().unwrap()).unwrap();
            fs::write(to, unpack(&ZIP[file.offset as usize..][..file.packed as usize], file).unwrap()).unwrap();
        }
        assert!(needed(&program, &release, &progress).unwrap().is_empty());
        let at = |path: &str| release.files.iter().position(|f| f.path == path).unwrap();
        fs::write(program.join("Core/app.py"), "app = 2\n").unwrap(); // the same length
        fs::remove_file(program.join("start.pyw")).unwrap();
        assert_eq!(needed(&program, &release, &progress).unwrap(), [at("Core/app.py"), at("start.pyw")]);
        fs::remove_dir_all(program).unwrap();
    }

    /// Asks the real GitHub: cargo test -- --ignored
    #[test]
    #[ignore]
    fn github_gives_parts() {
        let (session, stop, mut got) = (Session::new().unwrap(), AtomicBool::new(false), vec![]);
        listed(&session, GITHUB, &stop).unwrap();
        let address = "https://github.com/simonimonov-spec/astro-archive/releases/download/beta2.0.1/AstroArchive2_Beta2.0.1_Windows_x64.zip";
        let answered = session.get(address, Some((0, 4)), &stop, &mut |part| { got.extend_from_slice(part); Ok(()) }).unwrap();
        assert_eq!(got, b"PK\x03\x04");
        assert!(answered.starts_with("https://release-assets.githubusercontent.com/"), "{answered}");
        got.clear();
        session.get(&answered, Some((0, 4)), &stop, &mut |part| { got.extend_from_slice(part); Ok(()) }).unwrap();
        assert_eq!(got, b"PK\x03\x04");
    }
}
