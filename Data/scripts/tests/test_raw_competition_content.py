"""Atomic contest partition, exact preservation, and unchanged document-facing content."""
from contextlib import closing
import base64
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog

spec = importlib.util.spec_from_file_location('raw_migration', catalog.DATA / 'db/migrations/014_raw_competition_content.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

rename_spec = importlib.util.spec_from_file_location('raw_names_migration', catalog.DATA / 'db/migrations/017_raw_comp_table_names.py')
rename_migration = importlib.util.module_from_spec(rename_spec)
rename_spec.loader.exec_module(rename_migration)

def uid(n): return f'00000000-0000-0000-0000-{n:012x}'
P, S, S2, N, NS, K, D, F, C, C2 = map(uid, range(10, 20))
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZkAAAAASUVORK5CYII=')


class RawContentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / 'Data'
        (self.data / 'db').mkdir(parents=True)
        schema = ((catalog.DATA / 'db/schema.sql').read_text().split('-- Competition content partition (schema 14).')[0]
                  .replace('competitions_links', 'competition_problems'))
        (self.data / 'db/schema.sql').write_text(schema)
        with self.db() as db:
            db.executescript(schema)
            db.executemany('INSERT INTO nuggets VALUES(?,?,?,?)', [
                (P, 'RawProblemMarker', 'problem', 'Problem body% comment\nNextLine'),
                (N, 'NormalProblemMarker', 'problem', 'Ordinary body'),
                (K, 'KnowledgeMarker', 'knowledge', 'Shared knowledge')])
            db.executemany('INSERT INTO solutions VALUES(?,?,?,?)', [
                (S, P, 'RawSolutionMarker', 'FirstSolutionMarker'),
                (S2, P.upper(), 'Second solution', 'SecondSolutionMarker'),
                (NS, N, 'Normal solution', 'NormalSolutionMarker')])
            db.execute('INSERT INTO diagrams VALUES(?,?,?)', (D, 'Line', 'draw((0,0)--(1,1));'))
            db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)', (F, 'PNG', PNG, hashlib.sha256(PNG).hexdigest(), 1, 1))
            for t, owner in [('nugget_diagrams', P), ('nugget_diagrams', N), ('solution_diagrams', S), ('solution_diagrams', NS)]:
                db.execute(f'INSERT INTO {t} VALUES(?,?)', (owner, D))
            for t, owner in [('nugget_figures', P.upper()), ('nugget_figures', K), ('solution_figures', S2), ('solution_figures', NS)]:
                db.execute(f'INSERT INTO {t} VALUES(?,?)', (owner, F))
            db.executemany('INSERT INTO competitions VALUES(?,?,?,?)', [(C, 'Test', 'One', 2020), (C2, 'Test', 'Two', 2021)])
            db.executemany('INSERT INTO competition_problems VALUES(?,?,?)', [(P, C, 'A/'), (P.upper(), C2, '')])
            db.commit()
        self.old_export = self.export()

    def tearDown(self): self.temp.cleanup()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def export(self):
        """Document-facing content: ordinary rows plus the raw partition when it exists."""
        with self.db() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            return {kind: sorted(tuple(r) for t in (kind, raw) if t in tables
                                 for r in db.execute(f'SELECT * FROM {t}'))
                    for kind, raw in (('nuggets', 'raw_problems'), ('solutions', 'raw_solutions'))}

    def rename_for_current_runtime(self):
        # Partition assertions test historical schema 14. Current compilation
        # and imports use the later table names, without needing curriculum data.
        with self.db() as db:
            rename_migration.rename_tables(db)
            db.commit()

    def test_move_exact_content_links_and_audit_with_multiple_memberships(self):
        with self.db() as db:
            histories = {t: db.execute(f'SELECT * FROM {t} ORDER BY change_id').fetchall()
                         for t in ('changelog', 'catalog_changelog')}
        report = migration.migrate(self.data)
        self.assertEqual(report['moved'], {'raw_problems': 1, 'raw_solutions': 2,
            'raw_problem_diagrams': 1, 'raw_solution_diagrams': 1,
            'raw_problem_figures': 1, 'raw_solution_figures': 1})
        self.assertTrue((Path(report['backup']) / 'content.db.gz').exists())
        with self.db() as db:
            self.assertEqual(db.execute('SELECT nugget_id FROM nuggets ORDER BY nugget_id').fetchall(), [(N,), (K,)])
            self.assertEqual(db.execute('SELECT solution_id FROM solutions').fetchall(), [(NS,)])
            self.assertEqual(db.execute('SELECT count(*) FROM competition_problems').fetchone()[0], 2)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            for table, rows in histories.items():
                self.assertEqual(db.execute(f'SELECT * FROM {table} ORDER BY change_id LIMIT ?', (len(rows),)).fetchall(), rows)
            for table in report['moved']:
                self.assertEqual(db.execute('SELECT count(*) FROM catalog_changelog WHERE table_name=? AND action="INSERT"', (table,)).fetchone()[0], report['moved'][table])
        self.assertEqual(migration.migrate(self.data), {'already_migrated': True})
        # Schema 14 already uses the current raw_problems/raw_solutions names.
        self.assertEqual(self.export(), self.old_export)

    def test_constraints_duplicate_ids_and_delete_restrictions(self):
        migration.migrate(self.data)
        with self.db() as db:
            invalid = [
                ('INSERT INTO nuggets VALUES(?,?,?,?)', (P.upper(), 'Collision', 'problem', 'x')),
                ('INSERT INTO raw_problems VALUES(?,?,?,?)', (N.upper(), 'Collision', 'problem', 'x')),
                ('INSERT INTO solutions VALUES(?,?,?,?)', (S, N, 'Collision', 'x')),
                ('INSERT INTO raw_solutions VALUES(?,?,?,?)', (NS, P, 'Collision', 'x')),
                ('INSERT INTO raw_solutions VALUES(?,?,?,?)', (uid(100), N, 'Wrong parent', 'x')),
                ('INSERT INTO competition_problems VALUES(?,?,?)', (N, C, '')),
                ('DELETE FROM raw_problems WHERE nugget_id=?', (P,)),
                ('DELETE FROM diagrams WHERE diagram_id=?', (D,)),
                ('DELETE FROM figures WHERE figure_id=?', (F,)),
            ]
            for sql, args in invalid:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError): db.execute(sql, args)
            for table in migration.SPLIT.values():
                name, _ = table
                column = db.execute(f'PRAGMA table_info({name})').fetchone()[1]
                with self.assertRaises(sqlite3.IntegrityError): db.execute(f'UPDATE {name} SET {column}={column}')
                with self.assertRaises(sqlite3.IntegrityError): db.execute(f'INSERT OR REPLACE INTO {name} SELECT * FROM {name}')
            db.execute('DELETE FROM raw_solutions WHERE solution_id=?', (S2,))
            self.assertEqual(db.execute('SELECT count(*) FROM raw_solution_figures WHERE solution_id=?', (S2,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_changelog WHERE table_name='raw_solution_figures' AND action='DELETE'").fetchone()[0], 1)

    def test_failure_rolls_back_database_and_schema_file(self):
        before = (self.data / 'db/schema.sql').read_bytes()
        with self.db() as db: schema = migration.schema_signature(db)
        with patch.object(migration, 'verify', side_effect=RuntimeError('injected verification failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected'): migration.migrate(self.data)
        self.assertEqual((self.data / 'db/schema.sql').read_bytes(), before)
        self.assertEqual(self.export(), self.old_export)
        with self.db() as db:
            self.assertEqual(migration.schema_signature(db), schema)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 13)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())


if __name__ == '__main__': unittest.main()
