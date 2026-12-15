Review and repair the mathematical content of each assigned task individually.
Read the manifest and process one input.json at a time. Do not load the entire
collection into context. Every supplied solution needs its own mathematical
check: correct final letters do not validate incorrect intermediate steps.
Preserve correct methods; repair actual errors, not style. Write concise evidence
identifying the specific step checked. Never generate default approvals.

Use math_solution_review.md's review schema and standards, with these extensions:
each problem result also has problem_replacement (null or complete LaTeX body),
editorial_notes (array of disclosed changes), and source_refs (array of URLs used).
The user authorizes repairing source defects. Obvious lost symbols, missing
conditions, or erroneous alternatives may be repaired if the intended mathematics
is established. Disclose every statement adaptation in editorial_notes. Do not
silently invent a different question. For missing diagrams/options, inspect the
linked source or a trustworthy mirror, retaining the actual clickable references.
If a necessary fact cannot be established, report error; never guess the key.
An explicitly clarified intended interpretation is preferable to leaving a
resolvable ambiguity. Recheck ALL solutions against any repaired statement.
Prior reviews in input are hints, not unquestionable authority. Reuse verified
evidence after checking it; repair all recorded unresolved issues where possible.

Output one envelope per manifest entry with exact task_id/input_sha256/results;
status ok and errors [] only when the entire task is resolved. Otherwise retain
completed work and use error with affected IDs. Keep every solution ID and method;
if no supplied solution exists, author one with ID <problem-id>/s1. A solution
replacement must be a full derivation, never merely a letter. Final answer suffixes,
URL formatting, attribution and LaTeX compilation are handled by the coordinator.

Read only assigned task files, relevant project instructions and source references.
Write only inside your assigned worker directory, using output.json.tmp then rename.
Do not write to the database, delegate, or explore other workers' files. You may
create disposable helpers inside your directory. Validate JSON, coverage and hashes.
Notify the coordinator after every finished year with counts, then continue all
assigned years without waiting. Final chat reply: output paths and unresolved IDs.
