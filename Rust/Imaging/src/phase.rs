//! GIF alignment (Backend/Tools/gif.py): the whole-pixel shift between two frames by phase
//! correlation, as numpy's FFT found it, and the shift itself with zeros at the edges, as
//! scipy.ndimage.shift(order=1, mode='constant') gave for whole pixels.
use crate::pool;
use std::f64::consts::PI;
use std::sync::atomic::AtomicBool;

#[derive(Clone,Copy,Default)]
struct C { re:f64, im:f64 }
impl C {
    fn mul(self,o:C)->C { C { re:self.re*o.re-self.im*o.im, im:self.re*o.im+self.im*o.re } }
    fn conj(self)->C { C { re:self.re, im:-self.im } }
}

/// exp(−2πik/n) for k < n/2: the twiddles of a power-of-two transform of length n.
fn twiddles(n:usize)->Vec<C> {
    (0..n/2).map(|k|{ let t=-2.0*PI*k as f64/n as f64; C { re:t.cos(), im:t.sin() } }).collect()
}

/// In-place radix-2 FFT of a power-of-two length with its twiddles (forward, or inverse unscaled).
fn radix2(a:&mut [C],table:&[C],inverse:bool) {
    let n=a.len();
    let mut j=0;
    for i in 1..n {
        let mut bit=n>>1;
        while j&bit!=0 { j^=bit; bit>>=1; }
        j|=bit;
        if i<j { a.swap(i,j); }
    }
    let mut len=2;
    while len<=n {
        let stride=n/len;
        for start in (0..n).step_by(len) {
            for k in 0..len/2 {
                let w=table[k*stride];
                let w=if inverse { w.conj() } else { w };
                let (u,v)=(a[start+k],a[start+k+len/2].mul(w));
                a[start+k]=C { re:u.re+v.re, im:u.im+v.im };
                a[start+k+len/2]=C { re:u.re-v.re, im:u.im-v.im };
            }
        }
        len<<=1;
    }
}

/// A transform of any length: radix 2 when it is a power of two, otherwise Bluestein's chirp.
struct Plan { m:usize, table:Vec<C>, chirp:Vec<C>, kernel:Vec<C> }
impl Plan {
    fn new(n:usize,sign:f64)->Plan {
        let m=if n.is_power_of_two() { n } else { (2*n-1).next_power_of_two() };
        let table=twiddles(m);
        if m==n { return Plan { m, table, chirp:Vec::new(), kernel:Vec::new() }; }
        // exp(sign·iπk²/n), with k² taken modulo 2n so large k keep their precision
        let chirp:Vec<C>=(0..n).map(|k|{ let t=sign*PI*((k*k)%(2*n)) as f64/n as f64; C { re:t.cos(), im:t.sin() } }).collect();
        let mut kernel=vec![C::default();m];
        kernel[0]=chirp[0].conj();
        for k in 1..n { kernel[k]=chirp[k].conj(); kernel[m-k]=chirp[k].conj(); }
        radix2(&mut kernel,&table,false);
        Plan { m, table, chirp, kernel }
    }
    fn run(&self,a:&mut [C],inverse:bool,work:&mut Vec<C>) {
        if self.chirp.is_empty() { radix2(a,&self.table,inverse); return; }
        work.clear();
        work.extend(a.iter().zip(&self.chirp).map(|(&x,&c)|x.mul(c)));
        work.resize(self.m,C::default());
        radix2(work,&self.table,false);
        for (x,k) in work.iter_mut().zip(&self.kernel) { *x=x.mul(*k); }
        radix2(work,&self.table,true);
        let scale=1.0/self.m as f64;
        for (k,o) in a.iter_mut().enumerate() { let v=work[k].mul(self.chirp[k]); *o=C { re:v.re*scale, im:v.im*scale }; }
    }
}

/// 2-D transform of a height × width grid (rows, then columns), unscaled.
fn fft2(grid:&mut [C],height:usize,width:usize,sign:f64,workers:usize)->Result<(),String> {
    let stop=AtomicBool::new(false);
    let rows=Plan::new(width,sign);
    let inverse=sign>0.0;
    let block=height.div_ceil(workers*4).max(1);
    let seeds:Vec<&mut [C]>=grid.chunks_mut(block*width).collect();
    pool::run(workers,seeds,&stop,|part,_|{ let mut work=Vec::new(); for row in part.chunks_mut(width) { rows.run(row,inverse,&mut work); } })?;
    let mut columns_t=vec![C::default();grid.len()];
    for y in 0..height { for x in 0..width { columns_t[x*height+y]=grid[y*width+x]; } }
    let columns=Plan::new(height,sign);
    let block=width.div_ceil(workers*4).max(1);
    let seeds:Vec<&mut [C]>=columns_t.chunks_mut(block*height).collect();
    pool::run(workers,seeds,&stop,|part,_|{ let mut work=Vec::new(); for column in part.chunks_mut(height) { columns.run(column,inverse,&mut work); } })?;
    for y in 0..height { for x in 0..width { grid[y*width+x]=columns_t[x*height+y]; } }
    Ok(())
}

