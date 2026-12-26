
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, document TEXT NOT NULL, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS plan_groups(id TEXT PRIMARY KEY, plan TEXT NOT NULL, document TEXT NOT NULL, position INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS plan_groups_plan ON plan_groups(plan,position);
CREATE TABLE IF NOT EXISTS plan_items(id TEXT PRIMARY KEY, plan TEXT NOT NULL, grp TEXT, kind TEXT NOT NULL, ref TEXT NOT NULL, added REAL, UNIQUE(plan,grp,kind,ref));
CREATE INDEX IF NOT EXISTS plan_items_plan ON plan_items(plan,grp);
CREATE INDEX IF NOT EXISTS plan_items_ref ON plan_items(ref);
CREATE INDEX IF NOT EXISTS plan_items_membership ON plan_items(plan,kind,ref);
CREATE TABLE IF NOT EXISTS plan_snapshot(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS plan_exclusions(
 plan TEXT NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
 PRIMARY KEY(plan,grp,kind,ref)) WITHOUT ROWID;
