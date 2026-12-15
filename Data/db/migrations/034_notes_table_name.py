"""Name the Notes file table like every other project's (schema 33 -> 34).

`notes_files` predates `catalog.py create-project`, which names a project's
file table `project_<project UUID without dashes>_files`. This renames it to
that form. The Notes workspace, file rows and project row are deleted
(audited, under the old name) and reinserted unchanged except for
projects.table_name (audited, under the new name), around the rename; the
table's triggers and the projects trigger that protects it are recreated
under the new name. Earlier audit events keep `notes_files`. Foreign keys
stay on; the exact DDL is appended to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

DATA = Path(__file__).resolve().parents[2]
OLD = 'notes_files'
MARKER = '-- Notes file table named like other projects (schema 34).'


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


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.034.pending')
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
    schema_attempted = False
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=60)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 34:
                if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%notes\\_files%' ESCAPE '\\'").fetchone():
                    raise ValueError('Schema 34 still refers to notes_files.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 34}
            if version != 33:
                raise ValueError(f'Expected schema 33, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            project = db.execute('SELECT * FROM projects WHERE table_name=?', (OLD,)).fetchone()
            if project is None:
                raise ValueError('No project uses notes_files.')
            project = dict(zip([d[0] for d in db.execute('SELECT * FROM projects').description], project))
            new = 'project_' + project['project_id'].replace('-', '') + '_files'
            files = rows(db, OLD)
            workspaces = [w for w in rows(db, 'workspaces') if w['project_id'] == project['project_id']]
            others = [p for p in rows(db, 'projects') if p['project_id'] != project['project_id']]
            untouched = {t: fingerprint(db, t) for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','changelog_retention','projects','workspaces',?)", (OLD,)).fetchall()}
            events_before = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
            triggers = db.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' "
                                  "AND (tbl_name=? OR sql LIKE '%notes\\_files%' ESCAPE '\\') ORDER BY name",
                                  (OLD,)).fetchall()
            renamed = [re.sub(r'(?<![A-Za-z0-9_])notes_files', new, sql) for _, sql in triggers]
            ddl = ([f'DROP TRIGGER {name}' for name, _ in triggers]
                   + [f'ALTER TABLE {OLD} RENAME TO {new}'] + renamed)
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl) + ';\n\nPRAGMA user_version=34;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)

            print(f'Renaming {OLD} to {new} ({len(files)} files)...', flush=True)
            db.execute('DELETE FROM workspaces WHERE project_id=?', (project['project_id'],))
            db.execute(f'DELETE FROM {OLD}')
            db.execute('DELETE FROM projects WHERE project_id=?', (project['project_id'],))
            for statement in ddl:
                db.execute(statement)
            insert(db, 'projects', dict(project, table_name=new))
            for record in files:
                insert(db, new, record)
            for record in workspaces:
                insert(db, 'workspaces', record)
            db.execute('PRAGMA user_version=34')

            print('Verifying rows, history, keys, integrity and schema...', flush=True)
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            if digest(rows(db, new)) != digest(files):
                raise RuntimeError('Notes files were not rebuilt exactly.')
            if digest(rows(db, 'projects')) != digest(others + [dict(project, table_name=new)]):
                raise RuntimeError('Projects were not rebuilt exactly.')
            if digest(rows(db, 'workspaces')) != digest(
                    [w for w in rows(db, 'workspaces') if w['project_id'] != project['project_id']] + workspaces):
                raise RuntimeError('Workspaces were not rebuilt exactly.')
            for table, value in untouched.items():
                if fingerprint(db, table) != value:
                    raise RuntimeError(f'Rows changed in {table}.')
            added = db.execute('SELECT table_name, action, count(*) FROM changelog WHERE change_id > ? '
                               'GROUP BY 1, 2 ORDER BY 1, 2', (events_before,)).fetchall()
            want = sorted([(OLD, 'DELETE', len(files)), (new, 'INSERT', len(files)),
                           ('projects', 'DELETE', 1), ('projects', 'INSERT', 1)]
                          + ([('workspaces', 'DELETE', len(workspaces)), ('workspaces', 'INSERT', len(workspaces))]
                             if workspaces else []))
            if added != [w for w in want if w[2]]:
                raise RuntimeError(f'Unexpected audit events: {added}.')
            if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%notes\\_files%' ESCAPE '\\'").fetchone():
                raise RuntimeError('Something still refers to notes_files.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key validation failed.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Database integrity check failed.')
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 34, 'project': project['name'], 'old_table': OLD, 'new_table': new,
            'files_rebuilt': len(files), 'workspaces_rebuilt': len(workspaces),
            'triggers_recreated': [re.sub(r'(?<![A-Za-z0-9_])notes_files', new, name) for name, _ in triggers],
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
