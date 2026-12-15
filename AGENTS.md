# Working in Immortality

## Storage restrictions

- Retain at most 500 MB (500,000,000 file bytes) of completed logs and build
  intermediates in `Data/.logs/`. Delete the oldest whole entries first, using
  their newest nested modification time; a single oversized entry is deleted.
  Use `Data/scripts/log_retention.py`'s `retained_directory` for writers so
  running builds are protected. Retention runs at writer start and finish,
  including failure, or explicitly with `python3 Data/scripts/log_retention.py`.
  Active builds may temporarily exceed the limit. Do not apply this pruning
  to `Workspace/**/.logs/`, which contains live watcher dependencies and PIDs.
- Keep `Data/.cache/` within 1 GB (1,000,000,000 file bytes), deleting the least
  recently used entries first, via `Data/scripts/cache_retention.py`. Everything
  there is regenerable (diagram PDFs + JSON sidecars, extracted figure PNGs,
  Manim formula/text SVGs and partial clips). An entry is all files sharing a directory
  and stem, deleted whole. "Last used" is the newest access/modification time:
  builds call `mark_used()` when they reuse an entry, which sets only the access
  time (mtimes stay stable for the figure cache). Entries used in the last hour
  are never deleted, so active builds are safe; the folder may briefly exceed the
  limit. Sweeps run after every `compile.py` build or render, every Draft TeX
  pass and scene-draft render, or explicitly with
  `python3 Data/scripts/cache_retention.py`. No state file is kept; only the
  lock `Data/.cache/.retention.lock` serializes sweeps.
- Do not create `.backup` or `.backups` directories anywhere in this project,
  including `Data/.backups`. Do not run tools that create those directories
  without first ensuring they comply with this restriction.
- `Data/.org/` must contain only `Constants.tex` and `buckets.json` (the
  curriculum, user decision 2026-12-11). Preserve both; do not create reports,
  other JSON snapshots, logs, temporary files, or subdirectories there.
- On 2026-12-04, the user requested deletion of all `Data/.backups` and
  `Data/.logs` contents and all `Data/.org` contents except `Constants.tex`.
  Use the live database and maintained source files for current content and
  relationships. These restrictions supersede older backup and artifact-retention
  directions below.

## Content routing

- Competition and textbook/problem-book problems and solutions both go in
  `raw_problems` and `raw_solutions` (merged in schema 27). There is no origin
  column: `competitions_links` and `book_links` record where a problem comes
  from, and one problem may belong to both.
- Problem UUIDs and solution UUIDs are unique within their respective kind across
  the ordinary (`nuggets`/`solutions`) and raw tables. Both export through the
  existing document-facing content commands. See Database rules, Edition records,
  Book records and links, and Representative solution groups.

## Folder responsibilities

- `Workspace/`: quick, exploratory drafting. The existing `Draft.tex` belongs to
  Notes. Additional project workspaces live at `Workspace/<project_id>/` and are
  created only when requested. Each draft PDF stays with its source and is not
  part of the app's library. Do not promote drafts into `Data/`
  without a user request.
- `Data/`: durable content, database records, document sources, templates,
  compilation tools, and published-to-the-local-library PDF/PNG artifacts.
- `Data/png/`: intentional, user-created folder of the user's photos. It is not
  a mistake or stray build output. Do not delete, move, or clean it up.
- `Data/mov/`: catalog videos, stored as `Data/mov/<file_id>.mov`. Intentional;
  do not delete or clean it up.
- `Data/py/`: Manim scene sources, stored as `Data/py/<file_id>.py`, each
  rendering to `Data/mov/<file_id>.mov`. Intentional; do not delete it.
- `App/`: the macOS viewer's three Swift source files and headless tests. The
  built `Immortality.app` sits in the project root.
- `.Documentation/`: existing project documentation. Preserve it unless the task
  calls for documentation changes; it has its own class file.

Keep the root tidy. Use paths derived from the project or script location rather
than hardcoded usernames, absolute installation paths, or the project folder name.
The actual template directory is `Data/template/` (singular), with classes in
`Data/template/cls/` and project styles in `Data/template/sty/`.

## Compilation tooling

`Data/scripts/` contains the maintained runtime compilation and catalog modules:
`compile.py`, `draft.py`, `content.py`, `diagrams.py`, `figures.py`, `catalog.py`,
`templates.py`, `project_templates.py`, `project_constants.py`,
`manim_modules.py` (Manim building blocks, scene export and rendering),
`cache_retention.py` (the 1 GB least-recently-used `Data/.cache/` limit),
`scene_draft.py` (Workspace Manim scene previews), and
`log_retention.py` (the shared 500 MB completed-log retention policy).
`tests/` validates these modules against temporary databases and workspaces.
Task-specific scripts, reusable prompts, and AI worker staging follow the next section.
Contest import/transcription/repair tools, completed migration scripts, Bucket
regeneration, and history-pruning utilities were removed at the user's request.
Do not recreate them as dependencies of normal compilation. Existing contest
content, formatting modules, diagrams, and PNG figures are database-owned.
Historical backups and SMT transcription staging were also deleted at the user's
request; do not assume those recovery directories exist.
The schema-14 migration is retained at
`Data/db/migrations/014_raw_competition_content.py` for reproducibility and tests;
it is not a compiler dependency.

## Temporary scripts and lean AI workers

In this project, `scripts/` means the existing `Data/scripts/` directory.

- `Data/scripts/temp/`: task-specific programmatic scripts for preparation,
  validation, imports, and cleanup. Remove each task's scripts when that task is
  done; keep the directory. Do not make normal compilation depend on them.
- `Data/scripts/prompts/`: reusable, narrowly scoped AI prompt templates. These
  files may remain after a task finishes. Keep them short and task-independent;
  put source material and run-specific instructions in the task's working area.
- `Workspace/.temp/<run_id>/<task_id>/`: temporary inputs and outputs for AI
  workers. Assign each worker a specific task directory. Workers must not write
  into another worker's directory or directly into the database. This staging
  area does not create a registered project workspace or library document.

Use the following handoff convention:

1. A script prepares `input.json` in the assigned task directory, with stable
   item IDs. It computes the file's SHA-256 and supplies the worker with the
   task ID, input hash, precise task, and expected result schema. Preserve the
   input unchanged for that attempt; use a new task directory for changed input.
2. The worker reads the scoped input and writes `output.json` in the same
   directory. Use this envelope:
   `{"task_id":"...","input_sha256":"...","status":"ok","results":[],"errors":[]}`.
   Return one task-defined result per input item. Use `status: "error"` with
   explicit error details for missing, ambiguous, unsupported, or incomplete
   work; never mark a partially completed task `ok`.
3. Write to `output.json.tmp`, then rename to `output.json` after completion so
   a consumer cannot read a partially written result. Keep worker chat replies
   to the output path and a short status; do not repeat the source or results.
4. A script validates JSON, the task ID, the hash against the current input,
   expected item coverage without duplicates, the task-specific result schema,
   and applicable content checks. Missing or invalid output, `status` other
   than `ok`, or nonempty `errors` must block that task's database write.
   A worker's `ok` is a claim to validate, not proof of correctness.
5. Only a programmatic importer writes accepted results to the database, and
   only within the user's authorized scope. Use parameterized SQL, transactions,
   foreign keys enabled, and the existing content/history constraints. Default
   to validation without import when database writes have not been authorized.

Workers should preserve valid content, return concise findings, and rewrite
only what their assigned task requires. Let scripts handle formatting rules,
coverage checks, IDs, file management, and database relationships. Reusable
prompts do not override applicable project instructions.

Clean a run's staging directory after its results have been validated and
persisted to the intended destination, or the run has been explicitly abandoned.
Retain unfinished/error outputs needed for resumption. Never clean another
active run, shared reusable prompts, or `Workspace/**/.logs/` as part of this
cleanup. The `Data/.logs/` retention policy is separate from this staging area.

## Manim animations

Manim Community 0.22.1 is installed in the project-local `.venv/` with Python
3.14.4. From the project root, use `.venv/bin/manim` directly, or activate the
environment with `source .venv/bin/activate` and then use `manim`.

```sh
.venv/bin/manim --version
.venv/bin/manim -ql path/to/scene.py SceneName --media_dir path/to/render-output
```

Choose an explicit output directory for renders to keep the project root tidy.
The environment uses the existing Cairo/Pango and TeX installations. Manim is
not a dependency of normal document builds. Catalog animations (`Data/py/`) are
rendered with `compile.py` and composed from `manim_modules`; see schemas 25–26
under Project catalog and app.

## Quick drafting in Workspace

Run these commands from the project root:

```sh
python3 Data/scripts/draft.py          # Compile once, if no watcher is running
python3 Data/scripts/draft.py --watch  # Start background latexmk watch mode
python3 Data/scripts/draft.py --stop   # Stop the watcher
# Explicitly create another project's workspace only when requested:
python3 Data/scripts/draft.py --project Projects --create
python3 Data/scripts/draft.py --project Projects --watch
```

- With no `--project`, Notes is selected. Its paths remain `Workspace/Draft.tex`
  and `Workspace/Draft.pdf`. Other projects resolve their registered workspace
  through `content.db/workspaces`; missing workspaces produce an error, not an
  implicit creation. `--create` is idempotent and never overwrites an existing draft.
- Each workspace has its own `Draft.tex`, `Draft.pdf`, `.logs/`, and watcher PID.
  `--project NAME_OR_UUID --stop` stops only that project's watcher.
- Logs, auxiliary files, generated packages, database export, and watcher PID:
  `Workspace/.logs/`.
- `latexmk` runs in `Workspace/` and rebuilds on saved changes to the draft and
  the TeX files/packages it imports. It may run LuaLaTeX multiple times to settle
  references. It does not build on every keystroke.
- The watcher runs independently of chat. Starting it again reports an existing
  watcher instead of deliberately starting another. Do not stop it for unrelated
  tasks or delete its working files while it is running.
- For routine edits to `Workspace/Draft.tex`, save the source and let the watcher
  handle compilation. Do not check whether the PDF rebuilt, poll for completion,
  or render/inspect the PDF unless the user asks for verification or reports a
  compilation or layout problem.
