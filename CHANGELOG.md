# Changelog

All notable changes to k3panel. Releases are numbered MAJOR.MINOR (1.0, 1.1, …),
with a .PATCH added only for a bug-fix on a release (1.0.1) and an `rcN` suffix for
release candidates tested on the dev branch (1.1rc0). The running version is shown
in the window title and on the Server tab, and is the single source in `k3panel.py`
(`__version__`) that the build scripts read.

## [1.15] - 2027-01-01

Changed
- **Volume on a knob is now the volume on this computer**: Vol on the Radio tab and Volume on the Audio tab, 2 dB a
  click. It used to turn the K3's AF gain, which distorts through the RemoteRig above about 50%.
- The Knobs tab shows which ShuttleXpress button is chosen. A new choice in its list counts at once.
- Each knob has its own status there, and it says "in use by another program" when that is why it can't be opened.

Fixed
- The ShuttleXpress's ring moved CW speed, bandwidth and volume far too fast. They now go one step at a time, more often
  the further the ring is turned. Tuning is as before.
- Unplugging the ShuttleXpress with the ring turned left the panel tuning by itself.

## [1.14] - 2027-01-01

Changed
- Call signs are in capitals as you type them.
- **QLog looks a call up when you leave the Call box**: name, QTH and earlier QSOs. The call now goes to
  the logging program right away, not only with the finished QSO. Without a grid, QLog looks it up only for
  a program with WRITELOG in its id, so that is added to ours (a switch in the logging setup).

Fixed
- **A band change from a TCI program could leave the K3 in the wrong mode.** The K3 brings back the
  mode last used on the new band. A program that was in DATA and asked for DATA again right after
  the change was not obeyed, because the panel still had the old mode on record and saw nothing to
  do. The mode is now sent whenever it is asked for during a band change, and once more when the K3
  has settled. CW and DATA also outlast a band change when the program asks for no mode; voice still
  goes to the sideband the band remembers.
- **The signal report went back to 599 after a QSO was logged, or after `<CLRLOG>`, even on phone.**
  It now goes to 59 on SSB, AM and FM, and a report left blank is logged and sent the same way.
- **An SSB contact is logged with its sideband**, USB or LSB, as the ADIF submode. Switch "Say USB or LSB there" off in the
  logging setup for CQRLOG, which would take it for the mode.

## [1.12] - 2026-12-31

Fixed
- **A band change from a TCI program left the panel on the old band.** The K3 changes band when it
  gets a frequency there, and brings back the mode and filter last used on it, but doesn't report
  any of that. The panel now asks for the band, mode and filter after such a change, so the Band
  box follows and the program can put its own mode and bandwidth back.

Changed
- **`tcibridge.py` is now `k3tci.py`.** FT-991A Companion had a file of the same name, and with both
  programs copied into one folder, one overwrote the other and TCI wouldn't start. If you run
  k3panel from copied files, copy `k3tci.py` and delete the old `tcibridge.py`.

## [1.11] - 2026-12-30

Fixed
- **Distortion on loud signals and at higher volume in local playback.** A strong signal, or
  advancing the volume past unity, hard-clipped the audio. A soft limiter now compresses peaks
  gracefully instead, the way the RemoteRig box's analog output does, so boosting stays clean.
  (Audio that arrives already clipped from the radio -- e.g. the radio's AF gain set too high into
  the RemoteRig encoder -- still can't be recovered downstream: keep AF just below where it
  distorts, and use Volume to set listening level.)

Changed
- **Local playback Volume is now a 0-10 control, 2 dB per step** (0 = off, 5 = unity, 10 = +10 dB),
  with a dB readout and tick marks, replacing the old 0-150% linear slider. Equal slider movement
  now gives an equal change in loudness, and the useful range is far easier to set precisely.
  Digital volume scales signal and noise together, so it sets listening level, not signal-to-noise
  -- the radio's AF gain is the lever for a genuinely louder, cleaner signal.

Added
- **Volume is mirrored on the Radio tab, above AF/RF,** so the radio's AF gain and the local
  playback volume sit together where you operate. Tooltips spell out the difference: AF sets the
  *remote radio's* gain into the RemoteRig encoder (too high clips the stream at the source), while
  Volume affects only *local* playback and never touches the radio.

## [1.10] - 2026-12-29

Added
- **Receive bandwidth over TCI** (`rx_filter_band`), in SSB and DATA. A program can ask for the
  K3's bandwidth and its center, and set them: FreeDV sets its own while its modem runs and then
  puts yours back. Programs that don't ask see no difference.

Changed
- **The K3's monitor starts at 0 in SSB, DATA, AM and FM.** Turned up, it sends your own
  transmit audio back over the link, and a program listening to the K3 (FreeDV, for one)
  decodes it as if it were received. It is set to 0 each time you connect or change to
  another kind of mode. The Level (ML) slider still turns it up, for a test, and it then
  stays up until you do either. The CW sidetone level is left alone.

Fixed
- **TCI programs didn't follow when you tuned from the panel.** They kept showing the old
  frequency, and going back to that frequency from the program (FreeDV, WSJT-Z) then did
  nothing. The K3 doesn't report a frequency it was sent by computer, so the panel now notes it.
- **The CW sidetone level could end up on the SSB or DATA monitor.** With a keyer in use and
  "Radio sidetone" unticked, the panel saves the CW level and restores it later, but it did so
  in whatever mode the K3 was in by then. It now waits until the K3 is back in CW.

## [1.9] - 2026-12-27

Added
- **TCI server (Bridge tab).** WSJT-Z, WSJT-X and other programs with a TCI client get CAT,
  PTT, receive audio and transmit audio over one local connection: no BlackHole, Loopback or
  VB-Cable, and no change to the Audio tab. Off by default, on port 40002, and reachable
  only from the same computer. Transmitting stops by itself if the program quits or its audio
  stalls. See `docs/BRIDGE.md`.
- **K3 power and SWR over TCI.** A TCI program can set the K3's RF power and see SWR while
  transmitting. In the K4 build of WSJT-Z, the Pwr slider now sets the K3's watts.

## [1.8.4] - 2026-12-24

Fixed
- **CW sidetone pitch now re-read on every connect.** Reconnecting to a different K3 kept
  the previous rig's cached CAT state, so the sidetone/Vail pitch stayed at the old value
  (e.g. 540 Hz instead of your 600 Hz). Cached state is cleared on disconnect, so each
  connect re-queries the radio (CW pitch included) and the local keyer/Vail sidetone
  retunes to it — no more telnetting a CW; by hand.
- **“Grid square” field** (station identity) is labelled correctly and now preserves your
  mixed-case 6-character Maidenhead locator (e.g. KI73tu, EN34nw) instead of upper-casing it.
- **No more Qt “missing font family ‘Monospace’” startup cost.** The monospace labels now name
  real font families (Menlo / Consolas / DejaVu Sans Mono / Courier New) instead of the generic
  alias, avoiding the ~35 ms font-alias scan Qt logged at launch.

Added
- **Connection-lost watchdog.** If no data arrives from the K3 for 5 s, a 'Connection lost'
  popup appears and the status warns while k3panel keeps trying; if nothing returns within
  10 s it disconnects cleanly (no PS0 attempt — the radio is unreachable). The popup closes
  itself if the link recovers first. Catches remote-site power or satellite outages instead
  of leaving a dead-looking panel.
