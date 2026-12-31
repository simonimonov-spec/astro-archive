//! Where everything stands in the window (in units of 1/96 inch) and how it is drawn.
//! Knows nothing of Windows' windows, so the tests can check that no text is cut.
use crate::{draw::*, release::Release, screens::{AMBER, Act, Block, Button, Look, Map, NEW, State}};
use std::collections::HashSet;

pub const WIDTH: f32 = 758.0;
pub const HEIGHT: f32 = 472.0;
pub const BAR_HEIGHT: f32 = 42.0;
const FOOT_TOP: f32 = HEIGHT - 58.0;
pub const SKY_WIDTH: f32 = 244.0;
const LEFT: f32 = SKY_WIDTH + 24.0;
const INNER: f32 = WIDTH - LEFT - 24.0;
const LIMIT: f32 = FOOT_TOP - 14.0;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Class { Push, Check, Radio, Edit, Label }

/// A control of Windows that stands over a drawn part.
#[derive(Clone, Debug)]
pub struct Wanted {
    pub id: u16,
    pub class: Class,
    pub at: Rect,
    pub text: String,
    pub enabled: bool,
    pub on: bool, // ticked; for a button: the blue one
}

pub enum Draw {
    Fill(Colour),
    Text(Text, Colour),
    Icon(Icon, Colour),
    Logo,
    Bar(f32),
    Dot(Colour),
    Button(Button),
    Mark(Act, bool, bool), // round, on
    Field(Act),
    Map(Map),
}

pub struct Page {
    pub items: Vec<(Rect, Draw)>,
    pub wanted: Vec<Wanted>,
    pub map: Rect,
    /// Nothing is cut or covered.
    pub fits: bool,
}

/// How the controls look at this moment.
#[derive(Clone, Copy, Default)]
pub struct Live {
    pub hover: u16,
    pub pressed: u16,
    pub focus: u16,
    pub keys: bool, // the focus is moved with the keyboard, so it has to be seen
}

fn gap(above: &Block, below: &Block) -> f32 {
    match (above, below) {
        (_, Block::Path(_)) => 1.0,
        (Block::Row(..), Block::Row(..)) => 9.0,
        (Block::Head(_), _) => 4.0,
        (Block::Bullet(_), Block::Bullet(_)) => 1.0,
        _ => 14.0,
    }
}

