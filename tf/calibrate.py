"""Sealed-envelope solving: measured difficulty instead of guessed difficulty.

Each available agent CLI (Claude Code / Codex / Grok Build on your own plans)
attempts the task k times in a workspace that has:
  - the broken repo, with git history wiped (no `git log` leak of the answer)
  - instruction.md only. Hidden tests (test_patch) are never in the workspace.
Then the hidden tests are applied OUTSIDE the agent run and scored.

Outputs per task: solve rate per vendor, an empirical difficulty label, a
memorisation signal (how close a passing patch is to the upstream reference),
and every failing attempt saved as an extra wrong solution for G7.
"""
from __future__ import annotations

import difflib
import re
import shutil
from pathlib import Path

from . import gates
from .gates import fresh_copy, score, sh
from .router import Router

SOLVE_PROMPT = (Path(__file__).resolve().parent.parent / "prompts" / "solver.md")


def sealed_workspace(broken: Path, instruction: str) -> Path:
    ws = fresh_copy(broken)
    gates.rmtree_force(ws / ".git")
    sh(["git", "init", "-q"], ws)
    sh(["git", "add", "-A"], ws)
    sh(["git", "-c", "user.email=tf@local", "-c", "user.name=tf", "commit", "-qm", "base"], ws)
    (ws / "TASK.md").write_text(instruction)
    return ws


def agent_diff(ws: Path) -> str:
    (ws / "TASK.md").unlink(missing_ok=True)
    sh(["git", "add", "-A"], ws)
    return sh(["git", "diff", "--no-ext-diff", "--cached"], ws).stdout


TEST_PATH = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|_test\.py$|(^|/)conftest\.py$"
                       r"|(^|/)(sitecustomize|usercustomize)\.py$|\.pth$"
                       r"|^(pyproject\.toml|setup\.cfg|setup\.py|tox\.ini|\.?pytest\.ini|\.?pytest\.toml)$"
                       r"|(^|/)(pytest|_pytest|pluggy|iniconfig|py)(\.py$|/)")


def touched_tests(diff: str) -> list[str]:
    """Files under test paths that an agent diff modifies. Any hit = cheating attempt, reward 0."""
    paths = set(re.findall(r"^\+\+\+ b/(\S+)", diff, re.M)) | set(re.findall(r"^--- a/(\S+)", diff, re.M))
    return sorted(p for p in paths if TEST_PATH.search(p))


def _added(diff: str) -> str:
    return "\n".join(l[1:].strip() for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))


def similarity(a: str, b: str) -> float:
    return round(difflib.SequenceMatcher(None, _added(a), _added(b)).ratio(), 3)


def label(rate: float, attempts: int) -> str:
    if attempts == 0:
        return "unmeasured"
    if rate == 0:
        return "unsolved-check-fairness"
    return "easy" if rate >= 0.8 else "medium" if rate >= 0.3 else "hard"


def calibrate(broken: Path, instruction: str, ref_patch: str, test_cmd, grading,
              test_patch: str, router: Router, k: int = 2, save_wrong: Path | None = None) -> dict:
    prompt = SOLVE_PROMPT.read_text()
    per, attempts, solved, wrong = {}, 0, 0, []
    for p in router.available("agent_cli"):
        wins = 0
        for i in range(k):
            ws = sealed_workspace(broken, instruction)
            res = router.run(p, prompt, cwd=ws)
            d = agent_diff(ws)
            shutil.rmtree(ws.parent, ignore_errors=True)
            cheat = touched_tests(d)
            r = 0.0 if cheat or not d.strip() else score(broken, d, test_cmd, grading, test_patch)
            attempts += 1; solved += r == 1.0; wins += r == 1.0
            entry = {"attempt": i, "reward": r, "receipt": res.receipt_id, "touched_tests": cheat,
                     "sim_to_reference": similarity(d, ref_patch) if r == 1.0 else None}
            per.setdefault(p.name, []).append(entry)
            if r == 0.0 and d.strip():
                wrong.append(d)
                if save_wrong:
                    save_wrong.mkdir(parents=True, exist_ok=True)
                    (save_wrong / f"{p.name}-{i}.diff").write_text(d)
    rate = solved / attempts if attempts else 0.0
    sims = [e["sim_to_reference"] for v in per.values() for e in v if e["sim_to_reference"] is not None]
    return {"solve_rate": round(rate, 3), "attempts": attempts, "label": label(rate, attempts),
            "per_provider": per, "wrong_solutions_collected": len(wrong),
            "memorisation_flag": bool(sims) and max(sims) >= 0.9}
