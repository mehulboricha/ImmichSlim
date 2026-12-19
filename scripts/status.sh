#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

is_running() {
  local pid cmd cwd
  for pid in $(pgrep -f "[u]vicorn backend\.main:app" 2>/dev/null || true); do
    [[ "$pid" == "$$" || "$pid" == "${PPID:-0}" ]] && continue

    # 1. Check if the process was launched from this app's .venv
    cmd="$(ps -p "$pid" -o args= 2>/dev/null || true)"
    if [[ "$cmd" == *"$ROOT_DIR/.venv/"* ]]; then
      return 0
    fi

    # 2. Fallback: verify the process's working directory is this app's root
    if command -v lsof >/dev/null 2>&1; then
      cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1 || true)"
      if [[ "$cwd" == "$ROOT_DIR" ]]; then
        return 0
      fi
    fi
  done

  return 1
}

if is_running; then
  echo "0"
  exit 0
else
  echo "1"
  exit 1
fi
