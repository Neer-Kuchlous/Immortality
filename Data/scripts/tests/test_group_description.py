"""Additive group descriptions, exact audit content, and rollback safety."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('group_description_migration', DATA / 'db/migrations/020_group_description.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


class GroupDescriptionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'Data'
        (self.data / 'db').mkdir(parents=True)
        self.schema = self.data / 'db/schema.sql'
        self.schema.write_text((DATA / 'db/schema.sql').read_text().split(migration.MARKER)[0])
        with self.db() as db:
            db.executescript(self.schema.read_text())
            db.execute('INSERT INTO raw_comp_problems VALUES(?,?,?,?)', (uid(1), 'Problem', 'problem', 'Body'))
            db.execute('INSERT INTO raw_comp_solutions VALUES(?,?,?,?)', (uid(2), uid(1), 'Solution', 'Body'))
            db.execute('INSERT INTO curriculum_sections VALUES(?,?,?)', (uid(3), 'Algebra', 1))
            labels = json.dumps([{'section_id': uid(3), 'topics': []}])
            db.execute('INSERT INTO representative_groups(group_id,"primary") VALUES(?,?)', (uid(4), labels))
            db.execute('INSERT INTO representative_group_members VALUES(?,?)', (uid(4), uid(2)))
            db.commit()

    def db(self):
        db = sqlite3.connect(self.data / 'db/content.db')
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def test_defaults_preserve_groups_memberships_classification_and_history(self):
        with self.db() as db:
            before = migration.fingerprints(db)
        report = migration.migrate(self.data)
        self.assertEqual(report['groups_preserved'], 1)
        with self.db() as db, closing(sqlite3.connect(':memory:')) as fresh:
            self.assertEqual(migration.fingerprints(db), before)
            self.assertEqual(db.execute('SELECT description FROM representative_groups').fetchall(), [('',)])
            db.execute('INSERT INTO representative_groups(group_id) VALUES(?)', (uid(5),))
            self.assertEqual(db.execute('SELECT description FROM representative_groups WHERE group_id=?', (uid(5),)).fetchone(), ('',))
            fresh.executescript(self.schema.read_text())
            self.assertEqual(migration.support.schema_signature(db), migration.support.schema_signature(fresh))
        self.assertTrue(migration.migrate(self.data)['already_migrated'])
        self.assertFalse((self.data / '.backups').exists())

    def test_unicode_multiline_descriptions_are_audited_exactly(self):
        migration.migrate(self.data)
        description = 'Similar questions: counting and symmetry — λ\nKeep "quotes" and \\TeX.'
        with self.db() as db:
            db.execute('INSERT INTO representative_groups(group_id,description) VALUES(?,?)', (uid(5), description))
            self.assertEqual(db.execute('SELECT description FROM representative_groups WHERE group_id=?', (uid(5),)).fetchone(), (description,))
            db.execute('DELETE FROM representative_groups WHERE group_id=?', (uid(5),))
            events = db.execute("SELECT action,record FROM catalog_changelog WHERE table_name='representative_groups' "
                                "AND json_extract(record,'$.group_id')=? ORDER BY change_id", (uid(5),)).fetchall()
            self.assertEqual([r[0] for r in events], ['INSERT', 'DELETE'])
            self.assertEqual(json.loads(events[0][1]), json.loads(events[1][1]))
            self.assertEqual(json.loads(events[0][1])['description'], description)

    def test_rejects_null_blob_updates_and_replacements(self):
        migration.migrate(self.data)
        with self.db() as db:
            for value in (None, b'not text'):
                with self.subTest(value=value), self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO representative_groups(group_id,description) VALUES(?,?)', (uid(5), value))
            for sql in ("UPDATE representative_groups SET description='changed'",
                        'INSERT OR REPLACE INTO representative_groups SELECT * FROM representative_groups'):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)

    def test_verification_failure_rolls_back_column_and_audit_triggers(self):
        original = self.schema.read_text()
        with self.db() as db:
            before = migration.support.schema_signature(db)
        with patch.object(migration, 'verify', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original)
        with self.db() as db:
            self.assertEqual(migration.support.schema_signature(db), before)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 19)

    def test_publication_failure_restores_database_and_schema(self):
        original = self.schema.read_text()
        write = migration.support.helpers.atomic_text
        calls = []
        def fail_after_write(path, text):
            write(path, text)
            calls.append(text)
            if len(calls) == 1:
                raise OSError('injected publication failure')
        with patch.object(migration.support.helpers, 'atomic_text', side_effect=fail_after_write):
            with self.assertRaisesRegex(OSError, 'injected publication failure'):
                migration.migrate(self.data)
        self.assertEqual(self.schema.read_text(), original)
        with self.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 19)
            self.assertNotIn('description', [r[1] for r in db.execute('PRAGMA table_info(representative_groups)')])


if __name__ == '__main__':
    unittest.main()
