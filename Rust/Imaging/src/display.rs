//! Display-only colour interpolation and stretching. Same rules and float32 arithmetic as the
//! numpy version that was in Backend/Imaging/display.py (see Workspace/render-parity.py).
use serde_json::{Value,json};
use std::sync::atomic::AtomicBool;
use crate::pool;

const BAD:&str="Невалидно разтягане.";

/// Rows per pool item: several items per worker, so an idle worker has something to take.
fn rows_per_block(height:usize,workers:usize)->usize { height.div_ceil(workers*8).max(1) }

/// scipy.ndimage "mirror" edge: d c b | a b c d | c b a
pub(crate) fn mirror(i:isize,n:isize)->usize {
    if n==1 { 0 } else if i<0 { (-i) as usize } else if i>=n { (2*n-2-i) as usize } else { i as usize }
}

/// Bilinear CFA interpolation: each colour is the 3×3 [1 2 1; 2 4 2; 1 2 1] weighted mean of the
/// finite pixels of that colour around it. `effective` is the 2×2 pattern at the top left.
/// Only every `step_y`-th row and `step_x`-th column is computed: the full result `[::step_y, ::step_x]`.
pub(crate) fn demosaic(data:&[f32],height:usize,width:usize,effective:&[u8;4],(step_y,step_x):(usize,usize),out:&mut [f32],workers:usize)->Result<(),String> {
    let (step_y,step_x)=(step_y.max(1),step_x.max(1));
    let (rows_out,columns)=(height.div_ceil(step_y),width.div_ceil(step_x));
    if data.len()!=height*width || out.len()!=rows_out*columns*3 || data.is_empty() { return Err("Невалиден размер на изображението.".into()); }
    let colour=|letter:u8|match letter { b'R'=>0, b'G'=>1, _=>2 };
    let rows=rows_per_block(rows_out,workers);
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut(rows*columns*3).enumerate().map(|(i,c)|(i*rows,c)).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(first,block),_|{
        for (r,line) in block.chunks_mut(columns*3).enumerate() {
            let y=((first+r)*step_y) as isize;
            for (i,x) in (0..width).step_by(step_x).enumerate() {
                let (mut signal,mut weight)=([0f64;3],[0f64;3]);
                for dy in -1..=1_isize {
                    let yy=mirror(y+dy,height as isize);
                    for dx in -1..=1_isize {
                        let xx=mirror(x as isize+dx,width as isize);
                        let value=data[yy*width+xx];
                        if !value.is_finite() { continue; }
                        let k=f64::from([1u8,2,4][((dy==0) as usize)+((dx==0) as usize)]);
                        let c=colour(effective[(yy%2)*2+xx%2]);
                        signal[c]+=k*f64::from(value);
                        weight[c]+=k;
                    }
                }
                for c in 0..3 {
                    let w=weight[c] as f32;
                    line[i*3+c]=if w>0.0 { signal[c] as f32/w } else { 0.0 };
                }
            }
        }
    })
}

/// A picture `step` times smaller: each pixel is the mean of the finite values in its step × step block
/// (NaN when there are none), of each channel; a CFA image (`effective`, its 2×2 pattern) gives three
/// colours, each the mean of its own photosites. What does not fill a block at the far edges is left out.
pub(crate) fn reduce(data:&[f32],(height,width,channels):(usize,usize,usize),effective:Option<&[u8;4]>,step:usize,out:&mut [f32],workers:usize)->Result<(),String> {
    let (rows,columns)=(height/step.max(1),width/step.max(1));
    let made=if effective.is_some() { 3 } else { channels };
    if step==0 || (effective.is_some() && (step<2 || channels!=1)) || !(1..=4).contains(&channels) || data.len()!=height*width*channels
        || out.len()!=rows*columns*made || out.is_empty() { return Err("Невалиден размер на изображението.".into()); }
    let colours=effective.map(|e|e.map(|letter|match letter { b'R'=>0, b'G'=>1, _=>2 }));
    // where each value of an even and of an odd row goes in the reduced one
    let goes=[0,1].map(|odd|(0..columns*step*channels).map(|k|{ let x=k/channels; x/step*made+colours.map_or(k%channels,|e|e[odd*2+x%2]) }).collect::<Vec<_>>());
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut(columns*made).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(r,line),_|{
        let mut sums=vec![(0f64,0u32);line.len()];
        for y in r*step..(r+1)*step {
            for (&value,&to) in data[y*width*channels..].iter().zip(&goes[y%2]) { if value.is_finite() { sums[to].0+=f64::from(value); sums[to].1+=1; } }
        }
        for (o,(sum,count)) in line.iter_mut().zip(sums) { *o=if count>0 { (sum/f64::from(count)) as f32 } else { f32::NAN }; }
    })
}

