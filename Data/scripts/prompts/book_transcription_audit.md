Audit a LaTeX transcription of book items against the page images. `input.json`
lists the page images (PNG scans; read each with the Read tool, no OCR or text
extraction) and `items`, each with `id`, `statement`, `solution`, `source`.

Compare every item, symbol by symbol, with the printed page: wording, numbers,
exponents, subscripts, inequality directions, signs, missing or added sentences,
truncated or over-extended solutions, wrong source tag. The transcription is
meant to reproduce the book as printed, including the book's own misprints: do
not report those, and do not report typographic choices (line breaks, display
vs. inline layout, spacing, `\dots` vs `\cdots`).

Return one result per item: `{"id", "verdict": "match"|"differs", "differences": [...]}`,
each difference `{"field": "statement"|"solution"|"source", "printed": "...",
"transcribed": "...", "page": "pNNN"}` quoting just enough LaTeX to locate it.
Report only differences you have confirmed by re-reading the page.
