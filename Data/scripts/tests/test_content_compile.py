"""The real compiler renders ordinary and raw content through \\nugget and \\solutionentry."""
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

TOOLS = ('latexmk', 'lualatex', 'pdftotext')


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS), 'TeX tools required')
class ContentCompileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        schema = (catalog.DATA / 'db/schema.sql').read_text()
        (self.data / 'db/schema.sql').write_text(schema)
        with closing(sqlite3.connect(self.data / 'db/content.db')) as db:
            db.executescript(schema)

    def test_ordinary_and_raw_rows_render(self):
        shutil.copytree(catalog.DATA / '.org', self.data / '.org')
        shutil.copytree(catalog.DATA / 'scripts', self.data / 'scripts',
                        ignore=shutil.ignore_patterns('tests', '__pycache__', 'temp', 'prompts'))
        for folder in ('tex', 'template/cls', 'template/sty'):
            (self.data / folder).mkdir(parents=True)
        ids = [str(uuid.uuid4()) for _ in range(7)]
        template, project, style, nugget, solution, raw, raw_solution = ids
        schema = catalog.field_schema([])
        with closing(catalog.connect(self.data)) as db, db:
            catalog.execute_script(db, catalog.project_sql('fixture_files', schema))
            db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,template_id,style_id) '
                       'VALUES(?,?,?,?,?,?)', (project, 'Notes', 'fixture_files', json.dumps(schema), template, style))
            db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)', (nugget, 'N', 'problem', 'NormalProblemMarker'))
            db.execute('INSERT INTO solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (solution, nugget, 'S', 'NormalSolutionMarker'))
            db.execute('INSERT INTO raw_problems(nugget_id,name,type,body) VALUES(?,?,?,?)', (raw, 'R', 'problem', 'RawProblemMarker'))
            db.execute('INSERT INTO raw_solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (raw_solution, raw, 'RS', 'RawSolutionMarker'))
        (self.data / 'template/cls' / f'{template}.cls').write_text(
            '\\ProvidesClass{Document}\\LoadClass{article}\\newcommand{\\problem}[2]{\\par #2\\par}')
        (self.data / 'template/sty' / f'{style}.sty').write_text('% modules:\n')
        (self.data / 'tex/check.tex').write_text(
            '\\documentclass{Document}\\usepackage{Content}\\begin{document}'
            + ''.join(f'\\nugget{{{k}}}' for k in (nugget, raw))
            + ''.join(f'\\solutionentry{{{k}}}' for k in (solution, raw_solution)) + '\\end{document}')
        result = subprocess.run([sys.executable, str(self.data / 'scripts/compile.py'), 'tex/check.tex', '--project', 'Notes'],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = subprocess.check_output(['pdftotext', str(self.data / 'pdf/check.pdf'), '-'], text=True)
        for marker in ('NormalProblemMarker', 'RawProblemMarker', 'NormalSolutionMarker', 'RawSolutionMarker'):
            self.assertIn(marker, text)


if __name__ == '__main__':
    unittest.main()