/// One stretch: black, white and (automatic stretch only) midtones.
#[derive(Clone,Copy)]
struct Levels { black:f64, white:f64, midtones:Option<f64> }

fn mtf32(x:f32,midtones:f64)->f32 {
    let m=midtones.clamp(1e-6,1.0-1e-6);
    let x=x.clamp(0.0,1.0);
    let den=(2.0*m-1.0) as f32*x-m as f32;
    if den.abs()>1e-15 { (m-1.0) as f32*x/den } else { 0.0 }
}

fn mtf64(x:f64,midtones:f64)->f64 {
    let m=midtones.clamp(1e-6,1.0-1e-6);
    let x=x.clamp(0.0,1.0);
    let den=(2.0*m-1.0)*x-m;
    if den.abs()>1e-15 { (m-1.0)*x/den } else { 0.0 }
}

/// numpy's median of float32 values (mean of the two middle ones in float32).
fn median(values:&mut [f32])->f32 {
    let n=values.len();
    let (_,upper,_)=values.select_nth_unstable_by(n/2,f32::total_cmp);
    let upper=*upper;
    if n%2==1 { return upper; }
    let lower=values[..n/2].iter().copied().fold(f32::NEG_INFINITY,f32::max);
    (lower+upper)/2.0
}

/// numpy's linear percentile; picks the two neighbours instead of sorting everything.
fn percentile(values:&mut [f32],q:f64)->f64 {
    let index=(q/100.0*(values.len()-1) as f64).clamp(0.0,(values.len()-1) as f64);
    let (below,t)=(index.floor() as usize,index-index.floor());
    let (_,a,above)=values.select_nth_unstable_by(below,f32::total_cmp);
    let a=*a;
    let b=if t>0.0 { above.iter().copied().fold(f32::INFINITY,f32::min) } else { a };
    let span=f64::from(b-a);
    if t>=0.5 { f64::from(b)-span*(1.0-t) } else { f64::from(a)+span*t }
}

struct Options { mode:i64, fixed:Vec<Levels>, black_percent:f64, white_percent:f64, midtone:f64, gamma:f64, negative:bool }

fn options(req:&Value)->Result<Options,String> {
    let num=|key:&str,default:f64|req[key].as_f64().unwrap_or(default);
    let fixed=match &req["fixed"] {
        Value::Null=>Vec::new(),
        Value::Array(list)=>list.iter().map(|given|{
            let black=given["black"].as_f64().ok_or(BAD)?;
            let white=given["white"].as_f64().ok_or(BAD)?;
            let midtones=given["midtones"].as_f64();
            Ok(Levels{black,white,midtones})
        }).collect::<Result<_,String>>()?,
        _=>return Err(BAD.into()),
    };
    Ok(Options{mode:req["mode"].as_i64().unwrap_or(0),fixed,black_percent:num("blackPercent",0.0),white_percent:num("whitePercent",100.0),
        midtone:num("midtone",0.5),gamma:num("gamma",1.0),negative:req["negative"].as_bool().unwrap_or(false)})
}

