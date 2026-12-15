"""Compile database Asymptote diagrams into Data/.cache/diagrams/<diagram_id>/diagram.pdf.

Each diagram's folder holds its PDF and diagram.json (source fingerprint, PDF
checksum, format), which decide whether the cached PDF can be reused."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile

from cache_retention import mark_used

DATA = Path(__file__).resolve().parents[1]
UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
PREAMBLE = r'''settings.tex="pdflatex";
texpreamble("\usepackage{amsmath,amssymb}");
defaultpen(fontsize(11pt));
unitsize(0.85cm);
'''


# Compiler-owned LaTeX request and inclusion interface.
DIAGRAM_PACKAGE = r'''\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{Diagram}[2026/11/03 Database Asymptote figures]
\RequirePackage{graphicx}
\newwrite\diagramrequests
\AtBeginDocument{\immediate\openout\diagramrequests=\jobname.diagrams}
\AtEndDocument{\immediate\closeout\diagramrequests}
% The compiler resolves these requests from content.db between LaTeX passes.
\newcommand{\diagram}[2][]{%
  \immediate\write\diagramrequests{#2}%
  \IfFileExists{#2.pdf}{%
    \includegraphics[#1]{#2.pdf}%
  }{\fbox{Diagram pending}}%
}
\endinput
'''


def export_package(destination):
    from templates import write_if_changed
    write_if_changed(destination, DIAGRAM_PACKAGE)


# Top-level function definitions in a component body (`type name(`).
DEFINITION = re.compile(r'^[ \t]*(?:static\s+)?[A-Za-z_]\w*(?:\[\])*\s+([A-Za-z_]\w*)\s*\(', re.M)
KEYWORDS = {'if', 'for', 'while', 'return', 'else', 'new'}


def diagram_source(db, diagram_id):
    """Asymptote source: preamble, needed components (dependencies first), body.

    Dependencies come from the component_ids sets. Each component exposes one
    public name, its Macro, which its body must define; a diagram may not call
    another top-level function defined by its components (a private helper)."""
    row = db.execute('SELECT body, component_ids FROM diagrams WHERE diagram_id=?', (diagram_id,)).fetchone()
    if row is None:
        raise ValueError(f'Diagram not found: {diagram_id}')
    bodies, visiting, visited, macros, helpers = [], set(), set(), set(), set()
    def visit(component_id):
        component_id = component_id.lower()
        if component_id in visiting:
            raise ValueError('Component dependency cycle')
        if component_id in visited:
            return
        visiting.add(component_id)
        component = db.execute('SELECT body, Macro, component_ids FROM components WHERE component_id=?',
                               (component_id,)).fetchone()
        if component is None:
            raise ValueError(f'Component not found: {component_id}')
        body, macro, dependencies = component
        for dependency in sorted(json.loads(dependencies)):
            visit(dependency)
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', macro) or macro in macros:
            raise ValueError(f'Invalid or duplicate component Macro: {macro}')
        if not re.search(rf'\b{macro}\b', body):
            raise ValueError(f'Component {component_id} does not define its Macro {macro}')
        macros.add(macro)
        helpers.update(DEFINITION.findall(body))
        bodies.append(f'// Component {component_id}; Macro: {macro}\n{body}\n')
        visiting.remove(component_id)
        visited.add(component_id)
    for component_id in sorted(json.loads(row[1])):
        visit(component_id)
    private = helpers - macros - KEYWORDS - set(DEFINITION.findall(row[0]))
    called = sorted(name for name in private if re.search(rf'(?<![\w.]){name}\s*\(', row[0]))
    if called:
        raise ValueError(f'Diagram {diagram_id} calls private component helpers {called}; '
                         'call only component Macros')
    return PREAMBLE + '\n'.join(bodies) + '\n' + row[0] + '\n'



def publish(source, target):
    """Atomically publish one generated cache file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.', delete=False) as stream:
        staged = Path(stream.name)
    try:
        shutil.copy2(source, staged)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def prepare(requests, work, run, data=DATA):
    ids = sorted(set(requests.read_text().split())) if requests.exists() else []
    if not ids:
        return {}
    if any(UUID.fullmatch(identifier) is None for identifier in ids):
        raise ValueError('Diagram references must be lowercase canonical UUIDs')
    versions = []
    for executable in ('asy', 'pdflatex'):
        args = [executable, '--version']
        result = subprocess.run(args, capture_output=True, text=True, check=True)
        versions.append(result.stdout + result.stderr)
    toolchain = '\n'.join(versions) + Path(__file__).read_text()
    cache = data / '.cache'
    cache.mkdir(exist_ok=True)
    fingerprints = {}
    with sqlite3.connect((data / 'db/content.db').resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        for identifier in ids:
            source = diagram_source(db, identifier)
            fingerprint = hashlib.sha256((toolchain + source).encode()).hexdigest()
            fingerprints[identifier] = fingerprint
            folder = cache / 'diagrams' / identifier
            image = folder / 'diagram.pdf'
            metadata = folder / 'diagram.json'
            target = work / f'{identifier}.pdf'
            try:
                record = json.loads(metadata.read_text())
                content = image.read_bytes()
                if (record['fingerprint'] == fingerprint and
                        record['sha256'] == hashlib.sha256(content).hexdigest() and
                        content.startswith(b'%PDF-')):
                    target.write_bytes(content)
                    mark_used(image, metadata)
                    print(f'Diagram reused: {identifier}')
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                pass
            asy = work / f'{identifier}.asy'
            pdf = work / f'{identifier}.pdf'
            asy.write_text(source)
            run(['asy', '-noV', '-noView', '-f', 'pdf', '-o', str(pdf.with_suffix('')), str(asy)])
            content = target.read_bytes()
            if not content.startswith(b'%PDF-'):
                raise RuntimeError(f'Invalid rendered diagram: {identifier}')
            stamp = work / f'{identifier}.json'
            stamp.write_text(json.dumps({'fingerprint': fingerprint,
                                         'sha256': hashlib.sha256(content).hexdigest(),
                                         'format': 'pdf'}, indent=2) + '\n')
            publish(target, image)
            publish(stamp, metadata)
            print(f'Diagram compiled: {identifier}')
    return fingerprints
