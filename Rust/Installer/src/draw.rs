//! Drawing by Direct2D and text by DirectWrite, as in the rest of the program (Qt). It draws into a
//! device context, so the window and its buttons share it, also over Remote Desktop.
use crate::{com, sys::{Com, Guid, Ptr, wide}, system32};
use std::ptr::{null, null_mut};

system32! { "d2d1.dll": fn D2D1CreateFactory(kind: u32, id: *const Guid, options: *const u32, factory: *mut Ptr) -> i32; }
system32! { "dwrite.dll": fn DWriteCreateFactory(kind: u32, id: *const Guid, factory: *mut Ptr) -> i32; }

/// 0xRRGGBB; the colours of Interface/theme.py.
pub type Colour = u32;
pub const WINDOW: Colour = 0x1e1e1e;
pub const BAR: Colour = 0x2a2a2a;
pub const FOOT: Colour = 0x212121;
pub const SKY: Colour = 0x0e0f11;
pub const LINE: Colour = 0x353535;
pub const FIELD: Colour = 0x323337;
pub const HOVER: Colour = 0x363636;
pub const TEXT: Colour = 0xe4e4e4;
pub const SOFT: Colour = 0xc4c4c4;
pub const MUTED: Colour = 0x9a9a9a;
pub const DIM: Colour = 0x5f5f5f;
pub const WHITE: Colour = 0xffffff;
pub const BLUE: Colour = 0x3584e4;
pub const LIGHT: Colour = 0x6fb1ff;
pub const WARN: Colour = 0xe8bc78;
pub const RED: Colour = 0xe58080;