- The supervised watcher observes SQLite changes and refreshes `macros.sty` (also
  re-exported every second, so edits to the project's style file apply) and
  `content-data.lua` in `Workspace/.logs/`. Changed exports trigger latexmk;
  unchanged exports keep their timestamps to avoid rebuild loops. Imported
  `Data/.org/Constants.tex` is tracked by latexmk like other TeX inputs.
  It also stages the project's selected UUID class as `.logs/Document.cls` and
  watches the authoritative class for changes. Template reassignment in the DB
  is picked up without changing the draft's `\documentclass{Document}` import.
- `latexmk.pid` now identifies the supervisor process (legacy latexmk PIDs are
  also recognized). Use `draft.py --stop` to stop the supervisor and its child.
- Stop the watcher before moving/renaming the project, then restart it from the
  new location: a running process retains the paths it started with.
- Keep draft PDFs out of `Data/pdf/` and `Data/png/`. The user explicitly wants
  Workspace drafting separate from Immortality's viewer.

### Manim scene drafts

```sh
python3 Data/scripts/scene_draft.py --create   # write Workspace/Draft.py stub; never overwrites
python3 Data/scripts/scene_draft.py            # render once to Workspace/Draft.mov
python3 Data/scripts/scene_draft.py --watch    # background watcher
python3 Data/scripts/scene_draft.py --stop
# --project NAME_OR_UUID for another registered workspace; --quality l|m|h|p|k (default l)
```

- The Manim counterpart of the TeX draft: `<workspace>/Draft.py` (same
  `# modules:` / `from immortality import *` / `class Main(Scene)` format as
  `Data/py/` scenes) renders to `<workspace>/Draft.mov`. Drafts stay out of
  `Data/` and the app library; promote one into `Data/py/` only on request.
- The watcher checks once per second and re-renders when `Draft.py` or any
  `manim_modules` row changes. A failed render (syntax error, unknown module,
  Manim error) is logged and keeps the last good `Draft.mov`; the next change
  retries. Unchanged animations come from Manim's cache, so saves re-render
  only what changed. `Draft.mov` is replaced atomically: players that hold the
  old file (QuickTime) must reopen it to see an update.
- Logs, generated `immortality.py`, and `watch.pid` live in
  `<workspace>/.logs/manim/`; partial clips in
  `Data/.cache/scenes/draft-<project_id>/`. It runs independently of the
  TeX watcher; `--stop` stops only the scene watcher. Restart it after changing
  `manim_modules.py` or `scene_draft.py`.

## Durable documents and compilation

```sh
python3 Data/scripts/compile.py 8115bc73-1260-4b03-958d-934a98e66744 --format pdf   # Ref / Analysis Solution
python3 Data/scripts/compile.py asy/example.asy --format png
```

`compile.py` accepts document UUIDs, `.tex` sources under `Data/tex/`, and `.asy`
sources under `Data/asy/` (schema 38, `038_drop_legacy_source.py`, removed the
pre-UUID path aliases). Use `python3 Data/scripts/catalog.py list` to resolve display names to IDs. It uses LuaLaTeX through latexmk for TeX, Asymptote for `.asy`, and
`pdftoppm` for PNG conversion. Python 3, TeX Live tools, and Poppler must be on PATH.

- Registered documents use flat `Data/tex/<file_id>.tex` sources and
  `Data/pdf/<file_id>.pdf` outputs. Compile by UUID.
  Do not recreate old named source/PDF copies. Unregistered sources and Asymptote
  retain the source-relative output convention; Bucket remains generated fragments.
- The compiler resolves registered documents to their owning project and stages
  that project's class as `Document.cls` in the isolated build directory.
  Unregistered TeX sources require `--project NAME_OR_UUID`; a conflicting project
  override for a registered document is rejected. Asymptote needs no project.
- Multipage PNG output uses numbered files. Normal compilation replaces matching
  output names; avoid compiling unrelated sources to the same destination name.
- Failed runs retain logs/intermediates in individual `Data/.logs/` directories,
  subject to the shared 500 MB retention limit; oldest completed entries go first.
  Successful runs delete their own working directory. Both outcomes enforce
  retention without deleting another active build's working files.
- Do not leave compilation debris in the project root.

### Database diagrams and PDF cache

- The Basics and Basics Solution documents contain Sets and Logic theory and
  exercises. Their UUIDs are `859079a1-9822-47d3-aa23-c0d1403b5230` and
  `cb72e197-d182-4884-b851-ab050bd1a24f` (Notes / Ref). Definitions and ideas remain
  inline and problems/solutions are database UUID references.
- `functionTable` is the general Asymptote table component: input/output column
  counts, data-row count, headings, and cell strings are required. Optional widths,
  cell colors, row height, and target picture control presentation. Row counts
  exclude the header. It draws the thick main dividers and dashed separators.
- `truthTable` depends on `functionTable` (listed in its `component_ids`). It takes
  the same counts and headings but restricts data cells to the strings `T` and `F`.
  It converts them to bold dark-green top and light-red bottom symbols, preserving
  ordinary math headings. Both components validate dimensions; widths are optional.
- Asymptote source lives in `diagrams.body`; reusable function definitions live
  in `components.body`. `components.Macro` is the callable Asymptote identifier,
  not a call expression. A diagram or component lists the components it uses
  in its own `component_ids` (direct dependencies only; the exporter adds the
  rest transitively and orders dependencies before their callers).
- **One public entry per component.** A component exposes exactly one name, its
  `Macro` (a function, or a struct type such as `Canvas`); diagrams call only
  the Macros of the components they link. Other top-level helpers in a body are
  private: prefix them with the component's short tag (`Zpoly`, `Hside`) and do
  not call them from diagrams. The exporter enforces this: a component body must
  mention its Macro, and a diagram calling a top-level function that one of its
  components defines (other than a Macro, and not redefined by the diagram)
  fails the build. Variants of one drawing take a parameter instead
  of separate functions: `Zombie("front")` and `ZombieHigh("left")` (views
  `front`, `back`, `left`, `right`, `top`, `bottom`) replaced `ZombieFront()` etc.
- Shared state is passed explicitly as a value, never through globals that one
  function sets and another reads. Decided 2026-12-10: when two functions work
  on the same thing, keep them as separate components that take it as an
  argument (not struct methods). Worksheet graphs use `Canvas` (math bounds on
  an 80 x 58 frame; `Canvas c=Canvas(xmin,xmax,ymin,ymax);`),
  `worksheetCartesianGrid(c,dx,dy)` (draws the grid) and `worksheetPoint(c,x,y)`
  (math point to drawing position). The grid and point components depend on
  `Canvas`; the grid also depends on `worksheetPoint`. The 64 converted diagrams
  rendered pixel-identical to their previous versions.
- `\diagram{UUID}` (optional graphicx options: `\diagram[width=...]{UUID}`) requests
  a database figure. Use lowercase canonical UUIDs and load `Diagram`.
- `compile.py` first runs LaTeX to discover actual diagram requests, then
  `diagrams.py` exports the required components and diagrams and runs Asymptote.
  A final LaTeX pass includes the figures. Requests must stay stable across passes.
- `Data/.cache/diagrams/<diagram_id>/` holds each vector figure from Asymptote:
  `diagram.pdf` and `diagram.json` (source fingerprint, PDF checksum, output
  format), which decides reuse. Fingerprints include transitive components,
  generator code (the full text of `diagrams.py`), and Asymptote/pdfLaTeX
  versions. Missing, corrupt, or stale figures regenerate; unchanged figures are
  reused across documents. Because any edit to `diagrams.py` invalidates every
  cached diagram, prefer leaving it untouched; when an edit cannot change the
  generated PDFs, re-fingerprint valid entries rather than recompiling all.
  (On 2026-12-10 the flat `Data/.cache/<id>.pdf`/`.json` pairs were moved into
  these folders and the 10,050 entries valid under the previous code were
  re-fingerprinted; 359 already-stale entries regenerate when next used. On
  2026-12-11, after `diagrams.py` switched to `component_ids` with byte-identical
  generated sources, the same 10,050 entries were re-fingerprinted again.)
- LaTeX includes these PDF figures directly; there is no PNG conversion or
  extraction from final documents. Unpainted areas reveal the surrounding page
  or note-box background; explicit fills such as grey set shading remain visible.
- Temporary build files are removed after successful compilation. The cache
  retains figure PDFs and metadata, not separate PNG copies.
- External Asymptote imports and custom font/package changes are not tracked:
  remove the affected cache entries to force regeneration after those changes.
- The completed document replaces the previous output only after a successful
  build. Failed builds retain their logs and intermediates for diagnosis within
  the shared 500 MB retention limit.
- Run focused tests with `python3 -m unittest discover -s Data/scripts/tests -v`.
- Database diagrams currently use the durable `compile.py` build path; the
  Workspace watcher handles ordinary draft text, not database diagram requests.

### Database PNG figures

`figures(figure_id, name, png_data, sha256, width_px, height_px)` stores original
static PNG bytes as a SQLite BLOB, not a path or Base64 string. Figures are raster
assets; `diagrams` remains authoritative Asymptote source and `components` remains
reusable Asymptote functions. IDs follow the existing UUID convention. Names need
not be unique. The unique lowercase SHA-256 identifies the exact original bytes;
visually identical PNGs with different encodings are separate assets.

- Import with `Data/scripts/figures.py`; Pillow is required only by the importer.
  It checks the format, verifies and decodes the PNG, rejects animated PNGs, derives
  dimensions/hash, and preserves the original bytes. Reimporting identical bytes
  returns the existing UUID without renaming the existing figure or duplicating
  history. The current `python3.10` environment has Pillow; other Python environments
  need Pillow installed before importing (`python -m pip install Pillow`). Ordinary
  builds and cache extraction use only the Python standard library.
- `nuggets`, `solutions`, `raw_problems` and `raw_solutions` list the figures
  they use in `figure_ids` (schema 31): a JSON array of figure UUIDs, an
  unordered set stored sorted and lowercase, default `[]`. It may record a
  figure the body does not display (e.g. an original diagram kept as reference
  for an Asymptote redraw). `--nugget` / `--solution` add the figure to the
  owning row (ordinary or raw), which is replaced by audited delete/insert with
  `figures.replace_row`: rows that reference it (solutions, group memberships,
  competition/book links) block the delete through foreign keys, so they are
  saved and deleted outside-in, then rebuilt inside-out unchanged, in the same
  transaction (standing user permission, 2026-12-11). Any nugget type can list a
  figure. A listed figure cannot be deleted until no row lists it. Imports and
  their requested listings commit together, or all roll back on failure.
- Load generated `Figures.sty` and use
  `\figureasset[width=0.5\linewidth]{lowercase-uuid}` in document or database bodies.
  `figure_ids` describe usage but do not automatically place images on the page; the
  command controls placement and graphicx options. Direct document references do
  not have database foreign-key protection, so check these before deleting assets.
- Both durable compilation and Draft workspaces discover actual `.figures`
  requests on a first LaTeX pass, extract only requested PNGs, and rerun LaTeX to
  include them. Requests must remain stable across passes. Missing UUIDs or wrong
  checksums fail compilation; durable builds preserve the previous published PDF.
- `Data/.cache/figures/<figure_id>.png` is disposable extraction cache. The build
  stages an image copy in its working directory. Missing or corrupt cache entries
  are restored from SQLite; unchanged copies retain their timestamps. The cache
  is never an authoritative source or backup. Durable working copies disappear
  after successful compilation; Draft copies remain in that workspace's `.logs/`.
- Draft exports a small `figure-assets.tex` identity/hash manifest. When SQLite
  changes, changed hashes trigger latexmk through this dependency; image BLOBs are
  not exported en masse. Restart an existing Draft watcher after compiler changes
  to load the new Python code; do not stop unrelated watchers automatically.
- Figure and link rows follow the existing no-update/no-replacement rules. Edits
  use delete/reinsert in a transaction, preserving and restoring links as needed.
  `changelog` records figure identity, name, hash, and dimensions on insert
  and delete, **never `png_data`**. Link events record both IDs. Deleted image bytes
  cannot be recovered from audit history; deliberate backups are the recovery path.
- The PNG figure schema is already installed. Historical schema-upgrade tools
  and their recovery backups have been removed.

```sh
python3.10 Data/scripts/figures.py import /path/to/image.png --name "Readable name"
python3.10 Data/scripts/figures.py import /path/to/image.png --nugget NUGGET_UUID --solution SOLUTION_UUID
python3 Data/scripts/figures.py list
```

Repeated `--nugget`/`--solution` options add multiple links. `list` reads metadata
without fetching the BLOBs into Python. Importing an image does not create a
project document or app entry. Source PNGs are not automatically removed.

Each normal document retains its own preamble, metadata, `\begin{document}`,
`\DocTitle`, and `\end{document}`. A shared `Structure.tex` abstraction was
discussed and explicitly deferred; do not introduce it without a new request.

## Templates and database imports

- `Data/template/cls/<template_id>.cls`: authoritative class files. Like styles,
  a class is just a UUID-named file; its first line `% Template: <name>` gives its
  readable name (names need not be unique). `projects.template_id` is a required
  lowercase UUID selecting the class. There is no templates table: schema 33
  (`Data/db/migrations/033_drop_templates_table.py`, not a compiler dependency,
  2026-12-11) dropped it, moved its two names into the class files, and rebuilt
  `projects` without the foreign key (its 6 projects, 427 file rows and workspace
  were taken apart and rebuilt unchanged, audited). Notes, Olympiads YT, and Contest Papers use template
  `26cbd563-49f3-5a9c-b24e-da1347515747` (Document). Projects uses
  `5ff1fddd-071e-5bb1-9b7c-8334c834e54f` (Vessel Optimization).
  The current class contains typography, page layout, TOC/link
  styling, headers/footers, and section styling only. It neither defines the custom
  document commands nor loads `macros.sty`. It can compile without that package.
  Class sources declare `\ProvidesClass{Document}`: `Document.cls` is a disposable
  per-build alias, not a maintained file in `Data/template/cls/`. Keep document imports
  unchanged. A missing class file fails explicitly (`set-template`, `create-project`,
  `--create` and every build check it).
- `Data/.org/Constants.tex` is the permanent list of public constant macros and
  fallback values. Lines marked `project-default` are the supported keys in
  `projects.constants_json`: author names, `DocumentAuthors`, and `ChineseFontFile`.
  JSON values are plain text, not executable LaTeX. Keys omit the backslash.
- `\ProjectName` comes from `projects.name`; `\DocumentVersion` comes from the
  owning file row's `document_version` (nonempty TEXT, default `1.0`). These are
  not project JSON defaults. Each variant has its own version. Document titles
  remain in TeX: `\initdocument{Title}` now takes exactly one argument.
- `Data/scripts/project_constants.py` validates and exports database values into
  a disposable `ProjectConstants.tex` in the build directory. Both `compile.py`
  and `draft.py` use it. The lasting `Constants.tex` loads that generated file
  after defining fallbacks, before the class and macros. No project-specific
  macro names are needed. Unchanged exports retain timestamps; the watcher
  refreshes them on database changes, including project renames and defaults.
- Precedence is shared fallback, database settings, then explicit TeX overrides.
  Drafts and unregistered sources have no file row and use the `1.0` version
  fallback; they still receive their selected project's name/defaults. The shared
  author fallback uses `\signature` when available, otherwise the English name.
  `\initauthors` is only needed for an explicit per-document author override.
- Project constants and document versions are already migrated. Edit live
  records through the catalog commands below.

- `content.db/template_modules`: authoritative callable custom LaTeX modules.
  Each has a canonical lowercase `module_id`, name, unique public `entrypoint`
  (without a backslash), body, and `dependency_ids` JSON array representing an
  unordered set. Private helpers and package imports may accompany the entrypoint.
  Every module must define its entrypoint; the generated package checks this.
- The database rejects duplicate/missing/self dependencies and cycles, updates,
  replacement writes, and deletion of referenced modules. Inserts/deletes are
  recorded in `changelog`, subject to the history-maintenance policy below.
- Project styles (schema 23): every project row has a mandatory `style_id`, a UUID
  naming `Data/template/sty/<style_id>.sty`; projects may share a style. A style
  file's `% modules:` line(s) list the template module entrypoints the project
  uses (e.g. `% modules: problem steps DocTitle`); the build adds their declared
  dependencies automatically. That line is the only part the build interprets:
  the rest of the file is project-specific LaTeX, appended verbatim after the
  modules. Get shared commands only by listing them, never by copying module
  bodies into a style. Unknown names, a missing line, or a missing file fail the
  build. A document calling a command its style omits fails with "Undefined
  control sequence": add the entrypoint to the style. Current styles: Notes and
  NEOPS share one, RI and Olympiads YT share one, and Contest Papers and Projects
  each have their own (`templates.py styles` lists them).
- `Data/scripts/templates.py` topologically sorts the graph from a read-only
  snapshot and emits each selected module exactly once, after its dependencies.
  Only the project's style's modules are included. `macros.sty` is a generated
  build artifact, never an authoritative editable file.
  Dependencies control definition order; functions run when explicitly called.
- Durable builds generate `macros.sty` in their temporary build directory. Drafts
  generate it in `Workspace/.logs/`. Manual export (`--project` required) defaults to
  `Data/.logs/template-export/macros.sty`. Identical exports do not touch timestamps.
- Commands moved out of the class retain their names (with `\initdocument` now title-only): `\initdocument`,
  `\initauthors`, `\signature`, `\DocTitle`, `\DocTOC`, `\knowledge`, `\problem`,
  `\note`, `\ideas`, `\steps`, `\PlainProblem`, `\Solution`, and `\documenttable`.
  `\steps` is a command, not an environment. KOMA-specific commands such as
  `\DocTOC` still require the Document/scrartcl class facilities.
- `Data/scripts/content.py`: owns the TeX/Lua source for generated `Content.sty`
  and exports `content-data.lua`. `\nugget{UUID}` dispatches to the appropriate box
  command; `\solutionentry{UUID}` renders a complete solution. Load after `macros`.
  It merges `nuggets` with `raw_problems`, and `solutions` with `raw_solutions`,
  into the existing Lua collections. It reads only the current schema.
  Duplicate UUIDs within each kind are rejected rather than shadowed.
  Lua code remains in the generated package; there is no separate `Content.lua`.
- `Data/scripts/diagrams.py`: owns the TeX source for generated `Diagram.sty`;
  `\diagram` writes figure requests and includes cached PDFs staged by the durable
  compiler. Its existing diagram generation/cache responsibilities are unchanged.
- Compiler integration packages (`Content`, `Diagram`, and `Figures`) are generated into the durable build's
  temporary directory or `Workspace/.logs/` before LaTeX runs. They are not
  maintained under `Data/template/` or in `template_modules`. Edit the owning
  Python scripts, not generated `.sty` files; restart a running Draft watcher
  after changing compiler code. Unchanged exports retain their timestamps.

The Vessel Optimization import shares the existing author/title/table modules.
Its six additional modules are `VesselApplyBoxStyles`, `VesselDocBox`,
`VesselDeclareDocBox`, `SetBoxNames`, and the `feature`/`implementation`
environments. Internal box commands and style keys are namespaced so Notes keeps
its original box behavior. `\SetBoxNames` retains the source document's interface.
The imported document is `940ea87c-192b-5854-98fe-ed36fc5a7340`, registered under
Projects / Optimization / Vessel Optimization (no variant fields). Its body is preserved verbatim; the preamble explicitly
loads Constants and generated macros. The one-time importer was removed; edit
live records/files for subsequent changes.

New document preambles should explicitly contain:

```latex
\input{Constants.tex}
\documentclass{Document}
\usepackage{macros}
\usepackage{Content} % when database text is used
\usepackage{Diagram} % when database Asymptote diagrams are used
\usepackage{Figures} % when database PNG figures are used
```

Both build paths add `Data/.org/` to TeX's search path. Keep `.Documentation/` and
its independent class unchanged.

```sh
python3 Data/scripts/templates.py list
python3 Data/scripts/templates.py styles      # check every style file; show modules and projects
python3 Data/scripts/templates.py export --project Notes
python3 Data/scripts/templates.py replace MODULE_UUID --body-file edited.tex
python3 Data/scripts/project_templates.py list    # class files and their names
python3 Data/scripts/project_templates.py add "Readable name" path/to/class.cls   # copies it to cls/<new uuid>.cls
python3 Data/scripts/catalog.py set-template PROJECT_NAME TEMPLATE_UUID
python3 Data/scripts/project_templates.py add-style "Readable name" --modules problem steps
python3 Data/scripts/project_templates.py set-style PROJECT_NAME STYLE_UUID
```

`replace` preserves IDs and validates the resulting graph before writing. It
removes the affected dependent closure in reverse dependency order and reinserts
it dependencies-first within one transaction, logging every row. Omit
`--dependencies` to retain existing links; supply zero or more UUIDs to replace
that set. Do not edit the one-time migration script as a way to change live modules.

The Python compiler also exports database text to `content-data.lua` through a
read-only SQLite connection. `Content.sty` loads that snapshot; Lua does not query
SQLite directly. Preserve TeX backslashes, comments, line boundaries, and paragraph
breaks. Names are escaped as plain text; bodies are trusted LaTeX markup.

## Database rules

`Data/db/content.db` is the live, populated SQLite database. `schema.sql` describes
the schema; editing it does not migrate the live database automatically.

Schemas 17, 18 and 24 are historical: schema 27 merged their tables (below).
Schema 17 renamed `raw_problems` to `raw_comp_problems` and `raw_solutions` to
`raw_comp_solutions`. The transactional rename is retained in
`Data/db/migrations/017_raw_comp_table_names.py` for reproducibility and tests;
it is not a compiler dependency. It preserves all rows, UUIDs, relationships,
and existing audit history. Related link-table names stay unchanged. Trigger
and index names follow the new table names, and new audit events record those
names. Old audit records and historical migrations keep their original names.

Schema 18 added `raw_book_problems` and `raw_book_solutions` (book content was
routed there until schema 27 merged it into `raw_problems`). The book tables began empty; creating
them does not move existing content. Migration:
`Data/db/migrations/018_raw_book_content.py` (not a compiler dependency).

- Nuggets: UUID `nugget_id`, required name/body, and type restricted to
  `knowledge`, `idea`, or `problem`.
- Solutions: one row per complete solution, UUID `solution_id`, required
  name/body, and required `problem_id` referencing a nugget of type `problem`.
  One problem may have multiple solutions. Mixed ordinary text and `\steps`
  commands belong together in the solution body.
- Raw (competition and book) content lives in `raw_problems(nugget_id, name,
  type, body)` and `raw_solutions(solution_id, problem_id, name, body)`;
  `problem_id` references `raw_problems(nugget_id)` with delete restriction, and
  must name a problem-typed row. One problem may have multiple solutions.
  A problem UUID can belong to only one of `nuggets` and `raw_problems`; a
  solution UUID to only one of `solutions` and `raw_solutions` (insertion
  triggers, case-insensitive). Ordinary solutions still reference ordinary
  nuggets; shared knowledge stays in nuggets. Events go to `changelog`.
  Raw text is available through the normal `\nugget` and `\solutionentry` commands.
- Schema 27 (`Data/db/migrations/027_merge_raw_content.py`, not a compiler
  dependency) merged `raw_comp_*`/`raw_book_*` into these tables. Competition
  rows kept their rowids by rename; the 539 book problems/solutions and their
  links moved by audited delete/insert with unchanged UUIDs. `book_links` now
  references `raw_problems`. Historical audit events keep the old table names.
  The exact DDL is appended to `schema.sql`.
- Diagrams and components have UUID identifiers and required names/bodies.
  Components additionally have a required string `Macro`.
- Schema 29 (`Data/db/migrations/029_component_id_sets.py`, not a compiler
  dependency) added `component_ids` to both `diagrams` and `components`: a JSON
  array of component UUIDs (an unordered set, stored sorted and lowercase,
  default `[]`), recorded in their insert/delete audit events. It was populated
  from `diagram_components` and `component_components` (161 diagrams, 3
  components) by audited delete/insert.
- Schema 30 (`Data/db/migrations/030_component_id_guards.py`, not a compiler
  dependency) made `component_ids` the only dependency record: it deleted the
  rows of `diagram_components` and `component_components` (audited, after
  checking they matched) and dropped both tables. Triggers: inserted rows may
  list only distinct lowercase UUIDs of existing components
  (`diagrams_component_ids_valid`, `components_component_ids_valid`); a
  component may not list itself or reach itself (`components_component_ids_no_cycle`);
  a component listed by any diagram or component cannot be deleted
  (`components_listed_no_delete`). To replace a component, take its listers
  apart first, or drop and recreate that guard under the exception below.
- Diagram usage is the `\diagram{UUID}` text in a body; there are no diagram
  link tables (schema 28 dropped `nugget_diagrams`, `solution_diagrams`,
  `raw_problem_diagrams` and `raw_solution_diagrams`, whose rows only duplicated
  those references). Trigger `diagrams_referenced_no_delete` refuses to delete a
  diagram whose UUID appears anywhere (case-insensitive, comments included) in a
  `nuggets`, `solutions`, `raw_problems` or `raw_solutions` body; each delete
  scans all bodies (~0.6 s). References in document `.tex` files are not checked.
  Find usage with `body LIKE '%<uuid>%'`. Migration:
  `Data/db/migrations/028_diagram_reference_guard.py` (not a compiler dependency).
- Figures are listed in `figure_ids` on `nuggets`, `solutions`, `raw_problems`
  and `raw_solutions` (schema 31,
  `Data/db/migrations/031_figure_id_sets.py`, not a compiler dependency). It
  deleted the 7 rows of `nugget_figures`, `solution_figures`,
  `raw_problem_figures` and `raw_solution_figures` (audited), dropped those
  tables, and set `figure_ids` on the 3 raw problems and 4 raw solutions,
  rebuilding their dependents unchanged. Triggers `<table>_figure_ids_valid`
  accept only distinct lowercase UUIDs of existing figures;
  `figures_listed_no_delete` protects listed figures.
  Diagrams and components list components in `component_ids` (schema 30).
- These relationships are unordered sets with no duplicates. Component
  self-reference and cycles are rejected. Diagrams cannot reference diagrams.
- Diagrams referenced by a body cannot be deleted (trigger above).
  Components listed in any `component_ids` cannot be deleted. Problems with solutions cannot
  be deleted. Other relationship cleanup follows the schema's cascade rules.
- Updates and replacement overwrites are prohibited for content and relationship
  tables. Authorized changes require deletion and insertion, respecting links.
- `changelog` is the single history log for every audited table (schema 32,
  `Data/db/migrations/032_changelog_retention.py`, not a compiler dependency).
  It records inserts/deletes, including relationship changes, with UTC
  timestamps and full JSON row snapshots in the same transaction. It absorbed
  the former `catalog_changelog` (catalog, raw content, figures, groups,
  books, modules; also the curriculum until schema 35).
  Existing entries may be deliberately edited or deleted for requested
  corrections, redaction, or storage cleanup. Permanent append-only retention is
  no longer a user requirement. This permission does not itself request deletion
  of any particular records or authorize unrelated content removal.
- **Size cap (user request, 2026-12-11): 500 MB.** Each event's stored `bytes`
  column is the UTF-8 length of its `occurred_at`, `table_name`, `action` and
  `record` (pages add about 5% on disk). The one-row `changelog_retention` table
  holds `limit_bytes` (500,000,000), `target_bytes` (450,000,000), the running
  `total_bytes` and `prune_through`. When an insert takes the total over the
  limit, the trigger deletes the oldest events until it is at most the target
  (about 0.2 s, once per ~50 MB of history). Change the cap with
  `UPDATE changelog_retention SET limit_bytes=..., target_bytes=...`, which
  prunes at once. Only events up to `prune_through` can be deleted; updates and
  replacements stay blocked. `change_id`s are never reused, so the oldest kept
  event has the smallest one. The migration merged both logs in time order
  (431,168 events, 1.58 GB), kept the newest 218,973 (450 MB, from
  2026-12-02 07:26 UTC; the first kept `change_id` is 212196) and dropped the
  rest, then VACUUM shrank `content.db` from 2.78 GB to 1.61 GB. Pruning leaves
  free pages inside the file that later writes reuse; VACUUM only when
  disk space must come back. Older history is gone except for what the
  current rows themselves contain.
  On 2026-12-11 the `legacy_source` key was removed from the 4,994 file-table events
  that carried it (160 with an old path), by user request; nothing else in them changed.
- The history triggers block UPDATE and DELETE except retention pruning.
  Editing this instruction file does not alter them. When implementing requested
  history maintenance, migrate the relevant protections explicitly and synchronize
  `schema.sql`; preserve foreign keys, content validation, and ongoing audit logging.
  Do not use history maintenance to conceal unrelated changes or bypass constraints
  on authoritative content. Report which history was changed and the resulting
  loss of historical versions. Compact SQLite when needed to reclaim disk space;
  deleting rows alone generally leaves reusable space inside the database file.
- No standalone history-pruning command remains. Any future requested history
  maintenance must preserve current content and restore enforcement before commit.

- Enable `PRAGMA foreign_keys = ON` on every writing connection. Use parameterized
  SQL and transactions. Empty strings are allowed; `NULL` names/bodies are not.

Do not recreate the database from scratch, clear tables, disable enforcement, or
change UUIDs just to make a migration easy. Exception: when the user permits it,
an enforcement trigger may be dropped temporarily, but only inside the same
transaction as the change, and it must be recreated with identical SQL before
commit, together with explicit checks for what it enforced (so other connections
never see it missing, and a failure rolls everything back). For example,
replacing a diagram that a body references drops and recreates
`diagrams_referenced_no_delete` around the delete/reinsert, then checks the
diagram exists again (as schema 29 did). Otherwise take dependents apart
outside-in and rebuild them inside-out in one transaction. Preserve existing data, references,
and history except for the explicitly requested maintenance scope; back up the
database before schema migrations, to a location outside this project (never a
`.backup`/`.backups` directory), and test the migration on a copy first.
Delete such backups (and trial copies) once the migration is applied and
verified and the task is complete; do not leave them behind. Keep `schema.sql`
and the live schema synchronized when a schema change is requested, and report
explicitly if only one was changed.

## Competition metadata

### Representative solution groups

`representative_groups(group_id, rep_sol_id, primary, secondary, tertiary, description)` stores
stable group UUIDs and an optional representative from `solutions(solution_id)`.
`description` is a plain text string (`TEXT NOT NULL DEFAULT ''`); empty strings
are allowed. Schema 20 initialized existing descriptions to `''`, preserving
group IDs, classifications, and memberships. Insert/delete audit records include
the field. Description edits follow the same delete/reinsert discipline as other
group fields, preserving memberships. The migration is retained at
`Data/db/migrations/020_group_description.py` and is not a compiler dependency.
`representative_group_members(group_id, sol_id)` links groups to
`raw_solutions(solution_id)` (competition or book), with a composite primary key preventing duplicate
membership. A raw solution may belong to multiple groups; different solutions to
one problem may belong to the same or different groups. Problem IDs are derived
from the existing solution rows. Empty groups and null representatives are allowed.

The three classification tiers rank labels from most to least important to the
solution approach: primary, secondary, tertiary. They are JSON arrays, defaulting
to `[]`, of `{section_id, topics: [{topic_id, detail_ids: [...]}]}` objects. Triggers
validate this nested structure. Classification IDs are lowercase UUID strings from
`Data/.org/buckets.json` (below). Since schema 35 the database does not check that
they exist or that a detail belongs to its topic (user decision 2026-12-11: skip
the ID check for now); take them from the file rather than inventing them, and
check them yourself when classifying. Quote `"primary"` in SQL.

Referenced solutions cannot be deleted until their group links are removed.
Deleting a group cascades its membership rows, without deleting content. Both
tables prohibit updates and replacements and audit inserts/deletes in
`changelog`. Replacing a group requires preserving and restoring its
memberships in the same transaction. Representatives need not be unique across
groups. A raw problem without a solution cannot be a group member yet.

Representative groups were introduced in schema 15; their additive SQL is retained at
`Data/db/migrations/015_representative_groups.sql`.
Notes / Curriculum / Groups is a standalone document (both variant fields null),
documenting the design and classification semantics. Resolve its UUID through
the Notes file table as usual (`catalog.py list`).

The Groups document also defines the classification methodology. The user has
superseded the original precise-label deferral rule: assign every Math Kangaroo
worked solution to a group using the closest available curriculum labels, including
parent topics or broad approximations where necessary. Record approximate labels
and the specific skill needing later manual refinement in the classification
review. Do not create curriculum entries implicitly. Group by core reasoning,
not just matching labels; preserve distinct methods and appropriate singletons.
Classify worked solutions, not answer-only records; representatives remain null
until separately selected or authored. Missing precision alone no longer blocks
membership. This does not authorize changing source mathematics.

The initial Math Kangaroo Felix pass reviewed all 198 worked solutions for
2014--2025: 77 memberships in 66 groups (8 multi-member groups, 58 singletons),
with 121 deferred for missing precise labels. One group was assigned per classified
solution. `content.db` is authoritative: check its existing groups before
future classification to avoid duplicates. Problem/solution bodies and taxonomy were not
changed by this pass. The Groups document records these initial counts, not a live
automatically refreshed inventory.

The continuation reviewed all 2,358 remaining Math Kangaroo worked solutions
from Benjamin, Junior, Kadett, Student, and Écolier (2009--2025). It added 1,209
memberships, creating 705 groups and extending 19 existing Felix groups; 1,116
solutions were deferred for missing precise labels and 33 for source conflicts
or ambiguities. All 2,556 Math Kangaroo worked solutions have now been reviewed across the two
passes. The resulting inventory was 771 groups and 1,286 memberships (227
multi-member groups, 544 singletons), with all representatives null. Existing
Felix rows, source bodies, and curriculum rows were preserved. Defer ambiguous
source material separately from missing-label cases; do not silently repair it
or classify an assumed replacement. These counts are review snapshots, not a
live inventory or a claim that representative exercises have been authored.

After Translation, Rotation, Reflection, Dilation, and Composition of
Transformations were added, a targeted revisit on 2026-12-03 screened the 1,237
missing-label deferrals and reviewed 372 candidates. It classified 129 more
solutions into 78 new groups: Felix 13, Benjamin 28, Junior 12, Kadett 27,
Student 21, and Écolier 28. The resulting inventory was 849 groups and 1,415
memberships; 1,108 missing-label and 33 source-issue deferrals remained.
Existing groups,
memberships, source text, and curriculum rows were preserved. Representatives
remain null. Rotation/reflection labels do not implicitly cover net folding,
spatial visibility, layer ordering, tiling, clock conventions, or no-slip rolling.

The broader curriculum revisit on 2026-12-03 screened the remaining 1,108
missing-label deferrals after additions to 3D Geometry, Logic, Graphs, and
Order & Bounds. It revisited 827 worked solutions and screened 104 other
broad-query candidates against their recorded gaps; 177 were outside the
candidate review. It added 543 memberships in 348 new groups: Felix 55,
Benjamin 111, Junior 77, Kadett 104, Student 90, and Écolier 106.
The resulting inventory was 1,197 groups and 1,958 memberships, with 565
missing-label and 33 source-issue deferrals remaining. Source text, taxonomy, and all
prior groups/memberships were preserved; representatives
remain null. The Groups document records the method and dated counts.

The Area Methods / Invariants / Calendars & Clocks revisit on 2026-12-03
screened all 565 remaining missing-label deferrals: 377 supplied worked methods
were revisited and 188 received a prior-gap screen. It added 193 memberships,
creating 146 groups and extending the existing fold-hinge/cut-edge group by one
member. Additions by division: Felix 12, Benjamin 40, Junior 36, Kadett 33,
Student 26, Écolier 46. The resulting inventory was 1,343 groups and 2,151
memberships, with 371 missing-label and 34 source-issue deferrals. Junior 2010
question 13 was newly flagged for an unstated age-plausibility bound in its
worked reasoning; the original 33 source issues were preserved.
Prior groups/memberships, sources and taxonomy were preserved;
representatives remain null. The Groups document records this dated pass.

The 34 Math Kangaroo source-review deferrals were resolved by a user-authorized
editorial pass on 2026-12-03. The standalone repair record was subsequently removed
at the user's request; database audit history remains. Editorial policy: use
mathematical judgement to correct questions, keys, solutions or artwork; state
material assumptions and distinguish adaptations from source restorations. Do not
force a flawed key by inventing unsupported conditions. Groups documents this policy.

A fresh classification review of all 34 corrected worked solutions added 27
memberships, creating 19 groups and extending eight existing groups. Seven remain
deferred solely for missing precise labels: gear coupling, conserved exchange
value, additive invariants/fixed drift, irrational coefficient separation, weighted
coordinate division, column carrying, and inside/outside closed curves. There are
now 1,362 groups and 2,178 classified solutions, with 378 missing-label deferrals,
no pending classifications and no unresolved source-review flags in this collection.
Representatives remain null. Prior groups/memberships, taxonomy, artwork and solution bodies were preserved. Obsolete
repair-record references were removed from nonrendering question comments.

The complete-coverage pass on 2026-12-03 implemented the user's broader-label
policy for all 378 remaining Math Kangaroo worked solutions: Benjamin 55, Felix 41,
Junior 78, Kadett 73, Student 78, and Écolier 53. It added 255 groups and extended
seven existing groups. All 2,556 worked solutions now have one membership, and
every Math Kangaroo problem has a grouped worked solution. There are 1,617 groups
and no remaining missing-label deferrals. Of the new assignments, 372 use broad
or provisional classifications and six have precise current labels; the former
gaps remain refinement suggestions rather than classification blockers.
Existing groups, memberships, source content, artwork,
taxonomy and history were preserved. Representatives remain null. Groups records
the revised policy and complete-coverage inventory.

### Curriculum taxonomy

The curriculum is `Data/.org/buckets.json`, not database tables (schema 35,
`Data/db/migrations/035_curriculum_to_json.py`, not a compiler dependency,
2026-12-11; it moved 15 sections, 219 topics and 909 details, deleting the rows
with audit and dropping `curriculum_sections`, `curriculum_topics`,
`curriculum_details` and the `curriculum_buckets` view). Format:

```json
{"sections": [{"section_id": "...", "section": "Algebra",
  "topics": [{"topic_id": "...", "topic": "Inequalities", "level": 2,
    "details": [{"detail_id": "...", "detail": "Cauchy–Schwarz"}]}]}]}
```

Order is meaning: sections in display order, topics ordered by level and then
position within their section, details in position order within their topic.
There are no position fields. A section is a subject column (Algebra, Vector, etc.)
shared across levels; `level` (1, 2, 3) is shown as L1/L2/L3 and details inherit
it. Labels are plain Unicode text, not TeX. UUIDs are assigned once and stay
stable through renames, reordering and level moves; identical names at different
levels or in different topics are separate entries with their own UUIDs. Empty
sections exist; empty topics/details do not. Names are unique case-insensitively
within their parent.

Edit the file directly (keep it valid JSON, two-space indented, UTF-8). Never
change or reuse a UUID: representative group tiers refer to them. Before removing
an entry, check no group uses it, e.g.
`SELECT group_id FROM representative_groups WHERE instr("primary"||secondary||tertiary, 'UUID')`.
Edits are not audited. (Schema 36, `036_drop_group_curriculum_view.py`, dropped the
`representative_group_curriculum` view, which only served the removed delete guards.)
The Notes / Curriculum Outline and Chart documents are separate and must be kept
in step by hand. `Data/db/migrations/016_curriculum_taxonomy.py` (the original
one-time import from the Outline) is kept for its tests only.

### Math Kangaroo content ownership

- Contest Papers / Math Kangaroo uses native LaTeX in `raw_problems.body` and native
  Asymptote in `diagrams.body`, with normal `Content` and `Diagram` rendering
  following the MIT Integration Bee folder. The six problem volumes contain
  2,556 problems and 1,403 diagrams; answer rows and competition links are preserved.
- Problem files override `\ContentRenderProblem` to use `\PlainProblem`, matching
  Notes' unshaded problem layout. The purple `\problem` box is for problem
  statements displayed in solution files.
- Low-poly artwork choices are documented at the top of each problem document's
  UUID `.tex` file. No cropped PDF, raster figure, or traced page reconstruction
  is a source dependency. Asymptote's vector PDF cache remains regenerable.
- Edit live database content and compile by document UUID. Temporary
  transcription, verification, and ingestion files were removed after review.

### Mathcounts content ownership

- Contest Papers / Mathcounts has School, Chapter, State, and National topics,
  each with problem and solution/answer volumes. Native LaTeX lives in
  `raw_problems` and `raw_solutions`; native Asymptote lives in `diagrams` with
  the normal raw-content relationship tables and competition metadata.
- Preserve complete supplied worked solutions, separate supplied answer keys,
  original round/question numbers, and source provenance. For missing statements,
  figures, or source inconsistencies, do not invent replacements. Mock and
  sample editions retain their distinct labels.
- Problem volumes use `PlainProblem`. Solution volumes use purple problem
  boxes with a document-local unbreakable statement override so native figures
  remain inside their boxes; worked solutions can continue across pages.
  Keep figure dimensions within the usable page and visually verify rebuilds.
- Edit live records and compile by document UUID using the existing compiler.
  Temporary transcription/import tools were removed after verification and are
  not compilation dependencies.
  Preserve full written solutions for AMC content as well.

### AMC12 content ownership

- AMC12 problem and solution bodies in `content.db` are authoritative, renderable
  LaTeX. Both Contest Papers / AMC / AMC12 documents use normal `Content` and
  `Diagram` exports. The database-owned `AMCSetup` template module supplies the
  typesetting helpers; the document preambles invoke it explicitly.
- Edit live database bodies and recompile by document UUID. Do not regenerate
  content from the original JSON or reintroduce a saved Lua rendering snapshot.
  The one-time import and rendering migration tools have been removed.
- Verified AMC12 source text, URL handoffs and duplicate import reports were
  removed after import. Future checks should inspect the live database directly. Four original diagram
  reference PNGs are stored in `figures`, linked to their problems/solutions;
  their published Asymptote remains in `diagrams`. The historical
  diagram archive workflow is retired. Edit current database content
  and relationships directly for future reconstruction. Pending figures use database-owned
  `\AMCImageLink{occurrence-id}{image-url}` references, displayed as clickable
  "View diagram" links. Replace these references when reviewed Asymptote becomes
  available. The unresolved diagram placeholder in 2016 AMC12A Problem 21,
  Solution 3 (HARD Algebra), remains visible; no image was available to import.

### AMC8, AMC10 and AJHSME content ownership

- These collections are also database-owned LaTeX, registered as paired problem
  and solution documents under Contest Papers / AMC. Use their catalog UUIDs to
  compile; source ZIPs and per-year import staging are not build dependencies.
- The one-time year-by-year archive importer has been removed. Edit current
  database bodies directly. `AMCArchiveSetup` is a database-owned
  formatting module used in these document preambles after `AMCSetup`.
- Eight misassigned 2001 AMC10 records were replaced from official contest
  material, and the 2025 AMC10B answer key was corrected. The three original ZIP
  archives were removed after verifying all 2,400 problems, 7,415 solutions and
  their 96 edition memberships in the database. Reimport requires obtaining
  source inputs again; existing documents compile directly from the database.
- The three temporary AMC10 Asymptote files were removed after exact comparison
  with their authoritative `diagrams` records. Other figures have image
  links or explicitly labeled source-page links pending reconstruction.

### AHSME content ownership

- The complete 1950--1999 AHSME collection is imported: 1,810 problems, 2,325
  worked solutions, and 1,810 memberships in 50 editions under `series='AMC'`,
  `name='AHSME'`, with empty membership paths. All earlier holds are resolved.
- Contest Papers / AMC / AHSME has paired problem and solution documents,
  organized by year and referencing the database through `Content`. The problem
  document is `455fdac2-273e-45e4-a0ed-2bc7a9328955`; the solution document is
  `cd663c76-5468-4527-9e92-eb463a17643e`. Their local formatting fits long math
  to the page and preserves clickable URL fragments without changing stored bodies.
- The completion phase added 1,617 problems and 2,062 solutions after individual
  mathematical review, including 585 repaired solutions and 209 statement
  replacements (source restorations, diagram descriptions, or disclosed editorial
  clarifications). Statement changes are labeled in the imported bodies.
  Completed temporary staging and import scripts were removed;
  reusable review prompts remain in `Data/scripts/prompts/`.
- Imported bodies are database-owned LaTeX. Every worked solution ends with its
  answer letter; there are no separate answer-only rows. Source URLs are retained
  in body comments. Future non-logo image references may remain clickable links.
- Further AI reviews use `Data/scripts/prompts/math_solution_review.md` with
  scoped staging under `Workspace/.temp/`; error-marked or incomplete results
  must pass the normal review and validation requirements before import.

### AIME content ownership

- The complete 1983--2026 collection contains 1,065 problems, 4,334 worked
  solutions, and 1,065 memberships in 71 editions. It uses `raw_problems`,
  `raw_solutions`, and `competitions_links`, with `series='AMC'`, edition
  names `AIME`, `AIME I`, or `AIME II`, and empty membership paths.
- Contest Papers / AMC / AIME has paired database-backed documents. The problem
  document is `21a2cdb6-50c8-4a64-9868-1326dd719c4c`; the solution document is
  `360a4db4-978b-4d6b-9417-9e8245128407`. Both use `Content` UUID references,
  year/edition sections, and local math-fitting and URL-rendering helpers.
- Every supplied method was individually reviewed; 1,800 solution explanations
  were repaired and 74 statements restored or clarified. Statement changes are
  labeled, including editorial adaptations of defective original conditions.
  Every worked solution ends with its three-digit numeric answer. There are no
  separate answer-key rows. Diagram references remain clickable source links.
- Completed task scripts and staging are removed.
  Reusable prompts remain at `Data/scripts/prompts/numeric_contest_review.md`
  and `Data/scripts/prompts/numeric_review_audit.md`.

### USAMO and USAJMO content ownership

- The 1972--2026 USAMO collection has 306 problems and 851 supplied solution
  records in 55 editions. The 2010--2026 USAJMO collection has 102 problems and
  141 solution records in 17 editions; its 2020 edition retains the USOJMO name.
  Both use `raw_problems`, `raw_solutions`, and `competitions_links`,
  with `series='AMC'` and empty membership paths. Supplemental solution records
  may contain several methods; their complete text is retained in one record.
- Contest Papers / AMC has paired USAMO and USAJMO documents using normal
  `Content` UUID references. USAMO problem/solution document IDs are
  `22e7aa50-119e-50c9-ab58-e960746ef7ca` and
  `4cc0c499-e472-5f39-ba83-4e686ab5c88a`; USAJMO IDs are
  `10e9b146-5a49-5506-b5d5-d3f3deededb9` and
  `72458c7c-2790-51a3-9244-bd686990274f`. Solution volumes repeat the statements
  in purple boxes. Diagram placeholders are clickable source-page references.
- All supplied problems and solution records were individually reviewed.
  The import records 707 repaired solution records and 27 statement restorations
  or clarifications. Statement changes are labeled; proof contests have no
  artificial numeric-answer suffixes or separate answer-key rows.
- Completed task scripts and staging are removed.
- Future authorized revisions should edit the live database and preserve IDs,
  memberships, and audit constraints, then compile the registered documents.
- The December 2026 Source-folder review added 13 USAMO and 39 USAJMO methods
  after comparison with every existing method and independent mathematical
  checks. It preserved the full historical document coverage and all existing
  UUIDs. Two stray statement artifacts and three corrupted multiplication terms
  in one USAJMO solution were repaired with audited delete/insert operations and
  exact relationship preservation; both document pairs were rebuilt.

### Source competition collection ownership

- The Source-folder competition import completed on 2026-12-12: all 778
  content batches across ARML, IMO, Putnam, USAMO, USAJMO, USA TSTST,
  USA Winter TST, and USAMTS were accepted. Its 411 retained PDF/TeX files
  include 23 Putnam winner announcements excluded as non-problem material.
- In the Source-folder competition collections, embed every diagram in the
  relevant problem or solution, including when a public copy exists. Reuse
  original Asymptote when available or recreate the drawing in Asymptote.
  Store the code in `diagrams` and include it with `\diagram{UUID}`. Check the rendered
  drawing against its source or the mathematical construction and rebuild the
  affected volumes. Keep solution-only constructions out of problem statements.
- Ordinary clickable citations must use stable public HTTPS URLs. Use text for
  citations without a public copy. Never link to local files or use a link in
  place of a drawing.
  The imported collections use public PDFs from ARML, USAMTS, Evan Chen and
  Kiran Kedlaya. The older ARML/NYSML volume uses 50 native diagrams for 55
  references. Pascal's triangle was already typeset in its statement.
- The subsequent Asymptote conversion retired 1,087 diagram links and added
  1,367 native drawings across 998 records.
- Across this import, 3,556 problems and 4,818 solution records were added to
  `raw_problems` and `raw_solutions`; 304 repeated problem occurrences reused
  existing UUIDs. Supplied methods on repeated problems were compared with
  existing methods, and only distinct methods were added. Missing solutions
  remain missing; supplied hints and answers are explicitly labeled.
- Contest Papers has native problem/solution pairs for ARML, ARML Local,
  ARML Power Contest, NYSML, ARML Anniversary Puzzles, IMO, Putnam, USAMTS,
  USA TSTST, and USA Winter TST, alongside the existing USAMO and USAJMO
  pairs. Each source uses `Content` UUID references; resolve document UUIDs
  with `catalog.py list`.
- On 2026-12-12 the user had the import review folders deleted
  (`Source/Competition_Import_review/`, `Source/Other_Import_review/`,
  `Source/Even_More_Import_review/`), with their page checks, mappings, audits
  and spending records. The live database and registered document sources are
  the only record of these imports.
- Two repeated ARML Super Relay problems use document-local occurrence
  metadata to display the correct relay position and incoming value while
  retaining one shared database problem. Preserve the `SourceRelayContext`
  wrappers when editing those document sources.

### HMMT content ownership

- HMMT problem and solution bodies in `content.db` are authoritative LaTeX.
  The old transcription fragments and import tools were removed; edit current
  database bodies directly.
- Of the 563 restored PDF figures, 561 are now native Asymptote diagrams in
  `content.db`. The pixel-count portrait and classroom photograph retain their
  original raster pixels in the database `figures` table, listed in their
  solutions' `figure_ids` and rendered with `\figureasset` / `Figures`.
  The portrait preserves its 1024-by-1024 pixels,
  including exactly 381,040 black pixels; its boundary is drawn separately in LaTeX.
  The 561 original PDFs were deleted at the user's request after checking
  their database replacements, caches, and absence of live file references.
  Pre-existing inline TikZ figures were outside this PDF conversion scope.
- Published Asymptote code is database-owned; `.cache` PDFs are regenerable
  artifacts. The contest-specific conversion and revision utility was removed.
  Future authorized revisions should edit live records while preserving their
  memberships and links. Do not recreate temporary queues as content sources.

### Edition records

`competitions(competition_id, series, name, year)` identifies a competition edition.
IDs use the existing UUID convention; `series` is the family, `name` is the contest
or division, and `year` is a required positive integer. `(series,name,year)` is
unique, comparing series/name case-insensitively. There are no separate region,
division, or round columns; the name identifies the desired contest within a series.

`competitions_links(problem_id, competition_id, path)` links raw problems to
editions. `problem_id` references `raw_problems(nugget_id)`, and a trigger requires
that raw row's type to be `problem`; `competition_id` references `competitions`.
The composite primary key allows one membership/path per problem per competition;
the same problem can belong to multiple competitions. Paths are tournament-specific
groupings, not unique problem numbers: many problems may share a path.
Use relative slash-delimited paths with a trailing slash, such as `3/`, `A/`, or
`A/3/`; use `''` for ungrouped problems. Do not use leading slashes, backslashes,
empty segments, or `.`/`..` segments. Keep the meaning of paths consistent within
each edition; the database validates syntax, not tournament-specific semantics.

Both tables prohibit updates/replacements and audit inserts/deletes in
`changelog`. Delete membership rows before deleting referenced competitions
or raw problems. Raw solutions inherit membership through their `problem_id`. These tables
are independent of project file metadata and do not automatically create documents,
folders, or app entries. Their original creation migration was removed; the
schema-14 partition migration is retained under `Data/db/migrations/`.

Schema 19 renamed `competition_problems` to `competitions_links`, including its
index and triggers, without changing existing memberships or audit history.
New audit events use `competitions_links`; historical events keep their old name.

### Book records and links

`books(book_id, name)` has exactly two columns: a required UUID and a required,
nonempty, trimmed name. Names are not unique; the UUID identifies the book.
Use it for textbooks and problem books. Do not add edition, author, or other
metadata fields implicitly.

`book_links(problem_id, book_id, path)` links `raw_problems(nugget_id)` to
`books(book_id)`. Only problem-typed rows may be linked. The composite
primary key `(problem_id, book_id)` permits one path per pair, and a problem
may appear in multiple books. `path` uses the same optional relative grouping
syntax as competition links: `''`, `1/`, or `Chapter 1/2/`, for example.
Solutions inherit book memberships through their `problem_id`. A problem may
also have competition links.

**Book path convention.** Each problem gets its own path that spells out the
book's structure with readable names, and the problem `name` is the path's last
segment:
`<chapter number> <chapter title>/<section number> <section title>/<Kind> <number>/`,
for example `1 Counting Is Arithmetic/1.2 Counting Lists of Numbers/Example 1.1/`.
End-of-chapter groups replace the section segment with the group title, e.g.
`1 Counting Is Arithmetic/Review Problems/Review 1.17/` and
`.../Challenge Problems/Challenge 1.29/`. Kinds are the book's own item types
(Example, Exercise, Review, Challenge). A `/` inside a title becomes ` - `.
Solutions are named `<problem name> — Solution`. Order within a path level comes
from the numbers in the segments; there is no position column.

Both book metadata/link tables audit inserts and deletes in `changelog`
and prohibit updates and replacement writes. Delete links before deleting a
referenced book or problem. These tables do not create project documents or app
entries. They were added empty by
`Data/db/migrations/019_books_and_links.py`; existing content was not moved.

Schema 24 (`Data/db/migrations/024_diagram_link_tables.py`, not a compiler
dependency) renamed `raw_problem_diagrams`/`raw_solution_diagrams` to
`raw_comp_problem_diagrams`/`raw_comp_solution_diagrams`, preserving every row
and audit record (historical events keep the old names), and added the empty
`raw_book_problem_diagrams`/`raw_book_solution_diagrams` with the same
constraints and auditing. It also restored `schema.sql`'s `user_version`, which
had not been recorded for schemas 21–23. Schema 27 merged these tables into
`raw_problem_diagrams`/`raw_solution_diagrams`; schema 28 then dropped them.

### Book content: Basic Combinatorics

- `books` row *Basic Combinatorics (Introduction to Counting & Probability)*,
  imported on 2026-12-10 from `Source/basic_combinatorics.json` (since deleted). 15 chapters, 539
  problems (137 examples, 169 exercises, 95 review, 138 challenge), one worked
  solution each, 539 `book_links` following the path convention above, and 139
  Asymptote diagrams (39 in problem bodies, 100 in solution bodies). No catalog documents.
- Bodies are the supplied LaTeX. Diagrams follow their text in centered blocks;
  only the book's numbered captions (`Figure 1.14: ...`, referenced by the text)
  are displayed, while every caption is kept as the diagram's `name`. Each
  solution ends with `\textbf{Answer:} $\boxed{...}$.` (mixed text/math
  answers without the box); review problem 11.13 had no supplied answer. The
  starred flag was intentionally not stored. One diagram (Pascal's Identity,
  solution 12.7) adds `texpreamble("\usepackage{mathdots}")` for `\iddots`.
- Documents rendering these bodies need `amsmath` (`\boxed`), `amssymb`,
  `cancel`, and `multirow`. All 539 problems/solutions and 139 diagrams were
  compiled in a temporary verification document, since removed.

### Book content: the other eleven textbooks

Imported on 2026-12-11 from `Source/<name>.json` (since deleted) and
`Source/basic_algebra.zip` (since deleted); the one-time importer was removed. 8,937 problems, one worked
solution each, 8,937 `book_links` following the path convention, 2,086 diagrams (plus 196 added to Basic Algebra later).
No catalog documents.

| Book (`books.name`) | Problems | Diagrams |
|---|---|---|
| Advanced Combinatorics (Olympiad Combinatorics) | 308 | 38 |
| Advanced Number Theory (Modern Olympiad Number Theory) | 450 | 2 |
| Awesome Polynomials | 433 | 0 |
| Basic Algebra (Introduction to Algebra) | 1,443 | 196 |
| Basic Geometry (Introduction to Geometry) | 1,349 | 1,141 |
| Basic Number Theory (Introduction to Number Theory) | 780 | 20 |
| Intermediate Algebra | 1,711 | 236 |
| Intermediate Combinatorics (Intermediate Counting & Probability) | 686 | 163 |
| Intermediate Geometry (Geometry Revisited) | 209 | 92 |
| Intermediate Number Theory (Number Theory: Structures, Examples, and Problems) | 431 | 5 |
| Precalculus | 1,137 | 389 |

- Same body format as Basic Combinatorics (diagram blocks after the text, only
  `Figure N.M:` captions shown, other captions kept as the diagram `name`), with
  two differences: the closing `\textbf{Answer:}` line is omitted when the
  supplied answer is empty or just "Proof", and an answer that already contains
  `\boxed` (or is long) is not boxed again.
- Kinds are Example, Exercise, Review, Challenge, Problem and Proposed. Books
  without numbered sections use the group title as the middle path segment
  (`Worked Examples`, `Exercises`, `Proposed Problems`). Nine section titles with
  TeX or a mathematical `/` are spelled in plain Unicode in paths (`3×3 Matrices`,
  `P(1∕x)` with U+2215).
- Mechanical repairs of escaping damage in the sources (no wording changed):
  literal `\n` text, `\right`/`\times`/`\nu`/`\notin` eaten by JSON escapes,
  nine `\\]` display terminators, `★` to `$\star$`, stray `\qedhere`, and four
  single-item syntax fixes (two unwrapped `aligned` blocks, a double subscript,
  a `\tag` inside `$$`).
- Basic Algebra came from a rougher per-chapter extraction (condensed
  statements, mostly generated solutions, figures only described). On 2026-12-11,
  at the user's request, all 1,443 items were rewritten as a best-guess
  reconstruction (the book was not available) and replaced by audited
  delete/insert with unchanged problem/solution UUIDs: complete statements,
  parts as `enumerate[label=(\alph*)]`, re-solved full-sentence solutions,
  `(Source: ...)` attributions, and 196 new Asymptote diagrams (described figures
  and requested graphs; several are representative reconstructions). Its kinds
  are Problem, Exercise, Review, Challenge. Chapter 13's path now uses the same
  en dash as chapter 10 (`13 Quadratic Equations – Part 2`). Treat its wording as
  editorial, not as the book's text.
- Diagrams written for the uninstalled `olympiad` Asymptote module use database
  components instead (one Macro each, same results): `foot`, `circumcenter`,
  `incenter`, `excenter`, `inradius`, `incircle`, `circumcircle`, `orthocenter`,
  `rightanglemark`, `pathticks`; 221 diagrams list them. `import olympiad;` became
  `import graph; import math;`. 48 diagrams that could not run were repaired:
  25 elliptical arcs, 6 `draw(pathticks` to `add(`, missing `graph`/`graph3`
  imports, `cot`/`gcd` definitions, two `dot` sizes, `mathdots`, and five by hand. Intermediate
  Geometry Exercise 3.8.2's diagram was redrawn with different points because
  the supplied one had parallel sides. All 2,086 compiled before import.
- Documents rendering these bodies need `amsmath`, `amssymb`, `cancel`,
  `multirow` and `enumitem`.

### Book content: EGMO, Complex Numbers, Yufei Zhao handouts

Imported on 2026-12-12 with the same body format as the other books (one worked
solution each, diagrams after the text, `\textbf{Answer:}` only where supplied).
No catalog documents.

| Book (`books.name`) | Problems | Diagrams | Path |
|---|---|---|---|
| Euclidean Geometry in Mathematical Olympiads | 341 | 215 | `<ch> <title>/<sec> <title>/<Example\|Problem> <id>/`; chapter 11 uses `Problems` |
| Complex Numbers from A to ... Z | 393 | 50 | same; ids like `1.1.E7`/`1.1.P7` became `Example 1.1.7`/`Problem 1.1.7` |
| Yufei Zhao Olympiad Handouts | 294 | 42 | `<Subject>/<Handout title>/<Section>/<Item>/` |

- The Zhao book is one book for all 21 handouts (user decision). Items are
  `Problem <n>` or the handout's own label (`Theorem 1`, `Lemma 5`, `Fact 8`,
  `Warm-up 1`); theorems and lemmas are stored as problems with their proofs as
  solutions, an item title as a bold lead-in and its source in parentheses first.
