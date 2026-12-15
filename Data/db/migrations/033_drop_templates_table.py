"""Drop the templates registry; classes are files like styles (schema 32 -> 33).

A project's class is Data/template/cls/<template_id>.cls, named by a
`% Template: <name>` first line (as styles use `% Style: <name>`). The
`templates` table only duplicated those names and gave projects.template_id a
foreign key, so it is dropped (its rows are deleted first, audited) and
`projects` is rebuilt without the foreign key; template_id keeps a lowercase
UUID check and projects_require_template. Because file rows and workspaces
block a project's delete, they are taken apart outside-in and rebuilt
inside-out unchanged, all audited, in one transaction. Each class file gets its
name line. Foreign keys stay on; the exact DDL is appended to schema.sql.
Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
UUID_CHECK = ("length({c})=36 AND {c}=lower({c})\n"
              "        AND substr({c},9,1)='-' AND substr({c},14,1)='-'\n"
              "        AND substr({c},19,1)='-' AND substr({c},24,1)='-'\n"
              "        AND length(replace({c},'-',''))=32\n"
              "        AND replace({c},'-','') NOT GLOB '*[^0-9a-f]*'")
PROJECTS = f'''CREATE TABLE projects (
    project_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(trim(name))>0),
    table_name TEXT NOT NULL UNIQUE,
    schema_json TEXT NOT NULL CHECK(json_valid(schema_json) AND json_type(schema_json)='object'),
    view_kind TEXT NOT NULL DEFAULT 'documents' CHECK(view_kind='documents'),
    template_id TEXT CHECK(template_id IS NULL OR ({UUID_CHECK.format(c="template_id")})),
    constants_json TEXT NOT NULL DEFAULT '{{}}'
        CHECK(json_valid(constants_json) AND json_type(constants_json)='object'),
    style_id TEXT CHECK(style_id IS NULL OR ({UUID_CHECK.format(c="style_id")}))
)'''
MARKER = '-- Template classes are files, not table rows (schema 33).'
HEADER = '% Template: '


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def rows(db, table):
    cursor = db.execute(f'SELECT * FROM "{table}"')
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, r)) for r in cursor]


def digest(records):
    keys = sorted(hashlib.sha256(json.dumps(r, sort_keys=True).encode()).digest() for r in records)
    return len(keys), hashlib.sha256(b''.join(keys)).hexdigest()


def fingerprint(db, table):
    h, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
        encoded = repr(tuple(row)).encode('utf-8')
        h.update(len(encoded).to_bytes(8, 'big'))
        h.update(encoded)
        count += 1
    return count, h.hexdigest()


def insert(db, table, record):
    columns = ','.join(f'"{c}"' for c in record)
    db.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({",".join("?" * len(record))})', list(record.values()))


def named(text, name):
    """The class text with exactly one leading `% Template:` line."""
    lines = text.split('\n')
    if lines[0].startswith(HEADER):
        lines = lines[1:]
    return HEADER + name + '\n' + '\n'.join(lines)


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.033.pending')
    try:
        with staged.open('w') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def migrate(data=DATA):
    data = Path(data)
    schema_path = data / 'db/schema.sql'
    original = schema_path.read_text()
    written = {}
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=60)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            names = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
            if version == 33:
                if 'templates' in names:
                    raise ValueError('Schema 33 still has a templates table.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 33}
            if version != 32:
                raise ValueError(f'Expected schema 32, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            templates = rows(db, 'templates')
            projects = rows(db, 'projects')
            file_tables = [p['table_name'] for p in projects]
            saved = {t: rows(db, t) for t in ['workspaces'] + file_tables}
            classes = {}
            for t in templates:
                path = data / 'template/cls' / f"{t['template_id']}.cls"
                if not path.is_file():
                    raise ValueError(f'Class file missing for template {t["name"]}: {path}')
                classes[path] = (path.read_text(), named(path.read_text(), t['name']))
            if any(p['template_id'] not in {t['template_id'] for t in templates} for p in projects):
                raise ValueError('A project names an unregistered template.')
            rebuilt = {t: digest(saved[t]) for t in saved}
            rebuilt['projects'] = digest(projects)
            untouched = {t: fingerprint(db, t) for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','changelog_retention','templates','projects')").fetchall()
                if t not in saved}
            events_before = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
            triggers = [sql for (sql,) in db.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='projects' ORDER BY name")]

            ddl = ['DROP TABLE projects', 'DROP TABLE templates', PROJECTS] + triggers
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl) + ';\n\nPRAGMA user_version=33;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)

            print(f'Taking apart {len(projects)} projects with their files and workspaces...', flush=True)
            db.execute('DELETE FROM workspaces')
            for table in file_tables:
                db.execute(f'DELETE FROM "{table}"')
            db.execute('DELETE FROM projects')
            db.execute('DELETE FROM templates')
            for statement in ddl:
                db.execute(statement)
            for record in projects:
                insert(db, 'projects', record)
            for table in file_tables + ['workspaces']:
                for record in saved[table]:
                    insert(db, table, record)
            db.execute('PRAGMA user_version=33')

            print('Verifying rows, history, keys, integrity and schema...', flush=True)
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            for table, value in rebuilt.items():
                if digest(rows(db, table)) != value:
                    raise RuntimeError(f'{table} was not rebuilt exactly.')
            for table, value in untouched.items():
                if fingerprint(db, table) != value:
                    raise RuntimeError(f'Rows changed in {table}.')
            moved = len(projects) + sum(len(v) for v in saved.values())
            added = db.execute('SELECT count(*) FROM changelog WHERE change_id > ?', (events_before,)).fetchone()[0]
            if added != 2 * moved + len(templates):
                raise RuntimeError(f'Expected {2 * moved + len(templates)} audit events, found {added}.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key validation failed.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Database integrity check failed.')

            for path, (_, text) in classes.items():
                atomic_text(path, text)
                written[path] = True
            atomic_text(schema_path, updated)
            written[schema_path] = True
            db.commit()
        except BaseException:
            db.rollback()
            if written.pop(schema_path, None):
                atomic_text(schema_path, original)
            for path in written:
                atomic_text(path, classes[path][0])
            raise
    return {'schema_version': 33, 'templates_dropped': {t['template_id']: t['name'] for t in templates},
            'projects_rebuilt': len(projects), 'file_rows_rebuilt': sum(len(saved[t]) for t in file_tables),
            'workspaces_rebuilt': len(saved['workspaces']), 'audit_events': added,
            'class_files_named': len(classes), 'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
