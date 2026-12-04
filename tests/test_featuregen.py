import json, os, stat, subprocess, sys, textwrap
from pathlib import Path

import pytest

from tf import featuregen

IMPL = '''

def bucket(n):
    """Classify n as small (< 10) or big."""
    if n < 0:
        raise ValueError("negative")
    if n < 10:
        return "small"
    return "big"
'''
TESTS = '''import pytest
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


def test_contradicts_spec():
    assert bucket(100) == "huge"
'''
IDEAS = [
    {"id": "bucket", "category": "option-rules", "title": "Add bucket()",
     "summary": "Classify numbers.", "public_api": ["bucket(n) -> str"],
     "rules": ["n < 10 is 'small'", "n >= 10 is 'big'", "negative n raises ValueError"],
     "files": ["src/mathx/__init__.py"]},
    {"id": "moon", "category": "terminal-ui", "title": "Unrealistic moon_phase()",
     "summary": "Not a click feature.", "public_api": ["moon_phase(date)"], "rules": ["returns phase"], "files": []},
    {"id": "old-add", "category": "help-output", "title": "Add add()",
     "summary": "Already exists.", "public_api": ["add(a, b)"], "rules": ["adds"], "files": []},
]
FAKE = f'''#!{sys.executable}
import json, pathlib, sys
p = " ".join(sys.argv[1:]).lower()
cwd = pathlib.Path(".")
if "red-teamer" in p:
    import os
    if os.environ.get("TF_FAKE_ADVERSARY_DOWN") == "1":
        sys.exit(1)                                   # adversary CLI down: no patch at all
    f = cwd / "src" / "mathx" / "__init__.py"
    good = os.environ.get("TF_FAKE_ADVERSARY_GOOD") == "1"
    f.write_text(f.read_text() + ({json.dumps(IMPL)} if good else {json.dumps(IMPL)}.replace("n < 10", "n <= 10")))
elif "you review a feature specification" in p:
    spec = (cwd / "SPEC.md").read_text()
    verdict = "reject" if "Unrealistic" in spec else "accept"
    (cwd / "REVIEW.json").write_text(json.dumps(dict(verdict=verdict, problems=["unrealistic"] if verdict == "reject" else [], revised=None)))
elif "ideas.json" in p:
    (cwd / "IDEAS.json").write_text({json.dumps(json.dumps(IDEAS))})
elif "you must not implement it" in p:
    (cwd / "tests" / "test_feature_bucket.py").write_text({json.dumps(TESTS)})
elif "implementing a new feature" in p:
    f = cwd / "src" / "mathx" / "__init__.py"; f.write_text(f.read_text() + {json.dumps(IMPL)})
print("done")
'''


def git(ws, *a):
    return subprocess.run(["git", *a], cwd=ws, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def toy(tmp_path, monkeypatch):
    repo = tmp_path / "toy"
    (repo / "src" / "mathx").mkdir(parents=True); (repo / "tests").mkdir()
    (repo / "src" / "mathx" / "__init__.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_add.py").write_text("from mathx import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    head = git(repo, "rev-parse", "HEAD").strip()
    cfg = tmp_path / "toy.toml"
    cfg.write_text(textwrap.dedent(f'''
        name = "toy"
        url = "https://example.invalid/toy.git"
        base_commit = "{head}"
        license = "MIT"
        src_glob = "src/mathx/*.py"
        src_dir = "src/mathx"
        test_dir = "tests"
        categories = ["option-rules: rules", "help-output: help"]
    '''))
    bindir = tmp_path / "bin"; bindir.mkdir()
    for name in ("claude", "codex"):
        f = bindir / name; f.write_text(FAKE); f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return repo, cfg, tmp_path


def test_featuregen_end_to_end(toy):
    repo, cfg, tmp = toy
    out = tmp / "out"
    rc = featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                          "--out", str(out), "--want", "1", "--ideator", "claude", "--implementer", "claude"])
    assert rc == 0
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["old-add"]["status"] == "rejected" and "no new public name" in rows["old-add"]["reason"]
    b = rows["bucket"]
    assert b["status"] == "accepted", b
    assert b["tester"] == "codex"                       # tests written by a different vendor
    assert b["dropped_tests"] == "1"                    # contradicting test removed, not edited
    assert int(b["f2p"]) == 4
    t = out / "tasks" / "toy-bucket"
    assert "test_contradicts_spec" not in (t / "tests/feature/test_feature_bucket.py").read_text()
    assert "tests/" not in (t / "solution/patch.diff").read_text()
    toml = (t / "task.toml").read_text()
    assert 'environment_mode = "separate"' in toml and 'base_commit = "' in toml
    assert "bucket" in (t / "instruction.md").read_text()
    assert len(json.loads((t / "tests/fail_to_pass.json").read_text())) == 4
    assert json.loads((t / "tests/pass_to_pass.json").read_text()) == ["tests.test_add::test_add"]