- Repairs: literal `\n` text, `$$` to `\[ \]`. Diagrams: `olympiad` helpers and
  `foot` come from the existing components; `circle(...)` under `import geometry`
  got a `(point)` cast; 20 diagrams that could not run were repaired individually
  (8 with changed coordinates/construction to make the configuration valid).
- `diagrams.py`'s preamble sets `unitsize(0.85cm)`, which overrides a body's
  `size(...)`. Diagrams in these three books that call `size` start with
  `unitsize(0);` so their own size applies. On 2026-12-12, with user permission,
  the same line was added to the 1,271 diagrams of the other books that call
  `size` (Basic Combinatorics included; Basic Algebra excluded, since its
  diagrams were tuned as rendered), by delete/insert with unchanged UUIDs inside
  one transaction that dropped and recreated `diagrams_referenced_no_delete`.
  New book diagrams that use `size` need the same first line.
- On 2026-12-12 the user had every imported source JSON in `Source/` deleted
  (all books above, including `Source/Yuefei Zhao/`), and the same day
  `Source/basic_algebra.zip`, whose original Basic Algebra extraction had
  already been replaced by the reconstruction. The database is the only copy.

### Book content: Titu Andreescu problem books

Imported on 2026-12-12 from 15 PDFs in `Source/Titu Problem Books/`. The
transcription JSONs and staging were deleted, and later that day the user had
the PDF folder deleted too: the database is the only copy. One
`books` row per title, named as the PDF series title (e.g. `104 Number Theory
Problems`). No catalog documents. Transcribed by reading the page scans, then
validated, spot-audited against the scans, and imported by script.

