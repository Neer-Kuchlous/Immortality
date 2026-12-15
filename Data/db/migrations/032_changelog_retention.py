"""Merge changelog and catalog_changelog into one size-capped changelog (schema 31 -> 32).

Every event of both logs is put in one order (occurred_at, then changelog
before catalog_changelog, then old change_id) and numbered 1..N; that number
is the new change_id. The new changelog has a stored `bytes` column (UTF-8
length of occurred_at, table_name, action and record) and a one-row
changelog_retention table holding limit_bytes (500 MB), target_bytes (450 MB),
the running total_bytes and prune_through. When an insert takes the total over
limit_bytes, the oldest events are deleted until it is at most target_bytes;
lowering the limit prunes immediately. Only events up to prune_through may be
deleted; updates and replacement writes stay blocked. This migration keeps
only the newest events that fit in target_bytes (older ones are not copied).
Every audit trigger is recreated to write to changelog. Transactional, foreign
keys on; the exact DDL is appended to schema.sql. Run with --apply; VACUUM
afterwards to give the space back to the file system.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

DATA = Path(__file__).resolve().parents[2]
LOGS = ('changelog', 'catalog_changelog')
LIMIT, TARGET = 500_000_000, 450_000_000
BYTES = ('length(CAST(occurred_at AS BLOB)) + length(CAST(table_name AS BLOB)) + '
         'length(CAST(action AS BLOB)) + length(CAST(record AS BLOB))')
PRUNE = '''UPDATE changelog_retention SET prune_through = (
        SELECT max(change_id) FROM (
            SELECT change_id, sum(bytes) OVER (ORDER BY change_id DESC) AS newer FROM changelog)
        WHERE newer > changelog_retention.target_bytes)
    WHERE total_bytes > limit_bytes;
    DELETE FROM changelog WHERE change_id <= (SELECT prune_through FROM changelog_retention);'''
LOG_DDL = [
    f'''CREATE TABLE changelog_merged (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    table_name TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('INSERT', 'DELETE')),
    record TEXT NOT NULL CHECK (json_valid(record) AND json_type(record) = 'object'),
    bytes INTEGER NOT NULL GENERATED ALWAYS AS ({BYTES}) STORED
)''',
]
AFTER_COPY = [
    'DROP TABLE changelog',
    'DROP TABLE catalog_changelog',
    'ALTER TABLE changelog_merged RENAME TO changelog',
    'CREATE INDEX changelog_bytes ON changelog(change_id, bytes)',
    '''CREATE TABLE changelog_retention (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    limit_bytes INTEGER NOT NULL CHECK (limit_bytes > 0),
    target_bytes INTEGER NOT NULL CHECK (target_bytes > 0 AND target_bytes <= limit_bytes),
    total_bytes INTEGER NOT NULL CHECK (total_bytes >= 0),
    prune_through INTEGER NOT NULL DEFAULT 0
)''',
    '''CREATE TRIGGER changelog_retention_no_delete BEFORE DELETE ON changelog_retention
BEGIN SELECT RAISE(ABORT, 'The changelog retention row is required'); END''',
    '''CREATE TRIGGER changelog_no_update BEFORE UPDATE ON changelog
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only'); END''',
    '''CREATE TRIGGER changelog_no_replace BEFORE INSERT ON changelog
WHEN EXISTS (SELECT 1 FROM changelog WHERE change_id = NEW.change_id)
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only'); END''',
    '''CREATE TRIGGER changelog_no_delete BEFORE DELETE ON changelog
WHEN OLD.change_id > (SELECT prune_through FROM changelog_retention)
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only; retention pruning deletes the oldest events'); END''',
    f'''CREATE TRIGGER changelog_count_insert AFTER INSERT ON changelog
BEGIN
    UPDATE changelog_retention SET total_bytes = total_bytes + NEW.bytes;
    {PRUNE}
END''',
    '''CREATE TRIGGER changelog_count_delete AFTER DELETE ON changelog
BEGIN UPDATE changelog_retention SET total_bytes = total_bytes - OLD.bytes; END''',
    f'''CREATE TRIGGER changelog_retention_limit AFTER UPDATE OF limit_bytes, target_bytes ON changelog_retention
BEGIN
    {PRUNE}
END''',
]
def retention_row():
    return ('INSERT INTO changelog_retention(id, limit_bytes, target_bytes, total_bytes, prune_through)\n'
            f'SELECT 1, {LIMIT}, {TARGET}, coalesce(sum(bytes), 0), coalesce(min(change_id) - 1, 0) FROM changelog')


MARKER = '-- One size-capped changelog replaces changelog and catalog_changelog (schema 32).'


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def fingerprint(db, table):
    digest, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
        encoded = repr(tuple(row)).encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        count += 1
    return count, digest.hexdigest()


def log_digest(rows):
    digest, count = hashlib.sha256(), 0
    for row in rows:
        encoded = repr(tuple(row)).encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        count += 1
    return count, digest.hexdigest()


def writer_triggers(db):
    """Triggers outside the logs whose bodies write to either log, with retargeted SQL."""
    found = []
    for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' "
                                "AND tbl_name NOT IN ('changelog','catalog_changelog') ORDER BY name"):
        if re.search(r'\b(catalog_)?changelog\b', sql):
            found.append((name, re.sub(r'\bcatalog_changelog\b', 'changelog', sql)))
    return found


def ddl_for(db):
    triggers = writer_triggers(db)
    own = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' "
                                    "AND tbl_name IN ('changelog','catalog_changelog') ORDER BY name")]
    before = [f'DROP TRIGGER {name}' for name in own] + [f'DROP TRIGGER {name}' for name, _ in triggers]
    after = AFTER_COPY + [sql for _, sql in triggers]
    return before, after


def plan(db):
    """Merged order and the newest suffix that fits in TARGET bytes."""
    events = db.execute(f'''SELECT src, change_id, bytes FROM (
            SELECT occurred_at, 0 AS src, change_id, {BYTES} AS bytes FROM changelog
            UNION ALL SELECT occurred_at, 1, change_id, {BYTES} FROM catalog_changelog)
        ORDER BY occurred_at, src, change_id''').fetchall()
    kept, total = len(events), 0
    while kept > 0 and total + events[kept - 1][2] <= TARGET:
        kept -= 1
        total += events[kept][2]
    return events, kept, total


def kept_rows(db):
    return db.execute(kept_rows_sql())


def verify(db, before, expected, kept_digest, first):
    if db.execute('PRAGMA user_version').fetchone()[0] != 32:
        raise RuntimeError('Expected schema version 32.')
    if schema_signature(db) != expected:
        raise RuntimeError('Live schema and schema.sql differ.')
    for table, value in before.items():
        if fingerprint(db, table) != value:
            raise RuntimeError(f'Rows changed in {table}.')
    if log_digest(db.execute('SELECT change_id, occurred_at, table_name, action, record '
                             'FROM changelog ORDER BY change_id')) != kept_digest:
        raise RuntimeError('Merged changelog does not match the kept events.')
    limit, target, total, through = db.execute(
        'SELECT limit_bytes, target_bytes, total_bytes, prune_through FROM changelog_retention').fetchone()
    actual, low = db.execute('SELECT sum(bytes), min(change_id) FROM changelog').fetchone()
    if (limit, target, total, through, low) != (LIMIT, TARGET, actual, first - 1, first) or total > TARGET:
        raise RuntimeError('Retention bookkeeping is wrong.')
    if db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%catalog_changelog%'").fetchone():
        raise RuntimeError('Something still refers to catalog_changelog.')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed.')
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise RuntimeError('Database integrity check failed.')
    db.execute('SAVEPOINT probe')
    try:
        newest = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
        db.execute("INSERT INTO books(book_id, name) VALUES ('00000000-0000-4000-8000-000000000032', 'probe')")
        row = db.execute('SELECT change_id, table_name, action FROM changelog ORDER BY change_id DESC LIMIT 1').fetchone()
        if row != (newest + 1, 'books', 'INSERT'):
            raise RuntimeError(f'Catalog audit did not reach changelog: {row}.')
        for statement in ('DELETE FROM changelog WHERE change_id = ?', 'UPDATE changelog SET action = action WHERE change_id = ?'):
            try:
                db.execute(statement, (newest,))
            except sqlite3.IntegrityError:
                pass
            else:
                raise RuntimeError('Changelog accepted a direct write.')
        oldest = db.execute('SELECT bytes FROM changelog ORDER BY change_id LIMIT 2').fetchall()
        total = db.execute('SELECT total_bytes FROM changelog_retention').fetchone()[0]
        db.execute('UPDATE changelog_retention SET limit_bytes = ?, target_bytes = ?',
                   (total - 1, total - oldest[0][0] - oldest[1][0]))
        if db.execute('SELECT min(change_id), (SELECT total_bytes FROM changelog_retention) = sum(bytes) '
                      'FROM changelog').fetchone() != (first + 2, 1):
            raise RuntimeError('Lowering the limit did not prune exactly the two oldest events.')
    finally:
        db.execute('ROLLBACK TO probe')
        db.execute('RELEASE probe')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.032.pending')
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
            if version == 32:
                if 'catalog_changelog' in names or 'changelog_retention' not in names:
                    raise ValueError('Schema 32 has unexpected changelog objects.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 32}
            if version != 31:
                raise ValueError(f'Expected schema 31, found {version}.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys.')

            print('Fingerprinting other tables...', flush=True)
            before = {table: fingerprint(db, table) for (table,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','catalog_changelog') ORDER BY name").fetchall()}
            counts = {log: db.execute(f'SELECT count(*), sum({BYTES}) FROM {log}').fetchone() for log in LOGS}
            events, kept, kept_bytes = plan(db)
            db.execute('CREATE TEMP TABLE kept (seq INTEGER PRIMARY KEY, src INTEGER NOT NULL, old_id INTEGER NOT NULL)')
            db.executemany('INSERT INTO temp.kept VALUES (?,?,?)',
                           ((i + 1, src, old) for i, (src, old, _) in enumerate(events) if i >= kept))
            first = kept + 1
            print(f'Keeping the newest {len(events) - kept} of {len(events)} events '
                  f'({kept_bytes / 1e6:.1f} MB); hashing them...', flush=True)
            kept_digest = log_digest(kept_rows(db))

            drop, create = ddl_for(db)
            ddl = drop + LOG_DDL + create
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(ddl + [retention_row()]) + ';\n\nPRAGMA user_version=32;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)
                if fresh.execute('PRAGMA user_version').fetchone()[0] != 32:
                    raise ValueError('Could not set schema.sql version to 32.')

            print('Merging the logs...', flush=True)
            for statement in drop + LOG_DDL:
                db.execute(statement)
            db.execute('INSERT INTO changelog_merged(change_id, occurred_at, table_name, action, record) '
                       'SELECT * FROM (' + kept_rows_sql() + ')')
            for statement in create:
                db.execute(statement)
            db.execute(retention_row())
            db.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'changelog'", (len(events),))
            db.execute('DROP TABLE temp.kept')
            db.execute('PRAGMA user_version=32')
            print('Verifying rows, merged log, bookkeeping, keys, integrity, schema and triggers...', flush=True)
            verify(db, before, expected, kept_digest, first)
            schema_attempted = True
            atomic_text(schema_path, updated)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_attempted:
                atomic_text(schema_path, original)
            raise
    return {'schema_version': 32,
            'before': {log: {'events': n, 'bytes': b or 0} for log, (n, b) in counts.items()},
            'merged_events': len(events), 'pruned_events': kept,
            'kept_events': len(events) - kept, 'kept_bytes': kept_bytes,
            'oldest_kept_change_id': first, 'limit_bytes': LIMIT, 'target_bytes': TARGET,
            'retargeted_triggers': len(create) - len(AFTER_COPY),
            'other_tables_preserved': True, 'foreign_keys': 'ok', 'quick_check': 'ok',
            'schema_matches': True}


def kept_rows_sql():
    return ('SELECT m.seq, l.occurred_at, l.table_name, l.action, l.record '
            'FROM temp.kept m JOIN changelog l ON m.src = 0 AND l.change_id = m.old_id '
            'UNION ALL SELECT m.seq, l.occurred_at, l.table_name, l.action, l.record '
            'FROM temp.kept m JOIN catalog_changelog l ON m.src = 1 AND l.change_id = m.old_id '
            'ORDER BY 1')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
