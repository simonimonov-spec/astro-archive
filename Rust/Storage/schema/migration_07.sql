
CREATE TABLE project_links(plan TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    source TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
    sha256 TEXT NOT NULL, PRIMARY KEY(plan,source,ref));
CREATE TABLE bin_project_links AS SELECT '' AS entry,t.* FROM project_links t WHERE 0;
CREATE INDEX bin_project_links_entry ON bin_project_links(entry);
CREATE INDEX IF NOT EXISTS project_file_size ON files(size) WHERE deleted=0;
CREATE INDEX IF NOT EXISTS project_asset_size ON assets(size) WHERE deleted=0;
