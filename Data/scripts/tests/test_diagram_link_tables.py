"""Schema-24 diagram-link rename and book diagram link tables."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('diagram_link_tables', DATA / 'db/migrations/024_diagram_link_tables.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


def schema23():
    text = (DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0]
    for old, new in migration.RENAMES.items():
        text = text.replace(new, old)
    return text


class DiagramLinkTablesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text(schema23())
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('PRAGMA user_version=23')
            db.execute('INSERT INTO raw_comp_problems VALUES(?,?,?,?)', (uid(1), 'Contest', 'problem', 'Body'))
            db.execute('INSERT INTO raw_comp_solutions VALUES(?,?,?,?)', (uid(2), uid(1), 'Solution', 'Body'))
            db.execute('INSERT INTO diagrams VALUES(?,?,?)', (uid(3), 'Diagram', 'draw((0,0)--(1,1));'))
            db.execute('INSERT INTO raw_problem_diagrams VALUES(?,?)', (uid(1), uid(3)))
            db.execute('INSERT INTO raw_solution_diagrams VALUES(?,?)', (uid(2), uid(3)))
            db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(4), 'Book', 'problem', 'Body'))
            db.execute('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(5), uid(4), 'Solution', 'Body'))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_rename_preserves_rows_and_adds_constrained_book_tables(self):
        with self.db() as db:
            before = migration.table_fingerprints(db)
        report = migration.migrate(self.data)
        self.assertEqual(report['preserved_counts'], {'raw_comp_problem_diagrams': 1, 'raw_comp_solution_diagrams': 1})
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            after = migration.table_fingerprints(db)
            self.assertEqual({after.pop(t)[0] for t in migration.NEW_TABLES}, {0})
            self.assertEqual(after, before)
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 24)
            for old in migration.RENAMES:
                self.assertFalse(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (old,)).fetchone())
            # New audit events use the new names; renamed tables keep their rows.
            db.execute('INSERT INTO raw_book_problem_diagrams VALUES(?,?)', (uid(4), uid(3)))
            db.execute('INSERT INTO raw_book_solution_diagrams VALUES(?,?)', (uid(5), uid(3)))
            db.execute('DELETE FROM raw_comp_solution_diagrams')
            events = [r[0] for r in db.execute(
                'SELECT table_name FROM catalog_changelog ORDER BY change_id DESC LIMIT 3')]
            self.assertEqual(events, ['raw_comp_solution_diagrams', 'raw_book_solution_diagrams',
                                      'raw_book_problem_diagrams'])
            # Book links only accept book rows; constraints mirror the competition tables.
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO raw_book_problem_diagrams VALUES(?,?)', (uid(1), uid(3)))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO raw_book_problem_diagrams VALUES(?,?)', (uid(4), uid(3)))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE raw_book_problem_diagrams SET diagram_id=diagram_id')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM diagrams')
            db.execute('DELETE FROM raw_book_solutions')
            self.assertFalse(db.execute('SELECT 1 FROM raw_book_solution_diagrams').fetchone())
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failed_verification_rolls_back_database_and_schema(self):
        before = self.schema.read_text()
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 23)
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='raw_problem_diagrams'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='raw_book_problem_diagrams'").fetchone())


if __name__ == '__main__':
    unittest.main()