/// np.nan_to_num(values − np.nanmean(values)) as complex numbers.
fn centred(values:&[f32])->Vec<C> {
    let (sum,count)=values.iter().filter(|v|!v.is_nan()).fold((0f64,0usize),|(s,n),&v|(s+f64::from(v),n+1));
    let mean=(sum/count.max(1) as f64) as f32;
    values.iter().map(|&v|{
        let d=v-mean;
        let d=if d.is_nan() { 0.0 } else if d==f32::INFINITY { f32::MAX } else if d==f32::NEG_INFINITY { f32::MIN } else { d };
        C { re:f64::from(d), im:0.0 }
    }).collect()
}

/// (dy, dx) that moves `image` onto `reference` (both height × width): the peak of the
/// normalised cross-power spectrum, the first one in row order, wrapped to ±half the size.
pub(crate) fn offset(reference:&[f32],image:&[f32],height:usize,width:usize,workers:usize)->Result<(i64,i64),String> {
    if height==0 || width==0 || reference.len()!=height*width || image.len()!=height*width { return Err("Invalid size".into()); }
    let (mut a,mut b)=(centred(reference),centred(image));
    fft2(&mut a,height,width,-1.0,workers)?;
    fft2(&mut b,height,width,-1.0,workers)?;
    for (x,y) in a.iter_mut().zip(&b) {
        let c=x.mul(y.conj());
        let norm=c.re.hypot(c.im)+1e-12;
        *x=C { re:c.re/norm, im:c.im/norm };
    }
    fft2(&mut a,height,width,1.0,workers)?;
    let mut best=0;
    for (i,v) in a.iter().enumerate() { if v.re>a[best].re { best=i; } }
    let (dy,dx)=((best/width) as i64,(best%width) as i64);
    let (h,w)=(height as i64,width as i64);
    Ok((if dy>h/2 { dy-h } else { dy },if dx>w/2 { dx-w } else { dx }))
}

/// Move a height × width × channels image by whole pixels (dy, dx); NaN become 0 and infinities
/// the largest float32, and uncovered pixels 0.
pub(crate) fn shift(data:&[f32],height:usize,width:usize,channels:usize,dy:i64,dx:i64,out:&mut [f32]) {
    let row=width*channels;
    for y in 0..height {
        let target=&mut out[y*row..][..row];
        let sy=y as i64-dy;
        if sy<0 || sy>=height as i64 { target.fill(0.0); continue; }
        for x in 0..width {
            let sx=x as i64-dx;
            for c in 0..channels {
                target[x*channels+c]=if sx<0 || sx>=width as i64 { 0.0 } else {
                    let v=data[(sy as usize*width+sx as usize)*channels+c];
                    if v.is_nan() { 0.0 } else if v==f32::INFINITY { f32::MAX } else if v==f32::NEG_INFINITY { f32::MIN } else { v }
                };
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spots(height:usize,width:usize,dy:usize,dx:usize)->Vec<f32> {
        let mut v=vec![0f32;height*width];
        for &(y,x,a) in &[(10,12,5.0),(30,7,3.0),(22,40,8.0),(5,33,2.0)] { v[((y+dy)%height)*width+(x+dx)%width]=a; }
        v
    }

    #[test]
    fn finds_the_shift_for_any_size() {
        for &(h,w) in &[(64,64),(48,61),(37,50)] {
            let (a,b)=(spots(h,w,0,0),spots(h,w,3,5));
            assert_eq!(offset(&a,&b,h,w,2).unwrap(),(-3,-5));
            assert_eq!(offset(&b,&a,h,w,2).unwrap(),(3,5));
        }
    }

    #[test]
    fn shift_fills_the_edges_with_zero() {
        let data:Vec<f32>=(0..12).map(|i|i as f32).collect();
        let mut out=vec![9f32;12];
        shift(&data,3,4,1,1,-1,&mut out);
        assert_eq!(out,vec![0.,0.,0.,0., 1.,2.,3.,0., 5.,6.,7.,0.]);
    }
}
