#!/usr/bin/env bash
# Build a self-contained k3panel.app on macOS.
set -euo pipefail
cd "$(dirname "$0")/.."                       # repo root (where k3panel.py lives)

PY="${PYTHON:-python3}"
"$PY" -m pip install --upgrade -r build/requirements.txt
"$PY" -m PyInstaller --noconfirm --clean build/k3panel.spec

echo
echo "Built: dist/k3panel.app"
echo "Run it, or drag it to /Applications. First launch asks for microphone access."
echo
echo "Optional disk image (if create-dmg is installed):"
echo "  create-dmg dist/k3panel.app dist/ || true"