/// Black, white and midtones of one part (the whole image or one colour), from a sample of
/// at most ~500 000 positions; None when the part has no finite value.
fn levels(values:&mut Vec<f32>,index:usize,o:&Options)->Result<Option<Levels>,String> {
    if values.is_empty() { return Ok(None); }
    if !o.fixed.is_empty() {
        let given=o.fixed[index.min(o.fixed.len()-1)];
        let midtones=if o.mode==0 { Some(given.midtones.ok_or(BAD)?) } else { None };
        if !(given.black.is_finite() && given.white.is_finite() && given.white>given.black) || midtones.is_some_and(|m|!(0.0<m && m<1.0)) {
            return Err(BAD.into());
        }
        return Ok(Some(Levels{midtones,..given}));
    }
    if o.mode==0 {
        let high=f64::from(values.iter().copied().fold(f32::NEG_INFINITY,f32::max));
        let middle=median(values);
        for v in values.iter_mut() { *v=(*v-middle).abs(); }
        let middle=f64::from(middle);
        let sigma=1.4826*f64::from(median(values));
        let black=middle-2.8*sigma;
        let white=if high<=black { black+(black.abs()*1e-6).max(1.0) } else { high };
        let normalized=((middle-black)/(white-black)).clamp(1e-6,0.999999);
        let midtones=mtf64(normalized,0.25).clamp(1e-6,0.999999);
        return Ok(Some(Levels{black,white,midtones:Some(midtones)}));
    }
    if o.mode==2 {
        // numpy returns the percentiles as float32
        let black=f64::from(percentile(values,o.black_percent) as f32);
        let white=f64::from(percentile(values,o.white_percent) as f32);
        return Ok(Some(Levels{black,white,midtones:None}));
    }
    let (lo,hi)=values.iter().fold((f32::INFINITY,f32::NEG_INFINITY),|(lo,hi),&v|(lo.min(v),hi.max(v)));
    Ok(Some(Levels{black:f64::from(lo),white:f64::from(hi),midtones:None}))
}

fn map(v:f32,levels:Option<Levels>,o:&Options,power:f32)->f32 {
    let Some(l)=levels else { return 0.0 };
    let normalized=if o.mode==0 {
        mtf32((v-l.black as f32)/((l.white-l.black) as f32),l.midtones.unwrap_or(0.5))
    } else {
        let x=((v-l.black as f32)/((l.white-l.black).max(1e-12) as f32)).clamp(0.0,1.0);
        match o.mode {
            2=>mtf32(x,o.midtone),
            3=>((10.0*x).asinh() as f64/10f64.asinh()) as f32,
            4=>((100.0*x).ln_1p() as f64/100f64.ln_1p()) as f32,
            5=>x.sqrt(),
            6=>x*x,
            _=>x,
        }
    };
    let clipped=normalized.clamp(0.0,1.0);
    let result=if power==1.0 { clipped } else { clipped.powf(power) };
    let result=if o.negative { 1.0-result } else { result };
    if result.is_nan() { 0.0 } else if result==f32::INFINITY { 1.0 } else if result==f32::NEG_INFINITY { 0.0 } else { result }
}

/// Stretch `data` (height × width × channels) to 0…1 into `out`. With `separate` each of the
/// first three colours gets its own levels (and `out` has 3 channels). Returns the levels used.
pub(crate) fn stretch(req:&Value,data:&[f32],out:&mut [f32],workers:usize)->Result<Value,String> {
    let shape:Vec<usize>=req["shape"].as_array().ok_or("Missing shape")?.iter().map(|v|v.as_u64().unwrap_or(0) as usize).collect();
    let (height,width,channels)=match shape[..] { [h,w]=>(h,w,1), [h,w,c]=>(h,w,c), _=>return Err("Невалиден размер на изображението.".into()) };
    let separate=req["separate"].as_bool().unwrap_or(false) && shape.len()==3;
    if separate && channels<3 { return Err("Цветното изображение има по-малко от 3 канала.".into()); }
    let out_channels=if separate { 3 } else { channels };
    if data.len()!=height*width*channels || out.len()!=height*width*out_channels { return Err("Невалиден размер на изображението.".into()); }
    let o=options(&req["options"])?;
    let parts=if separate { 3 } else { 1 };
    let per_part=if separate { height*width } else { height*width*channels };
    let stride=((per_part as f64/500000.0).sqrt().ceil() as usize).max(1);
    let mut used=Vec::new();
    let mut chosen=Vec::with_capacity(parts);
    for part in 0..parts {
        let mut values=Vec::new();
        for y in (0..height).step_by(stride) {
            for x in (0..width).step_by(stride) {
                let at=(y*width+x)*channels;
                let pixel=if separate { &data[at+part..at+part+1] } else { &data[at..at+channels] };
                values.extend(pixel.iter().copied().filter(|v|v.is_finite()));
            }
        }
        let found=levels(&mut values,part,&o)?;
        if let Some(l)=found { used.push(json!({"black":l.black,"white":l.white,"midtones":l.midtones})); }
        chosen.push(found);
    }
    let power=(1.0/o.gamma.max(0.1)) as f32;
    let rows=rows_per_block(height,workers);
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut(rows*width*out_channels).enumerate().map(|(i,c)|(i*rows,c)).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(first,block),_|{
        let source=&data[first*width*channels..];
        for (i,o_pixel) in block.chunks_mut(out_channels).enumerate() {
            let pixel=&source[i*channels..i*channels+channels];
            for (c,slot) in o_pixel.iter_mut().enumerate() {
                *slot=map(pixel[c],chosen[if separate { c } else { 0 }],&o,power);
            }
        }
    })?;
    Ok(Value::Array(used))
}

