//! Star detection and Gaussian PSF fits, as Backend/Analysis/psf.py did with SciPy
//! (gaussian_filter, maximum_filter, least_squares). Smoothing and peaks follow SciPy's arithmetic;
//! the fit is our own bounded Levenberg–Marquardt, so the results agree with SciPy's within a small
//! tolerance, not bit for bit (see Workspace/stars-parity.py).
use serde_json::{Value,json};
use std::sync::atomic::AtomicBool;
use crate::pool;

const FWHM_FACTOR:f64=2.3548200450309493;  // sqrt(8 ln 2)

/// SciPy's Gaussian weights (truncate 4): exp(-x²/2σ²) / sum, for x = 0…radius.
fn kernel(sigma:f64)->Vec<f64> {
    let radius=(4.0*sigma+0.5) as i64;
    let all:Vec<f64>=(-radius..=radius).map(|x|(-0.5/(sigma*sigma)*(x*x) as f64).exp()).collect();
    let sum:f64=all.iter().sum();
    all[radius as usize..].iter().map(|v|v/sum).collect()
}

/// scipy "mirror" edge (d c b | a b c d | c b a) and "reflect" edge (d c b a | a b c d | d c b a).
fn mirror(i:isize,n:isize)->usize { crate::display::mirror(i,n) }
fn reflect(i:isize,n:isize)->usize { if i<0 { (-i-1) as usize } else if i>=n { (2*n-1-i) as usize } else { i as usize } }

/// One symmetric correlation tap sum, in SciPy's order: centre, then the farthest pair first.
#[inline]
fn tap(w:&[f64],at:impl Fn(isize)->f64)->f64 {
    let mut sum=at(0)*w[0];
    for j in (1..w.len()).rev() { sum+=(at(-(j as isize))+at(j as isize))*w[j]; }
    sum
}

/// gaussian_filter(image, sigma, mode='mirror') of a float32 image: rows, then columns, each pass
/// computed in float64 and stored as float32.
fn smooth(image:&[f32],height:usize,width:usize,sigma:f64,workers:usize)->Result<Vec<f32>,String> {
    let w=kernel(sigma);
    let (h,wd)=(height as isize,width as isize);
    let mut first=vec![0f32;image.len()];
    let block=(height.div_ceil(workers*8)).max(1)*width;
    let seeds:Vec<(usize,&mut [f32])>=first.chunks_mut(block).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,out),_|{
        for (k,o) in out.iter_mut().enumerate() {
            let i=b*block+k;let (y,x)=((i/width) as isize,i%width);
            *o=tap(&w,|d|f64::from(image[mirror(y+d,h)*width+x])) as f32;
        }
    })?;
    let mut second=vec![0f32;image.len()];
    let seeds:Vec<(usize,&mut [f32])>=second.chunks_mut(block).enumerate().collect();
    let first=&first;
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,out),_|{
        for (k,o) in out.iter_mut().enumerate() {
            let i=b*block+k;let (y,x)=(i/width,(i%width) as isize);
            *o=tap(&w,|d|f64::from(first[y*width+mirror(x+d,wd)])) as f32;
        }
    })?;
    Ok(second)
}

/// maximum_filter(values, 2·radius+1, mode='mirror'): columns, then rows.
fn maximum(values:&[f32],height:usize,width:usize,radius:usize,workers:usize)->Result<Vec<f32>,String> {
    let (h,wd,r)=(height as isize,width as isize,radius as isize);
    let block=(height.div_ceil(workers*8)).max(1)*width;
    let mut first=vec![0f32;values.len()];
    let seeds:Vec<(usize,&mut [f32])>=first.chunks_mut(block).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,out),_|{
        for (k,o) in out.iter_mut().enumerate() {
            let i=b*block+k;let (y,x)=((i/width) as isize,i%width);
            *o=(-r..=r).map(|d|values[mirror(y+d,h)*width+x]).fold(f32::NEG_INFINITY,f32::max);
        }
    })?;
    let mut second=vec![0f32;values.len()];
    let seeds:Vec<(usize,&mut [f32])>=second.chunks_mut(block).enumerate().collect();
    let first=&first;
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,out),_|{
        for (k,o) in out.iter_mut().enumerate() {
            let i=b*block+k;let (y,x)=(i/width,(i%width) as isize);
            *o=(-r..=r).map(|d|first[y*width+mirror(x+d,wd)]).fold(f32::NEG_INFINITY,f32::max);
        }
    })?;
    Ok(second)
}

