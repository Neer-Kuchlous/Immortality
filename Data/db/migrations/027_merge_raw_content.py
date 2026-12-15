"""Merge competition and book raw content (schema 26 -> 27).

raw_comp_problems/raw_book_problems -> raw_problems and
raw_comp_solutions/raw_book_solutions -> raw_solutions; the four diagram link
tables become raw_problem_diagrams/raw_solution_diagrams. There is no origin
column: competitions_links and book_links (now referencing raw_problems)
record where a problem comes from, and a problem may have both. Competition
rows keep their rowids through ALTER TABLE RENAME; book rows move by audited
delete/insert with unchanged UUIDs, bodies and links. Historical audit rows keep
their old table names. The exact DDL is appended to schema.sql. Transactional,
foreign keys on, no backup directories. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
RENAMES = {  # Longer names first: replacements run in this order.
    'raw_comp_problem_diagrams': 'raw_problem_diagrams',
    'raw_comp_solution_diagrams': 'raw_solution_diagrams',
    'raw_comp_problems': 'raw_problems',
    'raw_comp_solutions': 'raw_solutions',
}
BOOK_TABLES = ('raw_book_problem_diagrams', 'raw_book_solution_diagrams',
               'raw_book_solutions', 'raw_book_problems')
MOVES = [  # (old book table, new table, columns), in insertion order.
    ('raw_book_problems', 'raw_problems', ('nugget_id', 'name', 'type', 'body')),
    ('raw_book_solutions', 'raw_solutions', ('solution_id', 'problem_id', 'name', 'body')),
    ('raw_book_problem_diagrams', 'raw_problem_diagrams', ('nugget_id', 'diagram_id')),
    ('raw_book_solution_diagrams', 'raw_solution_diagrams', ('solution_id', 'diagram_id')),
    ('book_links', 'book_links', ('problem_id', 'book_id', 'path')),
]
EXCLUSIVE = [  # Problem/solution UUIDs stay unique across ordinary and raw content.
    ('nuggets_exclusive_id', 'nuggets', 'raw_problems', 'nugget_id'),
    ('raw_problems_exclusive_id', 'raw_problems', 'nuggets', 'nugget_id'),
    ('solutions_exclusive_id', 'solutions', 'raw_solutions', 'solution_id'),
    ('raw_solutions_exclusive_id', 'raw_solutions', 'solutions', 'solution_id'),
]
MARKER = '-- Merged raw content (schema 27).'


def replace_all(text, mapping):
    for old, new in mapping.items():
        text = text.replace(old, new)
    return text


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    # ALTER TABLE quotes renamed identifiers; CREATE statements may not.
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def fingerprint(db, table, max_rowid=None):
    digest, count = hashlib.sha256(), 0
    where = '' if max_rowid is None else f' WHERE rowid<={int(max_rowid)}'
    for row in db.execute(f'SELECT rowid,* FROM "{table}"{where} ORDER BY rowid'):
        encoded = repr(tuple(row)).encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        count += 1
    return count, digest.hexdigest()


def merge_ddl(db):
    """Statements for the schema change, derived from the schema-26 definitions.

    Run after the book tables are emptied; schema.sql records the same text.
    """
    def sql_of(name):
        row = db.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()
        if not row:
            raise ValueError(f'Missing schema object {name}')
        return row[0]

    def owned(table, skip=()):
        return [(kind, name, sql) for kind, name, sql in db.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') "
            "AND sql IS NOT NULL ORDER BY CASE type WHEN 'index' THEN 0 ELSE 1 END,name", (table,))
            if name not in skip]

    exclusive_old = ['nuggets_exclusive_id', 'solutions_exclusive_id',
                     'raw_comp_problems_exclusive_id', 'raw_comp_solutions_exclusive_id']
    book_links = [sql_of('book_links')] + [sql for _, _, sql in owned('book_links')]
    renamed = [obj for table in RENAMES for obj in owned(table, exclusive_old)]

    ddl = [f'DROP TRIGGER "{name}"' for name in exclusive_old + ['book_links_require_problem']]
    ddl += ['DROP TABLE book_links'] + [f'DROP TABLE {table}' for table in BOOK_TABLES]
    ddl += [f'ALTER TABLE {old} RENAME TO {new}' for old, new in RENAMES.items()]
    # SQLite rewrites references but not owned object names or audit literals.
    ddl += [f'DROP {kind.upper()} "{name}"' for kind, name, _ in renamed]
    ddl += [replace_all(sql, RENAMES) for _, _, sql in renamed]
    for name, table, other, key in EXCLUSIVE:
        ddl.append(f'''CREATE TRIGGER {name} BEFORE INSERT ON {table}
WHEN EXISTS(SELECT 1 FROM {other} WHERE {key}=NEW.{key})
BEGIN SELECT RAISE(ABORT, 'UUID already belongs to another content table'); END''')
    ddl += [sql.replace('"raw_book_problems"', 'raw_problems').replace('raw_book_problems', 'raw_problems')
            for sql in book_links]
    return ddl


def verify(db, before, book_rows, expected):
    if db.execute('PRAGMA user_version').fetchone()[0] != 27:
        raise RuntimeError('Expected schema version 27.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
    if any(old in name for name in names for old in (*RENAMES, 'raw_book_')):
        raise RuntimeError('An obsolete raw table or object remains.')
    for table, (count, digest, max_rowid) in before.items():
        if fingerprint(db, RENAMES.get(table, table), max_rowid)[1] != digest:
            raise RuntimeError(f'Existing rows changed in {table}.')
    for old, new, columns in MOVES:
        got = sorted(db.execute(f'SELECT {",".join(columns)} FROM {new} WHERE rowid>?',
                                (book_rows[old][1],)).fetchall())
        if got != sorted(book_rows[old][0]):
            raise RuntimeError(f'Moved rows differ for {old}.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.027.pending')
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
        db.execute('PRAGMA legacy_alter_table=OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version == 27:
                if not {'raw_problems', 'raw_solutions'} <= names or set(RENAMES) & names:
                    raise ValueError('Schema 27 has unexpected raw tables.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 27}
            if version != 26:
                raise ValueError(f'Expected schema 26, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if not {*RENAMES, *BOOK_TABLES} <= names or set(RENAMES.values()) & names:
                raise ValueError('Unexpected raw tables; refusing to overwrite.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            print('Fingerprinting existing rows...', flush=True)
            moved_from = {old for old, _, _ in MOVES}
            before = {}
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                       "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
                if table in moved_from and table != 'book_links':
                    continue  # Emptied and dropped; verified as moved rows instead.
                max_rowid = db.execute(f'SELECT max(rowid) FROM "{table}"').fetchone()[0] or 0
                if table == 'book_links':
                    max_rowid = 0  # Every book link is moved.
                count, digest = fingerprint(db, table, max_rowid)
                before[table] = (count, digest, max_rowid)
            # Moved rows land after the existing rows of their destination table
            # (book_links is rebuilt, so all of its rows are new).
            inverse = {new: old for old, new in RENAMES.items()}
            book_rows = {}
            for old, new, columns in MOVES:
                rows = db.execute(f'SELECT {",".join(columns)} FROM {old} ORDER BY rowid').fetchall()
                limit = 0 if new == 'book_links' else before[inverse[new]][2]
                book_rows[old] = (rows, limit)

            print('Moving book rows out (audited deletes)...', flush=True)
            for old in ('raw_book_problem_diagrams', 'raw_book_solution_diagrams', 'book_links',
                        'raw_book_solutions', 'raw_book_problems'):
                db.execute(f'DELETE FROM {old}')

            ddl = merge_ddl(db)
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl) + ';\n\nPRAGMA user_version=27;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.execute('PRAGMA foreign_keys=ON')
                fresh.execute('PRAGMA legacy_alter_table=OFF')
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 27:
                    raise ValueError('Could not set schema.sql version to 27.')
            for statement in ddl:
                db.execute(statement)
            db.execute('PRAGMA user_version=27')

            print('Moving book rows in (audited inserts)...', flush=True)
            for old, new, columns in MOVES:
                db.executemany(f'INSERT INTO {new}({",".join(columns)}) VALUES({",".join("?" * len(columns))})',
                               book_rows[old][0])

            print('Verifying rows, history, keys, integrity and schema...', flush=True)
            verify(db, before, book_rows, expected)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 27,
            'renamed': RENAMES, 'dropped': list(BOOK_TABLES),
            'moved_book_rows': {old: len(rows) for old, (rows, _) in book_rows.items()},
            'raw_problems': before['raw_comp_problems'][0] + len(book_rows['raw_book_problems'][0]),
            'raw_solutions': before['raw_comp_solutions'][0] + len(book_rows['raw_book_solutions'][0]),
            'existing_rows_and_history_preserved': True,
            'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
