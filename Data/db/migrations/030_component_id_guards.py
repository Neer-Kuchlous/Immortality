"""Make component_ids the only component dependency record (schema 29 -> 30).

Adds triggers: inserted diagrams and components may list only distinct,
lowercase UUIDs of existing components; a component may not list itself or
reach itself (cycle); a component listed by any diagram or component cannot be
deleted. After checking that component_ids matches every link row, the rows of
diagram_components and component_components are deleted (audited) and both
tables dropped. Transactional, foreign keys on, no backup directories; the
exact DDL is appended to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
LINKS = ('diagram_components', 'component_components')
H = '[0-9a-f]'
UUID_GLOB = '-'.join(H * n for n in (8, 4, 4, 4, 12))


def invalid_ids(table, key, self_check):
    extra = f' OR value = lower(NEW.{key})' if self_check else ''
    return (f"json_valid(NEW.component_ids) AND json_type(NEW.component_ids) = 'array' AND (\n"
            f"  EXISTS (SELECT 1 FROM json_each(NEW.component_ids) WHERE type <> 'text'\n"
            f"    OR value NOT GLOB '{UUID_GLOB}'{extra}\n"
            f"    OR NOT EXISTS (SELECT 1 FROM components c WHERE c.component_id = value))\n"
            f"  OR (SELECT count(*) FROM json_each(NEW.component_ids))\n"
            f"     <> (SELECT count(DISTINCT value) FROM json_each(NEW.component_ids)))")


DDL = [
    ('CREATE TRIGGER diagrams_component_ids_valid BEFORE INSERT ON diagrams\nWHEN '
     + invalid_ids('diagrams', 'diagram_id', False)
     + "\nBEGIN SELECT RAISE(ABORT, 'component_ids must list distinct lowercase UUIDs of existing components'); END"),
    ('CREATE TRIGGER components_component_ids_valid BEFORE INSERT ON components\nWHEN '
     + invalid_ids('components', 'component_id', True)
     + "\nBEGIN SELECT RAISE(ABORT, 'component_ids must list distinct lowercase UUIDs of other existing components'); END"),
    ("CREATE TRIGGER components_component_ids_no_cycle BEFORE INSERT ON components\n"
     "WHEN json_valid(NEW.component_ids) AND EXISTS (\n"
     "  WITH RECURSIVE reach(id) AS (\n"
     "    SELECT value FROM json_each(NEW.component_ids)\n"
     "    UNION\n"
     "    SELECT j.value FROM reach JOIN components c ON c.component_id = reach.id, json_each(c.component_ids) j\n"
     "  ) SELECT 1 FROM reach WHERE id = lower(NEW.component_id))\n"
     "BEGIN SELECT RAISE(ABORT, 'Component dependencies cannot form a cycle'); END"),
    ("CREATE TRIGGER components_listed_no_delete BEFORE DELETE ON components\n"
     "WHEN EXISTS (SELECT 1 FROM diagrams d, json_each(d.component_ids) j\n"
     "             WHERE d.component_ids <> '[]' AND j.value = lower(OLD.component_id))\n"
     "  OR EXISTS (SELECT 1 FROM components c, json_each(c.component_ids) j\n"
     "             WHERE c.component_ids <> '[]' AND j.value = lower(OLD.component_id))\n"
     "BEGIN SELECT RAISE(ABORT, 'Component is still listed in component_ids'); END"),
] + [f'DROP TABLE {table}' for table in LINKS]
MARKER = '-- Component ID guards; link tables dropped (schema 30).'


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


def mismatches(db):
    """Rows whose component_ids disagree with the link tables, or that the new triggers would reject."""
    links = {}
    for owner, ref in db.execute('SELECT lower(diagram_id), lower(component_id) FROM diagram_components'):
        links.setdefault(('diagrams', owner), set()).add(ref)
    for owner, ref in db.execute('SELECT lower(component_id), lower(referenced_component_id) FROM component_components'):
        links.setdefault(('components', owner), set()).add(ref)
    components = {r[0] for r in db.execute('SELECT component_id FROM components')}
    bad = []
    for table, key in (('diagrams', 'diagram_id'), ('components', 'component_id')):
        for row_id, ids in db.execute(f'SELECT {key}, component_ids FROM {table}'):
            listed = json.loads(ids)
            if (sorted(set(listed)) != listed or set(listed) != links.get((table, row_id.lower()), set())
                    or not set(listed) <= components or row_id.lower() in listed):
                bad.append((table, row_id))
    return bad


def verify(db, before, expected, samples):
    if db.execute('PRAGMA user_version').fetchone()[0] != 30:
        raise RuntimeError('Expected schema version 30.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    for table, (count, digest, max_rowid) in before.items():
        if fingerprint(db, table, max_rowid) != (count, digest):
            raise RuntimeError(f'Existing rows changed in {table}.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    db.execute('SAVEPOINT guard_check')
    try:
        for component_id in samples:  # listed components must be protected
            try:
                db.execute('DELETE FROM components WHERE component_id=?', (component_id,))
            except sqlite3.IntegrityError:
                continue
            raise RuntimeError(f'Guard allowed deleting listed component {component_id}.')
        probe = '00000000-0000-4000-8000-000000000030'
        for ids in ('["00000000-0000-4000-8000-000000000999"]', f'["{probe}"]'):
            try:
                db.execute('INSERT INTO components(component_id,name,body,Macro,component_ids) '
                           'VALUES(?,?,?,?,?)', (probe, 'probe', '', 'probe', ids))
            except sqlite3.IntegrityError:
                continue
            raise RuntimeError(f'Guard accepted invalid component_ids {ids}.')
        db.execute("INSERT INTO components(component_id,name,body,Macro) VALUES(?,?,?,?)",
                   (probe, 'probe', '', 'probe'))
        db.execute('DELETE FROM components WHERE component_id=?', (probe,))
    finally:
        db.execute('ROLLBACK TO guard_check')
        db.execute('RELEASE guard_check')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.030.pending')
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
            names = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
            if version == 30:
                if set(LINKS) & names or 'components_listed_no_delete' not in names:
                    raise ValueError('Schema 30 has unexpected component-link objects.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 30}
            if version != 29:
                raise ValueError(f'Expected schema 29, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            bad = mismatches(db)
            if bad:
                raise ValueError(f'{len(bad)} rows have component_ids that disagree with links, e.g. {bad[:3]}')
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
            samples = [r[0] for r in db.execute('SELECT DISTINCT component_id FROM diagram_components LIMIT 3')]
            samples += [r[0] for r in db.execute('SELECT referenced_component_id FROM component_components LIMIT 1')]

            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=30;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 30:
                    raise ValueError('Could not set schema.sql version to 30.')

            print('Deleting link rows (audited), installing guards, dropping link tables...', flush=True)
            for table in LINKS:
                db.execute(f'DELETE FROM {table}')
            for statement in DDL:
                db.execute(statement)
            db.execute('PRAGMA user_version=30')
            print('Verifying rows, history, keys, integrity, schema and guards...', flush=True)
            verify(db, before, expected, samples)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 30, 'dropped': counts,
            'triggers': ['diagrams_component_ids_valid', 'components_component_ids_valid',
                         'components_component_ids_no_cycle', 'components_listed_no_delete'],
            'component_ids_matched_links': True, 'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
