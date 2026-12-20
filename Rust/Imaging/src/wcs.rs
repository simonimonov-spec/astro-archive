//! Frame alignment from the frames' own celestial WCS, as Backend/Analysis/quality.py did with
//! astropy.wcs: nine points of the source frame go to the sky (all_pix2world) and onto the target
//! frame (all_world2pix), then a similarity fit; kept only when it is linear to 0.5 px.
//! Handles the gnomonic projection (RA---TAN, with or without SIP distortion) with CD, PC/CDELT or
//! CROTA2, which is every WCS the archives hold; anything else answers {"fallback"} and stays with
//! astropy (against it see Workspace/wcs-parity.py).
use crate::align::{M,P,similarity};
use serde_json::{Map,Value,json};

const D2R:f64=std::f64::consts::PI/180.0;

/// The celestial transform of one header.
struct Tan { crpix:P, crval:P, cd:[[f64;2];2], inverse:[[f64;2];2], lonpole:f64, sip:Option<(Vec<(i32,i32,f64)>,Vec<(i32,i32,f64)>)> }

fn number(h:&Map<String,Value>,key:&str,default:f64)->Result<f64,&'static str> {
    match h.get(key) { None=>Ok(default), Some(v)=>v.as_f64().filter(|f|f.is_finite()).ok_or("value") }
}

/// Some(transform), or Err(reason) when astropy must do it.
fn read(header:&Value)->Result<Tan,&'static str> {
    let h=header.as_object().ok_or("header")?;
    let ctype=|k:&str|h.get(k).and_then(Value::as_str).map(|s|s.trim().to_uppercase()).unwrap_or_default();
    let (c1,c2)=(ctype("CTYPE1"),ctype("CTYPE2"));
    let sip=match (c1.as_str(),c2.as_str()) { ("RA---TAN","DEC--TAN")=>false, ("RA---TAN-SIP","DEC--TAN-SIP")=>true, _=>return Err("projection") };
    let has=|k:&str|h.contains_key(k);
    if sip!=(has("A_ORDER") || has("B_ORDER")) { return Err("sip"); }
    // astropy refuses SIP with more than two axes (an RGB cube); it answers that itself
    if sip && (number(h,"NAXIS",2.0)?>2.0 || number(h,"WCSAXES",2.0)?>2.0) { return Err("sip-axes"); }
    if h.keys().any(|k|k.starts_with("PV1_") || k.starts_with("PV2_") || k.starts_with("PROJP") || k.starts_with("CPDIS") || k.starts_with("DP1") || k.starts_with("DP2") || k.starts_with("D2IM")
        || matches!(k.as_str(),"PC1_3"|"PC2_3"|"PC3_1"|"PC3_2"|"CD1_3"|"CD2_3"|"CD3_1"|"CD3_2")) { return Err("keys"); }
    for k in ["CUNIT1","CUNIT2"] { if let Some(u)=h.get(k) { if !u.as_str().is_some_and(|u|u.trim().eq_ignore_ascii_case("deg")) { return Err("unit"); } } }
    let crpix=[number(h,"CRPIX1",0.0)?,number(h,"CRPIX2",0.0)?];
    let crval=[number(h,"CRVAL1",0.0)?,number(h,"CRVAL2",0.0)?];
    let cd_keys=["CD1_1","CD1_2","CD2_1","CD2_2"];let pc_keys=["PC1_1","PC1_2","PC2_1","PC2_2"];
    let cd=if cd_keys.iter().any(|k|has(k)) {
        if !cd_keys.iter().all(|k|has(k)) || pc_keys.iter().any(|k|has(k)) { return Err("linear"); }
        [[number(h,"CD1_1",0.0)?,number(h,"CD1_2",0.0)?],[number(h,"CD2_1",0.0)?,number(h,"CD2_2",0.0)?]]
    } else {
        let (d1,d2)=(number(h,"CDELT1",1.0)?,number(h,"CDELT2",1.0)?);
        let pc=if pc_keys.iter().any(|k|has(k)) {
            [[number(h,"PC1_1",1.0)?,number(h,"PC1_2",0.0)?],[number(h,"PC2_1",0.0)?,number(h,"PC2_2",1.0)?]]
        } else if has("CROTA2") {
            let r=number(h,"CROTA2",0.0)?*D2R;
            if d1==0.0 || d2==0.0 { return Err("linear"); }
            [[r.cos(),-r.sin()*d2/d1],[r.sin()*d1/d2,r.cos()]]
        } else if has("CROTA1") { return Err("linear"); } else { [[1.0,0.0],[0.0,1.0]] };
        [[pc[0][0]*d1,pc[0][1]*d1],[pc[1][0]*d2,pc[1][1]*d2]]
    };
    let det=cd[0][0]*cd[1][1]-cd[0][1]*cd[1][0];
    if det==0.0 || !det.is_finite() { return Err("singular"); }
    let inverse=[[cd[1][1]/det,-cd[0][1]/det],[-cd[1][0]/det,cd[0][0]/det]];
    let lonpole=number(h,"LONPOLE",if crval[1]>=90.0 { 0.0 } else { 180.0 })?;
    let sip=if sip {
        let terms=|letter:&str|->Result<Vec<(i32,i32,f64)>,&'static str> {
            let order=number(h,&format!("{letter}_ORDER"),f64::NAN)?;
            if !(order>=0.0 && order<=20.0 && order.fract()==0.0) { return Err("sip"); }
            let order=order as i32;let mut out=Vec::new();
            for p in 0..=order { for q in 0..=order-p { let c=number(h,&format!("{letter}_{p}_{q}"),0.0)?; if c!=0.0 { out.push((p,q,c)); } } }
            Ok(out)
        };
        Some((terms("A")?,terms("B")?))
    } else { None };
    Ok(Tan { crpix, crval, cd, inverse, lonpole, sip })
}

