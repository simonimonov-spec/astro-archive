//! The plane stars are measured on and its sky level and noise (as Backend/Analysis/psf.py did with
//! SciPy and astropy; against them see Workspace/plane-parity.py).
use crate::display::mirror;
use crate::pool;
use serde_json::{Value,json};
use std::sync::atomic::AtomicBool;

/// Green of a CFA image: every finite green photosite as measured, every other site the mean of its
/// finite green 4-neighbours (mirrored at the edges; NaN when there is none). `effective` is the 2×2
/// pattern at the top left.
pub(crate) fn cfa_green(data:&[f32],height:usize,width:usize,effective:&[u8;4],out:&mut [f32],workers:usize)->Result<(),String> {
    if data.len()!=height*width || out.len()!=data.len() || height<2 || width<2 { return Err("Invalid size".into()); }
    let (h,w)=(height as isize,width as isize);
    let block=height.div_ceil(workers*8).max(1);
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut((block*width).max(1)).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,part),_|for (k,line) in part.chunks_mut(width).enumerate() {
        let y=b*block+k;
        let source=|d:isize|&data[mirror(y as isize+d,h)*width..][..width];
        let (up,row,down)=(source(-1),source(0),source(1));
        let green=effective[(y%2)*2+1]==b'G';  // are the odd columns of this row the green ones
        for (x,o) in line.iter_mut().enumerate() {
            if (x%2==1)==green { *o=if row[x].is_finite() { row[x] } else { f32::NAN }; continue; }
            let (left,right)=if x>0 && x+1<width { (row[x-1],row[x+1]) } else { (row[mirror(x as isize-1,w)],row[mirror(x as isize+1,w)]) };
            // scipy's convolve: f64 sums of the footprint in C order, stored as float32
            let sum=f64::from(up[x])+f64::from(left)+f64::from(right)+f64::from(down[x]);
            *o=if sum.is_finite() { sum as f32/4.0 } else {
                let good:Vec<f64>=[up[x],left,right,down[x]].into_iter().filter(|v|v.is_finite()).map(f64::from).collect();
                if good.is_empty() { f32::NAN } else { good.iter().sum::<f64>() as f32/good.len() as f32 }
            };
        }
    })
}

/// np.median of float32 values: the middle one, or the float32 mean of the middle two.
fn median(values:&mut [f32])->f32 {
    let n=values.len();
    if n==0 { return f32::NAN; }
    let (low,&mut middle,_)=values.select_nth_unstable_by(n/2,|a,b|a.total_cmp(b));
    if n%2==1 { return middle; }
    let below=low.iter().copied().fold(f32::NEG_INFINITY,f32::max);
    (below+middle)/2.0
}

/// astropy's sigma_clipped_stats(sigma=3, maxiters=5) standard deviation.
fn clipped_std(values:&[f32])->f64 {
    let mut kept:Vec<f64>=values.iter().map(|&v|f64::from(v)).collect();
    for _ in 0..5 {
        let n=kept.len();
        if n==0 { return f64::NAN; }
        let mut sorted=kept.clone();sorted.sort_by(|a,b|a.total_cmp(b));
        let centre=if n%2==1 { sorted[n/2] } else { (sorted[n/2-1]+sorted[n/2])/2.0 };
        let std=std(&kept);
        kept.retain(|&v| v>=centre-3.0*std && v<=centre+3.0*std);
        if kept.len()==n { break; }
    }
    std(&kept)
}

fn std(values:&[f64])->f64 {
    let n=values.len() as f64;
    let mean=values.iter().sum::<f64>()/n;
    (values.iter().map(|v|(v-mean)*(v-mean)).sum::<f64>()/n).sqrt()
}

/// Noise from robust second differences two pixels apart (row medians, then their median); None when flat.
pub(crate) fn noise(image:&[f32],height:usize,width:usize,workers:usize)->Result<Option<f64>,String> {
    let mut rows=vec![f32::NAN;if width>4 { height } else { 0 }];
    if width>4 {
        let block=height.div_ceil(workers*8).max(1);
        let seeds:Vec<(usize,&mut [f32])>=rows.chunks_mut(block).enumerate().collect();
        pool::run(workers,seeds,&AtomicBool::new(false),|(b,part),_|{
            let mut delta=Vec::with_capacity(width-4);
            for (k,o) in part.iter_mut().enumerate() {
                let row=&image[(b*block+k)*width..][..width];
                delta.clear();
                delta.extend((2..width-2).map(|x|(2.0*row[x]-row[x-2]-row[x+2]).abs()).filter(|v|v.is_finite()));
                *o=median(&mut delta);
            }
        })?;
    }
    rows.retain(|v|!v.is_nan());
    Ok(Some(f64::from(median(&mut rows))*(1.482602218505602/6f64.sqrt())).filter(|v|v.is_finite() && *v>0.0))
}

/// Sky level (median of an odd-stride sample) and noise; {"median", "noise"}.
pub(crate) fn background(image:&[f32],height:usize,width:usize,workers:usize)->Result<Value,String> {
    if image.len()!=height*width { return Err("Invalid size".into()); }
    let mut step=image.len().div_ceil(700_000).max(1);
    if step%2==0 { step+=1; }
    let mut sample:Vec<f32>=image.iter().step_by(step).copied().filter(|v|v.is_finite()).collect();
    if sample.len()<100 { return Err("Недостатъчно валидни пиксели за измерване.".into()); }
    let sigma=noise(image,height,width,workers)?.unwrap_or_else(||clipped_std(&sample));
    let level=f64::from(median(&mut sample));
    Ok(json!({"median":level,"noise":sigma.max(f64::from(f32::EPSILON))}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn green_keeps_measured_sites_and_fills_the_rest() {
        // RGGB 4×4: green where (y+x) is odd
        let data:Vec<f32>=(0..16).map(|i|i as f32).collect();
        let mut out=vec![0f32;16];
        cfa_green(&data,4,4,b"RGGB",&mut out,2).unwrap();
        assert_eq!(out[1],1.0);  // green, kept
        assert_eq!(out[5],(1.0+4.0+6.0+9.0)/4.0);  // blue: four green neighbours
        assert_eq!(out[0],(4.0+1.0+1.0+4.0)/4.0);  // red corner: mirrored neighbours
    }

    #[test]
    fn noise_of_a_flat_sky_falls_back_to_the_clipped_spread() {
        let flat=vec![5f32;100*100];
        let found=background(&flat,100,100,2).unwrap();
        assert_eq!(found["median"],5.0);
        assert_eq!(found["noise"],f64::from(f32::EPSILON));
        assert!(background(&[f32::NAN;400],20,20,1).is_err());
    }
}
