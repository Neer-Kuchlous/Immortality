#!/usr/bin/env python3
"""Manage content.db/manim_modules and export them for Manim scenes.

A scene (Data/py/<file_id>.py) names the modules it uses on a `# modules:`
line; their dependencies are added automatically and the result is written,
dependencies first, to a generated `immortality.py` that the scene imports:

    # modules: LabeledTriangle angle_chase
    from immortality import *

Kinds: object (drawn things), style (the look; at most one per scene),
segment (reusable animation sequences called from the scene's Main).

  python3 Data/scripts/manim_modules.py list
  python3 Data/scripts/manim_modules.py add object "Labeled triangle" LabeledTriangle --body-file tri.py --dependencies DarkStyle
  python3 Data/scripts/manim_modules.py replace LabeledTriangle --body-file tri.py
  python3 Data/scripts/manim_modules.py remove LabeledTriangle
  python3 Data/scripts/manim_modules.py export SCENE_FILE_UUID

Dependencies and module arguments accept entrypoints or UUIDs. Generated
immortality.py files are disposable; edit module bodies in the database.
"""
import argparse
import ast
from contextlib import closing
import hashlib
import json
from pathlib import Path
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
import uuid

from catalog import DATA, connect
from cache_retention import mark_used
from templates import write_if_changed

MANIM = DATA.parent / '.venv' / 'bin' / 'manim'
# Manim's caches: MathTex/Tex (<hash>.tex + .svg) and Text (<hash>.svg) share
# text/; per-scene partial clips live in scenes/<stem>/<quality>/<hash>.mov.
TEXT_CACHE = DATA / '.cache' / 'text'
SCENE_CACHE = DATA / '.cache' / 'scenes'
KINDS = ('object', 'style', 'segment')
COLUMNS = ('module_id', 'kind', 'name', 'entrypoint', 'body', 'dependency_ids')
MODULES_LINE = re.compile(r'^#\s*modules:(.*)$', re.MULTILINE)
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def load(db):
    modules = {}
    for row in db.execute('SELECT * FROM manim_modules'):
        row = dict(row)
        row['dependencies'] = json.loads(row['dependency_ids'])
        modules[row['module_id']] = row
    return modules


def ordered(modules, roots=None):
    """Dependencies-first order of `roots` (default: all) and their closure."""
    state, result, stack = {}, [], []

    def visit(key):
        if key not in modules:
            raise ValueError(f'Missing Manim dependency: {key}')
        if state.get(key) == 1:
            raise ValueError('Manim dependency cycle: ' + ' -> '.join(stack + [key]))
        if state.get(key) == 2:
            return
        state[key] = 1
        stack.append(key)
        for dependency in sorted(modules[key]['dependencies']):
            visit(dependency)
        stack.pop()
        state[key] = 2
        result.append(modules[key])
    for key in sorted(modules if roots is None else roots):
        visit(key)
    return result


def resolve(modules, name):
    """Find a module by entrypoint or UUID."""
    for row in modules.values():
        if name in (row['entrypoint'], row['module_id']):
            return row
    raise ValueError(f'Unknown Manim module: {name}')


def parse_scene(text):
    """Return the module names on a scene's `# modules:` line(s), in order."""
    lines = MODULES_LINE.findall(text)
    if not lines:
        raise ValueError('Scene has no "# modules:" line (an empty "# modules:" is allowed).')
    names = [n for line in lines for n in re.split(r'[\s,]+', line.strip()) if n]
    bad = [n for n in names if not IDENTIFIER.fullmatch(n)]
    if bad:
        raise ValueError('Invalid module names on the "# modules:" line: ' + ', '.join(bad))
    return list(dict.fromkeys(names))


def defines(body, name):
    """True if the body defines `name` at top level (class, def, or assignment)."""
    for node in ast.parse(body).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return True
    return False


def check_body(entrypoint, body):
    try:
        ok = defines(body, entrypoint)
    except SyntaxError as error:
        raise ValueError(f'{entrypoint}: Python syntax error on line {error.lineno}: {error.msg}')
    if not ok:
        raise ValueError(f'{entrypoint}: the body must define {entrypoint} at top level')


def render(modules, roots):
    selected = ordered(modules, roots)
    styles = [m['entrypoint'] for m in selected if m['kind'] == 'style']
    if len(styles) > 1:
        raise ValueError('A scene can use only one Manim style; found: ' + ', '.join(styles))
    parts = ['# GENERATED from content.db/manim_modules for one scene. DO NOT EDIT.\n',
             'from manim import *\n']
    for row in selected:
        check_body(row['entrypoint'], row['body'])
        parts += [f"\n\n# {row['kind']} {row['entrypoint']} ({row['module_id']}): {row['name']}\n",
                  row['body'].strip('\n') + '\n']
    text = ''.join(parts)
    ast.parse(text)
    return text


def scene_text(scene, data=DATA):
    from catalog import find_source
    path = Path(scene)
    if not path.is_file():
        row = find_source(scene, data)
        if row is None or not row['source_path'].endswith('.py'):
            raise ValueError(f'Not a Manim scene file or registered animation: {scene}')
        path = data / row['source_path']
    return path.read_text()


