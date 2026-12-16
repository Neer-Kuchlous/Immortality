#!/usr/bin/env python3
"""Manage project metadata and UUID-named documents in content.db.

Examples:
  python3 Data/scripts/catalog.py list
  python3 Data/scripts/catalog.py add Notes IMO Combinatorics --archetype Notes Derivation Solution
  python3 Data/scripts/catalog.py add Notes IMO "Standalone note"          # archetype defaults to Standalone
  python3 Data/scripts/catalog.py create-project Research --style STYLE_UUID
  python3 Data/scripts/catalog.py add-video Notes IMO "Lecture" --archetype Notes Derivation Main --file clip.mov
  python3 Data/scripts/catalog.py add-animation Notes IMO "Proof animation" --archetype Notes Derivation Main

Each file row takes an archetype (table archetypes): an ordered list of fields,
each with ordered options. Values are given in field order, one option each.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

DATA = Path(__file__).resolve().parents[1]
MANIM_STUB = '''# modules:
from immortality import *


class Main(Scene):
    def construct(self):
        pass
'''
STANDALONE = 'Standalone'
# Archetypes table (schema 39): reusable field sets for project files.
ARCHETYPES_SQL = '''CREATE TABLE archetypes (
    archetype_id TEXT PRIMARY KEY NOT NULL COLLATE NOCASE CHECK (
        length(archetype_id)=36 AND archetype_id=lower(archetype_id)
        AND substr(archetype_id,9,1)='-' AND substr(archetype_id,14,1)='-'
        AND substr(archetype_id,19,1)='-' AND substr(archetype_id,24,1)='-'
        AND length(replace(archetype_id,'-',''))=32
        AND replace(archetype_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    name TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(trim(name))>0 AND name=trim(name)),
    fields_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(fields_json) THEN json_type(fields_json)='array' ELSE 0 END)
);

CREATE TRIGGER archetypes_validate_fields BEFORE INSERT ON archetypes
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW.fields_json) f WHERE CASE WHEN f.type='object' THEN
            coalesce(json_type(f.value,'$.name') IS NOT 'text', 1)
            OR coalesce(json_type(f.value,'$.options') IS NOT 'array', 1)
            OR (SELECT count(*) FROM json_each(f.value)) <> 2
        ELSE 1 END
    ) THEN RAISE(ABORT, 'Each field must be exactly {"name": text, "options": array}') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW.fields_json) f
        WHERE length(trim(json_extract(f.value,'$.name')))=0
           OR json_extract(f.value,'$.name') <> trim(json_extract(f.value,'$.name'))
    ) THEN RAISE(ABORT, 'Field names must be nonempty and trimmed') END;
    SELECT CASE WHEN (SELECT count(*) FROM json_each(NEW.fields_json)) <>
                     (SELECT count(DISTINCT json_extract(value,'$.name')) FROM json_each(NEW.fields_json))
    THEN RAISE(ABORT, 'Field names must be distinct within an archetype') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW.fields_json) f
        WHERE json_array_length(f.value,'$.options')=0
           OR EXISTS (SELECT 1 FROM json_each(f.value,'$.options') o
                      WHERE o.type<>'text' OR length(trim(o.value))=0 OR o.value<>trim(o.value))
           OR json_array_length(f.value,'$.options') <>
              (SELECT count(DISTINCT o.value) FROM json_each(f.value,'$.options') o)
    ) THEN RAISE(ABORT, 'Options must be a nonempty list of distinct, nonempty, trimmed strings') END;
END;

CREATE TRIGGER archetypes_log_insert AFTER INSERT ON "archetypes"
BEGIN
    INSERT INTO changelog(table_name, action, record)
    VALUES ('archetypes', 'INSERT', json_object('archetype_id', NEW."archetype_id", 'name', NEW."name", 'fields_json', NEW."fields_json"));
END;

CREATE TRIGGER archetypes_log_delete AFTER DELETE ON "archetypes"
BEGIN
    INSERT INTO changelog(table_name, action, record)
    VALUES ('archetypes', 'DELETE', json_object('archetype_id', OLD."archetype_id", 'name', OLD."name", 'fields_json', OLD."fields_json"));
END;

CREATE TRIGGER archetypes_no_update BEFORE UPDATE ON "archetypes"
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;

CREATE TRIGGER archetypes_no_replace BEFORE INSERT ON "archetypes"
WHEN EXISTS (SELECT 1 FROM "archetypes" WHERE archetype_id=NEW.archetype_id)
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;
'''


def identifier(name):
    if not re.fullmatch(r'[a-z][a-z0-9_]*', name):
        raise ValueError(f'Invalid SQL identifier: {name}')
    return '"' + name + '"'


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def archetype(db, name_or_id):
    """The archetypes row named (case-insensitively) or identified by name_or_id."""
    row = db.execute('SELECT * FROM archetypes WHERE name=? OR archetype_id=?',
                     (name_or_id, str(name_or_id).lower())).fetchone()
    if row is None:
        raise ValueError(f'Archetype not found: {name_or_id}')
    return row


def archetype_fields(row):
    return json.loads(row['fields_json'])


def add_archetype(db, name, fields, archetype_id=None):
    """Insert an archetype; fields is [(name, [option, ...]), ...]."""
    archetype_id = archetype_id or str(uuid.uuid4())
    db.execute('INSERT INTO archetypes(archetype_id, name, fields_json) VALUES (?, ?, ?)',
               (archetype_id, name, json.dumps([{'name': n, 'options': list(o)} for n, o in fields])))
    return archetype_id


def values_json(fields, values):
    """Canonical values_json: one option per field, keyed by field name, in field order."""
    if isinstance(values, dict):
        values = [values.get(f['name']) for f in fields]
    values = list(values)
    if len(values) != len(fields) or any(v not in f['options'] for f, v in zip(fields, values)):
        expected = ' '.join('{' + '|'.join(f['options']) + '}' for f in fields) or '(no values)'
        raise ValueError(f'Supply one option per field, in order: {expected}')
    return json.dumps({f['name']: v for f, v in zip(fields, values)}, ensure_ascii=False, separators=(',', ':'))


def values_ok_sql(values, fields):
    """SQL truth value: values (a JSON object) gives each field of fields (an archetype's
    fields_json) one of its options, keyed by field name, in field order, minified."""
    return f'''coalesce(json_valid({values}) AND json_type({values})='object' AND {values}=json({values})
        AND (SELECT count(*) FROM json_each({values}))=json_array_length({fields})
        AND NOT EXISTS (SELECT 1 FROM json_each({fields}) f WHERE NOT EXISTS (
            SELECT 1 FROM json_each({values}) v, json_each(f.value,'$.options') o
            WHERE v.key=json_extract(f.value,'$.name') AND v.type='text' AND o.value=v.value
              AND (SELECT count(*) FROM json_each({values}) w WHERE w.id<v.id)=f.key)), 0)'''


def audit_sql(table, columns, conflict, log='changelog'):
    q = identifier(table)
    pieces = []
    for action in ('INSERT', 'DELETE'):
        ref = 'NEW' if action == 'INSERT' else 'OLD'
        values = ', '.join(f'{literal(c)}, {ref}.{identifier(c)}' for c in columns)
        pieces.append(f'''CREATE TRIGGER {table}_log_{action.lower()} AFTER {action} ON {q}
BEGIN
    INSERT INTO {log}(table_name, action, record)
    VALUES ({literal(table)}, '{action}', json_object({values}));
END;''')
    pieces += [f'''CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {q}
BEGIN SELECT RAISE(ABORT, 'Updates are prohibited; delete and add instead'); END;''',
               f'''CREATE TRIGGER {table}_no_replace BEFORE INSERT ON {q}
WHEN EXISTS (SELECT 1 FROM {q} WHERE {conflict})
BEGIN SELECT RAISE(ABORT, 'Replacing an existing row is prohibited'); END;''']
    return '\n'.join(pieces)


# The merged, size-capped history log (schema 32).
CHANGELOG_SQL = '''CREATE TABLE changelog (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    table_name TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('INSERT', 'DELETE')),
    record TEXT NOT NULL CHECK (json_valid(record) AND json_type(record) = 'object'),
    bytes INTEGER NOT NULL GENERATED ALWAYS AS (length(CAST(occurred_at AS BLOB)) + length(CAST(table_name AS BLOB)) + length(CAST(action AS BLOB)) + length(CAST(record AS BLOB))) STORED
);
CREATE INDEX changelog_bytes ON changelog(change_id, bytes);
CREATE TABLE changelog_retention (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    limit_bytes INTEGER NOT NULL CHECK (limit_bytes > 0),
    target_bytes INTEGER NOT NULL CHECK (target_bytes > 0 AND target_bytes <= limit_bytes),
    total_bytes INTEGER NOT NULL CHECK (total_bytes >= 0),
    prune_through INTEGER NOT NULL DEFAULT 0
);
INSERT INTO changelog_retention(id, limit_bytes, target_bytes, total_bytes) VALUES (1, 500000000, 450000000, 0);
CREATE TRIGGER changelog_retention_no_delete BEFORE DELETE ON changelog_retention
BEGIN SELECT RAISE(ABORT, 'The changelog retention row is required'); END;
CREATE TRIGGER changelog_no_update BEFORE UPDATE ON changelog
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only'); END;
CREATE TRIGGER changelog_no_replace BEFORE INSERT ON changelog
WHEN EXISTS (SELECT 1 FROM changelog WHERE change_id = NEW.change_id)
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only'); END;
CREATE TRIGGER changelog_no_delete BEFORE DELETE ON changelog
WHEN OLD.change_id > (SELECT prune_through FROM changelog_retention)
BEGIN SELECT RAISE(ABORT, 'Changelog is append-only; retention pruning deletes the oldest events'); END;
CREATE TRIGGER changelog_count_insert AFTER INSERT ON changelog
BEGIN
    UPDATE changelog_retention SET total_bytes = total_bytes + NEW.bytes;
    UPDATE changelog_retention SET prune_through = (
        SELECT max(change_id) FROM (
            SELECT change_id, sum(bytes) OVER (ORDER BY change_id DESC) AS newer FROM changelog)
        WHERE newer > changelog_retention.target_bytes)
    WHERE total_bytes > limit_bytes;
    DELETE FROM changelog WHERE change_id <= (SELECT prune_through FROM changelog_retention);
END;
CREATE TRIGGER changelog_count_delete AFTER DELETE ON changelog
BEGIN UPDATE changelog_retention SET total_bytes = total_bytes - OLD.bytes; END;
CREATE TRIGGER changelog_retention_limit AFTER UPDATE OF limit_bytes, target_bytes ON changelog_retention
BEGIN
    UPDATE changelog_retention SET prune_through = (
        SELECT max(change_id) FROM (
            SELECT change_id, sum(bytes) OVER (ORDER BY change_id DESC) AS newer FROM changelog)
        WHERE newer > changelog_retention.target_bytes)
    WHERE total_bytes > limit_bytes;
    DELETE FROM changelog WHERE change_id <= (SELECT prune_through FROM changelog_retention);
END;
'''


def registry_sql():
    return '\n-- Project catalog, audited in the shared size-capped changelog (schema 32).\n' + CHANGELOG_SQL + '''
CREATE TABLE projects (
    project_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(trim(name))>0),
    table_name TEXT NOT NULL UNIQUE
);
''' + audit_sql(
        'projects', ['project_id', 'name', 'table_name'],
        'project_id=NEW.project_id OR name=NEW.name OR table_name=NEW.table_name') + '\n' + ARCHETYPES_SQL


def project_sql(table, include_version=True):
    """DDL for a project file table. Each row takes an archetype and a values_json
    object giving one option per archetype field (schema 40)."""
    q = identifier(table)
    fields = f'(SELECT fields_json FROM archetypes WHERE archetype_id=NEW.archetype_id)'
    # Paths are derived from identity, so metadata changes never rename assets.
    sql = f'''CREATE TABLE {q} (
    file_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(file_id)=36 AND file_id=lower(file_id)
        AND substr(file_id,9,1)='-' AND substr(file_id,14,1)='-'
        AND substr(file_id,19,1)='-' AND substr(file_id,24,1)='-'
        AND length(replace(file_id,'-',''))=32
        AND replace(file_id,'-','') NOT GLOB '*[^0-9a-f]*'),
    folder TEXT NOT NULL DEFAULT '' CHECK(folder='' OR
        (substr(folder,1,1)<>'/' AND substr(folder,-1)<>'/' AND instr(folder,'//')=0
         AND instr('/'||folder||'/','/../')=0 AND instr('/'||folder||'/','/./')=0)),
    topic TEXT NOT NULL CHECK(length(trim(topic))>0 AND instr(topic,'/')=0),
    archetype_id TEXT NOT NULL COLLATE NOCASE
        REFERENCES archetypes(archetype_id) DEFERRABLE INITIALLY DEFERRED,
    values_json TEXT NOT NULL DEFAULT '{{}}' CHECK(json_valid(values_json) AND json_type(values_json)='object'),
    source_path TEXT NOT NULL UNIQUE CHECK(source_path IN ('tex/'||file_id||'.tex','py/'||file_id||'.py')),
    document_path TEXT NOT NULL UNIQUE CHECK(document_path IN ('pdf/'||file_id||'.pdf','mov/'||file_id||'.mov')),
    {"document_version TEXT NOT NULL DEFAULT '1.0' CHECK(typeof(document_version)='text' AND length(trim(document_version))>0)," if include_version else ''}
    UNIQUE(folder, topic, values_json)
);
CREATE INDEX {table}_by_archetype ON {q}(archetype_id);
'''
    conflict = ('file_id=NEW.file_id OR source_path=NEW.source_path OR document_path=NEW.document_path '
                'OR (folder=NEW.folder AND topic=NEW.topic AND values_json=NEW.values_json)')
    sql += audit_sql(table, ['file_id', 'folder', 'topic', 'archetype_id', 'values_json',
                             'source_path', 'document_path'] +
                     (['document_version'] if include_version else []), conflict)
    sql += f'''
CREATE TRIGGER {table}_validate_values BEFORE INSERT ON {q}
WHEN NOT EXISTS (SELECT 1 FROM archetypes WHERE archetype_id=NEW.archetype_id)
  OR NOT {values_ok_sql('NEW.values_json', fields)}
BEGIN SELECT RAISE(ABORT, 'values_json must give each field of an existing archetype one of its options, in field order'); END;
CREATE TRIGGER {table}_one_archetype_per_topic BEFORE INSERT ON {q}
WHEN EXISTS (SELECT 1 FROM {q} WHERE folder=NEW.folder AND topic=NEW.topic AND archetype_id<>NEW.archetype_id)
BEGIN SELECT RAISE(ABORT, 'All files of a topic must share one archetype'); END;
CREATE TRIGGER {table}_archetype_values AFTER INSERT ON archetypes
WHEN EXISTS (SELECT 1 FROM {q} t WHERE t.archetype_id=NEW.archetype_id
             AND NOT {values_ok_sql('t.values_json', 'NEW.fields_json')})
BEGIN SELECT RAISE(ABORT, 'Files use values this archetype does not allow'); END;
CREATE TRIGGER {table}_protect_project BEFORE DELETE ON projects
WHEN OLD.table_name={literal(table)} AND EXISTS(SELECT 1 FROM {q})
BEGIN SELECT RAISE(ABORT, 'Project still contains files'); END;
'''
    return sql


def execute_script(db, sql):
    """Execute DDL without sqlite3.executescript's implicit transaction commit."""
    statement = ''
    for line in sql.splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ''
    if statement.strip():
        db.execute(statement)