/// np.gradient of a line: central differences inside, one-sided at the ends.
fn gradient(v:&[f64])->Vec<f64> {
    let n=v.len();
    (0..n).map(|i| if i==0 { v[1]-v[0] } else if i==n-1 { v[n-1]-v[n-2] } else { (v[i+1]-v[i-1])/2.0 }).collect()
}

/// Four radial Gaussian profiles through the peak; the fit box that holds 99.9 % of the energy
/// (psf.profile_box). The inflection of a Gaussian is one sigma from its centre.
fn profile_box(smooth:&[f32],height:usize,width:usize,x:usize,y:usize,minimum_amplitude:f64)->Option<usize> {
    let limit=35.min(x).min(y).min(width-1-x).min(height-1-y);
    if limit<6 { return None; }
    let horizontal:Vec<f64>=(x-limit..=x+limit).map(|i|f64::from(smooth[y*width+i])).collect();
    let vertical:Vec<f64>=(y-limit..=y+limit).map(|i|f64::from(smooth[i*width+x])).collect();
    let (mut widths,mut amplitudes)=(Vec::new(),Vec::new());
    for values in [horizontal,vertical] {
        let first=gradient(&values);let second=gradient(&first);
        let centre=limit as isize;
        for direction in [-1isize,1] {
            let mut previous=centre;let mut found=None;
            for distance in 1..(limit as isize-1) {
                let index=centre+direction*distance;
                let (s,p)=(second[index as usize],second[previous as usize]);
                if s>=0.0 && p<0.0 {
                    let fraction=-p/(s-p);
                    let crossing=(previous as f64+direction as f64*fraction-centre as f64).abs();
                    let slope=(first[previous as usize]*(1.0-fraction)+first[index as usize]*fraction).abs();
                    found=Some((crossing,slope));
                    break;
                }
                previous=index;
            }
            let (crossing,slope)=found?;
            if crossing<1.0 { return None; }
            widths.push(crossing);amplitudes.push(slope*crossing*std::f64::consts::E.sqrt());
        }
    }
    if amplitudes.iter().cloned().fold(f64::INFINITY,f64::min)<minimum_amplitude { return None; }
    for i in [0,2] {
        let (a,b)=(widths[i],widths[i+1]);
        if a.max(b)/a.min(b)>2.0 { return None; }
    }
    let widest=widths.iter().cloned().fold(0.0,f64::max);
    Some(((widest*(-2.0*0.001f64.ln()).sqrt()).ceil() as usize).clamp(5,40))
}

/// Median of the finite values (np.nanmedian); NaN when there are none.
fn nanmedian(mut values:Vec<f64>)->f64 {
    values.retain(|v|!v.is_nan());
    if values.is_empty() { return f64::NAN; }
    values.sort_by(|a,b|a.total_cmp(b));
    let n=values.len();
    if n%2==1 { values[n/2] } else { (values[n/2-1]+values[n/2])/2.0 }
}

/// Largest eigenvalue's eigenvector of [[a, b], [b, d]] with LAPACK's sign (as np.linalg.eigh gives it),
/// and the two eigenvalues (small, large).
fn eigh2(a:f64,b:f64,d:f64)->((f64,f64),(f64,f64)) {
    let mean=(a+d)/2.0;let spread=((a-d)/2.0).hypot(b);
    let (small,large)=(mean-spread,mean+spread);
    if b==0.0 { return ((small,large),if a>d { (1.0,0.0) } else { (0.0,1.0) }); }
    let (vx,vy)=(b,large-a);
    let norm=vx.hypot(vy);let (mut vx,mut vy)=(vx/norm,vy/norm);
    if (vx.abs()>vy.abs() && vx>0.0) || (vx.abs()<=vy.abs() && vy<0.0) { vx=-vx;vy=-vy; }
    ((small,large),(vx,vy))
}

