#!/usr/bin/env python3
"""Schema 23: a mandatory style per project.

Adds projects.style_id (canonical UUID naming Data/template/sty/<style_id>.sty),
requires it on every inserted project row, and records it in the projects
insert/delete audit events. Existing projects receive their styles through the
same audited delete/reinsert used by set-template, preserving project, file,
and workspace IDs. Each style file must exist and list only known modules.

Usage: python3 Data/db/migrations/023_project_styles.py STYLES.json --apply
STYLES.json maps project_id to style_id for every existing project.
"""
from contextlib import closing
import json
from pathlib import Path
import sys

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))

UUID_CHECK = '''length(style_id)=36 AND style_id=lower(style_id)
        AND substr(style_id,9,1)='-' AND substr(style_id,14,1)='-'
        AND substr(style_id,19,1)='-' AND substr(style_id,24,1)='-'
        AND length(replace(style_id,'-',''))=32
        AND replace(style_id,'-','') NOT GLOB '*[^0-9a-f]*\''''
COLUMNS = ['project_id', 'name', 'table_name', 'schema_json', 'view_kind', 'template_id', 'constants_json', 'style_id']


def log_trigger(action):
    ref = 'NEW' if action == 'INSERT' else 'OLD'
    values = ', '.join(f"'{c}', {ref}.\"{c}\"" for c in COLUMNS)
    return f'''CREATE TRIGGER projects_log_{action.lower()} AFTER {action} ON "projects"
BEGIN
    INSERT INTO catalog_changelog(table_name, action, record)
    VALUES ('projects', '{action}', json_object({values}));
END;'''


DDL = [
    f'ALTER TABLE projects ADD COLUMN style_id TEXT CHECK(style_id IS NULL OR ({UUID_CHECK}));',
    '''CREATE TRIGGER projects_require_style BEFORE INSERT ON projects
WHEN NEW.style_id IS NULL
BEGIN SELECT RAISE(ABORT, 'A project style is required'); END;''',
    'DROP TRIGGER "projects_log_insert";',
    'DROP TRIGGER "projects_log_delete";',
    log_trigger('INSERT'),
    log_trigger('DELETE'),
]


def migrate(mapping, data=DATA):
    import catalog
    from project_templates import project_record, replace_project, style_path
    from templates import style_modules
    with closing(catalog.connect(data)) as db:
        db.isolation_level = None
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != 22:
            raise RuntimeError(f'Expected schema 22, found {version}.')
        projects = [r['project_id'] for r in db.execute('SELECT project_id FROM projects')]
        if set(mapping) != set(projects):
            raise RuntimeError('STYLES.json must map exactly the existing project IDs.')
        for style_id in set(mapping.values()):
            style_modules(db, style_path(style_id, data))
        db.execute('BEGIN IMMEDIATE')
        try:
            for statement in DDL:
                db.execute(statement)
            for project_id, style_id in mapping.items():
                row = project_record(db, project_id)
                row['style_id'] = style_id
                replace_project(db, row)
            db.execute('PRAGMA user_version=23')
            if db.execute('SELECT count(*) FROM projects WHERE style_id IS NULL').fetchone()[0]:
                raise RuntimeError('A project is missing its style.')
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('Foreign key check failed.')
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
    schema = data / 'db/schema.sql'
    schema.write_text(schema.read_text().rstrip('\n') + '\n\n-- Schema 23: mandatory project styles.\n' + '\n'.join(DDL) + '\n')
    print(f'Assigned styles to {len(mapping)} projects; schema 23.')


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--apply']
    if '--apply' not in sys.argv or len(args) != 1:
        sys.exit(__doc__)
    migrate(json.loads(Path(args[0]).read_text()))
