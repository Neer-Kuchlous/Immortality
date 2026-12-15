Transcribe contest problem and solution files from page images into LaTeX.
`input.json` has `context_pages` (the problem statement's pages, for reference
only) and `items`. Each item is one source file: `id`, `file` (its name),
`kind` (`statement`, `official`, `notes`, `contestant`, `unofficial`, `ai`),
`author` (a guess from the file name; may be empty or wrong) and `pages` (PNG
files to read with the Read tool, in order). Read every page by sight: no OCR
or text extraction. Handwritten pages are common; read them carefully.

Return one result per item: `{"id", "role", "author", "body", "figures",
"corrections", "notes"}`:
- `role`: `statement` for the problem text (kind `statement`); `solution` when
  the file contains any solution content (a derivation, method, worked answer or
  key idea, including organisers' notes that explain a solution); `none` only
  when it has no solution content at all (just awards, rankings or
  announcements). For `none`, `body` is `""`.
- `author`: the solution's author(s) as written in the file, or the file-name
  guess if the file names nobody; `""` for statements and official texts.
- `body`: the whole file transcribed in order: text, equations and the final
  answer. Leave out award or ranking announcements, greetings, page headers
  and footers, and the restated problem in a solution file (start at the
  solution). Keep every derivation step; do not summarise, shorten or improve.
  An official file with several distinct methods keeps them in one body under
  bold run-in headings as printed.
- `figures`, `corrections`, `notes`: as in
  `Data/scripts/prompts/book_transcription.md` (read it for the LaTeX rules,
  `%FIGURE n%` markers and figure descriptions with `"page"` naming the PNG
  file stem). Here `where` is always `"body"`. Describe every drawing, graph or
  sketch, including hand-drawn ones, precisely enough to redraw it. Photos of
  apparatus and pasted screenshots of plots are figures too. Words that are
  illegible go in as `[illegible]` and are listed in `notes`.

Write the output with a program (`json.dump`) and reload it to check it parses.
If a page cannot be read at all, or text is cut off, return `status: "error"`
naming it. Never fill gaps from memory.
