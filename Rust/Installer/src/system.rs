//! What computer this is, where Astro Archive stands on it, and what Windows has to know about it.
use crate::{com, fault::Fault, release::{KEPT, Release}, sys::{Com, CoTaskMemFree, Guid, Ptr, create, narrow, wide}, system32};
use serde_json::Value;
use std::{env, ffi::OsStr, fs, os::windows::process::CommandExt, path::{Path, PathBuf}, process::Command, ptr::{null, null_mut}};

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetCurrentProcess() -> Ptr;
    fn GetDiskFreeSpaceExW(folder: *const u16, free: *mut u64, total: *mut u64, all: *mut u64) -> i32;
    fn GetDriveTypeW(root: *const u16) -> u32;
    fn CreateToolhelp32Snapshot(flags: u32, process: u32) -> Ptr;
    fn Process32FirstW(snapshot: Ptr, entry: *mut Entry) -> i32;
    fn Process32NextW(snapshot: Ptr, entry: *mut Entry) -> i32;
    fn OpenProcess(access: u32, inherit: i32, process: u32) -> Ptr;
    fn QueryFullProcessImageNameW(process: Ptr, flags: u32, name: *mut u16, size: *mut u32) -> i32;
    fn CloseHandle(handle: Ptr) -> i32;
    fn WaitForSingleObject(handle: Ptr, milliseconds: u32) -> u32;
    fn GetExitCodeProcess(process: Ptr, code: *mut u32) -> i32;
    fn GetUserDefaultUILanguage() -> u16;
}
#[link(name = "user32")]
unsafe extern "system" {
    fn EnumWindows(each: unsafe extern "system" fn(Ptr, isize) -> i32, context: isize) -> i32;
    fn GetWindowThreadProcessId(window: Ptr, process: *mut u32) -> u32;
    fn IsWindowVisible(window: Ptr) -> i32;
    fn PostMessageW(window: Ptr, message: u32, w: usize, l: isize) -> i32;
    fn SendMessageW(window: Ptr, message: u32, w: usize, l: isize) -> isize;
    fn IsWindow(window: Ptr) -> i32;
}
#[link(name = "advapi32")]
unsafe extern "system" {
    fn RegGetValueW(root: isize, key: *const u16, name: *const u16, flags: u32, kind: *mut u32, data: Ptr, size: *mut u32) -> i32;
    fn RegSetKeyValueW(root: isize, key: *const u16, name: *const u16, kind: u32, data: *const u8, size: u32) -> i32;
    fn RegDeleteKeyValueW(root: isize, key: *const u16, name: *const u16) -> i32;
    fn RegDeleteTreeW(root: isize, key: *const u16) -> i32;
}
#[link(name = "shell32")]
unsafe extern "system" {
    fn SHGetKnownFolderPath(id: *const Guid, flags: u32, token: Ptr, path: *mut *mut u16) -> i32;
    fn SHFileOperationW(what: *mut Operation) -> i32;
    fn ShellExecuteExW(what: *mut Execute) -> i32;
}
system32! { "ntdll.dll": fn RtlGetVersion(version: *mut Version) -> i32; }
system32! { "kernel32.dll": fn IsWow64Process2(process: Ptr, own: *mut u16, machine: *mut u16) -> i32; } // since Windows 10

#[repr(C)]
pub struct Version { size: u32, major: u32, minor: u32, build: u32, platform: u32, pack: [u16; 128] }
#[repr(C)]
struct Entry { size: u32, usage: u32, id: u32, heap: usize, module: u32, threads: u32, parent: u32, priority: i32, flags: u32, name: [u16; 260] }
#[repr(C)]
struct Operation { window: Ptr, what: u32, from: *const u16, to: *const u16, flags: u16, aborted: i32, names: Ptr, title: *const u16 }
/// Text for another process (WM_COPYDATA).
#[repr(C)]
pub struct Parcel { pub code: usize, pub size: u32, pub text: *const u16 }
#[repr(C)]
struct Execute {
    size: u32, mask: u32, window: Ptr, verb: *const u16, file: *const u16, parameters: *const u16, folder: *const u16, show: i32,
    instance: Ptr, list: Ptr, class: *const u16, key: Ptr, hot: u32, icon: Ptr, process: Ptr,
}

