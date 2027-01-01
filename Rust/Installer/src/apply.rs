//! Puts the new files in place, all or none, and takes the program away without touching anything else.
//!
//! The new files are first written and checked in `.update/new`. Then the journal is written, and from
//! then on every file is only renamed: the old one to `.update/old`, the new one to its place. Without
//! a journal nothing has changed yet; with one, `resume` finishes the work after a power cut: start.pyw
//! sees the journal and calls for it, so it is the first file to be exchanged and the last to be removed.
use crate::{fault::{At, Fault}, fetch::{staged, unpack}, release::{File, Release}};
use std::{collections::{BTreeMap, BTreeSet, HashSet}, fs, io::{ErrorKind, Write}, os::windows::fs::MetadataExt, path::{Path, PathBuf}, sync::{Mutex, atomic::{AtomicUsize, Ordering::Relaxed}}, thread, time::Duration};

const WORK: &str = ".update";
const JOURNAL: &str = "journal";
/// The description of what is installed, for the removal without internet.
pub const LIST: &str = ".runtime/release.files";
/// Files of the program that the user had changed by hand, as they were before an update or a repair.
pub const CHANGED: &str = "Changed files";
/// What finishes a work that was cut off.
const RESCUE: [&str; 2] = ["start.pyw", "Tools/AstroArchiveSetup.exe"];

/// `true` for the owner's working copy: it is never updated or removed.
pub fn working_copy(program: &Path) -> bool {
    program.join(".git").exists()
}

/// Nothing is written or removed through a link that stands inside the program's folder.
fn inside(program: &Path, relative: &str) -> Result<PathBuf, Fault> {
    Folders::default().inside(program, relative)
}

/// The folders that were already looked at or made: thousands of files stand in a few hundred.
#[derive(Default)]
struct Folders {
    seen: HashSet<PathBuf>,
    made: HashSet<PathBuf>,
}
impl Folders {
    fn inside(&mut self, program: &Path, relative: &str) -> Result<PathBuf, Fault> {
        let mut path = program.to_path_buf();
        for part in relative.split('/') {
            path.push(part);
            if self.seen.contains(&path) {
                continue;
            }
            match fs::symlink_metadata(&path) {
                Ok(m) if m.file_attributes() & 0x400 != 0 => return Err(Fault::Linked(path.display().to_string())), // a reparse point
                Ok(m) if m.is_dir() => { self.seen.insert(path.clone()); }
                _ => {}
            }
        }
        Ok(path)
    }

    fn parent(&mut self, path: &Path) -> Result<(), Fault> {
        let folder = path.parent().unwrap_or(path);
        if !self.made.contains(folder) {
            fs::create_dir_all(folder).at(folder)?;
            self.made.insert(folder.to_path_buf());
        }
        Ok(())
    }
}

fn parent(path: &Path) -> Result<(), Fault> {
    Folders::default().parent(path)
}

/// A virus scanner may hold a new file for a moment.
fn rename(from: &Path, to: &Path) -> Result<(), Fault> {
    let mut tries = 0;
    loop {
        match fs::rename(from, to) {
            Err(e) if tries < 20 && matches!(e.raw_os_error(), Some(5 | 32 | 33)) => {
                tries += 1;
                thread::sleep(Duration::from_millis(if cfg!(test) { 1 } else { 100 }));
            }
            done => return done.at(to),
        }
    }
}

/// Replaces the `needed` files with the staged ones and drops the files of earlier releases.
/// `step(files done)` is called for every file written; an error from it stops the work.
pub fn apply(program: &Path, release: &Release, description: &[u8], needed: &[usize], stage: &Path, step: &mut dyn FnMut(u64) -> Result<(), Fault>) -> Result<(), Fault> {
    if working_copy(program) {
        return Err(Fault::Denied(program.display().to_string()));
    }
    fs::create_dir_all(program).at(program)?;
    let work = inside(program, WORK)?;
    if work.join(JOURNAL).exists() {
        resume(program)?;
    }
    let result = prepare(program, &work, release, description, needed, stage, step).and_then(|journal| {
        commit(program, &work, journal, &mut |_| ())
    });
    keep_changed(program, &work);
    if !work.join(JOURNAL).exists() {
        let _ = fs::remove_dir_all(&work); // the old files; a held one waits for the next time
    }
    result
}