/// The rotated elliptical Gaussian plus constant: residuals and, when asked, the Jacobian (row major, 7 columns).
struct Model<'a> { xx:&'a [f64], yy:&'a [f64], values:&'a [f64] }

impl Model<'_> {
    fn residuals(&self,p:&[f64;7],out:&mut [f64],jacobian:Option<&mut [f64]>) {
        let [amp,cx,cy,sx,sy,theta,base]=*p;let (c,s)=(theta.cos(),theta.sin());
        let mut jac=jacobian;
        for i in 0..self.xx.len() {
            let (dx,dy)=(self.xx[i]-cx,self.yy[i]-cy);let (u,v)=(c*dx+s*dy,-s*dx+c*dy);
            let gaussian=(-0.5*((u/sx).powi(2)+(v/sy).powi(2))).exp();let star=amp*gaussian;
            out[i]=star+base-self.values[i];
            if let Some(j)=jac.as_deref_mut() {
                let row=&mut j[i*7..i*7+7];
                row[0]=gaussian;
                row[1]=star*(u*c/(sx*sx)-v*s/(sy*sy));
                row[2]=star*(u*s/(sx*sx)+v*c/(sy*sy));
                row[3]=star*u*u/sx.powi(3);
                row[4]=star*v*v/sy.powi(3);
                row[5]=star*u*v*(1.0/(sy*sy)-1.0/(sx*sx));
                row[6]=1.0;
            }
        }
    }
}

/// Solve the 7×7 symmetric positive system a·x = b (Cholesky); None when it is not positive.
fn cholesky(a:&[[f64;7];7],b:&[f64;7])->Option<[f64;7]> {
    let mut l=[[0f64;7];7];
    for i in 0..7 { for j in 0..=i {
        let mut sum=a[i][j];
        for k in 0..j { sum-=l[i][k]*l[j][k]; }
        if i==j { if !(sum>0.0) { return None; } l[i][i]=sum.sqrt(); } else { l[i][j]=sum/l[j][j]; }
    }}
    let mut y=[0f64;7];
    for i in 0..7 { let mut sum=b[i]; for k in 0..i { sum-=l[i][k]*y[k]; } y[i]=sum/l[i][i]; }
    let mut x=[0f64;7];
    for i in (0..7).rev() { let mut sum=y[i]; for k in i+1..7 { sum-=l[k][i]*x[k]; } x[i]=sum/l[i][i]; }
    Some(x)
}