| Book | Problems | Solutions | Diagrams |
|---|---|---|---|
| 101 Problems in Algebra | 101 | 122 | 0 |
| 102 Combinatorial Problems | 102 | 123 | 3 |
| 103 Trigonometry Problems | 126 | 148 | 41 |
| 104 Number Theory Problems | 183 | 208 | 1 |
| 105 Algebra Problems from the AwesomeMath Summer Program | 256 | 264 | 0 |
| 106 Geometry Problems from the AwesomeMath Summer Program | 134 | 164 | 189 |
| 107 Geometry Problems from the AwesomeMath Year-Round Program | 130 | 160 | 226 |
| 108 Algebra Problems from the AwesomeMath Year-Round Program | 284 | 289 | 3 |
| 109 Inequalities from the AwesomeMath Summer Program | 256 | 278 | 0 |
| 110 Geometry Problems for the International Mathematical Olympiad | 80 | 0 | 1 |
| 112 Combinatorial Problems from the AwesomeMath Summer Program | 249 | 254 | 11 |
| 114 Exponent and Logarithm Problems from the AwesomeMath Summer Program | 224 | 225 | 1 |
| 116 Algebraic Inequalities from the AwesomeMath Year-Round Program | 216 | 233 | 0 |
| 117 Polynomial Problems from the AwesomeMath Summer Program | 295 | 337 | 8 |
| 120 Awesome Algebra Problems + 20 Bonus Problems | 140 | 180 | 2 |