impl Page {
    pub fn lay(c: &Canvas, state: &State) -> Page {
        let view = state.view();
        let mut p = Page { items: vec![], wanted: vec![], map: Rect::default(), fits: true };
        p.fill(0.0, 0.0, WIDTH, HEIGHT, WINDOW);
        p.fill(0.0, 0.0, WIDTH, BAR_HEIGHT, BAR);
        p.fill(0.0, BAR_HEIGHT - 1.0, WIDTH, 1.0, 0x070707);
        p.items.push((Rect::new(12.0, 10.5, 20.0, 20.0), Draw::Logo));
        p.text(c, "Astro Archive", 41.0, 11.0, 13.0, true, 200.0, TEXT);

        // the map and its key
        let key = 9.0 + 18.0 * view.key.len() as f32 + 12.0;
        let sky = Rect::new(0.0, BAR_HEIGHT, SKY_WIDTH, FOOT_TOP - BAR_HEIGHT);
        p.items.push((sky, Draw::Fill(SKY)));
        p.fill(SKY_WIDTH - 1.0, BAR_HEIGHT, 1.0, sky.h, 0x2c2c2c);
        p.map = Rect { w: SKY_WIDTH - 1.0, h: sky.h - if view.key.is_empty() { 0.0 } else { key + 1.0 }, ..sky };
        p.items.push((p.map, Draw::Map(view.map)));
        if !view.key.is_empty() {
            p.fill(0.0, FOOT_TOP - key - 1.0, SKY_WIDTH - 1.0, 1.0, 0x1d1f22);
        }
        for (n, (colour, text)) in view.key.iter().enumerate() {
            let y = FOOT_TOP - key + 9.0 + 18.0 * n as f32;
            if let Some(colour) = colour {
                p.items.push((Rect::new(14.0, y + 5.0, 8.0, 8.0), Draw::Dot(*colour)));
            }
            let x = if colour.is_some() { 29.0 } else { 14.0 };
            p.label(c, text, x, y, 12.0, false, SKY_WIDTH - 10.0 - x, MUTED);
        }

        // what the screen says
        let (mut blocks, items, wanted) = (view.blocks, p.items.len(), p.wanted.len());
        loop {
            let mut y = BAR_HEIGHT + 22.0;
            for (n, block) in blocks.iter().enumerate() {
                if n > 0 {
                    y += gap(&blocks[n - 1], block);
                }
                y += p.block(c, block, y);
            }
            // what is new may be long: its last lines give way, the buttons are never covered
            match blocks.iter().rposition(|b| matches!(b, Block::Bullet(_))) {
                Some(last) if y > LIMIT => { blocks.remove(last); p.items.truncate(items); p.wanted.truncate(wanted); }
                _ => { p.fits &= y <= LIMIT; break }
            }
        }

        // the foot
        p.fill(0.0, FOOT_TOP, WIDTH, 58.0, FOOT);
        p.fill(0.0, FOOT_TOP, WIDTH, 1.0, 0x343434);
        let mut end = 14.0;
        if let Some(button) = view.left {
            end += p.button(c, button, 14.0, FOOT_TOP + 13.0, false) + 8.0;
        }
        let mut x = WIDTH - 14.0;
        let first = p.wanted.len();
        for button in view.right.into_iter().rev() {
            x -= p.button(c, button, x, FOOT_TOP + 13.0, true) + 8.0;
        }
        p.wanted[first..].reverse(); // Tab goes from left to right
        p.fits &= x + 8.0 >= end;

        // the bar of the window
        let bar = |act, text: &str, icon| Button { act, text: text.into(), look: Look::Bar, icon, enabled: true };
        let mut x = WIDTH - 5.0;
        let first = p.wanted.len();
        for button in [bar(Act::Close, state.t("Затвори прозореца", "Close the window"), Some(Icon::Close)), bar(Act::Minimise, state.t("Смали", "Minimise"), Some(Icon::Minimise)),
                       bar(Act::Language, if state.bulgarian { "English" } else { "Български" }, None)] {
            x -= p.button(c, button, x, 6.0, true) + 4.0;
        }
        p.wanted[first..].reverse();
        p
    }

    fn fill(&mut self, x: f32, y: f32, w: f32, h: f32, colour: Colour) {
        self.items.push((Rect::new(x, y, w, h), Draw::Fill(colour)));
    }

    /// Gives the height.
    fn text(&mut self, c: &Canvas, text: &str, x: f32, y: f32, size: f32, bold: bool, width: f32, colour: Colour) -> f32 {
        let laid = c.lay(text, size, bold, width);
        self.fits &= laid.width <= width + 0.5;
        let height = laid.height;
        self.items.push((Rect::new(x, y, width, height), Draw::Text(laid, colour)));
        height
    }

    /// The same, but a screen reader finds it too.
    fn label(&mut self, c: &Canvas, text: &str, x: f32, y: f32, size: f32, bold: bool, width: f32, colour: Colour) -> f32 {
        let height = self.text(c, text, x, y, size, bold, width, colour);
        let id = 1000 + self.wanted.iter().filter(|w| w.class == Class::Label).count() as u16;
        self.wanted.push(Wanted { id, class: Class::Label, at: Rect::new(x, y, width, height), text: text.into(), enabled: true, on: false });
        height
    }

