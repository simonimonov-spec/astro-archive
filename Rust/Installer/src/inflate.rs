//! DEFLATE (RFC 1951), decoded with canonical Huffman counts as in Mark Adler's puff.c, with a table
//! for the short codes. Every file is checked by SHA-256 afterwards; damaged input is an error.

const SHORT: usize = 10;

struct Bits<'a> {
    data: &'a [u8],
    at: usize,
    held: u64,
    count: u32,
}

impl Bits<'_> {
    /// Fills up to 56 bits; past the end of the data zeros are given and `take` notices.
    fn fill(&mut self) {
        while self.count <= 48 && self.at < self.data.len() {
            self.held |= u64::from(self.data[self.at]) << self.count;
            self.at += 1;
            self.count += 8;
        }
    }
    fn take(&mut self, n: u32) -> Result<usize, &'static str> {
        if self.count < n {
            self.fill();
            if self.count < n {
                return Err("the data ends early");
            }
        }
        let value = self.held & ((1 << n) - 1);
        self.held >>= n;
        self.count -= n;
        Ok(value as usize)
    }
}

struct Codes {
    short: Vec<u16>, // symbol << 4 | length, 0 = a longer code
    counts: [u16; 16],
    symbols: Vec<u16>,
}

impl Codes {
    fn new(lengths: &[u8]) -> Result<Codes, &'static str> {
        let mut counts = [0u16; 16];
        for &l in lengths {
            counts[l as usize] += 1;
        }
        counts[0] = 0;
        let (mut left, mut first, mut next, mut start) = (1i32, 0u32, [0u32; 16], [0u16; 16]);
        for l in 1..16 {
            left = left * 2 - i32::from(counts[l]);
            if left < 0 {
                return Err("wrong code lengths");
            }
            first = (first + u32::from(counts[l - 1])) << 1;
            next[l] = first;
            start[l] = start[l - 1] + counts[l - 1];
        }
        let mut codes = Codes { short: vec![0; 1 << SHORT], counts, symbols: vec![0; lengths.len()] };
        for (symbol, &l) in lengths.iter().enumerate().filter(|(_, l)| **l > 0) {
            let l = l as usize;
            codes.symbols[start[l] as usize] = symbol as u16;
            start[l] += 1;
            if l <= SHORT {
                let mut at = (next[l].reverse_bits() >> (32 - l)) as usize;
                while at < 1 << SHORT {
                    codes.short[at] = (symbol as u16) << 4 | l as u16;
                    at += 1 << l;
                }
            }
            next[l] += 1;
        }
        Ok(codes)
    }

    fn next(&self, bits: &mut Bits) -> Result<usize, &'static str> {
        if bits.count < 15 {
            bits.fill();
        }
        let found = self.short[bits.held as usize & ((1 << SHORT) - 1)];
        if found != 0 {
            bits.take(u32::from(found & 15))?;
            return Ok((found >> 4) as usize);
        }
        let (mut code, mut first, mut index) = (0i32, 0i32, 0i32);
        for l in 1..16 {
            code |= bits.take(1)? as i32;
            let count = i32::from(self.counts[l]);
            if code - first < count {
                return Ok(self.symbols[(index + code - first) as usize] as usize);
            }
            index += count;
            first = (first + count) << 1;
            code <<= 1;
        }
        Err("an unknown code")
    }
}

const LENGTH: [(u16, u8); 29] = [
    (3, 0), (4, 0), (5, 0), (6, 0), (7, 0), (8, 0), (9, 0), (10, 0), (11, 1), (13, 1), (15, 1), (17, 1), (19, 2), (23, 2), (27, 2),
    (31, 2), (35, 3), (43, 3), (51, 3), (59, 3), (67, 4), (83, 4), (99, 4), (115, 4), (131, 5), (163, 5), (195, 5), (227, 5), (258, 0),
];
const DISTANCE: [(u16, u8); 30] = [
    (1, 0), (2, 0), (3, 0), (4, 0), (5, 1), (7, 1), (9, 2), (13, 2), (17, 3), (25, 3), (33, 4), (49, 4), (65, 5), (97, 5), (129, 6),
    (193, 6), (257, 7), (385, 7), (513, 8), (769, 8), (1025, 9), (1537, 9), (2049, 10), (3073, 10), (4097, 11), (6145, 11), (8193, 12),
    (12289, 12), (16385, 13), (24577, 13),
];

