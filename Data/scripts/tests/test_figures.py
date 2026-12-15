"""PNG storage, metadata-only audit, cache and actual compiler checks."""
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import figures

try:
    from PIL import Image
except ImportError:
    Image = None



def fixture(data):
    (data / 'db').mkdir(parents=True)
    schema = (catalog.DATA / 'db/schema.sql').read_text()
    (data / 'db/schema.sql').write_text(schema)
    with closing(sqlite3.connect(data / 'db/content.db')) as db:
        db.executescript(schema)




@unittest.skipIf(Image is None, 'Pillow required for PNG import')
class FigureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / 'Data'
        fixture(self.data)
        self.png = self.root / 'sample.png'
        Image.new('RGBA', (64, 32), (40, 100, 220, 150)).save(self.png)
        self.work = self.root / 'work'
        self.work.mkdir()
        self.requests = self.work / 'test.figures'

    def tearDown(self):
        self.temp.cleanup()

    def add(self, **kwargs):
        return figures.import_png(self.png, data=self.data, **kwargs)

    def test_import_dedup_and_metadata_only_history(self):
        key = self.add(name='Original')
        self.assertEqual(key, self.add(name='Do not rename'))
        with closing(catalog.connect(self.data)) as db, db:
            row = db.execute('SELECT * FROM figures').fetchone()
            self.assertEqual(row['name'], 'Original')
            self.assertEqual(row['png_data'], self.png.read_bytes())
            self.assertEqual((row['width_px'], row['height_px']), (64, 32))
            for sql in ['UPDATE figures SET name="Changed"',
                        'INSERT OR REPLACE INTO figures SELECT * FROM figures']:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            db.execute('DELETE FROM figures')
            history = db.execute("SELECT record FROM changelog WHERE table_name='figures'").fetchall()
            self.assertEqual(len(history), 2)
            for record, in history:
                self.assertEqual(set(json.loads(record)), {'figure_id', 'name', 'sha256', 'width_px', 'height_px'})
                self.assertLess(len(record), 350)

    def test_links_constraints_and_import_atomicity(self):
        nugget, solution = str(uuid.uuid4()), str(uuid.uuid4())
        with closing(catalog.connect(self.data)) as db, db:
            db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)', (nugget, 'Problem', 'problem', 'Body'))
            db.execute('INSERT INTO solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (solution, nugget, 'Solution', 'Body'))
        key = self.add(nugget_ids=[nugget], solution_ids=[solution])
        self.assertEqual(key, self.add(nugget_ids=[nugget, nugget], solution_ids=[solution]))
        with closing(catalog.connect(self.data)) as db, db:
            self.assertEqual(db.execute('SELECT figure_ids FROM nuggets').fetchone()[0], f'["{key}"]')
            self.assertEqual(db.execute('SELECT figure_ids FROM solutions').fetchone()[0], f'["{key}"]')
            # The nugget was rebuilt around its solution, keeping it intact.
            self.assertEqual(db.execute('SELECT problem_id FROM solutions').fetchone()[0], nugget)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'still listed'):
                db.execute('DELETE FROM figures WHERE figure_id=?', (key,))
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'existing figures'):
                db.execute('INSERT INTO nuggets(nugget_id,name,type,body,figure_ids) VALUES(?,?,?,?,?)',
                           (str(uuid.uuid4()), 'N', 'idea', '', f'["{uuid.uuid4()}"]'))
            db.execute('DELETE FROM solutions WHERE solution_id=?', (solution,))
            db.execute('DELETE FROM nuggets WHERE nugget_id=?', (nugget,))
            db.execute('DELETE FROM figures WHERE figure_id=?', (key,))
        Image.new('RGB', (10, 10)).save(self.png)
        with self.assertRaisesRegex(ValueError, 'No nugget'):
            self.add(nugget_ids=[str(uuid.uuid4())])
        with closing(catalog.connect(self.data)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM figures').fetchone()[0], 0)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_reject_non_png_and_truncated_png(self):
        Image.new('RGB', (10, 10)).save(self.png, format='JPEG')
        with self.assertRaises(ValueError):
            self.add()
        self.png.write_bytes(b'\x89PNG\r\n\x1a\n' + b'broken')
        with self.assertRaises(ValueError):
            self.add()

    def test_requested_only_cache_repair_and_hash_validation(self):
        key = self.add()
        Image.new('RGB', (8, 8)).save(self.png)
        unused = self.add()
        self.requests.write_text(key + '\n' + key + '\n')
        first = figures.prepare(self.requests, self.work, self.data)
        cache = self.data / '.cache/figures' / f'{key}.png'
        stamp = cache.stat().st_mtime_ns
        self.assertFalse(cache.with_name(f'{unused}.png').exists())
        self.assertEqual(first, figures.prepare(self.requests, self.work, self.data))
        self.assertEqual(stamp, cache.stat().st_mtime_ns)
        cache.write_bytes(b'corrupt')
        figures.prepare(self.requests, self.work, self.data)
        self.assertEqual(hashlib.sha256(cache.read_bytes()).hexdigest(), first[key])
        with closing(catalog.connect(self.data)) as db, db:
            row = list(db.execute('SELECT * FROM figures WHERE figure_id=?', (key,)).fetchone())
            db.execute('DELETE FROM figures WHERE figure_id=?', (key,))
            row[3] = '0' * 64
            db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)', row)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            figures.prepare(self.requests, self.work, self.data)
        for value in ('../../escape', str(uuid.uuid4())):
            self.requests.write_text(value)
            with self.assertRaises(ValueError):
                figures.prepare(self.requests, self.work, self.data)


    @unittest.skipUnless(all(shutil.which(tool) for tool in ('latexmk', 'lualatex', 'pdfimages', 'pdftotext')), 'TeX and Poppler required')
    def test_durable_and_watched_draft_render_database_png(self):
        # Tiny fixture database, never a copy of the multi-GB live content database.
        key = self.add()
        shutil.copytree(catalog.DATA / '.org', self.data / '.org')
        for folder in ('tex', 'template/cls', 'template/sty'):
            (self.data / folder).mkdir(parents=True)
        shutil.copytree(catalog.DATA / 'scripts', self.data / 'scripts', ignore=shutil.ignore_patterns('tests', '__pycache__'))
        template, project, style = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        schema = catalog.field_schema([])
        with closing(catalog.connect(self.data)) as db, db:
            catalog.execute_script(db, catalog.project_sql('fixture_files', schema))
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) VALUES(?,?,?,?,?,?)', (project, 'Notes', 'fixture_files', json.dumps(schema), template, style))
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', (str(uuid.uuid4()), project, 'Workspace'))
        (self.data / 'template/cls' / f'{template}.cls').write_text(r'\ProvidesClass{Document}\LoadClass{article}')
        (self.data / 'template/sty' / f'{style}.sty').write_text('% modules:\n')
        source = r'\documentclass{Document}\usepackage{Figures}\begin{document}PNG test\par\figureasset[width=2cm]{' + key + r'}\end{document}'
        (self.data / 'tex/test.tex').write_text(source)
        command = [sys.executable, str(self.data / 'scripts/compile.py'), 'tex/test.tex', '--project', 'Notes']
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        pdf = self.data / 'pdf/test.pdf'
        self.assertIn('64    32', subprocess.check_output(['pdfimages', '-list', str(pdf)], text=True))
        self.assertNotIn('pending', subprocess.check_output(['pdftotext', str(pdf), '-'], text=True))
        # A missing figure must not replace a previously published PDF.
        original = pdf.read_bytes()
        (self.data / 'tex/test.tex').write_text(source.replace(key, str(uuid.uuid4())))
        self.assertNotEqual(subprocess.run(command, capture_output=True, timeout=60).returncode, 0)
        self.assertEqual(pdf.read_bytes(), original)
        workspace = self.root / 'Workspace'
        workspace.mkdir()
        (workspace / 'Draft.tex').write_text(source)
        draft = [sys.executable, str(self.data / 'scripts/draft.py')]
        try:
            subprocess.run(draft + ['--watch'], capture_output=True, check=True, timeout=15)
            def wait_for_image(payload):
                image = workspace / '.logs' / f'{key}.png'
                with Image.open(io.BytesIO(payload)) as source_image:
                    expected_size = tuple(map(str, source_image.size))
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if image.exists() and image.read_bytes() == payload and (workspace / 'Draft.pdf').exists():
                        text = subprocess.run(['pdftotext', str(workspace / 'Draft.pdf'), '-'], capture_output=True, text=True)
                        embedded = subprocess.run(['pdfimages', '-list', str(workspace / 'Draft.pdf')], capture_output=True, text=True)
                        sizes = [tuple(parts[3:5]) for line in embedded.stdout.splitlines()
                                 if len(parts := line.split()) >= 5 and parts[0].isdigit() and parts[2] == 'image']
                        if text.returncode == 0 and 'PNG test' in text.stdout and 'pending' not in text.stdout and expected_size in sizes:
                            return
                    time.sleep(0.3)
                self.fail((workspace / '.logs/console.log').read_text()[-7000:])
            wait_for_image(self.png.read_bytes())
            Image.new('RGB', (32, 64), 'red').save(self.png)
            payload = self.png.read_bytes()
            with closing(catalog.connect(self.data)) as db, db:
                db.execute('DELETE FROM figures WHERE figure_id=?', (key,))
                db.execute('INSERT INTO figures VALUES(?,?,?,?,?,?)', (key, 'Changed', payload, hashlib.sha256(payload).hexdigest(), 32, 64))
            wait_for_image(payload)
        finally:
            subprocess.run(draft + ['--stop'], capture_output=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
