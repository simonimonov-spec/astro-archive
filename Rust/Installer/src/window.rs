//! The window. Its buttons, fields and texts are Windows' own controls, so Tab, Enter and screen readers
//! work as everywhere; each of them only shows its part of the drawn page.
use crate::{draw::{Canvas, FIELD, Rect, TEXT}, fault::Fault, page::{self, Class, Live, Page, Sky, Wanted}, screens::{Act, Kind, Screen, State}, sys::{Ptr, narrow, wide},
    system::{self, Parcel, Verdict}, system32, work::{self, Checked, Event, Job, Link, Options}};
use std::{cell::{Cell, RefCell}, path::{Path, PathBuf}, ptr::{null, null_mut}, sync::{Arc, atomic::Ordering::Relaxed}, thread};

type Proc = unsafe extern "system" fn(Ptr, u32, usize, isize) -> isize;
#[repr(C)]
struct WindowClass { size: u32, style: u32, proc: Proc, extra: i32, window_extra: i32, instance: Ptr, icon: Ptr, cursor: Ptr, brush: Ptr, menu: *const u16, name: *const u16, small: Ptr }
#[repr(C)]
#[derive(Default, Clone, Copy)]
struct Area { left: i32, top: i32, right: i32, bottom: i32 }
#[repr(C)]
struct Message { window: Ptr, id: u32, w: usize, l: isize, time: u32, x: i32, y: i32, private: u32 }
#[repr(C)]
struct Paint { dc: Ptr, erase: i32, area: Area, restore: i32, update: i32, reserved: [u8; 32] }
#[repr(C)]
struct Track { size: u32, flags: u32, window: Ptr, time: u32 }
#[repr(C)]
struct Monitor { size: u32, all: Area, work: Area, flags: u32 }

#[link(name = "user32")]
unsafe extern "system" {
    fn RegisterClassExW(class: *const WindowClass) -> u16;
    fn CreateWindowExW(extra: u32, class: *const u16, name: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32, parent: Ptr, menu: Ptr, instance: Ptr, parameter: Ptr) -> Ptr;
    fn DefWindowProcW(window: Ptr, message: u32, w: usize, l: isize) -> isize;
    fn CallWindowProcW(proc: isize, window: Ptr, message: u32, w: usize, l: isize) -> isize;
    fn SetWindowLongPtrW(window: Ptr, index: i32, value: isize) -> isize;
    fn GetWindowLongPtrW(window: Ptr, index: i32) -> isize;
    fn GetMessageW(message: *mut Message, window: Ptr, first: u32, last: u32) -> i32;
    fn TranslateMessage(message: *const Message) -> i32;
    fn DispatchMessageW(message: *const Message) -> isize;
    fn PostQuitMessage(code: i32);
    fn BeginPaint(window: Ptr, paint: *mut Paint) -> Ptr;
    fn EndPaint(window: Ptr, paint: *const Paint) -> i32;
    fn InvalidateRect(window: Ptr, area: *const Area, erase: i32) -> i32;
    fn RedrawWindow(window: Ptr, area: *const Area, region: Ptr, flags: u32) -> i32;
    fn SetWindowPos(window: Ptr, after: Ptr, x: i32, y: i32, w: i32, h: i32, flags: u32) -> i32;
    fn DestroyWindow(window: Ptr) -> i32;
    fn ShowWindow(window: Ptr, how: i32) -> i32;
    fn SetForegroundWindow(window: Ptr) -> i32;
    fn EnableWindow(window: Ptr, on: i32) -> i32;
    fn IsWindowEnabled(window: Ptr) -> i32;
    fn SetFocus(window: Ptr) -> Ptr;
    fn GetFocus() -> Ptr;
    fn GetDlgCtrlID(window: Ptr) -> i32;
    fn GetNextDlgTabItem(window: Ptr, from: Ptr, back: i32) -> Ptr;
    fn GetKeyState(key: i32) -> i16;
    fn SendMessageW(window: Ptr, message: u32, w: usize, l: isize) -> isize;
    fn SetWindowTextW(window: Ptr, text: *const u16) -> i32;
    fn GetWindowTextW(window: Ptr, text: *mut u16, size: i32) -> i32;
    fn SetTimer(window: Ptr, id: usize, milliseconds: u32, proc: Ptr) -> usize;
    fn KillTimer(window: Ptr, id: usize) -> i32;
    fn LoadCursorW(instance: Ptr, name: usize) -> Ptr;
    fn LoadIconW(instance: Ptr, name: usize) -> Ptr;
    fn ScreenToClient(window: Ptr, point: *mut [i32; 2]) -> i32;
    fn GetCursorPos(point: *mut [i32; 2]) -> i32;
    fn MonitorFromPoint(point: u64, flags: u32) -> Ptr;
    fn GetMonitorInfoW(monitor: Ptr, info: *mut Monitor) -> i32;
    fn TrackMouseEvent(track: *mut Track) -> i32;
    fn GetClientRect(window: Ptr, area: *mut Area) -> i32;
    fn GetDC(window: Ptr) -> Ptr;
    fn ReleaseDC(window: Ptr, dc: Ptr) -> i32;
}
#[link(name = "gdi32")]
unsafe extern "system" {
    fn CreateFontW(height: i32, width: i32, a: i32, b: i32, weight: i32, italic: u32, underline: u32, strike: u32, set: u32, out: u32, clip: u32, quality: u32, family: u32, name: *const u16) -> Ptr;
    fn CreateSolidBrush(colour: u32) -> Ptr;
    fn SetTextColor(dc: Ptr, colour: u32) -> u32;
    fn SetBkColor(dc: Ptr, colour: u32) -> u32;
    fn DeleteObject(object: Ptr) -> i32;
    fn GetDeviceCaps(dc: Ptr, what: i32) -> i32;
}
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Ptr;
}
system32! { "dwmapi.dll":
    fn DwmSetWindowAttribute(window: Ptr, what: u32, value: *const u32, size: u32) -> i32;
    fn DwmExtendFrameIntoClientArea(window: Ptr, margins: *const [i32; 4]) -> i32;
}
system32! { "user32.dll": fn GetDpiForWindow(window: Ptr) -> u32; } // since Windows 10

