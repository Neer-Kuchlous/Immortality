"""Move the curriculum out of the database into Data/.org/buckets.json (schema 34 -> 35).

buckets.json is {"sections": [{"section_id", "section", "topics": [{"topic_id",
"topic", "level", "details": [{"detail_id", "detail"}]}]}]}. Sections are in
position order, topics in (level, position) order within their section and
details in position order within their topic; positions were contiguous from
1, so the order is the position and no position fields are stored.

The file is written and read back first; it must reproduce every
curriculum row exactly. Then the curriculum rows are deleted (audited) and
curriculum_sections, curriculum_topics, curriculum_details and the
curriculum_buckets view are dropped, with the triggers that tied them to
representative groups: the three tier triggers checking that a group's
labels exist (user decision 2026-12-11: no ID check for now) and the three
that protected referenced labels. Group tiers keep their JSON shape check and
the representative_group_curriculum view. Foreign keys stay on; the exact DDL
is appended to schema.sql. Run with --apply.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DATA = Path(__file__).resolve().parents[2]
TABLES = ('curriculum_details', 'curriculum_topics', 'curriculum_sections')  # children first
MARKER = '-- Curriculum moved to Data/.org/buckets.json (schema 35).'
DDL = ([f'DROP TRIGGER representative_groups_curriculum_{tier}' for tier in ('primary', 'secondary', 'tertiary')]
       + [f'DROP TRIGGER {t}_protect_classifications' for t in reversed(TABLES)]
       + ['DROP VIEW curriculum_buckets']
       + [f'DROP TABLE {t}' for t in TABLES])


def schema_signature(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return [(kind, name, owner, sql.replace('"', '') if sql else sql) for kind, name, owner, sql in rows]


def fingerprint(db, table):
    h, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
        encoded = repr(tuple(row)).encode('utf-8')
        h.update(len(encoded).to_bytes(8, 'big'))
        h.update(encoded)
        count += 1
    return count, h.hexdigest()


def build(db):
    """Nested curriculum in display order; positions must be contiguous from 1."""
    sections = []
    for position, (sid, name, stored) in enumerate(db.execute(
            'SELECT section_id, section, position FROM curriculum_sections ORDER BY position'), 1):
        if stored != position:
            raise ValueError(f'Section positions are not contiguous at {name}.')
        topics, counters = [], {}
        for tid, topic, level, stored in db.execute(
                'SELECT topic_id, topic, level, position FROM curriculum_topics '
                'WHERE section_id=? ORDER BY level, position', (sid,)).fetchall():
            counters[level] = counters.get(level, 0) + 1
            if stored != counters[level]:
                raise ValueError(f'Topic positions are not contiguous at {topic}.')
            details = []
            for index, (did, detail, stored) in enumerate(db.execute(
                    'SELECT detail_id, detail, position FROM curriculum_details '
                    'WHERE topic_id=? ORDER BY position', (tid,)).fetchall(), 1):
                if stored != index:
                    raise ValueError(f'Detail positions are not contiguous at {detail}.')
                details.append({'detail_id': did, 'detail': detail})
            topics.append({'topic_id': tid, 'topic': topic, 'level': level, 'details': details})
        sections.append({'section_id': sid, 'section': name, 'topics': topics})
    return {'sections': sections}


def flatten(buckets):
    """The table rows the file stands for, positions recovered from order."""
    sections, topics, details = [], [], []
    for sp, section in enumerate(buckets['sections'], 1):
        sections.append((section['section_id'], section['section'], sp))
        counters = {}
        for topic in section['topics']:
            counters[topic['level']] = counters.get(topic['level'], 0) + 1
            topics.append((topic['topic_id'], section['section_id'], topic['topic'], topic['level'],
                           counters[topic['level']]))
            for dp, detail in enumerate(topic['details'], 1):
                details.append((detail['detail_id'], topic['topic_id'], detail['detail'], dp))
    return {'curriculum_sections': sorted(sections), 'curriculum_topics': sorted(topics),
            'curriculum_details': sorted(details)}


def atomic_text(path, text):
    staged = path.with_name('.' + path.name + '.035.pending')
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
    buckets_path = data / '.org/buckets.json'
    original = schema_path.read_text()
    written = []
    uri = (data / 'db/content.db').resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=60)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 35:
                if not buckets_path.is_file() or db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name LIKE 'curriculum\\_%' ESCAPE '\\'").fetchone():
                    raise ValueError('Schema 35 is incomplete: curriculum tables remain or buckets.json is missing.')
                db.rollback()
                return {'already_migrated': True, 'schema_version': 35}
            if version != 34:
                raise ValueError(f'Expected schema 34, found {version}.')
            if buckets_path.exists():
                raise ValueError(f'{buckets_path} already exists; refusing to overwrite it.')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(original)
                if schema_signature(db) != schema_signature(fresh):
                    raise ValueError('Existing schema.sql differs from the live schema.')

            buckets = build(db)
            stored = {t: sorted(tuple(r) for r in db.execute(
                {'curriculum_sections': 'SELECT section_id, section, position FROM curriculum_sections',
                 'curriculum_topics': 'SELECT topic_id, section_id, topic, level, position FROM curriculum_topics',
                 'curriculum_details': 'SELECT detail_id, topic_id, detail, position FROM curriculum_details'}[t]))
                for t in TABLES}
            counts = {t: len(v) for t, v in stored.items()}
            untouched = {t: fingerprint(db, t) for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('changelog','changelog_retention') AND name NOT LIKE 'curriculum\\_%' ESCAPE '\\'"
            ).fetchall()}
            events_before = db.execute('SELECT max(change_id) FROM changelog').fetchone()[0]
            updated = (original.rstrip('\n') + '\n\n\n' + MARKER + '\n'
                       + ';\n\n'.join(DDL) + ';\n\nPRAGMA user_version=35;\n')
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(updated)
                expected = schema_signature(fresh)

            print(f'Writing {buckets_path} and checking it reproduces every row...', flush=True)
            buckets_path.parent.mkdir(exist_ok=True)
            atomic_text(buckets_path, json.dumps(buckets, ensure_ascii=False, indent=2) + '\n')
            written.append(buckets_path)
            if flatten(json.loads(buckets_path.read_text())) != stored:
                raise RuntimeError('buckets.json does not reproduce the curriculum tables.')

            print('Removing the curriculum tables (rows deleted, audited)...', flush=True)
            for statement in DDL[:6]:  # tier and protection triggers first, so rows can go
                db.execute(statement)
            for table in TABLES:
                db.execute(f'DELETE FROM {table}')
            for statement in DDL[6:]:
                db.execute(statement)
            db.execute('PRAGMA user_version=35')

            print('Verifying history, other tables, keys, integrity and schema...', flush=True)
            if schema_signature(db) != expected:
                raise RuntimeError('Live schema and schema.sql differ.')
            for table, value in untouched.items():
                if fingerprint(db, table) != value:
                    raise RuntimeError(f'Rows changed in {table}.')
            logged = dict(db.execute('SELECT table_name, count(*) FROM changelog WHERE change_id > ? '
                                     "AND action='DELETE' GROUP BY 1", (events_before,)).fetchall())
            if logged != counts:
                raise RuntimeError(f'Audit events {logged} do not match deleted rows {counts}.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key validation failed.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Database integrity check failed.')
            atomic_text(schema_path, updated)
            written.append(schema_path)
            db.commit()
        except BaseException:
            db.rollback()
            if schema_path in written:
                atomic_text(schema_path, original)
            if buckets_path in written:
                buckets_path.unlink(missing_ok=True)
            raise
    return {'schema_version': 35, 'buckets': str(buckets_path), 'rows_moved': counts,
            'dropped': ['curriculum_sections', 'curriculum_topics', 'curriculum_details', 'curriculum_buckets'],
            'group_label_checks_dropped': True, 'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
