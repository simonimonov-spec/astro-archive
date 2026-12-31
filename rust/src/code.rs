//! The pairing code: where the other program listens, who it is and a one-time secret, as text to copy.
use crate::{Res, fault, identity::Id};
use std::net::{Ipv4Addr, SocketAddrV4};

pub struct Invite { pub address: SocketAddrV4, pub secret: [u8; 16], pub pin: Id }
const PREFIX: &str = "AA3-";
const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
const BODY: usize = 4 + 2 + 16 + 32;

pub fn encode(invite: &Invite) -> String {
    let mut raw = Vec::with_capacity(BODY + 4);
    raw.extend(invite.address.ip().octets());
    raw.extend(invite.address.port().to_be_bytes());
    raw.extend(invite.secret);
    raw.extend(invite.pin);
    let check = blake3::hash(&raw);
    raw.extend(&check.as_bytes()[..4]);
    let mut text = PREFIX.to_string();
    for part in raw.chunks(3) {
        let n = part.iter().fold(0u32, |n, b| n << 8 | *b as u32) << (8 * (3 - part.len()));
        for i in 0..=part.len() { text.push(LETTERS[(n >> (18 - 6 * i) & 63) as usize] as char); }
    }
    text
}

pub fn decode(text: &str) -> Res<Invite> {
    let wrong = || fault("code", "Кодът не е пълен или е сгрешен. Копирай го отново.");
    let text: String = text.chars().filter(|c| !c.is_whitespace()).collect();
    let body = text.strip_prefix(PREFIX).ok_or_else(wrong)?;
    if body.len() != (BODY + 4).div_ceil(3) * 4 - (3 - (BODY + 4) % 3) % 3 { return Err(wrong()); }
    let (mut raw, mut bits, mut held) = (Vec::with_capacity(BODY + 4), 0u32, 0);
    for letter in body.bytes() {
        let value = LETTERS.iter().position(|l| *l == letter).ok_or_else(wrong)? as u32;
        bits = bits << 6 | value; held += 6;
        if held >= 8 { held -= 8; raw.push((bits >> held) as u8); bits &= (1 << held) - 1; }
    }
    if bits != 0 || raw.len() != BODY + 4 || blake3::hash(&raw[..BODY]).as_bytes()[..4] != raw[BODY..] { return Err(wrong()); }
    let ip = Ipv4Addr::new(raw[0], raw[1], raw[2], raw[3]);
    Ok(Invite { address: SocketAddrV4::new(ip, u16::from_be_bytes([raw[4], raw[5]])), secret: raw[6..22].try_into().unwrap(), pin: raw[22..54].try_into().unwrap() })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Invite { Invite { address: "100.101.102.103:47821".parse().unwrap(), secret: [7; 16], pin: std::array::from_fn(|i| (i * 9) as u8) } }
    #[test]
    fn a_code_comes_back_the_same() {
        let text = encode(&sample());
        for text in [text.clone(), format!("  {}\r\n{} ", &text[..20], &text[20..])] {  // a mail program may break the line
            let back = decode(&text).unwrap();
            assert_eq!((back.address, back.secret, back.pin), (sample().address, sample().secret, sample().pin));
        }
    }
    #[test]
    fn any_changed_or_missing_letter_is_refused() {
        let text = encode(&sample());
        for i in 0..text.len() {
            let mut other = text.clone().into_bytes();
            other[i] = if other[i] == b'x' { b'y' } else { b'x' };
            assert!(decode(std::str::from_utf8(&other).unwrap()).is_err(), "letter {i}");
            assert!(decode(&text[..i]).is_err());
        }
        assert!(decode("").is_err() && decode("AA3-Щ").is_err());
    }
}
