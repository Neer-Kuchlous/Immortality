Propose corrections for obvious misprints in transcribed book items. Each input
item has `id`, `statement`, `solution` (LaTeX, transcribed as printed) and
`notes` (the transcriber's remarks on suspected misprints).

Check each remark mathematically against the text, and read the whole item for
further misprints. Correct only what is obvious: a slip whose intended reading
is unambiguous from the surrounding mathematics or grammar (wrong letter, index,
exponent, sign, modulus, inequality direction, cross-reference number, digit,
duplicated or missing short word, unbalanced delimiter). Do not rewrite, improve
style, fill real gaps in an argument, change notation that is merely unusual, or
alter anything you are not sure about: leave those and list them in `unresolved`.

Return one result per item: `{"id", "corrections": [...], "unresolved": [...]}`.
Each correction is `{"field": "statement"|"solution", "find": "...", "replace":
"...", "reason": "..."}` where `find` is an exact substring of the field that
occurs exactly once (extend it with neighbouring text until it is unique) and
`replace` is its corrected form. Keep both short. Corrections to one field must
not overlap. `unresolved` is a list of short strings (`[]` if none). Verify with
a program that every `find` occurs exactly once before writing the output.