def test_rerun_is_resumable_and_spends_no_quota(toy):
    repo, cfg, tmp = toy
    out = tmp / "out"
    args = ["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
            "--out", str(out), "--want", "1"]
    featuregen.main(args)
    n = len((out / "receipts.jsonl").read_text().splitlines())
    featuregen.main(args)
    assert len((out / "receipts.jsonl").read_text().splitlines()) == n


def test_refuses_wrong_or_dirty_checkout(toy):
    repo, cfg, tmp = toy
    (repo / "stray.txt").write_text("x")
    with pytest.raises(SystemExit, match="not clean"):
        featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--out", str(tmp / "o")])


def test_class_based_test_ids_are_counted():
    from tf.featuregen import _in_file
    assert _in_file("tests.test_feature_x.TestRules::test_a", "tests/test_feature_x.py")
    assert _in_file("tests.test_feature_x::test_a", "tests/test_feature_x.py")
    assert not _in_file("tests.test_feature_xy::test_a", "tests/test_feature_x.py")


def test_prune_removes_methods_and_empty_classes():
    from tf.featuregen import prune_tests
    src = ("class TestA:\n    def test_keep(self):\n        pass\n\n    def test_bad(self):\n        pass\n\n\n"
           "class TestB:\n    def test_bad2(self):\n        pass\n\n\ndef test_top():\n    pass\n")
    out = prune_tests(src, {"test_bad", "test_bad2"})
    assert "test_keep" in out and "test_bad(" not in out and "TestB" not in out and "test_top" in out


def test_novelty_ignores_plain_words(tmp_path):
    from tf.featuregen import new_names
    repo = tmp_path / "r"; (repo / "src" / "m").mkdir(parents=True)
    (repo / "src" / "m" / "a.py").write_text("def existing_fn(x):\n    return x\n")
    git(repo, "init", "-q"); git(repo, "add", "-A"); git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b")
    idea = {"public_api": ["existing_fn(x, strict=False) -> returns uppercase string always",
                           "NewWidget(width: int)"]}
    names = new_names(idea, repo, {"src_dir": "src/m"})
    assert "NewWidget" in names and "strict" in names
    assert not {"returns", "uppercase", "string", "always"} & set(names)


def test_impl_novelty_counts_new_kwarg_and_catches_upstream(tmp_path):
    from tf.featuregen import impl_novelty
    repo = tmp_path / "r"; (repo / "src" / "m").mkdir(parents=True)
    (repo / "src" / "m" / "a.py").write_text("def existing_fn(x):\n    return x\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    git(repo, "branch", "upstream-main")
    cfg = {"src_dir": "src/m", "upstream_ref": "upstream-main"}
    # 1. a new keyword parameter on an existing function counts as a new public name
    kw = ("--- a/src/m/a.py\n+++ b/src/m/a.py\n@@ -1,2 +1,2 @@\n"
          "-def existing_fn(x):\n+def existing_fn(x, strict_mode=False):\n     return x\n")
    ok, why, names = impl_novelty(kw, repo, cfg)
    assert ok and names == ["strict_mode"]
    # 2. a diff that adds no new public name fails (rename-only / internal change)
    internal = ("--- a/src/m/a.py\n+++ b/src/m/a.py\n@@ -1,2 +1,2 @@\n"
                " def existing_fn(x):\n-    return x\n+    return x + 0\n")
    ok, why, _ = impl_novelty(internal, repo, cfg)
    assert not ok and "no new public name" in why
    # 3. a name that exists on upstream main is rejected even though absent at base
    git(repo, "checkout", "-q", "upstream-main")
    (repo / "src" / "m" / "b.py").write_text("def confirmation_prompt(f):\n    return f\n")
    git(repo, "add", "-A"); git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "u")
    git(repo, "checkout", "-q", "-")   # back to the base commit
    dup = ("--- /dev/null\n+++ b/src/m/c.py\n@@ -0,0 +1,2 @@\n"
           "+def confirmation_prompt(f):\n+    return f\n")
    ok, why, _ = impl_novelty(dup, repo, cfg)
    assert not ok and "exist upstream" in why