- Scope (user decisions): worked examples and problems are included, chapter
  theory is not. One `raw_solutions` row per method; extra methods are named
  `<problem name> — Solution N`. Obvious misprints were corrected.
- Paths follow the book path convention; kinds are the books' own (`Example
  1.12`, `Introductory 17`, `Advanced 17`, `Problem 17`). Titles in paths are
  plain Unicode (`a³ + b³ + c³ − 3abc`).
- 109, 114 and 116 are Chinese editions translated into English; formulas and
  numbers follow the print (random-sample audits found no differences beyond
  one corrected misprint, 109 Example 4.13's missing cube).
- 110's PDF is a 16-page excerpt: Problems 1–80 only, no solutions.
- 107's PDF lacks printed pages 2 and 22, so Example 1.8 is absent.
- 117 has source defects: three formulas cut off at the page margin were
  restored mathematically, and eight figures that were never printed were
  reconstructed from the text (their names end "(reconstructed; not printed
  in the source)").
- Diagrams are redrawn from the scans in plain Asymptote (only `graph`/`math`
  imports, helpers prefixed `fig`), each starting with `unitsize(0);`. A few
  follow the text where the printed figure contradicts it (103 Example 1.13,
  Problem 26).
- Reusable prompts: `Data/scripts/prompts/book_transcription.md`,
  `book_structure.md`, `book_transcription_audit.md`,
  `book_misprint_corrections.md`, `book_diagram.md`.

### Book content: Posamentier and Morin problem books

Imported on 2026-12-12 from the PDFs in `Source/Problem Books/` (deleted
later that day at the user's request; the database is the only copy), with
the same workflow and decisions as the Titu books (page-scan transcription,
one solution row per method, obvious misprints corrected, diagrams redrawn in
plain Asymptote starting with `unitsize(0);`). No catalog documents.

| Book | Problems | Solutions | Diagrams |
|---|---|---|---|
| Challenging Problems in Algebra | 617 | 636 | 46 |
| Challenging Problems in Geometry | 364 | 331 | 298 |
| Probability for the Enthusiastic Beginner | 148 | 178 | 37 |
| The Green-Eyed Dragons and Other Mathematical Monsters | 59 | 73 | 69 |

- Posamentier (Algebra, Geometry): every numbered problem and every Challenge
  is its own problem, `<ch> <title>/Problem 2-14/` and `.../Challenge 2-14.1/`
  (`<problem>.<k>`). Challenges without a printed solution take their
  statement from the problem pages. In Algebra they take the Answers section
  entry as their solution (`\textbf{Answer:} ...`); 23 remain without one.
  In Geometry 81 challenges have no solution row. Hints and appendices were
  not imported. Algebra's answer key misnumbers the end of chapter 2 (its
  2-21 answers problem 2-20); those entries were unused.
- Probability: the 93 end-of-chapter problems (`<ch>/Problems/Problem 2.5/`)
  with their solutions, and 55 worked examples renumbered per section
  (`<ch>/<section>/Example 2.3.4/`), including the four classic problems of
  2.4, the 2.3 subsections and Appendix B's two examples. The book's
  Exercises are only a URL.
- Green-Eyed Dragons: the 57 problems joined to their chapter-3 solutions
  (`<General|Geometry|Probability|Foundational>/Problem 8/`), plus two
  appendix examples. Hints were not imported. Solution equation numbers are
  kept as printed.
- A few diagrams follow the text where the printed figure contradicts it or
  is not to scale (e.g. Geometry S2-2, S2-14, S3-2, 6-5, 6-6, 8-30).

### Source/More collections (2026-12-12)

Imported from `Source/More/` with the page-scan/JSON workflow above (one
`raw_solutions` row per method, diagrams redrawn in plain Asymptote starting
with `unitsize(0);`). User decisions: import the text as it is, skip hints,
import problems without solutions, keep AI-written solutions, and link a
problem that already exists in the database (any competition or book) to the
new book instead of duplicating it. No catalog documents.

| Book (`books.name`) | Problems | Solutions | Reused existing problems |
|---|---|---|---|
| Problem-Solving Strategies (Engel) | 1,311 | 1,325 | 2 |
| Problems from the Book | 788 | 805 | 3 |
| Functional Equation | 180 | 83 | 5 |
| The Carnegie Mellon University Math Club Problem of the Day | 170 | 181 | 0 |
| The OTIS Excerpts | 202 | 269 | 57 |
| Po-Shen Loh Olympiad Handouts | 966 | 723 | 8 |
| Alexander Remorov Math Competition Handouts | 379 | 171 | 12 |

### Physics Cup content ownership

- Imported on 2026-12-12 from `Source/More/Physics_Cup_2012-2026_Wayback.zip`
  (Wayback copies of the Physics Cup site; `Source/More/` was deleted the same
  day at the user's request, so the database is the only copy): 12 editions (2012, 2013,
  2017–2026) under `competitions(series='Physics Cup', name='Physics Cup')`,
  66 problems with empty membership paths, 336 solution records.
- Problems are named `<year> Physics Cup Problem N` (2013 keeps the site's
  numbering with "(WoPhO Problem n+5)"). Solutions are named
  `<problem> — Official solution`, `— Organisers' solution notes`,
  `— Unofficial solution by Ashmit Dutta`, `— Independent solution written by
  ChatGPT`, or `— Solution by <contestant>`; contestant solutions are included.
  Each body starts with a `% Source: <url>` comment and an italic lead line
  naming the document. Eighteen "Solution notes" files with no solution content
  (award notices) were skipped, but the organisers' remarks on individual
  solutions (2021 P3, 2022 P1 and P5, 2023 P1, 2026 P4; 31 solutions) were
  added as an italic `Organisers' solution notes (...)` line at the top of the
  solution each describes (user request). CJK text does not render in bodies: the
  contestant 付礼中 is written Fu Lizhong.
