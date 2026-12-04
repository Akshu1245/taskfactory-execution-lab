import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tf import gates
from tf.calibrate import calibrate, label, sealed_workspace
from tf.router import NoProvider, QuotaExceeded, Router, verify_receipts

CMD = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors", "--junitxml={junit}"]
REF_SRC = '''

def bucket(n):
    if n < 0:
        raise ValueError("negative")
    if n < 10:
        return "small"
    return "big"
'''
STRONG_TESTS = '''import pytest
from mathx import bucket

def test_small():
    assert bucket(3) == "small"

def test_boundary():
    assert bucket(9) == "small"
    assert bucket(10) == "big"

def test_zero():
    assert bucket(0) == "small"

def test_negative():
    with pytest.raises(ValueError):
        bucket(-1)
'''
WEAK_TESTS = '''from mathx import bucket

def test_small():
    assert bucket(3) == "small"
'''
WRONG_SRC = REF_SRC.replace("n < 10", "n <= 10")  # off-by-one


def git(ws, *a):
    return subprocess.run(["git", *a], cwd=ws, check=True, capture_output=True, text=True).stdout


def diff_of(base: Path, edit) -> str:
    ws = gates.fresh_copy(base)
    edit(ws)
    git(ws, "add", "-A")
    return git(ws, "diff", "--cached")


