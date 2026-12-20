//! Frame registration from fitted stars (triangle matching, then a projective fit) and the inverse
//! projective resampling of an image, as Backend/Analysis/alignment.py did with NumPy/SciPy
//! (against it see Workspace/align-parity.py).
use crate::display::mirror;
use crate::pool;
use serde_json::{Value,json};
use std::sync::atomic::AtomicBool;

pub(crate) type P=[f64;2];
pub(crate) type M=[[f64;3];3];

fn project(m:&M,p:P)->P {
    let w=p[0]*m[2][0]+p[1]*m[2][1]+m[2][2];
    [(p[0]*m[0][0]+p[1]*m[0][1]+m[0][2])/w,(p[0]*m[1][0]+p[1]*m[1][1]+m[1][2])/w]
}

fn det2(m:&M)->f64 { m[0][0]*m[1][1]-m[0][1]*m[1][0] }

fn mean(points:&[P])->P {
    let n=points.len() as f64;
    [points.iter().map(|p|p[0]).sum::<f64>()/n,points.iter().map(|p|p[1]).sum::<f64>()/n]
}

/// Least-squares rotation, uniform scale and shift taking `source` onto `target`.
pub(crate) fn similarity(source:&[P],target:&[P])->M {
    let (ca,cb)=(mean(source),mean(target));
    let (mut dot,mut cross,mut norm)=(0.0,0.0,0.0);
    for (s,t) in source.iter().zip(target) {
        let (a,b)=([s[0]-ca[0],s[1]-ca[1]],[t[0]-cb[0],t[1]-cb[1]]);
        dot+=a[0]*b[0]+a[1]*b[1];cross+=a[0]*b[1]-a[1]*b[0];norm+=a[0]*a[0]+a[1]*a[1];
    }
    let angle=cross.atan2(dot);let scale=dot.hypot(cross)/norm.max(1e-15);
    let (c,s)=(angle.cos()*scale,angle.sin()*scale);
    [[c,-s,cb[0]-(c*ca[0]-s*ca[1])],[s,c,cb[1]-(s*ca[0]+c*ca[1])],[0.0,0.0,1.0]]
}

/// Right singular vector of the smallest singular value of the rows × 9 matrix `a` (one-sided Jacobi).
fn null_vector(mut a:Vec<[f64;9]>)->[f64;9] {
    let mut v=[[0f64;9];9];
    for (i,row) in v.iter_mut().enumerate() { row[i]=1.0; }
    for _ in 0..60 {
        let mut rotated=false;
        for p in 0..9 { for q in p+1..9 {
            let (mut alpha,mut beta,mut gamma)=(0.0,0.0,0.0);
            for r in &a { alpha+=r[p]*r[p];beta+=r[q]*r[q];gamma+=r[p]*r[q]; }
            if gamma==0.0 || gamma.abs()<=1e-15*(alpha*beta).sqrt() { continue; }
            rotated=true;
            let zeta=(beta-alpha)/(2.0*gamma);
            let t=zeta.signum()/(zeta.abs()+(1.0+zeta*zeta).sqrt());
            let c=1.0/(1.0+t*t).sqrt();let s=c*t;
            for r in a.iter_mut() { let (x,y)=(r[p],r[q]);r[p]=c*x-s*y;r[q]=s*x+c*y; }
            for r in v.iter_mut() { let (x,y)=(r[p],r[q]);r[p]=c*x-s*y;r[q]=s*x+c*y; }
        }}
        if !rotated { break; }
    }
    let norms:Vec<f64>=(0..9).map(|j|a.iter().map(|r|r[j]*r[j]).sum()).collect();
    let k=(0..9).min_by(|&i,&j|norms[i].total_cmp(&norms[j])).unwrap_or(8);
    std::array::from_fn(|i|v[i][k])
}

