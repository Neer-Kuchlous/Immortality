Independently audit every supplied proof in the scoped input. Recompute the answer,
check domains, counting completeness, geometry, and any disclosed statement repair.
A source answer or previous review is not mathematical evidence. Preserve sound
terse reasoning. Flag actual gaps/errors and give a precise correction; do not
rewrite valid explanations. Inspect linked source material only where needed.
Do not edit primary reviews or the database. Write only your task output, atomically.
Return {"task_id":"...","input_sha256":"...","status":"ok|error","results":[],"errors":[]}.
Each result: {"id":"...","review_result_sha256":"...","status":"ok|error",
"check":"specific independent calculation","findings":[{"solution_id":"...",
"issue":"precise defect","correction":"complete fix for affected steps"}]}.
Use error when any unresolved mathematical issue is found; otherwise ok.
Cover every input item, with concise proof-specific findings. Final reply: output
path and unresolved IDs only.
