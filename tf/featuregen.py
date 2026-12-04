"""Feature-task factory (Innodata Track 1 compliant).

Every task starts from the UNMODIFIED repository at base_commit and asks for a NEW feature.
Pipeline per candidate (models propose, executed tests decide):

  1 IDEATE      one model session reads the repo and proposes features, one per category
  2 NOVELTY     new public names must not exist at base_commit NOR upstream (origin/main)
  3 IMPLEMENT   agent A writes the reference implementation in a sealed workspace (no git
                history, no tests visible); any edit to test files rejects the candidate
  4 TESTS       agent B (a different vendor when one is available) writes acceptance tests
                from the SPEC ONLY, never seeing the implementation
  5 GATES       G1-G7 on the real suite: new tests fail at base and pass with the reference,
                no regressions, deterministic, mutants of the reference are caught
  6 REPAIR      one round: implementer sees failing acceptance tests and may fix source only;
                legacy mode removes unresolved tests; strict mode rejects the candidate without pruning
  7 SELECT      up to N accepted tasks, one per category first (behavioural variation)
  8 EXPORT      Harbor 0.25 package (tf.harbor_export); then tf.harbor_run calibrate + check

  python -m tf.featuregen run --repo config/repos/click.toml --checkout ~/click \
      --python ~/click-venv/bin/python --out out/ --ideas 15 --want 5 \
      --ideator claude --implementer claude --tester codex
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import sys
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

from . import dashboard, gates, harbor_export
from .atomic import atomic_text, atomic_writer
from .calibrate import agent_diff, sealed_workspace, touched_tests
from .router import NoProvider, ProviderDown, QuotaExceeded, Router

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
PYTEST = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors"]
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
# code-shaped names only: called/assigned (name( name= name:), snake_case, or CamelCase.
# Plain English words in an API description must not count as "new names".
CODE_NAME = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})(?=\s*[(=:])|\b([a-z0-9]+_[a-z0-9_]+)\b|\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)\b")
COMMON = {"self", "None", "True", "False", "str", "int", "float", "bool", "list", "dict", "tuple",
          "Optional", "Union", "Sequence", "Callable", "Any", "click", "default", "value", "name",
          "type", "kwargs", "args", "return", "raise", "error", "param", "ctx", "Context"}


# ---------------------------------------------------------------- helpers
def load_cfg(path: Path) -> dict:
    cfg = tomllib.loads(Path(path).read_text())
    cfg["categories_text"] = "\n".join(f"- {c}" for c in cfg["categories"])
    cfg["category_keys"] = [c.split(":")[0].strip() for c in cfg["categories"]]
    return cfg


def test_cmd(cfg: dict, python: str, paths: list[str] | None = None) -> list[str]:
    src_root = cfg["src_dir"].split("/")[0]
    return ["env", f"PYTHONPATH={src_root}", "PYTHONDONTWRITEBYTECODE=1", python, *PYTEST, *(paths or [cfg["test_dir"]]),
            "--junitxml={junit}"]


def agent_test_cmd(cfg: dict, python: str, windows: bool | None = None) -> str:
    """The test command an agent can type in ITS shell: bash on Linux/macOS/WSL, PowerShell on
    native Windows. Output trimmed to the last lines to save tokens."""
    windows = (os.name == "nt") if windows is None else windows
    src_root = cfg["src_dir"].split("/")[0]
    tail = [a for a in test_cmd(cfg, python)[:-1] if not a.startswith(("PYTHONPATH=", "PYTHONDONTWRITEBYTECODE="))][1:]
    if windows:
        return (f'$env:PYTHONPATH="{src_root}"; $env:PYTHONDONTWRITEBYTECODE="1"; & "{tail[0]}" '
                + " ".join(tail[1:]) + " 2>&1 | Select-Object -Last 15")
    return f"PYTHONPATH={src_root} PYTHONDONTWRITEBYTECODE=1 " + " ".join(tail) + " 2>&1 | tail -n 15"


def prompt(name: str, **kw) -> str:
    return (PROMPTS / f"{name}.md").read_text().format(**kw)


def parse_json_array(text: str):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def git_grep(repo: Path, word: str, ref: str | None, pathspec: str) -> bool:
    args = ["git", "grep", "-q", "-w", word] + ([ref] if ref else []) + ["--", pathspec]
    return subprocess.run(args, cwd=repo, capture_output=True).returncode == 0


def new_names(idea: dict, repo: Path, cfg: dict) -> list[str]:
    toks = set()
    for s in idea.get("public_api", []):
        for m in CODE_NAME.finditer(s):
            toks.add(next(g for g in m.groups() if g))
    toks = {t for t in toks if len(t) >= 4} - COMMON
    return sorted(t for t in toks if not git_grep(repo, t, None, cfg["src_dir"]))


def novelty(idea: dict, repo: Path, cfg: dict) -> tuple[bool, str, list[str]]:
    names = new_names(idea, repo, cfg)
    if not names:
        return False, "no new public name (cannot prove the feature is new)", []
    ref = cfg.get("upstream_ref")
    if ref and subprocess.run(["git", "rev-parse", "-q", "--verify", ref], cwd=repo,
                              capture_output=True).returncode == 0:
        upstream = [n for n in names if git_grep(repo, n, ref, cfg["src_dir"])]
        if upstream:
            return False, f"exists upstream ({ref}): {', '.join(upstream)}", names
    return True, "", names


# --- post-implementation novelty: the reference diff itself must be new -------------
# Parsed with ast, never pattern-matched: local variables, call arguments and comments are not
# public API. Public API = public functions, classes, methods and their parameters.
SKIP_PARAMS = {"self", "cls", "args", "kwargs"}


def api_keys(src: str) -> set[str]:
    """Qualified public API of one module: 'func', 'Class', 'Class.method', 'func.param'."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    keys: set[str] = set()

    def walk(body, prefix):
        for n in body:
            if isinstance(n, ast.ClassDef) and not n.name.startswith("_"):
                keys.add(prefix + n.name); walk(n.body, prefix + n.name + ".")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_") \
                    or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "__init__":
                q = prefix + n.name; keys.add(q)
                a = n.args
                for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg]:
                    if arg and arg.arg not in SKIP_PARAMS and not arg.arg.startswith("_"):
                        keys.add(f"{q}.{arg.arg}")
    walk(tree.body, "")
    return keys


