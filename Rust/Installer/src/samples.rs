//! One example of every screen, for the tests and the pictures.
use crate::{fault::Fault, release::{File, Release}, screens::{Kind, Screen, State}, system::{Computer, Installed, Older, Verdict}};
use std::sync::Arc;

/// As large as Beta 2.0.1: 8854 files, 107 of them changed.
fn release() -> Release {
    let mut n = 1u64;
    let files = (0..8854).map(|i| {
        n = n.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        let size = 1u64 << (6 + (n >> 60) as u32 * (n >> 57 & 7) as u32 / 8);
        File { path: format!("file{i}"), size: size * 24, sha256: [0; 32], offset: 0, packed: size * 9, deflated: true }
    }).collect();
    let news = [["Кадри се внасят и с плъзгане в прозореца", "Подредба и етикети преди внасяне", "Скорост и оставащо време при прехвърляне"],
                ["Drag frames into the window to import them", "Layout and tags before the import", "Speed and time left while transferring"]].map(|l| l.map(str::to_owned).to_vec());
    Release { tag: "beta2.0.1".into(), version: "Beta 2.0.1".into(), build: 17763, arm: true, package_size: 344_000_000, news, files, ..Default::default() }
}

/// The same with more to say than there is room for.
fn wordy(release: &Release) -> Release {
    let news = ["Архивът показва вида на всеки файл и обект и Луната на нощта; три изгледа за обекти, нощи и кадри.",
        "The archive shows the kind of every file and object and the Moon of the night; three views for objects and nights."].map(|t| vec![t.to_owned(); 7]);
    Release { news, ..release.clone() }
}

pub fn all() -> Vec<(&'static str, State)> {
    let release = Arc::new(release());
    let some: Arc<Vec<usize>> = Arc::new((0..107).map(|i| i * 81).collect());
    let every: Arc<Vec<usize>> = Arc::new((0..release.files.len()).collect());
    let state = |screen: Screen, new: bool| State {
        screen, installed: (!new).then(|| Installed { place: r"D:\Astro Archive".into(), tag: "beta2".into(), published: String::new() }), release: Some(release.clone()),
        needed: if new { every.clone() } else { some.clone() }, bulgarian: true, computer: Computer { build: 26300, arm: false }, from_program: false, open: false, older: None,
        newest: String::new(), place: r"C:\Program Files\Astro Archive".into(), home: r"C:\Users\Astronomer\AppData\Local\Astro Archive".into(), verdict: Verdict::Good,
        home_verdict: Verdict::Good, free: 212_000_000_000, guarded: new, shortcut: true, with_data: false, done: 0, total: 0, placing: false, waiting: false, moved: None, changed: None,
    };
    let older = |n: usize| Some(Older { place: r"D:\Beta1".into(), profile: r"D:\Beta1\profile.json".into(),
        archives: [("Архив на кадри", r"D:\Astro\Frames"), ("Архив на стакове", r"D:\Astro\Stacks"), ("Калибрации", r"E:\Astro\Calibration"), ("Комети", r"E:\Comets")]
            .iter().take(n).map(|(a, b)| (a.to_string(), b.to_string())).collect() });
    let long = r"C:\Users\Astronomer\Documents\Астрофотография\Програми за обработка и архив\Astro Archive\Core\plugins\manager.py".to_owned();
    let mut all = vec![
        ("checking", state(Screen::Checking(1), true)),
        ("place", state(Screen::Place, true)),
        ("place-cloud", State { verdict: Verdict::Cloud, ..state(Screen::Place, true) }),
        ("place-little", State { verdict: Verdict::Little(412_000_000), guarded: false, ..state(Screen::Place, true) }),
        ("beside", State { older: older(2), ..state(Screen::Beside, true) }),
        ("beside-many", State { older: older(4), ..state(Screen::Beside, true) }),
        ("found", state(Screen::Found, false)),
        ("found-program", State { from_program: true, open: true, guarded: true, ..state(Screen::Found, false) }),
        ("found-long", State { open: true, release: Some(Arc::new(wordy(&release))), installed: Some(Installed { place: long.trim_end_matches(r"\Core\plugins\manager.py").into(),
            tag: "beta2".into(), published: String::new() }), ..state(Screen::Found, false) }),
        ("downloading", State { done: 60_000, total: 120_000, ..state(Screen::Working(Kind::Update), false) }),
        ("waiting", State { waiting: true, ..state(Screen::Working(Kind::Update), false) }),
        ("replacing", State { done: 60, total: 107, placing: true, ..state(Screen::Working(Kind::Update), false) }),
        ("installing", State { done: 200_000_000, total: 344_000_000, ..state(Screen::Working(Kind::Install), true) }),
        ("removing", State { done: 4000, total: 8854, placing: true, ..state(Screen::Working(Kind::Remove), false) }),
        ("done", state(Screen::Done(Kind::Install), true)),
        ("updated", state(Screen::Done(Kind::Update), false)),
        ("updated-changed", State { changed: Some(r"C:\Users\Astronomer\Documents\Астрофотография\Astro Archive\Changed files".into()), ..state(Screen::Done(Kind::Update), false) }),
        ("updated-open", State { open: true, ..state(Screen::Done(Kind::Update), false) }),
        ("latest", State { installed: Some(Installed { place: r"D:\Astro Archive".into(), tag: "beta2.0.1".into(), published: String::new() }), ..state(Screen::Latest { checked: false }, false) }),
        ("latest-checked", state(Screen::Latest { checked: true }, false)),
        ("remove", state(Screen::Remove, false)),
        ("remove-data", State { with_data: true, ..state(Screen::Remove, false) }),
        ("removed", state(Screen::Removed, false)),
        ("removed-data", State { with_data: true, moved: Some(r"E:\Каталог на Astro Archive".into()), ..state(Screen::Removed, false) }),
        ("fits", State { newest: "Beta 3".into(), computer: Computer { build: 19045, arm: false }, ..state(Screen::Fits, true) }),
        ("unfit", State { computer: Computer { build: 9600, arm: false }, release: None, ..state(Screen::Unfit, true) }),
        ("cut", State { done: 0, ..state(Screen::Cut(310_000, 520_000), false) }),
        ("offline", state(Screen::Cut(0, 0), false)),
        ("working-copy", state(Screen::WorkingCopy, false)),
    ];
    let faults = [("busy", Fault::Busy(long.clone())), ("full", Fault::Full), ("denied", Fault::Denied(long.clone())), ("linked", Fault::Linked(long.clone())), ("damaged", Fault::Damaged(long.clone())),
        ("server", Fault::Server(503)), ("nothing", Fault::Nothing), ("other", Fault::Other(long))];
    all.extend(faults.map(|(name, fault)| (name, state(Screen::Failed(fault), false))));
    all
}
