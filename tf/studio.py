"""Bounded, read-only artifact inspection for the trusted local operator."""
from pathlib import Path
import hashlib
import re

LIMIT = 256 * 1024
ARTIFACTS = {
    'candidate': ('idea.json', 'review.json', 'ref.diff', 'feature_test.py', 'report.json'),
    'task': ('instruction.md', 'task.toml', 'tests/harbor_validation.json', 'tests/regression_calibration.json', 'tests/fail_to_pass.json', 'tests/pass_to_pass.json'),
}


def artifact(out: Path, kind: str, name: str, file: str) -> dict:
    if kind not in ARTIFACTS or file not in ARTIFACTS[kind] or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}', name):
        raise ValueError('invalid artifact selection')
    root = out.resolve()
    path = root / ('candidates' if kind == 'candidate' else 'tasks') / name / file
    # Reject symlinks at every level, including those pointing inside the run.
    for p in (path, *path.parents):
        if p == root:
            break
        if p.is_symlink():
            raise ValueError('symlink not allowed')
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise FileNotFoundError(file)
    with path.open('rb') as f:
        data = f.read(LIMIT + 1)
    truncated = len(data) > LIMIT
    return {'name': name, 'file': file, 'text': data[:LIMIT].decode('utf-8', errors='replace'),
            'truncated': truncated, 'sha256': None if truncated else hashlib.sha256(data).hexdigest(),
            'verification': 'File content only; not independent execution or signature verification'}
