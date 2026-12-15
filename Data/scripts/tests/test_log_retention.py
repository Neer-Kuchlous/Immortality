"""Retention boundaries, active writers, and compiler success/failure cleanup."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compile as compiler
import log_retention as retention


class LogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.logs = self.root / 'Data/.logs'
        self.logs.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def entry(self, name, size, timestamp):
        directory = self.logs / name
        directory.mkdir()
        path = directory / 'console.log'
        path.write_bytes(b'x' * size)
        os.utime(path, (timestamp, timestamp))
        os.utime(directory, (timestamp, timestamp))
        return directory

    def test_exact_limit_and_oldest_first(self):
        old = self.entry('old', 40, 10)
        new = self.entry('new', 60, 20)
        self.assertEqual(retention.prune_logs(self.logs, max_bytes=100), [])
        self.assertEqual(retention.prune_logs(self.logs, max_bytes=99), [old])
        self.assertTrue(new.exists())

    def test_newest_nested_file_determines_age(self):
        recent = self.entry('old-directory', 40, 10)
        os.utime(recent / 'console.log', (30, 30))
        stale = self.entry('new-directory', 40, 20)
        self.assertEqual(retention.prune_logs(self.logs, max_bytes=40), [stale])
        self.assertTrue(recent.exists())

    def test_oversized_run_and_loose_file_are_removed(self):
        self.entry('oversized', 101, 10)
        loose = self.logs / 'old.log'
        loose.write_bytes(b'x' * 20)
        os.utime(loose, (5, 5))
        retention.prune_logs(self.logs, max_bytes=100)
        self.assertEqual({p.name for p in self.logs.iterdir()}, {retention.ROOT_LOCK})

    def test_symlink_target_and_workspace_are_preserved(self):
        outside = self.root / 'Workspace/.logs'
        outside.mkdir(parents=True)
        document = outside / 'content-data.lua'
        document.write_text('required watcher data')
        (self.logs / 'linked').symlink_to(outside, target_is_directory=True)
        run = self.entry('run', 10, 10)
        (run / 'linked').symlink_to(outside, target_is_directory=True)
        retention.prune_logs(self.logs, max_bytes=0)
        self.assertEqual(document.read_text(), 'required watcher data')

    def test_active_run_survives_other_process_and_is_pruned_on_failure(self):
        with patch.object(retention, 'MAX_LOG_BYTES', 100):
            with self.assertRaisesRegex(RuntimeError, 'build failed'):
                with retention.retained_directory(self.logs) as work:
                    (work / 'console.log').write_bytes(b'x' * 101)
                    script = ('import sys; from pathlib import Path; '
                              'from log_retention import prune_logs; '
                              'prune_logs(Path(sys.argv[1]), max_bytes=0)')
                    env = dict(os.environ, PYTHONPATH=str(Path(retention.__file__).parent))
                    subprocess.run([sys.executable, '-c', script, str(self.logs)],
                                   env=env, check=True, timeout=10)
                    self.assertTrue((work / 'console.log').exists())
                    raise RuntimeError('build failed')
            self.assertFalse(work.exists())

    def test_crashed_writer_does_not_leave_permanent_protection(self):
        script = '''import os, sys
from pathlib import Path
from log_retention import retained_directory
with retained_directory(Path(sys.argv[1])) as work:
    (work / 'console.log').write_bytes(b'x' * 101)
    os._exit(0)
'''
        env = dict(os.environ, PYTHONPATH=str(Path(retention.__file__).parent))
        subprocess.run([sys.executable, '-c', script, str(self.logs)],
                       env=env, check=True, timeout=10)
        self.assertEqual(len(retention.prune_logs(self.logs, max_bytes=100)), 1)

    def test_new_writer_prunes_existing_logs_and_named_export_is_protected(self):
        old = self.entry('old', 101, 10)
        with patch.object(retention, 'MAX_LOG_BYTES', 100):
            with retention.retained_directory(self.logs, name='template-export') as work:
                self.assertFalse(old.exists())
                (work / 'macros.sty').write_text('generated')
                retention.prune_logs(self.logs, max_bytes=0)
                self.assertTrue(work.exists())
            self.assertTrue((work / 'macros.sty').exists())

    def test_rejects_symlink_root_and_directory_traversal(self):
        link = self.root / 'logs-link'
        link.symlink_to(self.logs, target_is_directory=True)
        with self.assertRaises(ValueError):
            retention.prune_logs(link)
        with self.assertRaises(ValueError):
            with retention.retained_directory(self.logs, name='../outside'):
                self.fail('Unsafe name accepted')

    def test_compiler_failure_prunes_logs_and_preserves_published_pdf(self):
        source = self.logs.parent / 'asy/example.asy'
        source.parent.mkdir()
        source.write_text('invalid source')
        pdf = self.logs.parent / 'pdf/example.pdf'
        pdf.parent.mkdir()
        pdf.write_bytes(b'previous successful PDF')
        stderr = io.StringIO()
        failure = subprocess.CalledProcessError(1, ['asy'])
        with patch.object(compiler, 'DATA', self.logs.parent), \
             patch.object(retention, 'MAX_LOG_BYTES', 1), \
             patch.object(compiler.subprocess, 'run', side_effect=failure), \
             contextlib.redirect_stderr(stderr):
            self.assertEqual(compiler.compile_source(source, 'pdf', 200), 1)
        self.assertIn('Logs removed by the 500 MB retention limit', stderr.getvalue())
        self.assertEqual(pdf.read_bytes(), b'previous successful PDF')
        self.assertEqual({p.name for p in self.logs.iterdir()}, {retention.ROOT_LOCK})

    def test_successful_compiler_publishes_pdf_and_discards_work(self):
        source = self.logs.parent / 'asy/example.asy'
        source.parent.mkdir()
        source.write_text('draw((0,0)--(1,1));')
        def compile_pdf(command, **kwargs):
            (kwargs['cwd'] / 'result.pdf').write_bytes(b'new PDF')
        with patch.object(compiler, 'DATA', self.logs.parent), \
             patch.object(compiler.subprocess, 'run', side_effect=compile_pdf), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(compiler.compile_source(source, 'pdf', 200), 0)
        self.assertEqual((self.logs.parent / 'pdf/example.pdf').read_bytes(), b'new PDF')
        self.assertEqual({p.name for p in self.logs.iterdir()}, {retention.ROOT_LOCK})


if __name__ == '__main__':
    unittest.main()
