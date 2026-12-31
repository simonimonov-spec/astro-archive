//! What each screen says, in both languages. No drawing and no work here: `view` only reads the state.
use crate::{draw::Icon, fault::Fault, release::Release, system::{Computer, Installed, Older, Verdict}};
use std::sync::Arc;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Kind { Install, Update, Remove }

#[derive(Clone, PartialEq, Debug)]
pub enum Screen {
    Checking(usize),
    /// Choosing the folders of a new installation.
    Place,
    /// The same when Beta 1.x is on the computer.
    Beside,
    Found,
    Working(Kind),
    Done(Kind),
    Latest { checked: bool },
    Remove,
    Removed,
    /// A newer release exists, but not for this Windows.
    Fits,
    Unfit,
    /// The connection broke; how many bytes of all are here.
    Cut(u64, u64),
    WorkingCopy,
    Failed(Fault),
}

/// Everything the screens show.
#[cfg_attr(test, derive(Clone))]
pub struct State {
    pub bulgarian: bool,
    pub screen: Screen,
    pub computer: Computer,
    /// The program itself has opened the installer.
    pub from_program: bool,
    /// It is open now.
    pub open: bool,
    pub installed: Option<Installed>,
    pub older: Option<Older>,
    pub release: Option<Arc<Release>>,
    pub newest: String,
    pub needed: Arc<Vec<usize>>,
    pub place: String,
    pub home: String,
    pub verdict: Verdict,      // about the program's folder
    pub home_verdict: Verdict, // about the data's
    pub free: u64,
    pub guarded: bool,
    pub shortcut: bool,
    pub with_data: bool,
    /// Bytes while downloading, files while placing.
    pub done: u64,
    pub total: u64,
    pub placing: bool,
    pub waiting: bool,
    /// A catalogue that stands outside the data's folder: it is not removed.
    pub moved: Option<String>,
    /// The folder with the program's files that the user had changed by hand.
    pub changed: Option<String>,
}

#[derive(Clone, Copy, PartialEq, Debug)]
#[repr(u16)]
pub enum Act {
    Language = 100, Minimise, Close, Install, Update, AskRemove, Back, Remove, Stop, Open, Repair, Retry, Continue,
    ChoosePlace, ChooseHome, Shortcut, OnlyProgram, WithData, Place, Home,
    Leave, // the lower one that closes: every control has a number of its own
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Look { Plain, Main, Red, Kill, Bar }

#[derive(Clone, PartialEq, Debug)]
pub struct Button {
    pub act: Act,
    pub text: String,
    pub look: Look,
    pub icon: Option<Icon>,
    pub enabled: bool,
}

#[derive(Clone, PartialEq, Debug)]
pub enum Block {
    Title(String),
    Path(String), // stands close to what is above it
    Text(String),
    Dim(String),
    Warn(String),
    Row(Icon, String, bool), // bright or not
    Head(String),
    Bullet(String),
    Rule,
    Field(Act, Act, String, String), // the field, its button, the label, the value
    Tick(Act, String, bool),
    Choice(Act, String, String, bool),
    Bar(f32),
}

/// The map of files: how much of it is done.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Map { Empty(f32), Full, Gone(f32), Changing(f32) }

pub const GREY: u32 = 0x6d7480;
pub const AMBER: u32 = 0xf0b35a;
pub const NEW: u32 = 0x4a9bff;

#[derive(Clone, PartialEq, Debug)]
pub struct View {
    pub map: Map,
    pub key: Vec<(Option<u32>, String)>,
    pub blocks: Vec<Block>,
    pub left: Option<Button>,
    pub right: Vec<Button>,
}

impl State {
    pub fn t<'a>(&self, bulgarian: &'a str, english: &'a str) -> &'a str {
        if self.bulgarian { bulgarian } else { english }
    }

