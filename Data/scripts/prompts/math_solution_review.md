Version 2: mathematical review with auditable, solution-specific evidence.

Review every problem and every supplied solution in the assigned `input.json`.
Derive the answer independently; then inspect EACH supplied derivation, including
intermediate equations and terminology. A correct final answer does not establish
a correct solution. The supplied key is not proof.

Preserve valid methods, even when terse. Do not expand an adequate proof, rewrite
for style, or classify a missing answer suffix as a mathematical defect. The
import script handles formatting normalization and the final answer letter.
For an actual mathematical error or missing equation, provide a complete correct
replacement using the same method when possible. Use ordinary LaTeX math
delimiters and let a JSON serializer escape backslashes. Never change a problem
statement or invent missing options/diagrams. Flag genuinely unresolved cases.

Check replacements again before returning them: preserve all terms, units, and
domain restrictions, and test a simple numerical instance where appropriate.
Do not silently change percentages to proportions, approximate inequalities to
exact inequalities, or general configurations to special symmetric cases.
A link, diagram placeholder, answer-only entry, or empty equation is not a
verified worked solution. If the statement is sufficient, author a replacement
and explicitly say the original proof was unavailable; otherwise return error.
Keep alternative valid methods distinct. Do not rewrite every method as one
generic derivation.

Task data: only `input.json` in the assigned directory. Write only there. No
database access, delegation, unrelated file exploration, or external research.
Follow applicable project instructions; use scripts for serialization and checks.

Output envelope:
`{"task_id":"...","input_sha256":"...","status":"ok","results":[],"errors":[]}`

One result per problem:
`{"id":"...","answer":"A","check":"independent calculation","issue":null,"solutions":[{"id":"...","status":"ok","checked_step":"specific source equation or inference","evidence":"why that method is valid, or exactly what fails","replacement":null}]}`

Use concise evidence, but do not omit a necessary assumption or error. Each
`checked_step` must identify a specific step in THAT supplied solution. Evidence
must explain the check, not merely assert agreement with the answer. Statements
such as "independent calculation confirms the result" fail this contract.
Never fill unreviewed entries using a default `ok`, list comprehension, or shared
boilerplate. Assign each verdict only after checking that individual method.
Solution status is
`ok`, `corrected`, or `error`. Only `corrected` needs replacement text. Preserve
every problem/solution ID exactly; include every solution separately. For an
unresolved statement, answer, or solution, describe `issue`, use solution status
`error` where applicable, and use `answer:null` when a unique letter cannot be
verified. Set the envelope to `status:error` and list affected IDs in `errors`
if anything remains unresolved; retain the completed reviews alongside them.

Write `output.json.tmp`, validate JSON, exact ID coverage, nonempty method-specific
evidence, and mathematical delimiters in replacement text, then rename to
`output.json`. Do not fix missing reviews by assigning default statuses.
Reply only with the output path and status.
