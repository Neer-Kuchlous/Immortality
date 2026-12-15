#!/usr/bin/env python3
"""Manage project metadata and UUID-named documents in content.db.

Examples:
  python3 Data/scripts/catalog.py list
  python3 Data/scripts/catalog.py add Notes IMO Combinatorics Derivation Solution
  python3 Data/scripts/catalog.py create-project Research --style STYLE_UUID --field Draft Final --field Main Appendix
  python3 Data/scripts/catalog.py add-video Notes IMO "Lecture" Derivation Main --file clip.mov
  python3 Data/scripts/catalog.py add-animation Notes IMO "Proof animation" Derivation Main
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
NOTES_FIELDS = [['Derivation', 'Exercise', 'LongList', 'Shortlist'], ['Main', 'Solution']]


def identifier(name):
    if not re.fullmatch(r'[a-z][a-z0-9_]*', name):
        raise ValueError(f'Invalid SQL identifier: {name}')
    return '"' + name + '"'


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def field_schema(options):
    if any(not values or len(set(values)) != len(values) or
                          any(not isinstance(v, str) or not v.strip() for v in values)
                          for values in options):
        raise ValueError('Each field needs distinct, nonempty options; projects may have zero fields.')
    return {'version': 1, 'fields': [dict(name=f'field_{i}', options=values, default=values[0])
                                    for i, values in enumerate(options, 1)]}


def validate_schema(schema):
    expected = field_schema([f['options'] for f in schema['fields']])
    if schema['version'] != 1:
        raise ValueError('Unsupported project schema version.')
    for a, b in zip(schema['fields'], expected['fields']):
        if a['name'] != b['name'] or a['default'] not in a['options']:
            raise ValueError('Invalid project field definition.')
    return schema['fields']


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


# The merged, size-capped history log (schema 32): see Data/db/migrations/032_changelog_retention.py.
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
    table_name TEXT NOT NULL UNIQUE,
    schema_json TEXT NOT NULL CHECK(json_valid(schema_json) AND json_type(schema_json)='object')
);
''' + audit_sql('projects', ['project_id', 'name', 'table_name', 'schema_json'],
                'project_id=NEW.project_id OR name=NEW.name OR table_name=NEW.table_name') + '\n'


def project_sql(table, schema, include_version=True):
    fields = validate_schema(schema)
    names = [f['name'] for f in fields]
    declarations = ',\n    '.join(identifier(f['name']) + ' TEXT CHECK (' +
        identifier(f['name']) + ' IN (' + ','.join(map(literal, f['options'])) + '))' for f in fields)
    unique = ', '.join(['folder', 'topic'] + names)
    # Paths are derived from identity, so metadata changes never rename assets.
    sql = f'''CREATE TABLE {identifier(table)} (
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
    {declarations + ',' if declarations else ''}
    source_path TEXT NOT NULL UNIQUE CHECK(source_path IN ('tex/'||file_id||'.tex','py/'||file_id||'.py')),
    document_path TEXT NOT NULL UNIQUE CHECK(document_path IN ('pdf/'||file_id||'.pdf','mov/'||file_id||'.mov')),
    {"document_version TEXT NOT NULL DEFAULT '1.0' CHECK(typeof(document_version)='text' AND length(trim(document_version))>0)," if include_version else ''}
    UNIQUE({unique})
);
'''
    conflict = 'file_id=NEW.file_id OR source_path=NEW.source_path OR document_path=NEW.document_path OR (' + ' AND '.join(f'{identifier(c)} IS NEW.{identifier(c)}' for c in ['folder', 'topic'] + names) + ')'
    sql += audit_sql(table, ['file_id', 'folder', 'topic'] + names +
                     ['source_path', 'document_path'] +
                     (['document_version'] if include_version else []), conflict)
    if names:
        overlap = ' AND '.join(f'({identifier(c)} IS NULL OR NEW.{identifier(c)} IS NULL OR '
                               f'{identifier(c)}=NEW.{identifier(c)})' for c in names)
        sql += f'''\nCREATE TRIGGER {table}_no_ambiguous_variant BEFORE INSERT ON {identifier(table)}
WHEN EXISTS(SELECT 1 FROM {identifier(table)} WHERE folder=NEW.folder AND topic=NEW.topic AND {overlap})
BEGIN SELECT RAISE(ABORT, 'Duplicate or ambiguous variant: null fields cannot overlap concrete variants'); END;\n'''
    sql += f'''\nCREATE TRIGGER {table}_protect_project BEFORE DELETE ON projects
WHEN OLD.table_name={literal(table)} AND EXISTS(SELECT 1 FROM {identifier(table)})
BEGIN SELECT RAISE(ABORT, 'Project still contains files'); END;\n'''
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


def register(db, project, folder, topic, values, file_id=None, document_version=None, video=False, animation=False):
    fields = validate_schema(json.loads(project['schema_json']))
    if len(values) != len(fields) or any(v is not None and v not in f['options'] for f, v in zip(fields, values)):
        raise ValueError('Supply one enum option or null for each project field.')
    file_id = file_id or str(uuid.uuid4())
    for registered_project in projects(db):
        if db.execute(f'SELECT 1 FROM {identifier(registered_project["table_name"])} WHERE file_id=?', (file_id,)).fetchone():
            raise ValueError('This document UUID is already registered.')
    columns = ['file_id', 'folder', 'topic'] + [f['name'] for f in fields] + ['source_path', 'document_path']
    args = [file_id, folder, topic] + list(values) + [f'py/{file_id}.py' if animation else f'tex/{file_id}.tex',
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
    add.add_argument('values', nargs='*', help='One option per field; use null for a field that does not apply')
    add.add_argument('--version', help='Document version text (default: 1.0)')
    video = sub.add_parser('add-video', help='Register a .mov file, copied to Data/mov/<uuid>.mov')
    video.add_argument('project'); video.add_argument('folder'); video.add_argument('topic')
    video.add_argument('values', nargs='*', help='One option per field; use null for a field that does not apply')
    video.add_argument('--file', type=Path, required=True, help='Source .mov file (left in place)')
    anim = sub.add_parser('add-animation', help='Register a Manim source Data/py/<uuid>.py rendering to Data/mov/<uuid>.mov')
    anim.add_argument('project'); anim.add_argument('folder'); anim.add_argument('topic')
    anim.add_argument('values', nargs='*', help='One option per field; use null for a field that does not apply')
    create = sub.add_parser('create-project')
    create.add_argument('name'); create.add_argument('--field', action='append', nargs='+', default=[])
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
            for project in projects(db):
                fields = validate_schema(json.loads(project['schema_json']))
                print(project['name'], project['table_name'])
                for row in db.execute(f'SELECT * FROM {identifier(project["table_name"])} ORDER BY folder,topic'):
                    print('  ', row['file_id'], '/'.join(filter(None, [row['folder'], row['topic']])),
                          ' / '.join('null' if row[f['name']] is None else row[f['name']] for f in fields))
        elif args.command == 'add':
            project = db.execute('SELECT * FROM projects WHERE name=?', (args.project,)).fetchone()
            if project is None: raise ValueError('Project not found.')
            file_id = register(db, project, args.folder, args.topic,
                               [None if value == 'null' else value for value in args.values],
                               document_version=args.version)
            print(f'Registered {file_id}\nSource: Data/tex/{file_id}.tex\nPDF: Data/pdf/{file_id}.pdf')
            print('Files may be added later; the app shows an empty state until the PDF exists.')
        elif args.command == 'add-video':
            if args.file.suffix.lower() != '.mov' or not args.file.is_file():
                raise ValueError('Supply an existing .mov file.')
            project = db.execute('SELECT * FROM projects WHERE name=?', (args.project,)).fetchone()
            if project is None: raise ValueError('Project not found.')
            file_id = register(db, project, args.folder, args.topic,
                               [None if value == 'null' else value for value in args.values], video=True)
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
                               [None if value == 'null' else value for value in args.values], animation=True)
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
            schema = field_schema(args.field)
            project_id = str(uuid.uuid4())
            table = 'project_' + project_id.replace('-', '') + '_files'
            ddl = project_sql(table, schema)
            schema_path = DATA / 'db/schema.sql'
            before = schema_path.read_text()
            # The change is additive (one new empty table and one projects row) and
            # atomic: any failure rolls back the database and restores schema.sql.
            # No backup copy is written: .backups directories are prohibited.
            try:
                db.execute('BEGIN IMMEDIATE')
                execute_script(db, ddl)
                db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) VALUES(?,?,?,?,?,?)',
                           (project_id,args.name,table,json.dumps(schema),template_id,args.style))
                schema_path.write_text(before + '\n' + ddl)
                db.commit()
            except BaseException:
                db.rollback(); schema_path.write_text(before); raise
            print(f'Created {args.name}: {table}')


if __name__ == '__main__':
    main()