const TICK: usize = 1;
const TYPED: usize = 2;

struct Control {
    wanted: Wanted,
    window: Ptr,
}

struct App {
    window: Cell<Ptr>,
    scale: Cell<f32>,
    font: Cell<Ptr>,
    field: Ptr, // the brush behind the text of a field
    state: RefCell<State>,
    page: RefCell<Page>,
    canvas: RefCell<Canvas>,
    sky: RefCell<Sky>,
    live: Cell<Live>,
    controls: RefCell<Vec<Control>>,
    ordinary: Cell<[isize; 3]>, // Windows' own procedures of BUTTON, EDIT and STATIC
    options: Options,
    link: Arc<Link>,
    found: RefCell<Option<Box<Checked>>>,
    before: RefCell<Screen>, // where Cancel and Stop lead back
    last: Cell<Option<Kind>>, // what Try again repeats
    ticks: Cell<u32>,
    busy: Cell<bool>,
    leaving: Cell<bool>, // closed while the files were going to their places
}

thread_local!(static APP: Cell<Option<&'static App>> = const { Cell::new(None) });
fn app() -> Option<&'static App> {
    APP.get()
}

fn scale_of(window: Ptr) -> f32 {
    unsafe {
        if crate::sys::find("user32.dll", c"GetDpiForWindow") != 0 {
            return GetDpiForWindow(window) as f32 / 96.0;
        }
        let dc = GetDC(window);
        let dpi = GetDeviceCaps(dc, 88);
        ReleaseDC(window, dc);
        dpi as f32 / 96.0
    }
}

pub fn fresh_state(from_program: bool) -> State {
    State {
        bulgarian: system::bulgarian(), screen: Screen::Checking(0), computer: system::computer(), from_program, open: false, installed: None, older: None, release: None,
        newest: String::new(), needed: Arc::default(), place: system::default_program().display().to_string(), home: system::default_home().display().to_string(),
        verdict: Verdict::Good, home_verdict: Verdict::Good, free: 0, guarded: false, shortcut: true, with_data: false, done: 0, total: 0, placing: false, waiting: false, moved: None, changed: None,
    }
}

/// Shows the window and works until it is closed. `checked`: the program has already looked, without a window.
pub fn run(options: Options, checked: Option<Checked>) {
    let app = create(options, fresh_state(checked.is_some()), None);
    let window = app.window.get();
    match checked {
        Some(checked) => app.take(Event::Checked(Box::new(checked))),
        None => app.check(),
    }
    unsafe {
        ShowWindow(window, 5);
        SetForegroundWindow(window);
        app.focus_main();
        let mut m: Message = std::mem::zeroed();
        while GetMessageW(&mut m, null_mut(), 0, 0) > 0 {
            if m.id != 0x100 || !app.key(m.w) { // WM_KEYDOWN
                TranslateMessage(&m);
                DispatchMessageW(&m);
            }
        }
    }
}

/// `scale`: a fixed one, for the pictures of the screens.
fn create(options: Options, state: State, scale: Option<f32>) -> &'static App {
    unsafe {
        let instance = GetModuleHandleW(null());
        let class = wide("AstroArchiveSetup");
        let icon = LoadIconW(instance, 1);
        RegisterClassExW(&WindowClass { size: size_of::<WindowClass>() as u32, style: 0, proc: main_proc, extra: 0, window_extra: 0, instance, icon,
            cursor: LoadCursorW(null_mut(), 32512), brush: null_mut(), menu: null(), name: class.as_ptr(), small: icon });
        let canvas = Canvas::new();
        let page = Page::lay(&canvas, &state);
        let app: &'static App = Box::leak(Box::new(App {
            window: Cell::new(null_mut()), scale: Cell::new(1.0), font: Cell::new(null_mut()), field: CreateSolidBrush(swap(FIELD)), state: RefCell::new(state), page: RefCell::new(page),
            canvas: RefCell::new(canvas), sky: RefCell::default(), live: Cell::default(), controls: RefCell::default(), ordinary: Cell::new([0; 3]), options, link: Arc::default(),
            found: RefCell::default(), before: RefCell::new(Screen::Checking(0)), last: Cell::new(None), ticks: Cell::new(0), busy: Cell::new(false), leaving: Cell::new(false),
        }));
        // a caption, a system menu and a button for minimising, all drawn by us: WM_NCCALCSIZE
        let window = CreateWindowExW(0, class.as_ptr(), wide("Astro Archive").as_ptr(), 0x00C0_0000 | 0x0008_0000 | 0x0002_0000 | 0x0200_0000, 0, 0, 100, 100, null_mut(), null_mut(), instance, null_mut());
        assert!(!window.is_null(), "window");
        app.window.set(window);
        app.link.window.store(window as isize, Relaxed);
        APP.set(Some(app));
        app.scale.set(scale.unwrap_or_else(|| scale_of(window)));
        app.make_font();
        DwmSetWindowAttribute(window, 20, &1, 4); // dark
        DwmExtendFrameIntoClientArea(window, &[0, 0, 1, 0]); // keeps the shadow
        let (mut point, mut monitor): ([i32; 2], Monitor) = ([0; 2], std::mem::zeroed());
        monitor.size = size_of::<Monitor>() as u32;
        GetCursorPos(&mut point);
        GetMonitorInfoW(MonitorFromPoint(point[0] as u32 as u64 | (point[1] as u32 as u64) << 32, 1), &mut monitor);
        let (w, h, work) = (app.px(page::WIDTH), app.px(page::HEIGHT), monitor.work);
        SetWindowPos(window, null_mut(), work.left + (work.right - work.left - w) / 2, work.top + (work.bottom - work.top - h) / 2, w, h, 0x20 | 0x4 | 0x10);
        app.refresh();
        app
    }
}

fn swap(colour: u32) -> u32 {
    colour.swap_bytes() >> 8 // 0xRRGGBB to the 0xBBGGRR of GDI
}