def test_spec_review_rejects_before_spending_implementation(toy):
    repo, cfg, tmp = toy
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1"])
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["moon"]["status"] == "rejected" and rows["moon"]["reason"].startswith("spec review")
    assert rows["bucket"]["review"] == "accept" and rows["bucket"]["reviewer"] == "codex"
    assert not (out / "candidates" / "moon" / "ref.diff").exists()   # no implementation tokens spent


def test_replay_reverifies_without_any_model(toy, monkeypatch):
    repo, cfg, tmp = toy
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1"])
    monkeypatch.setenv("PATH", "/usr/bin:/bin")          # no agent CLI reachable any more
    assert featuregen.main(["replay", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                            "--out", str(out)]) == 0
    rows = list(__import__("csv").DictReader((out / "replay.csv").open()))
    assert [r["id"] for r in rows if r["status"] == "accepted"] == ["bucket"]


def test_impl_novelty_ignores_local_variables(tmp_path):
    """A diff whose only 'new name' is a local variable adds no public API: must be rejected."""
    from tf.featuregen import impl_novelty
    repo = tmp_path / "r"; (repo / "src" / "m").mkdir(parents=True)
    (repo / "src" / "m" / "a.py").write_text("def existing_fn(x):\n    return x\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    local_only = ("--- a/src/m/a.py\n+++ b/src/m/a.py\n@@ -1,2 +1,3 @@\n"
                  " def existing_fn(x):\n+    width_limit = 80\n     return x\n")
    ok, why, names = impl_novelty(local_only, repo, {"src_dir": "src/m"})
    assert not ok, names


