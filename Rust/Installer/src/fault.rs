//! What can go wrong, in words a person can act on.
use std::{fmt, io, path::Path};

#[derive(Debug, Clone, PartialEq)]
pub enum Fault {
    Stopped,
    Offline,
    Server(u32),
    /// What came is not what the signed description says.
    Damaged(String),
    /// A file is held by another program.
    Busy(String),
    Full,
    /// No right to write there.
    Denied(String),
    /// A link inside the program's folder: nothing is written through it.
    Linked(String),
    /// There is no release this installer can read.
    Nothing,
    Other(String),
}

impl Fault {
    pub fn file(error: &io::Error, path: &Path) -> Fault {
        let name = path.display().to_string();
        match error.raw_os_error() {
            Some(32 | 33 | 1224) => Fault::Busy(name), // sharing or lock violation, a mapped file
            Some(39 | 112) => Fault::Full,
            Some(5 | 19) => Fault::Denied(name),
            _ => Fault::Other(format!("{name}: {error}")),
        }
    }
}

/// The way from the process with an administrator's rights to the window: a number and a name.
impl Fault {
    pub fn pack(&self) -> (usize, &str) {
        match self {
            Fault::Stopped => (1, ""),
            Fault::Offline => (2, ""),
            Fault::Server(code) => (1000 + *code as usize, ""),
            Fault::Damaged(name) => (3, name),
            Fault::Busy(name) => (4, name),
            Fault::Full => (5, ""),
            Fault::Denied(name) => (6, name),
            Fault::Linked(name) => (7, name),
            Fault::Nothing => (8, ""),
            Fault::Other(text) => (9, text),
        }
    }
    pub fn unpack(code: usize, name: String) -> Fault {
        match code {
            1 => Fault::Stopped,
            2 => Fault::Offline,
            3 => Fault::Damaged(name),
            4 => Fault::Busy(name),
            5 => Fault::Full,
            6 => Fault::Denied(name),
            7 => Fault::Linked(name),
            8 => Fault::Nothing,
            1000.. => Fault::Server(code as u32 - 1000),
            _ => Fault::Other(name),
        }
    }
}

impl fmt::Display for Fault {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "{self:?}")
    }
}

/// `io::Result` with the path it is about.
pub trait At<T> {
    fn at(self, path: &Path) -> Result<T, Fault>;
}
impl<T> At<T> for io::Result<T> {
    fn at(self, path: &Path) -> Result<T, Fault> {
        self.map_err(|e| Fault::file(&e, path))
    }
}
