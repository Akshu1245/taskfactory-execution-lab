"""Deterministic validity gates. No LLM decides anything here: only executed tests.

A candidate task = (broken repo at HEAD, reference patch, test command).
Gates:
  G1 base_runs        test suite runs on the broken repo and yields results
  G2 fail_to_pass     >= 1 test fails on broken and passes with the reference
  G3 no_regressions   no test that passed on broken fails with the reference
  G4 deterministic    reference run twice -> identical results (flaky tests dropped)
  G5 nop_scores_zero  untouched repo fails the grading set
  G6 mutation_kill    auto-generated wrong variants of the reference are caught
  G7 adversarial      LLM-written plausible-wrong solutions are caught (None = not run)
"""
from __future__ import annotations

import ast
import os
import re
import shutil
import sys
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from . import observe


def rmtree_force(path) -> None:
    """shutil.rmtree that also works on Windows, where git marks object files read-only."""
    import stat

    def _retry(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE); func(p)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:
        shutil.rmtree(path, onerror=_retry)


def split_env(args: list[str]) -> tuple[list[str], dict | None]:
    """Portable `env K=V ... cmd`: the leading `env K=V` tokens become an environment dict, so the
    same command list works on Linux, macOS, WSL and native Windows (which has no `env` binary)."""
    if not args or args[0] != "env":
        return list(args), None
    env, i = dict(os.environ), 1
    while i < len(args) and "=" in args[i] and not args[i].startswith("-"):
        k, v = args[i].split("=", 1); env[k] = v; i += 1
    return list(args[i:]), env


def sh(args, cwd, check=True, timeout=900):
    argv, env = split_env(args)
    if observe.root():
        env = dict(os.environ if env is None else env)
        env.pop("TF_TRACE_DIR", None)
        env.pop("TF_EVIDENCE_DIR", None)
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=check, timeout=timeout, env=env)


def fresh_copy(src: Path) -> Path:
    dst = Path(tempfile.mkdtemp(prefix="tf-ws-")) / "repo"
    shutil.copytree(src, dst, symlinks=True)
    return dst


def apply_patch(ws: Path, patch: str) -> bool:
    if not patch.strip():
        return True
    # Exact bytes first: `git diff` output is LF, and so is a normal checkout. On Windows a working
    # tree can also be CRLF (core.autocrlf=true); only there, retry with CRLF lines, which is what
    # text-mode writing used to produce. Linux behaviour is unchanged.
    tries = [patch]
    if os.name == "nt":
        tries.append(patch.replace("\r\n", "\n").replace("\n", "\r\n"))
    p = ws / ".tf.patch"
    try:
        for data in tries:
            p.write_bytes(data.encode("utf-8"))
            if sh(["git", "apply", "--whitespace=nowarn", str(p)], ws, check=False).returncode == 0:
                return True
        return False
    finally:
        p.unlink(missing_ok=True)


def run_tests(ws: Path, test_cmd: list[str]) -> dict[str, bool]:
    """test_cmd must write JUnit XML to {junit}. Returns {test_id: passed}."""
    with observe.span("test_suite") as (sid, result):
        got = _run_tests(ws, test_cmd, sid)
        result.update(collected=len(got), passed=sum(got.values()), failed=sum(not v for v in got.values()), observed=bool(got))
        return got


def _run_tests(ws, test_cmd, sid):
    # report lives OUTSIDE the workspace so it can never be committed into an agent's repo
    fd, junit_s = tempfile.mkstemp(prefix="tf-junit-", suffix=".xml"); os.close(fd)
    junit = Path(junit_s); junit.unlink()
    try:
        proc = sh([a.replace("{junit}", str(junit)) for a in test_cmd], ws, check=False)
        if sid:
            observe.write_log(sid, "stdout", proc.stdout or "")
            observe.write_log(sid, "stderr", proc.stderr or "")
        # pytest 0/1 are normal results; interruption/internal/usage errors are not.
        if proc.returncode not in (0, 1) or not junit.is_file():
            return {}
        root = ET.parse(junit).getroot()
        res = {}
        seen = set()
        for tc in root.iter("testcase"):
            tid = f"{tc.get('classname')}::{tc.get('name')}"
            if tid in seen or tc.get('classname') is None or tc.get('name') is None:
                return {}  # ambiguous evidence is not a valid run
            seen.add(tid)
            if any(child.tag == "skipped" for child in tc):
                continue
            res[tid] = not any(child.tag in ("failure", "error") for child in tc)
        if (proc.returncode == 0 and not all(res.values())) or (proc.returncode == 1 and all(res.values())):
            return {}
        return res
    except (ET.ParseError, OSError, subprocess.TimeoutExpired):
        return {}
    finally:
        junit.unlink(missing_ok=True)


