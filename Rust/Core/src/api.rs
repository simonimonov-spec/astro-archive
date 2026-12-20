//! Интерфейс за връзка между Python и Core.dll.

use crate::application::{APPLICATION, CORE_ABI};
use crate::tasks::{Disk, Grant, Request, Resources};
use crate::events::Events;
use crate::history::Cursor;

/// # Safety
/// Входът съдържа len четими байта. Отделният изход е null или има capacity байта.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_projects(input: *const u8, len: usize, output: *mut u8, capacity: usize) -> i64 {
    if input.is_null() || len > 32*1024*1024 { return -20; }
    let bytes = unsafe { std::slice::from_raw_parts(input,len) };
    let result = serde_json::from_slice(bytes).map_err(|_| -20_i64)
        .and_then(|req| crate::projects::process(&req))
        .and_then(|value|serde_json::to_vec(&value).map_err(|_| -20));
    unsafe { copy_result(result,output,capacity) }
}

/// # Safety
/// Входът съдържа len четими байта. Отделният изход е null или има capacity байта.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_groups(input: *const u8, len: usize, output: *mut u8, capacity: usize) -> i64 {
    if input.is_null() || len > 1024 * 1024 { return -1; }
    // SAFETY: Буферите остават валидни за цялото извикване.
    unsafe { copy_result(crate::groups::process(std::slice::from_raw_parts(input,len)),output,capacity) }
}

// SAFETY: Името е уникално в Core.dll. Курсорът се предава по стойност.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_history_next(cursor: Cursor, delta: i32, limit: u32, folders: bool) -> Cursor {
    cursor.next(delta, limit, folders)
}

// SAFETY: Имената са уникални в Core.dll. Python държи отделна ключалка за всеки поток.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_events_new() -> *mut Events {
    Box::into_raw(Box::new(Events::default()))
}

/// # Safety
/// Единствено освобождаване на потока след последното извикване.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_events_free(ptr: *mut Events) {
    if !ptr.is_null() { unsafe { drop(Box::from_raw(ptr)) }; }
}

/// # Safety
/// ptr е жив и изключително достъпен. input съдържа len четими байта.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_emit(ptr: *mut Events, input: *const u8, len: usize, now: u64) -> u64 {
    if ptr.is_null() || input.is_null() || len > 65536 { return 0; }
    unsafe { (*ptr).emit(std::slice::from_raw_parts(input, len), now) }
}

/// # Safety
/// Жив поток и независим изходен буфер за capacity байта или null за размера.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_notices(ptr: *const Events, output: *mut u8, capacity: usize) -> i64 {
    if ptr.is_null() { return -1; }
    unsafe { copy_result((*ptr).snapshot(), output, capacity) }
}

/// # Safety
/// ptr е жив и изключително достъпен до връщането от функцията.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_acknowledge(ptr: *mut Events, through: u64, clear: bool) {
    if !ptr.is_null() { unsafe { (*ptr).acknowledge(through, clear) }; }
}

/// # Safety
/// Входът сочи към len четими байта до връщането от функцията.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_recovery_kind(input: *const u8, len: usize) -> u8 {
    if input.is_null() || len > 64 * 1024 * 1024 {
        return 0;
    }
    // SAFETY: Извикващият пази буфера жив за времето на проверката.
    crate::tasks::recovery_kind(unsafe { std::slice::from_raw_parts(input, len) })
}

/// Ниските 32 бита са видът на диска, високите — дължината на опашката.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_disk_sample(letter: u8) -> u64 {
    let disk = crate::tasks::disk_sample(letter);
    (u64::from(disk.depth) << 32) | u64::from(disk.kind)
}

// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_parallelism(limit: u32, cpu: u32, available_mb: u32, sample: u64) -> u32 {
    let disk = Disk { kind: sample as u32, depth: (sample >> 32) as u32 };
    crate::tasks::parallelism(limit, cpu, available_mb, disk)
}
use std::ffi::OsString;
use std::os::windows::ffi::OsStringExt;
use std::path::Path;

