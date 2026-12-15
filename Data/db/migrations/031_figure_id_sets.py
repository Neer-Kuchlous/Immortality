"""Replace the four figure link tables with figure_ids sets (schema 30 -> 31).

nuggets, solutions, raw_problems and raw_solutions gain figure_ids: a JSON
array of figure UUIDs (an unordered set, stored sorted and lowercase), default
'[]', recorded in their insert/delete audit events. Triggers: inserted rows may
list only distinct lowercase UUIDs of existing figures; a figure listed by any
row cannot be deleted. The rows of nugget_figures, solution_figures,
raw_problem_figures and raw_solution_figures are deleted (audited), the tables
dropped, and each owner that had links is replaced by audited delete/insert
with its figure_ids set. Rows referencing an owner (solutions, group
memberships, competition/book links) are taken apart outside-in and rebuilt
inside-out unchanged. Transactional, foreign keys on, no backup directories;
the exact DDL is appended to schema.sql. Run with --apply.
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
    'nugget_figures': ('nuggets', 'nugget_id'),
    'solution_figures': ('solutions', 'solution_id'),
    'raw_problem_figures': ('raw_problems', 'nugget_id'),
    'raw_solution_figures': ('raw_solutions', 'solution_id'),
}
OWNERS = {  # owner -> (audit table, logged columns)
    'nuggets': ('changelog', ['nugget_id', 'name', 'type', 'body']),
    'solutions': ('changelog', ['solution_id', 'problem_id', 'name', 'body']),
    'raw_problems': ('catalog_changelog', ['nugget_id', 'name', 'type', 'body']),
    'raw_solutions': ('catalog_changelog', ['solution_id', 'problem_id', 'name', 'body']),
}
# Tables whose rows may be taken apart and rebuilt (compared by content, not rowid).
REBUILT = set(OWNERS) | {'competitions_links', 'book_links', 'representative_groups',
                         'representative_group_members'}
H = '[0-9a-f]'
UUID_GLOB = '-'.join(H * n for n in (8, 4, 4, 4, 12))
COLUMN = ("figure_ids TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(figure_ids) "
          "AND json_type(figure_ids) = 'array')")


def log_trigger(table, action):
    audit, columns = OWNERS[table]
    ref = 'NEW' if action == 'INSERT' else 'OLD'
    fields = ', '.join(f"'{c}', {ref}.{c}" for c in columns)
    return (f"CREATE TRIGGER {table}_log_{action.lower()} AFTER {action} ON {table}\nBEGIN\n"
            f"    INSERT INTO {audit} (table_name, action, record)\n"
            f"    VALUES ('{table}', '{action}', json_object({fields}, "
            f"'figure_ids', json({ref}.figure_ids)));\nEND")


def valid_trigger(table):
    return (f"CREATE TRIGGER {table}_figure_ids_valid BEFORE INSERT ON {table}\n"
            f"WHEN json_valid(NEW.figure_ids) AND json_type(NEW.figure_ids) = 'array' AND (\n"
            f"  EXISTS (SELECT 1 FROM json_each(NEW.figure_ids) WHERE type <> 'text'\n"
            f"    OR value NOT GLOB '{UUID_GLOB}'\n"
            f"    OR NOT EXISTS (SELECT 1 FROM figures f WHERE f.figure_id = value))\n"
            f"  OR (SELECT count(*) FROM json_each(NEW.figure_ids))\n"
            f"     <> (SELECT count(DISTINCT value) FROM json_each(NEW.figure_ids)))\n"
            f"BEGIN SELECT RAISE(ABORT, 'figure_ids must list distinct lowercase UUIDs of existing figures'); END")


GUARD = ("CREATE TRIGGER figures_listed_no_delete BEFORE DELETE ON figures\nWHEN "
         + '\n  OR '.join(f"EXISTS (SELECT 1 FROM {t} o, json_each(o.figure_ids) j\n"
                          f"             WHERE o.figure_ids <> '[]' AND j.value = lower(OLD.figure_id))"
                          for t in OWNERS)
         + "\nBEGIN SELECT RAISE(ABORT, 'Figure is still listed in figure_ids'); END")

DDL = [f'DROP TABLE {table}' for table in LINKS]
for _table in OWNERS:
    DDL.append(f'ALTER TABLE {_table} ADD COLUMN {COLUMN}')
    for _action in ('INSERT', 'DELETE'):
        DDL.append(f'DROP TRIGGER {_table}_log_{_action.lower()}')
        DDL.append(log_trigger(_table, _action))
    DDL.append(valid_trigger(_table))
DDL.append(GUARD)
MARKER = '-- Figure ID sets replace figure link tables (schema 31).'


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


def content_digest(db, table):
    """Order- and rowid-independent digest of a table's rows, ignoring figure_ids."""
    cursor = db.execute(f'SELECT * FROM "{table}"')
    keep = [i for i, d in enumerate(cursor.description) if d[0] != 'figure_ids']
    rows = sorted(hashlib.sha256(repr(tuple(r[i] for i in keep)).encode()).digest() for r in cursor)
    return len(rows), hashlib.sha256(b''.join(rows)).hexdigest()