- **Per-profile logging (station x CW).** Station profiles now also store the logging
  destination (UDP/N3FJP host + ports), so selecting 5H3DX vs NK8O switches host (e.g.
  100.72.31.23 vs 127.0.0.1) and station id automatically. The ADIF log file is kept per
  station AND per CW macro profile, so each station/CW combination writes its own log.
  Selecting a station also restores the CW macro profile last used with it.

## [1.8.3] - 2026-12-24

Added
- **CW macro profiles.** The CW window has a named-profile selector (Save / Del): each
  profile stores its own macros, F-key assignments and grid size (rows × columns), so you
  can switch setups on the fly — e.g. “Working DX”, “Running DX”, “Contest” — with one row of
  macros in one and two in another. Edits auto-save to the active profile.
- **UTC clock in the CW window** (top-right), for judging the age of DX-cluster / dxsummit spots.
- **Station profiles carry your identity.** Server-tab connection profiles now also store
  callsign, location and grid square. Selecting a profile sets your operating identity (and
  the CW window's My Call); logged QSOs record the active profile's callsign and grid
  (STATION_CALLSIGN / MY_GRIDSQUARE), while the log destination stays the same — so NK8O at
  three locations (and 5H3DX) each log correctly.

## [1.8.2] - 2026-12-23

Fixed
- **Linux one-file binary could still segfault on newer distros (e.g. Mint 22.3).**
  Separate from the 1.8.1 accessibility fix: the PyInstaller binary bundles its own
  older GLib, and loading the host's system GIO/gvfs modules into it crashed with an
  undefined `g_task_set_static_name`. The frozen build now points `GIO_MODULE_DIR` at
  an empty dir so those system modules are skipped; running from source is unaffected
  (it uses the matched system GLib). Running from source remains the most robust option
  on Linux — see the README.

Added
- **Knobs tab.** USB-knob setup moved off the Radio tab into its own tab, with the
  Griffin PowerMate and Contour ShuttleXpress enabled and configured separately.
  Each of the ShuttleXpress's five buttons has a drop-down (VFO A, VFO B, CW speed,
  RIT, XIT, bandwidth, radio volume); pressing a button selects what the jog wheel
  and spring ring then adjust.

Changed
- **RST fields follow the mode.** The CW window's RST sent/received default to 599 in
  CW/data and 59 in phone (SSB/AM/FM), updating when the mode changes (a hand-typed
  report is left alone). The macros are handy for logging phone QSOs too.
- **Band change refreshes the display reliably.** After a band/mode change the VFOs
  are re-queried twice (and BN read back) so a dropped reply on the remote link no
  longer leaves the frequency/band readout showing the previous band.
- **release.sh date-stamps the CHANGELOG** heading ("… - Unreleased" → the release date)
  so released versions self-date.

## [1.8.1] - 2026-12-23

Fixed
- **Crash on text entry on some Linux desktops (e.g. Linux Mint 22.3).** Clicking into a
  field (the Server-tab IP box, a CW macro box) and typing segfaulted the app, preceded
  by an `atk-bridge ... unknown signature` warning. The cause is the desktop AT-SPI
  accessibility bridge, not k3panel. On Linux the app now sets `NO_AT_BRIDGE=1` /
  `QT_ACCESSIBILITY=0` (plus input-method isolation) at startup via `setdefault`, so it
  works out of the box while still letting a user override any of these from the
  environment. No effect on macOS or Windows.

## [1.8] - 2026-12-22

Changed
- **Macros can key over channel 05 (the paddle's path) for reliability.** On a remote
  link the K3's `KY` command is fire-and-forget UDP, so a short macro that is a single
  packet silently vanishes if that packet is lost — which is why CQ (long, several
  packets) worked while a short TU often didn't. A new **Macro keying** selector (CW
  settings) defaults to **Direct (channel 05)**, sending macros as real key edges like
  the paddle and Test Key — loss-tolerant, with even PARIS timing. **Radio keyer (KY)**
  keeps the old behavior. Stop aborts either path.
- **Output latency is now an adjustable spinbox (40–600 ms)** instead of a Low/High
  preset, so it can be set larger than the jitter buffer. A deeper output buffer rides
  out GUI stalls and network bursts without crackle, at the cost of more delay. (Note:
  crackle is underruns, which latency fixes; distortion on strong signals is clipping,
  which it does not — lower the AF level for that.)
- **VFO digit select zeroes the lower digits.** Underlining a digit on the frequency
  readout now zeroes every digit below it and retunes to that round value, matching how
  the Elecraft radios behave (select the kHz digit → sub-kHz digits go to 000).

Fixed
- **Elongated final element on every keyer (paddle, Vail, HaliKey, macros).** The RRC
  reproduces each edge's length from the next edge's arrival, so a final key-up with
  nothing after it left the last key-down hanging until the box's ~2 s stuck-key timeout
  (the long dah at the end of "X" in 5H3DX, heard on the paddle too). rrclink now sends a
  couple of trailing key-ups after any key-up so the radio-end box commits it and
  releases the key immediately; a key-down cancels the pending flush, so normal keying is
  unaffected.
- **Direct (channel 05) macro keying keys the radio and its sidetone.** Edges are
  delivered in real time on a PARIS timing grid (key down, hold the element, key up),
  exactly like the Test Key and paddle, so the radio keys cleanly and its own CW sidetone
  echoes back. The per-edge wait is a precise sleep (busy-spin tail) and the speed hint is
  set before keying, cutting the occasional jitter-induced stutter.
- **CW macro buttons / function keys far more reliable.** The K3 keyer buffer silently
  discards a `KY` sent while it is still full, which is why a macro or function key
  pressed while another was still sounding sometimes did nothing. Keying now holds its
  serialization lock for the time the message takes to play, so a press made during a
  send waits and then keys into an empty buffer instead of being dropped. (Stop still
  aborts instantly.)

## [1.7] - 2026-12-22

Added
- **Pip-installable wheel.** A new `pyproject.toml` builds a pure-Python
  `k3panel-<ver>-py3-none-any.whl` with a `k3panel` launcher entry point. Because it
  carries no compiled code, it has no glibc dependency and installs on any distro —
  the native deps come from PyPI as manylinux wheels. CI now publishes the wheel on
  each release alongside the binaries (`pip install k3panel-*.whl`).

Changed
- **Linux binary built on older glibc.** The PyInstaller Linux job now runs on
  ubuntu-22.04 (glibc 2.35) instead of ubuntu-latest, so the bundled binary runs on
  Linux Mint 22.x and other current distros. (A binary built on too-new a glibc fails
  with `GLIBC_2.xx not found`, since glibc is backward- but not forward-compatible.)

## [1.6] - 2026-12-22

