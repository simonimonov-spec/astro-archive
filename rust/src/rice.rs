//! Rice coding of 16-bit pixels, the method of FITS tile compression (Pence, Seaman, White 2009):
//! the difference from the neighbour, in groups of 32 with the best parameter for each group.
//! The neighbour is the pixel before, or the one before it on a Bayer sensor (same colour).
//! A block needs nothing but itself, and what does not get smaller is sent as it is.
const GROUP: usize = 32;
const RAW: u32 = 15;  // group of plain 16-bit values

#[inline] fn sample(data: &[u8], i: usize) -> u16 { u16::from_be_bytes([data[2 * i], data[2 * i + 1]]) }
#[inline] fn fold(difference: u16) -> u16 { let d = difference as i16; ((d << 1) ^ (d >> 15)) as u16 }
#[inline] fn unfold(value: u16) -> u16 { (value >> 1) ^ (value & 1).wrapping_neg() }

struct Bits<'a> { out: &'a mut Vec<u8>, held: u64, count: u32 }
impl Bits<'_> {
    #[inline] fn put(&mut self, value: u32, bits: u32) {  // bits up to 32
        self.held = self.held << bits | value as u64; self.count += bits;
        if self.count >= 32 {
            self.count -= 32;
            self.out.extend_from_slice(&((self.held >> self.count) as u32).to_be_bytes());
        }
    }
    fn end(&mut self) { while self.count > 0 { let take = self.count.min(8); self.out.push(((self.held >> (self.count - take)) as u8) << (8 - take)); self.count -= take; } }
}

/// Of two distances the one with the smaller differences, seen in 16 places of the block.
fn distance(data: &[u8], n: usize) -> usize {
    let (mut one, mut two) = (0u64, 0u64);
    for part in 0..16 {
        let from = 2 + part * (n - 2) / 16;
        for i in from..(from + 256).min(n) {
            let now = sample(data, i);
            one += fold(now.wrapping_sub(sample(data, i - 1))) as u64;
            two += fold(now.wrapping_sub(sample(data, i - 2))) as u64;
        }
    }
    if two < one { 2 } else { 1 }
}

/// The packed block, or None when it would keep over 95 % of its size.
pub fn pack(data: &[u8]) -> Option<Vec<u8>> {
    let n = data.len() / 2;
    if n < 4096 { return None; }
    let limit = data.len() / 100 * 95;
    let step = distance(data, n);
    let mut out = Vec::with_capacity(limit + 4 * GROUP);
    out.push(step as u8);
    let mut bits = Bits { out: &mut out, held: 0, count: 0 };
    let mut values = [0u16; GROUP];
    let mut start = 0;
    while start < n {
        let size = GROUP.min(n - start);
        let mut sum = 0u32;
        for (j, value) in values[..size].iter_mut().enumerate() {
            let i = start + j;
            let before = if i >= step { sample(data, i - step) } else { 0 };
            *value = fold(sample(data, i).wrapping_sub(before));
            sum += *value as u32;
        }
        let mean = sum / size as u32;
        let k = (32 - mean.leading_zeros()).saturating_sub(1).min(14);
        let cost = values[..size].iter().map(|v| (*v as u32) >> k).sum::<u32>() + size as u32 * (k + 1);
        if cost >= size as u32 * 16 {
            bits.put(RAW, 4);
            for i in start..start + size { bits.put(sample(data, i) as u32, 16); }
        } else {
            bits.put(k, 4);
            for value in &values[..size] {
                let (mut high, low) = (*value as u32 >> k, *value as u32 & ((1 << k) - 1));
                while high >= 16 { bits.put(0, 16); high -= 16; }
                bits.put(1 << k | low, high + 1 + k);  // zeros, a one, the low bits: at most 30
            }
        }
        start += size;
        if bits.out.len() > limit * start / n + 1024 { return None; }  // it will not get there
    }
    bits.end();
    if data.len() % 2 == 1 { out.push(*data.last().unwrap()); }
    (out.len() <= limit).then_some(out)
}

struct Source<'a> { data: &'a [u8], at: usize, held: u64, count: u32 }
impl Source<'_> {
    #[inline] fn fill(&mut self) {
        if self.count <= 32 {
            if let Some(next) = self.data.get(self.at..self.at + 4) {
                self.held |= (u32::from_be_bytes(next.try_into().unwrap()) as u64) << (32 - self.count);
                self.at += 4; self.count += 32;
            } else {
                while self.count <= 56 && self.at < self.data.len() { self.held |= (self.data[self.at] as u64) << (56 - self.count); self.at += 1; self.count += 8; }
            }
        }
    }
    #[inline] fn take(&mut self, bits: u32) -> Option<u32> {  // bits up to 16
        self.fill();
        if self.count < bits { return None; }
        if bits == 0 { return Some(0); }
        let value = (self.held >> (64 - bits)) as u32;
        self.held <<= bits; self.count -= bits;
        Some(value)
    }
    #[inline] fn zeros(&mut self) -> Option<u32> {
        let mut total = 0;
        loop {
            self.fill();
            let zeros = self.held.leading_zeros();
            if zeros < self.count { self.held = self.held << zeros << 1; self.count -= zeros + 1; return Some(total + zeros); }
            total += self.count; self.held = 0; self.count = 0;
            if self.at >= self.data.len() || total > 1 << 16 { return None; }
        }
    }
}