    fn decimal(&self, value: f64, digits: usize) -> String {
        let text = format!("{value:.digits$}");
        if self.bulgarian { text.replace('.', ",") } else { text }
    }
    fn mb(&self, bytes: u64) -> String {
        let mb = bytes as f64 / 1e6;
        match bytes {
            0..100_000 => self.decimal(mb.max(0.01), 2) + " MB",
            100_000..9_950_000 => self.decimal(mb, 1) + " MB",
            9_950_000..999_500_000 => self.decimal(mb, 0) + " MB",
            _ => self.decimal(mb / 1000.0, if mb < 99_500.0 { 1 } else { 0 }) + " GB",
        }
    }
    /// "0,25 от 0,52 MB": both numbers with the same digits.
    fn part(&self, done: u64, total: u64) -> String {
        let digits = match total { 0..1_000_000 => 2, 1_000_000..20_000_000 => 1, _ => 0 };
        format!("{} {} {} MB", self.decimal(done as f64 / 1e6, digits), self.t("от", "of"), self.decimal(total as f64 / 1e6, digits))
    }

    /// The bytes to download; equal files come once, but that is a detail.
    pub fn to_download(&self) -> u64 {
        let Some(release) = &self.release else { return 0 };
        self.needed.iter().map(|&i| release.files[i].packed).sum()
    }
    /// The space a new installation takes while it is made.
    pub fn space(release: &Release) -> u64 {
        release.size() + release.files.iter().map(|f| f.packed).sum::<u64>()
    }

    fn about_place(&self) -> Block {
        let say = |verdict: &Verdict| Some(match verdict {
            Verdict::Good => return None,
            Verdict::NotAFolder => self.t(r"Напиши папка с диск, например D:\Astro Archive.", r"Type a folder with its drive, such as D:\Astro Archive.").to_owned(),
            Verdict::Cloud => self.t("Папката е в облак. Избери папка само на този компютър.", "This folder is in the cloud. Choose one on this computer only.").to_owned(),
            Verdict::Network => self.t("Папката е на мрежов диск. Избери папка на този компютър.", "This folder is on a network drive. Choose one on this computer.").to_owned(),
            Verdict::Taken => self.t("В папката има други файлове. Избери празна или нова папка.", "There are other files in this folder. Choose an empty or a new one.").to_owned(),
            Verdict::WorkingCopy => self.t("Това е работно копие с Git. Избери друга папка.", "This is a working copy with Git. Choose another folder.").to_owned(),
            Verdict::Guarded => self.t("Windows не дава програмата да пише там. Избери друга папка за данните.", "Windows does not let programs write there. Choose another folder for the data.").to_owned(),
            Verdict::Little(free) => {
                let need = self.release.as_ref().map_or(0, |r| State::space(r));
                if self.bulgarian { format!("Свободни са {}. Нужни са {}.", self.mb(*free), self.mb(need)) } else { format!("{} are free. {} are needed.", self.mb(*free), self.mb(need)) }
            }
        });
        if let Some(text) = say(&self.verdict).or_else(|| say(&self.home_verdict)) {
            return Block::Warn(text);
        }
        let (load, disk, free) = (self.mb(self.to_download()), self.place.get(..2).unwrap_or(""), self.mb(self.free));
        Block::Dim(if self.bulgarian { format!("{load} за изтегляне. На {disk} има {free} свободни.") } else { format!("{load} to download. {disk} has {free} free.") })
    }

