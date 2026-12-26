//! Size and EXIF date of ordinary pictures (JPG, PNG, TIFF) from their headers alone, as Pillow
//! gives them to images.py: `Image.open(path).size` and `getexif()` tags 36867 and 306. Pillow's
//! getexif() reads the first IFD only, so only tags stored there count.
use std::fs::File;
use std::io::{Read,Seek,SeekFrom};

const NOT_AN_IMAGE:&str="Файлът не е разпознат като изображение.";

/// (width, height, EXIF date text) of the picture at `path`.
pub(crate) fn read(path:&str)->Result<(i64,i64,Option<String>),String> {
    let mut file=File::open(path).map_err(|e|e.to_string())?;
    let mut head=[0u8;8];
    let n=file.read(&mut head).map_err(|e|e.to_string())?;
    let head=&head[..n];
    if head.starts_with(&[0xFF,0xD8,0xFF]) { return jpeg(&mut file); }
    if head.starts_with(b"\x89PNG\r\n\x1a\n") { return png(&mut file); }
    if head.starts_with(b"II*\0") || head.starts_with(b"MM\0*") {
        let mut data=Vec::new();
        file.seek(SeekFrom::Start(0)).map_err(|e|e.to_string())?;
        file.read_to_end(&mut data).map_err(|e|e.to_string())?;
        let ifd=Ifd::parse(&data).ok_or(NOT_AN_IMAGE)?;
        // Pillow opens a TIFF only with its picture data placed: strips (273) or tiles (324).
        if ifd.get(273).is_none() && ifd.get(324).is_none() { return Err(NOT_AN_IMAGE.into()); }
        let width=ifd.number(256).ok_or(NOT_AN_IMAGE)?;
        let height=ifd.number(257).ok_or(NOT_AN_IMAGE)?;
        return Ok((width,height,ifd.date()));
    }
    Err(NOT_AN_IMAGE.into())
}

/// The first IFD of a TIFF structure: tag -> (type, count, bytes of the value).
struct Ifd { little:bool, entries:Vec<(u16,u16,u32,Vec<u8>)> }

impl Ifd {
    fn parse(data:&[u8])->Option<Ifd> {
        let little=match data.get(..4)? { b"II*\0"=>true, b"MM\0*"=>false, _=>return None };
        let u16_at=|at:usize|->Option<u16>{ let b=data.get(at..at+2)?; Some(if little {u16::from_le_bytes([b[0],b[1]])} else {u16::from_be_bytes([b[0],b[1]])}) };
        let u32_at=|at:usize|->Option<u32>{ let b=data.get(at..at+4)?; let b=[b[0],b[1],b[2],b[3]]; Some(if little {u32::from_le_bytes(b)} else {u32::from_be_bytes(b)}) };
        let first=u32_at(4)? as usize;
        let mut entries=Vec::new();
        // Pillow stops quietly at a cut directory and keeps what it read.
        let Some(count)=u16_at(first) else { return Some(Ifd{little,entries}) };
        for i in 0..usize::from(count) {
            let at=first+2+i*12;
            let (Some(tag),Some(kind),Some(n))=(u16_at(at),u16_at(at+2),u32_at(at+4)) else { break };
            let unit=match kind { 1|2|6|7=>1, 3|8=>2, 4|9|11|13=>4, 5|10|12=>8, 16|17|18=>8, _=>continue };
            let size=unit*n as usize;
            let value=if size<=4 { data.get(at+8..at+8+size) } else { u32_at(at+8).and_then(|o|data.get(o as usize..o as usize+size)) };
            // A value cut short is skipped, as Pillow does.
            if let Some(value)=value { entries.push((tag,kind,n,value.to_vec())); }
        }
        Some(Ifd{little,entries})
    }

    fn get(&self,tag:u16)->Option<&(u16,u16,u32,Vec<u8>)> { self.entries.iter().rev().find(|e|e.0==tag) }

    fn number(&self,tag:u16)->Option<i64> {
        let (_,kind,_,bytes)=self.get(tag)?;
        let b=bytes.as_slice();
        Some(match kind {
            3=>i64::from(if self.little {u16::from_le_bytes([*b.first()?,*b.get(1)?])} else {u16::from_be_bytes([*b.first()?,*b.get(1)?])}),
            4=>{ let x=[*b.first()?,*b.get(1)?,*b.get(2)?,*b.get(3)?]; i64::from(if self.little {u32::from_le_bytes(x)} else {u32::from_be_bytes(x)}) },
            _=>return None,
        })
    }

    /// The text of an ASCII tag as Pillow's load_string: one trailing NUL dropped, Latin-1.
    fn text(&self,tag:u16)->Option<String> {
        let (_,kind,_,bytes)=self.get(tag)?;
        if *kind!=2 { return None; }
        let bytes=bytes.strip_suffix(&[0]).unwrap_or(bytes);
        Some(bytes.iter().map(|b|char::from(*b)).collect())
    }

