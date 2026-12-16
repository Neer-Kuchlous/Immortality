# Working in Immortality

Immortality is a LaTeX/Asymptote/Manim document system. Content lives in the
SQLite database `Data/db/content.db`; documents reference it by UUID and are
compiled by the scripts in `Data/scripts/`; a small macOS app browses the results.

## Storage restrictions

- `Data/.logs/` (completed logs and build intermediates): at most 500 MB, oldest
  whole entries deleted first, via `Data/scripts/log_retention.py`
  (`retained_directory` for writers). Never prune `Workspace/**/.logs/`, which
  holds live watcher files.
- `Data/.cache/` (regenerable diagram PDFs, figure PNGs, Manim SVGs/clips): at
  most 1 GB, least recently used first, via `Data/scripts/cache_retention.py`.
  Entries used in the last hour are kept. Builds call `mark_used()` on reuse.
- Never create `.backup` or `.backups` directories anywhere in the project.
- `Data/.org/` contains only `Constants.tex` and `buckets.json` (the curriculum).
- Keep the project root tidy; no build debris there. Derive paths from the
  script location, never hardcoded usernames or absolute paths.

## Git

The project folder is the GitHub repository `Neer-Kuchlous/Immortality`
(public). `.gitignore` is an allow-list: only `AGENTS.md`, `App/Source`,
`App/Tests`, the app's `Info.plist`, `Data/.org`, `Data/template`,
`Data/scripts` (not `temp/`) and `Data/db/schema.sql` are tracked. Content
(`content.db`, `Data/tex`, PDFs, photos, videos, `Source/`, `Workspace/`) and
`notes.md` stay local. Commit or push only when asked.

## Folders

- `Workspace/`: quick drafting (`Draft.tex` belongs to Notes; other projects'
  workspaces at `Workspace/<project_id>/`, created only on request). Drafts stay
  out of `Data/` and the app library unless the user asks to promote them.
- `Data/`: durable content, document sources (`tex/<file_id>.tex`), outputs
  (`pdf/<file_id>.pdf`), templates and tooling.
- `Data/png/` (user's photos), `Data/mov/` (catalog videos), `Data/py/` (Manim
  scene sources): intentional; never delete or clean up.
- `Data/template/cls/<uuid>.cls` (classes) and `Data/template/sty/<uuid>.sty`
  (project styles).
- `App/`: Swift sources and headless tests; the built `Immortality.app` sits in
  the project root next to `Data/`.
- `Data/tex/Bucket/`: old generated fragments, not authoritative; do not regenerate.

## Scripts and AI workers

Maintained modules in `Data/scripts/`: `compile.py`, `draft.py`, `content.py`,
`diagrams.py`, `figures.py`, `catalog.py`, `templates.py`,
`project_templates.py`, `project_constants.py`, `manim_modules.py`,
`scene_draft.py`, `cache_retention.py`, `log_retention.py`,
`archetype_usage.py` (files per archetype), `vectors.py` (vector database). Tests:
`python3 -m unittest discover -s Data/scripts/tests -v`.

- `Data/scripts/temp/`: task-specific scripts; delete them when the task is
  done (keep the directory). Compilation must never depend on them.
- `Data/scripts/prompts/`: short reusable AI prompt templates; may remain.
- `Workspace/.temp/<run_id>/<task_id>/`: AI worker staging, one directory per
  worker. Workers never write to another worker's directory or the database.

Handoff: a script writes `input.json` (stable item IDs) and gives the worker the
task ID, the input's SHA-256, the task and the result schema. The worker writes
`output.json.tmp`, then renames it to `output.json`:
`{"task_id":"...","input_sha256":"...","status":"ok","results":[],"errors":[]}`,
one result per item; incomplete work is `status: "error"`. A script validates
JSON, ID, hash, coverage, schema and content; any failure blocks the write. Only
a programmatic importer writes to the database, within the authorized scope.
Delete staging once results are persisted or the run is abandoned.

## Drafting in Workspace

```sh
python3 Data/scripts/draft.py            # compile Notes' Workspace/Draft.tex once
python3 Data/scripts/draft.py --watch    # background latexmk watcher
python3 Data/scripts/draft.py --stop
python3 Data/scripts/draft.py --project NAME --create   # only when requested
```