/// Unpacks a whole stream that must give exactly `size` bytes.
pub fn inflate(data: &[u8], size: usize) -> Result<Vec<u8>, &'static str> {
    let mut bits = Bits { data, at: 0, held: 0, count: 0 };
    let mut out = Vec::with_capacity(size);
    loop {
        let last = bits.take(1)? == 1;
        match bits.take(2)? {
            0 => {
                bits.take(bits.count % 8)?;
                let (length, check) = (bits.take(16)?, bits.take(16)?);
                if length != !check & 0xffff {
                    return Err("a wrong stored block");
                }
                let from = bits.at - bits.count as usize / 8;
                let block = data.get(from..from + length).ok_or("the data ends early")?;
                if out.len() + length > size {
                    return Err("more data than expected");
                }
                out.extend_from_slice(block);
                bits = Bits { data, at: from + length, held: 0, count: 0 };
            }
            1 => {
                let mut lengths = [8u8; 288];
                lengths[144..256].fill(9);
                lengths[256..280].fill(7);
                block(&mut bits, &mut out, size, &Codes::new(&lengths)?, &Codes::new(&[5; 30])?)?;
            }
            2 => {
                let (literals, distances, count) = (bits.take(5)? + 257, bits.take(5)? + 1, bits.take(4)? + 4);
                if literals > 286 || distances > 30 {
                    return Err("too many codes");
                }
                let mut lengths = [0u8; 316];
                for &at in &[16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15][..count] {
                    lengths[at] = bits.take(3)? as u8;
                }
                let codes = Codes::new(&lengths[..19])?;
                lengths = [0; 316];
                let mut at = 0;
                while at < literals + distances {
                    let (value, times) = match codes.next(&mut bits)? {
                        16 if at == 0 => return Err("nothing to repeat"),
                        16 => (lengths[at - 1], 3 + bits.take(2)?),
                        17 => (0, 3 + bits.take(3)?),
                        18 => (0, 11 + bits.take(7)?),
                        length => (length as u8, 1),
                    };
                    lengths.get_mut(at..at + times).filter(|_| at + times <= literals + distances).ok_or("too many lengths")?.fill(value);
                    at += times;
                }
                let (first, second) = lengths[..literals + distances].split_at(literals);
                block(&mut bits, &mut out, size, &Codes::new(first)?, &Codes::new(second)?)?;
            }
            _ => return Err("an unknown block"),
        }
        if last {
            return if out.len() == size { Ok(out) } else { Err("less data than expected") };
        }
    }
}

fn block(bits: &mut Bits, out: &mut Vec<u8>, size: usize, literals: &Codes, distances: &Codes) -> Result<(), &'static str> {
    loop {
        let symbol = literals.next(bits)?;
        if symbol == 256 {
            return Ok(());
        }
        if symbol < 256 {
            if out.len() == size {
                return Err("more data than expected");
            }
            out.push(symbol as u8);
            continue;
        }
        let (base, extra) = *LENGTH.get(symbol - 257).ok_or("an unknown length")?;
        let length = base as usize + bits.take(u32::from(extra))?;
        let (base, extra) = *DISTANCE.get(distances.next(bits)?).ok_or("an unknown distance")?;
        let distance = base as usize + bits.take(u32::from(extra))?;
        if distance > out.len() || out.len() + length > size {
            return Err("a copy out of bounds");
        }
        let from = out.len() - distance;
        if distance >= length {
            out.extend_from_within(from..from + length);
        } else {
            for i in 0..length {
                out.push(out[from + i]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::inflate;

    /// zlib itself made these (tests/make_vectors.py): stored, fixed and dynamic blocks, long codes, overlapping copies.
    const VECTORS: &[u8] = include_bytes!("../tests/deflate.bin");

    fn vectors() -> Vec<(&'static [u8], &'static [u8])> {
        let (mut rest, mut all) = (VECTORS, vec![]);
        while !rest.is_empty() {
            let packed = u32::from_le_bytes(rest[..4].try_into().unwrap()) as usize;
            let plain = u32::from_le_bytes(rest[4..8].try_into().unwrap()) as usize;
            all.push((&rest[8..8 + packed], &rest[8 + packed..8 + packed + plain]));
            rest = &rest[8 + packed + plain..];
        }
        all
    }

    #[test]
    fn same_as_zlib() {
        assert!(vectors().len() >= 12);
        for (packed, plain) in vectors() {
            assert!(inflate(packed, plain.len()).as_deref() == Ok(plain), "{} bytes", plain.len());
        }
    }

    #[test]
    fn damaged_input_is_an_error_not_a_crash() {
        for (packed, plain) in vectors() {
            assert!(inflate(packed, plain.len() + 1).is_err());
            assert!(plain.is_empty() || inflate(packed, plain.len() - 1).is_err());
            for cut in (0..packed.len()).step_by(packed.len() / 40 + 1) {
                assert!(inflate(&packed[..cut], plain.len()).is_err(), "cut at {cut}");
            }
            let mut broken = packed.to_vec();
            for at in (0..packed.len()).step_by(packed.len() / 200 + 1) {
                broken[at] ^= 0x5a;
                let _ = inflate(&broken, plain.len());
                broken[at] ^= 0x5a;
            }
        }
    }
}