Added
- **Contour ShuttleXpress support.** The Knob feature now also drives a ShuttleXpress
  (Contour vendor HID, read via hidapi on all platforms — no evdev grab needed). The
  **jog wheel** tunes / adjusts RIT / changes WPM like the PowerMate (using the Step
  setting); the **spring-loaded shuttle ring** sweeps the VFO at variable speed (faster
  the further it's pushed, springs back to stop); the **leftmost button** cycles the
  function. Enable it with the same **Knob** checkbox — PowerMate and ShuttleXpress are
  both detected, whichever is plugged in. New `shuttle.py` module and a `shuttle_probe.py`
  to verify the device. (Byte decode and button numbering are from the published driver
  docs and should be confirmed with the probe on first use.)

## [1.5] - 2026-12-20

Changed
- **Contest exchange fields.** The sent-serial field is relabeled **CNT**; a new **NR**
  field captures the other station's serial. Both are limited to 4 digits (max 9999).
  **Tab from Call jumps straight to NR**, skipping the fixed RST fields and CNT, then
  continues through Name/QTH/Comment. When NR is filled, the log records both serials
  (ADIF STX/SRX).
- **`<RST>` sends cut numbers.** `<RST>` now translates the RST for CW — 9→N, 0→T — so
  `599` is sent as `5NN` (the logged value stays `599`).
- **`<CNTR>` sends cut-number serials.** The contest serial is sent as CW cut numbers
  (0→T, 1→A, 9→N; 2–8 stay numeric). Single digits pad to three (`1`→`TTA`, `9`→`TTN`);
  10 and up are sent at natural width (`10`→`AT`, `11`→`AA`, `20`→`2T`, `100`→`ATT`) so
  the receiving station isn't thrown by leading zeros. The logged serial stays the plain
  number.
- **Serial increment is never automatic; action tags apply in a fixed order.** `<INCR>`,
  `<DECR>`, `<LOG>` and `<CLRLOG>` transmit nothing and are now applied *after* the CW is
  sent, in order: **LOG → INCR/DECR → CLRLOG**. So `<LOG>` always records the serial that
  was just sent, and `<INCR>` advances it only for the next QSO — regardless of where the
  tags sit in the macro. The serial changes only if you place `<INCR>`/`<DECR>` yourself,
  so fixed-exchange contests (e.g. CQ WW) simply leave them out.

Fixed
- **Keyer transmit: reverted to the plain `KY ` form.** 1.4rc4 switched CW keying to the
  `KYW` (wait) form, which tells the K3 to hold back all host replies until the message
  finishes — that suppressed the continuous `TQ` transmit-state polls (so the VFO only
  flashed TX for a moment) and misbehaved on-air. Keying now uses the plain blank form
  (`KY text;`), the one that reliably produced RBN spots. Long messages are still split
  into ≤24-char pieces, but the buffer is now drained with a timed inter-piece wait
  instead of the `W` flag, so nothing is dropped and replies aren't delayed. The
  serialized-burst lock from 1.4rc4 is kept.

## [1.4] - 2026-12-20

Added
- **QSO logging from the CW macro window.** A new **Log** button logs the current
  contact: it sends the standard WSJT-X UDP messages ("QSO Logged" type 5 and
  "Logged ADIF" type 12) to your logging program, and appends the QSO to a local
  ADIF file as a backup. Date, time (UTC), frequency, band and mode are filled in
  from the radio automatically; you just enter the call and RSTs. Optional
  **Name / QTH / Comment** fields on a second row support a "friendly" ragchew log
  (blank fields are omitted). A **Log…** button sets the UDP host/port (default
  127.0.0.1:2237), station id, and the ADIF file path (default ~/k3panel_log.adi);
  either destination can be turned off. New module `wsjtxlog.py` (standard library
  only). Verified against the WSJT-X wire format by byte-level round-trip.
- **N1MM+ / JTAlert compatibility (WSJT-X presence).** While UDP logging is enabled,
  k3panel now periodically sends WSJT-X **Heartbeat** and **Status** messages so that
  JTAlert and N1MM+ recognize it as a live instance and will accept the logged QSO —
  previously those programs ignored a QSO from an instance they'd never "seen." This
  also fixes the DXKeeper-via-JTAlert path. CQRLOG (which listens directly) worked
  already.
- **Direct logging to N3FJP.** A second, independent target in the Log… dialog sends
  the QSO to N3FJP's own TCP API (`<CMD><ADDADIFRECORD>…`, default port 1100 — enable
  the API in N3FJP under Settings → API). No JTAlert needed.
