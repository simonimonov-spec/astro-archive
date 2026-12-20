//! Жизнен цикъл на основната сесия в заредената Core.dll.
//! Прозорците на един App споделят сесията. Номерът ѝ не се записва на диск.

use std::fs::{File, OpenOptions};
use std::io::{self, Read, Seek, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

/// Двоичен договор на ядрото. Python го проверява преди създаване на сесия.
pub(crate) const CORE_ABI: u32 = 1;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    Stopped,
    Running,
    Closing,
    Restarting,
}

pub(crate) static APPLICATION: Mutex<Application> = Mutex::new(Application::EMPTY);

pub(crate) struct Application {
    last_id: u64,
    phase: Phase,
    catalog: Option<(PathBuf, File)>,
}

// Windows освобождава файловия дескриптор дори при срив. Ненулевият номер
// остава за проверка при следващия старт. Само заключването доказва заетост.
fn write_owner(file: &mut File, pid: u32, creating: bool) -> io::Result<()> {
    let mut record = *b"AA2D\0\0\0\0";
    if creating {
        record[3] = b'N';
    }
    record[4..].copy_from_slice(&pid.to_le_bytes());
    file.rewind()?;
    file.write_all(&record)?;
    file.sync_all()
}

impl Application {
    const EMPTY: Self = Self {
        last_id: 0,
        phase: Phase::Stopped,
        catalog: None,
    };