- Logs, generated packages, database export and the watcher PID live in
  `<workspace>/.logs/`. The watcher re-exports database content, `macros.sty`
  and the project's class when they change. Don't stop it for unrelated tasks;
  restart it after changing compiler code or moving the project.
- For routine draft edits, save and let the watcher compile; don't check the PDF
  unless asked or a problem is reported.
- Manim drafts: `python3 Data/scripts/scene_draft.py [--create|--watch|--stop]
  [--project P] [--quality l|m|h|p|k]` renders `<workspace>/Draft.py` to
  `Draft.mov`; failed renders keep the last good video.

## Durable compilation

```sh
python3 Data/scripts/catalog.py list                 # resolve names to UUIDs
python3 Data/scripts/compile.py <file_id> --format pdf
python3 Data/scripts/compile.py asy/example.asy --format png
```

- Compile registered documents by UUID. The compiler stages the owning
  project's class as `Document.cls`; unregistered `.tex` needs `--project`.
- Output replaces the previous PDF only on success. Failed runs keep logs in
  `Data/.logs/`; successful runs delete their working directory.
- New document preambles:

```latex
\input{Constants.tex}
\documentclass{Document}
\usepackage{macros}
\usepackage{Content} % database text: \nugget{UUID}, \solutionentry{UUID}
\usepackage{Diagram} % database Asymptote: \diagram[opts]{uuid}
\usepackage{Figures} % database PNGs: \figureasset[opts]{uuid}
```

- `Content`, `Diagram`, `Figures` and `macros.sty` are generated per build by
  `content.py`, `diagrams.py`, `figures.py` and `templates.py`; edit the Python,
  never the generated `.sty`.
- Bodies rendered from the book/competition tables need `amsmath`, `amssymb`,
  `cancel`, `multirow` and `enumitem`.

### Diagrams

- `diagrams.body` is Asymptote; `components.body` holds reusable functions,
  each exposing exactly one public name, its `Macro`. Other top-level helpers
  are private, prefixed with the component's tag. Diagrams and components list
  their direct dependencies in `component_ids`; the exporter adds the rest.
  Pass shared state as arguments, not globals.
- The build discovers `\diagram` requests on a first LaTeX pass, runs Asymptote,
  then includes the PDFs. Cache: `Data/.cache/diagrams/<id>/diagram.pdf` +
  `diagram.json` (fingerprint includes components and the full text of
  `diagrams.py`, so any edit to `diagrams.py` invalidates every cached diagram;
  avoid editing it).
- `diagrams.py`'s preamble sets `unitsize(0.85cm)`, which overrides `size(...)`.
  A diagram that calls `size` must start with `unitsize(0);`.
- The `olympiad`/`cse5` modules are not installed; use the components `foot`,
  `circumcenter`, `incenter`, `excenter`, `inradius`, `incircle`,
  `circumcircle`, `orthocenter`, `rightanglemark`, `pathticks`. Under
  `import geometry`, `circle(pair, real)` needs a `(point)` cast.
- `functionTable` and `truthTable` are the table components.

### PNG figures

`figures(figure_id, name, png_data, sha256, width_px, height_px)` stores
original PNG bytes. Import with `python3.10 Data/scripts/figures.py import
image.png --name "..." [--nugget ID] [--solution ID]` (needs Pillow); list with
`figures.py list`. Rows list the figures they use in `figure_ids`; placement is
by `\figureasset`. `changelog` never records `png_data`, so deleted image bytes
are unrecoverable.

### Templates, styles and constants

- `projects.template_id` names a class file; its first line `% Template: <name>`
  is its name. The class holds layout/typography only.
- `projects.style_id` names `Data/template/sty/<id>.sty`. Its `% modules:` line
  lists the `template_modules` entrypoints it uses (dependencies are added
  automatically); the rest of the file is appended verbatim. A command missing
  from the style fails with "Undefined control sequence": add its entrypoint.
- `template_modules` (module_id, name, unique entrypoint, body,
  dependency_ids) are the shared LaTeX commands (`\problem`, `\note`, `\steps`,
  `\DocTitle`, `\initdocument{Title}`, ...). Edit with
  `templates.py replace MODULE_UUID --body-file f.tex` (IDs preserved).
- `Data/.org/Constants.tex` defines fallback constants; lines marked
  `project-default` may be overridden in `projects.constants_json`
  (`catalog.py set-constants`). `\ProjectName` comes from `projects.name`,
  `\DocumentVersion` from the file row (`catalog.py set-version`).