/// Bounded least squares (Levenberg–Marquardt with Moré's column scaling, steps kept inside the bounds).
/// Success means SciPy's tests (ftol, xtol, gtol 1e-7) were met within 100 evaluations, as
/// least_squares(max_nfev=100) requires; the result is then refined further for accuracy.
fn least_squares(model:&Model,x0:[f64;7],lower:&[f64;7],upper:&[f64;7])->Option<[f64;7]> {
    let n=model.xx.len();
    if (0..7).any(|i|x0[i]<lower[i] || x0[i]>upper[i]) { return None; }  // SciPy: x0 is infeasible
    let mut x=x0;
    for i in 0..7 {  // make_strictly_feasible
        let step=1e-10*x[i].abs().max(1.0);
        if x[i]==lower[i] { x[i]=(lower[i]+step).min(upper[i]); } else if x[i]==upper[i] { x[i]=(upper[i]-step).max(lower[i]); }
    }
    let (mut f,mut jac,mut trial)=(vec![0f64;n],vec![0f64;n*7],vec![0f64;n]);
    model.residuals(&x,&mut f,Some(&mut jac));
    if f.iter().any(|v|!v.is_finite()) { return None; }  // SciPy: residuals are not finite in the initial point
    let cost=|r:&[f64]|0.5*r.iter().map(|v|v*v).sum::<f64>();
    let mut current=cost(&f);
    let (mut evaluations,mut converged)=(1usize,false);
    let mut scale=[0f64;7];
    let (mut mu,mut nu)=(-1.0f64,2.0f64);
    loop {
        let mut a=[[0f64;7];7];let mut g=[0f64;7];
        for i in 0..n { let row=&jac[i*7..i*7+7];
            for p in 0..7 { g[p]+=row[p]*f[i]; for q in 0..=p { a[p][q]+=row[p]*row[q]; } } }
        for p in 0..7 { for q in 0..p { a[q][p]=a[p][q]; } scale[p]=scale[p].max(a[p][p].sqrt()); }
        if !g.iter().all(|v|v.is_finite()) { return converged.then_some(x); }
        // variables held at a bound that the descent pushes against stay fixed in this step
        let blocked:[bool;7]=std::array::from_fn(|p|(x[p]<=lower[p] && g[p]>0.0) || (x[p]>=upper[p] && g[p]<0.0));
        // the gradient that can still be followed, in the scaled variables
        let free_gradient=(0..7).map(|p| if blocked[p] { 0.0 } else { (g[p]/scale[p].max(1e-300)).abs() }).fold(0.0,f64::max);
        if free_gradient<1e-7*current.max(1e-300).sqrt() { converged=true; }
        if free_gradient<1e-14*current.max(1e-300).sqrt() || current==0.0 { return Some(x); }
        if mu<0.0 { mu=1e-3*(0..7).map(|p|a[p][p]).fold(0.0,f64::max); }
        let mut accepted=false;
        while !accepted {
            if evaluations>=if converged { 200 } else { 100 } { return converged.then_some(x); }
            let mut damped=a;
            for p in 0..7 { damped[p][p]+=mu*scale[p]*scale[p]; }
            let mut rhs=g.map(|v|-v);
            for p in (0..7).filter(|&p|blocked[p]) {
                for q in 0..7 { damped[p][q]=0.0;damped[q][p]=0.0; }
                damped[p][p]=1.0;rhs[p]=0.0;
            }
            let Some(delta)=cholesky(&damped,&rhs) else { mu*=nu;nu*=2.0;continue; };
            let mut next=x;
            for p in 0..7 { next[p]=(x[p]+delta[p]).clamp(lower[p],upper[p]); }
            let step:[f64;7]=std::array::from_fn(|p|next[p]-x[p]);
            let step_norm=step.iter().map(|v|v*v).sum::<f64>().sqrt();
            let x_norm=x.iter().map(|v|v*v).sum::<f64>().sqrt();
            if step_norm<=1e-15*(1e-15+x_norm) { return converged.then_some(x).or(Some(x)); }
            model.residuals(&next,&mut trial,None);evaluations+=1;
            let after=if trial.iter().all(|v|v.is_finite()) { cost(&trial) } else { f64::INFINITY };
            let mut predicted=0.0;
            for p in 0..7 { predicted-=g[p]*step[p]; for q in 0..7 { predicted-=0.5*step[p]*a[p][q]*step[q]; } }
            let ratio=if predicted>0.0 { (current-after)/predicted } else { -1.0 };
            if ratio>0.0 {
                let reduction=current-after;
                x=next;
                model.residuals(&x,&mut f,Some(&mut jac));
                current=cost(&f);
                mu*=(1.0f64/3.0).max(1.0-(2.0*ratio-1.0).powi(3));nu=2.0;accepted=true;
                if (reduction<1e-7*current && ratio>0.25) || step_norm<1e-7*(1e-7+x_norm) { converged=true; }
                if reduction<=1e-15*current.max(1e-300) || step_norm<1e-12*(1e-12+x_norm) { return converged.then_some(x).or(Some(x)); }
            } else { mu*=nu;nu*=2.0; }
        }
    }
}

