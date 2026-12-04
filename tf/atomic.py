"""Durable, same-directory atomic publication of a single checkpoint file."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def atomic_writer(path: Path):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        # Best effort directory durability on systems supporting directory fsync.
        if os.name == 'posix':
            try:
                dfd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
    finally:
        Path(name).unlink(missing_ok=True)


def atomic_text(path: Path, text: str):
    with atomic_writer(path) as f:
        f.write(text)
