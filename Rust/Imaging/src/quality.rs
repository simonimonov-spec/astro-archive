//! Frame statistics of the quality analysis (Backend/Analysis/quality.py measure): the same numbers
//! as numpy and SciPy gave — float32 pairwise sums, medians and percentiles, the Gaussian filter
//! (radius 4σ, 'reflect' edges, sums in f64) — plus the trail search and the noise map of stacks.
use crate::pool;
use serde_json::{Value,json};
use std::borrow::Cow;
use std::sync::atomic::AtomicBool;

// scipy.ndimage._gaussian_kernel1d(σ, 0, int(4σ+0.5)) from its centre outwards, bit for bit.
const GAUSS3:[u64;13]=[0x3fc105a329f98197,0x3fc01a25f86eb137,0x3fbb42a57d56c0be,0x3fb4a614d1afd337,0x3fabfde9c12bec92,0x3fa0fa58939b528f,0x3f926defcaeb0202,0x3f81e6bccad344ba,0x3f6f1e9915139406,0x3f58345966f69518,0x3f40d8a5ad43c165,0x3f24fbe39149e277,0x3f0763a210dfb306];
const GAUSS8:[u64;33]=[0x3fa98895877538fa,0x3fa955b74b96ea55,0x3fa8bf797bf89c2e,0x3fa7ccc42e2a4b37,0x3fa68883e57745a5,0x3fa500d8f01ddd66,0x3fa3461291eb0659,0x3fa16990255d264b,0x3f9ef946ff2476a6,0x3f9b1f1b72b7db77,0x3f97615521a035e2,0x3f93d7af8da43533,0x3f90943c7ee2f391,0x3f8b466d579cdc70,0x3f86168ab388736f,0x3f819c319b8be4eb,0x3f7ba50b2ec8957b,0x3f755cb72aa7eda8,0x3f7040611d7fbc58,0x3f6857f5d7d13095,0x3f61f328cd8aca73,0x3f5a0f74ba8a5284,0x3f529fdfe3c83f3d,0x3f4a353ccaa18dbe,0x3f42275a5c1570ae,0x3f38c27051c2005d,0x3f309f6d2ccf1113,0x3f25f9548dcc201c,0x3f1c98f1c873a6b8,0x3f1251f91c7d7cc2,0x3f071bdb9f88fae2,0x3efcb27aba528e54,0x3ef18ad01287d2da];

/// numpy's float32 pairwise summation (blocks of 8, recursion above 128) of `f` over `a`;
/// the top levels run on their own threads, which keeps the same order of additions.
pub(crate) fn pairwise<F:Fn(f32)->f32+Sync>(a:&[f32],f:&F,threads:usize)->f32 {
    let n=a.len();
    if n<8 { return a.iter().fold(-0.0f32,|r,&v|r+f(v)); }
    if n<=128 {
        let mut r=[0f32;8];
        for (o,&v) in r.iter_mut().zip(a) { *o=f(v); }
        let end=n-n%8;
        let mut i=8;
        while i<end { for j in 0..8 { r[j]+=f(a[i+j]); } i+=8; }
        let mut res=((r[0]+r[1])+(r[2]+r[3]))+((r[4]+r[5])+(r[6]+r[7]));
        for &v in &a[i..] { res+=f(v); }
        return res;
    }
    let mut half=n/2;
    half-=half%8;
    let (left,right)=a.split_at(half);
    if threads>1 && n>1<<16 {
        std::thread::scope(|s|{
            let other=s.spawn(||pairwise(right,f,threads/2));
            let first=pairwise(left,f,threads-threads/2);
            first+other.join().unwrap_or(f32::NAN)
        })
    } else { pairwise(left,f,1)+pairwise(right,f,1) }
}

/// np.mean and np.std of float32 values (float32 sums, the division by the count in f64).
fn mean_std(values:&[f32],threads:usize)->(f32,f32) {
    let n=values.len() as f64;
    let mean=(f64::from(pairwise(values,&|v|v,threads))/n) as f32;
    let var=(f64::from(pairwise(values,&|v|{ let d=v-mean; d*d },threads))/n) as f32;
    (mean,var.sqrt())
}

/// np.median of float32 values (reorders them).
fn median(values:&mut [f32])->f32 {
    let n=values.len();
    if n==0 { return f32::NAN; }
    let (low,&mut middle,_)=values.select_nth_unstable_by(n/2,|a,b|a.total_cmp(b));
    if n%2==1 { return middle; }
    let below=low.iter().copied().fold(f32::NEG_INFINITY,f32::max);
    (below+middle)/2.0
}

