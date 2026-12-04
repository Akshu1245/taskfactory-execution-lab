"""taskfactory CLI.  python -m tf.cli <command> ...

  providers                         which subscriptions/keys are usable right now
  validate  --broken DIR --ref P [--tests P] [--wrong DIR] [--cmd ...] [--out F]
  calibrate --broken DIR --ref P --instruction F [--tests P] [-k N] [--out F]
  receipts  --file F                verify every receipt signature
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import gates
from .calibrate import calibrate
from .router import ProviderDown, Router, verify_receipts

DEFAULT_CMD = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors", "--junitxml={junit}"]


def _read(p): return Path(p).read_text() if p else ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="taskfactory")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("providers")
    pv.add_argument("--probe", action="store_true", help="send one tiny prompt (90s limit) to each installed agent")
    for name in ("validate", "calibrate"):
        s = sub.add_parser(name)
        s.add_argument("--broken", required=True); s.add_argument("--ref", required=True)
        s.add_argument("--tests", help="hidden test patch (sealed)")
        s.add_argument("--cmd", nargs="+", default=DEFAULT_CMD)
        s.add_argument("--out")
        if name == "validate":
            s.add_argument("--wrong", help="dir of *.diff plausible-wrong solutions")
        else:
            s.add_argument("--instruction", required=True); s.add_argument("-k", type=int, default=2)
            s.add_argument("--save-wrong")
    r = sub.add_parser("receipts"); r.add_argument("--file", default="receipts.jsonl")
    a = ap.parse_args(argv)

    if a.cmd == "providers":
        import tempfile
        rt = Router(receipts=Path(tempfile.mkdtemp()) / "probe.jsonl")
        for p in rt.providers.values():
            state = "installed" if p.available() else "missing"
            if a.probe and p.available():
                p.timeout_sec = 90
                try:
                    r = rt.run(p, "Reply with exactly the word READY and nothing else.", cwd=Path(tempfile.mkdtemp()))
                    state = "READY" if "READY" in r.output else f"NOT READY ({r.output.strip()[-90:]!r})"
                except ProviderDown as e:
                    state = f"DOWN ({str(e)[-120:]})"
            print(f"{p.name:11} {p.vendor:16} {p.kind:9} {state}")
        return 0

    if a.cmd == "validate":
        wrong = [f.read_text() for f in sorted(Path(a.wrong).glob("*.diff"))] if a.wrong else []
        rep = gates.validate(Path(a.broken), _read(a.ref), a.cmd, wrong, test_patch=_read(a.tests))
        out = json.dumps(rep, indent=1)
        Path(a.out).write_text(out) if a.out else print(out)
        return 0 if rep["valid"] else 2

    if a.cmd == "calibrate":
        rep = gates.validate(Path(a.broken), _read(a.ref), a.cmd, test_patch=_read(a.tests))
        if not rep["valid"]:
            print("task invalid; not spending agent quota on it", file=sys.stderr); return 2
        cal = calibrate(Path(a.broken), _read(a.instruction), _read(a.ref), a.cmd,
                        rep["fail_to_pass"] + rep["pass_to_pass"], _read(a.tests), Router(), a.k,
                        Path(a.save_wrong) if a.save_wrong else None)
        out = json.dumps(cal, indent=1)
        Path(a.out).write_text(out) if a.out else print(out)
        return 0

    if a.cmd == "receipts":
        from .router import receipt_key
        good, total = verify_receipts(Path(a.file), receipt_key())
        print(f"{good}/{total} receipts verify"); return 0 if good == total else 3
    return 1



if __name__ == "__main__":
    raise SystemExit(main())
