"""Rename competition membership and add books/book_links (schema 18 -> 19).

Preserves existing membership rows and audit history. books has only book_id
and name; book_links associates raw_book_problems with books and optional paths.
Uses transactional DDL and creates no backup directories. Run with --apply.
"""
import argparse
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))
from catalog import audit_sql, execute_script

spec = importlib.util.spec_from_file_location('membership_helpers', Path(__file__).with_name('017_raw_comp_table_names.py'))
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)

OLD = 'competition_problems'
NEW = 'competitions_links'
TABLES = ('books', 'book_links')
MARKER = '-- Books and source links (schema 19).'


def schema_signature(db):
    return [(kind, name, owner, sql.replace('"' + NEW + '"', NEW) if sql else sql)
            for kind, name, owner, sql in helpers.schema_signature(db)]


def book_schema(db):
    sql = '''CREATE TABLE books (
    book_id TEXT PRIMARY KEY NOT NULL COLLATE NOCASE CHECK (
        length(book_id)=36
        AND substr(book_id,9,1)='-' AND substr(book_id,14,1)='-'
        AND substr(book_id,19,1)='-' AND substr(book_id,24,1)='-'
        AND length(replace(book_id,'-',''))=32
        AND replace(book_id,'-','') NOT GLOB '*[^0-9a-fA-F]*'),
    name TEXT NOT NULL CHECK(length(trim(name))>0 AND name=trim(name))
);
'''
    sql += audit_sql('books', ['book_id', 'name'], 'book_id=NEW.book_id', log='catalog_changelog') + '\n\n'
    mapping = {OLD: 'book_links', 'raw_comp_problems': 'raw_book_problems',
               'competitions': 'books', 'competition_id': 'book_id',
               'by_competition_path': 'by_book_path'}
    for (definition,) in db.execute(
            "SELECT sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL "
            "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END,name", (OLD,)):
        for source, target in mapping.items():
            definition = definition.replace(source, target)
        sql += definition + ';\n\n'
    return sql + 'PRAGMA user_version=19;\n'


def rename_membership(db):
    objects = [row for row in db.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE type IN ('trigger','index') "
        "AND sql IS NOT NULL ORDER BY type,name") if OLD in row[2]]
    db.execute(f'ALTER TABLE {OLD} RENAME TO {NEW}')
    for kind, name, sql in objects:
        db.execute(f'DROP {kind.upper()} "{name}"')
        db.execute(sql.replace(OLD, NEW))


def verify(db, before, expected):
    after = helpers.table_fingerprints(db)
    for table in TABLES:
        if after.pop(table)[0] != 0:
            raise RuntimeError('New book metadata and membership tables must be empty.')
    if after != before:
        raise RuntimeError('Existing content, links, rowids, or audit history changed.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute('PRAGMA user_version').fetchone()[0] != 19:
        raise RuntimeError('Expected schema version 19.')
    if any(OLD in name or (sql and OLD in sql) for _, name, _, sql in schema_signature(db)):
        raise RuntimeError('An obsolete competition membership reference remains.')


def migrate(data=DATA):
    data = Path(data)
    schema_path = data / 'db/schema.sql'
    original = schema_path.read_text()
    schema_attempted = False
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA legacy_alter_table=OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
                if fresh.execute('PRAGMA user_version').fetchone()[0] != version:
                    raise ValueError('Existing schema versions differ.')
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version == 19:
                if not {NEW, *TABLES} <= names or OLD in names:
                    raise ValueError('Schema 19 has unexpected table names.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 19}
            if version != 18:
                raise ValueError(f'Expected schema 18, found {version}.')
            if OLD not in names or {NEW, *TABLES} & names:
                raise ValueError('Unexpected membership/book tables; refusing to overwrite.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            print('Fingerprinting all existing records and audit history...', flush=True)
            before = helpers.table_fingerprints(db)
            before[NEW] = before.pop(OLD)
            additions = book_schema(db)
            updated = original.replace(OLD, NEW) + '\n\n' + MARKER + '\n' + additions
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
            rename_membership(db)
            execute_script(db, additions)
            print('Verifying preserved memberships, new tables, and schema...', flush=True)
            verify(db, before, expected)
            schema_attempted = True
            helpers.atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                helpers.atomic_text(schema_path, original)
            raise
    return {'schema_version': 19, 'renamed': {OLD: NEW}, 'created': list(TABLES),
            'competition_links_preserved': before[NEW][0], 'new_table_counts': dict.fromkeys(TABLES, 0),
            'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
