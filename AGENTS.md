# AGENTS.md
Read by Codex, Antigravity, Qwen Code, OpenCode, Copilot, Cursor, Cline, Devin and others.
Claude Code loads the same workflow as a plugin (skills/). Skills are mirrored in .agents/skills/.

This repository is a Coding Task Factory for the Innodata AI Hackathon, Track 1.
Workflow: .agents/skills/feature-factory/SKILL.md. Engine: `python3 -m tf.featuregen`, `tf.harbor_run`.

Absolute rules:
- Executed tests decide validity: official `harbor run` nop must be 0.0, oracle 1.0.
- Tasks are new features on the unmodified repo at the recorded base commit. No bug-fix tasks.
- Never edit hidden tests to make them pass; never put tests, reference patches or git history
  into a solver workspace; never touch login tokens.
- Every number reported must come from a script in this repository.
