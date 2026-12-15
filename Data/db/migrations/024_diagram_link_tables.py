"""Rename raw competition diagram links and add book diagram links (schema 23 -> 24).

raw_problem_diagrams -> raw_comp_problem_diagrams and raw_solution_diagrams ->
raw_comp_solution_diagrams, preserving every row, rowid, and audit record
(historical audit rows keep their original table names). Adds empty
raw_book_problem_diagrams(nugget_id, diagram_id) and
raw_book_solution_diagrams(solution_id, diagram_id) with the same constraints,
referencing raw_book_problems / raw_book_solutions. Transactional, foreign keys
enabled; schema.sql is updated atomically and restored on failure. Creates no
backup directories. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
RENAMES = {'raw_problem_diagrams': 'raw_comp_problem_diagrams',
           'raw_solution_diagrams': 'raw_comp_solution_diagrams'}
BOOK = {'raw_comp_problem_diagrams': 'raw_book_problem_diagrams',
        'raw_comp_solution_diagrams': 'raw_book_solution_diagrams',
        'raw_comp_problems': 'raw_book_problems',
        'raw_comp_solutions': 'raw_book_solutions'}
NEW_TABLES = ('raw_book_problem_diagrams', 'raw_book_solution_diagrams')
MARKER = '-- Book diagram links (schema 24).'


def replace_all(text, mapping):
    for old, new in mapping.items():
        text = text.replace(old, new)
    return text


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    result = []
    for kind, name, owner, sql in rows:
        # ALTER TABLE (here and in schemas 17/19) quotes renamed identifiers;
        # CREATE statements in schema.sql may omit the quotes.
        sql = sql.replace('"', '') if sql else sql
        result.append((kind, name, owner, sql))
    return result


def table_fingerprints(db):
    result = {}
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                               "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
        quoted = '"' + table.replace('"', '""') + '"'
        digest, count = hashlib.sha256(), 0
        for row in db.execute(f'SELECT rowid,* FROM {quoted} ORDER BY rowid'):
            encoded = repr(tuple(row)).encode('utf-8')
            digest.update(len(encoded).to_bytes(8, 'big'))
            digest.update(encoded)
            count += 1
        result[RENAMES.get(table, table)] = (count, digest.hexdigest())
    return result


def owned_objects(db, tables):
    return db.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE type IN ('index','trigger') "
        f"AND tbl_name IN ({','.join('?' * len(tables))}) AND sql IS NOT NULL "
        "ORDER BY CASE type WHEN 'index' THEN 0 ELSE 1 END,name", tables).fetchall()


def rename_tables(db):
    objects = owned_objects(db, tuple(RENAMES))
    for old, new in RENAMES.items():
        db.execute(f'ALTER TABLE "{old}" RENAME TO "{new}"')
    # SQLite rewrites references but not object names or audit string literals.
    for kind, name, sql in objects:
        db.execute(f'DROP {kind.upper()} "{name}"')
        db.execute(replace_all(sql, RENAMES))


def book_schema(db):
    """DDL for the book tables, derived from the (renamed) competition tables."""
    sql = ''
    for table in RENAMES.values():
        (definition,) = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                                   (table,)).fetchone()
        sql += replace_all(definition.replace('"' + table + '"', table), BOOK) + ';\n\n'
        for _, _, obj in owned_objects(db, (table,)):
            sql += replace_all(obj, BOOK) + ';\n\n'
    return sql + 'PRAGMA user_version=24;\n'


def verify(db, before, expected):
    after = table_fingerprints(db)
    for table in NEW_TABLES:
        if after.pop(table)[0] != 0:
            raise RuntimeError('New book diagram tables must be empty.')
    if after != before:
        raise RuntimeError('Existing rows, rowids, links, or audit history changed.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    if db.execute('PRAGMA user_version').fetchone()[0] != 24:
        raise RuntimeError('Expected schema version 24.')
    for _, name, _, sql in schema_signature(db):
        if any(old in name or (sql and old in sql) for old in RENAMES):
            raise RuntimeError('Obsolete diagram-link table reference remains.')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.024.pending')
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
                # schema.sql recorded no user_version for schemas 21-23; the
                # appended section restores it at 24, which verify() checks.
                if fresh.execute('PRAGMA user_version').fetchone()[0] not in (20, version):
                    raise ValueError('Existing schema versions differ.')
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version == 24:
                if not {*RENAMES.values(), *NEW_TABLES} <= names or set(RENAMES) & names:
                    raise ValueError('Schema 24 has unexpected diagram-link tables.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 24}
            if version != 23:
                raise ValueError(f'Expected schema 23, found {version}.')
            if not set(RENAMES) <= names or {*RENAMES.values(), *NEW_TABLES} & names:
                raise ValueError('Unexpected diagram-link tables; refusing to overwrite.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')
            print('Fingerprinting all rows and audit history...', flush=True)
            before = table_fingerprints(db)
            rename_tables(db)
            additions = book_schema(db)
            updated = replace_all(original, RENAMES).rstrip('\n') + '\n\n\n' + MARKER + '\n' + additions
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 24:
                    raise ValueError('Could not set schema.sql version to 24.')
            for statement in additions.split(';\n\n'):
                if statement.strip() and not statement.lstrip().startswith('PRAGMA'):
                    db.execute(statement)
            db.execute('PRAGMA user_version=24')
            print('Verifying preserved rows, new tables, and schema...', flush=True)
            verify(db, before, expected)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 24, 'renamed': RENAMES, 'created': list(NEW_TABLES),
            'preserved_counts': {new: before[new][0] for new in RENAMES.values()},
            'all_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