fn poly(terms:&[(i32,i32,f64)],u:f64,v:f64)->f64 { terms.iter().map(|&(p,q,c)|c*u.powi(p)*v.powi(q)).sum() }

impl Tan {
    /// all_pix2world(…, 0): (ra, dec) in degrees.
    fn to_sky(&self,p:P)->P {
        let (mut u,mut v)=(p[0]+1.0-self.crpix[0],p[1]+1.0-self.crpix[1]);
        if let Some((a,b))=&self.sip { let (f,g)=(poly(a,u,v),poly(b,u,v)); u+=f; v+=g; }
        let x=self.cd[0][0]*u+self.cd[0][1]*v;let y=self.cd[1][0]*u+self.cd[1][1]*v;
        let r=x.hypot(y);
        let phi=if r==0.0 { 0.0 } else { x.atan2(-y) };
        let theta=(1.0/D2R).atan2(r);
        let (dp,dphi)=(self.crval[1]*D2R,phi-self.lonpole*D2R);
        let ra=self.crval[0]+(-theta.cos()*dphi.sin()).atan2(theta.sin()*dp.cos()-theta.cos()*dp.sin()*dphi.cos())/D2R;
        let dec=(theta.sin()*dp.sin()+theta.cos()*dp.cos()*dphi.cos()).clamp(-1.0,1.0).asin()/D2R;
        [ra.rem_euclid(360.0),dec]
    }

    /// all_world2pix(…, 0); NaN beyond the projection's horizon or when SIP does not converge.
    fn to_pixel(&self,s:P)->P {
        let (a,d,dp)=((s[0]-self.crval[0])*D2R,s[1]*D2R,self.crval[1]*D2R);
        let phi=self.lonpole*D2R+(-d.cos()*a.sin()).atan2(d.sin()*dp.cos()-d.cos()*dp.sin()*a.cos());
        let sin_theta=d.sin()*dp.sin()+d.cos()*dp.cos()*a.cos();
        if sin_theta<=0.0 { return [f64::NAN;2]; }
        let r=sin_theta.clamp(-1.0,1.0).acos().sin()/sin_theta/D2R;
        let (x,y)=(r*phi.sin(),-r*phi.cos());
        let (bu,bv)=(self.inverse[0][0]*x+self.inverse[0][1]*y,self.inverse[1][0]*x+self.inverse[1][1]*y);
        let (mut u,mut v)=(bu,bv);
        if let Some((a,b))=&self.sip {
            // Newton on u + A(u, v) = bu, v + B(u, v) = bv
            let derivative=|t:&[(i32,i32,f64)],u:f64,v:f64|->(f64,f64) {
                t.iter().fold((0.0,0.0),|(du,dv),&(p,q,c)|(du+if p>0 { c*p as f64*u.powi(p-1)*v.powi(q) } else { 0.0 },dv+if q>0 { c*q as f64*u.powi(p)*v.powi(q-1) } else { 0.0 }))
            };
            let mut done=false;
            for _ in 0..100 {
                let (fu,fv)=(u+poly(a,u,v)-bu,v+poly(b,u,v)-bv);
                let ((au,av),(bu_,bv_))=(derivative(a,u,v),derivative(b,u,v));
                let (j11,j12,j21,j22)=(1.0+au,av,bu_,1.0+bv_);
                let det=j11*j22-j12*j21;
                if det==0.0 || !det.is_finite() { break; }
                let (du,dv)=((fu*j22-fv*j12)/det,(fv*j11-fu*j21)/det);
                u-=du;v-=dv;
                if du.abs()<1e-10 && dv.abs()<1e-10 { done=true; break; }
            }
            if !done { return [f64::NAN;2]; }
        }
        [u+self.crpix[0]-1.0,v+self.crpix[1]-1.0]
    }
}