    fn block(&mut self, c: &Canvas, block: &Block, y: f32) -> f32 {
        match block {
            Block::Title(t) => self.label(c, t, LEFT, y, 19.0, true, INNER, WHITE),
            Block::Path(t) => self.label(c, t, LEFT, y, 13.0, false, INNER, MUTED),
            Block::Text(t) => self.label(c, t, LEFT, y, 13.0, false, INNER, SOFT),
            Block::Dim(t) => self.label(c, t, LEFT, y, 13.0, false, INNER, MUTED),
            Block::Warn(t) => self.label(c, t, LEFT, y, 13.0, false, INNER, WARN),
            Block::Head(t) => self.label(c, t, LEFT, y, 13.0, true, INNER, 0xdcdcdc),
            Block::Row(icon, t, bright) => {
                let colour = match (icon, bright) { (Icon::Bad, _) => RED, (_, true) => LIGHT, _ => 0x4a4a4a };
                self.items.push((Rect::new(LEFT, y + 1.0, 17.0, 17.0), Draw::Icon(*icon, colour)));
                self.label(c, t, LEFT + 26.0, y, 13.0, false, INNER - 26.0, if *bright { TEXT } else { 0x6b6b6b })
            }
            Block::Bullet(t) => {
                self.items.push((Rect::new(LEFT + 5.0, y + 7.5, 4.0, 4.0), Draw::Dot(SOFT)));
                self.label(c, t, LEFT + 17.0, y, 13.0, false, INNER - 17.0, SOFT)
            }
            Block::Rule => {
                self.fill(LEFT, y, INNER, 1.0, LINE);
                1.0
            }
            Block::Bar(part) => {
                self.items.push((Rect::new(LEFT, y, INNER, 6.0), Draw::Bar(*part)));
                6.0
            }
            Block::Field(act, pick, name, value) => {
                let top = y + 4.0 + self.label(c, name, LEFT, y, 13.0, false, INNER, 0xb4b4b4);
                let field = Rect::new(LEFT, top, INNER - 40.0, 31.0);
                self.items.push((field, Draw::Field(*act)));
                self.wanted.push(Wanted { id: *act as u16, class: Class::Edit, at: Rect::new(field.x + 7.0, top + 6.0, field.w - 14.0, 19.0), text: value.clone(), enabled: true, on: false });
                let button = Button { act: *pick, text: format!("{name}…"), look: Look::Plain, icon: Some(Icon::Folder), enabled: true };
                let at = Rect::new(field.x + field.w + 6.0, top, 34.0, 31.0);
                self.push(button, at);
                top + 31.0 - y
            }
            Block::Tick(act, t, on) => {
                let height = self.text(c, t, LEFT + 25.0, y, 13.0, false, INNER - 25.0, 0xd6d6d6);
                self.mark(*act, Class::Check, t.clone(), y, height, *on);
                height
            }
            Block::Choice(act, name, about, on) => {
                let first = self.text(c, name, LEFT + 25.0, y, 13.0, true, INNER - 25.0, TEXT);
                let height = first + self.text(c, about, LEFT + 25.0, y + first, 13.0, false, INNER - 25.0, 0xb0b0b0);
                self.mark(*act, Class::Radio, format!("{name}. {about}"), y, height, *on);
                height
            }
        }
    }

    fn mark(&mut self, act: Act, class: Class, text: String, y: f32, height: f32, on: bool) {
        self.items.push((Rect::new(LEFT, y + 1.5, 16.0, 16.0), Draw::Mark(act, class == Class::Radio, on)));
        self.wanted.push(Wanted { id: act as u16, class, at: Rect::new(LEFT - 3.0, y - 1.0, INNER + 6.0, height + 2.0), text, enabled: true, on });
    }

    fn push(&mut self, button: Button, at: Rect) {
        self.wanted.push(Wanted { id: button.act as u16, class: Class::Push, at, text: button.text.clone(), enabled: button.enabled, on: button.look == Look::Main });
        self.items.push((at, Draw::Button(button)));
    }

    /// Gives the width; `to_left`: x is the right end.
    fn button(&mut self, c: &Canvas, button: Button, x: f32, y: f32, to_left: bool) -> f32 {
        let text = c.lay(&button.text, 13.0, false, 400.0).width.ceil();
        let (width, height) = match (button.look, button.icon) {
            (Look::Bar, Some(_)) => (32.0, 29.0),
            (Look::Bar, None) => (text + 18.0, 29.0),
            (look, icon) => (text + if matches!(look, Look::Main | Look::Kill) { 32.0 } else { 26.0 } + if icon.is_some() { 23.0 } else { 0.0 }, 33.0),
        };
        self.push(button, Rect::new(if to_left { x - width } else { x }, y, width, height));
        width
    }