def scene_modules(text, data=DATA):
    """Snapshot all modules and resolve the scene's `# modules:` roots."""
    names = parse_scene(text)
    with closing(connect(data, readonly=True)) as db:
        db.execute('BEGIN')
        modules = load(db)
    return modules, [resolve(modules, name)['module_id'] for name in names]


def export_scene(destination, text, data=DATA):
    """Write immortality.py for a scene's source text; return True if changed."""
    modules, roots = scene_modules(text, data)
    return write_if_changed(destination, render(modules, roots))


# Build record embedded in rendered videos as a QuickTime metadata tag.
RECORD_TAG = 'org.immortality.build'


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def module_hash(row):
    """Content version of a module (IDs survive replacement; bodies do not)."""
    return sha256(json.dumps([row['kind'], row['entrypoint'], row['body'], sorted(row['dependencies'])]))


def build_record(text, modules, roots, quality):
    return {'scene': sha256(text), 'quality': quality,
            'modules': {m['module_id']: module_hash(m) for m in ordered(modules, roots)}}


def tag_video(video, record, destination):
    """Copy `video` to `destination` with the build record (no re-encoding)."""
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(video), '-map', '0', '-c', 'copy',
                    '-movflags', 'use_metadata_tags',
                    '-metadata', RECORD_TAG + '=' + json.dumps(record, sort_keys=True, separators=(',', ':')),
                    str(destination)], check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return destination


def read_record(video):
    """Return a video's build record, or None if it has none (untracked)."""
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format_tags', '-of', 'json', str(video)],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(f'Cannot read {video}: {result.stderr.strip()}')
    try:
        record = json.loads(json.loads(result.stdout)['format']['tags'][RECORD_TAG])
        return record if isinstance(record, dict) else None
    except (KeyError, TypeError, ValueError):
        return None


def stale_reasons(record, text, data=DATA):
    """Why a video built with `record` differs from the scene `text` and the
    current database; an empty list means it is up to date."""
    if record is None:
        return ['untracked (no build record)']
    try:
        modules, roots = scene_modules(text, data)
    except ValueError as error:
        return [f'scene cannot be exported: {error}']
    current = build_record(text, modules, roots, record.get('quality'))
    reasons = [] if record.get('scene') == current['scene'] else ['scene source changed']
    old, new = record.get('modules') or {}, current['modules']
    for key in sorted(set(old) | set(new), key=lambda k: modules[k]['entrypoint'] if k in modules else k):
        name = modules[key]['entrypoint'] if key in modules else key
        if key not in modules:
            reasons.append(f'module {name} deleted')
        elif key not in new:
            reasons.append(f'{name} no longer used')
        elif key not in old:
            reasons.append(f'{name} newly used')
        elif old[key] != new[key]:
            reasons.append(f'{name} changed')
    return reasons


