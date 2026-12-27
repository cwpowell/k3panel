# k3panel — software control for an Elecraft K3 over RemoteRig

A purpose-built, cross-platform software control panel for the **Elecraft K3**
reached through a **RemoteRig RRC-1258 MkII** link. It replaces the physical
RRC control box and the K3/0 front panel with an application on your computer:
command/control (CAT), receive/transmit audio, and CW keying all travel over the
RemoteRig connection.

> Status: working control plane + metering + audio. Keying-device support
> (MIDI/Vail/serial), macros, and a CW test box are planned. See *Roadmap*.

## What it does

- **Dual VFO** with click-a-digit tuning rate, 1 Hz resolution, mouse-wheel /
  arrow tuning, direct MHz entry, and A▸B / B▸A / A◀▶B.
- **Mode / band / filter**: VFO A & B mode, bandwidth presets, band select,
  RIT/XIT (1 Hz), split.
- **Metering**: S-meter, and during transmit a 4-phase poll of power, ALC, and
  SWR from the K3 bar-graph (`BG`), plus `SW`.
- **Audio**: receive playback with a jitter buffer and mic capture, local volume
  and mute that are independent of the radio's own AF gain, and input/output
  device selection.
- **Receive tab**: AGC fast/slow/off, passband center (`IS`), CW pitch readout,
  sidetone level (`ML`).
- **Transmit tab**: speech compression (`CP`), Extended-SSB wide audio (`ES`),
  mic gain (`MG`).
- **Server tab**: radio IP, starting UDP port, SIP password, connect/disconnect,
  and a power-off (`PS0`) button.
- **Bridge tab**: share the K3's CAT with external programs — **WSJT-X, FreeDV,
  and logging software** — over virtual serial ports (and/or TCP), while the panel
  keeps the single RemoteRig link. See `docs/BRIDGE.md`.
- **TCI server** (Bridge tab): WSJT-Z / WSJT-X get CAT, PTT and audio over one
  local connection, with no virtual audio cables.

## Layout

```
k3panel.py        the Qt application (the control panel)
rrclink.py        the RemoteRig transport library (SIP + RTP + CAT/CW channels)
catbridge.py      shares the K3 CAT port with WSJT-X / FreeDV / loggers
tcibridge.py      TCI server: CAT, PTT and audio for WSJT-Z / WSJT-X
tools/            packet-capture and digest-probe helpers used while reverse-engineering
attic/            an earlier, abandoned approach that wrapped the K4-Companion app
docs/PROTOCOL.md  notes on the RemoteRig RRC-1258 wire protocol
docs/BRIDGE.md    how to connect WSJT-X / FreeDV / logging software
```

`rrclink.py` is the reusable core: it brings up the SIP session (with the
RemoteRig-specific digest), carries CAT on the control channel, streams L16 RTP
audio, and keys CW. `k3panel.py` is a GUI built on top of it.

## Requirements

- Python 3.9+
- `PyQt6`
- `numpy`, `sounddevice` (for audio; the panel still runs without them, just
  without audio device control)

```
pip install PyQt6 numpy sounddevice
python3 k3panel.py
```

Keep the physical RemoteRig **control box off** — the radio-side box accepts a
single connection at a time.

## Running on Linux from source

On most Linux desktops the simplest, most reliable way to run k3panel is from
source against the system Python — no bundled libraries to clash with your
distribution. On Debian/Ubuntu/Mint:

```
sudo apt install -y git python3-pyqt6 python3-numpy python3-serial \
                    python3-sounddevice python3-rtmidi libportaudio2 python3-pip
git clone https://github.com/cwpowell/k3panel ~/k3panel
cd ~/k3panel
python3 k3panel.py
```

To update later: `cd ~/k3panel && git pull`.

Notes:

- If audio devices don't appear or you get an "audio not running" notice, the
  `python3-sounddevice` package above is what provides the backend; for routing
  to USB/Bluetooth headsets you may also need `sudo apt install libasound2-plugins`.
- On some desktops (seen on Linux Mint 22.3) the system accessibility bridge can
  segfault Qt apps on text entry. k3panel 1.8.1+ disables that bridge itself at
  startup, so no workaround is needed. (On an older version, launch with
  `NO_AT_BRIDGE=1 QT_ACCESSIBILITY=0 python3 k3panel.py`.)
- Optional tuning-knob support uses `evdev` on Linux: `sudo apt install python3-evdev`.

## Configuration

Enter the radio-side RRC IP, the starting UDP port (default `45025`; the app uses
that port and the next two), and your SIP password on the **Server** tab, then
Connect. Settings persist between runs.

## Security

- Your SIP password is stored locally by Qt's settings; it is never committed to
  this repo. Treat the radio-side box as internet-reachable and use a strong SIP
  password.
- The RemoteRig login uses a proprietary digest. The transport implements it, but
  this repo contains **no** captured credentials or auth vectors.

## Building standalone executables

Self-contained builds (no Python install needed to run) are produced with
PyInstaller — see `build/`:

| OS      | Command                      | Output              |
|---------|------------------------------|---------------------|
| macOS   | `bash build/build_macos.sh`  | `dist/k3panel.app`  |
| Windows | `build\build_windows.bat`    | `dist\k3panel.exe`  |
| Linux   | `bash build/build_linux.sh`  | `dist/k3panel`      |

Build on the target OS (PyInstaller does not cross-compile). See
`build/README.md` for details, signing, and icons.

## Roadmap

- Keying devices (MIDI / Vail / serial) and macros
- A CW test box
- ATU in/out true-state read (the K3 exposes no CAT query for it today)
- Operating profiles

## License

GPL-3.0-or-later — see `LICENSE`. This is independent work built from the public
K3 Programmer's Reference and from observing the RemoteRig protocol on the wire;
it contains no Elecraft or RemoteRig source. GPL-3 keeps it compatible with the
GPL-3 **K4-Companion** project that inspired the earlier approach in `attic/`.

## Credits

Built by NK8O (station 5H3DX) with Claude (Anthropic).
"Elecraft", "K3", and "RemoteRig" are trademarks of their respective owners;
this project is not affiliated with or endorsed by either.
