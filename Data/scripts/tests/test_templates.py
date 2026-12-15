"""Template graph enforcement, atomic edits, and deterministic package generation."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import templates

A='00000000-0000-0000-0000-000000000001'
B='00000000-0000-0000-0000-000000000002'
C='00000000-0000-0000-0000-000000000003'
D='00000000-0000-0000-0000-000000000004'


def schema_ddl(table):
    """Final DDL for one table (with its indexes and triggers) from Data/db/schema.sql."""
    full = sqlite3.connect(':memory:')
    full.executescript((catalog.DATA / 'db/schema.sql').read_text())
    rows = full.execute("SELECT sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL "
                        "ORDER BY type='table' DESC, type='index' DESC", (table,)).fetchall()
    full.close()
    return [r[0] for r in rows]


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.data=Path(self.temp.name)
        (self.data/'db').mkdir()
        self.db=sqlite3.connect(self.data/'db/content.db')
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(catalog.registry_sql())
        for statement in schema_ddl('template_modules'):
            self.db.execute(statement)

    def tearDown(self):
        self.db.close(); self.temp.cleanup()

    def add(self,key,entry,deps=(),body=None):
        self.db.execute('INSERT INTO template_modules VALUES(?,?,?,?,?)',
                        (key,entry,entry,body or '\\newcommand{\\'+entry+'}{value}\n',json.dumps(deps)))

    def test_database_rejects_invalid_dependencies_and_dangerous_writes(self):
        self.add(A,'Alpha')
        self.add(B,'Beta',[A])
        for deps in ([D],[A,A],[C],[None],[123]):
            with self.assertRaises(sqlite3.IntegrityError): self.add(C,'Gamma',deps)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('INSERT INTO template_modules VALUES(?,?,?,?,?)',(C,'Gamma','Gamma','body','{"id":1}'))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('INSERT INTO template_modules VALUES(?,?,?,?,?)',(C,'Gamma','Gamma','body','invalid'))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM template_modules WHERE module_id=?',(A,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE template_modules SET dependency_ids='[]'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('INSERT OR REPLACE INTO template_modules SELECT * FROM template_modules LIMIT 1')
        with self.assertRaises(sqlite3.IntegrityError): self.add(C,'Alpha')
        with self.assertRaises(sqlite3.IntegrityError): self.db.execute('DELETE FROM changelog')

    def test_shared_dependencies_once_and_deterministic(self):
        self.add(A,'Alpha'); self.add(B,'Beta',[A]); self.add(C,'Gamma',[A]); self.add(D,'Delta',[C,B])
        rows=list(self.db.execute('SELECT * FROM template_modules'))
        ordered=templates.ordered_modules(rows,[D])
        ids=[r['module_id'] for r in ordered]
        self.assertEqual(len(ids),4)
        self.assertLess(ids.index(A),ids.index(B)); self.assertLess(ids.index(A),ids.index(C))
        self.assertLess(ids.index(B),ids.index(D)); self.assertLess(ids.index(C),ids.index(D))
        self.assertEqual(templates.render(rows),templates.render(reversed(rows)))
        self.assertEqual(templates.render(rows).count('\\newcommand{\\Alpha}'),1)
        E='00000000-0000-0000-0000-000000000005'
        self.add(E,'Unused')
        # A project style selects Gamma; its dependency Alpha follows automatically.
        style='00000000-0000-0000-0000-0000000000aa'
        self.db.execute('ALTER TABLE projects ADD COLUMN style_id TEXT')
        self.db.execute('INSERT INTO projects(project_id,name,table_name,schema_json,style_id) VALUES(?,?,?,?,?)',
                        ('p','Fixture','fixture_files',json.dumps(catalog.field_schema([])),style))
        self.db.commit()
        (self.data/'template/sty').mkdir(parents=True)
        (self.data/f'template/sty/{style}.sty').write_text('% modules: Gamma\n\\newcommand{\\StyleExtra}{x}\n')
        output=self.data/'macros.sty'
        self.assertTrue(templates.export_macros(output,'Fixture',self.data))
        text=output.read_text()
        self.assertIn('\\newcommand{\\Gamma}',text); self.assertIn('\\newcommand{\\Alpha}',text)
        for absent in ('Beta','Delta','Unused'):
            self.assertNotIn('\\newcommand{\\'+absent+'}',text)
        self.assertLess(text.index('\\newcommand{\\Gamma}'),text.index('\\StyleExtra'))
        stamp=output.stat().st_mtime_ns
        self.assertFalse(templates.export_macros(output,'Fixture',self.data))
        self.assertEqual(output.stat().st_mtime_ns,stamp)
        (self.data/f'template/sty/{style}.sty').write_text('% modules: Gamma Missing\n')
        with self.assertRaisesRegex(ValueError,'unknown modules: Missing'):
            templates.export_macros(output,'Fixture',self.data)
        with self.assertRaisesRegex(ValueError,'modules:'):
            templates.parse_style('no module line')

    def test_export_rejects_cycles_missing_references_and_duplicate_dependencies(self):
        self.add(A,'Alpha'); self.add(B,'Beta',[A]); self.db.commit()
        rows=[dict(r) for r in self.db.execute('SELECT * FROM template_modules')]
        rows[0]['dependency_ids']=json.dumps([B])
        with self.assertRaisesRegex(ValueError,'cycle'): templates.render(rows)
        rows[0]['dependency_ids']=json.dumps([C])
        with self.assertRaisesRegex(ValueError,'Missing'): templates.render(rows)
        rows[0]['dependency_ids']=json.dumps([B,B])
        with self.assertRaisesRegex(ValueError,'duplicate'): templates.render(rows)

    def test_replace_preserves_ids_dependents_history_and_rolls_back_on_cycle(self):
        self.add(A,'Alpha'); self.add(B,'Beta',[A]); self.add(C,'Gamma',[B]); self.db.commit()
        before=list(self.db.execute('SELECT * FROM template_modules'))
        with self.assertRaisesRegex(ValueError,'cycle'):
            with self.db: templates.replace_module(self.db,A,dependencies=[C])
        self.assertEqual([tuple(r) for r in before],[tuple(r) for r in self.db.execute('SELECT * FROM template_modules')])
        with self.db:
            self.assertEqual(templates.replace_module(self.db,A,body='\\newcommand{\\Alpha}{changed}\n'),3)
        rows=list(self.db.execute('SELECT * FROM template_modules'))
        self.assertEqual({r['module_id'] for r in rows},{A,B,C})
        self.assertIn('changed',next(r['body'] for r in rows if r['module_id']==A))
        self.assertEqual(self.db.execute('SELECT count(*) FROM changelog').fetchone()[0],9)
        self.assertEqual(json.loads(self.db.execute("SELECT record FROM changelog WHERE action='DELETE' AND json_extract(record,'$.module_id')=?",(A,)).fetchone()[0])['body'],before[0]['body'])


if __name__=='__main__': unittest.main()