/// `{"source":headers,"target":headers,"width","height"}` → `{"matrix","rms"}`, `{"matrix":null}`
/// when the frames do not map linearly, or `{"fallback":reason}`.
pub(crate) fn wcs_align(req:&Value)->Result<Value,String> {
    let (a,b)=match (read(&req["source"]),read(&req["target"])) { (Ok(a),Ok(b))=>(a,b), (Err(e),_)|(_,Err(e))=>return Ok(json!({"fallback":e})) };
    let (w,h)=(req["width"].as_f64().unwrap_or(1.0),req["height"].as_f64().unwrap_or(1.0));
    let positions:Vec<P>=[0.0,h/2.0,h-1.0].iter().flat_map(|&y|[0.0,w/2.0,w-1.0].map(|x|[x,y])).collect();
    let mapped:Vec<P>=positions.iter().map(|&p|b.to_pixel(a.to_sky(p))).collect();
    if mapped.iter().any(|p|!p[0].is_finite() || !p[1].is_finite()) { return Ok(json!({"matrix":null})); }
    let m:M=similarity(&positions,&mapped);
    let rms=(positions.iter().zip(&mapped).map(|(p,t)|{
        let f=[m[0][0]*p[0]+m[0][1]*p[1]+m[0][2],m[1][0]*p[0]+m[1][1]*p[1]+m[1][2]];
        (f[0]-t[0]).powi(2)+(f[1]-t[1]).powi(2)
    }).sum::<f64>()/positions.len() as f64).sqrt();
    Ok(if rms<=0.5 { json!({"matrix":m,"rms":rms}) } else { json!({"matrix":null}) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tan_sip_round_trips_and_aligns_a_shifted_frame() {
        let header=json!({"CTYPE1":"RA---TAN-SIP","CTYPE2":"DEC--TAN-SIP","CRPIX1":500.5,"CRPIX2":400.0,"CRVAL1":83.8,"CRVAL2":-5.4,
            "CD1_1":-2e-4,"CD1_2":1e-5,"CD2_1":-1e-5,"CD2_2":-2e-4,"A_ORDER":2,"B_ORDER":2,"A_2_0":2e-6,"A_1_1":-1e-6,"B_0_2":3e-6});
        let t=read(&header).unwrap();
        for p in [[0.0,0.0],[999.0,799.0],[499.5,399.0]] {
            let back=t.to_pixel(t.to_sky(p));
            assert!((back[0]-p[0]).abs()<1e-7 && (back[1]-p[1]).abs()<1e-7,"{back:?}");
        }
        let centre=t.to_sky([499.5,399.0]);
        assert!((centre[0]-83.8).abs()<1e-12 && (centre[1]+5.4).abs()<1e-12);
        let mut shifted=header.clone();shifted["CRPIX1"]=json!(510.5);
        let out=wcs_align(&json!({"source":header,"target":shifted,"width":1000,"height":800})).unwrap();
        assert!((out["matrix"][0][2].as_f64().unwrap()-10.0).abs()<1e-3 && out["rms"].as_f64().unwrap()<1e-3);
        assert_eq!(wcs_align(&json!({"source":{"CTYPE1":"RA---SIN","CTYPE2":"DEC--SIN"},"target":shifted})).unwrap()["fallback"],"projection");
    }
}