#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Rect {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}
impl Rect {
    pub const fn new(x: f32, y: f32, w: f32, h: f32) -> Rect {
        Rect { x, y, w, h }
    }
    fn edges(self) -> [f32; 4] {
        [self.x, self.y, self.x + self.w, self.y + self.h]
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Point { x: f32, y: f32 }
#[repr(C)]
struct Ellipse { centre: Point, rx: f32, ry: f32 }
#[repr(C)]
struct Target { kind: u32, format: u32, alpha: u32, dpi_x: f32, dpi_y: f32, usage: u32, level: u32 }
#[repr(C)]
struct Stroke { start: u32, end: u32, dash_cap: u32, join: u32, limit: f32, dash: u32, offset: f32 }
#[repr(C)]
#[derive(Default)]
struct Metrics { left: f32, top: f32, width: f32, trailing: f32, height: f32, max_width: f32, max_height: f32, depth: u32, lines: u32 }

/// A piece of text laid out in a width.
pub struct Text {
    layout: Com,
    pub width: f32,
    pub height: f32,
}

pub struct Canvas {
    factory: Com,
    write: Com,
    round: Com, // line ends
    target: Com,
    brush: Com,
}

impl Canvas {
    pub fn new() -> Canvas {
        let (mut factory, mut write, mut round) = (null_mut(), null_mut(), null_mut());
        unsafe {
            D2D1CreateFactory(0, &Guid::new("06152247-6F50-465A-9245-118BFD3B6007"), null(), &mut factory);
            DWriteCreateFactory(0, &Guid::new("B859EE5A-D838-4B5B-A2E8-1ADC7D93DB48"), &mut write);
        }
        assert!(!factory.is_null() && !write.is_null(), "Direct2D");
        let style = Stroke { start: 2, end: 2, dash_cap: 2, join: 2, limit: 1.0, dash: 0, offset: 0.0 };
        com!(factory, 11, (*const Stroke, *const f32, u32, *mut Ptr) -> i32, &style, null(), 0, &mut round);
        Canvas { factory: Com(factory), write: Com(write), round: Com(round), target: Com(null_mut()), brush: Com(null_mut()) }
    }

    /// Draws in `area` (pixels of `dc`); `scale` is 1.5 at 150 %.
    pub fn draw(&mut self, dc: Ptr, area: [i32; 4], scale: f32, what: &mut dyn FnMut(&Canvas)) {
        for _ in 0..2 {
            if self.target.0.is_null() {
                let (mut target, mut brush) = (null_mut(), null_mut());
                let kind = Target { kind: 0, format: 87, alpha: 3, dpi_x: 0.0, dpi_y: 0.0, usage: 0, level: 0 }; // BGRA, opaque
                com!(self.factory.0, 16, (*const Target, *mut Ptr) -> i32, &kind, &mut target);
                assert!(!target.is_null(), "Direct2D target");
                com!(target, 8, (*const [f32; 4], Ptr, *mut Ptr) -> i32, &[1.0; 4], null_mut(), &mut brush);
                (self.brush, self.target) = (Com(brush), Com(target));
            }
            com!(self.target.0, 57, (Ptr, *const [i32; 4]) -> i32, dc, &area); // BindDC
            com!(self.target.0, 51, (f32, f32) -> (), 96.0 * scale, 96.0 * scale);
            com!(self.target.0, 48, () -> ());
            what(self);
            if com!(self.target.0, 49, (*mut u64, *mut u64) -> i32, null_mut(), null_mut()) != 0x8899_000Cu32 as i32 {
                return;
            }
            (self.brush, self.target) = (Com(null_mut()), Com(null_mut())); // the graphics device has changed
        }
    }

    fn paint(&self, colour: Colour, alpha: f32) -> Ptr {
        let part = |shift: u32| (colour >> shift & 255) as f32 / 255.0;
        com!(self.brush.0, 8, (*const [f32; 4]) -> (), &[part(16), part(8), part(0), alpha]);
        self.brush.0
    }

    /// Moves everything drawn from now on.
    pub fn shift(&self, x: f32, y: f32) {
        com!(self.target.0, 30, (*const [f32; 6]) -> (), &[1.0, 0.0, 0.0, 1.0, x, y]);
    }

    /// With sharp edges at every scale.
    pub fn fill(&self, r: Rect, colour: Colour) {
        com!(self.target.0, 32, (u32) -> (), 1);
        com!(self.target.0, 17, (*const [f32; 4], Ptr) -> (), &r.edges(), self.paint(colour, 1.0));
        com!(self.target.0, 32, (u32) -> (), 0);
    }
    pub fn round(&self, r: Rect, radius: f32, colour: Colour) {
        let [a, b, c, d] = r.edges();
        com!(self.target.0, 19, (*const [f32; 6], Ptr) -> (), &[a, b, c, d, radius, radius], self.paint(colour, 1.0));
    }
    pub fn frame(&self, r: Rect, radius: f32, width: f32, colour: Colour) {
        let ([a, b, c, d], h) = (r.edges(), width / 2.0);
        com!(self.target.0, 18, (*const [f32; 6], Ptr, f32, Ptr) -> (), &[a + h, b + h, c - h, d - h, radius, radius], self.paint(colour, 1.0), width, null_mut());
    }
    pub fn dot(&self, x: f32, y: f32, radius: f32, colour: Colour, alpha: f32) {
        com!(self.target.0, 21, (*const Ellipse, Ptr) -> (), &Ellipse { centre: Point { x, y }, rx: radius, ry: radius }, self.paint(colour, alpha));
    }
    fn ring(&self, x: f32, y: f32, radius: f32, width: f32, colour: Colour) {
        com!(self.target.0, 20, (*const Ellipse, Ptr, f32, Ptr) -> (), &Ellipse { centre: Point { x, y }, rx: radius, ry: radius }, self.paint(colour, 1.0), width, null_mut());
    }
    fn line(&self, from: (f32, f32), to: (f32, f32), width: f32, colour: Colour) {
        com!(self.target.0, 15, (Point, Point, Ptr, f32, Ptr) -> (), Point { x: from.0, y: from.1 }, Point { x: to.0, y: to.1 }, self.paint(colour, 1.0), width, self.round.0);
    }

    pub fn lay(&self, text: &str, size: f32, bold: bool, width: f32) -> Text {
        let (mut format, mut layout) = (null_mut(), null_mut());
        let letters: Vec<u16> = text.encode_utf16().collect();
        com!(self.write.0, 15, (*const u16, Ptr, u32, u32, u32, f32, *const u16, *mut Ptr) -> i32,
            wide("Segoe UI").as_ptr(), null_mut(), if bold { 600 } else { 400 }, 0, 5, size, wide("bg-BG").as_ptr(), &mut format);
        let format = Com(format);
        let leading = if size > 15.0 { 1.3 } else { 1.45 }; // the height of Segoe UI itself is 1.33: 1.08 above the line, 0.25 below
        com!(format.0, 10, (u32, f32, f32) -> i32, 1, size * leading, size * (1.08 + (leading - 1.33) / 2.0));
        com!(self.write.0, 18, (*const u16, u32, Ptr, f32, f32, *mut Ptr) -> i32, letters.as_ptr(), letters.len() as u32, format.0, width, 1000.0, &mut layout);
        let mut m = Metrics::default();
        com!(layout, 60, (*mut Metrics) -> i32, &mut m);
        Text { layout: Com(layout), width: m.width, height: m.height }
    }
    pub fn text(&self, text: &Text, x: f32, y: f32, colour: Colour) {
        com!(self.target.0, 28, (Point, Ptr, Ptr, u32) -> (), Point { x, y }, text.layout.0, self.paint(colour, 1.0), 0);
    }

    pub fn icon(&self, icon: Icon, x: f32, y: f32, size: f32, colour: Colour) {
        let (k, width) = (size / 24.0, 1.7 * size / 24.0);
        if icon == Icon::Shield {
            self.shape((x, y, k), (12.0, 2.5), &[(4.0, 5.0), (4.0, 11.5)], [(4.0, 16.3), (7.3, 19.7), (12.0, 21.5)], 0xffd35c);
            self.shape((x, y, k), (12.0, 2.5), &[(20.0, 5.0), (20.0, 11.5)], [(20.0, 16.3), (16.7, 19.7), (12.0, 21.5)], 0x9cc8ff);
        }
        for part in icon.parts() {
            match *part {
                Part::Ring(cx, cy, r) => self.ring(x + cx * k, y + cy * k, r * k, width, colour),
                Part::Line(points) => for pair in points.windows(2) {
                    self.line((x + pair[0].0 * k, y + pair[0].1 * k), (x + pair[1].0 * k, y + pair[1].1 * k), width, colour);
                },
                Part::Arc(cx, cy, r, from, to) => {
                    let at = |n: i32| { let a = (from + (to - from) * n as f32 / 12.0).to_radians(); (x + (cx + r * a.cos()) * k, y + (cy + r * a.sin()) * k) };
                    (0..12).for_each(|n| self.line(at(n), at(n + 1), width, colour));
                }
            }
        }
    }

    /// A closed figure: lines from `start`, then one curve.
    fn shape(&self, (x, y, k): (f32, f32, f32), start: (f32, f32), lines: &[(f32, f32)], curve: [(f32, f32); 3], colour: Colour) {
        let at = |p: (f32, f32)| Point { x: x + p.0 * k, y: y + p.1 * k };
        let (lines, curve): (Vec<Point>, [Point; 3]) = (lines.iter().map(|p| at(*p)).collect(), curve.map(at));
        let (mut path, mut sink) = (null_mut(), null_mut());
        com!(self.factory.0, 10, (*mut Ptr) -> i32, &mut path);
        let path = Com(path);
        com!(path.0, 17, (*mut Ptr) -> i32, &mut sink);
        let sink = Com(sink);
        com!(sink.0, 5, (Point, u32) -> (), at(start), 0);
        com!(sink.0, 6, (*const Point, u32) -> (), lines.as_ptr(), lines.len() as u32);
        com!(sink.0, 7, (*const [Point; 3], u32) -> (), &curve, 1);
        com!(sink.0, 8, (u32) -> (), 1);
        com!(sink.0, 9, () -> i32);
        com!(self.target.0, 23, (Ptr, Ptr, Ptr) -> (), path.0, self.paint(colour, 1.0), null_mut());
    }

    /// Interface/assets/logo.svg
    pub fn logo(&self, x: f32, y: f32, size: f32) {
        let k = size / 100.0;
        let r = |a: f32, b: f32, w: f32, h: f32| Rect::new(x + a * k, y + b * k, w * k, h * k);
        self.round(r(6., 6., 88., 88.), 22. * k, 0x0f2a4a);
        com!(self.target.0, 45, (*const [f32; 4], u32) -> (), &r(20., 20., 60., 26.).edges(), 0);
        self.dot(x + 50. * k, y + 46. * k, 24. * k, 0xe9eef7, 1.0);
        com!(self.target.0, 46, () -> ());
        self.fill(r(46., 24., 8., 22.), 0x0f2a4a);
        self.round(r(20., 48., 60., 14.), 3. * k, 0x1f5fa8);
        self.round(r(20., 64., 60., 14.), 3. * k, 0x3fa0ff);
        self.round(r(44., 53., 12., 4.), 2. * k, 0xe9eef7);
        self.round(r(44., 69., 12., 4.), 2. * k, 0x0f2a4a);
        self.dot(x + 76. * k, y + 20. * k, 3. * k, 0xffd27a, 1.0);
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Icon { Good, Wait, Bad, Folder, Trash, Down, Open, Repair, Photo, Minimise, Close, Shield, Tick }

/// Lines in a square of 24.
enum Part {
    Ring(f32, f32, f32),
    Arc(f32, f32, f32, f32, f32),
    Line(&'static [(f32, f32)]),
}

impl Icon {
    fn parts(self) -> &'static [Part] {
        use Part::*;
        match self {
            Icon::Good => &[Ring(12., 12., 9.), Line(&[(8., 12.3), (10.7, 15.), (16., 9.6)])],
            Icon::Wait => &[Ring(12., 12., 9.)],
            Icon::Bad => &[Ring(12., 12., 9.), Line(&[(9., 9.), (15., 15.)]), Line(&[(15., 9.), (9., 15.)])],
            Icon::Folder => &[Line(&[(3.5, 5.), (9., 5.), (11., 7.5), (20.5, 7.5), (21., 8.), (21., 18.5), (20.5, 19.), (3.5, 19.), (3., 18.5), (3., 5.5), (3.5, 5.)])],
            Icon::Trash => &[Line(&[(4., 7.), (20., 7.)]), Line(&[(9.5, 7.), (9.5, 4.5), (14.5, 4.5), (14.5, 7.)]), Line(&[(6., 7.), (7., 20.), (17., 20.), (18., 7.)]),
                Line(&[(10., 11.), (10., 16.5)]), Line(&[(14., 11.), (14., 16.5)])],
            Icon::Down => &[Line(&[(12., 4.), (12., 15.)]), Line(&[(7.5, 11.), (12., 15.5), (16.5, 11.)]), Line(&[(5., 20.), (19., 20.)])],
            Icon::Open => &[Line(&[(14., 4.), (20., 4.), (20., 10.)]), Line(&[(20., 4.), (11., 13.)]), Line(&[(18., 14.), (18., 19.5), (17.5, 20.), (4.5, 20.), (4., 19.5), (4., 6.5), (4.5, 6.), (10., 6.)])],
            Icon::Repair => &[Arc(12., 12., 8., 180., 338.), Line(&[(20., 4.), (20., 9.), (15., 9.)]), Arc(12., 12., 8., 0., 158.), Line(&[(4., 20.), (4., 15.), (9., 15.)])],
            Icon::Photo => &[Line(&[(5., 5.), (19., 5.), (20.5, 6.5), (20.5, 17.5), (19., 19.), (5., 19.), (3.5, 17.5), (3.5, 6.5), (5., 5.)]),
                Line(&[(4., 16.5), (8.5, 12.), (12.5, 16.), (15., 13.5), (20., 18.)]), Ring(15.5, 9.5, 1.3)],
            Icon::Minimise => &[Line(&[(5., 12.5), (19., 12.5)])],
            Icon::Close => &[Line(&[(6., 6.), (18., 18.)]), Line(&[(18., 6.), (6., 18.)])],
            Icon::Tick => &[Line(&[(6.5, 12.5), (10.5, 16.5), (17.5, 8.5)])],
            Icon::Shield => &[], // two colours: Canvas::shape
        }
    }
}
