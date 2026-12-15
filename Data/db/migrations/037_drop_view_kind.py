"""Drop projects.view_kind (schema 36 -> 37).

view_kind could only ever be 'documents' (a CHECK enforced it) and nothing used
it except the app, which refused any other value. `projects` is rebuilt without
it; its triggers are recreated as they were, with view_kind removed from the
insert/delete audit records. Because file rows and workspaces block a project's
delete, they are taken apart outside-in and rebuilt inside-out unchanged, all
audited, in one transaction. Foreign keys stay on; the exact DDL is appended to
schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
MARKER = '-- projects.view_kind dropped (schema 37).'
VIEW_KIND = "    view_kind TEXT NOT NULL DEFAULT 'documents' CHECK(view_kind='documents'),\n"


def without_view_kind(sql):
    """A projects log trigger without the view_kind entry in its json_object."""
    for ref in ('NEW', 'OLD'):
        sql = sql.replace(f"'view_kind', {ref}.\"view_kind\", ", '')
    return sql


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
    staged = path.with_name('.' + path.name + '.037.pending')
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
            if version == 37:
                if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%view_kind%'").fetchone():
                    raise ValueError('Schema 37 still has view_kind.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 37}
            if version != 36:
                raise ValueError(f'Expected schema 36, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            if db.execute("SELECT count(*) FROM projects WHERE view_kind<>'documents'").fetchone()[0]:
                raise ValueError('A project has a view_kind other than documents.')

            table_sql = db.execute("SELECT sql FROM sqlite_master WHERE name='projects'").fetchone()[0]
            if table_sql.count(VIEW_KIND) != 1:
                raise ValueError('Unexpected projects definition.')
            projects_ddl = table_sql.replace(VIEW_KIND, '')
            projects = rows(db, 'projects')
            file_tables = [p['table_name'] for p in projects]
            saved = {t: rows(db, t) for t in ['workspaces'] + file_tables}
            rebuilt = {t: digest(saved[t]) for t in saved}
            expected_projects = [{k: v for k, v in p.items() if k != 'view_kind'} for p in projects]
            untouched = {t: fingerprint(db, t) for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','changelog_retention','projects')").fetchall()
                if t not in saved}
            events_before = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
            triggers = [without_view_kind(sql) for (sql,) in db.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='projects' ORDER BY name")]

            ddl = ['DROP TABLE projects', projects_ddl] + triggers
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl) + ';\n\nPRAGMA user_version=37;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)

            print(f'Taking apart {len(projects)} projects with their files and workspaces...', flush=True)
            db.execute('DELETE FROM workspaces')
            for table in file_tables:
                db.execute(f'DELETE FROM "{table}"')
            db.execute('DELETE FROM projects')
            for statement in ddl:
                db.execute(statement)
            for record in expected_projects:
                insert(db, 'projects', record)
            for table in file_tables + ['workspaces']:
                for record in saved[table]:
                    insert(db, table, record)
            db.execute('PRAGMA user_version=37')

            print('Verifying rows, history, keys, integrity and schema...', flush=True)
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%view_kind%'").fetchone():
                raise RuntimeError('Something still refers to view_kind.')
            if digest(rows(db, 'projects')) != digest(expected_projects):
                raise RuntimeError('projects was not rebuilt exactly.')
            for table, value in rebuilt.items():
                if digest(rows(db, table)) != value:
                    raise RuntimeError(f'{table} was not rebuilt exactly.')
            for table, value in untouched.items():
                if fingerprint(db, table) != value:
                    raise RuntimeError(f'Rows changed in {table}.')
            moved = len(projects) + sum(len(v) for v in saved.values())
            added = db.execute('SELECT count(*) FROM changelog WHERE change_id > ?', (events_before,)).fetchone()[0]
            if added != 2 * moved:
                raise RuntimeError(f'Expected {2 * moved} audit events, found {added}.')
            last = json.loads(db.execute("SELECT record FROM changelog WHERE table_name='projects' "
                                         "ORDER BY change_id DESC LIMIT 1").fetchone()[0])
            if 'view_kind' in last:
                raise RuntimeError('New project audit records still carry view_kind.')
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
    return {'schema_version': 37, 'dropped_column': 'projects.view_kind', 'projects_rebuilt': len(projects),
            'file_rows_rebuilt': sum(len(saved[t]) for t in file_tables),
            'workspaces_rebuilt': len(saved['workspaces']), 'audit_events': added,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