/// A replaced file that was not as its release had made it is put aside.
fn keep_changed(program: &Path, work: &Path) {
    use sha2::{Digest, Sha256};
    let old = work.join("old"); // with the description that was replaced too
    if !program.join(LIST).exists() {
        return; // the program is being removed
    }
    for file in installed(&old).iter().flat_map(|was| &was.files) {
        let old = old.join(&file.path);
        if fs::read(&old).is_ok_and(|bytes| Sha256::digest(bytes)[..] != file.sha256)
            && let Ok(aside) = inside(program, &format!("{CHANGED}/{}", file.path)) && parent(&aside).is_ok() {
            let _ = fs::rename(&old, &aside);
        }
    }
}

/// All the lines of the journal, or none of them.
fn commit(program: &Path, work: &Path, mut journal: Vec<String>, tick: &mut dyn FnMut(u64)) -> Result<(), Fault> {
    journal.sort_by_key(|line| match (RESCUE.contains(&&line[1..]), line.starts_with('+')) { (true, true) => 0, (true, false) => 2, _ => 1 });
    fs::create_dir_all(work).at(work)?;
    write(&work.join("journal.tmp"), journal.join("\n").as_bytes(), true)?;
    rename(&work.join("journal.tmp"), &work.join(JOURNAL))?;
    exchange(program, work, &journal, tick).inspect_err(|_| {
        let _ = back(program, work, &journal);
    })
}

/// `flush`: the bytes are on the disk before the journal says so.
fn write(path: &Path, bytes: &[u8], flush: bool) -> Result<(), Fault> {
    let mut file = fs::File::create(path).at(path)?;
    file.write_all(bytes).and_then(|()| if flush { file.sync_all() } else { Ok(()) }).at(path)
}

/// Lines of the journal: `+path` for a new file, `-path` for one to drop.
fn prepare(program: &Path, work: &Path, release: &Release, description: &[u8], needed: &[usize], stage: &Path, step: &mut dyn FnMut(u64) -> Result<(), Fault>) -> Result<Vec<String>, Fault> {
    if work.exists() {
        fs::remove_dir_all(work).at(work)?;
    }
    fs::create_dir_all(work).at(work)?;
    let flush = program.join("start.pyw").exists(); // a new installation has no old files to protect
    unpack_all(program, &work.join("new"), release, needed, stage, flush, step)?;
    let mut journal: Vec<String> = needed.iter().map(|&i| format!("+{}", release.files[i].path)).collect();
    let list = work.join("new").join(LIST);
    parent(&list)?;
    write(&list, description, flush)?;
    journal.push(format!("+{LIST}"));
    for path in &release.gone {
        if inside(program, path)?.is_file() {
            journal.push(format!("-{path}"));
        }
    }
    for (_, files) in compiled(program, &mut Folders::default(), release.gone.iter().map(String::as_str))? {
        journal.extend(files.iter().map(|file| format!("-{file}")));
    }
    Ok(journal)
}

/// What Python had made beside these files: every `__pycache__` with the files in it that are theirs.
fn compiled<'a>(program: &Path, there: &mut Folders, files: impl Iterator<Item = &'a str>) -> Result<Vec<(PathBuf, Vec<String>)>, Fault> {
    let mut caches = BTreeMap::<String, HashSet<&str>>::new();
    for (folder, stem) in files.filter_map(|f| f.strip_suffix(".py")).map(|f| f.rsplit_once('/').unwrap_or(("", f))) {
        caches.entry(format!("{folder}/__pycache__").trim_start_matches('/').to_owned()).or_default().insert(stem);
    }
    caches.iter().map(|(relative, stems)| {
        let cache = there.inside(program, relative)?;
        let names = fs::read_dir(&cache).into_iter().flatten().flatten().map(|e| e.file_name().to_string_lossy().into_owned());
        let files = names.filter(|name| name.split_once(".cpython-").is_some_and(|(stem, rest)| stems.contains(stem) && rest.contains(".pyc")))
            .map(|name| format!("{relative}/{name}")).collect();
        Ok((cache, files))
    }).collect()
}

