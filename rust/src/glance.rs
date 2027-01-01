//! A small copy of a FITS picture with 16-bit pixels, for the first look while the whole file is still on its way.
//! Every pixel is the mean of its neighbours of the same colour, so the colours of a Bayer sensor stay where they are,
//! and the header is the one of the file. The means are counted in steps of half their noise (BSCALE says it): this is not
//! seen, and halves the copy (Pence, White, Seaman 2010). A mean has less noise, and the program takes the automatic brightness from
//! the noise, so after the picture come the values of the whole one in their order: a few thousand of each colour say how
//! bright it is and how noisy, and the picture does not change when the file comes.
use crate::files::read_exact;
use std::fs::File;
use std::io;
use std::thread;

const PIXELS: f64 = 250_000.0;
const VALUES: u64 = 4096;
const EDGE: usize = 2400;  // the program makes a picture with a longer side smaller before it shows it (Interface/image_window.py)
const RECORD: usize = 2880;
const HEADER: u64 = 23 * RECORD as u64;  // a longer header would be half of the copy

/// Where the pixels are. `pair` is 2 when the colours alternate.
struct Picture { at: u64, width: usize, height: usize, planes: usize, pair: usize }

fn value<'a>(header: &'a [u8], name: &str) -> Option<&'a str> {
    let card = header.chunks_exact(80).find(|c| c[..8].trim_ascii_end() == name.as_bytes() && &c[8..10] == b"= ")?;
    str::from_utf8(&card[10..]).ok()?.split('/').next().map(str::trim)
}
fn picture(header: &[u8], size: u64) -> Option<(Picture, usize)> {
    let end = header.chunks_exact(80).position(|c| c.trim_ascii_end() == b"END")? * 80;
    let cards = &header[..end];
    let number = |name: &str| value(cards, name)?.parse::<usize>().ok();
    if value(cards, "SIMPLE")? != "T" || number("BITPIX")? != 16 || value(cards, "BLANK").is_some() { return None; }
    let planes = match number("NAXIS")? { 2 => 1, 3 => number("NAXIS3")?, _ => return None };
    let bayer = planes == 1 && value(cards, "BAYERPAT").is_some();
    let (width, height) = (number("NAXIS1")?, number("NAXIS2")?);
    if ![1, 3].contains(&planes) || !(16..=100_000).contains(&width) || !(16..=100_000).contains(&height) { return None; }
    if bayer && height % 2 == 1 { return None; }  // the program counts the colours from the last row in some files
    let at = (end + 80).next_multiple_of(RECORD) as u64;
    (at + (width * height * planes * 2) as u64 <= size).then_some((Picture { at, width, height, planes, pair: 1 + bayer as usize }, end))
}
/// The colours (0 red, 1 green, 2 blue) of the first 2 × 2 pixels, as bayer_info of the program reads them.
fn colours(cards: &[u8], height: usize) -> Option<[usize; 4]> {
    let word = |name: &str| value(cards, name).unwrap_or("").trim_matches(['\'', ' ']).to_ascii_uppercase();
    let offset = |name: &str| (word(name).parse::<f64>().unwrap_or(0.0) as i64 & 1) as usize;
    let (pattern, x) = (word("BAYERPAT"), offset("XBAYROFF"));
    let y = offset("YBAYROFF") + if word("ROWORDER") == "BOTTOM-UP" { height - 1 } else { 0 };
    ["RGGB", "BGGR", "GRBG", "GBRG"].contains(&pattern.as_str()).then(|| std::array::from_fn(|i| match pattern.as_bytes()[(i / 2 + y) % 2 * 2 + (i + x) % 2] { b'R' => 0, b'G' => 1, _ => 2 }))
}
fn number(name: &str, n: impl std::fmt::Display) -> Vec<u8> { format!("{name:<8}= {n:>20}{:50}", "").into_bytes() }

