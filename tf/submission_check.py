"""Check the submission package against the Innodata Participant Guide (Track 1) before uploading.

  python -m tf.submission_check --tasks out/tasks [--min 5]

Each line is PASS or FAIL with the rule it checks. Exit code 0 only if every check passes.
"""
from __future__ import annotations

import argparse
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPOS = {"https://github.com/pallets/click.git", "https://github.com/pallets/click",
         "https://github.com/colinhacks/zod.git", "https://github.com/colinhacks/zod",
         "https://github.com/open-source-parsers/jsoncpp.git", "https://github.com/open-source-parsers/jsoncpp"}
BUGFIX = re.compile(r"\b(fix(es|ed)? (a |the )?bug|bug ?fix|regression in|is broken|crash(es)? when)\b", re.I)


RUN_ONLY = ("TECHNICAL.md complete", "SUBMISSION.md:", "no placeholders left")


def checks(tasks_dir: Path, minimum: int, root: Path | None = None, stage: str = "final"):
    """stage 'run': what a finished factory run must prove (tasks, Harbor, calibration, report).
    stage 'final': everything, including video, source link, public key and no placeholders."""
    for ok, what in _checks(tasks_dir, minimum, root):
        if stage == "run" and what.startswith(RUN_ONLY) and "variation table" not in what \
                and "declares models" not in what:
            continue
        yield ok, what


def _checks(tasks_dir: Path, minimum: int, root: Path | None = None):
    global ROOT
    ROOT = root or ROOT
    tasks = sorted(p for p in tasks_dir.iterdir() if (p / "task.toml").exists()) if tasks_dir.exists() else []
    yield len(tasks) >= minimum, f"at least {minimum} task packages (found {len(tasks)})"
    cats, commits = set(), set()
    for t in tasks:
        n = t.name
        for f in ("instruction.md", "task.toml", "environment/Dockerfile", "solution/solve.sh",
                  "solution/patch.diff", "tests/test.sh", "tests/fail_to_pass.json", "tests/pass_to_pass.json"):
            yield (t / f).exists(), f"{n}: has {f}"
        try:
            meta = tomllib.loads((t / "task.toml").read_text())
        except Exception as e:
            yield False, f"{n}: task.toml parses ({e})"; continue
        md = meta.get("metadata", {})
        yield bool(re.fullmatch(r"[0-9a-f]{40}", md.get("base_commit", ""))), f"{n}: base_commit is a full 40-char hash"
        yield md.get("repo") in REPOS, f"{n}: repo is one of the three designated repositories"
        yield bool(md.get("license")), f"{n}: license recorded"
        yield md.get("g7") == "pass", f"{n}: G7 adversarial gate ran and passed (g7={md.get('g7', 'missing')})"
        yield meta.get("verifier", {}).get("environment_mode") == "separate", f"{n}: separate verifier"
        commits.add(md.get("base_commit")); cats.add(md.get("category"))
        instr = (t / "instruction.md").read_text() if (t / "instruction.md").exists() else ""
        yield len(instr.split()) >= 40, f"{n}: instruction.md is a complete requirement (>= 40 words)"
        yield not BUGFIX.search(instr), f"{n}: instruction is a feature, not a bug fix"
        f2p = json.loads((t / "tests/fail_to_pass.json").read_text()) if (t / "tests/fail_to_pass.json").exists() else []
        yield len(f2p) >= 3, f"{n}: >= 3 fail-to-pass feature tests ({len(f2p)})"
        env = (t / "environment/Dockerfile").read_text() if (t / "environment/Dockerfile").exists() else ""
        yield md.get("base_commit", "x") in env and "apply" not in env, f"{n}: environment builds the UNMODIFIED repo at base_commit"
        hv = t / "tests" / "harbor_validation.json"
        h = json.loads(hv.read_text()) if hv.exists() else {}
        rc = t / "tests" / "regression_calibration.json"
        rcs = json.loads(rc.read_text()) if rc.exists() else {}
        yield rcs.get("ok") is True, f"{n}: regression set calibrated in Harbor's container and >= {rcs.get('min_retained', 0.98):.0%} retained ({rcs.get('retained_fraction')})"
        yield h.get("nop") == 0.0 and h.get("oracle") == 1.0, \
            f"{n}: official harbor nop 0.0 / oracle 1.0 recorded (nop={h.get('nop')}, oracle={h.get('oracle')})"
    if tasks:
        yield len(commits) == 1, "all tasks start from the same recorded base commit"
        yield len(cats) >= min(len(tasks), minimum), f"tasks span distinct behaviour categories ({len(cats)})"
    tech = ROOT / "TECHNICAL.md"
    txt = tech.read_text() if tech.exists() else ""
    yield bool(txt) and "[MEASURED" not in txt, "TECHNICAL.md complete (no [MEASURED] placeholders left)"
    yield "Models and tools used" in txt, "TECHNICAL.md declares models and tools (guide requirement)"
    sub = ROOT / "SUBMISSION.md"
    st = sub.read_text() if sub.exists() else ""
    yield re.search(r"Walkthrough demo video:\s*https?://\S+", st) is not None, "SUBMISSION.md: walkthrough video link filled"
    yield re.search(r"Source code:\s*https?://\S+", st) is not None, "SUBMISSION.md: source code link filled"
    yield re.search(r"tfseal public key:\s*[0-9a-f]{64}\b", st) is not None, "SUBMISSION.md: tfseal public key (64 hex chars) filled"
    yield not re.search(r"<[^>]*(paste|link to)[^>]*>|\[MEASURED", st + txt, re.I), "no placeholders left in SUBMISSION.md or TECHNICAL.md"
    yield "VARIATION:BEGIN" in st and "_no tasks yet_" not in st and "[MEASURED" not in st, "SUBMISSION.md: variation table generated"
    yield (ROOT / "README.md").exists(), "README.md with setup and run instructions"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--tasks", default="out/tasks"); ap.add_argument("--min", type=int, default=5)
    ap.add_argument("--stage", choices=["run", "final"], default="final",
                    help="run: factory output only (used by run_factory.sh); final: everything before upload")
    a = ap.parse_args(argv)
    res = list(checks(Path(a.tasks), a.min, stage=a.stage))
    for ok, what in res:
        print(("PASS " if ok else "FAIL ") + what)
    bad = sum(not ok for ok, _ in res)
    label = "run stage" if a.stage == "run" else "final submission"
    print(f"\n{len(res) - bad}/{len(res)} {label} checks pass" + ("" if not bad else f"  -> {label.upper()} NOT READY"))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