const OWN: &str = "%LOCALAPPDATA%";
const NO_WINDOW: u32 = 0x0800_0000;
const USER: isize = 0x8000_0001u32 as i32 as isize;
const MACHINE: isize = 0x8000_0002u32 as i32 as isize;
const OURS: &str = r"Software\AstroArchive";
const UNINSTALL: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AstroArchive";

// --- the computer ---------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Computer {
    pub build: u32,
    pub arm: bool,
}

pub fn computer() -> Computer {
    unsafe {
        let mut version: Version = std::mem::zeroed();
        version.size = size_of::<Version>() as u32;
        RtlGetVersion(&mut version);
        let (mut own, mut machine) = (0, 0);
        if crate::sys::find("kernel32.dll", c"IsWow64Process2") != 0 {
            IsWow64Process2(GetCurrentProcess(), &mut own, &mut machine);
        }
        Computer { build: version.build, arm: machine == 0xAA64 }
    }
}

impl Computer {
    /// Windows 11 runs programs for x64 on ARM processors.
    pub fn runs(&self, release: &Release) -> bool {
        self.build >= release.build && (!self.arm || release.arm && self.build >= 22000)
    }

    pub fn name(&self) -> String {
        let windows = match self.build {
            22000.. => "Windows 11",
            10240.. => "Windows 10",
            9600.. => "Windows 8.1",
            _ => "Windows",
        };
        format!("{windows}{}", if self.arm { ", ARM" } else { "" })
    }
}

pub fn bulgarian() -> bool {
    unsafe { GetUserDefaultUILanguage() & 0x3ff == 2 }
}

// --- places ---------------------------------------------------------------------------------------

fn known(id: &str) -> Option<PathBuf> {
    if let Some(base) = test("ASTRO_SETUP_PLACES") {
        return Some(Path::new(&base).join(&id[..8]));
    }
    unsafe {
        let mut path = null_mut();
        let done = SHGetKnownFolderPath(&Guid::new(id), 0, null_mut(), &mut path);
        let text = (done == 0).then(|| {
            let length = (0..).take_while(|&n| *path.add(n) != 0).count();
            PathBuf::from(narrow(std::slice::from_raw_parts(path, length)))
        });
        CoTaskMemFree(path.cast());
        text
    }
}
pub fn desktop() -> Option<PathBuf> { known("B4BFCC3A-DB2C-424C-B029-7FE99A87C641") }
fn menu() -> Option<PathBuf> { known("A77F5D77-2E2B-44C3-A6A2-ABA601054A51") }
fn documents() -> Option<PathBuf> { known("FDD39AD0-238F-46AF-ADB4-6C85480369C7") }
fn downloads() -> Option<PathBuf> { known("374DE290-123F-4565-9164-39C4925E467B") }
fn local() -> PathBuf { known("F1B32785-6FBA-4FCF-9D55-7B8E7F157091").unwrap_or_else(env::temp_dir) }

pub fn default_program() -> PathBuf {
    known("905E63B6-C1BF-494E-B29C-65B732D3D21A").unwrap_or_else(|| PathBuf::from(r"C:\Program Files")).join("Astro Archive")
}
/// The catalogue, the settings and the plugins: where they were the last time, or the user's own folder.
pub fn default_home() -> PathBuf {
    text(USER, OURS, "Home").map(PathBuf::from).filter(|p| p.is_dir()).unwrap_or_else(|| local().join("Astro Archive"))
}
/// The packed files wait here, so that an interrupted download goes on.
pub fn stage(tag: &str) -> PathBuf {
    local().join("Astro Archive Setup").join(tag)
}

/// Settings of Tools/check_installer.py, which must not touch the real folders and the real registry of whoever
/// runs it: ASTRO_SETUP_PLACES, a folder instead of all of theirs; ASTRO_SETUP_NO_RIGHTS, a folder that needs
/// an administrator, but Windows is not asked. The real installer has none of them.
pub fn test(name: &str) -> Option<std::ffi::OsString> {
    env::var_os(name).filter(|_| crate::release::TEST_BUILD)
}

fn standing(path: &Path) -> Option<&Path> {
    path.ancestors().find(|p| p.is_dir())
}

pub fn free(path: &Path) -> Option<u64> {
    let mut free = 0;
    let folder = wide(standing(path)?);
    (unsafe { GetDiskFreeSpaceExW(folder.as_ptr(), &mut free, null_mut(), null_mut()) } != 0).then_some(free)
}

