"""Schema-17 rename preserves content, audit history, constraints, and exports."""
from contextlib import closing
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))

spec = importlib.util.spec_from_file_location('rename_comp_tables', DATA / 'db/migrations/017_raw_comp_table_names.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


def schema16():
    text = (DATA / 'db/schema.sql').read_text().split('-- Book content partition (schema 18).')[0]
    for kind in ('problem', 'solution'):  # Schema 24 renamed the diagram links.
        text = text.replace(f'raw_comp_{kind}_diagrams', f'raw_{kind}_diagrams')
    for old, new in migration.RENAMES.items():
        text = text.replace(new, old)
    return (text.replace('PRAGMA user_version=17;', 'PRAGMA user_version=16;')
            .replace('competitions_links', 'competition_problems'))


class RenameCompetitionTablesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text(schema16())
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('INSERT INTO nuggets VALUES(?,?,?,?)', (uid(1), 'Normal', 'problem', 'Normal body'))
            db.execute('INSERT INTO solutions VALUES(?,?,?,?)', (uid(2), uid(1), 'Normal solution', 'Normal solution body'))
            db.execute('INSERT INTO raw_problems VALUES(?,?,?,?)', (uid(3), 'Contest', 'problem', 'Exact \\TeX% comment\nnext line'))
            db.execute('INSERT INTO raw_solutions VALUES(?,?,?,?)', (uid(4), uid(3).upper(), 'Contest solution', 'Exact solution body'))
            db.execute('INSERT INTO diagrams VALUES(?,?,?)', (uid(5), 'Diagram', 'draw((0,0)--(1,1));'))
            blob = b'\x89PNG\r\n\x1a\nfixture-png-bytes'
            db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)', (uid(6), 'Image', blob, hashlib.sha256(blob).hexdigest(), 1, 1))
            db.execute('INSERT INTO competitions VALUES(?,?,?,?)', (uid(7), 'Test', 'Contest', 2026))
            db.execute('INSERT INTO competition_problems VALUES(?,?,?)', (uid(3), uid(7), 'A/'))
            for table, owner, target in [('raw_problem_diagrams', 3, 5), ('raw_solution_diagrams', 4, 5),
                                         ('raw_problem_figures', 3, 6), ('raw_solution_figures', 4, 6)]:
                db.execute(f'INSERT INTO {table} VALUES(?,?)', (uid(owner), uid(target)))
            db.execute('INSERT INTO representative_groups(group_id) VALUES(?)', (uid(8),))
            db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(8), uid(4)))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_rows_history_schema_links_and_idempotency(self):
        with self.db() as db:
            before = migration.table_fingerprints(db)
        report = migration.migrate(self.data)
        self.assertEqual(report['counts'], {'raw_comp_problems': 1, 'raw_comp_solutions': 1})
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            self.assertEqual(migration.table_fingerprints(db), before)
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 17)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('PRAGMA quick_check').fetchall(), [('ok',)])
            for old in migration.RENAMES:
                self.assertFalse(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (old,)).fetchall())
            self.assertEqual(db.execute('SELECT sol_id FROM representative_group_members').fetchone(), (uid(4),))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])
        self.assertFalse((self.data / '.backups').exists())
        self.assertFalse((self.data / '.backup').exists())

    def test_constraints_and_new_audit_events_use_new_names(self):
        migration.migrate(self.data)
        with self.db() as db:
            for statement, params in [
                ('UPDATE raw_comp_problems SET body=body', ()),
                ('UPDATE raw_comp_solutions SET body=body', ()),
                ('INSERT OR REPLACE INTO raw_comp_problems SELECT * FROM raw_comp_problems', ()),
                ('INSERT OR REPLACE INTO raw_comp_solutions SELECT * FROM raw_comp_solutions', ()),
                ('DELETE FROM raw_comp_problems WHERE nugget_id=?', (uid(3),)),
                ('DELETE FROM raw_comp_solutions WHERE solution_id=?', (uid(4),)),
                ('INSERT INTO nuggets VALUES(?,?,?,?)', (uid(3).upper(), 'Duplicate', 'problem', 'x')),
                ('INSERT INTO raw_comp_problems VALUES(?,?,?,?)', (uid(1).upper(), 'Duplicate', 'problem', 'x')),
                ('INSERT INTO solutions VALUES(?,?,?,?)', (uid(4), uid(1), 'Duplicate', 'x')),
                ('INSERT INTO raw_comp_solutions VALUES(?,?,?,?)', (uid(2), uid(3), 'Duplicate', 'x')),
                ('INSERT INTO raw_comp_solutions VALUES(?,?,?,?)', (uid(20), uid(1), 'Wrong partition', 'x')),
                ('INSERT INTO competition_problems VALUES(?,?,?)', (uid(1), uid(7), '')),
            ]:
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement, params)
            db.execute('INSERT INTO raw_comp_problems VALUES(?,?,?,?)', (uid(21), 'New', 'problem', 'new body'))
            db.execute('INSERT INTO raw_comp_solutions VALUES(?,?,?,?)', (uid(22), uid(21), 'New solution', 'solution'))
            db.execute('DELETE FROM raw_comp_solutions WHERE solution_id=?', (uid(22),))
            db.execute('DELETE FROM raw_comp_problems WHERE nugget_id=?', (uid(21),))
            events = db.execute("SELECT table_name,action FROM catalog_changelog WHERE table_name LIKE 'raw_comp_%' ORDER BY change_id").fetchall()
            self.assertEqual(events, [('raw_comp_problems', 'INSERT'), ('raw_comp_solutions', 'INSERT'),
                                      ('raw_comp_solutions', 'DELETE'), ('raw_comp_problems', 'DELETE')])
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_changelog WHERE table_name IN ('raw_problems','raw_solutions')").fetchone()[0], 2)

    def test_verification_failure_rolls_back_ddl_and_rows(self):
        original_schema = self.schema.read_text()
        with self.db() as db:
            original = migration.schema_signature(db)
            rows = migration.table_fingerprints(db)
        with patch.object(migration, 'verify', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original_schema)
        with self.db() as db:
            self.assertEqual(migration.schema_signature(db), original)
            self.assertEqual(migration.table_fingerprints(db), rows)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 16)

    def test_schema_publication_failure_restores_schema_and_database(self):
        original_schema = self.schema.read_text()
        original_write = migration.atomic_text
        calls = []
        def failing_write(path, text):
            original_write(path, text)
            calls.append(text)
            if len(calls) == 1:
                raise OSError('injected publication failure')
        with patch.object(migration, 'atomic_text', side_effect=failing_write):
            with self.assertRaisesRegex(OSError, 'injected publication failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original_schema)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 16)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_problems').fetchone()[0], 1)

    def test_schema_drift_rejected_before_any_changes(self):
        self.schema.write_text(self.schema.read_text() + '\nCREATE TABLE drift(value TEXT);\n')
        with self.assertRaisesRegex(ValueError, 'differs'):
            migration.migrate(self.data)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 16)
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='raw_problems'").fetchone())


if __name__ == '__main__':
    unittest.main()
