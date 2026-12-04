---
name: calibrate
description: Measure difficulty of generated Harbor tasks by letting signed-in agent CLIs (Claude Code, Codex, Antigravity, Qwen, ...) attempt them in sealed workspaces. Use when asked for solve rates, difficulty or a model comparison.
---
# Cross-agent calibration
1. `python3 -m tf.cli providers --probe` and list which agents answer READY.
2. Preferred, official: `harbor run -p out/tasks/<task> -a <harbor agent> -m <model> -k 2` per task
   (Harbor ships agents such as claude-code and codex; needs API keys in env vars).
3. Subscription route (no API keys): `python3 -m tf.taskset calibrate --tasks out/tasks --upstream ~/click --python <venv>/bin/python --providers claude,codex -k 1 --limit 5`.
4. Report solve rate per agent WITH denominators. A task no agent solves is a fairness suspect, not "hard".
5. Agent patches that touch test files score 0 automatically.
