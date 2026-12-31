//! Imaging.dll: FITS pixels, colour interpolation, display stretch, 8-bit picture and histogram, on all cores with work stealing.
//! Commands and settings travel as JSON; pixels as float32 buffers owned by the caller (numpy).
mod align;
mod coverage;
mod display;
#[allow(dead_code)]  // the archive-only parts are used by Archive.dll, which compiles the same file
mod fits;
mod pixels;
mod plane;
mod pool;
mod quality;
mod review;
mod wcs;
mod sky;
mod stars;

use serde_json::{Value,json};
use std::panic::{AssertUnwindSafe,catch_unwind};
use std::slice;

type Reply = extern "C" fn(*const u8, usize) -> u8;
type Poll = extern "C" fn() -> u8;

fn deliver(value: &Value, reply: Reply) -> Result<(), String> {
    let bytes=serde_json::to_vec(value).map_err(|error| error.to_string())?;
    if reply(bytes.as_ptr(),bytes.len())==0 { return Err("cancelled".into()); }
    Ok(())
}

/// Threads for one call: the resource mode's choice (0 = every core).
static WORKERS: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);

thread_local! {
    /// Threads for the calls made from this thread (0 = as WORKERS says).
    static HERE: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

fn workers()->usize {
    let cores=std::thread::available_parallelism().map_or(1,|n|n.get());
    let all=match WORKERS.load(std::sync::atomic::Ordering::Relaxed) { 0=>cores, n=>n.min(cores) };
    match HERE.get() { 0=>all, n=>n.min(all) }
}

/// Use at most `count` threads per call (from the resource mode); 0 means every core.
#[unsafe(no_mangle)]
pub extern "C" fn astro_imaging_workers(count:u32) { WORKERS.store(count as usize,std::sync::atomic::Ordering::Relaxed); }

/// The same for the calls made from this thread alone: several readers of small pictures each keep to a few threads.
#[unsafe(no_mangle)]
pub extern "C" fn astro_imaging_workers_here(count:u32) { HERE.set(count as usize); }

/// Run one call: a panic or an error becomes an {"error": ...} reply and status 1.
fn guarded(reply:Reply,call:impl FnOnce()->Result<(),String>)->u8 {
    match catch_unwind(AssertUnwindSafe(call)) {
        Ok(Ok(()))=>0,
        Ok(Err(err)) if err=="cancelled"=>2,
        Ok(Err(err))=>{ let _=deliver(&json!({"error":err}),reply); 1 },
        Err(_)=>{ let _=deliver(&json!({"error":"Вътрешна грешка в Imaging.dll."}),reply); 1 },
    }
}

unsafe fn request(ptr:*const u8,len:usize)->Result<Value,String> {
    if ptr.is_null() || len>64*1024*1024 { return Err("Invalid request".into()); }
    serde_json::from_slice(unsafe { slice::from_raw_parts(ptr,len) }).map_err(|error|error.to_string())
}

#[unsafe(no_mangle)]
pub extern "C" fn astro_imaging_abi() -> u32 { 12 }

/// JSON commands: "describe" (FITS headers and image size).
/// # Safety
/// `ptr` points to `len` readable bytes. Callbacks stay valid until this call returns.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_request(ptr:*const u8,len:usize,reply:Reply,_poll:Poll) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        match req["op"].as_str() {
            Some("describe") => pixels::describe(&req,reply),
            Some("register") => deliver(&align::register(&req)?,reply),
            Some("skymatch") => deliver(&sky::match_sky(&req)?,reply),
            Some("skyrefine") => deliver(&sky::refine_sky(&req)?,reply),
            Some("review") => deliver(&review::review(&req)?,reply),
            Some("wcsalign") => deliver(&wcs::wcs_align(&req)?,reply),
            _ => Err("Invalid imaging operation".into()),
        }
    })
}

/// Read the FITS image of `{"path"}` into `out` (`count` float32 values).
/// # Safety
/// `ptr`/`len` as above; `out` points to `count` writable float32 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_read(ptr:*const u8,len:usize,out:*mut f32,count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if out.is_null() { return Err("Missing buffer".into()); }
        pixels::read(&req,unsafe { slice::from_raw_parts_mut(out,count) },workers())
    })
}

