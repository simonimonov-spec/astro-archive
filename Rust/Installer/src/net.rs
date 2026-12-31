//! HTTPS by Windows itself (WinHTTP): its certificates and its proxy settings.
use crate::{fault::Fault, sys::{Ptr, wide}, system32};
use std::{ptr::{null, null_mut}, sync::atomic::{AtomicBool, Ordering::Relaxed}};

system32! { "winhttp.dll":
    fn WinHttpOpen(agent: *const u16, access: u32, proxy: *const u16, bypass: *const u16, flags: u32) -> Ptr;
    fn WinHttpSetTimeouts(session: Ptr, resolve: i32, connect: i32, send: i32, receive: i32) -> i32;
    fn WinHttpConnect(session: Ptr, host: *const u16, port: u16, zero: u32) -> Ptr;
    fn WinHttpOpenRequest(host: Ptr, verb: *const u16, path: *const u16, version: *const u16, referrer: *const u16, accept: *const *const u16, flags: u32) -> Ptr;
    fn WinHttpSendRequest(request: Ptr, headers: *const u16, length: u32, body: Ptr, size: u32, total: u32, context: usize) -> i32;
    fn WinHttpReceiveResponse(request: Ptr, zero: Ptr) -> i32;
    fn WinHttpQueryHeaders(request: Ptr, what: u32, name: *const u16, to: Ptr, size: *mut u32, index: *mut u32) -> i32;
    fn WinHttpQueryOption(request: Ptr, what: u32, to: Ptr, size: *mut u32) -> i32;
    fn WinHttpReadData(request: Ptr, to: Ptr, size: u32, read: *mut u32) -> i32;
    fn WinHttpCloseHandle(handle: Ptr) -> i32;
}

struct Handle(Ptr);
impl Handle {
    fn new(raw: Ptr) -> Result<Handle, Fault> {
        if raw.is_null() { Err(Fault::Offline) } else { Ok(Handle(raw)) }
    }
}
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe { WinHttpCloseHandle(self.0) };
    }
}

pub struct Session(Handle);
unsafe impl Send for Session {}
unsafe impl Sync for Session {} // WinHTTP sessions may be used by several threads

impl Session {
    pub fn new() -> Result<Session, Fault> {
        unsafe {
            let session = Handle::new(WinHttpOpen(wide("AstroArchiveSetup").as_ptr(), 4, null(), null(), 0))?; // the proxy of Windows
            WinHttpSetTimeouts(session.0, 10_000, 15_000, 30_000, 30_000);
            Ok(Session(session))
        }
    }

    /// Reads `url`, or its bytes from..to, piece by piece. Gives the address that answered, after redirects.
    pub fn get(&self, url: &str, range: Option<(u64, u64)>, stop: &AtomicBool, take: &mut dyn FnMut(&[u8]) -> Result<(), Fault>) -> Result<String, Fault> {
        let wrong = || Fault::Other(format!("address: {url}"));
        let (secure, rest) = match url.split_once("://").ok_or_else(wrong)? {
            ("https", rest) => (true, rest),
            ("http", rest) if crate::release::TEST_BUILD || cfg!(test) => (false, rest),
            _ => return Err(wrong()),
        };
        let (host, path) = rest.split_at(rest.find('/').ok_or_else(wrong)?);
        let (host, port) = match host.split_once(':') {
            Some((host, port)) => (host, port.parse().map_err(|_| wrong())?),
            None => (host, if secure { 443 } else { 80 }),
        };
        unsafe {
            let host = Handle::new(WinHttpConnect(self.0.0, wide(host).as_ptr(), port, 0))?;
            let request = Handle::new(WinHttpOpenRequest(host.0, wide("GET").as_ptr(), wide(path).as_ptr(), null(), null(), null(),
                if secure { 0x0080_0000 } else { 0 } | 0x100))?; // WINHTTP_FLAG_SECURE, WINHTTP_FLAG_REFRESH
            let header = wide(range.map(|(from, to)| format!("Range: bytes={from}-{}", to - 1)).unwrap_or_default());
            if WinHttpSendRequest(request.0, if range.is_some() { header.as_ptr() } else { null() }, if range.is_some() { u32::MAX } else { 0 }, null_mut(), 0, 0, 0) == 0
                || WinHttpReceiveResponse(request.0, null_mut()) == 0 {
                return Err(Fault::Offline);
            }
            let number = |what: u32| {
                let (mut value, mut size) = (0u32, 4u32);
                (WinHttpQueryHeaders(request.0, what | 0x2000_0000, null(), (&raw mut value).cast(), &mut size, null_mut()) != 0).then_some(value)
            };
            let (status, mut left) = (number(19).unwrap_or(0), number(5)); // the status, the length
            if status != if range.is_some() { 206 } else { 200 } {
                return Err(Fault::Server(status));
            }
            let mut buffer = vec![0u8; 256 << 10];
            loop {
                if stop.load(Relaxed) {
                    return Err(Fault::Stopped);
                }
                let mut read = 0;
                if WinHttpReadData(request.0, buffer.as_mut_ptr().cast(), buffer.len() as u32, &mut read) == 0 {
                    return Err(Fault::Offline);
                }
                if read == 0 {
                    break;
                }
                left = left.map(|l| l.saturating_sub(read));
                take(&buffer[..read as usize])?;
            }
            if left.is_some_and(|l| l > 0) {
                return Err(Fault::Offline); // WinHTTP does not always report a connection that broke
            }
            let (mut answered, mut size) = ([0u16; 4096], 8192u32);
            let known = WinHttpQueryOption(request.0, 34, answered.as_mut_ptr().cast(), &mut size) != 0; // WINHTTP_OPTION_URL
            Ok(if known { crate::sys::narrow(&answered).to_string_lossy().into_owned() } else { url.to_owned() })
        }
    }

    pub fn read(&self, url: &str, largest: usize, stop: &AtomicBool) -> Result<Vec<u8>, Fault> {
        let mut all = vec![];
        self.get(url, None, stop, &mut |part| {
            all.extend_from_slice(part);
            if all.len() > largest { Err(Fault::Damaged(url.to_owned())) } else { Ok(()) }
        })?;
        Ok(all)
    }
}
