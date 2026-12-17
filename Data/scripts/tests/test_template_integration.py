"""LaTeX integration checks in a disposable copy of the project."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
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
        for name in ('scripts','template','.org'):
            shutil.copytree(catalog.DATA/name,self.data/name,ignore=shutil.ignore_patterns('__pycache__','tests'))
        with closing(catalog.connect(readonly=True)) as original, closing(sqlite3.connect(self.data/'db/content.db')) as copied:
            original.backup(copied)
        self.env=os.environ.copy()
        self.env['TEXINPUTS']=os.pathsep.join([str(self.data/'.org'),str(self.data/'template'/'cls'),''])

    def tearDown(self):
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

    def test_registered_class_routing(self):
        # Each registered document compiles with its own project's class.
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
        texts={}
        for name in ('Projects','Notes'):
            with closing(catalog.connect(self.data)) as db,db:
                project=db.execute("SELECT * FROM projects WHERE name=?",(name,)).fetchone()
                uid=catalog.register(db,project,'','Routing')
            (self.data/'tex'/f'{uid}.tex').write_text(source)
            result=subprocess.run([sys.executable,str(self.data/'scripts/compile.py'),uid],capture_output=True,text=True,timeout=45)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            texts[name]=subprocess.run(['pdftotext',str(self.data/'pdf'/f'{uid}.pdf'),'-'],capture_output=True,text=True).stdout
        self.assertIn('OtherClassMarker',texts['Projects'])
        self.assertIn('RoutingMarker',texts['Notes'])
        self.assertNotIn('OtherClassMarker',texts['Notes'])


if __name__=='__main__': unittest.main()