/// psf.fit_star: a rotated elliptical Gaussian plus a free local constant sky around (ix, iy).
fn fit_star(image:&[f32],height:usize,width:usize,ix:usize,iy:usize,noise:f64,radius:usize,saturation:Option<f64>)->Option<Value> {
    let probe=6;
    if ix.min(iy).min(width-1-ix).min(height-1-iy)<probe { return None; }
    let side=2*probe+1;
    let cut:Vec<f64>=(0..side*side).map(|k|f64::from(image[(iy-probe+k/side)*width+ix-probe+k%side])).collect();
    if (cut.iter().filter(|v|v.is_finite()).count() as f64)<(cut.len() as f64)*0.9 { return None; }
    let mut border:Vec<f64>=Vec::with_capacity(4*side);
    border.extend(&cut[..side]);border.extend(&cut[side*(side-1)..]);
    for r in 1..side-1 { border.push(cut[r*side]); }
    for r in 1..side-1 { border.push(cut[r*side+side-1]); }
    let sky=nanmedian(border);
    if !sky.is_finite() { return None; }
    // gaussian_filter(nan_to_num(cut, nan=sky), 1): reflect edges, float64
    let clean:Vec<f64>=cut.iter().map(|&v| if v.is_nan() { sky } else if v==f64::INFINITY { f64::MAX } else if v==f64::NEG_INFINITY { f64::MIN } else { v }).collect();
    let w=kernel(1.0);let s=side as isize;
    let mut pass=vec![0f64;side*side];
    for y in 0..side { for x in 0..side { pass[y*side+x]=tap(&w,|d|clean[reflect(y as isize+d,s)*side+x]); } }
    let smooth:Vec<f64>=(0..side*side).map(|k|{ let (y,x)=(k/side,k%side); tap(&w,|d|pass[y*side+reflect(x as isize+d,s)]) }).collect();
    let signal:Vec<f64>=smooth.iter().map(|v|(v-sky).max(0.0)).collect();
    let total:f64=signal.iter().sum();
    if !(total>0.0) { return None; }
    let (mut cx,mut cy)=(0.0,0.0);
    for (k,v) in signal.iter().enumerate() { cx+=v*(k%side) as f64;cy+=v*(k/side) as f64; }
    cx/=total;cy/=total;
    let (mut xx_,mut xy_,mut yy_)=(0.0,0.0,0.0);
    for (k,v) in signal.iter().enumerate() {
        let (dx,dy)=((k%side) as f64-cx,(k/side) as f64-cy);
        xx_+=v*dx*dx;xy_+=v*dx*dy;yy_+=v*dy*dy;
    }
    let ((small,large),(vx,vy))=eigh2(xx_/total,xy_/total,yy_/total);
    let major=(large-1.0).max(0.5).sqrt();let minor=(small-1.0).max(0.4).sqrt();
    let angle=vy.atan2(vx);
    if ix.min(iy).min(width-1-ix).min(height-1-iy)<radius { return None; }
    let side=2*radius+1;
    let threshold=saturation.map(|s|s-(s.abs()*1e-6).max(1e-6));
    let (mut xx,mut yy,mut raw)=(Vec::new(),Vec::new(),Vec::new());
    let (mut peak_value,mut any_saturated)=(f64::NEG_INFINITY,false);
    for k in 0..side*side {
        let v=f64::from(image[(iy-radius+k/side)*width+ix-radius+k%side]);
        if !v.is_nan() { peak_value=peak_value.max(v); }
        let saturated=threshold.is_some_and(|t|v>=t);
        any_saturated|=saturated;
        if v.is_finite() && !saturated { xx.push((k%side) as f64);yy.push((k/side) as f64);raw.push(v); }
    }
    if raw.len()<30 { return None; }
    let amplitude=peak_value-sky;
    if !(amplitude>=5.0*noise) { return None; }
    let values:Vec<f64>=raw.iter().map(|v|(v-sky)/amplitude).collect();
    let r=radius as f64;let p=probe as f64;
    let model=Model{xx:&xx,yy:&yy,values:&values};
    let fit=least_squares(&model,[1.0,r+cx-p,r+cy-p,major.max(0.6),minor.max(0.6),angle,0.0],
                          &[0.01,r-3.0,r-3.0,0.3,0.3,-10.0,-2.0],&[5.0,r+3.0,r+3.0,r,r,10.0,2.0])?;
    let [amp,cx,cy,mut sx,mut sy,mut angle,base]=fit;
    if sy>sx { std::mem::swap(&mut sx,&mut sy);angle+=std::f64::consts::FRAC_PI_2; }
    let (fwhm,fwhm_y)=(FWHM_FACTOR*sx,FWHM_FACTOR*sy);
    let mut residuals=vec![0f64;values.len()];
    model.residuals(&fit,&mut residuals,None);
    let rms=(residuals.iter().map(|v|v*v).sum::<f64>()/residuals.len() as f64).sqrt()*amplitude;
    let peak=amp*amplitude;
    if !(0.9<=fwhm_y && fwhm_y<=fwhm && fwhm<=40.0) || rms/peak.max(1e-15)>0.2 { return None; }
    let mut rings:Vec<(f64,f64)>=(0..values.len()).map(|i|((xx[i]-cx).hypot(yy[i]-cy),(values[i]-base).max(0.0))).collect();
    rings.sort_by(|a,b|a.0.total_cmp(&b.0));
    let half=rings.iter().map(|r|r.1).sum::<f64>()*0.5;
    let mut running=0.0;
    let index=rings.iter().position(|r|{ running+=r.1; running>=half }).unwrap_or(rings.len()-1).min(rings.len()-1);
    Some(json!({"x":ix as f64-r+cx,"y":iy as f64-r+cy,"fwhm":fwhm,"fwhmY":fwhm_y,"roundness":sy/sx,
        "eccentricity":(1.0-(sy/sx).powi(2)).max(0.0).sqrt(),"hfr":rings[index].0,"peakSnr":peak/noise,"weight":peak,
        "angle":angle,"background":sky+base*amplitude,"amplitude":peak,"rmse":rms,"saturated":any_saturated}))
}

