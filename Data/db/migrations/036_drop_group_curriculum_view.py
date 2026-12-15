"""Drop the representative_group_curriculum view (schema 35 -> 36).

The view flattened group tiers into (group_id, tier, section_id, topic_id,
detail_id) rows so the curriculum delete guards could find referenced labels.
Schema 35 moved the curriculum to Data/.org/buckets.json and removed those
guards; nothing else read the view. It stores no data, so no rows change.
The exact DDL is appended to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
DDL = ['DROP VIEW representative_group_curriculum']
MARKER = '-- Group curriculum view dropped (schema 36).'


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.036.pending')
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
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=60)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 36:
                db.rollback()
                return {'already_migrated': True, 'schema_version': 36}
            if version != 35:
                raise ValueError(f'Expected schema 35, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute("SELECT 1 FROM sqlite_master WHERE name<>'representative_group_curriculum' "
                          "AND sql LIKE '%representative_group_curriculum%'").fetchone():
                raise ValueError('Something still uses representative_group_curriculum.')
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=36;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
            for statement in DDL:
                db.execute(statement)
            db.execute('PRAGMA user_version=36')
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Database integrity check failed.')
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_path.read_text() != original:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 36, 'dropped': 'representative_group_curriculum', 'rows_changed': 0,
            'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
