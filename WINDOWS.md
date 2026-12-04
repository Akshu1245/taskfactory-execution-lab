# Windows 11

**Recommended: WSL2.** It runs the factory as real Linux, which is the environment it is tested in.
Native PowerShell is supported by the code, but it has **not been run on a real Windows machine**.
Harbor's own Windows support is also unverified, so use WSL2 for the run you submit.

## WSL2 path (about 20 minutes, once)

1. Open PowerShell **as Administrator**:

       wsl --install -d Ubuntu-24.04

   Reboot, then open "Ubuntu 24.04" from the Start menu and create your Linux user.

2. Install Docker Desktop: https://www.docker.com/products/docker-desktop/
   - Settings > General: turn on "Use the WSL 2 based engine".
   - Settings > Resources > WSL Integration: turn on Ubuntu-24.04.
   - Settings > Software updates: turn OFF "Automatically check for updates". An update restarts
     the engine and would interrupt an overnight Harbor step.
   - Leave Docker Desktop running.

3. Inside Ubuntu, put the project in the **Linux** filesystem, not under `/mnt/c`.
   Under `/mnt/c` it is around 10x slower, and Windows line endings and permissions break things.

       cp /mnt/c/Users/<you>/Downloads/taskfactory-v0.11.1.zip ~
       cd ~ && python3 -m zipfile -e taskfactory-v0.11.1.zip taskfactory && cd taskfactory

   (`python3 -m zipfile` works on a fresh Ubuntu, where `unzip` may not be installed yet.)

4. Install and check everything:

       bash scripts/setup_wsl.sh

   - This installs git, tmux, unzip, curl and python3-venv. sudo asks for your **Ubuntu** password.
   - It installs Harbor 0.25.x into `~/.taskfactory-tools`.
   - It checks Docker, Claude Code and Codex, and converts CRLF line endings if needed.
   - Fix each TODO line it prints, then re-run it until there are no TODOs.

   If bash itself errors with `$'\r': command not found`, the files picked up Windows line endings.
   Fix that once, then re-run:

       sed -i 's/\r$//' scripts/*.sh

5. Sign in to each agent CLI **inside Ubuntu**. A Windows sign-in does not carry over.

       claude        # sign in, then /exit
       codex         # "Sign in with ChatGPT", then exit (optional, second vendor)

6. Verify:

       bash scripts/test.sh
       python3 -m tf.cli providers --probe

   Both must pass, and probe must show READY for the CLIs you will use.

7. Keep Windows awake for the overnight run. In PowerShell as Administrator:

       powercfg /change standby-timeout-ac 0
       powercfg /change hibernate-timeout-ac 0

   Keep the laptop plugged in and the lid open, or set "lid close = do nothing".
   The runner also asks Windows not to sleep while it runs. That is best-effort and does not cover
   closing the lid.
   Pause Windows Update for 1 week (Settings > Windows Update).

8. Run inside tmux, so closing the terminal does not kill the run:

       tmux new -s tf
       bash scripts/run_factory.sh .run claude codex

   To detach, press Ctrl+B then D. Reattach with `tmux attach -t tf`.
   The run is resumable: if it stops, run the same command again.
   Exit 5 means an agent CLI was signed out or rate-limited mid-run. Nothing was recorded for the
   unfinished idea. Sign in again (or wait), then re-run the same command.

9. Results open from Windows Explorer at:

       \\wsl$\Ubuntu-24.04\home\<linux-user>\taskfactory\.run\out

   `gallery.html` opens in any browser.

## Native PowerShell (partly tested on real Windows)

The first Windows 11 test (Python 3.14.3, PowerShell 5.1) found 3 failing tests and 4 Windows bugs:
prompt truncation through .cmd shims, a wrong exit code, a missing-CLI crash and the receipt-key
permissions. All are fixed in v0.11.1 with tests, but the fixes have not yet been re-run on Windows.
`scripts\test.ps1` is the check.

You need Python 3.11+ (`py -3`), Git for Windows, Docker Desktop and Harbor 0.25.x on PATH.

    powershell -ExecutionPolicy Bypass -File scripts\test.ps1
    powershell -ExecutionPolicy Bypass -File scripts\run_factory.ps1 --workdir .run --implementer claude --tester codex

On Windows always start through `scripts\run_factory.ps1` or `tf.run_factory` (they set `PYTHONUTF8=1`); calling `tf` modules directly needs `$env:PYTHONUTF8=1`.

How the code handles native Windows:
- Hung agents are killed with `taskkill /T /F`.
- Read-only git objects are deleted correctly.
- `.cmd` shims for the CLIs are resolved.
- `env K=V` command prefixes are parsed without a shell.
- Tests that need fake POSIX CLIs are skipped.

Without Docker, generate natively and validate later:

    powershell -ExecutionPolicy Bypass -File scripts\run_factory.ps1 --no-docker --workdir .run --implementer claude --tester codex

`--no-docker` needs only Python 3.11+, git and signed-in agent CLIs. It runs generation, export,
report and gallery, never calls Harbor, and exits **6**. The last line is
`GENERATED: N tasks. HARBOR NOT RUN: validate with Docker before submission.`
The tasks are not validated until `tf.harbor_run calibrate` and `check` run with Docker.

Harbor and the task Dockerfiles are Linux containers either way. If anything fails natively, use WSL2.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `docker: command not found` in Ubuntu | Docker Desktop > Settings > Resources > WSL Integration > enable Ubuntu, then restart Ubuntu |
| `Cannot connect to the Docker daemon` | Start Docker Desktop and wait for "Engine running" |
| Very slow, or permission errors | The project is under `/mnt/c`. Move it to `~` (step 3) |
| `$'\r': command not found` | `sed -i 's/\r$//' scripts/*.sh` |
| WSL running out of memory during Docker builds | Put a `.wslconfig` in `C:\Users\<you>` with `[wsl2]` and `memory=8GB`, then run `wsl --shutdown` |
| `claude` / `codex` asks to log in during the run | Sign in inside Ubuntu (step 5), not in Windows |
