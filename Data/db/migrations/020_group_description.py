"""Add a string description to representative_groups (schema 19 -> 20).

Existing groups receive an empty string. Insert/delete audit records include
the new field; existing history, classifications, and memberships are preserved.
Uses transactional DDL and creates no backup directories. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))
from catalog import execute_script

spec = importlib.util.spec_from_file_location('description_support', Path(__file__).with_name('019_books_and_links.py'))
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)

MARKER = '-- Representative group descriptions (schema 20).'
OLD_COLUMNS = ('group_id', 'rep_sol_id', 'primary', 'secondary', 'tertiary')


def schema_sql():
    statements = ["ALTER TABLE representative_groups ADD COLUMN description TEXT NOT NULL DEFAULT '' CHECK(typeof(description)='text');"]
    for action, ref in (('INSERT', 'NEW'), ('DELETE', 'OLD')):
        name = 'representative_groups_log_' + action.lower()
        fields = ', '.join(f"'{column}', {ref}.\"{column}\"" for column in (*OLD_COLUMNS, 'description'))
        statements += [f'DROP TRIGGER {name};', f'''CREATE TRIGGER {name} AFTER {action} ON "representative_groups"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('representative_groups', '{action}', json_object({fields}));
END;''']
    return '\n\n'.join(statements) + '\n\nPRAGMA user_version=20;\n'


def fingerprints(db):
    result = support.helpers.table_fingerprints(db)
    # Compare the pre-existing columns even after the additive schema change.
    columns = ','.join('"' + name + '"' for name in OLD_COLUMNS)
    digest, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,{columns} FROM representative_groups ORDER BY rowid'):
        encoded = repr(tuple(row)).encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        count += 1
    result['representative_groups'] = (count, digest.hexdigest())
    return result


def verify(db, before, expected):
    if fingerprints(db) != before:
        raise RuntimeError('Existing content, classifications, memberships, or history changed.')
    if db.execute("SELECT 1 FROM representative_groups WHERE description IS NOT '' LIMIT 1").fetchone():
        raise RuntimeError('Existing groups must receive empty descriptions.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    if support.schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute('PRAGMA user_version').fetchone()[0] != 20:
        raise RuntimeError('Expected schema version 20.')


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
                if support.schema_signature(db) != support.schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
                if fresh.execute('PRAGMA user_version').fetchone()[0] != version:
                    raise ValueError('Existing schema versions differ.')
            columns = {r[1]: r for r in db.execute('PRAGMA table_info(representative_groups)')}
            if version == 20:
                if 'description' not in columns or columns['description'][2:5] != ('TEXT', 1, "''"):
                    raise ValueError('Schema 20 has an unexpected description field.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 20}
            if version != 19 or 'description' in columns:
                raise ValueError('Expected schema 19 without a description field.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            print('Fingerprinting existing records and audit history...', flush=True)
            before = fingerprints(db)
            additions = schema_sql()
            updated = original + '\n\n' + MARKER + '\n' + additions
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = support.schema_signature(fresh)
            execute_script(db, additions)
            print('Verifying group descriptions and preserved existing records...', flush=True)
            verify(db, before, expected)
            schema_attempted = True
            support.helpers.atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                support.helpers.atomic_text(schema_path, original)
            raise
    return {'schema_version': 20, 'added': 'representative_groups.description',
            'type': 'TEXT', 'default': '', 'groups_preserved': before['representative_groups'][0],
            'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
