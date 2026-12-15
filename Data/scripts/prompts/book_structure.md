Map the structure of a problem book PDF so that it can be transcribed in page
chunks. `input.json` names the PDF. Render pages to PNG yourself into
`pages/` inside the task directory (`pdftoppm -f N -l N -r 70 -png -singlefile
PDF pages/pNNN`; use `-r 110` when small print matters) and read them with the
Read tool. Do not rely on the PDF text layer. Read the title page, the full
table of contents, and the first and last pages of every chapter/part (more
where needed to pin boundaries and numbering). You do not need to read every page.

Return exactly one result (id `structure`):

- `title`: the book's English title as printed (for a translated edition, the
  original English title if printed, else your translation); `authors`: list.
- `language`: `en` or `zh` (language of the body text).
- `pdf_pages`; `layout`: `single` or `spread` (two book pages per PDF page);
  `page_offset_note`: how printed page numbers relate to PDF page numbers.
- `parts`: every chapter/part that contains examples, problems or solutions, in
  order, each `{"part_id", "chapter_number", "chapter_title", "role",
  "pdf_first", "pdf_last", "item_kinds", "numbering", "first_item", "last_item",
  "item_count", "sections", "solutions_part_id", "notes"}`:
  - `role`: `theory_with_examples` (running theory with numbered worked
    examples), `problems` (statements only), `solutions` (solutions to an
    earlier problems part), `problems_with_solutions` (each statement directly
    followed by its solution), or `mixed` (explain in notes).
  - `pdf_first`/`pdf_last`: PDF page numbers (1-based) of the part's first and last page.
  - `item_kinds`: labels used (`Example`, `Problem`, `Exercise`, ...);
    `numbering`: the label format exactly as printed (e.g. `Example 1.12.`, `17.`);
    `first_item`/`last_item`: first and last numbers, verified on the pages;
    `item_count`: count, or best estimate (say so in notes).
  - `sections`: `[{"title", "pdf_first"}]` for titled sections inside the part (`[]` if none).
  - `solutions_part_id`: for a `problems` part, the part holding its solutions (`""` if the book has none).
  - `notes`: whether solutions restate the problem, missing pages, anything unusual.
- `figures`: `none`, `few` or `many`; `scan_notes`: legibility, skew, missing or
  duplicated pages, watermarks; `notes`: anything else a transcriber must know.

Chapter and section titles are given in English (translate Chinese titles; use
the standard English mathematical terms).