def test_impl_novelty_multiline_signature_and_method(tmp_path):
    """New params on their own line, and new methods on existing classes, are public names."""
    from tf.featuregen import impl_novelty
    repo = tmp_path / "r"; (repo / "src" / "m").mkdir(parents=True)
    (repo / "src" / "m" / "a.py").write_text("class Thing:\n    def run(\n        self,\n        x,\n    ):\n        return x\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    d = ("--- a/src/m/a.py\n+++ b/src/m/a.py\n@@ -1,6 +1,10 @@\n class Thing:\n     def run(\n         self,\n"
         "         x,\n+        dry_run=False,\n     ):\n         return x\n+\n+    def describe_all(self):\n+        return 1\n")
    ok, why, names = impl_novelty(d, repo, {"src_dir": "src/m"})
    assert ok and set(names) == {"dry_run", "describe_all"}, (why, names)


def test_report_numbers_come_only_from_run_files(toy):
    from tf import report
    repo, cfg, tmp = toy
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1"])
    info = json.loads((out / "run_info.json").read_text())[-1]
    assert info["base_commit"] and info["roles"]["implementer"] == "claude"
    full, table, results = report.build(out)
    assert "| Ideas proposed | 3 |" in results and "| Accepted by all gates | 1 |" in results
    assert "spec review rejected 1" in results and "no new public API 1" in results
    # mutants caught surfaced per task; the string mutant of "negative" survives because the toy tests
    # never check the error message: the stronger mutation set exposes a real test weakness (6/7)
    assert "toy-bucket" in table and "| 6/7 |" in table
    assert "not run / not run" in table                       # harbor not run: shown, never invented


def test_g7_adversaries_run_and_are_caught(toy):
    repo, cfg, tmp = toy
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1"])
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["bucket"]["adversarial"] == "4/4 caught (4 attempted)", rows["bucket"]
    rep = json.loads((out / "candidates" / "bucket" / "report.json").read_text())
    assert rep["gates"]["G7_adversarial"] is True and len(list((out / "candidates" / "bucket" / "wrong").glob("*.diff"))) == 4


def test_g7_not_run_is_reported_not_passed(toy):
    repo, cfg, tmp = toy
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1", "--adversaries", "0"])
    rep = json.loads((out / "candidates" / "bucket" / "report.json").read_text())
    assert rep["gates"]["G7_adversarial"] is None
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["bucket"]["adversarial"] == "not run"


def test_g7_tolerates_an_adversary_that_failed_to_inject_a_bug(toy, monkeypatch):
    repo, cfg, tmp = toy
    monkeypatch.setenv("TF_FAKE_ADVERSARY_GOOD", "1")    # both "wrong" patches are actually correct
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1", "--adversaries", "2", "--max-adversarial-pass", "0.5"])
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["bucket"]["status"] == "rejected" and "G7" in rows["bucket"]["reason"]   # 2/2 passed > 0.5


def test_no_builtin_receipt_key(tmp_path, monkeypatch):
    from tf import router
    monkeypatch.delenv("TF_RECEIPT_KEY", raising=False)
    monkeypatch.setattr(router, "KEY_FILE", tmp_path / "k" / "receipt.key")
    k1 = router.receipt_key(); k2 = router.receipt_key()
    assert k1 == k2 and len(k1) == 64 and k1 != b"local-dev-key"
    if os.name == "nt":   # chmod is a no-op on Windows: an owner-only ACL is set instead
        acl = subprocess.run(["icacls", str(tmp_path / "k" / "receipt.key")], capture_output=True, text=True).stdout
        assert "Everyone" not in acl and "BUILTIN\\Users" not in acl, acl
    else:
        assert oct((tmp_path / "k" / "receipt.key").stat().st_mode)[-3:] == "600"
    assert "local-dev-key" not in (Path(router.__file__)).read_text()


def test_selection_prefers_unrepaired_and_distinct_code(tmp_path):
    from tf.featuregen import select
    out = tmp_path
    def mk(i, path, fn):
        d = out / "candidates" / i; d.mkdir(parents=True)
        (d / "ref.diff").write_text(f"+++ b/{path}\n@@ -1,1 +1,2 @@ def {fn}(x):\n+  pass\n")
        return {"id": i, "category": "option-rules", "title": i, "summary": "s", "rules": ["r"]}
    a, b, c = mk("a", "src/m/x.py", "f"), mk("b", "src/m/x.py", "f"), mk("c", "src/m/y.py", "g")
    cfg = {"category_keys": ["option-rules"]}
    assert [i["id"] for i in select([a, b], cfg, 1, out, repaired={"a"})] == ["b"]     # unrepaired wins
    assert [i["id"] for i in select([a, b, c], cfg, 2, out)][1] == "c"                  # different code wins


def test_regression_floor_rejects_hollowed_suite():
    from tf.harbor_run import regression_stats
    p2p = [f"tests.t::r{i}" for i in range(100)]
    got = {t: True for t in p2p[:97]} | {"tests.t::f1": False}
    st, kept, leaked = regression_stats(got, ["tests.t::f1"], p2p, skipped=0, min_retained=0.98)
    assert st["ok"] is False and "97.0%" in st["why"] and st["dropped"] == 3 and st["dropped_not_collected"] == 3
    got = {t: True for t in p2p}
    st, kept, _ = regression_stats(got, ["tests.t::f1"], p2p, skipped=0, min_retained=0.98)
    assert st["ok"] is True and st["retained_fraction"] == 1.0 and len(kept) == 100
    st, _, _ = regression_stats({}, ["tests.t::f1"], [], skipped=0)
    assert st["ok"] is False and st["why"] == "no regression tests available"
    st, _, leaked = regression_stats({"tests.t::f1": True, **{t: True for t in p2p}}, ["tests.t::f1"], p2p, 0)
    assert st["ok"] is False and leaked == ["tests.t::f1"]


def test_hostile_git_config_does_not_break_patches(toy, tmp_path, monkeypatch):
    """Judges' machines may force color, drop a/ b/ prefixes or require signed commits."""
    hostile = tmp_path / "gitconfig"
    hostile.write_text("[color]\n\tui = always\n\tdiff = always\n[diff]\n\tnoprefix = true\n"
                       "\tmnemonicPrefix = true\n[commit]\n\tgpgsign = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(hostile))
    repo, cfg, tmp = toy
    out = tmp / "out"
    assert featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                            "--out", str(out), "--want", "1", "--adversaries", "1", "--max-adversarial-pass", "0"]) == 0
    assert "\x1b[" not in (out / "candidates" / "bucket" / "ref.diff").read_text()


