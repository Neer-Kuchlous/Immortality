"""Rename competition content tables in schema 16 -> 17, preserving every row.

Uses transactional ALTER TABLE with foreign keys enabled. No recovery-copy or
backup directory is created. schema.sql is updated atomically and restored if
verification or commit fails. Historical audit rows retain their original names;
new audit events use the renamed tables. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
RENAMES = {'raw_problems': 'raw_comp_problems', 'raw_solutions': 'raw_comp_solutions'}


def rename_references(text):
    # Includes owned trigger/index names and audit table-name literals.
    for old, new in RENAMES.items():
        text = text.replace(old, new)
    return text


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    result = []
    for kind, name, owner, sql in rows:
        # ALTER TABLE quotes the renamed identifiers; CREATE may omit quotes.
        for new in RENAMES.values():
            sql = sql.replace('"' + new + '"', new) if sql else sql
        result.append((kind, name, owner, sql))
    return result


def table_fingerprints(db):
    """Hash all application rows, including BLOBs, relationships, and history."""
    result = {}
    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    for (table,) in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        digest, count = hashlib.sha256(), 0
        # All current tables are rowid tables; ALTER TABLE preserves rowids.
        for row in db.execute(f'SELECT rowid,* FROM {quoted} ORDER BY rowid'):
            encoded = repr(tuple(row)).encode('utf-8')
            digest.update(len(encoded).to_bytes(8, 'big'))
            digest.update(encoded)
            count += 1
        result[RENAMES.get(table, table)] = (count, digest.hexdigest())
    return result


def rename_tables(db):
    """Apply only the DDL inside the caller's transaction (also used by fixtures)."""
    objects = [row for row in db.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE type IN ('trigger','index') "
        "AND sql IS NOT NULL ORDER BY type,name")
        if any(old in row[2] for old in RENAMES)]
    for old, new in RENAMES.items():
        db.execute(f'ALTER TABLE "{old}" RENAME TO "{new}"')
    # SQLite rewrites references but not object names or audit string literals.
    for kind, name, sql in objects:
        quoted = '"' + name.replace('"', '""') + '"'
        db.execute(f'DROP {kind.upper()} {quoted}')
        db.execute(rename_references(sql))


def verify(db, before, expected_schema):
    if table_fingerprints(db) != before:
        raise RuntimeError('Table contents, rowids, relationships, or audit history changed.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    if schema_signature(db) != expected_schema:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute('PRAGMA user_version').fetchone()[0] != 17:
        raise RuntimeError('Expected schema version 17.')
    for _, name, _, sql in schema_signature(db):
        if any(old in name or (sql and old in sql) for old in RENAMES):
            raise RuntimeError('Obsolete table reference remains in the live schema.')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.rename.pending')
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
    before_schema = schema_path.read_text()
    schema_attempted = False
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA legacy_alter_table=OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(before_schema)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
                if fresh.execute('PRAGMA user_version').fetchone()[0] != version:
                    raise ValueError('Existing schema versions differ.')
            if version == 17:
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not set(RENAMES.values()) <= names or set(RENAMES) & names:
                    raise ValueError('Schema 17 has unexpected competition table names.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 17}
            if version != 16:
                raise ValueError(f'Expected schema 16, found {version}.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            names = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
            if not set(RENAMES) <= names or set(RENAMES.values()) & names:
                raise ValueError('Unexpected competition table names; refusing to overwrite.')
            print('Fingerprinting all content, relationships, and audit history...', flush=True)
            before = table_fingerprints(db)
            after_schema = rename_references(before_schema).replace(
                'PRAGMA user_version=16;', 'PRAGMA user_version=17;')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(after_schema)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 17:
                    raise ValueError('Could not update schema.sql version to 17.')
            rename_tables(db)
            db.execute('PRAGMA user_version=17')
            print('Verifying unchanged rows, foreign keys, integrity, and schema...', flush=True)
            verify(db, before, expected)
            schema_attempted = True
            atomic_text(schema_path, after_schema)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, before_schema)
            raise
    return {'schema_version': 17, 'renamed': RENAMES,
            'counts': {new: before[new][0] for new in RENAMES.values()},
            'all_table_rows_preserved': True, 'audit_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
