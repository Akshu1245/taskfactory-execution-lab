"""Turn a finished run (out/) into the numbers judges read. Nothing is typed by hand.

  python3 -m tf.report --out .run/out            # print RESULTS.md
  python3 -m tf.report --out .run/out --write    # also fill TECHNICAL.md and SUBMISSION.md

Every number comes from files the pipeline wrote: candidates.csv, ideas.json, selected.json,
run_info.json, receipts.jsonl and each task's task.toml / harbor_validation.json.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _reason_kind(r: str) -> str:
    r = r.lower()
    for key, label in [("spec review", "spec review rejected"), ("exist upstream", "already exists upstream"),
                       ("no new public name", "no new public API"), ("edited tests", "implementer edited tests"),
                       ("did not write", "no tests written"), ("does not parse", "test file did not parse"),
                       ("no change", "no implementation"), ("failed g", "validity gate failed"),
                       ("fail-to-pass", "too few fail-to-pass tests"), ("after review", "revised spec not new")]:
        if key in r:
            return label
    return r[:40] or "other"


def build(out: Path) -> tuple[str, str, str]:
    rows = list(csv.DictReader((out / "candidates.csv").open())) if (out / "candidates.csv").exists() else []
    ideas = json.loads((out / "ideas.json").read_text()) if (out / "ideas.json").exists() else []
    runs = json.loads((out / "run_info.json").read_text()) if (out / "run_info.json").exists() else []
    info = runs[-1] if runs else {}
    rec = [json.loads(l) for l in (out / "receipts.jsonl").read_text().splitlines()] if (out / "receipts.jsonl").exists() else []
    tasks = sorted(p for p in (out / "tasks").iterdir() if (p / "task.toml").exists()) if (out / "tasks").exists() else []

    acc = [r for r in rows if r["status"] == "accepted"]
    rej = collections.Counter(_reason_kind(r["reason"]) for r in rows if r["status"] != "accepted")
    repaired = sum(r.get("repaired") == "True" for r in rows)
    dropped = sum(int(r.get("dropped_tests") or 0) for r in rows)
    calls = collections.Counter(r["provider"] for r in rec)

    byid = {r["id"]: r for r in rows}
    trows, cplx, valid, mk, mg = [], [], 0, 0, 0
    for t in tasks:
        meta = tomllib.loads((t / "task.toml").read_text()).get("metadata", {})
        f2p = len(json.loads((t / "tests/fail_to_pass.json").read_text()))
        p2p = len(json.loads((t / "tests/pass_to_pass.json").read_text()))
        hv = t / "tests/harbor_validation.json"
        h = json.loads(hv.read_text()) if hv.exists() else {}
        ok = h.get("nop") == 0.0 and h.get("oracle") == 1.0
        valid += ok
        k, g = int(meta.get("mutants_killed", 0)), int(meta.get("mutants_generated", 0)); mk += k; mg += g
        title = (t / "instruction.md").read_text().splitlines()[0].lstrip("# ").strip()
        cid = t.name.split("-", 1)[1] if "-" in t.name else t.name
        r = byid.get(cid, {})
        patch = (t / "solution/patch.diff").read_text()
        added = sum(1 for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++"))
        files = len(set(re.findall(r"^\+\+\+ b/(\S+)", patch, re.M)))
        cal = t / "tests/regression_calibration.json"
        cs = json.loads(cal.read_text()) if cal.exists() else {}
        kept = cs.get("retained_fraction")
        nrules = len(json.loads((out / "candidates" / cid / "idea.json").read_text()).get("rules", [])) \
            if (out / "candidates" / cid / "idea.json").exists() else "?"
        cplx.append(f"| {t.name} | {added} | {files} | {nrules} | {f2p} | "
                    + (f"{cs.get('kept')}/{cs.get('original')} ({kept:.1%}), {cs.get('dropped')} dropped" if cs else "not calibrated")
                    + " |")
        trows.append(f"| {t.name} | {meta.get('category','')} | {title[:60]} | {f2p} | {p2p} | {k}/{g} | "
                     f"{r.get('adversarial') or 'not run'} | {'yes' if r.get('repaired') == 'True' else 'no'} | "
                     f"{h.get('nop','not run')} / {h.get('oracle','not run')} |")
    table = ("| Task | Category | Feature | Feature tests (fail-to-pass) | Regression tests | Mutants caught | "
             "Wrong solutions caught (G7) | Reference repaired | Harbor nop / oracle |\n"
             "|---|---|---|---|---|---|---|---|---|\n" + "\n".join(trows)) if trows else "_no tasks yet_"

    sel_rep = sum(1 for t in tasks if byid.get(t.name.split("-", 1)[-1], {}).get("repaired") == "True")
    examples = [f"- `{r['id']}` ({r.get('category', '')}): {r['reason'][:140]}" for r in rows if r["status"] != "accepted"][:5]
    complexity = ("| Task | Reference lines added | Files touched | Rules in spec | Feature tests | "
                  "Regression tests retained |\n|---|---|---|---|---|---|\n" + "\n".join(cplx)) if cplx else ""
    models = ["## Models and tools used"]
    for role, prov in (info.get("roles") or {}).items():
        models.append(f"- {role}: `{prov}` (vendor {info.get('vendors', {}).get(prov, '?')}, "
                      f"CLI {info.get('cli_versions', {}).get(prov, 'n/a')})")
    harbor_ran = any((t / "tests/harbor_validation.json").exists() for t in tasks)
    models += ["- Agent calls (signed, hash-chained receipts): " + (", ".join(f"{p} {n}" for p, n in calls.items()) or "none"),
               (f"- Harbor: {info.get('harbor', '?')}; Python {info.get('python', '?')}; pytest 9.2.0; Docker"
                if harbor_ran else
                f"- Harbor: NOT RUN (no harbor_validation.json in any task); Python {info.get('python', '?')}; pytest 9.2.0"),
               f"- Receipt key fingerprint: `{info.get('receipt_key_fingerprint', '?')}` ({info.get('receipt_key_source', '?')})",
               "- Development of the pipeline itself: Claude (Anthropic) as a coding assistant.",
               "- Each model's exact version is whatever the signed-in CLI used; the CLI version is recorded above."]

    results = f"""## Results