def connect(data=DATA, readonly=False):
    db = sqlite3.connect((data / 'db/content.db').resolve().as_uri() + ('?mode=ro' if readonly else '?mode=rw'), uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def projects(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'").fetchone():
        return []
    return list(db.execute('SELECT * FROM projects ORDER BY name COLLATE NOCASE'))


def document_records(db):
    for project in projects(db):
        for row in db.execute(f'SELECT * FROM {identifier(project["table_name"])}'):
            yield project, row


def find_source(query, data=DATA):
    """Resolve a document UUID or its UUID source path."""
    candidate = str(query).replace('\\', '/')
    root = str(data.resolve()) + '/'
    if candidate.startswith(root):
        candidate = candidate[len(root):]
    if candidate.startswith('Data/'):
        candidate = candidate[5:]
    paths = {candidate}
    if not candidate.startswith('tex/'):
        paths.add('tex/' + candidate)
    with connect(data, readonly=True) as db:
        for project in projects(db):
            for path in paths:
                row = db.execute(f'SELECT * FROM {identifier(project["table_name"])} '
                                 'WHERE file_id=? OR source_path=?',
                                 (candidate, path)).fetchone()
                if row is not None:
                    return dict(row, project_id=project['project_id'])
    return None


def register(db, project, folder, topic, values=(), archetype_name=STANDALONE, file_id=None,
             document_version=None, video=False, animation=False):
    """Insert a file row; values give one option per field of the archetype, in order."""
    row = archetype(db, archetype_name)
    values = values_json(archetype_fields(row), values)
    file_id = file_id or str(uuid.uuid4())
    for registered_project in projects(db):
        if db.execute(f'SELECT 1 FROM {identifier(registered_project["table_name"])} WHERE file_id=?', (file_id,)).fetchone():
            raise ValueError('This document UUID is already registered.')
    columns = ['file_id', 'folder', 'topic', 'archetype_id', 'values_json', 'source_path', 'document_path']
    args = [file_id, folder, topic, row['archetype_id'], values,
            f'py/{file_id}.py' if animation else f'tex/{file_id}.tex',
            f'mov/{file_id}.mov' if video or animation else f'pdf/{file_id}.pdf']
    if document_version is not None:
        from project_constants import validate_version
        columns.append('document_version')
        args.append(validate_version(document_version))
    db.execute(f'INSERT INTO {identifier(project["table_name"])} ({",".join(map(identifier, columns))}) VALUES ({",".join("?" for _ in columns)})', args)
    return file_id


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    add = sub.add_parser('add')
    add.add_argument('project'); add.add_argument('folder'); add.add_argument('topic')
    add.add_argument('values', nargs='*', help='One option per archetype field, in field order')
    add.add_argument('--archetype', default=STANDALONE, help='Archetype name or UUID (default: Standalone)')
    add.add_argument('--version', help='Document version text (default: 1.0)')
    video = sub.add_parser('add-video', help='Register a .mov file, copied to Data/mov/<uuid>.mov')
    video.add_argument('project'); video.add_argument('folder'); video.add_argument('topic')
    video.add_argument('values', nargs='*', help='One option per archetype field, in field order')
    video.add_argument('--archetype', default=STANDALONE, help='Archetype name or UUID (default: Standalone)')
    video.add_argument('--file', type=Path, required=True, help='Source .mov file (left in place)')
    anim = sub.add_parser('add-animation', help='Register a Manim source Data/py/<uuid>.py rendering to Data/mov/<uuid>.mov')
    anim.add_argument('project'); anim.add_argument('folder'); anim.add_argument('topic')
    anim.add_argument('values', nargs='*', help='One option per archetype field, in field order')
    anim.add_argument('--archetype', default=STANDALONE, help='Archetype name or UUID (default: Standalone)')
    create = sub.add_parser('create-project')
    create.add_argument('name')
    create.add_argument('--template', help='Template UUID; optional when only one template exists')
    create.add_argument('--style', required=True, help='Style UUID: Data/template/sty/<uuid>.sty (project_templates.py add-style)')
    assign = sub.add_parser('set-template')
    assign.add_argument('project'); assign.add_argument('template_id')
    constants = sub.add_parser('set-constants', help='Replace project defaults with a JSON object')
    constants.add_argument('project'); constants.add_argument('--json-file', type=Path, required=True)
    version = sub.add_parser('set-version', help='Set a document version, preserving its ID and history')
    version.add_argument('file_id'); version.add_argument('version')
    args = parser.parse_args()
    with connect(readonly=args.command=='list') as db:
        if args.command == 'list':
            names = dict(db.execute('SELECT archetype_id, name FROM archetypes'))
            for project in projects(db):
                print(project['name'], project['table_name'])
                for row in db.execute(f'SELECT * FROM {identifier(project["table_name"])} ORDER BY folder,topic'):
                    print('  ', row['file_id'], '/'.join(filter(None, [row['folder'], row['topic']])),
                          names[row['archetype_id']], ' / '.join(json.loads(row['values_json']).values()))
        elif args.command == 'add':
            project = db.execute('SELECT * FROM projects WHERE name=?', (args.project,)).fetchone()
            if project is None: raise ValueError('Project not found.')
            file_id = register(db, project, args.folder, args.topic,
                               args.values, args.archetype, document_version=args.version)
            print(f'Registered {file_id}\nSource: Data/tex/{file_id}.tex\nPDF: Data/pdf/{file_id}.pdf')
            print('Files may be added later; the app shows an empty state until the PDF exists.')
        elif args.command == 'add-video':
            if args.file.suffix.lower() != '.mov' or not args.file.is_file():
                raise ValueError('Supply an existing .mov file.')
            project = db.execute('SELECT * FROM projects WHERE name=?', (args.project,)).fetchone()
            if project is None: raise ValueError('Project not found.')
            file_id = register(db, project, args.folder, args.topic,
                               args.values, args.archetype, video=True)
            target = DATA / 'mov' / f'{file_id}.mov'
            target.parent.mkdir(exist_ok=True)
            partial = target.with_suffix('.mov.partial')
            try:
                shutil.copy2(args.file, partial)
                partial.replace(target)
                db.commit()
            except BaseException:
                partial.unlink(missing_ok=True); target.unlink(missing_ok=True); raise
            print(f'Registered {file_id}\nVideo: Data/mov/{file_id}.mov')
        elif args.command == 'add-animation':
            project = db.execute('SELECT * FROM projects WHERE name=?', (args.project,)).fetchone()
            if project is None: raise ValueError('Project not found.')
            file_id = register(db, project, args.folder, args.topic,
                               args.values, args.archetype, animation=True)
            source = DATA / 'py' / f'{file_id}.py'
            source.parent.mkdir(exist_ok=True)
            with source.open('x') as handle:  # Never overwrite an existing source.
                handle.write(MANIM_STUB)
            try:
                db.commit()
            except BaseException:
                source.unlink(); raise
            print(f'Registered {file_id}\nSource: Data/py/{file_id}.py\nVideo: Data/mov/{file_id}.mov (after rendering)')
        elif args.command == 'set-template':
            from project_templates import set_template
            set_template(args.project, args.template_id)
            print(f'Template selected for {args.project}: {args.template_id}')
        elif args.command == 'set-constants':
            from project_constants import set_constants
            set_constants(args.project, json.loads(args.json_file.read_text()))
            print(f'Project defaults saved for {args.project}.')
        elif args.command == 'set-version':
            from project_constants import set_version
            set_version(args.file_id, args.version)
            print(f'Document version saved: {args.version}')
        else:
            from project_templates import class_path
            template_id = args.template
            if template_id is None:
                from project_templates import template_classes
                choices = [(key,) for key in template_classes()]
                if len(choices) != 1:
                    parser.error('Specify --template UUID when multiple templates exist.')
                template_id = choices[0][0]
            class_path(template_id)
            from project_templates import style_path
            from templates import style_modules
            style_modules(db, style_path(args.style))
            project_id = str(uuid.uuid4())
            table = 'project_' + project_id.replace('-', '') + '_files'
            ddl = project_sql(table)
            schema_path = DATA / 'db/schema.sql'
            before = schema_path.read_text()
            # The change is additive (one new empty table and one projects row) and
            # atomic: any failure rolls back the database and restores schema.sql.
            # No backup copy is written: .backups directories are prohibited.
            try:
                db.execute('BEGIN IMMEDIATE')
                execute_script(db, ddl)
                db.execute('INSERT INTO projects(project_id,name,table_name,template_id,style_id) VALUES(?,?,?,?,?)',
                           (project_id,args.name,table,template_id,args.style))
                schema_path.write_text(before + '\n' + ddl)
                db.commit()
            except BaseException:
                db.rollback(); schema_path.write_text(before); raise
            print(f'Created {args.name}: {table}')


if __name__ == '__main__':
    main()
