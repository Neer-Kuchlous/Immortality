"""Add a required `kind` to manim_modules (schema 25 -> 26).

kind is one of:
  object  - something drawn on screen (a Mobject class or builder function);
            may depend on objects and styles.
  style   - the look of a video (config, colors, fonts, TeX template);
            depends on nothing.
  segment - a reusable animation sequence played by a scene's Main;
            may depend on any kind.
A scene's resolved modules may include at most one style (checked at export).

The table was created empty by schema 25 and is still empty, so it is rebuilt
with the new column; the migration refuses to run if any row exists. Kinds are
immutable (no updates), and every reinsertion is revalidated, so the dependency
rules hold for the whole graph. Transactional, foreign keys enabled; schema.sql
is updated in the same step and restored on failure. Creates no backup
directories. Run with --apply (optionally --db PATH --schema PATH for a copy).
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
MARKER = '-- Manim module kinds (schema 26).'
TRIGGERS = ('manim_modules_validate', 'manim_modules_protect_dependencies',
            'manim_modules_no_update', 'manim_modules_no_replace',
            'manim_modules_log_insert', 'manim_modules_log_delete')

DDL = MARKER + '\n' + ''.join(f'DROP TRIGGER {name};\n' for name in TRIGGERS) + """DROP TABLE manim_modules;

CREATE TABLE manim_modules (
    module_id TEXT PRIMARY KEY NOT NULL CHECK(
        length(module_id)=36 AND module_id=lower(module_id)
        AND substr(module_id,9,1)='-' AND substr(module_id,14,1)='-'
        AND substr(module_id,19,1)='-' AND substr(module_id,24,1)='-'
        AND length(replace(module_id,'-',''))=32
        AND replace(module_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    kind TEXT NOT NULL CHECK(kind IN ('object','style','segment')),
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
    SELECT RAISE(ABORT, 'A Manim style cannot depend on other modules')
    WHERE NEW.kind='style' AND json_array_length(NEW.dependency_ids)>0;
    SELECT RAISE(ABORT, 'A Manim object may depend only on objects and styles')
    WHERE NEW.kind='object' AND EXISTS(
        SELECT 1 FROM json_each(NEW.dependency_ids) AS dep
        JOIN manim_modules AS m ON m.module_id=dep.value WHERE m.kind='segment');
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
        'manim_modules','INSERT',json_object('module_id',NEW.module_id,'kind',NEW.kind,'name',NEW.name,
        'entrypoint',NEW.entrypoint,'body',NEW.body,'dependency_ids',json(NEW.dependency_ids)));
END;

CREATE TRIGGER manim_modules_log_delete AFTER DELETE ON manim_modules
BEGIN
    INSERT INTO catalog_changelog(table_name,action,record) VALUES(
        'manim_modules','DELETE',json_object('module_id',OLD.module_id,'kind',OLD.kind,'name',OLD.name,
        'entrypoint',OLD.entrypoint,'body',OLD.body,'dependency_ids',json(OLD.dependency_ids)));
END;

PRAGMA user_version=26;
"""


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


def migrate(db_path, schema_path):
    before = schema_path.read_text()
    if MARKER in before:
        raise SystemExit('schema.sql already contains schema 26')
    with closing(sqlite3.connect(db_path, isolation_level=None)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != 25:
            raise SystemExit(f'Expected schema 25, found {version}')
        try:
            db.execute('BEGIN IMMEDIATE')
            count = db.execute('SELECT count(*) FROM manim_modules').fetchone()[0]
            if count:
                raise SystemExit(f'manim_modules has {count} rows; this migration only rebuilds an empty table')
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', required=True)
    parser.add_argument('--db', type=Path, default=DATA / 'db' / 'content.db')
    parser.add_argument('--schema', type=Path, default=DATA / 'db' / 'schema.sql')
    args = parser.parse_args()
    migrate(args.db, args.schema)
    print('manim_modules rebuilt with kind; schema version 26')


if __name__ == '__main__':
    main()
