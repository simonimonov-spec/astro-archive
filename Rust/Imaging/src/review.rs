//! Standard frame review: each frame against the comparable frames of its series (same object, night,
//! telescope, sensor, filter, exposure, size, binning, gain, offset and panel). Same rules and texts as
//! Backend/Analysis/grading.py before the move (compared in Workspace/grading-parity.py); the settings
//! are read in Python, the measurements and the verdicts are here.
use serde_json::{Map,Value,json};
use std::collections::HashMap;

const BASE_WARNINGS:[&str;5]=["no-psf","bright-track","obstruction","unreadable","unavailable"];

/// finite() of grading.py: an int, float or bool that is finite.
fn finite(value:Option<&Value>)->Option<f64> {
    match value {
        Some(Value::Number(n))=>n.as_f64().filter(|v|v.is_finite()),
        Some(Value::Bool(b))=>Some(if *b { 1.0 } else { 0.0 }),
        _=>None,
    }
}

/// statistics.median of the finite values, or None for fewer than three.
fn baseline(values:impl Iterator<Item=Option<f64>>)->Option<f64> {
    let mut v:Vec<f64>=values.flatten().collect();
    if v.len()<3 { return None; }
    v.sort_by(f64::total_cmp);
    let n=v.len();
    Some(if n%2==1 { v[n/2] } else { (v[n/2-1]+v[n/2])/2.0 })
}

/// statistics.quantiles(values, n=4, method='inclusive')[0].
fn lower_quartile(values:&[f64])->f64 {
    let mut v=values.to_vec();v.sort_by(f64::total_cmp);
    let m=v.len()-1;let (j,delta)=(m/4,m%4);
    (v[j]*(4-delta) as f64+v[j+1]*delta as f64)/4.0
}

/// One value of the series key with Python's equality: 1 == 1.0 == True.
fn key_part(value:Option<&Value>)->String {
    match value {
        None|Some(Value::Null)=>"n".into(),
        Some(Value::Bool(b))=>format!("f{}",if *b { 1.0 } else { 0.0 }),
        Some(Value::Number(n))=>n.as_f64().map_or_else(||format!("t{n}"),|v|format!("f{}",if v==0.0 { 0.0 } else { v })),
        Some(Value::String(s))=>format!("s{s}"),
        Some(other)=>format!("j{other}"),
    }
}

fn key(row:&Value)->String {
    let meta=&row["meta"];let header=&meta["headers"];
    let mut parts:Vec<String>=["object","night","telescope","sensor","filter","exposure"].iter().map(|k|key_part(meta.get(*k))).collect();
    parts.extend(["width","height"].iter().map(|k|key_part(row.get(*k))));
    parts.extend(["XBINNING","YBINNING","GAIN","OFFSET","PANEL"].iter().map(|k|key_part(header.get(*k))));
    parts.join("\u{0}")
}

fn flag(kind:&str,message:&str,severity:&str)->Value { json!({"type":kind,"severity":severity,"confidence":"candidate","message":message}) }