/// np.percentile(values, q) of float32 values, linear method, float32 interpolation (reorders them).
fn percentile(values:&mut [f32],q:f64)->f32 {
    let n=values.len();
    let at=(n as f64-1.0)*(q/100.0);
    let (lower,upper)=if at>=(n-1) as f64 { (n-1,n-1) } else if at<0.0 { (0,0) } else { let p=at.floor() as usize; (p,p+1) };
    let gamma=at-lower as f64;
    let (_,&mut a,rest)=values.select_nth_unstable_by(lower,|x,y|x.total_cmp(y));
    let b=if upper==lower { a } else { rest.iter().copied().fold(f32::INFINITY,f32::min) };
    let d=b-a;
    if gamma>=0.5 { b-d*((1.0-gamma) as f32) } else { a+d*(gamma as f32) }
}

fn reflect(i:isize,n:isize)->usize {
    let m=i.rem_euclid(2*n);
    (if m>=n { 2*n-1-m } else { m }) as usize
}

/// scipy.ndimage.gaussian_filter of a float32 image: rows (axis 0) then columns, each pass rounded
/// to float32; every sum is centre·w0 + Σ (left+right)·w from the outermost pair inwards. `w` is half
/// of the kernel, from its centre outwards. Whole rows are summed at once, which the processor does
/// several pixels at a time.
pub(crate) fn gaussian(image:&[f32],height:usize,width:usize,w:&[f64],edge:fn(isize,isize)->usize,workers:usize)->Result<Vec<f32>,String> {
    let r=w.len()-1;
    let block=height.div_ceil(workers*4).max(1);
    let mut out=vec![0f32;image.len()];
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut(block*width).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,part),_|{
        let (mut sum,mut line)=(vec![0f64;width],vec![0f64;width+2*r]);
        for (k,row) in part.chunks_mut(width).enumerate() {
            let source=|d:isize|&image[edge((b*block+k) as isize+d,height as isize)*width..][..width];
            for (s,&v) in sum.iter_mut().zip(source(0)) { *s=f64::from(v)*w[0]; }
            for j in (1..=r).rev() {
                for ((s,&up),&down) in sum.iter_mut().zip(source(-(j as isize))).zip(source(j as isize)) { *s+=(f64::from(up)+f64::from(down))*w[j]; }
            }
            for (o,&s) in line[r..].iter_mut().zip(&sum) { *o=f64::from(s as f32); }
            for i in (0..r).chain(width+r..width+2*r) { line[i]=line[r+edge(i as isize-r as isize,width as isize)]; }
            for (s,&v) in sum.iter_mut().zip(&line[r..]) { *s=v*w[0]; }
            for j in (1..=r).rev() {
                for ((s,&left),&right) in sum.iter_mut().zip(&line[r-j..]).zip(&line[r+j..]) { *s+=(left+right)*w[j]; }
            }
            for (o,&s) in row.iter_mut().zip(&sum) { *o=s as f32; }
        }
    })?;
    Ok(out)
}

/// Is there a long thin bright component (8-connected) in `mask`, as quality.py looked for with
/// scipy label/find_objects and the eigenvectors of its pixel covariance?
fn bright_track(mask:&[bool],height:usize,width:usize)->bool {
    let mut parent:Vec<usize>=(0..mask.len()).collect();
    fn root(p:&mut [usize],mut i:usize)->usize { while p[i]!=i { p[i]=p[p[i]]; i=p[i]; } i }
    for y in 0..height { for x in 0..width {
        let i=y*width+x;
        if !mask[i] { continue; }
        let mut join=|j:usize|{ if mask[j] { let (a,b)=(root(&mut parent,i),root(&mut parent,j)); if a!=b { parent[a.max(b)]=a.min(b); } } };
        if x>0 { join(i-1); }
        if y>0 { join(i-width); if x>0 { join(i-width-1); } if x+1<width { join(i-width+1); } }
    }}
    let mut groups:std::collections::HashMap<usize,Vec<(f64,f64)>>=Default::default();
    for (i,&on) in mask.iter().enumerate() { if on { let g=root(&mut parent,i); groups.entry(g).or_default().push(((i/width) as f64,(i%width) as f64)); } }
    let longest=height.max(width) as f64;
    groups.values().any(|points|{
        let span=|f:fn(&(f64,f64))->f64| points.iter().map(f).fold(f64::NEG_INFINITY,f64::max)-points.iter().map(f).fold(f64::INFINITY,f64::min)+1.0;
        if span(|p|p.0).max(span(|p|p.1))<0.14*longest { return false; }
        let n=points.len() as f64;
        let (my,mx)=(points.iter().map(|p|p.0).sum::<f64>()/n,points.iter().map(|p|p.1).sum::<f64>()/n);
        let (mut a,mut b,mut c)=(0.0,0.0,0.0);
        for &(y,x) in points { a+=(y-my)*(y-my); b+=(y-my)*(x-mx); c+=(x-mx)*(x-mx); }
        let (a,b,c)=(a/(n-1.0),b/(n-1.0),c/(n-1.0));
        let (centre,spread)=((a+c)/2.0,(((a-c)/2.0).powi(2)+b*b).sqrt());
        let (small,large)=(centre-spread,centre+spread);
        if large<=100.0*small.max(1.0) { return false; }
        let (vy,vx)=if b!=0.0 { (large-c,b) } else if a>=c { (1.0,0.0) } else { (0.0,1.0) };
        let along:Vec<f64>=points.iter().map(|p|p.0*vy+p.1*vx).collect();
        let norm=(vy*vy+vx*vx).sqrt();
        let ptp=(along.iter().copied().fold(f64::NEG_INFINITY,f64::max)-along.iter().copied().fold(f64::INFINITY,f64::min))/norm;
        ptp>=0.2*longest
    })
}