/// 0…1 floats to the 8-bit screen picture, as numpy's (clip(v, 0, 1) * 255).astype(uint8).
/// A 0…1 mono picture in false colour, straight to 8-bit RGB, as the viewer did with numpy in
/// float32: palette 1 [3x−1, 3x, 2−3x] each clipped to 0…1, palette 2 [x, x, √x].
pub(crate) fn palette(data:&[f32],palette:u32,out:&mut [u8],workers:usize)->Result<(),String> {
    if data.len()*3!=out.len() || !(1..=2).contains(&palette) { return Err("Невалиден размер на изображението.".into()); }
    let byte=|v:f32|(v.clamp(0.0,1.0)*255.0) as u8;
    let block=(data.len()/(workers*8)).max(65536);
    let seeds:Vec<(&[f32],&mut [u8])>=data.chunks(block).zip(out.chunks_mut(block*3)).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(data,out),_|{
        for (o,&x) in out.chunks_exact_mut(3).zip(data) {
            let rgb=if palette==1 { [(3.0*x-1.0).clamp(0.0,1.0),(3.0*x).clamp(0.0,1.0),(2.0-3.0*x).clamp(0.0,1.0)] } else { [x,x,x.sqrt()] };
            for (b,v) in o.iter_mut().zip(rgb) { *b=byte(v); }
        }
    })
}

pub(crate) fn to_bytes(data:&[f32],out:&mut [u8],workers:usize)->Result<(),String> {
    if data.len()!=out.len() { return Err("Невалиден размер на изображението.".into()); }
    let block=(data.len()/(workers*8)).max(65536);
    let seeds:Vec<(&[f32],&mut [u8])>=data.chunks(block).zip(out.chunks_mut(block)).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(data,out),_|{
        for (o,v) in out.iter_mut().zip(data) { *o=(v.clamp(0.0,1.0)*255.0) as u8; }
    })
}

/// np.mean of float32 values: float32 sum, divided in float64, rounded back to float32.
fn mean(values:&[f32])->f32 { (f64::from(crate::quality::pairwise(values,&|v|v,1))/values.len() as f64) as f32 }

/// Bin edges as np.histogram makes them: from float32 limits in float32, from a given
/// (float64) range in float64 and then rounded to float32.
fn edges(first:f64,last:f64,bins:usize,narrow:bool)->Vec<f32> {
    let mut list:Vec<f32>=if narrow {
        let (first,last)=(first as f32,last as f32);
        let (delta,div)=(last-first,bins as f32);
        let step=delta/div;
        (0..=bins).map(|i|if step==0.0 { i as f32/div*delta } else { i as f32*step }+first).collect()
    } else {
        let (delta,div)=(last-first,bins as f64);
        let step=delta/div;
        (0..=bins).map(|i|(if step==0.0 { i as f64/div*delta } else { i as f64*step }+first) as f32).collect()
    };
    list[bins]=last as f32;
    list
}

