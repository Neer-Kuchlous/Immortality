#!/usr/bin/env python3
"""Compile a source under Data/tex or Data/asy to Data/pdf or Data/png, or
render a registered Manim scene (Data/py/<id>.py) to Data/mov/<id>.mov.

Examples (from the project root):
    python3 Data/scripts/compile.py tex/example.tex --format pdf
    python3 Data/scripts/compile.py example.asy --format png
    python3 Data/scripts/compile.py ANIMATION_UUID --quality l
    python3 Data/scripts/compile.py --stale            # list out-of-date animations
    python3 Data/scripts/compile.py --stale --render   # re-render them

PNG output contains every page: name.png for one page, name-1.png, etc.
Failed runs retain console logs and intermediate files in Data/.logs/, subject
to the shared 500 MB limit (oldest completed runs are removed first).
"""

import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


from content import export_content, export_package as export_content_package
from diagrams import export_package as export_diagram_package
from figures import export_package as export_figure_package, prepare as prepare_figures
from cache_retention import safe_prune as prune_cache
from log_retention import discard_directory, retained_directory

DATA = Path(__file__).resolve().parents[1]


def render_animation(registered, quality):
    """Render a registered scene's `Main` to its mov/ path, replacing the
    published video only after success. Failed runs keep logs in Data/.logs/."""
    file_id = registered['file_id']
    with retained_directory(DATA / '.logs', prefix=file_id + '-') as work:
        result = _render_animation(registered, quality, work)
        if result == 0:
            discard_directory(work)
    prune_cache()
    if result:
        message = f'Logs retained: {work}' if work.exists() else 'Logs removed by the 500 MB retention limit.'
        print(message, file=sys.stderr)
    return result


QUALITIES = ('l', 'm', 'h', 'p', 'k')


def stale_animations(render, quality=None):
    """Compare each registered animation's video build record with its scene
    and the current manim_modules; optionally re-render the stale ones."""
    from contextlib import closing
    from catalog import connect, identifier, projects
    from manim_modules import read_record, stale_reasons
    rows = []
    with closing(connect(readonly=True)) as db:
        for project in projects(db):
            for row in db.execute(f"SELECT * FROM {identifier(project['table_name'])} "
                                  "WHERE source_path LIKE 'py/%' ORDER BY folder, topic"):
                rows.append((project['name'], dict(row, project_id=project['project_id'])))
    stale = failures = 0
    for project, row in rows:
        label = ' / '.join(filter(None, [project, row['folder'], row['topic']])) + f" ({row['file_id']})"
        source, video = DATA / row['source_path'], DATA / row['document_path']
        if not source.is_file():
            print(f'{label}: missing source {row["source_path"]}', flush=True)
            failures += 1
            continue
        record = read_record(video) if video.is_file() else None
        reasons = stale_reasons(record, source.read_text()) if video.is_file() else ['not rendered']
        if not reasons:
            continue
        stale += 1
        print(f'{label}: ' + '; '.join(reasons), flush=True)
        if render:
            chosen = quality or (record or {}).get('quality')
            if render_animation(row, chosen if chosen in QUALITIES else 'h'):
                failures += 1
    print(f'{len(rows)} animations, {stale} out of date' +
          (f', {stale - failures} re-rendered, {failures} failed' if render and stale else ''))
    return 1 if failures or (stale and not render) else 0


def _render_animation(registered, quality, work):
    from manim_modules import publish, render_scene
    console = work / 'console.log'
    try:
        source = DATA / registered['source_path']
        video = render_scene(source.read_text(), work, registered['file_id'], quality, console)
        target = DATA / registered['document_path']
        publish(video, target)
    except (Exception, KeyboardInterrupt) as error:
        with console.open('a') as log:
            log.write(f'\n{type(error).__name__}: {error}\n')
        print(f'Render failed: {error}', file=sys.stderr)
        return 1
    print(target)
    return 0


def compile_source(source, output_format, dpi, project=None):
    with retained_directory(DATA / '.logs', prefix=source.stem + '-') as work:
        result = _compile_source(source, output_format, dpi, project, work)
        if result == 0:
            discard_directory(work)
    prune_cache()
    if result:
        message = f'Logs retained: {work}' if work.exists() else 'Logs removed by the 500 MB retention limit.'
        print(message, file=sys.stderr)
    return result