    /// `exif.get(36867) or exif.get(306)` of images.py, when the result is text. A non-empty
    /// 36867 of another type wins over 306 and is not text, so there is no date.
    fn date(&self)->Option<String> {
        if let Some((_,kind,_,bytes))=self.get(36867) {
            if *kind!=2 { return if bytes.is_empty() { self.text(306) } else { None }; }
            if let Some(text)=self.text(36867).filter(|t|!t.is_empty()) { return Some(text); }
        }
        self.text(306)
    }
}

/// EXIF block of a JPEG APP1 or PNG eXIf: "Exif\0\0" prefixes dropped, then a TIFF structure.
/// A block that is not one makes Pillow's getexif() fail, so the picture fails too.
fn exif_date(block:&[u8])->Result<Option<String>,String> {
    let mut data=block;
    while let Some(rest)=data.strip_prefix(b"Exif\0\0") { data=rest; }
    if data.is_empty() { return Ok(None); }
    Ok(Ifd::parse(data).ok_or("Невалиден EXIF блок.")?.date())
}

fn jpeg(file:&mut File)->Result<(i64,i64,Option<String>),String> {
    let mut data=Vec::new();
    file.seek(SeekFrom::Start(0)).map_err(|e|e.to_string())?;
    // Headers come before the picture data; 16 MB covers any real EXIF and thumbnail.
    file.take(16*1024*1024).read_to_end(&mut data).map_err(|e|e.to_string())?;
    let mut p=2;
    let mut size=None;
    let mut exif=None;
    while p+4<=data.len() {
        if data[p]!=0xFF { return Err(NOT_AN_IMAGE.into()); }
        let marker=data[p+1];
        if marker==0xFF || marker==0x00 { p+=1; continue; }  // fill bytes
        if marker==0xD9 || marker==0xDA { break; }             // end, or the picture data
        if (0xD0..=0xD7).contains(&marker) || marker==0x01 { p+=2; continue; }
        let length=usize::from(u16::from_be_bytes([data[p+2],data[p+3]]));
        let segment=data.get(p+4..p+2+length).ok_or(NOT_AN_IMAGE)?;
        match marker {
            0xC0..=0xCF if !matches!(marker,0xC4|0xC8|0xCC)=>{
                if segment.len()<5 { return Err(NOT_AN_IMAGE.into()); }
                size=Some((i64::from(u16::from_be_bytes([segment[3],segment[4]])),i64::from(u16::from_be_bytes([segment[1],segment[2]]))));
            },
            0xE1 if exif.is_none() && segment.starts_with(b"Exif\0\0")=>exif=Some(segment.to_vec()),
            _=>{},
        }
        p+=2+length;
    }
    let (width,height)=size.ok_or(NOT_AN_IMAGE)?;
    let date=match exif { Some(block)=>exif_date(&block)?, None=>None };
    Ok((width,height,date))
}

