-- Callable LaTeX modules; dependency_ids is an unordered set encoded as JSON.
CREATE TABLE template_modules (
    module_id TEXT PRIMARY KEY NOT NULL CHECK(
        length(module_id)=36 AND module_id=lower(module_id)
        AND substr(module_id,9,1)='-' AND substr(module_id,14,1)='-'
        AND substr(module_id,19,1)='-' AND substr(module_id,24,1)='-'
        AND length(replace(module_id,'-',''))=32
        AND replace(module_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    name TEXT NOT NULL CHECK(length(trim(name))>0),
    entrypoint TEXT NOT NULL UNIQUE CHECK(length(entrypoint)>0 AND entrypoint NOT GLOB '*[^A-Za-z]*'),
    body TEXT NOT NULL CHECK(length(trim(body))>0),
    dependency_ids TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(dependency_ids) AND json_type(dependency_ids)='array')
);
CREATE TRIGGER template_modules_validate BEFORE INSERT ON template_modules
BEGIN
    SELECT RAISE(ABORT, 'Dependencies must be a JSON array')
    WHERE CASE WHEN json_valid(NEW.dependency_ids) THEN json_type(NEW.dependency_ids)<>'array' ELSE 1 END;
    SELECT RAISE(ABORT, 'Dependencies must be UUID strings')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) WHERE type<>'text');
    SELECT RAISE(ABORT, 'Duplicate template dependencies')
    WHERE (SELECT count(*) FROM json_each(NEW.dependency_ids)) <>
          (SELECT count(DISTINCT value) FROM json_each(NEW.dependency_ids));
    SELECT RAISE(ABORT, 'A template module cannot depend on itself')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) WHERE value=NEW.module_id);
    SELECT RAISE(ABORT, 'Template dependency does not exist')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) AS dep
                 WHERE NOT EXISTS(SELECT 1 FROM template_modules WHERE module_id=dep.value));
    SELECT RAISE(ABORT, 'Template dependency cycle')
    WHERE EXISTS(
        WITH RECURSIVE reachable(id) AS (
            SELECT value FROM json_each(NEW.dependency_ids)
            UNION
            SELECT dep.value FROM reachable AS r
            JOIN template_modules AS m ON m.module_id=r.id
            JOIN json_each(m.dependency_ids) AS dep
        ) SELECT 1 FROM reachable WHERE id=NEW.module_id
    );
END;
CREATE TRIGGER template_modules_protect_dependencies BEFORE DELETE ON template_modules
WHEN EXISTS(SELECT 1 FROM template_modules AS m, json_each(m.dependency_ids) AS dep
            WHERE dep.value=OLD.module_id)
BEGIN SELECT RAISE(ABORT, 'Template module is required by another module'); END;
CREATE TRIGGER template_modules_no_update BEFORE UPDATE ON template_modules
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;
CREATE TRIGGER template_modules_no_replace BEFORE INSERT ON template_modules
WHEN EXISTS(SELECT 1 FROM template_modules WHERE module_id=NEW.module_id OR entrypoint=NEW.entrypoint)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing module is prohibited'); END;
CREATE TRIGGER template_modules_log_insert AFTER INSERT ON template_modules
BEGIN
    INSERT INTO catalog_changelog(table_name,action,record) VALUES(
        'template_modules','INSERT',json_object('module_id',NEW.module_id,'name',NEW.name,
        'entrypoint',NEW.entrypoint,'body',NEW.body,'dependency_ids',json(NEW.dependency_ids)));
END;
CREATE TRIGGER template_modules_log_delete AFTER DELETE ON template_modules
BEGIN
    INSERT INTO catalog_changelog(table_name,action,record) VALUES(
        'template_modules','DELETE',json_object('module_id',OLD.module_id,'name',OLD.name,
        'entrypoint',OLD.entrypoint,'body',OLD.body,'dependency_ids',json(OLD.dependency_ids)));
END;
PRAGMA user_version = 6;
