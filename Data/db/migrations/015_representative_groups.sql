-- Representative solution groups (schema 15).
-- Apply transactionally with foreign_keys enabled, after backing up schema 14.
CREATE TABLE representative_groups (
    group_id TEXT PRIMARY KEY NOT NULL COLLATE NOCASE CHECK (
        length(group_id)=36 AND group_id=lower(group_id)
        AND substr(group_id,9,1)='-' AND substr(group_id,14,1)='-'
        AND substr(group_id,19,1)='-' AND substr(group_id,24,1)='-'
        AND length(replace(group_id,'-',''))=32
        AND replace(group_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    rep_sol_id TEXT COLLATE NOCASE REFERENCES solutions(solution_id) ON DELETE RESTRICT,
    "primary" TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid("primary") THEN json_type("primary")='array' ELSE 0 END),
    secondary TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(secondary) THEN json_type(secondary)='array' ELSE 0 END),
    tertiary TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(tertiary) THEN json_type(tertiary)='array' ELSE 0 END)
);

CREATE INDEX representative_groups_by_solution ON representative_groups(rep_sol_id);

CREATE TABLE representative_group_members (
    group_id TEXT NOT NULL COLLATE NOCASE
        REFERENCES representative_groups(group_id) ON DELETE CASCADE,
    sol_id TEXT NOT NULL COLLATE NOCASE
        REFERENCES raw_solutions(solution_id) ON DELETE RESTRICT,
    PRIMARY KEY(group_id, sol_id)
);

CREATE INDEX representative_group_members_by_solution ON representative_group_members(sol_id);

CREATE TRIGGER representative_groups_log_insert AFTER INSERT ON "representative_groups"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('representative_groups', 'INSERT', json_object('group_id', NEW."group_id", 'rep_sol_id', NEW."rep_sol_id", 'primary', NEW."primary", 'secondary', NEW."secondary", 'tertiary', NEW."tertiary"));
END;
CREATE TRIGGER representative_groups_log_delete AFTER DELETE ON "representative_groups"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('representative_groups', 'DELETE', json_object('group_id', OLD."group_id", 'rep_sol_id', OLD."rep_sol_id", 'primary', OLD."primary", 'secondary', OLD."secondary", 'tertiary', OLD."tertiary"));
END;
CREATE TRIGGER representative_groups_no_update BEFORE UPDATE ON "representative_groups"
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;
CREATE TRIGGER representative_groups_no_replace BEFORE INSERT ON "representative_groups"
WHEN EXISTS (SELECT 1 FROM "representative_groups" WHERE group_id=NEW.group_id)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;

CREATE TRIGGER representative_group_members_log_insert AFTER INSERT ON "representative_group_members"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('representative_group_members', 'INSERT', json_object('group_id', NEW."group_id", 'sol_id', NEW."sol_id"));
END;
CREATE TRIGGER representative_group_members_log_delete AFTER DELETE ON "representative_group_members"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('representative_group_members', 'DELETE', json_object('group_id', OLD."group_id", 'sol_id', OLD."sol_id"));
END;
CREATE TRIGGER representative_group_members_no_update BEFORE UPDATE ON "representative_group_members"
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;
CREATE TRIGGER representative_group_members_no_replace BEFORE INSERT ON "representative_group_members"
WHEN EXISTS (SELECT 1 FROM "representative_group_members" WHERE group_id=NEW.group_id AND sol_id=NEW.sol_id)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;

-- IDs are opaque JSON strings or integers pending curriculum definitions.
CREATE TRIGGER representative_groups_validate_primary BEFORE INSERT ON representative_groups
BEGIN
    SELECT CASE WHEN NOT json_valid(NEW."primary") THEN
        RAISE(ABORT, 'Classification must be valid JSON') END;
    SELECT CASE WHEN json_type(NEW."primary") IS NOT 'array' THEN
        RAISE(ABORT, 'Classification must be an array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."primary") s WHERE CASE WHEN s.type='object' THEN
            coalesce(json_type(s.value,'$.section_id') NOT IN ('text','integer'),1)
            OR json_type(s.value,'$.topics') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each section needs section_id and a topics array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."primary") s, json_each(s.value,'$.topics') t
        WHERE CASE WHEN t.type='object' THEN
            coalesce(json_type(t.value,'$.topic_id') NOT IN ('text','integer'),1)
            OR json_type(t.value,'$.detail_ids') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each topic needs topic_id and a detail_ids array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."primary") s, json_each(s.value,'$.topics') t,
            json_each(t.value,'$.detail_ids') d WHERE d.type NOT IN ('text','integer')
    ) THEN RAISE(ABORT, 'Details must be scalar IDs') END;
END;

-- IDs are opaque JSON strings or integers pending curriculum definitions.
CREATE TRIGGER representative_groups_validate_secondary BEFORE INSERT ON representative_groups
BEGIN
    SELECT CASE WHEN NOT json_valid(NEW."secondary") THEN
        RAISE(ABORT, 'Classification must be valid JSON') END;
    SELECT CASE WHEN json_type(NEW."secondary") IS NOT 'array' THEN
        RAISE(ABORT, 'Classification must be an array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."secondary") s WHERE CASE WHEN s.type='object' THEN
            coalesce(json_type(s.value,'$.section_id') NOT IN ('text','integer'),1)
            OR json_type(s.value,'$.topics') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each section needs section_id and a topics array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."secondary") s, json_each(s.value,'$.topics') t
        WHERE CASE WHEN t.type='object' THEN
            coalesce(json_type(t.value,'$.topic_id') NOT IN ('text','integer'),1)
            OR json_type(t.value,'$.detail_ids') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each topic needs topic_id and a detail_ids array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."secondary") s, json_each(s.value,'$.topics') t,
            json_each(t.value,'$.detail_ids') d WHERE d.type NOT IN ('text','integer')
    ) THEN RAISE(ABORT, 'Details must be scalar IDs') END;
END;

-- IDs are opaque JSON strings or integers pending curriculum definitions.
CREATE TRIGGER representative_groups_validate_tertiary BEFORE INSERT ON representative_groups
BEGIN
    SELECT CASE WHEN NOT json_valid(NEW."tertiary") THEN
        RAISE(ABORT, 'Classification must be valid JSON') END;
    SELECT CASE WHEN json_type(NEW."tertiary") IS NOT 'array' THEN
        RAISE(ABORT, 'Classification must be an array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."tertiary") s WHERE CASE WHEN s.type='object' THEN
            coalesce(json_type(s.value,'$.section_id') NOT IN ('text','integer'),1)
            OR json_type(s.value,'$.topics') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each section needs section_id and a topics array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."tertiary") s, json_each(s.value,'$.topics') t
        WHERE CASE WHEN t.type='object' THEN
            coalesce(json_type(t.value,'$.topic_id') NOT IN ('text','integer'),1)
            OR json_type(t.value,'$.detail_ids') IS NOT 'array'
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each topic needs topic_id and a detail_ids array') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW."tertiary") s, json_each(s.value,'$.topics') t,
            json_each(t.value,'$.detail_ids') d WHERE d.type NOT IN ('text','integer')
    ) THEN RAISE(ABORT, 'Details must be scalar IDs') END;
END;

PRAGMA user_version=15;