impl App {
    fn px(&self, value: f32) -> i32 {
        (value * self.scale.get()).round() as i32
    }
    fn area(&self, r: Rect) -> Area {
        Area { left: self.px(r.x), top: self.px(r.y), right: self.px(r.x + r.w), bottom: self.px(r.y + r.h) }
    }
    fn make_font(&self) {
        let old = self.font.replace(unsafe { CreateFontW(-self.px(13.0), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, wide("Segoe UI").as_ptr()) });
        if !old.is_null() {
            unsafe { DeleteObject(old) };
        }
    }

    /// Lays the page out again and brings the controls in line with it.
    fn refresh(&self) {
        self.lay();
        unsafe { RedrawWindow(self.window.get(), null(), null_mut(), 0x1 | 0x80) }; // with the controls
    }

    fn lay(&self) {
        let page = Page::lay(&self.canvas.borrow(), &self.state.borrow());
        let wanted = page.wanted.clone();
        *self.page.borrow_mut() = page;
        // no borrow is held from here on: Windows calls our procedures while it works
        let old = std::mem::take(&mut *self.controls.borrow_mut());
        let had = unsafe { GetFocus() };
        let (mut after, mut kept, mut now) = (null_mut(), vec![], vec![]);
        for want in wanted {
            let same = old.iter().position(|c| c.wanted.id == want.id && c.wanted.class == want.class);
            let window = match same {
                Some(i) => { kept.push(i); old[i].window }
                None => self.make(&want),
            };
            unsafe {
                if same.is_none_or(|i| old[i].wanted.text != want.text) && text_of(window) != want.text {
                    SendMessageW(window, 0xB, 0, 0); // WM_SETREDRAW: it would show itself in its own way
                    SetWindowTextW(window, wide(&want.text).as_ptr());
                    SendMessageW(window, 0xB, 1, 0);
                }
                if (IsWindowEnabled(window) != 0) != want.enabled {
                    EnableWindow(window, want.enabled as i32);
                }
                if matches!(want.class, Class::Check | Class::Radio) {
                    SendMessageW(window, 0xF1, want.on as usize, 0); // BM_SETCHECK
                }
                let a = self.area(want.at);
                SetWindowPos(window, after, a.left, a.top, a.right - a.left, a.bottom - a.top, 0x10 | 0x40 | 0x100); // in the order of Tab, shown
            }
            after = window;
            now.push(Control { wanted: want, window });
        }
        *self.controls.borrow_mut() = now;
        let mut lost = false;
        for (i, control) in old.iter().enumerate() {
            if !kept.contains(&i) {
                lost |= control.window == had;
                unsafe { DestroyWindow(control.window) };
            }
        }
        if lost || (!had.is_null() && unsafe { IsWindowEnabled(had) } == 0) {
            self.focus_main();
        }
    }

    fn make(&self, want: &Wanted) -> Ptr {
        let (class, style, which) = match want.class {
            Class::Push => ("BUTTON", 0x1_0000, 0),
            Class::Check => ("BUTTON", 0x1_0000 | 0x2, 0),
            Class::Radio => ("BUTTON", 0x1_0000 | 0x4, 0),
            Class::Edit => ("EDIT", 0x1_0000 | 0x80, 1),
            Class::Label => ("STATIC", 0x80, 2), // no "&" signs
        };
        unsafe {
            let window = CreateWindowExW(0, wide(class).as_ptr(), wide(&want.text).as_ptr(), 0x4000_0000 | 0x0400_0000 | style, 0, 0, 1, 1, self.window.get(), want.id as usize as Ptr, GetModuleHandleW(null()), null_mut());
            if want.class == Class::Edit {
                SendMessageW(window, 0x30, self.font.get() as usize, 0);
                SendMessageW(window, 0xC5, 1000, 0); // the longest text
            }
            let ordinary = SetWindowLongPtrW(window, -4, child_proc as *const () as isize);
            let mut all = self.ordinary.get();
            all[which] = ordinary;
            self.ordinary.set(all);
            SetWindowLongPtrW(window, -21, which as isize);
            window
        }
    }

    fn control(&self, id: u16) -> Ptr {
        self.controls.borrow().iter().find(|c| c.wanted.id == id).map_or(null_mut(), |c| c.window)
    }

    /// The blue button; where there is none, as before a removal, the harmless one on the left.
    fn focus_main(&self) {
        let window = self.main_button().map_or(null_mut(), |id| self.control(id));
        unsafe { SetFocus(if window.is_null() { self.window.get() } else { window }) };
    }
    fn main_button(&self) -> Option<u16> {
        let controls = self.controls.borrow();
        let mut pushes = controls.iter().filter(|c| c.wanted.class == Class::Push && c.wanted.enabled && c.wanted.at.y > 400.0).map(|c| &c.wanted);
        pushes.clone().find(|w| w.on).or_else(|| pushes.next()).map(|w| w.id)
    }

    fn set_live(&self, change: impl FnOnce(&mut Live)) {
        let mut live = self.live.get();
        let old = live;
        change(&mut live);
        self.live.set(live);
        for id in [old.hover, live.hover, old.pressed, live.pressed, old.focus, live.focus] {
            let window = self.control(id);
            if !window.is_null() {
                unsafe { InvalidateRect(window, null(), 0) };
            }
        }
        if old.focus != live.focus { // the frame of a field is drawn on the window itself
            unsafe { InvalidateRect(self.window.get(), null(), 0) };
        }
    }

    fn paint(&self, window: Ptr) {
        unsafe {
            let mut paint: Paint = std::mem::zeroed();
            let dc = BeginPaint(window, &mut paint);
            let (mut client, mut corner) = (Area::default(), [0i32; 2]);
            GetClientRect(window, &mut client);
            if window != self.window.get() {
                let mut own = [0i32; 2];
                ScreenToClient(self.window.get(), &mut own);
                ScreenToClient(window, &mut corner);
                corner = [own[0] - corner[0], own[1] - corner[1]];
            }
            let (scale, a) = (self.scale.get(), paint.area);
            let part = Rect::new((corner[0] + a.left) as f32 / scale, (corner[1] + a.top) as f32 / scale, (a.right - a.left) as f32 / scale, (a.bottom - a.top) as f32 / scale);
            if a.right > a.left && a.bottom > a.top {
                self.canvas.borrow_mut().draw(dc, [a.left, a.top, a.right, a.bottom], scale, &mut |c| {
                    c.shift(-part.x, -part.y);
                    self.page.borrow().draw(c, part, self.live.get(), &self.sky.borrow());
                });
            }
            EndPaint(window, &paint);
        }
    }

