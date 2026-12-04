# Native Windows test runner. Tests that start stand-in agent CLIs are skipped on Windows
# (shebang scripts); run scripts/test.sh under WSL for the full suite.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$py = if (Get-Command py -ErrorAction SilentlyContinue) { @("py", "-3") } else { @("python") }
if (-not (Test-Path .venv-test)) { & $py[0] $py[1..9] -m venv .venv-test }
$env:PATH = "$PWD\.venv-test\Scripts;$env:PATH"
& .venv-test\Scripts\python.exe -m pip -q install -r requirements.txt
& .venv-test\Scripts\python.exe -m pytest -q -p no:cacheprovider tests
$code = $LASTEXITCODE
if (Get-Command cargo -ErrorAction SilentlyContinue) { cargo test -q --manifest-path tfseal\Cargo.toml } else { Write-Host "cargo not found: skipped tfseal tests" }
exit $code