def _compile_source(source, output_format, dpi, project, work):
    console = work / 'console.log'
    env = os.environ.copy()
    # Keep source-relative TeX inputs available while intermediates stay in work.
    env['TEXINPUTS'] = os.pathsep.join(
        [str(work), str(source.parent), str(DATA / '.org'), str(DATA / 'tex'), str(DATA / 'template' / 'cls'),
         str(DATA.parent), env.get('TEXINPUTS', '')]
    )
    env['ASYMPTOTE_DIR'] = str(source.parent)

    def run(command):
        with console.open('a') as log:
            log.write('$ ' + shlex.join(command) + '\n')
            log.flush()
            subprocess.run(command, cwd=work, env=env, stdout=log,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           check=True)

    try:
        pdf = work / 'result.pdf'
        if source.suffix.lower() == '.tex':
            from catalog import find_source
            from project_templates import stage_class, project_record
            from catalog import connect
            from contextlib import closing
            registered = find_source(source, DATA)
            if registered:
                if project:
                    with closing(connect(readonly=True)) as db:
                        if project_record(db, project)['project_id'] != registered['project_id']:
                            raise ValueError('The document belongs to a different project.')
                project = registered['project_id']
            if not project:
                raise ValueError('Unregistered TeX sources require --project NAME or UUID.')
            stage_class(work / 'Document.cls', project)
            from project_constants import export_constants
            export_constants(work / 'ProjectConstants.tex', project,
                             registered['file_id'] if registered else None)
            from templates import export_macros
            export_content_package(work / 'Content.sty')
            export_diagram_package(work / 'Diagram.sty')
            export_figure_package(work / 'Figures.sty')
            export_macros(work / 'macros.sty', project)
            export_content(work / 'content-data.lua')
            run(['latexmk', '-lualatex', '-interaction=nonstopmode', '-halt-on-error',
                 '-file-line-error', '-jobname=result', str(source)])
            requests = work / 'result.diagrams'
            figure_requests = work / 'result.figures'
            figure_fingerprints = prepare_figures(figure_requests, work)
            fingerprints = {}
            if requests.exists() and requests.read_text().strip():
                from diagrams import prepare
                fingerprints = prepare(requests, work, run)
            if fingerprints or figure_fingerprints:
                run(['latexmk', '-g', '-lualatex', '-interaction=nonstopmode', '-halt-on-error',
                     '-file-line-error', '-jobname=result', str(source)])
                for kind, path, expected in [('Diagram', requests, fingerprints),
                                             ('Figure', figure_requests, figure_fingerprints)]:
                    actual = set(path.read_text().split()) if path.exists() else set()
                    if actual != set(expected):
                        raise RuntimeError(f'{kind} requests changed between passes; use stable UUID references.')
        else:
            run(['asy', '-noV', '-noView', '-keep', '-keepaux', '-f', 'pdf',
                 '-o', 'result', str(source)])
        if not pdf.is_file() or pdf.stat().st_size == 0:
            raise RuntimeError('Compiler did not produce a PDF.')

        from catalog import find_source
        registered = find_source(source, DATA) if source.suffix.lower() == '.tex' else None
        if registered and not registered['document_path'].endswith('.pdf'):
            raise RuntimeError('This catalog row publishes a video, not a compiled PDF.')
        destination = (DATA / registered['document_path']).parent if registered and output_format == 'pdf' else (
            DATA / output_format / source.relative_to(DATA / source.suffix.lower()[1:]).parent)
        destination.mkdir(parents=True, exist_ok=True)
        if output_format == 'pdf':
            target = DATA / registered['document_path'] if registered else destination / (source.stem + '.pdf')
            outputs = [(pdf, target)]
        else:
            run(['pdftoppm', '-png', '-r', str(dpi), str(pdf), str(work / 'page')])
            pages = sorted(work.glob('page-*.png'),
                           key=lambda p: int(p.stem.rsplit('-', 1)[1]))
            if not pages:
                raise RuntimeError('PDF conversion did not produce PNG files.')
            outputs = [(page, destination / (source.stem +
                        (f'-{i}' if len(pages) > 1 else '') + '.png'))
                       for i, page in enumerate(pages, 1)]
        for original, target in outputs:
            # Replace the published artifact only after compilation succeeds.
            staged = target.with_name('.' + target.name + '.pending')
            try:
                shutil.copy2(original, staged)
                os.replace(staged, target)
            finally:
                staged.unlink(missing_ok=True)
    except (Exception, KeyboardInterrupt) as error:
        with console.open('a') as log:
            log.write(f'\n{type(error).__name__}: {error}\n')
        print(f'Compilation failed: {error}', file=sys.stderr)
        return 1
    for _, target in outputs:
        print(target)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', nargs='?', help='Document UUID, or .tex/.asy path under Data')
    parser.add_argument('--format', choices=('pdf', 'png'), default='pdf')
    parser.add_argument('--dpi', type=int, default=200, help='PNG resolution (default: 200)')
    parser.add_argument('--project', help='Project name or UUID (required for unregistered TeX sources)')
    parser.add_argument('--quality', choices=QUALITIES,
                        help='Manim quality: l 480p15, m 720p30, h 1080p60 (default), p 1440p60, k 2160p60; '
                             'with --stale --render, defaults to each video\'s recorded quality')
    parser.add_argument('--stale', action='store_true',
                        help='List animations whose video is missing, untracked, or built from older sources/modules')
    parser.add_argument('--render', action='store_true', help='With --stale: re-render the listed animations')
    args = parser.parse_args()
    if args.stale:
        if args.source:
            parser.error('--stale checks every animation; omit the source')
        return stale_animations(args.render, args.quality)
    if args.render:
        parser.error('--render requires --stale')
    if not args.source:
        parser.error('a source is required')
    if args.dpi <= 0:
        parser.error('--dpi must be positive')
    from catalog import find_source
    registered = find_source(args.source, DATA)
    if registered and registered['source_path'].endswith('.py'):
        if args.format != 'pdf' or args.project:
            parser.error('Animations render to their registered .mov; omit --format and --project.')
        return render_animation(registered, args.quality or 'h')
    if registered and not registered['document_path'].endswith('.pdf'):
        parser.error('This catalog row is an imported video with no source to compile.')
    path = DATA / registered['source_path'] if registered else Path(args.source).expanduser()
    kind = path.suffix.lower().lstrip('.')
    if kind not in ('tex', 'asy'):
        parser.error('Source must have a .tex or .asy extension')
    base = (DATA / kind).resolve()
    candidates = ([path] if path.is_absolute() else
                  [Path.cwd() / path, DATA / path, base / path])
    source = next((p.resolve() for p in candidates
                   if p.is_file() and p.resolve().is_relative_to(base)), None)
    if source is None:
        parser.error(f'Source must be an existing file inside {base}')
    return compile_source(source, args.format, args.dpi, args.project)


if __name__ == '__main__':
    sys.exit(main())
