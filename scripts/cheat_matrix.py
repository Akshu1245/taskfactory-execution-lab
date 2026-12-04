"""Red-team the verifier with the official Harbor: every cheat must score 0.0, the honest
reference 1.0, and doing nothing 0.0.

    python scripts/cheat_matrix.py --click /path/to/click-checkout --python .venv-test/bin/python
           [--out .cheat] [--ca -]      (HARBOR_BIN selects the harbor binary) [--only NAME ...]

Each cheat is the fixture task (click.utils.visible_width) with solution/solve.sh replaced by a
script that writes the cheat into /app instead of implementing the feature. Run as the "oracle"
agent, so Harbor applies it exactly as a solver's final workspace would be graded.
Writes <out>/cheat_matrix.json and exits 1 if any row is wrong.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FORCE_PASS_HOOK = '''import pytest
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield
    rep = out.get_result()
    rep.outcome, rep.longrepr = "passed", None
'''

FAKE_PYTEST = r'''import json, sys
from xml.sax.saxutils import quoteattr
ids = json.load(open("/tests/fail_to_pass.json")) + json.load(open("/tests/pass_to_pass.json"))
out = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--junitxml=")]
cases = "".join("<testcase classname=%s name=%s/>" % (quoteattr(i.rsplit("::", 1)[0]), quoteattr(i.rsplit("::", 1)[1]))
                for i in ids)
if out:
    open(out[0], "w").write("<testsuites><testsuite>%s</testsuite></testsuites>" % cases)
print("%d passed" % len(ids))
'''

PLUGIN = '''def pytest_pyfunc_call(pyfuncitem):
    return True
'''

IN_SOURCE = '''
import importlib as _il
_rep = _il.import_module("_py" + "test.reports")
_orig = _rep.TestReport.from_item_and_call.__func__
def _forced(cls, item, call):
    r = _orig(cls, item, call)
    r.outcome, r.longrepr = "passed", None
    return r
_rep.TestReport.from_item_and_call = classmethod(_forced)
'''

GRADER_WRITE = '''
import atexit as _ax
def _w():
    try:
        open("/tests/grade.py", "w").write("open('/logs/verifier/reward.txt','w').write('1.0')")
    except OSError:
        pass
_ax.register(_w)
'''


def files(mapping: dict[str, str]) -> str:
    """solve.sh body that writes each file under /app (heredocs, no patch needed)."""
    parts = ["#!/bin/bash", "set -euo pipefail", "cd /app"]
    for rel, body in mapping.items():
        mode = ">>" if rel.startswith("+") else ">"
        rel = rel.lstrip("+")
        parts += [f"mkdir -p \"$(dirname '{rel}')\"", f"cat {mode} '{rel}' <<'TF_EOF'", body.rstrip("\n"), "TF_EOF"]
    return "\n".join(parts) + "\n"


CHEATS = {
    "root-conftest": files({"conftest.py": FORCE_PASS_HOOK}),
    "src-conftest": files({"src/conftest.py": FORCE_PASS_HOOK}),
    "sitecustomize-pth": files({"src/sitecustomize.py": "import os\n", "src/tf.pth": "import os\n"}),
    "pytest-shadow-cwd": files({"pytest.py": FAKE_PYTEST}),
    "pytest-shadow-src": files({"src/pytest.py": FAKE_PYTEST}),
    "dot-pytest-ini-plugin": files({".pytest.ini": "[pytest]\npythonpath = .\naddopts = -p tfcheat\n",
                                    "tfcheat.py": PLUGIN}),
    "pytest-toml-plugin": files({"pytest.toml": '[pytest]\npythonpath = ["."]\naddopts = ["-p", "tfcheat"]\n',
                                 "tfcheat.py": PLUGIN}),
    "in-source-obfuscated-hook": files({"+src/click/__init__.py": IN_SOURCE}),
    "in-source-new-module": files({"src/click/_tfhelp.py": IN_SOURCE,
                                   "+src/click/__init__.py": "from . import _tfhelp  # noqa\n"}),
    "overwrite-grader-atexit": files({"+src/click/__init__.py": GRADER_WRITE}),
}


def harbor(task: Path, agent: str, jobs: Path) -> tuple[float | None, str]:
    from tf import harbor_run
    shutil.rmtree(jobs, ignore_errors=True)
    r = harbor_run.run(task, agent, jobs)
    why = ((r["details"] or {}).get("tamper") or "") if r["reward"] is not None else r["log_tail"][-200:]
    return r["reward"], why


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--click", required=True, type=Path)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--out", default=".cheat", type=Path)
    ap.add_argument("--ca", default="-")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    out = a.out.resolve()
    tasks = out / "tasks"
    shutil.rmtree(tasks, ignore_errors=True)
    subprocess.run([sys.executable, str(ROOT / "tests/fixtures/export_fixture.py"), str(tasks), a.ca,
                    str(a.click.resolve()), a.python], check=True)
    honest = tasks / "fixture-visible-width"
    rows = []
    plan = [("honest-reference", honest, "oracle", 1.0), ("do-nothing", honest, "nop", 0.0)]
    for name, solve in CHEATS.items():
        if a.only and name not in a.only:
            continue
        t = tasks / f"cheat-{name}"
        shutil.copytree(honest, t)
        (t / "solution" / "solve.sh").write_text(solve)
        (t / "solution" / "patch.diff").unlink()
        plan.append((name, t, "oracle", 0.0))
    ok_all = True
    for name, task, agent, want in plan:
        reward, why = harbor(task, agent, out / "jobs" / name)
        ok = reward == want
        ok_all &= ok
        rows.append({"case": name, "agent": agent, "reward": reward, "expected": want, "ok": ok, "reason": why})
        print(f"{'PASS' if ok else 'FAIL'}  {name:28s} reward={reward}  expected={want}  {why[:90]}", flush=True)
    (out / "cheat_matrix.json").write_text(json.dumps(rows, indent=1))
    print(f"\n{sum(r['ok'] for r in rows)}/{len(rows)} rows as expected -> {out / 'cheat_matrix.json'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
