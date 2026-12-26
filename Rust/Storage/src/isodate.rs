//! datetime.fromisoformat of CPython 3.13 (Modules/_datetimemodule.c), only as far as the archive
//! needs it: whether a DATE-OBS parses, and the observing night, the date 12 hours earlier in the
//! value's own time zone. Every form CPython accepts is accepted here, and nothing else.

fn digits(s:&[u8],at:usize,n:usize)->Option<(i64,usize)> {
    let part=s.get(at..at+n)?;
    if !part.iter().all(u8::is_ascii_digit) { return None; }
    Some((part.iter().fold(0,|v,b|v*10+i64::from(b-b'0')),at+n))
}

fn leap(y:i64)->bool { y%4==0 && (y%100!=0 || y%400==0) }

pub(crate) fn days_in_month(y:i64,m:i64)->i64 {
    match m { 2=>if leap(y) {29} else {28}, 4|6|9|11=>30, _=>31 }
}

/// Days from 0001-01-01 (day 1) as in CPython's ymd_to_ord.
fn ordinal(y:i64,m:i64,d:i64)->i64 {
    let before=y-1;
    let mut days=before*365+before/4-before/100+before/400;
    for month in 1..m { days+=days_in_month(y,month); }
    days+d
}

pub(crate) fn from_ordinal(n:i64)->(i64,i64,i64) {
    // CPython's ord_to_ymd.
    let mut n=n-1;
    let n400=n/146_097; n%=146_097;
    let n100=n/36_524; n%=36_524;
    let n4=n/1461; n%=1461;
    let n1=n/365; n%=365;
    let year=n400*400+n100*100+n4*4+n1+1;
    if n1==4 || n100==4 { return (year-1,12,31); }
    let mut month=1;
    while n>=days_in_month(year,month) { n-=days_in_month(year,month); month+=1; }
    (year,month,n+1)
}

/// _find_isoformat_datetime_separator.
fn separator(s:&[u8])->usize {
    let len=s.len();
    if len==7 { return 7; }
    if s[4]==b'-' {
        if s[5]==b'W' {
            if len>8 && s[8]==b'-' {
                if len>10 && s[10].is_ascii_digit() { return 8; }
                return 10;
            }
            return 8;
        }
        return 10;
    }
    if s[4]==b'W' {
        let mut idx=7;
        while idx<len && s[idx].is_ascii_digit() { idx+=1; }
        if idx<9 { return idx; }
        return if idx%2==0 {7} else {8};
    }
    8
}

/// iso_to_ymd: ISO year, week and weekday to a date.
fn iso_week(year:i64,week:i64,day:i64)->Option<(i64,i64,i64)> {
    if !(1..=9999).contains(&year) || week<=0 || week>=53 && !(week==53 && {
        let first=(ordinal(year,1,1)+6)%7;  // 0 = Monday
        first==3 || (first==2 && leap(year))
    }) { return None; }
    if !(1..=7).contains(&day) { return None; }
    let first_weekday=(ordinal(year,1,1)+6)%7;
    let mut monday=ordinal(year,1,1)-first_weekday;
    if first_weekday>3 { monday+=7; }
    Some(from_ordinal(monday+(week-1)*7+(day-1)))
}

/// parse_isoformat_date: (year, month, day), or None.
fn date(s:&[u8],len:usize)->Option<(i64,i64,i64)> {
    let (year,mut p)=digits(s,0,4)?;
    let dash=s.get(p)==Some(&b'-');
    if dash { p+=1; }
    if s.get(p)==Some(&b'W') {
        p+=1;
        let (week,q)=digits(s,p,2)?;
        p=q;
        let mut day=1;
        if p<len {
            if dash { if s.get(p)!=Some(&b'-') { return None; } p+=1; }
            day=digits(s,p,1)?.0;
        }
        return iso_week(year,week,day);
    }
    let (month,q)=digits(s,p,2)?;
    p=q;
    if dash { if s.get(p)!=Some(&b'-') { return None; } p+=1; }
    let (day,_)=digits(s,p,2)?;
    Some((year,month,day))
}

