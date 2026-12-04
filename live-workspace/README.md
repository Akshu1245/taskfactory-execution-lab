# TaskFactory Execution Lab — challenger preview

An actual local execution workspace, not simulated activity. xterm.js receives
real Node-PTY output over WebSockets. Monaco inspects recorded artifacts and
side-by-side before/after Python source snapshots. Actual provider subprocesses
have separate observed sessions and stdout/stderr logs; suite, mutation,
adversarial and Harbor events originate at Python execution hooks.

## Run (Windows PowerShell or WSL/Linux)

Use an extracted repository in a separate directory. Install Python requirements
in your active environment, ensure Git, Docker Desktop, Harbor 0.25.x, Claude
and agy work, and use Node.js 20+ with native Node-PTY build prerequisites.

```powershell
python -m pip install -r requirements.txt
cd live-workspace
npm install
npm start -- --implementer claude --tester agy
```

Open the printed address: http://127.0.0.1:8877 . The browser is a read-only
observer. Browser input cannot send commands. The server starts the real factory
with `--strict-validation` and work directory `.run-workspace-challenger`.
Choose another directory before launching if you want an independent run:

```powershell
$env:TF_WORKDIR = '.run-challenger-02'
$env:TF_PYTHON = 'python'
npm start -- --implementer claude --tester agy
```

On WSL set `TF_WORKDIR=.run-challenger-02 TF_PYTHON=python3` before `npm start`.
Prefer a WSL Linux filesystem for the Harbor portion if native Windows fails.
Reusing the same work directory resumes the same policy; never run multiple
factories against one work directory. Ctrl+C in the launching terminal stops
the wrapper; verify child processes and containers have stopped, especially on
Windows. The server remains open after the factory exits so results can be read.

## What is live and what is not

- Main PTY: live actual factory stdout/stderr, ANSI rendering, bounded reconnect
  history. Provider subprocesses have pipe output, not independent PTYs.
- Provider stdout/stderr: line-based live capture, if the provider emits lines.
  Chat API responses and captured test-suite output are available on completion.
  Provider-internal buffering is not bypassed. Logs are capped at 512 KiB per
  channel; this is an inspection aid, not an exhaustive transcript.
- Python source monitoring: real `.py` files in `src/` and `tests/` sampled every
  750 ms during CLI calls, plus a final sample. The viewer shows the sampled
  before/after texts in Monaco. Limits: 256 files, 128 KiB per file, 96 changes
  per call. Edits made and reverted between samples can be missed; decoding of
  non-UTF-8 bytes is lossy. This is not keystroke capture or a syscall tracer.
- Event timeline: actual stage, provider, suite, mutation, adversarial and Harbor
  events. JSONL is tailed every 300 ms and sent by WebSocket. The selected file
  and generated artifact list refresh every 700 ms. Observations have bounded
  histories, and a missing end event is not evidence of success or failure.
- No independent Docker daemon/container inspector, per-test live feed, remote
  IDE, or autonomous CounterProof generation is implemented.

## Local trust boundary

Only bind to 127.0.0.1. Host/origin checks, bounded reads, and path/symlink
checks reduce accidental exposure. Do not expose through a tunnel or proxy.
The machine, local operator and agents share an OS trust boundary; this is not a
security sandbox against a malicious same-user process. Logs, generated code
and hidden tests may include sensitive information. Do not publish traces or
screen-share unreviewed content. Keep signing keys outside the repo.

## Evidence and independent tests

The workspace sets `TF_TRACE_DIR` and `TF_EVIDENCE_DIR` to a new per-launch
subdirectory under the work directory. Raw Harbor evidence is captured before
its temporary files are removed. To check capture consistency from the repo root:

```powershell
python -m tf.evidence .run-workspace-challenger/raw-evidence/<run-id>
python -m tf.stability --tasks .run-workspace-challenger/out/tasks --out .run-workspace-challenger/stability-01 --trials 3
```

The second command runs 30 real Harbor invocations for five tasks (three each
for nop and oracle); it records individual measured outcomes and raw evidence.
It does not edit the task packages and does not claim stability until all
planned observations succeed. Use a new output directory for another trial.
`tfseal seal <directory> <keyfile>` can seal the reviewed evidence directory
and `tfseal verify <directory> <directory>/SEAL.json --pub <trusted-key>`
can independently verify it.
Hash consistency is not remote attestation, and signatures do not prove that
an untrusted host performed a test. Keep raw evidence and packages together.

## Local tests

```powershell
python -m pytest -q
cd live-workspace
node --test observer.test.mjs
```

Node modules are pinned at the direct dependency level; npm must resolve and
install them locally. No vendor packages or generated npm lockfile are bundled.
The native PTY/browser integration and Docker/Harbor have not been executed in
this build environment. See CHALLENGER_AUDIT.md in the repository root.

References: https://github.com/xtermjs/xterm.js, https://github.com/microsoft/node-pty,
https://github.com/microsoft/monaco-editor, https://github.com/websockets/ws,
https://docs.openhands.dev/sdk/arch/events .