def test_replay_with_no_candidates_writes_empty_csv(toy):
    repo, cfg, tmp = toy
    out = tmp / "empty"; out.mkdir()
    assert featuregen.main(["replay", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                            "--out", str(out)]) == 3
    assert (out / "replay.csv").read_text().strip() == "id,status,reason"


def test_submission_check_rejects_placeholders_and_any_url(tmp_path):
    from tf import submission_check as sc
    (tmp_path / "TECHNICAL.md").write_text("Models and tools used\n")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "SUBMISSION.md").write_text("- Source code: https://github.com/x/y\n- Walkthrough demo video: <paste link here>\n"
                                            "- tfseal public key: <paste key>\n")
    res = {w: ok for ok, w in sc.checks(tmp_path / "none", 5, root=tmp_path)}
    assert res["SUBMISSION.md: walkthrough video link filled"] is False       # a repo URL alone is not a video link
    assert res["SUBMISSION.md: tfseal public key (64 hex chars) filled"] is False
    assert res["no placeholders left in SUBMISSION.md or TECHNICAL.md"] is False
    (tmp_path / "SUBMISSION.md").write_text("- Source code: https://github.com/x/y\n- Walkthrough demo video: https://youtu.be/abc\n"
                                            "- tfseal public key: " + "a" * 64 + "\n")
    res = {w: ok for ok, w in sc.checks(tmp_path / "none", 5, root=tmp_path)}
    assert res["SUBMISSION.md: walkthrough video link filled"] and res["SUBMISSION.md: tfseal public key (64 hex chars) filled"]


def test_g7_requested_but_not_demonstrated_rejects(toy, monkeypatch):
    repo, cfg, tmp = toy
    monkeypatch.setenv("TF_FAKE_ADVERSARY_DOWN", "1")
    out = tmp / "out"
    featuregen.main(["run", "--repo", str(cfg), "--checkout", str(repo), "--python", sys.executable,
                     "--out", str(out), "--want", "1"])
    rows = {r["id"]: r for r in __import__("csv").DictReader((out / "candidates.csv").open())}
    assert rows["bucket"]["status"] == "rejected"
    assert "G7_not_demonstrated (0 of 4" in rows["bucket"]["reason"], rows["bucket"]
    assert not (out / "tasks").exists()


def test_provider_down_stops_run_without_recording(tmp_path):
    """B3 (Windows test report): a signed-out / rate-limited / mis-flagged CLI used to be recorded as a
    rejected idea and skipped forever. Now the router raises ProviderDown and nothing is recorded."""
    import sys
    import pytest
    from tf.router import ProviderDown, Router, down_reason
    assert down_reason(False, "Error: not logged in. Run `claude` to sign in")
    assert down_reason(False, "error: unexpected argument '--full-auto' found")
    assert down_reason(True, "Claude usage limit reached. Try again in 3 hours.")
    assert down_reason(False, "Traceback (most recent call last):\n AssertionError") is None
    assert down_reason(True, "Implemented visible_width; all tests pass.") is None
    cfg = tmp_path / "p.toml"
    cfg.write_text(f'[ghost]\nvendor = "x"\nkind = "agent_cli"\ncmd = ["tf-no-such-cli-xyz", "{{prompt}}"]\n'
                   f'[signedout]\nvendor = "y"\nkind = "agent_cli"\n'
                   f'cmd = [{sys.executable!r}, "-c", "import sys; print(\'Please log in first\'); sys.exit(1)", "{{prompt}}"]\n')
    rt = Router(cfg, receipts=tmp_path / "r.jsonl", secret=b"k")
    for name in ("ghost", "signedout"):
        with pytest.raises(ProviderDown):
            rt.run(rt.providers[name], "hi", cwd=tmp_path)
    assert len((tmp_path / "r.jsonl").read_text().splitlines()) == 2   # still receipted