/// Colour interpolation of a height × width CFA image into ⌈height/step_y⌉ × ⌈width/step_x⌉ × 3
/// floats (every step_y-th row and step_x-th column of the full result).
/// # Safety
/// `data` holds height*width floats, `out` the output size above, `pattern` 4 bytes (e.g. b"RGGB").
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_demosaic(data:*const f32,height:usize,width:usize,pattern:*const u8,step_y:usize,step_x:usize,out:*mut f32,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() || pattern.is_null() || step_y==0 || step_x==0 { return Err("Missing buffer".into()); }
        let count=height.checked_mul(width).ok_or("Invalid size")?;
        let shown=height.div_ceil(step_y)*width.div_ceil(step_x)*3;
        let effective:&[u8;4]=unsafe { &*(pattern as *const [u8;4]) };
        display::demosaic(unsafe { slice::from_raw_parts(data,count) },height,width,effective,(step_y,step_x),
                          unsafe { slice::from_raw_parts_mut(out,shown) },workers())
    })
}

/// 0…1 floats into 8-bit screen values (`count` of each).
/// # Safety
/// `data` holds `count` floats and `out` `count` writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_bytes(data:*const f32,count:usize,out:*mut u8,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() { return Err("Missing buffer".into()); }
        display::to_bytes(unsafe { slice::from_raw_parts(data,count) },unsafe { slice::from_raw_parts_mut(out,count) },workers())
    })
}

/// A 0…1 mono picture (`count` floats) in false colour `palette` (1 or 2) into `out`, count*3
/// RGB bytes (see display::palette).
/// # Safety
/// `data` holds `count` floats and `out` `count`*3 writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_palette(data:*const f32,count:usize,palette:u32,out:*mut u8,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() { return Err("Missing buffer".into()); }
        let total=count.checked_mul(3).ok_or("Invalid size")?;
        display::palette(unsafe { slice::from_raw_parts(data,count) },palette,unsafe { slice::from_raw_parts_mut(out,total) },workers())
    })
}

/// Histogram of `data` (`count` floats) into `out` (`out_count` counts); replies the edges used and,
/// when asked, the statistics (see display::histogram).
/// # Safety
/// `ptr`/`len` as above; `data` and `out` point to `count` floats and `out_count` int64 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_histogram(ptr:*const u8,len:usize,data:*const f32,count:usize,out:*mut i64,out_count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if data.is_null() || out.is_null() { return Err("Missing buffer".into()); }
        let found=display::histogram(&req,unsafe { slice::from_raw_parts(data,count) },unsafe { slice::from_raw_parts_mut(out,out_count) },workers())?;
        deliver(&found,reply)
    })
}

/// Display stretch of `data` (`count` floats, shape in the request) into `out` (`out_count` floats);
/// replies {"levels": [...]}.
/// # Safety
/// `ptr`/`len` as above; `data` and `out` point to `count` and `out_count` float32 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_stretch(ptr:*const u8,len:usize,data:*const f32,count:usize,out:*mut f32,out_count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if data.is_null() || out.is_null() { return Err("Missing buffer".into()); }
        let levels=display::stretch(&req,unsafe { slice::from_raw_parts(data,count) },unsafe { slice::from_raw_parts_mut(out,out_count) },workers())?;
        deliver(&json!({"levels":levels}),reply)
    })
}

/// Find and fit the stars of `data` (`count` float32 values, size and detection settings in the
/// request); replies {"stars": [...], "candidates": n} (see stars::detect).
/// # Safety
/// `ptr`/`len` as above; `data` points to `count` float32 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_stars(ptr:*const u8,len:usize,data:*const f32,count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if data.is_null() { return Err("Missing buffer".into()); }
        let found=stars::detect(&req,unsafe { slice::from_raw_parts(data,count) },workers())?;
        deliver(&found,reply)
    })
}

/// Green plane of a height × width CFA image into `out` (same size; see plane::cfa_green).
/// # Safety
/// `data` and `out` hold height*width floats, `pattern` 4 bytes (e.g. b"RGGB").
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_green(data:*const f32,height:usize,width:usize,pattern:*const u8,out:*mut f32,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() || pattern.is_null() { return Err("Missing buffer".into()); }
        let count=height.checked_mul(width).ok_or("Invalid size")?;
        let effective:&[u8;4]=unsafe { &*(pattern as *const [u8;4]) };
        plane::cfa_green(unsafe { slice::from_raw_parts(data,count) },height,width,effective,
                         unsafe { slice::from_raw_parts_mut(out,count) },workers())
    })
}

