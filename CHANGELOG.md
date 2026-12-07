# Changelog

All notable changes to k3panel. Versions follow [SemVer](https://semver.org/):
MAJOR.MINOR.PATCH. The running version is shown in the window title and on the
Server tab, and is the single source in `k3panel.py` (`__version__`) that the
build scripts read.

## [0.5.0] - 2026-12-07

Added
- Antenna select button (ANT 1 / ANT 2) on the Radio tab, next to the ATU
  button. Toggles the K3 antenna via the `AN` command, reads the real state back
  on connect (`AN;` added to the startup queries), reflects any front-panel
  change, and saves the selection across restarts. Like the ATU button, it is
  correctable: right-click to set the shown state without sending a command.
- Application icon (prominent **K3** with an antenna and radio waves), bundled as
  `.icns` (macOS), `.ico` (Windows) and `.png` (Linux / dock / tray). The icon is
  set at runtime for the window and dock/tray and embedded in all three installer
  builds. Source `assets/k3panel.svg` plus rendered sizes live in `assets/`.

Changed
- CI: added `timeout-minutes` to the linux/macos/windows build jobs so a hung
  runner fails fast instead of burning the default 6-hour budget.

## [0.4.5] - 2026-12-07

Changed
- Macro editing moved to its own **Edit** tab (CW / Edit / Settings), modelled on
  K4-Companion. Each macro is a plain inline Label + CW-text field that saves as
  you leave it. This removes the modal edit dialog entirely — the deferral in
  0.4.4 was not enough, because any modal opened from a button context still left
  buttons greyed/locked on macOS. With no modal anywhere, the lockup cannot
  happen. Right-clicking a macro button jumps to the Edit tab and focuses that
  macro; the main-tab "Edit" checkbox is gone.

## [0.4.4] - 2026-12-07

Fixed
- CW macro window locked up after editing a macro. The edit dialog was opened
  synchronously from inside the button's own click / right-click handler, so the
  button never received its mouse-release: on macOS it stayed stuck in the
  "pressed" (greyed) state and kept an implicit mouse grab, which froze the
  window to further clicks. The edit dialog is now opened on the next event-loop
  tick (QTimer.singleShot(0, ...)) so the button releases cleanly first. The
  edit handler is also re-entrancy-guarded and disposes the dialog afterwards.

## [0.4.3] - 2026-12-07

Fixed
- CW keying now follows the KY command spec exactly. The buffer is 24 characters
  (not 20), and the old format sent a stray trailing space (`KY text ;`). Text
  longer than one buffer was split into 20-char pieces and the two `KY` commands
  raced, dropping characters from the start and end of the message (e.g.
  "testing 5h3dx testing" came through truncated at both ends).
  - Text up to 24 chars is now sent as a single `KY text;` (one blank, no
    trailing space).
  - Longer text is split on word boundaries into <=24-char pieces, each sent as
    `KYW<piece>;`. The `W` (wait) form makes the K3 finish sending each piece
    before it processes the next, so nothing is dropped.
- CW sends now run on a short daemon thread, so pressing a macro (or editing one
  and pressing it again) can never stall the GUI even on a slow remote link.

## [0.4.2] - 2026-12-07

Fixed
- CW macro buttons could still grey out and hang, sending nothing — root cause
  was DNS, not the CW path. `self.host` kept the typed hostname and every
  `sendto()` re-resolved it; a macro expands to several KY chunks, so a burst
  fired several back-to-back `getaddrinfo` lookups on the GUI thread. Over a
  hostname / Tailscale name that stalls the whole window (a single short command
  is one cached lookup, so it slips through — which is why isolated commands
  "worked" while macros froze). The host is now resolved to a numeric IP once at
  connect time, so no `sendto()` ever touches DNS again.

## [0.4.1] - 2026-12-07

Fixed
- CW macro buttons still hung: CW sending moved out of rrclink and into the panel.
  send_cw now sends 'KY <text> ;' (NK8O's proven format) in <=20-char chunks via
  the normal command path — no sleeps, never blocks the GUI, and self-contained in
  k3panel.py (no rrclink update needed).
- PTT/VOX button on the Radio tab is now colored — green for VOX, gold for PTT —
  and the Audio-tab per-mode keying checkboxes update it responsively.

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
