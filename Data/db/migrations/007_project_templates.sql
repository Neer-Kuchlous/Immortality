-- Project template identities and explicitly created workspaces.
CREATE TABLE templates (
    template_id TEXT PRIMARY KEY NOT NULL CHECK (length(template_id)=36 AND template_id=lower(template_id)
        AND substr(template_id,9,1)='-' AND substr(template_id,14,1)='-'
        AND substr(template_id,19,1)='-' AND substr(template_id,24,1)='-'
        AND length(replace(template_id,'-',''))=32
        AND replace(template_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    name TEXT NOT NULL CHECK(length(trim(name))>0)
);
CREATE TRIGGER templates_log_insert AFTER INSERT ON "templates"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('templates', 'INSERT', json_object('template_id', NEW."template_id", 'name', NEW."name"));
END;
CREATE TRIGGER templates_log_delete AFTER DELETE ON "templates"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('templates', 'DELETE', json_object('template_id', OLD."template_id", 'name', OLD."name"));
END;
CREATE TRIGGER templates_no_update BEFORE UPDATE ON "templates"
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;
CREATE TRIGGER templates_no_replace BEFORE INSERT ON "templates"
WHEN EXISTS (SELECT 1 FROM "templates" WHERE template_id=NEW.template_id)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;
ALTER TABLE projects ADD COLUMN template_id TEXT REFERENCES templates(template_id) ON DELETE RESTRICT;
-- Required on every new/reinserted project; legacy rows are migrated transactionally.
CREATE TRIGGER projects_require_template BEFORE INSERT ON projects
WHEN NEW.template_id IS NULL
BEGIN SELECT RAISE(ABORT, 'A project template is required'); END;
DROP TRIGGER projects_log_insert;
DROP TRIGGER projects_log_delete;
CREATE TRIGGER projects_log_insert AFTER INSERT ON "projects"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('projects', 'INSERT', json_object('project_id', NEW."project_id", 'name', NEW."name", 'table_name', NEW."table_name", 'schema_json', NEW."schema_json", 'view_kind', NEW."view_kind", 'template_id', NEW."template_id"));
END;
CREATE TRIGGER projects_log_delete AFTER DELETE ON "projects"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('projects', 'DELETE', json_object('project_id', OLD."project_id", 'name', OLD."name", 'table_name', OLD."table_name", 'schema_json', OLD."schema_json", 'view_kind', OLD."view_kind", 'template_id', OLD."template_id"));
END;

CREATE TABLE workspaces (
    workspace_id TEXT PRIMARY KEY NOT NULL CHECK (length(workspace_id)=36 AND workspace_id=lower(workspace_id)
        AND substr(workspace_id,9,1)='-' AND substr(workspace_id,14,1)='-'
        AND substr(workspace_id,19,1)='-' AND substr(workspace_id,24,1)='-'
        AND length(replace(workspace_id,'-',''))=32
        AND replace(workspace_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    project_id TEXT NOT NULL UNIQUE REFERENCES projects(project_id) ON DELETE RESTRICT,
    directory TEXT NOT NULL UNIQUE CHECK(directory='Workspace' OR directory='Workspace/'||project_id)
);
CREATE TRIGGER workspaces_log_insert AFTER INSERT ON "workspaces"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('workspaces', 'INSERT', json_object('workspace_id', NEW."workspace_id", 'project_id', NEW."project_id", 'directory', NEW."directory"));
END;
CREATE TRIGGER workspaces_log_delete AFTER DELETE ON "workspaces"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('workspaces', 'DELETE', json_object('workspace_id', OLD."workspace_id", 'project_id', OLD."project_id", 'directory', OLD."directory"));
END;
CREATE TRIGGER workspaces_no_update BEFORE UPDATE ON "workspaces"
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;
CREATE TRIGGER workspaces_no_replace BEFORE INSERT ON "workspaces"
WHEN EXISTS (SELECT 1 FROM "workspaces" WHERE workspace_id=NEW.workspace_id OR project_id=NEW.project_id OR directory=NEW.directory)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;
PRAGMA user_version=7;
