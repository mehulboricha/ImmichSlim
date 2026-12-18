#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT_DIR"

PORT="${IMMICHSLIM_PORT:-8765}"
TEMP_DIR="$ROOT_DIR/.temp"

belongs_to_app() {
  local pid="$1"
  local cmd cwd

  # 1. Process launched from this app's virtualenv
  cmd="$(ps -p "$pid" -o args= 2>/dev/null || true)"
  if [[ "$cmd" == *"$ROOT_DIR/.venv/"* ]]; then
    return 0
  fi

  # 2. Fallback: process working directory is this app's root (or a subfolder)
  if command -v lsof >/dev/null 2>&1; then
    cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1 || true)"
    if [[ "$cwd" == "$ROOT_DIR" || "$cwd" == "$ROOT_DIR/"* ]]; then
      return 0
    fi
  fi

  return 1
}

collect_pids() {
  local raw=""
  if command -v lsof >/dev/null 2>&1; then
    # Only check LISTEN sockets (avoids matching browser tabs connected to the port)
    raw="$raw $(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
  fi
  if command -v pgrep >/dev/null 2>&1; then
    raw="$raw $(pgrep -f "[u]vicorn backend\.main:app" 2>/dev/null || true)"
  fi

  local uniq=""
  local p
  for p in $raw; do
    if [[ "$p" =~ ^[0-9]+$ ]] && [[ "$p" != "$$" ]] && [[ "$p" != "${PPID:-0}" ]]; then
      if [[ " $uniq " != *" $p "* ]] && belongs_to_app "$p"; then
        uniq="$uniq $p"
      fi
    fi
  done

  # Also include direct child worker processes (ffmpeg, exiftool, caffeinate)
  local with_children="$uniq"
  local cp
  for p in $uniq; do
    if command -v pgrep >/dev/null 2>&1; then
      for cp in $(pgrep -P "$p" 2>/dev/null || true); do
        if [[ "$cp" =~ ^[0-9]+$ ]] && [[ "$cp" != "$$" ]] && [[ " $with_children " != *" $cp "* ]]; then
          with_children="$with_children $cp"
        fi
      done
    fi
  done
  echo "$with_children" | xargs
}

PIDS="$(collect_pids)"
if [[ -z "$PIDS" ]]; then
  echo "ImmichSlim is not running (port $PORT clear)."
else
  echo "Stopping ImmichSlim process(es): $PIDS"
  for p in $PIDS; do
    kill -TERM "$p" 2>/dev/null || true
  done

  # Wait briefly for graceful FastAPI lifespan shutdown, then force kill survivors
  ALIVE=""
  for _ in $(seq 1 10); do
    ALIVE=""
    for p in $PIDS; do
      if kill -0 "$p" 2>/dev/null; then
        ALIVE="$ALIVE $p"
      fi
    done
    ALIVE="$(echo "$ALIVE" | xargs)"
    if [[ -z "$ALIVE" ]]; then
      break
    fi
    sleep 0.2
  done

  # Combine surviving tracked PIDs (e.g., orphaned workers) with any remaining app PIDs
  REMAINING=""
  for p in $ALIVE $(collect_pids); do
    if [[ " $REMAINING " != *" $p "* ]]; then
      REMAINING="$REMAINING $p"
    fi
  done
  REMAINING="$(echo "$REMAINING" | xargs)"

  if [[ -n "$REMAINING" ]]; then
    echo "Force-killing remaining process(es) with SIGKILL: $REMAINING"
    for p in $REMAINING; do
      kill -KILL "$p" 2>/dev/null || true
    done
  fi
  echo "ImmichSlim stopped."
fi

if [[ -d "$TEMP_DIR" ]]; then
  find "$TEMP_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + 2>/dev/null || true
  echo "Cleaned ./.temp scratch directory."
fi
