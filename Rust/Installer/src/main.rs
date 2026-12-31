//! Astro Archive's installer: installs, updates and removes the program. One file, no other parts.
//!
//!   AstroArchiveSetup.exe                     looks at the computer and offers what fits it
//!   … --check | --update | --remove           from the program: silent unless there is something new | from its settings | from Windows
//!   … --resume <program>                      from the program, when the power has cut an update
//!   … --work … | --resume … --admin           started by itself, with an administrator's rights
#![cfg_attr(not(test), windows_subsystem = "windows")]
#![allow(non_snake_case)]
mod apply;
mod draw;
mod fault;
mod fetch;
mod inflate;
mod net;
mod page;
mod release;
#[cfg(any(test, feature = "shots"))]
mod samples;
mod screens;
mod sys;
mod system;
mod window;
mod work;

use std::{env, ffi::OsString, fs, path::PathBuf, process::{Command, exit}};
use work::{Mode, Options};

fn main() {
    sys::be_careful();
    std::panic::set_hook(Box::new(|what| sys::complain(&what.to_string())));
    sys::start_com();
    let given: Vec<OsString> = env::args_os().skip(1).collect();
    let after = |name: &str| given.iter().position(|a| a == name).and_then(|i| given.get(i + 1));
    let path = |name: &str| after(name).map(PathBuf::from);
    let text = |name: &str| after(name).map(|t| t.to_string_lossy().into_owned());
    let has = |name: &str| given.iter().any(|a| a == name);
    let window = text("--window").and_then(|w| w.parse().ok()).unwrap_or(0);

    #[cfg(feature = "shots")]
    if let Some(folder) = path("--shots") {
        return window::shots(&folder);
    }
    if let Some(program) = path("--resume").filter(|_| has("--admin")) {
        exit(work::finish_interrupted(&program, true));
    }
    if let (Some(kind), Some(program), Some(stage)) = (text("--work"), path("--program"), path("--stage")) {
        let places = work::Places { home: text("--home"), beta1: text("--beta1") };
        exit(work::helper(&kind, &program, &stage, &places, window));
    }
    // a check at every start of the program ends in a moment, or in an update, and Windows lets a running .exe be renamed
    if !has("--check") && from_a_copy(&given) {
        return;
    }
    let mode = if has("--check") { Mode::Check } else if has("--update") { Mode::Update } else if has("--remove") { Mode::Remove } else { Mode::Ask };
    if sys::already_open(mode != Mode::Check) {
        return;
    }
    if path("--resume").is_some_and(|program| work::resume(&program)) {
        return; // otherwise the window says why not
    }
    let options = Options { mode, program: path("--program"), source: work::source(text("--source")) };
    if mode != Mode::Check {
        return window::run(options, None);
    }
    let checked = work::check(&options, system::computer(), &work::Link::default());
    if checked.screen == screens::Screen::Found {
        window::run(options, Some(checked));
    }
}

/// The installer that stands in the program's folder would be in its own way there: it works from a copy.
fn from_a_copy(given: &[OsString]) -> bool {
    let Ok(own) = env::current_exe() else { return false };
    let Some(program) = own.parent().and_then(|p| p.parent()).filter(|p| system::is_program(p)) else { return false };
    let folder = env::temp_dir().join("AstroArchiveSetup");
    let copy = folder.join("AstroArchiveSetup.exe");
    let Ok(bytes) = fs::read(&own) else { return false };
    let _ = fs::create_dir_all(&folder);
    let ready = fs::read(&copy).is_ok_and(|b| b == bytes) || fs::write(&copy, &bytes).is_ok();
    ready && Command::new(&copy).args(given).arg("--program").arg(program).current_dir(&folder).spawn().is_ok()
}
