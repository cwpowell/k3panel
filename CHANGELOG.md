# Changelog

All notable changes to k3panel. Versions follow [SemVer](https://semver.org/):
MAJOR.MINOR.PATCH. The running version is shown in the window title and on the
Server tab, and is the single source in `k3panel.py` (`__version__`) that the
build scripts read.

## [0.4.0] - 2026-12-07

Fixed
- CW macro buttons froze (gray, no release) and sent nothing: send_cw_text paced
  long messages with time.sleep on the GUI thread. The pacing now runs in a
  background thread, so the UI never blocks.

Added / Changed
- CW window reorganized into tabs. **CW tab:** macro grid, Call/RST/Nr, type-ahead,
  keyer-speed pull-down (persists; default 26 WPM), APF (AP) toggle, Stop.
  **Settings tab:** sidetone level (ML), QSK full/semi toggle (SWH10), macro grid
  size (rows x columns), and a placeholder for keying-device selection.
- Prosign tags in macros: <KN> <AR> <BT> <AS> <SK> <VE> -> the K3 KY characters
  ( + = % * ! (so the keyer sends the prosign).
- Variable macro grid: choose rows and columns (1-8 each); macros are preserved.
- Keyer speed persists and is restored to the radio on connect (default 26 WPM).
- Main window CW section is now just an "Open CW window…" button (WPM slider and
  text entry moved into the CW window).
- Stop sends "KY @;" (the K3/K4 end-of-message character).

Notes
- CW pitch is read-only on the K3 (no CAT set command exists); it is set by the
  K3/0 knob via the panel channel, which this software replaces — remote pitch
  would require panel-protocol emulation.
- QSK delay has no K3 CAT command; set it at the radio.
- Keying-device (MIDI/Vail/serial) input is planned for a later version.

## [0.3.0] - 2026-12-07

Added
- CW macros pop-out window (CW tab → "Macros…"), modeled on K4-Companion's CW
  window: a grid of 12 editable macro buttons, Call/RST/Nr fields, type-ahead
  entry, per-window WPM (KS), and a Stop button. Macro text supports the tags
  <MYCALL> <CALL> <RST> <CNTR> <INCR> <DECR> <CLRLOG>, expanded at send time.
  Macros, station call and serial number persist; sending uses the K3 keyer (KY).
  Right-click a button (or tick Edit) to change its label/text.

## [0.2.3] - 2026-12-07

Changed
- Power meter now shows estimated watts instead of raw bars. The K3's 0-12
  bargraph is too coarse to distinguish e.g. 5 W from 50 W, so it is scaled
  against the set power (PC): full-scale 12 W when PC<=10, else 120 W, with
  watts ~= bars/12 x full-scale. Reads "PWR ~N W". Accurate when the radio
  reaches the set power (carrier/CW); in DATA it follows drive like the real
  output, so it reflects the set power only when drive is sufficient.

## [0.2.2] - 2026-12-07

Fixed
- Power meter stuck at one value (e.g. 5/12) regardless of the PC setting on a
  long-haul remote link: metering flipped TM0↔TM1 every 250 ms, so a slow BG
  reply could be routed to the wrong meter and power/ALC swapped. Metering now
  dwells on one meter for several ticks and ignores BG for a settle window after
  each TM switch, so power and ALC can't cross over. (TM0=RF/power, TM1=ALC
  confirmed against the reference.)

## [0.2.1] - 2026-12-06

Fixed
- SWR spurious reading at key-up/key-down persisted with the power gate alone
  (power is already registering during the ramp). Now also rejected by a short
  settle window after key-up and by discarding the near-max artifact value
  (≥15:1), while genuine high-but-real SWR (e.g. 4.5:1) still displays.

## [0.2.0] - 2026-12-06

Added
- **CAT bridge** (`catbridge.py` + Bridge tab): share the K3's CAT with WSJT-X,
  FreeDV and logging software over virtual serial ports (and optional TCP).
- **CAT arbiter**: per-client reply routing — the panel keeps its meters live
  while each external program sees only the replies to its own commands;
  multiple clients can share the radio at once.
- **Software VOX** with mic-level meter, threshold, hang, and software TX gain.
- **Per-mode keying defaults** (CW→VOX, SSB→PTT, configurable on the Audio tab).
- **Audio tab**: input/output device selection, local volume + mute independent
  of the radio AF gain, jitter-buffer and output-latency controls, and a live
  "in use" device readout.
- **Receive tab** (AGC, passband center IS, CW pitch readout, sidetone level) and
  **Transmit tab** (compression, Extended-SSB, mic gain).
- Tabbed UI; round POWER indicator and Connect moved below the tabs.
- Restore the last AF level on connect; many persisted settings.
- Build system: PyInstaller spec + per-OS scripts and a GitHub Actions
  "Build installers" workflow (Linux binary, macOS .dmg, Windows installer).

Fixed
- Receive-audio dropouts: a lost/late RTP frame now conceals one 20 ms frame
  instead of stalling the whole jitter buffer; smoother 8k→48k upsampling.
- SWR now ignores the bogus high reading at TX key-up/key-down (reads only with
  real forward power).
- Power/ALC meters labelled as the K3 bargraph scale (PWR 0/12, ALC 0/7) — the
  K3 reports no watts value over CAT.
- Transport: BG replies reach the panel; CAT reply stream is buffered across UDP
  packet boundaries; arbiter handles K2/K3 queries and prunes stale entries.
- ATU in/out state persists across restarts.

## [0.1.0] - 2026-12-05

- Initial release: purpose-built K3 control panel over RemoteRig (rrclink.py
  transport), dual VFO with click-a-digit tuning, mode/band/filter, RIT/XIT,
  split, S/PWR/ALC/SWR metering, AF/RF gain, PTT/TUNE, CW text, receive/transmit
  audio. Licensed GPL-3.