def referrers(db, table):
    found = []
    for (child,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        for key in db.execute(f'PRAGMA foreign_key_list("{child}")').fetchall():
            if key[2] == table:
                found.append((child, key[3], key[4]))
    return found


def replace_row(db, table, rowid, changes):
    """Audited delete/reinsert of one row; dependents taken apart and rebuilt unchanged.
    (A frozen copy of figures.replace_row, so this migration stays reproducible.)"""
    saved, seen = [], set()
    def take_apart(name, row_id):
        if (name, row_id) in seen:
            return
        seen.add((name, row_id))
        cursor = db.execute(f'SELECT * FROM "{name}" WHERE rowid=?', (row_id,))
        values = dict(zip([d[0] for d in cursor.description], cursor.fetchone()))
        for child, column, parent_column in referrers(db, name):
            for (child_id,) in db.execute(f'SELECT rowid FROM "{child}" WHERE "{column}"=?',
                                          (values[parent_column],)).fetchall():
                take_apart(child, child_id)
        saved.append((name, values))
        db.execute(f'DELETE FROM "{name}" WHERE rowid=?', (row_id,))
    take_apart(table, rowid)
    saved[-1][1].update(changes)
    for name, values in reversed(saved):
        columns = list(values)
        db.execute(f'INSERT INTO "{name}" ({",".join(chr(34) + c + chr(34) for c in columns)}) '
                   f'VALUES ({",".join("?" * len(columns))})', [values[c] for c in columns])
    return [name for name, _ in saved]


def encode(ids):
    return json.dumps(sorted(ids), separators=(',', ':'))


def verify(db, before, rebuilt, expected, sets):
    if db.execute('PRAGMA user_version').fetchone()[0] != 31:
        raise RuntimeError('Expected schema version 31.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    for table, (count, digest, max_rowid) in before.items():
        if fingerprint(db, table, max_rowid) != (count, digest):
            raise RuntimeError(f'Existing rows changed in {table}.')
    for table, digest in rebuilt.items():
        if content_digest(db, table) != digest:
            raise RuntimeError(f'Rows of {table} were not rebuilt exactly.')
    for table, (_, key) in ((o, LINKS[l]) for l in LINKS for o in [LINKS[l][0]]):
        for row_id, ids in db.execute(f"SELECT lower({key}), figure_ids FROM {table} WHERE figure_ids<>'[]'"):
            if ids != encode(sets.get((table, row_id), ())):
                raise RuntimeError(f'{table} {row_id} has unexpected figure_ids {ids}.')
        if sum(1 for k in sets if k[0] == table) != db.execute(
                f"SELECT count(*) FROM {table} WHERE figure_ids<>'[]'").fetchone()[0]:
            raise RuntimeError(f'{table} is missing figure_ids.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    db.execute('SAVEPOINT guard_check')
    try:
        for (table, _), ids in list(sets.items())[:1]:
            figure = sorted(ids)[0]
            try:
                db.execute('DELETE FROM figures WHERE figure_id=?', (figure,))
            except sqlite3.IntegrityError:
                pass
            else:
                raise RuntimeError(f'Guard allowed deleting listed figure {figure}.')
        try:
            db.execute("INSERT INTO nuggets(nugget_id,name,type,body,figure_ids) VALUES(?,?,?,?,?)",
                       ('00000000-0000-4000-8000-000000000031', 'probe', 'idea', '',
                        '["00000000-0000-4000-8000-000000000999"]'))
        except sqlite3.IntegrityError:
            pass
        else:
            raise RuntimeError('Guard accepted an unknown figure UUID.')
    finally:
        db.execute('ROLLBACK TO guard_check')
        db.execute('RELEASE guard_check')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.031.pending')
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
            if version == 31:
                if set(LINKS) & names or 'figures_listed_no_delete' not in names:
                    raise ValueError('Schema 31 has unexpected figure-link objects.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 31}
            if version != 30:
                raise ValueError(f'Expected schema 30, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            sets = {}
            for link, (owner, key) in LINKS.items():
                for owner_id, figure_id in db.execute(f'SELECT lower({key}), lower(figure_id) FROM {link}'):
                    sets.setdefault((owner, owner_id), set()).add(figure_id)
            counts = {link: db.execute(f'SELECT count(*) FROM {link}').fetchone()[0] for link in LINKS}

            print('Fingerprinting existing rows...', flush=True)
            before = {}
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                       "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
                if table in LINKS or table in REBUILT:
                    continue
                max_rowid = db.execute(f'SELECT max(rowid) FROM "{table}"').fetchone()[0] or 0
                before[table] = (*fingerprint(db, table, max_rowid), max_rowid)
            rebuilt = {table: content_digest(db, table) for table in sorted(REBUILT)}

            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=31;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 31:
                    raise ValueError('Could not set schema.sql version to 31.')

            print('Deleting link rows (audited), dropping link tables, adding figure_ids...', flush=True)
            for link in LINKS:
                db.execute(f'DELETE FROM {link}')
            for statement in DDL:
                db.execute(statement)
            print(f'Setting figure_ids on {len(sets)} rows (dependents rebuilt)...', flush=True)
            touched = {}
            # Solutions before problems, so a problem's rebuild restores updated solutions.
            for (owner, owner_id), ids in sorted(sets.items(), key=lambda item: 'problem' in item[0][0]):
                key = next(k for o, k in LINKS.values() if o == owner)
                rowid = db.execute(f'SELECT rowid FROM {owner} WHERE {key}=?', (owner_id,)).fetchone()[0]
                for name in replace_row(db, owner, rowid, {'figure_ids': encode(ids)}):
                    touched[name] = touched.get(name, 0) + 1
            db.execute('PRAGMA user_version=31')
            print('Verifying rows, sets, keys, integrity, schema and guards...', flush=True)
            verify(db, before, rebuilt, expected, sets)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 31, 'dropped': counts, 'rows_with_figures': len(sets),
            'rows_replaced': touched, 'guard': 'figures_listed_no_delete',
            'other_rows_and_history_preserved': True, 'foreign_keys': 'ok',
            'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