def _tree_api(files: dict[str, str]) -> set[str]:
    return set().union(*(api_keys(v) for v in files.values())) if files else set()


def _files_at(repo: Path, src_dir: str, ref: str | None) -> dict[str, str]:
    if ref is None:
        return {str(p.relative_to(repo)): p.read_text() for p in (repo / src_dir).rglob("*.py")}
    ls = subprocess.run(["git", "ls-tree", "-r", "--name-only", ref, "--", src_dir], cwd=repo,
                        capture_output=True, text=True).stdout.split()
    return {f: subprocess.run(["git", "show", f"{ref}:{f}"], cwd=repo, capture_output=True,
                              text=True).stdout for f in ls if f.endswith(".py")}


def diff_names(ref_diff: str, repo: Path, src_dir: str) -> set[str]:
    """Qualified public API keys the reference diff adds (absent anywhere in src at base)."""
    ws = gates.fresh_copy(repo)
    try:
        if not gates.apply_patch(ws, ref_diff):
            return set()
        after = _tree_api(_files_at(ws, src_dir, None))
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
    return after - _tree_api(_files_at(repo, src_dir, None))


def impl_novelty(ref_diff: str, repo: Path, cfg: dict) -> tuple[bool, str, list[str]]:
    """Every public function/class/method/parameter the reference adds must be absent at base
    (by construction) AND on upstream main. A diff that adds no public API (internal change,
    local variables only, rename of existing behaviour) is rejected. Conservative: when unsure,
    a candidate is dropped, never passed."""
    keys = diff_names(ref_diff, repo, cfg["src_dir"])
    names = sorted(k.rsplit(".", 1)[-1] for k in keys)
    if not keys:
        return False, "reference adds no new public name (declared API not implemented)", []
    ref = cfg.get("upstream_ref")
    if ref and subprocess.run(["git", "rev-parse", "-q", "--verify", ref], cwd=repo,
                              capture_output=True).returncode == 0:
        up = _tree_api(_files_at(repo, cfg["src_dir"], ref))
        dup = sorted(k for k in keys if k in up)
        if dup:
            return False, f"reference adds names that exist upstream ({ref}): {', '.join(dup)}", names
    return True, "", sorted(set(names))


def spec_md(idea: dict) -> str:
    api = "\n".join(f"- `{a}`" for a in idea.get("public_api", []))
    rules = "\n".join(f"{i}. {r}" for i, r in enumerate(idea.get("rules", []), 1))
    return f"# {idea['title']}\n\n{idea['summary']}\n\n## Public API\n{api}\n\n## Required behaviour\n{rules}\n"


def instruction_md(idea: dict) -> str:
    """What the evaluated agent sees: an issue-style request with every tested name disclosed."""
    return spec_md(idea) + ("\n## Notes\nKeep all existing behaviour unchanged. "
                            "Follow the project's existing style and add docstrings.\n")


def prune_tests(src: str, drop: set[str]) -> str:
    """Remove test functions by name, top-level or inside test classes.
    Tests that contradict the spec'd reference are dropped, never edited."""
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    cut = []

    def span(node):
        return min([d.lineno for d in node.decorator_list] + [node.lineno]), node.end_lineno

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in drop:
            cut.append(span(node))
        elif isinstance(node, ast.ClassDef):
            meths = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            gone = [m for m in meths if m.name in drop]
            if gone and len(gone) == len([m for m in meths if m.name.startswith("test")]):
                cut.append(span(node))            # every test in the class contradicts: drop class
            else:
                cut += [span(m) for m in gone]
    for s_, e in sorted(cut, reverse=True):
        del lines[s_ - 1:e]
    return "".join(lines)


def add_file_patch(rel: str, body: str) -> str:
    lines = body.splitlines()
    return (f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines))


# ---------------------------------------------------------------- stages
def ideate(rt: Router, prov: str, repo: Path, cfg: dict, n: int) -> list[dict]:
    p = rt.providers[prov]
    ws = sealed_workspace(repo, "")
    (ws / "TASK.md").unlink(missing_ok=True)
    try:
        res = rt.run(p, prompt("ideate", repo=cfg["name"], base_commit=cfg["base_commit"],
                               src_dir=cfg["src_dir"], n=n, categories=cfg["categories_text"]), cwd=ws)
        f = ws / "IDEAS.json"
        ideas = json.loads(f.read_text()) if f.exists() else parse_json_array(res.output)
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
    if not isinstance(ideas, list):
        raise RuntimeError(f"ideation by {prov} returned no JSON array; output tail: {res.output[-500:]}")
    seen, out = set(), []
    for i in ideas:
        if isinstance(i, dict) and {"id", "title", "summary", "public_api", "rules"} <= set(i):
            slug = re.sub(r"[^a-z0-9-]", "-", str(i["id"]).lower()).strip("-")[:40] or "feature"
            while slug in seen:
                slug += "-2"
            seen.add(slug); i["id"] = slug
            out.append(i)
    return out


