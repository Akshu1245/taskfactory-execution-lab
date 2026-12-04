#!/usr/bin/env bash
# Linux / macOS / WSL2 launcher. All logic lives in tf/run_factory.py (same code on Windows).
#   bash scripts/run_factory.sh [workdir] [implementer] [tester]      (positional, as before)
#   bash scripts/run_factory.sh --workdir .run --implementer claude --tester codex
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11+ required"; exit 2; }
if [ $# -gt 0 ] && [[ "$1" != -* ]]; then
  set -- --workdir "$1" ${2:+--implementer "$2"} ${3:+--tester "$3"}
fi
exec python3 -m tf.run_factory "$@"
