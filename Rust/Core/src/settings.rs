//! Настройки на Beta 2. Допълваме липсващите полета на профила,
//! без да подменяме архивите и данните на разширенията.

use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::windows::fs::MetadataExt;
use std::path::Path;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const PROFILE: &str = "profile.json";
const BACKUP: &str = "profile.backup.json";
const HISTORY: &str = "profile.history.json";
const HISTORY_BYTES: usize = 16 * 1024 * 1024;
static FILES: Mutex<()> = Mutex::new(());

fn defaults(cpus: u32) -> Value {
    json!({
        "version": 1,
        "archives": [
            {"id":"frames", "name":"Архив на кадри", "path":"", "identity":null},
            {"id":"stacks", "name":"Архив на стакове", "path":"", "identity":null},
            {"id":"photos", "name":"Архив на снимки", "path":"", "identity":null}
        ],
        "programs": [], "aliases": {},
        "astronomerProfiles": ["deep-sky", "smart-telescope"],
        "preferences": {
            "themeId":"builtin.night", "languageId":"bg", "backgroundMode":"theme",
            "backgroundColor":"#0c111a", "animations":true
        },
        "workers": cpus.saturating_sub(1).clamp(1, 8),
        "memoryMb": 1024, "cloudPolicy":"review", "approvedPluginPermissions":{}
    })
}

/// Отрицателните кодове се превеждат в Core/native.py.
pub(crate) fn normalize(input: &[u8], cpus: u32, restore: bool) -> Result<Vec<u8>, i64> {
    let input = input.strip_prefix(b"\xef\xbb\xbf").unwrap_or(input);
    let mut profile: Value = serde_json::from_slice(input).map_err(|_| -1_i64)?;
    let fields = profile.as_object_mut().ok_or(-1_i64)?;
    if fields.get("version").is_some_and(|v| v != 1) {
        return Err(-2);
    }
    let Value::Object(base) = defaults(cpus) else { return Err(-1) };
    for (key, value) in base {
        if key == "preferences" {
            let prefs = fields.entry(key).or_insert_with(|| json!({})).as_object_mut().ok_or(-3_i64)?;
            if let Value::Object(options) = value {
                for (name, default) in options {
                    prefs.entry(name).or_insert(default);
                }
            }
        } else {
            fields.entry(key).or_insert(value);
        }
    }
    let mut ids = HashSet::new();
    for archive in fields["archives"].as_array().ok_or(-3_i64)? {
        let id = archive["id"].as_str().ok_or(-3_i64)?;
        if id.is_empty() || !ids.insert(id) {
            return Err(-3);
        }
    }
    if !fields["programs"].is_array() || !fields["aliases"].is_object()
        || !fields["approvedPluginPermissions"].is_object()
        || !fields["preferences"]["languageId"].is_string()
    {
        return Err(-3);
    }
    for (key, min, max) in [("workers", 1, cpus.max(1) as i64), ("memoryMb", 128, 65536)] {
        let number = fields[key].as_i64().ok_or(-3_i64)?;
        fields[key] = json!(number.clamp(min, max));
    }
    // Запазваме реда и идентификаторите на профили от други версии.
    let active = fields["astronomerProfiles"].as_array_mut().ok_or(-3_i64)?;
    if active.iter().any(|id| !id.is_string()) {
        return Err(-3);
    }
    let mut seen = HashSet::new();
    active.retain(|id| seen.insert(id.clone()));
    if active.is_empty() {
        fields["astronomerProfiles"] = defaults(cpus)["astronomerProfiles"].take();
    }
    if let Some(plugins) = fields.get_mut("pluginState") {
        for plugin in plugins.as_object_mut().ok_or(-3_i64)?.values_mut() {
            let state = plugin.as_object_mut().ok_or(-3_i64)?;
            for key in ["enabled", "uiAllowed"] {
                if restore {
                    state.insert(key.into(), Value::Bool(false));
                } else if state.get(key).is_some_and(|v| !v.is_boolean()) {
                    return Err(-3);
                }
            }
        }
    }
    if restore {
        fields["approvedPluginPermissions"] = json!({});
    }
    // Старите профили нямат списък с именувани настройки.
    if fields.contains_key("userProfiles") || fields.contains_key("activeUserProfile") {
        let users = fields.get("userProfiles").and_then(Value::as_object).ok_or(-3_i64)?;
        let active = fields.get("activeUserProfile").and_then(Value::as_str).ok_or(-3_i64)?;
        if !users.contains_key(active) {
            return Err(-3);
        }
        for (name, selection) in users {
            if name.trim().is_empty() || name.chars().count() > 64 {
                return Err(-3);
            }
            validate_user_profile(selection, false).map_err(|_| -3_i64)?;
        }
    }
    serde_json::to_vec(&profile).map_err(|_| -1)
}

