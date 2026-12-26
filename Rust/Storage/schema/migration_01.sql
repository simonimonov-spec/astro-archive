
ALTER TABLE files ADD COLUMN c_object TEXT GENERATED ALWAYS AS (json_extract(meta,'$.object')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_telescope TEXT GENERATED ALWAYS AS (json_extract(meta,'$.telescope')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_night TEXT GENERATED ALWAYS AS (json_extract(meta,'$.night')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.kind')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_filter TEXT GENERATED ALWAYS AS (json_extract(meta,'$.filter')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_exposure REAL GENERATED ALWAYS AS (json_extract(meta,'$.exposure')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_observed TEXT GENERATED ALWAYS AS (json_extract(meta,'$.observed')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_tag_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.kind')) VIRTUAL;
ALTER TABLE files ADD COLUMN c_tag_type TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.type')) VIRTUAL;
CREATE INDEX IF NOT EXISTS files_c_object ON files(archive,deleted,c_object,c_night);
CREATE INDEX IF NOT EXISTS files_c_telescope ON files(archive,deleted,c_telescope,c_filter);
CREATE INDEX IF NOT EXISTS files_c_night ON files(archive,deleted,c_night);
CREATE INDEX IF NOT EXISTS files_c_kind ON files(archive,deleted,c_kind);
CREATE INDEX IF NOT EXISTS files_c_tag ON files(archive,deleted,c_tag_kind,c_tag_type);
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL, category TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0, UNIQUE(archive,relative));
CREATE INDEX IF NOT EXISTS assets_category ON assets(archive,deleted,category);
CREATE INDEX IF NOT EXISTS assets_object ON assets(deleted,json_extract(meta,'$.object'));
CREATE INDEX IF NOT EXISTS assets_fingerprint ON assets(fingerprint);
CREATE TABLE IF NOT EXISTS file_fields(file TEXT NOT NULL, key TEXT NOT NULL, value_text TEXT, value_num REAL, PRIMARY KEY(file,key));
CREATE INDEX IF NOT EXISTS file_fields_text ON file_fields(key,value_text);
CREATE INDEX IF NOT EXISTS file_fields_num ON file_fields(key,value_num);
CREATE VIRTUAL TABLE IF NOT EXISTS file_search USING fts5(file UNINDEXED, source UNINDEXED, text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, kind TEXT NOT NULL, path TEXT NOT NULL, label TEXT, options TEXT NOT NULL DEFAULT '{}', last_seen REAL);
CREATE TABLE IF NOT EXISTS source_imports(id TEXT PRIMARY KEY, source TEXT, file TEXT, original_path TEXT NOT NULL, signature TEXT NOT NULL, imported REAL, cleaned REAL);
CREATE INDEX IF NOT EXISTS source_imports_path ON source_imports(original_path);
CREATE TABLE IF NOT EXISTS views(id TEXT PRIMARY KEY, document TEXT NOT NULL);

CREATE TRIGGER IF NOT EXISTS files_search_insert AFTER INSERT ON files WHEN new.deleted=0 BEGIN
 INSERT INTO file_search(file,source,text) VALUES(new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ')); END;
CREATE TRIGGER IF NOT EXISTS files_search_update AFTER UPDATE OF meta,relative,deleted ON files BEGIN
 DELETE FROM file_search WHERE file=old.id;
 INSERT INTO file_search(file,source,text) SELECT new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') WHERE new.deleted=0; END;
CREATE TRIGGER IF NOT EXISTS files_search_delete AFTER DELETE ON files BEGIN
 DELETE FROM file_search WHERE file=old.id; END;

CREATE TRIGGER IF NOT EXISTS assets_search_insert AFTER INSERT ON assets WHEN new.deleted=0 BEGIN
 INSERT INTO file_search(file,source,text) VALUES(new.id,'assets',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ')); END;
CREATE TRIGGER IF NOT EXISTS assets_search_update AFTER UPDATE OF meta,relative,deleted ON assets BEGIN
 DELETE FROM file_search WHERE file=old.id;
 INSERT INTO file_search(file,source,text) SELECT new.id,'assets',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') WHERE new.deleted=0; END;
CREATE TRIGGER IF NOT EXISTS assets_search_delete AFTER DELETE ON assets BEGIN
 DELETE FROM file_search WHERE file=old.id; END;

INSERT INTO file_search(file,source,text) SELECT new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') FROM files AS new WHERE new.deleted=0;
