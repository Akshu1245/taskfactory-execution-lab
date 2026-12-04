# TaskFactory: feature-task factory for Harbor (Innodata AI Hackathon, Track 1)

> **Execution Lab challenger preview (2026-12-03).** The numerical results below and in the inherited TECHNICAL.md, SUBMISSION.md and evidence/ are historical v0.11.1 results, not measurements of this challenger. Do not submit them as new evidence. See [CHALLENGER_AUDIT.md](CHALLENGER_AUDIT.md) and [Execution Lab setup](live-workspace/README.md). Use a separate work directory and regenerate the official task evidence.

**Requirements:** Linux or macOS, or Windows 11 via WSL2 (see WINDOWS.md); Python 3.11+, git, Docker (running), Harbor 0.25.x (in a venv or via `scripts/setup_wsl.sh`; Ubuntu 24.04 refuses system-wide pip),
at least one signed-in agent CLI (Claude Code, Codex, Antigravity, Qwen Code, OpenCode, Copilot,
Cursor, Aider, Grok). Rust 1.80+ only for `tfseal`. Test deps pinned in `requirements.txt`.

## Proof first
- **Grader red-team, official Harbor 0.25:** honest reference 1.0, do-nothing 0.0, and **10 of 10
  cheats score 0.0**. The cheats include shadowing pytest itself, config-file plugins, conftest and
  sitecustomize hooks, obfuscated in-memory report patching and overwriting the grader. Reproduce
  with `python scripts/cheat_matrix.py --click <checkout>`; results are in `evidence/cheat_matrix.json`.
  The previous verifier (v0.11.0) scored the pytest-shadow cheat 1.0
  (`evidence/cheat_matrix_old_verifier_v0.11.0.json`); TECHNICAL.md item 7 has the fix and the
  residual risk.
- **Task results (measured on Windows 11 + Docker Desktop 29.10.1 + Harbor 0.25.0):**
  - **5 / 5** exported tasks pass official `harbor run` **`nop = 0.0`** and **`oracle = 1.0`** (`click-byte-size-param-type`, `click-context-env-mapping`, `click-option-conflicts-with`, `click-prompt-max-attempts`, `click-tuple-positional-completion`).
  - **5 / 5 `fair`** in independent cross-vendor fairness review (`agy`), **40 / 42** reference mutants caught (G6), **20 / 20** adversarial wrong solutions rejected (G7, `4/4` per task), and **2330 / 2357 (98.9%)** regression tests retained in Harbor containers.
  - **Cross-vendor calibration (`claude` + `agy`, `k=1`):** `byte-size-param-type` (`0.5`, `medium`), `prompt-max-attempts` (`0.5`, `medium`), `context-env-mapping` (`1.0`, `easy`), `tuple-positional-completion` (`1.0`, `easy`), `option-conflicts-with` (`0.0`); `memorisation_flag = False` on all 5.
  - **Tamper-evident seal (`tfseal`):** **1027 files** sealed (`OK: seal verified`, `OK: receipt chain verified`), public key in `SUBMISSION.md`.
  - **Live visual dashboard:** `python -m tf.dashboard --out .run/out` (auto-started on `http://127.0.0.1:8765` by `tf.run_factory`, auto-refreshing every 2s).
  - Full tables and receipts are generated automatically into `RESULTS.md`, `TECHNICAL.md`, `SUBMISSION.md`, and `gallery.html`.