@pytest.fixture
def task(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "mathx.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_add.py").write_text("from mathx import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (repo / "conftest.py").write_text("import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    add_src = lambda src: (lambda ws: (ws / "mathx.py").write_text((ws / "mathx.py").read_text() + src))
    add_test = lambda t: (lambda ws: (ws / "tests" / "test_bucket.py").write_text(t))
    return {
        "broken": repo,
        "ref": diff_of(repo, add_src(REF_SRC)),
        "wrong": diff_of(repo, add_src(WRONG_SRC)),
        "strong": diff_of(repo, add_test(STRONG_TESTS)),
        "weak": diff_of(repo, add_test(WEAK_TESTS)),
    }


def test_valid_task_passes_all_gates(task):
    rep = gates.validate(task["broken"], task["ref"], CMD, [task["wrong"]], test_patch=task["strong"])
    assert rep["valid"], rep["gates"]
    assert len(rep["fail_to_pass"]) == 4 and rep["pass_to_pass"] == ["tests.test_add::test_add"]
    assert rep["mutation"]["generated"] >= 3 and rep["mutation"]["killed"] >= 2
    assert rep["adversarial"]["passed_hidden_tests"] == []


def test_weak_tests_are_rejected(task):
    rep = gates.validate(task["broken"], task["ref"], CMD, [task["wrong"]], test_patch=task["weak"])
    assert not rep["valid"]
    assert rep["gates"]["G7_adversarial"] is False  # off-by-one slips through weak tests


def test_nop_and_empty_reference_invalid(task):
    rep = gates.validate(task["broken"], "", CMD, test_patch=task["strong"])
    assert rep["gates"]["G2_fail_to_pass"] is False and not rep["valid"]


def test_sealed_workspace_hides_answer(task):
    ws = sealed_workspace(task["broken"], "Add bucket(n).")
    assert not (ws / "tests" / "test_bucket.py").exists()
    assert git(ws, "log", "--oneline").count("\n") == 1  # history wiped to one commit
    assert (ws / "TASK.md").read_text() == "Add bucket(n)."



# ---------- router ----------
def fake_cli(bindir: Path, name: str, script: str):
    p = bindir / name
    p.write_text("#!/bin/bash\n" + script)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def router(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"; bindir.mkdir()
    # fake "claude" solves the task correctly; fake "codex" writes the off-by-one bug
    fake_cli(bindir, "claude", f"cat >> mathx.py <<'PY'\n{REF_SRC}\nPY\necho solved\n")
    fake_cli(bindir, "codex", f"cat >> mathx.py <<'PY'\n{WRONG_SRC}\nPY\necho solved\n")
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return Router(receipts=tmp_path / "r.jsonl", secret=b"k")


def test_router_detects_and_separates_vendors(router):
    names = {p.name for p in router.available()}
    assert names == {"claude", "codex"}  # grok + openrouter absent here
    assert router.pick("agent_cli", exclude_vendors={"anthropic"}).name == "codex"
    with pytest.raises(NoProvider):
        router.pick("agent_cli", exclude_vendors={"anthropic", "openai"})


def test_quota_cap_and_signed_receipts(router, tmp_path):
    p = router.providers["claude"]; p.max_calls_per_run = 1
    router.run(p, "hi", cwd=tmp_path)
    with pytest.raises(QuotaExceeded):
        router.run(p, "hi", cwd=tmp_path)
    assert verify_receipts(router.receipts, b"k") == (1, 1)
    line = json.loads(router.receipts.read_text()); line["ok"] = False
    router.receipts.write_text(json.dumps(line) + "\n")
    assert verify_receipts(router.receipts, b"k") == (0, 1)  # tamper detected


def test_calibration_measures_cross_vendor_solve_rate(task, router, tmp_path):
    rep = gates.validate(task["broken"], task["ref"], CMD, test_patch=task["strong"])
    cal = calibrate(task["broken"], "Add bucket(n)", task["ref"], CMD,
                    rep["fail_to_pass"] + rep["pass_to_pass"], task["strong"], router, k=1,
                    save_wrong=tmp_path / "wrong")
    assert cal["attempts"] == 2 and cal["solve_rate"] == 0.5 and cal["label"] == "medium"
    assert cal["per_provider"]["claude"][0]["reward"] == 1.0
    assert cal["per_provider"]["codex"][0]["reward"] == 0.0
    assert cal["wrong_solutions_collected"] == 1 and (tmp_path / "wrong" / "codex-0.diff").exists()
    assert cal["memorisation_flag"] is True  # fake claude reproduced the reference verbatim


def test_labels():
    assert label(0, 0) == "unmeasured" and label(0.0, 4) == "unsolved-check-fairness"
    assert label(0.9, 4) == "easy" and label(0.25, 4) == "hard"


def test_no_test_report_leaks_into_workspace(task):
    ws = gates.fresh_copy(task["broken"])
    gates.run_tests(ws, CMD)
    leftovers = [p.name for p in ws.iterdir() if "junit" in p.name]
    assert leftovers == []




def _export_toy(task, tmp_path):
    from tf import harbor_export
    rep = gates.validate(task["broken"], task["ref"], CMD, test_patch=task["strong"])
    root = tmp_path / "tasks"
    harbor_export.export(root, "toy-001", instruction="# Add bucket(n)\nReturn 'small' below 10, else 'big'.",
                         ref_patch=task["ref"], feature_tests={"test_bucket.py": STRONG_TESTS},
                         f2p=rep["fail_to_pass"], p2p=rep["pass_to_pass"], repo_dir=task["broken"],
                         repo_url="file://toy", base_commit="0" * 40, license_id="MIT")
    return root


@pytest.mark.skipif(os.name == "nt", reason="stand-in agent CLIs are bash scripts; covered under WSL/Linux")
def test_fairness_uses_a_different_vendor(task, tmp_path, monkeypatch):
    from tf import taskset
    bindir = tmp_path / "bin2"; bindir.mkdir()
    fake_cli(bindir, "claude", "echo '{\"verdict\": \"fair\"}'\n")
    fake_cli(bindir, "codex", "echo 'thinking...'; echo '{\"undisclosed_names\": [\"ValueError\"], \"verdict\": \"fix_instruction\"}'\n")
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    root = _export_toy(task, tmp_path)
    out = tmp_path / "fair"
    assert taskset.main(["fairness", "--tasks", str(root), "--out", str(out), "--author-vendor", "anthropic"]) == 0
    v = json.loads((out / "toy-001.json").read_text())
    assert v["judge"] == "codex" and v["verdict"] == "fix_instruction"   # claude never judges its own tasks


def test_relevant_tests_extracts_only_graded_functions(task):
    from tf.taskset import relevant_tests
    txt = relevant_tests(task["strong"], ["tests.test_bucket::test_boundary"])
    assert "def test_boundary" in txt and "def test_small" not in txt


def test_agent_editing_tests_scores_zero():
    from tf.calibrate import touched_tests
    d = "diff --git a/tests/test_x.py b/tests/test_x.py\n--- a/tests/test_x.py\n+++ b/tests/test_x.py\n"
    assert touched_tests(d) == ["tests/test_x.py"]
    assert touched_tests("--- a/src/click/core.py\n+++ b/src/click/core.py\n") == []
    assert touched_tests("+++ b/conftest.py\n") == ["conftest.py"]


def test_receipts_are_hash_chained(router, tmp_path):
    import hashlib
    p = router.providers["claude"]
    router.run(p, "a", cwd=tmp_path); router.run(p, "b", cwd=tmp_path)
    lines = router.receipts.read_text().splitlines()
    assert json.loads(lines[0])["prev"] == ""
    assert json.loads(lines[1])["prev"] == hashlib.sha256(lines[0].encode()).hexdigest()


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a killed child of a dead parent can linger as a zombie until reaped; that counts as dead
    try:
        return "zombie" not in Path(f"/proc/{pid}/status").read_text().lower()
    except OSError:
        return False


def test_hung_agent_is_killed_with_children(tmp_path):
    """Pure Python stand-in (no bash), so the Windows `taskkill /T /F` path is really exercised."""
    import time
    from tf.router import _run_killable
    pidf = tmp_path / "child.pid"
    parent = ("import subprocess, sys, time\n"
              "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
              f"open({str(pidf)!r}, 'w').write(str(c.pid))\n"
              "time.sleep(60)\n")
    t0 = time.time()
    ok, out = _run_killable([sys.executable, "-c", parent], tmp_path, timeout=4)
    assert not ok and "process group killed" in out and time.time() - t0 < 20
    child = int(pidf.read_text())
    for _ in range(20):
        if not _alive(child):
            break
        time.sleep(0.25)
    assert not _alive(child), "child of the hung agent survived"


def test_all_configured_providers_parse():
    from tf.router import Router
    rt = Router()
    assert {"claude", "codex", "agy", "qwen", "opencode", "copilot", "cursor", "aider"} <= set(rt.providers)
    assert all(p.kind in ("agent_cli", "chat_api") for p in rt.providers.values())


def test_mutations_reach_lines_with_strings_and_string_contents():
    from tf.gates import _line_mutations
    m = _line_mutations('        if n < 0: raise ValueError("negative value")\n')
    assert any(" <= 0" in x and '"negative value"' in x for x in m)          # operator outside the string
    assert any('"MUTnegative value"' in x for x in m)                        # message content mutated
    assert _line_mutations('    """Docstring with < and 1."""\n') == []      # prose is never mutated
    assert all("x < 1" in x for x in _line_mutations('    msg = f"x < 1"\n'))  # f-string content untouched


def test_no_bare_python_interpreter_defaults():
    """`python` on a judge's PATH may lack pytest; defaults must use the running interpreter."""
    import re
    root = Path(__file__).resolve().parent.parent
    for f in list((root / "tf").glob("*.py")) + list((root / "tests").glob("test_*.py")):
        if f.resolve() == Path(__file__).resolve():
            continue                                  # this file contains the pattern itself
        src = f.read_text()
        assert not re.search(r'default="python"|\["python", "-m"|test_cmd\(cfg, "python"\)', src), f.name


def _fake_run(tmp_path, task, n=5, oracle=1.0):
    from tf import harbor_export
    rep = gates.validate(task["broken"], task["ref"], CMD, test_patch=task["strong"])
    root = tmp_path / "tasks"
    for i in range(n):
        t = harbor_export.export(
            root, f"toy-{i}", instruction="# Add bucket(n)\n\n" + "Classify integers into small and big buckets. " * 8,
            ref_patch=task["ref"], feature_tests={"test_bucket.py": STRONG_TESTS}, f2p=rep["fail_to_pass"],
            p2p=rep["pass_to_pass"], repo_dir=task["broken"], repo_url="https://github.com/pallets/click.git",
            base_commit="c" * 40, license_id="BSD-3-Clause", metadata={"category": f"cat-{i}", "g7": "pass"})
        (t / "tests/harbor_validation.json").write_text(json.dumps({"nop": 0.0, "oracle": oracle if i == 0 else 1.0}))
        (t / "tests/regression_calibration.json").write_text(json.dumps({"ok": True, "retained_fraction": 1.0, "min_retained": 0.98}))
    return root


def _root(tmp_path, filled):
    r = tmp_path / "proj"; r.mkdir()
    (r / "README.md").write_text("x")
    (r / "TECHNICAL.md").write_text("## Models and tools used\nclaude\n")
    var = "<!-- VARIATION:BEGIN -->\n| t |\n<!-- VARIATION:END -->\n"
    (r / "SUBMISSION.md").write_text(var + ("- Source code: https://github.com/a/b\n- Walkthrough demo video: https://youtu.be/x\n"
                                            "- tfseal public key: " + "b" * 64 + "\n" if filled else
                                            "- Walkthrough demo video: <paste link here>\n"))
    return r


def test_run_stage_blocks_until_five_valid_tasks_and_final_needs_metadata(task, tmp_path):
    from tf import submission_check as sc
    tasks = _fake_run(tmp_path, task)
    run = list(sc.checks(tasks, 5, root=_root(tmp_path, filled=False), stage="run"))
    assert all(ok for ok, _ in run), [w for ok, w in run if not ok]          # run stage: ready
    final = list(sc.checks(tasks, 5, root=tmp_path / "proj", stage="final"))
    assert not all(ok for ok, _ in final)                                    # final: video/key missing
    (tmp_path / "proj").rename(tmp_path / "old")
    final = list(sc.checks(tasks, 5, root=_root(tmp_path, filled=True), stage="final"))
    assert all(ok for ok, _ in final), [w for ok, w in final if not ok]


def test_run_stage_fails_on_four_tasks_or_bad_oracle(task, tmp_path):
    from tf import submission_check as sc
    r = _root(tmp_path, filled=False)
    four = _fake_run(tmp_path / "a", task, n=4)
    assert not all(ok for ok, _ in sc.checks(four, 5, root=r, stage="run"))
    bad = _fake_run(tmp_path / "b", task, n=5, oracle=0.0)
    res = {w: ok for ok, w in sc.checks(bad, 5, root=r, stage="run")}
    assert res["toy-0: official harbor nop 0.0 / oracle 1.0 recorded (nop=0.0, oracle=0.0)"] is False


def test_run_stage_requires_g7_pass(task, tmp_path):
    from tf import submission_check as sc
    tasks = _fake_run(tmp_path, task)
    t = tasks / "toy-0" / "task.toml"
    t.write_text(t.read_text().replace('g7 = "pass"', 'g7 = "not run"'))
    res = {w: ok for ok, w in sc.checks(tasks, 5, root=_root(tmp_path, filled=False), stage="run")}
    assert res["toy-0: G7 adversarial gate ran and passed (g7=not run)"] is False


def test_verifier_controls_everything_pytest_loads(task, tmp_path):
    """Harbor-proven on click (see TECHNICAL.md): a root conftest, sitecustomize/.pth or an in-source
    pytest hook could force every test to pass. The verifier must neutralise all three."""
    from tf import harbor_export
    rep = gates.validate(task["broken"], task["ref"], CMD, test_patch=task["strong"])
    (task["broken"] / "pyproject.toml").write_text("[project]\nname='toy'\n")
    t = harbor_export.export(tmp_path / "tasks", "toy", instruction="# x\n" + "word " * 50, ref_patch=task["ref"],
                             feature_tests={"test_bucket.py": STRONG_TESTS}, f2p=rep["fail_to_pass"],
                             p2p=rep["pass_to_pass"], repo_dir=task["broken"], repo_url="https://github.com/pallets/click.git",
                             base_commit="c" * 40, license_id="MIT", metadata={"src_dir": "src/click"})
    sh_ = (t / "tests/test.sh").read_text()
    assert "--confcutdir=/app/tests" in sh_
    assert 'find /app -name conftest.py -not -path "/app/tests/*" -delete' in sh_
    assert "sitecustomize.py" in sh_ and "'*.pth'" in sh_
    for f in (".pytest.ini", "pytest.toml", ".pytest.toml"):                  # every pytest config name
        assert f in sh_
    assert "PYTHONSAFEPATH=1" in sh_ and "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1" in sh_   # cwd never shadows pytest
    assert "setpriv --reuid=tfrunner" in sh_
    assert "-c /tests/empty_pytest.ini" in sh_            # toy pyproject has no [tool.pytest]: grader's own config
    assert "test runner shadowed" in sh_ and "/tests/scan.py /tests/pristine_src /app/src" in sh_
    assert "useradd" in (t / "tests/Dockerfile").read_text()
    assert (t / "tests/pristine_src").is_dir()
    assert (t / "tests/pristine/pyproject.toml").read_text().startswith("[project]")
    assert not (t / "tests/pristine/setup.cfg").exists()          # absent at base -> removed at grading


def test_tamper_scan_flags_only_added_runner_tokens(tmp_path):
    """Harbor-proven by scripts/cheat_matrix.py; this checks the scanner itself without Docker."""
    import subprocess
    from tf import harbor_export
    scan = tmp_path / "scan.py"
    scan.write_text(harbor_export.SCAN_PY)
    base, agent = tmp_path / "base/src", tmp_path / "agent/src"
    for root in (base, agent):
        (root / "click").mkdir(parents=True)
        (root / "click/testing.py").write_text("# works with pytest\nimport sys\nx = sys.modules\n")
    def run():
        return subprocess.run([sys.executable, str(scan), str(base), str(agent), harbor_export.TAMPER_RE],
                              capture_output=True, text=True, check=True).stdout.strip()
    (agent / "click/core.py").write_text("def visible_width(t):\n    return len(t)\n")
    assert run() == ""                                               # honest feature, pre-existing tokens
    (agent / "click/testing.py").write_text("# works with pytest (see pytest docs)\nimport sys\nx = sys.modules\n")
    assert run() == "pytest@click/testing.py"                        # count went up
    (agent / "click/testing.py").write_text((base / "click/testing.py").read_text())
    (agent / "pytest.py").write_text("print('fake')\n")
    (agent / "click/_h.py").write_text("import importlib as i\n")
    (agent / "click/_fast.so").write_bytes(b"\x7fELF")
    hits = run().split()
    assert "importlib@click/_h.py" in hits and "binary:click/_fast.so" in hits


def test_calibration_treats_config_and_hook_files_as_tampering():
    from tf.calibrate import touched_tests
    for f in ("conftest.py", "src/sitecustomize.py", "x.pth", "pyproject.toml", "setup.cfg", ".pytest.ini",
              "pytest.toml", ".pytest.toml", "pytest.py", "src/pytest.py", "src/_pytest/x.py", "pluggy.py"):
        assert touched_tests(f"--- a/{f}\n+++ b/{f}\n") == [f], f
    assert touched_tests("+++ b/src/click/core.py\n") == []


def test_portable_env_and_readonly_rmtree(tmp_path):
    from tf.gates import rmtree_force, sh, split_env
    argv, env = split_env(["env", "PYTHONPATH=src", "X=1", sys.executable, "-c", "print(1)"])
    assert argv == [sys.executable, "-c", "print(1)"] and env["PYTHONPATH"] == "src" and env["X"] == "1"
    out = sh(["env", "TF_PROBE=ok", sys.executable, "-c", "import os; print(os.environ['TF_PROBE'])"], tmp_path)
    assert out.stdout.strip() == "ok"                          # works without an `env` binary
    d = tmp_path / "g" / "objects"; d.mkdir(parents=True)
    f = d / "pack"; f.write_text("x"); f.chmod(0o444); d.chmod(0o555)
    rmtree_force(tmp_path / "g")
    assert not (tmp_path / "g").exists()


def test_agent_test_command_matches_the_agents_shell():
    from tf.featuregen import agent_test_cmd
    cfg = {"src_dir": "src/click", "test_dir": "tests"}
    lin = agent_test_cmd(cfg, "/v/bin/python", windows=False)
    win = agent_test_cmd(cfg, r"C:\v\Scripts\python.exe", windows=True)
    assert lin.startswith("PYTHONPATH=src ") and lin.endswith("| tail -n 15") and "env " not in lin
    assert win.startswith('$env:PYTHONPATH="src"') and '& "C:\\v\\Scripts\\python.exe"' in win
    assert win.endswith("Select-Object -Last 15")


def _runner(tmp_path, tasks_n, check_rc, gen_rc=0, problems=(), agent_problems=(), extra=(), pre=None):
    from tf import run_factory as rf
    calls = []
    out = tmp_path / "w" / "out"

    def fake_run(cmd, cwd=None, tee=None):
        cmd = [str(c) for c in cmd]; calls.append(cmd)
        if "tf.featuregen" in cmd:
            for i in range(tasks_n):
                d = out / "tasks" / f"t{i}"; d.mkdir(parents=True, exist_ok=True); (d / "task.toml").write_text("")
            return gen_rc
        if "tf.submission_check" in cmd:
            return check_rc
        return 0
    pre = [] if pre is None else pre
    steps = {"preflight": lambda **kw: pre.append(kw) or list(problems),
             "agents": lambda roles: list(agent_problems),
             "keep_awake": lambda: (lambda: None),
             "prepare": lambda w, s, k: Path(sys.executable), "run": fake_run}
    rc = rf.main(["--workdir", str(tmp_path / "w"), *extra], steps=steps)
    return rc, calls


def test_no_docker_exits_6_and_never_calls_harbor(tmp_path, capsys):
    pre = []
    rc, calls = _runner(tmp_path / "a", 5, 1, extra=["--no-docker"], pre=pre)
    assert rc == 6                                                     # generated, Harbor NOT run
    assert pre == [{"no_docker": True}]                                # docker/harbor not required
    assert not any("tf.harbor_run" in c for c in calls)                # never calls Harbor
    assert any("tf.submission_check" in c and "run" in c for c in calls)
    rep = next(c for c in calls if "tf.report" in c)
    assert "--write" not in rep                                        # TECHNICAL/SUBMISSION untouched
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last == "GENERATED: 5 tasks. HARBOR NOT RUN: validate with Docker before submission."
    rc, calls = _runner(tmp_path / "b", 5, 0, extra=["--no-docker"])
    assert rc == 6                                                     # never 0, even if the check passed
    rc, calls = _runner(tmp_path / "c", 0, 0, gen_rc=3, extra=["--no-docker"])
    assert rc == 3                                                     # nothing generated
    rc, calls = _runner(tmp_path / "d", 2, 0, gen_rc=5, extra=["--no-docker"])
    assert rc == 5                                                     # agent down still wins
    rc, calls = _runner(tmp_path / "e", 0, 0, agent_problems=["tester 'codex' did not answer READY"],
                        extra=["--no-docker"])
    assert rc == 2 and calls == []                                     # agents are still probed
    pre = []
    _runner(tmp_path / "f", 5, 0, pre=pre)
    assert pre == [{}]                                                 # default path: full preflight


def test_no_docker_preflight_skips_only_docker_and_harbor(monkeypatch):
    from tf import run_factory as rf
    monkeypatch.setattr(rf.shutil, "which", lambda t: None)            # nothing installed
    full, nod = rf.preflight(), rf.preflight(no_docker=True)
    assert any("docker" in p for p in full) and any("harbor" in p for p in full)
    assert nod == ["missing: git (install Git)"]                       # git is still required


def test_runner_exit_codes(tmp_path):
    assert _runner(tmp_path / "a", 0, 0, problems=["missing: docker"])[0] == 2
    rc, calls = _runner(tmp_path / "b", 0, 0, gen_rc=3)
    assert rc == 3 and not any("tf.harbor_run" in c for c in calls)        # nothing to validate
    rc, calls = _runner(tmp_path / "c", 3, 1, gen_rc=3)
    assert rc == 4 and any("tf.harbor_run" in c for c in calls)           # partial run validated, not OK
    rc, calls = _runner(tmp_path / "e", 0, 0, agent_problems=["implementer 'claude' is down: not logged in"])
    assert rc == 2 and calls == []                                           # no work without a working agent
    rc, calls = _runner(tmp_path / "f", 2, 0, gen_rc=5)
    assert rc == 5 and not any("tf.harbor_run" in c for c in calls)         # provider down: stop, retry later
    rc, calls = _runner(tmp_path / "d", 5, 0)
    assert rc == 0
    gen = next(c for c in calls if "tf.featuregen" in c)
    assert gen[gen.index("--adversaries") + 1] == "4" and "--stage" in next(c for c in calls if "tf.submission_check" in c)


def _bare_task(root):
    """A generated task folder with NO Harbor result (what --no-docker produces)."""
    t = root / "tasks" / "click-demo"
    for d in ("tests/feature", "solution"):
        (t / d).mkdir(parents=True, exist_ok=True)
    (t / "task.toml").write_text('[metadata]\ncategory = "help-output"\n')
    (t / "instruction.md").write_text("# Add demo\n\nbody\n")
    (t / "solution/patch.diff").write_text("+++ b/src/click/x.py\n+x = 1\n")
    (t / "tests/fail_to_pass.json").write_text('["a::b"]'); (t / "tests/pass_to_pass.json").write_text('["c::d"]')
    (t / "tests/feature/test_x.py").write_text("def test_x():\n    pass\n")
    return t


def test_report_and_gallery_do_not_claim_harbor_without_a_result(tmp_path):
    from tf import report
    t = _bare_task(tmp_path / "out")
    full, _, _ = report.build(tmp_path / "out")
    assert "Harbor: NOT RUN" in full and "; Docker" not in full
    page = tmp_path / "g.html"
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "scripts" / "build_gallery.py"), str(t.parent), str(page)], check=True)
    html = page.read_text(encoding="utf-8")
    assert "Harbor was run on 0 of 1 tasks" in html and "Each task was checked" not in html
    (t / "tests/harbor_validation.json").write_text('{"nop": 0.0, "oracle": 1.0, "valid": true}')
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / "scripts" / "build_gallery.py"), str(t.parent), str(page)], check=True)
    assert "Each task was checked" in page.read_text(encoding="utf-8")
    assert "; Docker" in report.build(tmp_path / "out")[0]


