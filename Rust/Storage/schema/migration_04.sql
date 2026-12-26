
CREATE TABLE IF NOT EXISTS tool_history(id TEXT PRIMARY KEY, tool TEXT NOT NULL, name TEXT NOT NULL, files TEXT NOT NULL,
 state TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0, time REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tool_history_time ON tool_history(saved,time);
