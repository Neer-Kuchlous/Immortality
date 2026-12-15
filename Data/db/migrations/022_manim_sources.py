#!/usr/bin/env python3
"""Schema 22: allow project file rows to use a Manim Python source.

Loosens each project file table's source_path CHECK from
  source_path='tex/'||file_id||'.tex'
to
  source_path IN ('tex/'||file_id||'.tex', 'py/'||file_id||'.py').
Loosening a CHECK does not change stored rows, so the table definitions are
edited in place (SQLite ALTER TABLE docs, "other kinds of schema changes").
Rows, UUIDs, triggers, indexes, and audit history are untouched. catalog.py
pairs py/ sources with mov/ documents.

Usage: python3 Data/db/migrations/022_manim_sources.py [path/to/content.db] --apply
"""
from pathlib import Path
import sqlite3
import sys

OLD = "CHECK(source_path='tex/'||file_id||'.tex')"
NEW = "CHECK(source_path IN ('tex/'||file_id||'.tex','py/'||file_id||'.py'))"
DB_DIR = Path(__file__).resolve().parents[1]


def migrate(path, schema_path=None):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version >= 22:
            print(f'Already at schema {version}; nothing to do.')
            return
        if version != 21:
            raise RuntimeError(f'Expected schema 21, found {version}.')
        tables = [r[0] for r in db.execute('SELECT table_name FROM projects')]
        db.execute('BEGIN IMMEDIATE')
        db.execute('PRAGMA writable_schema=ON')
        for table in tables:
            sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
            if sql.count(OLD) != 1:
                raise RuntimeError(f'Unexpected source_path constraint in {table}.')
            db.execute("UPDATE sqlite_master SET sql=? WHERE type='table' AND name=?", (sql.replace(OLD, NEW), table))
        db.execute('PRAGMA writable_schema=OFF')
        # Bump schema_version so open connections reload the edited definitions.
        schema_version = db.execute('PRAGMA schema_version').fetchone()[0]
        db.execute(f'PRAGMA schema_version={schema_version + 1}')
        db.execute('PRAGMA user_version=22')
        db.execute('COMMIT')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Integrity check failed after migration.')
        print(f'Migrated {len(tables)} project tables to schema 22.')
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()
    if schema_path is not None:
        schema_path.write_text(schema_path.read_text().replace(OLD, NEW))


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--apply']
    if '--apply' not in sys.argv:
        sys.exit(__doc__)
    target = Path(args[0]) if args else DB_DIR / 'content.db'
    migrate(target, DB_DIR / 'schema.sql' if not args else None)