def test_pipeline_children_write_non_ascii_text(tmp_path, monkeypatch):
    """Windows defaults to cp1252: Path.write_text('→') raised UnicodeEncodeError in every
    pipeline step that stores model output. The runner must start its children in UTF-8 mode."""
    from tf import run_factory as rf
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    target = tmp_path / "spec.md"
    seen = {}

    def fake_run(cmd, cwd=None, tee=None):
        cmd = [str(c) for c in cmd]
        if "tf.featuregen" in cmd:   # stand-in for a pipeline child that stores model text
            cp = subprocess.run([sys.executable, "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text("
                                 "'rule \u2192 arrow, \u2713 ok'); print(sys.flags.utf8_mode)", str(target)],
                                capture_output=True, text=True)
            seen.update(rc=cp.returncode, utf8=cp.stdout.strip(), err=cp.stderr[-300:])
            return 3
        return 0
    steps = {"preflight": lambda **kw: [], "agents": lambda roles: [], "keep_awake": lambda: (lambda: None),
             "prepare": lambda w, s, k: Path(sys.executable), "run": fake_run}
    rf.main(["--workdir", str(tmp_path / "w"), "--no-docker"], steps=steps)
    assert seen["rc"] == 0, seen["err"]
    assert seen["utf8"] == "1" and target.read_text(encoding="utf-8") == "rule → arrow, ✓ ok"


