"""Drop legacy_source from every project file table (schema 37 -> 38).

legacy_source held a file's pre-UUID path (e.g. tex/IMO/NT.tex), used only as
a compile alias. Each file table that has it is rebuilt without it: its rows are
deleted (audited) and reinserted unchanged apart from that column (audited),
and its triggers are recreated without legacy_source in the audit records and
the replace guard. Files are not projects' foreign-key children, so projects
and workspaces are untouched. Foreign keys stay on; the exact DDL is appended
to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
MARKER = '-- legacy_source dropped from project file tables (schema 38).'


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


def table_without(sql):
    """The CREATE TABLE text without the legacy_source column (on its own line or inline)."""
    for form in ('    legacy_source TEXT UNIQUE,\n', 'legacy_source TEXT UNIQUE, '):
        if sql.count(form) == 1 and sql.count('legacy_source') == 1:
            return sql.replace(form, '')
    raise ValueError('Unexpected legacy_source column definition.')


def trigger_without(sql):
    for ref in ('NEW', 'OLD'):
        sql = sql.replace(f"'legacy_source', {ref}.\"legacy_source\", ", '')
    return sql.replace(' OR legacy_source=NEW.legacy_source', '')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.038.pending')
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
            if version == 38:
                if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%legacy_source%'").fetchone():
                    raise ValueError('Schema 38 still has legacy_source.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 38}
            if version != 37:
                raise ValueError(f'Expected schema 37, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            tables = [t for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
                if 'legacy_source' in [c[1] for c in db.execute(f'PRAGMA table_info("{t}")')]]
            if not set(tables) <= {t for (t,) in db.execute('SELECT table_name FROM projects')} | {
                    t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%_files'")}:
                raise ValueError('legacy_source found outside project file tables.')
            saved, expected_rows, ddl, aliases = {}, {}, [], {}
            for table in tables:
                saved[table] = rows(db, table)
                aliases[table] = {r['file_id']: r['legacy_source'] for r in saved[table] if r['legacy_source']}
                expected_rows[table] = [{k: v for k, v in r.items() if k != 'legacy_source'} for r in saved[table]]
                create = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
                triggers = [trigger_without(sql) for (sql,) in db.execute(
                    "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? ORDER BY name", (table,))]
                ddl += [f'DROP TABLE "{table}"', table_without(create)] + triggers
            untouched = {t: fingerprint(db, t) for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','changelog_retention')").fetchall() if t not in tables}
            events_before = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl) + ';\n\nPRAGMA user_version=38;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)

            moved = sum(len(v) for v in saved.values())
            print(f'Rebuilding {len(tables)} file tables ({moved} rows)...', flush=True)
            for table in tables:
                db.execute(f'DELETE FROM "{table}"')
            for statement in ddl:
                db.execute(statement)
            for table in tables:
                for record in expected_rows[table]:
                    insert(db, table, record)
            db.execute('PRAGMA user_version=38')

            print('Verifying rows, history, keys, integrity and schema...', flush=True)
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%legacy_source%'").fetchone():
                raise RuntimeError('Something still refers to legacy_source.')
            for table in tables:
                if digest(rows(db, table)) != digest(expected_rows[table]):
                    raise RuntimeError(f'{table} was not rebuilt exactly.')
            for table, value in untouched.items():
                if fingerprint(db, table) != value:
                    raise RuntimeError(f'Rows changed in {table}.')
            added = db.execute('SELECT count(*) FROM changelog WHERE change_id > ?', (events_before,)).fetchone()[0]
            if added != 2 * moved:
                raise RuntimeError(f'Expected {2 * moved} audit events, found {added}.')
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
    return {'schema_version': 38, 'tables_rebuilt': len(tables), 'rows_rebuilt': moved, 'audit_events': added,
            'aliases_dropped': {f: a for t in tables for f, a in aliases[t].items()},
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