- **`<LOG>` macro tag.** Put `<LOG>` in any macro to log the QSO as part of sending it —
  e.g. `TU <MYCALL> <LOG>` sends your sign-off and logs the contact in one keystroke, no
  separate button press. It transmits nothing itself and logs after the rest of the macro
  is sent (skipped if you're not connected).
- **Function-key macros (F1–F12).** The Edit tab gains a **Key** column: pick a function
  key for any macro and that key fires it from anywhere in the CW window. Each key maps
  to one macro; the assignment persists and the mapped key shows on the button (e.g.
  `F1·CQ`). Great for fast exchanges without reaching for the mouse.

Changed
- WSJT-X messages now use schema 3 (Qt_5_4), matching current WSJT-X.
- **CW tab decluttered.** The tag/prosign reference line is removed from the CW tab (it
  remains on the Edit tab, which now also lists `<LOG>`). The QSO fields and the type-in
  box are regrouped: **Call row → Name row → text entry**, with the macro buttons below.
  The **Log** button stays at the end of the Call row.
- **CW tab order:** the macro buttons are now at the top, with the three entry lines
  (Call row, Name row, type-in box) below them.

Fixed
- **Macro buttons / function keys occasionally not responding.** Short macros were sent
  with the non-waiting `KY ` form, which the K3 **silently discards when its keyer
  buffer is still busy** — so a macro pressed during an ongoing send (or two in quick
  succession) could do nothing. All CW now goes out in the waiting `KYW` form, which the
  radio queues instead of dropping, and bursts are serialized so two quick presses can't
  interleave. Function keys now use an application-wide shortcut, so they fire whenever
  any k3panel window is active rather than only when the CW window has focus.

## [1.3] - 2026-12-19

Added
- **Griffin PowerMate USB knob support.** A "Knob" row on the Radio tab enables the
  PowerMate as a control for **tuning, RIT, or CW speed**. Tap the knob to cycle
  Tune → RIT → WPM (or pick it from the dropdown); **press-and-turn** for fine steps
  (1 Hz / 1 WPM). A dedicated **Step** dropdown (1–1000 Hz, default 10) sets the per-
  detent size for Tune and RIT, independent of the frequency display's underlined
  digit; WPM is always 1/detent. The reader runs in a background thread and keeps
  retrying, so the knob can be plugged in after launch; if the backend or device is
  absent, k3panel is unaffected.
- **Cross-platform knob backends.** hidapi on Windows/macOS; **python-evdev on Linux**,
  where the kernel's own `powermate` driver claims the device and exposes it as an
  input-event device (REL_DIAL + BTN_0) that hidapi can't open. Linux needs
  `pip install evdev` and read access to the event device (udev rule
  `SUBSYSTEM=="input", ATTRS{idVendor}=="077d", TAG+="uaccess"`). New module
  `powermate.py` plus a standalone `powermate_probe.py` to verify the device.

## [1.2] - 2026-12-19

This release eliminates the transmit "hash"/clicking, adds station-safety and
convenience features, and makes RIT usable. (Developed across 1.2rc0–rc8.)

Added
- **Meter "Off" selection.** The meter-source dropdown gains an *Off* position that
  stops the heavy TX/RX meter polling (BG/SM/SW); each poll reply is Python work that
  holds the GIL and can briefly stall the audio callback (heard as a tick on each
  meter change). Off keeps only the tiny TX/RX query (TQ) so the VFO still lights up
  when transmitting, for the cleanest audio. The choice is persisted.
- **"Power off on disconnect" option (default on).** k3panel sends PS0 to power the
  K3 down on every disconnect and on quit, waiting ~0.6 s so the command reaches the
  radio before the link closes. This grounds the antenna through the K3's power relay
  when you're not operating — protection against static/nearby lightning. The radio
  powers back on at reconnect. (Resync never powers the radio down.)
- **Auto-start the CAT bridge on connect (default on).** Once the link is up and
  settled (~1.5 s) the bridge starts on its own, so a logging/digital program can
  reach the radio without opening the Bridge tab each time.
- **Stable virtual serial-port names.** The bridge creates a fixed symlink per virtual
  port under `~/.k3panel/` (`cat0`, `cat1`, …) pointing at the OS-assigned
  `/dev/ttysNNN`, so the path you point a program at never changes between runs. The
  symlinks are removed when the bridge stops.

Changed
- **Receive audio runs on its own thread.** The RRC link previously handled SIP, RTP
  (audio) and CAT replies on one select loop, so processing a meter reply briefly
  stalled the audio feed — heard as ticks/pops on S-meter changes and as hash during
  transmit. RTP now has a dedicated receive thread that never takes the control lock,
  so CAT polling can no longer disturb the audio.
- **Meters no longer animate.** The PWR and ALC bars peak-hold (instant rise, slow
  decay) and render once per meter poll (~4 Hz) instead of easing on a 20 fps timer,
  so they paint far less often and show a steady reading while keying. The output
  stream also opens with a deeper (~180 ms) buffer by default so a repaint stall can't
  drain it; only explicit "Low" latency keeps the small (tick-prone) buffer.
- **RIT is now actually usable.** The − / + buttons step **10 Hz** per click (was 1 Hz)
  and **auto-repeat when held**; you can also **scroll the mouse wheel** over the
  offset readout. Adjusting the offset **engages RIT automatically** (an RO offset only
  shifts RX when RIT/XIT is on — with it off, bumping did nothing audible, which looked
  like "it wouldn't latch"). The readout highlights when RIT/XIT is engaged with a
  nonzero offset, the status line shows the offset on each change, and toggling RIT/XIT
  reads the state back from the radio.
- **"Mute monitor" renamed to "Radio sidetone"** in CW settings, with an intuitive
  sense: checked = the K3's own sidetone plays; unchecked = muted (ML 0). Default off,
  since the radio's monitor lags on a remote link. Removes the backwards behavior.

Fixed
- **Transmit "hash" / click-pops traced to audio-playback underruns, not RF.** A packet
  capture proved the received audio arrives clean (zero discontinuities on the wire)
  while what k3panel *played* had regular glitches — all during keying, and only with
  the meters on-screen. The meters repainting on the GUI thread were starving the
  Python audio output callback (GIL contention) into underruns. The RX-audio thread,
  peak-held non-animating meters, deeper output buffer, and meter "Off" together
  remove it.
- **Held straight key no longer cuts off at ~2 s.** The box releases a continuous
  key-down after about 2 s with no further edges; k3panel now re-asserts the down-edge
  about every 0.8 s while a key is held (up to a 30 s safety cap), so you can hold for
  tuning and testing. Normal keying is unaffected.

## [1.1] - 2026-12-19

Fixed
- **Garbled on-air CW (regression since v0.9.1 / commit 4ef6526).** Decoding packet
  captures of a real hardware control RRC revealed the true channel-05 keying format:
  `[0x05][u32 LE ms][key][KEY_DELAY ms][dit ms][seq u16][8×0x00]` (18 bytes). The byte
  after the key bit is the radio-end **keying jitter-buffer depth in milliseconds** —
  the control RRC's "Key delay" — sent literally (15/30/100 → 0x0f/0x1e/0x64). The
  regression had put `wpm` in that byte, so the buffer depth was tied to speed and
  far too small, which garbled CW on any network jitter (the sending-side logs looked
  textbook because the box reproduces from these bytes, not from what we log). The
  packet is now built in the exact RRC format with a correct dit, a 16-bit sequence,
  and the proper padding. (v0.5.0 keyed cleanly only because it happened to hardcode
  Key delay = 15, which sufficed on a good link.)

Added
- **"Key delay (ms)" control** (CW window) — the software equivalent of the control
  RRC's Key delay: sets the radio-end keying jitter buffer sent in every keying
  packet. Higher = cleaner CW on a jittery/high-latency link at the cost of a little
  delay before the radio keys; default 100 ms, persisted, applied live to paddle,
  Vail and Test Key. Raise it if CW garbles, lower it for snappier keying on a good
  connection.

Added
- **Rescan audio devices while running.** A "Rescan" button on the Audio tab
  re-detects audio devices added after startup (e.g. headphones plugged in later),
  without restarting the app. It re-initializes PortAudio, refreshes the device
  dropdowns keeping the current selection by name, and restores the radio audio and
  keyer sidetone. (MIDI ports already rescan live via the ↻ button next to the MIDI
  port list, so a keyer device swapped in later needs no restart either.)

Changed
- **Clearer "Mute monitor" tooltip** — it mutes the K3's own internal sidetone (its
  CW monitor sent back over the link, via ML=0), with a note that it has no effect
  if that monitor isn't carried back to you.

Added
- **Local sidetone for the plain Vail Adapter.** The non-audio Vail Adapter keys
  over MIDI (it runs its own iambic and sends one note per element) but has no
  audio out, only a piezo. It now gets the same local, low-latency computer
  sidetone as HaliKey, following the Sidetone Monitor slider (0 = off), so you can
  monitor your sending without the piezo. The adapter still keys itself and handles
  speed and pitch over MIDI exactly as before.
- **"Computer sidetone" option for the Vail Audio Adapter.** A checkbox lets the
  Vail Audio adapter use the computer-generated sidetone instead of its own internal
  one — routed to your selected output and following the Sidetone slider, same as
  HaliKey. When enabled, the adapter's internal tone is muted (CC64 = 0) so you never
  hear both. Unchecked (the default) keeps the adapter's hardware sidetone exactly as
  before.

## [1.0] - 2026-12-17

First stable release. Consolidates the 1.0.0rc0–rc12 work: HaliKey MIDI iambic
keying with a dedicated keyer thread and timestamp-exact element spacing; a
sample-accurate, even local sidetone with a perceptual level taper; smooth PWR/ALC
meters; ad-hoc code-signing in CI; per-mode default + remembered bandwidths (CW
450 / SSB 2800 / DATA 4000 Hz); per-mode passband center (CW→pitch, SSB/DATA→1500);
bandwidth carried across A<>B swap; and audio devices persisted by name. See the
release-candidate entries below for the detailed history.

## [1.0.0rc12] - 2026-12-17

Changed
- **Per-mode default bandwidths updated and now remembered.** Defaults are CW
  450 Hz, SSB 2800 Hz, DATA 4000 Hz. The last bandwidth used in a mode is now
  remembered (persisted) and restored when you return to that mode; the default
  applies only the first time.
- **Per-mode passband center (IS).** On a mode change the center returns to its
  canonical value: the CW sidetone pitch for CW, 1500 Hz for SSB and DATA (AM/FM
  left alone).
- **A<>B swap now carries bandwidth.** Swapping (and A→B / B→A copy) moves each
  VFO's actual bandwidth with its mode. The bandwidth (and center) for VFO A are
  applied only once the radio confirms the mode change, so the K3's own per-mode
  filter recall and the mode re-assert retries can no longer clobber them.
- **Sidetone Monitor level is now a perceptual (≈log) taper** over ~40 dB, so the
  slider rises evenly to the ear and a mid setting is comfortable rather than near
  full. (A linear amplitude slider made the HaliKey monitor jump to very loud.)
- **Audio devices persist by name.** The selected input/output devices are saved
  and matched by name on startup, so the same physical devices are reselected even
  when the system reorders device indices between runs.

Removed
- **The keying data capture ("Log keying (debug)") and `analyze_keying.py`.** The
  keyer timing is confirmed textbook, so the diagnostic capture is gone.

## [1.0.0rc11] - 2026-12-17