def review_spec(rt: Router, prov: str, repo: Path, cfg: dict, idea: dict) -> dict:
    """Read-only spec review before any implementation tokens are spent."""
    ws = sealed_workspace(repo, ""); (ws / "TASK.md").unlink(missing_ok=True)
    try:
        (ws / "SPEC.md").write_text(spec_md(idea))
        res = rt.run(rt.providers[prov], prompt("spec_review", src_dir=cfg["src_dir"]), cwd=ws)
        f = ws / "REVIEW.json"
        txt = f.read_text() if f.exists() else res.output
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        rv = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        rv = {}
    if rv.get("verdict") not in ("accept", "revise", "reject"):
        return {"verdict": "unparsed", "problems": ["review output not parseable"], "revised": None}
    return rv


def adversaries(rt: Router, prov: str, repo: Path, idea: dict, n: int) -> list[str]:
    """Plausible-but-wrong implementations written from the instruction only (sealed workspace)."""
    wrong = []
    for seed in range(n):
        ws = sealed_workspace(repo, instruction_md(idea))
        try:
            rt.run(rt.providers[prov], prompt("adversary", seed=seed), cwd=ws)
            d = agent_diff(ws)
        finally:
            shutil.rmtree(ws.parent, ignore_errors=True)
        if d.strip() and not touched_tests(d):
            wrong.append(d)
    return wrong


def g7(repo: Path, cfg: dict, python: str, rep: dict, rel: str, body: str, wrong: list[str],
       max_pass: float) -> dict:
    """Score each wrong patch against the hidden grading set; G7 fails if too many pass."""
    grading = rep["fail_to_pass"] + rep["pass_to_pass"]
    tp = add_file_patch(rel, body)
    rep["adversarial"], rep["gates"]["G7_adversarial"] = gates.adversarial_report(
        repo, wrong, test_cmd(cfg, python), grading, tp, max_pass)
    rep["valid"] = all(v for v in rep["gates"].values() if v is not None)
    return rep


def implement(rt: Router, prov: str, repo: Path, cfg: dict, idea: dict, python: str,
              extra: dict[str, str] | None = None, base_patch: str = "") -> tuple[str, str]:
    ws = sealed_workspace(repo, "")
    (ws / "TASK.md").unlink(missing_ok=True)
    try:
        if base_patch:
            gates.apply_patch(ws, base_patch)
            gates.sh(["git", "add", "-A"], ws)
            gates.sh(["git", "-c", "user.email=tf@local", "-c", "user.name=tf", "commit", "-qm", "wip"], ws)
        (ws / "SPEC.md").write_text(spec_md(idea))
        for k, v in (extra or {}).items():
            (ws / k).write_text(v)
        name = "repair" if extra else "implement"
        res = rt.run(rt.providers[prov], prompt(name, src_dir=cfg["src_dir"],
                     test_cmd=agent_test_cmd(cfg, python)), cwd=ws)
        for k in ["SPEC.md", *(extra or {})]:
            (ws / k).unlink(missing_ok=True)
        d = agent_diff(ws)
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
    if base_patch:  # combine: base_patch + repair changes, as one diff vs clean base
        ws2 = sealed_workspace(repo, ""); (ws2 / "TASK.md").unlink(missing_ok=True)
        try:
            gates.apply_patch(ws2, base_patch); gates.apply_patch(ws2, d)
            gates.sh(["git", "add", "-A"], ws2)
            d = gates.sh(["git", "diff", "--no-ext-diff", "--cached"], ws2).stdout
        finally:
            shutil.rmtree(ws2.parent, ignore_errors=True)
    return d, res.receipt_id


def write_tests(rt: Router, prov: str, repo: Path, cfg: dict, idea: dict) -> tuple[str | None, str]:
    ws = sealed_workspace(repo, "")
    (ws / "TASK.md").unlink(missing_ok=True)
    rel = f"{cfg['test_dir']}/test_feature_{idea['id'].replace('-', '_')}.py"
    try:
        (ws / "SPEC.md").write_text(spec_md(idea))
        rt.run(rt.providers[prov], prompt("write_tests", test_dir=cfg["test_dir"],
                     slug=idea["id"].replace("-", "_")), cwd=ws)
        body = (ws / rel).read_text() if (ws / rel).exists() else None
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)
    return (body, rel) if body else (None, rel)


# ---------------------------------------------------------------- pipeline
def pick_tester(rt: Router, implementer: str, wanted: str | None) -> str:
    if wanted:
        return wanted
    try:
        return rt.pick("agent_cli", exclude_vendors={rt.providers[implementer].vendor}).name
    except NoProvider:
        return implementer  # single-vendor fallback, recorded in the candidate row


def auto_roles(rt: Router, ideator: str, implementer: str, tester: str | None, reviewer: str | None,
               adversary: str | None) -> tuple[str, str, str]:
    """Resolve (tester, reviewer, adversary). An auto role prefers the tester the user named (it was
    probed READY by run_factory) when it is another vendor than the author it checks; otherwise the
    first other-vendor CLI on PATH, as before. Explicit choices are always kept."""
    t = pick_tester(rt, implementer, tester)

    def other(author: str) -> str:
        if tester and tester in rt.providers and author in rt.providers \
                and rt.providers[tester].vendor != rt.providers[author].vendor:
            return tester
        return pick_tester(rt, author, None)
    rv = reviewer if reviewer not in (None, "auto") else other(ideator)
    return t, rv, adversary or other(implementer)