/// Windows asks for permission before anything is written there.
pub fn guarded(path: &Path) -> bool {
    if test("ASTRO_SETUP_NO_RIGHTS").is_some_and(|place| under(path, Path::new(&place))) {
        return true;
    }
    let Some(folder) = standing(path) else { return false };
    let probe = folder.join(format!(".astro-{}", std::process::id()));
    match fs::create_dir(&probe) {
        Ok(()) => { let _ = fs::remove_dir(probe); false }
        Err(e) => e.raw_os_error() == Some(5),
    }
}

#[derive(Debug, PartialEq)]
#[cfg_attr(test, derive(Clone))]
pub enum Verdict {
    Good,
    NotAFolder,
    Cloud,
    Network,
    /// Free bytes on that disk.
    Little(u64),
    /// Something else is in the folder.
    Taken,
    WorkingCopy,
    /// Only an administrator may write there; the data needs more than that.
    Guarded,
}

/// `needed` bytes will be written in `path`; `program`: it is the folder of the program, not of the data.
pub fn check(path: &str, needed: u64, program: bool) -> Verdict {
    let path = path.trim();
    let bytes = path.as_bytes();
    if path.starts_with(r"\\") {
        return Verdict::Network;
    }
    let bad = |c: char| c < ' ' || r#"<>:"|?*/"#.contains(c);
    let parts: Vec<&str> = path.get(3..).unwrap_or("").trim_end_matches('\\').split('\\').collect();
    if bytes.len() < 4 || !bytes[0].is_ascii_alphabetic() || &bytes[1..3] != b":\\" || parts.iter().any(|p| p.is_empty() || p.contains(bad) || p.ends_with(['.', ' '])) {
        return Verdict::NotAFolder;
    }
    let path = Path::new(path);
    match unsafe { GetDriveTypeW(wide(&path.as_os_str().to_string_lossy()[..3]).as_ptr()) } {
        0 | 1 => return Verdict::NotAFolder,
        4 => return Verdict::Network,
        _ => {}
    }
    // The same signs as Backend/Foundation/datalocation.py.
    let cloud = |p: &&str| ["dropbox", "google drive", "my drive", "iclouddrive"].contains(&p.to_lowercase().as_str());
    let one_drive = |name| env::var_os(name).is_some_and(|root| !root.is_empty() && under(path, Path::new(&root)));
    if parts.iter().any(cloud) || ["OneDrive", "OneDriveConsumer", "OneDriveCommercial"].into_iter().any(one_drive) {
        return Verdict::Cloud;
    }
    if program && crate::apply::working_copy(path) {
        return Verdict::WorkingCopy;
    }
    if path.exists() && !path.is_dir() {
        return Verdict::NotAFolder;
    }
    if program && !is_program(path) {
        let mine = |name: &OsStr| KEPT.contains(&name.to_string_lossy().to_lowercase().as_str()); // left by a removed program
        if fs::read_dir(path).is_ok_and(|all| all.flatten().any(|e| !mine(&e.file_name()))) {
            return Verdict::Taken;
        }
    }
    match free(path) {
        Some(free) if free < needed => Verdict::Little(free),
        None => Verdict::NotAFolder,
        _ if !program && guarded(path) => Verdict::Guarded,
        _ => Verdict::Good,
    }
}

pub fn same(a: &Path, b: &Path) -> bool {
    under(a, b) && under(b, a)
}

fn under(path: &Path, root: &Path) -> bool {
    let lower = |p: &Path| PathBuf::from(p.as_os_str().to_string_lossy().to_lowercase());
    lower(path).starts_with(lower(root))
}

// --- the program ----------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
pub struct Installed {
    pub place: PathBuf,
    pub tag: String,
    pub published: String,
}

pub fn is_program(place: &Path) -> bool {
    place.join("start.pyw").is_file() && place.join("Core").is_dir() && place.join(r".runtime\python\pythonw.exe").is_file()
}

