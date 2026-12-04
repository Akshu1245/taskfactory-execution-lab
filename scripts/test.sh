#!/usr/bin/env bash
# One command to run the project's own test suites from a clean checkout (no global installs).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11+ required"; exit 1; }
[ -d .venv-test ] || python3 -m venv .venv-test
.venv-test/bin/pip -q install -r requirements.txt
export PATH="$PWD/.venv-test/bin:$PATH"   # anything a test starts as `python` is this venv too
.venv-test/bin/python -m pytest -q -p no:cacheprovider tests
if command -v cargo >/dev/null; then cargo test -q --manifest-path tfseal/Cargo.toml; else echo "cargo not found: skipped tfseal tests"; fi