def run(a) -> int:
    cfg = load_cfg(Path(a.repo))
    repo = Path(a.checkout).resolve()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    strict = getattr(a, "strict_validation", False)
    policy_path = out / "validation_policy.json"
    policy = {"strict_validation": strict, "base_commit": cfg["base_commit"],
              "min_f2p": a.min_f2p, "adversaries": a.adversaries,
              "min_adversary_patches": a.min_adversary_patches, "max_adversarial_pass": a.max_adversarial_pass,
              "implementer": a.implementer, "tester": a.tester, "reviewer": a.reviewer, "adversary": a.adversary,
              "provider_config_sha256": __import__("hashlib").sha256((PROMPTS.parent / "config/providers.toml").read_bytes()).hexdigest()}
    if policy_path.exists():
        previous = json.loads(policy_path.read_text())
        if (strict or previous.get("strict_validation")) and previous != policy:
            raise SystemExit("validation policy changed; use a fresh output directory")
    if strict:
        if (out / "candidates.csv").exists() and not policy_path.exists():
            raise SystemExit("strict mode cannot reuse unmarked historical checkpoints")
        if a.adversaries < 4 or a.min_adversary_patches < 2 or not 0 <= a.max_adversarial_pass <= .25 or a.min_f2p < 3 or a.reviewer == "none":
            raise SystemExit("strict validation requires >=4 adversary attempts, >=2 patches, <=25% pass, >=3 F2P and review")
        if cfg.get("upstream_ref") and a.no_fetch:
            raise SystemExit("strict validation requires a fresh upstream fetch")
    atomic_text(policy_path, json.dumps(policy, indent=2))
    rt = Router(receipts=out / "receipts.jsonl")
    head = gates.sh(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    if head != cfg["base_commit"]:
        raise SystemExit(f"checkout is at {head}, config base_commit is {cfg['base_commit']}")
    dirty = gates.sh(["git", "status", "--porcelain", "--untracked-files=all"], repo).stdout.strip()
    if dirty:
        raise SystemExit(f"checkout not clean:\n{dirty[:400]}")
    probe = gates.fresh_copy(repo)  # never run anything inside the user's checkout
    try:
        base = gates.run_tests(probe, test_cmd(cfg, a.python))
    finally:
        shutil.rmtree(probe.parent, ignore_errors=True)
    if not base or not all(base.values()):
        raise SystemExit("base suite is not green at base_commit")

    ref = cfg.get("upstream_ref")
    if ref and "/" in ref and not a.no_fetch:   # novelty must be checked against today's upstream
        remote, branch = ref.split("/", 1)
        fr = subprocess.run(["git", "fetch", "-q", remote, branch], cwd=repo, capture_output=True, text=True)
        if fr.returncode:
            if strict:
                raise SystemExit("strict novelty check: upstream fetch failed; retry before generating")
            print(f"warning: git fetch {remote} {branch} failed; novelty uses the last fetch: {fr.stderr.strip()[:200]}")
    tester, reviewer, adversary = auto_roles(rt, a.ideator, a.implementer, a.tester, a.reviewer, a.adversary)
    _run_info(out, repo, cfg, rt, a, tester=tester, reviewer=reviewer, adversary=adversary)
    dashboard.emit(out, "ideate", detail=f"provider={a.ideator} ideas={a.ideas}")
    ideas_f = out / "ideas.json"
    if ideas_f.exists():
        ideas = json.loads(ideas_f.read_text())
    else:
        ideas = ideate(rt, a.ideator, repo, cfg, a.ideas)
        if not ideas:   # never persist an empty list: a re-run must ideate again
            raise SystemExit(f"ideation by {a.ideator} produced no valid ideas; re-run to try again")
        atomic_text(ideas_f, json.dumps(ideas, indent=1))
    for role, name in (("tester", tester), ("reviewer", reviewer), ("adversary", adversary)):
        v = rt.providers[name].vendor if name in rt.providers else ""
        if v.endswith("-default") or (name in rt.providers and v == rt.providers[a.implementer].vendor):
            if strict:
                raise SystemExit(f"strict validation: {role} vendor separation is not demonstrated")
            print(f"WARNING: {role} '{name}' (vendor {v}) is not proven to be a different vendor from the "
                  f"implementer; set vendor in config/providers.toml to the model's real company.")

    rows, accepted = [], []
    rows_f = out / "candidates.csv"
    done = {r["id"]: r for r in csv.DictReader(rows_f.open())} if rows_f.exists() else {}
    for idea in ideas:
        cand = out / "candidates" / idea["id"]
        if idea["id"] in done:  # resumable: never re-spend quota
            rows.append(done[idea["id"]])
            if done[idea["id"]]["status"] == "accepted":
                if not (cand / "report.json").is_file() or not (cand / "idea.json").is_file():
                    raise SystemExit(f"incomplete accepted checkpoint: {cand}; use a fresh output directory")
                accepted.append(json.loads((cand / "idea.json").read_text()))
            continue
        row = {"id": idea["id"], "category": idea.get("category", ""), "implementer": a.implementer,
               "tester": tester, "reviewer": reviewer if a.reviewer != "none" else "", "review": "",
               "adversarial": "", "adversaries_attempted": 0, "flaky": "", "status": "rejected", "reason": "", "new_names": "", "f2p": 0,
               "mutants": "", "dropped_tests": 0, "repaired": False}
        rows.append(row)
        try:
            dashboard.emit(out, "novelty", idea["id"], f"category={row['category']}")
            ok, why, names = novelty(idea, repo, cfg)
            row["new_names"] = " ".join(names)
            if not ok:
                row["reason"] = why; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], why); continue
            if a.reviewer != "none":
                dashboard.emit(out, "spec_review", idea["id"], f"reviewer={reviewer}")
                rv = review_spec(rt, reviewer, repo, cfg, idea)
                row["review"] = rv["verdict"]
                (cand / "review.json").parent.mkdir(parents=True, exist_ok=True)
                (cand / "review.json").write_text(json.dumps(rv, indent=1))
                if rv["verdict"] == "reject":
                    row["reason"] = "spec review: " + "; ".join(rv.get("problems", []))[:200]; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
                r2 = rv.get("revised") or {}
                if strict and rv["verdict"] == "revise" and (not isinstance(r2, dict) or not {"title", "summary", "public_api", "rules"} <= set(r2)):
                    row["reason"] = "strict review: incomplete revision"; _save(rows_f, rows); continue
                if rv["verdict"] == "revise" and {"title", "summary", "public_api", "rules"} <= set(r2):
                    idea.update({k: r2[k] for k in ("title", "summary", "public_api", "rules")})
                    ok, why, names = novelty(idea, repo, cfg)   # re-check: a revision must stay new
                    row["new_names"] = " ".join(names)
                    if not ok:
                        row["reason"] = "after review: " + why; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            cand.mkdir(parents=True, exist_ok=True)
            atomic_text(cand / "idea.json", json.dumps(idea, indent=1))
            dashboard.emit(out, "implement", idea["id"], f"implementer={a.implementer}")
            ref, _ = implement(rt, a.implementer, repo, cfg, idea, a.python)
            if not ref.strip():
                row["reason"] = "implementer produced no change"; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            if touched_tests(ref):
                row["reason"] = f"implementer edited tests: {touched_tests(ref)}"; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            ok, why, inames = impl_novelty(ref, repo, cfg)   # the diff must be new, not just the spec
            row["new_names"] = " ".join(sorted(set(names) | set(inames)))
            if not ok:
                row["reason"] = "reference diff: " + why; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            atomic_text(cand / "ref.diff", ref)
            dashboard.emit(out, "write_tests", idea["id"], f"tester={tester}")
            body, rel = write_tests(rt, tester, repo, cfg, idea)
            if not body:
                row["reason"] = f"tester did not write {rel}"; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            try:
                ast.parse(body)
            except SyntaxError as e:
                row["reason"] = f"test file does not parse: {e}"; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue

            _store(cand, idea, ref, body, rel)
            dashboard.emit(out, "validate_gates", idea["id"], "G1-G6 + repair")
            rep, body, ref = _validate_with_repair(rt, a, cfg, repo, idea, ref, body, rel, row)
            _store(cand, idea, ref, body, rel)
            if row["repaired"]:   # the repair round can add names; re-check the final diff
                ok, why, inames = impl_novelty(ref, repo, cfg)
                row["new_names"] = " ".join(sorted(set(row["new_names"].split()) | set(inames)))
                if not ok:
                    row["reason"] = "after repair: " + why; _save(rows_f, rows); dashboard.emit(out, "rejected", idea["id"], row["reason"]); continue
            bad = [g for g, v in rep["gates"].items() if v is False]
            if not bad and a.adversaries > 0:
                dashboard.emit(out, "adversaries", idea["id"], f"adversary={adversary} n={a.adversaries}")
                wrong = adversaries(rt, adversary, repo, idea, a.adversaries)
                if strict:
                    # Exact duplicate diffs are one observed adversary, not independent evidence.
                    before = len(wrong)
                    wrong = list(dict.fromkeys(wrong))
                    from . import observe
                    observe.event("adversary.unique", candidate=idea["id"], produced=before, unique=len(wrong))
                row["adversaries_attempted"] = a.adversaries
                for i, w in enumerate(wrong):
                    (cand / "wrong").mkdir(parents=True, exist_ok=True)
                    (cand / "wrong" / f"{adversary}-{i}.diff").write_text(w)
                rep = g7(repo, cfg, a.python, rep, rel, body, wrong, a.max_adversarial_pass)
                bad = [g for g, v in rep["gates"].items() if v is False]
                if len(wrong) < min(a.min_adversary_patches, a.adversaries):
                    # G7 was requested but not demonstrated (CLI down, no valid wrong patch): never ship it
                    bad.append(f"G7_not_demonstrated ({len(wrong)} of {a.adversaries} adversaries produced a patch)")
            at = row.get("adversaries_attempted") or 0
            tr, ps = rep["adversarial"]["tried"], len(rep["adversarial"]["passed_hidden_tests"])
            inconclusive = len(rep["adversarial"].get("inconclusive", []))
            row["adversarial"] = (f"{tr - ps - inconclusive}/{tr} caught ({at} attempted" + (", low confidence" if tr < 3 else "") + ")"
                                  if tr else (f"not run (0 of {at} produced a patch)" if at else "not run"))
            row["flaky"] = len(rep.get("flaky", []))
            f2p_new = [t for t in rep["fail_to_pass"] if _in_file(t, rel)]
            row.update(f2p=len(f2p_new), mutants=f'{rep["mutation"]["killed"]}/{rep["mutation"]["generated"]}')
            if bad:
                row["reason"] = "failed " + ",".join(bad)
            elif len(f2p_new) < a.min_f2p:
                row["reason"] = f"only {len(f2p_new)} feature tests fail-to-pass (< {a.min_f2p})"
            else:
                row["status"] = "accepted"; accepted.append(idea)
                atomic_text(cand / "report.json", json.dumps({**rep, "feature_test_file": rel,
                                                             "fail_to_pass": f2p_new}, indent=1))
            if row["status"] != "accepted":
                atomic_text(cand / "report.json", json.dumps({**rep, "feature_test_file": rel, "fail_to_pass": f2p_new}, indent=1))
            _save(rows_f, rows)
            dashboard.emit(out, "candidate_done", idea["id"], f"status={row['status']} f2p={row['f2p']} mutants={row['mutants']}")
        except QuotaExceeded as e:
            rows.pop()
            if len(accepted) >= a.want:
                print(f"WARNING: {e}; already have {len(accepted)} accepted tasks, proceeding to export")
                break
            raise

    dashboard.emit(out, "select_export", detail=f"accepted={len(accepted)} want={a.want}")
    if strict:
        # Upstream moves between resumptions. Do not export a historically accepted
        # candidate without rechecking its final patch against the fetched ref.
        for idea in accepted:
            candidate = out / "candidates" / idea["id"]
            if not novelty(idea, repo, cfg)[0] or not impl_novelty((candidate / "ref.diff").read_text(), repo, cfg)[0]:
                raise SystemExit(f"strict novelty recheck failed: {idea['id']}; use a fresh output directory")
    chosen = select(accepted, cfg, a.want, out, {r["id"] for r in rows if str(r.get("repaired")) == "True"})
    if strict:
        expected = {f"{cfg['name']}-{idea['id']}" for idea in chosen}
        task_dir = out / "tasks"
        stale = {p.name for p in task_dir.iterdir() if (p / "task.toml").exists()} - expected if task_dir.exists() else set()
        if stale:
            raise SystemExit(f"strict validation: stale task packages {sorted(stale)}; use a fresh output directory")
    atomic_text(out / "selected.json", json.dumps([i["id"] for i in chosen], indent=1))
    for idea in chosen:
        cand = out / "candidates" / idea["id"]
        rep = json.loads((cand / "report.json").read_text())
        harbor_export.export(
            out / "tasks", f"{cfg['name']}-{idea['id']}", instruction=instruction_md(idea),
            ref_patch=(cand / "ref.diff").read_text(),
            feature_tests={Path(rep["feature_test_file"]).name: (cand / "feature_test.py").read_text()},
            f2p=rep["fail_to_pass"], p2p=[t for t in rep["pass_to_pass"] if not _in_file(t, rep["feature_test_file"])],
            repo_dir=repo, repo_url=cfg["url"], base_commit=cfg["base_commit"], license_id=cfg["license"],
            test_dir=cfg["test_dir"], extra_ca=Path(a.extra_ca) if a.extra_ca else None,
            metadata={"category": idea.get("category", ""), "generator": "taskfactory featuregen",
                      "src_dir": cfg["src_dir"],
                      "implementer": a.implementer, "test_author": tester,
                      "mutants_killed": rep["mutation"]["killed"], "mutants_generated": rep["mutation"]["generated"],
                      "g7": "not run" if rep["gates"].get("G7_adversarial") is None else
                            ("pass" if rep["gates"]["G7_adversarial"] else "fail"),
                      "adversarial_tried": rep.get("adversarial", {}).get("tried", 0),
                      "adversarial_passed_hidden_tests": len(rep.get("adversarial", {}).get("passed_hidden_tests", []))})
    dashboard.emit(out, "finished", detail=f"ideas={len(ideas)} accepted={len(accepted)} selected={len(chosen)}")
    print(f"ideas={len(ideas)} accepted={len(accepted)} selected={len(chosen)} -> {out/'tasks'}")
    return 0 if len(chosen) >= a.want else 3