impl Picture {
    /// How many pixels become one, for a copy with about so many.
    fn step(&self, pixels: f64) -> usize { ((self.width * self.height * self.planes) as f64 / pixels).sqrt().ceil() as usize }
    fn side(&self, length: usize, step: usize) -> usize { length / (step * self.pair) * self.pair }
    /// The mean of `step` × `step` pixels of one colour.
    fn smaller(&self, file: &File, step: usize) -> io::Result<Vec<u8>> {
        let (pair, span) = (self.pair, step * self.pair);
        let (across, count) = (self.side(self.width, step), (step * step) as i32);
        let (mut out, mut row) = (Vec::new(), vec![0; across * step * 2]);
        for plane in 0..self.planes {
            for y in 0..self.side(self.height, step) {
                let mut sums = vec![0i32; across];
                for part in 0..step {
                    let line = plane * self.height + y / pair * span + y % pair + part * pair;
                    read_exact(file, &mut row, self.at + (line * self.width * 2) as u64)?;
                    for (from, into) in row.chunks_exact(2 * span).zip(sums.chunks_exact_mut(pair)) {
                        for (i, pixel) in from.chunks_exact(2).enumerate() { into[i & (pair - 1)] += i16::from_be_bytes([pixel[0], pixel[1]]) as i32; }
                    }
                }
                for sum in sums { out.extend(((sum + count / 2).div_euclid(count) as i16).to_be_bytes()); }
            }
        }
        out.resize(out.len().next_multiple_of(RECORD), 0);
        Ok(out)
    }
    /// VALUES of each colour, from the lowest to the highest, of the picture as the program makes it for the screen (demosaic
    /// and reduce in Rust/Imaging/src/display.rs). In eighths, for a colour is the mean of up to eight parts. Of a big picture
    /// only some lines are read, as the program too looks at about 500 000 places; an odd number apart, for both kinds of line.
    fn values(&self, file: &File, colours: Option<[usize; 4]>) -> io::Result<Vec<u8>> {
        const ZERO: i32 = 8 << 15;
        let (width, step) = (self.width, self.width.max(self.height).div_ceil(EDGE));
        let every = (width / step * (self.height / step) / 500_000).max(1) - 1 | 1;
        let mut counts = vec![vec![0u32; 8 << 16]; if colours.is_some() { 3 } else { self.planes }];
        let mut add = |colour: usize, eighths: i32| counts[colour][(eighths + ZERO) as usize] += 1;
        let mut bytes = vec![0; 2 * width];
        let mut read = |line: usize, row: &mut Vec<i32>| {
            read_exact(file, &mut bytes, self.at + (line * width * 2) as u64)?;
            row.clear();
            row.extend(bytes.chunks_exact(2).map(|p| i16::from_be_bytes([p[0], p[1]]) as i32));
            io::Result::Ok(())
        };
        if let (1, Some(colours)) = (step, colours) {
            let (mut above, mut row, mut below) = (vec![], vec![], vec![]);
            for y in (1..self.height - 1).step_by(every) {
                read(y - 1, &mut above)?; read(y, &mut row)?; read(y + 1, &mut below)?;
                for x in 1..width - 1 {
                    let colour = |y: usize, x: usize| colours[y % 2 * 2 + x % 2];
                    let corners = above[x - 1] + above[x + 1] + below[x - 1] + below[x + 1];
                    let (beside, over) = (row[x - 1] + row[x + 1], above[x] + below[x]);
                    match colour(y, x) {
                        1 => { add(1, 4 * row[x] + corners); add(colour(y, x + 1), 4 * beside); add(colour(y + 1, x), 4 * over); }
                        own => { add(own, 8 * row[x]); add(1, 2 * (beside + over)); add(2 - own, 2 * corners); }
                    }
                }
            }
        } else {
            let mut row = vec![];
            for plane in 0..self.planes {
                for line in (0..self.height / step).step_by(every) {
                    let mut sums = vec![[(0, 0); 3]; width / step];
                    for y in line * step..(line + 1) * step {
                        read(plane * self.height + y, &mut row)?;
                        for (x, value) in row[..width / step * step].iter().enumerate() {
                            let (sum, count) = &mut sums[x / step][colours.map_or(plane, |c| c[y % 2 * 2 + x % 2])];
                            *sum += value; *count += 1;
                        }
                    }
                    for (colour, (sum, count)) in sums.iter().flat_map(|s| s.iter().enumerate()) { if *count > 0 { add(colour, (8 * sum + count / 2).div_euclid(*count)); } }
                }
            }
        }
        let mut out = Vec::new();
        for counts in counts {
            let all: u64 = counts.iter().map(|n| *n as u64).sum();
            let (mut at, mut passed) = (0, 0);
            for i in 0..VALUES {
                let place = i * (all - 1) / (VALUES - 1);
                while passed + counts[at] as u64 <= place { passed += counts[at] as u64; at += 1; }
                out.extend((at as i32 - ZERO).to_be_bytes());
            }
        }
        out.resize(out.len().next_multiple_of(RECORD), 0);
        Ok(out)
    }
}

