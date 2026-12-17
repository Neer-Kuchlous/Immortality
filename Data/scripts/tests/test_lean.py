"""Lean components and proofs: schema rules, cheating audit, generated modules, checks."""
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import lean  # noqa: E402
import lean_audit  # noqa: E402

DATA = SCRIPTS.parent


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


def database(path=':memory:'):
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript((DATA / 'db/schema.sql').read_text())
    db.execute('INSERT INTO raw_problems(nugget_id,name,type,body) VALUES(?,?,?,?)', (uid(1), 'P', 'problem', 'Body'))
    db.execute('INSERT INTO raw_solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (uid(2), uid(1), 'S', 'Body'))
    return db


def component(db, n, namespace, deps=(), body='def one : Nat := 1', imports=()):
    db.execute('INSERT INTO lean_components(component_id,name,namespace,imports,body,component_ids) VALUES(?,?,?,?,?,?)',
               (uid(n), namespace, namespace, json.dumps(list(imports)), body, json.dumps([uid(d) for d in deps])))


def proof(db, n, statement='True', body='trivial', deps=(), solution=2, imports=()):
    db.execute('INSERT INTO lean_proofs(proof_id,solution_id,name,imports,statement,body,component_ids) VALUES(?,?,?,?,?,?,?)',
               (uid(n), uid(solution), f'Proof {n}', json.dumps(list(imports)), statement, body,
                json.dumps([uid(d) for d in deps])))


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.db = database()
        self.addCleanup(self.db.close)

    def refuses(self, function, *args, **kwargs):
        with self.assertRaises(sqlite3.Error):
            function(self.db, *args, **kwargs)

    def test_components_and_proofs(self):
        component(self.db, 10, 'Physics.Pulley', imports=['Mathlib.Data.Real.Basic'])
        component(self.db, 11, 'Physics.Rope', deps=[10])
        proof(self.db, 20, deps=[11])
        for namespace in ('', 'Mathlib.X', 'Immortality', 'a..b', '1A', 'A.1', 'A-B', 'Physics.Pulley'):
            self.refuses(component, 12, namespace)
        self.refuses(component, 12, 'Ok', imports=['Foo.Bar'])
        self.refuses(component, 12, 'Ok', deps=[99])
        self.refuses(component, 12, 'Ok', deps=[12])
        self.refuses(proof, 21, solution=99)
        self.refuses(proof, 21, deps=[99])
        self.refuses(proof, 21, statement=' ')
        self.refuses(proof, 20)  # replacement
        for sql, params in (('DELETE FROM lean_components WHERE component_id=?', (uid(10),)),
                            ('DELETE FROM lean_components WHERE component_id=?', (uid(11),)),
                            ('DELETE FROM raw_solutions WHERE solution_id=?', (uid(2),)),
                            ('UPDATE lean_proofs SET name=? WHERE proof_id=?', ('x', uid(20)))):
            with self.assertRaises(sqlite3.Error):
                self.db.execute(sql, params)
        logged = self.db.execute("SELECT count(*) FROM changelog WHERE table_name LIKE 'lean_%'").fetchone()[0]
        self.assertEqual(logged, 3)

    def test_cycles_rejected_and_rebuild_preserves_ids(self):
        component(self.db, 10, 'A')
        component(self.db, 11, 'B', deps=[10])
        proof(self.db, 20, deps=[11])
        proofs, components = lean.load(self.db)
        self.db.execute('BEGIN')
        with self.assertRaises(ValueError):
            lean.rebuild(self.db, proofs, components, uid(10), dict(components[uid(10)], components=[uid(11)]))
        self.db.execute('ROLLBACK')
        self.db.execute('BEGIN')
        changed = dict(components[uid(10)], body='def two : Nat := 2')
        self.assertEqual(lean.rebuild(self.db, proofs, components, uid(10), changed), 3)
        self.db.execute('COMMIT')
        proofs, components = lean.load(self.db)
        self.assertEqual(components[uid(10)]['body'], 'def two : Nat := 2')
        self.assertEqual(set(proofs), {uid(20)})


class AuditTests(unittest.TestCase):
    def test_banned_words_outside_comments_and_strings(self):
        self.assertEqual(lean_audit.scan('by simp -- sorry\n/- axiom /- nested -/ -/ "sorry"'), [])
        self.assertEqual(lean_audit.scan('by sorry'), ['banned `sorry`'])
        self.assertEqual(lean_audit.scan('Lean.ofReduceBool'), ['banned `ofReduceBool`'])
        self.assertEqual(lean_audit.scan('h\' sorry_free #print axioms'), [])
        self.assertTrue(lean_audit.scan('/- open'))

    def test_statement_cannot_escape_the_theorem(self):
        self.assertEqual(lean_audit.scan("∀ x : ℕ, (x + 1) = ⟨x⟩ ∧ c = '('", closed=True), [])
        self.assertTrue(lean_audit.scan('True) := trivial\ntheorem fake : (1 = 2', closed=True))
        self.assertTrue(lean_audit.scan('(x', closed=True))

    def test_axioms(self):
        self.assertEqual(lean_audit.axiom_problems("'X.main' depends on axioms: [propext, Quot.sound]", 'X.main'), [])
        self.assertEqual(lean_audit.axiom_problems("'X.main' does not depend on any axioms", 'X.main'), [])
        self.assertTrue(lean_audit.axiom_problems("'X.main' depends on axioms: [sorryAx]", 'X.main'))
        self.assertTrue(lean_audit.axiom_problems('', 'X.main'))


@unittest.skipUnless(shutil.which('lake') or (lean.ELAN_BIN / 'lake').exists(), 'Lean is not installed')
class CheckTests(unittest.TestCase):
    """End to end on a core-only Lake project (no Mathlib), using the pinned toolchain."""

    def test_check_records_verified_failed_and_cheating(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'db').mkdir()
            project = tmp / 'lean'
            project.mkdir()
            shutil.copy(lean.LEAN_DIR / 'lean-toolchain', project)
            (project / 'lakefile.toml').write_text('name = "Immortality"\ndefaultTargets = []\n\n[[lean_lib]]\nname = "Immortality"\n')
            with database(str(tmp / 'db/content.db')) as db:
                component(db, 10, 'Mech.Rope', body='structure Rope where\n  length : Nat\n\ntheorem Rope.self (r : Rope) : r.length = r.length := rfl')
                proof(db, 20, statement='∀ r : Rope, r.length + 0 = r.length', body='by\n  intro r\n  simp', deps=[10])
                proof(db, 21, statement='1 = 2', body='rfl')
                proof(db, 22, statement='1 = 2', body='by sorry')
                db.execute('INSERT INTO lean_checks(proof_id,status,fingerprint,toolchain) VALUES(?,?,?,?)', (uid(99), 'verified', 'x', 'x'))
            db.close()
            results = lean.check(None, data=tmp, lean_dir=project, report=lambda line: None)
            self.assertEqual(results, {uid(20): 'verified', uid(21): 'failed', uid(22): 'cheating'})
            db = sqlite3.connect(tmp / 'db/content.db')
            db.row_factory = sqlite3.Row
            proofs, components = lean.load(db)
            checks = lean.checks(db)
            self.assertNotIn(uid(99), checks)
            self.assertEqual(lean.state(proofs[uid(20)], components, checks[uid(20)], project), 'verified')
            self.assertEqual(lean.check(None, data=tmp, lean_dir=project, stale_only=True, report=lambda line: None), {})
            db.close()


if __name__ == '__main__':
    unittest.main()