def _in_file(test_id: str, rel: str) -> bool:
    """True if a junit test id belongs to file `rel`, including tests inside classes
    (junit classname is then 'tests.test_x.TestClass')."""
    mod = rel.removesuffix(".py").replace("/", ".")
    cls = test_id.split("::")[0]
    return cls == mod or cls.startswith(mod + ".")


def _validate_with_repair(rt, a, cfg, repo, idea, ref, body, rel, row):
    cmd = test_cmd(cfg, a.python)
    for attempt in range(2):
        tp = add_file_patch(rel, body)
        rep = gates.validate(repo, ref, cmd, test_patch=tp)
        mine_ref = gates.fresh_copy(repo)
        try:
            gates.apply_patch(mine_ref, ref); gates.apply_patch(mine_ref, tp)
            res = gates.run_tests(mine_ref, test_cmd(cfg, a.python, [rel]))
        finally:
            shutil.rmtree(mine_ref.parent, ignore_errors=True)
        failing = sorted(t.split("::")[1].split("[")[0] for t, ok in res.items() if not ok)
        strict = getattr(a, "strict_validation", False)
        if strict:
            # Require the targeted run to collect all tests it claims and pass all of them.
            # Never drop a test just because the reference cannot satisfy it.
            full_passing = set(rep.get("fail_to_pass", [])) | set(rep.get("pass_to_pass", []))
            rep["gates"]["Q1_reference_feature_suite"] = bool(res) and all(res.values()) and set(res) <= full_passing
            rep["valid"] = all(v for v in rep["gates"].values() if v is not None)
            if not res:
                rep["strict_review"] = {"reason": "targeted feature run inconclusive", "failing": []}
                return rep, body, ref
        if not failing:
            return rep, body, ref
        if attempt == 0:  # one repair round: implementer sees the failures, may fix source only
            out = gates.fresh_copy(repo)
            try:
                gates.apply_patch(out, ref); gates.apply_patch(out, tp)
                log = gates.sh(["env", f"PYTHONPATH={cfg['src_dir'].split('/')[0]}", a.python, *PYTEST, rel],
                               out, check=False).stdout[-6000:]
            finally:
                shutil.rmtree(out.parent, ignore_errors=True)
            new_ref, _ = implement(rt, a.implementer, repo, cfg, idea, a.python,
                                   extra={"FAILURES.txt": log, rel.split("/")[-1]: body}, base_patch=ref)
            if new_ref.strip() and not touched_tests(new_ref):
                ref = new_ref; row["repaired"] = True
            continue
        if strict:
            rep["strict_review"] = {"reason": "reference still fails independent tests after repair; no tests removed", "failing": failing}
            return rep, body, ref
        body = prune_tests(body, set(failing))  # still contradicting after repair: drop, never edit
        row["dropped_tests"] = len(set(failing))
    tp = add_file_patch(rel, body)
    return gates.validate(repo, ref, cmd, test_patch=tp), body, ref


