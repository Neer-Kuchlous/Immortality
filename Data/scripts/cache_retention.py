#!/usr/bin/env python3
"""Keep Data/.cache within 1 GB by deleting the least recently used entries.

Everything in Data/.cache is regenerable (diagram PDFs, extracted figure PNGs,
Manim formula/text SVGs and partial clips), so deletion only costs a slower next
build. Run directly to apply the limit now.

An entry is the set of files sharing a directory and stem (e.g. a diagram's
<id>.pdf and <id>.json, or Manim's <hash>.tex and <hash>.svg); it is deleted
whole. "Last used" is the newest access or modification time of its files.
Builds record use with mark_used(), which sets the access time and leaves the
modification time unchanged (the figure cache relies on stable mtimes).
Entries used within the last hour are never deleted, so a concurrent build
cannot lose a file it has just decided to reuse; the folder may briefly
exceed the limit as a result. No state file is kept: only an flock on
Data/.cache/.retention.lock serializes concurrent sweeps.
"""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import time

MAX_CACHE_BYTES = 1_000_000_000
GRACE_SECONDS = 3600
CACHE = Path(__file__).resolve().parents[1] / '.cache'
LOCK = '.retention.lock'


def mark_used(*paths):
    """Record that cache files were just used (access time only)."""
    now = time.time_ns()
    for path in paths:
        try:
            os.utime(path, ns=(now, os.lstat(path).st_mtime_ns), follow_symlinks=False)
        except FileNotFoundError:
            pass


def entries(cache):
    """Group regular files by (directory, stem): {key: [size, last_used_ns, paths]}."""
    groups = {}
    for root, dirs, files in os.walk(cache):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in files:
            if root == str(cache) and name == LOCK:
                continue
            path = os.path.join(root, name)
            info = os.lstat(path)
            stem = name.split('.', 1)[0] if not name.startswith('.') else name
            group = groups.setdefault((root, stem), [0, 0, []])
            group[0] += info.st_size
            group[1] = max(group[1], info.st_atime_ns, info.st_mtime_ns)
            group[2].append(path)
    return groups


def prune_cache(cache=CACHE, *, max_bytes=MAX_CACHE_BYTES, grace=GRACE_SECONDS):
    """Delete least recently used entries until the cache fits; return the
    number of bytes removed, or None if another sweep holds the lock."""
    cache = Path(cache)
    if cache.is_symlink() or not cache.is_dir():
        return 0
    fd = os.open(cache / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with closing(os.fdopen(fd, 'a')) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        groups = entries(cache)
        total = sum(g[0] for g in groups.values())
        cutoff = time.time_ns() - grace * 1_000_000_000
        removed, emptied = 0, set()
        for size, used, paths in sorted(groups.values(), key=lambda g: g[1]):
            if total <= max_bytes or used >= cutoff:
                break
            for path in paths:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                emptied.add(os.path.dirname(path))
            total -= size
            removed += size
        # Remove only folders this sweep emptied (deepest first, then their
        # parents), never a fresh empty folder a concurrent build just created.
        for folder in sorted(emptied, key=len, reverse=True):
            while folder != str(cache) and folder.startswith(str(cache) + os.sep):
                try:
                    os.rmdir(folder)
                except OSError:
                    break
                folder = os.path.dirname(folder)
        return removed


def safe_prune():
    """Best-effort sweep for build hooks: a failure never fails the build."""
    try:
        prune_cache()
    except OSError:
        pass


if __name__ == '__main__':
    removed = prune_cache()
    if removed is None:
        print('Another cache sweep is running.')
    else:
        print(f'Removed {removed:,} bytes; Data/.cache limited to 1 GB.')