/// {"frames": [{"meta", "width", "height", "skyMedian"/"background", "noise", "fwhm", "roundness", "stars",
/// "brightStarSignal", "registered", "error", "warnings"}], "settings": {numbers and switches}} →
/// {"rows": [{"warnings", "standardStatus", "recommended", "statusText"}]} in the same order.
pub(crate) fn review(req:&Value)->Result<Value,String> {
    let frames=req["frames"].as_array().ok_or("Missing frames")?;
    let s=&req["settings"];
    let number=|k:&str|s[k].as_f64().ok_or(format!("Missing setting {k}"));
    let on=|k:&str|s[k].as_bool().unwrap_or(true);
    let (star_fraction,focus_ratio,background_ratio,min_roundness,absolute_width)=
        (number("starsPercent")?/100.0,number("fwhmRatio")?,number("backgroundRatio")?,number("roundness")?,number("absoluteFwhm")?);
    let (check_sky,check_stars,check_focus,check_roundness,check_absolute)=
        (on("checkBackground"),on("checkStars"),on("checkFwhm"),on("checkRoundness"),on("checkAbsolute"));

    let mut rows:Vec<Map<String,Value>>=Vec::with_capacity(frames.len());
    let mut order:Vec<String>=Vec::new();
    let mut groups:HashMap<String,Vec<usize>>=HashMap::new();
    for (index,row) in frames.iter().enumerate() {
        let warnings:Vec<Value>=row["warnings"].as_array().into_iter().flatten()
            .filter(|w|w.get("origin").and_then(Value::as_str)==Some("ai") || w.get("type").and_then(Value::as_str).is_some_and(|t|BASE_WARNINGS.contains(&t)))
            .cloned().collect();
        let mut out=Map::new();out.insert("warnings".into(),Value::Array(warnings));
        if row["error"].as_bool()==Some(true) {
            out.insert("standardStatus".into(),json!("unreadable"));out.insert("recommended".into(),json!("exclude"));
            out.insert("statusText".into(),json!("Кадърът не може да се измери."));
        } else {
            let k=key(row);
            groups.entry(k.clone()).or_insert_with(||{ order.push(k);Vec::new() }).push(index);
        }
        rows.push(out);
    }

    for k in &order {
        let group=&groups[k];
        // row.get('skyMedian', row.get('background')): a present skyMedian wins even when it is None.
        let sky:Vec<Option<f64>>=group.iter().map(|&i|{ let r=&frames[i];finite(if r.get("skyMedian").is_some() { r.get("skyMedian") } else { r.get("background") }) }).collect();
        let typical_sky=baseline(sky.iter().copied());
        let low_sky=typical_sky.map(|_|lower_quartile(&sky.iter().flatten().copied().collect::<Vec<_>>()));
        let adjusted:Vec<Option<f64>>=group.iter().zip(&sky).map(|(&i,background)|{
            let noise=finite(frames[i].get("noise"))?;
            Some(match (background,typical_sky) { (Some(b),Some(t)) if t>0.0 && *b>t=>noise/(b/t).sqrt(), _=>noise })
        }).collect();
        let typical_noise=baseline(adjusted.iter().copied());
        let noise_limit=typical_noise.filter(|t|*t>0.0).map(|t|{
            let mad=baseline(adjusted.iter().flatten().map(|n|Some((n-t).abs()))).unwrap_or(f64::NAN);
            t+(0.5*t).max(3.0*1.4826*mad)
        });
        let typical_width=baseline(group.iter().map(|&i|finite(frames[i].get("fwhm"))));
        let registered:Vec<usize>=group.iter().copied().filter(|&i|frames[i]["registered"].as_bool()==Some(true)).collect();
        let star_group=if registered.is_empty() { group } else { &registered };
        let typical_stars=baseline(star_group.iter().map(|&i|finite(frames[i].get("stars"))));
        let typical_signal=baseline(star_group.iter().map(|&i|finite(frames[i].get("brightStarSignal"))));

        for (position,&i) in group.iter().enumerate() {
            let row=&frames[i];
            let (background,noise)=(sky[position],adjusted[position]);
            let (width,shape,count)=(finite(row.get("fwhm")),finite(row.get("roundness")),finite(row.get("stars")));
            let mut findings=std::mem::take(rows[i]["warnings"].as_array_mut().unwrap());
            let noisy=matches!((noise,noise_limit),(Some(n),Some(l)) if n>l);
            let bright=check_sky && matches!((background,typical_sky),(Some(b),Some(t)) if t>0.0 && b>background_ratio*t);
            let very_bright=bright && matches!((low_sky,background),(Some(l),Some(b)) if l>0.0 && b>3.0*l);
            let compare_stars=check_stars && (registered.is_empty() || row["registered"].as_bool()==Some(true));
            let few=compare_stars && matches!((count,typical_stars),(Some(c),Some(t)) if t>12.0 && c<star_fraction*t);
            let dim=compare_stars && matches!((finite(row.get("brightStarSignal")),typical_signal),(Some(v),Some(t)) if t>0.0 && v<star_fraction*t);
            if few || (dim && (noisy || bright)) {
                let causes=match (few,dim) {
                    (true,true)=>"По-малко открити звезди, по-слаб сигнал на ярките звезди",
                    (true,false)=>"По-малко открити звезди",
                    _=>"По-слаб сигнал на ярките звезди",
                };
                findings.push(flag("cloud",&format!("Възможна облачност. {causes}."),"medium"));
            }
            if noisy { findings.push(flag("noise","Шумът е необичайно висок за яркостта на фона в тази серия.","medium")); }
            if very_bright { findings.push(flag("glare","Фонът е над три пъти по-светъл от долната четвърт на серията.","medium")); }
            if check_stars && count.is_some_and(|c|0.0<c && c<6.0) { findings.push(flag("few-stars","Измерени са под шест звезди.","medium")); }
            if check_focus && matches!((width,typical_width),(Some(w),Some(t)) if t!=0.0 && w>focus_ratio*t) {
                findings.push(flag("focus","Звездите са по-широки от допустимото спрямо медианата на серията.","high"));
            }
            if check_roundness && shape.is_some_and(|v|v<min_roundness) { findings.push(flag("elongation","Кръглостта на звездите е под зададения минимум.","high")); }
            if check_absolute && absolute_width!=0.0 && width.is_some_and(|w|w>absolute_width) {
                findings.push(flag("absolute-focus","FWHM е над зададения абсолютен праг.","high"));
            }
            let review=findings.iter().any(|w|w.get("origin").and_then(Value::as_str)!=Some("ai"));
            let status=if review { "review" } else if typical_width.is_none() { "limited" } else { "ok" };
            let recommended=if findings.iter().any(|w|w.get("severity").and_then(Value::as_str)==Some("high")) { "exclude" } else if findings.is_empty() { "approved" } else { "review" };
            let text=if !findings.is_empty() { "За преглед" } else if status=="limited" { "Недостатъчно сравними кадри" } else { "Без отклонения" };
            let out=&mut rows[i];
            out.insert("warnings".into(),Value::Array(findings));
            out.insert("standardStatus".into(),json!(status));out.insert("recommended".into(),json!(recommended));out.insert("statusText".into(),json!(text));
        }
    }
    Ok(json!({"rows":rows}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn flags_a_cloudy_and_a_soft_frame() {
        let frame=|stars:f64,fwhm:f64|json!({"meta":{"object":"M 31","exposure":10},"width":100,"height":100,"skyMedian":100.0,"noise":5.0,"fwhm":fwhm,"roundness":0.9,"stars":stars,"brightStarSignal":1000.0,"registered":false,"warnings":[{"type":"bright-track"},{"type":"old"}]});
        let req=json!({"frames":[frame(100.0,2.0),frame(100.0,2.1),frame(100.0,2.0),frame(20.0,2.0),frame(100.0,4.0),{"error":true,"warnings":[]}],
            "settings":{"starsPercent":65.0,"fwhmRatio":1.5,"backgroundRatio":1.25,"roundness":0.6,"absoluteFwhm":0.0}});
        let rows=review(&req).unwrap()["rows"].as_array().unwrap().clone();
        assert_eq!(rows[0]["warnings"],json!([{"type":"bright-track"}]));
        assert_eq!(rows[0]["standardStatus"],"review");
        assert_eq!(rows[3]["warnings"][1]["type"],"cloud");
        assert_eq!(rows[3]["warnings"][1]["message"],"Възможна облачност. По-малко открити звезди.");
        assert_eq!(rows[4]["recommended"],"exclude");
        assert_eq!(rows[5]["standardStatus"],"unreadable");
    }

    #[test]
    fn statistics_follow_python() {
        assert_eq!(lower_quartile(&[1.0,2.0,3.0,4.0,5.0]),2.0);
        assert_eq!(lower_quartile(&[1.0,2.0,3.0,4.0]),1.75);
        assert_eq!(baseline([Some(1.0),Some(3.0),None,Some(2.0),Some(10.0)].into_iter()),Some(2.5));
    }
}
