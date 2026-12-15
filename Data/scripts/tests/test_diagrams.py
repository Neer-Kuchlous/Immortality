"""PDF cache tests; never modify the live content database."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import diagrams

D1 = '00000000-0000-0000-0000-000000000001'
D2 = '00000000-0000-0000-0000-000000000002'
C1 = '00000000-0000-0000-0000-000000000003'
C2 = '00000000-0000-0000-0000-000000000004'

class DiagramTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'db').mkdir()
        self.db = sqlite3.connect(self.root / 'db/content.db')
        self.db.executescript('''
            CREATE TABLE diagrams(diagram_id TEXT, body TEXT, component_ids TEXT);
            CREATE TABLE components(component_id TEXT, body TEXT, Macro TEXT, component_ids TEXT);
        ''')
        self.db.executemany('INSERT INTO diagrams VALUES(?,?,?)', [(D1,'outer();',f'["{C1}"]'),(D2,'draw(unitcircle);','[]')])
        self.db.executemany('INSERT INTO components VALUES(?,?,?,?)', [(C1,'void outer() {inner();}', 'outer',f'["{C2}"]'),(C2,'void inner() {}','inner','[]')])
        self.db.commit()
        self.requests = self.root / 'requests'
        self.requests.write_text(D1+'\n'+D2+'\n')
        self.calls = []

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def fake_render(self, command):
        self.calls.append(command)
        if command[0] == 'asy':
            Path(command[command.index('-o')+1]+'.pdf').write_bytes(b'%PDF-1.7\nfixture')

    def prepare(self):
        version = type('Result', (), {'stdout':'test tool version', 'stderr':''})()
        with patch.object(diagrams.subprocess, 'run', return_value=version):
            return diagrams.prepare(self.requests, self.root, self.fake_render, data=self.root)

    def test_reuse_and_transitive_component_invalidation(self):
        original = self.prepare()
        self.assertEqual(len(self.calls),2)
        self.calls.clear()
        self.assertEqual(self.prepare(), original)
        self.assertEqual(self.calls,[])
        # Only the dependent diagram should be regenerated after a nested component changes.
        self.db.execute('UPDATE components SET body=? WHERE component_id=?',('void inner() {draw(unitcircle);}',C2))
        self.db.commit()
        changed = self.prepare()
        self.assertNotEqual(changed[D1],original[D1])
        self.assertEqual(changed[D2],original[D2])
        self.assertEqual(len(self.calls),1)
        self.assertIn(D1, self.calls[0][-1])

    def test_missing_or_corrupt_cached_pdf_regenerates_only_that_figure(self):
        self.prepare()
        self.calls.clear()
        image = self.root / '.cache' / 'diagrams' / D1 / 'diagram.pdf'
        image.unlink()
        self.prepare()
        self.assertEqual(len(self.calls),1)
        self.assertIn(D1,self.calls[0][-1])
        self.calls.clear()
        image.write_bytes(b'corrupt')
        self.prepare()
        self.assertEqual(len(self.calls),1)

    def test_invalid_metadata_regenerates(self):
        self.prepare()
        self.calls.clear()
        (self.root / '.cache' / 'diagrams' / D1 / 'diagram.json').write_text('invalid json')
        self.prepare()
        self.assertEqual(len(self.calls),1)

    def test_render_failure_preserves_cached_image(self):
        self.prepare()
        image = self.root / '.cache' / 'diagrams' / D1 / 'diagram.pdf'
        original=image.read_bytes()
        self.db.execute('UPDATE diagrams SET body=? WHERE diagram_id=?',('changed',D1))
        self.db.commit()
        with patch.object(self,'fake_render',side_effect=RuntimeError('render failed')):
            with self.assertRaisesRegex(RuntimeError,'render failed'):
                self.prepare()
        self.assertEqual(image.read_bytes(),original)

    def test_dependency_order_and_cycle_detection(self):
        source=diagrams.diagram_source(self.db,D1)
        self.assertLess(source.index('void inner'),source.index('void outer'))
        self.db.execute('UPDATE components SET component_ids=? WHERE component_id=?',(f'["{C1}"]',C2))
        with self.assertRaisesRegex(ValueError,'cycle'):
            diagrams.diagram_source(self.db,D1)

    def test_only_component_macros_are_public(self):
        # Calling a helper defined by a (transitive) component is refused...
        self.db.execute('UPDATE components SET body=? WHERE component_id=?',('void helper() {}\nvoid inner() {helper();}',C2))
        self.db.execute('UPDATE diagrams SET body=? WHERE diagram_id=?',('outer(); helper();',D1))
        with self.assertRaisesRegex(ValueError,'private component helpers'):
            diagrams.diagram_source(self.db,D1)
        # ...unless the diagram defines that name itself.
        self.db.execute('UPDATE diagrams SET body=? WHERE diagram_id=?',('void helper() {}\nouter(); helper();',D1))
        diagrams.diagram_source(self.db,D1)
        self.db.execute('UPDATE components SET body=? WHERE component_id=?',('void other() {}',C2))
        with self.assertRaisesRegex(ValueError,'does not define its Macro'):
            diagrams.diagram_source(self.db,D1)

    def test_unknown_diagram_fails(self):
        with self.assertRaisesRegex(ValueError,'not found'):
            diagrams.diagram_source(self.db,'ffffffff-ffff-ffff-ffff-ffffffffffff')

if __name__=='__main__':
    unittest.main()
