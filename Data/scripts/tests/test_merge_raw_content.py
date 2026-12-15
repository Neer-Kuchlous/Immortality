"""Schema-27 merge of competition and book raw content."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))
import content

spec = importlib.util.spec_from_file_location('merge_raw_content', DATA / 'db/migrations/027_merge_raw_content.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class MergeRawContentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            rows = [
                ('raw_comp_problems', (uid(1), 'Contest', 'problem', 'Contest body')),
                ('raw_comp_solutions', (uid(2), uid(1), 'Contest solution', 'Exact \\TeX% comment\n')),
                ('raw_book_problems', (uid(3), 'Example 1.1', 'problem', 'Book body')),
                ('raw_book_solutions', (uid(4), uid(3), 'Example 1.1 — Solution', 'Book solution')),
                ('diagrams', (uid(5), 'Diagram', 'draw((0,0)--(1,1));')),
                ('competitions', (uid(6), 'AMC', 'AHSME', 1990)),
                ('books', (uid(7), 'Book')),
                ('competitions_links', (uid(1), uid(6), '')),
                ('book_links', (uid(3), uid(7), '1 Chapter/1.2 Section/Example 1.1/')),
                ('raw_comp_problem_diagrams', (uid(1), uid(5))),
                ('raw_book_solution_diagrams', (uid(4), uid(5))),
                ('representative_groups', (uid(8), None, '[]', '[]', '[]', '')),
                ('representative_group_members', (uid(8), uid(2))),
            ]
            for table, values in rows:
                db.execute(f'INSERT INTO {table} VALUES({",".join("?" * len(values))})', values)
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_merge_preserves_rows_links_and_constraints(self):
        report = migration.migrate(self.data)
        self.assertEqual((report['raw_problems'], report['raw_solutions']), (2, 2))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 27)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'raw_comp%' "
                                        "OR name LIKE 'raw_book%'").fetchone())
            self.assertEqual(db.execute('SELECT body FROM raw_solutions WHERE solution_id=?', (uid(2),)).fetchone(),
                             ('Exact \\TeX% comment\n',))
            self.assertEqual(db.execute('SELECT * FROM book_links').fetchall(),
                             [(uid(3), uid(7), '1 Chapter/1.2 Section/Example 1.1/')])
            self.assertEqual(db.execute('SELECT * FROM raw_solution_diagrams').fetchall(), [(uid(4), uid(5))])
            self.assertEqual(db.execute('SELECT * FROM raw_problem_diagrams').fetchall(), [(uid(1), uid(5))])
            # No origin column: a book problem may join a competition and a group.
            db.execute('INSERT INTO competitions_links VALUES(?,?,?)', (uid(3), uid(6), ''))
            db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(8), uid(4)))
            self.assertEqual(db.execute('SELECT table_name FROM catalog_changelog ORDER BY change_id DESC LIMIT 1').fetchone(),
                             ('representative_group_members',))
            for sql, args in [('INSERT INTO nuggets VALUES(?,?,?,?)', (uid(3), 'x', 'problem', 'x')),
                              ('INSERT INTO raw_problems VALUES(?,?,?,?)', (uid(1).upper(), 'x', 'problem', 'x')),
                              ('INSERT INTO raw_solutions VALUES(?,?,?,?)', (uid(9), uid(5), 'x', 'x')),
                              ('UPDATE raw_problems SET body=body', ()),
                              ('DELETE FROM raw_problems WHERE nugget_id=?', (uid(3),))]:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(sql, args)
            db.commit()
        output = self.data / 'content.lua'
        with patch.object(content, 'DATA', self.data):
            content.export_content(output)
        exported = output.read_text()
        for n in (1, 2, 3, 4):
            self.assertIn(uid(n), exported)
        # Simulate corruption in this disposable fixture to exercise the reader guard.
        with self.db() as db:
            db.execute('DROP TRIGGER nuggets_exclusive_id')
            db.execute('INSERT INTO nuggets VALUES(?,?,?,?)', (uid(3), 'Collision', 'problem', 'Body'))
            db.commit()
        with patch.object(content, 'DATA', self.data), self.assertRaisesRegex(ValueError, 'Duplicate content UUID'):
            content.export_content(output)
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failed_verification_rolls_back_database_and_schema(self):
        before = self.schema.read_text()
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 26)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_book_problems').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM book_links').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