/// Версия на двоичния интерфейс (ABI), независима от версията на програмата.
/// Python може да я провери преди инициализация на ядрото.
// SAFETY: Името е запазено за тази функция и е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_abi_version() -> u32 {
    CORE_ABI
}

/// Максимален брой паралелни измервания за най-големия кадър.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_analysis_workers(workers: u32, memory_mb: u32, pixels: u64) -> u32 {
    crate::tasks::analysis_workers(workers, memory_mb, pixels)
}

/// Избира една задача. 1 означава старт, 0 изчакване, -1 невалидни данни.
/// # Safety
/// queue съдържа len подравнени заявки, а output е отделна записваема структура.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_schedule(
    resources: Resources, queue: *const Request, len: usize, output: *mut Grant,
) -> i32 {
    if queue.is_null() || !queue.is_aligned() || len > 12 || output.is_null() || !output.is_aligned()
        || resources.workers == 0 || resources.memory_mb == 0 {
        return -1;
    }
    // SAFETY: Python пази масива жив, с до 4 вида по 3 приоритета.
    let requests = unsafe { std::slice::from_raw_parts(queue, len) };
    if requests.iter().any(|r| r.priority > 2 || r.kind > 3) {
        return -1;
    }
    let Some(grant) = crate::tasks::select(resources, requests) else { return 0 };
    // SAFETY: Адресът е за отделен Grant по договора на функцията.
    unsafe { output.write(grant) };
    1
}

/// Връща нужния размер в байтове. При малък буфер не записва частичен JSON.
/// # Safety
/// Входът е четим за len байта, изходът е отделен и записваем за capacity байта.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_settings(
    input: *const u8, len: usize, cpus: u32, restore: u8, output: *mut u8, capacity: usize,
) -> i64 {
    if input.is_null() || len > isize::MAX as usize || restore > 1 {
        return -1;
    }
    // SAFETY: Python пази байтовете живи до връщането от функцията.
    let bytes = unsafe { std::slice::from_raw_parts(input, len) };
    let data = crate::settings::normalize(bytes, cpus, restore != 0);
    // SAFETY: Изходът е предоставен от извикващия.
    unsafe { copy_result(data, output, capacity) }
}

unsafe fn copy_result(data: Result<Vec<u8>, i64>, output: *mut u8, capacity: usize) -> i64 {
    let result = match data {
        Ok(data) => data,
        Err(code) => return code,
    };
    if !output.is_null() && capacity >= result.len() {
        // SAFETY: Размерът е проверен, а result принадлежи на Rust.
        unsafe { std::ptr::copy_nonoverlapping(result.as_ptr(), output, result.len()) };
    }
    result.len() as i64
}

/// # Safety
/// folder е UTF-16 път с units единици. input и output са отделни буфери
/// съответно с len и capacity байта, валидни за цялото извикване.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_profile_file(
    folder: *const u16, units: usize, mode: u8, input: *const u8, len: usize,
    cpus: u32, output: *mut u8, capacity: usize,
) -> i64 {
    // SAFETY: Извикващият пази паметта на пътя и данните до връщането.
    let Some(path) = (unsafe { folder_path(folder, units) }) else { return -4 };
    if input.is_null() || len > isize::MAX as usize {
        return -4;
    }
    let folder = Path::new(&path);
    if !APPLICATION.lock().is_ok_and(|app| app.allows_profile(folder)) {
        return -4;
    }
    // SAFETY: Входният буфер е валиден по договора на функцията.
    let bytes = unsafe { std::slice::from_raw_parts(input, len) };
    let data = crate::settings::profile_file(folder, mode, bytes, cpus);
    // SAFETY: Изходният буфер е валиден по същия договор.
    unsafe { copy_result(data, output, capacity) }
}