/// Frame statistics of the quality analysis of `data` (`count` float32 values; "op" "stats" or
/// "spatial", size and sky in the request); replies a JSON object (see quality::quality).
/// # Safety
/// `ptr`/`len` as above; `data` points to `count` float32 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_quality(ptr:*const u8,len:usize,data:*const f32,count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if data.is_null() { return Err("Missing buffer".into()); }
        let found=quality::quality(&req,unsafe { slice::from_raw_parts(data,count) },workers())?;
        deliver(&found,reply)
    })
}

/// A height × width × channels picture `step` times smaller into `out` (⌊height/step⌋ × ⌊width/step⌋, three
/// colours for a CFA image, whose `pattern` is not null; see display::reduce).
/// # Safety
/// `data` holds height*width*channels floats, `out` the output size above, `pattern` 4 bytes or null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_reduce(data:*const f32,height:usize,width:usize,channels:usize,pattern:*const u8,step:usize,out:*mut f32,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() || step==0 { return Err("Missing buffer".into()); }
        let count=height.checked_mul(width).and_then(|n|n.checked_mul(channels)).ok_or("Invalid size")?;
        let effective:Option<&[u8;4]>=unsafe { (pattern as *const [u8;4]).as_ref() };
        let made=(height/step)*(width/step)*if effective.is_some() { 3 } else { channels };
        display::reduce(unsafe { slice::from_raw_parts(data,count) },(height,width,channels),effective,step,
                        unsafe { slice::from_raw_parts_mut(out,made) },workers())
    })
}

/// Add one frame to a coverage (see coverage::add): `data` is height × width × channels floats,
/// `plane` its height × width analysis plane; `counts`/`seconds` hold `full_count` values and
/// `total`/`contributions` `preview_count` values, all owned by the caller.
/// # Safety
/// Every pointer holds the number of values given for it.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_coverage(ptr:*const u8,len:usize,data:*const f32,data_count:usize,plane:*const f32,plane_count:usize,
                                                counts:*mut u32,seconds:*mut f64,full_count:usize,total:*mut f64,contributions:*mut u32,preview_count:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        let req=unsafe { request(ptr,len) }?;
        if data.is_null() || plane.is_null() || counts.is_null() || seconds.is_null() || total.is_null() || contributions.is_null() { return Err("Missing buffer".into()); }
        let grids=coverage::Grids { counts:unsafe { slice::from_raw_parts_mut(counts,full_count) },seconds:unsafe { slice::from_raw_parts_mut(seconds,full_count) },
            total:unsafe { slice::from_raw_parts_mut(total,preview_count) },contributions:unsafe { slice::from_raw_parts_mut(contributions,preview_count) } };
        coverage::add(&req,unsafe { slice::from_raw_parts(data,data_count) },unsafe { slice::from_raw_parts(plane,plane_count) },grids,workers())
    })
}

/// Sky level and noise of a height × width image; replies {"median", "noise"} (see plane::background).
/// # Safety
/// `data` holds height*width floats.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_background(data:*const f32,height:usize,width:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() { return Err("Missing buffer".into()); }
        let count=height.checked_mul(width).ok_or("Invalid size")?;
        let found=plane::background(unsafe { slice::from_raw_parts(data,count) },height,width,workers())?;
        deliver(&found,reply)
    })
}

/// Inverse projective resampling of a height × width image into `out` (out_count floats, rows of
/// out_width); `inverse` holds 9 floats (row major) taking output pixels + origin to image pixels.
/// # Safety
/// `data` holds height*width floats, `inverse` 9 doubles, `out` out_count floats.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn astro_imaging_warp(data:*const f32,height:usize,width:usize,inverse:*const f64,origin_x:f64,origin_y:f64,
                                            order:u32,cval:f64,out:*mut f32,out_count:usize,out_width:usize,reply:Reply) -> u8 {
    guarded(reply,||{
        if data.is_null() || out.is_null() || inverse.is_null() { return Err("Missing buffer".into()); }
        let count=height.checked_mul(width).ok_or("Invalid size")?;
        let m=unsafe { slice::from_raw_parts(inverse,9) };
        let inverse=[[m[0],m[1],m[2]],[m[3],m[4],m[5]],[m[6],m[7],m[8]]];
        align::warp(unsafe { slice::from_raw_parts(data,count) },height,width,&inverse,[origin_x,origin_y],order,cval,
                    unsafe { slice::from_raw_parts_mut(out,out_count) },out_width,workers())
    })
}