/// Histograms of the finite values of each channel (`data` is pixels × `channels`), into `out`
/// (channels × bins counts). Range: null — from the finite values as np.histogram does by default;
/// [low, high] — that range; "finite" — the finite minimum to maximum (or minimum + 1).
/// With "statistics" it also gives the mean and median of all finite values.
pub(crate) fn histogram(req:&Value,data:&[f32],out:&mut [i64],workers:usize)->Result<Value,String> {
    let bins=req["bins"].as_u64().unwrap_or(0) as usize;
    let channels=req["channels"].as_u64().unwrap_or(1).max(1) as usize;
    if bins==0 || data.len()%channels!=0 || out.len()!=bins*channels { return Err("Невалидна хистограма.".into()); }
    let (low,high,finite)=data.iter().filter(|v|v.is_finite())
        .fold((f32::INFINITY,f32::NEG_INFINITY,0usize),|(lo,hi,n),&v|(lo.min(v),hi.max(v),n+1));
    let (mut first,mut last,narrow)=match &req["range"] {
        Value::Null if finite==0=>(0.0,1.0,true),
        Value::Null=>(f64::from(low),f64::from(high),true),
        Value::String(s) if s=="finite"=>{
            let (lo,hi)=if finite==0 { (0.0,1.0) } else { (f64::from(low),f64::from(high)) };
            (lo,if hi>lo { hi } else { lo+1.0 },false)
        },
        Value::Array(pair) if pair.len()==2=>(pair[0].as_f64().ok_or("Невалидна хистограма.")?,pair[1].as_f64().ok_or("Невалидна хистограма.")?,false),
        _=>return Err("Невалидна хистограма.".into()),
    };
    if !(first.is_finite() && last.is_finite() && first<=last) { return Err("Невалидна хистограма.".into()); }
    if first==last { (first,last)=(first-0.5,last+0.5); }
    if narrow { (first,last)=(f64::from(first as f32),f64::from(last as f32)); }
    let edge=edges(first,last,bins,narrow);
    let (first32,denominator)=(first as f32,last-first);
    let narrow_denominator=last as f32-first32;
    let index=|v:f32|->Option<usize>{
        if !v.is_finite() || f64::from(v)<first || f64::from(v)>last { return None; }
        let estimate=if narrow { ((v-first32)/narrow_denominator*bins as f32) as usize } else { (f64::from(v-first32)/denominator*bins as f64) as usize };
        let mut i=estimate.min(bins-1);
        // as numpy: the estimate may be one bin off near an edge; the last bin keeps its right edge.
        if v<edge[i] && i>0 { i-=1; }
        if i!=bins-1 && v>=edge[i+1] { i+=1; }
        Some(i)
    };
    let counts=std::sync::Mutex::new(vec![0i64;bins*channels]);
    let pixels=data.len()/channels;
    let block=(pixels/(workers*8)).max(16384)*channels;
    let seeds:Vec<&[f32]>=data.chunks(block).collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|part,_|{
        let mut own=vec![0i64;bins*channels];
        for pixel in part.chunks_exact(channels) {
            for (c,&v) in pixel.iter().enumerate() { if let Some(i)=index(v) { own[c*bins+i]+=1; } }
        }
        let mut total=counts.lock().unwrap_or_else(|e|e.into_inner());
        for (t,o) in total.iter_mut().zip(own) { *t+=o; }
    })?;
    out.copy_from_slice(&counts.into_inner().unwrap_or_else(|e|e.into_inner()));
    // f32 values go out as float64 numbers, so Python reads exactly the float32 value.
    let some=|v:f32|if finite>0 { Some(f64::from(v)) } else { None };
    let mut reply=json!({"finite":finite,"low":f64::from(edge[0]),"high":f64::from(edge[bins]),"minimum":some(low),"maximum":some(high)});
    if req["statistics"].as_bool().unwrap_or(false) && finite>0 {
        let mut values:Vec<f32>=data.iter().copied().filter(|v|v.is_finite()).collect();
        reply["mean"]=json!(f64::from(mean(&values)));
        reply["median"]=json!(f64::from(median(&mut values)));
    }
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn demosaic_keeps_known_colours_and_mirrors_edges() {
        // 2×2 RGGB with every pixel known: each output colour is the weighted mean of that colour.
        let data=[10.0,20.0,30.0,40.0];
        let mut out=[0f32;12];
        demosaic(&data,2,2,b"RGGB",(1,1),&mut out,2).unwrap();
        assert_eq!(&out[0..3],&[10.0,25.0,40.0]);
        assert_eq!(&out[9..12],&[10.0,25.0,40.0]);
        let nan=[f32::NAN;4];
        demosaic(&nan,2,2,b"RGGB",(1,1),&mut out,1).unwrap();
        assert!(out.iter().all(|&v|v==0.0));
        // every step-th pixel of the full result
        let data:Vec<f32>=(0..35).map(|v|(v*v%17) as f32).collect();
        let (mut full,mut some)=(vec![0f32;105],vec![0f32;2*4*3]);
        demosaic(&data,5,7,b"GBRG",(1,1),&mut full,3).unwrap();
        demosaic(&data,5,7,b"GBRG",(3,2),&mut some,3).unwrap();
        let expected:Vec<f32>=[0,3].iter().flat_map(|&y|[0,2,4,6].map(move|x|(y*7+x)*3)).flat_map(|at|full[at..at+3].to_vec()).collect();
        assert_eq!(some,expected);
    }

    #[test]
    fn bytes_histogram_and_mean_like_numpy() {
        let mut out=[0u8;5];
        to_bytes(&[-1.0,0.5,1.0,2.0,f32::NAN],&mut out,2).unwrap();
        assert_eq!(out,[0,127,255,255,0]);
        // np.histogram([1, 2, 2, 3, nan] finite, bins=2) -> [1, 3], edges 1 … 3
        let mut counts=[0i64;2];
        let found=histogram(&json!({"bins":2}),&[1.0,2.0,2.0,3.0,f32::NAN],&mut counts,2).unwrap();
        assert_eq!((counts,found["low"].as_f64(),found["high"].as_f64()),([1,3],Some(1.0),Some(3.0)));
        // one value: edges ±0.5; two channels each counted on their own
        let found=histogram(&json!({"bins":4,"channels":2,"range":"finite","statistics":true}),&[5.0,5.0,5.0,5.0],&mut [0i64;8],1).unwrap();
        assert_eq!((found["low"].as_f64(),found["high"].as_f64(),found["mean"].as_f64()),(Some(5.0),Some(6.0),Some(5.0)));
        let values:Vec<f32>=(0..1000).map(|v|0.1+v as f32*0.37).collect();
        let simple:f64=values.iter().map(|&v|f64::from(v)).sum::<f64>()/1000.0;
        assert!((f64::from(mean(&values))-simple).abs()<1e-3);
    }

    #[test]
    fn stretch_modes_and_fixed_levels() {
        let data:Vec<f32>=(0..100).map(|v|v as f32).collect();
        let mut out=vec![0f32;100];
        let used=stretch(&json!({"shape":[10,10],"options":{"mode":1}}),&data,&mut out,3).unwrap();
        assert_eq!(used,json!([{"black":0.0,"white":99.0,"midtones":null}]));
        assert_eq!((out[0],out[99]),(0.0,1.0));
        let used=stretch(&json!({"shape":[10,10],"options":{"mode":0}}),&data,&mut out,3).unwrap();
        assert!(used[0]["midtones"].as_f64().unwrap()>0.0);
        let bad=json!({"shape":[10,10],"options":{"mode":0,"fixed":[{"black":5,"white":1,"midtones":0.5}]}});
        assert_eq!(stretch(&bad,&data,&mut out,1).unwrap_err(),BAD);
        let rgb:Vec<f32>=(0..300).map(|v|(v%3) as f32*(v/3) as f32).collect();
        let mut out=vec![0f32;300];
        assert_eq!(stretch(&json!({"shape":[10,10,3],"separate":true,"options":{"mode":1}}),&rgb,&mut out,2).unwrap().as_array().unwrap().len(),3);
        let mut empty=vec![1f32;4];
        assert_eq!(stretch(&json!({"shape":[2,2],"options":{}}),&[f32::NAN;4],&mut empty,1).unwrap(),json!([]));
        assert_eq!(empty,vec![0.0;4]);
    }
}