    fn fault(&self, fault: &Fault) -> String {
        let bg = self.bulgarian;
        match fault {
            Fault::Busy(name) if bg => format!("Файлът се ползва от друга програма:\n{name}\nЗатвори я и опитай пак. Нищо не е сменено."),
            Fault::Busy(name) => format!("Another program is using this file:\n{name}\nClose it and try again. Nothing was changed."),
            Fault::Full => self.t("Мястото на диска не стигна. Нищо не е сменено.", "The disk is full. Nothing was changed.").into(),
            Fault::Denied(name) if bg => format!("Windows не позволи да се пише тук:\n{name}"),
            Fault::Denied(name) => format!("Windows did not allow writing here:\n{name}"),
            Fault::Linked(name) if bg => format!("В папката на програмата има връзка към друго място:\n{name}\nИнсталаторът не пише и не трие през връзки."),
            Fault::Linked(name) => format!("The program's folder has a link to another place:\n{name}\nThe installer does not write or delete through links."),
            Fault::Damaged(name) if bg => format!("Изтегленото не съвпада с подписаното описание и не е използвано:\n{name}\nОпитай пак."),
            Fault::Damaged(name) => format!("What was downloaded does not match the signed description and was not used:\n{name}\nTry again."),
            Fault::Server(code) if bg => format!("GitHub отговори с грешка {code}. Опитай след малко."),
            Fault::Server(code) => format!("GitHub answered with error {code}. Try again in a while."),
            Fault::Nothing => self.t("В GitHub още няма издание, което този инсталатор може да инсталира.", "GitHub has no release yet that this installer can install.").into(),
            Fault::Offline => self.t("Няма връзка с интернет.", "There is no internet connection.").into(),
            Fault::Stopped => self.t("Спряно. Нищо не е сменено.", "Stopped. Nothing was changed.").into(),
            Fault::Other(text) => text.clone(),
        }
    }

