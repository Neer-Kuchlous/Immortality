"""Schema-32 merge of changelog and catalog_changelog with a size cap."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('changelog_retention', DATA / 'db/migrations/032_changelog_retention.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class ChangelogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            # Alternate the two logs: nuggets -> changelog, books -> catalog_changelog.
            for n in range(1, 11):
                db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)',
                           (uid(n), f'N{n}', 'idea', 'x' * 200))
                db.execute('INSERT INTO books(book_id,name) VALUES(?,?)', (uid(100 + n), f'B{n}'))
            db.commit()
            self.events = db.execute(f'''SELECT occurred_at, table_name, action, record, {migration.BYTES} FROM (
                SELECT *, 0 src FROM changelog UNION ALL SELECT *, 1 FROM catalog_changelog)
                ORDER BY occurred_at, src, change_id''').fetchall()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_merge_keeps_newest_events_and_prunes_on_insert(self):
        sizes = [e[4] for e in self.events]
        target = sum(sizes[-8:])  # exactly the newest 8 events fit
        with patch.object(migration, 'TARGET', target), patch.object(migration, 'LIMIT', target + 600):
            report = migration.migrate(self.data)
        self.assertEqual((report['merged_events'], report['kept_events']), (20, 8))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_changelog'").fetchone())
            rows = db.execute('SELECT change_id, occurred_at, table_name, action, record FROM changelog ORDER BY change_id').fetchall()
            self.assertEqual(rows, [(13 + i, *e[:4]) for i, e in enumerate(self.events[-8:])])
            self.assertEqual(db.execute('SELECT total_bytes, prune_through FROM changelog_retention').fetchone(), (target, 12))
            # Both kinds of table now log to changelog.
            db.execute('INSERT INTO books(book_id,name) VALUES(?,?)', (uid(200), 'New'))
            self.assertEqual(db.execute('SELECT change_id, table_name FROM changelog ORDER BY change_id DESC LIMIT 1').fetchone(), (21, 'books'))
            # Direct deletes and updates are refused; the retention row cannot go.
            for sql in ('DELETE FROM changelog WHERE change_id=21', 'UPDATE changelog SET action=action',
                        'DELETE FROM changelog_retention'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            # Large inserts take the total over the limit: the oldest go, down to the target.
            for n in range(3):
                db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)',
                           (uid(300 + n), 'Big', 'idea', 'y' * 400))
            total, limit, through = db.execute('SELECT total_bytes, limit_bytes, prune_through FROM changelog_retention').fetchone()
            low, actual, newest = db.execute('SELECT min(change_id), sum(bytes), max(change_id) FROM changelog').fetchone()
            self.assertEqual((total, low, newest), (actual, through + 1, 24))
            self.assertLessEqual(total, target)
            self.assertGreater(through, 12)
            # Lowering the limit prunes at once.
            db.execute('UPDATE changelog_retention SET limit_bytes=1000, target_bytes=900')
            total, through = db.execute('SELECT total_bytes, prune_through FROM changelog_retention').fetchone()
            self.assertLessEqual(total, 900)
            self.assertEqual(db.execute('SELECT min(change_id), max(change_id) FROM changelog').fetchone(), (through + 1, 24))
            db.commit()
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failed_verification_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 31)
            self.assertEqual(db.execute('SELECT count(*) FROM changelog').fetchone()[0]
                             + db.execute('SELECT count(*) FROM catalog_changelog').fetchone()[0], 20)


if __name__ == '__main__':
    unittest.main()
