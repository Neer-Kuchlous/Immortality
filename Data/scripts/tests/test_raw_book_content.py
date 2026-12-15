"""Book content tables, three-way UUID ownership, and audit."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(DATA / 'scripts'))

spec = importlib.util.spec_from_file_location('book_migration', DATA / 'db/migrations/018_raw_book_content.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class RawBookContentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0]
                               .replace('competitions_links', 'competition_problems'))
        with self.db() as db:
            db.executescript(self.schema.read_text())
            for table, key, name in [('nuggets', 1, 'NormalProblemMarker'),
                                      ('raw_comp_problems', 3, 'CompetitionProblemMarker')]:
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)', (uid(key), name, 'problem', 'Original body'))
            for table, key, parent in [('solutions', 2, 1), ('raw_comp_solutions', 4, 3)]:
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)', (uid(key), uid(parent), 'Original solution', 'Original solution body'))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def books(self, db):
        db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)',
                   (uid(10), 'BookProblemMarker', 'problem', 'Book body% preserved comment\nNextLine'))
        db.execute('INSERT INTO raw_book_solutions VALUES(?,?,?,?)',
                   (uid(11), uid(10), 'Book solution', 'BookSolutionMarker'))

    def test_migration_adds_exactly_two_empty_tables_and_preserves_existing_rows(self):
        with self.db() as db:
            before = migration.helpers.table_fingerprints(db)
        report = migration.migrate(self.data)
        self.assertEqual(report['counts'], dict.fromkeys(migration.TABLES, 0))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            after = migration.helpers.table_fingerprints(db)
            self.assertEqual(set(after) - set(before), set(migration.TABLES))
            self.assertEqual({k: v for k, v in after.items() if k in before}, before)
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.helpers.schema_signature(db), migration.helpers.schema_signature(fresh))
            for comp, book in [('raw_comp_problems', 'raw_book_problems'), ('raw_comp_solutions', 'raw_book_solutions')]:
                self.assertEqual(db.execute(f'PRAGMA table_info({comp})').fetchall(),
                                 db.execute(f'PRAGMA table_info({book})').fetchall())
            fk = db.execute('PRAGMA foreign_key_list(raw_book_solutions)').fetchone()
            self.assertEqual((fk[2], fk[3], fk[4], fk[6]), ('raw_book_problems', 'problem_id', 'nugget_id', 'RESTRICT'))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 18)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertTrue(migration.migrate(self.data)['already_migrated'])
        self.assertFalse((self.data / '.backups').exists())

    def test_parent_validation_immutability_and_audit(self):
        migration.migrate(self.data)
        with self.db() as db:
            self.books(db)
            db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(12), 'Knowledge', 'knowledge', 'Body'))
            for statement, args in [
                ('INSERT INTO raw_book_problems VALUES(?,?,?,?)', ('bad-id', 'Bad', 'problem', 'Body')),
                ('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(90), 'Bad', 'other', 'Body')),
                ('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(90), 'Bad', 'problem', None)),
                ('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(90), uid(1), 'Wrong partition', 'Body')),
                ('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(90), uid(3), 'Wrong partition', 'Body')),
                ('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(90), uid(12), 'Not a problem', 'Body')),
                ('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(90), uid(99), 'Missing', 'Body')),
                ('DELETE FROM raw_book_problems WHERE nugget_id=?', (uid(10),)),
                ('UPDATE raw_book_problems SET body=body', ()),
                ('UPDATE raw_book_solutions SET body=body', ()),
                ('INSERT OR REPLACE INTO raw_book_problems SELECT * FROM raw_book_problems', ()),
                ('INSERT OR REPLACE INTO raw_book_solutions SELECT * FROM raw_book_solutions', ()),
            ]:
                with self.subTest(statement=statement, args=args), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement, args)
            db.execute('DELETE FROM raw_book_solutions WHERE solution_id=?', (uid(11),))
            db.execute('DELETE FROM raw_book_problems WHERE nugget_id=?', (uid(10),))
            events = db.execute("SELECT table_name,action,record FROM catalog_changelog WHERE table_name LIKE 'raw_book_%' ORDER BY change_id").fetchall()
            self.assertEqual([r[:2] for r in events], [('raw_book_problems', 'INSERT'), ('raw_book_solutions', 'INSERT'),
                                                       ('raw_book_problems', 'INSERT'), ('raw_book_solutions', 'DELETE'),
                                                       ('raw_book_problems', 'DELETE')])
            self.assertEqual(json.loads(events[0][2]), json.loads(events[4][2]))
            self.assertEqual(json.loads(events[1][2]), json.loads(events[3][2]))

    def test_uuid_collisions_rejected_in_all_directions_case_insensitively(self):
        migration.migrate(self.data)
        with self.db() as db:
            self.books(db)
            for i, table in enumerate(migration.PARTITIONS[0][1]):
                key = uid(0xabc + i)
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)', (key, 'Unique', 'problem', 'Body'))
                for other in migration.PARTITIONS[0][1]:
                    if other != table:
                        with self.subTest(source=table, target=other), self.assertRaises(sqlite3.IntegrityError):
                            db.execute(f'INSERT INTO {other} VALUES(?,?,?,?)', (key.upper(), 'Collision', 'problem', 'Body'))
            parents = {'solutions': 1, 'raw_comp_solutions': 3, 'raw_book_solutions': 10}
            for i, table in enumerate(parents):
                key = uid(0xdef + i)
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)', (key, uid(parents[table]), 'Unique', 'Body'))
                for other in parents:
                    if other != table:
                        with self.subTest(source=table, target=other), self.assertRaises(sqlite3.IntegrityError):
                            db.execute(f'INSERT INTO {other} VALUES(?,?,?,?)', (key.upper(), uid(parents[other]), 'Collision', 'Body'))

    def test_failure_rolls_back_database_and_schema(self):
        original = self.schema.read_text()
        with self.db() as db:
            before = migration.helpers.schema_signature(db)
        with patch.object(migration, 'verify', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original)
        with self.db() as db:
            self.assertEqual(migration.helpers.schema_signature(db), before)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 17)


if __name__ == '__main__':
    unittest.main()
