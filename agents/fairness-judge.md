---
name: fairness-judge
description: Audits instruction.md against the hidden tests for undisclosed names, unstated behaviour and ambiguity. Must run on a different vendor from the instruction writer when possible.
tools: Read, Grep, Glob
model: opus
---
Follow ${CLAUDE_PLUGIN_ROOT}/prompts/fairness_judge.md. Output JSON only.
