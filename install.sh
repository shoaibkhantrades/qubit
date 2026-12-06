#!/usr/bin/env bash
# Qubit installer for Git Bash / macOS / Linux. Safe to re-run (idempotent).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# uv installs to ~/.local/bin (or ~/.cargo/bin on older versions); no admin rights needed.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (user-level, official installer from astral.sh)"
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex" ;;
    *)
      if command -v curl >/dev/null 2>&1; then curl -LsSf https://astral.sh/uv/install.sh | sh
      elif command -v wget >/dev/null 2>&1; then wget -qO- https://astral.sh/uv/install.sh | sh
      else die "Need curl or wget to download uv. Install one, or install uv manually: https://docs.astral.sh/uv/"; fi ;;
  esac
  hash -r
  command -v uv >/dev/null 2>&1 || die "uv was installed but is not on PATH. Open a NEW terminal and re-run: bash install.sh"
fi
say "uv $(uv --version | cut -d' ' -f2)"

say "Installing Python 3.12 and dependencies (uv sync)"
uv sync --locked || die "uv sync failed (network? disk space?). Fix the error above and re-run."

say "Downloading frontend libraries (npm registry, sha512-verified)"
uv run python -m qubit assets || die "Frontend library download failed. Check your internet connection/proxy and re-run."

say "Running checks"
uv run python -m qubit doctor

[ -n "${QUBIT_BOOTSTRAP:-}" ] || say "Done. Start Qubit with:  bash start.sh   (Windows: double-click start.bat)"