fn io_error(error: io::Error) -> i64 {
    -1000 - i64::from(error.raw_os_error().unwrap_or(0))
}

fn read(path: &Path) -> Result<Option<Vec<u8>>, i64> {
    let meta = match fs::symlink_metadata(path) {
        Ok(meta) => meta,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(io_error(e)),
    };
    if !meta.is_file() || meta.file_attributes() & 0x400 != 0 {
        return Err(-4);
    }
    fs::read(path).map(Some).map_err(io_error)
}

fn timestamp() -> u128 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos()
}

fn create(path: &Path, bytes: &[u8]) -> Result<(), i64> {
    let mut file = File::create_new(path).map_err(io_error)?;
    let result = file.write_all(bytes).and_then(|_| file.sync_all());
    drop(file);
    if result.is_err() {
        let _ = fs::remove_file(path);
    }
    result.map_err(io_error)
}

/// Временният файл е на същия диск. Старият остава до успешната подмяна.
fn replace(path: &Path, bytes: &[u8]) -> Result<(), i64> {
    let temp = path.with_extension(format!("{}.tmp", timestamp()));
    create(&temp, bytes)?;
    if let Err(error) = fs::rename(&temp, path) {
        let _ = fs::remove_file(temp);
        return Err(io_error(error));
    }
    Ok(())
}

fn history(folder: &Path) -> Result<Vec<Value>, i64> {
    match read(&folder.join(HISTORY))? {
        None => Ok(Vec::new()),
        Some(raw) => serde_json::from_slice(&raw).map_err(|_| -5),
    }
}

/// Най-новата версия е първа. Не дублираме запис при повторен опит.
fn remember(folder: &Path, bytes: &[u8]) -> Result<(), i64> {
    if bytes.len() > HISTORY_BYTES {
        return Ok(());
    }
    let mut entries = history(folder)?;
    let profile: Value = serde_json::from_slice(bytes).map_err(|_| -1_i64)?;
    if entries.first().is_some_and(|item| item.get("profile") == Some(&profile)) {
        return Ok(());
    }
    entries.insert(0, json!({"savedAtMs":timestamp() / 1_000_000, "profile":profile}));
    entries.truncate(9);
    while !entries.is_empty() {
        let raw = serde_json::to_vec(&entries).map_err(|_| -5_i64)?;
        if raw.len() <= HISTORY_BYTES {
            return replace(&folder.join(HISTORY), &raw);
        }
        entries.pop();
    }
    Ok(())
}

fn recovery_copy(folder: &Path, cpus: u32) -> Result<Vec<u8>, i64> {
    if let Some(raw) = read(&folder.join(BACKUP))? {
        match normalize(&raw, cpus, true) {
            Err(-1 | -3) => (),
            result => return result,
        }
    }
    for entry in history(folder)? {
        if let Some(profile) = entry.get("profile") {
            let raw = serde_json::to_vec(profile).map_err(|_| -5_i64)?;
            match normalize(&raw, cpus, true) {
                Err(-1 | -3) => continue,
                result => return result,
            }
        }
    }
    Err(-6)
}

