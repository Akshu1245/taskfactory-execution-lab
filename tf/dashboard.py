"""Live local web dashboard and event emitter for TaskFactory.

  python -m tf.dashboard --out .run/out [--port 8765]

Read-only observer: reads live_status.json, events.jsonl, candidates.csv, ideas.json,
run_info.json, receipts.jsonl, and tasks/*/tests/harbor_validation.json. Never modifies
pipeline state or grading.
"""
from __future__ import annotations

import argparse
import csv
import http.server
import json
import os
import threading
import time
import tomllib
from pathlib import Path


def emit(out: Path | None, stage: str, candidate: str = "", detail: str = "", **extra) -> None:
    """Record current pipeline state to live_status.json and append to events.jsonl."""
    from . import observe
    observe.event("pipeline.stage", stage=stage, candidate=candidate, detail=detail)
    if out is None:
        return
    try:
        out.mkdir(parents=True, exist_ok=True)
        now = time.time()
        ev = {"ts": round(now, 3), "stage": stage, "candidate": candidate, "detail": detail,
              "pid": os.getpid(), **extra}
        with (out / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev) + "\n")
        from .atomic import atomic_text
        for _ in range(3):
            try:
                atomic_text(out / "live_status.json", json.dumps(ev, indent=1))
                break
            except PermissionError:
                time.sleep(0.02)
    except Exception:
        pass


def collect_state(out: Path) -> dict:
    """Assemble a JSON-serializable snapshot of `out` for the dashboard."""
    def _json(p: Path, default):
        try:
            return json.loads(p.read_text(encoding="utf-8", errors="replace")) if p.exists() else default
        except Exception:
            return default

    def _jsonl(p: Path, limit: int) -> list[dict]:
        if not p.exists():
            return []
        out_items = []
        try:
            with p.open("rb") as f:
                f.seek(0, 2)
                offset = max(0, f.tell() - 256 * 1024)
                f.seek(offset)
                if offset:
                    f.readline()
                lines = f.read(256 * 1024).decode("utf-8", errors="replace").splitlines()[-limit:]
        except Exception:
            return []
        for l in lines:
            if not l.strip():
                continue
            try:
                obj = json.loads(l)
                if isinstance(obj, dict):
                    out_items.append(obj)
            except Exception:
                continue
        return out_items

    rows = []
    if (out / "candidates.csv").exists():
        try:
            with (out / "candidates.csv").open(encoding="utf-8", errors="replace", newline="") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            rows = []

    tasks = []
    tdir = out / "tasks"
    if tdir.exists():
        try:
            entries = sorted(p for p in tdir.iterdir() if (p / "task.toml").exists())
        except OSError:
            entries = []
        for t in entries:
            hv = _json(t / "tests" / "harbor_validation.json", {})
            rc = _json(t / "tests" / "regression_calibration.json", {})
            hv = hv if isinstance(hv, dict) else {}
            rc = rc if isinstance(rc, dict) else {}
            try:
                cat = tomllib.loads((t / "task.toml").read_text(encoding="utf-8")).get("metadata", {}).get("category", "")
            except Exception:
                cat = ""
            tasks.append({"name": t.name, "category": cat, "nop": hv.get("nop"), "oracle": hv.get("oracle"),
                          "valid": hv.get("valid"), "retained": rc.get("retained_fraction")})

    live_raw = _json(out / "live_status.json", {})
    live = live_raw if isinstance(live_raw, dict) else {}
    age = round(time.time() - live["ts"], 1) if isinstance(live.get("ts"), (int, float)) else None
    ideas = _json(out / "ideas.json", [])
    runs = _json(out / "run_info.json", [])
    return {
        "out": str(out),
        "now": round(time.time(), 1),
        "live": live,
        "age_sec": age,
        "ideas_count": len(ideas) if isinstance(ideas, list) else 0,
        "candidates": rows,
        "tasks": tasks,
        "run_info": runs[-1] if isinstance(runs, list) and runs else {},
        "events": _jsonl(out / "events.jsonl", 30)[::-1],
        "receipts": _jsonl(out / "receipts.jsonl", 20)[::-1],
    }


HTML = Path(__file__).with_name("studio.html").read_text(encoding="utf-8")


def make_server(out: Path, port: int = 8765) -> tuple[http.server.ThreadingHTTPServer, int]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            from urllib.parse import urlsplit, parse_qs
            from .studio import artifact
            # Local-only UI; reject arbitrary Host headers (DNS rebinding).
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.send_error(403); return
            u = urlsplit(self.path)
            try:
                if u.path == "/api/state":
                    body = json.dumps(collect_state(out)).encode("utf-8")
                    mime = "application/json"
                elif u.path == "/api/artifact":
                    q = parse_qs(u.query)
                    if set(q) != {"kind", "name", "file"} or any(len(v) != 1 for v in q.values()):
                        raise ValueError("invalid query")
                    body = json.dumps(artifact(out, q["kind"][0], q["name"][0], q["file"][0])).encode("utf-8")
                    mime = "application/json"
                elif u.path == "/":
                    body = HTML.encode("utf-8"); mime = "text/html"
                else:
                    self.send_error(404); return
            except ValueError:
                self.send_error(400); return
            except OSError:
                self.send_error(404); return
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    for p in range(port, port + 10):
        try:
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", p), Handler)
            srv.daemon_threads = True
            return srv, p
        except OSError:
            continue
    raise OSError(f"no free port in {port}..{port + 9}")


def start_background(out: Path, port: int = 8765) -> tuple[http.server.ThreadingHTTPServer, int] | None:
    try:
        srv, actual = make_server(out, port)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, actual
    except OSError:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tf.dashboard")
    ap.add_argument("--out", required=True)
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    srv, actual = make_server(Path(a.out).resolve(), a.port)
    print(f"[dashboard] http://127.0.0.1:{actual} -> {Path(a.out).resolve()}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
