"""Project/file values for the public constants declared in .org/Constants.tex."""
from contextlib import closing
import json
import re

from catalog import DATA, connect, identifier
from project_templates import project_record, replace_project, insert_record
from templates import write_if_changed


def default_names(data=DATA):
    text = (data / '.org/Constants.tex').read_text()
    return set(re.findall(r'^\\providecommand\{\\([A-Za-z]+)\}.*% project-default\s*$',
                          text, re.MULTILINE))


def validate_constants(value, data=DATA):
    if not isinstance(value, dict):
        raise ValueError('Project constants must be a JSON object.')
    allowed = default_names(data)
    for name, text in value.items():
        if name not in allowed:
            raise ValueError(f'Unsupported project default: {name}. Allowed: {", ".join(sorted(allowed))}')
        if not isinstance(text, str) or any(ord(c) < 32 and c not in '\n\r\t' for c in text):
            raise ValueError(f'{name} must be plain text without control characters.')
        if name == 'ChineseFontFile' and (not text.strip() or any(c in text for c in '\\{}%#\n\r\t')):
            raise ValueError('ChineseFontFile must be a literal filename without TeX syntax or control characters.')
    return value


def validate_version(version):
    if not isinstance(version, str) or not version.strip() or any(ord(c) < 32 for c in version):
        raise ValueError('Document version must be nonempty text without control characters.')
    return version


def tex_text(value):
    """Encode metadata as literal text, never executable TeX."""
    escapes = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}',
               '#': r'\#', '$': r'\$', '%': r'\%', '&': r'\&', '_': r'\_',
               '^': r'\textasciicircum{}', '~': r'\textasciitilde{}'}
    return ''.join(escapes.get(c, ' ' if c in '\n\r\t' else c) for c in value)


def export_constants(destination, project, file_id=None, data=DATA):
    with closing(connect(data, readonly=True)) as db:
        db.execute('BEGIN')
        row = project_record(db, project)
        values = dict(validate_constants(json.loads(row['constants_json']), data))
        values['ProjectName'] = row['name']
        if file_id is not None:
            file = db.execute(f'SELECT document_version FROM {identifier(row["table_name"])} WHERE file_id=?',
                              (file_id,)).fetchone()
            if file is None:
                raise ValueError('Document does not belong to the selected project.')
            values['DocumentVersion'] = validate_version(file['document_version'])
    text = '% Generated from content.db; edit the project/file record instead.\n'
    for name, value in sorted(values.items()):
        encoded = r'\detokenize{' + value + '}' if name == 'ChineseFontFile' else tex_text(value)
        text += '\\renewcommand{\\' + name + '}{' + encoded + '}\n'
    return write_if_changed(destination, text)


def set_constants(project, values, data=DATA):
    validate_constants(values, data)
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = project_record(db, project)
        if json.loads(row['constants_json']) == values:
            return
        row['constants_json'] = json.dumps(values, ensure_ascii=False, sort_keys=True)
        replace_project(db, row)


def set_version(file_id, version, data=DATA):
    validate_version(version)
    from catalog import find_source
    file = find_source(file_id, data)
    if file is None:
        raise ValueError('Document not found.')
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        project = project_record(db, file['project_id'])
        table = project['table_name']
        row = db.execute(f'SELECT * FROM {identifier(table)} WHERE file_id=?', (file['file_id'],)).fetchone()
        if row is None:
            raise ValueError('Document was removed.')
        row = dict(row)
        if row['document_version'] == version:
            return
        row['document_version'] = version
        db.execute(f'DELETE FROM {identifier(table)} WHERE file_id=?', (row['file_id'],))
        insert_record(db, table, row)
