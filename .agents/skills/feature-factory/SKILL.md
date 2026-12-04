---
name: feature-factory
description: Generate Harbor 0.25 feature-development tasks from pallets/click (Innodata Track 1) and prove each one with the official nop/oracle checks. Use when asked to generate, validate, export or submit coding tasks.
---
# Feature task factory (Innodata Track 1)

Rules from the official Participant Guide, enforced by the code:
- Tasks are NEW features or behaviour changes. Bug-fix tasks are out of scope.
- Every task starts from the UNMODIFIED repo at a green base commit (full 40-char hash in task.toml).
- Generated features must not exist upstream. 5 tasks that differ in behaviour, rules or interactions.
- Harbor 0.25.x: `harbor run -p <task> -a nop` must give 0.0 and `-a oracle` must give 1.0.

Principle: models propose, executed tests decide. Never mark a task valid from model judgement.
Engine root: the plugin folder (`${CLAUDE_PLUGIN_ROOT}` in Claude Code; repo root elsewhere).

## Steps
1. `python3 -m tf.cli providers --probe` : at least one agent must answer READY. Two vendors is better
   (tests are then written by a different vendor than the implementation).
2. Clean checkout: `git clone https://github.com/pallets/click ~/click && git -C ~/click checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1 && git -C ~/click fetch origin main`
   and a venv with `pip install -e ~/click -r requirements.txt`.
3. Generate: `python3 -m tf.featuregen run --repo config/repos/click.toml --checkout ~/click --python <venv>/bin/python --out out --ideas 15 --want 5 --implementer claude --tester codex`
   Resumable: re-running never re-spends quota on finished candidates. Read `out/candidates.csv`.
4. Official matrix: `python3 -m tf.harbor_run calibrate out/tasks/*` then `python3 -m tf.harbor_run check out/tasks/*`.
   Every task must print nop 0.0 / oracle 1.0. A failing task is dropped, never hand-edited.
5. `python3 -m tf.submission_check --tasks out/tasks --stage final`: every line must say PASS.
6. Seal: `tfseal seal out/ <key>` and publish the public key.

## Hard rules
- Never edit generated tests to make them pass. Contradicting tests are removed by the pipeline.
- Never put tests, the reference patch or git history into an agent workspace.
- Never read or forward any CLI's login token. Only run the official CLI.
- Declare every model and tool used in the technical document (guide requirement).
