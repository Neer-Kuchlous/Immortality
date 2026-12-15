#!/usr/bin/env python3
"""Import PNG bytes into content.db and stage requested figures for LaTeX."""
import argparse
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import uuid

from catalog import DATA, connect

from cache_retention import mark_used

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
FIGURE_PACKAGE = r'''\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{Figures}[2026/12/01 Database PNG figures]
\RequirePackage{graphicx}
\InputIfFileExists{figure-assets.tex}{}{}
\newwrite\figureassetrequests
\AtBeginDocument{\immediate\openout\figureassetrequests=\jobname.figures}
\AtEndDocument{\immediate\closeout\figureassetrequests}
\newcommand{\figureasset}[2][]{%
  \immediate\write\figureassetrequests{#2}%
  \IfFileExists{#2.png}{\includegraphics[#1]{#2.png}}{\fbox{Figure pending}}%
}
\endinput
'''


def export_package(destination):
    from templates import write_if_changed
    write_if_changed(destination, FIGURE_PACKAGE)


def export_manifest(destination, data=DATA):
    """Small dependency file lets latexmk notice database changes in watch mode."""
    from templates import write_if_changed
    with closing(connect(data, readonly=True)) as db:
        rows = db.execute('SELECT figure_id,sha256 FROM figures ORDER BY figure_id').fetchall()
    write_if_changed(destination, '% Generated figure identities and checksums.\n' +
                     ''.join(f'% {row[0]} {row[1]}\n' for row in rows))


def validate_png(payload):
    """Fully decode the original PNG before trusting its format and dimensions."""
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError('PNG import requires Pillow in this Python environment (python -m pip install Pillow).') from error
    try:
        with Image.open(io.BytesIO(payload)) as image:
            if image.format != 'PNG':
                raise ValueError('Only PNG images are supported.')
            image.verify()
        with Image.open(io.BytesIO(payload)) as image:
            if getattr(image, 'n_frames', 1) != 1:
                raise ValueError('Use a static PNG, not an animated PNG.')
            image.load()
            return image.size
    except (OSError, SyntaxError) as error:
        raise ValueError(f'Invalid PNG: {error}') from error


# Content tables that list their figures in figure_ids (schema 31).
OWNERS = {'nugget': (('nuggets', 'nugget_id'), ('raw_problems', 'nugget_id')),
          'solution': (('solutions', 'solution_id'), ('raw_solutions', 'solution_id'))}


