//! Plate solving: picture stars (pixels) against catalogue stars on the tangent plane (degrees).
//! Same steps as the old Backend/Tools/solver.py match/refine with SciPy, compared in
//! Workspace/solver-parity.py. The network (Sesame, Gaia) and the WCS stay in Python.
use crate::align::{Grid,P,points};
use serde_json::{Value,json};

const IMAGE_STARS:usize=20;
const SKY_STARS:usize=40;
const MINIMUM:usize=8;

/// Affine map as numpy's 3×2 matrix: [x, y, 1] @ m = (xi, eta).
type A=[[f64;2];3];

fn apply(m:&A,p:P)->P { [p[0]*m[0][0]+p[1]*m[1][0]+m[2][0],p[0]*m[0][1]+p[1]*m[1][1]+m[2][1]] }

fn det(m:&A)->f64 { m[0][0]*m[1][1]-m[0][1]*m[1][0] }

/// Least squares affine map source → target (np.linalg.lstsq), through centred normal equations;
/// None when the source points lie on a line.
fn affine(source:&[P],target:&[P])->Option<A> {
    let n=source.len() as f64;
    let mean=|v:&[P]|{ let s=v.iter().fold([0.0,0.0],|a,p|[a[0]+p[0],a[1]+p[1]]);[s[0]/n,s[1]/n] };
    let (ms,mt)=(mean(source),mean(target));
    let (mut sxx,mut sxy,mut syy,mut sxt,mut syt)=(0.0,0.0,0.0,[0.0;2],[0.0;2]);
    for (s,t) in source.iter().zip(target) {
        let (x,y,u,v)=(s[0]-ms[0],s[1]-ms[1],t[0]-mt[0],t[1]-mt[1]);
        sxx+=x*x;sxy+=x*y;syy+=y*y;sxt[0]+=x*u;sxt[1]+=x*v;syt[0]+=y*u;syt[1]+=y*v;
    }
    let d=sxx*syy-sxy*sxy;
    if !(d.is_finite() && d>1e-12*sxx*syy) { return None; }
    let mut m=[[0.0;2];3];
    for j in 0..2 {
        m[0][j]=(syy*sxt[j]-sxy*syt[j])/d;
        m[1][j]=(sxx*syt[j]-sxy*sxt[j])/d;
        m[2][j]=mt[j]-ms[0]*m[0][j]-ms[1]*m[1][j];
    }
    Some(m)
}

/// Singular values (larger, smaller) of the linear part.
fn singular(m:&A)->(f64,f64) {
    let (a,b,c,d)=(m[0][0],m[0][1],m[1][0],m[1][1]);
    let (q,r)=(((a+d)/2.0).hypot((c-b)/2.0),((a-d)/2.0).hypot((c+b)/2.0));
    (q+r,(q-r).abs())
}

/// Shape (b/c, a/c) of every triangle of the first `count` points, and its corners opposite the
/// short, middle and long side.
fn triangles(points:&[P],count:usize)->(Vec<P>,Vec<[usize;3]>) {
    let n=count.min(points.len());
    let (mut shapes,mut corners)=(Vec::new(),Vec::new());
    for i in 0..n { for j in i+1..n { for k in j+1..n {
        let trio=[i,j,k];
        let mut sides:Vec<(f64,usize)>=(0..3).map(|t|{
            let (p,q)=(points[trio[(t+1)%3]],points[trio[(t+2)%3]]);((p[0]-q[0]).hypot(p[1]-q[1]),trio[t])
        }).collect();
        sides.sort_by(|x,y|x.0.total_cmp(&y.0).then(x.1.cmp(&y.1)));
        if sides[2].0<=0.0 || sides[0].0<0.05*sides[2].0 { continue; }
        shapes.push([sides[0].0/sides[2].0,sides[1].0/sides[2].0]);
        corners.push([sides[0].1,sides[1].1,sides[2].1]);
    }}}
    (shapes,corners)
}

/// The fit again on every star landing on a catalogue star; (matrix, [(picture, catalogue)]) or
/// None when it is loose — a chance match lands loosely, a real one tight.
fn refine(image:&[P],stars:&Grid,sky:&[P],mut m:A)->Option<(A,Vec<(usize,usize)>)> {
    let landed=|m:&A,limit:f64|->Vec<(usize,usize,f64)> {
        image.iter().enumerate().filter_map(|(i,&p)|stars.nearest(apply(m,p),limit).map(|(d,j)|(i,j,d))).collect()
    };
    for _ in 0..3 {
        let kept=landed(&m,2.5*det(&m).abs().sqrt());
        if kept.len()<MINIMUM { return None; }
        let (s,t):(Vec<P>,Vec<P>)=kept.iter().map(|&(i,j,_)|(image[i],sky[j])).unzip();
        m=affine(&s,&t)?;
    }
    let scale=det(&m).abs().sqrt();
    let kept=landed(&m,2.5*scale);
    let tight=kept.iter().filter(|k|k.2<1.2*scale).count();
    if tight<MINIMUM || (tight as f64)<0.6*kept.len() as f64 { return None; }
    Some((m,kept.into_iter().map(|(i,j,_)|(i,j)).collect()))
}

