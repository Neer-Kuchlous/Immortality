#!/usr/bin/env python3
"""Export a project's style (selected database template modules) as macros.sty.

  python3 Data/scripts/templates.py list
  python3 Data/scripts/templates.py styles
  python3 Data/scripts/templates.py export --project Notes
  python3 Data/scripts/templates.py replace MODULE_UUID --body-file edited.tex

Generated files are disposable. Edit module bodies in the database via replace;
shared compilation defaults live in Data/.org/Constants.tex.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import uuid

from catalog import DATA, connect


def validate(rows):
    modules = {}
    entrypoints = set()
    for row in rows:
        row = dict(row)
        key = row['module_id']
        if str(uuid.UUID(key)) != key:
            raise ValueError(f'Invalid canonical module UUID: {key}')
        if key in modules:
            raise ValueError(f'Duplicate module UUID: {key}')
        entry = row['entrypoint']
        if not re.fullmatch('[A-Za-z]+', entry) or entry in entrypoints:
            raise ValueError(f'Invalid or duplicate entrypoint: {entry}')
        deps = json.loads(row['dependency_ids'])
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            raise ValueError(f'{entry}: dependency_ids must be an array of UUID strings')
        if len(deps) != len(set(deps)):
            raise ValueError(f'{entry}: duplicate dependencies')
        if not isinstance(row['body'], str) or not row['body'].strip():
            raise ValueError(f'{entry}: empty body')
        row['dependencies'] = deps
        modules[key] = row
        entrypoints.add(entry)
    return modules


def ordered_modules(rows, roots=None):
    modules = validate(rows)
    state, ordered, stack = {}, [], []

    def visit(key):
        if key not in modules:
            raise ValueError(f'Missing template dependency: {key}')
        if state.get(key) == 1:
            raise ValueError('Template dependency cycle: ' + ' -> '.join(stack + [key]))
        if state.get(key) == 2:
            return
        state[key] = 1
        stack.append(key)
        for dependency in sorted(modules[key]['dependencies']):
            visit(dependency)
        stack.pop()
        state[key] = 2
        ordered.append(modules[key])
    for key in sorted(modules if roots is None else roots):
        visit(key)
    return ordered


MODULES_LINE = re.compile(r'^%\s*modules:(.*)$', re.MULTILINE)


def parse_style(text):
    """Return the entrypoint names on a style's `% modules:` line(s), in order."""
    lines = MODULES_LINE.findall(text)
    if not lines:
        raise ValueError('Style has no "% modules:" line.')
    names = [n for line in lines for n in re.split(r'[\s,]+', line.strip()) if n]
    bad = [n for n in names if not re.fullmatch('[A-Za-z]+', n)]
    if bad:
        raise ValueError('Invalid module names on the "% modules:" line: ' + ', '.join(bad))
    return list(dict.fromkeys(names))


def style_modules(db, path):
    """Resolve a style file to (module rows, root module IDs, style text)."""
    text = Path(path).read_text()
    names = parse_style(text)
    rows = [dict(r) for r in db.execute('SELECT * FROM template_modules')]
    by_entry = {r['entrypoint']: r['module_id'] for r in rows}
    missing = [n for n in names if n not in by_entry]
    if missing:
        raise ValueError(f'Style {Path(path).name} lists unknown modules: {", ".join(missing)}')
    return rows, [by_entry[n] for n in names], text


def render(rows, roots=None, style=None):
    ordered = ordered_modules(rows, roots)
    parts = [r'''% GENERATED from content.db/template_modules and the project style. DO NOT EDIT.
\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{macros}[2026/12/10 Project style modules]
''']
    for row in ordered:
        parts += [f"\n% Module {row['module_id']} — {row['entrypoint']}\n", row['body'].rstrip() + '\n',
                  '\\@ifundefined{' + row['entrypoint'] + '}{\\PackageError{macros}{Module ' + row['module_id'] +
                  ' did not define its entrypoint}{Check the module body in content.db.}}{}\n']
    if style is not None:
        name, text = style
        parts += [f'\n% Style {name}: project-specific code, copied verbatim\n', text.rstrip() + '\n']
    parts += ['\n\\endinput\n']
    return ''.join(parts)


def write_if_changed(path, text):
    path = Path(path)
    if path.exists() and path.read_text() == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(text)
        os.replace(staging, path)
    finally:
        Path(staging).unlink(missing_ok=True)
    return True


