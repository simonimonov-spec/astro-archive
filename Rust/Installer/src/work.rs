//! What the buttons do, on a thread of its own, and the part that needs an administrator, in a process of its own.
//!
//! The window never has more rights than the user. Where Windows guards the folder of the program, the same
//! .exe is started once more with `--work`: it waits for the word, checks the signature and every file itself,
//! and does nothing but put the files of a signed release in place or take them away.
use crate::{apply, fault::{At, Fault}, fetch::{self, Progress}, net::Session, release::{Release, TEST_BUILD}, screens::{Kind, Screen}, sys::Ptr, system::{self, Computer, Installed, Older}};
use serde_json::{Value, json};
use std::{collections::VecDeque, fs, path::{Path, PathBuf}, sync::{Arc, Mutex, atomic::{AtomicBool, AtomicIsize, Ordering::Relaxed}}, thread::sleep, time::Duration};

/// What the installer was started for.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Mode { Ask, Check, Update, Remove }

#[derive(Clone, Debug)]
pub struct Options {
    pub mode: Mode,
    pub program: Option<PathBuf>,
    pub source: String,
}

pub enum Event {
    Step(usize),
    Checked(Box<Checked>),
    /// Repair: which files are not as they should be.
    Compared(Result<Vec<usize>, Fault>),
    Finished(Kind, Result<(), Fault>),
}

/// Between the working thread and the window.
#[derive(Default)]
pub struct Link {
    pub window: AtomicIsize,
    pub events: Mutex<VecDeque<Event>>,
    pub progress: Progress,
    pub placing: AtomicBool,
    pub waiting: AtomicBool,
    /// Said by the process with the rights.
    pub fault: Mutex<Option<Fault>>,
}
impl Link {
    pub fn say(&self, event: Event) {
        self.events.lock().unwrap().push_back(event);
        system::post(self.window.load(Relaxed), system::EVENT, 0, 0);
    }
    pub fn count(&self, done: u64, total: u64) {
        self.progress.done.store(done, Relaxed);
        self.progress.total.store(total, Relaxed);
    }
    fn stopped(&self) -> bool {
        self.progress.stop.load(Relaxed)
    }
}

pub struct Checked {
    pub screen: Screen,
    pub installed: Option<Installed>,
    pub older: Option<Older>,
    pub release: Option<Arc<Release>>,
    pub description: Vec<u8>,
    pub address: String,
    pub newest: String,
    pub needed: Arc<Vec<usize>>,
    pub open: bool,
}

struct Choice {
    release: Release,
    description: Vec<u8>,
    address: String,
}

/// The newest release that runs on this computer, and the name of a newer one that does not.
fn choose(source: &str, computer: Computer, stop: &AtomicBool) -> Result<(Option<Choice>, String), Fault> {
    let session = Session::new()?;
    let (mut newest, mut fault) = (String::new(), Fault::Nothing);
    for one in fetch::listed(&session, source, stop)? {
        let description = session.read(&one.description, 16_000_000, stop)?;
        match Release::open(&description) {
            Err(_) => fault = Fault::Damaged(one.description),
            Ok(release) if !computer.runs(&release) => if newest.is_empty() { newest = release.version },
            Ok(release) => if let Some((_, address)) = one.packages.iter().find(|p| p.0 == release.package) {
                return Ok((Some(Choice { address: address.clone(), release, description }), newest));
            }
        }
    }
    if newest.is_empty() { Err(fault) } else { Ok((None, newest)) }
}

