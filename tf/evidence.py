"""Optional raw Harbor evidence capture; unsigned until sealed with tfseal."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid
from .atomic import atomic_text

MAX_FILE = 32 * 1024 * 1024
RAW_NAMES = {'reward.txt', 'junit.xml', 'details.json', 'result.json', 'pytest.txt', 'install.txt'}


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(128*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def tree(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('not a regular directory')
    result = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            p = Path(folder)/name
            if p.is_symlink():
                raise ValueError('symlink in evidence tree')
            if p.is_dir():
                continue
            if not p.is_file() or p.stat().st_size > MAX_FILE:
                raise ValueError(f'unsupported evidence file: {p.name}')
            result[p.relative_to(root).as_posix()] = digest(p)
    return result


def begin(task, agent):
    env = os.environ.get('TF_EVIDENCE_DIR')
    if not env:
        return None
    root = Path(env).resolve()
    try:
        if root.is_relative_to(task.resolve()):
            raise ValueError('capture must be outside task')
        root.mkdir(parents=True, exist_ok=True)
        dest = root / uuid.uuid4().hex
        dest.mkdir()
        atomic_text(dest/'capture.json', json.dumps({'state':'incomplete', 'task':task.name, 'agent':agent, 'inputs_before':tree(task)}, indent=2))
        return dest
    except (OSError, ValueError) as exc:
        print(f'[evidence] capture setup failed: {type(exc).__name__}', flush=True)
        return None


def finish(dest, task, job, result):
    if dest is None:
        return
    try:
        meta = json.loads((dest/'capture.json').read_text(encoding='utf-8'))
        raw = dest/'raw'; raw.mkdir()
        for folder, dirs, files in os.walk(job, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(folder)/d).is_symlink()]
            for name in files:
                p = Path(folder)/name
                if name not in RAW_NAMES or p.is_symlink() or not p.is_file():
                    continue
                if p.stat().st_size > MAX_FILE:
                    raise ValueError('raw file exceeds capture limit')
                target = raw/p.relative_to(job)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p,target)
        meta.update(state='captured', inputs_after=tree(task), raw_files=tree(raw), result=result)
        meta['input_changed'] = meta['inputs_before'] != meta['inputs_after']
        atomic_text(dest/'capture.json', json.dumps(meta, indent=2))
    except (OSError, ValueError) as exc:
        print(f'[evidence] capture incomplete: {type(exc).__name__}', flush=True)


def verify_capture(dest):
    """Check raw hashes, not provenance or grading correctness."""
    try:
        meta = json.loads((dest/'capture.json').read_text(encoding='utf-8'))
        if meta.get('result', {}).get('reward') is not None:
            rewards = [p for p in (dest/'raw').rglob('reward.txt') if p.parent.name == 'verifier']
            if len(rewards) != 1 or float(rewards[0].read_text()) != meta['result']['reward']:
                return False
        return (meta.get('state') == 'captured' and bool(meta.get('raw_files'))
                and meta.get('input_changed') is False and meta.get('inputs_before') == meta.get('inputs_after')
                and tree(dest/'raw') == meta.get('raw_files'))
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    args = p.parse_args()
    dirs = sorted(x for x in args.directory.iterdir() if x.is_dir())
    ok = bool(dirs)
    for d in dirs:
        valid = verify_capture(d); ok &= valid
        print(f'{d.name}: {"raw hashes consistent" if valid else "incomplete or inconsistent"}')
    print('Unsigned hash consistency only; run tfseal verify with a trusted pinned public key.')
    return 0 if ok else 2

if __name__ == '__main__':
    raise SystemExit(main())
