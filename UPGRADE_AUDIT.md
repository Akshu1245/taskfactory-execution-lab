# TaskFactory v0.12 preview — implementation and audit

Baseline: uploaded GitHub archive, commit `2a523ffbf1df24c094883038c0c624edb28fcde8` (v0.11.1). This is a reviewed partial rebuild, not a competition-certified release. Original archive is unchanged. Historical numbers in README/TECHNICAL/SUBMISSION describe the prior run, not this preview.

## Changes and rationale

| File | Implemented change | Remaining risk |
|---|---|---|
| `tf/atomic.py` | Same-directory temporary file, flush/fsync, atomic replace, cleanup; best-effort directory fsync on POSIX | Single-file atomicity only; not a multi-file transaction or concurrent-writer lock |
| `tf/featuregen.py` | Atomic ideas, CSV, selected list and reports; resume accepted candidate from its reviewed idea; reject incomplete accepted checkpoints; G7 uses observed scoring and reports inconclusive controls | Existing resume does not bind all config and artifacts to a run identity; automatic repair still prunes contradicting tests; replay does not regenerate exports |
| `tf/gates.py` | Validate pytest exit status, reject malformed/duplicate JUnit IDs; distinguish inconclusive patch/run from observed rejection; count only observed mutation kills; reuse current no-op baseline to avoid redundant execution | Generic local execution is not a hostile-code sandbox; explicit collection failures are counted as observed rejection, not proof of semantic plausibility; no cross-run cache |
| `tf/harbor_run.py` | Isolate output per invocation; reject failed, exceptional or ambiguous reward output; invalidate stale validation before calibration/check; retain original regression denominator; failed calibration does not shrink tests; atomic report writes | Real Harbor 0.25 compatibility untested here; subprocess descendant cleanup and structured log preservation still need work; historical dropped test lists may be incomplete |
| `tf/calibrate.py` | Disable external git diff program for agent diff | Other git config interactions and local execution security need independent review |
| `tf/counterproof.py` | Offline comparison of old vs strengthened hidden tests using two correct controls and requirement-targeted wrong controls. Requires retained IDs, all correct controls pass, new assertions mapped, repeated reference run, explicit witnesses, no crash counted as improvement; SHA-256 patch hashes | Does not generate tests or independently establish correctness of controls; test-ID equality does not prove assertions unchanged; manual independent specification review required; no automated integration into G1–G7 |
| `tests/test_upgrade.py` | Eight focused automated tests, including actual toy Git/pytest CounterProof demonstration | Five official Click tasks not available |

## Two changed-code review passes

Pass 1 — functional: inspected the original functions and changed diff, checked patch flow, report keys and CLI interfaces, reviewed each new module and test. Checked G7 `valid` recomputation, unchanged official reward formula, retained baseline behavior, UTF-8/atomic write behavior. Python compilation and `git diff --check` succeeded.

Pass 2 — adversarial/failure review: re-read changed functions and new modules, examined stale artifacts, missing/duplicate JUnit IDs, process exits, malformed rewards, false mutation kills, invalid calibration, interruption during writes, and overfit controls. Added tests for those cases. Residual risks remain as in table; not a full independent security audit, not a two-pass audit of every unchanged line. Original TODO search across tf, Rust source, tests and scripts found only setup_wsl.sh's operational TODO messages (not implementation TODOs).

## Executed evidence

Python 3.13.5. Docker, Harbor CLI and Cargo were unavailable. The ZIP contained no `.run/out/tasks`, candidates, complete raw run logs or Click checkout. No provider credentials or live agents used.

Final focused command (plugin autoload disabled to reduce environment overhead):

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_upgrade.py tests/test_featuregen.py::test_replay_with_no_candidates_writes_empty_csv tests/test_featuregen.py::test_regression_floor_rejects_hollowed_suite tests/test_factory.py::test_portable_env_and_readonly_rmtree tests/test_factory.py::test_patches_and_mutants_keep_exact_line_endings tests/test_factory.py::test_agent_editing_tests_scores_zero
```

Result: **13 passed in 17.73s**, including 8 new tests and 5 existing tests. The real CounterProof fixture compares an off-by-one implementation with two correct implementations and observes a newly mapped boundary test failure. The G5 test verifies three baseline/reference executions without an additional no-op workspace; no end-to-end latency claim is made. A prior combined test attempt reached eight passing tests before timing out; not counted as a completed suite. Full baseline and upgrade suite attempts were stopped before completion due to runtime; not claimed as green. Existing `test_harbor_run_streaming_enforces_timeout` failed both baseline and preview: exit 124 correct, expected `hi` absent. This is a reproduced baseline failure in this runtime; root cause not established. Do not ignore it on the target machine.

## Run CounterProof

Use a disposable trusted checkout and reviewed, complete unified diff patches. `old.diff` and `new.diff` each apply to the same base, not to each other. Use exactly the same test command for all controls. `manifest.json` is relative to the wrong control diff location:

```json
{"requirements":{"R1":["tests.test_feature::test_boundary"]},"controls":[{"id":"boundary-off-by-one","requirement":"R1","patch":"wrong.diff"}]}
```

```bash
python -m tf.counterproof --checkout /path/to/checkout --reference ref.diff --alternative alternative.diff --old-tests old.diff --new-tests new.diff --manifest manifest.json --out counterproof.json --cmd python -m pytest -q --junitxml={junit}
```

Exit 0 means the supplied experiment met all structural and execution checks. Exit 2 means it did not. No official score or semantic correctness certification. Review both test patches against the frozen specification before using the new tests, and independently re-run full gates and Harbor before exporting.

## Remaining priorities (not implemented)

1. Run full Python suite on target machine; fix reproducible failures. Run `cargo test --locked` in tfseal and existing scripts/test.sh or scripts/test.ps1. Use a fresh output directory for an upgraded run rather than trusting prior acceptance CSVs.
2. Obtain actual generated tasks and candidate artifacts; independently audit removed tests (reported 11) and regression exclusions (reported 27); rerun each with Harbor nop/oracle. Verify no official score changes. Publish actual downloadable tasks and complete submission metadata.
3. Integrate automatic bounded CounterProof into generation only after a reviewed spec-grounded test strengthening workflow and alternate controls are available. Run held-out adversaries after freezing tests; independent correctness review required.
4. Measure cold/warm timings under fixed resources. Add BuildKit caching and resource-aware scheduling only after profiling. Rust acceleration and signed raw execution logs are still planned, not implemented. Retain existing `tfseal` and do not change official reward semantics.
5. Strengthen sandbox boundary, novelty search, checkpoint configuration binding, provider fallback, and independent artifact verification. No guarantee of winning or production readiness.