/// The best map by triangle shapes: the one that lands most of the 60 brightest picture stars.
fn find(image:&[P],sky:&[P],expected:Option<f64>)->Option<A> {
    if image.len()<6 || sky.len()<6 { return None; }
    let (image_shapes,image_corners)=triangles(image,IMAGE_STARS);
    let (sky_shapes,sky_corners)=triangles(sky,SKY_STARS);
    if image_shapes.is_empty() || sky_shapes.is_empty() { return None; }
    let (shapes,stars)=(Grid::new(&sky_shapes),Grid::new(sky));
    let test=&image[..image.len().min(60)];
    let mut best:(usize,Option<A>)=(0,None);
    for (index,&shape) in image_shapes.iter().enumerate() {
        for other in shapes.within(shape,0.006).into_iter().take(8) {
            let source=image_corners[index].map(|c|image[c]);
            let target=sky_corners[other].map(|c|sky[c]);
            let Some(m)=affine(&source,&target) else { continue };
            let (large,small)=singular(&m);
            if small<=0.0 || large/small>1.08 { continue; }   // a picture is a rotation and a scale
            if let Some(e)=expected { if (large/e-1.0).abs()>0.15 { continue; } }
            let count=test.iter().filter(|&&p|stars.nearest(apply(&m,p),3.0*large).is_some()).count();
            if count>best.0 { best=(count,Some(m)); }
        }
    }
    if best.0<MINIMUM { None } else { best.1 }
}

fn reply(found:Option<(A,Vec<(usize,usize)>)>)->Value {
    match found {
        None=>Value::Null,
        Some((m,pairs))=>json!({"matrix":m,"kept":pairs.iter().map(|p|p.0).collect::<Vec<_>>(),"nearest":pairs.iter().map(|p|p.1).collect::<Vec<_>>()}),
    }
}

/// {"image": [[x, y]...] brightest first, "sky": [[xi, eta]...] brightest first, "expected": degrees per
/// pixel or null} → {"matrix": 3×2, "kept": [picture index], "nearest": [catalogue index]} or null.
pub(crate) fn match_sky(req:&Value)->Result<Value,String> {
    let (image,sky)=(points(&req["image"],4096)?,points(&req["sky"],100_000)?);
    let expected=req["expected"].as_f64().filter(|e|*e!=0.0);
    let stars=Grid::new(&sky);
    Ok(reply(find(&image,&sky,expected).and_then(|m|refine(&image,&stars,&sky,m))))
}

/// {"image", "sky", "matrix": 3×2} → as match_sky: the fit again on the whole field.
pub(crate) fn refine_sky(req:&Value)->Result<Value,String> {
    let (image,sky)=(points(&req["image"],4096)?,points(&req["sky"],100_000)?);
    let m:A=serde_json::from_value(req["matrix"].clone()).map_err(|_|"Invalid matrix".to_string())?;
    if !m.iter().flatten().all(|v|v.is_finite()) { return Err("Invalid matrix".into()); }
    Ok(reply(refine(&image,&Grid::new(&sky),&sky,m)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_a_rotated_scaled_field() {
        // 40 catalogue stars on the plane (degrees); the picture is the same field turned 30°, 1"/px.
        let mut seed=12345u64;
        let mut rand=||{ seed=seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);(seed>>11) as f64/(1u64<<53) as f64 };
        let sky:Vec<P>=(0..60).map(|_|[rand()*0.5-0.25,rand()*0.5-0.25]).collect();
        let (c,s,k)=(30f64.to_radians().cos(),30f64.to_radians().sin(),3600.0);
        let image:Vec<P>=sky.iter().take(45).map(|p|[(c*p[0]-s*p[1])*k+900.0,(s*p[0]+c*p[1])*k+900.0]).collect();
        let stars=Grid::new(&sky);
        let (m,pairs)=find(&image,&sky,Some(1.0/3600.0)).and_then(|m|refine(&image,&stars,&sky,m)).expect("solved");
        assert_eq!(pairs.len(),45);
        assert!(pairs.iter().all(|&(i,j)|i==j));
        assert!(((det(&m).abs().sqrt())*3600.0-1.0).abs()<1e-9);
        // A wrong scale hint finds nothing.
        assert!(find(&image,&sky,Some(2.0/3600.0)).is_none());
    }

    #[test]
    fn singular_values_match_the_svd() {
        let m=[[2.0,1.0],[0.5,3.0],[9.0,9.0]];
        let (a,b)=singular(&m);
        assert!((a*b-det(&m).abs()).abs()<1e-12);
        assert!((a*a+b*b-(4.0+1.0+0.25+9.0)).abs()<1e-12);
    }
}
