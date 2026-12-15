"""Schema-34: the Notes file table is named project_<uuid>_files like the others."""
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
spec = importlib.util.spec_from_file_location('notes_table_name', DATA / 'db/migrations/034_notes_table_name.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)
PROJECT = '0000000a-0000-4000-8000-000000000001'
NEW = 'project_0000000a000040008000000000000001_files'


def uid(n):
    return f'00000000-0000-4000-8000-{n:012x}'


class NotesTableNameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            schema = json.dumps(catalog.field_schema(catalog.NOTES_FIELDS))
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) '
                       'VALUES(?,?,?,?,?,?)', (PROJECT, 'Notes', 'notes_files', schema, uid(1), uid(2)))
            for n, values in ((10, ('Derivation', 'Main')), (11, ('Derivation', 'Solution')), (12, (None, None))):
                db.execute('INSERT INTO notes_files(file_id,folder,topic,field_1,field_2,source_path,document_path) '
                           'VALUES(?,?,?,?,?,?,?)', (uid(n), 'IMO', f'T{n}' if n == 12 else 'T', *values,
                                                      f'tex/{uid(n)}.tex', f'pdf/{uid(n)}.pdf'))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (uid(20), PROJECT, 'Workspace'))
            db.commit()
            self.files = sorted(db.execute('SELECT * FROM notes_files').fetchall())

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_rename_keeps_rows_and_protections(self):
        report = migration.migrate(self.data)
        self.assertEqual((report['new_table'], report['files_rebuilt'], report['workspaces_rebuilt']), (NEW, 3, 1))
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertEqual(sorted(db.execute(f'SELECT * FROM {NEW}').fetchall()), self.files)
            self.assertEqual(db.execute('SELECT table_name FROM projects').fetchall(), [(NEW,)])
            self.assertEqual(db.execute('SELECT * FROM workspaces').fetchall(), [(uid(20), PROJECT, 'Workspace')])
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%notes\\_files%' ESCAPE '\\'").fetchone())
            # Protections carried over: no updates, no ambiguous variants, no deleting a project with files.
            for sql, args in ((f'UPDATE {NEW} SET topic=topic', ()),
                              (f'INSERT INTO {NEW}(file_id,folder,topic,field_1,field_2,source_path,document_path) '
                               'VALUES(?,?,?,?,?,?,?)', (uid(13), 'IMO', 'T', 'Derivation', None, f'tex/{uid(13)}.tex', f'pdf/{uid(13)}.pdf')),
                              ('DELETE FROM projects', ())):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('DELETE FROM workspaces') if sql.startswith('DELETE') else None
                    db.execute(sql, args)
            db.rollback()
            # New events use the new name; old ones keep notes_files.
            names = [r[0] for r in db.execute("SELECT table_name FROM changelog WHERE table_name LIKE '%files' ORDER BY change_id")]
            self.assertEqual(names, ['notes_files'] * 6 + [NEW] * 3)
            db.execute(f'DELETE FROM {NEW} WHERE file_id=?', (uid(12),))
            self.assertEqual(db.execute('SELECT table_name FROM changelog ORDER BY change_id DESC LIMIT 1').fetchone(), (NEW,))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failure_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'atomic_text', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 33)
            self.assertEqual(sorted(db.execute('SELECT * FROM notes_files').fetchall()), self.files)


if __name__ == '__main__':
    unittest.main()
