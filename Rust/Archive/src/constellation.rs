//! Constellation of a sky position, as astropy's get_constellation (compared in
//! Workspace/constellation-parity.py): ICRS → GCRS at J2000 (light deflection by the Sun and annual
//! aberration, ERFA's ld and ab with astropy's numbers), precession to the B1875 equinox (IAU 2006,
//! erfa.pfw06 + fw2m), then the first boundary row of Roman (1987) that holds the point.
use serde_json::{Value,json};
use std::sync::OnceLock;

type V=[f64;3];

// erfa_astrom.apcs(GCRS(obstime=J2000 TT)): Sun → Earth unit vector and distance (au), Earth velocity (c), √(1−v²).
const EH:V=[-0.18013839928379738,0.9024748815970847,0.391266207574586];
const EM:f64=0.9833276719328775;
const VEL:V=[-9.935188888939237e-05,-1.6777453016940508e-05,-7.273846787215326e-06];
const BM1:f64=0.9999999948974052;
const SRS:f64=1.97412574336e-8;   // Schwarzschild radius of the Sun (au), ERFA_SRS
// gcrs_precession_mat(B1875)
const PRECESSION:[V;3]=[
    [0.9995359280395996,0.027935235948032204,0.012147063453534978],
    [-0.027935234880521558,0.9996097207523427,-0.00016979279517725931],
    [-0.01214706590854464,-0.00016961707158125172,0.9999262072872489]];

fn dot(a:V,b:V)->f64 { a[0]*b[0]+a[1]*b[1]+a[2]*b[2] }
fn cross(a:V,b:V)->V { [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]] }

/// (lower RA hour, upper RA hour, lower declination, long name), in the table's order.
fn table()->&'static Vec<(f64,f64,f64,&'static str)> {
    static TABLE:OnceLock<Vec<(f64,f64,f64,&'static str)>>=OnceLock::new();
    TABLE.get_or_init(||{
        let names:std::collections::HashMap<&str,&str>=include_str!("../data/constellation_names.dat").lines()
            .filter(|l|!l.starts_with('#') && l.len()>4).map(|l|(&l[..3],l[4..].trim_end())).collect();
        include_str!("../data/constellation_data_roman87.dat").lines().filter(|l|!l.starts_with('#') && !l.trim().is_empty()).map(|l|{
            let p:Vec<&str>=l.split_whitespace().collect();
            (p[0].parse().unwrap(),p[1].parse().unwrap(),p[2].parse().unwrap(),names[p[3]])
        }).collect()
    })
}

/// (RA hours, declination degrees) at the B1875 equinox for ICRS degrees.
fn b1875(ra:f64,dec:f64)->(f64,f64) {
    let (a,d)=(ra.to_radians(),dec.to_radians());
    let p=[d.cos()*a.cos(),d.cos()*a.sin(),d.sin()];
    // erfa.ld(1, p, p, eh, em, 1e-6)
    let qpe=[p[0]+EH[0],p[1]+EH[1],p[2]+EH[2]];
    let w=SRS/EM/dot(p,qpe).max(1e-6);
    let peq=cross(p,cross(EH,p));
    let n=[p[0]+w*peq[0],p[1]+w*peq[1],p[2]+w*peq[2]];
    // erfa.ab(n, v, em, bm1)
    let pdv=dot(n,VEL);let (w1,w2)=(1.0+pdv/(1.0+BM1),SRS/EM);
    let mut g=[0.0;3];
    for i in 0..3 { g[i]=n[i]*BM1+w1*VEL[i]+w2*(VEL[i]-pdv*n[i]); }
    let r=dot(g,g).sqrt();
    let g=[g[0]/r,g[1]/r,g[2]/r];
    let q=[dot(PRECESSION[0],g),dot(PRECESSION[1],g),dot(PRECESSION[2],g)];
    let ra=q[1].atan2(q[0]).to_degrees().rem_euclid(360.0);
    (ra/15.0,q[2].atan2(q[0].hypot(q[1])).to_degrees())
}

/// Long constellation name; astropy's quirk kept: a point no row holds gets the last row's name.
pub(crate) fn name(ra:f64,dec:f64)->&'static str {
    let (h,d)=b1875(ra,dec);
    let rows=table();
    rows.iter().find(|r|r.0<h && h<r.1 && d>r.2).unwrap_or(rows.last().unwrap()).3
}

/// {"points": [[ra, dec] degrees ICRS...]} → {"names": [long name or "" for an invalid point]}.
pub(crate) fn names(req:&Value)->Result<Value,String> {
    let points=req["points"].as_array().ok_or("Missing points")?;
    if points.len()>1_000_000 { return Err("Too many points".into()); }
    Ok(json!({"names":points.iter().map(|p|match (p[0].as_f64(),p[1].as_f64()) {
        (Some(ra),Some(dec)) if ra.is_finite() && (-90.0..=90.0).contains(&dec)=>name(ra,dec),
        _=>"",
    }).collect::<Vec<_>>()}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_objects() {
        assert_eq!(table().len(),357);
        assert_eq!(name(10.68,41.27),"Andromeda");      // M 31
        assert_eq!(name(83.82,-5.39),"Orion");          // M 42
        assert_eq!(name(56.75,24.12),"Taurus");         // M 45
        assert_eq!(name(274.7,-13.8),"Serpens");        // M 16
        assert_eq!(name(37.95,89.26),"Ursa Minor");     // Polaris
        assert_eq!(name(0.0,-89.9),"Octans");
    }
}
