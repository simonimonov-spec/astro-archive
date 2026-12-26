
CREATE TABLE files_stored(id TEXT PRIMARY KEY, archive TEXT NOT NULL, relative TEXT NOT NULL,
 size INTEGER, mtime INTEGER, added REAL, fingerprint TEXT, meta TEXT NOT NULL, deleted INTEGER DEFAULT 0,
 c_object TEXT GENERATED ALWAYS AS (json_extract(meta,'$.object')) STORED,
 c_telescope TEXT GENERATED ALWAYS AS (json_extract(meta,'$.telescope')) STORED,
 c_night TEXT GENERATED ALWAYS AS (json_extract(meta,'$.night')) STORED,
 c_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.kind')) STORED,
 c_filter TEXT GENERATED ALWAYS AS (json_extract(meta,'$.filter')) STORED,
 c_exposure REAL GENERATED ALWAYS AS (json_extract(meta,'$.exposure')) STORED,
 c_observed TEXT GENERATED ALWAYS AS (json_extract(meta,'$.observed')) STORED,
 c_tag_kind TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.kind')) STORED,
 c_tag_type TEXT GENERATED ALWAYS AS (json_extract(meta,'$.tag.type')) STORED,
 c_name TEXT GENERATED ALWAYS AS (replace(relative, rtrim(relative, replace(relative, '/', '')), '')) STORED,
 UNIQUE(archive,relative));
INSERT INTO files_stored(rowid,id,archive,relative,size,mtime,added,fingerprint,meta,deleted)
 SELECT rowid,id,archive,relative,size,mtime,added,fingerprint,meta,deleted FROM files;
DROP TABLE files;
ALTER TABLE files_stored RENAME TO files;
CREATE INDEX file_archive ON files(archive,deleted,relative);
CREATE INDEX file_fingerprint ON files(fingerprint);
CREATE INDEX file_size ON files(archive,deleted,size,fingerprint);
CREATE INDEX file_added ON files(archive,added);
CREATE INDEX files_c_object ON files(archive,deleted,c_object,c_night);
CREATE INDEX files_c_telescope ON files(archive,deleted,c_telescope,c_filter);
CREATE INDEX files_c_night ON files(archive,deleted,c_night);
CREATE INDEX files_c_kind ON files(archive,deleted,c_kind);
CREATE INDEX files_c_tag ON files(archive,deleted,c_tag_kind,c_tag_type);
CREATE INDEX project_file_size ON files(size) WHERE deleted=0;
CREATE INDEX files_active_object ON files(c_object) WHERE deleted=0;
CREATE TRIGGER archive_insert AFTER INSERT ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER archive_update AFTER UPDATE ON files BEGIN
 INSERT INTO archive_revision VALUES(new.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;
CREATE TRIGGER archive_delete AFTER DELETE ON files BEGIN
 INSERT INTO archive_revision VALUES(old.archive,1) ON CONFLICT(archive) DO UPDATE SET revision=revision+1; END;

CREATE TRIGGER files_search_insert AFTER INSERT ON files WHEN new.deleted=0 BEGIN INSERT INTO file_search(file,source,text) SELECT new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') WHERE new.deleted=0;INSERT OR REPLACE INTO file_search_key SELECT 'files',new.id,last_insert_rowid() WHERE new.deleted=0; END;
CREATE TRIGGER files_search_update AFTER UPDATE OF meta,relative,deleted ON files BEGIN DELETE FROM file_search WHERE rowid=(SELECT rid FROM file_search_key WHERE source='files' AND file=old.id);DELETE FROM file_search_key WHERE source='files' AND file=old.id; INSERT INTO file_search(file,source,text) SELECT new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') WHERE new.deleted=0;INSERT OR REPLACE INTO file_search_key SELECT 'files',new.id,last_insert_rowid() WHERE new.deleted=0; END;
CREATE TRIGGER files_search_delete AFTER DELETE ON files BEGIN DELETE FROM file_search WHERE rowid=(SELECT rid FROM file_search_key WHERE source='files' AND file=old.id);DELETE FROM file_search_key WHERE source='files' AND file=old.id; END;
