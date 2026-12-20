//! FITS image pixels as 32-bit floats, the values astropy gives: BZERO/BSCALE applied
//! (in float32 for 8/16-bit data, float64 otherwise), BLANK of integer data as NaN.
use serde_json::{Value,json};
use std::fs::File;
use std::io::{Read,Seek,SeekFrom};
use std::sync::atomic::AtomicBool;
use crate::fits::{self,Cards,get,int};
use crate::{Reply,deliver,pool};

const NO_IMAGE:&str="FITS файлът няма изображение.";

struct Layout { bitpix:i64, axes:Vec<u64>, bzero:f64, bscale:f64, blank:Option<i64> }

fn float(cards:&Cards,key:&str,default:f64)->f64 { get(cards,key).and_then(Value::as_f64).unwrap_or(default) }

fn layout(image:&Cards)->Result<Layout,String> {
    let bitpix=int(image,"BITPIX").ok_or("FITS заглавието няма BITPIX.")?;
    if ![8,16,32,64,-32,-64].contains(&bitpix) { return Err("Неподдържан BITPIX във FITS файла.".into()); }
    let axes=(1..=int(image,"NAXIS").unwrap_or(0)).map(|n|int(image,&format!("NAXIS{n}")).unwrap_or(0)).collect::<Vec<_>>();
    // astropy has no data for an image with an empty axis.
    if axes.len()<2 || axes.iter().any(|&n|n<=0) { return Err(NO_IMAGE.into()); }
    Ok(Layout{bitpix,axes:axes.into_iter().map(|n|n as u64).collect(),bzero:float(image,"BZERO",0.0),bscale:float(image,"BSCALE",1.0),
        blank:if bitpix>0 { int(image,"BLANK") } else { None }})
}

/// The header astropy shows once it has scaled the data: unsigned 16/32/64-bit data keeps it,
/// signed bytes (BZERO -128) lose BZERO/BSCALE, other scaled data become float32 (8/16-bit) or
/// float64 without BZERO/BSCALE/BLANK. BLANK alone changes nothing.
fn as_scaled(image:&mut Cards,shape:&Layout) {
    if shape.bzero==0.0 && shape.bscale==1.0 { return; }
    let unsigned=shape.bitpix>8 && shape.bscale==1.0 && shape.bzero==2f64.powi(shape.bitpix as i32-1);
    if unsigned { return; }
    let bitpix=if shape.bitpix==8 && shape.bscale==1.0 && shape.bzero==-128.0 { 8 } else if matches!(shape.bitpix,8|16|-32) { -32 } else { -64 };
    let before=image.len();
    image.retain(|(k,_)|k!="BZERO" && k!="BSCALE");
    // astropy leaves a blank card at the end for each card it removed.
    let removed=before-image.len();
    if removed>0 {
        let blanks=vec![""; removed].join("\n");
        match image.iter_mut().find(|(k,_)|k.is_empty()) {
            Some((_,Some(Value::String(text))))=>{ text.push('\n'); text.push_str(&blanks); },
            _=>image.push((String::new(),Some(Value::String(blanks)))),
        }
    }
    if let Some(slot)=image.iter_mut().find(|(k,_)|k=="BITPIX") { slot.1=Some(json!(bitpix)); }
    // and then pops BLANK, without a blank card for it
    image.retain(|(k,_)|k!="BLANK");
}

fn pairs(cards:Cards)->Value { Value::Array(cards.into_iter().map(|(k,v)|json!([k,v])).collect()) }

/// Headers (with commentary, as astropy's dict(header)) and the image size; `compressed` when the
/// image is tile-compressed, which Python still reads with astropy.
pub(crate) fn describe(req:&Value,reply:Reply)->Result<(),String> {
    let found=fits::locate(req["path"].as_str().ok_or("Missing FITS path")?,true)?;
    let primary=found.primary.unwrap_or_default();
    if found.data.is_none() { return deliver(&json!({"primary":pairs(primary),"image":pairs(found.image),"compressed":true}),reply); }
    let shape=layout(&found.image)?;
    // where the stored values start and how astropy scales them (the header values as written)
    let raw=json!({"offset":found.data,"bitpix":shape.bitpix,"bzero":get(&found.image,"BZERO"),"bscale":get(&found.image,"BSCALE"),"blank":shape.blank});
    let mut image=found.image;
    as_scaled(&mut image,&shape);
    deliver(&json!({"primary":pairs(primary),"image":pairs(image),"axes":shape.axes,"compressed":false,"raw":raw}),reply)
}

