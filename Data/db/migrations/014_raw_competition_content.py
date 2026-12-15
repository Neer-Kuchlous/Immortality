"""Move competition content into raw tables without changing UUIDs or text.

One-time schema 13 -> 14 migration, not a compiler dependency. Requires --apply.
Keeps foreign keys enabled and all original audit history. New raw-table events
use catalog_changelog, like the existing figure tables.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))
from catalog import execute_script

SPLIT = {
    'nuggets': ('raw_problems', 'nugget_id'),
    'solutions': ('raw_solutions', 'solution_id'),
    'nugget_diagrams': ('raw_problem_diagrams', 'nugget_id'),
    'solution_diagrams': ('raw_solution_diagrams', 'solution_id'),
    'nugget_figures': ('raw_problem_figures', 'nugget_id'),
    'solution_figures': ('raw_solution_figures', 'solution_id'),
}


def objects(db, table):
    return db.execute("SELECT type,name,sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL "
                      "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END,name", (table,)).fetchall()


def replace_names(sql, mapping):
    return re.sub(r'\b(' + '|'.join(map(re.escape, sorted(mapping, key=len, reverse=True))) + r')\b',
                  lambda m: mapping[m[0]], sql)


def schema_changes(db):
    create = []
    for old, (new, _) in SPLIT.items():
        definitions = objects(db, old)
        mapping = {old: new, 'changelog': 'catalog_changelog'}
        mapping.update({name: new + name[len(old):] for _, name, _ in definitions})
        if old != 'nuggets': mapping['nuggets'] = 'raw_problems'
        if old not in ('nuggets', 'solutions'): mapping['solutions'] = 'raw_solutions'
        create.extend(replace_names(sql, mapping) + ';' for _, _, sql in definitions)
    competition = ['DROP TABLE competition_problems;'] + [
        replace_names(sql, {'nuggets': 'raw_problems'}) + ';'
        for _, _, sql in objects(db, 'competition_problems')]
    unique = []
    for old in ('nuggets', 'solutions'):
        new, key = SPLIT[old]
        for table, other in ((old, new), (new, old)):
            unique.append(f'''CREATE TRIGGER {table}_exclusive_id BEFORE INSERT ON {table}
WHEN EXISTS(SELECT 1 FROM {other} WHERE {key}=NEW.{key})
BEGIN SELECT RAISE(ABORT, 'UUID already belongs to the other content table'); END;''')
    return '\n\n'.join(create), '\n\n'.join(competition), '\n\n'.join(unique)


def schema_signature(db):
    return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()


def digest_query(db, query, args=()):
    h = hashlib.sha256()
    for row in db.execute(query, args):
        value = repr(tuple(row)).encode('utf-8')
        h.update(len(value).to_bytes(8, 'big')); h.update(value)
    return h.hexdigest()


def fingerprint(db, tables, history_limits, merged=False):
    result = {}
    for table in tables:
        columns = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
        order = ','.join('"' + c + '"' for c in columns)
        query = f'SELECT * FROM "{table}"'
        args = ()
        if table in history_limits:
            query += ' WHERE change_id<=?'; args = (history_limits[table],)
        elif merged and table in SPLIT:
            query += f' UNION ALL SELECT * FROM {SPLIT[table][0]}'
        result[table] = digest_query(db, query + ' ORDER BY ' + order, args)
    return result


def verify(db, baseline, tables, limits, counts, expected_schema):
    if fingerprint(db, tables, limits, merged=True) != baseline:
        raise RuntimeError('Content, links, or existing history changed unexpectedly')
    for table, count in counts.items():
        if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] != count:
            raise RuntimeError('Moved row count mismatch: ' + table)
    for old in ('nuggets', 'solutions'):
        new, key = SPLIT[old]
        if db.execute(f'SELECT 1 FROM {old} JOIN {new} USING({key}) LIMIT 1').fetchone():
            raise RuntimeError('Content UUID exists in both tables')
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('Foreign key validation failed')
    if schema_signature(db) != expected_schema:
        raise RuntimeError('Live schema and schema.sql differ')


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.raw-migration.pending')
    try:
        with staged.open('w') as stream:
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def migrate(data=DATA):
    data = Path(data)
    schema_path = data / 'db/schema.sql'
    before_schema = schema_path.read_text()
    backup = None
    schema_written = False
    with closing(sqlite3.connect(data / 'db/content.db', timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 14:
                with closing(sqlite3.connect(':memory:')) as fresh:
                    fresh.executescript(before_schema)
                    if schema_signature(fresh) != schema_signature(db):
                        raise RuntimeError('Schema 14 does not match schema.sql')
                db.rollback(); return {'already_migrated': True}
            if version != 13: raise ValueError(f'Expected schema 13, found {version}')
            if db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'raw_%'").fetchone():
                raise ValueError('Unexpected existing raw tables; refusing to overwrite')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing database has broken foreign keys')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(before_schema)
                if schema_signature(fresh) != schema_signature(db):
                    raise ValueError('Existing schema.sql differs from live schema')
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            backup = data / '.backups' / ('raw-content-' + stamp)
            backup.mkdir(parents=True)
            atomic_text(backup / 'schema.sql', before_schema)
            # A reserved write lock prevents another writer changing this snapshot.
            print('Saving a consistent recovery backup...', flush=True)
            snapshot = backup / 'content.db'
            with closing(sqlite3.connect((data / 'db/content.db').resolve().as_uri()+'?mode=ro', uri=True)) as original:
                with closing(sqlite3.connect(snapshot)) as copied:
                    original.backup(copied)
            with snapshot.open('rb') as source, gzip.open(backup / 'content.db.gz', 'wb', compresslevel=1) as target:
                shutil.copyfileobj(source, target)
            snapshot.unlink()
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            limits = {t: db.execute(f'SELECT coalesce(max(change_id),0) FROM {t}').fetchone()[0]
                      for t in ('changelog', 'catalog_changelog')}
            print('Fingerprinting current content and history...', flush=True)
            baseline = fingerprint(db, tables, limits)
            create, competition, unique = schema_changes(db)
            after_schema = before_schema + '\n\n-- Competition content partition (schema 14).\n' + '\n\n'.join((create, competition, unique)) + '\nPRAGMA user_version=14;\n'
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(after_schema)
                expected_schema = schema_signature(fresh)
            db.execute('CREATE TEMP TABLE selected_problems(nugget_id TEXT PRIMARY KEY COLLATE NOCASE)')
            db.execute('INSERT INTO selected_problems SELECT DISTINCT problem_id FROM competition_problems')
            db.execute('CREATE TEMP TABLE selected_solutions(solution_id TEXT PRIMARY KEY COLLATE NOCASE)')
            db.execute('INSERT INTO selected_solutions SELECT solution_id FROM solutions WHERE problem_id IN (SELECT nugget_id FROM selected_problems)')
            db.execute('CREATE TEMP TABLE saved_memberships AS SELECT * FROM competition_problems')
            execute_script(db, create)
            counts = {}
            for old, (new, key) in SPLIT.items():
                selected = 'selected_problems' if key == 'nugget_id' else 'selected_solutions'
                db.execute(f'INSERT INTO {new} SELECT * FROM {old} WHERE {key} IN (SELECT {key} FROM {selected})')
                counts[new] = db.execute(f'SELECT count(*) FROM {new}').fetchone()[0]
            # Explicit delete/reinsert retains the membership audit trail.
            db.execute('DELETE FROM competition_problems')
            execute_script(db, competition)
            db.execute('INSERT INTO competition_problems SELECT * FROM saved_memberships')
            db.execute('DELETE FROM solutions WHERE solution_id IN (SELECT solution_id FROM selected_solutions)')
            db.execute('DELETE FROM nuggets WHERE nugget_id IN (SELECT nugget_id FROM selected_problems)')
            execute_script(db, unique)
            db.execute('PRAGMA user_version=14')
            print('Verifying all records, relationships, history, and schema...', flush=True)
            verify(db, baseline, tables, limits, counts, expected_schema)
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Database integrity check failed')
            # Restore schema.sql as well if commit fails. All DB changes are atomic.
            atomic_text(schema_path, after_schema); schema_written = True
            db.commit()
        except BaseException:
            db.rollback()
            if schema_written: atomic_text(schema_path, before_schema)
            raise
    report = {'moved': counts, 'backup': str(backup), 'schema_version': 14,
              'content_and_links_preserved': True, 'existing_history_preserved': True,
              'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}
    atomic_text(backup / 'migration-report.json', json.dumps(report, indent=2)+'\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
