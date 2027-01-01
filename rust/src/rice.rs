//! Rice coding of 16-bit pixels, the method of FITS tile compression (Pence, Seaman, White 2009):
//! the difference from the neighbour, in groups of 32 with the best parameter for each group.
//! The neighbour is the pixel before, or the one before it on a Bayer sensor (same colour).
//!
//! Many cameras do not use all 65536 values: a 12-bit one gives only every 16th. Then the difference is counted in
//! possible values, not in units (histogram packing, Pinho 2002). A Seestar S50 gives every 16th too, but takes the mean
//! of its dark frames away, so each pixel has a remainder of its own, the same in all frames made with these darks.
//! Another such frame tells the remainders: of the 16 bits 4 are known, and are not sent.
//! What does not get smaller is sent as it is, and a group with any other value is coded in the ordinary way.
const GROUP: usize = 32;
const RAW: u32 = 15;  // group of plain 16-bit values
pub const PLAIN: u8 = 1;  // the codec of a block: ordinary differences
pub const OWN: u8 = 2;    // counted in the values this block has
pub const SHARED: u8 = 3; // counted in the values that the other frame allows for each pixel

/// A pixel as FITS means it, so that neighbouring values are neighbouring numbers.
#[inline] fn sample(data: &[u8], i: usize) -> u16 { u16::from_be_bytes([data[2 * i], data[2 * i + 1]]) ^ 0x8000 }
#[inline] fn fold(difference: i32) -> u32 { ((difference << 1) ^ (difference >> 31)) as u32 }
#[inline] fn unfold(value: u32) -> i32 { (value >> 1) as i32 ^ -((value & 1) as i32) }

/// The values that pixel `i` can have, in their order.
trait Steps {
    const SOME: bool = true;  // false: all
    fn has(&self, i: usize, value: u16) -> bool;
    /// The number of a value it has, and the number of the nearest one to any value.
    fn number(&self, i: usize, value: u16) -> i32;
    fn near(&self, i: usize, value: u16) -> i32;
    fn value(&self, i: usize, number: i32) -> Option<u16>;
}
struct All;
impl Steps for All {
    const SOME: bool = false;
    fn has(&self, _: usize, _: u16) -> bool { false }
    fn number(&self, _: usize, value: u16) -> i32 { value as i32 }
    fn near(&self, _: usize, value: u16) -> i32 { value as i32 }
    fn value(&self, _: usize, number: i32) -> Option<u16> { number.try_into().ok() }
}
/// Every value whose remainder by 16 is in `mask`.
struct Own { mask: u16, numbers: Vec<u16>, values: Vec<u16> }
impl Own {
    fn new(mask: u16) -> Self {
        let (mut numbers, mut values) = (Vec::with_capacity(1 << 16), Vec::with_capacity(1 << 16));
        for value in 0..=u16::MAX { numbers.push(values.len() as u16); if mask >> (value & 15) & 1 == 1 { values.push(value); } }
        Self { mask, numbers, values }
    }
}
impl Steps for Own {
    #[inline] fn has(&self, _: usize, value: u16) -> bool { self.mask >> (value & 15) & 1 == 1 }
    #[inline] fn number(&self, _: usize, value: u16) -> i32 { self.numbers[value as usize] as i32 }
    #[inline] fn near(&self, _: usize, value: u16) -> i32 { self.numbers[value as usize] as i32 }
    #[inline] fn value(&self, _: usize, number: i32) -> Option<u16> { self.values.get(usize::try_from(number).ok()?).copied() }
}
/// Every 16th value, counted from that of the same pixel in another frame.
struct Shared<'a>(&'a [u8]);
impl Shared<'_> { #[inline] fn rest(&self, i: usize) -> i32 { (self.0[2 * i + 1] & 15) as i32 } }
impl Steps for Shared<'_> {
    #[inline] fn has(&self, i: usize, value: u16) -> bool { (value & 15) as i32 == self.rest(i) }
    #[inline] fn number(&self, _: usize, value: u16) -> i32 { value as i32 >> 4 }
    #[inline] fn near(&self, i: usize, value: u16) -> i32 { (value as i32 + 8 - self.rest(i)) >> 4 }
    #[inline] fn value(&self, i: usize, number: i32) -> Option<u16> { number.checked_mul(16)?.checked_add(self.rest(i))?.try_into().ok() }
}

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
            one += now.abs_diff(sample(data, i - 1)) as u64;
            two += now.abs_diff(sample(data, i - 2)) as u64;
        }
    }
    if two < one { 2 } else { 1 }
}

