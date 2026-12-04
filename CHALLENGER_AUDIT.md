# TaskFactory Execution Lab — challenger engineering audit

Date: 2026-12-03. Development preview, not a certified competition release.

## Source and scope

Based on the actual accessible `taskfactory-v0.12-execution-workspace.zip` from
this conversation. The uploaded handoff describes historical v0.11.1 and was used
as a requirements source, not as source code. No latest Instinct branch, live
GitHub checkout, laptop-generated `.run/out/tasks`, or fresh official task
results were available. No push or external changes were made. The original
repository archive remains untouched. Historical documents and cheat evidence
are retained for comparison; they must not be presented as new measurements.

## Implemented changes

| Area | Implementation | Verification scope |
|---|---|---|
| Process observability | `tf/observe.py`, router hooks, real separate stdout/stderr pipe capture, bounded logs, provider duration/events; default non-observed execution preserves original communicate path | actual Python subprocess test, timeout test |
| Source observability | samples actual `src/` and `tests/` Python files during provider execution, captures before/after snapshots; file hash and event links | real file-change test; browser diff not executed |
| Real validation events | `gates.py`, `dashboard.py`, `harbor_run.py` emit actual suite counts, gate results, individual mutation/adversarial outcomes, Harbor reward and process exit | focused local tests; actual Harbor unavailable |
| Workspace | retains Node-PTY/xterm.js/WebSocket connection; event timeline, separate provider output inspection, Monaco before/after diff, artifact hashes, bounded event tail, traversal/symlink checks | JS syntax and Node observer unit tests; native module/browser untested |
| Strict challenger policy | opt-in `--strict-validation` (enabled by workspace): refuses legacy unmarked checkpoints or incompatible strict policy; no silent removal of failing hidden tests; inconclusive targeted suite fails; rechecks accepted patches against freshly fetched upstream; rejects identical adversary patch duplicates from denominator; rejects stale exported task directories; floor override below 0.98 rejected | targeted policy tests; no live five-task generation |
| Calibration | duplicate/missing JUnit identities and malformed XML fail closed | duplicate JUnit unit test, inherited calibration test |
| Raw evidence | `tf/evidence.py` copies actual Harbor result, reward, JUnit and selected logs before temporary job deletion; before/after task hashes; raw-file hash verification and reward comparison | synthetic fixture tamper and input drift tests, not official execution |
| Stability | `tf/stability.py` repeats nop/oracle in fresh job directories; individual trials, incomplete checkpoint, capture check, recorded reward/exit/JUnit, no task mutation | synthetic runner tests (success/null cases), no Docker |
| Prior reliability work | previous atomic writes, strict rewards, denominator retention, G6/G7 inconclusive handling, CounterProof experiment retained | inherited focused tests |

## Scientific boundaries

- Strict Q1 requires the targeted reference test suite to yield nonempty passing
  results that are also represented as passing in the full-suite run. Skipped
  tests are omitted by the inherited parser; this is not a claim that every
  specified requirement is covered. A contradictory hidden test can reject an
  otherwise correct reference; independent spec review is needed to resolve it.
- Strict mode requires a fresh Git fetch when a configured upstream exists,
  but API-name novelty is not semantic novelty. Exact duplicate filtering is
  not proof of independently plausible wrong implementations. A policy marker
  prevents selected parameter changes, but is not a cryptographic checkpoint
  attestation. Same-user processes can edit evidence.
- Source changes are sampled, not keystrokes. The provider log is line-based;
  test subprocess output appears on completion. No invented progress bars,
  synthetic agent animations, or remote shell are used. The outer terminal is a
  real PTY; individual provider sessions are pipe streams, not separate PTYs.
- Evidence captures are unsigned until `tfseal` is run with a trusted key.
  The raw artifact consistency check detects an edited file against its stored
  hash and reward, not an attacker who rewrites all unsigned metadata. A seal
  proves integrity relative to a trusted public key, not remote attestation.
  Before/after hashes represent inputs at the capture time, not a later final
  package. Review sensitive logs before publication.
- No Rust acceleration, end-to-end speed measurement, autonomous CounterProof,
  full per-test live stream, or Docker daemon monitor was implemented. No new
  claims of 5/5 Harbor, 42/42 mutants, adversarial scores, or winning probability.
- Provider subprocess output capture is an opt-in execution-path change and
  needs real Windows CLI testing. Browser input remains disabled. Observer is
  trusted-local, not a sandbox. The local agent must verify process/container
  cleanup after interruptions. Dependencies are direct-version-pinned; no
  resolved npm lockfile or node_modules were available here.

## Test environment and observed results

- Python 3.13.5; pytest 9.0.2 (repository pins 9.2.0); Git 2.47.3; Node 22.16.0.
- Earlier focused run: 11 passed (inherited preview tests); combined focused
  run: 18 passed before later additions; combined focused run: 19 passed after
  source diff and stability additions; latest challenger-only run: 9 passed
  including new duplicate JUnit check. These runs overlap, not additive totals.
- A concurrent earlier rerun had one timing-sensitive test failure: the provider
  timeout test assumed the child had emitted output before the 1-second timeout.
  The revised test checks timeout behavior separately from streaming, allowing
  a process to be killed before startup under load. The dedicated real-pipe test
  independently checks output before completion. The revised focused run passed.
- Node observer tests: 3 passed (hash/path/size, symlink rejection, incremental
  partial event consumption). JavaScript syntax and Python compile checks passed.
- Docker, Harbor and Cargo were not installed; npm dependencies were not
  available; native Windows, browser rendering, actual model calls, official
  benchmark execution, Rust seal generation, and throughput/overhead measurement
  remain unverified. Full Python suite status is recorded in TEST_STATUS.txt.

## Required promotion sequence (owner / Instinct)

1. Keep the frozen v0.11.1 output and keys outside this workdir. Review the changes
   against the actual latest local branch, then run all Python, Rust and Node tests.
2. Install the pinned Python dependency and npm dependencies; generate/retain npm
   lockfile locally. Run the workspace with a fresh `TF_WORKDIR`; observe real
   provider output, source edits and diffs, suite results and interruption behavior.
3. Use strict mode for challenger generation; record both accepted and rejected
   candidates. Review every spec, reference, test, adversary and retained/excluded
   test ID. Do not waive strict gates to manufacture five accepted tasks.
4. Run Harbor calibration and official nop/oracle checks with Docker. Execute
   `tf.stability` on exactly five exported packages; report every raw result,
   including missing evidence and null rewards. Recompute quality and timing on
   comparable workloads, including observer on/off overhead, not assumed speedups.
5. Inspect and seal the task packages and raw evidence with the existing tfseal;
   verify with the independently pinned key. Use separate fresh evidence directories
   and preserve original logs. Re-run cheat matrix and no-model replay; recheck
   novelty immediately before submission.
6. Regenerate TECHNICAL.md, SUBMISSION.md and the video from measured results;
   obtain official submission template. Only promote the challenger if every
   required gate passes. Otherwise submit the frozen validated release, and present
   challenger research separately only if rules permit.