/// Normalized direct linear transform through ≥ 4 point pairs; None when degenerate.
fn homography(source:&[P],target:&[P])->Option<M> {
    let normalized=|points:&[P]|{
        let c=mean(points);
        let spread=points.iter().map(|p|(p[0]-c[0]).hypot(p[1]-c[1])).sum::<f64>()/points.len() as f64;
        let s=2f64.sqrt()/spread.max(1e-12);
        (points.iter().map(|p|[s*p[0]-s*c[0],s*p[1]-s*c[1]]).collect::<Vec<P>>(),s,c)
    };
    let (a,sa,ca)=normalized(source);let (b,sb,cb)=normalized(target);
    let mut rows=Vec::with_capacity(2*a.len());
    for (p,q) in a.iter().zip(&b) {
        let ([x,y],[u,w])=(*p,*q);
        rows.push([-x,-y,-1.0,0.0,0.0,0.0,u*x,u*y,u]);
        rows.push([0.0,0.0,0.0,-x,-y,-1.0,w*x,w*y,w]);
    }
    let h=null_vector(rows);
    let h:M=[[h[0],h[1],h[2]],[h[3],h[4],h[5]],[h[6],h[7],h[8]]];
    // inv(tb) · h · ta, with ta = [[sa,0,-sa·cx],[0,sa,-sa·cy],[0,0,1]] and inv(tb) its inverse for b
    let ta:M=[[sa,0.0,-sa*ca[0]],[0.0,sa,-sa*ca[1]],[0.0,0.0,1.0]];
    let tb:M=[[1.0/sb,0.0,cb[0]],[0.0,1.0/sb,cb[1]],[0.0,0.0,1.0]];
    let mul=|x:&M,y:&M|->M { std::array::from_fn(|i|std::array::from_fn(|j|(0..3).map(|k|x[i][k]*y[k][j]).sum())) };
    let m=mul(&mul(&tb,&h),&ta);
    if m[2][2].abs()<1e-12 || !m.iter().flatten().all(|v|v.is_finite()) { return None; }
    Some(m.map(|row|row.map(|v|v/m[2][2])))
}

/// Shape ratios (shortest/longest, middle/longest) of the triangles of the first 40 points and their
/// vertices, each opposite its side in that order; thin and tiny triangles are left out.
fn triangles(points:&[P])->(Vec<P>,Vec<[usize;3]>) {
    let n=points.len().min(40);
    let (mut ratios,mut ids)=(Vec::new(),Vec::new());
    for i in 0..n { for j in i+1..n { for k in j+1..n {
        let (a,b,c)=(points[i],points[j],points[k]);
        let side=|p:P,q:P|(p[0]-q[0]).hypot(p[1]-q[1]);
        let mut sides=[(side(b,c),i),(side(a,c),j),(side(a,b),k)];
        sides.sort_by(|x,y|x.0.total_cmp(&y.0));
        let area=((b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])).abs();
        if sides[0].0<7.0 || area<20.0 { continue; }
        ratios.push([sides[0].0/sides[2].0,sides[1].0/sides[2].0]);
        ids.push([sides[0].1,sides[1].1,sides[2].1]);
    }}}
    (ratios,ids)
}

/// Nearest-star lookup over the points sorted by x: only those within `limit` in x are looked at.
pub(crate) struct Grid { sorted:Vec<(f64,usize)>, points:Vec<P> }

impl Grid {
    pub(crate) fn new(points:&[P])->Grid {
        let mut sorted:Vec<(f64,usize)>=points.iter().enumerate().map(|(i,p)|(p[0],i)).collect();
        sorted.sort_by(|a,b|a.0.total_cmp(&b.0));
        Grid { sorted, points:points.to_vec() }
    }
    /// (distance, index) of the nearest point closer than `limit`.
    pub(crate) fn nearest(&self,p:P,limit:f64)->Option<(f64,usize)> {
        let first=self.sorted.partition_point(|&(x,_)|x<p[0]-limit);
        let mut best:Option<(f64,usize)>=None;
        for &(x,i) in self.sorted[first..].iter().take_while(|&&(x,_)|x<=p[0]+limit) {
            let q=self.points[i];let d=(p[0]-x).hypot(p[1]-q[1]);
            if d<limit && best.is_none_or(|(bd,bi)|d<bd || (d==bd && i<bi)) { best=Some((d,i)); }
        }
        best
    }
    /// Indices of every point within `radius` (inclusive), ascending.
    pub(crate) fn within(&self,p:P,radius:f64)->Vec<usize> {
        let first=self.sorted.partition_point(|&(x,_)|x<p[0]-radius);
        let mut found:Vec<usize>=self.sorted[first..].iter().take_while(|&&(x,_)|x<=p[0]+radius)
            .filter(|&&(x,i)|(p[0]-x).hypot(p[1]-self.points[i][1])<=radius).map(|&(_,i)|i).collect();
        found.sort_unstable();found
    }
}

