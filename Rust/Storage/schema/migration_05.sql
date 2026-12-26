
CREATE TABLE IF NOT EXISTS plan_journal(id TEXT PRIMARY KEY, plan TEXT NOT NULL, night TEXT NOT NULL,
    document TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS journal_by_plan ON plan_journal(plan,night DESC,updated DESC);
CREATE TABLE IF NOT EXISTS plan_reminders(plan TEXT NOT NULL, task TEXT NOT NULL, moment TEXT NOT NULL,
    PRIMARY KEY(plan,task), FOREIGN KEY(plan) REFERENCES plans(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS reminders_due ON plan_reminders(moment);
CREATE TABLE IF NOT EXISTS plan_order(plan TEXT PRIMARY KEY REFERENCES plans(id) ON DELETE CASCADE, position INTEGER NOT NULL);
