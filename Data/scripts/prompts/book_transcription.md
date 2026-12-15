Transcribe book items from page images into LaTeX. Read every page image named
in `input.json` with the Read tool (PNG scans; do not use OCR tools or any text
extraction), in order. Transcribe by sight, never from memory of the book.

`input.json` gives `role`, `start_pages`, `lookahead_pages`, and for some roles
`problem_list_pages`. Each input item is one start page (`id` = `pNNN`). Return
one result per start page: `{"id": "pNNN", "items": [...]}` listing, in order,
every item whose printed label *begins* on that page (`[]` if none). An item
that begins on a start page and runs on is followed into later pages, including
`lookahead_pages`; items that begin on lookahead pages belong to another worker.

Roles:
- `theory_with_examples`: running theory with numbered worked examples. Take
  only the labelled examples/problems named in `item_kinds` with their
  solutions/proofs; skip theorems, definitions and running text.
- `problems_with_solutions`: each statement is followed by its solution.
- `solutions`: the pages are a solutions chapter. An item begins where its
  numbered solution begins. Take the statement from the restatement printed
  there; if the chapter does not restate problems, take it from
  `problem_list_pages`. Where both exist and differ materially, say so in `notes`.
- `problems`: statements only; `solutions` is `[]`.

Each item: `{"kind", "number", "section", "source", "statement", "solutions",
"figures", "corrections", "notes"}`.

- `kind`/`number`: the printed label split up (`Example 1.5.` -> `Example`,
  `1.5`; a bare `17.` -> the kind given in `item_kinds`, `17`).
- `section`: the titled section the item sits under, from `sections` when
  supplied (exact title); `""` when the part has none.
- `source`: the attribution printed with the item (`AHSME 1976`,
  `Romania 1983`, an author's name), without brackets; `""` if none. A tag
  printed on a single part of a multi-part item stays inside that part as
  `(Tag)` and is not repeated here.
- `statement`: the statement only, without label and whole-item source tag. A
  title sentence that opens the item is part of the statement.
- `solutions`: a list with one complete text per printed method ("First
  Solution", "Second Proof", "Alternative solution", ...), without the
  lead-in words "Solution."/"First Proof." etc. Text shared by all methods and
  printed before the first goes at the start of the first; a closing
  Note/Remark that belongs to the item goes at the end of the last (keep
  `\textbf{Note.}`). Stop where the next item or unrelated theory begins.
- `figures`: `[]`, or one `{"where": "statement" | "solution 1" | "solution 2"
  ..., "page": "pNNN", "description": ...}` per printed figure, describing it
  precisely enough to redraw (points, how each is constructed, relative
  positions, labels and their placement, marks, solid/dashed lines). Put
  `%FIGURE n%` on its own line where figure n (1-based, numbered per item)
  appears. A table is not a figure: set it with `tabular`/`array`.
- `corrections`: obvious misprints are corrected in the text and each is listed
  here as `{"printed": "...", "corrected": "...", "where": "statement" |
  "solution n"}`. Obvious means the intended reading is unambiguous from the
  mathematics or grammar (wrong letter, index, exponent, sign, modulus, digit,
  cross-reference number, doubled or dropped short word, unbalanced delimiter).
  Anything else stays as printed and is mentioned in `notes`.
- `notes`: `""`, or a short remark on illegible text, a doubtful reading, a
  suspected error left as printed, or an item cut off by the page range.

Translation (`language` other than `en`): translate into natural mathematical
English as an English edition would print it: complete, faithful, no summary;
mathematics unchanged; contest and country names in their usual English form;
personal names in their original Latin spelling. Do not transliterate labels:
`例 3.2` is `Example 3.2`, `证明` is a proof, `问题`/`题` a problem.

LaTeX rules: faithful wording and notation, no paraphrase, no added commentary.
Inline math `$...$`; display math `\[ ... \]` (or `align*`, `gather*`, `cases`,
`aligned`); never `$$`. Paragraphs are separated by a blank line. Parts use
`\begin{enumerate}[label=(\alph*)] \item ...` (adapt the label to the book's;
never start an `\item` text or a line after `\\` with a bare `[`). Emphasis
`\emph{}`, bold `\textbf{}`. Only amsmath/amssymb commands; plain ASCII source
(accents as LaTeX, e.g. `Erd\H{o}s`, `B\'ezout`); `%` only as `\%`. Rejoin
words hyphenated at line breaks. Drop running heads, page numbers, footnote
marks that only cite the bibliography, and end-of-proof boxes. Keep
cross-references as printed. Check every long number digit by digit.
Write the output with a program (`json.dump`) and reload it to confirm it parses.

If text is cut off by the supplied pages, or a page cannot be read, return
`status: "error"` naming it. Never fill gaps from memory.
