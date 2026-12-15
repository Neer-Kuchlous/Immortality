"""Representative groups: references, classification shape, audit and immutability."""
import json
from pathlib import Path
import sqlite3
import unittest

DATA = Path(__file__).resolve().parents[2]


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class RepresentativeGroupTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript((DATA / 'db/schema.sql').read_text())
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='representative_groups'").fetchone():
            self.db.executescript((DATA / 'db/migrations/015_representative_groups.sql').read_text())
        # Curriculum labels live in Data/.org/buckets.json (schema 35); tiers are shape-checked only.
        self.db.execute('INSERT INTO nuggets(nugget_id,name,type,body) VALUES(?,?,?,?)', (uid(1), 'Representative', 'problem', 'Body'))
        self.db.execute('INSERT INTO solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (uid(2), uid(1), 'Solution', 'Body'))
        self.db.execute('INSERT INTO raw_problems(nugget_id,name,type,body) VALUES(?,?,?,?)', (uid(3), 'Competition', 'problem', 'Body'))
        for n in (4, 5):
            self.db.execute('INSERT INTO raw_solutions(solution_id,problem_id,name,body) VALUES(?,?,?,?)', (uid(n), uid(3), 'Solution', 'Body'))
        self.db.execute('INSERT INTO representative_groups(group_id,rep_sol_id) VALUES(?,?)', (uid(10), uid(2)))

    def test_defaults_overlapping_membership_and_multiple_approaches(self):
        self.db.execute('INSERT INTO representative_groups(group_id) VALUES(?)', (uid(11),))
        self.assertEqual(self.db.execute('SELECT rep_sol_id,"primary",secondary,tertiary FROM representative_groups WHERE group_id=?', (uid(11),)).fetchone(), (None, '[]', '[]', '[]'))
        for pair in ((10, 4), (10, 5), (11, 4)):
            self.db.execute('INSERT INTO representative_group_members VALUES(?,?)', tuple(map(uid, pair)))
        self.assertEqual(self.db.execute('SELECT count(*) FROM representative_group_members').fetchone()[0], 3)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(10).upper(), uid(4).upper()))

    def test_references_and_deletion_protection(self):
        invalid = [
            ('INSERT INTO representative_groups(group_id,rep_sol_id) VALUES(?,?)', (uid(11), uid(99))),
            ('INSERT INTO representative_groups(group_id,rep_sol_id) VALUES(?,?)', (uid(11), uid(4))),
            ('INSERT INTO representative_group_members VALUES(?,?)', (uid(10), uid(2))),
            ('INSERT INTO representative_group_members VALUES(?,?)', (uid(10), uid(99))),
            ('INSERT INTO representative_group_members VALUES(?,?)', (uid(99), uid(4))),
            ('DELETE FROM solutions WHERE solution_id=?', (uid(2),)),
        ]
        self.db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(10), uid(4)))
        invalid.append(('DELETE FROM raw_solutions WHERE solution_id=?', (uid(4),)))
        for sql, args in invalid:
            with self.subTest(sql=sql, args=args), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql, args)

    def test_nested_classification_in_every_tier(self):
        valid = [{'section_id': uid(100), 'topics': [{'topic_id': uid(101), 'detail_ids': [uid(102), uid(103)]}]}]
        invalid = ['not json', '{}', '[null]', '["section"]', '[{}]',
                   '[{"section_id":1,"topics":null}]',
                   '[{"section_id":1,"topics":[null]}]',
                   '[{"section_id":1,"topics":[{"topic_id":2}]}]',
                   '[{"section_id":1,"topics":[{"topic_id":2,"detail_ids":[{}]}]}]',
                   '[{"section_id":1,"topics":[{"topic_id":2,"detail_ids":[null]}]}]']
        for i, tier in enumerate(('primary', 'secondary', 'tertiary')):
            self.db.execute(f'INSERT INTO representative_groups(group_id,"{tier}") VALUES(?,?)', (uid(20+i), json.dumps(valid)))
            for value in invalid:
                with self.subTest(tier=tier, value=value), self.assertRaises(sqlite3.IntegrityError):
                    self.db.execute(f'INSERT INTO representative_groups(group_id,"{tier}") VALUES(?,?)', (uid(99), value))

    def test_updates_replacements_and_invalid_group_ids_rejected(self):
        self.db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(10), uid(4)))
        for table in ('representative_groups', 'representative_group_members'):
            for sql in (f'UPDATE {table} SET group_id=group_id', f'INSERT OR REPLACE INTO {table} SELECT * FROM {table}'):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    self.db.execute(sql)
        for key in (None, 'invalid', uid(255).upper()):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute('INSERT INTO representative_groups(group_id) VALUES(?)', (key,))

    def test_group_delete_cascades_members_and_audits_both(self):
        self.db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(10), uid(4)))
        self.db.execute('DELETE FROM representative_groups WHERE group_id=?', (uid(10),))
        self.assertEqual(self.db.execute('SELECT count(*) FROM representative_group_members').fetchone()[0], 0)
        for table in ('representative_groups', 'representative_group_members'):
            records = self.db.execute('SELECT action,record FROM changelog WHERE table_name=? ORDER BY change_id', (table,)).fetchall()
            self.assertEqual([r[0] for r in records], ['INSERT', 'DELETE'])
            self.assertEqual(json.loads(records[0][1]), json.loads(records[1][1]))
        self.assertEqual(self.db.execute('SELECT count(*) FROM raw_solutions').fetchone()[0], 2)
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())


if __name__ == '__main__':
    unittest.main()
