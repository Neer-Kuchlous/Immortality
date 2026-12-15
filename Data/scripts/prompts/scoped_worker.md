Complete only this task: {{TASK}}

Task directory: {{TASK_DIR}}
Task ID: {{TASK_ID}}
Expected input SHA-256: {{INPUT_SHA256}}
Result schema and acceptance criteria: {{RESULT_CONTRACT}}

Follow applicable project instructions. For task data, read only this directory's
`input.json` and any explicitly named supporting files in this directory. Do not
change inputs, write outside this directory, access the database, or delegate.

Return one result per input item, preserving its ID. Preserve valid source text;
do not rewrite for style. Check every assigned item. If a required check cannot
be completed, report the reason instead of guessing or claiming success.

Write `output.json.tmp`, then rename it to `output.json`, using this JSON envelope:
`{"task_id":"{{TASK_ID}}","input_sha256":"{{INPUT_SHA256}}","status":"ok","results":[],"errors":[]}`.
Use the supplied result contract for `results`. Use `status: "error"` and a
nonempty `errors` array for incomplete work, uncertainty that blocks acceptance,
or invalid input. Do not mark partial work `ok`. Confirm the output parses as JSON.

Reply only with the output path and status.
