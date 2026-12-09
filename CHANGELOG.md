# Changelog

All notable changes to k3panel. Versions follow [SemVer](https://semver.org/):
MAJOR.MINOR.PATCH. The running version is shown in the window title and on the
Server tab, and is the single source in `k3panel.py` (`__version__`) that the
build scripts read.

## [0.9.3] - 2026-12-09

Changed
- Default starting port is now **13000** (the RemoteRig default) instead of 45025.
  Only affects a fresh install — a saved port or profile is unchanged.

## [0.9.2] - 2026-12-09

Changed
- The "Open CW window" button is now a compact "CW window" button in the
  Mode/Band/Filter group, in line with the VFO B mode and bandwidth — the
  separate CW group is gone, shortening the window.
- The CW window opens automatically when VFO A (the usual transmit VFO) is set to
  CW. (It doesn't steal focus, and still opens manually from the button.)

Fixed
- Icon loading falls back to `assets/` in a dev run, so a root copy of
  `k3panel.png` isn't required (the frozen build already bundles it).

## [0.9.1] - 2026-12-09

Added
- Serial / COM port bridge — the Windows path to a virtual COM port. The app
  can now open named serial ports (pyserial) and bridge CAT on them. On Windows,
  install com0com, make a pair (e.g. COM10↔COM11), put COM11 in "Serial / COM
  ports" and point WSJT-X at COM10. (The auto-created virtual serial ports use
  Unix PTYs and are macOS/Linux only — now labelled as such.)

## [0.9.0] - 2026-12-09

Added
- The CAT bridge's TCP listener can bind to all interfaces (`0.0.0.0`) instead of
  just localhost, so a program on another computer — over the LAN or Tailscale —
  can use the radio. New "TCP reachable from" selector; when bound to all
  interfaces the Endpoints box lists the reachable IP:port addresses (Tailscale
  100.x first). Unauthenticated, so intended for a trusted network such as
  Tailscale.

## [0.8.5] - 2026-12-09

Fixed
- CW VOX/PTT now drives the K3's own VOX (`VX`), which is what the K3/0's VOX
  button does. CW + VOX sends `VX1;` (hit-the-key transmit — keying makes RF);
  CW + PTT sends `VX0;` (keying gives only sidetone/ALC) and enables the PTT
  button so holding it is what puts RF out. Voice VOX stays local (software VOX),
  so the radio's VOX is left off except for CW+VOX.

## [0.8.4] - 2026-12-09

Fixed
- CW could be left transmitting on a VOX→PTT switch or mode change: the PTT
  tracking flag could desync from the radio so a drop didn't always send `RX;`.
  Dropping transmit now forces `RX;`. The VOX voice-mode gate reads the live
  displayed mode, so the mic can never key in CW under any timing.

## [0.8.3] - 2026-12-09

Fixed
- Mode changes made in the app update the VOX/PTT keying class immediately rather
  than after the delayed re-query, so the wrong mode's keying rules no longer
  apply for a moment (mic keying in CW, VOX not opening in SSB, greyed PTT).

## [0.8.2] - 2026-12-09

Fixed
- The Vail adapter's sidetone pitch follows the radio (a CW-pitch change is
  pushed to the keyer over MIDI).
- The computer mic can no longer key the radio in CW; software VOX acts only in
  voice modes.

Changed
- VOX/PTT reworked: lives only on the Radio tab and is remembered per mode. VOX
  and manual PTT can't run together or stick on. Removed the Audio-tab per-mode
  VOX checkboxes (threshold/hang sliders stay).

## [0.8.1] - 2026-12-09

Changed
- SSNR gentler and more graduated: the 1–20 level now sets both the
  over-subtraction factor and the spectral floor (low levels preserve signal,
  esp. low voice frequencies on SSB). Added light gain smoothing to cut musical
  noise. Default level 4.

## [0.8.0] - 2026-12-08

