# Your part (laptop): START TONIGHT. Expect several hours of agent time (15 ideas x review,
# implement, tests, 4 adversaries, plus full-suite runs and Docker builds). It is resumable.

**Windows 11:** follow WINDOWS.md (WSL2). `bash scripts/setup_wsl.sh` does the install steps below.

Linux / macOS / WSL2:

    python3 -V                      # must be 3.11+
    python3 -m venv ~/.tf-tools && ~/.tf-tools/bin/pip install "harbor==0.25.*" && ln -sf ~/.tf-tools/bin/harbor ~/.local/bin/harbor
                                    # (WSL: scripts/setup_wsl.sh does this; never pip-install into system Python)
    docker info                     # Docker must be running
    claude                          # sign in once, /exit
    codex                           # "Sign in with ChatGPT", exit   (optional, second vendor)
    agy                             # sign in once                   (optional, Antigravity)
    bash scripts/test.sh            # all tests must pass
    python3 -m tf.cli providers --probe     # who really answers READY

    tmux new -s tf
    bash scripts/run_factory.sh .run claude codex
    # (same as: python3 -m tf.run_factory --workdir .run --implementer claude --tester codex)

The runner checks its prerequisites first (exit 2 with a clear message if something is missing).
It also writes .run/out/RESULTS.md and .run/out/gallery.html, and it fills TECHNICAL.md and
SUBMISSION.md (variation table) from the run itself. Then record the video using VIDEO_SCRIPT.md.

Then send me .run/out/candidates.csv, .run/out/harbor_check.jsonl, .run/out/receipts.jsonl and
.run/out/tasks/.
- If fewer than 5 tasks pass, re-run the same command. Finished candidates are never re-run.
- If a CLI flag fails, run `<cli> --help` and fix that line in config/providers.toml.

Exit codes:
- 0 = RUN OK: at least 5 tasks, each with Harbor nop 0.0 / oracle 1.0, calibrated.
- 2 = a prerequisite is missing, or a chosen agent CLI is missing or does not answer READY.
- 3 = no task accepted yet.
- 4 = run not OK (FAIL lines are printed).
- 5 = an agent CLI went down mid-run (signed out, rate-limited). Fix it, then re-run the same command;
  the unfinished idea is retried, not lost.
- 6 = `--no-docker` run: tasks generated, Harbor NOT run. Validate every task with Docker
  (`python3 -m tf.harbor_run calibrate` then `check`) before submission.

Exit 0 does NOT mean ready to upload. After the video, SUBMISSION.md and tfseal, every line of
`python3 -m tf.submission_check --tasks .run/out/tasks --stage final` must show PASS.
