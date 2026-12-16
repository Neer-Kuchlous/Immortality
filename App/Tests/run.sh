#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
TEST_DIR=$(mktemp -d "${TMPDIR:-/tmp}/immortality-catalog.XXXXXX")
trap 'rm -rf "$TEST_DIR"' EXIT
python3 - "$ROOT" "$TEST_DIR" <<'PY'
from pathlib import Path
import json, shutil, sqlite3, sys
root, data = map(Path, sys.argv[1:])
sys.path.insert(0,str(root/'Data/scripts'))
import catalog
(data/'db').mkdir(); (data/'pdf').mkdir()
with sqlite3.connect(data/'db/content.db') as db:
    db.row_factory = sqlite3.Row
    db.executescript(catalog.registry_sql())
    catalog.add_archetype(db, 'Standalone', [])
    catalog.add_archetype(db, 'Notes', [('Kind', ['Derivation','Exercise','LongList','Shortlist']), ('Part', ['Main','Solution'])])
    catalog.add_archetype(db, 'Research', [('Stage', ['Draft','Final']), ('Section', ['Main','Appendix']), ('Order', ['First','Last'])])
    catalog.add_archetype(db, 'Problem/Solution', [('Part', ['Problem','Solution'])])
    def project(name, table):
        catalog.execute_script(db, catalog.project_sql(table))
        db.execute('INSERT INTO projects VALUES(?,?,?)', (name, name, table))
        return db.execute('SELECT * FROM projects WHERE name=?', (name,)).fetchone()
    pdf = next((root/'Data/pdf').rglob('*.pdf'))  # An existing valid PDF, used only as an immutable fixture.
    notes = project('Notes', 'notes_files')
    shutil.copy2(pdf, data/f"pdf/{catalog.register(db,notes,'IMO','Topic',['Derivation','Main'],'Notes')}.pdf")
    catalog.register(db,notes,'IMO','Topic',['Derivation','Solution'],'Notes')
    catalog.register(db,project('Research','research_files'),'IMO','Topic',['Draft','Main','First'],'Research')
    shutil.copy2(pdf, data/f"pdf/{catalog.register(db,project('Optimization','optimization_files'),'Vessel','Vessel Optimization')}.pdf")
    mixed = project('Mixed', 'mixed_files')
    for values in [('Derivation','Main'), ('Derivation','Solution'), ('Exercise','Main')]:
        catalog.register(db,mixed,'IMO','Algebra',values,'Notes')
    catalog.register(db,mixed,'IMO','Standalone')
    for part in ('Problem','Solution'):
        catalog.register(db,mixed,'IMO','Single',[part],'Problem/Solution')
    vid = catalog.register(db,project('Videos','video_files'),'','Clip',video=True)
    (data/'mov').mkdir(); (data/'mov'/f'{vid}.mov').write_bytes(b'placeholder')
PY
swiftc -parse-as-library -target arm64-apple-macosx13.0 \
  "$ROOT/App/Source/Data.swift" "$ROOT/App/Source/Backend.swift" \
  "$ROOT/App/Tests/CatalogTests.swift" -lsqlite3 -o "$TEST_DIR/tests"
"$TEST_DIR/tests" "$TEST_DIR"