def test_codex_provider_uses_current_flags():
    import tomllib
    cmd = tomllib.loads((Path(__file__).resolve().parents[1] / "config/providers.toml").read_text())["codex"]["cmd"]
    assert "--full-auto" not in cmd and cmd[cmd.index("--sandbox") + 1] == "workspace-write"


def test_cmd_shims_get_the_prompt_as_a_file(tmp_path, monkeypatch):
    """H1: on Windows a .cmd shim would cut a multi-line prompt at the first newline."""
    import sys
    from tf import router as R
    cli = tmp_path / "echoer.py"
    cli.write_text("import sys, pathlib\nprint('ARG=' + sys.argv[1])\n"
                   "print('FILE=' + pathlib.Path('.tf_prompt.md').read_text())\n")
    cfg = tmp_path / "p.toml"
    cfg.write_text(f'[shim]\nvendor = "x"\nkind = "agent_cli"\ncmd = [{sys.executable!r}, {str(cli)!r}, "{{prompt}}"]\n')
    rt = R.Router(cfg, receipts=tmp_path / "r.jsonl", secret=b"k")
    ws = tmp_path / "ws"; ws.mkdir()
    assert R.needs_prompt_file("C:/x/codex.cmd") is (os.name == "nt") and not R.needs_prompt_file("C:/x/agy.exe")
    monkeypatch.setattr(R, "needs_prompt_file", lambda exe: True)
    prompt = "Line one.\nLine two: write IDEAS.json & exit 100% ^ok"
    out = rt.run(rt.providers["shim"], prompt, cwd=ws).output
    assert "ARG=Read the file .tf_prompt.md" in out and "Line two: write IDEAS.json & exit 100% ^ok" in out
    assert not (ws / ".tf_prompt.md").exists()                     # removed before any diff is taken


def test_default_vendor_never_counts_as_cross_vendor(tmp_path, monkeypatch):
    import sys
    from tf.router import NoProvider, Router
    cfg = tmp_path / "p.toml"
    cfg.write_text(f'[oc]\nvendor = "opencode-default"\nkind = "agent_cli"\ncmd = [{sys.executable!r}, "{{prompt}}"]\n')
    rt = Router(cfg, receipts=tmp_path / "r.jsonl", secret=b"k")
    with pytest.raises(NoProvider):
        rt.pick("agent_cli", exclude_vendors={"anthropic"})
    assert rt.pick("agent_cli").name == "oc"          # still usable when no cross-vendor rule applies


def test_auto_roles_use_the_named_tester_not_the_first_cli_on_path(monkeypatch, tmp_path):
    """Windows run: codex was on PATH (first other-vendor line in providers.toml) but could not
    read its workspace, while the user had named --tester agy. The auto reviewer and adversary
    must use the named, probed tester when it is a different vendor."""
    from tf.router import Provider, Router
    monkeypatch.setattr(Provider, "available", lambda self: self.name in ("claude", "codex", "agy"))
    rt = Router(receipts=tmp_path / "r.jsonl", secret=b"k")
    assert featuregen.auto_roles(rt, ideator="claude", implementer="claude", tester="agy",
                                 reviewer="auto", adversary=None) == ("agy", "agy", "agy")
    # explicit choices are kept
    assert featuregen.auto_roles(rt, "claude", "claude", "agy", "codex", "codex") == ("agy", "codex", "codex")
    # no tester named: unchanged behaviour (first other-vendor CLI in providers.toml)
    assert featuregen.auto_roles(rt, "claude", "claude", None, "auto", None) == ("codex", "codex", "codex")
    # a named tester from the implementer's vendor is never reused for the cross-vendor roles
    assert featuregen.auto_roles(rt, "claude", "claude", "claude", "auto", None)[1:] == ("codex", "codex")