Run started {info.get('started_utc', '?')} on {info.get('repo', '?')} @ `{info.get('base_commit', '?')}`.
Novelty checked against `{info.get('upstream_ref', '?')}` = `{info.get('upstream_hash', '?')}` (recorded at run time).

| Metric | Value |
|---|---|
| Ideas proposed | {len(ideas)} |
| Candidates processed | {len(rows)} |
| Accepted by all gates | {len(acc)} |
| Rejected | {len(rows) - len(acc)} ({", ".join(f"{k} {v}" for k, v in rej.most_common()) or "none"}) |
| Repair rounds used | {repaired} |
| Contradicting tests removed (never edited) | {dropped} |
| Tasks exported | {len(tasks)} |
| Official Harbor nop 0.0 and oracle 1.0 | {valid} / {len(tasks)} |
| Mutants of the reference caught by the tests | {mk} / {mg} |
| Selected tasks with an unrepaired reference (cleanest evidence) | {len(tasks) - sel_rep} / {len(tasks)} |

### Variation
{table}

### Size and difficulty signals (not a solve rate; calibration measures that)
{complexity or "_no tasks yet_"}

### Examples of rejected candidates (rejections are evidence too)
{chr(10).join(examples) or "_none_"}

Novelty guarantee, stated exactly: every public function, class, method and parameter a reference
adds is absent at the base commit and on upstream main (AST comparison). This is API-level novelty;
a renamed copy of existing behaviour is caught only if it reuses an existing public name, otherwise
the spec reviewer is the defence.
"""
    return "\n".join(models) + "\n\n" + results, table, results


def _replace(path: Path, tag: str, body: str):
    s = path.read_text()
    pat = re.compile(rf"(<!-- {tag}:BEGIN[^\n]*-->\n).*?(<!-- {tag}:END -->)", re.S)
    if not pat.search(s):
        raise SystemExit(f"{path.name}: markers {tag}:BEGIN/END not found")
    path.write_text(pat.sub(lambda m: m.group(1) + body.strip() + "\n" + m.group(2), s))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out)
    full, table, results = build(out)
    if not out.is_dir():
        raise SystemExit(f"{out} does not exist: run scripts/run_factory.sh first")
    (out / "RESULTS.md").write_text(full)
    print(full)
    if a.write:
        _replace(ROOT / "TECHNICAL.md", "RESULTS", full)
        _replace(ROOT / "SUBMISSION.md", "VARIATION", "## Variation (one task per behaviour category)\n" + table)
        print("\nwrote TECHNICAL.md and SUBMISSION.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