- 724 figures are Asymptote `diagrams`. 23 photographs, video frames and
  code/toolbar screenshots whose pixels carry the information are PNG
  `figures` (cropped from the PDFs at 300 dpi, at most 1400 px wide), listed in
  their rows' `figure_ids` and shown with `\figureasset`; a figure split across
  pages was joined side by side. Redrawn figures keep the print's colours only
  where the text refers to them; a few follow the text or geometry where the
  hand-drawn print is inexact (their names say so).
- Bodies must not use `verbatim` (they are macro arguments); the one Python
  listing is typeset as a `\ttfamily` flushleft block.

### Even More books (2026-12-12)

- Nine books imported earlier from `Source/Even More/` (Functional Equations,
  A Practical Guide to Quantitative Finance Interviews, Sums and Products,
  Topics in Algebra and Analysis, An Introduction to Diophantine Equations,
  Mathematical Olympiad Treasures, Mathematical Olympiad Challenges, A Path to
  Combinatorics for Undergraduates, Essential Linear Algebra with
  Applications): 3,876 book memberships, 3,771 distinct problems (404 reused),
  2,985 solution methods, 310 Asymptote drawings. Problems without solutions
  stay as statements.
- Before the PDFs were deleted (user request, 2026-12-12), the five open
  source questions were settled by editorial correction, each labeled with a
  leading `\textit{Editorial correction: ...}` line: Path to Combinatorics
  7.1(a) (four of the five digits; a solution for both parts was added,
  answers 133,320 and 3540) and 9.108 (generalization read as $m+2$ boxes of
  $m$ balls); Functional Equations 24 (conditions for all $x\ge1$), 32
  ($f(a)^3$ on the right) and 156 ($f(x)\ge x+1$), whose solutions lost their
  variant disclaimers. The database is the only copy.