def export_macros(destination, project, data=DATA):
    """Write macros.sty for a project: only its style's modules (and their
    dependencies), followed by the rest of the style file."""
    from project_templates import project_record, style_path
    with closing(connect(data, readonly=True)) as db:
        db.execute('BEGIN')
        path = style_path(project_record(db, project)['style_id'], data)
        rows, roots, text = style_modules(db, path)
        output = render(rows, roots, (path.stem, text))
    return write_if_changed(destination, output)


def replace_module(db, module_id, body=None, dependencies=None):
    """Replace a module and reinsert its dependent closure without changing IDs.

    Must run within a caller-owned transaction. The database retains every
    deletion/insertion; referenced rows are removed dependents-first and restored
    dependencies-first. Invalid graphs are rejected before any deletion.
    """
    rows = [dict(row) for row in db.execute('SELECT * FROM template_modules')]
    original_order = ordered_modules(rows)
    target = next((r for r in rows if r['module_id'] == module_id), None)
    if target is None:
        raise ValueError('Template module not found: ' + module_id)
    if body is not None:
        target['body'] = body
    if dependencies is not None:
        target['dependency_ids'] = json.dumps(sorted(dependencies))
    new_order = ordered_modules(rows)
    affected = {module_id}
    for row in original_order:
        if affected.intersection(row['dependencies']):
            affected.add(row['module_id'])
    for row in reversed(original_order):
        if row['module_id'] in affected:
            db.execute('DELETE FROM template_modules WHERE module_id=?', (row['module_id'],))
    for row in new_order:
        if row['module_id'] in affected:
            db.execute('INSERT INTO template_modules(module_id,name,entrypoint,body,dependency_ids) VALUES(?,?,?,?,?)',
                       tuple(row[c] for c in ('module_id','name','entrypoint','body','dependency_ids')))
    return len(affected)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    export = sub.add_parser('export')
    export.add_argument('--project', required=True, help='Project name or UUID whose style is exported')
    export.add_argument('--output', type=Path, default=DATA/'.logs/template-export/macros.sty')
    sub.add_parser('styles', help='Check every style file and show its modules and projects')
    replace = sub.add_parser('replace')
    replace.add_argument('module_id')
    replace.add_argument('--body-file', type=Path)
    replace.add_argument('--dependencies', nargs='*', help='Replace the dependency set; omit to preserve it')
    args = parser.parse_args()
    if args.command == 'export':
        from log_retention import retained_directory
        default = DATA / '.logs/template-export/macros.sty'
        if args.output.resolve() == default.resolve():
            with retained_directory(DATA / '.logs', name='template-export'):
                export_macros(args.output, args.project)
        else:
            export_macros(args.output, args.project)
        print(args.output)
    elif args.command == 'styles':
        failed = False
        with closing(connect(readonly=True)) as db:
            users = {}
            for row in db.execute('SELECT name, style_id FROM projects ORDER BY name'):
                users.setdefault(row['style_id'], []).append(row['name'])
            paths = sorted((DATA/'template'/'sty').glob('*.sty'))
            for path in paths:
                try:
                    rows, roots, _ = style_modules(db, path)
                    total = len(ordered_modules(rows, roots))
                    print(f'{path.stem} [{", ".join(users.get(path.stem, [])) or "no projects"}]: '
                          f'{len(roots)} listed, {total} with dependencies')
                except ValueError as error:
                    failed = True
                    print(f'{path.stem}: ERROR {error}')
            for style_id, names in users.items():
                if not (DATA/'template'/'sty'/f'{style_id}.sty').is_file():
                    failed = True
                    print(f'{style_id}: ERROR missing style file used by {", ".join(names)}')
        if failed:
            raise SystemExit(1)
    elif args.command == 'list':
        with closing(connect(readonly=True)) as db:
            for row in ordered_modules(db.execute('SELECT * FROM template_modules')):
                print(row['module_id'], row['entrypoint'], 'requires:', ', '.join(row['dependencies']) or '(none)')
    else:
        if args.body_file is None and args.dependencies is None:
            parser.error('Provide --body-file or --dependencies')
        with closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            count = replace_module(db, args.module_id,
                                   args.body_file.read_text() if args.body_file else None,
                                   args.dependencies)
        print(f'Replaced {count} module records with their IDs and dependency links preserved.')


if __name__ == '__main__':
    main()
