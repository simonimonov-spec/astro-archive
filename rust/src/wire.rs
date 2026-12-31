//! The connection: TLS over one TCP stream, and frames of a length and a body.
//! It is not web traffic and does not look like it: both sides first say GREETING, then TLS starts, as in
//! SMTP or PostgreSQL. An antivirus that inspects web connections put its own certificate in the middle
//! of a plain TLS connection (27.12.2026); the fingerprint is checked after the greeting all the same.
use std::io::{self, BufReader, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::time::{Duration, Instant};

pub const BLOCK: usize = 1 << 20;
pub const LIMIT: usize = 4 << 20;
const GREETING: &[u8; 14] = b"ASTRO-SHARE/3\n";
/// First byte of a body.
pub const JSON: u8 = 0;
pub const DATA: u8 = 1;
pub const FAULT: u8 = 2;
pub const PUT: u8 = 3;

/// The socket with a read buffer (rustls asks for 4 KB at a time) and, while someone is still
/// unknown, one deadline for everything it does.
pub struct Timed { inner: BufReader<TcpStream>, deadline: Option<Instant> }
impl Timed {
    pub fn new(tcp: TcpStream, limit: Duration) -> io::Result<Self> {
        tcp.set_nodelay(true)?;
        Ok(Self { inner: BufReader::with_capacity(256 << 10, tcp), deadline: Some(Instant::now() + limit) })
    }
    /// From now on only a silence of `idle` ends the connection.
    pub fn settle(&mut self, idle: Duration) -> io::Result<()> {
        self.deadline = None;
        self.inner.get_ref().set_read_timeout(Some(idle))?;
        self.inner.get_ref().set_write_timeout(Some(idle))
    }
    /// False when the other side is not this kind of program, or not this version of the connection.
    pub fn greet(&mut self) -> io::Result<bool> {
        self.write_all(GREETING)?;
        let mut answer = [0; GREETING.len()];
        self.read_exact(&mut answer)?;
        Ok(answer == *GREETING)
    }
    fn arm(&self) -> io::Result<()> {
        let Some(end) = self.deadline else { return Ok(()) };
        let left = end.checked_duration_since(Instant::now()).filter(|l| l.as_millis() > 0).ok_or(io::ErrorKind::TimedOut)?;
        self.inner.get_ref().set_read_timeout(Some(left))?;
        self.inner.get_ref().set_write_timeout(Some(left))
    }
}
impl Read for Timed { fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> { self.arm()?; self.inner.read(buffer) } }
impl Write for Timed {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> { self.arm()?; self.inner.get_mut().write(data) }
    fn write_vectored(&mut self, data: &[io::IoSlice<'_>]) -> io::Result<usize> { self.arm()?; self.inner.get_mut().write_vectored(data) }
    fn flush(&mut self) -> io::Result<()> { Ok(()) }
}
impl Drop for Timed { fn drop(&mut self) { let _ = self.inner.get_ref().shutdown(Shutdown::Both); } }

pub fn write_frame(to: &mut impl Write, head: &[u8], body: &[u8]) -> io::Result<()> {
    let mut start = Vec::with_capacity(4 + head.len());
    start.extend(((head.len() + body.len()) as u32).to_le_bytes());
    start.extend(head);
    to.write_all(&start)?;
    if !body.is_empty() { to.write_all(body)?; }
    to.flush()
}

/// The next body into `buffer`. A length over `limit` is refused before any memory is taken.
pub fn read_frame(from: &mut impl Read, limit: usize, buffer: &mut Vec<u8>) -> io::Result<()> {
    let mut length = [0; 4];
    from.read_exact(&mut length)?;
    let length = u32::from_le_bytes(length) as usize;
    if length == 0 || length > limit.min(LIMIT) { return Err(io::ErrorKind::InvalidData.into()); }
    buffer.resize(length, 0);
    from.read_exact(buffer)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frames_come_back_the_same() {
        let mut line = Vec::new();
        write_frame(&mut line, &[JSON], b"abc").unwrap();
        write_frame(&mut line, &[DATA, 9], &[]).unwrap();
        let (mut from, mut body) = (&line[..], Vec::new());
        read_frame(&mut from, 64, &mut body).unwrap(); assert_eq!(body, b"\0abc");
        read_frame(&mut from, 64, &mut body).unwrap(); assert_eq!(body, [DATA, 9]);
        assert!(read_frame(&mut from, 64, &mut body).is_err());
    }
    #[test]
    fn a_frame_over_the_limit_takes_no_memory() {
        let mut body = Vec::new();
        assert!(read_frame(&mut &u32::MAX.to_le_bytes()[..], usize::MAX, &mut body).is_err());
        assert!(read_frame(&mut &65u32.to_le_bytes()[..], 64, &mut body).is_err());
        assert!(read_frame(&mut &0u32.to_le_bytes()[..], 64, &mut body).is_err());
        assert_eq!(body.capacity(), 0);
    }
}