### Book content: The Art and Craft of Problem Solving (2026-12-12)

- `books` row *The Art and Craft of Problem Solving* (Zeitz, 2nd edition),
  imported from `Source/art_and_craft_of_problem_solving.json` (deleted the
  same day at the user's request; the database is the only copy): 982 book
  links (200 examples, 782 problems), one worked solution each, 141
  Asymptote diagrams. 886 problems are new; 96 link an existing problem
  (Putnam, AIME, USAMO and earlier books), whose problem-statement figures
  were not added. Four problems Zeitz repeats in a later chapter (4.1.21,
  8.3.43, 8.5.12, 8.5.32) are separate rows, since a book link holds one
  path. No catalog documents.
- Paths: `<ch> <title>/<sec> <title>/<Example|Problem> <ch.sec.n>/`.
  Same body format as the other books. Markdown lists became `itemize`
  (numbered items keep their labels as `\item[1.]`), literal `\n` text
  became line breaks, `$$` became `\[ \]`, and `\qedhere` was dropped.
- Diagram repairs: `olympiad`-style calls use the `foot`, `circumcenter` and
  `rightanglemark` components; one diagram defines its own `figextension`
  (the export check reads `return extension(` in `circumcenter` as a
  definition); two secant intersections, a linkage's rod length and an
  arrow pen were fixed so the drawings run.

### Book content: Source/Fun physics books (2026-12-12)

Imported from the PDFs in `Source/Fun/` with the page-scan workflow above
(one solution row per printed method, obvious misprints corrected, hints
skipped, problems without solutions imported, diagrams redrawn in plain
Asymptote starting with `unitsize(0);`). No existing problem matched, so all
rows are new. No catalog documents. `Source/Fun/` was deleted the same day
at the user's request; the database is the only copy.

| Book (`books.name`) | Problems | Solutions | Diagrams |
|---|---|---|---|
| The Art of Insight in Science and Engineering (Mahajan) | 325 | 0 | 43 |
| A Student's Guide to Dimensional Analysis (Lemons) | 65 | 57 | 13 |
| The Mathematical Mechanic (Levi) | 99 | 62 | 70 |

- Mahajan: the shaded `Problem N.k` boxes only (bold box title first), path
  `<ch> <title>/<sec> <title>/Problem N.k/` (no section segment for boxes
  before a chapter's first section). The book prints no solutions.
- Lemons: the 27 `n.m Example:` sections (statement = the posed question,
  solution = the rest of the section) at `<ch>/<n.m Example: Title>/Example n.m/`,
  and the 38 end-of-chapter problems at `<ch>/Problems/Problem n.k/`, whose
  appendix answers (30) are their solutions as `\textbf{Answer:} ...`.
- Levi: labelled Problems/Theorems/Lemmas/Corollaries/Exercises/Examples with
  their labelled arguments, plus end-of-chapter problems. Most labels are
  unnumbered, so names use the section number: `Problem 3.8`, repeated kinds
  in one section `Problem 3.7a`, `3.7b`, ...; numbered ones `Theorem 5.7.1`,
  `Problem 3.23.4`, `Problem 2.11A`. Statements sharing one printed solution
  are one problem. Prose-only sections were not imported.
- Numbered figure captions are shown below the drawing as `\textbf{Figure n.m:}`.

## Existing Bucket fragments

`Data/tex/Bucket/` contains previously generated fragments, outside the catalog.
The generator was removed during compilation-tooling cleanup. These fragments
are not authoritative content or standalone documents; the database remains the
source of truth. Do not regenerate them unless explicitly requested.

## Project catalog and app

The library is database-driven. `projects` stores a stable project ID, name,
`table_name`, `schema_json`, `constants_json`, `template_id`, and `style_id` (schema 37,
`037_drop_view_kind.py`, dropped the unused `view_kind`, which could only be `documents`). Each project
has its own file table. The field definitions and cycling order belong to the
project, never the folder or topic. Schema JSON version 1 contains ordered fields
with `name` (`field_1`, `field_2`, ...), `options`, and `default`. The fields array
may be empty: those projects have one file per `(folder, topic)` and no field
columns or dot controls. Each defined field must still have nonempty options.

Each document field may also be SQL `NULL`, meaning the field does not apply to
that file. NULL is not an enum option or a missing file. The app hides that field's
dot control for the selected variant; an all-null file is standalone and shows
no field controls even in a project with fields. Applicability can change between
variants: `(Exercise, NULL)` can coexist with `(Derivation, Main)` and
`(Derivation, Solution)` for the same folder/topic.

Duplicate and ambiguous variants are rejected by database triggers, including
null duplicates that ordinary SQLite UNIQUE constraints would allow. Two rows
with the same folder/topic must differ in at least one field that is non-null in
both rows. Thus `(Exercise, NULL)` cannot coexist with `(Exercise, Main)`, and an
all-null row cannot coexist with another variant of that topic. SQL CHECK
constraints still validate every non-null enum value. This applies to new and
existing projects and any number or position of fields.

The Swift model represents null fields as absent keys in a file's `values` map.
The backend resolves remembered enum choices to an unambiguous applicable file,
hides inapplicable fields, and remembers hidden choices for when they reappear.
Applicable controls retain the full project enum cycle; missing combinations
continue to show the existing empty state rather than being skipped.

Resolve project names through `projects`, then read that project's `table_name`
and `schema_json` rather than guessing table names, UUIDs, or field options.
Use `catalog.py list` for the current document inventory; this file describes
structure and workflows rather than maintaining a duplicate inventory.

Folder membership is the `folder` column in each project's file table. The app
builds its folder tree from those paths, including nested paths separated by `/`.
Folders are logical metadata: they do not move UUID source or PDF files on disk.
There is no separate folder table or empty-folder support. Create placeholder
documents only when explicitly requested, without adding folder infrastructure.

Projects currently has zero fields; Contest Papers has one field (`field_1`:
`problems`, `solutions`, default `problems`). These illustrate project-specific
schemas, not global field definitions. Read each project's live schema before
registering files and preserve the exact case of its enum values.

NEOPS has one field (`field_1`: `problem`, `solution`, default `problem`). Each
topic has paired files; the existing files retain their IDs as the problem
variants. Curriculum folders use `Ci Name`,
where i is the curriculum section position. Curriculum topic rows use `NiLj Name`:
i counts rows continuously within the section in level/position order, including
one `Review` row after each populated level, while j is the curriculum level.
For example, Basics has `N6L1 Review`, `N7L2 Proof Techniques`, and `N8L2 Review`.
Review rows have paired problem/solution files and belong only to the NEOPS
catalog; they are not extra curriculum topics. Do not reset N at level boundaries
or change the taxonomy's own within-level position values.
The NEOPS field migration preserved original source/PDF contents, synchronized
the live table and `schema.sql`, and retained schema version 16.

NEOPS now contains a first-pass allocation of all 1,617 representative groups
and 2,556 Math Kangaroo worked solutions across 69 worksheet pairs. The separate
NEOPS placement section in Notes / Curriculum / Groups defines the routing rule:
primary-topic worksheets normally, Review for 5-point members, substantive
cross-subject methods, multiple primary topics, or later prerequisites. This is
a provisional allocation for manual review, not a new classification or a change
to group membership. Supporting Arithmetic alone does not trigger interdisciplinary
placement. Reviews use the highest prerequisite level recorded in the labels.
Use current worksheet sources for placement and the live database for group
membership and classification. Preserve manual edits during reorganization.
Worksheets use curriculum details as sections and groups as subsections, with
question numbering restarting per group. Topic worksheets include all their
details in curriculum order, including unassigned details. Place each group once
under its latest primary detail in its main primary topic, or General if no
specific primary detail is recorded. Review headings qualify details by topic.
Sources delimit each group with `BEGIN NEOPS GROUP` / `END NEOPS GROUP` comments;
move the entire block in both variants together. Problem files reference each
distinct member question once per group; solution files repeat the questions and
include every grouped worked solution through the normal Content/Diagram/Figures
packages. Keep source mathematics, group identities, and classification labels
unchanged unless separately requested. Representatives remain unassigned.

The Notes project uses `project_e33cab292e144b8e923269141c4c8ee6_files`. Every
project's file table is `project_<project UUID without dashes>_files`; Notes'
was `notes_files` until schema 34 (`Data/db/migrations/034_notes_table_name.py`,
not a compiler dependency, 2026-12-11) renamed it. Its 21 rows were kept
unchanged; earlier audit events keep the old name. Always read the name from
`projects.table_name`.
- `field_1`: Derivation, Exercise, LongList, Shortlist.
- `field_2`: Main, Solution.
- Each row stores `file_id`, logical `folder`, `topic`, the field values,
  `source_path`, `document_path`, and `document_version`.
- `(folder, topic, field_1, field_2)` is unique, including NULL via triggers.
- Files use `Data/tex/<file_id>.tex` and `Data/pdf/<file_id>.pdf`. Display names and
  folders are metadata, not disk paths. Compile by UUID.
- Missing combinations and registered-but-missing files are expected, and render
  an empty state. Do not generate empty PDFs or duplicate documents to fill them.
- Notes imported mixed notes as Derivation and Puzzles/Alg1/Alg2 as Exercise.
  The Main/Solution pairing and all original file contents were preserved.
- Bucket fragments and Workspace remain outside the catalog.

Manage catalog records with:

```sh
python3 Data/scripts/catalog.py list
python3 Data/scripts/catalog.py add Notes IMO Combinatorics Derivation Solution
python3 Data/scripts/catalog.py add Notes IMO "Standalone example" null null
python3 Data/scripts/catalog.py add Notes IMO "Exercise example" Exercise null
python3 Data/scripts/catalog.py add Projects Optimization "Another topic"
python3 Data/scripts/catalog.py create-project Research --style STYLE_UUID --field Draft Final --field Main Appendix --template 26cbd563-49f3-5a9c-b24e-da1347515747
python3 Data/scripts/catalog.py set-constants Notes --json-file project-defaults.json
python3 Data/scripts/catalog.py set-version DOCUMENT_UUID 2.1-beta
python3 Data/scripts/compile.py <file_id> --format pdf
```

`add` registers the expected paths; source and PDF files can be added later. Pass
`--version TEXT` to set a new file's version (otherwise `1.0`). `set-version`
changes an existing file's version through an audited delete/reinsert.
`set-constants` replaces the project's defaults with the supplied JSON object,
for example `{"DocumentAuthors":"Example Author"}`; `{}` restores shared defaults.
The command preserves project/file/workspace IDs and records the replacement.
For variants, pass
one value per defined field, using the literal CLI token `null` for SQL NULL;
Python callers of `catalog.register` use `None`. `catalog.py list` displays these
values as `null`. Do not add `null` to a project's enum options. Use
an empty folder argument (`""`) for a topic at the project root. `create-project`
creates a constrained file table and synchronizes its DDL to `schema.sql` in one
transaction; a failure rolls back the database and restores `schema.sql`, so it
writes no backup copy. A new project uses the only class file in `Data/template/cls/`,
or requires `--template UUID` when there are several, and always requires
`--style UUID` (an existing, valid style file); it does not create a
workspace. Omit `--field` to create a project without variant fields. The database
schema version is 38. Retired import and migration scripts remain removed;
the raw-content and representative-group migrations are retained under `Data/db/migrations/`.
Old field values remain in catalog history.

Schema 21 (`Data/db/migrations/021_video_documents.py`, not a compiler dependency)
loosened every project file table's `document_path` CHECK in place to allow
either `pdf/<file_id>.pdf` or `mov/<file_id>.mov`; no rows changed. Register a
video with `python3 Data/scripts/catalog.py add-video PROJECT FOLDER TOPIC
[values...] --file clip.mov`, which copies the file to `Data/mov/<file_id>.mov`
(the original stays in place) and commits the row only after the copy succeeds.
Video rows still carry the required `tex/<file_id>.tex` `source_path`, but no
TeX source exists; `compile.py` refuses them. Only QuickTime `.mov` is supported.

Schema 22 (`Data/db/migrations/022_manim_sources.py`) likewise loosened
`source_path` to allow `tex/<file_id>.tex` or `py/<file_id>.py`. `catalog.py`
pairs `py/` sources with `mov/` documents: `catalog.py add-animation PROJECT
FOLDER TOPIC [values...]` registers the row and creates `Data/py/<file_id>.py`
with a stub `class Main(Scene)` (one `Main` scene per file; never overwrites).

Schemas 25–26 (`Data/db/migrations/025_manim_modules.py`, `026_manim_module_kinds.py`)
add `manim_modules`: reusable Python building blocks for Manim scenes, the Manim
counterpart of `template_modules` (and, in role, of Asymptote `components`).
Columns: UUID `module_id`, `kind`, readable `name`, unique `entrypoint` (the
Python class/function/name the body defines at top level: letters, digits and
`_`, not starting with a digit), Python `body`, and `dependency_ids` (JSON array,
unordered set). Kinds:
- `object`: something drawn (a Mobject class or builder); may depend on objects and styles.
- `style`: the look (sets `config.*` at import, defines e.g. a palette class);
  depends on nothing. A scene may resolve to at most one style.
- `segment`: a reusable animation sequence, a function taking the scene
  (`angle_chase(self, t)`), called in order from the scene's `Main`; any dependencies.
Duplicate, missing, self and cyclic dependencies, kind violations, updates,
replacement writes and deletion of a referenced module are rejected;
inserts/deletes (including `kind`) are audited in `changelog`.

Scenes compose modules in code, not by splicing video: each `Data/py/<id>.py`
starts with a `# modules:` line naming the entrypoints it uses (empty allowed,
missing line is an error), then `from immortality import *`, then one
`class Main(Scene)`. The build adds dependencies and writes only those modules,
dependencies first, to a generated `immortality.py` (which re-exports `manim`);
it checks each body defines its entrypoint. `add-animation` writes this stub.
Manim math text (`MathTex`/`Tex`) deliberately does not use the projects' LaTeX
setup (class, `macros.sty`, constants, `Content`): the user chose to keep them
separate. Manim uses its own TeX template; a `style` module may customize it
(e.g. `config.tex_template`).

```sh
python3 Data/scripts/manim_modules.py list
python3 Data/scripts/manim_modules.py add object "Labeled triangle" LabeledTriangle --body-file tri.py --dependencies DarkStyle
python3 Data/scripts/manim_modules.py replace LabeledTriangle --body-file tri.py   # IDs preserved, dependents reinserted
python3 Data/scripts/manim_modules.py remove LabeledTriangle
python3 Data/scripts/manim_modules.py export SCENE_UUID   # inspect immortality.py in Data/.logs/manim-export/
python3 Data/scripts/compile.py SCENE_UUID --quality l     # l 480p15, m 720p30, h 1080p60 (default), p, k
python3 Data/scripts/compile.py --stale                    # list out-of-date animations (exit 1 if any)
python3 Data/scripts/compile.py --stale --render           # re-render them at their recorded quality
```

Every rendered video (published and draft) carries a build record in its
QuickTime metadata tag `org.immortality.build` (written with ffmpeg `-c copy`,
no re-encoding): JSON with the scene source's SHA-256, the render quality, and
a SHA-256 per module used (`module_id` -> hash of kind, entrypoint, body and
dependencies; module IDs survive replacement, so the hash is the version).
`--stale` reads it with ffprobe and reports per registered `py/` animation:
`not rendered`, `untracked (no build record)`, `scene source changed`,
`X changed`, `X newly used`, `X no longer used`, or `module … deleted`.
Videos imported with `add-video` have no scene and are not checked. A scene
whose `Main` plays nothing cannot produce a video (Manim refuses).

`compile.py` renders a registered `py/` row with `.venv/bin/manim` in an
isolated `Data/.logs/` build directory (staged scene copy, generated
`immortality.py`, `manim.cfg`), then atomically replaces `Data/mov/<id>.mov`
(H.264 QuickTime) only on success; failed renders keep logs under the 500 MB
retention rule. Manim's regenerable caches live directly under `Data/.cache/`:
`text/` holds formula and text SVGs (`MathTex`/`Tex` as `<hash>.tex` +
`<hash>.svg`, `Text`/`MarkupText`/`Paragraph`/`Code` as `<hash>.svg`; Manim
names these files itself, so there are no per-entry subfolders), and
`scenes/<id>/<quality>/<hash>.mov` holds each scene's partial clips (one per
`play`/`wait`, up to 1000 per scene), so unchanged animations are not
re-rendered. Manim's diagnostic `partial_movie_file_list.txt` (never read back;
it joins clips from an in-memory list) is deleted after every render. Both
count toward the 1 GB `Data/.cache/` limit (see Storage
restrictions). (On 2026-12-10 these moved from `Data/.cache/manim/{Tex,texts,partial}`.)

