"""Provider router: run work on the subscriptions you already have.

Rules this module enforces:
  1. Only official vendor CLIs (claude -p, codex exec, grok -p) or API keys from env.
     It never reads, copies or proxies OAuth tokens. That is what got other
     harnesses blocked; launching the vendor's own CLI is the sanctioned path.
  2. Cross-vendor separation: the model that wrote a task may not judge it or
     attack it. pick(role, exclude_vendors=...) enforces this.
  3. Quota governor: hard cap on calls per provider per run (subscriptions have
     no per-call price, so we cap calls; API-key paths can also go through
     RaksHex Budget Lock).
  4. Every call writes an HMAC-signed receipt line (receipts.jsonl).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import time
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from . import observe

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "providers.toml"


KEY_FILE = Path(os.environ.get("TF_RECEIPT_KEY_FILE", Path.home() / ".config" / "taskfactory" / "receipt.key"))


def receipt_key() -> bytes:
    """Receipt HMAC key: TF_RECEIPT_KEY if set, else a random per-machine key created once
    outside the repository (0600). There is no built-in default key."""
    env = os.environ.get("TF_RECEIPT_KEY")
    if env:
        return env.encode()
    if not KEY_FILE.exists():
        import secrets
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        KEY_FILE.write_text(secrets.token_hex(32))
        KEY_FILE.chmod(0o600)
        if os.name == "nt":   # chmod cannot restrict reads on Windows; give the key an owner-only ACL
            user = os.environ.get("USERNAME", "")
            if user:
                subprocess.run(["icacls", str(KEY_FILE), "/inheritance:r", "/grant:r", f"{user}:F"],
                               capture_output=True)
    return KEY_FILE.read_text().strip().encode()


def key_fingerprint(key: bytes) -> str:
    """Public fingerprint of the receipt key (safe to publish; the key itself never is)."""
    return hashlib.sha256(b"taskfactory-receipt-key" + key).hexdigest()[:16]


class QuotaExceeded(RuntimeError):
    pass


class NoProvider(RuntimeError):
    pass


class ProviderDown(RuntimeError):
    """The CLI cannot do work right now (missing, signed out, rate-limited, flags rejected).
    The pipeline stops WITHOUT recording a verdict, so a re-run retries the same idea."""


# Signatures of "the tool did not run the task" as opposed to "the task went badly".
_DOWN = re.compile(
    r"not logged in|please (log|sign) ?in|login required|run .{0,20}(login|auth)|authenticat(e|ion) (failed|required)"
    r"|invalid api key|unauthori[sz]ed|\b401\b|session (has )?expired|token (has )?expired"
    r"|rate.?limit|too many requests|\b429\b|usage limit|quota (exceeded|reached)|limit reached|try again (later|in)"
    r"|unexpected argument|unrecognized (option|argument)|unknown (option|flag|argument)|no such option"
    r"|\[error\] not found:", re.I)


PROMPT_FILE = ".tf_prompt.md"
POINTER = (f"Read the file {PROMPT_FILE} in the current directory and follow its instructions exactly. "
           f"Do not modify or commit {PROMPT_FILE}.")


def needs_prompt_file(exe: str | None) -> bool:
    """Windows runs .cmd/.bat shims (npm installs of codex, opencode, claude) through cmd.exe, which
    cuts an argument at its first newline and interprets & | < > ^ %. Such CLIs get the prompt as a
    file instead (Windows test report H1)."""
    return os.name == "nt" and bool(exe) and exe.lower().endswith((".cmd", ".bat"))


def down_reason(ok: bool, out: str) -> str | None:
    """Why a CLI call should count as provider-down, or None. A short failing (or suspiciously
    short successful) answer that matches a sign-in / rate-limit / bad-flag signature."""
    text = out.strip()
    if out.startswith("[error] not found:"):
        return out.strip()
    if (not ok or len(text) < 600) and _DOWN.search(text[-2000:]):
        return _DOWN.search(text[-2000:]).group(0) + ": " + text[-240:].replace("\n", " ")
    return None


@dataclass
class Provider:
    name: str
    vendor: str
    kind: str
    cmd: list[str] = field(default_factory=list)
    url: str = ""
    model: str = ""
    env_key: str = ""
    max_calls_per_run: int = 20
    timeout_sec: int = 1800
    notes: str = ""
    calls: int = 0

    def available(self) -> bool:
        if self.kind == "agent_cli":
            return bool(self.cmd) and shutil.which(self.cmd[0]) is not None
        if self.kind == "chat_api":
            return bool(os.environ.get(self.env_key))
        return False


@dataclass
class Result:
    provider: str
    vendor: str
    ok: bool
    output: str
    seconds: float
    receipt_id: str


class Router:
    def __init__(self, config: Path = DEFAULT_CONFIG, receipts: Path | None = None,
                 secret: bytes | None = None):
        data = tomllib.loads(Path(config).read_text())
        self.providers = {n: Provider(name=n, **v) for n, v in data.items()}
        self.receipts = Path(receipts or os.environ.get("TF_RECEIPTS", "receipts.jsonl"))
        self.secret = secret or receipt_key()

    # ---------- selection ----------
    def available(self, kind: str | None = None) -> list[Provider]:
        return [p for p in self.providers.values()
                if p.available() and (kind is None or p.kind == kind)]

    def pick(self, kind: str | None = None, exclude_vendors: set[str] = frozenset()) -> Provider:
        for p in self.available(kind):
            # "<app>-default" = the app's own default model, whose vendor is unknown; it can never count
            # as "a different vendor" for a cross-vendor role (Windows test report H5)
            if exclude_vendors and p.vendor.endswith("-default"):
                continue
            if p.vendor not in exclude_vendors and p.calls < p.max_calls_per_run:
                return p
        raise NoProvider(f"no provider (kind={kind}) outside vendors {sorted(exclude_vendors)} "
                         f"with quota left; available={[p.name for p in self.available()]}")

    # ---------- execution ----------
    def run(self, provider: Provider, prompt: str, cwd: Path | None = None,
            timeout: int = 1800) -> Result:
        if provider.calls >= provider.max_calls_per_run:
            raise QuotaExceeded(f"{provider.name}: {provider.calls}/{provider.max_calls_per_run} calls used")
        provider.calls += 1
        t0 = time.time()
        if provider.kind == "agent_cli":
            text, pf = prompt, None
            if needs_prompt_file(shutil.which(provider.cmd[0]) if provider.cmd else None):
                pf = Path(cwd or os.getcwd()) / PROMPT_FILE
                pf.write_text(prompt, encoding="utf-8")
                text = POINTER
            argv = [a.replace("{prompt}", text) for a in provider.cmd]
            try:
                with observe.span("provider", provider=provider.name, vendor=provider.vendor) as (sid, result):
                    with observe.watch_workspace(sid, cwd):
                        ok, out = _run_killable(argv, cwd, min(timeout, provider.timeout_sec), trace_id=sid) if sid else _run_killable(argv, cwd, min(timeout, provider.timeout_sec))
                    result["process_ok"] = ok
            finally:
                if pf:
                    pf.unlink(missing_ok=True)   # never part of the agent's diff
        else:
            with observe.span("provider", provider=provider.name, vendor=provider.vendor) as (sid, result):
                ok, out = self._chat(provider, prompt, timeout)
                observe.write_log(sid, "stdout", out)
                result["process_ok"] = ok
        dt = time.time() - t0
        rid = self._receipt(provider, prompt, out, ok, dt, cwd)
        why = down_reason(ok, out)
        if why:
            raise ProviderDown(f"{provider.name}: {why}")
        return Result(provider.name, provider.vendor, ok, out, dt, rid)

    def _chat(self, p: Provider, prompt: str, timeout: int) -> tuple[bool, str]:
        body = json.dumps({"model": p.model, "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(p.url, data=body, headers={
            "Authorization": f"Bearer {os.environ[p.env_key]}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return True, json.load(r)["choices"][0]["message"]["content"]
        except Exception as e:  # network, quota, schema
            return False, f"[error] {e}"

    # ---------- receipts ----------
    def _last_line_hash(self) -> str:
        if not self.receipts.exists():
            return ""
        lines = self.receipts.read_text().splitlines()
        return hashlib.sha256(lines[-1].encode()).hexdigest() if lines else ""

    def _receipt(self, p: Provider, prompt: str, out: str, ok: bool, dt: float, cwd) -> str:
        rec = {
            "ts": round(time.time(), 3), "provider": p.name, "vendor": p.vendor,
            "model": p.model or "cli-default", "ok": ok, "seconds": round(dt, 2),
            "call_n": p.calls, "cap": p.max_calls_per_run,
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "output_sha256": hashlib.sha256(out.encode()).hexdigest(),
            "cwd": str(cwd) if cwd else None,
            "prev": self._last_line_hash(),   # hash chain: editing/deleting any earlier line breaks it
        }
        payload = json.dumps(rec, sort_keys=True)
        rec["sig"] = hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()
        rec["id"] = rec["sig"][:16]
        self.receipts.parent.mkdir(parents=True, exist_ok=True)
        with self.receipts.open("a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        return rec["id"]


def _run_killable(argv, cwd, timeout: int, trace_id=None) -> tuple[bool, str]:
    """Run an agent CLI as its own process group/tree; on timeout kill the whole tree.
    Some CLIs hang in headless mode (e.g. reported `agy -p` hangs) and leave children behind.
    Linux/macOS/WSL: new session + killpg. Native Windows: new process group + `taskkill /T /F`.
    Note: exit code 0 is NOT treated as success by callers; results are judged by tests."""
    import shutil as _sh
    import signal
    exe = _sh.which(argv[0])                          # Windows: resolve claude.cmd / codex.cmd
    if not exe:
        return False, f"[error] not found: {argv[0]} is not on PATH"
    kw = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              text=True, encoding="utf-8", errors="replace")
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    # Keep the original communicate path for non-observed execution.
    if trace_id:
        kw["env"] = {k: v for k, v in os.environ.items() if k not in ("TF_TRACE_DIR", "TF_EVIDENCE_DIR")}
    p = subprocess.Popen([exe, *argv[1:]], **kw)
    if trace_id:
        return _observed_process(p, timeout, trace_id)
    try:
        so, se = p.communicate(timeout=timeout)
        return p.returncode == 0, so + (("\n[stderr]\n" + se) if p.returncode else "")
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        p.communicate()
        return False, f"[timeout after {timeout}s: process group killed]"


def _observed_process(p, timeout, sid):
    """Drain both real subprocess pipes concurrently; preserve text returned to caller."""
    import threading
    import signal
    chunks = {"stdout": [], "stderr": []}
    errors = []
    def drain(stream, channel):
        try:
            for line in stream:
                chunks[channel].append(line)
                observe.write_log(sid, channel, line)
        except (OSError, ValueError) as exc:
            errors.append(type(exc).__name__)
        finally:
            stream.close()
    threads = [threading.Thread(target=drain, args=(getattr(p, k), k), daemon=True) for k in chunks]
    for t in threads:
        t.start()
    timed_out = False
    deadline = time.monotonic() + timeout
    try:
        p.wait(timeout=timeout)
        for t in threads:
            t.join(max(0, deadline - time.monotonic()))
        if any(t.is_alive() for t in threads):
            timed_out = True
    except subprocess.TimeoutExpired:
        timed_out = True
    if timed_out:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if p.poll() is None:
            p.kill()
        p.wait()
        for t in threads:
            t.join(1)
        return False, f"[timeout after {timeout}s: process group killed]"
    if errors:
        return False, "[error] failed to drain provider output"
    so, se = ("".join(chunks[k]) for k in ("stdout", "stderr"))
    return p.returncode == 0, so + (("\n[stderr]\n" + se) if p.returncode else "")


def verify_receipts(path: Path, secret: bytes) -> tuple[int, int]:
    """Return (valid, total). A tampered line fails."""
    good = total = 0
    for line in Path(path).read_text().splitlines():
        total += 1
        rec = json.loads(line)
        sig = rec.pop("sig"); rec.pop("id")
        exp = hmac.new(secret, json.dumps(rec, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        good += hmac.compare_digest(sig, exp)
    return good, total
