"""Schema-31 figure_ids sets replacing the figure link tables."""
from contextlib import closing
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('figure_id_sets', DATA / 'db/migrations/031_figure_id_sets.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)
PNG = b'\x89PNG\r\n\x1a\nfixture'


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class FigureIdSetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            for n in (50, 51):
                blob = PNG + bytes([n])
                db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)', (uid(n), 'F', blob, hashlib.sha256(blob).hexdigest(), 1, 1))
            db.execute("INSERT INTO competitions VALUES(?,?,?,?)", (uid(60), 'AMC', 'AMC 12', 2000))
            rows = [('nuggets', (uid(1), 'N', 'problem', 'b')), ('solutions', (uid(2), uid(1), 'S', 'b')),
                    ('raw_problems', (uid(3), 'R', 'problem', 'b')),
                    ('raw_solutions', (uid(4), uid(3), 'RS', 'b')), ('raw_solutions', (uid(5), uid(3), 'RS2', 'b')),
                    ('competitions_links', (uid(3), uid(60), '')),
                    ('representative_groups', (uid(70), None, '[]', '[]', '[]', 'g')),
                    ('representative_group_members', (uid(70), uid(4))),
                    ('nugget_figures', (uid(1), uid(50))), ('solution_figures', (uid(2), uid(51))),
                    ('raw_problem_figures', (uid(3), uid(50))), ('raw_problem_figures', (uid(3), uid(51))),
                    ('raw_solution_figures', (uid(4), uid(51)))]
            for table, values in rows:
                db.execute(f'INSERT INTO {table} VALUES({",".join("?" * len(values))})', values)
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_sets_replace_links_and_dependents_are_rebuilt(self):
        report = migration.migrate(self.data)
        self.assertEqual(sum(report['dropped'].values()), 5)
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 31)
            for table in migration.LINKS:
                self.assertFalse(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone())
            got = {r[0]: r[1] for t, k in (('nuggets', 'nugget_id'), ('solutions', 'solution_id'),
                                           ('raw_problems', 'nugget_id'), ('raw_solutions', 'solution_id'))
                   for r in db.execute(f'SELECT {k}, figure_ids FROM {t}')}
            self.assertEqual(got, {uid(1): f'["{uid(50)}"]', uid(2): f'["{uid(51)}"]',
                                   uid(3): f'["{uid(50)}","{uid(51)}"]', uid(4): f'["{uid(51)}"]', uid(5): '[]'})
            # Dependents of the rebuilt problem survive unchanged.
            self.assertEqual(db.execute('SELECT count(*) FROM raw_solutions WHERE problem_id=?', (uid(3),)).fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT * FROM representative_group_members').fetchall(), [(uid(70), uid(4))])
            self.assertEqual(db.execute('SELECT * FROM competitions_links').fetchall(), [(uid(3), uid(60), '')])
            for n in (50, 51):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'still listed'):
                    db.execute('DELETE FROM figures WHERE figure_id=?', (uid(n),))
            for ids in (f'["{uid(99)}"]', f'["{uid(50)}","{uid(50)}"]', '[1]'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'existing figures'):
                    db.execute('INSERT INTO raw_problems VALUES(?,?,?,?,?)', (uid(9), 'x', 'idea', '', ids))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failed_verification_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 30)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_problem_figures').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
