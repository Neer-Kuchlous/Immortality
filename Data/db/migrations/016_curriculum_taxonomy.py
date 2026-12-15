"""Create and seed stable curriculum buckets from Outline (schema 15 -> 16).

One-time migration, not a compiler dependency. --apply is required. Subsequent
renames, moves and level changes must preserve the stored UUIDs; do not reseed.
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
import unicodedata
import uuid

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))
from catalog import audit_sql, execute_script

OUTLINE = 'tex/2ce36efb-1d19-497c-8665-1cd8ee80a5b9.tex'
MARKER = '-- Curriculum taxonomy (schema 16).'
TABLES = ('curriculum_sections', 'curriculum_topics', 'curriculum_details')


def uuid_column(column):
    return f'''{column} TEXT PRIMARY KEY NOT NULL CHECK (
        length({column})=36 AND {column}=lower({column})
        AND substr({column},9,1)='-' AND substr({column},14,1)='-'
        AND substr({column},19,1)='-' AND substr({column},24,1)='-'
        AND length(replace({column},'-',''))=32
        AND replace({column},'-','') NOT GLOB '*[^0-9a-f]*')'''


def schema_sql():
    sql = f'''{MARKER}
CREATE TABLE curriculum_sections (
    {uuid_column('section_id')},
    section TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK(length(trim(section))>0),
    position INTEGER NOT NULL UNIQUE CHECK(typeof(position)='integer' AND position>0)
);
CREATE TABLE curriculum_topics (
    {uuid_column('topic_id')},
    section_id TEXT NOT NULL REFERENCES curriculum_sections(section_id) ON DELETE RESTRICT,
    topic TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(topic))>0),
    level INTEGER NOT NULL CHECK(typeof(level)='integer' AND level>=1),
    position INTEGER NOT NULL CHECK(typeof(position)='integer' AND position>0),
    UNIQUE(section_id, level, topic),
    UNIQUE(section_id, level, position)
);
CREATE TABLE curriculum_details (
    {uuid_column('detail_id')},
    topic_id TEXT NOT NULL REFERENCES curriculum_topics(topic_id) ON DELETE RESTRICT,
    detail TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(detail))>0),
    position INTEGER NOT NULL CHECK(typeof(position)='integer' AND position>0),
    UNIQUE(topic_id, detail),
    UNIQUE(topic_id, position)
);
CREATE VIEW curriculum_buckets AS
SELECT s.section_id, s.section, s.position AS section_position,
       t.topic_id, t.topic, t.level, t.position AS topic_position,
       d.detail_id, d.detail, d.position AS detail_position
FROM curriculum_sections s
LEFT JOIN curriculum_topics t ON t.section_id=s.section_id
LEFT JOIN curriculum_details d ON d.topic_id=t.topic_id;
'''
    definitions = [
        (TABLES[0], ['section_id', 'section', 'position'],
         'section_id=NEW.section_id OR section=NEW.section OR position=NEW.position'),
        (TABLES[1], ['topic_id', 'section_id', 'topic', 'level', 'position'],
         'topic_id=NEW.topic_id OR (section_id=NEW.section_id AND level=NEW.level AND (topic=NEW.topic OR position=NEW.position))'),
        (TABLES[2], ['detail_id', 'topic_id', 'detail', 'position'],
         'detail_id=NEW.detail_id OR (topic_id=NEW.topic_id AND (detail=NEW.detail OR position=NEW.position))'),
    ]
    for table, columns, conflict in definitions:
        sql += '\n' + audit_sql(table, columns, conflict, log='catalog_changelog') + '\n'
    tiers = ('primary', 'secondary', 'tertiary')
    # Existing shape checks remain. These checks add UUID existence and ancestry.
    for tier in tiers:
        sql += f'''
CREATE TRIGGER representative_groups_curriculum_{tier} BEFORE INSERT ON representative_groups
WHEN CASE WHEN json_valid(NEW."{tier}") THEN json_type(NEW."{tier}")='array' ELSE 0 END
BEGIN
    SELECT RAISE(ABORT, 'Unknown curriculum section UUID') WHERE EXISTS (
        SELECT 1 FROM json_each(NEW."{tier}") s
        WHERE CASE WHEN s.type='object' THEN
            json_type(s.value,'$.section_id') IS NOT 'text'
            OR NOT EXISTS (SELECT 1 FROM curriculum_sections cs
                           WHERE cs.section_id=json_extract(s.value,'$.section_id'))
        ELSE 1 END
    );
    SELECT RAISE(ABORT, 'Topic UUID does not belong to the section') WHERE EXISTS (
        SELECT 1 FROM json_each(NEW."{tier}") s, json_each(s.value,'$.topics') t
        WHERE CASE WHEN t.type='object' THEN
            json_type(t.value,'$.topic_id') IS NOT 'text'
            OR NOT EXISTS (SELECT 1 FROM curriculum_topics ct
                           WHERE ct.topic_id=json_extract(t.value,'$.topic_id')
                             AND ct.section_id=json_extract(s.value,'$.section_id'))
        ELSE 1 END
    );
    SELECT RAISE(ABORT, 'Detail UUID does not belong to the topic') WHERE EXISTS (
        SELECT 1 FROM json_each(NEW."{tier}") s, json_each(s.value,'$.topics') t,
                      json_each(t.value,'$.detail_ids') d
        WHERE d.type<>'text' OR NOT EXISTS (
            SELECT 1 FROM curriculum_details cd
            WHERE cd.detail_id=d.value AND cd.topic_id=json_extract(t.value,'$.topic_id'))
    );
END;
'''
    selects = [f'''SELECT g.group_id, '{tier}' AS tier,
       json_extract(s.value,'$.section_id') AS section_id,
       json_extract(t.value,'$.topic_id') AS topic_id, d.value AS detail_id
FROM representative_groups g
JOIN json_each(g."{tier}") s
LEFT JOIN json_each(s.value,'$.topics') t ON 1
LEFT JOIN json_each(t.value,'$.detail_ids') d ON 1''' for tier in tiers]
    sql += '\nCREATE VIEW representative_group_curriculum AS\n' + '\nUNION ALL\n'.join(selects) + ';\n'
    for table, columns, _ in definitions:
        key = columns[0]
        sql += f'''
CREATE TRIGGER {table}_protect_classifications BEFORE DELETE ON {table}
WHEN EXISTS (SELECT 1 FROM representative_group_curriculum WHERE {key}=OLD.{key})
BEGIN SELECT RAISE(ABORT, 'Curriculum bucket is referenced by a representative group'); END;
'''
    return sql + '\nPRAGMA user_version=16;\n'


def plain(text):
    text = text.strip().replace(r'\&', '&')
    text = re.sub(r'\\"\{?([A-Za-z])\}?', lambda m: unicodedata.normalize('NFC', m[1]+'\u0308'), text)
    text = re.sub(r'\\`\{?([A-Za-z])\}?', lambda m: unicodedata.normalize('NFC', m[1]+'\u0300'), text)
    text = text.replace('--', '\u2013')
    if any(c in text for c in '\\{}'):
        raise ValueError('Unrecognized TeX in curriculum label: ' + text)
    if not text:
        raise ValueError('Empty curriculum label')
    return text


def parse_outline(source):
    """Strict import of the current two-column Outline; fail on ambiguous input."""
    levels = re.split(r'\\section\{Level (\d+)\}', source)
    if len(levels)<3:
        raise ValueError('No curriculum levels found')
    sections, topics, details = [], [], []
    section_ids, seen_levels = {}, set()
    pattern = re.compile(r'\\subsection\{([^}]+)\}\s*'
                         r'\\documenttable\{1l,1l\}\{\\textbf\{Topic\} & \\textbf\{Details\}\}\{\n(.*?)\n\}', re.S)
    for i in range(1, len(levels), 2):
        level, body = int(levels[i]), levels[i+1]
        if level<1 or level in seen_levels:
            raise ValueError('Invalid or repeated level')
        seen_levels.add(level)
        matches = list(pattern.finditer(body))
        if len(matches)!=body.count(r'\subsection{'):
            raise ValueError('Unparsed subsection')
        names = [plain(m[1]) for m in matches]
        if len(set(names)) != len(names):
            raise ValueError('Repeated section in a level')
        if section_ids and names != list(section_ids):
            raise ValueError('Section ordering differs across levels')
        for position, match in enumerate(matches, 1):
            name = plain(match[1])
            if name not in section_ids:
                sid = str(uuid.uuid4())
                section_ids[name] = sid
                sections.append((sid, name, position))
            rows = re.split(r'\\\\', match[2])
            if rows[-1].strip():
                raise ValueError('Unterminated topic row')
            topic_position = 0
            for raw in rows[:-1]:
                fields = re.split(r'(?<!\\)&', raw.strip())
                if len(fields)!=2:
                    raise ValueError('Invalid topic row')
                title, items = fields
                if title.strip()==r'\strut':
                    if items.strip() or len(rows)!=2:
                        raise ValueError('Invalid empty-section placeholder')
                    continue
                topic_position += 1
                tid = str(uuid.uuid4())
                topics.append((tid, section_ids[name], plain(title), level, topic_position))
                if items.strip():
                    for detail_position, item in enumerate(items.split(r'\newline'), 1):
                        details.append((str(uuid.uuid4()), tid, plain(item), detail_position))
    return dict(zip(TABLES, (sections, topics, details)))


def signature(db):
    return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()


def atomic_text(path, text):
    temp = path.with_name('.' + path.name + '.curriculum.pending')
    try:
        with temp.open('w') as f:
            f.write(text); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def migrate(data=DATA):
    data = Path(data)
    schema_path, source_path = data/'db/schema.sql', data/OUTLINE
    before_schema = schema_path.read_text()
    source = source_path.read_text()
    rows = parse_outline(source)
    changed_schema = False
    with closing(sqlite3.connect(data/'db/content.db', timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(before_schema)
                if signature(fresh)!=signature(db):
                    raise ValueError('schema.sql differs from the live database')
            if version==16:
                db.rollback()
                return {'already_migrated': True, 'schema_version': 16}
            if version!=15:
                raise ValueError(f'Expected schema 15, found {version}')
            if db.execute("SELECT 1 FROM representative_groups WHERE json_array_length(\"primary\")>0 OR json_array_length(secondary)>0 OR json_array_length(tertiary)>0 LIMIT 1").fetchone():
                raise ValueError('Existing classifications need explicit mapping before migration')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Existing foreign key violations')
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            backup = data/'.backups'/('curriculum-'+stamp)
            backup.mkdir(parents=True)
            atomic_text(backup/'schema.sql', before_schema)
            atomic_text(backup/'outline.tex', source)
            print('Saving consistent database backup...', flush=True)
            snapshot = backup/'content.db'
            with closing(sqlite3.connect((data/'db/content.db').resolve().as_uri()+'?mode=ro', uri=True)) as original:
                with closing(sqlite3.connect(snapshot)) as copied:
                    original.backup(copied)
            with snapshot.open('rb') as src, gzip.open(backup/'content.db.gz', 'wb', compresslevel=1) as dst:
                shutil.copyfileobj(src, dst)
            snapshot.unlink()
            ddl = schema_sql()
            after_schema = before_schema+'\n\n'+ddl
            with closing(sqlite3.connect(':memory:')) as fresh:
                fresh.executescript(after_schema)
                expected = signature(fresh)
            print('Creating and populating curriculum tables...', flush=True)
            execute_script(db, ddl)
            for table, values in rows.items():
                db.executemany(f'INSERT INTO {table} VALUES ({",".join("?" for _ in values[0])})', values)
            if signature(db)!=expected:
                raise RuntimeError('Schema mismatch after migration')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key validation failed')
            if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
                raise RuntimeError('Database integrity check failed')
            for table, values in rows.items():
                if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]!=len(values):
                    raise RuntimeError('Seed count mismatch')
            if source_path.read_text()!=source:
                raise RuntimeError('Outline changed during migration')
            # Save exact assigned UUIDs for recovery; never derive IDs from names.
            atomic_text(backup/'seed.json', json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
            atomic_text(schema_path, after_schema); changed_schema = True
            db.commit()
        except BaseException:
            db.rollback()
            if changed_schema:
                atomic_text(schema_path, before_schema)
            raise
    report = {'schema_version': 16, 'counts': {k:len(v) for k,v in rows.items()},
              'backup': str(backup), 'outline_sha256': hashlib.sha256(source.encode()).hexdigest(),
              'foreign_keys': 'ok', 'quick_check': 'ok', 'schema_matches': True}
    atomic_text(backup/'migration-report.json', json.dumps(report, indent=2)+'\n')
    return report


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    print(json.dumps(migrate(args.data), indent=2))
