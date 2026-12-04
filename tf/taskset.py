"""Work on exported Harbor task folders: rebuild the broken repo, calibrate, fairness-audit.

  python -m tf.taskset calibrate --tasks tasks/ --upstream ~/click --python .venv/bin/python \
        --providers claude,codex -k 1 --limit 5
  python -m tf.taskset fairness  --tasks tasks/ --author-vendor anthropic
  python -m tf.taskset selfcheck --tasks tasks/ --upstream ~/click --python .venv/bin/python

Every agent call goes through Router (official CLIs only, call caps, signed receipts).
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import sys
import re
import shutil
import tempfile
from pathlib import Path

from . import gates
from .calibrate import calibrate
from .router import NoProvider, Router

PYTEST = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors"]
JUDGE = Path(__file__).resolve().parent.parent / "prompts" / "fairness_judge.md"


def hidden_files(test_patch: str) -> list[str]:
    return sorted(set(re.findall(r"^\+\+\+ b/(\S+)", test_patch, re.M)))


def materialize(task: Path, upstream: Path) -> Path:
    """Task repo = clean upstream checkout at base_commit, history wiped (same as the Dockerfile)."""
    ws = Path(tempfile.mkdtemp(prefix="tf-broken-")) / "repo"
    shutil.copytree(upstream, ws, ignore=shutil.ignore_patterns(".git", "*.egg-info", "__pycache__"))
    gates.sh(["git", "init", "-q"], ws)
    gates.sh(["git", "add", "-A"], ws)
    gates.sh(["git", "-c", "user.email=tf@local", "-c", "user.name=tf", "commit", "-qm", "base"], ws)
    return ws


def _load(task: Path):
    # Harbor 0.25 layout: hidden feature tests live in tests/feature/, added under tests/
    from .featuregen import add_file_patch
    tp = "".join(add_file_patch(f"tests/{f.relative_to(task / 'tests' / 'feature').as_posix()}", f.read_text())
                 for f in sorted((task / "tests" / "feature").rglob("*.py")))
    grading = json.loads((task / "tests" / "fail_to_pass.json").read_text()) + \
        json.loads((task / "tests" / "pass_to_pass.json").read_text())
    return tp, grading, (task / "solution" / "patch.diff").read_text(), (task / "instruction.md").read_text()


def _cmd(python: str, tp: str) -> list[str]:
    # whole suite: grading needs the regression (pass-to-pass) tests as well as the feature tests
    return ["env", "PYTHONPATH=src", "PYTHONDONTWRITEBYTECODE=1", python, *PYTEST, "tests", "--junitxml={junit}"]


def _tasks(root: Path, limit: int | None) -> list[Path]:
    ts = sorted(p for p in root.iterdir() if (p / "task.toml").exists())
    return ts[:limit] if limit else ts


def selfcheck(a) -> int:
    """Host-side oracle/no-op re-check from the exported folders (no Docker needed)."""
    ok = 0
    ts = _tasks(Path(a.tasks), a.limit)
    for t in ts:
        tp, grading, ref, _ = _load(t)
        ws = materialize(t, Path(a.upstream))
        nop = gates.score(ws, "", _cmd(a.python, tp), grading, tp)
        orc = gates.score(ws, ref, _cmd(a.python, tp), grading, tp)
        shutil.rmtree(ws.parent, ignore_errors=True)
        ok += nop == 0.0 and orc == 1.0
        print(f"{t.name} nop={nop:.0f} oracle={orc:.0f}")
    print(f"{ok}/{len(ts)} pass"); return 0 if ok == len(ts) else 2


def run_calibration(a) -> int:
    rt = Router(receipts=Path(a.out) / "receipts.jsonl")
    keep = set(a.providers.split(",")) if a.providers else None
    for name in list(rt.providers):
        if keep and name not in keep:
            rt.providers.pop(name)
    ready = [p.name for p in rt.available("agent_cli")]
    print("agents ready:", ready or "NONE (sign in: claude / codex / grok login)")
    if not ready:
        return 2
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    rows = []
    for t in _tasks(Path(a.tasks), a.limit):
        res_f = out / f"{t.name}.json"
        if res_f.exists():                      # resumable: never re-spend quota on a done task
            cal = json.loads(res_f.read_text())
        else:
            tp, grading, ref, instr = _load(t)
            ws = materialize(t, Path(a.upstream))
            cal = calibrate(ws, instr, ref, _cmd(a.python, tp), grading, tp, rt, k=a.k,
                            save_wrong=out / "wrong" / t.name)
            shutil.rmtree(ws.parent, ignore_errors=True)
            res_f.write_text(json.dumps(cal, indent=1))
        for prov, attempts in cal["per_provider"].items():
            rows.append({"task": t.name, "provider": prov, "attempts": len(attempts),
                         "solved": sum(e["reward"] == 1.0 for e in attempts),
                         "label": cal["label"], "memorisation_flag": cal["memorisation_flag"]})
        print(f"{t.name}: solve_rate={cal['solve_rate']} label={cal['label']}")
    with (out / "leaderboard.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["task"]); w.writeheader(); w.writerows(rows)
    return 0


def relevant_tests(test_patch: str, f2p: list[str], max_lines: int = 250) -> str:
    """Only the hidden test functions the task is graded on (whole files are too long to judge)."""
    want = {t.split("::")[1].split("[")[0] for t in f2p}
    out, files = [], re.split(r"^diff --git ", test_patch, flags=re.M)
    for chunk in files:
        body = "\n".join(l[1:] for l in chunk.splitlines() if l.startswith("+") and not l.startswith("+++"))
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        lines = body.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in want:
                start = min([d.lineno for d in node.decorator_list] + [node.lineno])
                out.append("\n".join(lines[start - 1:node.end_lineno]))
    text = "\n\n".join(out)
    return "\n".join(text.splitlines()[:max_lines])


def run_fairness(a) -> int:
    rt = Router(receipts=Path(a.out) / "receipts.jsonl")
    keep = set(a.providers.split(",")) if getattr(a, "providers", None) else None
    for name in list(rt.providers):
        if keep and name not in keep:
            rt.providers.pop(name)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    verdicts = {}
    for t in _tasks(Path(a.tasks), a.limit):
        f = out / f"{t.name}.json"
        if f.exists():
            verdicts[t.name] = json.loads(f.read_text()).get("verdict"); continue
        tp, _, _, instr = _load(t)
        f2p = json.loads((t / "tests" / "fail_to_pass.json").read_text())
        try:
            p = rt.pick(exclude_vendors={a.author_vendor})   # judge must be a different vendor
        except NoProvider as e:
            print("no independent judge available:", e); return 2
        prompt = (JUDGE.read_text() + "\n\n## instruction.md\n" + instr +
                  "\n\n## hidden tests (graded functions)\n```python\n" + relevant_tests(tp, f2p) + "\n```\n")
        res = rt.run(p, prompt, cwd=Path(tempfile.mkdtemp(prefix="tf-judge-")))
        m = re.search(r"\{.*\}", res.output, re.S)
        try:
            v = json.loads(m.group(0)) if m else {"verdict": "unparsed", "raw": res.output[-2000:]}
        except json.JSONDecodeError:
            v = {"verdict": "unparsed", "raw": res.output[-2000:]}
        v.update(judge=p.name, receipt=res.receipt_id)
        f.write_text(json.dumps(v, indent=1)); verdicts[t.name] = v.get("verdict")
        print(f"{t.name}: {v.get('verdict')} ({p.name})")
    counts = {}
    for v in verdicts.values():
        counts[v] = counts.get(v, 0) + 1
    print("fairness verdicts:", counts)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tf.taskset")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("calibrate", "fairness", "selfcheck"):
        s = sub.add_parser(n)
        s.add_argument("--tasks", required=True); s.add_argument("--limit", type=int)
        s.add_argument("--out", default=f"evidence/{n}")
        if n != "fairness":
            s.add_argument("--upstream", required=True); s.add_argument("--python", default=sys.executable)
        if n == "calibrate":
            s.add_argument("--providers", default="claude,codex"); s.add_argument("-k", type=int, default=1)
        if n == "fairness":
            s.add_argument("--author-vendor", default="anthropic")
            s.add_argument("--providers", default=None)
    a = ap.parse_args(argv)
    return {"calibrate": run_calibration, "fairness": run_fairness, "selfcheck": selfcheck}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