def score_observed(ws_src: Path, patch: str, test_cmd, grading: list[str], test_patch: str = "") -> float | None:
    """None = no trustworthy execution evidence, not a successfully rejected defect."""
    ws = fresh_copy(ws_src)
    try:
        if not apply_patch(ws, patch) or not apply_patch(ws, test_patch):
            return None
        r = run_tests(ws, test_cmd)
        if not r or not grading:
            return None
        if all(r.get(t, False) for t in grading):
            return 1.0
        # A missing test alone is not evidence of a behavioral defect. An explicit
        # failing test (including a reported collection error) is required.
        return 0.0 if any(v is False for v in r.values()) else None
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)


def score(ws_src: Path, patch: str, test_cmd, grading: list[str], test_patch: str = "") -> float:
    """Legacy binary scoring for local solver calibration; official Harbor unchanged."""
    result = score_observed(ws_src, patch, test_cmd, grading, test_patch)
    return 0.0 if result is None else result


def adversarial_report(broken, wrong_patches, test_cmd, grading, test_patch, max_pass):
    from concurrent.futures import ThreadPoolExecutor
    if not wrong_patches:
        return {"tried": 0, "passed_hidden_tests": [], "inconclusive": []}, None
    with ThreadPoolExecutor(max_workers=min(4, len(wrong_patches))) as ex:
        scores = list(ex.map(lambda w: score_observed(broken, w, test_cmd, grading, test_patch), wrong_patches))
    passed = [i for i, result in enumerate(scores) if result == 1.0]
    invalid = [i for i, result in enumerate(scores) if result is None]
    observe.event("adversary.result", outcomes=scores)
    return {"tried": len(scores), "passed_hidden_tests": passed, "inconclusive": invalid}, not invalid and len(passed)/len(scores) <= max_pass


# ---------- mutation generator (wrong-but-plausible variants) ----------
_MUTATIONS = [
    (r" <= ", " < "), (r" < ", " <= "), (r" >= ", " > "), (r" > ", " >= "),
    (r" == ", " != "), (r" != ", " == "), (r" \+ ", " - "), (r" - ", " + "),
    (r" and ", " or "), (r" or ", " and "), (r"\bTrue\b", "False"), (r"\bFalse\b", "True"),
]
_INT = re.compile(r"(?<![\w.])(\d+)(?![\w.])")


def _added_lines(diff: str) -> dict[str, set[int]]:
    out, cur, ln = {}, None, 0
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]; out.setdefault(cur, set())
        elif line.startswith("@@"):
            ln = int(re.search(r"\+(\d+)", line).group(1))
        elif cur and line.startswith("+") and not line.startswith("+++"):
            out[cur].add(ln); ln += 1
        elif cur and not line.startswith("-"):
            ln += 1
    return out


_STR_PREFIX = re.compile(r"(?i)^([rbu]*)('''|\"\"\"|'|\")")