/// psf.detect_stars: smoothed local maxima above the threshold, brightest first, each sized by its
/// profile and fitted; up to maxStars accepted stars, ordered by the Gaussian integral.
/// Replies {"stars": [...], "candidates": n}.
pub(crate) fn detect(req:&Value,image:&[f32],workers:usize)->Result<Value,String> {
    let number=|key:&str|req[key].as_f64().ok_or_else(||format!("Missing {key}"));
    let (height,width)=(number("height")? as usize,number("width")? as usize);
    if height*width!=image.len() || height<3 || width<3 { return Err("Невалиден размер на изображението.".into()); }
    let (background,noise,sigma)=(number("background")?,number("noise")?,number("sigma")?);
    let radius=number("radius")? as usize;let roundness=number("roundness")?;let max_stars=number("maxStars")? as usize;
    let saturation=req["saturation"].as_f64();
    let fill=background as f32;
    let clean:Vec<f32>=image.iter().map(|&v|if v.is_finite() { v } else { fill }).collect();
    let smooth=smooth(&clean,height,width,2.0,workers)?;
    let peaks=maximum(&smooth,height,width,radius,workers)?;
    let threshold=(background+sigma*5.0*noise) as f32;
    let mut maxima:Vec<usize>=Vec::new();
    if height>2*radius && width>2*radius {
        for y in radius..height-radius { for x in radius..width-radius {
            let i=y*width+x;
            if smooth[i]>threshold && smooth[i]==peaks[i] { maxima.push(i); }
        }}
    }
    // np.argsort(...)[::-1]: brightest first; equal values, the later pixel first
    maxima.sort_by(|&a,&b|smooth[b].total_cmp(&smooth[a]).then(b.cmp(&a)));
    let candidates=maxima.len();
    maxima.truncate(candidates.min((max_stars*4).max(10000)));
    let minimum=sigma*5.0*noise;
    let mut stars:Vec<Value>=Vec::new();
    // fit in parallel batches, then accept in brightness order until maxStars
    let batch=(workers*32).max(64);
    for part in maxima.chunks(batch) {
        let mut results:Vec<Option<Value>>=vec![None;part.len()];
        let seeds:Vec<(usize,&mut Option<Value>)>=part.iter().cloned().zip(results.iter_mut()).collect();
        pool::run(workers,seeds,&AtomicBool::new(false),|(i,slot),_|{
            let (x,y)=(i%width,i/width);
            let Some(size)=profile_box(&smooth,height,width,x,y,minimum) else { return };
            let Some(star)=fit_star(image,height,width,x,y,noise,size,saturation) else { return };
            if star["roundness"].as_f64().unwrap_or(0.0)<roundness { return; }
            let (sx,sy)=(star["fwhm"].as_f64().unwrap()/FWHM_FACTOR,star["fwhmY"].as_f64().unwrap()/FWHM_FACTOR);
            let smoothed_peak=star["amplitude"].as_f64().unwrap()*sx*sy/((sx*sx+4.0)*(sy*sy+4.0)).sqrt();
            if smoothed_peak<minimum { return; }
            *slot=Some(star);
        })?;
        for star in results.into_iter().flatten() {
            stars.push(star);
            if stars.len()>=max_stars { break; }
        }
        if stars.len()>=max_stars { break; }
    }
    let key=|s:&Value|s["amplitude"].as_f64().unwrap()*s["fwhm"].as_f64().unwrap()*s["fwhmY"].as_f64().unwrap();
    stars.sort_by(|a,b|key(b).total_cmp(&key(a)));
    Ok(json!({"stars":stars,"candidates":candidates}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_and_measures_synthetic_stars() {
        let (h,w)=(200usize,240usize);
        let mut image=vec![100f32;h*w];
        let stars=[(60.3,50.7,2.0,1.6,0.4),(170.0,140.2,1.5,1.5,0.0),(120.6,100.1,2.5,1.8,1.1)];
        for &(sx0,sy0,a,b,t) in &stars { for y in 0..h { for x in 0..w {
            let (dx,dy)=(x as f64-sx0,y as f64-sy0);let (c,s)=(f64::cos(t),f64::sin(t));
            let (u,v)=(c*dx+s*dy,-s*dx+c*dy);
            image[y*w+x]+=(1000.0*(-0.5*((u/a).powi(2)+(v/b).powi(2))).exp()) as f32;
        }}}
        let req=json!({"height":h,"width":w,"background":100.0,"noise":1.0,"sigma":1.0,"radius":5,"roundness":0.5,"maxStars":2000,"saturation":null});
        let found=detect(&req,&image,4).unwrap();
        let list=found["stars"].as_array().unwrap();
        assert_eq!(list.len(),3);
        for &(sx0,sy0,a,_,_) in &stars {
            let star=list.iter().find(|s|(s["x"].as_f64().unwrap()-sx0).abs()<0.01 && (s["y"].as_f64().unwrap()-sy0).abs()<0.01).unwrap();
            assert!((star["fwhm"].as_f64().unwrap()-a*FWHM_FACTOR).abs()<1e-3);
        }
    }

    #[test]
    fn eigenvectors_have_lapacks_sign() {
        assert_eq!(eigh2(2.0,0.0,1.0).1,(1.0,0.0));
        assert_eq!(eigh2(1.0,0.0,2.0).1,(0.0,1.0));
        let (_,(x,y))=eigh2(2.097,0.386,0.39);assert!(x<0.0 && y<0.0);
        let (_,(x,y))=eigh2(0.033,0.067,0.421);assert!(x>0.0 && y>0.0);
    }
}
