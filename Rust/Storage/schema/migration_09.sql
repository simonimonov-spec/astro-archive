
CREATE TABLE project_transfers(id TEXT PRIMARY KEY, direction TEXT NOT NULL, path TEXT NOT NULL,
    request TEXT NOT NULL, publication TEXT, UNIQUE(direction,path));
CREATE TABLE project_transfer_parts(transfer TEXT NOT NULL REFERENCES project_transfers(id) ON DELETE CASCADE,
    part INTEGER NOT NULL, document TEXT NOT NULL, PRIMARY KEY(transfer,part));