pub fn check(options: &Options, computer: Computer, link: &Link) -> Checked {
    let mut found = Checked { screen: Screen::Latest { checked: false }, installed: None, older: None, release: None, description: vec![], address: String::new(),
        newest: String::new(), needed: Arc::default(), open: false };
    link.say(Event::Step(1));
    if let Some(place) = options.program.iter().find(|p| apply::working_copy(p)) {
        found.installed = Some(Installed { place: place.clone(), tag: String::new(), published: String::new() });
        found.screen = Screen::WorkingCopy;
        return found;
    }
    for place in options.program.iter().cloned().chain(system::recorded()) {
        if apply::interrupted(&place) {
            finish_interrupted(&place, false);
        }
        apply::tidy(&place);
    }
    found.installed = options.program.as_deref().and_then(system::installed).or_else(system::find_program);
    if let Some(installed) = &found.installed {
        found.open = !system::running(&installed.place).is_empty();
    } else {
        found.older = system::find_older();
    }
    link.say(Event::Step(2));
    let chosen = choose(&options.source, computer, &link.progress.stop);
    let fault = match chosen {
        Ok((choice, newest)) => {
            found.newest = newest;
            if let Some(choice) = choice {
                (found.release, found.description, found.address) = (Some(Arc::new(choice.release)), choice.description, choice.address);
            }
            None
        }
        Err(fault) => {
            // what is installed can still be removed by its own list
            found.release = found.installed.as_ref().and_then(|i| apply::installed(&i.place)).map(Arc::new);
            Some(fault)
        }
    };
    found.screen = match (&found.installed, &found.release, fault) {
        (Some(_), Some(_), _) if options.mode == Mode::Remove => Screen::Remove,
        (_, _, Some(Fault::Offline)) => Screen::Cut(0, 0),
        (_, _, Some(fault)) => Screen::Failed(fault),
        (None, None, _) => Screen::Unfit,
        (None, Some(_), _) if !found.newest.is_empty() => Screen::Fits,
        (None, Some(_), _) => if found.older.is_some() { Screen::Beside } else { Screen::Place },
        (Some(installed), Some(release), _) if release.published > installed.published => {
            match fetch::needed(&installed.place, release, &link.progress) {
                Ok(needed) => { found.needed = Arc::new(needed); Screen::Found }
                Err(fault) => Screen::Failed(fault),
            }
        }
        (Some(_), ..) => Screen::Latest { checked: false },
    };
    if let (None, Some(release)) = (&found.installed, &found.release) {
        found.needed = Arc::new((0..release.files.len()).collect());
    }
    link.say(Event::Step(3));
    found
}

/// One press of Install, Update, Repair or Remove.
#[derive(Clone)]
pub struct Job {
    pub kind: Kind,
    pub place: PathBuf,
    /// The data's folder; `None` when it stays beside the program.
    pub home: Option<PathBuf>,
    /// The settings of Beta 1.x, whose archives the program will open where they are.
    pub beta1: Option<PathBuf>,
    pub release: Arc<Release>,
    pub description: Vec<u8>,
    pub address: String,
    pub needed: Arc<Vec<usize>>,
    pub guarded: bool,
    pub shortcut: bool,
    pub with_data: bool,
}

/// What `home.json` beside a new program says; Backend/Foundation/home.py reads it.
#[derive(Default)]
pub struct Places {
    pub home: Option<String>,
    pub beta1: Option<String>,
}

pub fn run(job: &Job, link: &Link) -> Result<(), Fault> {
    let stage = system::stage(&job.release.tag);
    fs::create_dir_all(&stage).at(&stage)?;
    let word = stage.join("word");
    let _ = fs::remove_file(&word);
    let list = stage.join("release.files");
    if !job.description.is_empty() {
        fs::write(&list, &job.description).at(&list)?;
    }
    let places = Places { home: job.home.as_ref().map(|h| system::portable(&h.to_string_lossy())), beta1: job.beta1.as_ref().map(|p| p.display().to_string()) };
    // asked now, while the person is at the computer, and not after the download
    let helper = if job.guarded { Some(ask_for_rights(job, &stage, &places, link)?) } else { None };
    let result = bring_and_place(job, &stage, &places, helper, link);
    if result.is_err() && helper.is_some() {
        let _ = fs::write(&word, "stop");
    }
    if let Some(process) = helper {
        system::wait(process, 5000);
        system::close(process);
    }
    result?;
    after(job, link);
    if job.kind != Kind::Remove {
        let _ = fs::remove_dir_all(&stage);
    } else {
        let _ = fs::remove_dir_all(stage.parent().unwrap_or(&stage)); // "Astro Archive Setup", only ours
    }
    Ok(())
}