    /// Tab, Enter, Escape and the arrows. `true`: done with it.
    fn key(&self, key: usize) -> bool {
        unsafe {
            let (window, focus) = (self.window.get(), GetFocus());
            let id = if focus.is_null() || focus == window { 0 } else { GetDlgCtrlID(focus) as u16 };
            match key {
                0x09 => {
                    let next = GetNextDlgTabItem(window, if id == 0 { null_mut() } else { focus }, (GetKeyState(0x10) < 0) as i32);
                    self.set_live(|l| l.keys = true);
                    if !next.is_null() {
                        SetFocus(next);
                        if self.controls.borrow().iter().any(|c| c.window == next && c.wanted.class == Class::Edit) {
                            SendMessageW(next, 0xB1, 0, -1); // everything is chosen, as in every form
                        }
                    }
                }
                0x0D => {
                    let push = self.controls.borrow().iter().any(|c| c.wanted.id == id && c.wanted.class == Class::Push);
                    if let Some(id) = if push { Some(id) } else { self.main_button() } {
                        self.press(id);
                    }
                }
                0x1B => self.close(),
                0x25..=0x28 if id == Act::OnlyProgram as u16 || id == Act::WithData as u16 => {
                    let other = if id == Act::OnlyProgram as u16 { Act::WithData } else { Act::OnlyProgram };
                    self.press(other as u16);
                    SetFocus(self.control(other as u16));
                }
                _ => return false,
            }
            true
        }
    }

    // --- what is pressed ---

    fn press(&self, id: u16) {
        const ACTS: [Act; 21] = [Act::Language, Act::Minimise, Act::Close, Act::Install, Act::Update, Act::AskRemove, Act::Back, Act::Remove, Act::Stop, Act::Open, Act::Repair,
            Act::Retry, Act::Continue, Act::ChoosePlace, Act::ChooseHome, Act::Shortcut, Act::OnlyProgram, Act::WithData, Act::Place, Act::Home, Act::Leave];
        let Some(act) = ACTS.into_iter().find(|a| *a as u16 == id) else { return };
        let window = self.window.get();
        match act {
            Act::Language => { let mut s = self.state.borrow_mut(); s.bulgarian = !s.bulgarian; }
            Act::Minimise => { unsafe { ShowWindow(window, 6) }; return }
            Act::Close | Act::Leave => return self.close(),
            Act::Install => return self.install(),
            Act::Update => return self.start(Kind::Update),
            Act::Remove => return self.start(Kind::Remove),
            Act::Repair => return self.repair(),
            Act::Retry => return match self.last.get() { Some(kind) => self.start(kind), None => self.check() },
            Act::Stop => { self.link.progress.stop.store(true, Relaxed); return }
            Act::Open => {
                let place = self.place();
                if system::open(&place) {
                    unsafe { DestroyWindow(window) };
                }
                return;
            }
            Act::AskRemove => {
                let place = self.place();
                let guarded = system::guarded(&place);
                let mut s = self.state.borrow_mut();
                *self.before.borrow_mut() = std::mem::replace(&mut s.screen, Screen::Remove);
                (s.guarded, s.with_data) = (guarded, false);
            }
            Act::Back => {
                let before = self.before.borrow().clone();
                if matches!(before, Screen::Checking(_)) {
                    return self.close(); // it was started only to remove
                }
                self.state.borrow_mut().screen = before;
            }
            Act::Continue => { let mut s = self.state.borrow_mut(); s.screen = if s.older.is_some() { Screen::Beside } else { Screen::Place }; }
            Act::Shortcut => { let mut s = self.state.borrow_mut(); s.shortcut = !s.shortcut; }
            Act::OnlyProgram => self.state.borrow_mut().with_data = false,
            Act::WithData => self.state.borrow_mut().with_data = true,
            Act::ChoosePlace | Act::ChooseHome => {
                let Some(folder) = system::choose_folder(window) else { return };
                let folder = folder.display().to_string();
                let mut s = self.state.borrow_mut();
                *if act == Act::ChoosePlace { &mut s.place } else { &mut s.home } = folder;
                drop(s);
                self.look();
            }
            Act::Place | Act::Home => return,
        }
        self.refresh();
    }

    /// Where the program is, or will be.
    fn place(&self) -> PathBuf {
        let s = self.state.borrow();
        s.installed.as_ref().map_or_else(|| PathBuf::from(s.place.trim().trim_end_matches('\\')), |i| i.place.clone())
    }

    /// Is the chosen folder good.
    fn look(&self) {
        let (place, home, need) = {
            let s = self.state.borrow();
            (s.place.clone(), s.home.clone(), s.release.as_ref().map_or(0, |r| State::space(r)))
        };
        let verdict = system::check(&place, need, true);
        let good = verdict == Verdict::Good;
        let (free, guarded) = (system::free(Path::new(&place)).unwrap_or(0), good && system::guarded(Path::new(&place)));
        let home_verdict = system::check(&home, 0, false);
        let mut s = self.state.borrow_mut();
        (s.verdict, s.home_verdict, s.free, s.guarded) = (verdict, home_verdict, free, guarded);
    }

    fn check(&self) {
        self.last.set(None);
        self.link.progress.stop.store(false, Relaxed);
        self.state.borrow_mut().screen = Screen::Checking(0);
        self.refresh();
        let (options, link, computer) = (self.options.clone(), self.link.clone(), self.state.borrow().computer);
        thread::spawn(move || {
            crate::sys::start_com();
            let found = work::check(&options, computer, &link);
            link.say(Event::Checked(Box::new(found)));
        });
    }

    fn install(&self) {
        self.look();
        let place = self.place();
        if system::is_program(&place) { // it is an update after all
            self.state.borrow_mut().installed = system::installed(&place);
            return self.start(Kind::Update);
        }
        let s = self.state.borrow();
        let good = s.verdict == Verdict::Good && s.home_verdict == Verdict::Good;
        drop(s);
        if good { self.start(Kind::Install) } else { self.refresh() }
    }

