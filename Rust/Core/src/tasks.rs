//! Разпределяне на общия бюджет на фоновите задачи.
//! Python пази самите операции и подава първата чакаща от всеки вид и приоритет.

/// Журналът е вход от диска. Никога не изпълняваме име на команда от него.
/// 0 — ръчна проверка, 1 — индекс, 2 — пълна проверка, 3 — измерване от кеша и файловете.
pub(crate) fn recovery_kind(bytes: &[u8]) -> u8 {
    let Ok(value) = serde_json::from_slice::<serde_json::Value>(bytes) else { return 0 };
    if value["version"] != 1 || !value["source"].as_str().is_some_and(|s| {
        s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
    }) {
        return 0;
    }
    let valid_id = |id: &serde_json::Value| {
        id.as_str().is_some_and(|s| !s.is_empty() && s.len() <= 256 && !s.contains('\0'))
    };
    match value["kind"].as_str() {
        Some("index") if valid_id(&value["archive"]) => match value["verify"].as_bool() {
            Some(false) => 1,
            Some(true) => 2,
            None => 0,
        },
        Some("frames") if value["ids"].as_array().is_some_and(|ids| {
            !ids.is_empty() && ids.iter().all(valid_id)
        }) => 3,
        _ => 0,
    }
}

#[test]
fn recovery_requires_known_version_operation_and_source() {
    let mut row = serde_json::json!({"version":1,"kind":"index","archive":"a",
                                    "verify":false,"source":"a".repeat(64)});
    let check = |v: &serde_json::Value| recovery_kind(v.to_string().as_bytes());
    assert_eq!(check(&row), 1);
    row["verify"] = true.into();
    assert_eq!(check(&row), 2);
    row["kind"] = "delete".into();
    assert_eq!(check(&row), 0);
    row["kind"] = "frames".into();
    row["ids"] = serde_json::json!(["one"]);
    assert_eq!(check(&row), 3);
    row["version"] = 2.into();
    assert_eq!(check(&row), 0);
    assert_eq!(recovery_kind(b"{"), 0);
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub(crate) struct Resources {
    pub workers: u32,
    pub memory_mb: u32,
    pub used_workers: u32,
    pub used_mb: u32,
    pub archive_busy: u32,
    pub system_cpu: u32,
    pub available_mb: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub(crate) struct Request {
    pub priority: u32, // 0 фон, 1 обикновена, 2 важна
    pub kind: u32,     // 0 обща, 1 архив, 2 анализ, 3 инструмент
    pub waited_ms: u32,
}

#[repr(C)]
#[derive(Debug, PartialEq)]
pub(crate) struct Grant {
    pub index: u32,
    pub workers: u32,
    pub memory_mb: u32,
}

const ARCHIVE: u32 = 1;
const ANALYSIS: u32 = 2;
const TOOL: u32 = 3;
const PROMOTE_MS: u32 = 30_000;

impl Resources {
    fn grant(&self, index: usize, kind: u32) -> Option<Grant> {
        let free = self.workers.saturating_sub(self.used_workers);
        // Оставяме до 512 MiB от свободната памет за Windows и интерфейса.
        let reserve = (self.available_mb / 4).min(512);
        let physical = (self.available_mb - reserve).max(1);
        let budget = self.memory_mb.min(physical);
        let memory = budget.saturating_sub(self.used_mb);
        if free == 0 || memory == 0 || (kind == ARCHIVE && self.archive_busy != 0) {
            return None;
        }
        // При натоварване не добавяме конкурентна работа. Първата задача
        // може да напредва с една нишка, без да чака ново системно измерване.
        let pressure = self.system_cpu >= 90 || self.available_mb < 512;
        if pressure && self.used_workers > 0 {
            return None;
        }
        // Анализът оразмерява процесите според пикселите на най-големия кадър.
        // Дава му се целият бюджет, без конкуриращи се фонови операции.
        if kind == ANALYSIS && self.used_workers != 0 {
            return None;
        }
        let requested = match kind {
            ARCHIVE => self.workers.div_ceil(2).min(8),
            ANALYSIS => self.workers,
            _ => 1,
        };
        // Резервираме тавана. Реалната ширина се преизчислява между партидите,
        // така че след спад на натоварването да можем да се върнем към него.
        let workers = requested.min(free);
        let memory_mb = match kind {
            ANALYSIS => budget,
            TOOL => budget.min(256),
            ARCHIVE => budget.min(64),
            _ => budget.min(32),
        };
        if memory_mb > memory {
            return None;
        }
        Some(Grant { index: index as u32, workers, memory_mb })
    }
}

/// Вид на устройството и моментен брой чакащи операции според Windows.
/// 0 — неизвестно, 1 — HDD, 2 — SSD, 3 — NVMe. u32::MAX означава липса на измерване.
#[repr(C)]
#[derive(Clone, Copy)]
pub(crate) struct Disk {
    pub kind: u32,
    pub depth: u32,
}

pub(crate) fn disk_sample(letter: u8) -> Disk {
    use std::fs::OpenOptions;
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn DeviceIoControl(handle: *mut c_void, code: u32, input: *mut c_void, size: u32,
            output: *mut c_void, capacity: u32, returned: *mut u32, overlapped: *mut c_void) -> i32;
        fn GetDriveTypeW(root: *const u16) -> u32;
    }
    let unknown = Disk { kind: 0, depth: u32::MAX };
    if !letter.is_ascii_alphabetic() {
        return unknown;
    }
    let root = [letter as u16, 58, 92, 0];
    // SAFETY: root е локален нулево завършен UTF-16 път.
    if unsafe { GetDriveTypeW(root.as_ptr()) } != 3 {
        return unknown;
    }
    let path = format!(r"\\.\{}:", letter as char);
    let Ok(volume) = OpenOptions::new().access_mode(0).share_mode(3).open(path) else {
        return unknown;
    };
    const QUERY: u32 = 0x002d1400; // IOCTL_STORAGE_QUERY_PROPERTY
    const PERFORMANCE: u32 = 0x00070020; // IOCTL_DISK_PERFORMANCE
    let query = |code: u32, property: u32, offset: usize| {
        let mut input = [property, 0, 0];
        let mut buffer = [0u32; 256];
        let mut returned = 0;
        let (ptr, len) = if code == QUERY {
            (input.as_mut_ptr().cast(), 12)
        } else {
            (std::ptr::null_mut(), 0)
        };
        // SAFETY: Синхронно извикване с отворен дескриптор и буфери с точните размери.
        let ok = unsafe { DeviceIoControl(volume.as_raw_handle(), code, ptr, len,
            buffer.as_mut_ptr().cast(), 1024, &mut returned, std::ptr::null_mut()) };
        (ok != 0 && returned as usize >= offset + 4).then(|| buffer[offset / 4])
    };
    let kind = match query(QUERY, 0, 28) { // STORAGE_DEVICE_DESCRIPTOR.BusType
        Some(17) => 3,
        _ => match query(QUERY, 7, 8).map(|v| v & 255) { // IncursSeekPenalty
            Some(1) => 1,
            Some(0) => 2,
            _ => 0,
        },
    };
    Disk { kind, depth: query(PERFORMANCE, 0, 48).unwrap_or(u32::MAX) }
}

/// Променяме броя на новите заявки. Започнатите четения приключват нормално.
pub(crate) fn parallelism(limit: u32, cpu: u32, available_mb: u32, disk: Disk) -> u32 {
    let (width, busy) = match disk.kind {
        1 => (1, 1),
        2 => (4, 4),
        3 => (8, 8),
        4 => (limit, u32::MAX), // изчисление без четене
        _ => (2, 2),
    };
    let mut count = limit.min(width).max(1);
    if cpu >= 90 || available_mb < 512 {
        return 1;
    }
    if cpu >= 75 || available_mb < 1024 {
        count = count.div_ceil(2);
    }
    if disk.depth != u32::MAX && disk.depth >= busy {
        count = count.div_ceil(2);
    }
    count
}

/// Оценка от 32 байта на пиксел за работните масиви при измерване.
/// Нула означава, че няма място дори за един кадър.
pub(crate) fn analysis_workers(workers: u32, memory_mb: u32, pixels: u64) -> u32 {
    let bytes = pixels.saturating_mul(32).max(1);
    let fits = (u64::from(memory_mb) << 20) / bytes;
    fits.min(u64::from(workers)) as u32
}

/// Входът е в ред на подаване. Равният приоритет запазва този ред.
/// След минута най-старата заявка изчаква нужните ресурси без изпреварване.
pub(crate) fn select(resources: Resources, queue: &[Request]) -> Option<Grant> {
    let mut best = None;
    let mut best_rank = 0;
    for (index, task) in queue.iter().enumerate() {
        let rank = (task.priority + task.waited_ms / PROMOTE_MS).min(2);
        if best.is_some() && rank <= best_rank {
            continue;
        }
        let grant = resources.grant(index, task.kind);
        if task.waited_ms >= 2 * PROMOTE_MS {
            return grant;
        }
        if grant.is_some() {
            best_rank = rank;
            best = grant;
        }
    }
    best
}

#[cfg(test)]
mod tests {
    use super::*;

    fn available() -> Resources {
        Resources { workers: 8, memory_mb: 1024, available_mb: 4096, ..Resources::default() }
    }

    fn request(kind: u32, priority: u32, waited_ms: u32) -> Request {
        Request { kind, priority, waited_ms }
    }

    #[test]
    fn priority_fifo_and_waiting() {
        let mut queue = [request(0, 0, 0), request(0, 2, 0), request(0, 2, 0)];
        assert_eq!(select(available(), &queue).unwrap().index, 1);
        queue[0].waited_ms = 60_000;
        assert_eq!(select(available(), &queue).unwrap().index, 0);
    }

    #[test]
    fn archive_serializes_without_blocking_light_tasks() {
        let mut r = available();
        r.archive_busy = 1;
        r.used_workers = 4;
        r.used_mb = 64;
        let mut q = [request(ARCHIVE, 2, 0), request(0, 1, 0)];
        assert_eq!(select(r, &q).unwrap().index, 1);
        q[0].waited_ms = 60_000;
        assert_eq!(select(r, &q), None);
        r.used_mb = 1020;
        assert_eq!(select(r, &q[1..]), None);
    }

    #[test]
    fn adaptive_limits() {
        let width = |kind, depth, cpu, mb| parallelism(12, cpu, mb, Disk { kind, depth });
        assert_eq!(width(1, 0, 10, 4096), 1);
        assert_eq!(width(2, 0, 10, 4096), 4);
        assert_eq!(width(3, 0, 10, 4096), 8);
        assert_eq!(width(3, 9, 10, 4096), 4);
        assert_eq!(width(3, 9, 80, 4096), 2);
        assert_eq!(width(3, 0, 10, 480), 1);
        assert_eq!(width(4, u32::MAX, 10, 4096), 12);
        assert_eq!(width(0, u32::MAX, 10, 4096), 2);
    }

    #[test]
    fn frame_budget_handles_large_images() {
        assert_eq!(analysis_workers(8, 128, 24_000_000), 0);
        assert_eq!(analysis_workers(8, 1024, 24_000_000), 1);
        assert_eq!(analysis_workers(8, 2048, 24_000_000), 2);
        assert_eq!(analysis_workers(1, 2048, 24_000_000), 1);
        assert_eq!(analysis_workers(8, 65536, u64::MAX), 0);
    }

    #[test]
    fn analysis_and_pressure_respect_budget() {
        let mut r = available();
        let q = [request(ANALYSIS, 1, 0)];
        assert_eq!(select(r, &q).unwrap(), Grant { index: 0, workers: 8, memory_mb: 1024 });
        r.system_cpu = 95;
        assert_eq!(select(r, &q).unwrap().workers, 8);
        assert_eq!(parallelism(8, r.system_cpu, r.available_mb, Disk { kind: 3, depth: 0 }), 1);
        r.system_cpu = 0;
        r.available_mb = 128;
        assert_eq!(select(r, &q).unwrap().workers, 8);
        assert_eq!(select(r, &q).unwrap().memory_mb, 96);
        r.used_workers = 1;
        assert_eq!(select(r, &q), None);
        r.available_mb = 4096;
        assert_eq!(select(r, &q), None);
        r.used_workers = 8;
        assert_eq!(select(r, &[request(0, 2, 0)]), None);
    }
}
