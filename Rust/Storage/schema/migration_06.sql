
-- Catalogues that ran step 2 before these two tables were added to it.
CREATE TABLE IF NOT EXISTS plan_snapshot(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_exclusions(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_trash(entry TEXT PRIMARY KEY,plan TEXT NOT NULL,grp TEXT NOT NULL,
    title TEXT NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS file_locks(ref TEXT PRIMARY KEY);

CREATE TABLE IF NOT EXISTS bin_plans AS SELECT '' AS entry,t.* FROM plans t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plans_entry ON bin_plans(entry);

CREATE TABLE IF NOT EXISTS bin_plan_groups AS SELECT '' AS entry,t.* FROM plan_groups t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_groups_entry ON bin_plan_groups(entry);

CREATE TABLE IF NOT EXISTS bin_plan_items AS SELECT '' AS entry,t.* FROM plan_items t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_items_entry ON bin_plan_items(entry);

CREATE TABLE IF NOT EXISTS bin_plan_exclusions AS SELECT '' AS entry,t.* FROM plan_exclusions t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_exclusions_entry ON bin_plan_exclusions(entry);

CREATE TABLE IF NOT EXISTS bin_plan_snapshot AS SELECT '' AS entry,t.* FROM plan_snapshot t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_snapshot_entry ON bin_plan_snapshot(entry);

CREATE TABLE IF NOT EXISTS bin_plan_journal AS SELECT '' AS entry,t.* FROM plan_journal t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_journal_entry ON bin_plan_journal(entry);

CREATE TABLE IF NOT EXISTS bin_plan_reminders AS SELECT '' AS entry,t.* FROM plan_reminders t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_reminders_entry ON bin_plan_reminders(entry);

CREATE TABLE IF NOT EXISTS bin_plan_order AS SELECT '' AS entry,t.* FROM plan_order t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_order_entry ON bin_plan_order(entry);

CREATE TABLE IF NOT EXISTS bin_plan_automation AS SELECT '' AS entry,t.* FROM plan_automation t WHERE 0;
CREATE INDEX IF NOT EXISTS bin_plan_automation_entry ON bin_plan_automation(entry);