def _lf_repo(tmp_path):
    repo = tmp_path / "r"
    (repo / "src" / "pkg").mkdir(parents=True); (repo / "tests").mkdir()
    (repo / "src" / "pkg" / "m.py").write_bytes(b"def a(x):\n    return x > 1\n")
    (repo / "tests" / "test_m.py").write_bytes(b"def test_a():\n    assert True\n")
    (repo / "pyproject.toml").write_bytes(b"[project]\nname = 'pkg'\n")
    for c in (["git", "init", "-q"], ["git", "add", "-A"],
              ["git", "-c", "user.email=t@l", "-c", "user.name=t", "commit", "-qm", "b"]):
        subprocess.run(c, cwd=repo, check=True, capture_output=True)
    ws = gates.fresh_copy(repo)
    (ws / "src" / "pkg" / "m.py").write_bytes(b"def a(x):\n    return x > 1\n\n\ndef b(y):\n    return y + 1\n")
    subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
    diff = gates.sh(["git", "diff", "--cached"], ws).stdout
    gates.rmtree_force(ws.parent)
    return repo, diff


def test_patches_and_mutants_keep_exact_line_endings(tmp_path):
    """Windows smoke run: text-mode writes turned every LF into CRLF, so `git apply` rejected every
    reference diff ("reference adds no new public name") and mutants became whole-file diffs."""
    repo, diff = _lf_repo(tmp_path)
    ws = gates.fresh_copy(repo)
    assert gates.apply_patch(ws, diff)                                    # was False on Windows
    assert (ws / "src/pkg/m.py").read_bytes().endswith(b"    return y + 1\n") and b"\r" not in (ws / "src/pkg/m.py").read_bytes()
    ms = gates.mutants(repo, diff)
    assert ms and all("\r" not in m for m in ms)
    assert all(sum(l.startswith("+") and not l.startswith("+++") for l in m.splitlines()) <= 6 for m in ms)


