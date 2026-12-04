# TaskFactory Live Studio — challenger preview

This archive extends the v0.12 preview, not the frozen v0.11.1 submission. Historical results in README, TECHNICAL, SUBMISSION and evidence are baseline records, not newly measured results. Use a fresh workdir; never reuse the stable run directory. No official scoring formula was changed by Studio.

## Start

From the extracted repository, with your existing prerequisites and authenticated providers:

```powershell
python -m tf.run_factory --workdir .run-studio --implementer claude --tester agy --studio
```

Or open the URL printed by the launcher (normally http://127.0.0.1:8765). To inspect completed artifacts after the launcher exits, run a separate observer:

```powershell
python -m tf.dashboard --out .run-studio/out --port 8765
```

Open the exact printed 127.0.0.1 URL, not localhost. Keep the terminal beside the browser. The interface polls every two seconds, shows the last recorded event (not a heartbeat), and allows selecting a candidate or Harbor task and reading its saved specification, code diff, tests or report. Click Read file to refresh a selected artifact. Report JSON includes gate badges; missing results are not reported as passes. The SHA-256 is of the displayed file's original bytes, not proof of execution. Provider receipts are displayed as recorded, not verified. The UI does not show every live agent edit or raw terminal line; code becomes visible when saved by the pipeline. It is not an IDE or a remote agent controller.

## Local trust boundary

Only use with trusted local run directories. The server binds loopback, rejects nonmatching Host, uses exact GET routes, restricts artifact filenames and rejects symlinks, caps individual artifact previews at 256 KiB and renders untrusted text as text. It is not an authentication system or hardened sandbox; symlink checks are not race-proof against hostile local writers. Hidden tests and reference solutions are exposed to the local operator. Do not expose the port to the internet or the evaluated agent, and do not share screenshots of hidden tests with solvers. No external CDN, frontend dependencies or browser build step.

## Changes beyond v0.12 preview

- Studio three-column responsive view, artifact inspection, syntax-colored unified diff, reported gate badges, stage timeline, receipt metadata, explicit disconnected state.
- Dashboard bounded tail reads, atomic status publication, exact routes and local Host check. UI errors do not intentionally alter grading.
- Early candidate artifacts published atomically at stage boundaries, rejected gate reports retained, incomplete artifact sets skipped by replay.
- Runner `--studio` opens browser, records Harbor calibration/check/report/submission stages and terminal return status. Existing standalone dashboard remains available.

## Validation and limitations

Focused Python command: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_studio.py tests/test_featuregen.py::test_dashboard_emits_and_serves_live_state tests/test_upgrade.py tests/test_factory.py::test_no_docker_exits_6_and_never_calls_harbor tests/test_factory.py::test_runner_exit_codes tests/test_featuregen.py::test_replay_with_no_candidates_writes_empty_csv`.
Result: 15 passed in 15.47s in this environment. Python compilation and JS syntax check also performed. Chromium navigation to loopback blocked by environment policy, so interactive browser end-to-end verification remains for target laptop. Docker, Cargo, actual Click task artifacts and live provider credentials absent; no official Harbor rerun or new performance numbers. No full autonomous CounterProof, new Rust optimization, or full cryptographic execution provenance implemented. Existing offline CounterProof remains a prototype. See UPGRADE_AUDIT.md for inherited changes and limits.

Review pass 1: inspected endpoint routing, artifact selection, runner lifecycle, stage writes and replay compatibility; fixed incomplete artifact replay and malformed Harbor JSON shape. Pass 2: inspected path traversal, symlinks, Host checks, DOM text rendering, preview bounds, stale fetch races and missing evidence labeling. Remaining risks: trusted-local-only access, multi-file checkpoints not transactional, dashboard snapshot can be inconsistent while files change, and full pipeline not exercised. No claim of full repository two-pass certification.

## Local agent review before promotion

Use a separate worktree. Compare this archive with v0.11.1 and v0.12 preview; inspect all changes twice, run full pytest and cargo test --locked, then run fresh generation and official Harbor nop/oracle for all five tasks. Inspect each task specification, novelty against upstream, reference diff, test assertions, removed tests, regression denominator, mutation/adversary outcomes and alternative correct solutions. Confirm browser candidate selection, diff, gate badges, live updates and disconnect/reconnect. Compare timings on identical stored inputs; report actual values and raw logs only. Regenerate seals and final submission evidence. Do not promote unless all mandatory checks pass. Keep the stable version unchanged.