fn png(file:&mut File)->Result<(i64,i64,Option<String>),String> {
    file.seek(SeekFrom::Start(8)).map_err(|e|e.to_string())?;
    let mut size=None;
    let mut exif:Option<Vec<u8>>=None;
    let mut raw_profile:Option<String>=None;
    let mut data=false;
    loop {
        let mut head=[0u8;8];
        if file.read_exact(&mut head).is_err() { break; }
        let length=u32::from_be_bytes([head[0],head[1],head[2],head[3]]) as u64;
        let kind=[head[4],head[5],head[6],head[7]];
        match &kind {
            b"IHDR"|b"eXIf"|b"tEXt"=>{
                if length>64*1024*1024 { return Err(NOT_AN_IMAGE.into()); }
                let mut body=vec![0u8;length as usize];
                file.read_exact(&mut body).map_err(|_|NOT_AN_IMAGE)?;
                file.seek(SeekFrom::Current(4)).map_err(|e|e.to_string())?;  // CRC
                match &kind {
                    b"IHDR" if body.len()>=8=>size=Some((
                        i64::from(u32::from_be_bytes([body[0],body[1],body[2],body[3]])),
                        i64::from(u32::from_be_bytes([body[4],body[5],body[6],body[7]])))),
                    b"eXIf" if exif.is_none()=>exif=Some(body),
                    b"tEXt"=>if let Some((key,value))=body.split(|b|*b==0).next().zip(body.iter().position(|b|*b==0).map(|i|&body[i+1..])) {
                        if key==b"Raw profile type exif" && raw_profile.is_none() { raw_profile=Some(value.iter().map(|b|char::from(*b)).collect()); }
                    },
                    _=>{},
                }
            },
            b"IEND"=>break,
            b"IDAT"=>{ data=true; file.seek(SeekFrom::Current(length as i64+4)).map_err(|e|e.to_string())?; },
            _=>{ file.seek(SeekFrom::Current(length as i64+4)).map_err(|e|e.to_string())?; },
        }
        if size.is_none() { return Err(NOT_AN_IMAGE.into()); }  // IHDR must come first
    }
    // Pillow opens a PNG only when it reaches the picture data (IDAT).
    if !data { return Err(NOT_AN_IMAGE.into()); }
    let (width,height)=size.ok_or(NOT_AN_IMAGE)?;
    let block=match (exif,raw_profile) {
        (Some(block),_)=>Some(block),
        // Pillow: the hex digits after the third line of the profile text.
        (None,Some(text))=>{
            let hex:String=text.split('\n').skip(3).collect::<Vec<_>>().join("");
            let hex:String=hex.chars().filter(|c|!c.is_whitespace()).collect();
            if hex.len()%2!=0 || !hex.bytes().all(|b|b.is_ascii_hexdigit()) { return Err("Невалиден EXIF профил.".into()); }
            Some((0..hex.len()).step_by(2).map(|i|u8::from_str_radix(&hex[i..i+2],16).unwrap_or(0)).collect())
        },
        (None,None)=>None,
    };
    let date=match block { Some(block)=>exif_date(&block)?, None=>None };
    Ok((width,height,date))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tiff(date:&str)->Vec<u8> {
        // II, IFD at 8: width 4, height 3, the strips (at 0: only their place counts here), DateTime at 62.
        let mut d=b"II*\0\x08\0\0\0".to_vec();
        d.extend(4u16.to_le_bytes());
        for (tag,kind,count,value) in [(256u16,3u16,1u32,4u32),(257,3,1,3),(273,4,1,0),(306,2,date.len() as u32+1,62)] {
            d.extend(tag.to_le_bytes()); d.extend(kind.to_le_bytes()); d.extend(count.to_le_bytes()); d.extend(value.to_le_bytes());
        }
        d.extend(0u32.to_le_bytes());
        d.extend(date.as_bytes()); d.push(0);
        d
    }

    #[test]
    fn reads_tiff_jpeg_and_png_headers() {
        let dir=std::env::temp_dir().join(format!("astro-pictures-{}",std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let t=tiff("2026:10:01 22:15:03");
        std::fs::write(dir.join("a.tif"),&t).unwrap();
        assert_eq!(read(dir.join("a.tif").to_str().unwrap()).unwrap(),(4,3,Some("2026:10:01 22:15:03".into())));
        let mut j=vec![0xFF,0xD8];
        let mut app1=b"Exif\0\0".to_vec(); app1.extend(&t);
        j.extend([0xFF,0xE1]); j.extend(((app1.len()+2) as u16).to_be_bytes()); j.extend(&app1);
        j.extend([0xFF,0xC0,0,11,8,0,30,0,40,1,1,0x11,0]);
        j.extend([0xFF,0xDA,0,2,0xFF,0xD9]);
        std::fs::write(dir.join("b.jpg"),&j).unwrap();
        assert_eq!(read(dir.join("b.jpg").to_str().unwrap()).unwrap(),(40,30,Some("2026:10:01 22:15:03".into())));
        let mut p=b"\x89PNG\r\n\x1a\n".to_vec();
        p.extend(13u32.to_be_bytes()); p.extend(b"IHDR"); p.extend(5u32.to_be_bytes()); p.extend(6u32.to_be_bytes()); p.extend([8,2,0,0,0]); p.extend([0;4]);
        p.extend(0u32.to_be_bytes()); p.extend(b"IDAT"); p.extend([0;4]);
        p.extend(0u32.to_be_bytes()); p.extend(b"IEND"); p.extend([0;4]);
        std::fs::write(dir.join("c.png"),&p).unwrap();
        assert_eq!(read(dir.join("c.png").to_str().unwrap()).unwrap(),(5,6,None));
        std::fs::write(dir.join("d.png"),b"not a picture").unwrap();
        assert!(read(dir.join("d.png").to_str().unwrap()).is_err());
        // Pillow refuses a PNG that ends before its picture data, and a TIFF without strips or tiles.
        std::fs::write(dir.join("e.png"),&p[..33]).unwrap();
        assert!(read(dir.join("e.png").to_str().unwrap()).is_err());
        let mut f=b"II*\0\x08\0\0\0".to_vec(); f.extend(2u16.to_le_bytes());
        for (tag,value) in [(256u16,1u32),(257,1)] { f.extend(tag.to_le_bytes()); f.extend(4u16.to_le_bytes()); f.extend(1u32.to_le_bytes()); f.extend(value.to_le_bytes()); }
        f.extend(0u32.to_le_bytes());
        std::fs::write(dir.join("f.tif"),&f).unwrap();
        assert!(read(dir.join("f.tif").to_str().unwrap()).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
