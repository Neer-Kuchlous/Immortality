"""Schema-33: template classes are files; the templates table is dropped."""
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
import project_templates
spec = importlib.util.spec_from_file_location('drop_templates', DATA / 'db/migrations/033_drop_templates_table.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class DropTemplatesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        (self.data / 'template/cls').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        schema = catalog.field_schema([['Main', 'Solution']])
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0]
                               + '\n' + catalog.project_sql('fixture_files', schema))
        self.classes = {uid(1): ('Plain', '\\ProvidesClass{Document}\n'),
                        uid(2): ('Renamed', '% Template: Old name\n\\ProvidesClass{Document}\n')}
        for key, (_, text) in self.classes.items():
            (self.data / 'template/cls' / f'{key}.cls').write_text(text)
        with self.db() as db:
            db.executescript(self.schema.read_text())
            for key, (name, _) in self.classes.items():
                db.execute('INSERT INTO templates VALUES(?,?)', (key, name))
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id,constants_json) '
                       'VALUES(?,?,?,?,?,?,?)', (uid(10), 'Notes', 'fixture_files', json.dumps(schema), uid(2), uid(3),
                                                 '{"DocumentAuthors":"A"}'))
            for n, value in ((20, 'Main'), (21, None)):
                db.execute('INSERT INTO fixture_files(file_id,folder,topic,field_1,source_path,document_path) '
                           'VALUES(?,?,?,?,?,?)', (uid(n), 'F', f'T{n}', value, f'tex/{uid(n)}.tex', f'pdf/{uid(n)}.pdf'))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (uid(30), uid(10), 'Workspace'))
            db.commit()
            self.before = {t: sorted(db.execute(f'SELECT * FROM {t}').fetchall())
                           for t in ('projects', 'fixture_files', 'workspaces')}

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_table_dropped_rows_rebuilt_and_classes_named(self):
        report = migration.migrate(self.data)
        self.assertEqual((report['projects_rebuilt'], report['file_rows_rebuilt'], report['workspaces_rebuilt']), (1, 2, 1))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='templates'").fetchone())
            self.assertEqual(db.execute('PRAGMA foreign_key_list(projects)').fetchall(), [])
            for table, rows in self.before.items():
                self.assertEqual(sorted(db.execute(f'SELECT * FROM {table}').fetchall()), rows)
            # The project triggers survive: a project with files cannot be deleted.
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM workspaces')
                db.execute('DELETE FROM projects')
            db.rollback()
            for bad in ('NOT-A-UUID', None):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) '
                               'VALUES(?,?,?,?,?,?)', (uid(11), 'Other', 'other_files', '{}', bad, uid(3)))
        self.assertEqual(project_templates.template_classes(self.data), {uid(1): 'Plain', uid(2): 'Renamed'})
        self.assertEqual((self.data / 'template/cls' / f'{uid(2)}.cls').read_text(),
                         '% Template: Renamed\n\\ProvidesClass{Document}\n')
        self.assertEqual(project_templates.class_path(uid(1), self.data).name, f'{uid(1)}.cls')
        with self.assertRaisesRegex(ValueError, 'missing'):
            project_templates.class_path(uid(9), self.data)
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failure_rolls_back_database_schema_and_classes(self):
        before = self.schema.read_text()
        with patch.object(migration, 'atomic_text', side_effect=[None, RuntimeError('boom'), None, None]):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 32)
            self.assertEqual(db.execute('SELECT count(*) FROM templates').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
