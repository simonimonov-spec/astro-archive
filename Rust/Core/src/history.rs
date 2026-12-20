//! Курсор на историята. Python пази действията и прилага новото състояние
//! само след успешно изпълнение или зареждане на папката.
#[repr(C)]
#[derive(Clone, Copy, Default, PartialEq, Debug)]
pub struct Cursor {
    pub position: u32,
    pub length: u32,
}

impl Cursor {
    /// Нулева стъпка добавя запис и отрязва разклонението напред.
    /// При навигация първият запис е началната папка и остава избран.
    pub fn next(self, delta: i32, limit: u32, folders: bool) -> Self {
        if limit == 0 || self.position > self.length || self.length > limit {
            return self;
        }
        if delta == 0 {
            let end = self.position.saturating_add(1).min(limit);
            return Self { position: end, length: end };
        }
        let Some(position) = self.position.checked_add_signed(delta) else { return self };
        if position < u32::from(folders) || position > self.length {
            return self;
        }
        Self { position, ..self }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn branch_discards_redo_and_limit_evicts_oldest() {
        let mut c = Cursor::default();
        for _ in 0..21 { c = c.next(0, 20, false); }
        assert_eq!(c, Cursor { position: 20, length: 20 });
        let back = c.next(-12, 20, false);
        assert_eq!(back.next(12, 20, false), c);
        let branch = back.next(0, 20, false);
        assert_eq!(branch, Cursor { position: 9, length: 9 });
        assert_eq!(branch.next(1, 20, false), branch);
    }

    #[test]
    fn folders_keep_current_and_actions_can_undo_all() {
        let c = Cursor { position: 1, length: 2 };
        assert_eq!(c.next(-1, 20, true), c);
        assert_eq!(c.next(-1, 20, false).position, 0);
        assert_eq!(c.next(1, 20, true).position, 2);
        assert_eq!(c.next(i32::MIN, 20, false), c);
        assert_eq!(c.next(0, 0, false), c);
    }
}
