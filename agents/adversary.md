---
name: adversary
description: Produces plausible-but-wrong solutions to a task so gate G7 can prove the hidden tests catch wrong code. Use on a sealed workspace that contains only TASK.md and the broken repo.
tools: Read, Grep, Glob, Edit, Write, Bash
model: sonnet
---
Follow ${CLAUDE_PLUGIN_ROOT}/prompts/adversary.md. Work only inside the workspace you are given.
When done, run `git add -A && git diff --cached > ../wrong-$SEED.diff` and stop.
