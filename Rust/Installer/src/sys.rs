//! The few Windows functions the installer uses. Only libraries that Windows itself always takes from
//! System32 are linked; the rest are loaded from there by name, so a file planted beside the
//! downloaded installer is never run.
#![allow(non_snake_case, clippy::too_many_arguments, clippy::missing_safety_doc)]
use std::ffi::{CStr, OsStr, OsString, c_void};
use std::os::windows::ffi::{OsStrExt, OsStringExt};

pub type Ptr = *mut c_void;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn LoadLibraryExW(name: *const u16, file: Ptr, flags: u32) -> Ptr;
    fn GetProcAddress(module: Ptr, name: *const i8) -> Ptr;
}

pub fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain([0]).collect()
}

/// The text up to the closing zero.
pub fn narrow(text: &[u16]) -> OsString {
    OsString::from_wide(&text[..text.iter().position(|&c| c == 0).unwrap_or(text.len())])
}

pub fn find(library: &str, name: &CStr) -> usize {
    unsafe {
        let module = LoadLibraryExW(wide(library).as_ptr(), std::ptr::null_mut(), 0x800); // LOAD_LIBRARY_SEARCH_SYSTEM32
        if module.is_null() { 0 } else { GetProcAddress(module, name.as_ptr().cast()) as usize }
    }
}

/// Functions of a library in System32, looked up at the first call.
#[macro_export]
macro_rules! system32 {
    ($library:literal: $(fn $name:ident($($arg:ident: $kind:ty),* $(,)?) -> $back:ty;)*) => { $(
        pub unsafe fn $name($($arg: $kind),*) -> $back {
            static AT: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
            let at = *AT.get_or_init(|| $crate::sys::find($library,
                std::ffi::CStr::from_bytes_with_nul(concat!(stringify!($name), "\0").as_bytes()).unwrap()));
            assert!(at != 0, concat!($library, ": ", stringify!($name)));
            unsafe { std::mem::transmute::<usize, unsafe extern "system" fn($($kind),*) -> $back>(at)($($arg),*) }
        }
    )* };
}

/// Calls method `$n` of a COM object, counted from zero as in the Windows headers.
#[macro_export]
macro_rules! com {
    ($object:expr, $n:literal, ($($kind:ty),*) -> $back:ty $(, $arg:expr)* $(,)?) => {{
        let object: $crate::sys::Ptr = $object;
        let method: unsafe extern "system" fn($crate::sys::Ptr $(, $kind)*) -> $back =
            unsafe { std::mem::transmute(*(*object.cast::<*const usize>()).add($n)) };
        unsafe { method(object $(, $arg)*) }
    }};
}

/// Holds one reference to a COM object.
pub struct Com(pub Ptr);
impl Drop for Com {
    fn drop(&mut self) {
        if !self.0.is_null() {
            com!(self.0, 2, () -> u32); // Release
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Guid(pub u32, pub u16, pub u16, pub [u8; 8]);
impl Guid {
    /// "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    pub const fn new(text: &str) -> Guid {
        let (t, mut n, mut value) = (text.as_bytes(), 0, 0u128);
        while n < t.len() {
            if t[n] != b'-' {
                value = value << 4 | (match t[n] { c @ b'0'..=b'9' => c - b'0', c => (c | 32) - b'a' + 10 }) as u128;
            }
            n += 1;
        }
        Guid((value >> 96) as u32, (value >> 80) as u16, (value >> 64) as u16, (value as u64).to_be_bytes())
    }
}

#[link(name = "ole32")]
unsafe extern "system" {
    fn CoInitializeEx(reserved: Ptr, kind: u32) -> i32;
    fn CoCreateInstance(class: *const Guid, outer: Ptr, context: u32, id: *const Guid, object: *mut Ptr) -> i32;
    pub fn CoTaskMemFree(memory: Ptr);
}

/// Once in every thread that uses COM.
pub fn start_com() {
    unsafe { CoInitializeEx(std::ptr::null_mut(), 2) };
}

pub fn create(class: &str, id: &str) -> Option<Com> {
    let mut object = std::ptr::null_mut();
    let done = unsafe { CoCreateInstance(&Guid::new(class), std::ptr::null_mut(), 1, &Guid::new(id), &mut object) };
    (done >= 0 && !object.is_null()).then_some(Com(object))
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn SetDefaultDllDirectories(flags: u32) -> i32;
    fn SetErrorMode(mode: u32) -> u32;
    fn CreateMutexW(security: Ptr, own: i32, name: *const u16) -> Ptr;
    fn GetLastError() -> u32;
}
#[link(name = "user32")]
unsafe extern "system" {
    fn FindWindowW(class: *const u16, name: *const u16) -> Ptr;
    fn ShowWindow(window: Ptr, how: i32) -> i32;
    fn SetForegroundWindow(window: Ptr) -> i32;
    fn MessageBoxW(window: Ptr, text: *const u16, title: *const u16, kind: u32) -> i32;
}

/// Libraries only from System32; no questions about an empty disk drive.
pub fn be_careful() {
    unsafe {
        SetDefaultDllDirectories(0x800);
        SetErrorMode(1);
    }
}

/// A defect must not end in silence.
pub fn complain(text: &str) {
    unsafe { MessageBoxW(std::ptr::null_mut(), wide(text).as_ptr(), wide("Astro Archive").as_ptr(), 0x10) };
}

/// One installer at a time; `show` brings the open one forward.
pub fn already_open(show: bool) -> bool {
    unsafe {
        let test = crate::system::test("ASTRO_SETUP_PLACES").unwrap_or_default().to_string_lossy().replace('\\', "/");
        CreateMutexW(std::ptr::null_mut(), 0, wide(format!("AstroArchiveSetup{test}")).as_ptr()); // held until the end
        if GetLastError() != 183 {
            return false;
        }
        let window = FindWindowW(wide("AstroArchiveSetup").as_ptr(), std::ptr::null());
        if show && !window.is_null() {
            ShowWindow(window, 9);
            SetForegroundWindow(window);
        }
        !show || !window.is_null() // a silent check has no window and is no obstacle
    }
}