    fn repair(&self) {
        let place = self.place();
        let Some(release) = self.state.borrow().release.clone() else { return };
        let (link, guarded) = (self.link.clone(), system::guarded(&place));
        {
            let mut s = self.state.borrow_mut();
            (s.guarded, s.done, s.total, s.placing, s.waiting) = (guarded, 0, 0, false, false);
        }
        // the files are compared here: a few seconds, and the button must not hold the window
        thread::spawn(move || {
            let found = crate::fetch::needed(&place, &release, &link.progress);
            link.say(Event::Compared(found));
        });
        self.busy.set(true);
    }

    fn start(&self, kind: Kind) {
        let place = self.place();
        let job = {
            let mut s = self.state.borrow_mut();
            let Some(release) = s.release.clone() else { return };
            let home = if kind == Kind::Install { PathBuf::from(s.home.trim().trim_end_matches('\\')) } else { system::home(&place) };
            s.home = home.display().to_string(); // on removal the answer goes away with the program
            s.moved = work::moved(&home);
            s.changed = None;
            s.guarded = system::guarded(&place);
            if !matches!(s.screen, Screen::Working(_) | Screen::Cut(..) | Screen::Failed(_)) && kind != Kind::Remove {
                *self.before.borrow_mut() = s.screen.clone();
            }
            (s.done, s.total, s.placing, s.waiting) = (0, 0, false, false);
            s.screen = Screen::Working(kind);
            let found = self.found.borrow();
            Job {
                kind, home: (!system::same(&home, &place)).then_some(home), beta1: s.older.as_ref().filter(|_| kind == Kind::Install).map(|o| o.profile.clone()), release, description: found.as_ref().map_or(vec![], |f| f.description.clone()),
                address: found.as_ref().map_or(String::new(), |f| f.address.clone()), needed: s.needed.clone(), guarded: s.guarded, shortcut: s.shortcut, with_data: s.with_data, place,
            }
        };
        self.last.set(Some(kind));
        self.link.progress.stop.store(false, Relaxed);
        self.link.placing.store(false, Relaxed);
        self.link.count(0, 0);
        self.refresh();
        unsafe { SetTimer(self.window.get(), TICK, 100, null_mut()) };
        let link = self.link.clone();
        thread::spawn(move || {
            crate::sys::start_com();
            let result = work::run(&job, &link);
            link.say(Event::Finished(job.kind, result));
        });
    }

    fn close(&self) {
        let (working, placing) = { let s = self.state.borrow(); (matches!(s.screen, Screen::Working(_)), s.placing || s.screen == Screen::Working(Kind::Remove)) };
        if working && (placing || self.link.placing.load(Relaxed)) {
            // a few seconds, until all the files are in place: out of the way at once, and closed after them
            self.leaving.set(true);
            unsafe { ShowWindow(self.window.get(), 6) };
            return;
        }
        self.link.progress.stop.store(true, Relaxed);
        unsafe { DestroyWindow(self.window.get()) };
    }

    // --- what the work says ---

    fn take(&self, event: Event) {
        match event {
            Event::Step(step) => {
                let mut s = self.state.borrow_mut();
                if !matches!(s.screen, Screen::Checking(_)) {
                    return;
                }
                s.screen = Screen::Checking(step);
            }
            Event::Checked(found) => {
                if let Some(release) = &found.release {
                    *self.sky.borrow_mut() = Sky::new(release, &found.needed);
                }
                let guarded = found.installed.as_ref().is_some_and(|i| system::guarded(&i.place));
                let mut s = self.state.borrow_mut();
                (s.screen, s.installed, s.older, s.release) = (found.screen.clone(), found.installed.clone(), found.older.clone(), found.release.clone());
                (s.newest, s.needed, s.open, s.guarded) = (found.newest.clone(), found.needed.clone(), found.open, guarded);
                drop(s);
                *self.before.borrow_mut() = Screen::Checking(0);
                *self.found.borrow_mut() = Some(found);
                if self.state.borrow().installed.is_none() {
                    self.look();
                }
            }
            Event::Compared(found) => {
                self.busy.set(false);
                match found {
                    Ok(needed) if needed.is_empty() => self.state.borrow_mut().screen = Screen::Latest { checked: true },
                    Ok(needed) => {
                        let mut s = self.state.borrow_mut();
                        if let Some(release) = &s.release {
                            *self.sky.borrow_mut() = Sky::new(release, &needed);
                        }
                        s.needed = Arc::new(needed);
                        drop(s);
                        return self.start(Kind::Update);
                    }
                    Err(fault) => self.state.borrow_mut().screen = Screen::Failed(fault),
                }
            }
            Event::Finished(kind, result) => {
                unsafe { KillTimer(self.window.get(), TICK) };
                let place = self.place();
                let mut s = self.state.borrow_mut();
                match result {
                    Ok(()) if kind == Kind::Remove => {
                        let left = s.with_data && !work::data(Path::new(&s.home)).is_empty();
                        s.with_data &= !left; // Windows was told to keep it
                        s.screen = Screen::Removed;
                    }
                    Ok(()) => {
                        s.screen = Screen::Done(kind);
                        s.changed = Some(place.join(crate::apply::CHANGED)).filter(|p| p.is_dir()).map(|p| p.display().to_string());
                        let again = kind == Kind::Update && s.open;
                        drop(s);
                        if again { // as promised, it opens by itself
                            system::open(&place);
                        }
                    }
                    Err(Fault::Stopped) => s.screen = match self.before.borrow().clone() { Screen::Checking(_) => Screen::Remove, before => before },
                    Err(Fault::Offline) => s.screen = Screen::Cut(self.link.progress.done.load(Relaxed), self.link.progress.total.load(Relaxed)),
                    Err(fault) => s.screen = Screen::Failed(fault),
                }
            }
        }
        if self.leaving.get() && !matches!(self.state.borrow().screen, Screen::Working(_)) {
            self.leaving.set(false);
            if matches!(self.state.borrow().screen, Screen::Done(_) | Screen::Removed) {
                unsafe { DestroyWindow(self.window.get()) };
                return;
            }
            unsafe { ShowWindow(self.window.get(), 9) }; // it has something to say after all
        }
        self.refresh();
    }