def _cli_version(cmd0: str) -> str:
    try:
        cp = subprocess.run([cmd0, "--version"], capture_output=True, text=True, timeout=30)
        return (cp.stdout or cp.stderr).strip().splitlines()[0][:120] if (cp.stdout or cp.stderr).strip() else "unknown"
    except Exception:
        return "unknown"


def _run_info(out: Path, repo: Path, cfg: dict, rt: Router, a,
              tester: str | None = None, reviewer: str | None = None, adversary: str | None = None) -> None:
    """Recorded once per run: makes the novelty claim and the model declaration reproducible."""
    import datetime, platform
    ref = cfg.get("upstream_ref")
    up = subprocess.run(["git", "rev-parse", ref], cwd=repo, capture_output=True, text=True).stdout.strip() if ref else ""
    roles = {"ideator": a.ideator, "implementer": a.implementer,
             "tester": tester or a.tester or "auto",
             "reviewer": reviewer or a.reviewer,
             "adversary": adversary or getattr(a, "adversary", None) or "auto"}
    used = {r: p for r, p in roles.items() if p in rt.providers}
    info = {"started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "repo": cfg["url"], "base_commit": cfg["base_commit"], "upstream_ref": ref, "upstream_hash": up,
            "python": platform.python_version(), "harbor": _cli_version(os.environ.get("HARBOR_BIN", "harbor")),
            "roles": roles, "cli_versions": {p: _cli_version(rt.providers[p].cmd[0]) for p in set(used.values())
                                             if rt.providers[p].kind == "agent_cli"},
            "provider_cmds": {p: [x for x in rt.providers[p].cmd if x != "{prompt}"] for p in set(used.values())
                              if rt.providers[p].kind == "agent_cli"},
            "vendors": {p: rt.providers[p].vendor for p in set(used.values())},
            "receipt_key_fingerprint": __import__("tf.router", fromlist=["x"]).key_fingerprint(rt.secret),
            "receipt_key_source": "env TF_RECEIPT_KEY" if os.environ.get("TF_RECEIPT_KEY") else "per-machine key file"}
    f = out / "run_info.json"
    runs = json.loads(f.read_text()) if f.exists() else []
    runs.append(info)
    atomic_text(f, json.dumps(runs, indent=1))


