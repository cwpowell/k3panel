# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for k3panel. Produces a self-contained build:
#   macOS   -> dist/k3panel.app   (onedir bundle)
#   Windows -> dist/k3panel.exe   (onefile)
#   Linux   -> dist/k3panel       (onefile)
#
# Run from the repo root:  pyinstaller --noconfirm --clean build/k3panel.spec
import sys
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], ['catbridge', 'rrclink']
# bundle PortAudio (sounddevice) and numpy fully so nothing is needed at runtime
for pkg in ('sounddevice', 'numpy'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ['k3panel.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

if sys.platform == 'darwin':
    # onedir + .app bundle (the reliable form on macOS; handles mic permission)
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
              name='k3panel', console=False)
    coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, name='k3panel')
    app = BUNDLE(
        coll,
        name='k3panel.app',
        icon=None,
        bundle_identifier='com.nk8o.k3panel',
        info_plist={
            'NSMicrophoneUsageDescription':
                'k3panel streams your microphone to the radio for SSB/FM and '
                'digital-mode transmit.',
            'CFBundleShortVersionString': '0.1.0',
        },
    )
else:
    # onefile single executable for Windows / Linux
    exe = EXE(pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
              name='k3panel', console=False, strip=False, upx=False,
              runtime_tmpdir=None)
