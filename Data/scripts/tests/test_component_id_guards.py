"""Schema-30 component_ids guards replacing the component link tables."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('component_id_guards', DATA / 'db/migrations/030_component_id_guards.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class ComponentIdGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.executemany('INSERT INTO components(component_id,name,body,Macro,component_ids) VALUES(?,?,?,?,?)',
                           [(uid(1), 'Canvas', '', 'Canvas', '[]'), (uid(2), 'Grid', '', 'g', f'["{uid(1)}"]'),
                            (uid(3), 'Unused', '', 'u', '[]'), (uid(0xab), 'Lettered', '', 'l', '[]')])
            db.execute('INSERT INTO component_components VALUES(?,?)', (uid(2), uid(1)))
            db.execute('INSERT INTO diagrams(diagram_id,name,body,component_ids) VALUES(?,?,?,?)',
                       (uid(10), 'D', 'g();', f'["{uid(2)}"]'))
            db.execute('INSERT INTO diagram_components VALUES(?,?)', (uid(10), uid(2)))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def insert(self, db, table, n, ids):
        if table == 'diagrams':
            db.execute('INSERT INTO diagrams(diagram_id,name,body,component_ids) VALUES(?,?,?,?)', (uid(n), 'x', '', ids))
        else:
            db.execute('INSERT INTO components(component_id,name,body,Macro,component_ids) VALUES(?,?,?,?,?)',
                       (uid(n), 'x', '', f'm{n}', ids))

    def test_guards_replace_link_tables(self):
        report = migration.migrate(self.data)
        self.assertEqual(report['dropped'], {'diagram_components': 1, 'component_components': 1})
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 30)
            for table in migration.LINKS:
                self.assertFalse(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone())
            for n in (1, 2):  # listed by a component / by a diagram
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'still listed'):
                    db.execute('DELETE FROM components WHERE component_id=?', (uid(n),))
            db.execute('DELETE FROM components WHERE component_id=?', (uid(3),))
            for table in ('diagrams', 'components'):
                for ids in (f'["{uid(99)}"]', f'["{uid(1)}","{uid(1)}"]', f'["{uid(0xab).upper()}"]', '[1]'):
                    with self.assertRaisesRegex(sqlite3.IntegrityError, 'distinct lowercase'):
                        self.insert(db, table, 20, ids)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'other existing|cycle'):
                self.insert(db, 'components', 20, f'["{uid(20)}"]')
            self.insert(db, 'diagrams', 20, f'["{uid(1)}","{uid(2)}"]')
            self.insert(db, 'components', 21, f'["{uid(2)}"]')
            # Releasing a component: the lister goes first, then the component.
            db.execute('DELETE FROM diagrams WHERE diagram_id IN (?,?)', (uid(10), uid(20)))
            db.execute('DELETE FROM components WHERE component_id=?', (uid(21),))
            db.execute('DELETE FROM components WHERE component_id=?', (uid(2),))
            events = {r[0] for r in db.execute("SELECT table_name FROM changelog WHERE action='DELETE'")}
            self.assertLessEqual({'diagram_components', 'component_components'}, events)
            db.commit()
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_mismatch_blocks_migration(self):
        with self.db() as db:
            db.execute('INSERT INTO diagram_components VALUES(?,?)', (uid(10), uid(3)))
            db.commit()
        before = self.schema.read_text()
        with self.assertRaisesRegex(ValueError, 'disagree'):
            migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)

    def test_failed_verification_rolls_back(self):
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 29)
            self.assertEqual(db.execute('SELECT count(*) FROM diagram_components').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
