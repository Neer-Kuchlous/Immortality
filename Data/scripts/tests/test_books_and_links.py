"""Competition link rename and book metadata/membership constraints."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('books_links_migration', DATA / 'db/migrations/019_books_and_links.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class BooksAndLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        text = (DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0]
        self.schema.write_text(text.replace(migration.NEW, migration.OLD))
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('INSERT INTO raw_comp_problems VALUES(?,?,?,?)', (uid(1), 'Competition', 'problem', 'Original'))
            db.execute('INSERT INTO competitions VALUES(?,?,?,?)', (uid(2), 'Series', 'Contest', 2026))
            db.execute('INSERT INTO competition_problems VALUES(?,?,?)', (uid(1), uid(2), 'A/'))
            db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(3), 'Book problem', 'problem', 'Original book body'))
            db.execute('INSERT INTO raw_book_solutions VALUES(?,?,?,?)', (uid(4), uid(3), 'Solution', 'Original solution'))
            db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(5), 'Book theory', 'knowledge', 'Theory'))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_migration_preserves_all_rows_and_history_and_matches_schema(self):
        with self.db() as db:
            before = migration.helpers.table_fingerprints(db)
            before[migration.NEW] = before.pop(migration.OLD)
        report = migration.migrate(self.data)
        self.assertEqual(report['competition_links_preserved'], 1)
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            after = migration.helpers.table_fingerprints(db)
            self.assertEqual(set(after) - set(before), {'books', 'book_links'})
            self.assertEqual({k: v for k, v in after.items() if k in before}, before)
            self.assertEqual(db.execute('SELECT * FROM competitions_links').fetchall(), [(uid(1), uid(2), 'A/')])
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='competition_problems'").fetchone())
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(books)')], ['book_id', 'name'])
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(book_links)')], ['problem_id', 'book_id', 'path'])
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 19)
        self.assertTrue(migration.migrate(self.data)['already_migrated'])
        self.assertFalse((self.data / '.backups').exists())

    def test_books_uuid_required_name_and_duplicate_titles(self):
        migration.migrate(self.data)
        with self.db() as db:
            db.execute('INSERT INTO books VALUES(?,?)', (uid(0xabc), 'Same title'))
            db.execute('INSERT INTO books VALUES(?,?)', (uid(0xdef), 'Same title'))
            for key, name in [(None, 'Book'), ('bad-id', 'Book'), (uid(8), None),
                              (uid(8), ''), (uid(8), '  '), (uid(8), ' padded '),
                              (uid(0xabc).upper(), 'Duplicate UUID')]:
                with self.subTest(key=key, name=name), self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO books VALUES(?,?)', (key, name))

    def test_book_links_allow_multiple_books_and_inherit_solutions(self):
        migration.migrate(self.data)
        with self.db() as db:
            db.executemany('INSERT INTO books VALUES(?,?)', [(uid(10), 'Textbook'), (uid(11), 'Problem book')])
            db.executemany('INSERT INTO book_links VALUES(?,?,?)', [(uid(3), uid(10), '1/2/'), (uid(3), uid(11), '')])
            rows = db.execute('SELECT books.name FROM raw_book_solutions AS s JOIN book_links AS l '
                              'ON l.problem_id=s.problem_id JOIN books ON books.book_id=l.book_id '
                              'WHERE s.solution_id=? ORDER BY books.name', (uid(4),)).fetchall()
            self.assertEqual(rows, [('Problem book',), ('Textbook',)])
            for args in [(uid(1), uid(10), ''), (uid(5), uid(10), ''), (uid(99), uid(10), ''),
                         (uid(3), uid(99), ''), (uid(3).upper(), uid(10).upper(), 'other/')]:
                with self.subTest(args=args), self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO book_links VALUES(?,?,?)', args)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO competitions_links VALUES(?,?,?)', (uid(3), uid(2), ''))
            for statement, args in [('DELETE FROM books WHERE book_id=?', (uid(10),)),
                                    ('DELETE FROM raw_book_problems WHERE nugget_id=?', (uid(3),)),
                                    ('DELETE FROM competitions WHERE competition_id=?', (uid(2),)),
                                    ('DELETE FROM raw_comp_problems WHERE nugget_id=?', (uid(1),))]:
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement, args)

    def test_paths_and_membership_delete_restriction(self):
        migration.migrate(self.data)
        with self.db() as db:
            db.execute('INSERT INTO books VALUES(?,?)', (uid(10), 'Book'))
            # No solution row: deletion must be blocked by membership itself.
            db.execute('INSERT INTO raw_book_problems VALUES(?,?,?,?)', (uid(6), 'Unsolved', 'problem', 'Body'))
            for path in [None, '/1/', '1', '1//2/', '../', '1/./', '1/../', '1\\2/', ' 1/']:
                with self.subTest(path=path), self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO book_links VALUES(?,?,?)', (uid(6), uid(10), path))
            for path in ['', '1/', 'Chapter 1/2/']:
                db.execute('INSERT INTO book_links VALUES(?,?,?)', (uid(6), uid(10), path))
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('DELETE FROM raw_book_problems WHERE nugget_id=?', (uid(6),))
                db.execute('DELETE FROM book_links WHERE problem_id=?', (uid(6),))
            db.execute('DELETE FROM raw_book_problems WHERE nugget_id=?', (uid(6),))
            db.execute('DELETE FROM books WHERE book_id=?', (uid(10),))

    def test_immutability_and_audit_names(self):
        migration.migrate(self.data)
        with self.db() as db:
            db.execute('INSERT INTO books VALUES(?,?)', (uid(10), 'Book'))
            db.execute('INSERT INTO book_links VALUES(?,?,?)', (uid(3), uid(10), '1/'))
            for table, column in [('books', 'name'), ('book_links', 'path'), ('competitions_links', 'path')]:
                for sql in [f'UPDATE {table} SET {column}={column}', f'INSERT OR REPLACE INTO {table} SELECT * FROM {table}']:
                    with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql)
            db.execute('DELETE FROM book_links')
            db.execute('DELETE FROM books')
            for table in ('books', 'book_links'):
                events = db.execute('SELECT action,record FROM catalog_changelog WHERE table_name=? ORDER BY change_id', (table,)).fetchall()
                self.assertEqual([r[0] for r in events], ['INSERT', 'DELETE'])
                self.assertEqual(json.loads(events[0][1]), json.loads(events[1][1]))
            db.execute('DELETE FROM competitions_links')
            db.execute('INSERT INTO competitions_links VALUES(?,?,?)', (uid(1), uid(2), 'B/'))
            self.assertEqual(db.execute("SELECT action FROM catalog_changelog WHERE table_name='competitions_links' ORDER BY change_id").fetchall(), [('DELETE',), ('INSERT',)])
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_changelog WHERE table_name='competition_problems'").fetchone()[0], 1)

    def test_verification_failure_rolls_back_rename_new_tables_and_schema(self):
        original = self.schema.read_text()
        with self.db() as db:
            before = migration.helpers.table_fingerprints(db)
            before_schema = migration.schema_signature(db)
        with patch.object(migration, 'verify', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original)
        with self.db() as db:
            self.assertEqual(migration.helpers.table_fingerprints(db), before)
            self.assertEqual(migration.schema_signature(db), before_schema)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 18)

    def test_publication_failure_restores_schema_and_database(self):
        original = self.schema.read_text()
        write = migration.helpers.atomic_text
        attempts = []
        def fail_after_write(path, text):
            write(path, text)
            attempts.append(text)
            if len(attempts) == 1:
                raise OSError('injected publication failure')
        with patch.object(migration.helpers, 'atomic_text', side_effect=fail_after_write):
            with self.assertRaisesRegex(OSError, 'injected publication failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 18)
            self.assertEqual(db.execute('SELECT count(*) FROM competition_problems').fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='books'").fetchone())


if __name__ == '__main__':
    unittest.main()
