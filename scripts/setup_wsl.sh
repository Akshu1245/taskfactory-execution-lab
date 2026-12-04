#!/usr/bin/env bash
# One-time setup inside WSL2 Ubuntu (also fine on plain Ubuntu/Debian). Idempotent: safe to re-run.
# Installs: python3 + venv, git, unzip, tmux, Harbor 0.25.x (in ~/.taskfactory-tools), and checks
# Docker, agent CLIs and line endings. It never signs in to anything for you.
set -euo pipefail
cd "$(dirname "$0")/.."
ok()   { printf '  \033[32mOK\033[0m   %s\n' "$*"; }
todo() { printf '  \033[33mTODO\033[0m %s\n' "$*"; TODO=1; }
TODO=0

echo "== Environment"
if grep -qi microsoft /proc/version 2>/dev/null; then ok "running inside WSL"; else ok "plain Linux (not WSL)"; fi
case "$PWD" in /mnt/*) todo "project is on a Windows drive ($PWD). Move it into your WSL home: cp -r \"$PWD\" ~/ && cd ~/$(basename "$PWD")";; *) ok "project is in the Linux filesystem";; esac

echo "== Line endings (Windows editors/git can add CRLF, which breaks bash)"
if grep -rIl $'\r' scripts/*.sh tf/*.py >/dev/null 2>&1; then
  sed -i 's/\r$//' scripts/*.sh tf/*.py; ok "converted CRLF to LF in scripts and tf/"
else ok "LF line endings"; fi

echo "== System packages (sudo will ask for your Ubuntu password once)"
need=()
for p in git unzip tmux curl; do command -v "$p" >/dev/null || need+=("$p"); done
python3 -c 'import venv, ensurepip' 2>/dev/null || need+=(python3-venv)
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
if [ ${#need[@]} -gt 0 ]; then $SUDO apt-get update -qq && $SUDO apt-get install -y -qq "${need[@]}"; fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' && ok "python $(python3 -V | cut -d' ' -f2)" \
  || todo "Python 3.11+ needed (Ubuntu 24.04 ships 3.12: wsl --install -d Ubuntu-24.04)"
ok "git $(git --version | cut -d' ' -f3), tmux, unzip, curl"

echo "== Harbor 0.25.x"
TOOLS="$HOME/.taskfactory-tools"
[ -x "$TOOLS/bin/harbor" ] || { python3 -m venv "$TOOLS" && "$TOOLS/bin/pip" -q install "harbor==0.25.*"; }
mkdir -p "$HOME/.local/bin" && ln -sf "$TOOLS/bin/harbor" "$HOME/.local/bin/harbor"
grep -q 'HOME/.local/bin' "$HOME/.bashrc" 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
export PATH="$HOME/.local/bin:$PATH"
harbor --version | grep -q '^0\.25\.' && ok "harbor $(harbor --version)" || todo "harbor 0.25.x not working"

echo "== Docker (Docker Desktop on Windows, WSL2 engine)"
if command -v docker >/dev/null && docker info >/dev/null 2>&1; then ok "docker reachable ($(docker version --format '{{.Server.Version}}' 2>/dev/null))"
else todo "start Docker Desktop on Windows, then Settings > Resources > WSL Integration > enable your Ubuntu distro > Apply & restart; then re-run this script"; fi

echo "== Agent CLIs (sign in yourself; the factory never touches login tokens)"
if command -v claude >/dev/null; then ok "claude $(claude --version 2>/dev/null | head -1)"
else todo "Claude Code: curl -fsSL https://claude.ai/install.sh | bash   then run: claude  (sign in, /exit)"; fi
if command -v codex >/dev/null; then ok "codex $(codex --version 2>/dev/null | head -1)"
else todo "Codex (optional, second vendor): curl -fsSL https://chatgpt.com/codex/install.sh | sh   then run: codex  (Sign in with ChatGPT)"; fi

echo
if [ "$TODO" = 0 ]; then echo "All set. Next: bash scripts/test.sh  then  python3 -m tf.cli providers --probe"
else echo "Fix the TODO lines above, then re-run: bash scripts/setup_wsl.sh"; fi
