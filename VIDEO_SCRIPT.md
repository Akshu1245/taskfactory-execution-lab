# Walkthrough video (target 4 min). Record from a finished run: nothing live that can hang.
Prepare: terminal font 16+, `.run/out` from the real run, gallery.html open in a browser tab.

| Time | Show | Say (short) |
|---|---|---|
| 0:00-0:20 | Title slide: TaskFactory | "AI labs need fresh coding tasks whose answers are proven, not guessed. This pipeline makes them from pallets/click and proves each one with Harbor." |
| 0:20-0:50 | README diagram (roles) | "One model proposes, a different vendor reviews the spec, a senior-dev agent implements with least code, a different vendor writes tests from the spec only. Executed tests decide." |
| 0:50-1:30 | `.run/out/candidates.csv` in the terminal (`column -s, -t`) | Point at one row rejected by spec review and one rejected as already existing upstream. "Rejections are evidence too: real denominators." |
| 1:30-2:20 | One task folder: instruction.md, then tests/feature, then task.toml (base_commit, category) | "The agent sees only this instruction. Tests are hidden and graded in a separate container." |
| 2:20-3:00 | Pre-recorded clip of `python3 -m tf.harbor_run check <task>` ending in nop 0.0 / oracle 1.0, then `harbor_check.jsonl` for all 5 | "Official Harbor 0.25: untouched repo scores 0, reference scores 1, for every task." |
| 3:00-3:30 | gallery.html: variation table, mutants caught | "Five tasks, five behaviour categories. Mutants of each reference are caught by its tests." |
| 3:30-3:50 | `python3 -m tf.featuregen replay ...` then `tfseal verify ... --pub <key>` | "Judges can re-verify every decision without any model key, and the bundle is signed." |
| 3:50-4:00 | `python3 -m tf.submission_check` all PASS | "Every rule in the participant guide: PASS." |

Do not claim anything the run did not show. If a number is not in RESULTS.md, do not say it.