```sh
python3 Data/scripts/templates.py list | styles | export --project Notes
python3 Data/scripts/project_templates.py list
python3 Data/scripts/project_templates.py add "Name" path/to/class.cls
python3 Data/scripts/project_templates.py add-style "Name" --modules problem steps
python3 Data/scripts/project_templates.py set-style PROJECT STYLE_UUID
python3 Data/scripts/catalog.py set-template PROJECT TEMPLATE_UUID
```

### Manim

Manim Community is in the project `.venv/` (`.venv/bin/manim`). Scenes are
`Data/py/<id>.py`: a `# modules:` line, `from immortality import *`, one
`class Main(Scene)`. `manim_modules` (kinds `object`, `style`, `segment`) are
the reusable building blocks; the build writes the needed ones into a generated
`immortality.py`. Manim text does not use the project LaTeX setup.

```sh
python3 Data/scripts/manim_modules.py list | add | replace | remove | export
python3 Data/scripts/compile.py SCENE_UUID --quality l   # l, m, h (default), p, k
python3 Data/scripts/compile.py --stale [--render]       # out-of-date animations
```

## Database rules

`Data/db/content.db` is the live database; `Data/db/schema.sql` documents the
schema (it does not migrate the live database). Schema version 40.

- **No updates or replacement writes** on content, relationship, catalog or
  module tables: change a row by deleting and reinserting it (same UUID) in one
  transaction, taking dependents apart outside-in and rebuilding inside-out.
- Always `PRAGMA foreign_keys = ON`, parameterized SQL, transactions. Empty
  strings are allowed; NULL names/bodies are not.
- Never recreate the database, clear tables, disable enforcement or change UUIDs
  for convenience. Exception, only with user permission: an enforcement trigger
  may be dropped inside the same transaction as the change and recreated with
  identical SQL before commit, with explicit checks of what it enforced.
- Before a schema change: back up the database outside the project, test on a
  copy, keep `schema.sql` in sync, then delete the backup and copies.
- `changelog` audits every insert/delete with a JSON snapshot. It is capped at
  500 MB (`changelog_retention`: limit 500,000,000, target 450,000,000); the
  oldest events are pruned automatically. Edit history only on request.

Tables:

- `nuggets(nugget_id, name, type ∈ knowledge|idea|problem, body)` and
  `solutions(solution_id, problem_id, name, body)`: ordinary content.
- `raw_problems` / `raw_solutions`: same shape, for competition and book
  content. A UUID belongs to only one of the ordinary/raw tables. One problem
  may have many solutions; problems with solutions cannot be deleted.
- `diagrams(diagram_id, name, body, component_ids)`,
  `components(component_id, name, Macro, body, component_ids)`. A diagram whose
  UUID appears in any body cannot be deleted (`diagrams_referenced_no_delete`);
  a listed component cannot be deleted; component cycles are rejected. Find
  usage with `body LIKE '%<uuid>%'`.
- `figures`, listed in `figure_ids` on the four content tables (sorted
  lowercase UUID JSON sets, like `component_ids`).
- `competitions(competition_id, series, name, year)`, unique on
  (series, name, year), and `competitions_links(problem_id, competition_id, path)`.
- `books(book_id, name)` (no other metadata) and
  `book_links(problem_id, book_id, path)`.
- `representative_groups` / `representative_group_members` (below).
- `archetypes` (below), `template_modules`, `manim_modules`, `projects`,
  per-project file tables, `workspaces`.

Link paths are relative, slash-delimited, with a trailing slash (`''`, `3/`,
`A/3/`); no leading slash, empty, `.` or `..` segments.

The sources of all imported collections were deleted: the database is the only
copy of its content.

**Before adding, importing, editing or classifying problems, solutions, books,
competitions, representative groups, curriculum entries or NEOPS worksheets,
read `notes.md`** (content conventions; local only, not in git).

## Vector database

`Data/db/vectors.db` holds embeddings of the raw content for similarity search.
It is derived and regenerable: not audited, rows freely replaced, not in git.

- One row per `raw_problems`/`raw_solutions` pair, plus one problem-only row
  (`solution_id ''`) per problem without solutions. The embedded text is the
  stored bodies, unchanged: `Problem:\n<body>\n\nSolution:\n<body>`. Tested on
  the representative groups, problem + solution retrieves same-reasoning
  solutions better than solution-only or problem-only text, and stripping `%`
  comment lines does not help.
