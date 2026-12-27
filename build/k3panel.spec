# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for k3panel. Produces a self-contained build:
#   macOS   -> dist/k3panel.app   (onedir bundle)
#   Windows -> dist/k3panel.exe   (onefile)
#   Linux   -> dist/k3panel       (onefile)
#
# Run from the repo root:  pyinstaller --noconfirm --clean build/k3panel.spec
import os
import sys

# PyInstaller resolves Analysis paths relative to THIS spec's folder (build/),
# so anchor everything to the repo root one level up.
ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

# Read the single-source version straight out of k3panel.py.
import re as _re
_src = open(os.path.join(ROOT, 'k3panel.py'), encoding='utf-8').read()
_m = _re.search(r"__version__\s*=\s*'([^']+)'", _src)
VERSION = _m.group(1) if _m else '0.0.0'

# App icon: .icns for macOS, .ico for Windows, .png everywhere (loaded at
# runtime via resource_path for the dock/tray/window).
ASSETS = os.path.join(ROOT, 'assets')
if sys.platform == 'darwin':
    ICON = os.path.join(ASSETS, 'k3panel.icns')
elif sys.platform.startswith('win'):
    ICON = os.path.join(ASSETS, 'k3panel.ico')
else:
    ICON = os.path.join(ASSETS, 'k3panel.png')

# numpy, sounddevice (incl. its PortAudio binary), PyQt6 and rtmidi are handled
# by PyInstaller's built-in / contrib hooks; we only need to name our own modules
# (catbridge, rrclink, vailkeyer are imported lazily/conditionally) plus the
# optional serial/MIDI backends.
a = Analysis(
    [os.path.join(ROOT, 'k3panel.py')],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ASSETS, 'k3panel.png'), '.')],
    hiddenimports=(['catbridge', 'tcibridge', 'rrclink', 'vailkeyer', 'powermate', 'shuttle',
                    'wsjtxlog', 'sounddevice', 'numpy', 'rtmidi', 'serial', 'hid']
                   + (['evdev'] if sys.platform.startswith('linux') else [])),
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

if sys.platform == 'darwin':
    # onedir + .app bundle (the reliable form on macOS; handles mic permission)
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
              name='k3panel', console=False, icon=ICON)
    coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, name='k3panel')
    app = BUNDLE(
        coll,
        name='k3panel.app',
        icon=ICON,
        bundle_identifier='com.nk8o.k3panel',
        info_plist={
            'NSMicrophoneUsageDescription':
                'k3panel streams your microphone to the radio for SSB/FM and '
                'digital-mode transmit.',
            'CFBundleShortVersionString': VERSION,
            'CFBundleVersion': VERSION,
        },
    )
else:
    # onefile single executable for Windows / Linux
    exe = EXE(pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
              name='k3panel', console=False, strip=False, upx=False,
              runtime_tmpdir=None, icon=ICON)