/// Pairs (source index, target index) closer than `limit` after mapping, each target taken by its
/// closest source; in order of distance.
fn pairs(points:&[P],grid:&Grid,m:&M,limit:f64)->Vec<(usize,usize)> {
    let mapped:Vec<P>=points.iter().map(|&p|project(m,p)).collect();
    if !mapped.iter().flatten().all(|v|v.is_finite()) { return Vec::new(); }
    let mut found:Vec<(f64,usize,usize)>=mapped.iter().enumerate()
        .filter_map(|(i,&p)|grid.nearest(p,limit).map(|(d,j)|(d,i,j))).collect();
    found.sort_by(|x,y|x.0.total_cmp(&y.0).then(x.1.cmp(&y.1)));
    let mut taken=std::collections::HashSet::new();
    found.into_iter().filter(|&(_,_,j)|taken.insert(j)).map(|(_,i,j)|(i,j)).collect()
}

fn residuals(m:&M,points:&[P],reference:&[P],matched:&[(usize,usize)])->Vec<f64> {
    matched.iter().map(|&(i,j)|{ let p=project(m,points[i]);(p[0]-reference[j][0]).hypot(p[1]-reference[j][1]) }).collect()
}

/// Small deterministic generator for the random 4-point samples.
fn next(state:&mut u64)->u64 {
    *state=state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z=*state;z=(z^(z>>30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);z=(z^(z>>27)).wrapping_mul(0x94D0_49BB_1331_11EB);z^(z>>31)
}

pub(crate) fn points(value:&Value,cap:usize)->Result<Vec<P>,String> {
    value.as_array().ok_or("Invalid stars")?.iter().take(cap).map(|p|{
        let (x,y)=(p[0].as_f64(),p[1].as_f64());
        match (x,y) { (Some(x),Some(y)) if x.is_finite() && y.is_finite()=>Ok([x,y]), _=>Err("Invalid stars".to_string()) }
    }).collect()
}

/// {"source": [[x, y]...], "target": [[x, y]...], "width", "height", "minPairs"} → {"matrix": 3×3 rows,
/// "rms", "matched"} taking source pixels onto target pixels, or null when the frames do not match.
pub(crate) fn register(req:&Value)->Result<Value,String> {
    let (points,reference)=(points(&req["source"],256)?,points(&req["target"],256)?);
    let min_pairs=req["minPairs"].as_u64().unwrap_or(10) as usize;
    if points.len().min(reference.len())<min_pairs { return Ok(Value::Null); }
    let ((ratios,ids),(ref_ratios,ref_ids))=(triangles(&points),triangles(&reference));
    if ratios.is_empty() || ref_ratios.is_empty() { return Ok(Value::Null); }
    let grid=Grid::new(&reference);
    let mut by_ratio:Vec<usize>=(0..ref_ratios.len()).collect();
    by_ratio.sort_by(|&a,&b|ref_ratios[a][0].total_cmp(&ref_ratios[b][0]).then(a.cmp(&b)));
    let enough=points.len().min(reference.len()) as f64*0.85;
    let mut best:Option<(M,Vec<(usize,usize)>,f64)>=None;
    // Bright stars seed the match; all retained fitted stars take part in scoring.
    for index in (0..ratios.len()).step_by((ratios.len()/1200).max(1)) {
        let r=ratios[index];
        // the two nearest shapes; only those within 0.006 are used, so only that window is searched
        let mut near:Vec<(f64,usize)>=Vec::with_capacity(3);
        let first=by_ratio.partition_point(|&k|ref_ratios[k][0]<r[0]-0.006);
        for &k in by_ratio[first..].iter().take_while(|&&k|ref_ratios[k][0]<=r[0]+0.006) {
            let q=ref_ratios[k];let (dx,dy)=(r[0]-q[0],r[1]-q[1]);let d=dx*dx+dy*dy;
            if near.len()<2 || d<near[near.len()-1].0 {
                near.push((d,k));near.sort_by(|x,y|x.0.total_cmp(&y.0).then(x.1.cmp(&y.1)));near.truncate(2);
            }
        }
        for (distance,neighbour) in near {
            if distance.sqrt()>0.006 { continue; }
            let m=similarity(&ids[index].map(|i|points[i]),&ref_ids[neighbour].map(|i|reference[i]));
            let det=det2(&m);
            if !(0.8<det && det<1.25) { continue; }
            let matched=pairs(&points,&grid,&m,4.0);
            if matched.len()>=min_pairs {
                let r=residuals(&m,&points,&reference,&matched);
                let error=r.iter().sum::<f64>()/r.len() as f64;
                if best.as_ref().is_none_or(|b|matched.len()>b.1.len() || (matched.len()==b.1.len() && error<b.2)) { best=Some((m,matched,error)); }
            }
        }
        if best.as_ref().is_some_and(|b|b.1.len() as f64>=enough) { break; }
    }
    let Some((mut m,matched,_))=best else { return Ok(Value::Null) };
    let (src,dst):(Vec<P>,Vec<P>)=matched.iter().map(|&(i,j)|(points[i],reference[j])).unzip();
    let (mut best_inliers,mut best_error)=(0usize,f64::INFINITY);
    let mut state=7183u64;
    for attempt in 0..81 {
        let candidate=if attempt==0 { homography(&src,&dst) } else {
            let mut pick=Vec::with_capacity(4);
            while pick.len()<4 { let k=(next(&mut state)%src.len() as u64) as usize; if !pick.contains(&k) { pick.push(k); } }
            homography(&pick.iter().map(|&k|src[k]).collect::<Vec<_>>(),&pick.iter().map(|&k|dst[k]).collect::<Vec<_>>())
        };
        let Some(candidate)=candidate else { continue };
        let r:Vec<f64>=src.iter().zip(&dst).map(|(&p,q)|{ let p=project(&candidate,p);(p[0]-q[0]).hypot(p[1]-q[1]) }).collect();
        let inliers:Vec<f64>=r.into_iter().filter(|v|*v<2.5).collect();
        if inliers.len()<min_pairs { continue; }
        let error=inliers.iter().sum::<f64>()/inliers.len() as f64;
        if inliers.len()>best_inliers || (inliers.len()==best_inliers && error<best_error) { m=candidate;best_inliers=inliers.len();best_error=error; }
    }
    let mut matched=Vec::new();
    for _ in 0..3 {
        matched=pairs(&points,&grid,&m,2.5);
        if matched.len()<min_pairs { return Ok(Value::Null); }
        let (src,dst):(Vec<P>,Vec<P>)=matched.iter().map(|&(i,j)|(points[i],reference[j])).unzip();
        m=homography(&src,&dst).ok_or("Изродено подравняване.")?;
    }
    let r=residuals(&m,&points,&reference,&matched);
    let rms=(r.iter().map(|v|v*v).sum::<f64>()/r.len() as f64).sqrt();
    let det=det2(&m);
    if !m.iter().flatten().all(|v|v.is_finite()) || !(rms<=2.0) || !(0.8<det && det<1.25) { return Ok(Value::Null); }
    let width=req["width"].as_f64().unwrap_or_else(||points.iter().map(|p|p[0]).fold(f64::MIN,f64::max)+1.0);
    let height=req["height"].as_f64().unwrap_or_else(||points.iter().map(|p|p[1]).fold(f64::MIN,f64::max)+1.0);
    let corners=[[0.0,0.0],[width,0.0],[width,height],[0.0,height]];
    let den:Vec<f64>=corners.iter().map(|c|c[0]*m[2][0]+c[1]*m[2][1]+m[2][2]).collect();
    if den.iter().any(|d|d.abs()<1e-6) || !(den.iter().all(|&d|d>0.0) || den.iter().all(|&d|d<0.0)) { return Ok(Value::Null); }
    let mapped:Vec<P>=corners.iter().map(|&c|project(&m,c)).collect();
    let spread=|k:usize|mapped.iter().map(|p|p[k]).fold(f64::MIN,f64::max)-mapped.iter().map(|p|p[k]).fold(f64::MAX,f64::min);
    if spread(0)>width*4.0 || spread(1)>height*4.0 { return Ok(Value::Null); }
    Ok(json!({"matrix":m,"rms":rms,"matched":matched.len()}))
}

/// Inverse projective resampling, as scipy's map_coordinates(prefilter=False, mode='constant'):
/// output pixel (x, y) + origin maps through `inverse` into the image; outside [0, n-1] gives `cval`,
/// order 0 takes the nearest pixel, order 1 is bilinear (a zero-weight neighbour past the edge is mirrored).
#[allow(clippy::too_many_arguments)]
/// One output pixel (xx, yy), origin included, taken through `inverse` into `image`, as
/// scipy's map_coordinates(order 0 or 1, mode='constant', cval, prefilter=False) gave it.
pub(crate) fn warp_point<F:Fn(usize)->f32>(value:&F,height:usize,width:usize,inverse:&M,xx:f64,yy:f64,order:u32,cval:f64)->f32 {
    let den=inverse[2][0]*xx+inverse[2][1]*yy+inverse[2][2];
    let sx=(inverse[0][0]*xx+inverse[0][1]*yy+inverse[0][2])/den;
    let sy=(inverse[1][0]*xx+inverse[1][1]*yy+inverse[1][2])/den;
    if !sx.is_finite() || !sy.is_finite() || den.abs()<1e-10 { return cval as f32; }
    if !(sy>=0.0 && sy<=(height-1) as f64 && sx>=0.0 && sx<=(width-1) as f64) { return cval as f32; }
    if order==0 { return value(((sy+0.5).floor() as usize).min(height-1)*width+((sx+0.5).floor() as usize).min(width-1)); }
    let (y0,x0)=(sy.floor(),sx.floor());let (ty,tx)=(sy-y0,sx-x0);
    let (y0,x0,h,w)=(y0 as isize,x0 as isize,height as isize,width as isize);
    let mut total=0.0;
    for (yi,wy) in [(y0,1.0-ty),(y0+1,ty)] { for (xi,wx) in [(x0,1.0-tx),(x0+1,tx)] {
        total+=f64::from(value(mirror(yi,h)*width+mirror(xi,w)))*wy*wx;
    }}
    total as f32
}

pub(crate) fn warp(image:&[f32],height:usize,width:usize,inverse:&M,origin:P,order:u32,cval:f64,out:&mut [f32],out_width:usize,workers:usize)->Result<(),String> {
    if image.len()!=height*width || out_width==0 || out.len()%out_width!=0 || order>1 { return Err("Invalid size".into()); }
    let value=|i:usize|image[i];
    let block=((out.len()/out_width).div_ceil(workers*8)).max(1)*out_width;
    let seeds:Vec<(usize,&mut [f32])>=out.chunks_mut(block).enumerate().collect();
    pool::run(workers,seeds,&AtomicBool::new(false),|(b,part),_|{
        for (k,o) in part.iter_mut().enumerate() {
            let i=b*block+k;
            *o=warp_point(&value,height,width,inverse,(i%out_width) as f64+origin[0],(i/out_width) as f64+origin[1],order,cval);
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn field()->Vec<P> {
        let mut state=11u64;
        (0..120).map(|_|[(next(&mut state)%10_000) as f64/10.0+20.0,(next(&mut state)%7_000) as f64/10.0+20.0]).collect()
    }

    #[test]
    fn finds_a_rotated_shifted_field() {
        let source=field();
        let (c,s)=(0.03f64.cos()*1.01,0.03f64.sin()*1.01);
        let truth:M=[[c,-s,12.5],[s,c,-7.25],[0.0,0.0,1.0]];
        let target:Vec<P>=source.iter().map(|&p|project(&truth,p)).collect();
        let req=json!({"source":source,"target":target,"width":1040,"height":740});
        let found=register(&req).unwrap();
        assert_eq!(found["matched"],120);
        assert!(found["rms"].as_f64().unwrap()<1e-6);
        let m:M=serde_json::from_value(found["matrix"].clone()).unwrap();
        for (a,b) in m.iter().flatten().zip(truth.iter().flatten()) { assert!((a-b).abs()<1e-6,"{m:?}"); }
        assert_eq!(register(&json!({"source":source,"target":field().iter().map(|p|[p[1],p[0]]).collect::<Vec<_>>()})).unwrap(),Value::Null);
    }

    #[test]
    fn warp_follows_map_coordinates_at_the_edges() {
        let image:Vec<f32>=(1..=9).map(|v|v as f32).collect();
        let shift:M=[[1.0,0.0,-0.5],[0.0,1.0,0.0],[0.0,0.0,1.0]];  // output x samples input x - 0.5
        let mut out=vec![0f32;9];
        warp(&image,3,3,&shift,[0.0,0.0],1,-7.0,&mut out,3,2).unwrap();
        assert_eq!(out,vec![-7.0,1.5,2.5,-7.0,4.5,5.5,-7.0,7.5,8.5]);
        warp(&image,3,3,&shift,[0.0,0.0],0,-7.0,&mut out,3,1).unwrap();
        assert_eq!(out,vec![-7.0,2.0,3.0,-7.0,5.0,6.0,-7.0,8.0,9.0]);  // x.5 rounds up, as SciPy
    }
}
