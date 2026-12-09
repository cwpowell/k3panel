#!/usr/bin/env bash
# Build a self-contained k3panel executable on Linux.
set -euo pipefail
cd "$(dirname "$0")/.."                       # repo root (where k3panel.py lives)

PY="${PYTHON:-python3}"
"$PY" -m pip install --upgrade -r build/requirements.txt
"$PY" -m PyInstaller --noconfirm --clean build/k3panel.spec

echo
echo "Built: dist/k3panel   (single self-contained binary)"
echo "If audio fails to open, install the system PortAudio runtime, e.g.:"
echo "  Debian/Ubuntu:  sudo apt install libportaudio2"