/// Half of the noise in whole units. The noise: from the differences between neighbours of one colour.
fn rounding(pixels: &[u8], pair: usize) -> i32 {
    let value = |i: usize| i16::from_be_bytes([pixels[2 * i], pixels[2 * i + 1]]) as i32;
    let mut differences: Vec<_> = (pair..pixels.len() / 2).step_by(7).map(|i| (value(i) - value(i - pair)).abs()).collect();
    let middle = differences.len() / 2;
    let noise = *differences.select_nth_unstable(middle).1 as f64 * 1.4826 / 2f64.sqrt();
    ((noise / 2.0) as i32).max(1)
}
fn rounded(mut pixels: Vec<u8>, pair: usize) -> (Vec<u8>, i32) {
    let step = rounding(&pixels, pair);
    for pixel in pixels.as_chunks_mut().0 { *pixel = ((i16::from_be_bytes(*pixel) as i32 + step / 2).div_euclid(step) as i16).to_be_bytes(); }
    (pixels, step)
}

/// None for another kind of file, and for a picture that is small itself.
pub fn of(file: &File, size: u64) -> io::Result<Option<Vec<u8>>> {
    let mut header = vec![0; size.min(HEADER) as usize];
    read_exact(file, &mut header, 0)?;
    let Some((picture, end)) = picture(&header, size) else { return Ok(None) };
    let step = picture.step(PIXELS);
    if step < 2 || picture.side(picture.width.min(picture.height), step) == 0 { return Ok(None); }
    let close = |mut cards: Vec<u8>| { cards.extend(format!("{:80}", "END").bytes()); cards.resize(cards.len().next_multiple_of(RECORD), b' '); cards };
    let header = &header[..end];
    let scale = |name: &str, usual: f64| value(header, name).and_then(|v| v.parse().ok()).unwrap_or(usual);
    let colours = colours(header, picture.height);
    let (pixels, values) = thread::scope(|scope| { let values = scope.spawn(|| picture.values(file, colours)); (picture.smaller(file, step), values.join().unwrap()) });
    let (pixels, units) = rounded(pixels?, picture.pair);
    let mut cards = header.to_vec();
    for (name, n) in [("NAXIS1", picture.side(picture.width, step) as f64), ("NAXIS2", picture.side(picture.height, step) as f64), ("BSCALE", scale("BSCALE", 1.0) * units as f64)] {
        let card = number(name, n);
        match cards.chunks_exact_mut(80).find(|old| old[..10] == card[..10]) {
            Some(old) => old.copy_from_slice(&card),
            None => cards.extend(card),
        }
    }
    let planes = if colours.is_some() { 3 } else { picture.planes };
    let mut more = format!("{:80}", "XTENSION= 'IMAGE   '").into_bytes();
    for (name, n) in [("BITPIX", 32), ("NAXIS", 3), ("NAXIS1", VALUES), ("NAXIS2", 1), ("NAXIS3", planes as u64), ("PCOUNT", 0), ("GCOUNT", 1)] { more.extend(number(name, n)); }
    more.extend([number("BZERO", scale("BZERO", 0.0)), number("BSCALE", scale("BSCALE", 1.0) / 8.0)].concat());
    Ok(Some([close(cards), pixels, close(more), values?].concat()))
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::tests::Folder;
    /// A FITS picture where the pixel at (x, y) of a plane is `at(x, y, plane)`.
    pub fn fits(width: usize, height: usize, planes: usize, bayer: bool, at: impl Fn(usize, usize, usize) -> i16) -> Vec<u8> {
        let mut text = format!("{:80}{:80}{:80}", "SIMPLE  =                    T", "BITPIX  =                   16", format!("NAXIS   = {:>20}", if planes > 1 { 3 } else { 2 }));
        for (i, n) in [width, height, planes].into_iter().enumerate().take(if planes > 1 { 3 } else { 2 }) { text += &format!("{:80}", format!("NAXIS{}  = {n:>20}", i + 1)); }
        text += &format!("{:80}{:80}", "BZERO   =                32768", "OBJECT  = 'M 45    '           / the thing");
        if bayer { text += &format!("{:80}", "BAYERPAT= 'GRBG    '"); }
        text += &format!("{:80}", "END");
        let mut file = text.into_bytes();
        file.resize(file.len().next_multiple_of(RECORD), b' ');
        for plane in 0..planes { for y in 0..height { for x in 0..width { file.extend(at(x, y, plane).to_be_bytes()); } } }
        file.resize(file.len().next_multiple_of(RECORD), 0);
        file
    }
    fn of_bytes(data: &[u8]) -> Option<Vec<u8>> {
        let folder = Folder::new();
        std::fs::write(folder.0.join("a"), data).unwrap();
        of(&File::open(folder.0.join("a")).unwrap(), data.len() as u64).unwrap()
    }
    fn pixel(data: &[u8], at: usize) -> i16 { i16::from_be_bytes([data[at], data[at + 1]]) }
    #[test]
    fn the_colours_stay_and_the_mean_is_right() {
        // the four colours are far apart, and grow to the right: a mix of two would be seen
        let colour = |x: usize, y: usize| -30000 + 10000 * (2 * (y % 2) + x % 2) as i16;
        let small = of_bytes(&fits(1920, 1080, 1, true, |x, y, _| colour(x, y) + (x / 2) as i16)).unwrap();
        let (picture, _) = picture(&small, small.len() as u64).unwrap();
        assert_eq!((picture.width, picture.height, picture.pair, value(&small, "OBJECT")), (640, 360, 2, Some("'M 45    '")));
        for (x, y) in [(0, 0), (1, 0), (0, 1), (1, 1), (639, 359), (320, 7)] {
            assert_eq!(pixel(&small, picture.at as usize + 2 * (y * 640 + x)), colour(x, y) + (x / 2 * 3 + 1) as i16, "{x} {y}");
        }
        let more = &small[(picture.at as usize + 2 * 640 * 360).next_multiple_of(RECORD)..];
        assert!(more.starts_with(b"XTENSION= 'IMAGE   '") && value(more, "BZERO") == Some("32768") && value(more, "BSCALE") == Some("0.125"));
    }
    /// The values after the picture: [lowest, middle, highest] of each colour, in units of the file.
    fn range(small: &[u8]) -> Vec<[f64; 3]> {
        let (picture, _) = picture(small, small.len() as u64).unwrap();
        let more = &small[(picture.at as usize + 2 * picture.width * picture.height * picture.planes).next_multiple_of(RECORD)..];
        let (many, planes) = (VALUES as usize, value(more, "NAXIS3").unwrap().parse::<usize>().unwrap());
        assert_eq!(more.len(), RECORD + (4 * many * planes).next_multiple_of(RECORD));
        (0..planes).map(|p| [0, many / 2, many - 1].map(|i| i32::from_be_bytes(more[RECORD + 4 * (p * many + i)..][..4].try_into().unwrap()) as f64 / 8.0)).collect()
    }
    #[test]
    fn the_brightness_is_that_of_the_whole_picture() {
        // GRBG: green 200 and 210, red 1000 and on, blue -500; a green pixel takes half of the other green around it
        let at = |x: usize, y: usize, _: usize| match (y % 2, x % 2) { (0, 0) => 200, (0, 1) => 1000 + (x / 2) as i16, (1, 0) => -500, _ => 210 };
        assert_eq!(range(&of_bytes(&fits(1920, 1080, 1, true, at)).unwrap()), [[1000.0, 1479.5, 1958.5], [205.0; 3], [-500.0; 3]]);  // without the pixels at the edge
        let turned = String::from_utf8_lossy(&fits(1920, 1080, 1, true, |_, _, _| 0)[..RECORD]).replace(&format!("{:80}", "END"), &format!("{:80}{:80}", "ROWORDER= 'BOTTOM-UP'", "END"));
        assert_eq!((colours(turned.as_bytes(), 1080), colours(turned.as_bytes(), 1081)), (Some([2, 1, 1, 0]), Some([1, 0, 2, 1])));
        // 4000 wide: the program makes it two times smaller, and a block has one red, two green and one blue
        assert_eq!(range(&of_bytes(&fits(4000, 1000, 1, true, at)).unwrap()), [[1000.0, 2000.0, 2999.0], [205.0; 3], [-500.0; 3]]);
        assert_eq!(range(&of_bytes(&fits(1000, 800, 3, false, |x, _, plane| (x + 1000 * plane) as i16)).unwrap()), [0.0, 1000.0, 2000.0].map(|n| [n, n + 500.0, n + 999.0]));
        assert_eq!(range(&of_bytes(&fits(1000, 999, 1, false, |x, _, _| x as i16)).unwrap()), [[0.0, 500.0, 999.0]]);
    }
    #[test]
    fn rounding_stays_under_the_noise() {
        let mut random = crate::rice::tests::Random(5);
        let mut noisy = |size: u64| (0..40_000).flat_map(|_| ((0..4).map(|_| random.next() % size).sum::<u64>() as i16 - 300).to_be_bytes()).collect::<Vec<_>>();
        for size in [1, 4, 16, 32, 2000] {  // the noise is 0.58 of the size
            let pixels = noisy(size);
            let (smaller, step) = rounded(pixels.clone(), 2);
            assert!((step as f64 - (size as f64 * 0.29).max(1.0)).abs() <= 1.0 + size as f64 * 0.02, "{size} {step}");
            for (a, b) in pixels.chunks_exact(2).zip(smaller.chunks_exact(2)) {
                let (a, b) = (i16::from_be_bytes([a[0], a[1]]) as i32, i16::from_be_bytes([b[0], b[1]]) as i32);
                assert!((a - b * step).abs() <= step / 2);
            }
        }
        assert_eq!(rounded(i16::MAX.to_be_bytes().repeat(64), 1), (i16::MAX.to_be_bytes().repeat(64), 1));
    }
    #[test]
    fn colour_planes_and_grey_pictures() {
        let small = of_bytes(&fits(1000, 800, 3, false, |_, _, plane| plane as i16 * 100)).unwrap();
        let (picture, _) = picture(&small, small.len() as u64).unwrap();
        assert_eq!((picture.width, picture.height, picture.planes, picture.pair), (250, 200, 3, 1));
        assert_eq!([0, 1, 2].map(|p| pixel(&small, picture.at as usize + 2 * 250 * 200 * p + 600)), [0, 100, 200]);
        let grey = of_bytes(&fits(1001, 999, 1, false, |x, _, _| (x % 2) as i16 * 2)).unwrap();
        assert_eq!(pixel(&grey, RECORD), 1);
    }
    #[test]
    fn other_files_have_none() {
        let good = fits(1920, 1080, 1, true, |_, _, _| 0);
        let other = |from: &str, to: &str| { let at = good.windows(from.len()).position(|w| w == from.as_bytes()).unwrap(); let mut data = good.clone(); data[at..at + to.len()].copy_from_slice(to.as_bytes()); data };
        for bad in [vec![], b"GIF89a".to_vec(), vec![0; 300_000], good[..good.len() / 2].to_vec(), fits(100, 100, 1, true, |_, _, _| 0), fits(4, 90_000, 1, false, |_, _, _| 0), fits(1920, 1081, 1, true, |_, _, _| 0),
                    other("                   16", "                  -32"), other("                 1920", "99999999999999999999!"), other("                 1920", "                -1920"), other("END", "ENX")] {
            assert!(of_bytes(&bad).is_none());
        }
    }
}