/// Unpacks the staged files, each checked once more, on a few threads: virus scanners hold every new file for a while.
fn unpack_all(program: &Path, new: &Path, release: &Release, needed: &[usize], stage: &Path, flush: bool, step: &mut dyn FnMut(u64) -> Result<(), Fault>) -> Result<(), Fault> {
    let (next, done, failed) = (AtomicUsize::new(0), AtomicUsize::new(0), Mutex::new(None::<Fault>));
    let one = |file: &File, folders: &mut Folders| {
        folders.inside(program, &file.path)?;
        let from = staged(stage, file);
        let plain = fs::read(&from).at(&from).and_then(|packed| unpack(&packed, file)).inspect_err(|fault| {
            if matches!(fault, Fault::Damaged(_)) {
                let _ = fs::remove_file(&from); // the next time it is taken again
            }
        })?;
        let to = new.join(&file.path);
        folders.parent(&to)?;
        write(&to, &plain, flush)
    };
    thread::scope(|s| {
        for _ in 0..4.min(needed.len()) {
            s.spawn(|| {
                let mut folders = Folders::default();
                while let Some(&i) = needed.get(next.fetch_add(1, Relaxed)) {
                    if failed.lock().unwrap().is_some() {
                        return;
                    }
                    match one(&release.files[i], &mut folders) {
                        Ok(()) => { done.fetch_add(1, Relaxed); }
                        Err(fault) => { failed.lock().unwrap().get_or_insert(fault); }
                    }
                }
            });
        }
        while failed.lock().unwrap().is_none() {
            let now = done.load(Relaxed);
            if let Err(fault) = step(now as u64) {
                failed.lock().unwrap().get_or_insert(fault);
            }
            if now == needed.len() {
                break;
            }
            thread::sleep(Duration::from_millis(if cfg!(test) { 1 } else { 50 }));
        }
    });
    failed.into_inner().unwrap().map_or(Ok(()), Err)
}

/// What the updating of Beta 2 and 2.0.1 had left in the program's data: whole packages and copies of Python.
/// Only what is named as they did it; what is held or is not for us to delete stays.
pub fn drop_downloads(data: &Path) {
    let Ok(updates) = inside(data, "Updates") else { return };
    let hex = |text: &str, length: usize| text.len() == length && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    for entry in fs::read_dir(&updates).into_iter().flatten().flatten() {
        let (path, name) = (entry.path(), entry.file_name().to_string_lossy().into_owned());
        let Ok(kind) = entry.file_type() else { continue }; // a link is neither a file nor a folder
        let package = name.starts_with("AstroArchive") && name.contains("_Windows_x64") && name.ends_with(".zip");
        let part = name.strip_prefix(".update-").and_then(|n| n.strip_suffix(".part")).is_some_and(|n| hex(n, 32));
        if kind.is_file() && (package || part) {
            let _ = fs::remove_file(path);
        } else if kind.is_dir() && name.strip_prefix("stage-").is_some_and(|n| hex(n, 12)) && path.join("apply_update.py").is_file() {
            let _ = fs::remove_dir_all(path);
        }
    }
    let _ = fs::remove_dir(updates); // only when it is empty
}

