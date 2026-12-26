
CREATE INDEX IF NOT EXISTS files_active_object ON files(c_object) WHERE deleted=0;
