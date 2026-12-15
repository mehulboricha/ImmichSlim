#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=== ImmichSlim Setup ==="

# 1. Check / Install Homebrew dependencies on macOS
if [[ "$(uname -s)" == "Darwin" ]]; then
  if ! command -v brew >/dev/null 2>&1; then
    echo "Error: Homebrew is required on macOS. Install from https://brew.sh"
    exit 1
  fi
  for pkg in ffmpeg exiftool libavif node python; do
    if ! brew list "$pkg" >/dev/null 2>&1 && ! command -v "$pkg" >/dev/null 2>&1; then
      echo "Installing $pkg via Homebrew..."
      brew install "$pkg"
    else
      echo "✓ $pkg already installed"
    fi
  done
else
  echo "Non-macOS detected. Ensure ffmpeg, ffprobe, exiftool, python3, and node are installed."
fi

# 2. Create isolated Python virtual environment (uv preferred, venv fallback)
if [[ ! -d ".venv" ]]; then
  if command -v uv >/dev/null 2>&1; then
    echo "Creating .venv with uv..."
    uv venv .venv
  else
    echo "Creating .venv with python3 -m venv..."
    python3 -m venv .venv
  fi
fi

# 3. Install Python dependencies
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -r requirements.txt
else
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi

# 4. Initialize ./data/config.yaml if missing
mkdir -p data .temp
if [[ ! -f "data/config.yaml" ]]; then
  cp config.example.yaml data/config.yaml
  echo "✓ Created ./data/config.yaml from config.example.yaml"
fi

# 5. Build React + Vite frontend
echo "Building frontend..."
cd frontend
npm ci
npm run build
cd "$ROOT_DIR"

echo "=== Setup complete! Run ./scripts/start.sh to launch ImmichSlim ==="