/// Can be repeated: what is already in place is passed by.
fn exchange(program: &Path, work: &Path, journal: &[String], tick: &mut dyn FnMut(u64)) -> Result<(), Fault> {
    let mut folders = Folders::default();
    for (done, line) in journal.iter().enumerate() {
        tick(done as u64);
        let (add, path) = (line.starts_with('+'), &line[1..]);
        let (target, new, old) = (folders.inside(program, path)?, work.join("new").join(path), work.join("old").join(path));
        if add && !new.exists() {
            continue;
        }
        if target.exists() && !old.exists() {
            folders.parent(&old)?;
            rename(&target, &old)?;
        }
        if add {
            folders.parent(&target)?;
            rename(&new, &target)?;
        }
        #[cfg(test)]
        tests::cut()?;
    }
    fs::remove_file(work.join(JOURNAL)).at(work)?;
    for dropped in journal.iter().filter_map(|line| line.strip_prefix('-')) {
        for folder in Path::new(dropped).ancestors().skip(1).filter(|f| !f.as_os_str().is_empty()) {
            if fs::remove_dir(program.join(folder)).is_err() {
                break; // something is still in it
            }
        }
    }
    Ok(())
}

/// Every old file to its place; the new ones that had no old one go away.
fn back(program: &Path, work: &Path, journal: &[String]) -> Result<(), Fault> {
    let mut folders = Folders::default();
    for line in journal.iter().rev() {
        let (add, path) = (line.starts_with('+'), &line[1..]);
        let (target, new, old) = (folders.inside(program, path)?, work.join("new").join(path), work.join("old").join(path));
        if add && !new.exists() && target.exists() {
            folders.parent(&new)?;
            rename(&target, &new)?;
        }
        if old.exists() {
            rename(&old, &target)?;
        }
    }
    fs::remove_file(work.join(JOURNAL)).at(work)
}

/// The old files that were still held when the work ended, as this installer's own.
pub fn tidy(program: &Path) {
    if !interrupted(program) && !working_copy(program) && let Ok(work) = inside(program, WORK) {
        let _ = fs::remove_dir_all(work);
    }
}

pub fn interrupted(program: &Path) -> bool {
    program.join(WORK).join(JOURNAL).is_file()
}

/// Finishes an exchange that a power cut has stopped; puts the old files back if that is not possible.
pub fn resume(program: &Path) -> Result<(), Fault> {
    let work = inside(program, WORK)?;
    let text = match fs::read_to_string(work.join(JOURNAL)) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(()),
        text => text.at(&work)?,
    };
    let journal: Vec<String> = text.lines().map(str::to_owned).collect();
    if !journal.iter().all(|l| l.starts_with(['+', '-']) && (l[1..] == *LIST || crate::release::allowed(&l[1..]))) {
        return Err(Fault::Damaged(JOURNAL.into()));
    }
    exchange(program, &work, &journal, &mut |_| ()).or_else(|_| back(program, &work, &journal))?;
    keep_changed(program, &work);
    let _ = fs::remove_dir_all(&work);
    Ok(())
}

/// The description kept beside the program, if it is ours.
pub fn installed(program: &Path) -> Option<Release> {
    Release::open(&fs::read(program.join(LIST)).ok()?).ok()
}