    pub fn draw(&self, c: &Canvas, part: Rect, live: Live, sky: &Sky) {
        for (at, what) in &self.items {
            if at.x >= part.x + part.w || part.x >= at.x + at.w || at.y >= part.y + part.h || part.y >= at.y + at.h {
                continue;
            }
            match what {
                Draw::Fill(colour) => c.fill(*at, *colour),
                Draw::Text(text, colour) => c.text(text, at.x, at.y, *colour),
                Draw::Icon(icon, colour) => c.icon(*icon, at.x, at.y, at.w, *colour),
                Draw::Logo => c.logo(at.x, at.y, at.w),
                Draw::Dot(colour) => c.dot(at.x + at.w / 2.0, at.y + at.h / 2.0, at.w / 2.0, *colour, 1.0),
                Draw::Bar(done) => {
                    c.round(*at, 3.0, 0x3a3b3f);
                    if *done > 0.0 {
                        c.round(Rect { w: (at.w * done).max(6.0), ..*at }, 3.0, BLUE);
                    }
                }
                Draw::Field(act) => {
                    c.round(*at, 5.0, FIELD);
                    if live.focus == *act as u16 {
                        c.frame(*at, 5.0, 1.0, BLUE);
                    }
                }
                Draw::Mark(act, round, on) => mark(c, *at, *round, *on, live, *act as u16),
                Draw::Button(b) => button(c, *at, b, live),
                Draw::Map(map) => sky.draw(c, *at, *map),
            }
        }
    }
}

fn mark(c: &Canvas, at: Rect, round: bool, on: bool, live: Live, id: u16) {
    let radius = if round { 8.0 } else { 3.0 };
    let edge = if live.hover == id { 0xb0b0b0 } else { 0x8a8a8a };
    match (on, round) {
        (false, _) => { c.round(at, radius, 0x2b2b2b); c.frame(at, radius, 1.0, edge) }
        (true, true) => { c.round(at, radius, 0x2b2b2b); c.frame(at, radius, 1.5, BLUE); c.dot(at.x + 8.0, at.y + 8.0, 4.5, BLUE, 1.0) }
        (true, false) => { c.round(at, radius, BLUE); c.icon(Icon::Tick, at.x, at.y, 16.0, WHITE) }
    }
    if live.keys && live.focus == id {
        c.frame(Rect::new(at.x - 3.0, at.y - 3.0, 22.0, 22.0), radius + 3.0, 2.0, 0xb7d3f6);
    }
}

fn button(c: &Canvas, at: Rect, b: &Button, live: Live) {
    let id = b.act as u16;
    let over = b.enabled && live.hover == id;
    let square = b.look == Look::Plain && b.icon == Some(Icon::Folder);
    let (back, ink) = match (b.look, b.enabled) {
        (Look::Main, false) => (Some(0x263a52), 0x6d7d90),
        (_, false) => (None, DIM),
        (Look::Main, _) => (Some(if over { 0x4a93ec } else { BLUE }), WHITE),
        (Look::Kill, _) => (Some(if over { 0xbb4646 } else { 0xa83a3a }), WHITE),
        (Look::Red, _) => (over.then_some(0x4a2c2c), RED),
        (Look::Bar, _) => (over.then_some(0x454545), if over { TEXT } else { MUTED }),
        (Look::Plain, _) if square => (Some(if over { 0x454545 } else { 0x3a3a3a }), 0xdcdcdc),
        (Look::Plain, _) => (over.then_some(HOVER), 0xdcdcdc),
    };
    if let Some(back) = back {
        c.round(at, if b.look == Look::Bar { 5.0 } else { 6.0 }, back);
    }
    let down = if over && live.pressed == id { 1.0 } else { 0.0 }; // the button gives a little under the finger
    let (size, only) = match b.look { Look::Bar => (14.0, b.icon.is_some()), _ => (16.0, square) };
    let middle = at.y + at.h / 2.0 + down;
    if only {
        c.icon(b.icon.unwrap(), at.x + (at.w - size) / 2.0, middle - size / 2.0, size, ink);
    } else {
        let text = c.lay(&b.text, 13.0, false, 400.0);
        let mut x = at.x + (at.w - text.width - if b.icon.is_some() { 23.0 } else { 0.0 }) / 2.0;
        if let Some(icon) = b.icon {
            c.icon(icon, x, middle - size / 2.0, size, ink);
            x += 23.0;
        }
        c.text(&text, x, middle - text.height / 2.0, ink);
    }
    if live.keys && live.focus == id {
        c.frame(at, 6.0, 2.0, 0xb7d3f6);
    }
}

