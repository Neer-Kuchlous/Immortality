"""LaTeX and watcher integration checks in a disposable copy of the project."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import catalog
import templates
import project_templates


@unittest.skipUnless(all(shutil.which(t) for t in ('latexmk','lualatex','pdftotext')), 'TeX and Poppler required')
class TemplateIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.data=self.root/'Data'
        for name in ('db','tex'):
            (self.data/name).mkdir(parents=True,exist_ok=True)
        self.workspace=self.root/'Workspace'; self.workspace.mkdir()
        for name in ('scripts','template','.org'):
            shutil.copytree(catalog.DATA/name,self.data/name,ignore=shutil.ignore_patterns('__pycache__','tests'))
        with closing(catalog.connect(readonly=True)) as original, closing(sqlite3.connect(self.data/'db/content.db')) as copied:
            original.backup(copied)
        self.env=os.environ.copy()
        self.env['TEXINPUTS']=os.pathsep.join([str(self.data/'.org'),str(self.data/'template'/'cls'),''])
        self.worker=False
        self.worker_projects=set()

    def tearDown(self):
        if self.worker:
            self.worker_projects.add('Notes')
        for project in self.worker_projects:
            subprocess.run([sys.executable,str(self.data/'scripts/draft.py'),'--project',project,'--stop'],capture_output=True,timeout=15)
        self.temp.cleanup()

    def compile(self,name,source):
        work=self.root/name; work.mkdir()
        (work/'test.tex').write_text(source)
        templates.export_macros(work/'macros.sty','Notes',self.data)
        project_templates.stage_class(work/'Document.cls','Notes',self.data)
        result=subprocess.run(['lualatex','-interaction=nonstopmode','-halt-on-error','test.tex'],cwd=work,env=self.env,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout[-6000:])
        return (work/'test.log').read_text()

    def test_class_independence_and_shared_values(self):
        self.compile('class-only',r'''\documentclass{Document}
\begin{document}\section{Independent class}No macro package is required.\end{document}
''')
        log=self.compile('shared-values',r'''\input{Constants.tex}
\documentclass{Document}
\usepackage{macros}
\renewcommand{\DocumentAuthors}{Override Author}
\renewcommand{\ProjectName}{Override Project}
\renewcommand{\DocumentVersion}{2.0}
\initdocument{Test}
\input{Constants.tex}
\typeout{TEST-AUTHORS:\documentauthors}
\typeout{TEST-PROJECT:\projectname}
\begin{document}\DocTitle
\knowledge{Test}{The shared values are available to custom macros.}
\end{document}
''')
        self.assertIn('TEST-AUTHORS:Override Author',log)
        self.assertIn('TEST-PROJECT:Override Project',log)

    @unittest.skipUnless(shutil.which('asy') and shutil.which('pdflatex'), 'Asymptote required')
    def test_generated_content_and_diagram_packages(self):
        # Run the real durable pipeline without maintained .sty files, including
        # a figure requested from inside a database body and a multiline comment.
        self.assertFalse((self.data/'template/Content.sty').exists())
        self.assertFalse((self.data/'template/Diagram.sty').exists())
        problem, solution, diagram = [str(uuid.uuid4()) for _ in range(3)]
        with closing(catalog.connect(self.data)) as db, db:
            db.execute('INSERT INTO diagrams(diagram_id,name,body) VALUES(?,?,?)',
                       (diagram,'Fixture','draw((0,0)--(1,1));'))
            body = 'BeforeComment% preserved newline\nAfterComment\n\\diagram{' + diagram + '}'
            db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)',
                       (problem,'Package & check','problem',body))
            db.execute('INSERT INTO solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)',
                       (solution,problem,'Solution','SolutionMarker'))
        source = self.data/'tex/interface-check.tex'
        source.write_text(r'''\input{Constants.tex}
\documentclass{Document}
\usepackage{macros}
\usepackage{Content}
\usepackage{Diagram}
\begin{document}
\nugget{PROBLEM}
\solutionentry{SOLUTION}
\end{document}
'''.replace('PROBLEM',problem).replace('SOLUTION',solution))
        result = subprocess.run([sys.executable,str(self.data/'scripts/compile.py'),str(source),'--project','Notes'],
                                capture_output=True,text=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        pdf = self.data/'pdf/interface-check.pdf'
        text = subprocess.run(['pdftotext',str(pdf),'-'],capture_output=True,text=True,check=True).stdout
        for marker in ('Package & check','BeforeComment','AfterComment','SolutionMarker'):
            self.assertIn(marker,text)
        self.assertNotIn('Diagram pending',text)
        self.assertTrue((self.data/'.cache'/'diagrams'/diagram/'diagram.pdf').exists())

    def wait_for(self,condition):
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            if condition(): return
            time.sleep(.2)
        console=self.workspace/'.logs/console.log'
        self.fail('Watcher did not rebuild: '+(console.read_text()[-5000:] if console.exists() else 'no log'))

    def pdf_contains(self,value):
        path=self.workspace/'Draft.pdf'
        if not path.exists(): return False
        result=subprocess.run(['pdftotext',str(path),'-'],capture_output=True,text=True)
        return value in result.stdout

    def test_project_workspaces_and_registered_class_routing(self):
        command=[sys.executable,str(self.data/'scripts/draft.py'),'--project','Projects']
        missing=subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertNotEqual(missing.returncode,0)
        with self.assertRaises(ValueError): project_templates.workspace_record('Projects',self.data)
        created=subprocess.run(command+['--create'],capture_output=True,text=True,timeout=15)
        self.assertEqual(created.returncode,0,created.stderr)
        other=project_templates.workspace_record('Projects',self.data)['path']
        template=str(uuid.uuid4())
        with closing(catalog.connect(self.data)) as db,db:
            original=db.execute("SELECT template_id FROM projects WHERE name='Notes'").fetchone()[0]
        cls=(self.data/'template'/'cls'/f'{original}.cls').read_text()
        (self.data/'template'/'cls'/f'{template}.cls').write_text(cls.replace(r'\endinput',r'\AtBeginDocument{OtherClassMarker}'+ '\n'+r'\endinput'))
        project_templates.set_template('Projects',template,self.data)
        source=r'''\input{Constants.tex}
\documentclass{Document}
\begin{document}RoutingMarker\end{document}
'''
        (other/'Draft.tex').write_text(source)
        (self.workspace/'Draft.tex').write_text(source)
        with closing(catalog.connect(self.data)) as db,db:
            project=db.execute("SELECT * FROM projects WHERE name='Projects'").fetchone()
            import json
            values=[field['default'] for field in json.loads(project['schema_json'])['fields']]
            uid=catalog.register(db,project,'','Routing',values)
        (self.data/'tex'/f'{uid}.tex').write_text(source)
        result=subprocess.run([sys.executable,str(self.data/'scripts/compile.py'),uid],capture_output=True,text=True,timeout=45)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        def pdf_text(path):
            if not path.exists(): return ''
            return subprocess.run(['pdftotext',str(path),'-'],capture_output=True,text=True).stdout
        self.assertIn('OtherClassMarker',pdf_text(self.data/'pdf'/f'{uid}.pdf'))
        for project in ('Notes','Projects'):
            self.worker_projects.add(project)
            result=subprocess.run([sys.executable,str(self.data/'scripts/draft.py'),'--project',project,'--watch'],capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
        self.wait_for(lambda:self.pdf_contains('RoutingMarker') and 'OtherClassMarker' in pdf_text(other/'Draft.pdf'))
        self.assertFalse(self.pdf_contains('OtherClassMarker'))
        notes_pid=int((self.workspace/'.logs/latexmk.pid').read_text())
        other_pid=int((other/'.logs/latexmk.pid').read_text())
        self.assertNotEqual(notes_pid,other_pid)
        subprocess.run(command+['--stop'],capture_output=True,check=True,timeout=15)
        os.kill(notes_pid,0) # Stopping one project must leave the other watcher alive.

    def test_watcher_observes_database_and_constants(self):
        (self.workspace/'Draft.tex').write_text(r'''\input{Constants.tex}
\documentclass{Document}
\usepackage{macros}
\usepackage{Content}
\usepackage{Diagram}
\renewcommand{\DocumentName}{Watcher test}
\begin{document}\DocTitle\ename\par\ProjectName\par\AuthorEnglishName\end{document}
''')
        command=[sys.executable,str(self.data/'scripts/draft.py'),'--watch']
        self.worker=True
        result=subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.wait_for(lambda:self.pdf_contains('Watcher test'))
        dependencies=(self.workspace/'.logs/Draft.fls').read_text()
        for name in ('Document.cls','Content.sty','Diagram.sty'):
            self.assertIn(str(self.workspace/'.logs'/name),dependencies)
        again=subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertIn('already running',again.stdout)
        with closing(catalog.connect(self.data)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            key=db.execute("SELECT module_id FROM template_modules WHERE entrypoint='ename'").fetchone()[0]
            templates.replace_module(db,key,body=r'\newcommand{\ename}{WatcherChanged}'+'\n')
        self.wait_for(lambda:self.pdf_contains('WatcherChanged'))
        constants=self.data/'.org/Constants.tex'
        constants.write_text(constants.read_text().replace(r'\providecommand{\AuthorEnglishName}{Neer Kuchlous}',r'\providecommand{\AuthorEnglishName}{ConstantsChanged}'))
        self.wait_for(lambda:self.pdf_contains('ConstantsChanged'))
        import project_constants
        project_constants.set_constants('Notes', {'DocumentAuthors': 'ProjectAuthorsChanged'}, self.data)
        self.wait_for(lambda:self.pdf_contains('ProjectAuthorsChanged'))
        with closing(catalog.connect(self.data)) as db, db:
            row = project_templates.project_record(db, 'Notes')
            row['name'] = 'Renamed Notes'
            project_templates.replace_project(db, row)
        self.worker_projects.add(row['project_id'])
        self.worker = False
        self.wait_for(lambda:self.pdf_contains('Renamed Notes'))
        with closing(catalog.connect(self.data,readonly=True)) as db:
            key=db.execute("SELECT template_id FROM projects WHERE project_id=?", (row['project_id'],)).fetchone()[0]
        cls=self.data/'template'/'cls'/f'{key}.cls'
        cls.write_text(cls.read_text().replace(r'\endinput',r'\AtBeginDocument{ClassChanged}'+ '\n'+r'\endinput'))
        self.wait_for(lambda:self.pdf_contains('ClassChanged'))
        # Unchanged snapshots must not cause an endless rebuild loop.
        self.wait_for(lambda:'Watching for updated files' in (self.workspace/'.logs/console.log').read_text()[-300:])
        generated=[self.workspace/'.logs'/name for name in ('Document.cls','macros.sty','Content.sty','Diagram.sty','ProjectConstants.tex')]
        stamps=[path.stat().st_mtime_ns for path in generated]
        time.sleep(1.2)
        self.assertEqual(stamps,[path.stat().st_mtime_ns for path in generated])


if __name__=='__main__': unittest.main()
