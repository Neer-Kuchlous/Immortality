"""Replace diagram link tables with a body-reference guard (schema 27 -> 28).

nugget_diagrams, solution_diagrams, raw_problem_diagrams and
raw_solution_diagrams only duplicated the \\diagram{UUID} references already in
the linked bodies. After checking that every link is reflected in its body,
their rows are deleted (audited) and the tables dropped. The trigger
diagrams_referenced_no_delete now refuses to delete a diagram whose UUID still
appears in any nuggets, solutions, raw_problems or raw_solutions body. Figure
link tables are unchanged. Transactional, foreign keys on, no backup
directories; the exact DDL is appended to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
LINKS = {  # link table -> (owner table, owner key)
    'nugget_diagrams': ('nuggets', 'nugget_id'),
    'solution_diagrams': ('solutions', 'solution_id'),
    'raw_problem_diagrams': ('raw_problems', 'nugget_id'),
    'raw_solution_diagrams': ('raw_solutions', 'solution_id'),
}
BODIES = ('nuggets', 'solutions', 'raw_problems', 'raw_solutions')
TRIGGER = ('CREATE TRIGGER diagrams_referenced_no_delete BEFORE DELETE ON diagrams\nWHEN '
           + '\n  OR '.join(f"EXISTS(SELECT 1 FROM {t} WHERE body LIKE '%' || OLD.diagram_id || '%')"
                            for t in BODIES)
           + "\nBEGIN SELECT RAISE(ABORT, 'Diagram is still referenced by a content body'); END")
DDL = [f'DROP TABLE {table}' for table in LINKS] + [TRIGGER]
MARKER = '-- Diagram reference guard (schema 28).'


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def fingerprint(db, table, max_rowid):
    digest, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,* FROM "{table}" WHERE rowid<=? ORDER BY rowid', (max_rowid,)):
        encoded = repr(tuple(row)).encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        count += 1
    return count, digest.hexdigest()


def unreflected_links(db):
    """Link rows whose diagram UUID is absent from the owner's body."""
    missing = []
    for table, (owner, key) in LINKS.items():
        missing += db.execute(
            f"SELECT '{table}', l.{key}, l.diagram_id FROM {table} l JOIN {owner} o ON o.{key}=l.{key} "
            f"WHERE o.body NOT LIKE '%' || l.diagram_id || '%'").fetchall()
    return missing


def verify(db, before, expected, samples):
    if db.execute('PRAGMA user_version').fetchone()[0] != 28:
        raise RuntimeError('Expected schema version 28.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    for table, (count, digest, max_rowid) in before.items():
        if fingerprint(db, table, max_rowid) != (count, digest):
            raise RuntimeError(f'Existing rows changed in {table}.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    # The guard must block a referenced diagram and allow an unreferenced one.
    db.execute('SAVEPOINT guard_check')
    try:
        for diagram_id in samples:
            try:
                db.execute('DELETE FROM diagrams WHERE diagram_id=?', (diagram_id,))
            except sqlite3.IntegrityError:
                continue
            raise RuntimeError(f'Guard allowed deleting referenced diagram {diagram_id}.')
        probe = '00000000-0000-4000-8000-000000000028'
        db.execute('INSERT INTO diagrams(diagram_id,name,body) VALUES(?,?,?)', (probe, 'probe', ''))
        db.execute('DELETE FROM diagrams WHERE diagram_id=?', (probe,))
    finally:
        db.execute('ROLLBACK TO guard_check')
        db.execute('RELEASE guard_check')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.028.pending')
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
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
            if version == 28:
                if set(LINKS) & names or 'diagrams_referenced_no_delete' not in names:
                    raise ValueError('Schema 28 has unexpected diagram-link objects.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 28}
            if version != 27:
                raise ValueError(f'Expected schema 27, found {version}.')
            if not set(LINKS) <= names:
                raise ValueError('Diagram link tables are missing.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            missing = unreflected_links(db)
            if missing:
                raise ValueError(f'{len(missing)} links are not reflected in their bodies, e.g. {missing[:3]}')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            print('Fingerprinting existing rows...', flush=True)
            before = {}
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                       "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
                if table in LINKS:
                    continue
                max_rowid = db.execute(f'SELECT max(rowid) FROM "{table}"').fetchone()[0] or 0
                before[table] = (*fingerprint(db, table, max_rowid), max_rowid)
            counts = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in LINKS}
            samples = [r[0] for table in LINKS
                       for r in db.execute(f'SELECT diagram_id FROM {table} LIMIT 1')]

            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=28;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 28:
                    raise ValueError('Could not set schema.sql version to 28.')

            print('Deleting link rows (audited) and installing the guard...', flush=True)
            for table in LINKS:
                db.execute(f'DELETE FROM {table}')
            for statement in DDL:
                db.execute(statement)
            db.execute('PRAGMA user_version=28')
            print('Verifying rows, history, keys, integrity, schema and guard...', flush=True)
            verify(db, before, expected, samples)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 28, 'dropped': counts, 'trigger': 'diagrams_referenced_no_delete',
            'links_reflected_in_bodies': True, 'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
