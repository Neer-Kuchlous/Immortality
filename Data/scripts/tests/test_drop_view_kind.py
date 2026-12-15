"""Schema-37: projects.view_kind is dropped; projects, files and workspaces are rebuilt unchanged."""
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
import catalog
spec = importlib.util.spec_from_file_location('drop_view_kind', DATA / 'db/migrations/037_drop_view_kind.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-4000-8000-{n:012x}'


class DropViewKindTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        fields = catalog.field_schema([['Main', 'Solution']])
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0]
                               + '\n' + catalog.project_sql('fixture_files', fields))
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) '
                       'VALUES(?,?,?,?,?,?)', (uid(1), 'Notes', 'fixture_files', json.dumps(fields), uid(2), uid(3)))
            db.execute('INSERT INTO fixture_files(file_id,folder,topic,field_1,source_path,document_path) '
                       'VALUES(?,?,?,?,?,?)', (uid(10), 'F', 'T', 'Main', f'tex/{uid(10)}.tex', f'pdf/{uid(10)}.pdf'))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (uid(20), uid(1), 'Workspace'))
            db.commit()
            self.files = db.execute('SELECT * FROM fixture_files').fetchall()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_column_dropped_and_rows_kept(self):
        report = migration.migrate(self.data)
        self.assertEqual((report['projects_rebuilt'], report['file_rows_rebuilt'], report['workspaces_rebuilt']), (1, 1, 1))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            columns = [r[1] for r in db.execute('PRAGMA table_info(projects)')]
            self.assertNotIn('view_kind', columns)
            self.assertEqual(db.execute('SELECT * FROM fixture_files').fetchall(), self.files)
            self.assertEqual(db.execute('SELECT * FROM workspaces').fetchall(), [(uid(20), uid(1), 'Workspace')])
            record = json.loads(db.execute("SELECT record FROM changelog WHERE table_name='projects' "
                                           "ORDER BY change_id DESC LIMIT 1").fetchone()[0])
            self.assertEqual(record['template_id'], uid(2))
            self.assertNotIn('view_kind', record)
            with self.assertRaises(sqlite3.IntegrityError):  # projects with files still cannot be deleted
                db.execute('DELETE FROM workspaces')
                db.execute('DELETE FROM projects')
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failure_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'atomic_text', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 36)
            self.assertIn('view_kind', [r[1] for r in db.execute('PRAGMA table_info(projects)')])


if __name__ == '__main__':
    unittest.main()