/// # Safety
/// Пътят е UTF-16 с units единици при внос и износ. Входът и изходът са
/// отделни валидни буфери с дължини len и capacity.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_user_profile(
    path: *const u16, units: usize, mode: u8, input: *const u8, len: usize,
    output: *mut u8, capacity: usize,
) -> i64 {
    if input.is_null() || len > 65536 {
        return -9;
    }
    // SAFETY: Паметта се поддържа жива от извикващия.
    let location = unsafe { folder_path(path, units) };
    let bytes = unsafe { std::slice::from_raw_parts(input, len) };
    let result = crate::settings::user_profile(mode, location.as_ref().map(Path::new), bytes);
    // SAFETY: Размерът се проверява преди копиране.
    unsafe { copy_result(result, output, capacity) }
}

/// Връща номер на новата сесия или 0 при отказ.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_start() -> u64 {
    APPLICATION.lock().ok().and_then(|mut app| app.start()).unwrap_or(0)
}

/// Заключва папката на каталога. 0/1/2 са чист, авариен и първи старт.
/// Отрицателно число означава зает каталог. Стойности над 2 са системни грешки.
///
/// # Safety
/// folder трябва да сочи към len достъпни UTF-16 единици до връщане на функцията.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_claim_catalog(id: u64, folder: *const u16, len: usize) -> i64 {
    // SAFETY: Извикващият пази UTF-16 буфера жив.
    let Some(path) = (unsafe { folder_path(folder, len) }) else { return 3 };
    let Ok(mut app) = APPLICATION.lock() else { return 3 };
    app.claim_catalog(id, Path::new(&path))
        .unwrap_or_else(|e| 3 + i64::from(e.raw_os_error().unwrap_or(0)))
}

unsafe fn folder_path(folder: *const u16, len: usize) -> Option<OsString> {
    if folder.is_null() || !folder.is_aligned() || !(1..=32767).contains(&len) {
        return None;
    }
    // SAFETY: Дължината е ограничена, а извикващият пази буфера жив.
    let units = unsafe { std::slice::from_raw_parts(folder, len) };
    (!units.contains(&0)).then(|| OsString::from_wide(units))
}

// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_mark_clean(id: u64) -> u8 {
    u8::from(APPLICATION.lock().is_ok_and(|mut app| app.mark_clean(id)))
}

/// Връща 1 само ако сесията с този номер работи.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_is_running(id: u64) -> u8 {
    u8::from(APPLICATION.lock().is_ok_and(|app| app.is_running(id)))
}

/// Започва затваряне (0) или рестарт (1). Отказва повторна заявка.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_begin_exit(id: u64, restart: u8) -> u8 {
    u8::from(restart <= 1 && APPLICATION.lock().is_ok_and(|mut app| app.begin_exit(id, restart == 1)))
}

/// Проверява избора преди окончателното освобождаване на сесията.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_restart_requested(id: u64) -> u8 {
    u8::from(APPLICATION.lock().is_ok_and(|app| app.restart_requested(id)))
}

/// Връща 1 само при успешно затваряне на текущата сесия.
// SAFETY: Името е уникално в Core.dll.
#[unsafe(no_mangle)]
pub extern "C" fn astro_core_stop(id: u64) -> u8 {
    u8::from(APPLICATION.lock().is_ok_and(|mut app| app.stop(id)))
}

/// Проверка на данни от плъгин (contracts.rs): JSON заявка, JSON отговор {"ok"} или {"error"}.
/// # Safety
/// Входът съдържа len четими байта. Отделният изход е null или има capacity байта.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_core_contract(input: *const u8, len: usize, output: *mut u8, capacity: usize) -> i64 {
    if input.is_null() || len > 16*1024*1024 { return -1; }
    // SAFETY: Буферите остават валидни за цялото извикване.
    unsafe { copy_result(crate::contracts::process(std::slice::from_raw_parts(input,len)),output,capacity) }
}
