#!/usr/bin/env python3
"""Keep the newest completed Data/.logs entries within 500 MB.

Run directly to apply retention to existing logs. Active build directories are
leased with file locks and become eligible when their writer exits. The limit
counts file bytes (500,000,000), excluding active builds and filesystem metadata.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import stat
import tempfile

MAX_LOG_BYTES = 500_000_000
LOGS = Path(__file__).resolve().parents[1] / '.logs'
ROOT_LOCK = '.retention.lock'
ACTIVE_LOCK = '.active.lock'


@contextmanager
def _lock(path, *, nonblocking=False):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield handle


def _stats(path):
    """Measure nested files and newest modification without following symlinks."""
    info = path.lstat()
    size, newest = 0, info.st_mtime_ns
    if stat.S_ISDIR(info.st_mode):
        for child in path.iterdir():
            child_size, child_time = _stats(child)
            size += child_size
            newest = max(newest, child_time)
    else:
        size = info.st_size
    return size, newest


def _prune_locked(logs, max_bytes):
    candidates = []
    for entry in logs.iterdir():
        if entry.name == ROOT_LOCK:
            continue
        if entry.is_dir() and not entry.is_symlink():
            marker = entry / ACTIVE_LOCK
            if marker.exists() or marker.is_symlink():
                # A symlink or unreadable lease is never a reason to delete a run.
                if marker.is_symlink():
                    continue
                try:
                    with _lock(marker, nonblocking=True):
                        pass
                except (BlockingIOError, PermissionError):
                    continue
        size, newest = _stats(entry)
        candidates.append((newest, entry.name, size, entry))
    total = sum(item[2] for item in candidates)
    removed = []
    for _, _, size, entry in sorted(candidates):
        if total <= max_bytes:
            break
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        total -= size
        removed.append(entry)
    return removed


def _prepare(logs):
    logs = Path(logs)
    if logs.is_symlink():
        raise ValueError('Log retention root must not be a symlink.')
    logs.mkdir(parents=True, exist_ok=True)
    return logs


def prune_logs(logs=LOGS, *, max_bytes=None):
    """Delete oldest whole entries until completed logs fit; never follow links."""
    limit = MAX_LOG_BYTES if max_bytes is None else max_bytes
    if limit < 0:
        raise ValueError('Log retention limit must be nonnegative.')
    logs = _prepare(logs)
    with _lock(logs / ROOT_LOCK):
        return _prune_locked(logs, limit)


def discard_directory(work):
    """Remove a successful run without racing a concurrent retention sweep."""
    with _lock(work.parent / ROOT_LOCK):
        shutil.rmtree(work)


@contextmanager
def retained_directory(logs=LOGS, *, prefix='build-', name=None):
    """Protect a writer's directory, then enforce retention even after failure.

    Writers must use this context for Data/.logs output. Locks are released by
    the OS after crashes, so abandoned runs become eligible on the next sweep.
    A single completed run larger than the limit is deleted in its entirety.
    """
    logs = _prepare(logs)
    with _lock(logs / ROOT_LOCK):
        if name is None:
            work = Path(tempfile.mkdtemp(prefix=prefix, dir=logs))
        else:
            if Path(name).name != name or name in ('.', '..', ROOT_LOCK):
                raise ValueError('Log directory name must be a single path component.')
            work = logs / name
            if work.is_symlink():
                raise ValueError('Log directory must not be a symlink.')
            work.mkdir(exist_ok=True)
        lease = _lock(work / ACTIVE_LOCK, nonblocking=True)
        lease.__enter__()
    try:
        prune_logs(logs)
        yield work
    finally:
        try:
            if work.exists():
                os.utime(work, None)
        finally:
            lease.__exit__(None, None, None)
            prune_logs(logs)


if __name__ == '__main__':
    removed = prune_logs()
    print(f'Removed {len(removed)} old log entries; completed logs limited to 500 MB.')