    fn tick(&self) {
        let (p, link) = (&self.link.progress, &self.link);
        {
            let mut s = self.state.borrow_mut();
            let now = (p.done.load(Relaxed), p.total.load(Relaxed), link.placing.load(Relaxed), link.waiting.load(Relaxed));
            if now == (s.done, s.total, s.placing, s.waiting) || !matches!(s.screen, Screen::Working(_)) {
                return;
            }
            (s.done, s.total, s.placing, s.waiting) = now;
        }
        self.lay();
        let ticks = self.ticks.get() + 1;
        self.ticks.set(ticks);
        // the sky has thousands of stars: three times a second is enough for it
        let pane = self.area(Rect::new(page::SKY_WIDTH, page::BAR_HEIGHT, page::WIDTH, page::HEIGHT));
        unsafe { RedrawWindow(self.window.get(), if ticks % 3 == 0 { null() } else { &pane }, null_mut(), 0x1 | 0x80) };
    }
}

fn text_of(window: Ptr) -> String {
    let mut text = [0u16; 1024];
    unsafe { GetWindowTextW(window, text.as_mut_ptr(), 1024) };
    narrow(&text).to_string_lossy().into_owned()
}

unsafe extern "system" fn main_proc(window: Ptr, message: u32, w: usize, l: isize) -> isize {
    let Some(app) = app() else {
        return if message == 0x83 && w != 0 { 0 } else { unsafe { DefWindowProcW(window, message, w, l) } };
    };
    unsafe {
        match message {
            0x83 if w != 0 => 0, // WM_NCCALCSIZE: the whole window is ours
            0x84 => { // WM_NCHITTEST
                let mut point = [l as i16 as i32, (l >> 16) as i16 as i32];
                ScreenToClient(window, &mut point);
                if point[1] < app.px(page::BAR_HEIGHT) { 2 } else { 1 }
            }
            0x86 => DefWindowProcW(window, message, w, -1), // WM_NCACTIVATE, without the old frame
            0x14 => 1,
            0x0F => { app.paint(window); 0 }
            0x111 => { // WM_COMMAND
                let (id, what) = (w as u16, w >> 16);
                if id == Act::Place as u16 || id == Act::Home as u16 {
                    if what == 0x300 { // EN_CHANGE
                        let text = text_of(l as Ptr);
                        let mut s = app.state.borrow_mut();
                        let field = if id == Act::Place as u16 { &mut s.place } else { &mut s.home };
                        if *field != text {
                            *field = text;
                            drop(s);
                            SetTimer(window, TYPED, 300, null_mut());
                        }
                    }
                } else if what == 0 && (!app.busy.get() || [Act::Minimise, Act::Close, Act::Leave].iter().any(|a| *a as u16 == id)) {
                    app.press(id);
                }
                0
            }
            0x113 => { // WM_TIMER
                if w == TICK {
                    app.tick();
                } else {
                    KillTimer(window, TYPED);
                    app.look();
                    app.refresh();
                }
                0
            }
            0x133 => { // WM_CTLCOLOREDIT
                SetTextColor(w as Ptr, swap(TEXT));
                SetBkColor(w as Ptr, swap(FIELD));
                app.field as isize
            }
            0x201 => { // WM_LBUTTONDOWN: the edge of a field is part of it
                let (x, y) = ((l as i16) as f32 / app.scale.get(), ((l >> 16) as i16) as f32 / app.scale.get());
                let near = app.controls.borrow().iter().find(|c| c.wanted.class == Class::Edit && x > c.wanted.at.x - 7.0 && x < c.wanted.at.x + c.wanted.at.w + 7.0
                    && y > c.wanted.at.y - 6.0 && y < c.wanted.at.y + c.wanted.at.h + 6.0).map(|c| c.window);
                if let Some(field) = near {
                    SetFocus(field);
                }
                0
            }
            0x4A => { // WM_COPYDATA, from the process with the rights
                let parcel = &*(l as *const Parcel);
                let text = if parcel.size >= 2 && !parcel.text.is_null() { narrow(std::slice::from_raw_parts(parcel.text, parcel.size as usize / 2)) } else { Default::default() };
                *app.link.fault.lock().unwrap() = Some(Fault::unpack(parcel.code, text.to_string_lossy().into_owned()));
                1
            }
            system::EVENT => {
                loop {
                    let Some(event) = app.link.events.lock().unwrap().pop_front() else { break };
                    app.take(event);
                }
                0
            }
            system::COUNT => { app.link.count(w as u64, l as u64); 0 }
            0x2E0 => { // WM_DPICHANGED
                app.scale.set((w & 0xffff) as f32 / 96.0);
                app.make_font();
                let a = &*(l as *const Area);
                SetWindowPos(window, null_mut(), a.left, a.top, app.px(page::WIDTH), app.px(page::HEIGHT), 0x4 | 0x10);
                for id in [Act::Place, Act::Home] {
                    SendMessageW(app.control(id as u16), 0x30, app.font.get() as usize, 0);
                }
                app.refresh();
                0
            }
            0x10 => { app.close(); 0 }
            0x02 => { PostQuitMessage(0); 0 }
            _ => DefWindowProcW(window, message, w, l),
        }
    }
}

/// Buttons, ticks and texts show their part of the page; everything else is left to Windows.
unsafe extern "system" fn child_proc(window: Ptr, message: u32, w: usize, l: isize) -> isize {
    unsafe {
        let Some(app) = app() else { return DefWindowProcW(window, message, w, l) };
        let which = GetWindowLongPtrW(window, -21) as usize;
        let ordinary = |message, w, l| CallWindowProcW(app.ordinary.get()[which.min(2)], window, message, w, l);
        let id = GetDlgCtrlID(window) as u16;
        match message {
            0x0F if which != 1 => { app.paint(window); return 0 }
            0x14 if which != 1 => return 1,
            0x84 if which == 2 => return -1, // the mouse goes through the texts
            0x200 if app.live.get().hover != id => { // WM_MOUSEMOVE
                app.set_live(|l| l.hover = id);
                TrackMouseEvent(&mut Track { size: size_of::<Track>() as u32, flags: 2, window, time: 0 });
            }
            0x2A3 => app.set_live(|l| if l.hover == id { l.hover = 0 }),
            0x07 => app.set_live(|l| l.focus = id),
            0x08 => app.set_live(|l| if l.focus == id { l.focus = 0 }),
            0x201 => app.set_live(|l| (l.keys, l.pressed) = (false, id)),
            0x202 => app.set_live(|l| l.pressed = 0),
            _ => {}
        }
        // Windows' own look of a button must not flash under ours
        let quiet = which == 0 && matches!(message, 0x07 | 0x08 | 0x0A | 0xF1 | 0xF3);
        if quiet {
            ordinary(0xB, 0, 0);
        }
        let result = ordinary(message, w, l);
        if quiet {
            ordinary(0xB, 1, 0);
            InvalidateRect(window, null(), 0);
        }
        result
    }
}