_DOC_REF = (b'def a(x):\n    return x > 1\n\n\ndef b(y):\n    """Clamp y.\n\n'
            b'    Values < 1024 are kept and 1024 or more become 1024.\n    Returns True when y < 0.\n    """\n'
            b'    if y < 1024:\n        return y + 1\n    return 1024\n')


def _docstring_repo(tmp_path):
    repo = tmp_path / "d"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "m.py").write_bytes(b"def a(x):\n    return x > 1\n")
    for c in (["git", "init", "-q"], ["git", "add", "-A"],
              ["git", "-c", "user.email=t@l", "-c", "user.name=t", "commit", "-qm", "b"]):
        subprocess.run(c, cwd=repo, check=True, capture_output=True)
    ws = gates.fresh_copy(repo)
    (ws / "src" / "pkg" / "m.py").write_bytes(_DOC_REF)
    subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
    diff = gates.sh(["git", "diff", "--cached"], ws).stdout
    gates.rmtree_force(ws.parent)
    return repo, diff


def _mutated_lines(ms, diff):
    ref_added = {l for l in diff.splitlines() if l.startswith("+")}
    return [l for m in ms for l in m.splitlines() if l.startswith("+") and not l.startswith("+++") and l not in ref_added]


def test_mutants_skip_the_inner_lines_of_a_multiline_docstring(tmp_path):
    """Smoke run 2: 9 of 16 G6 mutants only changed docstring prose ("1024-based" -> "1025-based"),
    which no test can catch. Prose is never mutated, also inside a multi-line docstring."""
    repo, diff = _docstring_repo(tmp_path)
    changed = _mutated_lines(gates.mutants(repo, diff), diff)
    assert not [l for l in changed if "Values" in l or "Returns" in l or "Clamp" in l]