/// quality.noise_grid: tile noise and background of a stack, the robust sky and the noise of
/// neighbour differences.
fn noise_grid(image:&[f32],height:usize,width:usize,workers:usize)->Result<Value,String> {
    let tile=32usize.max(height.max(width).div_ceil(20));
    let rows:Vec<usize>=(0..height).step_by(tile).collect();
    let mut cells:Vec<Vec<(Option<f64>,Option<f64>)>>=vec![Vec::new();rows.len()];
    let seeds:Vec<(usize,&mut Vec<(Option<f64>,Option<f64>)>)>=rows.iter().copied().zip(cells.iter_mut()).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(y,line),_|{
        for x in (0..width).step_by(tile) {
            let mut valid:Vec<f32>=Vec::new();
            for row in y..(y+tile).min(height) { valid.extend(image[row*width+x..row*width+(x+tile).min(width)].iter().copied().filter(|v|v.is_finite())); }
            if valid.len()<32 { line.push((None,None)); continue; }
            let centre=median(&mut valid.clone());
            let mut deviation:Vec<f32>=valid.iter().map(|v|(v-centre).abs()).collect();
            let sigma=1.4826f32*median(&mut deviation);
            let limit=(3.0*f64::from(sigma).max(1e-12)) as f32;
            let trimmed:Vec<f32>=valid.iter().copied().filter(|v|(v-centre).abs()<limit).collect();
            let noise=if trimmed.len()>16 { mean_std(&trimmed,1).1 } else { sigma };
            line.push((Some(f64::from(noise)),Some(f64::from(centre))));
        }
    })?;
    let limit=(image.len()/500_000).max(1);
    let mut sample:Vec<f32>=image.iter().copied().filter(|v|v.is_finite()).step_by(limit).collect();
    let centre=median(&mut sample.clone());
    for v in sample.iter_mut() { *v=(*v-centre).abs(); }
    let sigma=1.4826f32*median(&mut sample);
    let (across,down)=(height*(width-1),(height-1)*width);
    let mut diff:Vec<f32>=(0..across).step_by((across/200_000).max(1)).map(|k|{ let (r,c)=(k/(width-1),k%(width-1)); image[r*width+c+1]-image[r*width+c] })
        .chain((0..down).step_by((down/200_000).max(1)).map(|k|image[k+width]-image[k])).filter(|v|v.is_finite()).collect();
    let difference=if diff.is_empty() { None } else {
        let m=median(&mut diff.clone());
        for v in diff.iter_mut() { *v=(*v-m).abs(); }
        Some(f64::from(1.4826f32*median(&mut diff)/std::f64::consts::SQRT_2 as f32))
    };
    Ok(json!({"noise":cells.iter().map(|l|l.iter().map(|c|c.0).collect::<Vec<_>>()).collect::<Vec<_>>(),
        "background":cells.iter().map(|l|l.iter().map(|c|c.1).collect::<Vec<_>>()).collect::<Vec<_>>(),
        "tile":tile,"width":width,"height":height,"backgroundMedian":f64::from(centre),"robustSigma":f64::from(sigma),
        "differenceNoise":difference}))
}

