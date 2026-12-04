"""Self-contained HTML gallery of generated Harbor tasks for judges.
  python scripts/build_gallery.py out/tasks gallery/index.html [--calib evidence/calibrate]"""
import argparse, html, json, pathlib, tomllib
ap = argparse.ArgumentParser(); ap.add_argument("tasks"); ap.add_argument("out"); ap.add_argument("--calib"); a = ap.parse_args()
cards = []
tasks = sorted(p for p in pathlib.Path(a.tasks).iterdir() if (p / "task.toml").exists())
for t in tasks:
    meta = tomllib.loads((t / "task.toml").read_text()).get("metadata", {})
    hv = t / "tests" / "harbor_validation.json"
    h = json.loads(hv.read_text()) if hv.exists() else {}
    f2p = json.loads((t / "tests/fail_to_pass.json").read_text()); p2p = json.loads((t / "tests/pass_to_pass.json").read_text())
    cal = pathlib.Path(a.calib or "") / f"{t.name}.json"
    solve = (lambda c: f'{c["solve_rate"]:.0%} ({c["label"]})')(json.loads(cal.read_text())) if a.calib and cal.exists() else "not measured"
    harbor = f'nop {h.get("nop")} / oracle {h.get("oracle")}' if h else "not run"
    ok = h.get("valid")
    tests = "".join(f"<pre>{html.escape(f.read_text())}</pre>" for f in sorted((t / "tests/feature").rglob("*.py")))
    cards.append(f'''<details class="card"><summary><b>{html.escape(t.name)}</b> <span class="cat">{html.escape(meta.get("category",""))}</span>
<span class="{'ok' if ok else 'no'}">Harbor: {harbor}</span><span class="meta">{len(f2p)} feature tests · {len(p2p)} regression tests ·
mutants {meta.get("mutants_killed","?")}/{meta.get("mutants_generated","?")} · implementer {html.escape(str(meta.get("implementer","")))} · tests by {html.escape(str(meta.get("test_author","")))} · solve {solve}</span></summary>
<h4>Instruction (the only file the agent sees)</h4><div class="instr">{html.escape((t / "instruction.md").read_text())}</div>
<h4>Hidden feature tests</h4>{tests}<h4>Reference solution</h4><pre>{html.escape((t / "solution/patch.diff").read_text()[:8000])}</pre></details>''')
checked = sum(1 for t in tasks if (t / "tests" / "harbor_validation.json").exists())
claim = ("Each task was checked with the official\n<code>harbor run</code> nop (expect 0.0) and oracle (expect 1.0)."
         if tasks and checked == len(tasks) else
         f"<b>Harbor was run on {checked} of {len(tasks)} tasks.</b> A task without a Harbor result is NOT validated:\n"
         "run the official <code>harbor run</code> nop (expect 0.0) and oracle (expect 1.0) with Docker first.")
page = f'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TaskFactory: generated feature tasks</title><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1b1b1b;background:#fafaf8}}
.card{{background:#fff;border:1px solid #e2e2dc;border-radius:8px;margin:.6rem 0;padding:.6rem .9rem}} summary{{cursor:pointer}}
.meta{{display:block;color:#555;font-size:13px}} .cat{{font:12px monospace;background:#eef;padding:1px 6px;border-radius:4px}}
.ok{{color:#1d6b2c;margin-left:.5rem}} .no{{color:#9b2416;margin-left:.5rem}} pre{{background:#f3f3ef;padding:.6rem;overflow:auto;font-size:12px}}
.instr{{white-space:pre-wrap;background:#f7f7ff;padding:.6rem;border-radius:6px}}</style></head><body>
<h1>{len(tasks)} feature-development tasks</h1><p>pallets/click @ cf19179e (8.5.1). {claim} Feature tests were written by a different model session than the reference.</p>
{"".join(cards)}</body></html>'''
pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True); pathlib.Path(a.out).write_text(page); print(a.out, len(tasks))
