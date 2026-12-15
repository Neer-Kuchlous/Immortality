#!/usr/bin/env python3
"""Preview a Manim scene draft: <workspace>/Draft.py renders to <workspace>/Draft.mov.

  python3 Data/scripts/scene_draft.py --create   # write a Draft.py stub (never overwrites)
  python3 Data/scripts/scene_draft.py            # render once
  python3 Data/scripts/scene_draft.py --watch    # re-render on save or manim_modules change
  python3 Data/scripts/scene_draft.py --stop

--project NAME_OR_UUID selects a registered workspace (default Notes: Workspace/).
--quality l|m|h|p|k (default l, 480p15). Drafts never enter Data/ or the app's
library. Logs, the generated immortality.py and the watcher PID live in
<workspace>/.logs/manim/; Manim's reusable caches live in Data/.cache/text/ and Data/.cache/scenes/.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

from cache_retention import safe_prune
from catalog import DATA
from manim_modules import publish, render_scene
from project_templates import workspace_record

STUB = '''# modules:
from immortality import *


class Main(Scene):
    def construct(self):
        pass
'''


class Draft:
    def __init__(self, project):
        workspace = workspace_record(project)
        self.project = workspace['project_id']
        self.path = workspace['path']
        self.source = self.path / 'Draft.py'
        self.video = self.path / 'Draft.mov'
        self.logs = self.path / '.logs' / 'manim'
        self.pid_file = self.logs / 'watch.pid'
        self.console = self.logs / 'console.log'
        self.stem = 'draft-' + self.project

    def watcher_pid(self):
        if not self.pid_file.exists():
            return None
        try:
            pid = int(self.pid_file.read_text())
            command = subprocess.run(['ps', '-p', str(pid), '-o', 'command='],
                                     capture_output=True, text=True).stdout
            if pid > 1 and '--watch-worker' in command and str(Path(__file__).resolve()) in command:
                return pid
        except (ValueError, OSError):
            pass
        self.pid_file.unlink(missing_ok=True)
        return None

    def render(self, quality, running=lambda: True):
        self.logs.mkdir(parents=True, exist_ok=True)
        try:
            video = render_scene(self.source.read_text(), self.logs, self.stem, quality, self.console, running)
            publish(video, self.video)
        finally:
            safe_prune()
        return self.video


def module_state(db):
    rows = db.execute('SELECT module_id, kind, entrypoint, body, dependency_ids FROM manim_modules '
                      'ORDER BY module_id').fetchall()
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def watch_worker(draft, quality):
    running = True

    def stop(_signal, _frame):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    db = sqlite3.connect((DATA / 'db/content.db').resolve().as_uri() + '?mode=ro', uri=True)
    last = None
    try:
        while running:
            try:
                key = (draft.source.read_bytes(), module_state(db))
            except (OSError, sqlite3.Error) as error:
                key = None
                print(f'Scene draft unreadable: {error}', file=sys.stderr, flush=True)
            if key is not None and key != last:
                # Record the attempt first: a failing draft waits for the next change.
                last = key
                stamp = time.strftime('%H:%M:%S')
                try:
                    draft.render(quality, lambda: running)
                    print(f'[{stamp}] Draft.mov updated.', flush=True)
                except InterruptedError:
                    break
                except Exception as error:
                    print(f'[{stamp}] Scene draft render failed: {error}', file=sys.stderr, flush=True)
            time.sleep(1)
        return 0
    finally:
        db.close()
        if draft.pid_file.exists() and draft.pid_file.read_text().strip() == str(os.getpid()):
            draft.pid_file.unlink()


def main():
    if sys.argv[1:2] == ['--watch-worker']:
        return watch_worker(Draft(sys.argv[2]), sys.argv[3])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', default='Notes', help='Project name or UUID (default: Notes)')
    parser.add_argument('--quality', choices=('l', 'm', 'h', 'p', 'k'), default='l')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--create', action='store_true', help='Write a Draft.py stub if none exists')
    modes.add_argument('--watch', action='store_true')
    modes.add_argument('--stop', action='store_true')
    args = parser.parse_args()
    try:
        draft = Draft(args.project)
    except ValueError as error:
        parser.error(str(error))
    if args.create:
        if draft.source.exists():
            print(f'{draft.source} already exists; left unchanged.')
        else:
            with draft.source.open('x') as handle:
                handle.write(STUB)
            print(draft.source)
        return 0
    pid = draft.watcher_pid()
    if args.stop:
        if pid:
            os.killpg(pid, signal.SIGTERM) if os.getpgid(pid) == pid else os.kill(pid, signal.SIGTERM)
            for _ in range(100):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            draft.pid_file.unlink(missing_ok=True)
        print('Scene draft watcher stopped.' if pid else 'Scene draft watcher is not running.')
        return 0
    if not draft.source.is_file():
        parser.error(f'Scene draft does not exist: {draft.source} (create it with --create)')
    if pid:
        print(f'Scene draft watcher is already running (PID {pid}).')
        return 0
    draft.logs.mkdir(parents=True, exist_ok=True)
    if args.watch:
        with draft.console.open('a') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--watch-worker',
                                        draft.project, args.quality],
                                       cwd=draft.path, stdout=log, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
        draft.pid_file.write_text(str(process.pid))
        print(f'Scene draft watcher started (PID {process.pid}).\nLogs: {draft.console}')
        return 0
    try:
        print(draft.render(args.quality))
        return 0
    except Exception as error:
        print(f'Scene draft render failed: {error}\nLogs: {draft.console}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