/// parse_hh_mm_ss_ff between `start` and `end` (the whole string ends at s.len()):
/// [h, m, s, us] and whether anything is left before the end of the string.
fn clock(s:&[u8],start:usize,end:usize)->Option<([i64;4],bool)> {
    let at=|i:usize|s.get(i).copied().unwrap_or(0);
    let mut values=[0i64;4];
    let mut p=start;
    let mut separated=true;
    let mut fraction=false;
    for i in 0..3 {
        let (v,q)=digits(s,p,2).filter(|_|p+2<=s.len())?;
        values[i]=v;
        p=q;
        let c=at(p);
        p+=1;
        if i==0 { separated=c==b':'; }
        if p>=end { return Some((values,c!=0)); }
        if separated && c==b':' { continue; }
        if c==b'.' || c==b',' { fraction=true; break; }
        if !separated { p-=1; } else { return None; }
    }
    if !fraction && p>=end { return Some((values,at(p)!=0)); }
    let remaining=end.saturating_sub(p);
    let take=remaining.min(6);
    if take==0 { return None; }
    let (micro,mut q)=digits(s,p,take)?;
    values[3]=micro*[100_000,10_000,1000,100,10,1][take-1];
    while at(q).is_ascii_digit() { q+=1; }
    Some((values,at(q)!=0))
}

/// parse_isoformat_time: [h, m, s, us] and the zone offset in microseconds (None: no zone).
fn time(s:&[u8])->Option<([i64;4],Option<i64>)> {
    let end=s.len();
    let zone=s.iter().position(|b|matches!(b,b'Z'|b'+'|b'-')).unwrap_or(end);
    let (values,rest)=clock(s,0,zone)?;
    if zone==end { return if rest { None } else { Some((values,None)) }; }
    if s[zone]==b'Z' { return if zone+1!=end { None } else { Some((values,Some(0))) }; }
    let sign=if s[zone]==b'-' {-1} else {1};
    let (offset,rest)=clock(s,zone+1,end)?;
    if rest { return None; }
    let micros=sign*((offset[0]*3600+offset[1]*60+offset[2])*1_000_000+offset[3]);
    // timezone() refuses offsets of a whole day or more.
    if micros.abs()>=86_400_000_000 { return None; }
    Some((values,Some(micros)))
}

/// The observing night of `text` (DATE-OBS): the date 12 hours before the moment, in the value's
/// own zone, or None when datetime.fromisoformat would refuse the text.
pub(crate) fn night(text:&str)->Option<String> {
    // CPython reads the separator as any one character; the rest must be ASCII.
    let chars:Vec<char>=text.chars().collect();
    if chars.len()<7 { return None; }
    let sep=separator(&chars.iter().map(|c|if c.is_ascii() {*c as u8} else {0xff}).collect::<Vec<u8>>());
    let date_text:String=chars[..sep.min(chars.len())].iter().collect();
    let time_text:String=chars.get(sep+1..).map(|c|c.iter().collect()).unwrap_or_default();
    if !date_text.is_ascii() || !time_text.is_ascii() { return None; }
    let (mut year,mut month,mut day)=date(date_text.as_bytes(),sep)?;
    let mut clock_values=[12,0,0,0];  // A date without a time already names the night.
    if chars.len()>sep {
        let (values,_zone)=time(time_text.as_bytes())?;
        clock_values=values;
    }
    let [mut hour,minute,second,micro]=clock_values;
    if hour==24 && month<=12 && (1..=days_in_month(year,month)).contains(&day) {
        if minute!=0 || second!=0 || micro!=0 { return None; }
        hour=0;
        day+=1;
        if day>days_in_month(year,month) { day=1; month+=1; if month>12 { month=1; year+=1; } }
    }
    if !(1..=9999).contains(&year) || !(1..=12).contains(&month) || !(1..=days_in_month(year,month)).contains(&day)
        || !(0..=23).contains(&hour) || !(0..=59).contains(&minute) || !(0..=59).contains(&second) || !(0..=999_999).contains(&micro) {
        return None;
    }
    // Twelve hours earlier: the previous day when the time is before noon.
    let mut days=ordinal(year,month,day);
    if hour<12 { days-=1; }
    if days<1 { return None; }
    let (y,m,d)=from_ordinal(days);
    Some(format!("{y:04}-{m:02}-{d:02}"))
}

#[cfg(test)]
mod tests {
    use super::night;

    #[test]
    fn nights_as_python() {
        assert_eq!(night("2026-10-01T22:15:00").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-10-02T03:00:00.123Z").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-10-01").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-03-01T11:59:59+02:00").as_deref(),Some("2026-02-28"));
        assert_eq!(night("20261001T2215").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-10-01T24:00:00").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-W40-4T13:00").as_deref(),Some("2026-10-01"));
        assert_eq!(night("2026-13-01T22:00:00"),None);
        assert_eq!(night("2026-10-01T22:00:0"),None);
        assert_eq!(night("garbage!"),None);
    }
}
