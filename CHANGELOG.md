# Changelog

All notable changes to k3panel. Versions follow [SemVer](https://semver.org/):
MAJOR.MINOR.PATCH. The running version is shown in the window title and on the
Server tab, and is the single source in `k3panel.py` (`__version__`) that the
build scripts read.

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