def referrers(db, table):
    """(child table, child column, parent column) for every foreign key into table."""
    found = []
    for (child,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        for key in db.execute(f'PRAGMA foreign_key_list("{child}")').fetchall():
            if key[2] == table:
                found.append((child, key[3], key[4]))
    return found


def replace_row(db, table, rowid, changes):
    """Replace one row by audited delete/reinsert with `changes` applied.

    Rows that reference it (solutions, group memberships, competition and book
    links, ...) would block or cascade the delete, so they are saved and deleted
    first, outside-in, then reinserted inside-out unchanged. Call inside a
    transaction with foreign keys on: either everything is rebuilt or nothing."""
    saved, seen, cache = [], set(), {}
    def take_apart(name, row_id):
        if (name, row_id) in seen:
            return
        seen.add((name, row_id))
        db_row = db.execute(f'SELECT * FROM "{name}" WHERE rowid=?', (row_id,))
        columns = [d[0] for d in db_row.description]
        values = dict(zip(columns, db_row.fetchone()))
        if name not in cache:
            cache[name] = referrers(db, name)
        for child, column, parent_column in cache[name]:
            for (child_id,) in db.execute(f'SELECT rowid FROM "{child}" WHERE "{column}"=?',
                                          (values[parent_column],)).fetchall():
                take_apart(child, child_id)
        saved.append((name, values))
        db.execute(f'DELETE FROM "{name}" WHERE rowid=?', (row_id,))
    take_apart(table, rowid)
    saved[-1][1].update(changes)
    for name, values in reversed(saved):
        columns = list(values)
        db.execute(f'INSERT INTO "{name}" ({",".join(chr(34) + c + chr(34) for c in columns)}) '
                   f'VALUES ({",".join("?" * len(columns))})', [values[c] for c in columns])
    return len(saved)


def add_figure(db, kind, owner_id, figure_id):
    """Add figure_id to a nugget's or solution's figure_ids (no change if present)."""
    for table, key in OWNERS[kind]:
        row = db.execute(f'SELECT rowid, figure_ids FROM {table} WHERE {key}=?', (owner_id,)).fetchone()
        if row is not None:
            listed = json.loads(row[1])
            if figure_id.lower() in listed:
                return False
            ids = json.dumps(sorted(set(listed) | {figure_id.lower()}), separators=(',', ':'))
            replace_row(db, table, row[0], {'figure_ids': ids})
            return True
    raise ValueError(f'No {kind} with UUID {owner_id}.')


def import_png(source, name=None, *, nugget_ids=(), solution_ids=(), data=DATA):
    source = Path(source)
    payload = source.read_bytes()
    width, height = validate_png(payload)
    digest = hashlib.sha256(payload).hexdigest()
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT figure_id FROM figures WHERE sha256=?', (digest,)).fetchone()
        figure_id = existing[0] if existing else str(uuid.uuid4())
        if not existing:
            db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)',
                       (figure_id, source.stem if name is None else name, payload, digest, width, height))
        for kind, ids in (('nugget', nugget_ids), ('solution', solution_ids)):
            for owner in sorted(set(ids)):
                add_figure(db, kind, owner, figure_id)
        if db.execute('PRAGMA foreign_key_check').fetchall():
            raise sqlite3.IntegrityError('Rebuilt rows left a broken reference.')
    return figure_id


def write_bytes_if_changed(target, payload):
    target = Path(target)
    if target.is_file() and target.read_bytes() == payload:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.', delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    return True


def prepare(requests, work, data=DATA):
    """Extract only requested images from a consistent snapshot; cache is disposable."""
    ids = sorted(set(requests.read_text().split())) if requests.exists() else []
    if any(UUID.fullmatch(key) is None for key in ids):
        raise ValueError('Figure references must be lowercase canonical UUIDs.')
    if not ids:
        return {}
    fingerprints = {}
    with closing(connect(data, readonly=True)) as db:
        db.execute('BEGIN')
        for key in ids:
            row = db.execute('SELECT png_data,sha256 FROM figures WHERE figure_id=?', (key,)).fetchone()
            if row is None:
                raise ValueError(f'Figure not found: {key}')
            payload, digest = row
            if hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError(f'Figure checksum mismatch: {key}')
            cached = data / '.cache/figures' / f'{key}.png'
            write_bytes_if_changed(cached, payload)
            mark_used(cached)
            write_bytes_if_changed(work / f'{key}.png', payload)
            fingerprints[key] = digest
    return fingerprints


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('import', help='Validate and store a static PNG; print its UUID')
    add.add_argument('source', type=Path)
    add.add_argument('--name')
    add.add_argument('--nugget', action='append', default=[], help='Add to a nugget\'s figure_ids (repeatable)')
    add.add_argument('--solution', action='append', default=[], help='Add to a solution\'s figure_ids (repeatable)')
    commands.add_parser('list', help='List metadata without loading image bytes')
    args = parser.parse_args()
    try:
        if args.command == 'import':
            print(import_png(args.source, args.name, nugget_ids=args.nugget, solution_ids=args.solution))
        else:
            with closing(connect(readonly=True)) as db:
                for row in db.execute('SELECT figure_id,name,width_px,height_px,length(png_data) AS bytes,sha256 FROM figures ORDER BY name,figure_id'):
                    print('\t'.join(str(v) for v in row))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'Figures: {error}\n')


if __name__ == '__main__':
    main()