## What it does
Reads pallets/click at release 8.5.1 (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`, full suite green)
and produces **new feature-development tasks** as Harbor 0.25 packages (novelty = new public API,
checked by AST against the base commit and upstream main). Models propose; executed
tests decide.

    ideate (architect) -> novelty check (base AND upstream main)
    -> spec review (read-only reviewer, other vendor: realistic, new, unambiguous)
    -> implement (senior dev, least-code rules, sealed workspace)
    -> acceptance tests from the spec only (QA, other vendor) -> gates G1-G6 (incl. mutation)
    -> G7: adversary agent writes wrong solutions, hidden tests must reject them
    -> one repair round (source only) -> select 5 across behaviour categories
    -> Harbor export -> official `harbor run` nop (0.0) / oracle (1.0) -> submission check -> tfseal

Each role is a fresh, headless CLI session with one job and only the files it needs, so a
team of agents runs without a long shared context (cheaper, and no role sees what it must not).

## Run (one command)
    bash scripts/run_factory.sh            # workdir .run/, implementer claude, tester auto
    bash scripts/run_factory.sh .run claude codex
    python3 -m tf.run_factory --workdir .run --implementer claude --tester codex   # same, any OS
    scripts\run_factory.ps1 --workdir .run --implementer claude --tester agy       # native Windows (tested on Win 11)

Windows 11: use WSL2 and `bash scripts/setup_wsl.sh` (WINDOWS.md). Exit codes: 0 run OK,
2 prerequisite missing (incl. a chosen agent CLI missing or not answering READY), 3 no task accepted
yet, 4 run not OK, 5 an agent CLI went down mid-run (signed out or rate-limited). On exit 5 nothing
was recorded for the unfinished idea, so re-running the same command retries it.
6 = `--no-docker` run: tasks generated and exported, Harbor NOT run. Every task still needs the
official nop 0.0 / oracle 1.0 check with Docker before submission; the run-stage check keeps its
Harbor lines FAIL until then.

    scripts\run_factory.ps1 --no-docker --workdir .run --implementer claude --tester codex  # no Docker: exit 6

Pieces: `python3 -m tf.featuregen run ...` (generation, resumable),
`python3 -m tf.harbor_run calibrate|check <tasks>` (official matrix),
`python3 -m tf.cli providers --probe` (which agents really answer),
`python3 scripts/build_gallery.py out/tasks gallery/index.html` (judge view),
`python3 -m tf.featuregen replay ...` (re-verify every stored candidate with NO model or key),
`python3 -m tf.submission_check --tasks out/tasks --stage run|final` (Participant Guide rules, PASS/FAIL;
`run` = factory output, blocking inside run_factory.sh; `final` = also video, links, key, no placeholders),
`python3 -m tf.report --out out --write` (fills TECHNICAL.md and SUBMISSION.md from the run's own files).

Judges with API keys instead of subscriptions: Claude Code reads `ANTHROPIC_API_KEY`, Codex reads
`OPENAI_API_KEY`; the same provider lines work unchanged.

## Task package (per the Participant Guide)
`instruction.md` (only file the agent sees) · `task.toml` (schema 1.4, repo, 40-char base_commit,
license, category, models used) · `environment/Dockerfile` (clean clone at base_commit) ·
`solution/patch.diff` + `solve.sh` · `tests/` (feature tests, pristine regression copy,
`fail_to_pass.json`, `pass_to_pass.json`, `grade.py`, separate verifier `Dockerfile`).
Reward = 0.0 if any regression test fails, else the share of feature tests passing.
The verifier runs in a separate container and restores the regression tests, so an agent that
edits tests cannot change its score.

## Agents
`config/providers.toml`: one line per CLI, official CLIs only, never login tokens. Status: the
pipeline is tested end-to-end with stand-in CLIs; Claude Code, Codex, Antigravity, Qwen, OpenCode,
Copilot, Cursor, Aider and Grok are configured from their vendors' docs. `providers --probe` shows
which ones actually answer on your machine; only those are used. Codex,
Antigravity, Qwen, OpenCode, Copilot, Cursor, Cline and Devin read `AGENTS.md` and
`.agents/skills/`; Claude Code installs this folder as a plugin (`claude --plugin-dir .`).
Hung CLIs are killed with their whole process group. Exit codes are never trusted.
Receipt key: set TF_RECEIPT_KEY, or a random per-machine key is created in ~/.config/taskfactory/.

## Tamper evidence (Rust: tfseal/)
    cargo build --release --manifest-path tfseal/Cargo.toml
    tfseal/target/release/tfseal keygen ~/.tf.key       # prints the PUBLIC key: publish it
    tfseal/target/release/tfseal seal   out/ ~/.tf.key
    tfseal/target/release/tfseal verify out/ out/SEAL.json --pub <PUBLIC KEY>
    tfseal/target/release/tfseal chain  out/receipts.jsonl
Tamper-EVIDENT, not tamper-proof. Never ship the .key file.

## Reproducibility, three levels (be exact about which one you check)
1. Validation (no model, no key): `harbor run -p <task> -a nop|oracle` on the shipped tasks.
2. Replay (no model, no key): `python3 -m tf.featuregen replay ...` re-runs every gate on every stored
   candidate, including the adversaries' wrong solutions.
3. Fresh generation: needs Docker and at least one signed-in agent CLI or API key
   (`ANTHROPIC_API_KEY` for Claude Code, `OPENAI_API_KEY` for Codex). Output differs run to run;
   validity does not.
Task images start from a digest-pinned `python:3.12-slim` (interpreter content-pinned) with pytest
and flit_core pinned; building a task still needs network (GitHub, Debian mirrors, PyPI).

## Tests
`bash scripts/test.sh` (creates .venv-test, installs requirements.txt, runs 52 Python + 6 Rust tests; Windows: `scripts\test.ps1`) and `cargo test --manifest-path tfseal/Cargo.toml` (6).
No bug-fix tasks: Track 1 is feature development only, and the pipeline contains no bug-injection code.

## v0.12 preview (local rebuild)

See [UPGRADE_AUDIT.md](UPGRADE_AUDIT.md) for the implemented changes, focused test results, CounterProof command and release blockers. Existing historical benchmark figures have not been reproduced in this preview. Do not submit before full target-machine validation.