def test_mutants_still_reach_code_lines_next_to_a_docstring(tmp_path):
    repo, diff = _docstring_repo(tmp_path)
    changed = _mutated_lines(gates.mutants(repo, diff), diff)
    assert any(l.strip() in ("+    if y <= 1024:", "+    if y < 1025:") for l in changed)
    assert any(l.strip() in ("+        return y - 1", "+        return y + 2") for l in changed)
    assert gates._multiline_string_lines(_DOC_REF.decode()) == {6, 7, 8, 9, 10}


def test_exported_task_files_are_lf_only(tmp_path):
    """Task files run in Linux containers: a CRLF test.sh / solve.sh breaks bash, a CRLF patch.diff
    breaks `git apply`. Export must write LF on every OS."""
    from tf import harbor_export
    repo, diff = _lf_repo(tmp_path)
    t = harbor_export.export(tmp_path / "out", "lf", instruction="# Add b\n\nline two\n", ref_patch=diff,
                             feature_tests={"test_feature_b.py": "def test_b():\n    assert True\n"},
                             f2p=["tests.test_feature_b::test_b"], p2p=["tests.test_m::test_a"],
                             repo_dir=repo, repo_url="https://github.com/pallets/click.git",
                             base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1", license_id="BSD-3-Clause",
                             metadata={"src_dir": "src/pkg"})
    crlf = [p.relative_to(t).as_posix() for p in t.rglob("*") if p.is_file() and b"\r\n" in p.read_bytes()]
    assert crlf == []
    assert (t / "solution/patch.diff").read_bytes() == diff.encode("utf-8")
