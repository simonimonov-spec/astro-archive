//! The description of a release: which files it has, what computer it needs, what is new.
//! Made and signed by Tools/describe_release.py; nothing unsigned is believed.
use crate::{inflate::inflate, sys::{Ptr, wide}, system32};
use serde_json::Value;

/// The key of the project, X and Y of P-256 as hex. A test build brings its own.
#[cfg(test)]
const KEY: &str = include_str!("../tests/test-key.pub");
#[cfg(not(test))]
const KEY: &str = match option_env!("ASTRO_SETUP_TEST_KEY") {
    Some(key) => key,
    None => include_str!("../key.pub"),
};
/// Only a test build takes releases from elsewhere (`--source`).
pub const TEST_BUILD: bool = option_env!("ASTRO_SETUP_TEST_KEY").is_some();

const MARK: &[u8] = b"AAF1";
const LARGEST: usize = 32_000_000;
/// First parts of paths that belong to the user, or to the installer itself.
pub const KEPT: [&str; 8] = ["data", "plugins", "archives", "changed files", ".git", ".update", "home.json", "data-location.json"];

#[derive(Debug, Clone, PartialEq)]
pub struct File {
    pub path: String,
    pub size: u64,
    pub sha256: [u8; 32],
    pub offset: u64, // of the packed bytes in the ZIP
    pub packed: u64,
    pub deflated: bool,
}

#[derive(Debug, Clone, Default)]
pub struct Release {
    pub tag: String,
    pub version: String,
    pub published: String,
    pub build: u32,  // the oldest Windows it runs on
    pub arm: bool,   // runs on Windows for ARM too
    pub package: String,
    pub package_size: u64,
    pub news: [Vec<String>; 2], // Bulgarian, English
    pub files: Vec<File>,
    pub gone: Vec<String>, // files of earlier releases that this one no longer has
}

impl Release {
    pub fn open(bytes: &[u8]) -> Result<Release, String> {
        Release::signed_by(bytes, KEY)
    }

    pub fn signed_by(bytes: &[u8], key: &str) -> Result<Release, String> {
        let (Some(mark), Some(signature), Some(rest)) = (bytes.get(..4), bytes.get(4..68), bytes.get(68..)) else {
            return Err("description: too short".into());
        };
        if mark != MARK || rest.len() < 4 || !verify(rest, signature, &hex::<64>(key.trim()).ok_or("description: no key")?) {
            return Err("description: not signed by Astro Archive".into());
        }
        let size = u32::from_le_bytes([rest[0], rest[1], rest[2], rest[3]]) as usize;
        if size > LARGEST {
            return Err("description: too large".into());
        }
        let plain = inflate(&rest[4..], size).map_err(|e| format!("description: {e}"))?;
        Release::read(&serde_json::from_slice(&plain).map_err(|e| format!("description: {e}"))?).ok_or("description: a part is missing or wrong".into())
    }

    fn read(v: &Value) -> Option<Release> {
        let text = |v: &Value| v.as_str().map(str::to_owned);
        let texts = |v: &Value| v.as_array()?.iter().map(text).collect::<Option<Vec<_>>>();
        let files = v["files"].as_array()?.iter().map(|f| {
            let file = File {
                path: text(&f[0])?, size: f[1].as_u64()?, sha256: hex(f[2].as_str()?)?,
                offset: f[3].as_u64()?, packed: f[4].as_u64()?, deflated: f[5].as_bool()?,
            };
            (file.offset.checked_add(file.packed)? <= v["package"][1].as_u64()?).then_some(file)
        }).collect::<Option<Vec<_>>>()?;
        let gone = texts(&v["gone"])?;
        if files.is_empty() || !files.iter().map(|f| &f.path).chain(&gone).all(|p| allowed(p)) {
            return None;
        }
        Some(Release {
            tag: text(&v["tag"])?, version: text(&v["version"])?, published: text(&v["published"])?,
            build: v["build"].as_u64()? as u32, arm: v["arm"].as_bool()?,
            package: text(&v["package"][0])?, package_size: v["package"][1].as_u64()?,
            news: [texts(&v["news"][0])?, texts(&v["news"][1])?], files, gone,
        })
    }

    pub fn size(&self) -> u64 {
        self.files.iter().map(|f| f.size).sum()
    }
}

/// A plain relative path that is not among the user's own things.
pub fn allowed(path: &str) -> bool {
    let first = path.split('/').next().unwrap_or("").to_lowercase();
    !KEPT.contains(&first.as_str()) && path.split('/').all(|part| {
        let stem = part.split('.').next().unwrap_or("").trim_end().to_uppercase();
        let device = matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL")
            || (stem.len() == 4 && (stem.starts_with("COM") || stem.starts_with("LPT")) && stem.as_bytes()[3].is_ascii_digit());
        !part.is_empty() && !device && !part.ends_with(['.', ' ']) && !part.chars().any(|c| c < ' ' || r#"\:*?"<>|"#.contains(c))
    })
}

pub fn hex<const N: usize>(text: &str) -> Option<[u8; N]> {
    let mut out = [0; N];
    if text.len() != N * 2 || !text.is_ascii() {
        return None;
    }
    for (i, byte) in out.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[i * 2..i * 2 + 2], 16).ok()?;
    }
    Some(out)
}

