"""manim_modules kind rules, scene module selection, and immortality.py export."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import manim_modules as mm

STYLE = '00000000-0000-0000-0000-000000000001'
STYLE2 = '00000000-0000-0000-0000-000000000002'
OBJ = '00000000-0000-0000-0000-000000000003'
SEG = '00000000-0000-0000-0000-000000000004'
OTHER = '00000000-0000-0000-0000-000000000005'


def schema_ddl(table):
    """Final DDL for one table (with its indexes and triggers) from Data/db/schema.sql."""
    full = sqlite3.connect(':memory:')
    full.executescript((catalog.DATA / 'db/schema.sql').read_text())
    rows = full.execute("SELECT sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL "
                        "ORDER BY type='table' DESC, type='index' DESC", (table,)).fetchall()
    full.close()
    return [r[0] for r in rows]


class ManimModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = Path(self.temp.name)
        (self.data / 'db').mkdir()
        self.db = sqlite3.connect(self.data / 'db/content.db')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(catalog.registry_sql())
        for statement in schema_ddl('manim_modules'):
            self.db.execute(statement)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def add(self, key, kind, entry, deps=(), body=None):
        self.db.execute('INSERT INTO manim_modules(module_id,kind,name,entrypoint,body,dependency_ids) '
                        'VALUES(?,?,?,?,?,?)',
                        (key, kind, entry, entry, body or f'class {entry}:\n    pass\n', json.dumps(list(deps))))
        self.db.commit()

    def graph(self):
        self.add(STYLE, 'style', 'Dark', body='config.background_color = "#000000"\n\nclass Dark:\n    INK = WHITE\n')
        self.add(OBJ, 'object', 'Tri', [STYLE])
        self.add(SEG, 'segment', 'chase', [OBJ], body='def chase(scene, t):\n    pass\n')

    def test_kind_rules_and_protections(self):
        self.graph()
        self.add(STYLE2, 'style', 'Light')
        bad = [(OTHER, 'scene', 'X', []), (OTHER, 'style', 'X', [STYLE]), (OTHER, 'object', 'X', [SEG]),
               (OTHER, 'object', 'X', [OTHER]), (OTHER, 'object', 'X', [STYLE, STYLE]),
               (OTHER, 'object', '9X', []), (OTHER, 'object', 'X-Y', []), (OTHER, 'object', 'Tri', [])]
        for args in bad:
            with self.assertRaises(sqlite3.IntegrityError, msg=args):
                self.add(*args)
        self.add(OTHER, 'segment', 'any_kind_2', [STYLE, OBJ, SEG])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM manim_modules WHERE module_id=?', (STYLE,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE manim_modules SET name='x'")
        kinds = [r[0] for r in self.db.execute("SELECT json_extract(record,'$.kind') FROM changelog "
                                               "WHERE table_name='manim_modules' ORDER BY rowid")]
        self.assertEqual(kinds, ['style', 'object', 'segment', 'style', 'segment'])

    def test_scene_export_selects_closure_in_order(self):
        self.graph()
        self.add(STYLE2, 'style', 'Light')
        out = self.data / 'immortality.py'
        self.assertTrue(mm.export_scene(out, '# modules: chase\nfrom immortality import *\n', self.data))
        text = out.read_text()
        self.assertTrue(text.index('class Dark') < text.index('class Tri') < text.index('def chase'))
        self.assertNotIn('Light', text)
        self.assertFalse(mm.export_scene(out, '# modules: chase\n', self.data))
        self.assertTrue(mm.export_scene(out, '# modules:\n', self.data))
        self.assertNotIn('class', out.read_text())
        for scene, message in [('# modules: chase Light\n', 'only one Manim style'),
                               ('# modules: Nope\n', 'Unknown Manim module'),
                               ('from manim import *\n', 'no "# modules:" line'),
                               ('# modules: a-b\n', 'Invalid module names')]:
            with self.assertRaisesRegex(ValueError, message):
                mm.export_scene(out, scene, self.data)

    def test_export_checks_entrypoint_definition(self):
        self.add(OBJ, 'object', 'Tri', body='class Other:\n    pass\n')
        with self.assertRaisesRegex(ValueError, 'must define Tri'):
            mm.export_scene(self.data / 'immortality.py', '# modules: Tri\n', self.data)

    def test_replace_preserves_ids_and_dependents(self):
        self.graph()
        self.db.execute('BEGIN IMMEDIATE')
        count = mm.replace_module(self.db, 'Dark', body='class Dark:\n    INK = RED\n')
        self.db.commit()
        self.assertEqual(count, 3)
        rows = {r['entrypoint']: dict(r) for r in self.db.execute('SELECT * FROM manim_modules')}
        self.assertEqual(rows['Dark']['module_id'], STYLE)
        self.assertIn('RED', rows['Dark']['body'])
        self.assertEqual(json.loads(rows['chase']['dependency_ids']), [OBJ])
        with self.assertRaisesRegex(ValueError, 'must define Dark'):
            mm.replace_module(self.db, 'Dark', body='x = 1\n')

    def test_build_record_and_stale_reasons(self):
        self.graph()
        scene = '# modules: chase\nfrom immortality import *\n'
        record = mm.build_record(scene, *mm.scene_modules(scene, self.data), 'h')
        self.assertEqual(set(record['modules']), {STYLE, OBJ, SEG})
        self.assertEqual(mm.stale_reasons(record, scene, self.data), [])
        self.assertEqual(mm.stale_reasons(None, scene, self.data), ['untracked (no build record)'])
        self.db.execute('BEGIN IMMEDIATE')
        mm.replace_module(self.db, 'Tri', body='class Tri:\n    WIDTH = 2\n')
        self.db.commit()
        self.assertEqual(mm.stale_reasons(record, scene, self.data), ['Tri changed'])
        edited = scene.replace('chase', 'Tri')
        self.assertEqual(mm.stale_reasons(record, edited, self.data),
                         ['scene source changed', 'Tri changed', 'chase no longer used'])
        gone = dict(record, modules=dict(record['modules'], **{OTHER: 'x'}))
        self.assertIn(f'module {OTHER} deleted', mm.stale_reasons(gone, scene, self.data))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg not installed')
    def test_record_round_trips_through_mov_metadata(self):
        plain, tagged = self.data / 'plain.mov', self.data / 'tagged.mov'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=64x64:d=0.2',
                        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(plain)], check=True)
        self.assertIsNone(mm.read_record(plain))
        record = {'scene': 'a' * 64, 'quality': 'l', 'modules': {OBJ: 'b' * 64}}
        mm.tag_video(plain, record, tagged)
        self.assertEqual(mm.read_record(tagged), record)


if __name__ == '__main__':
    unittest.main()