def _string_spans(line: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of string literals on one source line. f-strings (Python 3.12+ emits
    FSTRING_START..FSTRING_END) are returned with text '' so they are protected but not mutated."""
    import io
    import tokenize
    spans, fstart = [], None
    fs_start = getattr(tokenize, "FSTRING_START", -1); fs_end = getattr(tokenize, "FSTRING_END", -2)
    try:
        for tok in tokenize.generate_tokens(io.StringIO(line).readline):
            if tok.start[0] != 1 or tok.end[0] != 1:
                continue
            if tok.type == tokenize.STRING:
                is_f = "f" in _STR_PREFIX.match(tok.string).group(1).lower() if _STR_PREFIX.match(tok.string) else False
                spans.append((tok.start[1], tok.end[1], "" if is_f else tok.string))
            elif tok.type == fs_start:
                fstart = tok.start[1]
            elif tok.type == fs_end and fstart is not None:
                spans.append((fstart, tok.end[1], "")); fstart = None
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return spans


def _line_mutations(src: str) -> list[str]:
    """Single-defect variants of one line: operators/ints outside strings, and string contents."""
    stripped = src.strip()
    if not stripped or stripped.startswith("#"):
        return []
    spans = _string_spans(src)
    if spans and stripped == src[spans[0][0]:spans[-1][1]].strip():
        return []                                    # line is only a string: docstring/prose
    inside = lambda i: any(a <= i < b for a, b, _ in spans)
    out = []
    for pat, rep in _MUTATIONS:
        m = next((m for m in re.finditer(pat, src) if not inside(m.start())), None)
        if m:
            out.append(src[:m.start()] + re.sub(pat, rep, m.group(0), count=1) + src[m.end():])
    m = next((m for m in _INT.finditer(src) if not inside(m.start())), None)
    if m:
        out.append(src[:m.start()] + str(int(m.group(1)) + 1) + src[m.end():])
    for a, b, text in [sp for sp in spans if sp[2]][:2]:   # alter literal content: messages, flags, keys
        q = _STR_PREFIX.match(text)
        if q:
            k = q.end()
            out.append(src[:a] + text[:k] + "MUT" + text[k:] + src[b:])
    return out


def _multiline_string_lines(source: str) -> set[int]:
    """1-based numbers of every line covered by a string that spans more than one line (docstrings,
    any triple-quoted text, multi-line f-strings). Prose is never mutated; a per-line check cannot
    see that the inner lines of such a string are string content."""
    import io
    import tokenize
    fs_start = getattr(tokenize, "FSTRING_START", -1); fs_end = getattr(tokenize, "FSTRING_END", -2)
    out: set[int] = set()
    starts: list[int] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.STRING and tok.end[0] > tok.start[0]:
                out.update(range(tok.start[0], tok.end[0] + 1))
            elif tok.type == fs_start:
                starts.append(tok.start[0])
            elif tok.type == fs_end and starts:
                first = starts.pop()
                if tok.end[0] > first:
                    out.update(range(first, tok.end[0] + 1))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return out


def mutants(broken: Path, ref_patch: str, limit: int = 16) -> list[str]:
    """Patches (vs base) = reference with exactly one small defect on an added line:
    a flipped operator/boolean, an off-by-one integer, or an altered string literal."""
    ws = fresh_copy(broken)
    try:
        apply_patch(ws, ref_patch)
        added = _added_lines(sh(["git", "diff", "-U0"], ws).stdout)
        found: list[str] = []
        for rel, lines in sorted(added.items()):
            f = ws / rel
            if f.suffix != ".py":
                continue
            original = f.read_bytes().decode("utf-8").splitlines(keepends=True)   # keep line endings
            prose = _multiline_string_lines("".join(original))
            for n in sorted(lines - prose):
                src = original[n - 1]
                for mutated in _line_mutations(src):
                    if mutated == src:
                        continue
                    trial = original.copy(); trial[n - 1] = mutated
                    try:
                        ast.parse("".join(trial))
                    except SyntaxError:
                        continue
                    f.write_bytes("".join(trial).encode("utf-8"))
                    found.append(sh(["git", "diff", "--no-ext-diff"], ws).stdout)
                    f.write_bytes("".join(original).encode("utf-8"))
                    if len(found) >= limit:
                        return found
        return found
    finally:
        shutil.rmtree(ws.parent, ignore_errors=True)


# ---------- the validator ----------
def validate(broken: Path, ref_patch: str, test_cmd: list[str], wrong_patches: list[str] = (),
             test_patch: str = "", min_mutation_kill: float = 0.6, max_adversarial_pass: float = 0.25) -> dict:
    rep: dict = {"gates": {}}
    g = rep["gates"]

    ws = fresh_copy(broken)
    base = run_tests(ws, test_cmd) if apply_patch(ws, test_patch) else {}
    shutil.rmtree(ws.parent, ignore_errors=True)
    g["G1_base_runs"] = bool(base)

    runs = []
    for _ in range(2):
        ws = fresh_copy(broken)
        ok = apply_patch(ws, ref_patch) and apply_patch(ws, test_patch)
        runs.append(run_tests(ws, test_cmd) if ok else {})
        shutil.rmtree(ws.parent, ignore_errors=True)
    stable = {t for t in runs[0] if runs[1].get(t) == runs[0][t]}
    rep["flaky"] = sorted((set(runs[0]) | set(runs[1])) - stable)   # recorded; any flake fails G4
    g["G4_deterministic"] = bool(runs[0]) and stable == set(runs[0]) == set(runs[1])
    ref = {t: runs[0][t] for t in stable}

    f2p = sorted(t for t, ok in ref.items() if ok and not base.get(t, False))
    p2p = sorted(t for t, ok in ref.items() if ok and base.get(t, False))
    regress = sorted(t for t, ok in base.items() if ok and not ref.get(t, False))
    g["G2_fail_to_pass"] = len(f2p) > 0
    g["G3_no_regressions"] = not regress
    grading = f2p + p2p
    # The baseline just executed the identical no-op + hidden test inputs.
    # Reuse only this invocation's result; final Harbor still runs independently.
    g["G5_nop_scores_zero"] = bool(base and grading) and not all(base.get(t, False) for t in grading)

    from concurrent.futures import ThreadPoolExecutor
    ms = mutants(broken, ref_patch)
    workers = min(4, max(1, len(ms)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda m: score_observed(broken, m, test_cmd, grading, test_patch), ms))
    killed = sum(r == 0.0 for r in results)
    rep["mutation"] = {"generated": len(ms), "killed": killed, "inconclusive": sum(r is None for r in results)}
    observe.event("mutation.result", **rep["mutation"], outcomes=results)
    g["G6_mutation_kill"] = bool(ms) and killed / len(ms) >= min_mutation_kill

    rep["adversarial"], g["G7_adversarial"] = adversarial_report(
        broken, wrong_patches, test_cmd, grading, test_patch, max_adversarial_pass)

    rep.update(reference_patch=ref_patch, test_patch=test_patch, fail_to_pass=f2p, pass_to_pass=p2p, regressions=regress,
               valid=all(v for v in g.values() if v is not None))
    observe.event("gates.result", gates=g, valid=rep["valid"])
    return rep
