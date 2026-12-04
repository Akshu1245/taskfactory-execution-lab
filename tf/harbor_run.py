"""Run the OFFICIAL Harbor validation matrix on task folders and calibrate regression lists.

  python -m tf.harbor_run check   tasks/<t> [...]   # harbor nop + oracle, expects 0.0 / 1.0
  python -m tf.harbor_run calibrate tasks/<t> [...] # set pass_to_pass from Harbor's own container

Why calibrate: a regression list measured on the developer's machine can include tests that
cannot pass in the task container (missing system tools, install metadata). The guide's reward
rule gives 0.0 if any regression test fails, so the list must be measured where grading runs.
Calibration only REMOVES tests that fail in the container with the untouched repo (nop run);
it never adds tests and never touches feature tests.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .atomic import atomic_text
from . import observe, evidence

HARBOR = os.environ.get("HARBOR_BIN", "harbor")
MIN_RETAINED = float(os.environ.get("TF_MIN_REGRESSION_RETAINED", "0.98"))   # else the task is rejected


def run(task: Path, agent: str, out_root: Path, timeout: int = 3600) -> dict:
    with observe.span("harbor", task=task.name, agent=agent) as (sid, status):
        result = _run(task, agent, out_root, timeout, sid)
        status.update(exit=result['exit'], reward=result['reward'])
        return result


def _run(task, agent, out_root, timeout, sid):
    import threading
    capture = evidence.begin(task, agent)
    out_root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=f"{agent}-", dir=out_root))
    cmd = [HARBOR, "run", "-p", str(task), "-a", agent, "-k", "1", "-o", str(out), "--no-delete", "-y"]
    print(f"[harbor] {task.name}: agent={agent} (Docker build + full test suite; streaming output)",
          flush=True)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    tail: list[str] = []

    def _drain():
        assert p.stdout is not None
        for line in p.stdout:
            observe.write_log(sid, "stdout", line)
            sys.stdout.write(line)
            sys.stdout.flush()
            tail.append(line)
            if len(tail) > 80:
                tail.pop(0)

    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    try:
        rc = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        rc = 124
    # Drain buffered output before closing stdout; closing while the reader is
    # active can discard the last diagnostic line or block on the pipe lock.
    t.join(timeout=2)
    if not t.is_alive() and p.stdout:
        p.stdout.close()
    rewards = list(out.rglob("verifier/reward.txt"))
    junits = list(out.rglob("verifier/junit.xml"))
    details = list(out.rglob("verifier/details.json"))
    exc = []
    for r in out.rglob("result.json"):
        try:
            info = json.loads(r.read_text()).get("exception_info")
        except (OSError, ValueError, AttributeError):
            exc.append("MalformedResult")
            continue
        if info:
            exc.append(info.get("exception_type") if isinstance(info, dict) else "MalformedException")
    reward = None
    if rc == 0 and not exc and len(rewards) == 1:
        try:
            value = float(rewards[0].read_text())
            if 0.0 <= value <= 1.0:
                reward = value
        except (OSError, ValueError):
            pass
    detail = None
    if reward is not None and details:
        try:
            if len(details) != 1:
                raise ValueError("multiple verifier details")
            detail = json.loads(details[0].read_text())
            if not isinstance(detail, dict):
                raise ValueError("invalid verifier details")
        except (OSError, ValueError):
            exc.append("MalformedDetails")
            reward = None
    result = {"agent": agent, "exit": rc,
            "reward": reward,
            "junit": str(junits[0]) if reward is not None and len(junits) == 1 else None,
            "details": detail, "exceptions": exc,
            "log_tail": "".join(tail)[-1500:]}
    evidence.finish(capture, task, out, result)
    return result


def junit_status(path: str) -> dict[str, bool]:
    got = {}
    seen = set()
    for tc in ET.parse(path).getroot().iter("testcase"):
        if tc.get("classname") is None or tc.get("name") is None:
            raise ValueError("missing JUnit identity")
        tid = f"{tc.get('classname')}::{tc.get('name')}"
        if tid in seen:
            raise ValueError("duplicate JUnit identity")
        seen.add(tid)
        if any(c.tag == "skipped" for c in tc):
            continue
        got[tid] = not any(c.tag in ("failure", "error") for c in tc)
    return got


def regression_stats(got: dict[str, bool], f2p: list[str], p2p_old: list[str], skipped: int,
                     min_retained: float = None) -> tuple[dict, list[str], list[str]]:
    """Pure calibration rule. Returns (stats, p2p_new, feature_tests_passing_at_base).
    A task is rejected (stats['ok'] False) if a feature test already passes at base, if there are
    no regression tests at all, or if fewer than `min_retained` of them survive in the container."""
    min_retained = MIN_RETAINED if min_retained is None else min_retained
    leaked = [t for t in f2p if got.get(t, False)]
    p2p_new = [t for t in p2p_old if got.get(t, False)]
    dropped = sorted(set(p2p_old) - set(p2p_new))
    not_collected = [t for t in dropped if t not in got]
    retained = len(p2p_new) / len(p2p_old) if p2p_old else 0.0
    why = []
    if leaked:
        why.append(f"{len(leaked)} feature test(s) already pass at base")
    if not p2p_old:
        why.append("no regression tests available")
    elif retained < min_retained:
        why.append(f"regression set shrank to {retained:.1%} (< {min_retained:.0%})")
    stats = {"source": "harbor nop run in the task's own verifier container",
             "original": len(p2p_old), "collected_in_container": len(got), "skipped_in_container": skipped,
             "kept": len(p2p_new), "dropped": len(dropped), "dropped_not_collected": len(not_collected),
             "dropped_failing": len(dropped) - len(not_collected), "retained_fraction": round(retained, 4),
             "min_retained": min_retained, "ok": not why, "why": "; ".join(why), "dropped_tests": dropped}
    return stats, p2p_new, leaked


def calibrate(task: Path) -> dict:
    tests = task / "tests"
    # Invalidate previous final evidence before changing the regression set.
    (tests / "harbor_validation.json").unlink(missing_ok=True)
    stats_file = tests / "regression_calibration.json"
    original_file = tests / "pass_to_pass_original.json"
    p2p_old = json.loads((tests / "pass_to_pass.json").read_text())
    if original_file.exists():
        p2p_old = json.loads(original_file.read_text())
    elif stats_file.exists():
        # Migrate legacy calibrated tasks: recorded dropped IDs recover the denominator.
        previous = json.loads(stats_file.read_text())
        p2p_old = sorted(set(p2p_old) | set(previous.get("dropped_tests", [])))
    atomic_text(original_file, json.dumps(p2p_old, indent=1))
    atomic_text(stats_file, json.dumps({"ok": False, "why": "calibration in progress"}))
    with tempfile.TemporaryDirectory(prefix="tf-harbor-") as directory:
        nop = run(task, "nop", Path(directory))
        if nop["reward"] != 0.0 or not nop["junit"]:
            why = "nop failed or produced no valid junit"
            atomic_text(stats_file, json.dumps({"ok": False, "why": why}))
            return {"task": task.name, "ok": False, "why": why, "nop": nop}
        try:
            got = junit_status(nop["junit"])
            raw = ET.parse(nop["junit"]).getroot()
        except (ValueError, OSError, ET.ParseError):
            why = "invalid or ambiguous calibration JUnit"
            atomic_text(stats_file, json.dumps({"ok": False, "why": why}))
            return {"task": task.name, "ok": False, "why": why, "nop": nop}
        skipped = sum(1 for tc in raw.iter("testcase") if any(c.tag == "skipped" for c in tc))
        f2p = json.loads((tests / "fail_to_pass.json").read_text())
        stats, p2p_new, leaked = regression_stats(got, f2p, p2p_old, skipped)
        if stats["ok"]:
            atomic_text(tests / "pass_to_pass.json", json.dumps(p2p_new, indent=1))
        atomic_text(stats_file, json.dumps(stats, indent=1))
        return {"task": task.name, "ok": stats["ok"], "why": stats["why"], "feature_tests_passing_at_base": leaked,
                "regression_original": stats["original"], "regression_kept": stats["kept"],
                "regression_dropped": stats["dropped"], "retained_fraction": stats["retained_fraction"]}


def check(task: Path) -> dict:
    (task / "tests" / "harbor_validation.json").unlink(missing_ok=True)
    out = Path(tempfile.mkdtemp(prefix="tf-harbor-"))
    nop, ora = run(task, "nop", out), run(task, "oracle", out)
    res = {"task": task.name, "nop": nop["reward"], "oracle": ora["reward"],
           "valid": nop["reward"] == 0.0 and ora["reward"] == 1.0,
           "nop_details": nop["details"], "oracle_details": ora["details"],
           "exceptions": nop["exceptions"] + ora["exceptions"]}
    atomic_text(task / "tests" / "harbor_validation.json", json.dumps(res, indent=1))
    shutil.rmtree(out, ignore_errors=True)
    return res


def main(argv=None) -> int:
    a = argv or sys.argv[1:]
    if len(a) < 2 or a[0] not in ("check", "calibrate"):
        print(__doc__); return 1
    fn = check if a[0] == "check" else calibrate
    ok = True
    for t in a[1:]:
        r = fn(Path(t))
        ok &= bool(r.get("valid", r.get("ok")))
        print(json.dumps({k: v for k, v in r.items() if not k.endswith("details")}))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
