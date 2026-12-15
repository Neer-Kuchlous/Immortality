Transcribe short olympiad handouts from page images into LaTeX. `input.json`
lists handouts; each has an `id`, a `title`, and `pages` (PNG files to read with
the Read tool, in order; some handouts also have `solution_pages` from a separate
solutions file). Read every page by sight: no OCR or text extraction.

Return one result per handout: `{"id": ..., "items": [...]}` with every item in
printed order. An item is anything the handout labels or numbers as a problem,
exercise, example, theorem, lemma, proposition, fact, claim or corollary,
together with its solution(s) or proof(s) if the handout (or its
`solution_pages`) gives them. Unnumbered problems listed under a heading such as
"Problems" count, numbered in order of appearance. Skip running theory,
definitions, hints (never transcribe hints) and administrative text.

Each item: `{"kind", "number", "section", "source", "title", "statement",
"solutions", "figures", "corrections", "notes"}`:
- `kind`: the printed label word (`Problem`, `Example`, `Exercise`, `Theorem`,
  `Lemma`, `Fact`, ...); a bare number under a problems heading is `Problem`.
- `number`: as printed (`3`, `2.4`, `A5`); if unnumbered, its 1-based position
  among items of that kind in the handout.
- `section`: the titled section of the handout the item is in (`Warm-up`,
  `Problems`, `Harder problems`, ...), exact title, `""` if none.
- `source`: printed attribution (`USAMO 1998`, `Russia 2001`), no brackets; `""` if none.
- `title`: a printed name of the item (`(Cauchy--Schwarz)`, `Hall's theorem`), `""` if none.
- `statement`, `solutions`, `figures`, `corrections`, `notes`: exactly as in
  `Data/scripts/prompts/book_transcription.md` (read it: its LaTeX rules,
  figure markers `%FIGURE n%` and figure descriptions with `"page"` naming the
  PNG file stem, one solution text per printed method). An item with no
  solution has `"solutions": []`.

Write the output with a program (`json.dump`) and reload it to check it parses.
If a page cannot be read or text is cut off, return `status: "error"` naming it.
Never fill gaps from memory.
