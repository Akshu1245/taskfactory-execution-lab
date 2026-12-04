# Native Windows (PowerShell) launcher. Recommended path is WSL2 (see WINDOWS.md).
#   powershell -ExecutionPolicy Bypass -File scripts\run_factory.ps1 --workdir .run --implementer claude --tester codex
#   add --no-docker to generate without Docker/Harbor (exit 6; Harbor must still be run later)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$py = if (Get-Command py -ErrorAction SilentlyContinue) { @("py", "-3") } else { @("python") }
& $py[0] $py[1..9] -c "import sys; sys.exit(sys.version_info < (3, 11))"
if ($LASTEXITCODE -ne 0) { [Console]::Error.WriteLine("Python 3.11+ required"); exit 2 }  # Write-Error would throw (exit 1)
$env:PYTHONUTF8 = "1"   # UTF-8 files and stdout; Windows defaults to cp1252 (see tf/run_factory.py)
& $py[0] $py[1..9] -m tf.run_factory @args
exit $LASTEXITCODE
