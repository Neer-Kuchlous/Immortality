"""Curriculum UUIDs, hierarchy, classification references, and safe migration."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

DATA = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('curriculum_migration', DATA/'db/migrations/016_curriculum_taxonomy.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def uid(n):
    return f'00000000-0000-0000-0000-{n:012x}'


# A fixed outline in the format the one-time schema-16 import parsed. The live
# Outline document has changed since, so tests must not read it.
OUTLINE_FIXTURE = r"""\section{Level 1}
\subsection{Arithmetic}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
Numbers & Place Value\newline Base Conversion \\
Fractions & \\
}
\subsection{Physics}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
Quantum & Schr\"odinger Equation \\
}
\subsection{Hardware}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
\strut & \\
}
\section{Level 2}
\subsection{Arithmetic}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
Numbers & Divisibility \\
}
\subsection{Physics}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
Magnetism & Biot--Savart \& Amp\`ere's Laws \\
}
\subsection{Hardware}
\documenttable{1l,1l}{\textbf{Topic} & \textbf{Details}}{
\strut & \\
}
"""


def old_schema():
    # This fixture deliberately models schema 15, before the schema-17 rename.
    return ((DATA/'db/schema.sql').read_text().split(migration.MARKER)[0]
            .replace('raw_comp_problems', 'raw_problems')
            .replace('raw_comp_solutions', 'raw_solutions')
            .replace('competitions_links', 'competition_problems'))


class CurriculumTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(old_schema()+migration.schema_sql())
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executemany('INSERT INTO curriculum_sections VALUES(?,?,?)',
                            [(uid(1),'Algebra',1),(uid(2),'Geometry',2)])
        self.db.executemany('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',
                            [(uid(10),uid(1),'Inequalities',2,1),
                             (uid(11),uid(1),'Inequalities',3,1),
                             (uid(12),uid(2),'Triangles',1,1)])
        self.db.executemany('INSERT INTO curriculum_details VALUES(?,?,?,?)',
                            [(uid(20),uid(10),'Cauchy-Schwarz',1),
                             (uid(21),uid(11),'Power Mean',1)])

    def classification(self, section=1, topic=10, detail=20):
        return [{'section_id':uid(section), 'topics':[{'topic_id':uid(topic), 'detail_ids':[uid(detail)]}]}]

    def add_group(self, value, tier='primary', group=30):
        self.db.execute(f'INSERT INTO representative_groups(group_id,"{tier}") VALUES(?,?)',
                        (uid(group),json.dumps(value)))

    def test_ids_hierarchy_levels_and_uniqueness(self):
        bad = [
            ('INSERT INTO curriculum_sections VALUES(?,?,?)',('not-uuid','Bad',3)),
            ('INSERT INTO curriculum_sections VALUES(?,?,?)',(uid(255).upper(),'Bad',3)),
            ('INSERT INTO curriculum_sections VALUES(?,?,?)',(uid(3),'algebra',3)),
            ('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',(uid(13),uid(99),'Bad',1,1)),
            ('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',(uid(13),uid(1),'Bad',0,2)),
            ('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',(uid(13),uid(1),'Bad',1.5,2)),
            ('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',(uid(13),uid(1),'inequalities',2,2)),
            ('INSERT INTO curriculum_details VALUES(?,?,?,?)',(uid(22),uid(99),'Bad',1)),
            ('DELETE FROM curriculum_sections WHERE section_id=?',(uid(1),)),
            ('DELETE FROM curriculum_topics WHERE topic_id=?',(uid(10),)),
        ]
        for sql,args in bad:
            with self.subTest(sql=sql,args=args), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql,args)
        self.assertEqual(self.db.execute('SELECT count(DISTINCT topic_id) FROM curriculum_buckets WHERE topic="Inequalities"').fetchone()[0],2)

    def test_references_validate_all_tiers_and_ancestors(self):
        for i,tier in enumerate(('primary','secondary','tertiary')):
            self.add_group(self.classification(),tier,30+i)
            for bad in [self.classification(section=99), self.classification(section=2),
                        self.classification(topic=99), self.classification(detail=21),
                        self.classification(detail=99),
                        [{'section_id':1,'topics':[]}],
                        [{'section_id':uid(1),'topics':[{'topic_id':uid(10),'detail_ids':[20]}]}]]:
                with self.subTest(tier=tier,value=bad), self.assertRaises(sqlite3.IntegrityError):
                    self.add_group(bad,tier,99)
        self.assertEqual(self.db.execute('SELECT count(*) FROM representative_group_curriculum').fetchone()[0],3)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM curriculum_details WHERE detail_id=?',(uid(20),))

    def test_section_only_topic_only_and_delete_protection(self):
        self.add_group([{'section_id':uid(2),'topics':[]}])
        self.add_group([{'section_id':uid(2),'topics':[{'topic_id':uid(12),'detail_ids':[]}]}],group=31)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM curriculum_topics WHERE topic_id=?',(uid(12),))
        self.db.execute('DELETE FROM representative_groups WHERE group_id=?',(uid(31),))
        self.db.execute('DELETE FROM curriculum_topics WHERE topic_id=?',(uid(12),))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM curriculum_sections WHERE section_id=?',(uid(2),))

    def test_no_replace_on_alternate_unique_keys_and_audit(self):
        for table in migration.TABLES:
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(f'UPDATE {table} SET position=position')
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(f'INSERT OR REPLACE INTO {table} SELECT * FROM {table}')
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('INSERT OR REPLACE INTO curriculum_details VALUES(?,?,?,?)',
                            (uid(22),uid(10),'Cauchy-Schwarz',2))
        # An unreferenced rename/level move retains its UUID and records both events.
        self.db.execute('DELETE FROM curriculum_topics WHERE topic_id=?',(uid(12),))
        self.db.execute('INSERT INTO curriculum_topics VALUES(?,?,?,?,?)',
                        (uid(12),uid(2),'Triangle Geometry',2,1))
        events=self.db.execute("SELECT action FROM catalog_changelog WHERE table_name='curriculum_topics' AND json_extract(record,'$.topic_id')=?",(uid(12),)).fetchall()
        self.assertEqual(events,[('INSERT',),('DELETE',),('INSERT',)])
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_outline_import_has_plain_labels_and_empty_sections(self):
        rows=migration.parse_outline(OUTLINE_FIXTURE)
        self.assertEqual([r[1] for r in rows['curriculum_sections']],['Arithmetic','Physics','Hardware'])
        self.assertEqual([(r[2],r[3]) for r in rows['curriculum_topics']],
                         [('Numbers',1),('Fractions',1),('Quantum',1),('Numbers',2),('Magnetism',2)])
        self.assertIn('Schrödinger Equation',[r[2] for r in rows['curriculum_details']])
        self.assertIn("Biot–Savart & Ampère's Laws",[r[2] for r in rows['curriculum_details']])
        self.assertFalse(any(r[2]=='strut' for r in rows['curriculum_topics']))
        keys=[(r[1],r[3],r[2]) for r in rows['curriculum_topics']]
        self.assertEqual(len(keys),len(set(keys)))


class MigrationTests(unittest.TestCase):
    def test_failed_seed_rolls_back_schema_and_database(self):
        with tempfile.TemporaryDirectory() as root:
            data=Path(root)
            (data/'db').mkdir(); (data/'tex').mkdir()
            before=old_schema()
            (data/'db/schema.sql').write_text(before)
            source=OUTLINE_FIXTURE
            # Two details in one topic cannot share the same label.
            self.assertIn('Place Value',source)
            (data/migration.OUTLINE).write_text(source.replace('Place Value','Base Conversion',1))
            with sqlite3.connect(data/'db/content.db') as db:
                db.executescript(before)
            with self.assertRaises(sqlite3.IntegrityError):
                migration.migrate(data)
            self.assertEqual((data/'db/schema.sql').read_text(),before)
            with sqlite3.connect(data/'db/content.db') as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],15)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='curriculum_topics'").fetchone())
                self.assertEqual(db.execute("SELECT count(*) FROM catalog_changelog WHERE table_name LIKE 'curriculum_%'").fetchone()[0],0)

    def test_migration_preserves_content_and_rerun_preserves_ids(self):
        with tempfile.TemporaryDirectory() as root:
            data=Path(root)
            (data/'db').mkdir(); (data/'tex').mkdir()
            (data/'db/schema.sql').write_text(old_schema())
            (data/migration.OUTLINE).write_text(OUTLINE_FIXTURE)
            with sqlite3.connect(data/'db/content.db') as db:
                db.executescript(old_schema())
                db.execute('INSERT INTO raw_problems VALUES(?,?,?,?)',(uid(100),'Original','problem','Keep this body'))
            report=migration.migrate(data)
            with sqlite3.connect(data/'db/content.db') as db:
                ids=db.execute('SELECT topic_id FROM curriculum_topics ORDER BY topic_id').fetchall()
                self.assertEqual(db.execute('SELECT body FROM raw_problems').fetchall(),[('Keep this body',)])
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],16)
                self.assertEqual(db.execute("SELECT count(*) FROM catalog_changelog WHERE table_name LIKE 'curriculum_%'").fetchone()[0],sum(report['counts'].values()))
            self.assertTrue(migration.migrate(data)['already_migrated'])
            with sqlite3.connect(data/'db/content.db') as db:
                self.assertEqual(ids,db.execute('SELECT topic_id FROM curriculum_topics ORDER BY topic_id').fetchall())
            self.assertTrue((Path(report['backup'])/'content.db.gz').exists())


if __name__=='__main__':
    unittest.main()
