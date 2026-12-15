"""Add empty raw_book_problems/raw_book_solutions tables (schema 17 -> 18).

Copies the competition tables' columns, validation, audit, immutability, and
solution-parent constraints. Content UUIDs remain unique across the ordinary,
competition, and book partitions. Existing content and history are preserved.
No backup directories are created. Run with --apply.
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
from catalog import execute_script

spec = importlib.util.spec_from_file_location('rename_helpers', Path(__file__).with_name('017_raw_comp_table_names.py'))
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)

MARKER = '-- Book content partition (schema 18).'
TABLES = ('raw_book_problems', 'raw_book_solutions')
PARTITIONS = (('nugget_id', ('nuggets', 'raw_comp_problems', 'raw_book_problems')),
              ('solution_id', ('solutions', 'raw_comp_solutions', 'raw_book_solutions')))


def schema_sql(db):
    statements = []
    for source in ('raw_comp_problems', 'raw_comp_solutions'):
        rows = db.execute("SELECT name,sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL "
                          "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END,name", (source,))
        for name, sql in rows:
            if name.endswith('_exclusive_id'):
                continue
            statements.append(sql.replace('raw_comp_problems', 'raw_book_problems')
                                 .replace('raw_comp_solutions', 'raw_book_solutions') + ';')
    for key, tables in PARTITIONS:
        for table in tables:
            if table not in TABLES:
                statements.append(f'DROP TRIGGER {table}_exclusive_id;')
            checks = ' OR '.join(f'EXISTS(SELECT 1 FROM {other} WHERE {key}=NEW.{key})'
                                 for other in tables if other != table)
            statements.append(f'''CREATE TRIGGER {table}_exclusive_id BEFORE INSERT ON {table}
WHEN {checks}
BEGIN SELECT RAISE(ABORT, 'UUID already belongs to another content table'); END;''')
    return '\n\n'.join(statements) + '\n\nPRAGMA user_version=18;\n'


def verify(db, before, expected):
    after = helpers.table_fingerprints(db)
    for table in TABLES:
        if after.pop(table)[0] != 0:
            raise RuntimeError('New book tables must initially be empty.')
    if after != before:
        raise RuntimeError('Existing content, relationships, rowids, or audit history changed.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    if helpers.schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute('PRAGMA user_version').fetchone()[0] != 18:
        raise RuntimeError('Expected schema version 18.')


def migrate(data=DATA):
    data = Path(data)
    schema_path = data / 'db/schema.sql'
    original = schema_path.read_text()
    schema_attempted = False
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if helpers.schema_signature(db) != helpers.schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
                if fresh.execute('PRAGMA user_version').fetchone()[0] != version:
                    raise ValueError('Existing schema versions differ.')
            names = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
            if version == 18:
                if not set(TABLES) <= names:
                    raise ValueError('Schema 18 is missing book content tables.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 18}
            if version != 17:
                raise ValueError(f'Expected schema 17, found {version}.')
            if set(TABLES) & names:
                raise ValueError('Book tables already exist; refusing to overwrite.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            print('Fingerprinting existing content, relationships, and history...', flush=True)
            before = helpers.table_fingerprints(db)
            additions = schema_sql(db)
            updated = original + '\n\n' + MARKER + '\n' + additions
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = helpers.schema_signature(fresh)
            execute_script(db, additions)
            print('Verifying empty book tables and unchanged existing records...', flush=True)
            verify(db, before, expected)
            schema_attempted = True
            helpers.atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                helpers.atomic_text(schema_path, original)
            raise
    return {'schema_version': 18, 'created': list(TABLES),
            'counts': dict.fromkeys(TABLES, 0), 'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
