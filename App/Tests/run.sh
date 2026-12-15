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
    for name, table, options in [('Notes','notes_files',catalog.NOTES_FIELDS),('Research','research_files',[['Draft','Final'],['Main','Appendix'],['First','Last']]),('Optimization','optimization_files',[])]:
        schema=catalog.field_schema(options)
        catalog.execute_script(db,catalog.project_sql(table,schema))
        db.execute('INSERT INTO projects VALUES(?,?,?,?)',(name,name,table,json.dumps(schema)))
        project=db.execute('SELECT * FROM projects WHERE name=?',(name,)).fetchone()
        uid=catalog.register(db,project,'Vessel' if not options else 'IMO','Vessel Optimization' if not options else 'Topic',[v[0] for v in options])
        if name in ('Notes','Optimization'):
            # Use an existing valid PDF only as an immutable fixture.
            shutil.copy2(next((root/'Data/pdf').rglob('*.pdf')),data/f'pdf/{uid}.pdf')
        if name=='Notes': catalog.register(db,project,'IMO','Topic',['Derivation','Solution'])
    schema = catalog.field_schema(catalog.NOTES_FIELDS)
    catalog.execute_script(db, catalog.project_sql('nullable_files', schema))
    db.execute('INSERT INTO projects VALUES(?,?,?,?)', ('nullable', 'Nullable', 'nullable_files', json.dumps(schema)))
    project = db.execute("SELECT * FROM projects WHERE name='Nullable'").fetchone()
    for values in [('Derivation','Main'), ('Derivation','Solution'), ('Exercise',None), ('LongList',None)]:
        catalog.register(db,project,'IMO','Algebra',values)
    catalog.register(db,project,'IMO','Standalone',[None,None])
    catalog.register(db,project,'IMO','First null',[None,'Main'])
    catalog.register(db,project,'IMO','First null',[None,'Solution'])
    schema = catalog.field_schema([])
    catalog.execute_script(db, catalog.project_sql('video_files', schema))
    db.execute('INSERT INTO projects VALUES(?,?,?,?)', ('videos', 'Videos', 'video_files', json.dumps(schema)))
    project = db.execute("SELECT * FROM projects WHERE name='Videos'").fetchone()
    vid = catalog.register(db,project,'','Clip',[],video=True)
    (data/'mov').mkdir(); (data/'mov'/f'{vid}.mov').write_bytes(b'placeholder')
PY
swiftc -parse-as-library -target arm64-apple-macosx13.0 \
  "$ROOT/App/Source/Data.swift" "$ROOT/App/Source/Backend.swift" \
  "$ROOT/App/Tests/CatalogTests.swift" -lsqlite3 -o "$TEST_DIR/tests"
"$TEST_DIR/tests" "$TEST_DIR"