/// Takes away the files of the release and the folders that become empty; all or none, like `apply`.
/// Gives what is left in the folder. `tick(files done, of all)`.
pub fn remove(program: &Path, release: &Release, tick: &mut dyn FnMut(u64, u64)) -> Result<Vec<PathBuf>, Fault> {
    if working_copy(program) {
        return Err(Fault::Denied(program.display().to_string()));
    }
    let work = inside(program, WORK)?;
    if work.join(JOURNAL).exists() {
        resume(program)?;
    }
    let (mut journal, mut folders, mut there) = (vec![], BTreeSet::new(), Folders::default());
    let ours = || release.files.iter().map(|f| f.path.as_str()).chain(release.gone.iter().map(String::as_str)).chain([LIST]);
    for relative in ours() {
        let path = there.inside(program, relative)?;
        if path.is_file() {
            journal.push(format!("-{relative}"));
        }
        folders.extend(path.ancestors().skip(1).take_while(|f| *f != program).map(Path::to_path_buf));
    }
    for (cache, files) in compiled(program, &mut there, ours())? {
        journal.extend(files.iter().map(|file| format!("-{file}")));
        folders.insert(cache);
    }
    let all = journal.len() as u64;
    commit(program, &work, journal, &mut |done| tick(done, all))?;
    let _ = fs::remove_dir_all(&work);
    let _ = fs::remove_file(program.join("home.json")); // written by the installer: where the data is
    for folder in folders.iter().rev() {
        let _ = fs::remove_dir(folder); // only when it is empty
    }
    let _ = fs::remove_dir(program);
    Ok(fs::read_dir(program).map(|all| all.flatten().map(|e| e.path()).collect()).unwrap_or_default())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fetch::{Progress, needed, tests::{folder, small}};
    use std::{cell::Cell, collections::BTreeMap};

    thread_local!(static LEFT: Cell<i32> = const { Cell::new(-1) });
    /// Stands for the power going off after so many renamed files.
    pub fn cut() -> Result<(), Fault> {
        LEFT.set(LEFT.get() - 1);
        if LEFT.get() == 0 { std::panic::panic_any("power") } else { Ok(()) }
    }

    const ZIP: &[u8] = include_bytes!("../tests/small.zip");
    const DESCRIPTION: &[u8] = include_bytes!("../tests/small.files");

    /// An older program with the user's things in it, and a stage with everything new.
    fn before(name: &str) -> (PathBuf, PathBuf, Release, Vec<usize>) {
        let (base, release) = (folder(name), small());
        let (program, stage) = (base.join("Програма"), base.join("stage"));
        for (path, text) in [("start.pyw", "old"), ("Core/app.py", "old"), ("Core/old.py", "old"), ("Core/__pycache__/app.cpython-313.pyc", "x"),
                             ("Core/mine.txt", "mine"), ("Data/catalog.sqlite3", "mine"), ("Archives/M 45/a.fit", "mine"), ("Plugins/p/main.py", "mine")] {
            fs::create_dir_all(program.join(path).parent().unwrap()).unwrap();
            fs::write(program.join(path), text).unwrap();
        }
        fs::create_dir_all(&stage).unwrap();
        for file in &release.files {
            fs::write(staged(&stage, file), &ZIP[file.offset as usize..][..file.packed as usize]).unwrap();
        }
        let list = needed(&program, &release, &Progress::default()).unwrap();
        (program, stage, release, list)
    }

    fn tree(folder: &Path) -> BTreeMap<String, Vec<u8>> {
        let mut all = BTreeMap::new();
        let mut left = vec![folder.to_path_buf()];
        while let Some(at) = left.pop() {
            for entry in fs::read_dir(at).unwrap().flatten() {
                if entry.path().is_dir() { left.push(entry.path()) } else {
                    all.insert(entry.path().strip_prefix(folder).unwrap().to_string_lossy().replace('\\', "/"), fs::read(entry.path()).unwrap());
                }
            }
        }
        all
    }

    fn mine(tree: &BTreeMap<String, Vec<u8>>) -> usize {
        tree.values().filter(|v| v.as_slice() == b"mine").count()
    }

    fn clean(program: &Path) {
        fs::remove_dir_all(program.parent().unwrap()).unwrap();
    }

    #[test]
    fn changes_what_is_needed_and_nothing_else() {
        let (program, stage, release, list) = before("apply");
        let mut steps = vec![];
        apply(&program, &release, DESCRIPTION, &list, &stage, &mut |n| { steps.push(n); Ok(()) }).unwrap();
        assert!(needed(&program, &release, &Progress::default()).unwrap().is_empty());
        let now = tree(&program);
        assert_eq!(mine(&now), 4);
        assert!(!now.contains_key("Core/old.py") && !program.join(WORK).exists());
        assert_eq!(now[LIST], DESCRIPTION);
        assert!(steps.is_sorted() && steps.last() == Some(&(list.len() as u64)), "{steps:?}"); // looked at from time to time
        clean(&program);
    }

    /// What Python had made of a dropped module, and a folder with nothing else in it, go with it; also after a power cut.
    #[test]
    fn nothing_of_a_dropped_file_stays() {
        std::panic::set_hook(Box::new(|_| {}));
        for moment in [-1, 2, 9] {
            let (program, stage, mut release, list) = before(&format!("dropped{moment}"));
            release.gone.extend(["Old/deep/only.py".to_owned(), "Old/beside/a.txt".to_owned(), "Core/long_gone.py".to_owned()]);
            for (path, text) in [("Old/deep/only.py", "old"), ("Old/deep/__pycache__/only.cpython-314.pyc", "x"), ("Old/beside/a.txt", "old"), ("Old/beside/b.txt", "mine"),
                                 ("Core/__pycache__/old.cpython-313.pyc", "x"), ("Core/__pycache__/old.cpython-314.opt-1.pyc", "x"), ("Core/__pycache__/long_gone.cpython-313.pyc", "x"),
                                 ("Core/__pycache__/old_but_mine.cpython-313.pyc", "x")] {
                fs::create_dir_all(program.join(path).parent().unwrap()).unwrap();
                fs::write(program.join(path), text).unwrap();
            }
            fs::create_dir(program.join("Core/empty of the user")).unwrap();
            LEFT.set(moment);
            let cut = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(()))));
            LEFT.set(-1);
            assert_eq!(cut.is_err(), moment > 0);
            resume(&program).unwrap();
            let now = tree(&program);
            let caches: Vec<_> = now.keys().filter(|k| k.contains("__pycache__")).collect();
            assert_eq!(caches, ["Core/__pycache__/app.cpython-313.pyc", "Core/__pycache__/old_but_mine.cpython-313.pyc"], "{moment}");
            assert!(!program.join("Old/deep").exists() && program.join("Old/beside/b.txt").exists() && !program.join("Old/beside/a.txt").exists(), "{moment}");
            assert!(program.join("Core/empty of the user").exists() && mine(&now) == 5 && !program.join(WORK).exists(), "{moment}");
            clean(&program);
        }
        let _ = std::panic::take_hook();
    }

    /// The packages that Beta 2 and 2.0.1 had downloaded for themselves are of no use to anybody now.
    #[test]
    fn old_downloads_go_and_nothing_else() {
        let data = folder("downloads").join("Data");
        let updates = data.join("Updates");
        let ours = ["AstroArchive2_Beta2.0.1_Windows_x64.zip", "AstroArchive2_Beta2.0.1_Windows_x64-0a1b2c3d.zip", ".update-0123456789abcdef0123456789abcdef.part",
                    "stage-0123456789ab/apply_update.py", "stage-0123456789ab/python/python314.dll", "stage-0123456789ab/backup/start.pyw"];
        let theirs = ["My frames.zip", "AstroArchive2_notes.txt", "stage-mine/a.fit", "stage-ba9876543210/a.fit"];
        for name in ours.iter().chain(&theirs) {
            fs::create_dir_all(updates.join(name).parent().unwrap()).unwrap();
            fs::write(updates.join(name), "x").unwrap();
        }
        fs::write(data.join("catalog.sqlite3"), "mine").unwrap();
        drop_downloads(&data);
        assert_eq!(tree(&updates).into_keys().collect::<BTreeSet<_>>(), theirs.iter().map(|n| n.to_string()).collect());
        for name in theirs {
            fs::remove_file(updates.join(name)).unwrap();
        }
        for name in ["stage-mine", "stage-ba9876543210"] {
            fs::remove_dir(updates.join(name)).unwrap();
        }
        fs::write(updates.join(ours[0]), "x").unwrap();
        drop_downloads(&data);
        assert!(!updates.exists() && data.join("catalog.sqlite3").exists()); // the empty folder too
        drop_downloads(&data); // and nothing to do
        // through a link nothing is deleted
        let elsewhere = data.parent().unwrap().join("elsewhere");
        fs::create_dir(&elsewhere).unwrap();
        fs::write(elsewhere.join(ours[0]), "x").unwrap();
        assert!(std::process::Command::new("cmd").args(["/c", "mklink", "/J"]).arg(&updates).arg(&elsewhere).output().unwrap().status.success());
        drop_downloads(&data);
        assert!(elsewhere.join(ours[0]).exists());
        fs::remove_dir(&updates).unwrap(); // the link itself
        fs::remove_dir_all(data.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_new_folder_becomes_a_program() {
        let (program, stage, release, _) = before("new");
        let fresh = program.parent().unwrap().join("Нова папка").join("Astro Archive");
        apply(&fresh, &release, DESCRIPTION, &(0..release.files.len()).collect::<Vec<_>>(), &stage, &mut |_| Ok(())).unwrap();
        assert!(needed(&fresh, &release, &Progress::default()).unwrap().is_empty());
        assert_eq!(tree(&fresh).len(), release.files.len() + 1);
        clean(&program);
    }

    #[test]
    fn the_power_goes_off_after_any_file() {
        std::panic::set_hook(Box::new(|_| {}));
        for moment in 1..=8 {
            let (program, stage, release, list) = before(&format!("power{moment}"));
            LEFT.set(moment);
            let cut = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(()))));
            LEFT.set(-1);
            assert!(cut.is_err(), "nothing was cut at {moment}");
            assert!(interrupted(&program));
            assert!(fs::read_to_string(program.join("start.pyw")).unwrap().starts_with("print"), "{moment}"); // the new one is there first
            resume(&program).unwrap();
            assert!(needed(&program, &release, &Progress::default()).unwrap().is_empty(), "{moment}");
            let now = tree(&program);
            assert!(mine(&now) == 4 && !now.contains_key("Core/old.py") && !program.join(WORK).exists());
            clean(&program);
        }
        let _ = std::panic::take_hook();
    }

    #[test]
    fn a_file_changed_by_hand_is_put_aside() {
        std::panic::set_hook(Box::new(|_| {}));
        for moment in [-1, 2] { // without and with a power cut
            let (program, stage, release, list) = before(&format!("byhand{moment}"));
            apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).unwrap();
            assert!(!program.join(CHANGED).exists()); // nothing says how the first files came
            fs::write(program.join("Core/app.py"), "by hand").unwrap();
            let list = needed(&program, &release, &Progress::default()).unwrap();
            LEFT.set(moment);
            let cut = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(()))));
            LEFT.set(-1);
            assert_eq!(cut.is_err(), moment > 0);
            resume(&program).unwrap();
            let now = tree(&program);
            assert_eq!(now.get("Changed files/Core/app.py").map(Vec::as_slice), Some(b"by hand".as_slice()), "{moment}");
            assert_eq!(now.keys().filter(|k| k.starts_with(CHANGED)).count(), 1);
            assert!(needed(&program, &release, &Progress::default()).unwrap().is_empty() && !program.join(WORK).exists());
            clean(&program);
        }
        let _ = std::panic::take_hook();
    }

    #[test]
    fn a_removal_that_was_cut_goes_on() {
        std::panic::set_hook(Box::new(|_| {}));
        let (program, stage, release, list) = before("cutremove");
        apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).unwrap();
        LEFT.set(3);
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| remove(&program, &release, &mut |_, _| ()))).is_err());
        LEFT.set(-1);
        let _ = std::panic::take_hook();
        assert!(interrupted(&program) && program.join("start.pyw").exists()); // what finishes it goes last
        resume(&program).unwrap();
        assert!(!program.join("start.pyw").exists() && !program.join(WORK).exists() && mine(&tree(&program)) == 4);
        clean(&program);
    }

    #[test]
    fn a_held_file_puts_everything_back() {
        use std::os::windows::fs::OpenOptionsExt;
        for held in ["start.pyw", "Core/old.py"] {
            let (program, stage, release, list) = before("held");
            let was = tree(&program);
            let open = fs::OpenOptions::new().read(true).share_mode(1).open(program.join(held)).unwrap(); // others may only read
            let fault = apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).unwrap_err();
            assert!(matches!(fault, Fault::Busy(_)), "{held}: {fault}");
            assert!(!interrupted(&program));
            drop(open);
            assert_eq!(tree(&program), was, "{held}");
            clean(&program);
        }
    }

    #[test]
    fn a_stop_or_a_damaged_file_changes_nothing() {
        let (program, stage, release, list) = before("stop");
        let was = tree(&program);
        let stop = apply(&program, &release, DESCRIPTION, &list, &stage, &mut |n| if n > 1 { Err(Fault::Stopped) } else { Ok(()) });
        assert_eq!(stop, Err(Fault::Stopped));
        assert_eq!(tree(&program), was);
        let file = staged(&stage, &release.files[list[1]]);
        fs::write(&file, b"something else").unwrap();
        assert!(matches!(apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())), Err(Fault::Damaged(_))));
        assert!(!file.exists());
        assert_eq!(tree(&program), was);
        clean(&program);
    }

    #[test]
    fn removes_only_the_program() {
        let (program, stage, release, list) = before("remove");
        apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).unwrap();
        fs::write(program.join("home.json"), "{}").unwrap();
        let left = remove(&program, &release, &mut |_, _| ()).unwrap();
        let now = tree(&program);
        assert_eq!(now.keys().collect::<Vec<_>>(), ["Archives/M 45/a.fit", "Core/mine.txt", "Data/catalog.sqlite3", "Plugins/p/main.py"]);
        assert_eq!(mine(&now), 4);
        assert_eq!(left.len(), 4);
        clean(&program);
    }

    #[test]
    fn removes_the_folder_when_nothing_is_left() {
        let (program, stage, release, _) = before("gone");
        let fresh = program.parent().unwrap().join("Astro Archive");
        apply(&fresh, &release, DESCRIPTION, &(0..release.files.len()).collect::<Vec<_>>(), &stage, &mut |_| Ok(())).unwrap();
        assert!(remove(&fresh, &release, &mut |_, _| ()).unwrap().is_empty());
        assert!(!fresh.exists());
        clean(&program);
    }

    #[test]
    fn a_held_file_keeps_the_program_whole() {
        use std::os::windows::fs::OpenOptionsExt;
        let (program, stage, release, list) = before("heldremove");
        apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).unwrap();
        let was = tree(&program);
        let open = fs::OpenOptions::new().read(true).share_mode(1).open(program.join("start.pyw")).unwrap();
        assert!(matches!(remove(&program, &release, &mut |_, _| ()), Err(Fault::Busy(_))));
        drop(open);
        assert_eq!(tree(&program), was);
        clean(&program);
    }

    #[test]
    fn a_working_copy_is_left_alone() {
        let (program, stage, release, list) = before("git");
        fs::create_dir(program.join(".git")).unwrap();
        let was = tree(&program);
        assert!(apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())).is_err());
        assert!(remove(&program, &release, &mut |_, _| ()).is_err());
        assert_eq!(tree(&program), was);
        clean(&program);
    }

    #[test]
    fn nothing_goes_through_a_link() {
        let (program, stage, release, list) = before("link");
        let elsewhere = program.parent().unwrap().join("elsewhere");
        fs::rename(program.join("Core"), &elsewhere).unwrap();
        let made = std::process::Command::new("cmd").args(["/c", "mklink", "/J"]).arg(program.join("Core")).arg(&elsewhere).output().unwrap();
        assert!(made.status.success());
        let was = tree(&elsewhere);
        assert!(matches!(apply(&program, &release, DESCRIPTION, &list, &stage, &mut |_| Ok(())), Err(Fault::Linked(_))));
        assert!(matches!(remove(&program, &release, &mut |_, _| ()), Err(Fault::Linked(_))));
        assert_eq!(tree(&elsewhere), was);
        fs::remove_dir(program.join("Core")).unwrap(); // the link itself
        clean(&program);
    }

    #[test]
    fn a_strange_journal_is_not_followed() {
        let (program, ..) = before("journal");
        fs::create_dir_all(program.join(WORK)).unwrap();
        let was = tree(&program);
        for bad in ["-Data/catalog.sqlite3", "-../x", "x"] {
            fs::write(program.join(WORK).join(JOURNAL), bad).unwrap();
            assert!(resume(&program).is_err(), "{bad}");
        }
        fs::remove_dir_all(program.join(WORK)).unwrap();
        assert_eq!(tree(&program), was);
        clean(&program);
    }
}
