#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT_DIR"

PORT="${IMMICHSLIM_PORT:-8765}"
HOST="${IMMICHSLIM_HOST:-127.0.0.1}"

if ./scripts/status.sh >/dev/null 2>&1; then
  echo "ImmichSlim is already running on http://localhost:${PORT}"
  exit 0
fi

if [[ ! -d ".venv" || ! -d "frontend/dist" ]]; then
  echo "First-run setup required — running ./scripts/setup.sh..."
  ./scripts/setup.sh
fi

echo "Starting ImmichSlim on http://localhost:${PORT} ..."

# Open browser automatically after server comes up
(
  for _ in $(seq 1 30); do
    if curl -sf "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
      if command -v open >/dev/null 2>&1; then
        open "http://localhost:${PORT}"
      elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "http://localhost:${PORT}"
      fi
      break
    fi
    sleep 0.5
  done
) &

exec .venv/bin/uvicorn backend.main:app --host "$HOST" --port "$PORT"
