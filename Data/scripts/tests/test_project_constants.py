"""Project metadata isolation, validation, and real TeX rendering."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import project_constants as constants
import project_templates
import templates


class ProjectConstantsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / 'Data'
        for folder in ('db', '.org', 'tex', 'template/cls', 'template/sty'):
            (self.data / folder).mkdir(parents=True)
        shutil.copy2(catalog.DATA / '.org/Constants.tex', self.data / '.org/Constants.tex')
        schema = (catalog.DATA / 'db/schema.sql').read_text()
        schema += '\n' + catalog.project_sql('fixture_files')
        schema += '\n' + catalog.project_sql('notes_fixture_files')
        (self.data / 'db/schema.sql').write_text(schema)
        self.template = str(uuid.uuid4())
        self.style = str(uuid.uuid4())
        self.project = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.module = str(uuid.uuid4())
        with closing(sqlite3.connect(self.data / 'db/content.db')) as db, db:
            db.executescript(schema)
            db.execute('PRAGMA foreign_keys=ON')
            catalog.add_archetype(db, 'Notes', [('Kind', ['Derivation', 'Exercise', 'LongList', 'Shortlist']),
                                                ('Part', ['Main', 'Solution'])])
            for key, name, table in [(self.project, 'Notes', 'notes_fixture_files'),
                                     (self.other, 'Research & Design', 'fixture_files')]:
                db.execute('INSERT INTO projects(project_id,name,table_name,template_id,style_id) VALUES(?,?,?,?,?)',
                           (key, name, table, self.template, self.style))
            db.execute('INSERT INTO template_modules VALUES(?,?,?,?,?)',
                       (self.module, 'Initialization', 'initdocument', r'\newcommand{\initdocument}[1]{\renewcommand{\DocumentName}{#1}}', '[]'))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (str(uuid.uuid4()), self.project, 'Workspace'))
        self.sources = {}
        with closing(catalog.connect(self.data)) as db, db:
            for project, version in [('Notes', '2.1-beta'), ('Research & Design', '1')]:
                row = project_templates.project_record(db, project)
                uid = catalog.register(db, row, '', 'Example', ['Derivation', 'Main'] if project == 'Notes' else [],
                                       'Notes' if project == 'Notes' else catalog.STANDALONE)
                record = dict(db.execute(f'SELECT * FROM {catalog.identifier(row["table_name"])} WHERE file_id=?', (uid,)).fetchone())
                db.execute(f'DELETE FROM {catalog.identifier(row["table_name"])} WHERE file_id=?', (uid,))
                record['document_version'] = version
                project_templates.insert_record(db, row['table_name'], record)
                self.sources[uid] = version
                (self.data / 'tex' / f'{uid}.tex').write_text(
                    '\\input{Constants.tex}\n\\documentclass{Document}\n\\usepackage{macros}\n'
                    '\\initdocument{A {nested} title}\n'
                    '\\begin{document}\n'
                    '\\ProjectName{} / \\DocumentVersion{} / \\DocumentName\n\\end{document}\n')
        (self.root / 'Workspace').mkdir()
        (self.root / 'Workspace/Draft.tex').write_text(
            '\\initdocument{Draft}\n\\begin{document}Keep draft body\\end{document}\n')
        (self.data / 'template/sty' / f'{self.style}.sty').write_text('% modules: initdocument\n')
        (self.data / 'template/cls' / f'{self.template}.cls').write_text(
            '\\ProvidesClass{Document}\n\\LoadClass{article}\n')

    def tearDown(self):
        self.temp.cleanup()


    def test_exports_are_scoped_and_edits_are_audited(self):
        uid = next(iter(self.sources))
        constants.set_constants('Notes', {'DocumentAuthors': 'A & B_100% #1', 'ChineseFontFile': 'My_Font.otf'}, self.data)
        constants.set_version(uid, '3.0-beta', self.data)
        output = self.root / 'notes/ProjectConstants.tex'
        constants.export_constants(output, 'Notes', uid, self.data)
        self.assertIn(r'\renewcommand{\ProjectName}{Notes}', output.read_text())
        self.assertIn(r'\renewcommand{\DocumentAuthors}{A \& B\_100\% \#1}', output.read_text())
        self.assertIn('{3.0-beta}', output.read_text())
        self.assertIn(r'\detokenize{My_Font.otf}', output.read_text())
        stamp = output.stat().st_mtime_ns
        constants.export_constants(output, 'Notes', uid, self.data)
        self.assertEqual(stamp, output.stat().st_mtime_ns)
        constants.export_constants(output, self.other, data=self.data)
        self.assertIn(r'Research \& Design', output.read_text())
        self.assertNotIn('DocumentAuthors', output.read_text())
        self.assertNotIn('DocumentVersion', output.read_text())
        with self.assertRaises(ValueError):
            constants.export_constants(output, self.other, uid, self.data)
        with closing(catalog.connect(self.data)) as db:
            records = [json.loads(r[0]) for r in db.execute(
                "SELECT record FROM changelog WHERE table_name='notes_fixture_files' AND action='INSERT'")]
            self.assertEqual(records[-1]['document_version'], '3.0-beta')
            project_records = [json.loads(r[0]) for r in db.execute(
                "SELECT record FROM changelog WHERE table_name='projects' AND action='INSERT'")]
            self.assertEqual(json.loads(project_records[-1]['constants_json'])['DocumentAuthors'], 'A & B_100% #1')

    def test_invalid_defaults_and_versions_are_rejected(self):
        for value in ([], {'ProjectName': 'Wrong'}, {'DocumentVersion': '9'}, {'Unknown': 'x'}, {'DocumentAuthors': 2},
                      {'ChineseFontFile': '%bad.otf'}):
            with self.assertRaises(ValueError):
                constants.set_constants('Notes', value, self.data)
        for value in ('', ' ', 2, 'a\nb'):
            with self.assertRaises(ValueError):
                constants.set_version(next(iter(self.sources)), value, self.data)
        with closing(catalog.connect(self.data)) as db:
            row = project_templates.project_record(db, 'Notes')
            for value in ('[]', '{"DocumentVersion":"9"}', '{"DocumentAuthors":2}',
                          '{"DocumentAuthors":"A","DocumentAuthors":"B"}'):
                with self.assertRaises(sqlite3.IntegrityError), db:
                    row['constants_json'] = value
                    project_templates.replace_project(db, row)


    @unittest.skipUnless(shutil.which('lualatex') and shutil.which('pdftotext'), 'TeX and Poppler required')
    def test_real_tex_uses_database_identity_and_version(self):
        for uid, version in self.sources.items():
            record = catalog.find_source(uid, self.data)
            work = self.root / uid
            work.mkdir()
            shutil.copy2(self.data / '.org/Constants.tex', work / 'Constants.tex')
            project_templates.stage_class(work / 'Document.cls', record['project_id'], self.data)
            constants.export_constants(work / 'ProjectConstants.tex', record['project_id'], uid, self.data)
            templates.export_macros(work / 'macros.sty', record['project_id'], self.data)
            result = subprocess.run(['lualatex', '-interaction=nonstopmode', '-halt-on-error',
                                     str(self.data / record['source_path'])], cwd=work,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout[-3000:])
            text = subprocess.check_output(['pdftotext', str(work / f'{uid}.pdf'), '-'], text=True)
            expected_name = 'Notes' if version == '2.1-beta' else 'Research & Design'
            self.assertIn(expected_name, text)
            self.assertIn(version, text)
            self.assertIn('A nested title', text)


if __name__ == '__main__':
    unittest.main()
