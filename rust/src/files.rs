//! A file that is still arriving: `name.part` with room for the whole file and `name.part.map`
//! with the blocks already in it. After a break only the missing blocks are asked for.
use crate::wire::BLOCK;
use std::fs::{self, File, FileTimes, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub type Key = [u8; 16];
const MARK: &[u8; 4] = b"ASP3";
const HEAD: usize = 4 + 8 + 8 + 16;
const ROW: usize = 4 + 32;

#[cfg(windows)]
fn read_at(file: &File, buffer: &mut [u8], at: u64) -> io::Result<usize> { std::os::windows::fs::FileExt::seek_read(file, buffer, at) }
#[cfg(windows)]
fn write_at(file: &File, data: &[u8], at: u64) -> io::Result<usize> { std::os::windows::fs::FileExt::seek_write(file, data, at) }
#[cfg(unix)]
fn read_at(file: &File, buffer: &mut [u8], at: u64) -> io::Result<usize> { std::os::unix::fs::FileExt::read_at(file, buffer, at) }
#[cfg(unix)]
fn write_at(file: &File, data: &[u8], at: u64) -> io::Result<usize> { std::os::unix::fs::FileExt::write_at(file, data, at) }

pub fn blocks(size: u64) -> u32 { size.div_ceil(BLOCK as u64) as u32 }
/// Bytes of a block; the last one may be shorter.
pub fn length(size: u64, block: u32) -> usize { size.saturating_sub(block as u64 * BLOCK as u64).min(BLOCK as u64) as usize }

pub fn read_exact(file: &File, buffer: &mut [u8], at: u64) -> io::Result<()> {
    let mut done = 0;
    while done < buffer.len() {
        match read_at(file, &mut buffer[done..], at + done as u64)? { 0 => return Err(io::ErrorKind::UnexpectedEof.into()), n => done += n }
    }
    Ok(())
}
pub fn read_block(file: &File, size: u64, block: u32, buffer: &mut Vec<u8>) -> io::Result<()> {
    let length = length(size, block);
    if length == 0 { return Err(io::ErrorKind::InvalidInput.into()); }
    buffer.resize(length, 0);
    read_exact(file, buffer, block as u64 * BLOCK as u64)
}

/// Time of the last change in nanoseconds, as Python's st_mtime_ns.
pub fn modified(info: &fs::Metadata) -> i64 {
    match info.modified().map(|t| t.duration_since(UNIX_EPOCH)) {
        Ok(Ok(after)) => after.as_nanos() as i64,
        Ok(Err(before)) => -(before.duration().as_nanos() as i64),
        Err(_) => 0,
    }
}
fn moment(mtime: i64) -> SystemTime {
    let span = Duration::from_nanos(mtime.unsigned_abs());
    if mtime < 0 { UNIX_EPOCH - span } else { UNIX_EPOCH + span }
}
fn beside(target: &Path, ending: &str) -> PathBuf { let mut name = target.as_os_str().to_owned(); name.push(ending); name.into() }

struct Map { file: Option<File>, have: Vec<bool>, left: u32 }
pub struct Part { target: PathBuf, file: File, map: Mutex<Map>, pub size: u64, mtime: i64 }

impl Part {
    /// Room for the file, or what an earlier try left of the same file: every block of it is read again and checked.
    pub fn open(target: &Path, size: u64, mtime: i64, key: &Key) -> io::Result<Self> {
        let (path, map_path) = (beside(target, ".part"), beside(target, ".part.map"));
        let head = [&MARK[..], &size.to_le_bytes(), &mtime.to_le_bytes(), key].concat();
        let mut known = Vec::new();
        if path.exists() { let _ = File::open(&map_path).and_then(|mut f| f.read_to_end(&mut known)); }
        let resumed = known.starts_with(&head);
        let file = OpenOptions::new().read(true).write(true).create(true).truncate(!resumed).open(&path)?;
        if file.metadata()?.len() != size { file.set_len(size)?; }  // a full disk is told here, before anything is sent
        let mut have = vec![false; blocks(size) as usize];
        let mut rows = Vec::new();
        if resumed {
            let mut data = Vec::new();
            for row in known[HEAD..].chunks_exact(ROW) {
                let block = u32::from_le_bytes(row[..4].try_into().unwrap());
                if have.get(block as usize) != Some(&false) { continue; }
                read_block(&file, size, block, &mut data)?;
                if blake3::hash(&data).as_bytes() == &row[4..] { have[block as usize] = true; rows.extend(row); }
            }
        }
        let mut map = File::create(&map_path)?;
        map.write_all(&[&head[..], &rows].concat())?;
        let left = have.iter().filter(|h| !**h).count() as u32;
        Ok(Self { target: target.into(), file, map: Mutex::new(Map { file: Some(map), have, left }), size, mtime })
    }
    pub fn missing(&self) -> Vec<u32> {
        self.map.lock().unwrap().have.iter().enumerate().filter(|(_, h)| !**h).map(|(i, _)| i as u32).collect()
    }
    /// Writes a checked block; true for the one that completes the file.
    pub fn write(&self, block: u32, data: &[u8], hash: &[u8; 32]) -> io::Result<bool> {
        if data.is_empty() || data.len() != length(self.size, block) { return Err(io::ErrorKind::InvalidData.into()); }
        let (start, mut done) = (block as u64 * BLOCK as u64, 0);
        while done < data.len() { done += write_at(&self.file, &data[done..], start + done as u64)?; }
        let mut map = self.map.lock().unwrap();
        if map.have[block as usize] { return Ok(false); }
        if let Some(file) = &mut map.file { file.write_all(&[&block.to_le_bytes()[..], hash].concat())?; }
        map.have[block as usize] = true; map.left -= 1;
        Ok(map.left == 0)
    }
    /// The finished file takes its name, with the time of the original.
    pub fn finish(&self) -> io::Result<()> {
        let mut map = self.map.lock().unwrap();
        if map.left > 0 { return Err(io::ErrorKind::InvalidInput.into()); }
        if map.file.take().is_none() { return Ok(()); }
        self.file.set_times(FileTimes::new().set_modified(moment(self.mtime)))?;
        self.file.sync_all()?;
        fs::rename(beside(&self.target, ".part"), &self.target)?;
        let _ = fs::remove_file(beside(&self.target, ".part.map"));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rice::tests::sky;
    use crate::tests::Folder;
    fn put(part: &Part, data: &[u8], block: u32) -> bool {
        let piece = &data[block as usize * BLOCK..][..length(data.len() as u64, block)];
        part.write(block, piece, blake3::hash(piece).as_bytes()).unwrap()
    }
    #[test]
    fn continues_after_a_break_and_trusts_no_damaged_block() {
        let folder = Folder::new();
        let (target, data, time) = (folder.0.join("a.fit"), sky(5 * BLOCK + 77, 1), 1_790_000_000_123_456_700);
        let part = Part::open(&target, data.len() as u64, time, &[1; 16]).unwrap();
        for block in [0, 2, 5] { assert!(!put(&part, &data, block)); }
        drop(part);
        let raw = OpenOptions::new().write(true).open(folder.0.join("a.fit.part")).unwrap();
        write_at(&raw, b"broken", 2 * BLOCK as u64 + 5).unwrap(); drop(raw);
        let part = Part::open(&target, data.len() as u64, time, &[1; 16]).unwrap();
        assert_eq!(part.missing(), [1, 2, 3, 4]);
        assert!(part.finish().is_err() && !target.exists());
        assert_eq!([1, 2, 3, 4].map(|b| put(&part, &data, b)), [false, false, false, true]);
        part.finish().unwrap();
        assert!(fs::read(&target).unwrap() == data);
        assert_eq!(modified(&fs::metadata(&target).unwrap()), time);
        assert_eq!(fs::read_dir(&folder.0).unwrap().count(), 1);  // no .part and no map stay behind
    }
    #[test]
    fn a_changed_original_starts_from_nothing() {
        let folder = Folder::new();
        let (target, data) = (folder.0.join("a.fit"), sky(2 * BLOCK, 1));
        put(&Part::open(&target, data.len() as u64, 5, &[1; 16]).unwrap(), &data, 0);
        assert_eq!(Part::open(&target, data.len() as u64, 6, &[1; 16]).unwrap().missing(), [0, 1]);
        assert_eq!(Part::open(&target, data.len() as u64, 6, &[2; 16]).unwrap().missing(), [0, 1]);
    }
    #[test]
    fn an_empty_file_is_whole_at_once() {
        let folder = Folder::new();
        let part = Part::open(&folder.0.join("e.fit"), 0, 5, &[0; 16]).unwrap();
        assert!(part.missing().is_empty());
        part.finish().unwrap();
        assert_eq!(fs::metadata(folder.0.join("e.fit")).unwrap().len(), 0);
    }
}