Changed
- **Even local sidetone timing.** The sidetone element spacing could sound
  slightly uneven even though the radio keying was textbook, because the keyer
  flipped the tone on/off whenever its thread woke and the audio callback then
  snapped that edge to the next buffer block (up to one block of jitter). Each
  sidetone edge now carries the keyer's exact intended time -- the same stamp the
  radio edges use -- and the audio callback renders it at the precise sample,
  anchored to the sound card's own (rock-steady) frame clock, with a small fixed
  look-ahead so no edge is ever forced to a block boundary. Headless simulation
  with deliberately jittered key() timing shows the gap spacing now has zero
  variance (as even as the radio keying); a ~4 ms click-free attack/decay is kept.
  The stream also now asks PortAudio for low latency (smaller blocks). This is a
  local-audio change only; the keyed output to the radio is unchanged.

## [1.0.0rc10] - 2026-12-17

Added
- **Keying trace now captures the keyed output of ANY device, for comparison.**
  "Log keying" previously only traced the HaliKey software keyer. The key edges
  sent to the radio are now logged at one common point, so a Vail/W7DA adapter
  (which keys itself in hardware) is captured the same way -- letting you compare
  its element lengths and spacing against the HaliKey's. Each capture is written
  to a per-device file (e.g. `~/k3panel-keying-Vail-Adapter.log`,
  `~/k3panel-keying-HaliKey.log`). For the HaliKey the raw paddle events are also
  logged, so input and output appear together.
- **`analyze_keying.py`** -- a small standalone tool that reads a keying log and
  reports dit/dah mark lengths, inter-element gap, the dah:dit and gap:dit ratios,
  and effective WPM (with the spread, so you can see how even each keyer is). Run
  it on a Vail log and a HaliKey log and compare the numbers directly.

## [1.0.0rc9] - 2026-12-17

Added
- **Weight control** (CW window -> Keying device). The keyer trace confirmed the
  timing is now exactly standard (at 27 WPM: 44.4 ms dit, 133.3 ms dah, 44.4 ms
  spaces -- textbook 3:1 / 1:1). "Feels heavy/long" versus the earlier builds is
  because those ran ~5 WPM fast; true 27 is simply slower. Weight lets you shape
  the mark/space balance to taste without changing WPM: below 1.00 lightens the
  marks and opens the spaces, above 1.00 fattens the marks and tightens the
  spaces (1.00 = standard).

Changed
- **The connect-time AF-gain nudge happens later and is more pronounced.** It was
  firing 0.6 s after connect -- before the RRC/K3 audio was actually streaming, so
  it did nothing. It now fires at 2 s and again at 3.5 s, with a larger move, so
  receive audio comes up on its own.

Notes
- If the overall speed now feels slower than you're used to, that's the corrected
  calibration -- set a WPM a few higher (you were likely running your other apps
  faster than 27). K4Companion/FT-991a at the same WPM and weight produce the same
  spacing k3panel does now.

## [1.0.0rc8] - 2026-12-17

Fixed
- **Keying ran ~3-5 WPM fast** (27 sounded like ~32). The keyer used a
  1000/wpm unit; it now uses standard PARIS 1200/wpm, so the set speed is the
  true speed. The keying packet's dit-ms field matches.
- **Uneven rhythm (marks longer than gaps) and the slight speed wander.** The
  key-up was sent a few ms late by thread scheduling while the next key-down
  landed on the grid, so marks came out long and gaps short. Every edge now
  carries its intended grid time, so marks and gaps are exact -- measured
  44.44 ms each at 27 WPM with 0.000 ms spread. This even timing, plus the
  slower (correct) speed widening the iambic memory windows, should also cut the
  "dropped element" feel on squeezes.
- **Sidetone was less crisp after rc7.** Removing the fixed audio blocksize (to
  let it open on the speaker) made the on/off ramp span a whole, larger block.
  The ramp is now a fixed ~4 ms regardless of block size: click-free but sharp.

Notes
- If any element drops remain, turn on "Log keying (debug)", send a known input
  (e.g. hold the dit paddle for a slow count of five, then send `5H3DX`), turn it
  off, and send the log -- it will show exactly which paddle event produced no
  element.

## [1.0.0rc7] - 2026-12-17

Fixed
- **Keyer sidetone lost when switching the output device, not restored on
  switching back, and absent entirely after restarting on the speaker.** Three
  causes: (1) the sidetone stream used a fixed small blocksize that the built-in
  speaker rejected -- it now opens the way SpotTone does (no fixed blocksize) and
  falls back across device/rate options, so it opens on the speaker too; (2) the
  keyer was calling the original sidetone object, so after a rebuild it keyed a
  closed stream -- the keyer now routes sidetone through the panel, so a rebuild
  is transparent; (3) the rebuild was skipped whenever the current stream was
  absent, so one failed open left it off for good -- it now rebuilds from a
  "wanted" flag and recovers.

Added
- **Receive audio comes up on connect without touching the volume slider.** After
  the radio connects, the AF gain is nudged a few counts and returned to the set
  level, which "moves" the control the way the RRC/K3 needs to start passing
  receive audio -- so you no longer have to wiggle the slider by hand.

Notes
- The occasional clicks in the received audio (not the sidetone) are the receive
  stream recovering; that is separate from keying and can be chased next if you'd
  like.

## [1.0.0rc6] - 2026-12-17

Fixed
- **Dot stutter / hesitation (worst going from a dah into dits) and a slight
  speed wander in long dit runs.** rc5 paced elements with plain sleeps, so the
  work done between elements (choosing the next element, the lock) stretched the
  gap by a variable amount. Elements are now placed on an absolute perf_counter
  grid with a busy-spin wait, so each mark and gap lands on an exact time no
  matter how long the between-element work takes. Measured mark/gap jitter is now
  ~0.05 ms even across dah->dit transitions. Edges are still delivered in real
  time (not ahead), as the Test Key does.
- **The keyer sidetone stayed on the old output device when you switched outputs**
  (e.g. radio audio followed to the speaker but the sidetone stayed in the
  headphones). Changing the output device now moves the sidetone with it.

Added
- **"Log keying (debug)" checkbox** (CW window -> Keying device). It writes a
  timestamped trace of every paddle event and every CW element edge to
  `~/k3panel-keying.log`, so a stutter can be captured and diagnosed. Turn it on,
  reproduce the problem, turn it off, and the file holds exactly what the paddles
  did and what the keyer produced.

## [1.0.0rc5] - 2026-12-17

Fixed
- **Dropped dits and a delayed first element, after studying how the HaliKey
  actually behaves (from the working FT-991a-Companion).** Three real causes:
  - **A MIDI note-on was being read as a key-up when its velocity was 0.** On a
    HaliKey the note-on velocity carries the device's own timing, and 0 just
    means "no timing" -- it is still a key-down. Reading it as an up dropped
    elements. A note-on is now always a key-down; only a real note-off (0x80) is
    an up, guarded so an up counts only after its matching down. Events in the
    first 0.5 s after the port opens are ignored (some devices replay old events
    on connect).
  - **Edges were being sent ahead of time with future timestamps**, which the
    RemoteRig box could render as merged or missing elements. Elements are now
    delivered in real time with plain sleeps -- exactly the scheme the Test Key
    uses to key this box reliably -- at the box's own 1000/wpm unit.
  - **The first element waited for the keyer thread to wake.** A burst's first
    key-down is now placed on the paddle's own callback thread, so the key speaks
    immediately (measured ~0.01 ms), with the keyer thread taking over the
    element's length.
- Held-dit streams are now continuous and rock-steady (measured mark/gap jitter
  ~0.04 ms at 35 WPM) with no dropped or spurious elements.

