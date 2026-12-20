//! One frame added to the coverage of a quality report (Backend/Analysis/coverage_products.py):
//! frame count and exposure seconds on the full grid, and the mean preview's sum and count on
//! the reduced grid — the three scipy-style warps of before in one pass, without the copies.
use crate::align::{M,warp_point};
use crate::pool;
use serde_json::Value;
use std::sync::atomic::AtomicBool;

fn matrix(value:&Value)->Result<M,String> {
    let v:Vec<f64>=value.as_array().ok_or("Missing matrix")?.iter().map(|x|x.as_f64().unwrap_or(f64::NAN)).collect();
    if v.len()!=9 { return Err("Missing matrix".into()); }
    Ok([[v[0],v[1],v[2]],[v[3],v[4],v[5]],[v[6],v[7],v[8]]])
}

fn pair(value:&Value)->[f64;2] { [value[0].as_f64().unwrap_or(0.0),value[1].as_f64().unwrap_or(0.0)] }

/// np.nan_to_num for float32.
fn finite(v:f32)->f32 { if v.is_nan() { 0.0 } else if v==f32::INFINITY { f32::MAX } else if v==f32::NEG_INFINITY { f32::MIN } else { v } }

pub(crate) struct Grids<'a> { pub counts:&'a mut [u32], pub seconds:&'a mut [f64], pub total:&'a mut [f64], pub contributions:&'a mut [u32] }

pub(crate) fn add(req:&Value,data:&[f32],plane:&[f32],grids:Grids,workers:usize)->Result<(),String> {
    let size=|key:&str|req[key].as_u64().unwrap_or(0) as usize;
    let (height,width,channels,full_width,preview_width)=(size("height"),size("width"),size("channels").max(1),size("fullWidth"),size("previewWidth"));
    if height==0 || width==0 || full_width==0 || preview_width==0 || data.len()!=height*width*channels || plane.len()!=height*width
        || grids.counts.len()!=grids.seconds.len() || grids.counts.len()%full_width!=0
        || grids.total.len()!=grids.contributions.len() || grids.total.len()%preview_width!=0 { return Err("Invalid size".into()); }
    let (inverse,origin,preview,preview_origin)=(matrix(&req["inverse"])?,pair(&req["origin"]),matrix(&req["preview"])?,pair(&req["previewOrigin"]));
    let exposure=req["exposure"].as_f64().unwrap_or(0.0);
    // np.isfinite(gray(data)): a colour pixel counts when the float32 sum of its first three channels is finite
    let valid=|i:usize|->f32 {
        let px=&data[i*channels..][..channels];
        let finite=if channels>=3 { (((-0.0f32)+px[0])+px[1]+px[2]).is_finite() } else { px[0].is_finite() };
        if finite { 1.0 } else { 0.0 }
    };
    let weight_of=|i:usize|->f32 { if plane[i].is_finite() { 1.0 } else { 0.0 } };
    let value_of=|i:usize|->f32 { finite(plane[i]) };
    let stop=AtomicBool::new(false);
    let rows=grids.counts.len()/full_width;
    let block=rows.div_ceil(workers*8).max(1)*full_width;
    let seeds:Vec<(usize,(&mut [u32],&mut [f64]))>=grids.counts.chunks_mut(block).zip(grids.seconds.chunks_mut(block)).enumerate().collect();
    pool::run(workers,seeds,&stop,|(b,(counts,seconds)),_|{
        for (k,(count,second)) in counts.iter_mut().zip(seconds.iter_mut()).enumerate() {
            let i=b*block+k;
            if warp_point(&valid,height,width,&inverse,(i%full_width) as f64+origin[0],(i/full_width) as f64+origin[1],0,0.0)>0.5 {
                *count+=1;
                *second+=exposure;
            }
        }
    })?;
    let rows=grids.total.len()/preview_width;
    let block=rows.div_ceil(workers*8).max(1)*preview_width;
    let limit=0.999f32;
    let seeds:Vec<(usize,(&mut [f64],&mut [u32]))>=grids.total.chunks_mut(block).zip(grids.contributions.chunks_mut(block)).enumerate().collect();
    pool::run(workers,seeds,&stop,|(b,(total,contributions)),_|{
        for (k,(sum,count)) in total.iter_mut().zip(contributions.iter_mut()).enumerate() {
            let i=b*block+k;
            let (xx,yy)=((i%preview_width) as f64+preview_origin[0],(i/preview_width) as f64+preview_origin[1]);
            let weight=warp_point(&weight_of,height,width,&preview,xx,yy,1,0.0);
            if weight>limit {
                *sum+=f64::from(warp_point(&value_of,height,width,&preview,xx,yy,1,0.0)/weight);
                *count+=1;
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_shifted_frame_covers_its_own_area() {
        let (h,w)=(4,5);
        let data=vec![2f32;h*w];
        let (mut counts,mut seconds,mut total,mut contributions)=(vec![0u32;6*7],vec![0f64;6*7],vec![0f64;6*7],vec![0u32;6*7]);
        // the frame sits one pixel right and down: output (x, y) reads frame (x-1, y-1)
        let inverse=json!([1,0,-1, 0,1,-1, 0,0,1]);
        let req=json!({"height":h,"width":w,"channels":1,"fullWidth":7,"previewWidth":7,"inverse":inverse,"origin":[0,0],
                       "preview":inverse,"previewOrigin":[0,0],"exposure":30.0});
        add(&req,&data,&data,Grids{counts:&mut counts,seconds:&mut seconds,total:&mut total,contributions:&mut contributions},2).unwrap();
        assert_eq!(counts.iter().sum::<u32>(),(h*w) as u32);
        assert_eq!(counts[7+1],1);
        assert_eq!(counts[0],0);
        assert_eq!(seconds[7+1],30.0);
        assert_eq!(total[7+1],2.0);
        assert_eq!(contributions.iter().sum::<u32>(),(h*w) as u32);
    }
}