// --- the map of files -----------------------------------------------------------------------------

/// One star for every file: larger files are larger and brighter, most of them gather in the Milky Way.
#[derive(Default)]
pub struct Sky {
    stars: Vec<Star>,
}
struct Star {
    size: f32, // class 0 to 9
    changes: bool,
    u: f32,
    v: f32,
    z: f32,
}

impl Sky {
    pub fn new(release: &Release, needed: &[usize]) -> Sky {
        let needed: HashSet<usize> = needed.iter().copied().collect();
        let mut seed = 20261231u32; // mulberry32, so the sky is always the same
        let mut next = || {
            seed = seed.wrapping_add(0x6D2B_79F5);
            let mut x = (seed ^ seed >> 15).wrapping_mul(1 | seed);
            x = x.wrapping_add((x ^ x >> 7).wrapping_mul(61 | x)) ^ x;
            (x ^ x >> 14) as f32 / 4_294_967_296.0
        };
        let stars = release.files.iter().enumerate().map(|(i, file)| Star {
            size: ((((file.size + 1) as f32).log2() - 6.0) / 1.9).round().clamp(0.0, 9.0),
            changes: needed.contains(&i), u: next(), v: next(), z: next(),
        }).collect();
        Sky { stars }
    }

    fn draw(&self, c: &Canvas, at: Rect, map: Map) {
        let (w, h) = (at.w, at.h);
        let mut bright = vec![];
        for s in &self.stars {
            let (u, v, z) = (s.u, s.v, s.z);
            let (mut x, mut y) = if z < 0.62 {
                let o = (-2.0 * (1.0 - v * 0.9999).ln()).sqrt() * (6.2832 * z * 17.3).cos() * 0.085 * w;
                ((u * 1.3 - 0.15) * w + o * 0.8, h * (1.08 - u * 1.16) + o * 0.9)
            } else {
                (u * w, v * h)
            };
            if x < 4.0 || x > w - 4.0 || y < 4.0 || y > h - 4.0 { // every file stays in sight
                (x, y) = (4.0 + v * (w - 8.0), 4.0 + (u * 9.7 + z).fract() * (h - 8.0));
            }
            let (x, y, radius, light, turn) = (at.x + x, at.y + y, 0.38 + 0.13 * s.size, 0.2 + 0.075 * s.size, (z * 7.31 + u).fract());
            let (white, empty) = (0xcfdcf0, 0x59616d);
            match map {
                Map::Empty(part) if turn >= part => c.dot(x, y, radius, empty, light * 0.42),
                Map::Gone(part) if turn < part => c.dot(x, y, radius, empty, light * 0.22),
                Map::Changing(part) if s.changes => bright.push((x, y, radius.max(1.5), if turn < part || part >= 1.0 { NEW } else { AMBER })),
                Map::Changing(_) => c.dot(x, y, radius, 0x9aa6b8, light * 0.55),
                _ => c.dot(x, y, radius, white, light.min(1.0)),
            }
        }
        for (x, y, radius, colour) in bright {
            c.dot(x, y, radius, colour, 1.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::samples;

    #[test]
    fn no_text_is_cut_and_nothing_overlaps() {
        let canvas = Canvas::new();
        let mut bad = vec![];
        for (name, mut state) in samples::all() {
            for bulgarian in [true, false] {
                state.bulgarian = bulgarian;
                let page = Page::lay(&canvas, &state);
                if !page.fits {
                    bad.push((name, bulgarian));
                }
                let pressed: Vec<&Wanted> = page.wanted.iter().filter(|w| w.class != Class::Label).collect();
                for (i, a) in pressed.iter().enumerate() {
                    assert!(!a.text.is_empty(), "{name}: a control without a name");
                    assert!(pressed[i + 1..].iter().all(|b| b.id != a.id), "{name}: two controls with the number of {a:?}"); // the window knows them by it
                    for b in &pressed[i + 1..] {
                        let apart = a.at.x + a.at.w <= b.at.x || b.at.x + b.at.w <= a.at.x || a.at.y + a.at.h <= b.at.y || b.at.y + b.at.h <= a.at.y;
                        assert!(apart, "{name}: {a:?} over {b:?}");
                    }
                }
            }
        }
        assert!(bad.is_empty(), "{bad:?}");
    }
}
