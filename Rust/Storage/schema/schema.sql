
CREATE TABLE IF NOT EXISTS interrupted_tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0,
 UNIQUE(archive,relative));
CREATE INDEX IF NOT EXISTS file_archive ON files(archive,deleted,relative);
CREATE INDEX IF NOT EXISTS file_fingerprint ON files(fingerprint);
CREATE INDEX IF NOT EXISTS file_size ON files(archive,deleted,size,fingerprint);
CREATE TABLE IF NOT EXISTS prefixes(file TEXT PRIMARY KEY,size INTEGER,mtime INTEGER,value TEXT);
CREATE INDEX IF NOT EXISTS file_added ON files(archive,added);
CREATE TABLE IF NOT EXISTS measurements(file TEXT, signature TEXT, result TEXT, PRIMARY KEY(file,signature));
CREATE TABLE IF NOT EXISTS decisions(file TEXT PRIMARY KEY, decision TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS trash(id TEXT PRIMARY KEY, manifest TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, created REAL, document TEXT);
CREATE TABLE IF NOT EXISTS archive_index(archive TEXT PRIMARY KEY, document TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS archive_revision(archive TEXT PRIMARY KEY, revision INTEGER DEFAULT 0);
CREATE TRIGGER IF NOT EXISTS archive_insert AFTER INSERT ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER IF NOT EXISTS archive_update AFTER UPDATE ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER IF NOT EXISTS archive_delete AFTER DELETE ON files BEGIN
 INSERT INTO archive_revision VALUES(old.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