fn convert(raw:&[u8],out:&mut [f32],shape:&Layout) {
    let (bzero,bscale)=(shape.bzero,shape.bscale);
    let scaled=bzero!=0.0 || bscale!=1.0 || shape.blank.is_some();
    let narrow=|v:f32|if bscale!=1.0 || bzero!=0.0 { v*(bscale as f32)+(bzero as f32) } else { v };
    let wide=|v:f64|(if bscale!=1.0 || bzero!=0.0 { v*bscale+bzero } else { v }) as f32;
    let blank=|v:i64|shape.blank==Some(v);
    match shape.bitpix {
        8=>for (o,b) in out.iter_mut().zip(raw) { *o=if blank(*b as i64) { f32::NAN } else { narrow(*b as f32) } },
        16=>for (o,b) in out.iter_mut().zip(raw.chunks_exact(2)) {
            let v=i16::from_be_bytes([b[0],b[1]]);
            *o=if blank(v as i64) { f32::NAN } else { narrow(v as f32) };
        },
        32=>for (o,b) in out.iter_mut().zip(raw.chunks_exact(4)) {
            let v=i32::from_be_bytes(b.try_into().unwrap());
            *o=if blank(v as i64) { f32::NAN } else if scaled { wide(v as f64) } else { v as f32 };
        },
        64=>for (o,b) in out.iter_mut().zip(raw.chunks_exact(8)) {
            let v=i64::from_be_bytes(b.try_into().unwrap());
            *o=if blank(v) { f32::NAN } else if scaled { wide(v as f64) } else { v as f32 };
        },
        -32=>for (o,b) in out.iter_mut().zip(raw.chunks_exact(4)) { *o=narrow(f32::from_be_bytes(b.try_into().unwrap())) },
        _=>for (o,b) in out.iter_mut().zip(raw.chunks_exact(8)) { *o=wide(f64::from_be_bytes(b.try_into().unwrap())) },
    }
}

/// Fill `out` (exactly the image's pixel count, in file order) with the converted pixels.
pub(crate) fn read(req:&Value,out:&mut [f32],workers:usize)->Result<(),String> {
    let path=req["path"].as_str().ok_or("Missing FITS path")?;
    let found=fits::locate(path,false)?;
    let offset=found.data.ok_or("Компресираният FITS се чете през astropy.")?;
    let shape=layout(&found.image)?;
    let count=shape.axes.iter().try_fold(1_usize,|n,&a|n.checked_mul(a as usize)).ok_or("Невалидни размери в FITS заглавието.")?;
    if count!=out.len() { return Err("Размерът на буфера не съвпада с изображението.".into()); }
    let width=(shape.bitpix.unsigned_abs()/8) as usize;
    let mut raw=vec![0u8;count*width];
    let mut file=File::open(path).map_err(|e|e.to_string())?;
    file.seek(SeekFrom::Start(offset)).map_err(|e|e.to_string())?;
    file.read_exact(&mut raw).map_err(|_|"FITS файлът е непълен: липсват пикселни данни.".to_string())?;
    // Blocks of pixels for the work-stealing pool.
    let block=(count/(workers*8)).max(65536);
    let seeds:Vec<(&[u8],&mut [f32])>=raw.chunks(block*width).zip(out.chunks_mut(block)).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(raw,out),_|convert(raw,out,&shape))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cards(list:&[(&str,Value)])->Cards { list.iter().map(|(k,v)|(k.to_string(),Some(v.clone()))).collect() }

    #[test]
    fn scales_like_astropy_and_blank_is_nan() {
        let shape=layout(&cards(&[("BITPIX",json!(16)),("NAXIS",json!(2)),("NAXIS1",json!(2)),("NAXIS2",json!(1)),
            ("BZERO",json!(32768)),("BLANK",json!(-32768))])).unwrap();
        let mut out=[0f32;2];
        convert(&[0x80,0x00,0x7f,0xff],&mut out,&shape);
        assert!(out[0].is_nan());
        assert_eq!(out[1],65535.0);
        let shape=layout(&cards(&[("BITPIX",json!(-32)),("NAXIS",json!(2)),("NAXIS1",json!(1)),("NAXIS2",json!(1)),("BSCALE",json!(2.0))])).unwrap();
        let mut out=[0f32;1];
        convert(&1.5f32.to_be_bytes(),&mut out,&shape);
        assert_eq!(out[0],3.0);
        assert!(layout(&cards(&[("BITPIX",json!(16)),("NAXIS",json!(3)),("NAXIS1",json!(4)),("NAXIS2",json!(4)),("NAXIS3",json!(0))])).is_err());
    }

    /// A 1×1 image header with these extra cards, after astropy's rewrite of scaled data.
    fn after(extra:&[(&str,Value)])->Cards {
        let mut c=cards(&[("NAXIS",json!(2)),("NAXIS1",json!(1)),("NAXIS2",json!(1))]);
        c.extend(cards(extra));
        let shape=layout(&c).unwrap();
        as_scaled(&mut c,&shape);
        c
    }

    #[test]
    fn scaled_headers_change_like_astropy() {
        assert_eq!(after(&[("BITPIX",json!(16)),("BZERO",json!(32768)),("BSCALE",json!(1))]).len(),6);
        assert_eq!(after(&[("BITPIX",json!(16)),("BSCALE",json!(0.5))])[3],("BITPIX".into(),Some(json!(-32))));
        assert_eq!(after(&[("BITPIX",json!(32)),("BSCALE",json!(2))])[3],("BITPIX".into(),Some(json!(-64))));
        assert_eq!(after(&[("BITPIX",json!(8)),("BZERO",json!(-128))])[4],(String::new(),Some(json!(""))));
        let scaled=after(&[("BITPIX",json!(16)),("BSCALE",json!(2.5)),("BLANK",json!(-5))]);
        assert!(!scaled.iter().any(|(k,_)|k=="BLANK"));
        assert!(after(&[("BITPIX",json!(16)),("BZERO",json!(32768)),("BLANK",json!(7))]).iter().any(|(k,_)|k=="BLANK"));
        assert_eq!(after(&[("BITPIX",json!(16)),("BZERO",json!(1)),("BSCALE",json!(2))])[4],(String::new(),Some(json!("\n"))));
    }
}
