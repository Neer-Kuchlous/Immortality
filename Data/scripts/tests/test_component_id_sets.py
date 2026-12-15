"""Schema-29 component_ids sets on diagrams and components."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('component_id_sets', DATA / 'db/migrations/029_component_id_sets.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class ComponentIdSetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            components = [(uid(1), 'Canvas', 'struct Canvas {}', 'Canvas'),
                          (uid(2), 'Point', 'pair p(Canvas c) {return 0;}', 'p'),
                          (uid(3), 'Grid', 'void g(Canvas c) {p(c);}', 'g')]
            db.executemany('INSERT INTO components(component_id,name,body,Macro) VALUES(?,?,?,?)', components)
            db.executemany('INSERT INTO component_components VALUES(?,?)',
                           [(uid(2), uid(1)), (uid(3), uid(1)), (uid(3), uid(2))])
            db.executemany('INSERT INTO diagrams(diagram_id,name,body) VALUES(?,?,?)',
                           [(uid(10), 'Uses grid', 'g(c);'), (uid(11), 'Plain', 'draw((0,0)--(1,1));')])
            db.executemany('INSERT INTO diagram_components VALUES(?,?)', [(uid(10), uid(3)), (uid(10), uid(1))])
            # A body references the linked diagram, so the guard must be lifted to replace it.
            db.execute('INSERT INTO nuggets VALUES(?,?,?,?)', (uid(20), 'N', 'problem', '\\diagram{' + uid(10) + '}'))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_sets_populated_and_audited(self):
        report = migration.migrate(self.data)
        self.assertEqual((report['diagrams_with_components'], report['components_with_dependencies']), (1, 2))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 29)
            sets = dict(db.execute('SELECT component_id, component_ids FROM components'))
            self.assertEqual(sets, {uid(1): '[]', uid(2): json.dumps([uid(1)]).replace(' ', ''),
                                    uid(3): json.dumps([uid(1), uid(2)]).replace(' ', '')})
            self.assertEqual(dict(db.execute('SELECT diagram_id, component_ids FROM diagrams')),
                             {uid(10): f'["{uid(1)}","{uid(3)}"]', uid(11): '[]'})
            self.assertEqual(db.execute('SELECT count(*) FROM diagram_components').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM component_components').fetchone()[0], 3)
            record = json.loads(db.execute("SELECT record FROM changelog WHERE table_name='diagrams' "
                                           "AND action='INSERT' ORDER BY change_id DESC").fetchone()[0])
            self.assertEqual(record['component_ids'], [uid(1), uid(3)])
            # The guard is back: the referenced diagram cannot be deleted.
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'still referenced'):
                db.execute('DELETE FROM diagram_components WHERE diagram_id=?', (uid(10),))
                db.execute('DELETE FROM diagrams WHERE diagram_id=?', (uid(10),))
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'CHECK'):
                db.execute('INSERT INTO diagrams VALUES(?,?,?,?)', (uid(12), 'Bad', '', '{}'))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failed_verification_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'verify', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 28)
            self.assertNotIn('component_ids', [r[1] for r in db.execute('PRAGMA table_info(diagrams)')])
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='diagrams_referenced_no_delete'").fetchone())


if __name__ == '__main__':
    unittest.main()