/// Which codec saves most, seen in the same places, and for OWN the remainders by 16 that the block has.
fn codec(data: &[u8], n: usize, other: Option<&[u8]>) -> (u8, u16) {
    let places = || (0..16).flat_map(|part| { let from = part * (n - 256) / 16; (from..from + 256).step_by(GROUP).map(|at| at..at + GROUP) });
    let mut counts = [0u32; 16];
    for i in places().flatten() { counts[(sample(data, i) & 15) as usize] += 1; }
    let mask = (0..16).filter(|r| counts[*r] >= 64).fold(0u16, |mask, r| mask | 1 << r);  // at least one of 64 pixels
    let share = |has: &dyn Fn(usize) -> bool| places().filter(|group| group.clone().all(has)).count() as f64 / 128.0;
    let own = (16.0 / mask.count_ones().max(1) as f64).log2() * share(&|i| mask >> (sample(data, i) & 15) & 1 == 1);
    let shared = other.map_or(0.0, |other| 4.0 * share(&|i| Shared(other).has(i, sample(data, i))));
    if shared > own.max(0.1) { (SHARED, 0) } else if own > 0.1 { (OWN, mask) } else { (PLAIN, 0) }
}

/// The codec and the packed block, or None when it would keep over 95 % of its size. `steps`: the other side knows
/// all codecs. `other`: the same block of another frame, which the other side has.
pub fn pack(data: &[u8], steps: bool, other: Option<&[u8]>) -> Option<(u8, Vec<u8>)> {
    let n = data.len() / 2;
    if n < 4096 { return None; }
    let other = other.filter(|other| other.len() == data.len());
    let (codec, mask) = if steps { codec(data, n, other) } else { (PLAIN, 0) };
    let mut out = Vec::with_capacity(data.len() + 4 * GROUP);
    out.push(distance(data, n) as u8);
    let packed = match codec {
        OWN => { out.extend(mask.to_le_bytes()); write(data, &Own::new(mask), out) }
        SHARED => write(data, &Shared(other?), out),
        _ => write(data, &All, out),
    };
    packed.map(|packed| (codec, packed))
}
fn write<S: Steps>(data: &[u8], steps: &S, mut out: Vec<u8>) -> Option<Vec<u8>> {
    let (n, step, limit) = (data.len() / 2, out[0] as usize, data.len() / 100 * 95);
    let mut bits = Bits { out: &mut out, held: 0, count: 0 };
    let mut values = [0u32; GROUP];
    let mut start = 0;
    while start < n {
        let size = GROUP.min(n - start);
        let some = S::SOME && (start..start + size).all(|i| steps.has(i, sample(data, i)));
        if S::SOME { bits.put(some as u32, 1); }
        let mut sum = 0u32;
        for (j, value) in values[..size].iter_mut().enumerate() {
            let i = start + j;
            let (now, before) = (sample(data, i), if i >= step { sample(data, i - step) } else { 0x8000 });
            *value = fold(if some { steps.number(i, now) - steps.near(i, before) } else { now.wrapping_sub(before) as i16 as i32 });
            sum += *value;
        }
        let mean = sum / size as u32;
        let k = (32 - mean.leading_zeros()).saturating_sub(1).min(14);
        let cost = values[..size].iter().map(|v| v >> k).sum::<u32>() + size as u32 * (k + 1);
        if cost >= size as u32 * 16 {
            bits.put(RAW, 4);
            for i in start..start + size { bits.put((sample(data, i) ^ 0x8000) as u32, 16); }
        } else {
            bits.put(k, 4);
            for value in &values[..size] {
                let (mut high, low) = (value >> k, value & ((1 << k) - 1));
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

/// The block of `length` bytes, or None for damaged data. `other`: the block that SHARED was made with.
pub fn unpack(codec: u8, packed: &[u8], length: usize, other: Option<&[u8]>) -> Option<Vec<u8>> {
    let (step, body) = packed.split_first()?;
    let step = *step as usize;
    if !(1..=2).contains(&step) { return None; }
    match codec {
        PLAIN => read(body, length, step, &All),
        OWN => { let (mask, body) = body.split_first_chunk()?; read(body, length, step, &Own::new(u16::from_le_bytes(*mask))) }
        SHARED => read(body, length, step, &Shared(other.filter(|other| other.len() == length)?)),
        _ => None,
    }
}
fn read<S: Steps>(body: &[u8], length: usize, step: usize, steps: &S) -> Option<Vec<u8>> {
    let n = length / 2;
    let (body, odd) = if length % 2 == 1 { let (last, body) = body.split_last()?; (body, Some(*last)) } else { (body, None) };
    let mut source = Source { data: body, at: 0, held: 0, count: 0 };
    let mut out = vec![0u8; length];
    let (mut last, mut start) = ([0x8000u16; 2], 0);  // last[i % step]: the neighbour of pixel i
    while start < n {
        let size = GROUP.min(n - start);
        let some = S::SOME && source.take(1)? == 1;
        let k = source.take(4)?;
        for i in start..start + size {
            let before = last[i % step];
            let value = if k == RAW { source.take(16)? as u16 ^ 0x8000 } else {
                let high = source.zeros()?;
                let folded = high.checked_shl(k).filter(|v| v >> k == high)? | source.take(k)?;
                if some { steps.value(i, steps.near(i, before).checked_add(unfold(folded))?)? }
                else { before.wrapping_add(unfold(u16::try_from(folded).ok()? as u32) as u16) }
            };
            last[i % step] = value;
            out[2 * i..2 * i + 2].copy_from_slice(&(value ^ 0x8000).to_be_bytes());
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
            for (steps, other) in [(false, None), (true, None), (true, Some(&data[..])), (true, Some(&data[1..]))] {
                let packed = pack(&data, steps, other);
                let itself = other.is_some_and(|other| other == data);  // as the other frame: 12 of the 16 bits are left of anything
                assert_eq!(packed.is_some(), smaller || itself || steps && name == "ends", "{name}");
                if let Some((codec, packed)) = packed {
                    assert!(packed.len() * 100 <= data.len() * 95 && (steps || codec == PLAIN), "{name}");
                    assert!(unpack(codec, &packed, data.len(), other).unwrap() == data, "{name}");
                }
            }
        }
        assert!(pack(&[], true, None).is_none() && pack(&[1, 2, 3], true, Some(&[1, 2, 3])).is_none());
    }
    /// A frame of a 12-bit camera; `darks`: what is taken away from each pixel, in fifths of a step, as a Seestar S50 does.
    pub fn stepped(pixels: usize, seed: u64, darks: Option<u64>) -> Vec<u8> {
        let (mut random, mut dark) = (Random(seed | 1), Random(darks.unwrap_or(1) | 1));
        (0..pixels).flat_map(|i| {
            let light = 100 + (i % 2) as u64 * 40 + (0..4).map(|_| random.next() % 8).sum::<u64>();
            let star = if random.next() % 900 == 0 { 9000 } else { 0 };  // the brightest have no step: all become 65535
            let value = ((light + star) * 16 + 400 - if darks.is_some() { dark.next() % 125 * 16 / 5 } else { 0 }).min(65535) as u16;
            (value ^ 0x8000).to_be_bytes()
        }).collect()
    }
    #[test]
    fn the_steps_of_a_camera_are_not_sent() {
        let size = |data: &[u8], steps, other| { let (codec, packed) = pack(data, steps, other).unwrap(); assert!(unpack(codec, &packed, data.len(), other).unwrap() == data); (codec, packed.len() as f64 * 8.0 / (data.len() / 2) as f64) };
        let plain = stepped(300_000, 3, None);
        let ((a, before), (b, after)) = (size(&plain, false, None), size(&plain, true, None));
        assert!((a, b) == (PLAIN, OWN) && after < before - 3.0, "{before} {after}");
        let (one, two) = (stepped(300_000, 3, Some(9)), stepped(300_000, 4, Some(9)));
        let (before, (a, own), (b, shared)) = (size(&one, false, None).1, size(&one, true, None), size(&one, true, Some(&two)));
        assert!((a, b) == (OWN, SHARED) && own < before - 1.0 && shared < before - 3.0, "{before} {own} {shared}");
        let strange = stepped(300_000, 5, Some(77));  // made with other darks: of no use, and no harm
        assert_eq!(size(&one, true, Some(&strange)).0, OWN);
        let (codec, packed) = pack(&one, true, Some(&two)).unwrap();
        assert!(unpack(codec, &packed, one.len(), None).is_none() && unpack(codec, &packed, one.len(), Some(&two[2..])).is_none());
        assert!(unpack(codec, &packed, one.len(), Some(&strange)).is_none_or(|other| other != one));
    }
    #[test]
    fn damaged_data_is_an_answer_not_a_crash() {
        let data = sky(1 << 16, 8);
        let (one, two) = (stepped(1 << 15, 3, Some(9)), stepped(1 << 15, 4, Some(9)));
        for (data, frame) in [(&data, None), (&one, None), (&one, Some(&two[..]))] {
        let (codec, packed) = pack(data, true, frame).unwrap();
        let mut random = Random(77);
        for round in 0..3000 {
            let mut other = packed.clone();
            for _ in 0..1 + round % 4 { let at = random.next() as usize % other.len(); other[at] = random.next() as u8; }
            if round % 3 == 0 { other.truncate(random.next() as usize % other.len()); }
            if let Some(back) = unpack(codec, &other, data.len(), frame) { assert_eq!(back.len(), data.len()); }
        }
        }
        for codec in 0..9 { assert!(unpack(codec, &[], 10, None).is_none() && unpack(codec, &[1], 10, None).is_none() && unpack(codec, &[9, 0, 0], 2, None).is_none()); }
    }
}