/// "stats": pixel statistics of a 2-D float32 image, and the noise map when "grid" is true.
/// "spatial": background variation, dark fraction and a bright trail on a copy reduced to block means
/// (so a thin trail is not stepped over and stands out of a lower noise), given the sky "background" and "noise".
pub(crate) fn quality(req:&Value,image:&[f32],workers:usize)->Result<Value,String> {
    let (height,width)=(req["height"].as_u64().unwrap_or(0) as usize,req["width"].as_u64().unwrap_or(0) as usize);
    if height==0 || width==0 || image.len()!=height*width { return Err("Invalid size".into()); }
    match req["op"].as_str() {
        Some("stats")=>{
            let values:Cow<[f32]>=if image.iter().all(|v|v.is_finite()) { image.into() } else { image.iter().copied().filter(|v|v.is_finite()).collect() };
            let mut found=json!({"validPixels":values.len(),"invalidPixels":image.len()-values.len()});
            if !values.is_empty() {
                let (mean,std)=mean_std(&values,workers);
                found["mean"]=json!(f64::from(mean));
                found["stdDev"]=json!(f64::from(std));
                let (mut low,mut high)=([f32::INFINITY;16],[f32::NEG_INFINITY;16]);
                for part in values.chunks(16) { for ((l,h),&v) in low.iter_mut().zip(&mut high).zip(part) { *l=l.min(v); *h=h.max(v); } }
                found["minimum"]=json!(f64::from(low.into_iter().fold(f32::INFINITY,f32::min)));
                found["maximum"]=json!(f64::from(high.into_iter().fold(f32::NEG_INFINITY,f32::max)));
            }
            if req["grid"].as_bool()==Some(true) { found["noiseMap"]=noise_grid(image,height,width,workers)?; }
            Ok(found)
        }
        Some("spatial")=>{
            let (background,noise)=(req["background"].as_f64().ok_or("Missing background")?,req["noise"].as_f64().ok_or("Missing noise")?);
            let sky=background as f32;
            let step=(height.min(width)/512).max(1);
            let (h,w)=(height/step,width/step);
            let mut small=vec![0f32;h*w];
            crate::display::reduce(image,(height,width,1),None,step,&mut small,workers)?;
            for v in small.iter_mut() { *v=if v.is_finite() { *v-sky } else { 0.0 }; }
            let mut blurred=gaussian(&small,h,w,&GAUSS3.map(f64::from_bits),reflect,workers)?;
            let spread=f64::from(percentile(&mut blurred.clone(),95.0)-percentile(&mut blurred,5.0));  // numpy subtracts the float32 percentiles
            let dark=(-4.0*noise) as f32;
            let dark_fraction=small.iter().filter(|&&v|v<dark).count() as f64/small.len() as f64;
            let broad=gaussian(&small,h,w,&GAUSS8.map(f64::from_bits),reflect,workers)?;
            let bright=(15.0*crate::plane::noise(&small,h,w,workers)?.unwrap_or(noise)) as f32;  // of the means
            let mask:Vec<bool>=small.iter().zip(&broad).map(|(v,b)|v-b>bright).collect();
            Ok(json!({"backgroundVariation":spread,"darkFraction":dark_fraction,"track":bright_track(&mask,h,w)}))
        }
        _=>Err("Invalid quality operation".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pairwise_matches_numpy_blocks() {
        let a:Vec<f32>=(0..1000).map(|i|(i as f32)*0.1+3e4).collect();
        let plain=pairwise(&a,&|v|v,1);
        assert_eq!(plain,pairwise(&a,&|v|v,8));
        assert!((f64::from(plain)-a.iter().map(|&v|f64::from(v)).sum::<f64>()).abs()<1.0);
    }

    #[test]
    fn a_long_thin_line_is_a_track_and_a_blob_is_not() {
        let (h,w)=(200,200);
        let mut mask=vec![false;h*w];
        for x in 10..190 { mask[100*w+x]=true; mask[101*w+x]=true; }
        assert!(bright_track(&mask,h,w));
        let mut blob=vec![false;h*w];
        for y in 50..120 { for x in 50..120 { blob[y*w+x]=true; } }
        assert!(!bright_track(&blob,h,w));
    }

    #[test]
    fn a_thin_slanted_trail_is_found_in_a_large_frame() {
        let (h,w)=(1600,2400);
        let mut seed=7u32;
        let mut image:Vec<f32>=(0..h*w).map(|_|(0..4).map(|_|{ seed^=seed<<13;seed^=seed>>17;seed^=seed<<5; seed as f32/4294967296.0 }).sum::<f32>()*17.32).collect();  // noise 10
        let ask=|image:&[f32]|quality(&json!({"op":"spatial","height":h,"width":w,"background":34.6,"noise":10.0}),image,4).unwrap()["track"]==true;
        assert!(!ask(&image));
        for y in 0..h { let x=400+y*4/5; for k in 0..2 { image[y*w+x+k]+=300.0; } }
        assert!(ask(&image));
    }

    #[test]
    fn percentile_interpolates_like_numpy() {
        let mut v:Vec<f32>=(0..11).map(|i|i as f32).collect();
        assert_eq!(percentile(&mut v,95.0),9.5);
        assert_eq!(percentile(&mut v,5.0),0.5);
    }
}
