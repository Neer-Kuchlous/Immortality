Task: decide whether candidate problem pairs are the same problem, and whether new solutions repeat existing methods.

Read `input.json` in your task directory. Each pair has a `new` problem (statement and its solutions, from a source being imported) and an `existing` problem (statement and solutions already stored). They were paired by text similarity only.

For each pair decide:

- `same_problem`: true only if a solver of one is solving exactly the other: the same mathematical question with the same hypotheses and asked conclusion. Different wording, notation, variable names, or a statement that merely adds or drops an attribution are fine. A generalization, special case, different constants, extra or missing parts, or a converse is NOT the same problem (false). Two different problems from the same competition that share setup text are false.
- `new_solutions` (only when `same_problem` is true): an object mapping every new solution `id` to either `"distinct"` or the `id` of the existing solution it repeats. A new solution repeats an existing one when it uses the same key idea and the same main steps, even if worded differently or more/less detailed. A different key idea, construction, substitution or method is `"distinct"`. If the existing problem has no solutions, every new solution is `"distinct"`. Use `{}` when `same_problem` is false.
- `reason`: one short sentence.

Write `output.json` (first `output.json.tmp`, then rename) with this envelope, one result per pair:

`{"task_id": "...", "input_sha256": "...", "status": "ok", "results": [{"pair_id": "...", "same_problem": true, "new_solutions": {"...": "distinct"}, "reason": "..."}], "errors": []}`

Use `status: "error"` with explicit errors if you cannot decide a pair. Do not edit any other file. Reply only with the output path and status.
