# Plan (1 Dec, after reading the official Participant Guide)
Deadline: registration and submission Dec 6, 11:55 PM IST. Submit from the participant dashboard.

Compliance pivot done: feature tasks on the unmodified repo, novelty vs upstream, Harbor 0.25
layout with separate verifier, official nop/oracle verified (fixture: nop 0.0, oracle 1.0).
The 30 bug-fix tasks were removed: out of scope under the guide.
1 Dec noon: 5 bugs fixed (class-based tests, pruning, novelty word-matching, empty-run crash,
token-heavy test output); added spec review, least-code implementer, replay without models,
submission self-check; verifier now keeps all 2434 regression tests (official nop 0.0 / oracle 1.0).

| Day | Who | What |
|---|---|---|
| Dec 1-2 | you | LAPTOP.md: sign in, run scripts/run_factory.sh, send out/ |
| Dec 2-3 | me | fix what the run shows; 5 tasks nop 0.0 / oracle 1.0; fill TECHNICAL.md from out/ |
| Dec 3 | you (optional) | calibration: agent solve rates on the 5 tasks |
| Dec 4 | me | gallery, final docs, tfseal bundle |
| Dec 5 | you | record the walkthrough video (script provided) |
| Dec 6 | you | submit from the dashboard |

Risks: generated features may fail gates more often than expected (15 ideas for 5 tasks; re-run
is resumable). Agent CLI flags marked "verify" in config/providers.toml.
