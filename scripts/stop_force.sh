#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PORT="${IMMICHSLIM_PORT:-8765}"
TEMP_DIR="$ROOT_DIR/.temp"

collect_pids() {
  local raw=""
  if command -v lsof >/dev/null 2>&1; then
    raw="$raw $(lsof -ti :"$PORT" 2>/dev/null || true)"
  fi
  if command -v pgrep >/dev/null 2>&1; then
    raw="$raw $(pgrep -f "uvicorn backend\.main:app" 2>/dev/null || true)"
  fi

  local uniq=""
  local p
  for p in $raw; do
    if [[ "$p" =~ ^[0-9]+$ ]] && [[ "$p" != "$$" ]] && [[ "$p" != "${PPID:-0}" ]]; then
      if [[ " $uniq " != *" $p "* ]]; then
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

  REMAINING="$(collect_pids)"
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