## [1.0.0rc4] - 2026-12-17

Fixed
- **Dropped dits / dit stream stalling / a character coming apart (V heard as
  "E A", a held dit run stopping after a couple of dots).** Two causes:
  - The keyer thread read the paddle-event history without the lock the MIDI
    callback writes it under. A read landing while an event was appended could
    raise, and nothing caught it, so the keyer thread died and keying stopped
    until the device was re-selected. Paddle reads are now snapshotted under the
    lock, and a burst can no longer kill the thread — any error ends the burst
    with the key up and waits for the next paddle event.
  - Both edges of an element were sent at once (the up edge stamped in the
    future), which the RemoteRig box could render as a merged or too-short pulse.
    Each edge is now delivered at its real moment — the way the straight key and
    Test Key already key the box reliably — while still carrying its exact
    intended timestamp, so spacing stays jitter-proof.

## [1.0.0rc3] - 2026-12-17

Changed
- **CW keying edges are now stamped with their INTENDED time, not the time the
  packet is sent** (`RrcLink.cw_key(down, at=...)`). The RemoteRig box reproduces
  element spacing from the edge timestamps, so stamping send-time meant every
  scheduler hiccup on this computer became an on-air timing error — the "stutter"
  and uneven gaps. Each element's length and the gap after it are now exact at the
  box regardless of how this side is scheduled.
- **Reworked the iambic keyer on the model proven in FT-991a-Companion** (iambic
  logic after W7DA's K4Companion):
  - both edges of an element are sent the moment it is chosen, each carrying its
    true intended time, so a stall after the element is chosen cannot disturb it;
  - a burst's first element is chosen and keyed immediately, so the paddle speaks
    at once (no first-element lag);
  - the local sidetone is paced with a busy-spin `sleep_until` that defeats OS
    timer coalescing, so its edges stay crisp;
  - the dit-memory delay window and timestamp-based element decisions (kept from
    rc2) prevent spurious extra elements.
- **Lowered the thread switch interval to 0.5 ms** (`sys.setswitchinterval`),
  matching FT-991a-Companion, so the keyer thread is scheduled promptly.

## [1.0.0rc2] - 2026-12-16

Changed
- **Rewrote the software iambic keyer for low latency and correct iambic timing**
  (patterned on W7DA's K4Companion keyer). The previous version polled paddle
  state in a tight loop, which was heard as latency and produced spurious extra
  elements (a sent "V" coming out "...-.-"). The keyer now:
  - decides each element from paddle **timestamps**, read once as of the moment
    the decision is due, with a short history so a late MIDI delivery is credited
    to the instant it really happened — this is what stops a tap bleeding into
    the wrong element;
  - applies a dit-memory delay window so a sloppy squeeze release no longer
    appends an unwanted element;
  - times each element and gap on an absolute `perf_counter` grid, so timing
    never drifts;
  - places a burst's first key-down immediately on the paddle's own callback
    thread, so the key speaks without waiting for the keyer thread;
  - supports Plain Iambic, Iambic A, Iambic B, and Ultimatic.
- **Lowered the Python thread switch interval to 1 ms** (`sys.setswitchinterval`),
  so the keyer thread is not held off the CPU for up to 5 ms at a time by the GUI,
  audio, or link threads. This is the main cure for keying latency/jitter.

## [1.0.0rc1] - 2026-12-16

Added
- **Software iambic keyer for the HaliKey (and any raw-paddle MIDI device).**
  The HaliKey has no keyer of its own — it just reports each contact opening and
  closing — so a paddle previously only keyed the transmitter briefly instead of
  sending dits and dahs. k3panel now generates the elements itself: the dit/dah
  contacts (notes 20/21) drive a software iambic keyer (Iambic A, Iambic B, or
  Ultimatic; "Swap paddles" flips dit/dah) that sends correctly-timed CW over
  RemoteRig; the straight-key contact (note 30) still keys directly, and note 31
  is PTT. Other modes (cootie/straight/bug) key the contacts directly.
- **Local keyer sidetone.** A low-latency sidetone generated on the computer so
  you can hear your own sending immediately, instead of relying on the K3's
  laggy over-the-link monitor. Level follows the Sidetone slider (0 = off),
  pitch tracks the K3's CW pitch. With it on, "Mute monitor" silences the K3's
  own tone so you hear only the clean local one.

## [1.0.0rc0] - 2026-12-15

Added
- **MIDI keying support for the HaliKey.** Select "HaliKey" as the keying device
  (CW window → Keying device) and pick its MIDI port. The key/paddle contacts
  (notes 20/21/30) are forwarded as real-time CW edges over RemoteRig, and the
  PTT contact (note 31) is routed to the radio's PTT rather than keying CW. (The
  generic MIDI/Vail keyer paths are unchanged.) The HaliKey has no local
  sidetone, so "Mute monitor" is left off for it — the K3's monitor is your only
  sidetone over the link.

Changed
- **Power and ALC meters now move smoothly** instead of jumping between the
  K3's coarse, intermittently-polled bargraph samples. The bars ease toward each
  new reading (rising a little faster than they fall, like a real meter) at the
  finer internal resolution, and ease back down to idle at key-up.

Build
- CI version detection now reads the full `__version__` string, so pre-release
  suffixes like `rc0` are preserved in build/installer naming instead of being
  truncated.

## [0.9.9a] - 2026-12-14

Added
- **Speech compression (CP) is now turned off automatically in DATA (and CW),
  and restored when you return to SSB/AM-FM.** Compression on a digital signal
  only distorts and widens it, so entering a data mode forces `CP0`; the SSB
  value you had is saved on the way out and put back when you switch back.
- **Transmit controls are now remembered per mode.** Mic gain (MG) and TX audio
  gain are saved separately for each mode class and restored on a mode change,
  so the low drive you set for FT8 in DATA and the higher level you use for
  voice in SSB each come back where you left them instead of carrying over and
  over- or under-driving the other mode. Values persist across sessions.

## [0.9.9] - 2026-12-13

Fixed
- **Mode change on VFO A would "slide back" to the previous mode** (e.g. CW ->
  LSB on 40 m: bandwidth changed but the mode snapped back to CW). On a
  high-latency remote link — and when the default-bandwidth set follows right
  behind it — the K3 sometimes dropped the `MD` set, and the confirming
  re-query then returned the old mode. The mode change is now verified against
  the radio's `MD` reply and re-asserted a few times until the radio agrees, so
  a direct mode change takes without needing the set-on-VFO-B-then-swap
  workaround. The retry never fights a mode set at the rig itself.
- **Resync button disconnected and wouldn't reconnect without restarting the
  app.** Resync tore down the RemoteRig session and issued the new INVITE in the
  same instant, so the RRC box — still releasing the previous call — never
  answered. Resync now hangs up cleanly (SIP BYE), pauses ~1.5 s for the box to
  release the call, then issues a fresh INVITE, and ignores a second click while
  one is already in progress. Reconnect is reliable again.

Removed
- The `TX meter: TM=… raw_bars=…` diagnostic readout in the status bar. It was a
  test-mode addition for chasing the power-meter behaviour and is no longer
  needed; the Meters/Gain PWR and ALC bars are unaffected.

## [0.9.8] - 2026-12-11

Fixed
- **FT8 / data transmit produced RF but nothing decodable (no PSK Reporter
  spots).** This was a regression introduced in the 0.9.x line: on every
  non-CW mode change k3panel sent the K3 `VX0;` (VOX off). On a RemoteRig data
  setup the K3's data VOX is what lets the incoming audio key and modulate the
  transmitter, so forcing it off left the rig keying with no audio reaching the
  modulator — carrier/RF went out, but WSJT-X could not be decoded anywhere.
  v0.5.0 transmitted FT8 correctly because it never sent any VX command.
  k3panel now manages VX **only for CW** (VX1 = hit-the-key, VX0 = use PTT) and
  leaves the radio's VOX untouched for voice and data, restoring v0.5.0
  behavior. k3panel's own software VOX still asserts PTT for voice as before.

## [0.9.7t] - 2026-12-11

Fixed
- **Can't capture WSJT-X audio from a multi-channel input (BlackHole 16ch).**
  k3panel opened the mic input as a single channel; asking for 1 channel of a
  16-channel device is what CoreAudio rejects with err=-50, leaving the capture
  near-silent (~2% mic level) even though the device itself works fine (Audacity
  records from it). k3panel now opens the input with the device's full channel
  count and picks whichever of the first channels actually carries audio, so a
  stereo/mono source on any channel is captured.

## [0.9.7s] - 2026-12-11

Fixed
- **Garbled/undecodable TX audio for digital modes (FT8).** The mic input was
  resampled to 8 kHz block-by-block, leaving a small discontinuity at every ~20 ms
  callback boundary (~50/s). Inaudible on voice, but it adds spurious sidebands that
  wreck FT8/data decoding regardless of drive level — the likely reason a signal
  that keyed the radio (ALC responding) still produced no decodes. Resampling is now
  continuous (phase carried across callbacks), verified to render a pure tone with
  essentially no block-edge spurs.
- **Passband center / CW pitch not refreshing on a mode change** (Data->CW left the
  center at 1500 Hz). k3panel now re-reads IS and CW after a mode change.

## [0.9.7r] - 2026-12-11

Fixed
- **CoreAudio `PaMacCore err=-50` on the mic input, and the TX-audio problems that
  came with it.** k3panel could request a sample rate the shared input device
  (BlackHole, already driven by WSJT-X) wasn't at, forcing a rate change that
  CoreAudio rejects with -50 — which can break or glitch the TX-audio capture and
  produce a bad/absent signal (no decodes). k3panel now opens the mic input at the
  device's CURRENT nominal rate and resamples to 8 kHz, never forcing a rate
  change. Resampling also handles non-multiple rates (e.g. 44100) and preserves the
  audio level better than the previous integer decimation.

## [0.9.7q] - 2026-12-11

Changed
- **Shorter window** so the bottom status line fits on smaller screens: the TX
  meter selector moved inline with Preamp/Atten/PTT (no longer its own row),
  group-box title spacing tightened app-wide, and the Radio-tab spacing reduced.
  Overall window height dropped ~65 px.

Fixed
- **Meters flicking to zero mid-transmission while WSJT-X is connected.** The
  transmit-state poll (`TQ;`) can arrive late under a CAT client's traffic, so a
  single poll looked like "receive" and zeroed the meters. Transmit detection is
  now sticky — it requires several consecutive receive reads before clearing, so a
  transient dropout holds the meters instead of zeroing them.

## [0.9.7p] - 2026-12-11

Added
- **TX meter source selector** (Radio tab, Meters/Gain): Auto / Power / ALC. The
  K3 has a single shared meter, and k3panel's automatic switching between power and
  ALC fights a connected CAT client (WSJT-X) over the radio's one meter selector —
  which made both read wrong and left no usable ALC for setting the WSJT-X drive
  level. Lock the meter to **ALC** (to set drive) or **Power**: k3panel then stops
  switching and just reads that one meter (re-asserting it only every ~2 s), so the
  reading is stable even with WSJT-X connected. Auto remains the default for normal
  (non-WSJT-X) operation. Selection is remembered.

Changed
- Reverted the per-read TM re-assert from 0.9.7o (it added CAT traffic without
  solving the contention); the meter-source lock is the proper fix.

## [0.9.7o] - 2026-12-11

Fixed
- **Power meter reading wrong (collapsing to ~1 bar) while WSJT-X is connected.**
  The K3 has one global meter selector (TM); WSJT-X (via Hamlib) reads the K3's
  meter too and moves TM, so k3panel would sample the wrong bar graph and show a
  bogus low power. (The RF was never affected — it's a shared-meter readback
  collision.) k3panel now re-asserts its meter mode immediately before every read,
  so the bar graph reports forward power even when another CAT client is polling.
  The raw-bars diagnostic from 0.9.7n remains for confirmation.

## [0.9.7n] - 2026-12-11

Added
- **Power-meter diagnostic**: while transmitting, the status line shows the RAW
  bar-graph value the radio reports and which meter it's under
  (`TX meter: TM=PWR raw_bars=N`), to tell a real power drop from a display/routing
  artifact in the app's watts estimate.

## [0.9.7m] - 2026-12-11

Added
- **TX audio diagnostic**: once per second while keyed, the status line reports
  `TX audio: incb=…/s captured=…/s sent_mic=…/s silence=…/s qlen=…` — input
  callbacks from the sound card, mic frames captured, real-audio vs silence frames
  sent, and the queue depth. This localizes a drive/ALC collapse to either the
  capture side (device not delivering) or confirms the audio is being sent (pointing
  at the radio/RRC side).

## [0.9.7l] - 2026-12-11

Fixed
- **WSJT-X / data TX power collapsing after the first second** (brief full power,
  then dropping to a fraction for the rest of the transmission). Regression from
  the 12 kHz-codec audio rework: the mic/TX input was opened at 8 kHz, which on
  macOS forced a shared virtual device (BlackHole, driven by WSJT-X at 48 kHz) to
  a conflicting rate — the device clock then went unstable and starved the TX
  audio. The mic input now opens at the device's native rate (preferring a clean
  multiple of 8 kHz, typically 48 kHz) and decimates to 8 kHz internally, so it no
  longer fights WSJT-X for the device. The chosen input/output rates are now shown
  in the audio log.

