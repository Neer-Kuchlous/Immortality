"""Add component_ids sets to diagrams and components (schema 28 -> 29).

Both tables gain component_ids: a JSON array of component UUIDs (an unordered
set, stored sorted and lowercase), default '[]'. It is populated from
diagram_components and component_components, which are left in place for now.
Rows that gain a nonempty set are replaced by audited delete/insert (UUIDs,
names, bodies and Macros unchanged); their link rows are deleted and restored.
The insert/delete log triggers now record component_ids. Replacing diagrams
that bodies reference requires lifting diagrams_referenced_no_delete: it is
dropped and recreated identically inside the same transaction, and every
replaced diagram is checked to exist again before commit. Transactional,
foreign keys on, no backup directories; the exact DDL is appended to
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
GUARD = 'diagrams_referenced_no_delete'
COLUMN = ("component_ids TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(component_ids) "
          "AND json_type(component_ids) = 'array')")
LOG_COLUMNS = {
    'diagrams': ['diagram_id', 'name', 'body'],
    'components': ['component_id', 'name', 'body', 'Macro'],
}


def log_trigger(table, action):
    ref = 'NEW' if action == 'INSERT' else 'OLD'
    fields = ', '.join(f"'{c}', {ref}.{c}" for c in LOG_COLUMNS[table])
    return (f"CREATE TRIGGER {table}_log_{action.lower()} AFTER {action} ON {table}\nBEGIN\n"
            f"    INSERT INTO changelog (table_name, action, record)\n"
            f"    VALUES ('{table}', '{action}', json_object({fields}, "
            f"'component_ids', json({ref}.component_ids)));\nEND")


DDL = []
for _table in ('diagrams', 'components'):
    DDL.append(f'ALTER TABLE {_table} ADD COLUMN {COLUMN}')
    for _action in ('INSERT', 'DELETE'):
        DDL.append(f'DROP TRIGGER {_table}_log_{_action.lower()}')
        DDL.append(log_trigger(_table, _action))
MARKER = '-- Component ID sets (schema 29).'
UNCHANGED_EXCEPT = {'diagrams', 'components', 'diagram_components', 'component_components'}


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


def content(db, table, columns):
    return sorted(db.execute(f'SELECT {",".join(columns)} FROM {table}').fetchall())


def link_sets(db):
    diagrams, components = {}, {}
    for did, cid in db.execute('SELECT lower(diagram_id), lower(component_id) FROM diagram_components'):
        diagrams.setdefault(did, set()).add(cid)
    for cid, ref in db.execute('SELECT lower(component_id), lower(referenced_component_id) '
                               'FROM component_components'):
        components.setdefault(cid, set()).add(ref)
    return diagrams, components


def encode(ids):
    return json.dumps(sorted(ids), separators=(',', ':'))


def dependency_order(sets):
    """Components with sets, dependencies before dependents."""
    order, seen = [], set()
    def visit(cid):
        if cid in seen:
            return
        seen.add(cid)
        for ref in sorted(sets.get(cid, ())):
            if ref in sets:
                visit(ref)
        order.append(cid)
    for cid in sorted(sets):
        visit(cid)
    return order


def verify(db, before, expected, diagram_sets, component_sets, base, guard_sql):
    if db.execute('PRAGMA user_version').fetchone()[0] != 29:
        raise RuntimeError('Expected schema version 29.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute("SELECT sql FROM sqlite_master WHERE name=?", (GUARD,)).fetchone() != (guard_sql,):
        raise RuntimeError('Diagram reference guard was not restored identically.')
    for table, (count, digest, max_rowid) in before.items():
        if fingerprint(db, table, max_rowid) != (count, digest):
            raise RuntimeError(f'Existing rows changed in {table}.')
    for table, (columns, rows) in base.items():
        if content(db, table, columns) != rows:
            raise RuntimeError(f'{table} content changed.')
    if link_sets(db) != (diagram_sets, component_sets):
        raise RuntimeError('Link rows were not restored.')
    for table, key, sets in (('diagrams', 'diagram_id', diagram_sets),
                             ('components', 'component_id', component_sets)):
        for row_id, ids in db.execute(f'SELECT lower({key}), component_ids FROM {table}'):
            if ids != encode(sets.get(row_id, ())):
                raise RuntimeError(f'{table} {row_id} has component_ids {ids}.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.029.pending')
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
            columns = {t: [r[1] for r in db.execute(f'PRAGMA table_info({t})')]
                       for t in ('diagrams', 'components')}
            if version == 29:
                if any('component_ids' not in c for c in columns.values()):
                    raise ValueError('Schema 29 is missing component_ids.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 29}
            if version != 28:
                raise ValueError(f'Expected schema 28, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            guard_sql = db.execute('SELECT sql FROM sqlite_master WHERE name=?', (GUARD,)).fetchone()[0]

            print('Fingerprinting existing rows...', flush=True)
            before = {}
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                       "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
                if table in UNCHANGED_EXCEPT:
                    continue
                max_rowid = db.execute(f'SELECT max(rowid) FROM "{table}"').fetchone()[0] or 0
                before[table] = (*fingerprint(db, table, max_rowid), max_rowid)
            base = {t: (c, content(db, t, c)) for t, c in columns.items()}
            diagram_sets, component_sets = link_sets(db)

            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=29;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 29:
                    raise ValueError('Could not set schema.sql version to 29.')

            print('Adding columns and log triggers...', flush=True)
            for statement in DDL:
                db.execute(statement)
            saved_diagrams = {did: db.execute('SELECT diagram_id,name,body FROM diagrams WHERE diagram_id=?',
                                              (did,)).fetchone() for did in diagram_sets}
            saved_components = {cid: db.execute('SELECT component_id,name,body,Macro FROM components '
                                                'WHERE component_id=?', (cid,)).fetchone()
                                for cid in component_sets}
            diagram_links = db.execute('SELECT diagram_id, component_id FROM diagram_components').fetchall()
            component_links = db.execute('SELECT component_id, referenced_component_id '
                                         'FROM component_components').fetchall()

            print(f'Replacing {len(diagram_sets)} diagrams and {len(component_sets)} components '
                  '(audited; reference guard lifted inside this transaction)...', flush=True)
            db.execute(f'DROP TRIGGER {GUARD}')
            db.execute('DELETE FROM diagram_components')
            db.execute('DELETE FROM component_components')
            for did in sorted(diagram_sets):
                db.execute('DELETE FROM diagrams WHERE diagram_id=?', (did,))
            order = dependency_order(component_sets)
            for cid in reversed(order):
                db.execute('DELETE FROM components WHERE component_id=?', (cid,))
            for cid in order:
                db.execute('INSERT INTO components(component_id,name,body,Macro,component_ids) '
                           'VALUES (?,?,?,?,?)', (*saved_components[cid], encode(component_sets[cid])))
            for did in sorted(diagram_sets):
                db.execute('INSERT INTO diagrams(diagram_id,name,body,component_ids) VALUES (?,?,?,?)',
                           (*saved_diagrams[did], encode(diagram_sets[did])))
            db.executemany('INSERT INTO component_components(component_id,referenced_component_id) '
                           'VALUES (?,?)', component_links)
            db.executemany('INSERT INTO diagram_components(diagram_id,component_id) VALUES (?,?)',
                           diagram_links)
            db.execute(guard_sql)
            db.execute('PRAGMA user_version=29')

            print('Verifying rows, sets, links, guard, keys, integrity and schema...', flush=True)
            verify(db, before, expected, diagram_sets, component_sets, base, guard_sql)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 29, 'diagrams_with_components': len(diagram_sets),
            'components_with_dependencies': len(component_sets),
            'link_rows_restored': len(diagram_links) + len(component_links),
            'guard_restored': True, 'other_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
