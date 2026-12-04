"""Optional trusted-local execution observer. Never supplies a grading verdict.

TF_TRACE_DIR is a fresh directory owned by the operator. Output is bounded and
may contain sensitive model text; never publish the trace without review.
"""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
from pathlib import Path
import threading
import time
import uuid
from .atomic import atomic_text

_LOCK = threading.Lock()
MAX_TEXT = 512 * 1024
MAX_SOURCE = 128 * 1024
MAX_FILES = 256
MAX_CHANGES = 96


def root():
    val = os.environ.get('TF_TRACE_DIR')
    return Path(val).resolve() if val else None


def event(kind, **data):
    p = root()
    if p is None:
        return
    try:
        p.mkdir(parents=True, exist_ok=True)
        row = dict(ts=time.time(), pid=os.getpid(), kind=kind, **data)
        with _LOCK, (p / f'events-{os.getpid()}.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=True) + '\n')
    except OSError:
        pass  # observer must not decide or disrupt grading


@contextlib.contextmanager
def span(kind, **meta):
    sid = uuid.uuid4().hex if root() else None
    t = time.monotonic()
    result = {}
    if sid:
        event(kind + '.start', id=sid, **meta)
    try:
        yield sid, result
    except BaseException as exc:
        result['exception'] = type(exc).__name__
        raise
    finally:
        if sid:
            event(kind + '.end', id=sid, elapsed_seconds=round(time.monotonic()-t, 4), **meta, **result)


def write_log(sid, channel, text):
    p = root()
    if not p or not sid:
        return
    try:
        path = p / f'{sid}.{channel}.log'
        remaining = MAX_TEXT - (path.stat().st_size if path.exists() else 0)
        if remaining > 0:
            with path.open('ab') as f:
                f.write(text.encode('utf-8', errors='replace')[:remaining])
    except OSError:
        pass


def _sources(work):
    """Only Python source/tests, never arbitrary credentials or .git contents."""
    paths = {}
    for prefix in ('src', 'tests'):
        base = work / prefix
        if not base.is_dir() or base.is_symlink():
            continue
        for folder, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != '__pycache__' and not (Path(folder)/d).is_symlink())
            for name in sorted(files):
                p = Path(folder)/name
                if not name.endswith('.py') or p.is_symlink():
                    continue
                try:
                    if not p.resolve().is_relative_to(work.resolve()) or not p.is_file():
                        continue
                    st = p.stat()
                    if st.st_size <= MAX_SOURCE:
                        paths[p.relative_to(work).as_posix()] = (p, st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
                if len(paths) >= MAX_FILES:
                    return paths
    return paths


@contextlib.contextmanager
def watch_workspace(sid, cwd):
    """Sample real source changes while an agent runs; not a complete syscall trace."""
    p = root()
    if not p or not sid or not cwd:
        yield
        return
    stop = threading.Event()
    previous = {}
    previous_bytes = {}
    changes = 0
    def sample(initial=False):
        nonlocal previous, changes
        current = _sources(Path(cwd))
        def read_item(item):
            if item is None or item[0].is_symlink():
                return None
            try:
                with item[0].open('rb') as f:
                    data = f.read(MAX_SOURCE+1)
                return data if len(data) <= MAX_SOURCE else None
            except OSError:
                return None
        if initial:
            previous_bytes.update({name:read_item(item) for name,item in current.items()})
        else:
            for name in sorted(set(previous) | set(current)):
                if changes >= MAX_CHANGES:
                    return
                if previous.get(name) == current.get(name):
                    continue
                item = current.get(name)
                changes += 1
                try:
                    blob = None
                    digest = None
                    data = read_item(item)
                    old = previous_bytes.get(name)
                    before = f'{sid}.source-{changes}-before.txt'
                    after = f'{sid}.source-{changes}.txt'
                    if old is not None or data is not None:
                        atomic_text(p / before, (old or b'').decode('utf-8', errors='replace'))
                        atomic_text(p / after, (data or b'').decode('utf-8', errors='replace'))
                        blob = after
                        digest = hashlib.sha256(data).hexdigest() if data is not None else None
                    else:
                        before = None
                    if item is None:
                        previous_bytes.pop(name, None)
                    else:
                        previous_bytes[name] = data
                    event('source.change', id=sid, file=name, action='deleted' if item is None else ('created' if name not in previous else 'modified'), artifact=blob, before_artifact=before, sha256=digest)
                except OSError:
                    pass
        previous = current
    try:
        sample(True)
    except OSError:
        pass
    def loop():
        while not stop.wait(0.75):
            try:
                sample()
            except OSError:
                pass
    t = threading.Thread(target=loop, daemon=True); t.start()
    try:
        yield
    finally:
        stop.set(); t.join(timeout=2)
        if not t.is_alive():
            try:
                sample()
            except OSError:
                pass
        if changes >= MAX_CHANGES:
            event('source.limit', id=sid, limit=MAX_CHANGES)