fn save(folder: &Path, current: &[u8], previous: Option<&[u8]>, cpus: u32) -> Result<(), i64> {
    let backup = folder.join(BACKUP);
    let old = read(&backup)?;
    let previous = match previous {
        Some(raw) => normalize(raw, cpus, false)?,
        None if old.is_some() || folder.join(HISTORY).try_exists().map_err(io_error)? => return Err(-6),
        None => current.to_vec(),
    };
    if let Some(raw) = old {
        match normalize(&raw, cpus, false) {
            Ok(_) if previous == current => return Ok(()),
            Ok(older) if older != previous => remember(folder, &older)?,
            Ok(_) => (),
            Err(-1 | -3) => create(&folder.join(format!("profile.damaged-{}.json", timestamp())), &raw)?,
            Err(error) => return Err(error),
        }
    }
    replace(&backup, &previous)?;
    replace(&folder.join(PROFILE), current)
}

/// 0 — прочит, 1 — запис, 2 — преглед на копие, 3 — потвърдено възстановяване.
pub(crate) fn profile_file(folder: &Path, mode: u8, input: &[u8], cpus: u32) -> Result<Vec<u8>, i64> {
    let _guard = FILES.lock().map_err(|_| -4_i64)?;
    if !folder.is_absolute() || fs::symlink_metadata(folder).map_err(io_error)?.file_attributes() & 0x400 != 0 {
        return Err(-4);
    }
    let path = folder.join(PROFILE);
    let raw = read(&path)?;
    match mode {
        0 => match raw {
            Some(data) => normalize(&data, cpus, false),
            None if folder.join(BACKUP).try_exists().map_err(io_error)?
                || folder.join(HISTORY).try_exists().map_err(io_error)? => Err(-7),
            None => normalize(b"{}", cpus, false),
        },
        1 => {
            let current = normalize(input, cpus, false)?;
            save(folder, &current, raw.as_deref(), cpus)?;
            Ok(Vec::new())
        }
        2 => recovery_copy(folder, cpus),
        3 => {
            let copy = recovery_copy(folder, cpus)?;
            if copy != input {
                return Err(-8);
            }
            if let Some(data) = raw {
                if !matches!(normalize(&data, cpus, false), Err(-1 | -3)) {
                    return Err(-8);
                }
                create(&folder.join(format!("profile.damaged-{}.json", timestamp())), &data)?;
            }
            replace(&path, &copy)?;
            Ok(Vec::new())
        }
        _ => Err(-4),
    }
}

/// Преносимите настройки съдържат само избори от интерфейса.
/// Пътища, снимки, права и програмни команди нямат място в този формат.
fn validate_user_profile(p: &Value, portable: bool) -> Result<(), i64> {
    let fields = p.as_object().ok_or(-9_i64)?;
    let color = |v: &Value| v.as_str().is_some_and(|s| {
        s.len() == 7 && s.starts_with('#') && s.as_bytes()[1..].iter().all(u8::is_ascii_hexdigit)
    });
    let choices = |key: &str, allowed: &[&str]| {
        p[key].as_array().is_some_and(|items| {
            let mut seen = HashSet::new();
            items.iter().all(|v| v.as_str().is_some_and(|s| allowed.contains(&s) && seen.insert(s)))
        })
    };
    let colors = ["background", "surface", "surfaceRaised", "surfaceHover", "border", "text",
        "muted", "accent", "accentSurface", "onAccent", "success", "warning", "error", "errorSurface"];
    if fields.len() != 10
        || !matches!(p["themeId"].as_str(), Some("builtin.night" | "builtin.day" | "builtin.violet" | "builtin.red" | "builtin.custom"))
        || !matches!(p["languageId"].as_str(), Some("bg" | "en"))
        || !matches!(p["backgroundMode"].as_str(), Some("theme" | "color" | "image"))
        || (portable && p["backgroundMode"] == "image")
        || !color(&p["backgroundColor"])
        || !p["customColors"].as_object().is_some_and(|map| map.iter().all(|(k,v)| colors.contains(&k.as_str()) && color(v)))
        || !["redImageTint", "animations", "qualityExtended"].iter().all(|k| p[*k].is_boolean())
        || !choices("hiddenColumns", &["nights", "frames", "time", "clock", "exposure", "filter", "moon", "judged", "last",
            "night", "modified", "type", "size", "+night", "+modified", "+type", "+size"])  // „+“: a column that is hidden until it is asked for
        || !choices("astronomerProfiles", &["deep-sky", "smart-telescope", "planetary", "photometry", "spectroscopy"])
        || p["astronomerProfiles"] == json!([])
    {
        return Err(-9);
    }
    Ok(())
}

