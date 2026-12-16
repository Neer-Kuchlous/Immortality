"""Build Data/db/vectors.db: Qwen3 embeddings of raw problem/solution pairs.

One row per (problem, solution) pair from content.db's raw_problems/raw_solutions,
plus one problem-only row (solution_id '') for each problem without a solution.
The text is the stored bodies, unchanged:

    Problem:\n<problem body>\n\nSolution:\n<solution body>
    Problem:\n<problem body>                      (problem-only rows)

vectors.db is derived and regenerable: it is not audited and rows are freely
replaced. `build` embeds new or changed pairs and removes rows that no longer
exist; it commits in chunks, so an interrupted build resumes where it stopped.

    .venv/bin/python Data/scripts/vectors.py build [--limit N]
    .venv/bin/python Data/scripts/vectors.py status

Requires sentence-transformers in the project .venv (PyTorch on the Mac GPU, MPS).
"""
import argparse
import hashlib
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parents[1]
CONTENT_DB = DATA / 'db' / 'content.db'
VECTORS_DB = DATA / 'db' / 'vectors.db'
MODEL = 'Qwen/Qwen3-Embedding-0.6B'
DIM = 1024
MAX_TOKENS = 4096
TOKEN_BUDGET = 12288  # padded tokens per GPU batch (keeps memory within 8 GB)
CHUNK = 512           # pairs embedded per commit

SCHEMA = '''
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY NOT NULL,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pairs (
    problem_id TEXT NOT NULL,
    solution_id TEXT NOT NULL DEFAULT '',   -- '' for a problem-only row
    text_sha256 TEXT NOT NULL,
    tokens INTEGER NOT NULL,                -- token count before truncation
    vector BLOB NOT NULL,                   -- DIM float16 values, L2-normalized
    PRIMARY KEY (problem_id, solution_id)
);
CREATE INDEX IF NOT EXISTS pairs_solution ON pairs(solution_id);
'''


def pair_text(problem_body, solution_body):
    if solution_body is None:
        return 'Problem:\n' + problem_body
    return 'Problem:\n' + problem_body + '\n\nSolution:\n' + solution_body


def wanted_pairs():
    """{(problem_id, solution_id): text} for every raw pair and unsolved problem."""
    db = sqlite3.connect(f'file:{CONTENT_DB}?mode=ro', uri=True)
    rows = db.execute('''
        SELECT p.nugget_id, s.solution_id, p.body, s.body
        FROM raw_problems p JOIN raw_solutions s ON s.problem_id = p.nugget_id
        WHERE p.type = 'problem'
        UNION ALL
        SELECT p.nugget_id, '', p.body, NULL
        FROM raw_problems p
        WHERE p.type = 'problem'
          AND NOT EXISTS (SELECT 1 FROM raw_solutions s WHERE s.problem_id = p.nugget_id)
    ''').fetchall()
    db.close()
    return {(pid.lower(), sid.lower()): pair_text(pb, sb) for pid, sid, pb, sb in rows}


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def open_vectors():
    db = sqlite3.connect(VECTORS_DB)
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript(SCHEMA)
    return db


def load_model():
    import torch
    from sentence_transformers import SentenceTransformer
    device = 'mps' if torch.backends.mps.is_available() else 'cpu'
    kwargs = {'torch_dtype': torch.float16} if device == 'mps' else {}
    model = SentenceTransformer(MODEL, device=device, model_kwargs=kwargs,
                                tokenizer_kwargs={'padding_side': 'left'})
    model.max_seq_length = MAX_TOKENS
    return model


def embed(model, texts):
    """Embed texts in length-sorted batches under TOKEN_BUDGET; returns float16 arrays."""
    import numpy as np
    counts = [len(ids) for ids in model.tokenizer(texts, add_special_tokens=True)['input_ids']]
    order = sorted(range(len(texts)), key=lambda i: counts[i])
    out = [None] * len(texts)
    i = 0
    while i < len(order):
        longest = min(counts[order[i]], MAX_TOKENS)
        j = i + 1
        while j < len(order) and (j - i + 1) * min(counts[order[j]], MAX_TOKENS) <= TOKEN_BUDGET:
            j += 1
        batch = [order[k] for k in range(i, j)]
        vecs = model.encode([texts[k] for k in batch], batch_size=len(batch),
                            normalize_embeddings=True, convert_to_numpy=True)
        for k, v in zip(batch, vecs):
            out[k] = v.astype(np.float16)
        i = j
    return out, counts


def build(limit=None):
    db = open_vectors()
    meta = dict(db.execute('SELECT key, value FROM meta'))
    if meta and (meta.get('model') != MODEL or meta.get('max_tokens') != str(MAX_TOKENS)):
        print('Model or token cap changed: clearing all vectors.')
        db.execute('DELETE FROM pairs')
    db.executemany('INSERT OR REPLACE INTO meta VALUES (?, ?)',
                   [('model', MODEL), ('dim', str(DIM)), ('max_tokens', str(MAX_TOKENS)),
                    ('dtype', 'float16')])
    db.commit()

    wanted = wanted_pairs()
    have = {(p, s): h for p, s, h in db.execute('SELECT problem_id, solution_id, text_sha256 FROM pairs')}
    stale = [key for key in have if key not in wanted]
    db.executemany('DELETE FROM pairs WHERE problem_id=? AND solution_id=?', stale)
    db.commit()
    todo = [(key, text) for key, text in wanted.items() if have.get(key) != sha(text)]
    print(f'{len(wanted)} pairs wanted, {len(stale)} removed, {len(todo)} to embed.', flush=True)
    if limit is not None:
        todo = todo[:limit]
    if not todo:
        return

    model = load_model()
    start = time.time()
    done = 0
    for c in range(0, len(todo), CHUNK):
        chunk = todo[c:c + CHUNK]
        vecs, counts = embed(model, [t for _, t in chunk])
        db.executemany('INSERT OR REPLACE INTO pairs VALUES (?, ?, ?, ?, ?)',
                       [(p, s, sha(t), n, v.tobytes())
                        for ((p, s), t), v, n in zip(chunk, vecs, counts)])
        db.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)',
                   ('built_at', datetime.now(timezone.utc).isoformat(timespec='seconds')))
        db.commit()
        done += len(chunk)
        rate = done / (time.time() - start)
        print(f'{done}/{len(todo)} embedded, {rate:.1f}/s, '
              f'~{(len(todo) - done) / rate / 60:.0f} min left', flush=True)
    db.close()


def status():
    if not VECTORS_DB.exists():
        print('vectors.db does not exist yet.')
        return
    db = sqlite3.connect(f'file:{VECTORS_DB}?mode=ro', uri=True)
    for key, value in db.execute('SELECT key, value FROM meta ORDER BY key'):
        print(f'{key}: {value}')
    n, solo, truncated = db.execute(
        "SELECT count(*), sum(solution_id=''), sum(tokens>?) FROM pairs", (MAX_TOKENS,)).fetchone()
    print(f'rows: {n} ({solo or 0} problem-only), truncated at {MAX_TOKENS} tokens: {truncated or 0}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build', help='embed new/changed pairs, drop removed ones')
    b.add_argument('--limit', type=int, help='embed at most N pairs (for a trial run)')
    sub.add_parser('status', help='show model, row count and build time')
    args = parser.parse_args()
    if args.command == 'build':
        build(args.limit)
    else:
        status()


if __name__ == '__main__':
    sys.exit(main())