Added
- Connection profiles on the Server tab: an editable pull-down of saved radio
  connections (IP, port, SIP password). The last-used profile is remembered, and
  an existing connection is migrated into a "Default" profile.

## [0.7.2] - 2026-12-08

Fixed
- SSNR calibration returned to a stale frequency (signal lost). It now uses the
  live displayed VFO A value, so it returns exactly where you were.

## [0.7.1] - 2026-12-08

Changed
- Reverted the compact layout to relaxed spacing. Noise group reordered (SSNR
  left, NB right); Level and QSY Offset are pull-downs; CW speed is every integer
  WPM (10–50). Window position/size persistence kept.

## [0.7.0] - 2026-12-08

Added
- Radio noise blanker (NB) toggle, and spectral NR moved to a compact Noise group
  on the main tab (applies in all modes). SSNR strength is a 1–20 level; QSY
  calibration offset is set in Hz (odd offsets to dodge signals).
- Window size and position are remembered; first run opens upper-left with the CW
  window beside it, and the CW window reopens if it was open at exit.

## [0.6.0] - 2026-12-08

Added
- Spectral-subtraction noise reduction on the received audio: a streaming
  overlap-add STFT that subtracts a measured noise spectrum, with a **Calibrate
  (QSY for noise)** button that briefly shifts off frequency, samples the band
  noise, and returns.

## [0.5.3] - 2026-12-08

Fixed
- Vail keyer speed follows the WPM control live (MIDI CC1), not only at open.

## [0.5.2] - 2026-12-08

Added
- MIDI / Vail keyer input (`vailkeyer.py`): forwards key edges to the radio over
  channel 05 and configures a Vail adapter (mode, speed, pitch, paddle swap, and
  the Vail-Audio sidetone level). Keying-device controls on the CW window's
  Settings tab. Adds `python-rtmidi`.

## [0.5.1] - 2026-12-08

Added
- Remote keying, milestone 1: `rrclink.cw_key()` sends the real RemoteRig
  channel-05 keying format, recovered from a captured session
  (`[0x05][uint32 LE ms][key][wpm][dit_ms][seq]`). A **Test Key (send PARIS)**
  button verifies the path end to end.

## [0.5.0] - 2026-12-07

Added
- Antenna select button (ANT 1 / ANT 2) via the `AN` command, read on connect and
  saved; correctable by right-click like the ATU button.
- Application icon (K3 + antenna) bundled as `.icns` / `.ico` / `.png`, set at
  runtime and embedded in all three installers.
- CI: `timeout-minutes` on the build jobs.

## [0.4.5] - 2026-12-07

Changed
- CW macro editing moved to an inline Edit tab (modelled on K4-Companion),
  removing the modal dialog entirely — which fixes the macro-window lockup on
  macOS that the earlier deferral couldn't.

## [0.4.4] - 2026-12-07

Fixed
- CW macro window locked up after editing a macro (a modal opened from a button
  handler left the button stuck with a mouse grab). Deferred the dialog.

## [0.4.3] - 2026-12-07

Fixed
- CW keying follows the KY spec: 24-char buffer, `KYW` continuation for longer
  text (no dropped characters), and sends run off the GUI thread.

## [0.4.2] - 2026-12-07

Fixed
- CW macro buttons could grey out and hang. Root cause was DNS: `self.host` was
  re-resolved on every `sendto()`, so a macro's burst of edges stalled the GUI.
  The host is now resolved to a numeric IP once at connect.

## [0.4.1] - 2026-12-07

Fixed
- CW sending is self-contained in the panel (`KY <text>;`), fixing the macro
  button hang. PTT/VOX button coloured (green VOX / gold PTT).

## [0.4.0] - 2026-12-07

Added
- CW macros pop-out window (modelled on K4-Companion): macro buttons with tag
  expansion, Call/RST/Nr fields, type-ahead, prosigns, a variable rows×columns
  grid, a Settings tab (sidetone, QSK, keyer speed, APF), and WPM control.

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