system32! { "bcrypt.dll":
    fn BCryptOpenAlgorithmProvider(handle: *mut Ptr, name: *const u16, provider: *const u16, flags: u32) -> i32;
    fn BCryptImportKeyPair(provider: Ptr, with: Ptr, kind: *const u16, key: *mut Ptr, blob: *const u8, size: u32, flags: u32) -> i32;
    fn BCryptVerifySignature(key: Ptr, padding: Ptr, hash: *const u8, size: u32, signature: *const u8, length: u32, flags: u32) -> i32;
    fn BCryptDestroyKey(key: Ptr) -> i32;
    fn BCryptCloseAlgorithmProvider(provider: Ptr, flags: u32) -> i32;
}

/// ECDSA P-256 with SHA-256 (FIPS 186), done by Windows.
fn verify(data: &[u8], signature: &[u8], key: &[u8; 64]) -> bool {
    use sha2::{Digest, Sha256};
    let hash = Sha256::digest(data);
    let blob = [&0x3153_4345u32.to_le_bytes()[..], &32u32.to_le_bytes(), key].concat(); // BCRYPT_ECCKEY_BLOB, "ECS1"
    unsafe {
        let (mut provider, mut handle) = (std::ptr::null_mut(), std::ptr::null_mut());
        if BCryptOpenAlgorithmProvider(&mut provider, wide("ECDSA_P256").as_ptr(), std::ptr::null(), 0) != 0 {
            return false;
        }
        let good = BCryptImportKeyPair(provider, std::ptr::null_mut(), wide("ECCPUBLICBLOB").as_ptr(), &mut handle, blob.as_ptr(), blob.len() as u32, 0) == 0 && {
            let same = BCryptVerifySignature(handle, std::ptr::null_mut(), hash.as_ptr(), 32, signature.as_ptr(), signature.len() as u32, 0) == 0;
            BCryptDestroyKey(handle);
            same
        };
        BCryptCloseAlgorithmProvider(provider, 0);
        good
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SMALL: &[u8] = include_bytes!("../tests/small.files"); // of tests/small.zip, made by Tools/describe_release.py

    #[test]
    fn reads_what_the_tool_wrote() {
        let r = Release::signed_by(SMALL, KEY).unwrap();
        assert_eq!((r.tag.as_str(), r.version.as_str(), r.build, r.arm), ("beta2.1", "Beta 2.1", 17763, true));
        assert_eq!(r.news[0], ["Нов инсталатор"]);
        assert_eq!(r.gone, ["Core/old.py"]);
        let start = r.files.iter().find(|f| f.path == "start.pyw").unwrap();
        let zip = include_bytes!("../tests/small.zip");
        assert_eq!(zip.len() as u64, r.package_size);
        let packed = &zip[start.offset as usize..][..start.packed as usize];
        assert_eq!(inflate(packed, start.size as usize).unwrap(), "print('Здравей')\n".repeat(20).as_bytes());
    }

    #[test]
    fn refuses_another_key_and_any_changed_byte() {
        let mut other = KEY.trim().to_owned();
        other.replace_range(..2, if other.starts_with("00") { "01" } else { "00" });
        assert!(Release::signed_by(SMALL, &other).is_err());
        assert!(Release::signed_by(SMALL, "").is_err());
        for at in [0, 5, 67, 68, 72, SMALL.len() / 2, SMALL.len() - 1] {
            let mut changed = SMALL.to_vec();
            changed[at] ^= 1;
            assert!(Release::signed_by(&changed, KEY).is_err(), "byte {at}");
        }
        for cut in [0, 3, 67, 70, SMALL.len() - 1] {
            assert!(Release::signed_by(&SMALL[..cut], KEY).is_err(), "cut {cut}");
        }
    }

    #[test]
    fn never_the_users_own_files() {
        for bad in ["", "/a", "a//b", "../a", "a/../b", "a/.", "C:/a", "a\\b", "a/b:c", "Data/x", "DATA/catalog.sqlite3", "plugins/a", "Archives/M 45/a.fit",
                    ".git/config", ".update/a", "home.json", "Data-Location.json", "a/nul", "a/COM1.txt", "a/b.", "a/b ", "a/b\n", "a/*"] {
            assert!(!allowed(bad), "{bad:?}");
        }
        for good in ["start.pyw", ".runtime/python/python313.dll", "Astro Archive Beta 2.cmd", "docs/ПОДОБРЕНИЯ.md", "Core/data.py", "a/console.py", "Core/Data/x"] {
            assert!(allowed(good), "{good:?}");
        }
    }
}
