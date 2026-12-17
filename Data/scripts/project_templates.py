"""Project class/style selection."""
from contextlib import closing
import argparse
from pathlib import Path
import uuid

from catalog import DATA, connect, identifier
from templates import write_if_changed


def project_record(db, project):
    row = db.execute('SELECT * FROM projects WHERE project_id=? OR name=?', (project, project)).fetchone()
    if row is None:
        raise ValueError(f'Project not found: {project}')
    return dict(row)


TEMPLATE_HEADER = '% Template: '


def class_path(template_id, data=DATA):
    """A project's class file Data/template/cls/<template_id>.cls (schema 33: no table)."""
    if not template_id or str(uuid.UUID(template_id)) != template_id:
        raise ValueError('A canonical template UUID is required.')
    path = data/'template'/'cls'/f'{template_id}.cls'
    if not path.is_file() or not path.resolve().is_relative_to((data/'template'/'cls').resolve()):
        raise ValueError(f'Template class missing or outside template directory: {path}')
    return path


def template_classes(data=DATA):
    """{template_id: name} for every class file, named by its `% Template:` first line."""
    found = {}
    for path in sorted((data/'template'/'cls').glob('*.cls')):
        try:
            template_id = str(uuid.UUID(path.stem))
        except ValueError:
            continue
        if template_id == path.stem:
            first = path.read_text().split('\n', 1)[0]
            found[template_id] = first[len(TEMPLATE_HEADER):].strip() if first.startswith(TEMPLATE_HEADER) else ''
    return found


def style_path(style_id, data=DATA):
    """A project's mandatory style file Data/template/sty/<style_id>.sty."""
    if not style_id or str(uuid.UUID(style_id)) != style_id:
        raise ValueError('A canonical style UUID is required.')
    path = data/'template'/'sty'/f'{style_id}.sty'
    if not path.is_file() or not path.resolve().is_relative_to((data/'template'/'sty').resolve()):
        raise ValueError(f'Style file missing or outside the style directory: {path}')
    return path


def stage_class(destination, project, data=DATA):
    """Stage the project's class under the document-facing alias Document.cls."""
    with closing(connect(data, readonly=True)) as db:
        db.execute('BEGIN')
        row = project_record(db, project)
        source = class_path(row['template_id'], data)
        text = source.read_text()
    return write_if_changed(destination, text)


def insert_record(db, table, row):
    columns = ','.join(map(identifier, row))
    db.execute(f'INSERT INTO {identifier(table)} ({columns}) VALUES ({",".join("?" for _ in row)})', tuple(row.values()))


def replace_project(db, row):
    """Caller owns transaction. Preserve file IDs and append full history."""
    table = row['table_name']
    files = [dict(r) for r in db.execute(f'SELECT * FROM {identifier(table)}')]
    db.execute(f'DELETE FROM {identifier(table)}')
    db.execute('DELETE FROM projects WHERE project_id=?', (row['project_id'],))
    insert_record(db, 'projects', row)
    for file in files:
        insert_record(db, table, file)


def set_template(project, template_id, data=DATA):
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        class_path(template_id, data)
        row = project_record(db, project)
        if row['template_id'] == template_id:
            return
        row['template_id'] = template_id
        replace_project(db, row)


def set_style(project, style_id, data=DATA):
    from templates import style_modules
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        style_modules(db, style_path(style_id, data))  # Reject unknown module names before switching.
        row = project_record(db, project)
        if row['style_id'] == style_id:
            return
        row['style_id'] = style_id
        replace_project(db, row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    add = sub.add_parser('add')
    add.add_argument('name')
    add.add_argument('source', type=Path, help='Class source providing the logical class Document')
    style = sub.add_parser('add-style', help='Create Data/template/sty/<uuid>.sty with an empty module list')
    style.add_argument('name')
    style.add_argument('--modules', nargs='*', default=[], help='Module entrypoints to list, e.g. problem steps')
    assign = sub.add_parser('set-style', help="Change a project's style, preserving its IDs and history")
    assign.add_argument('project'); assign.add_argument('style_id')
    args = parser.parse_args()
    if args.command == 'add-style':
        style_id = str(uuid.uuid4())
        path = DATA/'template'/'sty'/f'{style_id}.sty'
        path.parent.mkdir(exist_ok=True)
        with path.open('x') as output:
            output.write(f'% Style: {args.name}\n% modules: {" ".join(args.modules)}\n')
        try:
            from templates import style_modules
            with closing(connect(readonly=True)) as db:
                style_modules(db, path)
        except BaseException:
            path.unlink(); raise
        print(f'{style_id} {args.name}\n{path}')
        return
    if args.command == 'set-style':
        set_style(args.project, args.style_id)
        print(f'Style selected for {args.project}: {args.style_id}')
        return
    if args.command == 'list':
        for template_id, name in sorted(template_classes().items(), key=lambda item: (item[1], item[0])):
            print(template_id, name)
        return
    text = args.source.read_text()
    if r'\ProvidesClass{Document}' not in text:
        parser.error(r'Class sources must declare \ProvidesClass{Document}, the per-build alias.')
    if not args.name.strip() or '\n' in args.name:
        parser.error('A one-line template name is required.')
    if text.startswith(TEMPLATE_HEADER):
        text = text.split('\n', 1)[1] if '\n' in text else ''
    template_id = str(uuid.uuid4())
    path = DATA/'template'/'cls'/f'{template_id}.cls'
    with path.open('x') as output:
        output.write(TEMPLATE_HEADER + args.name.strip() + '\n' + text)
    print(f'{template_id} {args.name}\n{path}')


if __name__ == '__main__':
    main()