    pub fn view(&self) -> View {
        let files = self.release.as_ref().map_or(0, |r| r.files.len());
        let version = self.release.as_ref().map_or("", |r| r.version.as_str());
        let (changed, stay) = (self.needed.len(), files - self.needed.len().min(files));
        let button = |act, bg: &str, en: &str, look, icon| Button { act, text: self.t(bg, en).to_owned(), look, icon, enabled: true };
        let plain = |act, bg: &str, en: &str| button(act, bg, en, Look::Plain, None);
        let main = |act, bg: &str, en: &str, icon| button(act, bg, en, Look::Main, icon);
        let cancel = || plain(Act::Leave, "Отказ", "Cancel");
        let later = || plain(Act::Leave, "По-късно", "Later");
        let close = || plain(Act::Leave, "Затвори", "Close");
        let last_close = || main(Act::Leave, "Затвори", "Close", None);
        let ask_remove = || button(Act::AskRemove, "Изтрий програмата…", "Remove the program…", Look::Red, Some(Icon::Trash));
        let open = || main(Act::Open, "Отвори програмата", "Open the program", Some(Icon::Open));
        let title = |bg: &str, en: &str| Block::Title(self.t(bg, en).to_owned());
        let text = |bg: &str, en: &str| Block::Text(self.t(bg, en).to_owned());
        let dim = |bg: &str, en: &str| Block::Dim(self.t(bg, en).to_owned());
        let row = |icon, bg: &str, en: &str| Block::Row(icon, self.t(bg, en).to_owned(), true);
        let two = |bg: String, en: String| if self.bulgarian { bg } else { en };
        let count = |n: u64, bg: &str, en: &str| format!("{n} {}", self.t(bg, en));
        let here = |tag: &str| {
            let place = self.installed.as_ref().map_or(self.place.clone(), |i| i.place.display().to_string());
            Block::Path(if tag.is_empty() { place } else { format!("{tag} · {place}") })
        };
        let was = self.installed.as_ref().map_or(String::new(), |i| i.tag.replacen("beta", "Beta ", 1));
        let all_files = || vec![(None, two(format!("{files} файла, {}", self.mb(self.release.as_ref().map_or(0, |r| r.size()))), format!("{files} files, {}", self.mb(self.release.as_ref().map_or(0, |r| r.size()))))),
                                (None, self.t("Всяка точка е един файл", "Each dot is one file").to_owned())];
        let whole = || vec![(None, count(files as u64, "файла на място", "files in place"))];
        let same = self.installed.as_ref().zip(self.release.as_ref()).is_some_and(|(i, r)| i.tag == r.tag); // only its own files can repair it
        let good = self.verdict == Verdict::Good && self.home_verdict == Verdict::Good;
        let install = |bg: String, en: String| Button { enabled: good, ..main(Act::Install, &bg, &en, Some(if self.guarded { Icon::Shield } else { Icon::Down })) };
        let place = || Block::Field(Act::Place, Act::ChoosePlace, self.t("Папка на програмата", "Program folder").to_owned(), self.place.clone());

        let (map, key, blocks, left, right) = match &self.screen {
            Screen::Checking(step) => {
                let names = [("Windows и процесорът", "Windows and the processor"), ("Има ли вече Astro Archive", "Is Astro Archive already here"), ("Коя версия е за този компютър", "Which version fits this computer")];
                let mut blocks = vec![title("Проверявам компютъра", "Checking the computer")];
                blocks.extend(names.iter().enumerate().map(|(i, (bg, en))| Block::Row(if i < *step { Icon::Good } else { Icon::Wait }, self.t(bg, en).to_owned(), i < *step)));
                (Map::Empty(0.0), vec![(None, self.t("Проверка", "Checking").to_owned())], blocks, None, vec![cancel()])
            }
            Screen::Place => (Map::Empty(0.0), all_files(), vec![
                Block::Title(two(format!("Инсталиране на Astro Archive {version}"), format!("Install Astro Archive {version}"))),
                Block::Row(Icon::Good, two(format!("{}, 64 бита. Подходящ компютър.", self.computer.name()), format!("{}, 64-bit. This computer is suitable.", self.computer.name())), true),
                place(),
                Block::Field(Act::Home, Act::ChooseHome, self.t("Каталог и настройки", "Catalogue and settings").to_owned(), self.home.clone()),
                self.about_place(),
                Block::Tick(Act::Shortcut, self.t("Пряк път на работния плот", "Shortcut on the desktop").to_owned(), self.shortcut),
            ], None, vec![cancel(), install("Инсталирай".into(), "Install".into())]),
            Screen::Beside => {
                let mut blocks = vec![title("Имаш Astro Archive Beta 1", "You have Astro Archive Beta 1"),
                    Block::Path(self.t("Beta 2 е отделна програма и се слага до старата. Старата остава.", "Beta 2 is a separate program and goes beside the old one. The old one stays.").to_owned()),
                    Block::Head(self.t("Архиви, които ще се отворят на място, без внасяне", "Archives that open in place, without importing").to_owned())];
                let archives = self.older.as_ref().map_or(&[][..], |o| &o.archives);
                blocks.extend(archives.iter().take(3).map(|(name, folder)| Block::Row(Icon::Good, format!("{name}  ·  {folder}"), true)));
                if archives.len() > 3 {
                    blocks.push(Block::Dim(two(format!("и още {}", archives.len() - 3), format!("and {} more", archives.len() - 3))));
                }
                blocks.extend([place(), self.about_place()]);
                (Map::Empty(0.0), all_files(), blocks, None, vec![cancel(), install(format!("Инсталирай {version}"), format!("Install {version}"))])
            }
            Screen::Found => {
                let mut blocks = vec![Block::Title(two(format!("Има нова версия: {version}"), format!("New version: {version}"))),
                    match here(&was) { Block::Path(p) => Block::Path(format!("{} {p}", self.t("Сега:", "Now:"))), b => b }];
                let news = self.release.as_ref().map_or(&[][..], |r| &r.news[usize::from(!self.bulgarian)]);
                if !news.is_empty() {
                    blocks.push(Block::Head(self.t("Новото", "What is new").to_owned()));
                    blocks.extend(news.iter().take(5).cloned().map(Block::Bullet));
                }
                let (load, all) = (self.mb(self.to_download()), self.mb(self.release.as_ref().map_or(0, |r| r.package_size)));
                blocks.extend([Block::Rule, Block::Row(Icon::Down, two(format!("Теглят се {load}, а не целите {all}."), format!("{load} to download, not the full {all}.")), true),
                    row(Icon::Good, "Каталогът, архивите, настройките и плъгините остават.", "The catalogue, archives, settings and plugins stay.")]);
                if self.open {
                    blocks.push(Block::Warn(self.t("Програмата е отворена. Ще се затвори за малко и ще се отвори сама.", "The program is open. It will close briefly and open by itself.").to_owned()));
                }
                let update = main(Act::Update, "Обнови", "Update", Some(if self.guarded { Icon::Shield } else { Icon::Down }));
                (Map::Changing(0.0), vec![(Some(AMBER), count(changed as u64, "файла се сменят", "files change")), (Some(GREY), count(stay as u64, "остават", "stay"))],
                    blocks, (!self.from_program).then(ask_remove), vec![later(), update])
            }
            Screen::Working(kind) => {
                let part = if self.total == 0 { 0.0 } else { (self.done as f32 / self.total as f32).min(1.0) };
                let head = match kind {
                    Kind::Install => two(format!("Инсталирам Astro Archive {version}"), format!("Installing Astro Archive {version}")),
                    Kind::Update => two(format!("Обновявам до {version}"), format!("Updating to {version}")),
                    Kind::Remove => self.t("Изтривам Astro Archive", "Removing Astro Archive").to_owned(),
                };
                let (done, total) = (self.done, self.total);
                let now = match kind {
                    _ if self.waiting => self.t("Чакам Astro Archive да се затвори. Ако пита нещо, отговори му.", "Waiting for Astro Archive to close. If it asks something, answer it.").to_owned(),
                    Kind::Remove => two(format!("Махам файловете: {done} от {total}"), format!("Removing files: {done} of {total}")),
                    _ if !self.placing => two(format!("Изтеглям: {}", self.part(done, total)), format!("Downloading: {}", self.part(done, total))),
                    Kind::Install => two(format!("Слагам файловете: {done} от {total}"), format!("Placing files: {done} of {total}")),
                    Kind::Update => two(format!("Сменям файловете: {done} от {total}"), format!("Replacing files: {done} of {total}")),
                };
                let note = match kind {
                    Kind::Remove => dim("Снимките и архивите не се пипат.", "Photos and archives are not touched."),
                    _ if self.placing => dim("Ако спре токът, инсталаторът довършва сам при следващото пускане на програмата.", "If the power fails, the installer finishes by itself when the program starts again."),
                    Kind::Install => dim("Програмата се слага на място чак когато всичко е изтеглено и проверено.", "The program is put in place only after everything is downloaded and checked."),
                    Kind::Update => dim("Файловете се сменят чак когато всичко е изтеглено и проверено.", "Files are replaced only after everything is downloaded and checked."),
                };
                let bar = match kind { Kind::Remove => part, _ if self.placing => 0.72 + 0.28 * part, _ => 0.72 * part };
                let (map, key) = match kind {
                    Kind::Remove => (Map::Gone(part), vec![(None, format!("{} {}", self.t("Остават:", "Left:"), total - done.min(total)))]),
                    Kind::Install => {
                        let there = if self.placing { files } else { (part * files as f32) as usize };
                        (Map::Empty(if self.placing { 1.0 } else { part }), vec![(None, two(format!("Изтеглени: {there} от {files}"), format!("Downloaded: {there} of {files}")))])
                    }
                    Kind::Update => {
                        let part = if self.placing { part } else { 0.0 };
                        let new = (part * changed as f32) as usize;
                        (Map::Changing(part), vec![(Some(NEW), count(new as u64, "сменени", "replaced")), (Some(AMBER), count((changed - new) as u64, "чакат", "waiting"))])
                    }
                };
                let stop = Button { enabled: self.waiting || (!self.placing && *kind != Kind::Remove), ..plain(Act::Stop, "Спри", "Stop") };
                (map, key, vec![Block::Title(head), Block::Bar(bar), Block::Text(now), note], None, vec![stop])
            }
            Screen::Done(kind) => {
                let update = *kind == Kind::Update;
                let key = if update { vec![(Some(NEW), count(changed as u64, "нови файла", "new files")), (Some(GREY), count(stay as u64, "без промяна", "unchanged"))] } else { whole() };
                let changed = self.changed.iter().map(|folder| Block::Dim(two(format!("Файловете, които си променял на ръка, са запазени тук:\n{folder}"), format!("The files you had changed by hand are kept here:\n{folder}"))));
                (if update { Map::Changing(1.0) } else { Map::Full }, key, [
                    if update { title("Обновяването е готово", "The update is ready") } else { title("Astro Archive е готов", "Astro Archive is ready") },
                    if update {
                        Block::Text(two(format!("Имаш {version}. Каталогът, архивите, настройките и плъгините са същите."), format!("You have {version}. The catalogue, archives, settings and plugins are the same.")))
                    } else if self.shortcut {
                        text("Програмата е в менюто „Старт“ и на работния плот.", "The program is in the Start menu and on the desktop.")
                    } else {
                        text("Програмата е в менюто „Старт“.", "The program is in the Start menu.")
                    },
                    if update && self.open { dim("Програмата се отваря отново.", "The program is opening again.") }
                    else { dim("За нова версия програмата ще те подсети сама.", "The program will tell you when there is a new version.") },
                ].into_iter().chain(changed).collect(), None, if update && self.open { vec![last_close()] } else { vec![close(), open()] })
            }
            Screen::Latest { checked } => (Map::Full, whole(), vec![
                title("Имаш последната версия", "You have the latest version"), here(&was),
                if *checked { row(Icon::Good, "Всички файлове са проверени и са наред.", "All files were checked and are in order.") }
                else if !self.newest.is_empty() { Block::Text(two(format!("Най-новата е {}, но тя иска по-нов Windows.", self.newest), format!("The newest is {}, but it needs a newer Windows.", self.newest))) }
                else { text("Ако програмата не тръгва, „Поправи“ намира повредените файлове и сменя само тях.", "If the program does not start, “Repair” finds the damaged files and replaces only them.") },
            ], self.release.is_some().then(ask_remove), vec![Button { enabled: !checked && same, ..button(Act::Repair, "Поправи", "Repair", Look::Plain, Some(Icon::Repair)) }, open()]),
            Screen::Remove => (Map::Full, vec![(None, if files > 0 { count(files as u64, "файла се махат", "files will go") } else { self.t("Махат се файловете на програмата", "The program's files will go").to_owned() }),
                                               (None, self.t("Данните ти не са сред тях", "Your data is not among them").to_owned())], vec![
                title("Изтриване на Astro Archive", "Remove Astro Archive"), here(&was),
                Block::Choice(Act::OnlyProgram, self.t("Само програмата", "Only the program").to_owned(),
                    self.t("Каталогът, настройките и плъгините остават за следваща инсталация.", "The catalogue, settings and plugins stay for the next installation.").to_owned(), !self.with_data),
                Block::Choice(Act::WithData, self.t("Програмата и данните ѝ", "The program and its data").to_owned(),
                    self.t("Каталогът, настройките и плъгините отиват в кошчето на Windows.", "The catalogue, settings and plugins go to the Windows Recycle Bin.").to_owned(), self.with_data),
                Block::Rule,
                row(Icon::Photo, "Снимките не се трият и в двата случая. Архивите остават по местата си.", "Photos are never removed. The archives stay where they are."),
            ], None, vec![plain(Act::Back, "Отказ", "Cancel"),
                button(Act::Remove, if self.with_data { "Изтрий програмата и данните" } else { "Изтрий програмата" }, if self.with_data { "Remove program and data" } else { "Remove the program" },
                    Look::Kill, Some(if self.guarded { Icon::Shield } else { Icon::Trash }))]),
            Screen::Removed => {
                let mut blocks = vec![title("Програмата е изтрита", "The program is removed")];
                if self.with_data {
                    blocks.push(text("Каталогът, настройките и плъгините са в кошчето на Windows. Снимките са по местата си.", "The catalogue, settings and plugins are in the Recycle Bin. The photos are where they were."));
                    if let Some(folder) = &self.moved {
                        blocks.push(Block::Dim(two(format!("Каталогът е бил преместен и остава тук:\n{folder}"), format!("The catalogue had been moved and stays here:\n{folder}"))));
                    }
                } else {
                    blocks.extend([text("Каталогът и настройките са тук. Следващата инсталация ще ги намери сама.", "The catalogue and settings are here. The next installation will find them by itself."), Block::Dim(self.home.clone())]);
                }
                (Map::Gone(1.0), vec![(None, self.t("0 файла", "0 files").to_owned())], blocks, None, vec![last_close()])
            }
            Screen::Fits => (Map::Empty(0.0), all_files(), vec![
                Block::Title(two(format!("За този компютър е {version}"), format!("{version} fits this computer"))),
                Block::Row(Icon::Good, two(format!("{}, 64 бита", self.computer.name()), format!("{}, 64-bit", self.computer.name())), true),
                Block::Text(two(format!("Най-новата е {}, но тя иска по-нов Windows. {version} е последната за този.", self.newest), format!("The newest is {}, but it needs a newer Windows. {version} is the last one for this one.", self.newest))),
            ], None, vec![cancel(), main(Act::Continue, &format!("Продължи с {version}"), &format!("Continue with {version}"), None)]),
            Screen::Unfit => (Map::Empty(0.0), vec![(None, self.t("Нищо не е изтеглено", "Nothing was downloaded").to_owned())], vec![
                title("Astro Archive не може да работи тук", "Astro Archive cannot run here"),
                Block::Row(Icon::Bad, two(format!("Този компютър: {}, версия {}", self.computer.name(), self.computer.build), format!("This computer: {}, build {}", self.computer.name(), self.computer.build)), true),
                row(Icon::Good, "Нужни са: Windows 10 (1809 или по-нов) или 11, 64 бита", "Needed: Windows 10 (1809 or newer) or 11, 64-bit"),
                dim("Нищо не е изтеглено и нищо не е променено.", "Nothing was downloaded and nothing was changed."),
            ], None, vec![last_close()]),
            Screen::Cut(done, total) => {
                let mut blocks = vec![title("Няма връзка с интернет", "No internet connection")];
                if *total > 0 {
                    blocks.push(Block::Text(two(format!("Изтеглени са {}. Те се пазят и тегленето ще продължи оттам.", self.part(*done, *total)),
                        format!("{} are downloaded. They are kept and the download will go on from there.", self.part(*done, *total)))));
                    if self.installed.is_some() {
                        blocks.push(text("Още нищо не е сменено. Можеш да ползваш програмата както досега.", "Nothing has been replaced yet. You can use the program as before."));
                    }
                } else {
                    blocks.push(text("Без интернет не може да се провери коя е новата версия.", "Without internet the newest version cannot be checked."));
                }
                let update = *total > 0 && self.installed.is_some();
                (if update { Map::Changing(0.0) } else { Map::Empty(if *total > 0 { *done as f32 / *total as f32 } else { 0.0 }) },
                    if update { vec![(Some(AMBER), count(changed as u64, "файла чакат", "files waiting")), (Some(GREY), count(stay as u64, "остават", "stay"))] } else { vec![] },
                    blocks, (*total == 0 && self.installed.is_some() && self.release.is_some()).then(ask_remove),
                    vec![later(), if *total > 0 { main(Act::Retry, "Продължи", "Continue", Some(Icon::Down)) } else { main(Act::Retry, "Опитай пак", "Try again", None) }])
            }
            Screen::WorkingCopy => (Map::Full, vec![], vec![
                title("Това е работно копие", "This is a working copy"), here(""),
                text("Папката се води с Git. Инсталаторът не я обновява и не я трие.", "This folder is kept with Git. The installer does not update or remove it."),
            ], None, vec![last_close()]),
            Screen::Failed(fault) => (Map::Empty(0.0), vec![], vec![title("Не стана", "It did not work"), Block::Text(self.fault(fault))], None,
                vec![close(), main(Act::Retry, "Опитай пак", "Try again", None)]),
        };
        View { map, key, blocks, left, right }
    }
}