/// Every screen in both languages, at 100 % and 150 %, as .bmp files.
#[cfg(feature = "shots")]
pub fn shots(folder: &Path) {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn PrintWindow(window: Ptr, dc: Ptr, flags: u32) -> i32;
    }
    #[link(name = "gdi32")]
    unsafe extern "system" {
        fn CreateCompatibleDC(dc: Ptr) -> Ptr;
        fn CreateDIBSection(dc: Ptr, info: *const u8, usage: u32, bits: *mut *mut u8, section: Ptr, offset: u32) -> Ptr;
        fn SelectObject(dc: Ptr, object: Ptr) -> Ptr;
    }
    let options = Options { mode: work::Mode::Ask, program: None, source: String::new() };
    for scale in [1.0f32, 1.5] {
        let app = create(options.clone(), fresh_state(false), Some(scale));
        let window = app.window.get();
        let (w, h) = (app.px(page::WIDTH), app.px(page::HEIGHT));
        unsafe {
            SetWindowPos(window, null_mut(), -4000, 0, w, h, 0x10 | 0x40);
            let header: Vec<u8> = [40i32, w, -h, 1 | 32 << 16, 0, 0, 0, 0, 0, 0].iter().flat_map(|n| n.to_le_bytes()).collect();
            let size = (w * h * 4) as usize;
            let (dc, mut bits) = (CreateCompatibleDC(null_mut()), null_mut());
            SelectObject(dc, CreateDIBSection(dc, header.as_ptr(), 0, &mut bits, null_mut(), 0));
            for (name, mut state) in crate::samples::all() {
                *app.sky.borrow_mut() = state.release.as_ref().map_or(Sky::default(), |r| Sky::new(r, &state.needed));
                for bulgarian in [true, false] {
                    state.bulgarian = bulgarian;
                    std::mem::swap(&mut *app.state.borrow_mut(), &mut state);
                    app.live.set(Live { focus: 0, keys: name == "remove", ..Live::default() });
                    app.refresh();
                    app.focus_main();
                    assert!(PrintWindow(window, dc, 2) != 0, "{name}: no picture");
                    std::mem::swap(&mut *app.state.borrow_mut(), &mut state);
                    let head = [b"BM".as_slice(), &(54 + size as u32).to_le_bytes(), &[0; 4], &54u32.to_le_bytes(), &header].concat();
                    let file = folder.join(format!("{name}-{}-{}.bmp", if bulgarian { "bg" } else { "en" }, (scale * 100.0) as i32));
                    std::fs::write(file, [head.as_slice(), std::slice::from_raw_parts(bits, size)].concat()).unwrap();
                }
            }
            APP.set(None);
            DestroyWindow(window);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[link(name = "user32")]
    unsafe extern "system" {
        fn CreateDesktopW(name: *const u16, a: *const u16, b: *const u16, flags: u32, access: u32, c: *const u16) -> Ptr;
        fn SetThreadDesktop(desktop: Ptr) -> i32;
        fn CloseDesktop(desktop: Ptr) -> i32;
        fn WindowFromPoint(point: u64) -> Ptr;
        fn GetWindowRect(window: Ptr, area: *mut Area) -> i32;
        fn IsIconic(window: Ptr) -> i32;
        fn IsWindow(window: Ptr) -> i32;
        fn GetWindow(window: Ptr, which: u32) -> Ptr;
    }

    fn rect(window: Ptr) -> [i32; 4] {
        let mut a = Area::default();
        unsafe { GetWindowRect(window, &mut a) };
        [a.left, a.top, a.right, a.bottom]
    }

    /// Every control stands where it is drawn, is alone there, and the mouse gets to it.
    fn faults(app: &App) -> Vec<String> {
        let (at, mut bad) = (rect(app.window.get()), vec![]);
        for c in app.controls.borrow().iter() {
            let (a, r) = (app.area(c.wanted.at), rect(c.window));
            let name = format!("{} «{}»", c.wanted.id, c.wanted.text);
            if r != [at[0] + a.left, at[1] + a.top, at[0] + a.right, at[1] + a.bottom] {
                bad.push(format!("{name}: not in its place, {r:?}"));
            } else if c.wanted.class != Class::Label && c.wanted.enabled {
                let hit = unsafe { WindowFromPoint(((r[0] + r[2]) / 2) as u32 as u64 | (((r[1] + r[3]) / 2) as u32 as u64) << 32) };
                if hit != c.window {
                    bad.push(format!("{name}: the mouse does not get to it"));
                }
            }
        }
        let (mut child, mut there) = (unsafe { GetWindow(app.window.get(), 5) }, 0);
        while !child.is_null() {
            there += 1;
            child = unsafe { GetWindow(child, 2) };
        }
        if there != app.controls.borrow().len() {
            bad.push(format!("{there} windows for {} controls", app.controls.borrow().len()));
        }
        bad
    }

    /// With the mouse, in the middle of where it is drawn.
    fn click(app: &App, act: Act) {
        let at = app.page.borrow().wanted.iter().find(|w| w.id == act as u16).map(|w| app.area(w.at)).unwrap();
        let (own, x, y) = (rect(app.window.get()), (at.left + at.right) / 2, (at.top + at.bottom) / 2);
        unsafe {
            let hit = WindowFromPoint((own[0] + x) as u32 as u64 | ((own[1] + y) as u32 as u64) << 32);
            let r = rect(hit);
            let point = ((own[0] + x - r[0]) | (own[1] + y - r[1]) << 16) as isize;
            for message in [0x200, 0x201, 0x202] { // move, down, up: the work goes on while the finger is down
                SendMessageW(hit, message, usize::from(message == 0x201), point);
                if message != 0x202 {
                    app.refresh();
                }
            }
        }
    }

    fn open(state: &State, bulgarian: bool, scale: f32) -> &'static App {
        APP.set(None);
        let app = create(Options { mode: work::Mode::Ask, program: None, source: String::new() }, fresh_state(false), Some(scale));
        unsafe {
            DwmSetWindowAttribute(app.window.get(), 3, &1, 4); // without the slow going down and up
            ShowWindow(app.window.get(), 5);
        }
        app.refresh();
        show(app, state, bulgarian);
        app
    }
    fn show(app: &App, state: &State, bulgarian: bool) {
        *app.state.borrow_mut() = State { bulgarian, ..state.clone() };
        app.refresh();
        app.lay(); // as while something is counted
    }

    /// In a thread and on a desktop of its own, that nobody sees: Windows waits two seconds before it gives a second window there the focus.
    fn unseen<T: Send + 'static>(work: impl FnOnce() -> T + Send + 'static) -> T {
        thread::spawn(|| unsafe {
            let name = format!("AstroArchive-{:?}", thread::current().id());
            let desktop = CreateDesktopW(wide(name).as_ptr(), null(), null(), 0, 0x1000_0000, null());
            assert!(!desktop.is_null() && SetThreadDesktop(desktop) != 0, "no desktop");
            let result = work();
            CloseDesktop(desktop);
            result
        }).join().unwrap()
    }

    /// One window goes through all the screens, as it does in the hands of a person.
    fn through_all(scale: f32) -> Vec<String> {
        let (samples, mut bad) = (crate::samples::all(), vec![]);
        let app = open(&samples[0].1, true, scale);
        let window = app.window.get();
        for (name, state) in &samples {
            for bulgarian in [true, false] {
                show(app, state, bulgarian);
                let mut say = |what: &str, found: Vec<String>| bad.extend(found.into_iter().map(|f| format!("{name} {scale} {what}: {f}")));
                say("", faults(app));
                let before = rect(window);
                let mut down_and_up = |what: &str, down: &dyn Fn(), up: &dyn Fn()| {
                    down();
                    let is_down = unsafe { IsIconic(window) } != 0;
                    app.lay(); // the work goes on meanwhile
                    up();
                    let is_up = unsafe { IsIconic(window) } == 0 && rect(window) == before;
                    say(what, if is_down && is_up { faults(app) } else { vec![format!("down {is_down}, up {is_up}, {:?}", rect(window))] });
                };
                down_and_up("its button", &|| click(app, Act::Minimise), &|| unsafe { ShowWindow(window, 9); });
                down_and_up("the taskbar", &|| unsafe { SendMessageW(window, 0x112, 0xF020, 0); }, &|| unsafe { SendMessageW(window, 0x112, 0xF120, 0); }); // WM_SYSCOMMAND
                click(app, Act::Language);
                say("language", if app.state.borrow().bulgarian == bulgarian { vec!["nothing happens".into()] } else { faults(app) });
            }
        }
        unsafe { DestroyWindow(window) };
        bad
    }

    #[test]
    fn every_button_answers_the_mouse_on_every_screen() {
        let bad = [1.0, 1.25, 1.5, 2.0].map(|scale| unseen(move || through_all(scale))).concat();
        assert!(bad.is_empty(), "{} faults:\n{}", bad.len(), bad.join("\n"));
    }

    /// Only what would disturb the comparing of the files waits for it.
    #[test]
    fn goes_down_and_closes_while_it_compares() {
        let bad = unseen(|| {
            let (_, state) = crate::samples::all().into_iter().find(|s| s.0 == "latest").unwrap();
            let app = open(&state, true, 1.0);
            let (window, mut bad) = (app.window.get(), vec![]);
            app.busy.set(true);
            click(app, Act::Minimise);
            if unsafe { IsIconic(window) } == 0 {
                bad.push("it does not go down");
            }
            unsafe { ShowWindow(window, 9) };
            click(app, Act::AskRemove);
            if app.state.borrow().screen == Screen::Remove {
                bad.push("it goes on to the removal");
            }
            click(app, Act::Close);
            if unsafe { IsWindow(window) } != 0 {
                bad.push("it does not close");
            }
            bad
        });
        assert!(bad.is_empty(), "{bad:?}");
    }

    #[test]
    fn closes_from_every_screen() {
        let mut bad = vec![];
        for n in 0..crate::samples::all().len() {
            for how in ["the cross", "the lower button", "the taskbar"] {
                bad.extend(unseen(move || {
                    let (name, state) = &crate::samples::all()[n];
                    let app = open(state, true, 1.0);
                    let window = app.window.get();
                    let work = match state.screen { Screen::Working(kind) if state.placing => Some(kind), _ => None };
                    match how {
                        "the cross" => click(app, Act::Close),
                        "the taskbar" => unsafe { SendMessageW(window, 0x10, 0, 0); }, // WM_CLOSE
                        _ if app.control(Act::Leave as u16).is_null() => return None, // it has Stop there, or nothing
                        _ => click(app, Act::Leave),
                    }
                    let there = || unsafe { IsWindow(window) } != 0;
                    if let Some(kind) = work { // it goes down at once, and closes when the files are in place
                        if !there() || unsafe { IsIconic(window) } == 0 {
                            return Some(format!("{name}: {how}: no answer"));
                        }
                        app.take(Event::Finished(kind, Err(Fault::Full)));
                        if !there() || unsafe { IsIconic(window) } != 0 || !faults(app).is_empty() {
                            return Some(format!("{name}: {how}: the fault is not shown"));
                        }
                        *app.state.borrow_mut() = state.clone();
                        app.close();
                        app.take(Event::Finished(kind, Ok(())));
                    }
                    there().then(|| format!("{name}: {how} does not close it"))
                }));
            }
        }
        assert!(bad.is_empty(), "{} faults:\n{}", bad.len(), bad.join("\n"));
    }
}
