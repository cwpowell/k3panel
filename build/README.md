# Building self-contained k3panel releases

These scripts use **PyInstaller** to bundle Python, PyQt6, numpy, sounddevice
(PortAudio), and the k3panel sources into one self-contained artifact per OS:

| OS      | Command                      | Output              |
|---------|------------------------------|---------------------|
| macOS   | `bash build/build_macos.sh`  | `dist/k3panel.app`  |
| Windows | `build\build_windows.bat`    | `dist\k3panel.exe`  |
| Linux   | `bash build/build_linux.sh`  | `dist/k3panel`      |

Run the script from anywhere; it `cd`s to the repo root itself.

## Important: build on the target OS

PyInstaller does **not** cross-compile. To get a macOS app build on a Mac, a
Windows `.exe` on Windows, and a Linux binary on Linux. (On Apple Silicon the
`.app` is arm64; build on an Intel Mac, or under Rosetta, for an x86_64 app.)

## Prerequisites

- Python 3.9+ on the build machine.
- The script installs `build/requirements.txt` into the current Python. Use a
  virtualenv if you prefer: `python3 -m venv .venv && source .venv/bin/activate`
  (Windows: `.venv\Scripts\activate`), then run the build script.
- Set `PYTHON` to pick a specific interpreter, e.g. `PYTHON=python3.12 bash build/build_macos.sh`.

## Notes

- **Microphone permission (macOS):** the app declares a microphone-usage string;
  the first launch prompts for access. If you later deny it, re-enable under
  System Settings → Privacy & Security → Microphone.
- **Gatekeeper (macOS):** an unsigned `.app` warns on first open — right-click →
  Open, or `xattr -dr com.apple.quarantine dist/k3panel.app`. For distribution,
  sign and notarize with your Apple Developer ID.
- **Linux PortAudio:** sounddevice bundles PortAudio, but on minimal systems you
  may still need `libportaudio2` installed to open audio devices.
- **Icon:** none is set. Add one by passing an `.icns` (macOS) / `.ico` (Windows)
  to the `icon=` field in `build/k3panel.spec`.
- The build reads `k3panel.py`, `rrclink.py`, and `catbridge.py` from the repo
  root; keep all three present.
