"""Schema-38: legacy_source is dropped from project file tables; their rows are rebuilt unchanged."""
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
spec = importlib.util.spec_from_file_location('drop_legacy_source', DATA / 'db/migrations/038_drop_legacy_source.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-4000-8000-{n:012x}'


class DropLegacySourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        fields = catalog.field_schema([['Main', 'Solution']])
        table = catalog.project_sql('fixture_files', fields).replace(
            "    document_path TEXT NOT NULL UNIQUE CHECK(document_path IN ('pdf/'||file_id||'.pdf','mov/'||file_id||'.mov')),\n",
            "    document_path TEXT NOT NULL UNIQUE CHECK(document_path IN ('pdf/'||file_id||'.pdf','mov/'||file_id||'.mov')),\n"
            "    legacy_source TEXT UNIQUE,\n").replace(
            'document_path=NEW.document_path OR', 'document_path=NEW.document_path OR legacy_source=NEW.legacy_source OR')
        for ref in ('NEW', 'OLD'):
            table = table.replace(f"'document_path', {ref}.\"document_path\", ",
                                  f"'document_path', {ref}.\"document_path\", 'legacy_source', {ref}.\"legacy_source\", ")
        assert table.count('legacy_source') == 7  # column, replace guard (2), two audit triggers (2 each)
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0] + '\n' + table)
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) '
                       'VALUES(?,?,?,?,?,?)', (uid(1), 'Notes', 'fixture_files', json.dumps(fields), uid(2), uid(3)))
            db.execute('INSERT INTO fixture_files(file_id,folder,topic,field_1,source_path,document_path,legacy_source) '
                       'VALUES(?,?,?,?,?,?,?)', (uid(10), 'F', 'T', 'Main', f'tex/{uid(10)}.tex', f'pdf/{uid(10)}.pdf', 'tex/Old.tex'))
            db.execute('INSERT INTO fixture_files(file_id,folder,topic,field_1,source_path,document_path) '
                       'VALUES(?,?,?,?,?,?)', (uid(11), 'F', 'T', 'Solution', f'tex/{uid(11)}.tex', f'pdf/{uid(11)}.pdf'))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (uid(20), uid(1), 'Workspace'))
            db.commit()
            self.files = db.execute('SELECT file_id,folder,topic,field_1,source_path,document_path,document_version FROM fixture_files ORDER BY file_id').fetchall()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_column_dropped_and_rows_kept(self):
        report = migration.migrate(self.data)
        self.assertEqual(report['rows_rebuilt'], 2)  # the schema's real file tables are empty here
        self.assertEqual(report['aliases_dropped'], {uid(10): 'tex/Old.tex'})
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.schema_signature(db), migration.schema_signature(fresh))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE sql LIKE '%legacy_source%'").fetchone())
            self.assertEqual(db.execute('SELECT * FROM fixture_files ORDER BY file_id').fetchall(), self.files)
            self.assertEqual(db.execute('SELECT * FROM workspaces').fetchall(), [(uid(20), uid(1), 'Workspace')])
            record = json.loads(db.execute("SELECT record FROM changelog WHERE table_name='fixture_files' "
                                           "ORDER BY change_id DESC LIMIT 1").fetchone()[0])
            self.assertEqual(record['source_path'], f'tex/{uid(11)}.tex')
            self.assertNotIn('legacy_source', record)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'Replacing'):
                db.execute('INSERT INTO fixture_files(file_id,folder,topic,field_1,source_path,document_path) '
                           'VALUES(?,?,?,?,?,?)', (uid(10), 'X', 'Y', 'Main', f'tex/{uid(10)}.tex', f'pdf/{uid(10)}.pdf'))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])

    def test_failure_rolls_back(self):
        before = self.schema.read_text()
        with patch.object(migration, 'atomic_text', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 37)
            self.assertIn('legacy_source', [r[1] for r in db.execute('PRAGMA table_info(fixture_files)')])


if __name__ == '__main__':
    unittest.main()