def _store(cand: Path, idea: dict, ref: str, body: str, rel: str):
    """Every model output is kept, accepted or not, so `replay` can re-verify without any model."""
    cand.mkdir(parents=True, exist_ok=True)
    atomic_text(cand / "idea.json", json.dumps(idea, indent=1))
    atomic_text(cand / "ref.diff", ref)
    atomic_text(cand / "feature_test.py", body)
    atomic_text(cand / "feature_test_path.txt", rel)


def replay(a) -> int:
    """Re-verify every stored candidate with the gates and re-export, using NO model at all."""
    cfg = load_cfg(Path(a.repo)); repo = Path(a.checkout).resolve(); out = Path(a.out)
    rows, accepted = [], []
    cdir = out / "candidates"
    for cand in (sorted(cdir.iterdir()) if cdir.exists() else []):
        if not all((cand / f).is_file() for f in ("ref.diff", "idea.json", "feature_test_path.txt", "feature_test.py")):
            continue
        idea = json.loads((cand / "idea.json").read_text())
        rel = (cand / "feature_test_path.txt").read_text().strip()
        ref, body = (cand / "ref.diff").read_text(), (cand / "feature_test.py").read_text()
        rep = gates.validate(repo, ref, test_cmd(cfg, a.python), test_patch=add_file_patch(rel, body))
        wrong = [w.read_text() for w in sorted((cand / "wrong").glob("*.diff"))] if (cand / "wrong").exists() else []
        if wrong:
            rep = g7(repo, cfg, a.python, rep, rel, body, wrong, a.max_adversarial_pass)
        f2p = [t for t in rep["fail_to_pass"] if _in_file(t, rel)]
        bad = [g for g, v in rep["gates"].items() if v is False]
        nok, nwhy, _ = impl_novelty(ref, repo, cfg)
        if not nok:
            bad = [*bad, "novelty:" + nwhy]
        ok = not bad and len(f2p) >= a.min_f2p and not touched_tests(ref)
        rows.append({"id": idea["id"], "status": "accepted" if ok else "rejected",
                     "reason": ",".join(bad) or ("" if ok else "few fail-to-pass"), "f2p": len(f2p),
                     "mutants": f'{rep["mutation"]["killed"]}/{rep["mutation"]["generated"]}'})
        if ok:
            atomic_text(cand / "report.json", json.dumps({**rep, "feature_test_file": rel, "fail_to_pass": f2p}, indent=1))
            accepted.append(idea)
    _save(out / "replay.csv", rows)
    print(f"replayed={len(rows)} accepted={len(accepted)} (no model used) -> {out/'replay.csv'}")
    return 0 if accepted else 3