## [0.9.7k] - 2026-12-10

Changed
- Quieted the bridge diagnostics: the status line now stays clear during normal
  CAT traffic and only reports a command that had to be dropped because the radio
  wasn't connected. (The 0.9.7i link-thread crash guard was the real fix for the
  bridge "no response / timeout"; a clean restart on it resolved the issue.)

## [0.9.7j] - 2026-12-10

Added
- **Bridge diagnostics** on the status line: each CAT command from a client now
  logs that it arrived, whether the radio was connected (and so forwarded, or
  dropped), and whether a reply went back to the client — to pinpoint where a
  "no response / timeout" is happening.

## [0.9.7i] - 2026-12-10

Fixed
- **The link thread can no longer be killed by a single bad packet.** Previously
  an unexpected or malformed datagram (e.g. a SIP 200 OK with no to-tag) would
  throw out of the network loop and stop the thread — which silently killed BOTH
  audio and CAT, so the bridge would accept a connection but never answer a query
  (FA; → timeout), and only a disconnect/reconnect brought it back. The loop now
  catches per-packet and per-iteration errors, logs them, and keeps running.
- Tolerate a SIP 200 OK that arrives without a to-tag instead of crashing on it.

## [0.9.7h] - 2026-12-10

Changed
- **Resync now re-establishes the audio session** (a fresh RemoteRig SIP INVITE),
  the same cure as a disconnect/reconnect, instead of only rebuilding the local
  audio pipeline. The earlier lightweight Resync couldn't fix the "level +
  character" change a CAT client's connect-time burst provokes, because that
  degraded stream comes from the RRC box and only a new session restarts it clean.
  The CAT bridge stays up across the resync, so a connected logging program is not
  disconnected.