`workspaces` follow the same immutable-row/audited-history rules.
Each project has at most one workspace; the database stores its relative directory.
`set-template` preserves project, file, and workspace IDs by deleting and reinserting
the affected records in one transaction, respecting references and logging each
change. Preserve content protections; history maintenance follows the policy above.

Project and file catalog rows follow the existing delete-and-insert discipline.
Their inserts/deletes are recorded in `changelog` (schema 32), which is also
eligible for requested edits or deletion under the history-maintenance policy.
Keep recording new events and preserve content constraints during cleanup.
Project field changes require a migration keeping JSON and SQL constraints in sync.

- `App/Source/Data.swift`: read-only SQLite catalog access, field validation,
  document models, and logical folder tree.
- `App/Source/Backend.swift`: per-window project/topic selection, independent field
  cycling, persisted selection/folder expansion, missing-file states, and refresh.
- `App/Source/Frontend.swift`: initial project picker, one sidebar entry per topic with a
  dot-arrangement button for each project field, PDFKit/image display, and trackpad pinch zoom.
  Each field has one dot per option (a horizontal pair for two, regular polygons
  for three or more); the active option is black and the others grey. Clicking
  cycles in schema order, clockwise from the top (upper right for squares, left
  for pairs). Compact controls sit at the right of each topic row, with no fill
  or tooltips; hovering shows a thin black outline. Accessibility values expose
  the current option name.
- Video rows (`.mov`) display in an AVKit `AVPlayerView` with standard floating
  controls. The player is created once per selection: the one-second file check
  skips videos and catalog reloads keep the open player, so playback never
  restarts on its own. The toolbar Refresh button reopens the video from disk.
  The copy buttons are disabled for videos.
- `Immortality.app` (project root, next to `Data/`): built application; edit the
  source files instead. The app finds `Data/` as its sibling folder, so keep the
  bundle in the root (moved from `App/` on 2026-12-11).

The app derives Data from its bundle location. It checks catalog and selected-file
metadata once per second to reload changes, including atomically replaced PDFs.
Refresh also rereads the catalog and selected file. Preferences live in UserDefaults.
The overlapping-squares button beside Refresh copies the selected variant's raw
`Data/tex/<file_id>.tex` text to the clipboard. It reads the current source on each
click without expanding macros or fetching database-owned content. Copying works
even if the published PDF is absent. With no selected file the button is disabled;
unreadable sources show a copy-specific alert and leave the clipboard unchanged.
The adjacent document-copy button copies the selected PDF as a PDF clipboard
object, preserving its binary data; it is disabled for image files and missing
selections. PDF read errors show an alert without first clearing the clipboard.
`PDFViewer` is keyed by `.id(ObjectIdentifier(document))`, so each newly loaded
`PDFDocument` creates a fresh PDFKit view. This was added to address links becoming
unresponsive after recompilation; do not remove the identity reset casually.
The build and headless tests passed, but the intermittent click failure has not
yet been confirmed resolved in interactive use. Restart a running app once after
rebuilding it to load the new executable; rebuilding does not update the running process.
Every new window starts at the project picker, even when a last-used project exists.
Choosing a project fixes that window to the project; there is no project switcher.
File > New Project Window (Command-N) opens another independent picker window.
Automatic window tabbing is disabled. Each window owns its backend and current
selections; new windows restore the chosen project's saved topic, fields, and
folder expansion only after explicit project selection. Preference writes merge
the current project into stored preferences to preserve other projects' settings.
Do not add zoom buttons or shortcuts unless requested.

Build after authorized Swift changes:

```sh
swiftc -parse-as-library -target arm64-apple-macosx13.0 \
  App/Source/Frontend.swift App/Source/Backend.swift App/Source/Data.swift \
  -lsqlite3 -o Immortality.app/Contents/MacOS/Immortality
codesign --force --sign - Immortality.app
```

Preserve Info.plist and required folder-access usage descriptions. Build app changes
and let the user test the UI; do not launch or automate UI testing unless requested.
Headless model/backend checks: `sh App/Tests/run.sh`. Python checks:
`python3 -m unittest discover -s Data/scripts/tests -v`.
Routine Workspace draft edits still use the watcher workflow above.

## Change discipline

Prefer the smallest change that completes the request. Preserve mathematical
wording, proofs, notes, formatting, and existing draft edits unless asked to revise
them. Do not silently replace content with corrected proofs or new abstractions.
Keep changes within the requested layer, avoid duplicate legacy artifacts, and
explain what changed and any real limitation concisely.

## Subject folders

Notes uses logical subject folders: IMO (Combinatorics, Algebra, Geometry, Number
Theory), IOI (Data, Graphs), IPhO (Structures, Vector), and Ref (Basics, Glossary,
Analysis). Root topics include Puzzles, Algebra 1, and Algebra 2. Read the catalog
for current UUIDs; tex/PDF paths do not contain subject folders.

The former empty Projects project was deleted; the former Optimization project
was renamed Projects while retaining its ID, template, and file table. Its Vessel
folder is now Optimization.