def _save(path: Path, rows: list[dict], fieldnames: list[str] | None = None):
    """Write rows as CSV; an empty result (every candidate rejected or none stored) is a valid file."""
    fields = fieldnames or (list(rows[0]) if rows else ["id", "status", "reason"])
    with atomic_writer(path) as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)


def _touched(out: Path | None, idea: dict) -> set[str]:
    """Functions and files the reference diff touches (hunk headers + paths)."""
    if out is None:
        return set()
    f = out / "candidates" / idea["id"] / "ref.diff"
    if not f.exists():
        return set()
    d = f.read_text()
    return set(re.findall(r"^\+\+\+ b/(\S+)", d, re.M)) | set(re.findall(r"^@@[^@]*@@\s*(?:async\s+)?(?:def|class)\s+(\w+)", d, re.M))


def select(accepted: list[dict], cfg: dict, want: int, out: Path | None = None,
           repaired: set[str] = frozenset()) -> list[dict]:
    """One per category first (behavioural variation). Within a category and for the rest:
    prefer tasks whose reference was never repaired (hidden tests never shown to the implementer),
    then tasks touching code no chosen task touches, then lowest wording overlap."""
    def words(i):
        return set(IDENT.findall(" ".join([i["title"], i["summary"], *i["rules"]]).lower()))

    def score(i, chosen):
        t = _touched(out, i); used = set().union(*(_touched(out, c) for c in chosen)) if chosen else set()
        code_overlap = len(t & used) / max(1, len(t))
        word_overlap = max((len(words(i) & words(c)) / max(1, len(words(i) | words(c))) for c in chosen), default=0)
        return (i["id"] in repaired, code_overlap, word_overlap)

    chosen, used_cat = [], set()
    for key in cfg["category_keys"]:
        pool = [i for i in accepted if i.get("category", "").split(":")[0].strip() == key]
        if pool and key not in used_cat and len(chosen) < want:
            best = min(pool, key=lambda i: score(i, chosen)); chosen.append(best); used_cat.add(key)
    rest = [i for i in accepted if i not in chosen]
    while rest and len(chosen) < want:
        best = min(rest, key=lambda i: score(i, chosen)); chosen.append(best); rest.remove(best)
    return chosen[:want]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tf.featuregen")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--repo", required=True); r.add_argument("--checkout", required=True)
    r.add_argument("--python", default=sys.executable); r.add_argument("--out", default="out")
    r.add_argument("--ideas", type=int, default=15); r.add_argument("--want", type=int, default=5)
    r.add_argument("--min-f2p", type=int, default=3)
    r.add_argument("--ideator", default="claude"); r.add_argument("--implementer", default="claude")
    r.add_argument("--tester", default=None, help="default: an available agent CLI from another vendor")
    r.add_argument("--reviewer", default="auto", help="spec reviewer CLI; auto = other vendor than ideator; none = skip")
    r.add_argument("--adversary", default=None, help="CLI for G7 wrong solutions; default: other vendor than implementer")
    r.add_argument("--adversaries", type=int, default=4, help="wrong solutions per candidate (0 = G7 not run)")
    r.add_argument("--min-adversary-patches", type=int, default=2,
                   help="when --adversaries > 0, fewer valid wrong patches than this rejects the candidate")
    r.add_argument("--max-adversarial-pass", type=float, default=0.25,
                   help="fraction of wrong solutions allowed to pass (an adversary can fail to inject a bug)")
    r.add_argument("--strict-validation", action="store_true", help="fail closed on unresolved feature tests and stale novelty; do not prune tests")
    r.add_argument("--no-fetch", action="store_true", help="skip `git fetch` of upstream (offline runs)")
    r.add_argument("--extra-ca", help="corporate proxy root CA to trust during Docker builds")
    rp = sub.add_parser("replay", help="re-verify stored candidates without any model")
    rp.add_argument("--repo", required=True); rp.add_argument("--checkout", required=True)
    rp.add_argument("--python", default=sys.executable); rp.add_argument("--out", default="out")
    rp.add_argument("--min-f2p", type=int, default=3)
    rp.add_argument("--max-adversarial-pass", type=float, default=0.25)
    a = ap.parse_args(argv)
    if a.cmd != "run":
        return replay(a)
    try:
        return run(a)
    except ProviderDown as e:   # nothing recorded for the unfinished idea: a re-run retries it
        print(f"PROVIDER DOWN: {e}\nStopped without recording a verdict for the current idea. Fix the CLI "
              "(sign in, wait for the rate limit, or fix its flags in config/providers.toml), check it with "
              "`python -m tf.cli providers --probe`, then re-run the same command.", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