pub fn installed(place: &Path) -> Option<Installed> {
    if !is_program(place) || crate::apply::working_copy(place) {
        return None;
    }
    let value: Value = fs::read(place.join("release.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
    let get = |key: &str| value[key].as_str().unwrap_or("").to_owned();
    Some(Installed { place: place.to_path_buf(), tag: get("tag"), published: get("published") })
}

/// Where the program's data is: `home.json` is written by this installer; without it, beside the program.
pub fn home(place: &Path) -> PathBuf {
    let value: Value = fs::read(place.join("home.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
    value["home"].as_str().map_or_else(|| place.to_path_buf(), |home| match home.strip_prefix(OWN) {
        Some(rest) => local().join(rest.trim_start_matches('\\')),
        None => PathBuf::from(home),
    })
}

/// How the place of the data is written in `home.json`: each user of the computer has their own.
pub fn portable(home: &str) -> String {
    let own = local();
    match Path::new(home).strip_prefix(&own) {
        Ok(rest) => format!("{OWN}\\{}", rest.display()),
        Err(_) => home.to_owned(),
    }
}

/// The folders where people keep a program without an installer, and the shortcuts to it.
fn likely(desktop: Option<PathBuf>, menu: Option<PathBuf>, others: Vec<PathBuf>) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = [&desktop, &menu].into_iter().flatten().flat_map(|folder| links(folder)).map(|(_, place)| place).collect();
    let ours = |folder: &Path| fs::read_dir(folder).into_iter().flatten().flatten().map(|e| e.path())
        .filter(|p| p.file_name().is_some_and(|n| n.to_string_lossy().to_lowercase().starts_with("astro")) && p.is_dir()).collect::<Vec<_>>();
    for folder in desktop.into_iter().chain(others) {
        for place in ours(&folder) {
            found.extend(ours(&place)); // unpacked into a folder of the same name
            found.push(place);
        }
    }
    found
}

fn everywhere() -> Vec<PathBuf> {
    likely(desktop(), menu(), [documents(), downloads(), env::var_os("USERPROFILE").map(PathBuf::from), known("905E63B6-C1BF-494E-B29C-65B732D3D21A")]
        .into_iter().flatten().collect())
}

/// Where it was put by this installer.
pub fn recorded() -> impl Iterator<Item = PathBuf> {
    [(USER, OURS, "Program"), (MACHINE, UNINSTALL, "InstallLocation"), (USER, UNINSTALL, "InstallLocation")].into_iter()
        .filter_map(|(root, key, name)| text(root, key, name)).map(PathBuf::from)
}

pub fn find_program() -> Option<Installed> {
    let own = env::current_exe().ok().and_then(|p| Some(p.parent()?.parent()?.to_path_buf()));
    own.into_iter().chain(recorded())
        .find_map(|p| installed(&p))
        .or_else(|| everywhere().iter().find_map(|p| installed(p)))
}

/// Astro Archive Beta 1.x: another program with its own data. Gives its folder, its version and its archives.
#[derive(Debug, Clone, PartialEq)]
pub struct Older {
    pub place: PathBuf,
    pub profile: PathBuf,
    pub archives: Vec<(String, String)>, // name, folder
}

pub fn find_older() -> Option<Older> {
    everywhere().iter().filter_map(|p| older(p)).max_by_key(|o| fs::metadata(&o.profile).and_then(|m| m.modified()).ok())
}

fn older(place: &Path) -> Option<Older> {
    let profile = place.join(r"Backend\Cache\data\profile.json");
    if !place.join("AstroArchive.exe").is_file() {
        return None;
    }
    let value: Value = serde_json::from_slice(&fs::read(&profile).ok()?).ok()?;
    // the archives of plugins are left to them, as in Interface/archive_create.py
    let archives: Vec<_> = value["archives"].as_array()?.iter().filter(|a| {
        let id = a["id"].as_str().unwrap_or("");
        !id.starts_with("plugin-") && !id.starts_with("shared-") && a["ownerPlugin"].is_null() && a["sharedSource"].is_null()
    }).filter_map(|a| Some((a["name"].as_str()?.to_owned(), a["path"].as_str().filter(|p| !p.is_empty())?.to_owned()))).collect();
    (!archives.is_empty()).then(|| Older { place: place.to_path_buf(), profile, archives })
}

/// The shortcuts named after the program, with the folder each works in.
fn links(folder: &Path) -> Vec<(PathBuf, PathBuf)> {
    fs::read_dir(folder).into_iter().flatten().flatten().map(|e| e.path()).filter(|p| {
        let name = p.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
        name.starts_with("astro archive") && name.ends_with(".lnk")
    }).filter_map(|p| { let place = works_in(&p)?; Some((p, place)) }).collect()
}

fn works_in(link: &Path) -> Option<PathBuf> {
    let shell = create("00021401-0000-0000-C000-000000000046", "000214F9-0000-0000-C000-000000000046")?; // ShellLink, IShellLinkW
    let mut file = null_mut();
    if com!(shell.0, 0, (*const Guid, *mut Ptr) -> i32, &Guid::new("0000010B-0000-0000-C000-000000000046"), &mut file) < 0 {
        return None;
    }
    let file = Com(file);
    let (name, mut folder) = (wide(link), [0u16; 1024]);
    if com!(file.0, 5, (*const u16, u32) -> i32, name.as_ptr(), 0) < 0 // IPersistFile::Load
        || com!(shell.0, 8, (*mut u16, i32) -> i32, folder.as_mut_ptr(), 1024) < 0 { // GetWorkingDirectory
        return None;
    }
    let folder = narrow(&folder);
    (!folder.is_empty()).then(|| PathBuf::from(folder))
}

/// The program's own script makes the shortcuts; they carry its logo and its place on the taskbar.
pub fn make_links(place: &Path, on_desktop: bool) {
    for folder in [menu(), desktop().filter(|_| on_desktop)].into_iter().flatten() {
        let _ = Command::new("powershell.exe").args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"])
            .arg(place.join(r"Core\desktop\shortcuts.ps1")).arg("-Root").arg(place).arg("-Folders").arg(folder)
            .creation_flags(NO_WINDOW).status();
    }
}

pub fn drop_links(place: &Path) {
    for folder in [menu(), desktop()].into_iter().flatten() {
        for (link, works) in links(&folder) {
            if works == place {
                let _ = fs::remove_file(link);
            }
        }
    }
}

/// The processes that run from the program's folder, without this installer, which may stand there too.
pub fn running(place: &Path) -> Vec<u32> {
    let (mut found, own) = (vec![], env::current_exe().unwrap_or_default());
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(2, 0);
        let mut entry: Entry = std::mem::zeroed();
        entry.size = size_of::<Entry>() as u32;
        let mut more = Process32FirstW(snapshot, &mut entry);
        while more != 0 {
            let process = OpenProcess(0x1000, 0, entry.id); // only its name may be asked
            if !process.is_null() {
                let (mut name, mut size) = ([0u16; 1024], 1024);
                let known = QueryFullProcessImageNameW(process, 0, name.as_mut_ptr(), &mut size) != 0;
                CloseHandle(process);
                let name = PathBuf::from(narrow(&name));
                if known && name != own && under(&name, place) {
                    found.push(entry.id);
                }
            }
            more = Process32NextW(snapshot, &mut entry);
        }
        CloseHandle(snapshot);
    }
    found
}

/// Asks the program to close as its own button does, so it can save or ask. It is never forced.
pub fn ask_to_close(processes: &[u32]) {
    unsafe extern "system" fn each(window: Ptr, context: isize) -> i32 {
        let mut process = 0;
        unsafe {
            GetWindowThreadProcessId(window, &mut process);
            if IsWindowVisible(window) != 0 && (*(context as *const &[u32])).contains(&process) {
                PostMessageW(window, 0x10, 0, 0); // WM_CLOSE
            }
        }
        1
    }
    unsafe { EnumWindows(each, (&raw const processes) as isize) };
}

/// Messages to the window of the installer: something is in `Link::events`; files done, of all.
pub const EVENT: u32 = 0x8001;
pub const COUNT: u32 = 0x8002;

pub fn post(window: isize, message: u32, w: usize, l: isize) {
    if window != 0 {
        unsafe { PostMessageW(window as Ptr, message, w, l) };
    }
}
pub fn send_text(window: isize, code: usize, text: &str) {
    let text = wide(text);
    let parcel = Parcel { code, size: text.len() as u32 * 2, text: text.as_ptr() };
    unsafe { SendMessageW(window as Ptr, 0x4A, 0, (&raw const parcel) as isize) };
}
pub fn alive(window: isize) -> bool {
    unsafe { IsWindow(window as Ptr) != 0 }
}
/// The exit code, once the process has ended.
pub fn wait(process: Ptr, milliseconds: u32) -> Option<u32> {
    let mut code = 0;
    unsafe { (WaitForSingleObject(process, milliseconds) == 0 && GetExitCodeProcess(process, &mut code) != 0).then_some(code) }
}
pub fn close(process: Ptr) {
    unsafe { CloseHandle(process) };
}

pub fn open(place: &Path) -> bool {
    Command::new(place.join(r".runtime\python\pythonw.exe")).arg(place.join("start.pyw")).current_dir(place)
        .creation_flags(0x8 | 0x200).spawn().is_ok() // on its own, not tied to the installer
}

// --- what Windows knows ---------------------------------------------------------------------------

/// Where a key is: a test has a branch of its own for the user and for the computer.
fn whose(root: isize, key: &str) -> (isize, Vec<u16>) {
    let Some(base) = test("ASTRO_SETUP_PLACES") else { return (root, wide(key)) };
    let base = Path::new(&base).file_name().unwrap_or_default().to_string_lossy();
    (USER, wide(format!(r"Software\AstroArchiveTest\{base}\{}\{key}", if root == USER { "User" } else { "Machine" })))
}
fn text(root: isize, key: &str, name: &str) -> Option<String> {
    let (root, key) = whose(root, key);
    let (mut value, mut size) = ([0u16; 2048], 4096u32);
    let done = unsafe { RegGetValueW(root, key.as_ptr(), wide(name).as_ptr(), 2, null_mut(), value.as_mut_ptr().cast(), &mut size) };
    (done == 0).then(|| narrow(&value).to_string_lossy().into_owned()).filter(|t| !t.is_empty())
}
fn set(root: isize, key: &str, name: &str, value: &str) {
    let ((root, key), value) = (whose(root, key), wide(value));
    unsafe { RegSetKeyValueW(root, key.as_ptr(), wide(name).as_ptr(), 1, value.as_ptr().cast(), value.len() as u32 * 2) };
}
fn set_number(root: isize, key: &str, name: &str, value: u32) {
    let (root, key) = whose(root, key);
    unsafe { RegSetKeyValueW(root, key.as_ptr(), wide(name).as_ptr(), 4, value.to_le_bytes().as_ptr(), 4) };
}

/// For the next start of the installer, whoever has written the files.
pub fn remember(place: &Path) {
    set(USER, OURS, "Program", &place.to_string_lossy());
    set(USER, OURS, "Home", &home(place).to_string_lossy());
}
pub fn forget(keep_home: bool) {
    let (root, key) = whose(USER, OURS);
    unsafe {
        RegDeleteKeyValueW(root, key.as_ptr(), wide("Program").as_ptr());
        if !keep_home {
            RegDeleteTreeW(root, key.as_ptr());
        }
    }
}

/// Settings > Apps. `admin`: for the whole computer, otherwise for this user.
pub fn register(place: &Path, release: &Release, admin: bool) {
    let root = if admin { MACHINE } else { USER };
    let setup = place.join(r"Tools\AstroArchiveSetup.exe");
    let mut values = vec![("DisplayName", "Astro Archive".to_owned()), ("DisplayVersion", release.version.clone()), ("Publisher", "Симеон Монов".to_owned())];
    values.push(("InstallLocation", place.to_string_lossy().into_owned()));
    values.push(("DisplayIcon", place.join(r"Interface\assets\logo.ico").to_string_lossy().into_owned()));
    values.push(("UninstallString", format!("\"{}\" --remove", setup.display())));
    for (name, value) in values {
        set(root, UNINSTALL, name, &value);
    }
    for (name, value) in [("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", (release.size() >> 10) as u32)] {
        set_number(root, UNINSTALL, name, value);
    }
}
pub fn unregister(admin: bool) {
    let (root, key) = whose(if admin { MACHINE } else { USER }, UNINSTALL);
    unsafe { RegDeleteTreeW(root, key.as_ptr()) };
}

/// To the Recycle Bin; Windows asks when something is too large for it.
pub fn recycle(paths: &[PathBuf], window: Ptr) -> bool {
    let list: Vec<u16> = paths.iter().filter(|p| p.exists()).flat_map(wide).chain([0]).collect();
    if list.len() == 1 {
        return true;
    }
    let mut what = Operation { window, what: 3, from: list.as_ptr(), to: null(), flags: 0x40 | 0x10 | 0x4000, aborted: 0, names: null_mut(), title: null() };
    unsafe { SHFileOperationW(&mut what) == 0 && what.aborted == 0 } // allow undo, no question, but warn before destroying
}

/// Starts this same program with the rights of an administrator. Gives its process.
pub fn elevated(arguments: &str, window: Ptr) -> Result<Ptr, Fault> {
    let own = env::current_exe().map_err(|e| Fault::Other(e.to_string()))?;
    let verb = if test("ASTRO_SETUP_NO_RIGHTS").is_some() { "open" } else { "runas" };
    let (verb, file, parameters) = (wide(verb), wide(own), wide(arguments));
    let mut what = Execute {
        size: size_of::<Execute>() as u32, mask: 0x40, window, verb: verb.as_ptr(), file: file.as_ptr(), parameters: parameters.as_ptr(),
        folder: null(), show: 0, instance: null_mut(), list: null_mut(), class: null(), key: null_mut(), hot: 0, icon: null_mut(), process: null_mut(),
    };
    if unsafe { ShellExecuteExW(&mut what) } != 0 && !what.process.is_null() { Ok(what.process) } else { Err(Fault::Stopped) }
}

/// The Windows dialog for a folder. A folder with other things in it gets one of ours inside.
pub fn choose_folder(window: Ptr) -> Option<PathBuf> {
    let dialog = create("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7", "D57C7288-D4AD-4768-BE02-9D969532D960")?; // FileOpenDialog
    let mut options = 0u32;
    com!(dialog.0, 10, (*mut u32) -> i32, &mut options);
    com!(dialog.0, 9, (u32) -> i32, options | 0x20 | 0x40); // folders, of the file system
    if com!(dialog.0, 3, (Ptr) -> i32, window) != 0 {
        return None;
    }
    let (mut item, mut name): (Ptr, *mut u16) = (null_mut(), null_mut());
    if com!(dialog.0, 20, (*mut Ptr) -> i32, &mut item) < 0 {
        return None;
    }
    let item = Com(item);
    if com!(item.0, 5, (u32, *mut *mut u16) -> i32, 0x8005_8000, &mut name) < 0 { // SIGDN_FILESYSPATH
        return None;
    }
    let path = unsafe {
        let length = (0..).take_while(|&n| *name.add(n) != 0).count();
        let path = PathBuf::from(narrow(std::slice::from_raw_parts(name, length)));
        CoTaskMemFree(name.cast());
        path
    };
    Some(if is_program(&path) || path.ends_with("Astro Archive") { path } else { path.join("Astro Archive") })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fetch::tests::{folder, small};

    fn program(at: &Path, tag: &str) {
        for file in ["start.pyw", "Core/app.py", ".runtime/python/pythonw.exe"] {
            fs::create_dir_all(at.join(file).parent().unwrap()).unwrap();
            fs::write(at.join(file), "x").unwrap();
        }
        fs::write(at.join("release.json"), format!(r#"{{"tag": "{tag}", "published": "2026-12-21T09:46:06+00:00"}}"#)).unwrap();
    }

    #[test]
    fn this_computer_and_others() {
        let (now, mut release) = (computer(), small());
        assert!(now.build >= 17763 && now.runs(&release));
        assert!(!Computer { build: 17134, arm: false }.runs(&release));
        assert!(!Computer { build: 19045, arm: true }.runs(&release) && Computer { build: 22631, arm: true }.runs(&release));
        release.build = 22000; // as Qt 6.13 will be
        assert!(!Computer { build: 19045, arm: false }.runs(&release));
        assert_eq!(Computer { build: 19045, arm: false }.name(), "Windows 10");
    }

    #[test]
    fn places_for_the_program() {
        let base = folder("places");
        let at = |name: &str| base.join(name).to_string_lossy().into_owned();
        assert_eq!(check(&at("Astro Archive"), 1, true), Verdict::Good);
        assert_eq!(check(&at("Astro Archive\\"), 1, true), Verdict::Good);
        assert!(matches!(check(&at("Astro Archive"), u64::MAX, true), Verdict::Little(_)));
        assert_eq!(check(&at("Dropbox\\Astro"), 1, true), Verdict::Cloud);
        for bad in ["", "D:", "D:\\", "Astro", "C:/Astro", "C:\\a|b", "C:\\a\\\\b", "C:\\a.", "1:\\a"] {
            assert_eq!(check(bad, 1, true), Verdict::NotAFolder, "{bad:?}");
        }
        assert_eq!(check(r"\\server\share\a", 1, true), Verdict::Network);
        fs::create_dir_all(base.join("full").join("Data")).unwrap();
        assert_eq!(check(&at("full"), 1, true), Verdict::Good); // the data of a removed program
        fs::write(base.join("full").join("letter.txt"), "x").unwrap();
        assert_eq!(check(&at("full"), 1, true), Verdict::Taken);
        assert_eq!(check(&at("full"), 1, false), Verdict::Good);
        fs::create_dir_all(base.join("full").join(".git")).unwrap();
        assert_eq!(check(&at("full"), 1, true), Verdict::WorkingCopy);
        assert!(!guarded(&base) && !base.join(".astro").exists());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn finds_what_is_on_the_disk() {
        crate::sys::start_com();
        let base = folder("find");
        let (desktop, documents, far) = (base.join("Desktop"), base.join("Documents"), base.join("Далече").join("Programa"));
        fs::create_dir_all(&desktop).unwrap();
        program(&documents.join("AstroArchive2_Beta2_Windows_x64").join("AstroArchive2_Beta2_Windows_x64"), "beta2");
        program(&far, "beta2.0.1");
        let find = |desktop: &Path| likely(Some(desktop.to_path_buf()), None, vec![documents.clone()]).iter().find_map(|p| installed(p));
        assert_eq!(find(&desktop).unwrap().tag, "beta2");
        let script = format!("$l=(New-Object -ComObject WScript.Shell).CreateShortcut('{}');$l.TargetPath='{}';$l.WorkingDirectory='{}';$l.Save()",
            desktop.join("Astro Archive Beta 2.lnk").display(), far.join(r".runtime\python\pythonw.exe").display(), far.display());
        assert!(Command::new("powershell.exe").args(["-NoProfile", "-Command", &script]).creation_flags(NO_WINDOW).status().unwrap().success());
        let found = find(&desktop).unwrap();
        assert_eq!((found.tag.as_str(), &found.place), ("beta2.0.1", &far));
        assert_eq!(home(&far), far);
        fs::write(far.join("home.json"), r#"{"home": "D:\\Данни"}"#).unwrap();
        assert_eq!(home(&far), Path::new(r"D:\Данни"));
        assert_eq!(portable(r"D:\Данни"), r"D:\Данни");
        let own = local().join("Astro Archive");
        assert_eq!(portable(&own.to_string_lossy()), r"%LOCALAPPDATA%\Astro Archive");
        fs::write(far.join("home.json"), r#"{"home": "%LOCALAPPDATA%\\Astro Archive"}"#).unwrap();
        assert_eq!(home(&far), own);
        fs::create_dir(far.join(".git")).unwrap();
        assert_eq!(find(&desktop).unwrap().tag, "beta2"); // a working copy is passed by
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn finds_beta_1() {
        let base = folder("older").join("AstroArchive_Beta1.4");
        let profile = base.join(r"Backend\Cache\data\profile.json");
        fs::create_dir_all(profile.parent().unwrap()).unwrap();
        fs::write(base.join("AstroArchive.exe"), "x").unwrap();
        fs::write(&profile, r#"{"archives": [{"id": "frames", "name": "Архив на кадри", "path": "D:\\Кадри"}, {"id": "stacks", "name": "Празен", "path": ""},
            {"id": "plugin-x", "name": "Чужд", "path": "D:\\x"}]}"#).unwrap();
        assert_eq!(older(&base).unwrap().archives, [("Архив на кадри".to_owned(), "D:\\Кадри".to_owned())]);
        fs::write(&profile, "{").unwrap();
        assert_eq!(older(&base), None);
        fs::remove_dir_all(base.parent().unwrap()).unwrap();
    }

    #[test]
    fn sees_a_running_program() {
        let base = folder("running");
        let copy = base.join("ping.exe");
        fs::copy(r"C:\Windows\System32\ping.exe", &copy).unwrap();
        assert!(running(&base).is_empty());
        let mut child = Command::new(&copy).args(["-n", "30", "127.0.0.1"]).creation_flags(NO_WINDOW).spawn().unwrap();
        assert_eq!(running(&base), [child.id()]);
        child.kill().unwrap();
        child.wait().unwrap();
        fs::remove_dir_all(base).unwrap();
    }
}
