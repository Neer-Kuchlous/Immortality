"""Schemas 35-36: the curriculum moves to Data/.org/buckets.json; the group curriculum view goes."""
from contextlib import closing
import importlib.util
import itertools
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, DATA / 'db/migrations' / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


to_json = load('curriculum_to_json', '035_curriculum_to_json.py')
drop_view = load('drop_group_curriculum_view', '036_drop_group_curriculum_view.py')


def uid(n):
    return f'00000000-0000-4000-8000-{n:012x}'


class CurriculumToJsonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(to_json.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.executemany('INSERT INTO curriculum_sections VALUES(?,?,?)', [(uid(1), 'Algebra', 1), (uid(2), 'Empty', 2)])
            db.executemany('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',
                           [(uid(10), uid(1), 'Inequalities', 2, 1), (uid(11), uid(1), 'Polynomials', 1, 1),
                            (uid(12), uid(1), 'Inequalities', 3, 1), (uid(13), uid(1), 'Roots', 1, 2)])
            db.executemany('INSERT INTO curriculum_details VALUES(?,?,?,?)',
                           [(uid(20), uid(10), 'AM-GM', 1), (uid(21), uid(10), 'Cauchy–Schwarz', 2)])
            tier = json.dumps([{'section_id': uid(1), 'topics': [{'topic_id': uid(10), 'detail_ids': [uid(21)]}]}])
            db.execute('INSERT INTO representative_groups(group_id,"primary") VALUES(?,?)', (uid(30), tier))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_file_holds_curriculum_in_order_and_tables_are_gone(self):
        report = to_json.migrate(self.data)
        self.assertEqual(report['rows_moved'], {'curriculum_details': 2, 'curriculum_topics': 4, 'curriculum_sections': 2})
        buckets = json.loads((self.data / '.org/buckets.json').read_text())
        algebra = buckets['sections'][0]
        self.assertEqual([s['section'] for s in buckets['sections']], ['Algebra', 'Empty'])
        self.assertEqual([(t['topic'], t['level']) for t in algebra['topics']],
                         [('Polynomials', 1), ('Roots', 1), ('Inequalities', 2), ('Inequalities', 3)])
        self.assertEqual(algebra['topics'][2]['details'], [{'detail_id': uid(20), 'detail': 'AM-GM'},
                                                           {'detail_id': uid(21), 'detail': 'Cauchy–Schwarz'}])
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(to_json.schema_signature(db), to_json.schema_signature(fresh))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'curriculum%'").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM changelog WHERE table_name LIKE 'curriculum%' "
                                        "AND action='DELETE'").fetchone()[0], 8)
            self.assertEqual(db.execute('SELECT count(*) FROM representative_group_curriculum').fetchone()[0], 1)
        with self.db() as db:
            # Unknown IDs are accepted (no ID check for now); malformed tiers still are not.
            db.execute('INSERT INTO representative_groups(group_id,"primary") VALUES(?,?)',
                       (uid(31), json.dumps([{'section_id': uid(99), 'topics': [{'topic_id': uid(98), 'detail_ids': []}]}])))
            for value in ('[null]', '[{}]', '[{"section_id":"a"}]', '[{"section_id":"a","topics":[{"topic_id":"b"}]}]',
                          '[{"section_id":"a","topics":[{"topic_id":"b","detail_ids":[{}]}]}]'):
                with self.subTest(value=value), self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO representative_groups(group_id,"secondary") VALUES(?,?)', (uid(32), value))
        self.assertTrue(to_json.migrate(self.data)['already_migrated'])
        # Schema 36 drops the now-unused view; groups are untouched.
        drop_view.migrate(self.data)
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            fresh.executescript(self.schema.read_text())
            self.assertEqual(drop_view.schema_signature(db), drop_view.schema_signature(fresh))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='representative_group_curriculum'").fetchone())
            self.assertEqual(db.execute('SELECT group_id FROM representative_groups').fetchall(), [(uid(30),)])
        self.assertTrue(drop_view.migrate(self.data)['already_migrated'])

    def test_failure_rolls_back_and_leaves_no_file(self):
        before = self.schema.read_text()
        counter = itertools.count()
        with patch.object(to_json, 'fingerprint', side_effect=lambda db, table: (next(counter), '')):
            with self.assertRaisesRegex(RuntimeError, 'Rows changed'):
                to_json.migrate(self.data)
        self.assertEqual(self.schema.read_text(), before)
        self.assertFalse((self.data / '.org/buckets.json').exists())
        with self.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM curriculum_details').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