    /// 0 — чисто затваряне, 1 — прекъсване, 2 — първо пускане.
    /// Отрицателна стойност е PID на работещия процес или -1 при неизвестен PID.
    pub(crate) fn claim_catalog(&mut self, id: u64, folder: &Path) -> io::Result<i64> {
        if !self.is_running(id) || self.catalog.is_some() || !folder.is_absolute() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let path = folder.join(".astro-beta2.session");
        const FILE_SHARE_READ: u32 = 1;
        const FILE_FLAG_OPEN_REPARSE_POINT: u32 = 0x00200000;
        let mut file = match OpenOptions::new()
            .read(true).write(true).create(true).truncate(false)
            .share_mode(FILE_SHARE_READ).custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
            .open(&path)
        {
            Ok(file) => file,
            Err(error) if error.raw_os_error() == Some(32) => {
                let mut bytes = [0; 8];
                let pid = File::open(path).and_then(|mut f| f.read_exact(&mut bytes))
                    .map(|_| u32::from_le_bytes([bytes[4], bytes[5], bytes[6], bytes[7]]))
                    .unwrap_or(0);
                return Ok(-i64::from(pid.max(1)));
            }
            Err(error) => return Err(error),
        };
        let meta = file.metadata()?;
        if !meta.is_file() {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let missing = !folder.join("catalog.sqlite3").try_exists()?;
        let state = match meta.len() {
            0 => 2,
            8 => {
                let mut bytes = [0; 8];
                file.read_exact(&mut bytes)?;
                match &bytes[..4] {
                    b"AA2N" if missing => 2,
                    b"AA2D" | b"AA2N" => i64::from(bytes[4..] != [0; 4]),
                    _ => return Err(io::ErrorKind::InvalidData.into()),
                }
            }
            _ => return Err(io::ErrorKind::InvalidData.into()),
        };
        write_owner(&mut file, std::process::id(), state == 2 && missing)?;
        self.catalog = Some((folder.to_owned(), file));
        Ok(state)
    }

    pub(crate) fn allows_profile(&self, folder: &Path) -> bool {
        match &self.catalog {
            Some((locked, _)) => locked == folder,
            None => self.phase == Phase::Stopped,
        }
    }

    /// Записва чист изход само след спирането на всички услуги.
    pub(crate) fn mark_clean(&mut self, id: u64) -> bool {
        self.last_id == id && self.catalog.as_mut().is_some_and(|(_, f)| write_owner(f, 0, false).is_ok())
    }

    /// Отказва второ стартиране, докато текущата сесия работи.
    pub(crate) fn start(&mut self) -> Option<u64> {
        if self.phase != Phase::Stopped {
            return None;
        }
        // Не използваме повторно стар номер дори при препълване.
        self.last_id = self.last_id.checked_add(1)?;
        self.phase = Phase::Running;
        Some(self.last_id)
    }

    pub(crate) fn is_running(&self, id: u64) -> bool {
        self.phase == Phase::Running && self.last_id == id
    }

    /// След проверката за активна работа първата заявка определя вида на изхода.
    /// Сесията остава заета до освобождаване на ресурсите и извикване на stop.
    pub(crate) fn begin_exit(&mut self, id: u64, restart: bool) -> bool {
        if !self.is_running(id) {
            return false;
        }
        self.phase = if restart { Phase::Restarting } else { Phase::Closing };
        true
    }

    pub(crate) fn restart_requested(&self, id: u64) -> bool {
        self.last_id == id && self.phase == Phase::Restarting
    }

    /// Закъсняла команда от предишна сесия не засяга новата.
    pub(crate) fn stop(&mut self, id: u64) -> bool {
        if self.last_id != id || self.phase == Phase::Stopped {
            return false;
        }
        self.catalog = None;
        self.phase = Phase::Stopped;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalog_lock_survives_until_stop_and_records_interruption() {
        let folder = std::env::temp_dir().join(format!("astro-test-{}", std::process::id()));
        std::fs::create_dir(&folder).unwrap();
        let mut a = Application::EMPTY;
        let mut b = Application::EMPTY;
        let first = a.start().unwrap();
        let second = b.start().unwrap();
        assert_eq!(a.claim_catalog(first, &folder).unwrap(), 2);
        assert!(a.stop(first)); // Прекъсване преди първата база.
        assert_eq!(b.claim_catalog(second, &folder).unwrap(), 2);
        let db = folder.join("catalog.sqlite3");
        File::create_new(&db).unwrap();
        let next = a.start().unwrap();
        assert_eq!(a.claim_catalog(next, &folder).unwrap(), -i64::from(std::process::id()));
        assert!(b.stop(second)); // Прекъсване при съществуваща база.
        assert_eq!(a.claim_catalog(next, &folder).unwrap(), 1);
        assert!(!a.mark_clean(first));
        assert!(a.mark_clean(next));
        assert!(a.stop(next));
        let last = b.start().unwrap();
        assert_eq!(b.claim_catalog(last, &folder).unwrap(), 0);
        assert!(b.stop(last));
        std::fs::remove_file(db).unwrap();
        std::fs::remove_file(folder.join(".astro-beta2.session")).unwrap();
        std::fs::remove_dir(folder).unwrap();
    }

    #[test]
    fn only_the_current_session_can_stop() {
        let mut app = Application::EMPTY;
        assert!(!app.is_running(0));
        let first = app.start().unwrap();
        assert_eq!(app.start(), None);
        assert!(!app.stop(0));
        assert!(app.stop(first));
        assert!(!app.stop(first));

        let second = app.start().unwrap();
        assert_ne!(first, second);
        assert!(!app.stop(first));
        assert!(app.is_running(second));
        assert!(app.stop(second));
    }

    #[test]
    fn exit_reserves_session_until_cleanup_finishes() {
        let mut app = Application::EMPTY;
        for restart in [true, false] {
            let id = app.start().unwrap();
            assert!(!app.begin_exit(id - 1, restart));
            assert!(app.begin_exit(id, restart));
            assert!(!app.is_running(id));
            assert!(!app.begin_exit(id, !restart));
            assert_eq!(app.restart_requested(id), restart);
            assert!(!app.restart_requested(id - 1));
            assert_eq!(app.start(), None);
            assert!(app.stop(id));
            assert!(!app.restart_requested(id));
        }
    }

    #[test]
    fn exhausted_ids_stay_inactive() {
        let mut app = Application { last_id: u64::MAX, ..Application::EMPTY };
        assert_eq!(app.start(), None);
        assert!(!app.is_running(u64::MAX));
    }
}