def test_run_info_records_provider_cmds_and_pinned_models(tmp_path):
    import tomllib
    from types import SimpleNamespace
    from tf.router import Router
    repo = tmp_path / "r"; repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("x")
    git(repo, "add", "-A"); git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b")
    out = tmp_path / "out"; out.mkdir()
    rt = Router(receipts=out / "r.jsonl", secret=b"k")
    cfg = {"url": "https://example.invalid/r.git", "base_commit": "0" * 40}
    a = SimpleNamespace(ideator="claude", implementer="claude", tester="agy", reviewer="agy")
    featuregen._run_info(out, repo, cfg, rt, a)
    info = json.loads((out / "run_info.json").read_text())[-1]
    assert "provider_cmds" in info and "claude" in info["provider_cmds"] and "agy" in info["provider_cmds"]
    assert "{prompt}" not in info["provider_cmds"]["claude"]
    assert "--model" in info["provider_cmds"]["agy"] and "gemini-4-hydrogen-high" in info["provider_cmds"]["agy"]
    prov = tomllib.loads((Path(__file__).resolve().parents[1] / "config/providers.toml").read_text())
    assert "--model" in prov["agy"]["cmd"] and "gemini-4-hydrogen-high" in prov["agy"]["cmd"]
    assert "--model" in prov["claude"]["cmd"] and "opus" in prov["claude"]["cmd"]


def test_git_force_ignores_system_autocrlf(tmp_path, monkeypatch):
    from tf import gates
    from tf.calibrate import agent_diff, sealed_workspace
    syscfg = tmp_path / "gitconfig"
    syscfg.write_text("[core]\n\tautocrlf = true\n")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(syscfg))
    repo = tmp_path / "r"; (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "a.py").write_bytes(b"def f():\n    return 1\n")
    git(repo, "init", "-q"); git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    ws = sealed_workspace(repo, "task")
    try:
        raw = (ws / "src" / "click" / "a.py").read_bytes()
        assert b"\r" not in raw
        (ws / "src" / "click" / "a.py").write_bytes(b"def f():\n    return 2\n")
        d = agent_diff(ws)
        assert d.count("\n-    return 1\n+    return 2") == 1
        assert "\r" not in d
    finally:
        gates.rmtree_force(ws.parent)


def test_dashboard_emits_and_serves_live_state(tmp_path):
    import urllib.request
    from tf import dashboard
    out = tmp_path / "out"; out.mkdir()
    dashboard.emit(out, "implement", "feat-1", "implementer=claude")
    (out / "events.jsonl").write_text((out / "events.jsonl").read_text() + "{partial_corrupt\n")
    (out / "candidates.csv").write_text("id,category,status,review,f2p,mutants,adversarial,repaired,reason\n"
                                        "feat-1,option-rules,accepted,accept,4,6/7,4/4 caught,False,\n")
    srv, port = dashboard.start_background(out, port=18765)
    try:
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode()
        assert "TaskFactory Live Monitor" in html and "setInterval(tick,2000)" in html
        state = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5).read().decode())
        assert state["live"]["stage"] == "implement" and state["live"]["candidate"] == "feat-1"
        assert len(state["candidates"]) == 1 and len(state["events"]) == 1
    finally:
        srv.shutdown(); srv.server_close()


def test_harbor_run_streaming_enforces_timeout(tmp_path, monkeypatch):
    from tf import harbor_run
    t = tmp_path / "t1"; t.mkdir()
    monkeypatch.setattr(harbor_run, "HARBOR", sys.executable)
    # Use a python command that prints a line and sleeps without closing stdout
    orig_popen = harbor_run.subprocess.Popen
    def fake_popen(cmd, **kw):
        return orig_popen([sys.executable, "-c", "import time,sys; print('hi', flush=True); time.sleep(30)"], **kw)
    monkeypatch.setattr(harbor_run.subprocess, "Popen", fake_popen)
    res = harbor_run.run(t, "nop", tmp_path / "out", timeout=1)
    assert res["exit"] == 124 and "hi" in res["log_tail"]