/// The block of `length` bytes, or None for damaged data.
pub fn unpack(packed: &[u8], length: usize) -> Option<Vec<u8>> {
    let n = length / 2;
    let (step, body) = packed.split_first()?;
    let step = *step as usize;
    if !(1..=2).contains(&step) { return None; }
    let (body, odd) = if length % 2 == 1 { let (last, body) = body.split_last()?; (body, Some(*last)) } else { (body, None) };
    let mut source = Source { data: body, at: 0, held: 0, count: 0 };
    let mut out = vec![0u8; length];
    let (mut last, mut start) = ([0u16; 2], 0);  // last[i % step]: the neighbour of pixel i
    while start < n {
        let size = GROUP.min(n - start);
        let k = source.take(4)?;
        for i in start..start + size {
            let value = if k == RAW { source.take(16)? as u16 } else {
                let high = source.zeros()?;
                let folded = high.checked_shl(k).filter(|v| v >> k == high)? | source.take(k)?;
                last[i % step].wrapping_add(unfold(u16::try_from(folded).ok()?))
            };
            last[i % step] = value;
            out[2 * i..2 * i + 2].copy_from_slice(&value.to_be_bytes());
        }
        start += size;
    }
    if let Some(odd) = odd { out[length - 1] = odd; }
    Some(out)
}

#[cfg(test)]
pub mod tests {
    use super::*;
    pub struct Random(pub u64);
    impl Random { pub fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0 } }
    /// A frame-like picture: sky with noise, two colours in a row, some stars.
    pub fn sky(length: usize, seed: u64) -> Vec<u8> {
        let mut random = Random(seed | 1);
        let mut data = Vec::with_capacity(length + 1);
        for i in 0..length.div_ceil(2) {
            let noise = (0..4).map(|_| random.next() % 64).sum::<u64>() as u16;
            let star = if random.next() % 900 == 0 { 30000 } else { 0 };
            data.extend((1000 + (i % 2) as u16 * 700 + noise + star).to_be_bytes());
        }
        data.truncate(length);
        data
    }
    #[test]
    fn everything_comes_back_the_same() {
        let mut random = Random(5);
        let constant = vec![42u8; 1 << 16];
        let ends: Vec<u8> = (0..1 << 15).flat_map(|i| [0u16, 65535, 32768, 1][i % 4].to_be_bytes()).collect();
        let jumps: Vec<u8> = (0..1 << 15).flat_map(|i| (if i % 97 == 0 { 65535u16 } else { 3 }).to_be_bytes()).collect();
        let ramp: Vec<u8> = (0..1 << 15).flat_map(|i| (i as u16).wrapping_mul(3).to_be_bytes()).collect();
        let noise: Vec<u8> = (0..1 << 16).map(|_| random.next() as u8).collect();
        for (name, data, smaller) in [("sky", sky(1 << 20, 3), true), ("odd", sky(99_999, 4), true), ("constant", constant, true),
                                      ("jumps", jumps, true), ("ramp", ramp, true), ("ends", ends, false), ("noise", noise, false)] {
            let packed = pack(&data);
            assert_eq!(packed.is_some(), smaller, "{name}");
            if let Some(packed) = packed {
                assert!(packed.len() * 100 <= data.len() * 95, "{name}");
                assert!(unpack(&packed, data.len()).unwrap() == data, "{name}");
            }
        }
        assert!(pack(&[]).is_none() && pack(&[1, 2, 3]).is_none());
    }
    #[test]
    fn damaged_data_is_an_answer_not_a_crash() {
        let data = sky(1 << 16, 8);
        let packed = pack(&data).unwrap();
        let mut random = Random(77);
        for round in 0..3000 {
            let mut other = packed.clone();
            for _ in 0..1 + round % 4 { let at = random.next() as usize % other.len(); other[at] = random.next() as u8; }
            if round % 3 == 0 { other.truncate(random.next() as usize % other.len()); }
            if let Some(back) = unpack(&other, data.len()) { assert_eq!(back.len(), data.len()); }
        }
        assert!(unpack(&[], 10).is_none() && unpack(&[1], 10).is_none() && unpack(&[9, 0, 0], 2).is_none());
    }
}
