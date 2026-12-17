#!/usr/bin/env python3
"""Check Lean proofs for cheating.

A proof is accepted only if
  1. its statement, body and every Lean component it uses (directly or
     indirectly) contain no banned escape hatch (`sorry`, `axiom`,
     `native_decide`, `implemented_by`, ...) outside comments and strings;
  2. its statement and body are each one closed expression: brackets balance
     and comments/strings close, so neither can end the generated theorem and
     start other declarations;
  3. `#print axioms` on the compiled theorem lists only Lean's standard axioms
     (propext, Classical.choice, Quot.sound);
  4. leanchecker re-checks the compiled module in the kernel.

lean.py runs this on every check. Standalone:

  python3 Data/scripts/lean_audit.py PROOF_UUID ...   # text scan + compiled checks
  python3 Data/scripts/lean_audit.py --all --text-only
"""
import argparse
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import sys

STANDARD_AXIOMS = frozenset({'propext', 'Classical.choice', 'Quot.sound'})
BANNED = (
    'sorry', 'sorryAx', 'admit',                       # unproved goals
    'axiom',                                           # new axioms (use hypotheses)
    'unsafe', 'implemented_by', 'extern',              # runtime code trusted as logic
    'native_decide', 'ofReduceBool', 'ofReduceNat', 'trustCompiler',
    'skipKernelTC',                                    # skips kernel checking
    '#exit',                                           # stops reading the file
    'run_cmd', 'run_elab', 'run_meta', 'addDecl',      # environment tampering
)
# Changing the rules re-checks every proof (lean.py puts this in fingerprints).
RULES = hashlib.sha256(json.dumps([sorted(STANDARD_AXIOMS), BANNED]).encode()).hexdigest()[:16]
WORD = r"A-Za-z0-9_'!?"
# Whole words; a qualified name such as Lean.ofReduceBool also matches.
BANNED_RE = re.compile('|'.join(
    ('' if word.startswith('#') else rf'(?<![{WORD}])') + re.escape(word) + rf'(?![{WORD}])'
    for word in BANNED))
PAIRS = {'(': ')', '[': ']', '{': '}', '⟨': '⟩', '⦃': '⦄', '⟦': '⟧'}
CLOSERS = {v: k for k, v in PAIRS.items()}
AXIOM_LINE = re.compile(r"^'(?P<name>[^']+)' (?:depends on axioms: \[(?P<axioms>[^\]]*)\]|does not depend on any axioms)")


def code_only(text):
    """Return `text` with comments, strings and «quoted names» blanked out.

    Raises ValueError for an unclosed comment, string or quoted name.
    """
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith('/-', i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith('/-', j):
                    depth, j = depth + 1, j + 2
                elif text.startswith('-/', j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                raise ValueError('unclosed block comment')
            out.append(' ')
            i = j
        elif text.startswith('--', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            if j >= n:
                raise ValueError('unclosed string literal')
            out.append('""')
            i = j + 1
        elif text[i] == '«':
            j = text.find('»', i)
            if j < 0:
                raise ValueError('unclosed «quoted name»')
            out.append('q')
            i = j + 1
        elif text[i] == "'" and (i == 0 or not re.match(rf'[{WORD}]', text[i - 1])):
            match = re.match(r"'(\\.[^']*|[^'\\])'", text[i:])
            if match:  # character literal such as '(' or '\n'
                out.append("'c'")
                i += match.end()
            else:
                out.append(text[i])
                i += 1
        else:
            out.append(text[i])
            i += 1
    return ''.join(out)


def scan(text, closed=False):
    """Problems in one Lean text; `closed` also requires balanced brackets."""
    try:
        code = code_only(text)
    except ValueError as error:
        return [str(error)]
    problems = [f'banned `{m.group(0)}`' for m in BANNED_RE.finditer(code)]
    if closed:
        stack = []
        for char in code:
            if char in PAIRS:
                stack.append(char)
            elif char in CLOSERS:
                if not stack or stack.pop() != CLOSERS[char]:
                    problems.append(f'unbalanced `{char}`')
                    break
        else:
            if stack:
                problems.append(f'unclosed `{stack[-1]}`')
    return list(dict.fromkeys(problems))


def scan_proof(proof, components):
    """Text problems of a proof row and the component rows it uses."""
    problems = [f'statement: {p}' for p in scan(proof['statement'], closed=True)]
    problems += [f'body: {p}' for p in scan(proof['body'], closed=True)]
    for component in components:
        problems += [f"component {component['namespace']}: {p}" for p in scan(component['body'])]
    return problems


def axioms(output, name):
    """The axioms `#print axioms name` reported, or None if it did not report."""
    for line in output.splitlines():
        match = AXIOM_LINE.match(line.strip())
        if match and match['name'] == name:
            return {a.strip() for a in (match['axioms'] or '').split(',') if a.strip()}
    return None


def axiom_problems(output, name):
    found = axioms(output, name)
    if found is None:
        return [f'#print axioms gave no result for {name}']
    extra = sorted(found - STANDARD_AXIOMS)
    return [f'uses nonstandard axioms: {", ".join(extra)}'] if extra else []


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('proofs', nargs='*', help='Proof UUIDs (default with --all: every proof)')
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--text-only', action='store_true', help='Skip compiling; scan text only')
    args = parser.parse_args()
    if not args.proofs and not args.all:
        parser.error('Give proof UUIDs or --all')
    import lean
    try:
        with closing(lean.connect(readonly=True)) as db:
            proofs, components = lean.load(db)
        ids = sorted(proofs) if args.all else [lean.resolve_proof(proofs, p) for p in args.proofs]
        failures = 0
        for proof_id in ids:
            proof = proofs[proof_id]
            problems = scan_proof(proof, lean.closure(components, proof['components']))
            if not problems and not args.text_only:
                result = lean.build_and_audit(proof, components)
                problems = [result['message']] if result['status'] != 'verified' else []
            failures += bool(problems)
            print(f"{proof_id} {'FAIL' if problems else 'ok'} {proof['name']}")
            for problem in problems:
                print(f'    {problem}')
        sys.exit(1 if failures else 0)
    except (ValueError, sqlite3.Error) as error:
        raise SystemExit(f'Error: {error}')


if __name__ == '__main__':
    main()