/// 0 — проверка на чернова, 1 — износ в нов файл, 2 — внос без прилагане.
pub(crate) fn user_profile(mode: u8, path: Option<&Path>, input: &[u8]) -> Result<Vec<u8>, i64> {
    const FORMAT: &str = "astro-archive-profile-v1";
    if mode == 0 {
        let p = serde_json::from_slice(input).map_err(|_| -9_i64)?;
        validate_user_profile(&p, false)?;
        return Ok(Vec::new());
    }
    let path = path.filter(|p| p.is_absolute() && p.extension().is_some_and(|e| e.eq_ignore_ascii_case("astroprofile")))
        .ok_or(-9_i64)?;
    match mode {
        1 => {
            let mut p: Value = serde_json::from_slice(input).map_err(|_| -9_i64)?;
            validate_user_profile(&p, false)?;
            if p["backgroundMode"] == "image" {
                p["backgroundMode"] = json!("theme");
            }
            let raw = serde_json::to_vec_pretty(&json!({"format":FORMAT, "settings":p})).map_err(|_| -9_i64)?;
            create(path, &raw)?;
            Ok(Vec::new())
        }
        2 => {
            let meta = fs::symlink_metadata(path).map_err(io_error)?;
            if meta.len() > 65536 || !meta.is_file() || meta.file_attributes() & 0x400 != 0 {
                return Err(-9);
            }
            let raw = fs::read(path).map_err(io_error)?;
            let doc: Value = serde_json::from_slice(&raw).map_err(|_| -9_i64)?;
            if doc["format"] != FORMAT || doc.as_object().map(|m| m.len()) != Some(2) {
                return Err(-9);
            }
            validate_user_profile(&doc["settings"], true)?;
            serde_json::to_vec(&doc["settings"]).map_err(|_| -9)
        }
        _ => Err(-9),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::windows::fs::OpenOptionsExt;

    #[test]
    fn invalid_user_list_cannot_reach_the_window() {
        for raw in [
            r#"{"userProfiles":[]}"#,
            r#"{"activeUserProfile":"gone","userProfiles":{}}"#,
            r#"{"activeUserProfile":"one","userProfiles":{"one":{"archives":[]}}}"#,
        ] {
            assert_eq!(normalize(raw.as_bytes(), 8, false), Err(-3));
        }
    }

    #[test]
    fn portable_profile_is_isolated() {
        let path = std::env::temp_dir().join(format!("astro-{}.astroprofile", timestamp()));
        let mut p = json!({"themeId":"builtin.red","languageId":"bg","backgroundMode":"image",
            "backgroundColor":"#112233","customColors":{},"redImageTint":true,"animations":false,
            "qualityExtended":true,"hiddenColumns":["night"],"astronomerProfiles":["planetary"]});
        let raw = serde_json::to_vec(&p).unwrap();
        user_profile(1, Some(&path), &raw).unwrap();
        assert!(user_profile(1, Some(&path), &raw).is_err());
        let copy: Value = serde_json::from_slice(&user_profile(2, Some(&path), &[]).unwrap()).unwrap();
        assert_eq!(copy["backgroundMode"], "theme");
        assert_eq!(copy["themeId"], "builtin.red");
        p["hiddenColumns"] = json!(["modified", "type", "judged", "+size"]);
        assert_eq!(validate_user_profile(&p, false), Ok(()));
        p["hiddenColumns"] = json!(["name"]);
        assert_eq!(validate_user_profile(&p, false), Err(-9));
        p["hiddenColumns"] = json!([]);
        p["customColors"]["text"] = json!("not a color");
        assert_eq!(validate_user_profile(&p, false), Err(-9));
        p["customColors"] = json!({});
        p["archives"] = json!([]);
        assert_eq!(validate_user_profile(&p, false), Err(-9));
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn profile_history_and_failed_replace() {
        let folder = std::env::temp_dir().join(format!("astro-settings-{}", timestamp()));
        fs::create_dir(&folder).unwrap();
        let path = folder.join(PROFILE);
        for i in 0..15 {
            let input = json!({"revision":i}).to_string();
            profile_file(&folder, 1, input.as_bytes(), 8).unwrap();
        }
        let entries = history(&folder).unwrap();
        assert_eq!(entries.len(), 9);
        assert_eq!(entries[0]["profile"]["revision"], 12);
        assert_eq!(entries[8]["profile"]["revision"], 4);
        let saved = fs::read(&path).unwrap();
        let lock = File::options().read(true).share_mode(1).open(&path).unwrap();
        let next = br#"{"revision":15}"#;
        assert!(profile_file(&folder, 1, next, 8).is_err());
        assert_eq!(fs::read(&path).unwrap(), saved);
        drop(lock);
        profile_file(&folder, 1, next, 8).unwrap();
        fs::write(&path, b"broken").unwrap();
        fs::write(folder.join(BACKUP), b"bad").unwrap();
        let copy = profile_file(&folder, 2, &[], 8).unwrap();
        assert_eq!(serde_json::from_slice::<Value>(&copy).unwrap()["revision"], 13);
        fs::write(&path, &saved).unwrap();
        assert_eq!(profile_file(&folder, 3, &copy, 8), Err(-8));
        assert_eq!(fs::read(&path).unwrap(), saved);
        for name in [PROFILE, BACKUP, HISTORY] {
            fs::remove_file(folder.join(name)).unwrap();
        }
        fs::remove_dir(folder).unwrap();
    }

    #[test]
    fn partial_profile_keeps_language_and_custom_fields() {
        let input = br#"{"preferences":{"languageId":"en"},"custom":{"score":42},"workers":99,"memoryMb":-1}"#;
        let p: Value = serde_json::from_slice(&normalize(input, 4, false).unwrap()).unwrap();
        assert_eq!(p["preferences"]["languageId"], "en");
        assert_eq!(p["preferences"]["themeId"], "builtin.night");
        assert_eq!(p["custom"]["score"], 42);
        assert_eq!(p["workers"], 4);
        assert_eq!(p["memoryMb"], 128);
        assert_eq!(defaults(1)["workers"], 1);
        assert_eq!(defaults(64)["workers"], 8);
    }

    #[test]
    fn profiles_keep_selection_order() {
        let input = br#"{"astronomerProfiles":["planetary","photometry","planetary","custom"]}"#;
        let p: Value = serde_json::from_slice(&normalize(input, 4, false).unwrap()).unwrap();
        assert_eq!(p["astronomerProfiles"], json!(["planetary","photometry","custom"]));
        let empty = normalize(br#"{"astronomerProfiles":[]}"#, 4, false).unwrap();
        let p: Value = serde_json::from_slice(&empty).unwrap();
        assert_eq!(p["astronomerProfiles"], json!(["deep-sky","smart-telescope"]));
    }

    #[test]
    fn invalid_or_newer_profiles_are_not_replaced() {
        assert_eq!(normalize(b"{", 1, false), Err(-1));
        assert_eq!(normalize(br#"{"version":2}"#, 1, false), Err(-2));
        assert_eq!(normalize(br#"{"archives":[{"id":"a"},{"id":"a"}]}"#, 1, false), Err(-3));
    }

    #[test]
    fn recovery_needs_plugin_consent_again() {
        let input = br#"{"pluginState":{"a":{"enabled":true,"uiAllowed":true}},"approvedPluginPermissions":{"a":true}}"#;
        let p: Value = serde_json::from_slice(&normalize(input, 4, true).unwrap()).unwrap();
        assert_eq!(p["pluginState"]["a"]["enabled"], false);
        assert_eq!(p["pluginState"]["a"]["uiAllowed"], false);
        assert_eq!(p["approvedPluginPermissions"], json!({}));
    }
}
