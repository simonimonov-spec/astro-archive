
CREATE TABLE IF NOT EXISTS file_search_pending(source TEXT NOT NULL, file TEXT NOT NULL, PRIMARY KEY(source,file)) WITHOUT ROWID;
DROP TRIGGER IF EXISTS files_search_insert;DROP TRIGGER IF EXISTS files_search_update;DROP TRIGGER IF EXISTS files_search_delete;
DROP TRIGGER IF EXISTS assets_search_insert;DROP TRIGGER IF EXISTS assets_search_update;DROP TRIGGER IF EXISTS assets_search_delete;

CREATE TRIGGER files_search_insert AFTER INSERT ON files BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('files',new.id); END;
CREATE TRIGGER files_search_update AFTER UPDATE OF meta,relative,deleted ON files BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('files',new.id); END;
CREATE TRIGGER files_search_delete AFTER DELETE ON files BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('files',old.id); END;

CREATE TRIGGER assets_search_insert AFTER INSERT ON assets BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('assets',new.id); END;
CREATE TRIGGER assets_search_update AFTER UPDATE OF meta,relative,deleted ON assets BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('assets',new.id); END;
CREATE TRIGGER assets_search_delete AFTER DELETE ON assets BEGIN INSERT OR IGNORE INTO file_search_pending VALUES('assets',old.id); END;

DELETE FROM file_search;DELETE FROM file_search_key;
INSERT INTO file_search(rowid,file,source,text) SELECT new.rowid*2,new.id,'files',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') FROM files AS new WHERE new.deleted=0 ORDER BY new.rowid;INSERT OR REPLACE INTO file_search_key SELECT 'files',new.id,new.rowid*2 FROM files AS new WHERE new.deleted=0;INSERT INTO file_search(rowid,file,source,text) SELECT new.rowid*2+1,new.id,'assets',ifnull(json_extract(new.meta,'$.object'),'')||' '||ifnull(json_extract(new.meta,'$.telescope'),'')||' '||ifnull(json_extract(new.meta,'$.filter'),'')||' '||ifnull(json_extract(new.meta,'$.night'),'')||' '||ifnull(json_extract(new.meta,'$.kind'),'')||' '||ifnull(json_extract(new.meta,'$.category'),'')||' '||ifnull(json_extract(new.meta,'$.sensor'),'')||' '||ifnull(json_extract(new.meta,'$.notes'),'')||' '||ifnull(json_extract(new.meta,'$.software'),'')||' '||ifnull(json_extract(new.meta,'$.tag.label'),'')||' '||replace(replace(new.relative,'/',' '),'_',' ') FROM assets AS new WHERE new.deleted=0 ORDER BY new.rowid;INSERT OR REPLACE INTO file_search_key SELECT 'assets',new.id,new.rowid*2+1 FROM assets AS new WHERE new.deleted=0;