fn bring_and_place(job: &Job, stage: &Path, places: &Places, helper: Option<Ptr>, link: &Link) -> Result<(), Fault> {
    if job.kind != Kind::Remove {
        fetch::fetch(&Session::new()?, &job.address, &job.release, &job.needed, stage, &link.progress)?;
    }
    wait_until_closed(&job.place, link)?;
    link.count(0, 0);
    link.placing.store(true, Relaxed);
    let Some(process) = helper else {
        return place(job.kind, &job.place, stage, places, false, &mut |done, total| link.count(done, total));
    };
    let word = stage.join("word");
    fs::write(&word, "go").at(&word)?;
    let code = system::wait(process, u32::MAX);
    match link.fault.lock().unwrap().take() {
        Some(fault) => Err(fault),
        None if code != Some(0) => Err(Fault::Other(format!("--work: {code:?}"))),
        None => Ok(()),
    }
}

/// The program is asked once, as by its own button; the person may answer it or press Stop.
fn wait_until_closed(place: &Path, link: &Link) -> Result<(), Fault> {
    let mut asked = false;
    loop {
        let open = system::running(place);
        if open.is_empty() {
            link.waiting.store(false, Relaxed);
            return Ok(());
        }
        if !asked {
            system::ask_to_close(&open);
            asked = true;
        }
        link.waiting.store(true, Relaxed);
        if link.stopped() {
            link.waiting.store(false, Relaxed);
            return Err(Fault::Stopped);
        }
        sleep(Duration::from_millis(250));
    }
}

/// The signed description that came with the download, or the one beside the program.
fn description(stage: &Path, program: &Path) -> Result<(Release, Vec<u8>), Fault> {
    let mut fault = Fault::Nothing;
    for path in [stage.join("release.files"), program.join(apply::LIST)] {
        if let Ok(bytes) = fs::read(&path) {
            match Release::open(&bytes) {
                Ok(release) => return Ok((release, bytes)),
                Err(_) => fault = Fault::Damaged(path.display().to_string()),
            }
        }
    }
    Err(fault)
}

/// Changes the program's folder. The same with and without the rights of an administrator.
fn place(kind: Kind, program: &Path, stage: &Path, places: &Places, admin: bool, tell: &mut dyn FnMut(u64, u64)) -> Result<(), Fault> {
    let (mut release, bytes) = description(stage, program)?;
    if kind == Kind::Remove {
        if let Some(own) = apply::installed(program) {
            let more: Vec<String> = own.files.into_iter().map(|f| f.path).chain(own.gone).filter(|p| !release.files.iter().any(|f| f.path == *p)).collect();
            release.gone.extend(more);
            release.gone.sort();
            release.gone.dedup();
        }
        apply::remove(program, &release, tell)?;
        system::unregister(admin);
        return Ok(());
    }
    let fresh = !system::is_program(program) && (places.home.is_some() || places.beta1.is_some());
    let beside = program.join("home.json");
    let result = (|| {
        let needed = fetch::needed(program, &release, &Progress::default())?;
        let total = needed.len() as u64;
        if fresh {
            fs::create_dir_all(program).at(program)?;
            fs::write(&beside, json!({ "home": places.home, "beta1": places.beta1 }).to_string()).at(&beside)?;
        }
        apply::apply(program, &release, &bytes, &needed, stage, &mut |done| { tell(done, total); Ok(()) })
    })();
    if result.is_err() && fresh {
        let _ = fs::remove_file(&beside);
    }
    if result.is_err() {
        let _ = fs::remove_dir(program); // only when it is empty
    }
    result?;
    system::register(program, &release, admin);
    Ok(())
}

/// What belongs to the user and needs no rights.
fn after(job: &Job, link: &Link) {
    if job.kind != Kind::Remove {
        system::remember(&job.place);
        apply::drop_downloads(&system::home(&job.place).join("Data"));
        if job.kind == Kind::Install {
            system::make_links(&job.place, job.shortcut);
        }
        return;
    }
    system::drop_links(&job.place);
    let home = job.home.clone().unwrap_or_else(|| job.place.clone());
    let gone = job.with_data && system::recycle(&data(&home), link.window.load(Relaxed) as Ptr);
    if gone {
        let _ = fs::remove_dir(&home); // only when it is empty
    }
    system::forget(!gone);
}

