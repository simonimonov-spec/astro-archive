//! Един поток за всяка отворена сесия. Големите данни за Qt остават в Python.
use serde_json::{Value, json};
use std::collections::VecDeque;

const LIMIT: usize = 200;
const MERGE_MS: u64 = 10_000;

#[derive(Default)]
pub(crate) struct Events {
    sequence: u64,
    notices: VecDeque<Value>,
}

fn message(event: &Value) -> Option<(&'static str, &'static str, String)> {
    let text = |key: &str| event[key].as_str().unwrap_or("").trim().chars().take(512).collect();
    let count = |key: &str| event[key].as_u64().unwrap_or(0);
    Some(match event["name"].as_str()? {
        "action.problem" => ("error", "Грешка при изпълнение", text("message")),
        "viewer.problem" => ("error", "Кадърът не се отвори", text("error")),
        "python.task.finished" if event["tier"] == "important" =>
            ("success", "Задачата приключи", text("title")),
        "source.detected" => ("info", "Открит е нов източник", "Прегледай наличните кадри.".into()),
        "source.watch.ready" => ("info", "Нови файлове за внос", "Провери наблюдаваната папка.".into()),
        "source.imported" => (
            if count("errors") > 0 { "warning" } else { "success" },
            "Вносът приключи",
            format!("Внесени: {} · Дубликати: {} · Грешки: {}",
                count("imported"), count("duplicates"), count("errors")),
        ),
        "plans.notify" => (match event["kind"].as_str() {
            Some("error" | "failure") => "error",
            Some("question" | "warning") => "warning",
            _ => "info",
        }, "Наблюдателен план", text("text")),
        _ => return None,
    })
}

impl Events {
    pub(crate) fn emit(&mut self, input: &[u8], now: u64) -> u64 {
        self.sequence += 1;
        if input.is_empty() { return self.sequence; }
        let Ok(event) = serde_json::from_slice::<Value>(input) else { return self.sequence };
        let Some((level, title, body)) = message(&event) else { return self.sequence };
        let mut count = 1;
        // Сливаме само съседни непрочетени съобщения от един и същ източник.
        if let Some(last) = self.notices.back()
            && last["read"] == false && last["name"] == event["name"]
            && last["key"] == event["key"] && last["body"] == body
            && last["level"] == level
            && now.abs_diff(last["time"].as_u64().unwrap_or(0)) <= MERGE_MS
        {
            count += last["count"].as_u64().unwrap_or(0);
            self.notices.pop_back();
        }
        if self.notices.len() == LIMIT { self.notices.pop_front(); }
        self.notices.push_back(json!({
            "id":self.sequence, "time":now, "name":event["name"], "key":event["key"],
            "level":level, "title":title, "body":body, "count":count, "read":false
        }));
        self.sequence
    }

    pub(crate) fn snapshot(&self) -> Result<Vec<u8>, i64> {
        serde_json::to_vec(&self.notices).map_err(|_| -1)
    }

    // Ново известие, пристигнало след показването на списъка, остава непрочетено.
    pub(crate) fn acknowledge(&mut self, through: u64, clear: bool) {
        if clear {
            self.notices.retain(|n| n["id"].as_u64().unwrap_or(0) > through);
        } else {
            for n in &mut self.notices {
                if n["id"].as_u64().unwrap_or(0) <= through { n["read"] = true.into(); }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const ERROR: &[u8] = br#"{"name":"action.problem","message":"disk"}"#;

    #[test]
    fn merge_and_acknowledge_only_visible_items() {
        let mut e = Events::default();
        assert_eq!(e.emit(b"", 0), 1);
        let first = e.emit(ERROR, 10);
        let second = e.emit(ERROR, 10 + MERGE_MS);
        e.acknowledge(first, true);
        assert_eq!(e.notices[0]["count"], 2);
        e.acknowledge(second, false);
        e.emit(ERROR, 11 + MERGE_MS);
        assert_eq!(e.notices.len(), 2);
        assert_eq!(e.notices[1]["read"], false);
        e.emit(ERROR, 12 + MERGE_MS * 2);
        assert_eq!(e.notices.len(), 3);
    }

    #[test]
    fn progress_is_silent_and_history_bounded() {
        let mut e = Events::default();
        e.emit(br#"{"name":"activity.changed"}"#, 0);
        e.emit(br#"{"name":"python.task.finished","tier":"ambient"}"#, 0);
        assert!(e.notices.is_empty());
        for i in 0..=LIMIT { e.emit(ERROR, i as u64 * (MERGE_MS + 1)); }
        assert_eq!(e.notices.len(), LIMIT);
        assert_eq!(e.notices[0]["id"], 4);
    }
}
