"""Schema-28 diagram reference guard replacing the diagram link tables."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('diagram_reference_guard', DATA / 'db/migrations/028_diagram_reference_guard.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class DiagramReferenceGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            for n in range(10, 16):
                db.execute('INSERT INTO diagrams VALUES(?,?,?)', (uid(n), f'D{n}', 'draw((0,0)--(1,1));'))
            fig = lambda n: '\\diagram[width=2cm]{' + uid(n) + '}'
            rows = [('nuggets', (uid(1), 'N', 'problem', 'See ' + fig(10))),
                    ('solutions', (uid(2), uid(1), 'S', fig(11))),
                    ('raw_problems', (uid(3), 'R', 'problem', fig(12))),
                    ('raw_solutions', (uid(4), uid(3), 'RS', '% uses ' + uid(13).upper())),
                    ('nugget_diagrams', (uid(1), uid(10))), ('solution_diagrams', (uid(2), uid(11))),
                    ('raw_problem_diagrams', (uid(3), uid(12))), ('raw_solution_diagrams', (uid(4), uid(13)))]
            for table, values in rows:
                db.execute(f'INSERT INTO {table} VALUES({",".join("?" * len(values))})', values)
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_guard_replaces_links(self):
        report = migration.migrate(self.data)
        self.assertEqual(sum(report['dropped'].values()), 4)
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 28)
            for table in migration.LINKS:
                self.assertFalse(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone())
            # Referenced in each body table (including an uppercase comment): blocked.
            for n in (10, 11, 12, 13):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'still referenced'):
                    db.execute('DELETE FROM diagrams WHERE diagram_id=?', (uid(n),))
            db.execute('DELETE FROM diagrams WHERE diagram_id=?', (uid(14),))
            # Removing the referencing body releases the diagram.
            db.execute('DELETE FROM raw_solutions WHERE solution_id=?', (uid(4),))
            db.execute('DELETE FROM diagrams WHERE diagram_id=?', (uid(13),))
            events = [r[0] for r in db.execute("SELECT table_name FROM catalog_changelog "
                                               "WHERE action='DELETE' AND table_name LIKE 'raw_%diagrams'")]
            self.assertEqual(sorted(events), ['raw_problem_diagrams', 'raw_solution_diagrams'])
            db.commit()
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_unreflected_link_blocks_migration(self):
        with self.db() as db:
            db.execute('INSERT INTO raw_problem_diagrams VALUES(?,?)', (uid(3), uid(15)))
            db.commit()
        before = self.schema.read_text()
        with self.assertRaisesRegex(ValueError, 'not reflected'):
            migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)

    def test_failed_verification_rolls_back(self):
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 27)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_problem_diagrams').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
