"""Data/.cache least-recently-used retention."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cache_retention as cr

DAY = 86400 * 1_000_000_000


class CacheRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cache = Path(self.temp.name) / '.cache'
        self.cache.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def file(self, relative, size, days_ago):
        path = self.cache / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        stamp = time.time_ns() - days_ago * DAY
        os.utime(path, ns=(stamp, stamp))
        return path

    def test_deletes_least_recently_used_whole_entries(self):
        old_pdf = self.file('a.pdf', 400, 10)
        old_json = self.file('a.json', 100, 10)
        newer = self.file('b.pdf', 500, 5)
        clip = self.file('scenes/s/480p15/c.mov', 300, 7)
        self.assertEqual(cr.prune_cache(self.cache, max_bytes=700), 800)
        self.assertFalse(old_pdf.exists() or old_json.exists() or clip.exists())
        self.assertTrue(newer.exists())
        self.assertFalse((self.cache / 'scenes').exists())  # emptied directories removed
        self.assertTrue((self.cache / cr.LOCK).exists())

    def test_mark_used_sets_access_time_only_and_protects_entry(self):
        used = self.file('a.pdf', 500, 10)
        other = self.file('b.pdf', 500, 5)
        mtime = used.stat().st_mtime_ns
        cr.mark_used(used, self.cache / 'missing.pdf')
        self.assertEqual(used.stat().st_mtime_ns, mtime)
        cr.prune_cache(self.cache, max_bytes=600, grace=0)
        self.assertTrue(used.exists())
        self.assertFalse(other.exists())

    def test_recent_entries_survive_over_limit_and_under_limit_is_untouched(self):
        recent = self.file('a.pdf', 500, 0)
        self.assertEqual(cr.prune_cache(self.cache, max_bytes=100), 0)
        self.assertTrue(recent.exists())
        old = self.file('b.pdf', 50, 30)
        self.assertEqual(cr.prune_cache(self.cache, max_bytes=10_000), 0)
        self.assertTrue(old.exists())


if __name__ == '__main__':
    unittest.main()
