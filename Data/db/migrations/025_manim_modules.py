"""Add the empty manim_modules table (schema 24 -> 25).

manim_modules holds reusable Python building blocks for Manim scenes
(Data/py/<file_id>.py), mirroring template_modules: a UUID, a readable name,
a unique Python identifier `entrypoint`, a Python `body`, and `dependency_ids`
(a JSON array treated as an unordered set). Duplicate, missing, self and cyclic
dependencies, updates, replacement writes, and deletion of a referenced module
are rejected; inserts/deletes are audited in catalog_changelog.

Additive and transactional, foreign keys enabled; schema.sql is updated in the
same step and restored on failure. Creates no backup directories.
Run with --apply (optionally --db PATH --schema PATH for a copy).
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
MARKER = '-- Manim modules (schema 25).'

DDL = MARKER + """
CREATE TABLE manim_modules (
    module_id TEXT PRIMARY KEY NOT NULL CHECK(
        length(module_id)=36 AND module_id=lower(module_id)
        AND substr(module_id,9,1)='-' AND substr(module_id,14,1)='-'
        AND substr(module_id,19,1)='-' AND substr(module_id,24,1)='-'
        AND length(replace(module_id,'-',''))=32
        AND replace(module_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    name TEXT NOT NULL CHECK(length(trim(name))>0),
    entrypoint TEXT NOT NULL UNIQUE CHECK(
        entrypoint GLOB '[A-Za-z_]*' AND entrypoint NOT GLOB '*[^A-Za-z0-9_]*'),
    body TEXT NOT NULL CHECK(length(trim(body))>0),
    dependency_ids TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(dependency_ids) AND json_type(dependency_ids)='array')
);

CREATE TRIGGER manim_modules_validate BEFORE INSERT ON manim_modules
BEGIN
    SELECT RAISE(ABORT, 'Dependencies must be a JSON array')
    WHERE CASE WHEN json_valid(NEW.dependency_ids) THEN json_type(NEW.dependency_ids)<>'array' ELSE 1 END;
    SELECT RAISE(ABORT, 'Dependencies must be UUID strings')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) WHERE type<>'text');
    SELECT RAISE(ABORT, 'Duplicate Manim dependencies')
    WHERE (SELECT count(*) FROM json_each(NEW.dependency_ids)) <>
          (SELECT count(DISTINCT value) FROM json_each(NEW.dependency_ids));
    SELECT RAISE(ABORT, 'A Manim module cannot depend on itself')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) WHERE value=NEW.module_id);
    SELECT RAISE(ABORT, 'Manim dependency does not exist')
    WHERE EXISTS(SELECT 1 FROM json_each(NEW.dependency_ids) AS dep
                 WHERE NOT EXISTS(SELECT 1 FROM manim_modules WHERE module_id=dep.value));
    SELECT RAISE(ABORT, 'Manim dependency cycle')
    WHERE EXISTS(
        WITH RECURSIVE reachable(id) AS (
            SELECT value FROM json_each(NEW.dependency_ids)
            UNION
            SELECT dep.value FROM reachable AS r
            JOIN manim_modules AS m ON m.module_id=r.id
            JOIN json_each(m.dependency_ids) AS dep
        ) SELECT 1 FROM reachable WHERE id=NEW.module_id
    );
END;

CREATE TRIGGER manim_modules_protect_dependencies BEFORE DELETE ON manim_modules
WHEN EXISTS(SELECT 1 FROM manim_modules AS m, json_each(m.dependency_ids) AS dep
            WHERE dep.value=OLD.module_id)
BEGIN SELECT RAISE(ABORT, 'Manim module is required by another module'); END;

CREATE TRIGGER manim_modules_no_update BEFORE UPDATE ON manim_modules
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;

CREATE TRIGGER manim_modules_no_replace BEFORE INSERT ON manim_modules
WHEN EXISTS(SELECT 1 FROM manim_modules WHERE module_id=NEW.module_id OR entrypoint=NEW.entrypoint)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing module is prohibited'); END;

CREATE TRIGGER manim_modules_log_insert AFTER INSERT ON manim_modules
BEGIN
    INSERT INTO catalog_changelog(table_name,action,record) VALUES(
        'manim_modules','INSERT',json_object('module_id',NEW.module_id,'name',NEW.name,
        'entrypoint',NEW.entrypoint,'body',NEW.body,'dependency_ids',json(NEW.dependency_ids)));
END;

CREATE TRIGGER manim_modules_log_delete AFTER DELETE ON manim_modules
BEGIN
    INSERT INTO catalog_changelog(table_name,action,record) VALUES(
        'manim_modules','DELETE',json_object('module_id',OLD.module_id,'name',OLD.name,
        'entrypoint',OLD.entrypoint,'body',OLD.body,'dependency_ids',json(OLD.dependency_ids)));
END;

PRAGMA user_version=25;
"""


def migrate(db_path, schema_path):
    before = schema_path.read_text()
    if MARKER in before:
        raise SystemExit('schema.sql already contains schema 25')
    with closing(sqlite3.connect(db_path, isolation_level=None)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != 24:
            raise SystemExit(f'Expected schema 24, found {version}')
        try:
            db.execute('BEGIN IMMEDIATE')
            for statement in split(DDL):
                db.execute(statement)
            schema_path.write_text(before.rstrip('\n') + '\n\n' + DDL)
            db.execute('COMMIT')
        except BaseException:
            if db.in_transaction:
                db.execute('ROLLBACK')
            schema_path.write_text(before)
            raise
        problems = db.execute('PRAGMA integrity_check').fetchall()
        if problems != [('ok',)]:
            raise SystemExit(f'Integrity check failed: {problems}')


def split(script):
    """Split DDL into complete statements (triggers contain inner semicolons)."""
    statements, current = [], ''
    for line in script.splitlines(keepends=True):
        if line.startswith('--') and not current:
            continue
        current += line
        if sqlite3.complete_statement(current):
            statements.append(current.strip())
            current = ''
    if current.strip():
        raise ValueError('Incomplete SQL statement in DDL')
    return statements


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', required=True)
    parser.add_argument('--db', type=Path, default=DATA / 'db' / 'content.db')
    parser.add_argument('--schema', type=Path, default=DATA / 'db' / 'schema.sql')
    args = parser.parse_args()
    migrate(args.db, args.schema)
    print('manim_modules created; schema version 25')


if __name__ == '__main__':
    main()