/// The program's own data; never the archives.
pub fn data(home: &Path) -> Vec<PathBuf> {
    ["Data", "Plugins", "data-location.json"].iter().map(|n| home.join(n)).filter(|p| p.exists()).collect()
}

/// A catalogue that the user has moved elsewhere stays there.
pub fn moved(home: &Path) -> Option<String> {
    let value: Value = serde_json::from_slice(&fs::read(home.join("data-location.json")).ok()?).ok()?;
    let folder = value["folder"].as_str()?;
    (!Path::new(folder).starts_with(home)).then(|| folder.to_owned())
}

// --- with the rights of an administrator ----------------------------------------------------------

fn quoted(path: &str) -> String {
    format!("\"{}\"", path.trim_end_matches('\\'))
}

fn ask_for_rights(job: &Job, stage: &Path, places: &Places, link: &Link) -> Result<Ptr, Fault> {
    let window = link.window.load(Relaxed);
    let kind = match job.kind { Kind::Install => "install", Kind::Update => "update", Kind::Remove => "remove" };
    let mut arguments = format!("--work {kind} --program {} --stage {} --window {window}", quoted(&job.place.to_string_lossy()), quoted(&stage.to_string_lossy()));
    for (name, path) in [("--home", &places.home), ("--beta1", &places.beta1)] {
        if let Some(path) = path {
            arguments += &format!(" {name} {}", quoted(path));
        }
    }
    link.fault.lock().unwrap().take();
    system::elevated(&arguments, window as Ptr)
}

/// `--work`: waits for the word of the window, does the one thing, and says how it went. Gives the exit code.
pub fn helper(kind: &str, program: &Path, stage: &Path, places: &Places, window: isize) -> i32 {
    let kind = match kind { "install" => Kind::Install, "update" => Kind::Update, "remove" => Kind::Remove, _ => return 2 };
    loop {
        match fs::read(stage.join("word")).as_deref() {
            Ok(b"go") => break,
            Ok(b"stop") => return 1,
            _ if !system::alive(window) => return 1, // the installer was closed
            _ => sleep(Duration::from_millis(200)),
        }
    }
    let mut last = 0;
    let result = match kind {
        Kind::Install if !matches!(system::check(&program.to_string_lossy(), 0, true), system::Verdict::Good) => Err(Fault::Denied(program.display().to_string())),
        _ => place(kind, program, stage, places, true, &mut |done, total| {
            if done == 0 || done >= last + total / 200 + 1 {
                last = done;
                system::post(window, system::COUNT, done as usize, total as isize);
            }
        }),
    };
    match result {
        Ok(()) => 0,
        Err(fault) => {
            let (code, name) = fault.pack();
            system::send_text(window, code, name);
            1
        }
    }
}

/// After a power cut, before anything else is done with the program.
pub fn finish_interrupted(program: &Path, admin: bool) -> i32 {
    match apply::resume(program) {
        Ok(()) => {
            if let Some(release) = apply::installed(program) {
                system::register(program, &release, admin);
            }
            0
        }
        Err(Fault::Denied(_)) if !admin => {
            let arguments = format!("--resume {} --admin", quoted(&program.to_string_lossy()));
            let code = system::elevated(&arguments, std::ptr::null_mut()).ok().and_then(|process| {
                let code = system::wait(process, u32::MAX);
                system::close(process);
                code
            });
            if code == Some(0) {
                system::remember(program);
                system::make_links(program, false);
            }
            code.unwrap_or(1) as i32
        }
        Err(_) => 1,
    }
}

/// `--resume`: the program saw at its start that an exchange was cut off. It opens when that is finished.
pub fn resume(program: &Path) -> bool {
    for _ in 0..100 {
        if system::running(program).is_empty() {
            break; // the start that called for this has ended
        }
        sleep(Duration::from_millis(100));
    }
    finish_interrupted(program, false) == 0 && (!system::is_program(program) || system::open(program))
}

/// A test build may take the releases from another place.
pub fn source(asked: Option<String>) -> String {
    asked.or_else(|| std::env::var("ASTRO_SETUP_SOURCE").ok()).filter(|_| TEST_BUILD).unwrap_or_else(|| fetch::GITHUB.to_owned())
}