- Model `Qwen/Qwen3-Embedding-0.6B` (last-token pooling, L2-normalized), cap
  4096 tokens (longer texts truncated), vectors 1024 float16 values. Tables:
  `meta(key, value)` (model, dim, max_tokens, dtype, built_at) and
  `pairs(problem_id, solution_id, text_sha256, tokens, vector)`; `tokens` is
  the count before truncation.
- `.venv/bin/python Data/scripts/vectors.py build [--limit N]` embeds new or
  changed pairs (by text hash) and removes vanished ones, committing in chunks
  so an interrupted build resumes; `vectors.py status` reports the state. On
  this Mac (M3, 8 GB) it runs about 1,700–2,000 tokens/s, fine for increments.
  Changing the model or token cap re-embeds everything.
- Full rebuilds run faster on Kaggle's free GPUs (2× T4, about 70 minutes for
  the whole set): upload the deduplicated pair texts as a private dataset, run
  a private GPU notebook with the same model and settings, then check a sample
  against local vectors (cosine ≥ 0.999) before loading. The Kaggle CLI uses
  the API token at `~/.kaggle/kaggle.json`.
- Kaggle copies: the private dataset `immortality-pair-texts` (the pair texts
  as of 2026-12-16) and the private notebook `immortality-embed` (with its
  output vectors) remain on the user's Kaggle account. They are kept on
  purpose: do not delete them until the user says otherwise.

## Project catalog and app

- `projects(project_id, name, table_name, constants_json, template_id,
  style_id)`. Each project has its own file table (read its name from
  `projects.table_name`) with `file_id, folder, topic, archetype_id,
  values_json, source_path, document_path, document_version`. Folders are
  logical.
- `archetypes(archetype_id, name, fields_json)`: reusable field sets.
  `fields_json` is an ordered list of `{"name", "options"}`; field order is
  button order, option order is dot/cycle order, the first option is the
  default. Any file row may use any archetype; all files of one topic share
  one. `values_json` gives every field of the archetype one option, keyed by
  field name, in field order, minified (`catalog.values_json` builds it);
  variants of a topic differ in `values_json`. An archetype in use cannot be
  deleted, and a replacement may not drop an option still in use.
- Archetypes: Standalone (no fields), Notes (Kind:
  Derivation/Exercise/LongList/Shortlist × Part: Main/Solution),
  Problem/Solution (Part: Problem/Solution). Each project file table carries a
  trigger on `archetypes` (`<table>_archetype_values`); drop it with the table.
- Videos (`add-video`, QuickTime `.mov` copied to `Data/mov/`) and animations
  (`add-animation`, creates `Data/py/<id>.py`) are also file rows.

```sh
python3 Data/scripts/catalog.py add Notes IMO Combinatorics --archetype Notes Derivation Solution
python3 Data/scripts/catalog.py add Notes IMO "Standalone"      # archetype defaults to Standalone
python3 Data/scripts/catalog.py create-project NAME --style STYLE_UUID [--template UUID]
python3 Data/scripts/archetype_usage.py                         # files per archetype and project
python3 Data/scripts/catalog.py set-constants Notes --json-file defaults.json
python3 Data/scripts/catalog.py set-version DOCUMENT_UUID 2.1
```

App (`App/Source/Data.swift`, `Backend.swift`, `Frontend.swift`): read-only
catalog browser with a project picker per window, dot controls cycling each
row's archetype fields,
PDF/video display and copy buttons. Build after authorized Swift changes, then
let the user test (don't launch or automate the UI):

```sh
swiftc -parse-as-library -target arm64-apple-macosx13.0 \
  App/Source/Frontend.swift App/Source/Backend.swift App/Source/Data.swift \
  -lsqlite3 -o Immortality.app/Contents/MacOS/Immortality
codesign --force --sign - Immortality.app
sh App/Tests/run.sh
```

Keep `PDFViewer`'s `.id(ObjectIdentifier(document))` reset and the
`Info.plist` folder-access descriptions.

## Change discipline

Make the smallest change that completes the request. Preserve mathematical
wording, proofs, formatting and existing draft edits unless asked to revise
them. Don't introduce shared abstractions (e.g. a common `Structure.tex`)
without a request. Report what changed and any real limitation concisely.