Fixed
- A superseded link's late "closed" event can no longer clobber the state of a
  newer link (which could otherwise show "disconnected" right after a resync).

## [0.9.7g] - 2026-12-10

Added
- **Audio robustness fixes** for the dropouts/level-loss that could follow an ATU
  tune or a CAT client (e.g. WSJT-X) flooding the command channel, and that used
  to need a disconnect/reconnect to clear:
  - The network loop now drains *every* queued datagram per wake instead of one,
    so a burst of RTP can't back up in the kernel buffer and get dropped.
  - The RTP socket gets a 1 MiB receive buffer (was the OS default), giving bursts
    somewhere to sit; sockets are non-blocking.
  - New **Resync** button (Noise group, beside Calibrate) rebuilds the audio
    pipeline — fresh jitter buffer, cleared RTP backlog — without dropping the
    link. The one-click version of the disconnect/reconnect cure.

## [0.9.7f] - 2026-12-10

Added
- The **active connection profile** is now shown in the bottom strip, between the
  POWER indicator and the Connect/Disconnect button. It updates when you select,
  save, or delete a profile, and on startup.

## [0.9.7e] - 2026-12-10

Changed
- CW window refinements: the font is now one point smaller than normal (up a
  point from 0.9.7d) with a bit more vertical padding on the macro buttons, and
  the macro buttons are narrower and packed to the left so they no longer stretch
  across the window. A few Settings-tab labels were shortened (detail kept in
  their tooltips) so the whole window is narrower (~403 px wide). Windows saved at
  the previous size re-fit automatically on first open.

## [0.9.7d] - 2026-12-10

Changed
- **The CW window is more compact.** Its font is two points smaller (text stays
  crisp, not distorted), macro buttons are shorter, and the margins/spacing are
  tightened — the window now fits in noticeably less space. A window saved at the
  old size re-fits to the new smaller layout automatically the first time it opens.

## [0.9.7c] - 2026-12-09

Added
- **Default bandwidth follows a mode change** (matching the radio): picking CW
  sets 500 Hz, SSB sets 2700 Hz, DATA sets 3000 Hz. AM/FM are left alone.
- **Space bar toggles PTT** (voice PTT mode only). It still types a space in text
  fields; anywhere else it keys/unkeys like the PTT button.

Changed
- **VFO copy/swap now carries bandwidth as well as mode.** A ▶ B, B ▶ A and
  A ◀▶ B move each VFO's actual filter width along with its frequency and mode
  (the copied width is kept as-is, not reset to the mode default).
- The **PTT button** moved to the Radio tab's Meters/Gain row, beside Preamp/
  Atten. Removing it from the Transmit button row also narrows the window.
- Tightened the gap between the **BW** and **Band** labels and their drop-downs.

## [0.9.7b] - 2026-12-09

Added
- **Preamp and Atten buttons** on the Radio tab (Meters / Gain group): toggle the
  RX preamplifier (PA) and the 10 dB attenuator (RA). Both reflect the radio's
  state on connect and when changed at the rig.

Changed
- **A ▶ B, B ▶ A and A ◀▶ B now carry the mode, not just the frequency.** Copying
  A to B in CW leaves B in CW; B to A likewise; and A ◀▶ B swaps both VFOs' modes
  along with their frequencies. (A → VFO-A mode changes also re-apply the keying
  class and the auto CW-window behaviour.)

## [0.9.7a] - 2026-12-09

Added
- **Spot button** (on the RIT / XIT / Split row): plays a local tone at the
  current CW pitch for zero-beat tuning. It's a toggle, runs through the selected
  output device, and never keys the radio.

Changed
- The CW-window button is now a compact **CW** button (same width as RIT),
  no longer stretching the window horizontally.
- **Audio codec and the selected input/output devices now save with each
  connection profile**, alongside IP / port / password.
- Removed the empty gap between the power slider and the status bar on the Radio
  tab (the group now sits flush above the status line).

(0.9.7a is a UI/usability touch-up on 0.9.7 — the letter leaves room before 1.0.0.
The audio-codec and port work from 0.9.4-0.9.7 is unchanged.)

## [0.9.7] - 2026-12-09

Changed
- **Playback now runs at the codec's native sample rate** (12 kHz for A-law 12k)
  and is upsampled once, cleanly, to the sound-card rate. 0.9.6 squashed 12 kHz
  down to 8 kHz with an unfiltered per-packet resample, which aliased and sounded
  rough; that step is gone. You now get the full codec bandwidth and smoother
  audio. The mic/TX path still runs at 8 kHz (resampled up on the way out), so CW
  and SSB transmit are unaffected.
- The spectral-subtraction noise reduction now runs at the active RX rate.

Fixed
- The status-line RTP message is now meaningful: on a good connection it logs a
  one-line confirmation (e.g. `Audio RX: ALAW12 (pt=103, 12000 Hz, 96 samples/pkt)`),
  and it only shows a raw-format warning when the incoming payload type does
  **not** match the selected codec — a direct cue to fix the Audio codec setting.

## [0.9.6] - 2026-12-09

Fixed
- **No RX audio on the A-law 12 kHz codec.** A live capture showed the box
  sends RTP payload type **103** for "A-law 12 kHz", which the client wasn't
  matching, so every audio packet was silently dropped. pt=103 is now decoded
  as A-law at a 12 kHz clock and resampled down to the internal 8 kHz pipeline,
  so playback is at the correct pitch. The `3: A-law 12 kHz` codec entry now
  maps to this (previously it fell back to 8 kHz A-law).

Changed
- The RTP 4-byte payload prefix is now understood: it is `00 00` followed by the
  per-packet sample count as a little-endian uint16 (8 kHz = 160 → `00 00 a0 00`,
  12 kHz = 96 → `00 00 60 00`). Outgoing audio builds this prefix from the actual
  sample count, and incoming audio is resampled to/from 8 kHz per the codec's
  native rate. The SDP offer now also advertises `rtpmap:103 PCMAMB/12000`.

## [0.9.5] - 2026-12-09

Changed
- **The SIP password is now optional.** Some RemoteRig boxes are configured
  with no SIP password; k3panel no longer refuses to connect when the field is
  blank. Only the radio IP is required now. (The digest already handled a blank
  password correctly — the fixed `x5atd` salt is still applied — so this is a
  UI-validation change only, with no change to the wire protocol.)

## [0.9.4] - 2026-12-09

Added
- **Audio codec selector** on the Server tab, mirroring the RemoteRig box's
  "Audio codec" menu numbering (0 A-law 8 kHz, 1 linear 12-bit 8 kHz,
  2 linear 16-bit 8 kHz, 3 A-law 12 kHz). Pick the entry your RRC box is set to.
  Verified end-to-end: #2 (linear 16-bit) and #0 (A-law 8 kHz, G.711). #1 and #3
  are accepted but currently decode as 16-bit until their wire format is confirmed
  on-air — the transport now logs the first few incoming RTP frames as
  `RX RTP: pt=… len=… head=…` to make that capture easy.
- **Non-standard / reversed ports.** The Start-port field now also accepts an
  explicit `SIP,audio,cmd` triple (e.g. `13003,13004,13005`) for boxes whose
  three UDP ports aren't the usual consecutive ascending set. A single number
  still means "this port and the next two".

Fixed
- SIP `Via` and SDP media ports were built from hard-coded module constants
  instead of the ports actually in use — latent since the configurable-port work
  and would have broken any non-45025 base (including the new 13000 default).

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
