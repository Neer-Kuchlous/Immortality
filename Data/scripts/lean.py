#!/usr/bin/env python3
"""Manage Lean components and proofs in content.db and check the proofs.

A Lean component is reusable Lean code (a structure and its lemmas, a physics
model, ...) in one namespace; a Lean proof proves one solution's formal
statement. Both list their Mathlib imports and their direct component
dependencies; the build writes each component and proof as a generated module
under Data/lean/Immortality/ (C_<hex>.lean, P_<hex>.lean) and compiles them
with the pinned Lean/Mathlib in Data/lean/:

    import <imports> / import Immortality.C_<dependency> ...
    namespace Immortality.P_<hex>
    open <direct component namespaces>
    theorem main : (
      <statement>
    ) := (
      <body>
    )

The statement is a closed proposition (binders via ∀, hypotheses via →, any
answer written in). The body is a proof term, usually `by ...`. A check also
runs lean_audit.py; results land in lean_checks (verified, failed, cheating)
with a fingerprint of everything checked, so edits mark a proof stale.

  python3 Data/scripts/lean.py status
  python3 Data/scripts/lean.py check [PROOF_UUID ...] [--all]   # default: stale proofs
  python3 Data/scripts/lean.py add-component "Ideal pulley" Physics.Pulley --body-file p.lean --imports Mathlib.Data.Real.Basic
  python3 Data/scripts/lean.py replace-component Physics.Pulley [--body-file F] [--imports ...] [--components ...]
  python3 Data/scripts/lean.py remove-component Physics.Pulley
  python3 Data/scripts/lean.py add-proof SOLUTION_UUID "Name" --statement-file s.lean --body-file b.lean [--imports ...] [--components ...]
  python3 Data/scripts/lean.py replace-proof PROOF_UUID [--statement-file F] [--body-file F] [--imports ...] [--components ...]
  python3 Data/scripts/lean.py remove-proof PROOF_UUID
  python3 Data/scripts/lean.py export [PROOF_UUID]   # write generated modules only

Components are named by namespace or UUID. Generated modules are disposable;
edit the database.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import uuid

from catalog import DATA, connect
from lean_audit import RULES, axiom_problems, scan_proof
from templates import write_if_changed

LEAN_DIR = DATA / 'lean'
ELAN_BIN = Path.home() / '.elan' / 'bin'
BUILD_TIMEOUT = 3600
MESSAGE_LIMIT = 4000
COMPONENT_COLUMNS = ('component_id', 'name', 'namespace', 'imports', 'body', 'component_ids')
PROOF_COLUMNS = ('proof_id', 'solution_id', 'name', 'imports', 'statement', 'body', 'component_ids')


def load(db):
    """(proofs, components) keyed by UUID, with JSON lists decoded."""
    def rows(table, key):
        result = {}
        for row in db.execute(f'SELECT * FROM {table}'):
            row = dict(row)
            row['components'] = json.loads(row['component_ids'])
            row['import_list'] = json.loads(row['imports'])
            result[row[key].lower()] = row
        return result
    return rows('lean_proofs', 'proof_id'), rows('lean_components', 'component_id')


def resolve_component(components, key):
    key = str(key)
    if key.lower() in components:
        return components[key.lower()]
    for row in components.values():
        if row['namespace'] == key:
            return row
    raise ValueError(f'Unknown Lean component: {key}')


def resolve_proof(proofs, key):
    if str(key).lower() not in proofs:
        raise ValueError(f'Unknown Lean proof: {key}')
    return str(key).lower()


def closure(components, roots):
    """Dependencies-first list of `roots` and everything they use."""
    state, result = {}, []

    def visit(key):
        if key not in components:
            raise ValueError(f'Missing Lean component: {key}')
        if state.get(key) == 1:
            raise ValueError(f'Lean component cycle at {key}')
        if state.get(key) == 2:
            return
        state[key] = 1
        for dependency in sorted(components[key]['components']):
            visit(dependency)
        state[key] = 2
        result.append(components[key])
    for key in sorted(roots):
        visit(key)
    return result


def module(kind, row_id):
    return f"Immortality.{kind}_{row_id.replace('-', '')}"


def module_path(lean_dir, name):
    return lean_dir / (name.replace('.', '/') + '.lean')


def indent(text):
    return '\n'.join(('  ' + line) if line.strip() else '' for line in text.strip('\n').splitlines())


def one_line(text):
    return ' '.join(str(text).split())


def header(row, components):
    lines = [f'import {name}' for name in row['import_list']]
    lines += [f"import {module('C', c)}" for c in sorted(row['components'])]
    return lines


def opens(row, components):
    names = sorted(components[c]['namespace'] for c in row['components'])
    return [f"open {' '.join(names)}"] if names else []


def component_source(row, components):
    return '\n'.join(
        header(row, components)
        + [f"-- Lean component {row['component_id']}: {one_line(row['name'])}. Generated by lean.py; edit content.db.",
           f"namespace {row['namespace']}"] + opens(row, components)
        + [row['body'].strip('\n'), f"end {row['namespace']}", ''])


def proof_source(row, components):
    name = module('P', row['proof_id'])
    return '\n'.join(
        header(row, components)
        + [f"-- Lean proof {row['proof_id']}: {one_line(row['name'])} (solution {row['solution_id']}).",
           '-- Generated by lean.py; edit content.db.',
           f'namespace {name}'] + opens(row, components)
        + ['theorem main : (', indent(row['statement']), ') := (', indent(row['body']), ')',
           f'end {name}', ''])


def toolchain(lean_dir=LEAN_DIR):
    """Lean toolchain plus the pinned Mathlib revision."""
    text = (lean_dir / 'lean-toolchain').read_text().strip()
    manifest = lean_dir / 'lake-manifest.json'
    if manifest.exists():
        for package in json.loads(manifest.read_text()).get('packages', []):
            if package.get('name') == 'mathlib':
                text += f" mathlib {package.get('inputRev') or ''} {package.get('rev')}"
    return text


def fingerprint(proof, components, lean_dir=LEAN_DIR):
    digest = hashlib.sha256()
    for part in [toolchain(lean_dir), RULES, proof_source(proof, components)] + [
            component_source(c, components) for c in closure(components, proof['components'])]:
        digest.update(part.encode())
        digest.update(b'\0')
    return digest.hexdigest()


def export(proof, components, lean_dir=LEAN_DIR):
    """Write the proof's module and its components' modules; return its module name."""
    for component in closure(components, proof['components']):
        path = module_path(lean_dir, module('C', component['component_id']))
        path.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(path, component_source(component, components))
    name = module('P', proof['proof_id'])
    path = module_path(lean_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_if_changed(path, proof_source(proof, components))
    return name


def prune_generated(proofs, components, lean_dir=LEAN_DIR):
    """Delete generated modules whose rows no longer exist."""
    keep = {module_path(lean_dir, module('P', p)) for p in proofs}
    keep |= {module_path(lean_dir, module('C', c)) for c in components}
    folder = lean_dir / 'Immortality'
    for path in folder.glob('[CP]_*.lean') if folder.exists() else ():
        if path not in keep:
            path.unlink()


def run(args, lean_dir, stdin=None, timeout=BUILD_TIMEOUT):
    lake = shutil.which('lake') or str(ELAN_BIN / 'lake')
    if not Path(lake).exists():
        raise ValueError('Lean is not installed: install elan, then run `lake exe cache get` in Data/lean')
    env = dict(os.environ, PATH=f"{ELAN_BIN}{os.pathsep}{os.environ.get('PATH', '')}")
    result = subprocess.run([lake, *args], cwd=lean_dir, input=stdin, capture_output=True,
                            text=True, timeout=timeout, env=env)
    return result.returncode, (result.stdout + result.stderr).strip()


def errors(output):
    lines = output.splitlines()
    start = next((i for i, line in enumerate(lines) if 'error' in line.lower()), 0)
    text = '\n'.join(lines[start:])
    return text[:MESSAGE_LIMIT] or 'build failed'


def build_and_audit(proof, components, lean_dir=LEAN_DIR):
    """Compile one proof and audit it: {'status', 'message'}."""
    problems = scan_proof(proof, closure(components, proof['components']))
    if problems:
        return dict(status='cheating', message='\n'.join(problems))
    name = export(proof, components, lean_dir)
    code, output = run(['build', name], lean_dir)
    if code:
        return dict(status='failed', message=errors(output))
    theorem = f'{name}.main'
    code, output = run(['env', 'lean', '--stdin'], lean_dir, stdin=f'import {name}\n#print axioms {theorem}\n')
    problems = axiom_problems(output, theorem) if code == 0 else [errors(output)]
    if not problems:
        code, output = run(['env', 'leanchecker', name], lean_dir)
        if code:
            problems = ['leanchecker rejected the module: ' + (output[:MESSAGE_LIMIT] or f'exit {code}')]
    if problems:
        return dict(status='cheating', message='\n'.join(problems))
    return dict(status='verified', message='')


def checks(db):
    return {row['proof_id'].lower(): dict(row) for row in db.execute('SELECT * FROM lean_checks')}


def state(proof, components, check, lean_dir=LEAN_DIR):
    if check is None:
        return 'unchecked'
    return check['status'] if check['fingerprint'] == fingerprint(proof, components, lean_dir) else 'stale'


def check(ids, data=DATA, lean_dir=LEAN_DIR, stale_only=False, report=print):
    """Check proofs and record results; returns {proof_id: status}."""
    with closing(connect(data, readonly=True)) as db:
        proofs, components = load(db)
        previous = checks(db)
    if ids is None:
        ids = sorted(proofs)
    results = {}
    for proof_id in ids:
        proof = proofs[proof_id]
        print_name = f"{proof_id} {proof['name']}"
        if stale_only and state(proof, components, previous.get(proof_id), lean_dir) not in ('unchecked', 'stale'):
            continue
        stamp = fingerprint(proof, components, lean_dir)
        result = build_and_audit(proof, components, lean_dir)
        with closing(connect(data)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR REPLACE INTO lean_checks(proof_id, status, fingerprint, toolchain, message) '
                       'VALUES(?,?,?,?,?)', (proof_id, result['status'], stamp, toolchain(lean_dir), result['message']))
        results[proof_id] = result['status']
        report(f"{result['status']:<9} {print_name}")
        if result['message']:
            report('    ' + result['message'].replace('\n', '\n    '))
    with closing(connect(data)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM lean_checks WHERE proof_id NOT IN (SELECT proof_id FROM lean_proofs)')
    prune_generated(proofs, components, lean_dir)
    return results


def insert(db, table, row):
    columns = COMPONENT_COLUMNS if table == 'lean_components' else PROOF_COLUMNS
    db.execute(f'INSERT INTO {table}({",".join(columns)}) VALUES({",".join("?" * len(columns))})',
               tuple(row[c] for c in columns))


def component_ids(components, keys):
    return json.dumps(sorted({resolve_component(components, k)['component_id'] for k in keys}))


def imports_json(names):
    return json.dumps(list(dict.fromkeys(names)))


def rebuild(db, proofs, components, changed_component=None, new_component=None, changed_proof=None, new_proof=None):
    """Replace one row, taking dependents apart outside-in and rebuilding inside-out.

    Must run inside a caller-owned transaction; IDs are preserved and triggers
    revalidate every reinsertion.
    """
    order = closure(components, components)
    affected = set()
    if changed_component:
        affected.add(changed_component)
        for row in order:
            if affected.intersection(row['components']):
                affected.add(row['component_id'])
    affected_proofs = {p for p, row in proofs.items() if affected.intersection(row['components'])}
    if changed_proof:
        affected_proofs.add(changed_proof)
    for proof_id in sorted(affected_proofs):
        db.execute('DELETE FROM lean_proofs WHERE proof_id=?', (proof_id,))
    for row in reversed(order):
        if row['component_id'] in affected:
            db.execute('DELETE FROM lean_components WHERE component_id=?', (row['component_id'],))
    if new_component:
        components = dict(components, **{changed_component: new_component})
    if new_proof:
        proofs = dict(proofs, **{changed_proof: new_proof})
    for row in closure(components, components):
        if row['component_id'] in affected:
            insert(db, 'lean_components', row)
    for proof_id in sorted(affected_proofs):
        insert(db, 'lean_proofs', proofs[proof_id])
    return len(affected) + len(affected_proofs)


def edited(row, args, components, fields):
    row = dict(row)
    for field in fields:
        value = getattr(args, field.replace('-', '_'), None)
        if value is None:
            continue
        if field.endswith('_file'):
            row[field[:-5]] = value.read_text()
        elif field == 'imports':
            row['imports'] = imports_json(value)
        elif field == 'components':
            row['component_ids'] = component_ids(components, value)
        else:
            row[field] = value
    row['components'] = json.loads(row['component_ids'])
    row['import_list'] = json.loads(row['imports'])
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    check_parser = sub.add_parser('check')
    check_parser.add_argument('proofs', nargs='*')
    check_parser.add_argument('--all', action='store_true', help='Recheck every proof, stale or not')
    for name in ('add-component', 'replace-component'):
        p = sub.add_parser(name)
        if name == 'add-component':
            p.add_argument('name')
            p.add_argument('namespace')
            p.add_argument('--body-file', type=Path, required=True)
        else:
            p.add_argument('component')
            p.add_argument('--name')
            p.add_argument('--namespace')
            p.add_argument('--body-file', type=Path)
        p.add_argument('--imports', nargs='*')
        p.add_argument('--components', nargs='*')
    sub.add_parser('remove-component').add_argument('component')
    for name in ('add-proof', 'replace-proof'):
        p = sub.add_parser(name)
        if name == 'add-proof':
            p.add_argument('solution')
            p.add_argument('name')
            p.add_argument('--statement-file', type=Path, required=True)
            p.add_argument('--body-file', type=Path, required=True)
        else:
            p.add_argument('proof')
            p.add_argument('--name')
            p.add_argument('--statement-file', type=Path)
            p.add_argument('--body-file', type=Path)
        p.add_argument('--imports', nargs='*')
        p.add_argument('--components', nargs='*')
    sub.add_parser('remove-proof').add_argument('proof')
    sub.add_parser('export').add_argument('proof', nargs='?')
    args = parser.parse_args()
    fields = ('name', 'namespace', 'body_file', 'statement_file', 'imports', 'components')
    try:
        if args.command == 'status':
            with closing(connect(readonly=True)) as db:
                proofs, components = load(db)
                previous = checks(db)
            print(f'Toolchain: {toolchain()}')
            for proof_id, proof in sorted(proofs.items(), key=lambda item: item[1]['name']):
                print(f"{state(proof, components, previous.get(proof_id)):<9} {proof_id} {proof['name']}")
            print(f'{len(proofs)} proofs, {len(components)} components')
        elif args.command == 'check':
            with closing(connect(readonly=True)) as db:
                proofs, _ = load(db)
            ids = [resolve_proof(proofs, p) for p in args.proofs] or None
            results = check(ids, stale_only=not args.proofs and not args.all)
            if not results:
                print('Nothing to check.')
            raise SystemExit(1 if any(s != 'verified' for s in results.values()) else 0)
        elif args.command == 'export':
            with closing(connect(readonly=True)) as db:
                proofs, components = load(db)
            for proof_id in [resolve_proof(proofs, args.proof)] if args.proof else sorted(proofs):
                print(module_path(LEAN_DIR, export(proofs[proof_id], components)))
            prune_generated(proofs, components)
        else:
            with closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                proofs, components = load(db)
                if args.command == 'add-component':
                    row = edited(dict(component_id=str(uuid.uuid4()), name=args.name, namespace=args.namespace,
                                      imports='[]', body='', component_ids='[]'), args, components, fields)
                    insert(db, 'lean_components', row)
                    print(row['component_id'])
                elif args.command == 'add-proof':
                    row = edited(dict(proof_id=str(uuid.uuid4()), solution_id=args.solution.lower(), name=args.name,
                                      imports='[]', statement='', body='', component_ids='[]'), args, components, fields)
                    insert(db, 'lean_proofs', row)
                    print(row['proof_id'])
                elif args.command == 'replace-component':
                    old = resolve_component(components, args.component)
                    count = rebuild(db, proofs, components, old['component_id'], edited(old, args, components, fields))
                    print(f'Replaced {count} records with their IDs preserved.')
                elif args.command == 'replace-proof':
                    proof_id = resolve_proof(proofs, args.proof)
                    count = rebuild(db, proofs, components, changed_proof=proof_id,
                                    new_proof=edited(proofs[proof_id], args, components, fields))
                    print(f'Replaced {count} record with its ID preserved.')
                elif args.command == 'remove-component':
                    row = resolve_component(components, args.component)
                    db.execute('DELETE FROM lean_components WHERE component_id=?', (row['component_id'],))
                    print(f"Removed {row['namespace']} ({row['component_id']})")
                else:
                    proof_id = resolve_proof(proofs, args.proof)
                    db.execute('DELETE FROM lean_proofs WHERE proof_id=?', (proof_id,))
                    db.execute('DELETE FROM lean_checks WHERE proof_id=?', (proof_id,))
                    print(f'Removed {proof_id}')
    except (ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        raise SystemExit(f'Error: {error}')


if __name__ == '__main__':
    main()
