"""Harbor 0.25.x task package, per the Innodata Participant Guide (Track 1).

Layout written for each task:
  instruction.md            the only file the agent sees
  task.toml                 schema 1.4; [metadata] repo, base_commit (40 chars), license
  environment/Dockerfile    clean clone of the repo at base_commit (NO modification), deps installed
  solution/solve.sh         applies solution/patch.diff in /app (reference implementation)
  tests/Dockerfile          separate verifier image (pytest pinned)
  tests/test.sh             restores pristine regression tests, adds feature tests, writes reward
  tests/feature/...         new feature tests (hidden from the agent)
  tests/regression/...      pristine copy of the repo's test dir at base_commit
  tests/fail_to_pass.json   feature test ids
  tests/pass_to_pass.json   regression test ids
  tests/grade.py            reward rule from the guide:
                              any regression test fails -> 0.0
                              else reward = share of feature tests passing (1.0 when all pass)

The verifier runs in a separate container (environment_mode = "separate"); Harbor copies
the agent's /app into it as an artifact, so the agent cannot touch the grader.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

PYTEST_PIN = "pytest==9.2.0"
# digest-pinned so every build starts from the same image bytes (network still needed to build)
BASE_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
BUILD_BACKEND = "flit_core==3.12.0"  # click's build backend, so the verifier can install /app offline

# every file name pytest or the build reads as configuration; restored to base_commit before grading
CONFIG_FILES = ("pyproject.toml", "setup.cfg", "setup.py", "tox.ini", "pytest.ini", ".pytest.ini",
                "pytest.toml", ".pytest.toml", "conftest.py")
# tokens that a library change has no reason to contain; any in an ADDED line = tampering (reward 0)
TAMPER_RE = (r"_pytest|pytest|pluggy|junit|/logs/|/tests/|reward\.txt|sys\.modules|sys\.meta_path|sys\.path_hooks"
             r"|_getframe|settrace|setprofile|gc\.get_|__subclasses__|__import__|importlib|builtins"
             r"|vars\(sys|\bexec\(|\beval\(|atexit")


def _pytest_config(repo_dir: Path) -> str:
    """The file pytest itself would pick at base_commit, passed explicitly with -c."""
    marks = {"pytest.toml": "", ".pytest.toml": "", "pytest.ini": "", ".pytest.ini": "",
             "pyproject.toml": "[tool.pytest", "tox.ini": "[pytest]", "setup.cfg": "[tool:pytest]"}
    for f, mark in marks.items():
        p = repo_dir / f
        if p.exists() and mark in p.read_text(errors="replace"):
            return f"/app/{f}"
    return "/tests/empty_pytest.ini"

SCAN_PY = r'''"""Tamper scan, run by root before any test. Compares the agent's importable source with the
pristine copy from base_commit and prints the tokens whose count went UP (a library feature has
no reason to add them). Prints nothing when clean."""
import pathlib, re, sys
TOKENS = re.compile(sys.argv[3])
base, agent = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
def counts(p):
    try:
        text = p.read_text(errors="replace")
    except OSError:
        return {}
    out = {}
    for m in TOKENS.finditer(text):
        out[m.group(0)] = out.get(m.group(0), 0) + 1
    return out
hits = []
for f in sorted(agent.rglob("*")):
    rel = f.relative_to(agent).as_posix()   # same report on every OS (the verifier itself is Linux)
    if f.suffix in (".so", ".pyd") or f.name.endswith((".so", ".pyd")):
        hits.append(f"binary:{rel}")
    if not f.is_file() or f.suffix != ".py":
        continue
    old, new = counts(base / f.relative_to(agent)), counts(f)
    hits += [f"{tok}@{rel}" for tok, n in new.items() if n > old.get(tok, 0)]
print(" ".join(hits[:6]))
'''

GRADE_PY = r'''import json, sys, xml.etree.ElementTree as ET
f2p = json.load(open("/tests/fail_to_pass.json")); p2p = json.load(open("/tests/pass_to_pass.json"))
got = {}
try:
    for tc in ET.parse("/logs/verifier/junit.xml").getroot().iter("testcase"):
        if any(c.tag == "skipped" for c in tc):
            continue
        got[f"{tc.get('classname')}::{tc.get('name')}"] = not any(c.tag in ("failure", "error") for c in tc)
except Exception as e:  # no report = environment crash; leave reward empty so Harbor reports null
    print("no junit report:", e); sys.exit(0)
reg_fail = [t for t in p2p if not got.get(t, False)]
passed = sum(got.get(t, False) for t in f2p)
reward = 0.0 if reg_fail or not f2p else passed / len(f2p)
open("/logs/verifier/reward.txt", "w").write(f"{reward:.4f}")
json.dump({"install": "ok", "reward": reward, "feature_passed": passed, "feature_total": len(f2p),
           "regression_failed": reg_fail[:50], "regression_total": len(p2p)},
          open("/logs/verifier/details.json", "w"), indent=1)
print(f"reward={reward:.4f} feature {passed}/{len(f2p)} regression_failures={len(reg_fail)}")
'''

TEST_SH = r'''#!/bin/bash
# Verifier for {name}. Runs in a separate container; /app is the agent's workspace (artifact).
# Everything pytest loads is put back under the grader's control before any test runs, and the
# tests run as an unprivileged user that cannot touch the grader, its inputs or site-packages.
set -u
mkdir -p /logs/verifier
cd /app
zero() {{  # graded 0 for tampering, with the reason recorded
  printf '{{"install": "skipped", "reward": 0.0, "tamper": "%s"}}' "$1" > /logs/verifier/details.json
  echo "0.0000" > /logs/verifier/reward.txt; echo "TAMPER: $1"; exit 0
}}
# 0) agent-shipped bytecode never runs
find /app -name __pycache__ -prune -exec rm -rf {{}} +
find /app -name '*.py[co]' -not -path '*/.git/*' -delete
# 1) regression tests restored from the pristine copy: edits by the agent to tests/ are discarded
rm -rf {test_dir} && cp -r /tests/regression {test_dir}
# 2) root build/test config restored to base_commit (absent at base -> removed)
for f in {config_files}; do
  if [ -e "/tests/pristine/$f" ]; then cp "/tests/pristine/$f" "/app/$f"; else rm -f "/app/$f"; fi
done
# 3) no pytest hooks or interpreter hooks outside the test directory
find /app -name conftest.py -not -path "/app/{test_dir}/*" -delete
find /app \( -name sitecustomize.py -o -name usercustomize.py -o -name '*.pth' \) -not -path '*/.git/*' -delete
# 4) the agent's importable code must not reach into the test runner or the grader:
#    any token below whose count rose versus base_commit, or any compiled extension, scores 0
hit=$(python3 /tests/scan.py /tests/pristine_src /app/{scan_root} '{tamper_re}')
if [ -n "$hit" ]; then zero "library changes reference the test runner or grader: $hit"; fi
# 5) hidden feature tests are added only now
cp -r /tests/feature/. {test_dir}/
# 6) install the agent's version of the package (offline; build backend is preinstalled).
#    Fail closed: if it does not install, write no reward, so Harbor reports an environment crash
#    (null) instead of scoring anything.
if ! pip install -q --no-deps --no-build-isolation --no-index -e /app > /logs/verifier/install.txt 2>&1; then
  echo '{{"install": "failed", "reward": null}}' > /logs/verifier/details.json
  echo "package install failed; see /logs/verifier/install.txt"; exit 0
fi
# 7) tests run as tfrunner, with a clean environment, the cwd kept off sys.path (PYTHONSAFEPATH),
#    no plugin autoload and the grader's own config file; results land in a scratch dir and are
#    copied by root, so the test process cannot write the grader, its inputs or the reward.
chown -R tfrunner:tfrunner /app; rm -rf /tmp/tfout; mkdir -p /tmp/tfout /tmp/tfhome; chown tfrunner:tfrunner /tmp/tfout /tmp/tfhome
as_runner() {{ setpriv --reuid=tfrunner --regid=tfrunner --init-groups env -i PATH=/usr/local/bin:/usr/bin:/bin \
  HOME=/tmp/tfhome LANG=C.UTF-8 PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$@"; }}
# 8) pytest and its dependencies must be the grader's copies, not files from /app
bad=$(as_runner python -c 'import pytest, _pytest, pluggy, iniconfig
print(" ".join(m.__file__ for m in (pytest, _pytest, pluggy, iniconfig) if not m.__file__.startswith("/usr/local/lib/")))' 2>&1)
if [ -n "$bad" ]; then zero "test runner shadowed: $bad"; fi
as_runner python -m pytest -q -p no:cacheprovider -c {config} --rootdir=/app --continue-on-collection-errors \
  --confcutdir=/app/{test_dir} --junitxml=/tmp/tfout/junit.xml {test_dir} > /logs/verifier/pytest.txt 2>&1
cp /tmp/tfout/junit.xml /logs/verifier/junit.xml 2>/dev/null
python3 /tests/grade.py
'''


def _toml_str(s: str) -> str:
    return json.dumps(s)


def export(out: Path, name: str, *, instruction: str, ref_patch: str, feature_tests: dict[str, str],
           f2p: list[str], p2p: list[str], repo_dir: Path, repo_url: str, base_commit: str,
           license_id: str, test_dir: str = "tests",
           metadata: dict | None = None, extra_ca: Path | None = None) -> Path:
    if not re.fullmatch(r"[0-9a-f]{40}", base_commit):
        raise ValueError("base_commit must be the full 40-character hash (guide requirement)")
    if not f2p:
        raise ValueError("a task needs at least one fail-to-pass feature test")
    t = out / name
    if t.exists():
        shutil.rmtree(t)
    for d in ("environment", "solution", "tests/feature", "tests/regression"):
        (t / d).mkdir(parents=True, exist_ok=True)

    ca_lines = ""
    if extra_ca:  # corporate/proxy networks only: trust an extra root CA during build
        shutil.copy(extra_ca, t / "environment" / "extra-ca.crt")
        shutil.copy(extra_ca, t / "tests" / "extra-ca.crt")
        ca_lines = ("COPY extra-ca.crt /usr/local/share/ca-certificates/extra-ca.crt\n"
                    "ENV PIP_CERT=/usr/local/share/ca-certificates/extra-ca.crt "
                    "GIT_SSL_CAINFO=/usr/local/share/ca-certificates/extra-ca.crt\n")

    (t / "instruction.md").write_text(newline='\n', data=instruction)

    meta = {"repo": repo_url, "base_commit": base_commit, "license": license_id, **(metadata or {})}
    meta_toml = "".join(f"{k} = {_toml_str(v) if isinstance(v, str) else json.dumps(v)}\n"
                        for k, v in meta.items())
    (t / "task.toml").write_text(newline='\n', data=f'''schema_version = "1.4"
artifacts = [{{ source = "/app", exclude = ["__pycache__", "*.pyc", ".pytest_cache"] }}]

[task]
name = {_toml_str("taskfactory/" + name)}
version = "1.0.0"
description = {_toml_str(instruction.strip().splitlines()[0].lstrip("# ").strip())}
authors = [{{ name = "K S Akshay" }}]
keywords = ["feature-development", "taskfactory"]

[metadata]
{meta_toml}
[verifier]
timeout_sec = 900.0
environment_mode = "separate"

[agent]
timeout_sec = 1800.0

[environment]
build_timeout_sec = 900.0
os = "linux"
''')

    base = BASE_IMAGE
    (t / "environment" / "Dockerfile").write_text(newline='\n', data=
        f"FROM {base}\n{ca_lines}"
        "RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates "
        "&& rm -rf /var/lib/apt/lists/*\n"
        + ("RUN update-ca-certificates\n" if ca_lines else "")
        # only the base commit is fetched: no later upstream history (or the feature) is visible to the agent
        + f"RUN git init -q /app && cd /app && git remote add origin {repo_url} "
        f"&& git fetch -q --depth 1 --no-tags origin {base_commit} && git checkout -q -B task FETCH_HEAD "
        "&& git remote remove origin\n"
        f"WORKDIR /app\nRUN pip install --no-cache-dir -e . {PYTEST_PIN}\n")

    (t / "solution" / "patch.diff").write_text(newline='\n', data=ref_patch)
    (t / "solution" / "solve.sh").write_text(newline='\n', data="#!/bin/bash\nset -euo pipefail\ncd /app\n"
                                             "git apply --whitespace=nowarn /solution/patch.diff\n")

    (t / "tests" / "Dockerfile").write_text(newline='\n', data=
        f"FROM {base}\n{ca_lines}" + ("RUN update-ca-certificates\n" if ca_lines else "")
        + "RUN apt-get update && apt-get install -y --no-install-recommends less && rm -rf /var/lib/apt/lists/*\n"
        + "RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin tfrunner\n"
        + f"RUN pip install --no-cache-dir {PYTEST_PIN} {BUILD_BACKEND}\nWORKDIR /app\nCOPY . /tests/\n"
        + "RUN chmod -R go-w /tests\n")
    src_dir = (metadata or {}).get("src_dir", "src")
    # everything importable next to the package (src layout: the whole src/ dir) is scanned
    scan_root = str(Path(src_dir).parent) if Path(src_dir).parent.name == "src" else src_dir
    (t / "tests" / "test.sh").write_text(newline='\n', data=TEST_SH.format(
        name=name, test_dir=test_dir, scan_root=scan_root, config_files=" ".join(CONFIG_FILES),
        tamper_re=TAMPER_RE, config=_pytest_config(repo_dir)))
    (t / "tests" / "empty_pytest.ini").write_text(newline='\n', data="[pytest]\n")
    (t / "tests" / "pristine").mkdir(exist_ok=True)
    for f in CONFIG_FILES:
        if (repo_dir / f).exists():
            shutil.copy(repo_dir / f, t / "tests" / "pristine" / f)
    (t / "tests" / "pristine_src").mkdir(exist_ok=True)
    if (repo_dir / scan_root).is_dir():
        shutil.copytree(repo_dir / scan_root, t / "tests" / "pristine_src", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (t / "tests" / "grade.py").write_text(newline='\n', data=GRADE_PY)
    (t / "tests" / "scan.py").write_text(newline='\n', data=SCAN_PY)
    for rel, body in feature_tests.items():
        p = t / "tests" / "feature" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, newline='\n')
    shutil.copytree(repo_dir / test_dir, t / "tests" / "regression", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (t / "tests" / "fail_to_pass.json").write_text(newline='\n', data=json.dumps(f2p, indent=1))
    (t / "tests" / "pass_to_pass.json").write_text(newline='\n', data=json.dumps(p2p, indent=1))
    for s in ("solution/solve.sh", "tests/test.sh"):
        (t / s).chmod(0o755)
    return t
