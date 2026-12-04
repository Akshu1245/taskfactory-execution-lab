"""One command, every platform: prerequisites -> click at base commit -> generate -> official Harbor
matrix -> report -> run-stage verdict. Same code on Linux, macOS, WSL2 and native Windows.

  python3 -m tf.run_factory [--workdir .run] [--implementer claude] [--tester codex] [--adversary X]
  (Windows PowerShell: py -3 -m tf.run_factory ...   or   scripts\\run_factory.ps1)

Exit codes: 0 RUN OK (>= 5 tasks, each Harbor nop 0.0 / oracle 1.0, calibrated, report written)
            2 prerequisite missing (tools, or a chosen agent CLI missing / not answering READY)
            3 no task accepted yet   4 run not OK (FAIL lines printed)
            5 an agent CLI went down mid-run (signed out, rate-limited, bad flags): nothing was
              recorded for the unfinished idea; fix the CLI and re-run the same command
            6 --no-docker: tasks were generated and exported, but Harbor was NOT run; every task
              still needs the official nop / oracle check with Docker before submission
Exit 0 is NOT "ready to upload": the final stage also needs the video, links and tfseal key.
--no-docker: no Docker or Harbor needed. Runs generation, export, report and gallery, then the
run-stage check (its Harbor lines stay FAIL). Never exits 0.
Resumable: re-running never re-spends model quota on finished candidates.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / "config" / "repos" / "click.toml"
WINDOWS = os.name == "nt"


def say(msg: str) -> None:
    print(f"[taskfactory] {msg}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, tee: Path | None = None) -> int:
    """Run a step, streaming its output (and optionally copying it to a file)."""
    say("$ " + " ".join(str(c) for c in cmd))
    p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    fh = tee.open("w") if tee else None
    for line in p.stdout:
        sys.stdout.write(line)
        if fh:
            fh.write(line)
    p.wait()
    if fh:
        fh.close()
    return p.returncode


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if WINDOWS else "bin/python")


def in_wsl() -> bool:
    return hasattr(os, "uname") and "microsoft" in os.uname().release.lower()


def preflight(no_docker: bool = False) -> list[str]:
    problems = []
    if sys.version_info < (3, 11):
        problems.append(f"Python 3.11+ required (found {sys.version.split()[0]})")
    tools = [("git", "install Git")]
    if not no_docker:
        tools += [("docker", "install Docker Desktop (WSL2 backend on Windows)"),
                  ("harbor", 'pip install "harbor==0.25.*"')]
    for tool, hint in tools:
        if not shutil.which(tool):
            problems.append(f"missing: {tool} ({hint})")
    if no_docker:
        say("--no-docker: Docker and Harbor are not checked and will not be run")
        return problems
    if shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode:
        problems.append("Docker is installed but not running (start Docker Desktop; on WSL enable "
                        "Settings > Resources > WSL Integration for your distro)")
    if shutil.which("harbor"):
        v = subprocess.run(["harbor", "--version"], capture_output=True, text=True).stdout.strip()
        if not v.startswith("0.25."):
            problems.append(f"Harbor 0.25.x required, found {v or 'unknown'}")
    if WINDOWS:
        say("native Windows: supported for generation; Harbor's Windows support is unverified. "
            "If a Harbor step fails, run this command inside WSL2 (see WINDOWS.md).")
    if in_wsl() and str(ROOT).startswith("/mnt/"):
        say("WARNING: running from a Windows drive (/mnt/...) inside WSL is slow and breaks file "
            "permissions. Copy the folder into your WSL home (~) first (see WINDOWS.md).")
    return problems


KEEP_AWAKE_PS = ("Add-Type -Name P -Namespace W -MemberDefinition '[DllImport(\"kernel32.dll\")] public static extern "
                 "uint SetThreadExecutionState(uint f);'; [W.P]::SetThreadExecutionState(0x80000001) | Out-Null; "
                 "while ($true) { Start-Sleep 60 }")


def keep_awake():
    """Best effort: ask Windows not to sleep while the run is going (native, or from WSL through
    powershell.exe). Returns a stop() callable. Closing the lid can still sleep the laptop."""
    if WINDOWS:
        import ctypes
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            say("keep-awake: on (Windows will not sleep while this runs)")
            return lambda: ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            return lambda: None
    ps = shutil.which("powershell.exe") if in_wsl() else None
    if not ps:
        return lambda: None
    try:
        h = subprocess.Popen([ps, "-NoProfile", "-WindowStyle", "Hidden", "-Command", KEEP_AWAKE_PS],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return lambda: None
    say("keep-awake: on (a hidden powershell.exe keeps Windows awake until the run ends)")
    return h.kill


def agent_problems(roles: dict[str, str | None]) -> list[str]:
    """Every agent the run will use must be configured, on PATH and answer one tiny prompt."""
    import tempfile
    from .router import ProviderDown, Router
    rt = Router(receipts=Path(tempfile.mkdtemp()) / "preflight.jsonl")
    problems = []
    for role, name in roles.items():
        if not name:
            continue
        p = rt.providers.get(name)
        if p is None:
            problems.append(f"{role} '{name}' is not in config/providers.toml"); continue
        if not p.available():
            problems.append(f"{role} '{name}': `{p.cmd[0] if p.cmd else name}` is not on PATH (install it, then sign in)"); continue
        p.timeout_sec = 120
        try:
            out = rt.run(p, "Reply with exactly the word READY and nothing else.", cwd=Path(tempfile.mkdtemp())).output
            if "READY" not in out:
                problems.append(f"{role} '{name}' did not answer READY: {out.strip()[-160:]!r}")
            else:
                say(f"agent {role} '{name}': READY")
        except ProviderDown as e:
            problems.append(f"{role} '{name}' is down: {e}")
    return problems


def prepare(work: Path, sha: str, skip_setup: bool) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    click = work / "click"
    if not click.exists():
        if run(["git", "clone", "-q", "https://github.com/pallets/click.git", click]):
            raise SystemExit(2)
    run(["git", "-C", click, "fetch", "-q", "origin", "main"])
    if run(["git", "-C", click, "checkout", "-q", sha]):
        raise SystemExit(2)
    py = venv_python(work / "venv")
    if not skip_setup:
        if not py.exists() and run([sys.executable, "-m", "venv", work / "venv"]):
            raise SystemExit(2)
        if run([py, "-m", "pip", "-q", "install", "-e", click, "-r", ROOT / "requirements.txt"]):
            raise SystemExit(2)
    return py


def tasks_in(out: Path) -> list[Path]:
    d = out / "tasks"
    return sorted(p for p in d.iterdir() if (p / "task.toml").exists()) if d.exists() else []


def main(argv=None, steps=None) -> int:
    ap = argparse.ArgumentParser(prog="tf.run_factory", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workdir", default=str(ROOT / ".run"))
    ap.add_argument("--implementer", default="claude"); ap.add_argument("--tester")
    ap.add_argument("--adversary"); ap.add_argument("--ideas", type=int, default=15)
    ap.add_argument("--adversaries", type=int, default=4)
    ap.add_argument("--strict-validation", action="store_true", help="strict challenger quality policy (fresh workdir)")
    ap.add_argument("--studio", action="store_true", help="open the local Studio in your browser")
    ap.add_argument("--skip-setup", action="store_true", help="reuse the existing venv as is")
    ap.add_argument("--extra-ca", help="corporate proxy root CA for Docker builds")
    ap.add_argument("--no-docker", action="store_true",
                    help="generate and export tasks without Docker/Harbor (exit 6); Harbor must still be run later")
    a = ap.parse_args(argv)
    if a.strict_validation:
        import math
        try:
            floor = float(os.environ.get("TF_MIN_REGRESSION_RETAINED", "0.98"))
        except ValueError:
            floor = float("nan")
        if not math.isfinite(floor) or not .98 <= floor <= 1:
            say("strict validation: regression retention floor must be between 0.98 and 1.0")
            return 2
    # Every pipeline step is a child Python that stores model text (specs, tests, diffs). On Windows
    # the default text encoding is the ANSI code page (cp1252), where write_text('→') raises.
    # UTF-8 mode (the default from Python 3.15, PEP 686) makes every child read and write UTF-8.
    os.environ["PYTHONUTF8"] = "1"
    st = steps or {"preflight": preflight, "prepare": prepare, "run": run}
    py, me = sys.executable, [sys.executable, "-m"]

    problems = st["preflight"](no_docker=True) if a.no_docker else st["preflight"]()
    if not problems:   # only spend a probe once the tools are there
        problems = st.get("agents", agent_problems)(
            {"implementer": a.implementer, "tester": a.tester, "adversary": a.adversary})
    if problems:
        for p in problems:
            say("PREREQUISITE: " + p)
        return 2
    stop = st.get("keep_awake", keep_awake)()
    try:
        return _main(a, st, py, me)
    finally:
        stop()


def _main(a, st, py, me) -> int:
    from . import dashboard
    work = Path(a.workdir).resolve(); out = work / "out"
    dash = dashboard.start_background(out)
    try:
        if dash and getattr(a, "studio", False):
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{dash[1]}")
        rc = _main_body(a, st, py, me, work, out, dash)
        dashboard.emit(out, "run_complete" if rc == 0 else "run_stopped", detail=f"exit={rc}")
        return rc
    finally:
        if dash:
            dash[0].shutdown()
            dash[0].server_close()


def _main_body(a, st, py, me, work: Path, out: Path, dash) -> int:
    from . import dashboard
    if dash:
        say(f"live dashboard: http://127.0.0.1:{dash[1]} (auto-refreshes every 2s)")
    dashboard.emit(out, "prepare", detail=f"workdir={work}")
    sha = tomllib.loads(CFG.read_text())["base_commit"]
    vpy = st["prepare"](work, sha, a.skip_setup)

    gen = [*me, "tf.featuregen", "run", "--repo", CFG, "--checkout", work / "click", "--python", vpy,
           "--out", out, "--ideas", str(a.ideas), "--want", "5", "--adversaries", str(a.adversaries),
           "--max-adversarial-pass", "0.25", "--implementer", a.implementer]
    gen += ["--strict-validation"] if getattr(a, "strict_validation", False) else []
    gen += ["--tester", a.tester] if a.tester else []
    gen += ["--adversary", a.adversary] if a.adversary else []
    gen += ["--extra-ca", a.extra_ca] if a.extra_ca else []
    rc = st["run"](gen, cwd=ROOT)
    if rc == 5:
        say("STOPPED: an agent CLI is down (see PROVIDER DOWN above). Nothing was recorded for the "
            "unfinished idea. Fix it, check with `python -m tf.cli providers --probe`, re-run the same command.")
        return 5
    if rc:
        say("WARNING: fewer than 5 tasks accepted; validating what exists, the run will exit non-zero")

    tasks = tasks_in(out)
    if not tasks:
        say(f"no task accepted yet: read {out / 'candidates.csv'}, then re-run (resumable)")
        return 3
    if a.no_docker:
        return _no_docker_tail(st, py, me, out, tasks)
    dashboard.emit(out, "harbor_calibrate", detail=f"tasks={len(tasks)}")
    if st["run"]([*me, "tf.harbor_run", "calibrate", *tasks], cwd=ROOT):
        say("WARNING: some tasks failed regression calibration")
    dashboard.emit(out, "harbor_check", detail=f"tasks={len(tasks)}")
    st["run"]([*me, "tf.harbor_run", "check", *tasks], cwd=ROOT, tee=out / "harbor_check.jsonl")
    dashboard.emit(out, "report")
    st["run"]([*me, "tf.report", "--out", out, "--write"], cwd=ROOT)
    st["run"]([py, ROOT / "scripts" / "build_gallery.py", out / "tasks", out / "gallery.html"], cwd=ROOT)
    say(f"Tasks: {out / 'tasks'}   Results: {out / 'RESULTS.md'}   Gallery: {out / 'gallery.html'}")
    dashboard.emit(out, "submission_check")
    if st["run"]([*me, "tf.submission_check", "--tasks", out / "tasks", "--stage", "run"], cwd=ROOT) == 0:
        say("RUN OK. Before upload: record the video, fill SUBMISSION.md, seal, then:")
        say(f"  python -m tf.submission_check --tasks {out / 'tasks'} --stage final")
        return 0
    say(f"RUN NOT OK: see the FAIL lines above. Re-run (resumable) or send {out} to review.")
    return 4


def _no_docker_tail(st, py, me, out: Path, tasks: list[Path]) -> int:
    """--no-docker: report and gallery from the generated tasks, then the run-stage check.
    Harbor is never called, and nothing claims it ran: the Harbor lines of the check stay FAIL.
    tf.report runs without --write, so TECHNICAL.md / SUBMISSION.md are not filled from an
    unvalidated run."""
    st["run"]([*me, "tf.report", "--out", out], cwd=ROOT)
    st["run"]([py, ROOT / "scripts" / "build_gallery.py", out / "tasks", out / "gallery.html"], cwd=ROOT)
    say(f"Tasks: {out / 'tasks'}   Results: {out / 'RESULTS.md'}   Gallery: {out / 'gallery.html'}")
    st["run"]([*me, "tf.submission_check", "--tasks", out / "tasks", "--stage", "run"], cwd=ROOT)
    print(f"GENERATED: {len(tasks)} tasks. HARBOR NOT RUN: validate with Docker before submission.", flush=True)
    return 6


if __name__ == "__main__":
    raise SystemExit(main())