def render_scene(text, work, stem, quality, log, running=lambda: True, data=DATA):
    """Render scene source `text` (its `Main`) inside `work`; return the video path.

    The video carries a build record (scene hash, each used module's hash,
    quality) in its `org.immortality.build` metadata tag for stale checks.

    Writes immortality.py, a staged `<stem>.py` copy (keeping __pycache__ out of
    the source folder) and manim.cfg into `work`. Formula/text SVGs persist in
    Data/.cache/text/ and partial clips in Data/.cache/scenes/<stem>/<quality>/, so unchanged
    animations are not re-rendered. `running()` returning False aborts Manim.
    """
    modules, roots = scene_modules(text, data)
    write_if_changed(work / 'immortality.py', render(modules, roots))
    record = build_record(text, modules, roots, quality)
    (work / f'{stem}.py').write_text(text)
    video = work / 'video' / 'result.mov'
    video.unlink(missing_ok=True)
    # Protect this scene's reusable clips from a concurrent cache sweep.
    clips = SCENE_CACHE / stem
    if clips.is_dir():
        mark_used(*(path for path in clips.rglob('*') if path.is_file()))
    (work / 'manim.cfg').write_text(
        '[CLI]\nmax_files_cached = 1000\n'
        f'video_dir = {work / "video"}\n'
        f'tex_dir = {TEXT_CACHE}\n'
        f'text_dir = {TEXT_CACHE}\n'
        f'partial_movie_dir = {SCENE_CACHE}/{{module_name}}/{{quality}}\n')
    env = os.environ.copy()
    env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(work), env.get('PYTHONPATH')]))
    command = [str(MANIM), 'render', f'-q{quality}', '--format', 'mov', '--media_dir', str(work),
               '-o', 'result', '--progress_bar', 'none', '--config_file', 'manim.cfg', f'{stem}.py', 'Main']
    with open(log, 'a') as handle:
        handle.write('$ ' + shlex.join(command) + '\n')
        handle.flush()
        process = subprocess.Popen(command, cwd=work, env=env, stdout=handle,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            while process.poll() is None:
                if not running():
                    raise InterruptedError('Render stopped.')
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            # Manim's segment-order list is a diagnostic copy it never reads back.
            for manifest in clips.glob('*/partial_movie_file_list.txt'):
                manifest.unlink(missing_ok=True)
    if process.returncode:
        raise RuntimeError(f'Manim exited with status {process.returncode}: {manim_error(log)}')
    if not video.is_file() or video.stat().st_size == 0:
        raise RuntimeError('Manim did not produce a video.')
    tagged = video.with_name('tagged.mov')
    tagged.unlink(missing_ok=True)
    return tag_video(video, record, tagged)


def manim_error(log):
    """Manim's final error message from the console log (after its traceback box)."""
    lines = Path(log).read_text(errors='replace').splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith('$ '):
            lines = lines[index + 1:]
            break
    tail = next((lines[i + 1:] for i in range(len(lines) - 1, -1, -1) if lines[i].startswith('╰')), lines[-3:])
    return ' '.join(line.strip() for line in tail if line.strip()) or 'see the log'


def publish(video, target):
    """Atomically replace `target` with `video`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name('.' + target.name + '.pending')
    try:
        shutil.copy2(video, staged)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def insert(db, row):
    db.execute(f'INSERT INTO manim_modules({",".join(COLUMNS)}) VALUES({",".join("?" * len(COLUMNS))})',
               tuple(row[c] for c in COLUMNS))


def replace_module(db, name, body=None, dependencies=None):
    """Replace one module, reinserting its dependent closure with IDs preserved.

    Must run inside a caller-owned transaction; triggers revalidate every
    reinsertion (kind rules, cycles) and audit each delete/insert.
    """
    modules = load(db)
    target = resolve(modules, name)
    order = ordered(modules)
    if body is not None:
        check_body(target['entrypoint'], body)
        target['body'] = body
    if dependencies is not None:
        ids = sorted({resolve(modules, d)['module_id'] for d in dependencies})
        target['dependencies'], target['dependency_ids'] = ids, json.dumps(ids)
    new_order = ordered(modules)
    affected = {target['module_id']}
    for row in order:
        if affected.intersection(row['dependencies']):
            affected.add(row['module_id'])
    for row in reversed(order):
        if row['module_id'] in affected:
            db.execute('DELETE FROM manim_modules WHERE module_id=?', (row['module_id'],))
    for row in new_order:
        if row['module_id'] in affected:
            insert(db, row)
    return len(affected)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    add = sub.add_parser('add')
    add.add_argument('kind', choices=KINDS)
    add.add_argument('name')
    add.add_argument('entrypoint')
    add.add_argument('--body-file', type=Path, required=True)
    add.add_argument('--dependencies', nargs='*', default=[])
    replace = sub.add_parser('replace')
    replace.add_argument('module')
    replace.add_argument('--body-file', type=Path)
    replace.add_argument('--dependencies', nargs='*', help='Replace the dependency set; omit to preserve it')
    remove = sub.add_parser('remove')
    remove.add_argument('module')
    export = sub.add_parser('export', help="Write a scene's immortality.py")
    export.add_argument('scene', help='Scene file UUID or path')
    export.add_argument('--output', type=Path, default=DATA / '.logs/manim-export/immortality.py')
    args = parser.parse_args()
    try:
        if args.command == 'list':
            with closing(connect(readonly=True)) as db:
                modules = load(db)
            for row in ordered(modules):
                deps = ', '.join(modules[d]['entrypoint'] for d in row['dependencies']) or '(none)'
                print(f"{row['module_id']} {row['kind']:<7} {row['entrypoint']} requires: {deps}")
        elif args.command == 'add':
            body = args.body_file.read_text()
            check_body(args.entrypoint, body)
            with closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                modules = load(db)
                ids = sorted({resolve(modules, d)['module_id'] for d in args.dependencies})
                row = dict(module_id=str(uuid.uuid4()), kind=args.kind, name=args.name,
                           entrypoint=args.entrypoint, body=body, dependency_ids=json.dumps(ids))
                insert(db, row)
            print(row['module_id'])
        elif args.command == 'replace':
            if args.body_file is None and args.dependencies is None:
                parser.error('Provide --body-file or --dependencies')
            with closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                count = replace_module(db, args.module,
                                       args.body_file.read_text() if args.body_file else None,
                                       args.dependencies)
            print(f'Replaced {count} module records with their IDs and dependency links preserved.')
        elif args.command == 'remove':
            with closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                row = resolve(load(db), args.module)
                db.execute('DELETE FROM manim_modules WHERE module_id=?', (row['module_id'],))
            print(f"Removed {row['entrypoint']} ({row['module_id']})")
        else:
            text = scene_text(args.scene)
            default = DATA / '.logs/manim-export/immortality.py'
            if args.output.resolve() == default.resolve():
                from log_retention import retained_directory
                with retained_directory(DATA / '.logs', name='manim-export'):
                    export_scene(args.output, text)
            else:
                export_scene(args.output, text)
            print(args.output)
    except (ValueError, sqlite3.Error) as error:
        raise SystemExit(f'Error: {error}')


if __name__ == '__main__':
    main()
