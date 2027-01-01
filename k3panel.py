#!/usr/bin/env python3
# k3panel - software control for an Elecraft K3 over RemoteRig
# Copyright (C) 2026 NK8O
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
k3panel.py - a purpose-built graphical control panel for an Elecraft K3 reached
over a RemoteRig link, built on the proven rrclink.py transport.

Tabbed layout:
  Radio    - dual VFO (click-a-digit tuning, 1 Hz), mode/band/filter, RIT/XIT,
             split, S/PWR/ALC/SWR meters, AF/RF gain, PTT/VOX, carrier, ATU,
             transmit power, and CW text sending.
  Receive  - AGC fast/slow/off, passband center (IS), CW pitch readout,
             sidetone level (ML).
  Transmit - speech compression (CP), Extended-SSB TX audio (ES), mic gain (MG).
  Audio    - input/output device choice, local volume + mute (independent of the
             radio's AF gain), jitter-buffer and output-latency settings.
  Server   - radio IP, starting port, SIP password, Connect/Disconnect, Radio Off.

Built around the K3's command set (Programmer's Reference, Rev. F6/G5) and synced
via the K3's own auto-info (AI2). Note: AI2 echoes only FRONT-PANEL changes, so
CAT-commanded changes are reflected locally in the UI.

Requires PyQt6, numpy, sounddevice, and rrclink.py in the same folder.
Run:  python3 k3panel.py    (keep the RemoteRig control box OFF)
"""
import os
import re
import sys
import time
import json
import socket
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rrclink import RrcLink, FRAME  # noqa: E402

try:
    import vailkeyer                                   # MIDI / Vail keyer (optional)
except Exception:
    vailkeyer = None
try:
    from rrclink import AudioIO
except Exception:
    AudioIO = None

from PyQt6.QtCore import Qt, QObject, QTimer, QSettings, QEvent, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QValidator, QFont, QIcon, QShortcut, QKeySequence      # noqa: E402
from PyQt6.QtWidgets import (                                      # noqa: E402
    QApplication, QWidget, QLabel, QLineEdit, QPushButton, QSlider, QProgressBar,
    QGridLayout, QHBoxLayout, QVBoxLayout, QGroupBox, QComboBox, QTabWidget,
    QSpinBox, QDoubleSpinBox, QMenu, QCheckBox, QDialog, QDialogButtonBox, QScrollArea,
    QMessageBox)

# Single source of truth for the app version. The window title shows it, the
# Server tab shows it, and the build scripts read it from here (see build/).
__version__ = '1.15'


# ---- K3 command facts (Programmer's Reference F6/G5) -------------------------
MODES = [('LSB', 1), ('USB', 2), ('CW', 3), ('CW-R', 7),
         ('DATA', 6), ('DATA-R', 9), ('AM', 5), ('FM', 4)]
BANDS = [('160 m', 0), ('80 m', 1), ('60 m', 2), ('40 m', 3), ('30 m', 4),
         ('20 m', 5), ('17 m', 6), ('15 m', 7), ('12 m', 8), ('10 m', 9), ('6 m', 10)]
BW_PRESETS = [50, 100, 200, 300, 400, 500, 1000, 1800, 2400, 2700, 2800, 4000]  # Hz
# Functions a USB-knob jog/ring (or a ShuttleXpress button) can be set to drive.
KNOB_FUNCS = [('VFO A tune', 'vfoa'), ('VFO B tune', 'vfob'), ('CW speed', 'wpm'),
              ('RIT', 'rit'), ('XIT', 'xit'), ('Bandwidth', 'bw'), ('Volume', 'vol')]
AGC_FAST, AGC_SLOW, AGC_OFF = '002', '004', '000'   # GTnnn (000=off: see notes)


def cmd_base(s):
    m = re.match(r'([A-Z]+\$?)', s)
    return m.group(1) if m else s


def list_audio_devices():
    """Return (inputs, outputs) as lists of (index, name). Empty if sounddevice
    is unavailable."""
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        ins, outs = [], []
        for i, d in enumerate(devs):
            if d['max_input_channels'] > 0:
                ins.append((i, d['name']))
            if d['max_output_channels'] > 0:
                outs.append((i, d['name']))
        return ins, outs
    except Exception:
        return [], []


class SpotTone:
    """A locally-generated sine tone for zero-beat tuning (the 'Spot' button).
    It plays continuously through the chosen output device until stopped; it is
    independent of the radio link and never keys the transmitter."""

    def __init__(self, hz=600, device=None, level=0.2):
        import numpy as np
        import sounddevice as sd
        self.np, self.sd = np, sd
        self.hz = max(100, min(3000, int(hz)))
        self.level = level
        self.phase = 0.0
        self.rate = 48000
        try:
            sd.check_output_settings(samplerate=self.rate, channels=1, dtype='int16', device=device)
        except Exception:
            self.rate = 8000
        self.stream = sd.OutputStream(samplerate=self.rate, channels=1, dtype='int16',
                                      device=device, callback=self._cb)

    def _cb(self, outdata, frames, t, status):
        np = self.np
        w = 2 * np.pi * self.hz / self.rate
        n = np.arange(frames)
        s = np.sin(self.phase + w * n) * self.level * 32767.0
        self.phase = float((self.phase + w * frames) % (2 * np.pi))
        outdata[:, 0] = s.astype(np.int16)

    def start(self):
        self.stream.start()

    def stop(self):
        try:
            self.stream.stop(); self.stream.close()
        except Exception:
            pass


def _audio_taper(frac):
    """Map a 0..1 slider fraction to a playback AMPLITUDE on a perceptual (≈log)
    curve, so equal slider steps sound like equal loudness steps and a mid setting
    is a comfortable level rather than near-full. ~40 dB range; 0 -> silent, 1 ->
    full. (A linear amplitude slider felt like it jumped from quiet to very loud --
    the HaliKey monitor especially -- because hearing is logarithmic.)"""
    frac = max(0.0, min(1.0, float(frac)))
    if frac <= 0.0:
        return 0.0
    return 10.0 ** ((frac - 1.0) * 2.0)      # (frac-1)*40 dB -> -40..0 dB


class Sidetone:
    """A gated local sidetone for the software keyer. The tone plays continuously
    but its amplitude follows key(down, at) with a short (~4 ms) ramp so key edges
    are click-free. It is local to the computer -- a low-latency monitor of your own
    sending, independent of the K3's own (laggy, over-the-link) sidetone.

    EVEN timing: each edge carries the keyer's intended perf_counter time (`at`).
    That time is mapped to an absolute frame index on the sound card's own clock
    (which plays at a rock-steady rate) and the edge is rendered at the EXACT sample
    inside the callback -- not snapped to a block boundary. So the sidetone's element
    spacing is as even as the radio keying, instead of jittering by one audio block.
    A small fixed look-ahead (a couple of block periods) lets every edge land in
    frames not yet generated, so nothing is ever forced to the block start."""

    def __init__(self, hz=600, device=None, level=0.25):
        import numpy as np
        import sounddevice as sd
        self.np, self.sd = np, sd
        self.hz = max(100, min(3000, int(hz)))
        self.level = max(0.0, min(1.0, float(level)))
        self.phase = 0.0
        self.rate = 48000
        self._gain = 0.0            # current envelope gain (0..1), carries across blocks
        self._target = 0.0          # amplitude after the last scheduled edge
        self._started = False
        self.stream = None
        self._perf = time.perf_counter
        # Sample-accurate scheduling state.
        self._ev_lock = threading.Lock()
        self._events = []           # (absolute_frame_index: float, target: 0.0/1.0)
        self._frames_out = 0        # total frames the callback has emitted
        self._ref_perf0 = None      # anchor: perf_counter == frame index _ref_frame0
        self._ref_frame0 = 0
        self._latency = 0.025       # look-ahead so edges land in not-yet-made frames
        self._latency_set = False   # becomes True once we know the real block size
        # Open robustly: some output devices (e.g. the MacBook speaker) reject the
        # settings another (the headphones) accepts. Try the chosen device, then
        # the system default, at 48 k then 8 k. Ask for low latency so PortAudio
        # hands us small blocks (finer edge placement); no fixed blocksize (a fixed
        # small one was failing on the built-in speaker after an output switch).
        last = None
        for dev, rate in ((device, 48000), (device, 8000), (None, 48000), (None, 8000)):
            try:
                st = sd.OutputStream(samplerate=rate, channels=1, dtype='int16',
                                     device=dev, latency='low', callback=self._cb)
                st.start()
                self.stream, self.rate, self._started = st, rate, True
                return
            except Exception as e:
                last = e
                try:
                    st.close()
                except Exception:
                    pass
        raise last if last is not None else RuntimeError('no output device for sidetone')

    def _cb(self, outdata, frames, t, status):
        np = self.np
        now = self._perf()
        rate = self.rate
        ramp = max(1, int(rate * 0.004))        # ~4 ms attack/decay: click-free, crisp
        step = 1.0 / ramp                        # envelope change per sample
        with self._ev_lock:
            start = self._frames_out
            if self._ref_perf0 is None:
                self._ref_perf0, self._ref_frame0 = now, start
            if not self._latency_set:
                # A couple of block periods of look-ahead -- enough that an edge
                # keyed "now" lands in frames we have not generated yet.
                self._latency = max(0.012, (frames / rate) * 2.0 + 0.004)
                self._latency_set = True
            due, keep = [], []
            for fe, tg in self._events:
                if fe < start + frames:
                    due.append((max(0, int(fe - start)), tg))
                else:
                    keep.append((fe, tg))
            self._events = keep
            # While idle and silent, re-anchor to now so perf/audio clock drift can
            # never accumulate across characters.
            if not keep and not due and self._gain == 0.0 and self._target == 0.0:
                self._ref_perf0, self._ref_frame0 = now, start
            self._frames_out = start + frames
        # Split the block into segments at each edge and ramp toward each target.
        due.sort()
        cur = self._target
        seq, last_k = [], 0
        for k, tg in due:
            if k < last_k:
                k = last_k                       # keep sample positions monotonic
            if k > last_k:
                seq.append((last_k, k, cur))
            cur = tg
            last_k = k
        seq.append((last_k, frames, cur))
        env = np.empty(frames, dtype=np.float32)
        g = self._gain
        for a, b, tg in seq:
            if b <= a:
                continue
            if g == tg:
                env[a:b] = tg
                continue
            d = step if tg > g else -step
            need = abs(tg - g) / step
            r = max(1, int(min(b - a, need)))
            seg = g + np.arange(1, r + 1, dtype=np.float32) * d
            env[a:a + r] = np.clip(seg, min(g, tg), max(g, tg))
            g = float(env[a + r - 1])
            if b > a + r:
                env[a + r:b] = tg
                g = tg
        self._gain, self._target = g, cur
        w = 2 * np.pi * self.hz / rate
        n = np.arange(frames)
        s = np.sin(self.phase + w * n) * env * self.level * 32767.0
        self.phase = float((self.phase + w * frames) % (2 * np.pi))
        outdata[:, 0] = s.astype(np.int16)

    def key(self, down, at=None):
        """Schedule a key edge. `at` is the keyer's intended perf_counter time of
        the edge; the edge is placed at the matching sample so spacing stays even."""
        tgt = 1.0 if down else 0.0
        now = self._perf()
        if at is None:
            at = now
        with self._ev_lock:
            if self._ref_perf0 is None:
                fe = float(self._frames_out)     # stream not producing yet: next block
            else:
                fe = self._ref_frame0 + (at + self._latency - self._ref_perf0) * self.rate
                if fe < self._frames_out:
                    fe = float(self._frames_out)
            self._events.append((fe, tgt))

    def set_level(self, level):
        self.level = max(0.0, min(1.0, float(level)))

    def set_pitch(self, hz):
        self.hz = max(100, min(3000, int(hz)))

    def start(self):
        if self.stream is not None and not self._started:
            self.stream.start(); self._started = True

    def stop(self):
        try:
            if self.stream is not None:
                self.stream.stop(); self.stream.close()
        except Exception:
            pass
        self.stream = None


# ---- click-a-digit frequency display ----------------------------------------
class FrequencyDisplay(QWidget):
    """Large frequency readout, 1 Hz resolution. Click a digit to pick the tuning
    rate; mouse-wheel or Up/Down arrows change that digit (with carry); Left/Right
    move the selected digit. Emits freqChanged(Hz) only on user tuning, not when
    set from the radio."""
    freqChanged = pyqtSignal(int)
    NDIG = 8                                     # 10 MHz ... 1 Hz

    def __init__(self, pt=30):
        super().__init__()
        self.hz = 0
        self.sel = 5                             # default 100 Hz digit
        self.labels = []
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QHBoxLayout(self)
        lay.setSpacing(0)
        lay.setContentsMargins(4, 2, 4, 2)
        self._f = QFont('Menlo', pt, QFont.Weight.Bold)
        self._ful = QFont('Menlo', pt, QFont.Weight.Bold); self._ful.setUnderline(True)
        for i in range(self.NDIG):
            lbl = QLabel('0')
            lbl.setFont(self._f)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.mousePressEvent = (lambda e, idx=i: self._select(idx))
            self.labels.append(lbl)
            lay.addWidget(lbl)
            if i in (1, 4):                      # group as DD.DDD.DDD
                sep = QLabel('.'); sep.setFont(self._f)
                lay.addWidget(sep)
        lay.addStretch(0)
        self._refresh()

    def place(self, idx):
        return 10 ** (self.NDIG - 1 - idx)

    def _select(self, idx):
        self.sel = idx
        # Match the Elecraft radios: underlining a digit zeroes every digit below it,
        # so tuning by that step stays on round boundaries. Snap the frequency and
        # tell the radio, but only when it actually changes.
        place = self.place(idx)
        snapped = self.hz - (self.hz % place)
        changed = snapped != self.hz
        self.hz = snapped
        self._refresh()
        self.setFocus()
        if changed:
            self.freqChanged.emit(self.hz)

    def set_hz(self, hz):                        # from the radio: no signal emitted
        try:
            self.hz = max(0, min(99_999_999, int(hz)))
        except (ValueError, TypeError):
            return
        self._refresh()

    def _refresh(self):
        s = f'{self.hz:0{self.NDIG}d}'
        for i, lbl in enumerate(self.labels):
            lbl.setText(s[i])
            lbl.setFont(self._ful if i == self.sel else self._f)   # underline tunable digit

    def _bump(self, direction):
        self.set_hz(self.hz + direction * self.place(self.sel))
        self.freqChanged.emit(self.hz)

    def wheelEvent(self, e):
        self._bump(1 if e.angleDelta().y() > 0 else -1)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Up:
            self._bump(1)
        elif k == Qt.Key.Key_Down:
            self._bump(-1)
        elif k == Qt.Key.Key_Left:
            self._select(max(0, self.sel - 1))
        elif k == Qt.Key.Key_Right:
            self._select(min(self.NDIG - 1, self.sel + 1))
        else:
            super().keyPressEvent(e)


# Morse for channel-05 text keying (send_text_cw). Letters, digits, the prosign
# characters the macros expand to (<AR>=+, <BT>==, <KN>=(, <AS>=%, <SK>=*, <VE>=!),
# and a little punctuation. A prosign is just its letters run together, which is
# exactly one dict entry here. Unknown characters are skipped.
MORSE = {
    'A': '.-', 'B': '-...', 'C': '-.-.', 'D': '-..', 'E': '.', 'F': '..-.',
    'G': '--.', 'H': '....', 'I': '..', 'J': '.---', 'K': '-.-', 'L': '.-..',
    'M': '--', 'N': '-.', 'O': '---', 'P': '.--.', 'Q': '--.-', 'R': '.-.',
    'S': '...', 'T': '-', 'U': '..-', 'V': '...-', 'W': '.--', 'X': '-..-',
    'Y': '-.--', 'Z': '--..', '0': '-----', '1': '.----', '2': '..---',
    '3': '...--', '4': '....-', '5': '.....', '6': '-....', '7': '--...',
    '8': '---..', '9': '----.',
    '/': '-..-.', '?': '..--..', '.': '.-.-.-', ',': '--..--', '-': '-....-',
    '+': '.-.-.',    # AR
    '=': '-...-',    # BT
    '(': '-.--.',    # KN
    '%': '.-...',    # AS
    '*': '...-.-',   # SK
    '!': '...-.',    # VE
}


# ---- radio controller -------------------------------------------------------
class K3Radio(QObject):
    sig_state = pyqtSignal(str, str)
    sig_param = pyqtSignal(str, str)
    sig_log = pyqtSignal(str)

    # Note: AG (AF gain) is intentionally NOT queried on connect — the panel
    # restores the operator's last AF level instead (see on_state/_restore).
    # AG and KS are NOT queried on connect — the panel restores the operator's
    # last AF level and keyer speed instead (see on_state).
    INITIAL = ('FA;', 'FB;', 'MD;', 'MD$;', 'BW;', 'BW$;', 'RT;', 'XT;', 'RO;', 'FT;',
               'RG;', 'PC;', 'MG;', 'TM;', 'BN;', 'PS;', 'TQ;',
               'GT;', 'IS;', 'CW;', 'ML;', 'CP;', 'ES;', 'AP;', 'AN;', 'NB;',
               'PA;', 'RA;', 'IF;')

    # Pure-mnemonic commands (no data) that still DON'T get a reply from the K3.
    NO_REPLY = {'TX', 'RX', 'UP', 'DN', 'RC', 'RU', 'RD'}
    # A query is a bare mnemonic with no value: letters (+ optional $), OR the
    # K2/K3 extended-mode commands whose mnemonic itself contains a digit.
    QUERY_KEY_RE = re.compile(r'^([A-Z]+\$?|K2|K3)$')

    def __init__(self):
        super().__init__()
        self.link = None
        self.params = {}
        self.connected = False
        self.last_rx = 0.0          # monotonic time of the last CAT reply (link health)
        self.ptt = False
        self._codec = 'L16'                      # applied to the link at connect
        # CAT arbiter: every query is tagged with who asked (the panel, or a
        # bridge client), so each reply is routed back only to that asker. The
        # panel always sees every reply (for its display + meters); bridge
        # clients see only the replies to their own queries -> clean lines.
        self._pending = []                       # list of (key, origin, monotonic_ts)
        self._send_lock = threading.Lock()
        self._cw_tx_lock = threading.Lock()      # serialize CW macro bursts
        self._cw_text_abort = threading.Event()  # Stop interrupts channel-05 text keying
        self.on_client_reply = None              # callable(origin, reply_str)
        self.on_rx_tap = None                    # callable(seq, pcm, rate): RX audio for TCI

    def _query_key(self, cmd):
        # Returns the match key (the mnemonic) if this command is a query that
        # expects a reply, else None. The key prefixes the radio's reply, so e.g.
        # 'K2;' -> 'K2' matches reply 'K22;', and 'FA;' -> 'FA' matches
        # 'FA00014025000;'.
        c = cmd[:-1] if cmd.endswith(';') else cmd
        if c in self.NO_REPLY:
            return None
        return c if self.QUERY_KEY_RE.match(c) else None

    def connect_radio(self, host, pw, ports):
        if self.link is not None:
            self.close()
        try:
            self.link = RrcLink(host, pw, ports=ports, log=self.sig_log.emit)
        except Exception as e:
            self.sig_state.emit('error', str(e)); return False
        lk = self.link
        self.link.on_cat = self._on_cat
        self.link.on_rx_tap = lambda *a: self.on_rx_tap and self.on_rx_tap(*a)
        # Bind the link identity into the callback so a superseded link's late
        # 'closed' (emitted when its thread finally exits) can't clobber the
        # state of a newer link -- important when Resync re-establishes in place.
        self.link.on_state = lambda s, i='', _lk=lk: self._on_state(s, i, _lk)
        self.link.set_codec(self._codec)
        try:
            self.link.start()
        except Exception as e:
            self.sig_state.emit('error', str(e)); self.link = None; return False
        return True

    def set_codec(self, name):
        self._codec = name or 'L16'
        if self.link is not None:
            self.link.set_codec(self._codec)

    def _on_state(self, state, info='', link=None):
        if link is not None and link is not self.link:
            return                                   # stale callback from a superseded link
        self.connected = (state == 'connected')
        if state == 'connected':
            self.last_rx = time.monotonic()
            self.send('K31;')                        # K3 extended mode (fuller CAT responses)
            self.send('AI2;')
            self._request_initial()
        self.sig_state.emit(state, info)

    def _on_cat(self, reply):
        self.last_rx = time.monotonic()
        full = reply if reply.endswith(';') else reply + ';'
        r = full[:-1]
        if not r:
            return
        base = cmd_base(r)
        # match this reply to the oldest pending query whose mnemonic prefixes
        # it; that query's origin decides which bridge client (if any) gets it
        origin = 'panel'
        with self._send_lock:
            for i, (key, o, ts) in enumerate(self._pending):
                if r.startswith(key):
                    origin = o
                    del self._pending[i]
                    break
        # the panel always sees it (keeps the display + meters current)
        self.params[base] = r[len(base):]
        self.sig_param.emit(base, r[len(base):])
        # a bridge client's own reply is also handed back to just that client
        if origin != 'panel' and self.on_client_reply:
            try:
                self.on_client_reply(origin, full)
            except Exception:
                pass

    def _request_initial(self):
        def poll():
            for _ in range(100):
                if not self.connected:
                    return
                if self.params:
                    break
                threading.Event().wait(0.1)
            for _ in range(6):
                if not self.connected:
                    return
                pending = [q for q in self.INITIAL if cmd_base(q) not in self.params]
                if not pending:
                    return
                for q in pending:
                    self.send(q)
                threading.Event().wait(1.5)
        threading.Thread(target=poll, daemon=True).start()

    def send(self, cmd, origin='panel'):
        if not (self.link and (self.connected or cmd.startswith('AI'))):
            return
        c = cmd if cmd.endswith(';') else cmd + ';'
        now = time.monotonic()
        # The K3 doesn't report a frequency set by command (AI2 is for its front
        # panel), so note it here: TCI programs go by params, and would be left on
        # the old frequency when the panel tunes.
        for part in c.split(';'):
            if part[:2] in ('FA', 'FB') and len(part) == 13 and part[2:].isdigit():
                self.params[part[:2]] = part[2:]
        with self._send_lock:
            key = self._query_key(c)
            if key:
                self._pending.append((key, origin, now))
            # Drop entries older than 3 s: a reply always comes back well within
            # that even over the remote link, so anything older is a lost reply.
            # Pruning stops stale entries from mis-routing a later matching reply,
            # which is what slowly corrupts CAT routing over a long session.
            if self._pending and (now - self._pending[0][2]) > 3.0:
                self._pending = [e for e in self._pending if now - e[2] <= 3.0]
            if len(self._pending) > 200:
                self._pending = self._pending[-200:]
            self.link.send_cat(c)

    def param(self, base):
        return self.params.get(base, '')

    def set_ptt(self, on):
        if self.link:
            self.link.set_ptt(on); self.ptt = on

    def tune(self):
        if self.link:
            self.link.tune()

    def send_cw(self, text, wpm=None):
        # Key CW text through the K3 keyer with the plain BLANK form, 'KY text;'. (The
        # 'W' wait form delays the K3's replies, which stalled our TQ polls and broke the
        # TX indication, so we don't use it.) The K3 keyer buffer holds 24 chars and
        # SILENTLY DISCARDS a 'KY ' sent while it's still full -- that was the "button
        # pressed but nothing happened". So we serialize on a per-radio lock AND hold that
        # lock for the time the message takes to play: a macro (or function key) pressed
        # while another is still sounding waits and then keys into an EMPTY buffer instead
        # of being dropped. Long text is split on word boundaries into <=24-char pieces,
        # pacing each so the buffer drains. It runs on a daemon thread so the GUI never
        # stalls; the Stop button sends 'KY @;' directly (not through this lock) to abort.
        if not self.link:
            return
        text = (text or '').upper().strip()
        if not text:
            return
        w = max(8, min(99, int(wpm))) if wpm else None

        def worker():
            with self._cw_tx_lock:
                try:
                    if w:
                        self.send(f'KS{w:03d};')
                    speed = w or 25
                    rest = text
                    while rest:
                        if len(rest) <= 24:
                            piece, rest = rest, ''
                        else:
                            cut = rest.rfind(' ', 0, 25)
                            if cut <= 0:
                                cut = 24
                            piece, rest = rest[:cut], rest[cut:].lstrip()
                        self.send(f'KY {piece};')
                        # ~12 dit-units/char at this WPM. Wait for this piece to (mostly)
                        # play before releasing the lock or sending the next piece, so the
                        # buffer is clear for whatever comes next -- the next queued macro,
                        # or this message's next piece. This is what makes back-to-back and
                        # during-send presses land instead of being dropped.
                        time.sleep(max(0.05, len(piece) * 12.0 / speed * 0.92))
                except Exception:
                    pass
        threading.Thread(target=worker, daemon=True).start()

    def send_text_cw(self, text, wpm=None):
        """Send macro text as real-time key edges over RemoteRig channel 05 -- the same
        loss-tolerant path the paddle and Test Key use -- instead of the K3's KY command.
        On a remote link a 'KY text;' is one (or a few) fire-and-forget UDP packets, so a
        short macro that is a single packet silently vanishes if that packet is lost; an
        edge stream degrades gracefully instead.

        CRITICAL: each edge is delivered IN REAL TIME on a timing grid -- key down at the
        element's start, key up after the element -- exactly like the Test Key and the
        paddle. (An earlier version sent both edges at once, with the key-up stamped a
        whole element into the future; that overran the radio-end jitter buffer so the
        radio never keyed cleanly -- no RF, no sidetone. This is the fix.) Because the
        radio keys normally, its own CW sidetone comes back over the link just as it does
        for the paddle. PARIS timing (1.2/wpm per unit). Stop aborts it."""
        if not self.link:
            return
        text = (text or '').upper().strip()
        if not text:
            return
        w = max(8, min(99, int(wpm))) if wpm else 25
        self._cw_text_abort.clear()

        def wait_until(target):
            # Precise wait: sleep most of it, then busy-spin the last ~1.5 ms so OS
            # timer coalescing can't jitter an element's length (the cause of the
            # occasional stutter/mangle). Same trick the iambic keyer uses.
            while True:
                dt = target - time.perf_counter()
                if dt <= 0:
                    return
                time.sleep(dt - 0.0015 if dt > 0.003 else 0)

        def worker():
            with self._cw_tx_lock:
                try:
                    self.set_cw_wpm(w)               # make the packet's dit hint match
                except Exception:
                    pass
                unit = 1.2 / w                       # one dit-unit, seconds (PARIS)
                t = time.perf_counter() + 0.02       # grid origin, a hair ahead
                try:
                    for ch in text:
                        if self._cw_text_abort.is_set() or not self.connected:
                            break
                        if ch == ' ':
                            t += unit * 4            # +4 -> 7-unit word gap (3 already added)
                            continue
                        code = MORSE.get(ch)
                        if not code:
                            continue
                        for el in code:
                            if self._cw_text_abort.is_set():
                                break
                            dur = unit * (3 if el == '-' else 1)
                            wait_until(t)             # key DOWN at the element's start
                            self.cw_key(True, at=t)
                            wait_until(t + dur)        # ...hold the element, then key UP
                            self.cw_key(False, at=t + dur)
                            t += dur + unit           # 1-unit intra-character gap
                        t += unit * 2                 # make the inter-character gap 3 units
                except Exception:
                    pass
                finally:
                    try:
                        # Final key-up. The link commits it with trailing ups (its flush)
                        # so the last element can't hang -- same path the paddle now uses.
                        self.cw_key(False)
                    except Exception:
                        pass
        threading.Thread(target=worker, daemon=True).start()

    def stop_cw_text(self):
        """Abort channel-05 text keying (the Stop button) and drop the key."""
        self._cw_text_abort.set()
        try:
            self.cw_key(False)
        except Exception:
            pass

    def cw_key(self, down, at=None):
        """Forward a key edge to the radio over RemoteRig channel 05. `at` is the
        edge's intended perf_counter time, so the software keyer's element spacing
        survives send-side jitter (see RrcLink.cw_key). Used by the paddle/MIDI/
        Vail keyer, the Test Key, and send_text_cw(), as opposed to send_cw() which
        types text through the K3's own KY keyer."""
        if self.link and self.connected:
            self.link.cw_key(down, at)

    def set_cw_wpm(self, wpm):
        """Tell the keying channel the current speed; it rides in the channel-05
        keying fields (wpm + dit-ms) the radio uses to reproduce timing."""
        if self.link:
            try:
                self.link.cw_wpm = max(5, min(99, int(wpm)))
            except (ValueError, TypeError):
                pass

    def set_cw_key_delay(self, ms):
        """Set the radio-end keying jitter-buffer depth (ms) sent in every channel-05
        keying packet -- the software equivalent of the control RRC's 'Key delay'."""
        if self.link:
            try:
                self.link.set_cw_key_delay(ms)
            except (ValueError, TypeError, AttributeError):
                pass

    def close(self):
        if self.link:
            try:
                self.link.close()
            except Exception:
                pass
            self.link = None
        self.connected = False
        # Drop cached CAT state so the NEXT connect re-queries everything from
        # that radio -- otherwise reconnecting to a different K3 keeps the prior
        # rig's values (e.g. CW sidetone pitch) because _request_initial skips
        # params it already has.
        self.params.clear()


class Capitals(QValidator):
    """Call signs: whatever is typed or pasted into the field becomes capitals."""
    def validate(self, text, pos):
        caps = ''.join(c.upper() if len(c.upper()) == 1 else c for c in text)     # (as long as it was: the cursor stays)
        return QValidator.State.Acceptable, caps, pos


class SmoothBar(QProgressBar):
    """A meter bar whose fill eases toward its target each UI tick instead of
    snapping, so the coarse, intermittent power/ALC readings the K3 sends (a
    0-12 / 0-7 bargraph, polled a few times a second) move smoothly. Call
    set_target() when a reading arrives and ease() on a fast timer; the text is
    formatted from the eased value by textfn. A higher internal scale gives the
    bar finer steps than the radio's raw bargraph."""

    def __init__(self, disp_max, scale, textfn, idle='—', rise=0.45, fall=0.22):
        super().__init__()
        self.scale = scale
        self.textfn = textfn
        self.idle = idle
        self.rise, self.fall = rise, fall
        self._disp = 0.0
        self._tgt = 0.0
        self._active = False
        self._last_i = -1
        self._last_fmt = None
        self.setRange(0, int(round(disp_max * scale)))
        self.setTextVisible(True)
        self.setFixedHeight(16)
        self.setFormat(idle)
        self.setStyleSheet(
            'QProgressBar { border: 1px solid #777; border-radius: 3px; text-align: center; }'
            'QProgressBar::chunk { background-color: #1e88e5; }')

    def set_disp_max(self, disp_max):
        m = int(round(disp_max * self.scale))
        if m != self.maximum():
            self.setRange(0, m)

    def set_target(self, disp_value):
        # Render immediately on each new reading (the ~4 Hz meter poll) rather than
        # animating toward it on a 20 fps timer. The per-tick easing repainted the
        # bar through many sub-steps on the GUI thread, which starved the Python
        # audio callback (heard as hash during transmit, only on the main tab where
        # the bars are visible). The peak-hold in the BG handler already smooths the
        # value, so poll-rate updates look fine and paint ~5x less often.
        self._tgt = max(0.0, float(disp_value)) * self.scale
        self._active = True
        self._render()

    def reset(self):
        self._tgt = 0.0
        self._active = False
        self._render()

    def _render(self):
        self._disp = self._tgt
        i = int(round(self._disp))
        fmt = self.textfn(self._disp / self.scale) if (self._active or self._disp >= 0.5) else self.idle
        if i != self._last_i or fmt != self._last_fmt:   # repaint only on a real change
            self._last_i, self._last_fmt = i, fmt
            self.setValue(i)
            self.setFormat(fmt)

    def ease(self):          # retained as a harmless alias (no per-tick animation now)
        self._render()


# ---- main window ------------------------------------------------------------
class K3Panel(QWidget):
    nr_status_sig = pyqtSignal(str)                 # NR calibration status (worker->GUI)
    sig_midi_ptt = pyqtSignal(bool)                 # HaliKey PTT note (keyer thread -> GUI)
    nr_enabled_sig = pyqtSignal(bool)              # reflect NR enable in the checkbox
    nr_busy_sig = pyqtSignal(bool)                 # Calibrate button enabled (worker->GUI)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'K3 Remote (RemoteRig) v{__version__}')
        self.settings = QSettings('K3Panel', 'K3Panel')
        self.radio = K3Radio()
        self.audio = None
        self.bridge = None                         # CAT bridge (WSJT-X/FreeDV/loggers)
        self.tci = None                            # TCI server (WSJT-X/WSJT-Z/JTDX)
        self.cw_macros = None                      # CW macros pop-out window
        self.keyer = None                          # MIDI/Vail keyer (vailkeyer.MidiKeyer)
        self._iambic = None                        # software iambic keyer (HaliKey paddle)
        self._sidetone = None                      # local keyer sidetone (Sidetone)
        self._sidetone_wanted = False              # keep rebuilding it on device changes
        self._sidetone_level = 0.0
        self._sidetone_hz = 600
        self.spot = None                           # local zero-beat Spot tone
        self._saved_ml = None                      # K3 CW sidetone level saved while muted
        self._ml_class = None                      # mode class the monitor was last set up for
        self._ml_due = None                        # for CW, once in it: 'mute', or a level to restore
        self._shutting_down = False                # app close vs. CW-window close
        self._cur_mode_class = None                # 'cw'/'ssb'/'data'/'amfm' for keying
        self._mode_a_want = None                   # mode we asked VFO A to be (verify/retry)
        self._mode_a_tries = 0                     # re-assert attempts left if it won't take
        self._resyncing = False                    # guard: Resync in progress (teardown->re-INVITE)
        self._lost_warned = False                  # a 'connection lost' popup is showing
        self._lost_box = None
        # Per-mode bandwidth memory ('cw'/'ssb'/'data' -> last Hz), persisted. On a
        # mode change the mode's remembered BW is restored (its default the first
        # time). Applied only once the MD change is CONFIRMED, so the radio's own
        # per-mode filter recall / MD re-assert can't clobber it (see _settle_a_mode).
        self._bw_mem = {}
        for cls in ('cw', 'ssb', 'data'):
            v = self.settings.value(f'bwmem_{cls}', None)
            try:
                if v is not None:
                    self._bw_mem[cls] = int(v)
            except (ValueError, TypeError):
                pass
        self._settle_pending = False               # a VFO-A mode change awaiting confirm
        self._settle_bw = None                     # BW (Hz) to apply once confirmed
        self._settle_cls = None                    # class whose center to apply once confirmed
        try:
            self._cw_wpm = int(self.settings.value('cw_wpm', 26))   # keyer speed, persisted
        except (ValueError, TypeError):
            self._cw_wpm = 26
        try:
            # Radio-end keying jitter buffer (ms), persisted. 100 is a safe default
            # for a remote link; raise it if CW garbles, lower it for less latency.
            self._cw_key_delay = max(0, min(250, int(self.settings.value('cw_key_delay', 100))))
        except (ValueError, TypeError):
            self._cw_key_delay = 100
        # TX metering state machine. We DWELL on one meter (TM0=power, TM1=ALC)
        # for several ticks and ignore BG for a few ticks after each TM switch,
        # so a slow BG reply from a long-haul remote link can't be routed to the
        # wrong meter (which otherwise swaps power <-> ALC).
        self._m_state = 'PWR'                      # 'PWR' (TM0) or 'ALC' (TM1)
        self._m_settle = 0                         # ticks to ignore BG after a TM switch
        self._m_dwell = 0                          # ticks left in the current meter state
        self._tq_tx = False                        # radio-reported transmit state (TQ)
        self._was_tx = False
        self._pwr_bars = 0                          # last forward-power bargraph reading
        self._tx_start = 0.0                        # monotonic time TX began (SWR settle)
        self._rit_off = 0                          # RIT/XIT offset in Hz
        self._rit_step = 10                        # Hz per +/- click or wheel notch
        self._presence_timer = None                # WSJT-X Heartbeat/Status emitter
        self.powermate = None                      # Griffin PowerMate knob (lazy)
        self.shuttle_knob = None                   # Contour ShuttleXpress (lazy)
        self._knob_fine = False                    # True while the knob button is held
        self._knob_turned = False                  # rotation seen during a button hold
        self._knob_press_t = 0.0
        self._sx_active = 0                        # the ShuttleXpress button chosen last
        self._shuttle_timer = None                 # drives variable-speed ring tuning
        self._shuttle_rate = 0
        self._shuttle_ticks = 0
        self._shuttle_func = 'vfoa'    # which function the ShuttleXpress jog/ring drives
        self._connect_btns = []
        self._vox_keyed = False                    # True while VOX is holding the radio keyed
        self._vox_deadline = 0.0                   # hang timer
        # ATU in-line/bypass is not readable over CAT, so we track it ourselves
        # and remember it between runs.
        self._atu_inline = self.settings.value('atu_inline', 'true') in (True, 'true')
        try:
            self._ant = 2 if int(self.settings.value('ant', 1)) == 2 else 1
        except (ValueError, TypeError):
            self._ant = 1

        self.radio.sig_state.connect(self.on_state)
        self.radio.sig_param.connect(self.on_param)
        self.radio.sig_log.connect(lambda m: self.status.setText(str(m)))

        self._build_ui()
        self._restore_settings()

        self.meter_timer = QTimer(self)
        self.meter_timer.timeout.connect(self._poll_meter)
        self.meter_timer.start(250)   # always runs; in "Off" it polls only TQ (TX/RX)

        self.vox_timer = QTimer(self)              # fast: mic level + VOX decision
        self.vox_timer.timeout.connect(self._vox_tick)
        self.vox_timer.start(50)

        self.watchdog_timer = QTimer(self)         # link health: no CAT replies -> lost
        self.watchdog_timer.timeout.connect(self._conn_watchdog)
        self.watchdog_timer.start(1000)

        # (No meter-animation timer: PWR/ALC now render on each poll in set_target,
        # so the bars paint ~4x/s instead of 20x/s -- that repaint load on the GUI
        # thread was starving the audio callback and causing the transmit hash.)

        # HaliKey PTT (note 31) arrives on the MIDI callback thread; marshal it
        # onto the GUI thread before touching the radio/PTT button.
        self.sig_midi_ptt.connect(self._midi_ptt)

    def _midi_ptt(self, down):
        if not self.radio.connected:
            return
        if self.ptt_btn.isChecked() != down:
            self.ptt_btn.blockSignals(True); self.ptt_btn.setChecked(down); self.ptt_btn.blockSignals(False)
        self.radio.set_ptt(down)
        self._update_vfo_highlight()

    def start_sidetone(self, level, hz):
        """Want a local keyer sidetone at this slider setting/pitch, on the selected
        output device. `level` is the 0..1 slider fraction; it is run through a
        perceptual taper to an amplitude. level<=0 means none. The 'wanted' state
        lets it be rebuilt on an output-device change even if the current stream
        failed to open."""
        self._sidetone_wanted = level > 0
        self._sidetone_level = _audio_taper(level)
        self._sidetone_hz = hz
        self._build_sidetone()

    def _build_sidetone(self):
        if self._sidetone is not None:
            self._sidetone.stop()
            self._sidetone = None
        if not self._sidetone_wanted:
            return
        dev = self.out_combo.currentData() if hasattr(self, 'out_combo') else None
        try:
            self._sidetone = Sidetone(hz=self._sidetone_hz, device=dev, level=self._sidetone_level)
            self._sidetone.start()
        except Exception as e:
            self._sidetone = None
            self.status.setText(f'Local sidetone unavailable: {e}')

    def stop_sidetone(self):
        self._sidetone_wanted = False
        if self._sidetone is not None:
            self._sidetone.stop()
            self._sidetone = None

    def sidetone_key(self, down, at=None):
        """Route a keyer sidetone edge to the CURRENT sidetone stream. The keyer
        calls this (not the Sidetone object directly) so that rebuilding the stream
        on an output-device change is transparent to it. `at` is the edge's intended
        perf_counter time, so the sidetone can place it at the exact sample."""
        st = self._sidetone
        if st is not None:
            st.key(down, at)

    def sidetone_set_level(self, level):
        """`level` is the 0..1 slider fraction; apply the same perceptual taper."""
        self._sidetone_wanted = level > 0
        self._sidetone_level = _audio_taper(level)
        if self._sidetone is not None:
            self._sidetone.set_level(self._sidetone_level)

    def sidetone_set_pitch(self, hz):
        self._sidetone_hz = hz
        if self._sidetone is not None:
            self._sidetone.set_pitch(hz)

    def _kick_af_gain(self):
        """Bump the AF gain a few counts and back, so receive audio comes up on
        connect without having to move the slider by hand (the RRC/K3 often stays
        silent until the control is actually moved). Ends on the wanted level."""
        if not self.radio.connected:
            return
        v = self.af.value()
        self.radio.send(f'AG{min(255, v + 12):03d};')    # nudge up (a clear move)
        QTimer.singleShot(400,
            lambda: self.radio.send(f'AG{v:03d};') if self.radio.connected else None)

    def stop_software_keyer(self):
        if self._iambic is not None:
            self._iambic.stop()
            self._iambic = None
        self.stop_sidetone()

    # ---------- top-level layout ----------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        self.tabs = QTabWidget()
        self.radio_tab = self._radio_tab()
        self.receive_tab = self._receive_tab()
        self.transmit_tab = self._transmit_tab()
        self.audio_tab = self._audio_tab()
        self.knobs_tab = self._knobs_tab()
        self.bridge_tab = self._bridge_tab()
        self.server_tab = self._server_tab()
        self.tabs.addTab(self.radio_tab, 'Radio')
        self.tabs.addTab(self.receive_tab, 'Receive')
        self.tabs.addTab(self.transmit_tab, 'Transmit')
        self.tabs.addTab(self.audio_tab, 'Audio')
        self.tabs.addTab(self.knobs_tab, 'Knobs')
        self.tabs.addTab(self.bridge_tab, 'Bridge')
        self.tabs.addTab(self.server_tab, 'Server')
        root.addWidget(self.tabs)

        root.addLayout(self._bottom_strip())      # Power + Connect, under the tabs
        self.status = QLabel('Not connected.')
        root.addWidget(self.status)

        # Space bar toggles PTT (voice PTT mode only). It still types normally in
        # a text field; elsewhere it keys/unkeys like clicking the PTT button.
        self._ptt_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._ptt_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._ptt_shortcut.activated.connect(self._space_ptt)

    def _space_ptt(self):
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            fw.insert(' '); return                 # keep space working in text fields
        if isinstance(fw, QComboBox) and fw.isEditable() and fw.lineEdit() is not None:
            fw.lineEdit().insert(' '); return
        if self.ptt_btn.isEnabled():
            self.ptt_btn.click()                   # toggles + fires _on_ptt

    def _bottom_strip(self):
        bar = QHBoxLayout()
        self.led = QLabel(); self.led.setFixedSize(16, 16); self._set_led('grey')
        self.connect_btn = QPushButton('Connect'); self.connect_btn.clicked.connect(self.toggle_connect)
        self._connect_btns.append(self.connect_btn)
        bar.addWidget(self.led)
        bar.addWidget(QLabel('POWER'))
        bar.addStretch(1)
        self.active_profile_lbl = QLabel('')
        self.active_profile_lbl.setStyleSheet('color: gray;')
        bar.addWidget(self.active_profile_lbl)
        bar.addStretch(1)
        bar.addWidget(self.connect_btn)
        return bar

    def _update_active_profile_label(self):
        name = (self.profile_combo.currentText().strip()
                if hasattr(self, 'profile_combo') else '')
        self.active_profile_lbl.setText(f'Profile: {name}' if name else '')

    # ---------- Radio tab ----------
    def _radio_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(2, 1, 2, 1); lay.setSpacing(2)
        lay.addWidget(self._vfo_group())
        lay.addWidget(self._mode_band_group())
        lay.addWidget(self._meter_gain_group())
        lay.addWidget(self._noise_group())
        lay.addWidget(self._tx_group())
        # no trailing stretch: the TX group (with the power slider) sits flush
        # above the status bar instead of leaving a gap at the bottom.
        return w

    def _noise_group(self):
        g = QGroupBox('Noise')
        grid = QGridLayout(g)
        # SSNR enable at the left, noise blanker just to its right.
        self.nr_chk = QCheckBox('SSNR'); self.nr_chk.toggled.connect(self._on_nr_toggle)
        self.nr_chk.setToolTip('Spectral-subtraction noise reduction (all modes).')
        grid.addWidget(self.nr_chk, 0, 0)
        self.nb_btn = QPushButton('NB'); self.nb_btn.setCheckable(True); self.nb_btn.setFixedWidth(50)
        self.nb_btn.setToolTip('Radio noise blanker on/off (NB). Its level is set at the '
                               'radio (NL).')
        self.nb_btn.clicked.connect(lambda on: self.radio.send(f'NB{1 if on else 0};'))
        grid.addWidget(self.nb_btn, 0, 1)
        # Level label immediately left of its pull-down.
        grid.addWidget(QLabel('Level'), 0, 2, Qt.AlignmentFlag.AlignRight)
        self.nr_level = QComboBox()
        for i in range(1, 21):
            self.nr_level.addItem(str(i), i)
        self.nr_level.setToolTip('1–20. Gentle at the low end: SSB ~1–3, CW ~4–8, 20 extreme.')
        self.nr_level.setCurrentText(str(int(self.settings.value('nr_level', 4) or 8)))
        self.nr_level.activated.connect(lambda _=0: self._on_nr_level())
        grid.addWidget(self.nr_level, 0, 3)
        # Offset label immediately left of its pull-down.
        grid.addWidget(QLabel('Offset'), 0, 4, Qt.AlignmentFlag.AlignRight)
        self.nr_offset = QComboBox()
        for hz in (1000, 1250, 1350, 1450, 1550, 1650, 1750, 2000):
            self.nr_offset.addItem(f'+{hz / 1000:.2f} kHz', hz)
        for hz in (1000, 1250, 1350, 1450, 1550, 1650, 1750, 2000):
            self.nr_offset.addItem(f'−{hz / 1000:.2f} kHz', -hz)
        self.nr_offset.setToolTip('QSY offset for noise calibration. Odd values (1.25–1.75 kHz) '
                                  'are less likely to land on a signal.')
        saved = int(self.settings.value('nr_offset_hz', 1250) or 1250)
        i = self.nr_offset.findData(saved)
        self.nr_offset.setCurrentIndex(i if i >= 0 else self.nr_offset.findData(1250))
        self.nr_offset.activated.connect(
            lambda _=0: self.settings.setValue('nr_offset_hz', self.nr_offset.currentData()))
        grid.addWidget(self.nr_offset, 0, 5)
        # Calibrate + Resync + status on the next row (one strip, so adding the
        # Resync button doesn't change the column widths above it).
        self.nr_cal_btn = QPushButton('Calibrate')
        self.nr_cal_btn.setToolTip('Briefly QSY off frequency, sample the band noise, and return.')
        self.nr_cal_btn.clicked.connect(self._on_nr_calibrate)
        self.resync_btn = QPushButton('Resync')
        self.resync_btn.setToolTip('Re-establish the audio session (a fresh RemoteRig connection) '
                                   'in one click, keeping the CAT bridge up so a logging program '
                                   'stays connected. Use if the audio level or character changes '
                                   'after an ATU tune or a CAT client connects.')
        self.resync_btn.clicked.connect(self._resync_audio)
        self.nr_status = QLabel('Not calibrated.'); self.nr_status.setStyleSheet('color: gray;')
        self.nr_status.setWordWrap(True)
        crow = QHBoxLayout()
        crow.addWidget(self.nr_cal_btn); crow.addWidget(self.resync_btn)
        crow.addWidget(self.nr_status, 1)
        grid.addLayout(crow, 1, 0, 1, 6)
        self.nr_status_sig.connect(self.nr_status.setText)
        self.nr_enabled_sig.connect(self._reflect_nr_enabled)
        self.nr_busy_sig.connect(self.nr_cal_btn.setEnabled)
        return g

    def _vfo_group(self):
        g = QGroupBox('VFO')
        grid = QGridLayout(g)
        taga = QLabel('VFO A'); tagb = QLabel('VFO B')
        for t in (taga, tagb):
            t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.vfoa = FrequencyDisplay(22); self.vfob = FrequencyDisplay(22)
        self.vfoa.freqChanged.connect(lambda hz: self.radio.send(f'FA{hz:011d};'))
        self.vfob.freqChanged.connect(lambda hz: self.radio.send(f'FB{hz:011d};'))
        self.enta = QLineEdit(); self.enta.setPlaceholderText('A MHz → Enter')
        self.enta.returnPressed.connect(lambda: self._set_freq(self.enta, 'FA'))
        self.entb = QLineEdit(); self.entb.setPlaceholderText('B MHz → Enter')
        self.entb.returnPressed.connect(lambda: self._set_freq(self.entb, 'FB'))

        a2b = QPushButton('A ▶ B'); a2b.clicked.connect(self._a_to_b)
        b2a = QPushButton('B ▶ A'); b2a.clicked.connect(self._b_to_a)
        swap = QPushButton('A ◀▶ B'); swap.clicked.connect(self._swap_ab)

        grid.addWidget(taga, 0, 0); grid.addWidget(tagb, 0, 1)
        grid.addWidget(self.vfoa, 1, 0); grid.addWidget(self.vfob, 1, 1)
        grid.addWidget(self.enta, 2, 0); grid.addWidget(self.entb, 2, 1)
        btns = QHBoxLayout(); btns.addWidget(a2b); btns.addWidget(swap); btns.addWidget(b2a)
        grid.addLayout(btns, 3, 0, 1, 2)
        return g

    def _mode_box(self):
        box = QComboBox()
        for name, code in MODES:
            box.addItem(name, code)
        return box

    def _bw_box(self):
        box = QComboBox()
        for hz in BW_PRESETS:
            box.addItem(f'{hz} Hz', hz)
        return box

    def _mode_band_group(self):
        g = QGroupBox('Mode / Band / Filter')
        grid = QGridLayout(g)
        rlabel = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self.mode_box = self._mode_box()
        self.mode_box.activated.connect(self._on_mode_a_changed)
        self.band_box = QComboBox()
        for name, num in BANDS:
            self.band_box.addItem(name, num)
        self.band_box.activated.connect(lambda: self._after_change(f'BN{self.band_box.currentData():02d};'))
        self.bw_box = self._bw_box()
        self.bw_box.activated.connect(self._apply_bw)
        grid.addWidget(QLabel('A: Mode'), 0, 0); grid.addWidget(self.mode_box, 0, 1)
        grid.addWidget(QLabel('BW'), 0, 2, 1, 1, rlabel); grid.addWidget(self.bw_box, 0, 3)
        grid.addWidget(QLabel('Band'), 0, 4, 1, 1, rlabel); grid.addWidget(self.band_box, 0, 5)
        # VFO B mode / bandwidth (MD$ / BW$)
        self.mode_box_b = self._mode_box()
        self.mode_box_b.activated.connect(self._on_mode_b_changed)
        self.bw_box_b = self._bw_box()
        self.bw_box_b.activated.connect(self._apply_bw_b)
        grid.addWidget(QLabel('B: Mode'), 1, 0); grid.addWidget(self.mode_box_b, 1, 1)
        grid.addWidget(QLabel('BW'), 1, 2, 1, 1, rlabel); grid.addWidget(self.bw_box_b, 1, 3)
        # keep the label columns tight to their drop-downs
        grid.setColumnStretch(1, 1); grid.setColumnStretch(3, 1); grid.setColumnStretch(5, 1)
        for c in (0, 2, 4):
            grid.setColumnStretch(c, 0)
        # small "CW" button, tucked in line with the VFO B mode/bandwidth row
        self.macros_btn = QPushButton('CW'); self.macros_btn.setFixedWidth(46)
        self.macros_btn.setToolTip('Open the CW window: macros, keyer speed, sidetone, QSK, APF '
                                   'and keying device. Opens automatically when VFO A is set to CW.')
        self.macros_btn.clicked.connect(self._open_cw_macros)
        grid.addWidget(self.macros_btn, 1, 4, 1, 1, Qt.AlignmentFlag.AlignLeft)
        self.rit_btn = QPushButton('RIT'); self.rit_btn.setCheckable(True); self.rit_btn.setFixedWidth(46)
        self.rit_btn.clicked.connect(lambda on: self._rit_xit('RT', on))
        self.xit_btn = QPushButton('XIT'); self.xit_btn.setCheckable(True); self.xit_btn.setFixedWidth(46)
        self.xit_btn.clicked.connect(lambda on: self._rit_xit('XT', on))
        self.rit_off = QLabel('0 Hz'); self.rit_off.setFixedWidth(74)
        self.rit_off.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rit_off.setToolTip('RIT/XIT offset. Scroll the wheel here, or use − / +, '
                                'to shift the receive pitch (10 Hz per step). Adjusting '
                                'it engages RIT automatically.')
        self.rit_off.installEventFilter(self)      # mouse-wheel tunes the offset
        dn = QPushButton('−'); dn.setFixedWidth(28); dn.clicked.connect(lambda: self._rit_bump(-1))
        up = QPushButton('+'); up.setFixedWidth(28); up.clicked.connect(lambda: self._rit_bump(1))
        for b in (dn, up):                          # hold to ramp the offset quickly
            b.setAutoRepeat(True); b.setAutoRepeatDelay(300); b.setAutoRepeatInterval(60)
            b.setToolTip('Shift RX pitch by 10 Hz (hold to ramp). Engages RIT automatically.')
        clr = QPushButton('Clr'); clr.setFixedWidth(40); clr.clicked.connect(self._rit_clear)
        clr.setToolTip('Zero the RIT/XIT offset (RC).')
        self.split_btn = QPushButton('Split'); self.split_btn.setCheckable(True); self.split_btn.setFixedWidth(50)
        self.split_btn.clicked.connect(self._on_split)
        self.spot_btn = QPushButton('Spot'); self.spot_btn.setCheckable(True); self.spot_btn.setFixedWidth(50)
        self.spot_btn.setToolTip('Play a local tone at the CW pitch, for zero-beat tuning. '
                                 'Toggles on/off; does not key the radio.')
        self.spot_btn.toggled.connect(self._toggle_spot)
        row = QHBoxLayout()
        for wdg in (self.rit_btn, self.xit_btn, dn, self.rit_off, up, clr, self.split_btn, self.spot_btn):
            row.addWidget(wdg)
        row.addStretch(1)
        grid.addLayout(row, 2, 0, 1, 6)

        # (USB-knob controls live on the Knobs tab.)
        return g

    def _bar(self, rng, fmt):
        b = QProgressBar(); b.setRange(0, rng); b.setTextVisible(True); b.setFormat(fmt)
        b.setFixedHeight(16)
        b.setStyleSheet(
            'QProgressBar { border: 1px solid #777; border-radius: 3px; text-align: center; }'
            'QProgressBar::chunk { background-color: #1e88e5; }')
        return b

    def _meter_gain_group(self):
        g = QGroupBox('Meters / Gain')
        grid = QGridLayout(g); grid.setVerticalSpacing(3)
        self.s_meter = self._bar(21, 'S —')        # RX, from SM
        # Power and ALC ease smoothly toward each new reading (SmoothBar), driven
        # by the fast meter-ease timer, so they don't jump between coarse bargraph
        # samples. scale=10 gives the bar finer steps than the K3's raw 0-12 / 0-7.
        self.pwr_meter = SmoothBar(12, 10, lambda w: f'PWR ~{int(round(w))} W', idle='PWR —')
        self.alc_meter = SmoothBar(7, 10, lambda b: f'ALC {int(round(b))}/7', idle='ALC —')
        self.swr_meter = self._bar(40, 'SWR —')    # TX, from SW (1.0-5.0:1)
        grid.addWidget(self.s_meter, 0, 0); grid.addWidget(self.pwr_meter, 0, 1)
        grid.addWidget(self.alc_meter, 1, 0); grid.addWidget(self.swr_meter, 1, 1)
        self.af = QSlider(Qt.Orientation.Horizontal); self.af.setRange(0, 255)
        self.af.sliderReleased.connect(lambda: self.radio.send(f'AG{self.af.value():03d};'))
        self.rf = QSlider(Qt.Orientation.Horizontal); self.rf.setRange(0, 250)
        self.rf.sliderReleased.connect(lambda: self.radio.send(f'RG{self.rf.value():03d};'))
        self.af.setToolTip('Radio AF gain (AG) at the REMOTE K3 -- sets the audio level '
                           'into the RemoteRig encoder. Too high overdrives/clips the stream '
                           'at the source (no local control can undo that); keep it moderate '
                           '(~50%) and use Volume below to set your listening level.')
        grid.addWidget(QLabel('AF'), 3, 0); grid.addWidget(self.af, 3, 1)
        grid.addWidget(QLabel('RF'), 4, 0); grid.addWidget(self.rf, 4, 1)
        # Local playback volume, mirrored from the Audio tab, so AF (radio-side)
        # and Volume (local) sit together where you operate. Soft-limited, so
        # boosting here is clean. Kept in step with the Audio-tab slider.
        self.vol_r = QSlider(Qt.Orientation.Horizontal); self.vol_r.setRange(0, 10)
        self.vol_r.setSingleStep(1); self.vol_r.setPageStep(1)
        self.vol_r.setTickInterval(1); self.vol_r.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.vol_r.setToolTip('LOCAL playback level only -- does not touch the radio. '
                              '0 = off, 5 = unity (0 dB), 10 = max (+10 dB); 2 dB per step.')
        self.vol_lbl_r = QLabel('0 dB')
        self.vol_r.valueChanged.connect(self._on_volume)
        self.vol_r.setValue(self.VOL_DEFAULT)
        grid.addWidget(QLabel('Vol'), 2, 0); grid.addWidget(self.vol_r, 2, 1); grid.addWidget(self.vol_lbl_r, 2, 2)
        # RX front end: preamp (PA) and 10 dB attenuator (RA)
        self.pre_btn = QPushButton('Preamp'); self.pre_btn.setCheckable(True)
        self.pre_btn.setToolTip('RX preamplifier on/off (PA).')
        self.pre_btn.clicked.connect(lambda on: self.radio.send(f'PA{1 if on else 0};'))
        self.att_btn = QPushButton('Atten'); self.att_btn.setCheckable(True)
        self.att_btn.setToolTip('RX 10 dB attenuator on/off (RA).')
        self.att_btn.clicked.connect(lambda on: self.radio.send(f'RA{"01" if on else "00"};'))
        self.ptt_btn = QPushButton('PTT'); self.ptt_btn.setCheckable(True)
        self.ptt_btn.setToolTip('Manual transmit (voice PTT mode only). Click or press the '
                                'space bar to key; again to unkey.')
        self.ptt_btn.clicked.connect(self._on_ptt)
        # TX meter source. The K3 has ONE shared meter; rapidly switching it
        # between power and ALC fights a connected CAT client (WSJT-X) over the
        # radio's single meter selector. Lock it to ALC (to set the WSJT-X drive
        # level) or Power to stop the switching. Kept inline to save vertical space.
        self.meter_src = QComboBox()
        self.meter_src.addItem('Auto', 'auto')
        self.meter_src.addItem('PWR', 'PWR')
        self.meter_src.addItem('ALC', 'ALC')
        self.meter_src.addItem('Off', 'off')
        self.meter_src.setToolTip('TX meter to read while transmitting. With WSJT-X (or any CAT '
                                  'client) connected, lock to ALC or Power so k3panel stops '
                                  'switching the radio\'s shared meter. "Off" stops ALL meter '
                                  'polling (TQ/BG/SM/SW) and updates -- set your levels, then '
                                  'switch to Off for the cleanest possible audio.')
        self.meter_src.activated.connect(lambda _=0: self._on_meter_src())
        frow = QHBoxLayout()
        frow.addWidget(self.pre_btn); frow.addWidget(self.att_btn)
        frow.addWidget(QLabel('Mtr')); frow.addWidget(self.meter_src)
        frow.addStretch(1); frow.addWidget(self.ptt_btn)
        grid.addLayout(frow, 5, 0, 1, 2)
        return g

    def _on_meter_src(self):
        src = self.meter_src.currentData()
        self.settings.setValue('meter_src', src); self.settings.sync()
        self._m_state = ''                            # force the poll loop to re-assert TM
        self._m_settle = 0
        if src == 'off':
            # Stop the heavy meter queries/updates (BG/SM/SW) -- those replies are
            # the Python work that ticked the audio. The poll timer keeps running so
            # the tiny TQ (TX/RX) query continues and the VFO still lights on transmit
            # (see _poll_meter); the meters themselves go idle.
            self._clear_meters_idle()

    def _clear_meters_idle(self):
        self._was_tx = False; self._pwr_bars = 0
        self._pwr_hold = 0.0; self._alc_hold = 0.0
        self.pwr_meter.reset(); self.alc_meter.reset()
        self.s_meter.setValue(0); self.s_meter.setFormat('S —')
        self.swr_meter.setValue(0); self.swr_meter.setFormat('SWR —')
        if self.tci is not None:
            self.tci.meter = (0.0, 0.0)

    def _tx_group(self):
        g = QGroupBox('Transmit')
        grid = QGridLayout(g)
        self.send_mode_btn = QPushButton('PTT'); self.send_mode_btn.setCheckable(True)
        self.send_mode_btn.setToolTip('Voice keying mode: VOX (mic keys TX) or PTT (manual). '
                                      'Remembered per mode. The mic never keys TX in CW.')
        self.send_mode_btn.setStyleSheet('background-color: gold; font-weight: bold;')
        self.send_mode_btn.toggled.connect(self._on_send_mode)
        self.tune_btn = QPushButton('Carrier'); self.tune_btn.setCheckable(True)
        self.tune_btn.setToolTip('Key a carrier (SWH16). Click again to stop.')
        self.tune_btn.clicked.connect(self._on_tune)
        self.atutune_btn = QPushButton('ATU Tune')
        self.atutune_btn.setToolTip('Run the internal ATU tune cycle (SWT19).')
        self.atutune_btn.clicked.connect(lambda: self.radio.send('SWT19;'))
        self.atu_btn = QPushButton('ATU ?')
        self.atu_btn.setToolTip('Toggle the ATU in-line / bypass (SWH19).\n'
                                'Right-click to correct the shown state without '
                                'switching the radio.')
        self.atu_btn.clicked.connect(self._on_atu_toggle)
        self.atu_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.atu_btn.customContextMenuRequested.connect(self._atu_menu)
        self.ant_btn = QPushButton('ANT ?')
        self.ant_btn.setToolTip('Switch the K3 antenna (ANT 1 / ANT 2).\n'
                                'Right-click to correct the shown state without '
                                'switching the radio.')
        self.ant_btn.clicked.connect(self._on_ant_toggle)
        self.ant_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.ant_btn.customContextMenuRequested.connect(self._ant_menu)
        self._set_ant_display()
        self.pwr_lbl = QLabel('PWR —')
        self.pwr = QSlider(Qt.Orientation.Horizontal); self.pwr.setRange(0, 110)
        self.pwr.sliderReleased.connect(lambda: self.radio.send(f'PC{self.pwr.value():03d};'))
        self.pwr.valueChanged.connect(lambda v: self.pwr_lbl.setText(f'PWR {v}'))   # live
        r0 = QHBoxLayout()
        for wdg in (self.send_mode_btn, self.tune_btn, self.atutune_btn,
                    self.atu_btn, self.ant_btn):
            r0.addWidget(wdg)
        grid.addLayout(r0, 0, 0, 1, 4)
        grid.addWidget(self.pwr_lbl, 1, 0); grid.addWidget(self.pwr, 1, 1, 1, 3)
        return g

    def _cw_pitch_hz(self):
        """The K3's CW pitch in Hz (CW param is tens of Hz), default 600."""
        try:
            return int(str(self.radio.params.get('CW', '60')).strip()) * 10
        except (ValueError, AttributeError):
            return 600

    def _toggle_spot(self, on):
        if on:
            hz = self._cw_pitch_hz()
            dev = self.out_combo.currentData() if hasattr(self, 'out_combo') else None
            try:
                self.spot = SpotTone(hz=hz, device=dev)
                self.spot.start()
                self.status.setText(f'Spot tone on ({hz} Hz).')
            except Exception as e:
                self.spot = None
                self.status.setText(f'Spot tone unavailable: {e}')
                self.spot_btn.blockSignals(True); self.spot_btn.setChecked(False)
                self.spot_btn.blockSignals(False)
        else:
            if self.spot is not None:
                self.spot.stop(); self.spot = None
            self.status.setText('Spot tone off.')

    def _open_cw_macros(self, auto=False):
        if self.cw_macros is None:
            self.cw_macros = CWMacros(self)
            geom = self.settings.value('cw_geom')
            ver = self.settings.value('cw_layout_ver')
            if geom is not None and str(ver) == str(CWMacros.LAYOUT_VER):
                self.cw_macros.restoreGeometry(geom)       # saved size + position
            else:
                # first run, or the layout shrank since the saved size: fit to the
                # (now smaller) content and place adjacent to the main window.
                self.cw_macros.resize(self.cw_macros.sizeHint())
                fg = self.frameGeometry()
                self.cw_macros.move(fg.right() + 8, fg.top())
        self.cw_macros.show()
        self.cw_macros.raise_()
        if not auto:                                       # don't steal focus on auto-open
            self.cw_macros.activateWindow()
        self.settings.setValue('cw_open', 'true'); self.settings.sync()

    # ---------- Receive tab ----------
    def _receive_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(6)

        agc = QGroupBox('AGC')
        ag = QHBoxLayout(agc)
        self.agc_fast = QPushButton('Fast'); self.agc_fast.setCheckable(True)
        self.agc_slow = QPushButton('Slow'); self.agc_slow.setCheckable(True)
        self.agc_off = QPushButton('Off'); self.agc_off.setCheckable(True)
        self.agc_off.setToolTip('GT000 — if your firmware ignores this, tell me and '
                                'I will switch Off to the front-panel AGC-hold.')
        self.agc_fast.clicked.connect(lambda: self._set_agc(AGC_FAST))
        self.agc_slow.clicked.connect(lambda: self._set_agc(AGC_SLOW))
        self.agc_off.clicked.connect(lambda: self._set_agc(AGC_OFF))
        for b in (self.agc_fast, self.agc_slow, self.agc_off):
            ag.addWidget(b)
        ag.addStretch(1)
        lay.addWidget(agc)

        cen = QGroupBox('Passband center (current mode)')
        cg = QGridLayout(cen)
        self.is_spin = QSpinBox(); self.is_spin.setRange(0, 9999); self.is_spin.setSingleStep(10)
        self.is_spin.setSuffix(' Hz'); self.is_spin.setValue(1500)
        self.is_spin.editingFinished.connect(self._apply_is)
        center_btn = QPushButton('Center'); center_btn.setToolTip('Recenter the passband (IS 9999).')
        center_btn.clicked.connect(self._center_is)
        cg.addWidget(QLabel('Center (IS)'), 0, 0); cg.addWidget(self.is_spin, 0, 1)
        cg.addWidget(center_btn, 0, 2)
        cg.addWidget(QLabel('CW pitch'), 1, 0)
        self.cwpitch_lbl = QLabel('—')
        cg.addWidget(self.cwpitch_lbl, 1, 1)
        note = QLabel('CW pitch is read-only over CAT (set it on the radio).')
        note.setStyleSheet('color: gray;')
        cg.addWidget(note, 1, 2)
        lay.addWidget(cen)

        st = QGroupBox('Sidetone / monitor level')
        sg = QGridLayout(st)
        self.ml = QSlider(Qt.Orientation.Horizontal); self.ml.setRange(0, 60)
        self.ml_lbl = QLabel('—')
        self.ml.valueChanged.connect(lambda v: self.ml_lbl.setText(str(v)))
        self.ml.setToolTip(self.ML_TIP)
        self.ml.sliderReleased.connect(lambda: self.set_monitor(self.ml.value()))
        sg.addWidget(QLabel('Level (ML)'), 0, 0); sg.addWidget(self.ml, 0, 1); sg.addWidget(self.ml_lbl, 0, 2)
        lay.addWidget(st)
        lay.addStretch(1)
        return w

    # ---------- noise reduction ----------
    def _nr(self):
        return self.audio.nr if self.audio else None

    def _reflect_nr_enabled(self, on):
        self.nr_chk.blockSignals(True); self.nr_chk.setChecked(on); self.nr_chk.blockSignals(False)

    def _on_nr_toggle(self, on):
        nr = self._nr()
        if nr is None:
            self.nr_status.setText('Connect first — NR runs on the received audio.')
            self._reflect_nr_enabled(False)
            return
        if on and not nr.calibrated:
            self.nr_status.setText('Calibrate first to build the noise profile.')
        nr.set_enabled(on)

    @staticmethod
    def _nr_params(level):
        # Map the 1–20 user level to (over-subtraction alpha, spectral floor beta).
        # Low levels are gentle with a high floor (preserves signal, esp. low
        # voice frequencies on SSB); high levels subtract harder with a low floor.
        frac = (max(1, min(20, int(level))) - 1) / 19.0        # 0 … 1
        alpha = 0.8 + frac * 2.2                                # 0.8 … 3.0
        beta = 0.28 - frac * 0.25                               # 0.28 … 0.03
        return alpha, beta

    def _on_nr_level(self):
        v = self.nr_level.currentData()
        self.settings.setValue('nr_level', v)
        nr = self._nr()
        if nr:
            nr.set_params(*self._nr_params(v))

    def _on_nr_calibrate(self):
        if self.audio is None or not self.radio.connected:
            self.nr_status.setText('Connect first.')
            return
        self.nr_cal_btn.setEnabled(False)
        threading.Thread(target=self._nr_calibrate_worker, daemon=True).start()

    def _nr_calibrate_worker(self):
        nr = self._nr()
        try:
            if nr is None:
                return
            # Use the LIVE displayed VFO A frequency. radio.params['FA'] only
            # tracks front-panel changes (AI2 doesn't echo CAT-commanded tunes),
            # so it goes stale the moment you tune from the panel — returning to
            # it would land you on the wrong frequency. self.vfoa.hz is what the
            # display shows and is always current.
            base = int(self.vfoa.hz)
            off = self.nr_offset.currentData()     # Hz
            if not off:
                off = 1250
            self.nr_status_sig.emit('Calibrating… QSY off frequency')
            self.radio.send(f'FA{base + off:011d};')
            time.sleep(1.2)                      # let off-freq audio arrive (net + jitter)
            self.nr_status_sig.emit('Calibrating… sampling band noise')
            nr.start_calibration()
            time.sleep(1.5)
            frames = nr.finish_calibration()
            self.radio.send(f'FA{base:011d};')   # back to center
            if frames > 0:
                nr.set_enabled(True)
                self.nr_enabled_sig.emit(True)
                self.nr_status_sig.emit(f'Calibrated ({frames} frames). NR on.')
            else:
                self.nr_status_sig.emit('Calibration got no audio — check the connection.')
        finally:
            self.nr_busy_sig.emit(True)          # re-enable the Calibrate button

    # ---------- Transmit tab ----------
    def _transmit_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(6)

        bwg = QGroupBox('SSB transmit audio')
        bg = QGridLayout(bwg)
        self.essb_btn = QPushButton('Extended SSB (wide)'); self.essb_btn.setCheckable(True)
        self.essb_btn.setToolTip('ES — toggles the wider ESSB transmit passband.')
        self.essb_btn.toggled.connect(self._on_essb)
        bg.addWidget(self.essb_btn, 0, 0)
        tnote = QLabel('The K3 has no direct CAT command for SSB TX bandwidth; '
                       'ESSB (wide/normal) is the closest. TX EQ can shape the\n'
                       'transmit audio further — say the word and I will add it.')
        tnote.setStyleSheet('color: gray;'); tnote.setWordWrap(True)
        bg.addWidget(tnote, 1, 0)
        lay.addWidget(bwg)

        cg = QGroupBox('Processing / gain')
        cgl = QGridLayout(cg)
        self.cmp = QSlider(Qt.Orientation.Horizontal); self.cmp.setRange(0, 40)
        self.cmp_lbl = QLabel('—')
        self.cmp.valueChanged.connect(lambda v: self.cmp_lbl.setText(str(v)))
        self.cmp.sliderReleased.connect(self._on_cmp_released)
        cgl.addWidget(QLabel('Compression (CP)'), 0, 0); cgl.addWidget(self.cmp, 0, 1); cgl.addWidget(self.cmp_lbl, 0, 2)
        self.mic = QSlider(Qt.Orientation.Horizontal); self.mic.setRange(0, 60)
        self.mic_lbl = QLabel('—')
        self.mic.valueChanged.connect(lambda v: self.mic_lbl.setText(str(v)))
        self.mic.sliderReleased.connect(self._on_mic_released)
        cgl.addWidget(QLabel('Mic gain (MG)'), 1, 0); cgl.addWidget(self.mic, 1, 1); cgl.addWidget(self.mic_lbl, 1, 2)
        lay.addWidget(cg)

        vg = QGroupBox('VOX (software) / mic monitor')
        vl = QGridLayout(vg)
        self.miclevel = self._bar(100, 'Mic %p%')
        vl.addWidget(QLabel('Mic level'), 0, 0); vl.addWidget(self.miclevel, 0, 1, 1, 2)
        self.vox_thresh = QSlider(Qt.Orientation.Horizontal); self.vox_thresh.setRange(0, 100); self.vox_thresh.setValue(20)
        self.vox_thresh_lbl = QLabel('20')
        self.vox_thresh.valueChanged.connect(lambda v: self.vox_thresh_lbl.setText(str(v)))
        vl.addWidget(QLabel('VOX threshold'), 1, 0); vl.addWidget(self.vox_thresh, 1, 1); vl.addWidget(self.vox_thresh_lbl, 1, 2)
        self.vox_hang = QSlider(Qt.Orientation.Horizontal); self.vox_hang.setRange(100, 3000)
        self.vox_hang.setSingleStep(100); self.vox_hang.setValue(600)
        self.vox_hang_lbl = QLabel('600 ms')
        self.vox_hang.valueChanged.connect(lambda v: self.vox_hang_lbl.setText(f'{v} ms'))
        vl.addWidget(QLabel('VOX hang'), 2, 0); vl.addWidget(self.vox_hang, 2, 1); vl.addWidget(self.vox_hang_lbl, 2, 2)
        self.swmic = QSlider(Qt.Orientation.Horizontal); self.swmic.setRange(0, 300); self.swmic.setValue(100)
        self.swmic_lbl = QLabel('100%')
        self.swmic.valueChanged.connect(self._on_swmic)
        vl.addWidget(QLabel('TX audio gain'), 3, 0); vl.addWidget(self.swmic, 3, 1); vl.addWidget(self.swmic_lbl, 3, 2)
        voxnote = QLabel('Pick PTT or VOX on the Radio tab. In VOX, speaking keys the radio '
                         'when the mic level crosses the threshold and unkeys after the hang '
                         'time. "TX audio gain" boosts the mic in software (independent of the '
                         'radio mic gain) — use it to get the level into the threshold.')
        voxnote.setStyleSheet('color: gray;'); voxnote.setWordWrap(True)
        vl.addWidget(voxnote, 4, 0, 1, 3)
        lay.addWidget(vg)
        lay.addStretch(1)
        return w

    # ---------- Audio tab ----------
    def _audio_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(6)
        ins, outs = list_audio_devices()

        dev = QGroupBox('Devices')
        dg = QGridLayout(dev)
        self.out_combo = QComboBox(); self.out_combo.addItem('System default', None)
        for idx, name in outs:
            self.out_combo.addItem(f'{idx}: {name}', idx)
        self.in_combo = QComboBox(); self.in_combo.addItem('System default', None)
        for idx, name in ins:
            self.in_combo.addItem(f'{idx}: {name}', idx)
        # changing a device reopens audio immediately (no need to click Apply)
        self.out_combo.activated.connect(lambda _i: self._apply_audio())
        self.in_combo.activated.connect(lambda _i: self._apply_audio())
        apply_btn = QPushButton('Apply'); apply_btn.setToolTip('Reopen audio with the selected devices/latency.')
        apply_btn.clicked.connect(self._apply_audio)
        rescan_btn = QPushButton('Rescan')
        rescan_btn.setToolTip('Re-detect audio devices added after startup (e.g. headphones '
                              'plugged in later). Briefly reopens audio.')
        rescan_btn.clicked.connect(self._rescan_audio_devices)
        dg.addWidget(QLabel('Output (speaker)'), 0, 0); dg.addWidget(self.out_combo, 0, 1)
        dg.addWidget(QLabel('Input (mic)'), 1, 0); dg.addWidget(self.in_combo, 1, 1)
        btnrow = QHBoxLayout(); btnrow.addWidget(rescan_btn); btnrow.addWidget(apply_btn)
        dg.addLayout(btnrow, 2, 1)
        self.dev_lbl = QLabel('In use → (connect to start audio)')
        self.dev_lbl.setStyleSheet('color: gray;'); self.dev_lbl.setWordWrap(True)
        dg.addWidget(self.dev_lbl, 3, 0, 1, 2)
        if not ins and not outs:
            miss = QLabel('sounddevice not available — install it for audio device control.')
            miss.setStyleSheet('color: gray;'); dg.addWidget(miss, 4, 0, 1, 2)
        lay.addWidget(dev)

        vol = QGroupBox('Local playback (independent of the radio AF gain)')
        vg = QGridLayout(vol)
        self.vol = QSlider(Qt.Orientation.Horizontal); self.vol.setRange(0, 10); self.vol.setValue(self.VOL_DEFAULT)
        self.vol.setSingleStep(1); self.vol.setPageStep(1)
        self.vol.setTickInterval(1); self.vol.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.vol_lbl = QLabel('0 dB')
        self.vol.setToolTip('LOCAL playback level only -- does not touch the radio. '
                            '0 = off, 5 = unity (0 dB), 10 = max (+10 dB); 2 dB per step. '
                            'Mirrored on the Radio tab.')
        self.vol.valueChanged.connect(self._on_volume)
        self.mute_btn = QPushButton('Mute'); self.mute_btn.setCheckable(True)
        self.mute_btn.setToolTip('Silence local playback only — the radio keeps receiving.')
        self.mute_btn.toggled.connect(self._on_mute)
        vg.addWidget(QLabel('Volume'), 0, 0); vg.addWidget(self.vol, 0, 1); vg.addWidget(self.vol_lbl, 0, 2)
        vg.addWidget(self.mute_btn, 1, 1)
        lay.addWidget(vol)

        buf = QGroupBox('Buffering')
        bg = QGridLayout(buf)
        self.jitter_spin = QSpinBox(); self.jitter_spin.setRange(20, 400); self.jitter_spin.setSingleStep(20)
        self.jitter_spin.setSuffix(' ms'); self.jitter_spin.setValue(60)
        self.jitter_spin.valueChanged.connect(self._on_jitter)
        # Output latency is a free spinbox (ms), not a Low/High preset, so it can be
        # set larger than the jitter buffer -- a deeper output buffer rides out GUI
        # stalls and network bursts without crackle. Like the RRC, give it room above
        # the jitter setting.
        self.lat_spin = QSpinBox(); self.lat_spin.setRange(40, 600); self.lat_spin.setSingleStep(20)
        self.lat_spin.setSuffix(' ms'); self.lat_spin.setValue(180)
        bg.addWidget(QLabel('Jitter buffer'), 0, 0); bg.addWidget(self.jitter_spin, 0, 1)
        bg.addWidget(QLabel('Output latency'), 1, 0); bg.addWidget(self.lat_spin, 1, 1)
        lnote = QLabel('Jitter buffer applies live; output latency applies on Apply / '
                       'reconnect. A larger output latency (even above the jitter buffer) '
                       'cures crackle/underruns at the cost of more delay. Note: crackle '
                       'is underruns; distortion on strong signals is clipping — lower the '
                       'AF level for that, not the latency.')
        lnote.setStyleSheet('color: gray;'); lnote.setWordWrap(True)
        bg.addWidget(lnote, 2, 0, 1, 2)
        lay.addWidget(buf)

        lay.addStretch(1)
        return w

    # ---------- Bridge tab ----------
    def _bridge_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(6)

        cfg = QGroupBox('CAT bridge (WSJT-X / FreeDV / logging)')
        g = QGridLayout(cfg)
        self.npty_spin = QSpinBox(); self.npty_spin.setRange(0, 6); self.npty_spin.setValue(2)
        self.npty_spin.setToolTip('Virtual serial ports to create (one per external program).')
        self.tcp_btn = QPushButton('Also listen on TCP'); self.tcp_btn.setCheckable(True)
        self.tcp_port = QSpinBox(); self.tcp_port.setRange(1024, 65535); self.tcp_port.setValue(7373)
        self.tcp_bind = QComboBox()
        self.tcp_bind.addItem('Localhost only (127.0.0.1)', '127.0.0.1')
        self.tcp_bind.addItem('All interfaces — LAN / Tailscale (0.0.0.0)', '0.0.0.0')
        self.tcp_bind.setToolTip('Localhost = only this computer can connect. All interfaces '
                                 '= other machines on your LAN or Tailscale can connect too. '
                                 'The bridge is unauthenticated, so use "all interfaces" only '
                                 'on a trusted network (e.g. Tailscale).')
        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText('e.g. COM11 (comma-separated)')
        self.serial_edit.setToolTip('Open these serial/COM ports and bridge CAT on them — the '
                                    'Windows path to a COM port. Install com0com, make a pair '
                                    '(e.g. COM10↔COM11), put COM11 here and point WSJT-X at COM10. '
                                    '(Needs pyserial.)')
        self.bridge_btn = QPushButton('Start bridge'); self.bridge_btn.setCheckable(True)
        self.bridge_btn.toggled.connect(self._toggle_bridge)
        self.bridge_auto = QCheckBox('Start bridge automatically on connect')
        self.bridge_auto.setToolTip('When connected, start the CAT bridge on its own so a '
                                    'logging / digital program can reach the radio without you '
                                    'opening this tab each time.')
        g.addWidget(QLabel('Virtual serial ports'), 0, 0); g.addWidget(self.npty_spin, 0, 1)
        g.addWidget(QLabel('(macOS/Linux only)'), 0, 2)
        g.addWidget(self.tcp_btn, 1, 0); g.addWidget(self.tcp_port, 1, 1)
        g.addWidget(QLabel('TCP reachable from'), 2, 0); g.addWidget(self.tcp_bind, 2, 1, 1, 2)
        g.addWidget(QLabel('Serial / COM ports'), 3, 0); g.addWidget(self.serial_edit, 3, 1, 1, 2)
        g.addWidget(self.bridge_auto, 4, 0, 1, 3)
        g.addWidget(self.bridge_btn, 5, 0, 1, 3)
        lay.addWidget(cfg)

        pg = QGroupBox('Endpoints (point your program here)')
        pl = QVBoxLayout(pg)
        self.bridge_paths = QLabel('(bridge stopped)')
        self.bridge_paths.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bridge_paths.setStyleSheet('font-family: Menlo, Consolas, "DejaVu Sans Mono", "Courier New";')
        self.bridge_paths.setWordWrap(True)
        pl.addWidget(self.bridge_paths)
        lay.addWidget(pg)

        tg = QGroupBox('TCI server (WSJT-X / WSJT-Z / JTDX) — no serial ports or audio cables')
        tl = QGridLayout(tg)
        self.tci_btn = QCheckBox('Enable TCI on port')
        self.tci_btn.setToolTip('Control, receive audio and transmit audio over one connection. '
                                'Only programs on this computer can connect.')
        self.tci_port = QSpinBox(); self.tci_port.setRange(1024, 65535); self.tci_port.setValue(40002)
        self.tci_port.setToolTip('Any free port. K4 Companion uses 40001.')
        self.tci_level = QSlider(Qt.Orientation.Horizontal)
        self.tci_level.setRange(1, 100); self.tci_level.setValue(50)
        self.tci_level.setToolTip('Transmit audio level from the TCI program. Set it, together with '
                                  "the program's own Pwr slider, for the right ALC on the Radio tab.")
        self.tci_level_lbl = QLabel('50%')
        self.tci_status = QLabel('(off)')
        self.tci_status.setWordWrap(True)
        self.tci_btn.toggled.connect(self._toggle_tci)
        self.tci_level.valueChanged.connect(self._on_tci_level)
        tl.addWidget(self.tci_btn, 0, 0); tl.addWidget(self.tci_port, 0, 1, 1, 2)
        tl.addWidget(QLabel('TX level'), 1, 0); tl.addWidget(self.tci_level, 1, 1)
        tl.addWidget(self.tci_level_lbl, 1, 2)
        tl.addWidget(self.tci_status, 2, 0, 1, 3)
        lay.addWidget(tg)
        self._tci_timer = QTimer(self); self._tci_timer.setInterval(1000)
        self._tci_timer.timeout.connect(self._refresh_tci)

        howto = QLabel(
            'In WSJT-X / FreeDV: Rig = "Elecraft K3/K3S", Serial Port = a path '
            'above, PTT = CAT. In your logger: same K3 serial port (use a second '
            'port so both run at once).\n\n'
            'Windows: the virtual serial ports above are macOS/Linux only (they use '
            'Unix PTYs). On Windows, install com0com, create a pair (e.g. COM10 and '
            'COM11), put COM11 in "Serial / COM ports" here, and set WSJT-X to COM10.\n\n'
            'Audio for digital modes: on the Audio tab pick your virtual sound '
            'devices — set Output to the cable WSJT-X listens on (RX), and Input '
            'to the cable WSJT-X transmits on (TX). You need two loopback devices '
            '(e.g. two BlackHole / Loopback cables). The radio keys automatically '
            'when the program sends CAT TX.\n\n'
            'The panel keeps its meters live while the bridge runs — the CAT '
            'arbiter gives each program only the replies to its own commands.\n\n'
            'To use a program on another computer (LAN or Tailscale): enable TCP, '
            'set "TCP reachable from" to All interfaces, start the bridge, and point '
            'that program at one of the IP:port endpoints shown above. (The bridge is '
            'unauthenticated — only do this on a trusted network such as Tailscale.)')
        howto.setWordWrap(True); howto.setStyleSheet('color: gray;')
        lay.addWidget(howto)
        lay.addStretch(1)
        return w

    @staticmethod
    def _local_ipv4s():
        """Best-effort list of this machine's non-loopback IPv4 addresses, so a
        bridge bound to 0.0.0.0 can show where to point clients (LAN + Tailscale)."""
        ips = []
        try:                                   # ifconfig catches LAN + utun (Tailscale)
            import subprocess
            out = subprocess.check_output(['ifconfig'], text=True, timeout=2,
                                          stderr=subprocess.DEVNULL)
            for ip in re.findall(r'inet (\d+\.\d+\.\d+\.\d+)', out):
                if not ip.startswith('127.') and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
        if not ips:                            # fallback: primary outbound address
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(('8.8.8.8', 80)); ip = s.getsockname()[0]; s.close()
                if not ip.startswith('127.'):
                    ips.append(ip)
            except Exception:
                pass
        # Tailscale addresses (100.64/10) first — most useful for remote stations
        ips.sort(key=lambda a: (not a.startswith('100.'), a))
        return ips

    def _autostart_bridge(self):
        # Fired ~1.5 s after connect. Start the bridge via its button (keeping the UI
        # in sync) only if we're still connected and it isn't already running.
        if self.radio.connected and self.bridge is None and self.bridge_auto.isChecked() \
                and not self.bridge_btn.isChecked():
            self.bridge_btn.setChecked(True)      # triggers _toggle_bridge(True)

    def _toggle_tci(self, on):
        """Start or stop the TCI server. It outlives connecting and disconnecting
        the radio, telling its programs which it is."""
        if not on:
            self._tci_timer.stop()
            self.radio.on_rx_tap = None
            if self.tci is not None:
                self.tci.stop(); self.tci = None
            self.tci_port.setEnabled(True)
            self.tci_status.setText('(off)')
            return
        port = self.tci_port.value()
        try:
            from k3tci import TciBridge
            tci = TciBridge(self.radio, log=self.radio.sig_log.emit)
            tci.level = self.tci_level.value() / 100.0
            tci.start(port)
        except Exception as e:                     # port in use, or no numpy
            self.tci_btn.blockSignals(True); self.tci_btn.setChecked(False)
            self.tci_btn.blockSignals(False)
            self.tci_status.setText(f'Could not start TCI on port {port}: {e}')
            return
        self.tci = tci
        self.radio.on_rx_tap = tci.rx_audio
        self.tci_port.setEnabled(False)
        self._tci_timer.start()
        self._refresh_tci()

    def _refresh_tci(self):
        if self.tci is None:
            return
        n = self.tci.client_count()
        text = (f'In the program: Rig = "TCI Client RX1", TCI Server = '
                f'127.0.0.1:{self.tci_port.value()}, PTT = CAT, Mode = Data/Pkt, '
                f'Use TCI Audio on.  Connected programs: {n}.')
        if not self.radio.connected:
            text += '  Radio not connected: connect it before starting the program.'
        elif self.radio.link is not None and self.radio.link.codec != 'L16':
            text += '  For the cleanest data signal set the RRC and panel codec to L16.'
        link = self.radio.link
        if link is not None and not hasattr(link, 'tx_external'):
            import rrclink                         # half-updated copy: CAT but no audio
            text = (f'NO TCI AUDIO: the panel is using an older rrclink.py, from '
                    f'{os.path.dirname(os.path.abspath(rrclink.__file__))}. '
                    f'Put the one that came with this k3panel.py there.')
        elif n:
            text += {'ok': '  Receive audio: flowing.',
                     'none': '  Receive audio: asked for, but none is arriving from the radio.',
                     '': '  Receive audio: the program has not asked for it '
                         '(Settings > Audio > Use TCI Audio, then restart it).'
                     }[self.tci.audio_state()]
        if self.tci_status.text() != text:         # no needless repaints
            self.tci_status.setText(text)

    def _on_tci_level(self, v):
        self.tci_level_lbl.setText(f'{v}%')
        if self.tci is not None:
            self.tci.level = v / 100.0

    def _toggle_bridge(self, on):
        if on:
            try:
                from catbridge import CatBridge
            except Exception as e:
                self.status.setText(f'Bridge unavailable: {e}')
                self.bridge_btn.blockSignals(True); self.bridge_btn.setChecked(False)
                self.bridge_btn.blockSignals(False); return
            # Forward client commands, but only speak up on the status line when
            # something is wrong (a command dropped because the radio isn't
            # connected) -- normal traffic stays quiet so the status line is usable.
            def _bridge_send(cmd, origin='panel'):
                if not (self.radio.link and self.radio.connected):
                    self.radio.sig_log.emit(f'bridge ← {(cmd or "").strip()}  '
                                            f'DROPPED: radio not connected')
                self.radio.send(cmd, origin)
            self.bridge = CatBridge(_bridge_send, self.radio.set_ptt,
                                    log=lambda m: self.status.setText(str(m)))
            port = self.tcp_port.value() if self.tcp_btn.isChecked() else None
            bind = self.tcp_bind.currentData() or '127.0.0.1'
            serials = [p.strip() for p in self.serial_edit.text().split(',') if p.strip()]
            try:
                paths = self.bridge.start(n_ptys=self.npty_spin.value(), tcp_port=port,
                                          bind_host=bind, serial_ports=serials)
            except TypeError:
                paths = self.bridge.start(n_ptys=self.npty_spin.value(), tcp_port=port)
            # listening on all interfaces: show the actual IPs to point clients at
            if port and bind == '0.0.0.0':
                ips = self._local_ipv4s()
                paths = paths + [f'  → reach it at {ip}:{port}' for ip in ips]
            self.radio.on_client_reply = self.bridge.deliver     # route per-client
            self.bridge_paths.setText('\n'.join(paths) if paths else '(no ports created)')
            self.bridge_btn.setText('Stop bridge')
            self.status.setText('CAT bridge running.')
        else:
            if self.bridge:
                self.radio.on_client_reply = None
                self.bridge.stop(); self.bridge = None
            self.bridge_paths.setText('(bridge stopped)')
            self.bridge_btn.setText('Start bridge')

    # ---------- Server tab ----------
    def _server_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(6)
        box = QGroupBox('RemoteRig / radio connection')
        grid = QGridLayout(box)
        self.ip_edit = QLineEdit(); self.ip_edit.setPlaceholderText('radio-side RRC IP')
        self.port_edit = QLineEdit('13000'); self.port_edit.setPlaceholderText('starting port')
        self.port_edit.setFixedWidth(90)
        self.port_edit.setToolTip('Usually one base port — SIP uses it, audio +1, command +2 '
                                  '(RemoteRig default 13000).\nIf your box uses non-consecutive '
                                  'or reversed ports, enter all three as "SIP,audio,cmd"\n'
                                  '(e.g. 13003,13004,13005).')
        self.pw_edit = QLineEdit(); self.pw_edit.setPlaceholderText('SIP password (leave blank if none)')
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw_edit.setToolTip('The SIP password set in the radio-side RemoteRig box. '
                                'Leave blank if that box has no SIP password configured.')
        self.show_pw = QPushButton('Show'); self.show_pw.setCheckable(True); self.show_pw.setFixedWidth(54)
        self.show_pw.toggled.connect(lambda on: self.pw_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        grid.addWidget(QLabel('Radio IP'), 0, 0); grid.addWidget(self.ip_edit, 0, 1, 1, 2)
        grid.addWidget(QLabel('Start port'), 1, 0); grid.addWidget(self.port_edit, 1, 1)
        grid.addWidget(QLabel('(uses this port and the next two)'), 1, 2)
        grid.addWidget(QLabel('Password'), 2, 0); grid.addWidget(self.pw_edit, 2, 1); grid.addWidget(self.show_pw, 2, 2)

        prow = QHBoxLayout()
        prow.addWidget(QLabel('Profile'))
        self.profile_combo = QComboBox(); self.profile_combo.setEditable(True)
        self.profile_combo.setMinimumWidth(150)
        self.profile_combo.setToolTip('Saved radio connections. Pick one to load it, or type '
                                      'a new name and click Save.')
        self.profile_combo.activated.connect(lambda _=0: self._on_profile_selected())
        prow.addWidget(self.profile_combo, 1)
        save_btn = QPushButton('Save'); save_btn.setFixedWidth(58)
        save_btn.setToolTip('Save the fields below under this profile name.')
        save_btn.clicked.connect(self._save_profile)
        del_btn = QPushButton('Delete'); del_btn.setFixedWidth(62)
        del_btn.clicked.connect(self._delete_profile)
        prow.addWidget(save_btn); prow.addWidget(del_btn)
        grid.addLayout(prow, 3, 0, 1, 3)

        self.codec_box = QComboBox()
        # Labels mirror the RemoteRig "Audio codec" menu numbering so the user
        # can pick the same entry the RRC box is set to. itemData is the key in
        # rrclink.CODECS.  Only #2 (L16) and #0 (A-law 8k) are implemented;
        # #1/#3 are listed so the numbering matches, but fall back to L16 until
        # their wire format is confirmed on-air (watch the "RX RTP:" log lines).
        self.codec_box.addItem('0: A-law 8 kHz',          'ALAW')
        self.codec_box.addItem('1: linear 12-bit 8 kHz',  'L16')
        self.codec_box.addItem('2: linear 16-bit 8 kHz',  'L16')
        self.codec_box.addItem('3: A-law 12 kHz',         'ALAW12')
        self.codec_box.setCurrentIndex(2)   # linear 16-bit 8 kHz (verified)
        self.codec_box.setToolTip('Must match the "Audio codec" setting in the radio-side '
                                  'RemoteRig box.\nVerified on-air: #0 (A-law 8 kHz), #2 (linear 16-bit),\n'
                                  'and #3 (A-law 12 kHz, resampled to 8 kHz for playback).\n'
                                  '#1 (12-bit) is accepted but decodes as 16-bit until confirmed.')
        grid.addWidget(QLabel('Audio codec'), 4, 0)
        grid.addWidget(self.codec_box, 4, 1, 1, 2)
        lay.addWidget(box)

        idbox = QGroupBox('Operating identity (saved with this profile)')
        ig = QGridLayout(idbox)
        self.op_call_edit = QLineEdit(); self.op_call_edit.setFixedWidth(120)
        self.op_call_edit.setPlaceholderText('e.g. NK8O or 5H3DX')
        self.op_loc_edit = QLineEdit()
        self.op_loc_edit.setPlaceholderText('location / QTH (your end)')
        self.op_grid_edit = QLineEdit(); self.op_grid_edit.setFixedWidth(90)
        self.op_grid_edit.setPlaceholderText('grid square, e.g. KI73tu')
        for e in (self.op_call_edit, self.op_loc_edit, self.op_grid_edit):
            e.editingFinished.connect(self._on_identity_edited)
        idbox.setToolTip('Your callsign, location and grid for this station profile. Logged QSOs '
                         'use the active profile\'s call and grid; the CW window\'s My Call follows it.')
        ig.addWidget(QLabel('Call'), 0, 0); ig.addWidget(self.op_call_edit, 0, 1)
        ig.addWidget(QLabel('Location'), 1, 0); ig.addWidget(self.op_loc_edit, 1, 1, 1, 2)
        ig.addWidget(QLabel('Grid square'), 2, 0); ig.addWidget(self.op_grid_edit, 2, 1)
        lay.addWidget(idbox)

        row = QHBoxLayout()
        self.connect_btn2 = QPushButton('Connect'); self.connect_btn2.clicked.connect(self.toggle_connect)
        self._connect_btns.append(self.connect_btn2)
        self.off_btn = QPushButton('Radio Off (PS0)'); self.off_btn.clicked.connect(self._radio_off)
        self.off_btn.setToolTip('Power the K3 off. It powers back on when you reconnect.')
        self.poweroff_disc = QCheckBox('Power off on disconnect')
        self.poweroff_disc.setToolTip(
            'Send PS0 to power the K3 down on every disconnect (and on quit), so the '
            'antenna grounds through the radio\'s power relay. Strongly recommended when '
            'lightning/QRN is possible. The radio powers back on when you reconnect.')
        self.poweroff_disc.setChecked(
            self.settings.value('poweroff_on_disconnect', 'true') in (True, 'true'))
        self.poweroff_disc.toggled.connect(
            lambda on: (self.settings.setValue('poweroff_on_disconnect', 'true' if on else 'false'),
                        self.settings.sync()))
        row.addWidget(self.connect_btn2); row.addWidget(self.off_btn)
        row.addWidget(self.poweroff_disc); row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        ver = QLabel(f'k3panel v{__version__}')
        ver.setStyleSheet('color: gray;')
        ver.setAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addWidget(ver)
        return w

    # ---------- connection profiles ----------
    def _load_profiles(self):
        raw = self.settings.value('profiles', '')
        if raw:
            try:
                d = json.loads(raw)
                if isinstance(d, dict):
                    return {str(k): v for k, v in d.items()}
            except Exception:
                pass
        return {}

    def _store_profiles(self, d):
        self.settings.setValue('profiles', json.dumps(d)); self.settings.sync()

    def _on_identity_edited(self):
        call = self.op_call_edit.text().strip().upper()
        grid = self.op_grid_edit.text().strip()
        self.op_call_edit.setText(call); self.op_grid_edit.setText(grid)
        self.settings.setValue('op_call', call)
        self.settings.setValue('op_loc', self.op_loc_edit.text().strip())
        self.settings.setValue('op_grid', grid)
        if call:
            self.settings.setValue('cw_mycall', call)   # macros' <MYCALL> + CW My Call follow
        self.settings.sync()
        if call and self.cw_macros is not None:
            self.cw_macros.mycall_edit.setText(call)

    # ---------- per-profile logging (station = host/ports; station x CW = ADIF file) ----------
    def _live_log_dict(self):
        s = self.settings
        return {'udp_enable': s.value('log_udp_enable', 'true'),
                'udp_host': s.value('log_udp_host', '127.0.0.1'),
                'udp_port': int(s.value('log_udp_port', 2237)),
                'udp_id': s.value('log_udp_id', 'k3panel'),
                'n3_enable': s.value('log_n3fjp_enable', 'false'),
                'n3_host': s.value('log_n3fjp_host', '127.0.0.1'),
                'n3_port': int(s.value('log_n3fjp_port', 1100)),
                'adif_enable': s.value('log_adif_enable', 'true')}

    def _combo_logfile_default(self, station, cw):
        import os
        base = f'k3panel_{station}_{cw}'
        safe = ''.join(c if (c.isalnum() or c in '-_') else '_' for c in base)
        return os.path.expanduser(f'~/{safe}.adi')

    def _active_station_name(self):
        return self.profile_combo.currentText().strip() if hasattr(self, 'profile_combo') else ''

    def _apply_station_logging(self, prof):
        log = prof.get('log') or {}
        s = self.settings
        s.setValue('log_udp_enable', log.get('udp_enable', s.value('log_udp_enable', 'true')))
        s.setValue('log_udp_host', log.get('udp_host', s.value('log_udp_host', '127.0.0.1')))
        s.setValue('log_udp_port', log.get('udp_port', s.value('log_udp_port', 2237)))
        s.setValue('log_udp_id', log.get('udp_id', s.value('log_udp_id', 'k3panel')))
        s.setValue('log_n3fjp_enable', log.get('n3_enable', s.value('log_n3fjp_enable', 'false')))
        s.setValue('log_n3fjp_host', log.get('n3_host', s.value('log_n3fjp_host', '127.0.0.1')))
        s.setValue('log_n3fjp_port', log.get('n3_port', s.value('log_n3fjp_port', 1100)))
        s.setValue('log_adif_enable', log.get('adif_enable', s.value('log_adif_enable', 'true')))
        s.sync()
        self._update_presence_timer()

    def _on_cw_profile_changed(self, cw_name):
        # Called by the CW window when its macro profile changes. Sets the ADIF file
        # for this (station x CW) combo and remembers it as the station's last CW profile.
        station = self._active_station_name()
        if not station:
            return
        d = self._load_profiles()
        prof = d.get(station)
        if prof is None:
            return
        prof['last_cw'] = cw_name
        files = prof.setdefault('log_files', {})
        lf = files.get(cw_name)
        if not lf:
            lf = self._combo_logfile_default(station, cw_name)
            files[cw_name] = lf
        self.settings.setValue('log_adif_path', lf)
        d[station] = prof
        self._store_profiles(d)
        self.settings.sync()

    def _persist_logging_to_active_profile(self, cw_name):
        # Called after the log-setup dialog saves: store host/ports/enables on the
        # active station, and the ADIF path on that station's current CW combo.
        station = self._active_station_name()
        if not station:
            return
        d = self._load_profiles()
        prof = d.get(station)
        if prof is None:
            return
        prof['log'] = self._live_log_dict()
        if cw_name:
            prof.setdefault('log_files', {})[cw_name] = self.settings.value('log_adif_path', '') or ''
        d[station] = prof
        self._store_profiles(d)

    def _refresh_profile_combo(self, select=None):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(sorted(self._load_profiles(), key=str.lower))
        if select is not None:
            i = self.profile_combo.findText(select)
            self.profile_combo.setCurrentIndex(i) if i >= 0 else self.profile_combo.setEditText(select)
        self.profile_combo.blockSignals(False)

    def _on_profile_selected(self):
        prof = self._load_profiles().get(self.profile_combo.currentText().strip())
        if not prof:
            return
        self.ip_edit.setText(prof.get('ip', ''))
        self.port_edit.setText(str(prof.get('port', '13000')))
        self.pw_edit.setText(prof.get('pw', ''))
        self.op_call_edit.setText(prof.get('call', ''))
        self.op_loc_edit.setText(prof.get('loc', ''))
        self.op_grid_edit.setText(prof.get('grid', ''))
        self._on_identity_edited()
        if 'codec' in prof and hasattr(self, 'codec_box'):
            try:
                ci = int(prof['codec'])
                if 0 <= ci < self.codec_box.count():
                    self.codec_box.setCurrentIndex(ci)
            except (ValueError, TypeError):
                pass
        if 'out_dev' in prof and hasattr(self, 'out_combo'):
            self._restore_combo(self.out_combo, prof.get('out_dev'))
        if 'in_dev' in prof and hasattr(self, 'in_combo'):
            self._restore_combo(self.in_combo, prof.get('in_dev'))
        self._apply_station_logging(prof)                 # this station's log host/ports
        cw = prof.get('last_cw', '') or (self.settings.value('cw_macro_profile', '') or '')
        if self.cw_macros is not None and cw:
            self.cw_macros.select_macro_profile(cw)        # swaps macros + sets the combo ADIF
        elif cw:
            self._on_cw_profile_changed(cw)
        self.settings.setValue('profile_current', self.profile_combo.currentText().strip())
        self.settings.sync()
        self._update_active_profile_label()

    def _save_profile(self):
        name = self.profile_combo.currentText().strip()
        if not name:
            self.status.setText('Type a profile name first, then Save.')
            return
        d = self._load_profiles()
        prof = dict(d.get(name, {}))          # keep last_cw / log / log_files
        prof['ip'] = self.ip_edit.text().strip()
        prof['port'] = self.port_edit.text().strip() or '13000'
        prof['pw'] = self.pw_edit.text()
        prof['call'] = self.op_call_edit.text().strip().upper()
        prof['loc'] = self.op_loc_edit.text().strip()
        prof['grid'] = self.op_grid_edit.text().strip()
        prof['log'] = self._live_log_dict()   # this station's logging destination
        if hasattr(self, 'codec_box'):
            prof['codec'] = self.codec_box.currentIndex()
        if hasattr(self, 'out_combo'):
            prof['out_dev'] = self.out_combo.currentData()
        if hasattr(self, 'in_combo'):
            prof['in_dev'] = self.in_combo.currentData()
        d[name] = prof
        self._store_profiles(d)
        self.settings.setValue('profile_current', name); self.settings.sync()
        self._refresh_profile_combo(select=name)
        self._update_active_profile_label()
        self.status.setText(f'Saved profile “{name}”.')

    def _delete_profile(self):
        name = self.profile_combo.currentText().strip()
        d = self._load_profiles()
        if name in d:
            del d[name]
            self._store_profiles(d)
            self._refresh_profile_combo()
            self._on_profile_selected()
            self._update_active_profile_label()
            self.status.setText(f'Deleted profile “{name}”.')

    # ---------- settings persistence ----------
    def _restore_settings(self):
        s = self.settings
        # migrate an older "ip:port" address if present
        old = s.value('addr', '')
        ip, port = old, s.value('port', '13000')
        if old and ':' in old:
            ip, port = old.rsplit(':', 1)
        self.ip_edit.setText(s.value('ip', ip or ''))
        self.port_edit.setText(str(s.value('port', port) or '13000'))
        self.pw_edit.setText(s.value('pw', ''))
        try:
            ci = int(s.value('codec_index', 2))
        except (ValueError, TypeError):
            ci = 2
        if 0 <= ci < self.codec_box.count():
            self.codec_box.setCurrentIndex(ci)
        # connection profiles: load the list, select the last-used, and migrate
        # any pre-profiles single connection into a "Default" profile.
        profs = self._load_profiles()
        if not profs and self.ip_edit.text().strip():
            self.profile_combo.setEditText('Default'); self._save_profile()
            profs = self._load_profiles()
        self._refresh_profile_combo()
        cur = s.value('profile_current', '')
        if cur in profs:
            i = self.profile_combo.findText(cur)
            if i >= 0:
                self.profile_combo.setCurrentIndex(i)
            self._on_profile_selected()
        self._update_active_profile_label()
        # keying default per mode (CW -> VOX, SSB -> PTT, ...)
        # audio
        self.af.setValue(int(s.value('af', 180)))                 # restore last AF level
        # Restore audio devices by NAME (indices can shuffle between runs).
        self._restore_combo_by_name(self.out_combo, s.value('out_device_name', ''))
        self._restore_combo_by_name(self.in_combo, s.value('in_device_name', ''))
        _vol = int(s.value('volume', self.VOL_DEFAULT))
        self.vol.setValue(_vol if 0 <= _vol <= 10 else self.VOL_DEFAULT)   # ignore out-of-range legacy values
        self.mute_btn.setChecked(s.value('muted', 'false') in (True, 'true'))
        self.jitter_spin.setValue(int(s.value('jitter_ms', 60)))
        try:
            self.lat_spin.setValue(int(s.value('latency_ms', 180)))
        except (ValueError, TypeError):
            self.lat_spin.setValue(180)
        self._restore_combo(self.meter_src, s.value('meter_src', 'auto'))
        # bridge
        self.npty_spin.setValue(int(s.value('bridge_ptys', 2)))
        self.tcp_btn.setChecked(s.value('bridge_tcp', 'false') in (True, 'true'))
        self.tcp_port.setValue(int(s.value('bridge_port', 7373)))
        bind = s.value('bridge_bind', '127.0.0.1')
        i = self.tcp_bind.findData(bind)
        if i >= 0:
            self.tcp_bind.setCurrentIndex(i)
        self.serial_edit.setText(s.value('bridge_serials', '') or '')
        self.bridge_auto.setChecked(s.value('bridge_auto', 'true') in (True, 'true'))
        self.tci_port.setValue(int(s.value('tci_port', 40002)))
        self.tci_level.setValue(int(s.value('tci_level', 50)))
        self.tci_btn.setChecked(s.value('tci_on', 'false') in (True, 'true'))
        # PowerMate knob
        self.op_call_edit.setText(s.value('op_call', '') or '')
        self.op_loc_edit.setText(s.value('op_loc', '') or '')
        self.op_grid_edit.setText(s.value('op_grid', '') or '')
        kstep = int(s.value('knob_step', 10))
        ki = self.knob_step.findData(kstep)
        if ki >= 0:
            self.knob_step.setCurrentIndex(ki)
        kf = self.knob_func.findData(s.value('knob_func', 'tune'))
        if kf >= 0:
            self.knob_func.setCurrentIndex(kf)
        _sxdef = ('vfoa', 'vfob', 'wpm', 'rit', 'bw')
        for i in range(5):
            code = s.value(f'sx_btn_{i}', _sxdef[i])
            j = self.sx_btn[i].findData(code)
            if j >= 0:
                self.sx_btn[i].setCurrentIndex(j)
        self._shuttle_func = self.sx_btn[0].currentData()
        _legacy = s.value('knob_enable', 'false')          # pre-split single 'Knob' toggle
        if s.value('pm_enable', _legacy) in (True, 'true'):
            self.pm_enable.setChecked(True)        # toggled -> _on_pm_enable starts it
        if s.value('sx_enable', _legacy) in (True, 'true'):
            self.sx_enable.setChecked(True)        # toggled -> _on_sx_enable starts it
        self.vox_thresh.setValue(int(s.value('vox_thresh', 20)))
        self.vox_hang.setValue(int(s.value('vox_hang', 600)))
        self.swmic.setValue(int(s.value('sw_mic', 100)))
        self._set_atu_display()
        self._update_presence_timer()              # start WSJT-X Heartbeat/Status if enabled

    def _restore_combo(self, combo, value):
        if value in (None, -1, '-1', ''):
            combo.setCurrentIndex(0); return
        try:
            value = int(value)
        except (ValueError, TypeError):
            pass
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i); return

    @staticmethod
    def _combo_dev_name(combo):
        """The NAME of the combo's current audio device (items read 'idx: name')."""
        t = combo.currentText()
        return t.split(': ', 1)[1] if ': ' in t else t

    def _restore_combo_by_name(self, combo, name):
        """Select the audio device whose NAME matches `name`. Device *indices* can
        shuffle between runs (USB devices appearing/disappearing reorders the list),
        so persisting and matching by name keeps the same physical devices selected
        across restarts. Falls back to 'System default' if the name isn't present."""
        if not name:
            combo.setCurrentIndex(0); return
        for i in range(combo.count()):
            t = combo.itemText(i)
            n = t.split(': ', 1)[1] if ': ' in t else t
            if n == name:
                combo.setCurrentIndex(i); return
        combo.setCurrentIndex(0)

    def _save_settings(self):
        s = self.settings
        s.setValue('ip', self.ip_edit.text())
        s.setValue('port', self.port_edit.text())
        s.setValue('codec_index', self.codec_box.currentIndex())
        s.setValue('pw', self.pw_edit.text())
        s.setValue('atu_inline', self._atu_inline)
        s.setValue('cw_wpm', self._cw_wpm)
        s.setValue('cw_key_delay', self._cw_key_delay)
        s.setValue('af', self.af.value())
        od = self.out_combo.currentData(); idv = self.in_combo.currentData()
        s.setValue('out_device', od if od is not None else -1)
        s.setValue('in_device', idv if idv is not None else -1)
        s.setValue('out_device_name', self._combo_dev_name(self.out_combo))
        s.setValue('in_device_name', self._combo_dev_name(self.in_combo))
        s.setValue('volume', self.vol.value())
        s.setValue('muted', self.mute_btn.isChecked())
        s.setValue('jitter_ms', self.jitter_spin.value())
        s.setValue('latency_ms', self.lat_spin.value())
        s.setValue('bridge_ptys', self.npty_spin.value())
        s.setValue('bridge_tcp', self.tcp_btn.isChecked())
        s.setValue('bridge_port', self.tcp_port.value())
        s.setValue('bridge_bind', self.tcp_bind.currentData())
        s.setValue('bridge_serials', self.serial_edit.text())
        s.setValue('bridge_auto', self.bridge_auto.isChecked())
        s.setValue('tci_on', self.tci_btn.isChecked())
        s.setValue('tci_port', self.tci_port.value())
        s.setValue('tci_level', self.tci_level.value())
        s.setValue('vox_thresh', self.vox_thresh.value())
        s.setValue('vox_hang', self.vox_hang.value())
        s.setValue('sw_mic', self.swmic.value())
        s.sync()

    # ---------- helpers ----------
    def _set_led(self, color):
        # round POWER indicator: green = radio on, red = off, grey = disconnected
        self.led.setStyleSheet(
            f'background-color: {color}; border: 1px solid #333; border-radius: 8px;')

    def _set_connect_text(self, txt):
        for b in self._connect_btns:
            b.setText(txt)

    def _after_change(self, cmd):
        # Send a mode/band change, then refresh the VFOs. The K3 needs ~300 ms
        # after a band change before it answers other commands, so delay the
        # refresh queries or they return the pre-change frequency.
        self.radio.send(cmd)
        # Re-query the VFOs after the K3 settles (~300 ms after a band change).
        # Do it twice (400 and 900 ms) so a single dropped reply on the remote
        # link doesn't leave the frequency/band display showing the old band.
        for _d in (400, 900):
            QTimer.singleShot(_d, lambda: [self.radio.send(q)
                                           for q in ('FA;', 'FB;', 'MD;', 'BW;', 'BN;')])

    @staticmethod
    def _mode_class(code):
        return {3: 'cw', 7: 'cw', 1: 'ssb', 2: 'ssb',
                6: 'data', 9: 'data', 4: 'amfm', 5: 'amfm'}.get(code)

    def _keying_class(self):
        """Keying class from the LIVE displayed VFO A mode — always current, so
        the mic can never key in CW even if the mode changed a moment ago."""
        try:
            return self._mode_class(int(self.mode_box.currentData()))
        except (TypeError, ValueError):
            return None

    def _drop_tx(self):
        """Unconditionally take the radio out of transmit and clear both keying
        paths, so VOX and manual PTT can never be left fighting or stuck on."""
        self._vox_keyed = False
        if self.ptt_btn.isChecked():
            self.ptt_btn.blockSignals(True); self.ptt_btn.setChecked(False); self.ptt_btn.blockSignals(False)
        self.radio.set_ptt(False)
        if self.radio.connected:
            self.radio.send('RX;')             # force receive even if PTT tracking desynced
        self._update_vfo_highlight()

    def _on_send_mode(self, vox):
        # User flipped VOX/PTT: remember the choice for the current mode.
        cls = getattr(self, '_cur_mode_class', None)
        if cls:
            self.settings.setValue(f'key_{cls}', 'vox' if vox else 'ptt'); self.settings.sync()
        self._drop_tx()
        self._update_send_mode_ui(vox)

    def _update_send_mode_ui(self, vox):
        self.send_mode_btn.setText('VOX' if vox else 'PTT')
        self.send_mode_btn.setStyleSheet(
            'background-color: %s; font-weight: bold;' % ('limegreen' if vox else 'gold'))
        # Manual PTT is available whenever PTT (not VOX) is selected — including CW,
        # where PTT is how you make RF: with the radio's VOX off, keying alone gives
        # only sidetone/ALC, and holding PTT is what puts RF out.
        self.ptt_btn.setEnabled((not vox) and self.radio.connected)
        # Drive the K3's own VOX (VX) ONLY for CW, where VOX = "hit-the-key
        # transmit" and VOX-off means PTT is needed for RF.
        #
        # For voice/data we must NOT touch the radio's VOX. Forcing VX0 here was a
        # regression (0.9.x) that broke data/FT8 transmit: on a RemoteRig data
        # setup the K3's data VOX is what lets the incoming audio key and modulate
        # the transmitter, so turning it off left the radio keying with no audio
        # getting to the modulator -- RF out, but nothing decodable. v0.5.0 never
        # sent VX and transmitted fine; this restores that. (k3panel's own software
        # VOX still asserts PTT locally when the operator picks VOX for voice.)
        if self.radio.connected and self._keying_class() == 'cw':
            self.radio.send('VX1;' if vox else 'VX0;')

    # Default per-mode bandwidths: CW 450 Hz, SSB 2800 Hz, DATA 4000 Hz. AM/FM are
    # left as-is. These apply the first time a mode is used; after that the mode's
    # last-used BW is remembered (see _bw_for_class / _bw_mem).
    def _default_bw_hz(self, code):
        try:
            code = int(code)
        except (TypeError, ValueError):
            return None
        if code in (3, 7):     # CW, CW-R
            return 450
        if code in (1, 2):     # LSB, USB
            return 2800
        if code in (6, 9):     # DATA, DATA-R
            return 4000
        return None            # AM / FM: leave the filter alone

    def _bw_for_class(self, cls, code):
        """The BW to apply on entering this mode: the class's remembered last value
        if we have one, otherwise the mode's default. None for AM/FM (leave as-is)."""
        if cls in self._bw_mem:
            return self._bw_mem[cls]
        return self._default_bw_hz(code)

    def _default_center_hz(self, cls):
        """The passband center (IS) to return to on entering a mode class: the CW
        sidetone pitch for CW, 1500 Hz for SSB and DATA, None (leave) for AM/FM."""
        if cls == 'cw':
            return self._cw_pitch_hz()
        if cls in ('ssb', 'data'):
            return 1500
        return None

    def _set_center(self, hz):
        """Set the passband center (IS) and reflect it in the UI."""
        if hz is None:
            return
        hz = max(0, min(9999, int(hz)))
        self.is_spin.blockSignals(True); self.is_spin.setValue(hz); self.is_spin.blockSignals(False)
        self.radio.send(f'IS {hz:04d};')

    def _apply_a_mode(self, code, bw='default'):
        """Set VFO A mode (MD) with its side effects. `bw` chooses the filter applied
        once the mode change is CONFIRMED: 'default' = the mode's remembered-or-default
        BW (a dropdown pick); an int = that exact BW (a VFO copy/swap, carrying its own
        bandwidth); None = leave the current BW. The center (IS) is always returned to
        the mode's canonical value. BW and center are applied in _settle_a_mode, after
        the radio agrees the mode took -- doing it here let the radio's own per-mode
        filter recall (and the MD re-assert) clobber them."""
        if code is None:
            return
        self._set_combo(self.mode_box, int(code) if str(code).isdigit() else code)
        self.radio.params['MD'] = str(code)
        self._apply_keying_for_mode()
        cls = self._mode_class(int(code)) if str(code).isdigit() else None
        self._settle_bw = self._bw_for_class(cls, code) if bw == 'default' else bw
        self._settle_cls = cls
        self._settle_pending = True
        # Remember the mode we asked for so the MD reply can confirm it actually
        # took. On a high-latency remote link (or back-to-back with the BW set that
        # follows) the K3 sometimes drops the MD set, which showed up as the mode
        # "sliding back" when the re-query returned the old value. on_param()
        # re-asserts MD a few times, then settles BW + center once it agrees.
        self._mode_a_want = str(code)
        self._mode_a_tries = 4
        self._after_change(f'MD{code};')

    def _settle_a_mode(self):
        """Apply the pending VFO-A bandwidth and passband center, now that the mode
        change is confirmed. Called from on_param() when the radio reports the mode
        we asked for (or after the re-assert retries are exhausted)."""
        if not self._settle_pending:
            return
        self._settle_pending = False
        if self._settle_bw is not None:
            self._set_bw_a(self._settle_bw)
            self.radio.send('BW;')                 # read back the actual (quantized) value
        cls = self._settle_cls
        if cls == 'cw':
            # Center on the CW pitch: refresh the pitch from the radio first, then
            # set IS to it a moment later (the reply updates params['CW']).
            self.radio.send('CW;')
            QTimer.singleShot(300, lambda: self._set_center(self._cw_pitch_hz()))
        else:
            self._set_center(self._default_center_hz(cls))

    def _apply_b_mode(self, code, bw='default'):
        """Set VFO B mode (MD$); `bw` as in _apply_a_mode (B has no IS/center and no
        re-assert, so its BW is applied after a short settle delay)."""
        if code is None:
            return
        self._set_combo(self.mode_box_b, int(code) if str(code).isdigit() else code)
        self.radio.send(f'MD${code};')
        self.radio.params['MD$'] = str(code)
        cls = self._mode_class(int(code)) if str(code).isdigit() else None
        hz = self._bw_for_class(cls, code) if bw == 'default' else bw
        if hz is not None:
            QTimer.singleShot(400, lambda h=hz: self._set_bw_b(h))

    def _on_mode_a_changed(self):
        # Changing mode from the app is a CAT set, which AI2 does NOT echo, so
        # update the keying class right away rather than waiting for the re-query.
        self._apply_a_mode(self.mode_box.currentData(), bw='default')

    def _on_mode_b_changed(self):
        self._apply_b_mode(self.mode_box_b.currentData(), bw='default')

    def _apply_keying_for_mode(self):
        """On connect / mode change, set the VOX/PTT switch from this mode's saved
        preference. CW defaults to VOX (break-in; no mic keying), voice to PTT."""
        md = self.radio.param('MD')
        if not md or not md[:1].isdigit():
            return
        cls = self._mode_class(int(md[:1]))
        if cls is None:
            return
        if cls == self._cur_mode_class:
            # same mode (e.g. the confirming re-query): refresh the UI only, and
            # do NOT drop transmit — that would cut a burst just started.
            self._update_send_mode_ui(self.send_mode_btn.isChecked())
            return
        self._persist_tx_for_mode(self._cur_mode_class)   # save the outgoing mode's TX controls
        self._cur_mode_class = cls
        if self.cw_macros is not None:
            self.cw_macros._sync_rst_to_mode()      # 599 for CW, 59 for phone
        self._restore_tx_for_mode(cls)                     # recall this mode's TX controls (CP off for DATA)
        pref = self.settings.value(f'key_{cls}', 'vox' if cls == 'cw' else 'ptt')
        vox = (pref == 'vox')
        # Mode changed: start from RX. Not when a TCI program is transmitting: it
        # sets DATA just before it keys, so this report arrives mid-transmission.
        if not getattr(self.radio.link, 'tx_external', False):
            self._drop_tx()
        self.send_mode_btn.blockSignals(True)
        self.send_mode_btn.setChecked(vox)
        self.send_mode_btn.blockSignals(False)
        self._update_send_mode_ui(vox)
        # Auto-open the CW window when VFO A moves into CW (the usual TX VFO).
        if cls == 'cw':
            self._open_cw_macros(auto=True)

    def _vox_tick(self):
        """Fast poll: update the mic meter, and — only in a voice mode with VOX
        selected — key/unkey the radio from the computer mic level with a hang
        time. The mic NEVER keys the radio in CW (keying is via the paddle)."""
        link = self.radio.link
        lvl = getattr(link, 'mic_level', 0) if link else 0
        if hasattr(self, 'miclevel'):
            self.miclevel.setValue(lvl)
        if getattr(link, 'tx_external', False):    # a TCI program is transmitting
            return
        voice = self._keying_class() in ('ssb', 'data', 'amfm')
        if not (self.radio.connected and link and self.send_mode_btn.isChecked() and voice):
            if self._vox_keyed:                    # conditions gone: drop any VOX TX
                self._vox_keyed = False
                self.radio.set_ptt(False)
                self._update_vfo_highlight()
            return
        now = time.monotonic()
        if lvl >= self.vox_thresh.value():
            self._vox_deadline = now + self.vox_hang.value() / 1000.0
            if not self._vox_keyed:
                self._vox_keyed = True
                self.radio.set_ptt(True)
                self._update_vfo_highlight()
        elif self._vox_keyed and now >= self._vox_deadline:
            self._vox_keyed = False
            self.radio.set_ptt(False)
            self._update_vfo_highlight()

    def _on_swmic(self, v):
        self.swmic_lbl.setText(f'{v}%')
        if self.radio.link:
            self.radio.link.mic_gain = v / 100.0
        self._remember_tx_setting('swmic', v)

    def _on_mic_released(self):
        v = self.mic.value()
        self.radio.send(f'MG{v:03d};')
        self._remember_tx_setting('mg', v)

    def _on_cmp_released(self):
        v = self.cmp.value()
        self.radio.send(f'CP{v:03d};')
        self._remember_tx_setting('cp', v)

    def _remember_tx_setting(self, key, value):
        """Persist a transmit control (mic gain, TX audio gain, compression) under
        the CURRENT mode class, so each mode keeps its own value. No-op until a
        mode class is known (i.e. connected and VFO A mode read)."""
        cls = self._cur_mode_class
        if cls:
            self.settings.setValue(f'{key}_{cls}', int(value)); self.settings.sync()

    ML_TIP = ("The K3's monitor in the mode it is in: the sidetone in CW, your own transmit audio in "
              "SSB, DATA, AM and FM. Outside CW it starts at 0 each time you connect or change to "
              "another kind of mode; turn it up here to listen to yourself.")

    def set_monitor(self, level):
        """Set the K3's monitor level for the mode it is in, and read it back."""
        self.radio.send(f'ML{int(level):03d};')
        self.radio.send('ML;')

    def _monitor_for_mode(self, cls):
        """The K3 keeps ML for each kind of mode. In CW it is the sidetone, and is left
        as the operator has it. In the others it is the transmit audio coming back
        over the link, which a program listening to the K3 takes for a received
        signal, so it starts at 0. Called only once the radio has CONFIRMED its mode:
        sent any earlier, the 0 would land on the mode being left."""
        if cls is None or cls == self._ml_class:
            return                                 # the operator may have turned it up
        self._ml_class = cls
        if cls != 'cw':
            self.set_monitor(0)
        elif isinstance(self._ml_due, int):
            due, self._ml_due = self._ml_due, None
            self.set_monitor(due)
        else:
            self.radio.send('ML;')                 # show the sidetone level (see on_param)

    def _persist_tx_for_mode(self, cls):
        """Snapshot the TX controls as they stand now under the mode class we are
        LEAVING, so returning to that mode restores what was showing."""
        if not cls:
            return
        self.settings.setValue(f'mg_{cls}', self.mic.value())
        self.settings.setValue(f'swmic_{cls}', self.swmic.value())
        self.settings.setValue(f'cp_{cls}', self.cmp.value())
        self.settings.sync()

    def _restore_tx_for_mode(self, cls):
        """Recall the TX controls for the mode class we are ENTERING. Speech
        compression is forced OFF for DATA (and CW, which doesn't use the mic) --
        compression on a digital signal only distorts and widens it -- and the
        saved value is restored for SSB/AM-FM. Mic gain and TX audio gain are
        restored to this mode's remembered values when we have them."""
        if not self.radio.connected:
            return
        mg = self.settings.value(f'mg_{cls}', None)
        if mg is not None:
            try:
                v = max(0, min(60, int(mg)))
                self.mic.blockSignals(True); self.mic.setValue(v); self.mic.blockSignals(False)
                self.mic_lbl.setText(str(v))
                self.radio.send(f'MG{v:03d};')
            except (TypeError, ValueError):
                pass
        sw = self.settings.value(f'swmic_{cls}', None)
        if sw is not None:
            try:
                self.swmic.setValue(max(0, min(300, int(sw))))   # _on_swmic applies mic_gain
            except (TypeError, ValueError):
                pass
        if cls in ('data', 'cw'):                                 # compression OFF for data/cw
            self.cmp.blockSignals(True); self.cmp.setValue(0); self.cmp.blockSignals(False)
            self.cmp_lbl.setText('0')
            self.radio.send('CP000;')
        else:                                                     # SSB / AM-FM: restore saved
            cp = self.settings.value(f'cp_{cls}', None)
            if cp is not None:
                try:
                    v = max(0, min(40, int(cp)))
                    self.cmp.blockSignals(True); self.cmp.setValue(v); self.cmp.blockSignals(False)
                    self.cmp_lbl.setText(str(v))
                    self.radio.send(f'CP{v:03d};')
                except (TypeError, ValueError):
                    pass

    def _on_ptt(self, on):
        self.radio.set_ptt(on)
        self._update_vfo_highlight()

    def _on_tune(self, on):
        if on:
            self.radio.send('SWH16;')              # K3 TUNE: carrier + ATU tune if in-line
            QTimer.singleShot(20000, self._tune_timeout)   # safety auto-stop
        else:
            self.radio.send('RX;')                 # exit TUNE
        self._update_vfo_highlight()

    def _tune_timeout(self):
        if self.tune_btn.isChecked():
            self.tune_btn.setChecked(False)
            self.radio.send('RX;')
            self._update_vfo_highlight()

    # ---- ATU in-line/bypass (tracked locally; not CAT-readable) ----
    def _on_atu_toggle(self):
        self.radio.send('SWH19;')                  # toggle ATU in-line / bypass
        self._atu_inline = not self._atu_inline
        self._set_atu_display()
        self.settings.setValue('atu_inline', self._atu_inline)

    def _atu_menu(self, pos):
        m = QMenu(self)
        a_in = m.addAction('Mark as In-line (no command)')
        a_out = m.addAction('Mark as Bypass (no command)')
        act = m.exec(self.atu_btn.mapToGlobal(pos))
        if act == a_in:
            self._atu_inline = True
        elif act == a_out:
            self._atu_inline = False
        else:
            return
        self._set_atu_display()
        self.settings.setValue('atu_inline', self._atu_inline)

    def _set_atu_display(self):
        self.atu_btn.setText('ATU In' if self._atu_inline else 'ATU Out')
        self.atu_btn.setStyleSheet(
            'background-color: %s;' % ('limegreen' if self._atu_inline else 'gold'))

    def _on_ant_toggle(self):
        self._ant = 2 if self._ant == 1 else 1
        self.radio.send(f'AN{self._ant};')         # switch the K3 antenna
        self._set_ant_display()
        self.settings.setValue('ant', self._ant)

    def _ant_menu(self, pos):
        m = QMenu(self)
        a1 = m.addAction('Mark as ANT 1 (no command)')
        a2 = m.addAction('Mark as ANT 2 (no command)')
        act = m.exec(self.ant_btn.mapToGlobal(pos))
        if act == a1:
            self._ant = 1
        elif act == a2:
            self._ant = 2
        else:
            return
        self._set_ant_display()
        self.settings.setValue('ant', self._ant)

    def _set_ant_display(self):
        self.ant_btn.setText(f'ANT {self._ant}')
        self.ant_btn.setStyleSheet(
            'background-color: %s;' % ('#4da3ff' if self._ant == 1 else '#ffb74d'))

    def _on_essb(self, on):
        self.radio.send(f'ES{1 if on else 0};')
        self.essb_btn.setText('Extended SSB (wide)' if on else 'Extended SSB (off)')

    def _set_agc(self, code):
        self.radio.send(f'GT{code};')
        self._reflect_agc(code)

    def _reflect_agc(self, code):
        self.agc_fast.setChecked(code == AGC_FAST)
        self.agc_slow.setChecked(code == AGC_SLOW)
        self.agc_off.setChecked(code == AGC_OFF)

    def _apply_is(self):
        self.radio.send(f'IS {self.is_spin.value():04d};')

    def _center_is(self):
        self.radio.send('IS 9999;')
        QTimer.singleShot(300, lambda: self.radio.send('IS;'))   # read back the new center

    # Volume is a 0-10 step control: 0 = off, 5 = unity (0 dB), 10 = +10 dB
    # (max). 2 dB per step. Digital gain scales signal AND noise together, so
    # it sets listening level, not SNR -- for a louder, cleaner signal raise the
    # radio AF (just below where it distorts) rather than boosting here. Peaks
    # are soft-limited downstream.
    VOL_UNITY_STEP = 5      # slider step that gives unity gain (0 dB)
    VOL_DB_PER_STEP = 2     # dB change per slider step
    VOL_DEFAULT = 5         # default listening level (+2 dB)

    @classmethod
    def _vol_to_gain(cls, v):
        if v <= 0:
            return 0.0
        return 10.0 ** (((v - cls.VOL_UNITY_STEP) * cls.VOL_DB_PER_STEP) / 20.0)

    @classmethod
    def _vol_db(cls, v):
        return (v - cls.VOL_UNITY_STEP) * cls.VOL_DB_PER_STEP

    def _on_volume(self, v):
        # Keep the Audio-tab and Radio-tab volume sliders in step (guarded so
        # the mutual updates don't recurse).
        if getattr(self, '_vol_syncing', False):
            return
        self._vol_syncing = True
        try:
            for sl in (getattr(self, 'vol', None), getattr(self, 'vol_r', None)):
                if sl is not None and sl.value() != v:
                    sl.setValue(v)
        finally:
            self._vol_syncing = False
        if v <= 0:
            txt = 'off'
        else:
            d = self._vol_db(v)
            txt = '0 dB' if d == 0 else f'{d:+d} dB'
        for lbl in (getattr(self, 'vol_lbl', None), getattr(self, 'vol_lbl_r', None)):
            if lbl is not None:
                lbl.setText(txt)
        if getattr(self, 'audio', None):
            self.audio.play_gain = self._vol_to_gain(v)

    def _on_mute(self, on):
        self.mute_btn.setText('Muted' if on else 'Mute')
        if self.audio:
            self.audio.muted = on
        self._show_audio_devices()

    def _on_jitter(self, ms):
        if self.audio:
            self.audio.target = max(1, ms // 20)

    def _radio_off(self):
        if not self.radio.connected:
            self.status.setText('Not connected.'); return
        self.radio.send('PS0;')                       # power down (antenna grounds via relay)
        self.status.setText('Powering radio off…')
        QTimer.singleShot(600, self._teardown_connection)

    def _disconnect(self):
        if self.radio.connected:
            self.toggle_connect()

    def _teardown_connection(self):
        """Close audio + the RRC link and reflect it in the UI. Separate from the
        PS0 power-down so a disconnect can send PS0 first, wait for it to go out, then
        tear down."""
        if self.audio:
            self.audio.close(); self.audio = None
        self.radio.close()
        self._set_connect_text('Connect'); self._set_led('grey')
        self._show_audio_devices()
        self.status.setText('Disconnected.')

    # ---------- link-loss watchdog ----------
    LOST_WARN_S = 5.0        # no CAT reply for this long -> 'connection lost' popup
    LOST_DROP_S = 10.0       # ...and this long -> give up and disconnect

    def _conn_watchdog(self):
        if not self.radio.connected:
            if self._lost_warned:
                self._lost_warned = False
                self._close_lost_box()
            return
        gap = time.monotonic() - getattr(self.radio, 'last_rx', 0.0)
        if gap >= self.LOST_DROP_S:
            # No response for 10 s: the K3 is unreachable (power/satellite drop).
            # Drop the link cleanly -- don't try PS0, it can't reach the radio.
            self._lost_warned = False
            self._close_lost_box()
            self._teardown_connection()
            self.status.setText('Connection lost — no response from the K3 for 10 s. Disconnected.')
            self._set_led('grey')
            return
        if gap >= self.LOST_WARN_S and not self._lost_warned:
            self._lost_warned = True
            self._set_led('red')
            self.status.setText('Connection lost — no data from the K3; trying to recover…')
            self._show_lost_box()
        elif gap < self.LOST_WARN_S and self._lost_warned:
            # Data is flowing again -- recovered before the 10 s drop.
            self._lost_warned = False
            self._close_lost_box()
            self.radio.send('PS;')     # refresh the power LED to the radio's real state
            self.status.setText('Connection recovered.')

    def _show_lost_box(self):
        if self._lost_box is not None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('Connection lost')
        box.setText('No data from the K3 for 5 seconds.')
        box.setInformativeText('The link to the radio may have dropped (power or satellite '
                               'outage). k3panel will keep trying; it disconnects if nothing '
                               'comes back within 10 seconds. This closes automatically if the '
                               'connection recovers.')
        box.setStandardButtons(QMessageBox.StandardButton.Close)
        box.setModal(False)
        box.finished.connect(lambda _=0: setattr(self, '_lost_box', None))
        self._lost_box = box
        box.show()

    def _close_lost_box(self):
        if self._lost_box is not None:
            b = self._lost_box
            self._lost_box = None
            b.close()

    def _update_vfo_highlight(self):
        tx_vfo = 'B' if self.radio.param('FT') == '1' else 'A'
        txing = (self.radio.ptt or getattr(self.radio.link, 'tx_tune', False) or self._tq_tx)
        for name, wdg in (('A', self.vfoa), ('B', self.vfob)):
            if name == tx_vfo:
                color = '#0d47a1' if txing else '#64b5f6'   # dark blue TXing, light blue = TX VFO
                wdg.setStyleSheet(f'background-color: {color}; border-radius: 4px;')
            else:
                wdg.setStyleSheet('')

    def _set_bw_a(self, hz):                       # set VFO A bandwidth (BW) + UI
        if hz is None:
            return
        self._set_bw_combo(self.bw_box, hz)
        self.radio.send(f'BW{hz // 10:04d};')

    def _set_bw_b(self, hz):                        # set VFO B bandwidth (BW$) + UI
        if hz is None:
            return
        self._set_bw_combo(self.bw_box_b, hz)
        self.radio.send(f'BW${hz // 10:04d};')

    def _a_to_b(self):                             # copy VFO A -> B (freq + mode + BW)
        hz = self.vfoa.hz
        self.radio.send(f'FB{hz:011d};'); self.vfob.set_hz(hz)
        # Carry A's actual BW across (not the mode default), so B matches A.
        self._apply_b_mode(self.mode_box.currentData(), bw=self.bw_box.currentData())

    def _b_to_a(self):                             # copy VFO B -> A (freq + mode + BW)
        hz = self.vfob.hz
        self.radio.send(f'FA{hz:011d};'); self.vfoa.set_hz(hz)
        self._apply_a_mode(self.mode_box_b.currentData(), bw=self.bw_box_b.currentData())

    def _swap_ab(self):                            # swap A <-> B (freq + mode + BW)
        a, b = self.vfoa.hz, self.vfob.hz
        ca, cb = self.mode_box.currentData(), self.mode_box_b.currentData()
        ba, bb = self.bw_box.currentData(), self.bw_box_b.currentData()
        self.radio.send(f'FA{b:011d};'); self.radio.send(f'FB{a:011d};')
        self.vfoa.set_hz(b); self.vfob.set_hz(a)
        # Carry each VFO's OWN bandwidth across with its mode (not the mode default,
        # and not left behind). VFO A's BW is applied once its mode is confirmed
        # (_settle_a_mode), so the radio's per-mode filter recall can't clobber it.
        self._apply_b_mode(ca, bw=ba)
        self._apply_a_mode(cb, bw=bb)

    def _rit_xit(self, base, on):
        self.radio.send(f'{base}{1 if on else 0};')
        self.radio.send(f'{base};')                # confirm the on/off state back
        self.radio.send('RO;')
        self._update_rit_style()

    def _fmt_off(self, hz):
        sign = '+' if hz > 0 else '-' if hz < 0 else ''
        return f'{sign}{abs(hz)} Hz'

    def _rit_bump(self, delta):                    # +/- buttons / wheel: _rit_step Hz
        self._rit_adjust(delta * self._rit_step)

    def _rit_adjust(self, hz):                     # absolute RO, shift by hz
        # An RO offset only shifts RX when RIT (or XIT) is engaged -- otherwise the
        # pitch never changes, which looks like "it did nothing". So engage RIT if
        # neither is on. setChecked() does not emit clicked(), so we send RT1 here.
        if not (self.rit_btn.isChecked() or self.xit_btn.isChecked()):
            self.rit_btn.setChecked(True)
            self.radio.send('RT1;')
        self._rit_off = max(-9999, min(9999, self._rit_off + int(hz)))
        s = '-' if self._rit_off < 0 else '+'
        self.radio.send(f'RO{s}{abs(self._rit_off):04d};')
        self.radio.send('RO;')                     # read back so the label is confirmed
        self.rit_off.setText(self._fmt_off(self._rit_off))
        self._update_rit_style()
        self.status.setText(f'RIT {self._fmt_off(self._rit_off)}')

    # ---------- PowerMate knob ----------
    KNOB_STATES = {'off': 'off', 'connected': 'connected', 'waiting': 'not plugged in',
                   'in use': 'in use by another program', 'no access': 'no permission to read it'}

    def _knob_status_update(self, dev, s):
        # Each knob has its own status line, on the Knobs tab.
        label, enable = ((self.sx_status, self.sx_enable) if dev == 'ShuttleXpress' else
                         (self.knob_status, self.pm_enable))
        if s != 'off' and not enable.isChecked():
            return                                     # a late word from a reader that was just switched off
        label.setText(self.KNOB_STATES.get(s, s))
        label.setStyleSheet('color:#2e7d32; font-weight:bold;' if s == 'connected' else
                            'color:#c62828;' if s in ('in use', 'no access') else 'color:#888;')

    def _name_sx_buttons(self):
        # Mark the button whose function the wheel and the ring drive now.
        for i, label in enumerate(self.sx_name):
            on = i == self._sx_active
            label.setText(f"{'▸ ' if on else ''}Button {i + 1}")
            label.setStyleSheet('font-weight: bold;' if on else '')

    def _shuttle_pos(self, pos):
        # The spring-loaded ring sets a tuning RATE: hold it off-center to sweep the
        # VFO, faster the further it's pushed; it springs back to 0 to stop.
        self._shuttle_rate = int(pos)
        if self._shuttle_rate != 0 and self._shuttle_timer is None:
            self._shuttle_ticks = 0
            self._shuttle_timer = QTimer(self)
            self._shuttle_timer.timeout.connect(self._shuttle_tick)
            self._shuttle_timer.start(100)
        elif self._shuttle_rate == 0 and self._shuttle_timer is not None:
            self._shuttle_timer.stop(); self._shuttle_timer = None

    def _shuttle_tick(self):
        pos = self._shuttle_rate
        if not pos or not self.radio.connected:
            return
        # The ring is a rate control. Tuning (VFO, RIT, XIT): |pos| detents per tick. CW speed,
        # bandwidth and volume have few steps and would be at their end at once, so they move
        # one step at a time, more often the further the ring is turned.
        if self._shuttle_func not in ('wpm', 'bw', 'vol'):
            self._knob_apply(self._shuttle_func, pos)
        elif self._shuttle_ticks % max(1, 8 - abs(pos)) == 0:
            self._knob_apply(self._shuttle_func, 1 if pos > 0 else -1)
        self._shuttle_ticks += 1

    def _shuttle_button(self, idx, down):
        # Each button picks what the jog/ring adjusts (configured on the Knobs tab).
        if not down or idx < 0 or idx >= len(getattr(self, 'sx_btn', [])):
            return
        func = self.sx_btn[idx].currentData()
        self._shuttle_func = func
        self._sx_active = idx; self._name_sx_buttons()
        if func == 'rit' and not self.rit_btn.isChecked():
            self.rit_btn.setChecked(True); self.radio.send('RT1;')
        elif func == 'xit' and not self.xit_btn.isChecked():
            self.xit_btn.setChecked(True); self.radio.send('XT1;')
        label = dict((c, l) for l, c in KNOB_FUNCS).get(func, func)
        self.status.setText(f'ShuttleXpress jog: {label}')

    def _on_knob_func(self, _=0):
        self.settings.setValue('knob_func', self.knob_func.currentData()); self.settings.sync()
        self.status.setText(f'Knob: {self.knob_func.currentText()}')

    def _on_pm_enable(self, on):
        self.settings.setValue('pm_enable', 'true' if on else 'false'); self.settings.sync()
        if on:
            if self.powermate is None:
                try:
                    from powermate import PowerMate
                    self.powermate = PowerMate()
                    self.powermate.rotated.connect(self._knob_rotated)
                    self.powermate.pressed.connect(self._knob_pressed)
                    self.powermate.status.connect(lambda st: self._knob_status_update('PowerMate', st))
                except Exception as e:
                    self.status.setText(f'PowerMate: {e}')
            if self.powermate is not None and self.powermate.available():
                self.powermate.start()
            elif self.powermate is not None:
                self._knob_nopkg('PowerMate')
        else:
            if self.powermate is not None:
                self.powermate.stop()
            self._knob_status_update('PowerMate', 'off')

    def _on_sx_enable(self, on):
        self.settings.setValue('sx_enable', 'true' if on else 'false'); self.settings.sync()
        if on:
            if self.shuttle_knob is None:
                try:
                    from shuttle import ShuttleXpress
                    self.shuttle_knob = ShuttleXpress()
                    self.shuttle_knob.jog.connect(self._shuttle_jog)
                    self.shuttle_knob.shuttle.connect(self._shuttle_pos)
                    self.shuttle_knob.button.connect(self._shuttle_button)
                    self.shuttle_knob.status.connect(lambda st: self._knob_status_update('ShuttleXpress', st))
                except Exception as e:
                    self.status.setText(f'ShuttleXpress: {e}')
            if self.shuttle_knob is not None and self.shuttle_knob.available():
                self.shuttle_knob.start()
            elif self.shuttle_knob is not None:
                self._knob_nopkg('ShuttleXpress')
        else:
            if self.shuttle_knob is not None:
                self.shuttle_knob.stop()
            if self._shuttle_timer is not None:
                self._shuttle_timer.stop(); self._shuttle_timer = None
            self._knob_status_update('ShuttleXpress', 'off')

    def _knob_nopkg(self, dev):
        import sys as _sys
        pkg = 'evdev' if dev == 'PowerMate' and _sys.platform.startswith('linux') else 'hidapi'
        self._knob_status_update(dev, f'needs {pkg}')
        self.status.setText(f'Knob needs {pkg}: pip install {pkg}')

    def _on_sx_btn(self, i):
        self.settings.setValue(f'sx_btn_{i}', self.sx_btn[i].currentData()); self.settings.sync()
        if i == self._sx_active:                       # the chosen button: it counts at once
            self._shuttle_func = self.sx_btn[i].currentData()

    def _shuttle_jog(self, delta):
        # ShuttleXpress jog wheel: drive whichever function the last-pressed button chose.
        self._knob_turned = True
        self._knob_apply(self._shuttle_func, delta)

    def _knob_apply(self, func, delta, fine=False):
        # Apply +/- detents to one jog function. Shared by PowerMate and ShuttleXpress.
        if not self.radio.connected or not func:
            return
        if func == 'wpm':
            self._knob_wpm(delta); return
        if func == 'vol':
            self._vol_adjust(delta); return
        if func == 'bw':
            self._bw_step(delta); return
        step = 1 if fine else (self.knob_step.currentData() or 10)
        hz = delta * step
        if func == 'vfob':
            self._tune_b_by(hz)
        elif func in ('rit', 'xit'):
            self._rit_adjust(hz)
        else:                                   # 'vfoa' (and legacy 'tune')
            self._tune_by(hz)

    def _tune_b_by(self, hz):
        self.vfob.set_hz(self.vfob.hz + int(hz))
        self.radio.send(f'FB{self.vfob.hz:011d};')

    def _vol_adjust(self, delta):
        # The local volume (Vol on the Radio tab, Volume on the Audio tab), one 2 dB step per
        # detent. Not the radio's AF gain: past about 50% that overdrives the RemoteRig's encoder.
        v = max(0, min(10, self.vol.value() + int(delta)))
        if v != self.vol.value():
            self.vol.setValue(v)                   # -> _on_volume: the other slider, the labels, the sound
            self.settings.setValue('volume', v)
        self.status.setText(f'Volume {self.vol_lbl.text()}')

    def _bw_step(self, delta):
        cur = self.bw_box.currentData()
        try:
            i = BW_PRESETS.index(cur)
        except ValueError:
            i = 0
        i = max(0, min(len(BW_PRESETS) - 1, i + int(round(delta))))
        self._set_bw_a(BW_PRESETS[i])

    def _knob_pressed(self, down):
        if down:
            self._knob_press_t = time.monotonic()
            self._knob_turned = False
            self._knob_fine = True
        else:
            self._knob_fine = False
            # A quick tap with no turning cycles the function; a hold (or press-and-
            # turn) was a fine-tune gesture and must not switch.
            if (time.monotonic() - self._knob_press_t) < 0.4 and not self._knob_turned:
                i = (self.knob_func.currentIndex() + 1) % self.knob_func.count()
                self.knob_func.setCurrentIndex(i)
                self._on_knob_func()

    def _knob_rotated(self, delta):
        if not self.radio.connected:
            return
        self._knob_turned = True
        self._knob_apply(self.knob_func.currentData(), delta, fine=self._knob_fine)

    def _tune_by(self, hz):
        self.vfoa.set_hz(self.vfoa.hz + int(hz))   # clamps internally; emits no signal
        self.radio.send(f'FA{self.vfoa.hz:011d};')

    def _knob_wpm(self, delta):
        v = max(8, min(99, self._cw_wpm + int(delta)))
        if v == self._cw_wpm:
            return
        self._cw_wpm = v
        self.radio.send(f'KS{v:03d};'); self.radio.set_cw_wpm(v)
        if self.keyer is not None:
            self.keyer.set_wpm(v)
        if self._iambic is not None:
            self._iambic.set_wpm(v)
        self.settings.setValue('cw_wpm', v); self.settings.sync()
        if self.cw_macros is not None:
            self.cw_macros.wpm.blockSignals(True)
            self.cw_macros.wpm.setEditText(str(v))
            self.cw_macros.wpm.blockSignals(False)
        self.status.setText(f'WPM {v}')

    # ---------- WSJT-X presence (so JTAlert / N1MM accept logged QSOs) ----------
    def _update_presence_timer(self):
        """Start or stop the Heartbeat/Status emitter to match the UDP-logging setting."""
        want = self.settings.value('log_udp_enable', 'true') in (True, 'true')
        if want and self._presence_timer is None:
            self._presence_timer = QTimer(self)
            self._presence_timer.timeout.connect(self._send_presence)
            self._presence_timer.start(15000)      # WSJT-X heartbeats every 15 s
            self._send_presence()                  # announce right away
        elif not want and self._presence_timer is not None:
            self._presence_timer.stop(); self._presence_timer = None

    def _send_presence(self):
        s = self.settings
        if s.value('log_udp_enable', 'true') not in (True, 'true'):
            return
        try:
            import wsjtxlog as W
            ident = W.with_lookup_tag(s.value('log_udp_id', 'k3panel') or 'k3panel',
                                      s.value('log_lookup', 'true') in (True, 'true'))
            host = s.value('log_udp_host', '127.0.0.1') or '127.0.0.1'
            port = int(s.value('log_udp_port', 2237))
            freq = int(getattr(self.vfoa, 'hz', 0) or 0)
            md = self.radio.params.get('MD', '3') if self.radio else '3'
            mode = W.mode_for_md(md)
            mycall = s.value('cw_mycall', '') or ''
            cw = self.cw_macros                    # whom we are working, so that the logger can look the call up
            call = cw.call_entry.text().strip().upper() if cw is not None else ''
            W.send_udp(host, port,
                       W.heartbeat(ident),
                       W.status(ident, freq, mode, mycall, s.value('op_grid', '') or '', call,
                                cw.rst_entry.text().strip() if call else ''))
        except Exception:
            pass

    def _rit_clear(self):
        self._rit_off = 0
        self.radio.send('RC;')
        self.rit_off.setText('0 Hz')
        self._update_rit_style()
        self.status.setText('RIT cleared.')

    def _update_rit_style(self):
        # Highlight the offset when it is actually in effect (engaged + nonzero), so
        # there is a clear visual that RIT is doing something.
        active = (self.rit_btn.isChecked() or self.xit_btn.isChecked()) and self._rit_off != 0
        self.rit_off.setStyleSheet('color:#e67e22; font-weight:bold;' if active else '')

    def eventFilter(self, obj, ev):
        if obj is self.rit_off and ev.type() == QEvent.Type.Wheel:
            self._rit_bump(1 if ev.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, ev)

    def _apply_bw(self):
        hz = self.bw_box.currentData()
        self.radio.send(f'BW{hz // 10:04d};')
        self.radio.send('BW;')                     # read back the actual (quantized) value
        self._remember_bw(hz)                      # this becomes the mode's last value

    def _apply_bw_b(self):
        hz = self.bw_box_b.currentData()
        self.radio.send(f'BW${hz // 10:04d};')
        self.radio.send('BW$;')
        self._remember_bw(hz)

    def _remember_bw(self, hz):
        """Record this bandwidth as the current VFO-A mode class's last-used value,
        so returning to that mode restores it (its default applies only the first
        time). Keyed on VFO A's mode, which the BW dropdowns act on."""
        try:
            cls = self._mode_class(int(self.mode_box.currentData()))
        except (TypeError, ValueError):
            cls = None
        if cls in ('cw', 'ssb', 'data') and hz:
            self._bw_mem[cls] = int(hz)
            self.settings.setValue(f'bwmem_{cls}', int(hz)); self.settings.sync()

    def _set_bw_combo(self, box, hz):
        for i in range(box.count()):
            if box.itemData(i) == hz:
                box.blockSignals(True); box.setCurrentIndex(i); box.blockSignals(False); return
        items = [box.itemData(i) for i in range(box.count())]
        idx = sum(1 for v in items if v is not None and v < hz)
        box.blockSignals(True)
        box.insertItem(idx, f'{hz} Hz', hz); box.setCurrentIndex(idx)
        box.blockSignals(False)

    def _on_split(self, on):
        self.radio.send(f'FT{1 if on else 0};')
        self.radio.params['FT'] = '1' if on else '0'   # AI2 won't echo; update locally
        self._update_vfo_highlight()

    def _set_freq(self, entry, base):
        t = entry.text().strip()
        try:
            hz = int(round(float(t) * 1e6)) if '.' in t else int(t) * 1000
        except ValueError:
            return
        self.radio.send(f'{base}{hz:011d};')
        (self.vfoa if base == 'FA' else self.vfob).set_hz(hz)   # AI2 won't echo CAT sets
        entry.clear()

    # ---------- audio lifecycle ----------
    def _knobs_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        # Shared step per detent (tune / RIT / XIT).
        self.knob_step = QComboBox(); self.knob_step.setFixedWidth(90)
        for hz in (1, 5, 10, 15, 25, 50, 100, 500, 1000):
            self.knob_step.addItem(f'{hz} Hz', hz)
        self.knob_step.setCurrentIndex(2)          # 10 Hz
        self.knob_step.setToolTip('Step per detent when a knob tunes or adjusts RIT/XIT. '
                                  'CW speed is 1 wpm/detent; volume (on this computer) and bandwidth go one step. '
                                  'On the PowerMate, press-and-turn for 1 Hz fine steps.')
        self.knob_step.activated.connect(
            lambda _=0: (self.settings.setValue('knob_step', self.knob_step.currentData()),
                         self.settings.sync()))
        self.knob_status = QLabel('off')
        self.knob_status.setStyleSheet('color:#888;')

        # ----- Griffin PowerMate (one knob + button) -----
        pm = QGroupBox('Griffin PowerMate'); pg = QGridLayout(pm)
        self.pm_enable = QCheckBox('Enable')
        self.pm_enable.toggled.connect(self._on_pm_enable)
        self.knob_func = QComboBox(); self.knob_func.setFixedWidth(80)
        self.knob_func.addItem('Tune', 'tune'); self.knob_func.addItem('RIT', 'rit')
        self.knob_func.addItem('WPM', 'wpm')
        self.knob_func.setToolTip('What the PowerMate knob adjusts. Tap the knob to cycle this; '
                                  'press-and-turn for 1 Hz fine steps.')
        self.knob_func.activated.connect(self._on_knob_func)
        pg.addWidget(self.pm_enable, 0, 0)
        pg.addWidget(QLabel('Knob adjusts'), 0, 1)
        pg.addWidget(self.knob_func, 0, 2)
        pg.addWidget(self.knob_status, 0, 3)
        pg.setColumnStretch(3, 1)
        n1 = QLabel('Tap the knob to cycle its function; press-and-turn for fine 1 Hz steps.')
        n1.setStyleSheet('color:#888;'); n1.setWordWrap(True)
        pg.addWidget(n1, 1, 0, 1, 4)
        lay.addWidget(pm)

        # ----- Contour ShuttleXpress (jog + spring ring + 5 buttons) -----
        sx = QGroupBox('Contour ShuttleXpress'); sg = QGridLayout(sx)
        self.sx_enable = QCheckBox('Enable')
        self.sx_enable.toggled.connect(self._on_sx_enable)
        sg.addWidget(self.sx_enable, 0, 0)
        self.sx_status = QLabel('off'); self.sx_status.setStyleSheet('color:#888;')
        sg.addWidget(self.sx_status, 0, 1)
        sg.addWidget(QLabel('Press a button to choose what the jog wheel and ring adjust:'),
                     1, 0, 1, 2)
        self.sx_btn, self.sx_name = [], []
        _def = ('vfoa', 'vfob', 'wpm', 'rit', 'bw')
        for i in range(5):
            cb = QComboBox()
            for lbl, code in KNOB_FUNCS:
                cb.addItem(lbl, code)
            j = cb.findData(_def[i])
            cb.setCurrentIndex(j if j >= 0 else 0)
            cb.activated.connect(lambda _=0, i=i: self._on_sx_btn(i))
            self.sx_btn.append(cb)
            self.sx_name.append(QLabel()); sg.addWidget(self.sx_name[i], 2 + i, 0)
            sg.addWidget(cb, 2 + i, 1)
        sg.setColumnStretch(1, 1)
        self._name_sx_buttons()
        n2 = QLabel('The spring ring sweeps the selected function at variable speed; '
                    'it springs back to centre to stop.')
        n2.setStyleSheet('color:#888;'); n2.setWordWrap(True)
        sg.addWidget(n2, 7, 0, 1, 2)
        lay.addWidget(sx)

        srow = QHBoxLayout()
        srow.addWidget(QLabel('Step per detent')); srow.addWidget(self.knob_step)
        srow.addStretch(1)
        lay.addLayout(srow)
        lay.addStretch(1)
        return w

    def _make_audio(self):
        if AudioIO is None or self.radio.link is None:
            return
        indev = self.in_combo.currentData()
        outdev = self.out_combo.currentData()
        # Give the output a generous FIXED buffer (~180 ms) by default, so a GUI-
        # thread stall -- e.g. a meter widget repainting when its value changes --
        # can't starve the Python audio callback into an underrun. Those underruns
        # are the per-change 'tick' heard during meter movement: the arrived stream
        # is clean, but the callback was momentarily late and PortAudio ran dry.
        # 'high' maps here too; only an explicit 'Low' keeps a small (ticky) buffer.
        lat = self.lat_spin.value() / 1000.0       # output latency, seconds
        frames = max(1, self.jitter_spin.value() // 20)
        kw = dict(mic=True, buffer_frames=frames, in_device=indev, out_device=outdev,
                  log=lambda m: self.status.setText(str(m)))
        try:
            try:
                self.audio = AudioIO(self.radio.link, latency=lat, **kw)
            except TypeError:
                # an older rrclink.py that predates the latency argument: still
                # give audio, just without the latency hint
                self.audio = AudioIO(self.radio.link, **kw)
                self.status.setText('Audio on — update rrclink.py for latency control.')
            self.audio.play_gain = self._vol_to_gain(self.vol.value())
            self.audio.muted = self.mute_btn.isChecked()
            # fresh audio stream = fresh (un-calibrated) NR; sync the UI
            if hasattr(self, 'nr_chk') and hasattr(self.audio, 'nr'):
                self.audio.nr.set_params(*self._nr_params(self.nr_level.currentData()))
                self._reflect_nr_enabled(False)
                self.nr_status.setText('Not calibrated.')
        except Exception as e:
            self.status.setText(f'Audio disabled: {e}')
            self.audio = None
        self._show_audio_devices()

    def _show_audio_devices(self):
        if self.audio is not None:
            out = getattr(self.audio, 'out_name', '?')
            inp = getattr(self.audio, 'in_name', '?')
            muted = ' (MUTED)' if self.audio.muted else ''
            self.dev_lbl.setText(f'In use → out: {out} | in: {inp}{muted}')
        elif not self.radio.connected:
            self.dev_lbl.setText('In use → (connect to start audio)')
        else:
            self.dev_lbl.setText('In use → (audio not running)')

    def _apply_audio(self):
        if self.radio.connected:
            if self.audio:
                self.audio.close(); self.audio = None
            self._make_audio()
            self.status.setText('Audio reopened.')
        else:
            self._show_audio_devices()
        # The keyer sidetone is its own output stream, so move it to the newly
        # selected output device too (otherwise it stays on the old one -- e.g. the
        # radio audio follows to the speaker but the sidetone stays in the
        # headphones). Rebuild from the 'wanted' state so it comes back even if the
        # previous stream had failed to open on some device.
        if self._sidetone_wanted:
            self._build_sidetone()

    def _rescan_audio_devices(self):
        """Re-enumerate audio devices so ones plugged in after startup (e.g.
        headphones) show up, without restarting the app. PortAudio caches its device
        list at init, so the only way to see new devices is to tear PortAudio down
        and bring it back up -- which invalidates every open audio stream. So we stop
        the radio audio, the keyer sidetone and the spot tone first, re-init, refresh
        the dropdowns (keeping the current pick by name), then restore the streams."""
        try:
            import sounddevice as sd
        except Exception:
            self.status.setText('Audio rescan unavailable (sounddevice not installed).')
            return
        out_name = self._combo_dev_name(self.out_combo)
        in_name = self._combo_dev_name(self.in_combo)
        had_audio = self.audio is not None
        want_sidetone = self._sidetone_wanted
        # Stop everything using PortAudio before the re-init.
        if self.spot is not None:
            try: self.spot.stop()
            except Exception: pass
            self.spot = None
            if hasattr(self, 'spot_btn'):
                self.spot_btn.blockSignals(True); self.spot_btn.setChecked(False)
                self.spot_btn.blockSignals(False)
        if self._sidetone is not None:
            self._sidetone.stop(); self._sidetone = None
        if self.audio is not None:
            self.audio.close(); self.audio = None
        # Tear PortAudio down and back up so query_devices() sees new hardware.
        try:
            sd._terminate(); sd._initialize()
        except Exception as e:
            self.status.setText(f'Audio rescan: device list may be stale ({e}).')
        # Repopulate the dropdowns, preserving the current selection by name.
        ins, outs = list_audio_devices()
        for combo, devs, name in ((self.out_combo, outs, out_name),
                                  (self.in_combo, ins, in_name)):
            combo.blockSignals(True)
            combo.clear(); combo.addItem('System default', None)
            for idx, nm in devs:
                combo.addItem(f'{idx}: {nm}', idx)
            combo.blockSignals(False)
            self._restore_combo_by_name(combo, name)
        # Restore the streams that were running.
        if had_audio and self.radio.connected:
            self._make_audio()
        if want_sidetone:
            self._build_sidetone()
        self.status.setText('Audio devices rescanned.')
        self._show_audio_devices()

    def _resync_audio(self):
        """Re-establish the RemoteRig audio session (a fresh SIP INVITE), the way
        a disconnect/reconnect does -- but in one click and WITHOUT dropping the
        CAT bridge, so a connected logging program stays connected. This is the
        real cure for the 'level + character' audio change that a CAT client's
        connect-time burst can provoke in the RRC box: rebuilding only the local
        audio pipeline doesn't fix it, because the degraded stream is coming from
        the box and only a new INVITE restarts it clean."""
        if not self.radio.connected:
            self.status.setText('Connect first to resync audio.'); return
        if self._resyncing:
            return                                   # already in progress; ignore a second click
        host = self.ip_edit.text().strip()
        pw = self.pw_edit.text()
        ports = self._parse_ports(self.port_edit.text())
        if ports is None or not host:
            self.status.setText('Resync needs the Server-tab IP and port.'); return
        self._resyncing = True
        if self.audio:
            self.audio.close(); self.audio = None
        self.radio.set_codec(self.codec_box.currentData())
        # Hang up FIRST (clean SIP BYE), then pause before the new INVITE. Doing
        # the teardown and the re-INVITE in one breath (the old behaviour) left
        # the RRC box still releasing the previous call when the new INVITE
        # arrived, so it never answered -- the symptom was "disconnects and won't
        # reconnect without restarting". The box needs a moment between BYE and
        # the next INVITE; giving it one makes resync reconnect reliably.
        self.status.setText('Resyncing: hanging up…')
        self.radio.close()                           # BYE + release local sockets, link=None
        QTimer.singleShot(1500, self._resync_reconnect)

    def _resync_reconnect(self):
        self._resyncing = False
        host = self.ip_edit.text().strip()
        pw = self.pw_edit.text()
        ports = self._parse_ports(self.port_edit.text())
        if ports is None or not host:
            self.status.setText('Resync needs the Server-tab IP and port.'); return
        self.status.setText('Resyncing audio (new session)…')
        self.radio.connect_radio(host, pw, ports)    # fresh INVITE on a clean link

    # ---------- actions ----------
    def toggle_connect(self):
        if self.radio.connected:
            # Power the radio down first (if enabled) so the antenna grounds through
            # the K3's power relay, THEN tear down -- waiting ~0.6 s so the PS0 packet
            # actually goes out over the link before the sockets close.
            if self.poweroff_disc.isChecked():
                self.radio.send('PS0;')
                self.status.setText('Powering radio off, then disconnecting…')
                QTimer.singleShot(600, self._teardown_connection)
            else:
                self._teardown_connection()
            return
        host = self.ip_edit.text().strip()
        pw = self.pw_edit.text()
        ports = self._parse_ports(self.port_edit.text())
        if ports is None:
            self.status.setText('Port must be a number, or three "SIP,audio,cmd" ports.')
            self.tabs.setCurrentWidget(self.server_tab); return
        if not host:
            self.status.setText('Enter the radio IP (Server tab).')
            self.tabs.setCurrentWidget(self.server_tab); return
        self._save_settings()
        self.radio.set_codec(self.codec_box.currentData())   # match the RRC box
        self.status.setText('Connecting…')
        self.radio.connect_radio(host, pw, ports)

    @staticmethod
    def _parse_ports(text):
        """Accept a single base port (SIP, +1, +2) or an explicit 'SIP,audio,cmd'
        triple for boxes whose ports aren't the usual consecutive ascending set."""
        text = (text or '').strip()
        if ',' in text:
            try:
                parts = [int(p) for p in text.split(',')]
            except ValueError:
                return None
            return tuple(parts) if len(parts) == 3 else None
        try:
            base = int(text)
        except ValueError:
            return None
        return (base, base + 1, base + 2)

    def on_state(self, state, info=''):
        if state == 'connected':
            self._set_connect_text('Disconnect'); self.status.setText('Connected.')
            if self.audio is None:
                self._make_audio()
            if self.radio.link:
                self.radio.link.mic_gain = self.swmic.value() / 100.0
            self.radio.send(f'AG{self.af.value():03d};')   # restore last AF level
            # Nudge the AF gain up and back after connecting, so receive audio comes
            # up without touching the slider. It must happen AFTER the RRC/K3 audio
            # is actually streaming, not the instant SIP connects, or it does
            # nothing -- so it is scheduled well after connect, and repeated once.
            QTimer.singleShot(2000, self._kick_af_gain)
            QTimer.singleShot(3500, self._kick_af_gain)
            self.radio.send(f'KS{self._cw_wpm:03d};')      # restore last keyer speed
            self.radio.set_cw_wpm(self._cw_wpm)            # seed the channel-05 keying speed
            self.radio.set_cw_key_delay(self._cw_key_delay)  # seed the keying jitter buffer
            # The monitor is set up afresh for the mode this radio is in.
            self._ml_class = self._ml_due = None
            self.radio.send('MD;')
            # re-apply the sidetone mute if a keyer is active and the radio sidetone
            # is NOT wanted (checkbox unchecked = mute the K3's laggy monitor)
            if (self.keyer is not None and self.cw_macros is not None
                    and not self.cw_macros.mute_remote.isChecked()):
                self._saved_ml = None
                self.cw_macros._mute_remote()
            # Auto-start the CAT bridge once the link is settled (if wanted and not up).
            if self.bridge_auto.isChecked() and self.bridge is None:
                QTimer.singleShot(1500, self._autostart_bridge)
        elif state in ('closed', 'error'):
            self._set_connect_text('Connect'); self._set_led('grey')
            self.status.setText(f'{state}: {info}' if info else state.title())
            self._saved_ml = None                          # radio gone; re-mute on reconnect
            self._ml_class = self._ml_due = None

    def on_param(self, base, val):
        if base == 'FA':
            self.vfoa.set_hz(int(val)) if val.isdigit() else None
        elif base == 'FB':
            self.vfob.set_hz(int(val)) if val.isdigit() else None
        elif base == 'MD':
            # Verify a mode change actually took. If we asked VFO A for a mode and
            # the radio reports a different one, re-assert it (a few times) rather
            # than letting the display snap back to the old mode. Clear the intent
            # once the radio agrees or the retries run out, so we never fight a
            # mode the operator sets at the rig.
            want = self._mode_a_want
            if want is not None and val[:1] != want:
                if self._mode_a_tries > 0:
                    self._mode_a_tries -= 1
                    QTimer.singleShot(250, lambda w=want: (
                        self.radio.send(f'MD{w};'), self.radio.send('MD;')))
                    return                         # don't display the stale mode; wait for confirm
                self._mode_a_want = None           # gave up: show the radio's real mode
            elif want is not None:
                self._mode_a_want = None           # confirmed
            self._set_combo(self.mode_box, int(val) if val.isdigit() else None)
            self._apply_keying_for_mode()          # CW -> VOX, SSB -> PTT, etc.
            self._monitor_for_mode(self._mode_class(int(val)) if val.isdigit() else None)
            # Mode is now settled (confirmed or given up) -- apply its bandwidth and
            # center. Guarded, so an unsolicited MD from the rig does nothing here.
            self._settle_a_mode()
        elif base == 'MD$':
            self._set_combo(self.mode_box_b, int(val) if val.isdigit() else None)
        elif base == 'BN':
            self._set_combo(self.band_box, int(val) if val.isdigit() else None)
        elif base == 'BW' and val.isdigit():
            self._set_bw_combo(self.bw_box, int(val) * 10)
        elif base == 'BW$' and val.isdigit():
            self._set_bw_combo(self.bw_box_b, int(val) * 10)
        elif base == 'RT':
            self.rit_btn.setChecked(val == '1')
            self._update_rit_style()
        elif base == 'XT':
            self.xit_btn.setChecked(val == '1')
            self._update_rit_style()
        elif base == 'RO' and len(val) >= 5 and val[1:].isdigit():
            self._rit_off = -int(val[1:]) if val[0] == '-' else int(val[1:])
            self.rit_off.setText(self._fmt_off(self._rit_off))
            self._update_rit_style()
        elif base == 'FT':
            self.split_btn.setChecked(val == '1')
            self._update_vfo_highlight()
        elif base == 'TQ':
            tx = (val == '1')
            if tx != self._tq_tx:                 # only repaint on a real T/R edge
                self._tq_tx = tx
                self._update_vfo_highlight()
        elif base == 'AG' and val.isdigit():
            self.af.setValue(int(val))
        elif base == 'RG' and val.isdigit():
            self.rf.setValue(int(val))
        elif base == 'PC' and val[:3].isdigit():
            self.pwr.setValue(int(val[:3])); self.pwr_lbl.setText(f'PWR {int(val[:3])}')
        elif base == 'MG' and val.isdigit():
            self.mic.setValue(int(val))
        elif base == 'KS' and val.isdigit():
            self._cw_wpm = int(val)
            if self.cw_macros is not None:
                self.cw_macros.set_wpm(int(val))
        elif base == 'GT':
            self._reflect_agc(val.strip()[:3])
        elif base == 'IS':
            v = val.strip()
            if v[:1] == '9':
                self.radio.send('IS;')             # recenter echo: ask for the resolved value
            elif v.isdigit():
                self.is_spin.blockSignals(True); self.is_spin.setValue(int(v)); self.is_spin.blockSignals(False)
        elif base == 'CW' and val.strip().isdigit():
            pitch = int(val.strip()) * 10
            self.cwpitch_lbl.setText(f'{pitch} Hz')
            self.sidetone_set_pitch(pitch)   # keep the local keyer/Vail sidetone on the radio's pitch
            if self.keyer is not None:              # keep the Vail adapter's sidetone
                self.keyer.set_pitch(pitch)         # pitch in step with this radio
            self.sidetone_set_pitch(pitch)          # local keyer sidetone tracks CW pitch
        elif base == 'ML' and val.isdigit():
            self.ml.blockSignals(True); self.ml.setValue(int(val)); self.ml.blockSignals(False)
            self.ml_lbl.setText(str(int(val)))
            if self.cw_macros is not None:
                self.cw_macros.set_sidetone(int(val))
            if self._ml_due == 'mute' and self._ml_class == 'cw' and self.cw_macros is not None:
                self.cw_macros._mute_remote()      # asked for while in another mode
        elif base == 'AP':
            if self.cw_macros is not None:
                self.cw_macros.set_apf(val == '1')
        elif base == 'AN' and val.strip() in ('1', '2'):
            self._ant = int(val.strip())
            self._set_ant_display()
            self.settings.setValue('ant', self._ant)
        elif base == 'NB' and val.strip():
            self.nb_btn.blockSignals(True)
            self.nb_btn.setChecked(val.strip()[0] == '1')
            self.nb_btn.blockSignals(False)
        elif base == 'PA' and val.strip():
            self.pre_btn.blockSignals(True)
            self.pre_btn.setChecked(val.strip()[0] == '1')
            self.pre_btn.blockSignals(False)
        elif base == 'RA' and val.strip():
            self.att_btn.blockSignals(True)
            self.att_btn.setChecked(val.strip().lstrip('0') != '')   # 00=off, 01=on
            self.att_btn.blockSignals(False)
        elif base == 'CP' and val.isdigit():
            self.cmp.blockSignals(True); self.cmp.setValue(int(val)); self.cmp.blockSignals(False)
            self.cmp_lbl.setText(str(int(val)))
        elif base == 'ES':
            self.essb_btn.blockSignals(True); self.essb_btn.setChecked(val == '1'); self.essb_btn.blockSignals(False)
            self.essb_btn.setText('Extended SSB (wide)' if val == '1' else 'Extended SSB (off)')
        elif base == 'PS':
            self._set_led('limegreen' if val == '1' else 'red')
        elif base == 'SM' and val.isdigit():
            self.s_meter.setValue(min(21, int(val))); self.s_meter.setFormat(f'S {int(val)}')
        elif base == 'BG' and val[:2].isdigit() and self._was_tx:
            if self._m_settle > 0:                 # just switched TM; reply is ambiguous
                return
            bars = int(val[:2])
            if self._m_state == 'ALC':             # ALC bargraph (K3: 0-7)
                # Peak-hold like PWR: the ALC bargraph is polled against the same
                # keyed envelope, so hold the peak with a slow decay rather than
                # tracking the raw 0<->full flutter (steady reading + no repaint storm).
                a = min(7, bars)
                hold = getattr(self, '_alc_hold', 0.0)
                self._alc_hold = a if a >= hold else max(a, hold * 0.7)
                self.alc_meter.set_target(self._alc_hold)   # eased by the meter-ease timer
            else:                                  # forward power -> estimated watts
                self._pwr_bars = bars
                # The K3 reports only a 0-12 bargraph, too coarse to tell 5 W from
                # 50 W. Scale it against the set power (PC): QRP (<=10 W) full-scale
                # 12 W, otherwise 120 W. watts ~= bars/12 * full-scale. This tracks
                # the set power when the radio actually reaches it (carrier/CW); in
                # DATA it follows drive, same as the real output.
                pc = self.pwr.value() if self.pwr.value() > 0 else 10
                fs = 12 if pc <= 10 else 120
                watts = bars / 12.0 * fs
                self.pwr_meter.set_disp_max(fs)
                # Peak-hold the PWR reading. The K3's 0-12 bargraph, polled ~4x/s,
                # aliases the keyed CW envelope -- a poll lands on a key-down (full)
                # or a gap (zero) at random, so the raw reading crashes to the floor
                # between elements. Holding the peak with a slow decay shows a steady
                # "you're putting out ~X W" level, AND stops the smooth bar from
                # animating 0<->full every tick. That repaint storm on the GUI thread
                # was starving the (Python) audio callback of the GIL -> playback
                # underruns, heard as hash. (ALC already behaves like a peak reading.)
                w = min(fs, watts)
                hold = getattr(self, '_pwr_hold', 0.0)
                self._pwr_hold = w if w >= hold else max(w, hold * 0.7)
                self.pwr_meter.set_target(self._pwr_hold)  # eased by the meter-ease timer
        elif base == 'SW' and val.isdigit() and self._was_tx:
            # SWR only means something with steady forward power. At key-up and
            # key-down the K3 reports a bogus near-max SWR (forward power ~0), so
            # reject it three ways:
            raw = int(val)
            if self._pwr_bars <= 0:                           # no real power yet
                return
            if raw >= 150:                                    # 15:1+ at the edges = artifact
                return
            if time.monotonic() - self._tx_start < 1.2:       # let power settle after key-up
                return
            swr = raw / 10.0                                   # SWnnn = SWR in tenths
            self.swr_meter.setValue(max(0, min(40, raw - 10)))
            self.swr_meter.setFormat(f'SWR {swr:.1f}')
            if self.tci is not None:
                self.tci.meter = (getattr(self, '_pwr_hold', 0.0), swr)

    def _set_combo(self, box, data):
        if data is None:
            return
        for i in range(box.count()):
            if box.itemData(i) == data:
                box.blockSignals(True); box.setCurrentIndex(i); box.blockSignals(False)
                return

    def _poll_meter(self):
        if not self.radio.connected:
            return
        # The CAT arbiter routes our poll replies back to us only, so a bridge
        # client never sees them — meters keep working while the bridge runs.
        self.radio.send('TQ;')                       # track real TX/RX (covers CW, VOX)
        if self.meter_src.currentData() == 'off':
            # Meters off: poll ONLY TX/RX state (one tiny query) so the VFO still
            # lights up on transmit, but send none of the heavy BG/SM/SW meter
            # queries and update no meter widgets. TQ changes only at a T/R edge, so
            # the VFO repaints (and any GIL blip) happen just at key-up/down, not
            # continuously -- that's why Off is clean while full metering ticked.
            return
        tx = self.radio.ptt or getattr(self.radio.link, 'tx_tune', False) or self._tq_tx
        if not tx:
            # Require a few consecutive RX reads before declaring RX and clearing
            # the meters. A connected CAT client (WSJT-X) floods the link, so the
            # TQ;/BG; replies can arrive late and make a single poll LOOK like RX --
            # without this hysteresis the meters flick to zero mid-transmission.
            self._rx_confirm = getattr(self, '_rx_confirm', 0) + 1
            if self._was_tx and self._rx_confirm < 3:
                return                               # transient: hold the meters
            if self._was_tx:                         # confirmed RX: clear TX meters
                self._was_tx = False
                self._pwr_bars = 0
                self._pwr_hold = 0.0                  # clear the peak-holds on RX
                self._alc_hold = 0.0
                self.pwr_meter.reset()               # ease PWR/ALC down smoothly to idle
                self.alc_meter.reset()
                self.swr_meter.setValue(0); self.swr_meter.setFormat('SWR —')
                if self.tci is not None:
                    self.tci.meter = (0.0, 0.0)
            self.radio.send('SM;')
            return
        self._rx_confirm = 0                          # still transmitting
        now = time.monotonic()
        mode = self.meter_src.currentData() if hasattr(self, 'meter_src') else 'auto'
        if not self._was_tx:                         # entering TX
            self._was_tx = True
            self._pwr_bars = 0                        # don't trust SWR until power is up
            self._tx_start = now                      # settle window for SWR
            start = 'ALC' if mode == 'ALC' else 'PWR'
            self.radio.send('TM1;' if start == 'ALC' else 'TM0;')
            self._m_state = start; self._m_settle = 3; self._m_dwell = 12
            self._m_reassert = now + 2.0
            return                                    # let TM settle before reading
        if self._m_settle > 0:
            self._m_settle -= 1
        if mode == 'auto':
            # Share the one meter between power and ALC by dwelling on each in turn.
            self._m_dwell -= 1
            if self._m_settle == 0:
                self.radio.send('BG;')
                if self._m_state == 'PWR':
                    self.radio.send('SW;')            # SWR is under TM0 (SWR/RF)
            if self._m_dwell <= 0:                    # swap meters
                if self._m_state == 'PWR':
                    self.radio.send('TM1;'); self._m_state = 'ALC'; self._m_settle = 3; self._m_dwell = 6
                else:
                    self.radio.send('TM0;'); self._m_state = 'PWR'; self._m_settle = 3; self._m_dwell = 12
            return
        # Locked to one meter: never switch. Re-assert TM only every ~2 s (so we
        # don't flood the shared CAT link while a client polls), then just read BG.
        want = 'ALC' if mode == 'ALC' else 'PWR'
        if self._m_state != want or now >= getattr(self, '_m_reassert', 0):
            self._m_state = want
            self._m_reassert = now + 2.0
            self._m_settle = 2
            self.radio.send('TM1;' if want == 'ALC' else 'TM0;')
            return
        if self._m_settle == 0:
            self.radio.send('BG;')
            if want == 'PWR':
                self.radio.send('SW;')

    def closeEvent(self, ev):
        self._shutting_down = True                 # keep cw_open as-is through shutdown
        self._save_settings()
        self.settings.setValue('win_geom', self.saveGeometry())
        self.settings.sync()
        if self.tci is not None:
            self._tci_timer.stop(); self.tci.stop(); self.tci = None
        if self.bridge:
            self.bridge.stop()
        if self.audio:
            self.audio.close()
        if self.spot is not None:
            self.spot.stop(); self.spot = None
        if self._presence_timer is not None:
            self._presence_timer.stop(); self._presence_timer = None
        if self._shuttle_timer is not None:
            self._shuttle_timer.stop(); self._shuttle_timer = None
        if self.powermate is not None:
            self.powermate.stop()
        if self.shuttle_knob is not None:
            self.shuttle_knob.stop()
        if self.keyer is not None:
            self.keyer.close()
        self.stop_software_keyer()                  # stop iambic keyer + local sidetone
        if self.cw_macros is not None:
            self.cw_macros.close()                 # saves its geometry (see CWMacros)
        # Power the radio down on quit too (if enabled), so the antenna grounds. We
        # briefly block here so the PS0 goes out before the link closes.
        if getattr(self, 'poweroff_disc', None) is not None \
                and self.poweroff_disc.isChecked() and self.radio.connected:
            try:
                self.radio.send('PS0;'); time.sleep(0.6)
            except Exception:
                pass
        self.radio.close()
        ev.accept()


# ---- CW control pop-out (modeled on K4-Companion's CW window) ----------------
class CWMacros(QWidget):
    """Separate CW control window: a CW tab with a variable grid of programmable
    macro buttons, plus a Settings tab. Macro text expands tags at send time:
      <MYCALL> <CALL> <RST> <CNTR> <INCR> <DECR> <CLRLOG> <LOG>
      prosigns <KN> <AR> <BT> <AS> <SK> <VE>  (K3 KY chars ( + = % * !)
    Macros, grid size, station call, serial and keyer speed persist in QSettings.
    Sending uses the K3 keyer (KY)."""
    LAYOUT_VER = 3                      # bump when the layout shrinks, to re-fit old windows
    TAGS = ('MYCALL', 'CALL', 'RST', 'CNTR', 'INCR', 'DECR', 'CLRLOG', 'LOG',
            'KN', 'AR', 'BT', 'AS', 'SK', 'VE')
    PROSIGNS = {'KN': '(', 'AR': '+', 'BT': '=', 'AS': '%', 'SK': '*', 'VE': '!'}
    _CUT = str.maketrans({'9': 'N', '0': 'T'})     # CW "cut numbers" for RST (599 -> 5NN)
    # Contest serial cut numbers: 0->T, 1->A, 9->N. Single digits pad to 3 (001->TTA);
    # 10 and up are sent at natural width (10->AT) to avoid confusing the receiver.
    _SERIAL_CUT = str.maketrans({'0': 'T', '1': 'A', '9': 'N'})
    # Every integer WPM — CW speed matching when answering a station is exacting.
    WPM_PRESETS = [str(w) for w in range(10, 51)]
    DEFAULTS = [
        ('CQ',   'CQ CQ CQ DE <MYCALL> <MYCALL> K'),
        ('QRZ',  'QRZ DE <MYCALL>'),
        ('Call', '<CALL> DE <MYCALL>'),
        ('Rpt',  '<CALL> UR <RST> <RST> BK'),
        ('Exch', '<CALL> <RST> <CNTR>'),
        ('TU',   'TU <MYCALL> <INCR>'),
        ('73',   '73 DE <MYCALL> <SK>'),
        ('AGN',  'AGN?'),
        ('Name', 'NAME HR IS '),
        ('QTH',  'QTH IS '),
        ('', ''), ('', ''),
    ]

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.s = panel.settings
        self.setWindowTitle('CW')
        # Shrink the whole window's font a couple of points (child widgets inherit),
        # to make the CW window as compact as possible without distorting the text.
        f = self.font()
        ps = f.pointSize()
        if ps <= 0:
            ps = QApplication.instance().font().pointSize()
        if ps > 0:
            f.setPointSize(max(7, ps - 1)); self.setFont(f)
        self.serial = self._int('cw_serial', 1)
        self.rows = max(1, min(8, self._int('cw_rows', 3)))
        self.cols = max(1, min(8, self._int('cw_cols', 4)))
        self.macros = self._load_macros()
        self.fkeymap = self._load_fkeymap()        # {'F1': macro-index, ...}
        # Named macro profiles ("Working DX", "Running DX", "Contest", ...): each
        # bundles the macros, the F-key map and the grid size, selectable on the
        # fly from the CW tab. Independent of which station profile is connected.
        self._loading_profile = False
        self.macro_profiles = self._load_macro_profiles()
        self.macro_profile = self.s.value('cw_macro_profile', '') or ''
        if not self.macro_profiles:
            self.macro_profiles = {'Default': self._current_bundle()}
            self.macro_profile = 'Default'
            self._store_macro_profiles(self.macro_profiles)
            self.s.setValue('cw_macro_profile', 'Default'); self.s.sync()
        elif self.macro_profile not in self.macro_profiles:
            self.macro_profile = sorted(self.macro_profiles, key=str.lower)[0]
        self.fkey_combos = []
        self.buttons = []
        self._build()
        self._install_fkeys()

    def _int(self, key, default):
        try:
            return int(self.s.value(key, default))
        except (ValueError, TypeError):
            return default

    def _load_macros(self):
        raw = self.s.value('cw_macros', '')
        data = None
        if raw:
            try:
                data = [[str(l), str(v)] for l, v in json.loads(raw)]
            except Exception:
                data = None
        if data is None:
            data = [list(x) for x in self.DEFAULTS]
        return self._fit(data, self.rows * self.cols)

    @staticmethod
    def _fit(data, n):
        data = [list(x) for x in data[:n]]
        while len(data) < n:
            data.append(['', ''])
        return data

    def _save_macros(self):
        self.s.setValue('cw_macros', json.dumps(self.macros)); self.s.sync()
        self._sync_current_profile()

    # ---------- named macro profiles ----------
    def _current_bundle(self):
        return {'rows': self.rows, 'cols': self.cols,
                'macros': [list(m) for m in self.macros],
                'fkeymap': {k: int(v) for k, v in self.fkeymap.items()}}

    def _load_macro_profiles(self):
        raw = self.s.value('cw_macro_profiles', '')
        if raw:
            try:
                d = json.loads(raw)
                if isinstance(d, dict):
                    return {str(k): v for k, v in d.items()}
            except Exception:
                pass
        return {}

    def _store_macro_profiles(self, d):
        self.s.setValue('cw_macro_profiles', json.dumps(d)); self.s.sync()

    def _sync_current_profile(self):
        # Keep the active profile's stored copy in step with live edits.
        if getattr(self, '_loading_profile', False):
            return
        name = getattr(self, 'macro_profile', '')
        profs = getattr(self, 'macro_profiles', None)
        if not name or profs is None:
            return
        profs[name] = self._current_bundle()
        self._store_macro_profiles(profs)

    def _apply_bundle(self, b):
        self._loading_profile = True
        try:
            self.rows = max(1, min(8, int(b.get('rows', self.rows))))
            self.cols = max(1, min(8, int(b.get('cols', self.cols))))
            self.macros = self._fit([list(m) for m in b.get('macros', [])], self.rows * self.cols)
            self.fkeymap = {k: int(v) for k, v in b.get('fkeymap', {}).items() if k in self.FKEYS}
            self.s.setValue('cw_rows', self.rows); self.s.setValue('cw_cols', self.cols)
            self._save_macros(); self._save_fkeymap()
            if hasattr(self, 'rows_spin'):
                self.rows_spin.blockSignals(True); self.rows_spin.setValue(self.rows); self.rows_spin.blockSignals(False)
                self.cols_spin.blockSignals(True); self.cols_spin.setValue(self.cols); self.cols_spin.blockSignals(False)
            self._rebuild_grid()
            if hasattr(self, '_rebuild_edit_grid'):
                self._rebuild_edit_grid()
        finally:
            self._loading_profile = False

    def _refresh_macro_profile_combo(self, select=None):
        if not hasattr(self, 'macro_profile_combo'):
            return
        self.macro_profile_combo.blockSignals(True)
        self.macro_profile_combo.clear()
        self.macro_profile_combo.addItems(sorted(self.macro_profiles, key=str.lower))
        name = select or self.macro_profile
        i = self.macro_profile_combo.findText(name)
        if i >= 0:
            self.macro_profile_combo.setCurrentIndex(i)
        elif name:
            self.macro_profile_combo.setEditText(name)
        self.macro_profile_combo.blockSignals(False)

    def _on_macro_profile(self):
        name = self.macro_profile_combo.currentText().strip()
        if name and name in self.macro_profiles:
            self.macro_profile = name
            self.s.setValue('cw_macro_profile', name); self.s.sync()
            self._apply_bundle(self.macro_profiles[name])
            if hasattr(self.panel, '_on_cw_profile_changed'):
                self.panel._on_cw_profile_changed(name)

    def select_macro_profile(self, name):
        # Panel calls this when a station profile is selected, to restore the
        # CW macro profile last used with that station.
        if name not in self.macro_profiles:
            return
        self._refresh_macro_profile_combo(select=name)
        self.macro_profile = name
        self.s.setValue('cw_macro_profile', name); self.s.sync()
        self._apply_bundle(self.macro_profiles[name])
        if hasattr(self.panel, '_on_cw_profile_changed'):
            self.panel._on_cw_profile_changed(name)

    def _save_macro_profile(self):
        name = self.macro_profile_combo.currentText().strip()
        if not name:
            self.panel.status.setText('Type a profile name, then Save.')
            return
        self.macro_profiles[name] = self._current_bundle()
        self._store_macro_profiles(self.macro_profiles)
        self.macro_profile = name
        self.s.setValue('cw_macro_profile', name); self.s.sync()
        self._refresh_macro_profile_combo(select=name)
        if hasattr(self.panel, '_on_cw_profile_changed'):
            self.panel._on_cw_profile_changed(name)
        self.panel.status.setText(f'Saved macro profile “{name}”.')

    def _delete_macro_profile(self):
        name = self.macro_profile_combo.currentText().strip()
        if name not in self.macro_profiles:
            return
        del self.macro_profiles[name]
        if not self.macro_profiles:
            self.macro_profiles = {'Default': self._current_bundle()}
            name = 'Default'
        else:
            name = sorted(self.macro_profiles, key=str.lower)[0]
        self.macro_profile = name
        self._store_macro_profiles(self.macro_profiles)
        self.s.setValue('cw_macro_profile', name); self.s.sync()
        self._refresh_macro_profile_combo(select=name)
        self._apply_bundle(self.macro_profiles[name])
        if hasattr(self.panel, '_on_cw_profile_changed'):
            self.panel._on_cw_profile_changed(name)

    def _tick_utc(self):
        from datetime import datetime, timezone
        if hasattr(self, 'utc_clock'):
            self.utc_clock.setText(datetime.now(timezone.utc).strftime('%H:%M:%S UTC'))

    # ---------- build ----------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4); outer.setSpacing(3)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._main_tab(), 'CW')
        self.tabs.addTab(self._edit_tab(), 'Edit')
        self.tabs.addTab(self._settings_tab(), 'Settings')
        outer.addWidget(self.tabs)

    def closeEvent(self, ev):
        # Remember size/position, and whether the window was open — unless the
        # whole app is shutting down, in which case leave cw_open set so it
        # reopens next launch.
        self.s.setValue('cw_geom', self.saveGeometry())
        self.s.setValue('cw_layout_ver', self.LAYOUT_VER)
        if not getattr(self.panel, '_shutting_down', False):
            self.s.setValue('cw_open', 'false')
        self.s.sync()
        if getattr(self, '_utc_timer', None) is not None:
            self._utc_timer.stop()
        ev.accept()

    def _rst_default(self):
        # 599 for CW/data, 59 for phone (SSB/AM/FM), following the radio's mode.
        cls = getattr(self.panel, '_cur_mode_class', None)
        return '59' if cls in ('ssb', 'amfm') else '599'

    def _sync_rst_to_mode(self):
        # Update the RST fields to match the current mode, but only while they
        # still hold a default (599/59/blank) so a hand-typed report is kept.
        want = self._rst_default()
        for e in (getattr(self, 'rst_entry', None), getattr(self, 'rst_r_entry', None)):
            if e is not None and e.text().strip() in ('599', '59', ''):
                e.setText(want)

    def _main_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(QLabel('My Call'))
        self.mycall_edit = QLineEdit(self.s.value('cw_mycall', '') or '')
        self.mycall_edit.setFixedWidth(72); self.mycall_edit.setValidator(Capitals(self))
        self.mycall_edit.editingFinished.connect(
            lambda: self.s.setValue('cw_mycall', self.mycall_edit.text().strip().upper()))
        top.addWidget(self.mycall_edit)
        top.addWidget(QLabel('WPM'))
        self.wpm = QComboBox(); self.wpm.setEditable(True); self.wpm.addItems(self.WPM_PRESETS)
        self.wpm.setFixedWidth(64)
        self.wpm.setCurrentText(str(self.panel._cw_wpm))
        self.wpm.activated.connect(lambda _=0: self._set_wpm_send())
        self.wpm.lineEdit().editingFinished.connect(self._set_wpm_send)
        top.addWidget(self.wpm)
        self.apf_btn = QPushButton('APF'); self.apf_btn.setCheckable(True)
        self.apf_btn.setToolTip('Audio Peaking Filter (CW only; needs CONFIG:DUAL PB = APF).')
        self.apf_btn.clicked.connect(lambda on: self.panel.radio.send(f'AP{1 if on else 0};'))
        top.addWidget(self.apf_btn)
        top.addStretch(1)
        stop = QPushButton('Stop'); stop.clicked.connect(self._stop)
        stop.setStyleSheet('background-color: #e53935; color: white;')
        top.addWidget(stop)
        logset = QPushButton('Log…'); logset.setToolTip('Set where logged QSOs go: '
                                                        'UDP host/port and the local ADIF file.')
        logset.clicked.connect(self._log_setup)
        top.addWidget(logset)
        lay.addLayout(top)

        # Macro-profile selector (switch macro sets on the fly) + UTC clock.
        prow = QHBoxLayout()
        prow.addWidget(QLabel('Profile'))
        self.macro_profile_combo = QComboBox(); self.macro_profile_combo.setEditable(True)
        self.macro_profile_combo.setFixedWidth(120)
        self.macro_profile_combo.setToolTip('Named macro set (its macros, F-keys and grid size). '
                                            'Pick one to switch on the fly; type a new name and Save.')
        self.macro_profile_combo.activated.connect(lambda _=0: self._on_macro_profile())
        prow.addWidget(self.macro_profile_combo)
        pm_save = QPushButton('Save'); pm_save.setFixedWidth(52)
        pm_save.setToolTip('Save the current macros / F-keys / grid under this profile name.')
        pm_save.clicked.connect(self._save_macro_profile)
        pm_del = QPushButton('Del'); pm_del.setFixedWidth(44)
        pm_del.setToolTip('Delete the selected macro profile.')
        pm_del.clicked.connect(self._delete_macro_profile)
        prow.addWidget(pm_save); prow.addWidget(pm_del)
        prow.addStretch(1)
        self.utc_clock = QLabel('--:--:-- UTC')
        self.utc_clock.setStyleSheet('font-family: Menlo, Consolas, "DejaVu Sans Mono", "Courier New"; font-weight: bold; color:#2e7d32;')
        self.utc_clock.setToolTip('Current UTC — handy for judging the age of DX-cluster / dxsummit spots.')
        prow.addWidget(self.utc_clock)
        lay.addLayout(prow)
        self._refresh_macro_profile_combo()
        self._utc_timer = QTimer(self); self._utc_timer.timeout.connect(self._tick_utc)
        self._utc_timer.start(1000); self._tick_utc()

        # Macro buttons first; the QSO entry lines sit below them.
        self.grid_host = QWidget(); self.grid_lay = QGridLayout(self.grid_host)
        self.grid_lay.setContentsMargins(0, 0, 0, 0); self.grid_lay.setSpacing(5)
        grow = QHBoxLayout(); grow.setContentsMargins(0, 0, 0, 0)
        grow.addWidget(self.grid_host); grow.addStretch(1)     # pack buttons left, keep them narrow
        lay.addLayout(grow)
        self._rebuild_grid()

        qso = QHBoxLayout()
        qso.addWidget(QLabel('Call'))
        self.call_entry = QLineEdit(); self.call_entry.setValidator(Capitals(self)); self.call_entry.setFixedWidth(84); qso.addWidget(self.call_entry)
        self.call_entry.editingFinished.connect(self.panel._send_presence)     # the logger looks it up
        qso.addWidget(QLabel('RST'))
        self.rst_entry = QLineEdit(self._rst_default()); self.rst_entry.setFixedWidth(42); qso.addWidget(self.rst_entry)
        qso.addWidget(QLabel('R'))                 # RST received (for the log)
        self.rst_r_entry = QLineEdit(self._rst_default()); self.rst_r_entry.setFixedWidth(42); qso.addWidget(self.rst_r_entry)
        qso.addWidget(QLabel('CNT'))               # serial we send (the counter)
        self.nr_entry = QLineEdit(str(self.serial)); self.nr_entry.setFixedWidth(48)
        self.nr_entry.setMaxLength(4); qso.addWidget(self.nr_entry)
        self.nr_entry.editingFinished.connect(self._on_nr_edited)
        qso.addWidget(QLabel('NR'))                # serial the other station sent us
        self.nr_rcvd_entry = QLineEdit(); self.nr_rcvd_entry.setFixedWidth(48)
        self.nr_rcvd_entry.setMaxLength(4); qso.addWidget(self.nr_rcvd_entry)
        self.log_btn = QPushButton('Log'); self.log_btn.setFixedWidth(46)
        self.log_btn.setToolTip('Log this QSO: send it to your logging program over UDP '
                                '(WSJT-X protocol) and append it to the local ADIF file. '
                                'Date/time/frequency/band/mode are filled in automatically.')
        self.log_btn.clicked.connect(self._log_qso)
        qso.addWidget(self.log_btn)
        qso.addStretch(1)
        lay.addLayout(qso)

        # Optional "friendly" exchange fields -- blank ones are left out of the log.
        fr = QHBoxLayout()
        fr.addWidget(QLabel('Name'))
        self.name_entry = QLineEdit(); self.name_entry.setFixedWidth(84); fr.addWidget(self.name_entry)
        fr.addWidget(QLabel('QTH'))
        self.qth_entry = QLineEdit(); self.qth_entry.setFixedWidth(104); fr.addWidget(self.qth_entry)
        fr.addWidget(QLabel('Cmt'))
        self.cmt_entry = QLineEdit(); fr.addWidget(self.cmt_entry, 1)
        lay.addLayout(fr)

        self.entry = QLineEdit(); self.entry.setPlaceholderText('Type CW → Enter')
        self.entry.returnPressed.connect(self._send_typed)
        lay.addWidget(self.entry)
        self.sent_lbl = QLabel(''); self.sent_lbl.setStyleSheet('color: gray;')
        self.sent_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.sent_lbl)

        # Tab from Call jumps straight to the received serial (NR), skipping the
        # fixed RST fields and our own counter; then on through the friendly fields.
        # The skipped fields come last in the cycle (still reachable by Tab/click).
        self.setTabOrder(self.call_entry, self.nr_rcvd_entry)
        self.setTabOrder(self.nr_rcvd_entry, self.name_entry)
        self.setTabOrder(self.name_entry, self.qth_entry)
        self.setTabOrder(self.qth_entry, self.cmt_entry)
        self.setTabOrder(self.cmt_entry, self.entry)
        self.setTabOrder(self.entry, self.rst_entry)
        self.setTabOrder(self.rst_entry, self.rst_r_entry)
        self.setTabOrder(self.rst_r_entry, self.nr_entry)

        lay.addStretch(1)
        return w

    def _rebuild_grid(self):
        for b in self.buttons:
            b.setParent(None)
        self.buttons = []
        n = self.rows * self.cols
        self.macros = self._fit(self.macros, n)
        for i in range(n):
            b = QPushButton(); b.setMinimumHeight(32)
            b.setMinimumWidth(78); b.setMaximumWidth(96)
            b.clicked.connect(lambda _=False, i=i: self._on_button(i))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            # Right-click jumps to the Edit tab and focuses this macro. No modal
            # dialog is used anywhere -- opening one from a button's own click
            # handler leaves the button stuck 'pressed' with a mouse grab on
            # macOS, which locked out further clicks.
            b.customContextMenuRequested.connect(
                lambda _pos, i=i: self._focus_macro_edit(i))
            self.buttons.append(b)
            self.grid_lay.addWidget(b, i // self.cols, i % self.cols)
        self._refresh_buttons()

    def _settings_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)

        st = QGroupBox('Sidetone / monitor level')
        sg = QGridLayout(st)
        self.ml = QSlider(Qt.Orientation.Horizontal); self.ml.setRange(0, 60)
        self.ml_lbl = QLabel('—')
        self.ml.valueChanged.connect(lambda v: self.ml_lbl.setText(str(v)))
        self.ml.setToolTip(self.panel.ML_TIP)
        self.ml.sliderReleased.connect(lambda: self.panel.set_monitor(self.ml.value()))
        sg.addWidget(QLabel('Level (ML)'), 0, 0); sg.addWidget(self.ml, 0, 1); sg.addWidget(self.ml_lbl, 0, 2)
        lay.addWidget(st)

        qg = QGroupBox('Break-in (QSK)')
        qgl = QGridLayout(qg)
        self.qsk_btn = QPushButton('Full QSK / Semi (toggle)')
        self.qsk_btn.setToolTip('Toggles full break-in / semi (SWH10). The K3 has no '
                                'direct QSK on/off or delay command over CAT.')
        self.qsk_btn.clicked.connect(lambda: self.panel.radio.send('SWH10;'))
        qgl.addWidget(self.qsk_btn, 0, 0)
        qnote = QLabel('QSK delay has no K3 CAT command — set it at the radio (hold the '
                       'DELAY/VOX control) in CONFIG.')
        qnote.setStyleSheet('color: gray;'); qnote.setWordWrap(True)
        qgl.addWidget(qnote, 1, 0)
        lay.addWidget(qg)

        gg = QGroupBox('Macro grid')
        ggl = QGridLayout(gg)
        self.rows_spin = QSpinBox(); self.rows_spin.setRange(1, 8); self.rows_spin.setValue(self.rows)
        self.cols_spin = QSpinBox(); self.cols_spin.setRange(1, 8); self.cols_spin.setValue(self.cols)
        self.rows_spin.valueChanged.connect(self._on_grid_size)
        self.cols_spin.valueChanged.connect(self._on_grid_size)
        ggl.addWidget(QLabel('Rows'), 0, 0); ggl.addWidget(self.rows_spin, 0, 1)
        ggl.addWidget(QLabel('Columns'), 0, 2); ggl.addWidget(self.cols_spin, 0, 3)
        lay.addWidget(gg)

        kg = QGroupBox('Keying device')
        kgl = QGridLayout(kg)
        r = 0
        kgl.addWidget(QLabel('Device'), r, 0)
        self.keydev_type = QComboBox()
        self.keydev_type.addItems(['None', 'Vail Audio Adapter', 'Vail Adapter',
                                   'Generic MIDI', 'HaliKey'])
        self.keydev_type.setCurrentText(self.s.value('keydev_type', 'None') or 'None')
        self.keydev_type.activated.connect(lambda _=0: self._apply_keyer())
        kgl.addWidget(self.keydev_type, r, 1)
        self.keydev_refresh = QPushButton('↻'); self.keydev_refresh.setFixedWidth(34)
        self.keydev_refresh.setToolTip('Rescan MIDI ports')
        self.keydev_refresh.clicked.connect(self._refresh_midi_ports)
        kgl.addWidget(self.keydev_refresh, r, 2)

        r += 1
        kgl.addWidget(QLabel('MIDI port'), r, 0)
        self.keydev_port = QComboBox()
        self.keydev_port.activated.connect(lambda _=0: self._apply_keyer())
        kgl.addWidget(self.keydev_port, r, 1, 1, 2)

        r += 1
        kgl.addWidget(QLabel('Keyer mode'), r, 0)
        self.keydev_mode = QComboBox()
        if vailkeyer is not None:
            self.keydev_mode.addItems(list(vailkeyer.VAIL_KEYER_MODES))
        self.keydev_mode.setCurrentText(self.s.value('keydev_mode', 'Iambic B') or 'Iambic B')
        self.keydev_mode.activated.connect(self._on_keyer_mode)
        kgl.addWidget(self.keydev_mode, r, 1)
        self.keydev_swap = QCheckBox('Swap paddles')
        self.keydev_swap.setChecked(self.s.value('keydev_swap', 'false') == 'true')
        self.keydev_swap.toggled.connect(self._on_keyer_swap)
        kgl.addWidget(self.keydev_swap, r, 2)

        r += 1
        kgl.addWidget(QLabel('Weight'), r, 0)
        self.keydev_weight = QDoubleSpinBox()
        self.keydev_weight.setRange(0.70, 1.30); self.keydev_weight.setSingleStep(0.05)
        self.keydev_weight.setDecimals(2)
        try:
            self.keydev_weight.setValue(float(self.s.value('keydev_weight', 1.0) or 1.0))
        except (TypeError, ValueError):
            self.keydev_weight.setValue(1.0)
        self.keydev_weight.setToolTip('Mark/space weighting. 1.00 = standard (dah = 3x dit, '
                                      'spaces = 1x dit). Below 1.00 lightens the marks and '
                                      'opens the spaces; above 1.00 fattens the marks and '
                                      'tightens the spaces. Speed (WPM) is unchanged.')
        self.keydev_weight.valueChanged.connect(self._on_keyer_weight)
        kgl.addWidget(self.keydev_weight, r, 1)

        r += 1
        kgl.addWidget(QLabel('Sidetone'), r, 0)
        self.keydev_st = QSlider(Qt.Orientation.Horizontal); self.keydev_st.setRange(0, 100)
        self.keydev_st.setValue(int(self.s.value('keydev_sidetone', 50) or 50))
        self.keydev_st.sliderReleased.connect(self._on_keyer_sidetone)
        kgl.addWidget(self.keydev_st, r, 1)
        self.mute_remote = QCheckBox('Radio sidetone')
        self.mute_remote.setToolTip("Let the K3's own CW sidetone (its internal monitor, sent back "
                                    "over the link) play. Off by default: on a remote link it lags, "
                                    "so you normally hear only the local/computer tone. Checked "
                                    "restores the K3 monitor level (ML); unchecked sets ML to 0.")
        # Checked = radio sidetone audible. Default off (local/computer tone only).
        self.mute_remote.setChecked(self.s.value('keydev_radio_sidetone', 'false') == 'true')
        self.mute_remote.toggled.connect(self._on_mute_remote_toggled)
        kgl.addWidget(self.mute_remote, r, 2)

        r += 1
        self.keydev_comp_sidetone = QCheckBox('Computer sidetone (Vail Audio)')
        self.keydev_comp_sidetone.setToolTip(
            "Vail AUDIO adapter only: mute the adapter's own internal sidetone and use "
            "the computer-generated one instead (as HaliKey and the plain Vail Adapter "
            "do), routed to your selected output and following the Sidetone slider. "
            "Other devices ignore this.")
        self.keydev_comp_sidetone.setChecked(self.s.value('keydev_comp_sidetone', 'false') == 'true')
        self.keydev_comp_sidetone.toggled.connect(self._on_comp_sidetone_toggled)
        kgl.addWidget(self.keydev_comp_sidetone, r, 0, 1, 3)

        r += 1
        kgl.addWidget(QLabel('Key delay'), r, 0)
        self.key_delay = QSpinBox(); self.key_delay.setRange(0, 250); self.key_delay.setSingleStep(5)
        self.key_delay.setSuffix(' ms')
        self.key_delay.setValue(getattr(self.panel, '_cw_key_delay', 100))
        self.key_delay.setToolTip('Radio-end keying jitter buffer (sent in every keying packet, '
                                  'like the control RRC\'s "Key delay"). Higher = more tolerance '
                                  'for network jitter (cleaner CW on a poor link) at the cost of '
                                  'more delay before the radio keys. Raise it if CW is garbled; '
                                  '~100 ms is a good start for a remote link, 0 needs a near-perfect '
                                  'connection. Applies to all keying (paddle, Vail, Test Key).')
        self.key_delay.valueChanged.connect(self._on_key_delay)
        kgl.addWidget(self.key_delay, r, 1)

        r += 1
        kgl.addWidget(QLabel('Macro keying'), r, 0)
        self.macro_keying = QComboBox()
        self.macro_keying.addItem('Direct (channel 05)', 'direct')
        self.macro_keying.addItem('Radio keyer (KY)', 'ky')
        self.macro_keying.setToolTip(
            'How macro buttons / function keys send CW. Direct keys real edges over '
            'RemoteRig channel 05 (same path as the paddle and Test Key) -- loss-'
            'tolerant and reliable on a remote link. Radio keyer uses the K3\'s KY '
            'command, which can drop a short macro if its one UDP packet is lost.')
        mk = self.s.value('macro_keying', 'direct')
        i = self.macro_keying.findData(mk if mk in ('direct', 'ky') else 'direct')
        self.macro_keying.setCurrentIndex(max(0, i))
        self.macro_keying.activated.connect(
            lambda _=0: (self.s.setValue('macro_keying', self.macro_keying.currentData()),
                         self.s.sync()))
        kgl.addWidget(self.macro_keying, r, 1, 1, 2)

        r += 1
        self.testkey_btn = QPushButton('Test Key')
        self.testkey_btn.setToolTip('Sends PARIS as real-time key edges over RemoteRig '
                                    'channel 05, to verify remote keying. The K3 must be '
                                    'in CW mode with break-in (QSK) on to transmit it.')
        self.testkey_btn.clicked.connect(self._on_test_key)
        kgl.addWidget(self.testkey_btn, r, 0)
        self.testkey_lbl = QLabel(''); self.testkey_lbl.setStyleSheet('color: gray;')
        kgl.addWidget(self.testkey_lbl, r, 1, 1, 2)

        r += 1
        self.keydev_note = QLabel('')
        self.keydev_note.setStyleSheet('color: gray;'); self.keydev_note.setWordWrap(True)
        kgl.addWidget(self.keydev_note, r, 0, 1, 3)
        lay.addWidget(kg)
        lay.addStretch(1)

        self._refresh_midi_ports()
        if (self.s.value('keydev_type', 'None') or 'None') != 'None':
            self._apply_keyer()
        return w

    # ---------- MIDI / Vail keyer control ----------
    def _refresh_midi_ports(self):
        want = self.s.value('keydev_port', '') or ''
        self.keydev_port.blockSignals(True)
        self.keydev_port.clear()
        ports = vailkeyer.list_input_ports() if vailkeyer is not None else []
        if ports:
            self.keydev_port.addItems(ports)
            if want in ports:
                self.keydev_port.setCurrentText(want)
        else:
            self.keydev_port.addItem('(no MIDI ports)')
        self.keydev_port.blockSignals(False)

    def _keyer_status(self, msg):
        self.keydev_note.setText(str(msg))

    def _apply_keyer(self):
        # (Re)open or close the keyer to match the current Device + MIDI port.
        panel = self.panel
        typ = self.keydev_type.currentText()
        self.s.setValue('keydev_type', typ)
        port = self.keydev_port.currentText()
        if port and not port.startswith('('):
            self.s.setValue('keydev_port', port)
        self.s.sync()

        # tear down any existing keyer first
        if panel.keyer is not None:
            panel.keyer.close()
            panel.keyer = None
        panel.stop_software_keyer()            # stop any iambic keyer + local sidetone
        self._unmute_remote()

        if typ == 'None':
            self._keyer_status('No keyer — macros / keyboard only.')
            return
        if vailkeyer is None or not vailkeyer.HAVE_MIDI:
            self._keyer_status('MIDI support not installed (pip install python-rtmidi).')
            return
        if not port or port.startswith('('):
            self._keyer_status('Select a MIDI port.')
            return

        is_vail = typ.startswith('Vail')
        is_halikey = (typ == 'HaliKey')
        # The Vail AUDIO adapter normally makes its sidetone in hardware; the operator
        # can instead opt for the computer-generated one (its internal tone is then
        # muted via CC64=0). The plain Vail Adapter always uses the computer tone.
        vail_audio_computer = (typ == 'Vail Audio Adapter'
                               and self.keydev_comp_sidetone.isChecked())

        if is_halikey:
            # The HaliKey is a raw contact->MIDI interface with no keyer of its own.
            # Turn its paddle contacts (notes 20/21) into timed CW elements with a
            # software iambic keyer; the straight-key contact (note 30) keys the
            # transmitter directly; note 31 is PTT. A local, low-latency sidetone
            # (the Sidetone slider) lets you hear your sending without the laggy K3
            # monitor. "Swap paddles" flips which note is dit vs dah.
            panel.start_sidetone(self._sidetone_frac(), self._k3_pitch_hz())
            tone = panel.sidetone_key          # indirect: survives a sidetone rebuild
            iamb = vailkeyer.IambicKeyer(send_key=panel.radio.cw_key, tone=tone,
                                         wpm=self.cur_wpm(), mode=self.keydev_mode.currentText(),
                                         weight=self.keydev_weight.value(),
                                         log=self._keyer_status)
            iamb.start()
            panel._iambic = iamb

            def straight(down, _t=tone):          # straight-key contact: key + sidetone
                panel.radio.cw_key(down); _t(down)

            dit_n, dah_n = (21, 20) if self.keydev_swap.isChecked() else (20, 21)
            k = vailkeyer.MidiKeyer(on_key=straight, log=self._keyer_status,
                                    on_ptt=panel.sig_midi_ptt.emit, ptt_note=31,
                                    on_dit=iamb.set_dit, on_dah=iamb.set_dah,
                                    dit_note=dit_n, dah_note=dah_n)
        elif typ == 'Vail Adapter' or vail_audio_computer:
            # The adapter keys over MIDI (it runs its own iambic and sends one note
            # per element). Add the SAME local, low-latency sidetone as HaliKey by
            # wrapping the key edge to also drive it. The plain Vail Adapter has no
            # audio out (only a piezo) so this is its only monitor; the Vail AUDIO
            # adapter reaches here only when the operator chose "computer sidetone",
            # and its internal tone is muted below (k.sidetone_level = 0). Either way
            # the adapter still keys itself and handles speed/pitch over MIDI as before.
            panel.start_sidetone(self._sidetone_frac(), self._k3_pitch_hz())
            _tone = panel.sidetone_key             # indirect: survives a sidetone rebuild

            def keyed(down, _t=_tone):             # key the radio + the local sidetone
                panel.radio.cw_key(down); _t(down)

            k = vailkeyer.MidiKeyer(on_key=keyed, log=self._keyer_status)
        else:
            k = vailkeyer.MidiKeyer(on_key=panel.radio.cw_key, log=self._keyer_status)
        k.wpm = self.cur_wpm()
        k.pitch_hz = self._k3_pitch_hz()
        k.keyer_mode = self.keydev_mode.currentText()
        k.paddles_reversed = self.keydev_swap.isChecked()
        # Vail Audio in computer-sidetone mode: silence its internal tone (CC64=0) so
        # you don't hear both. Otherwise the slider sets the adapter's own tone level.
        k.sidetone_level = 0.0 if vail_audio_computer else self.keydev_st.value() / 100.0
        if not k.open(port, is_vail=is_vail):
            panel.keyer = None
            panel.stop_software_keyer()
            return
        panel.keyer = k
        if typ == 'Vail Adapter' and k.keyer_mode == 'Passthrough':
            self._keyer_status('Passthrough needs an app-side keyer (not yet available); '
                               'pick a keyer mode so the adapter keys itself.')
        elif typ == 'Vail Adapter':
            self._keyer_status(f'Vail Adapter: adapter keys itself ({self.keydev_mode.currentText()}); '
                               'local sidetone follows the Sidetone slider (0 = off). The adapter\'s '
                               'own piezo is separate and unaffected.')
        elif typ == 'Vail Audio Adapter':
            if vail_audio_computer:
                self._keyer_status('Vail Audio Adapter: internal sidetone muted; using the '
                                   'computer sidetone (follows the Sidetone slider, 0 = off). '
                                   'Uncheck "Computer sidetone" to return to the adapter\'s own tone.')
            else:
                self._keyer_status('Vail Audio Adapter: using its internal (hardware) sidetone, '
                                   'set by the Sidetone slider. Check "Computer sidetone" to use '
                                   'the computer-generated tone instead.')
        if is_halikey:
            if panel._iambic is not None and panel._iambic.mode == 'direct':
                self._keyer_status('HaliKey: both paddle contacts key directly (cootie/straight). '
                                   'Pick Iambic A or B for dit/dah generation. Note 31 = PTT; '
                                   'K3 in CW with QSK to transmit.')
            else:
                self._keyer_status(f'HaliKey: paddle sends iambic CW ({self.keydev_mode.currentText()}); '
                                   'note 30 = straight key, note 31 = PTT. Local sidetone follows the '
                                   'Sidetone slider; uncheck "Radio sidetone" to silence the K3\'s laggy one. '
                                   'K3 in CW with QSK to transmit.')
        if not self.mute_remote.isChecked():
            self._mute_remote()

    def _k3_pitch_hz(self):
        try:
            return int(self.panel.radio.params.get('CW', '60').strip()) * 10
        except (ValueError, AttributeError):
            return 600

    def _on_keyer_mode(self):
        mode = self.keydev_mode.currentText()
        self.s.setValue('keydev_mode', mode); self.s.sync()
        if self.keydev_type.currentText() == 'HaliKey':
            self._apply_keyer()                    # rebuild the software keyer in the new mode
        elif self.panel.keyer is not None:
            self.panel.keyer.set_keyer_mode(mode)

    def _on_keyer_swap(self, on):
        self.s.setValue('keydev_swap', 'true' if on else 'false'); self.s.sync()
        if self.keydev_type.currentText() == 'HaliKey':
            self._apply_keyer()                    # rebuild to swap dit/dah note routing
            return
        if self.panel.keyer is not None:
            self.panel.keyer.set_paddles_reversed(on)

    def _on_keyer_weight(self, val):
        self.s.setValue('keydev_weight', val); self.s.sync()
        if self.panel._iambic is not None:
            self.panel._iambic.set_weight(val)     # live: rebalance marks vs spaces

    def _sidetone_frac(self):
        """The Sidetone Monitor slider as a 0..1 fraction (the panel applies the
        perceptual taper)."""
        return self.keydev_st.value() / 100.0

    def _uses_local_sidetone(self):
        """Devices whose sidetone is generated locally on the computer: HaliKey, the
        plain Vail Adapter, and the Vail AUDIO adapter when the operator has chosen
        the computer sidetone. For these the slider drives the local Sidetone. A Vail
        Audio adapter on its default (internal) tone sets the hardware level over MIDI
        instead, and Generic MIDI has none -- neither is touched here."""
        typ = self.keydev_type.currentText()
        if typ in ('HaliKey', 'Vail Adapter'):
            return True
        return typ == 'Vail Audio Adapter' and self.keydev_comp_sidetone.isChecked()

    def _on_keyer_sidetone(self):
        v = self.keydev_st.value()
        self.s.setValue('keydev_sidetone', v); self.s.sync()
        if self._uses_local_sidetone():
            # Rebuild/adjust the local sidetone (handles off->on, on->off, level).
            self.panel.start_sidetone(v / 100.0, self._k3_pitch_hz())
            return
        if self.panel.keyer is not None:
            self.panel.keyer.set_sidetone_level(_audio_taper(v / 100.0))

    def _on_key_delay(self, ms):
        self.panel._cw_key_delay = int(ms)
        self.s.setValue('cw_key_delay', int(ms)); self.s.sync()
        self.panel.radio.set_cw_key_delay(int(ms))   # live: applies to the next keyed edge

    def _on_comp_sidetone_toggled(self, on):
        self.s.setValue('keydev_comp_sidetone', 'true' if on else 'false'); self.s.sync()
        # Only the Vail Audio adapter is affected; rebuild it so the sidetone source
        # switches cleanly (internal tone muted/restored, local tone started/stopped).
        if self.keydev_type.currentText() == 'Vail Audio Adapter':
            self._apply_keyer()

    def _on_mute_remote_toggled(self, on):
        # 'on' = radio sidetone audible. Checked -> restore ML; unchecked -> ML000.
        self.s.setValue('keydev_radio_sidetone', 'true' if on else 'false'); self.s.sync()
        if on:
            self._unmute_remote()
        elif self.panel.keyer is not None:
            self._mute_remote()

    def _mute_remote(self):
        # Save the K3 monitor level and set it to 0, so only the adapter's local
        # sidetone is heard. Restored by _unmute_remote.
        r = self.panel.radio
        if not r.connected or self.panel._saved_ml is not None:
            return
        if self.panel._ml_class != 'cw':
            self.panel._ml_due = 'mute'            # ML is another mode's level just now
            return
        self.panel._ml_due = None
        try:
            self.panel._saved_ml = int(r.params.get('ML', str(self.ml.value())))
        except (ValueError, AttributeError):
            self.panel._saved_ml = self.ml.value()
        r.send('ML000;')

    def _unmute_remote(self):
        r = self.panel.radio
        if self.panel._ml_due == 'mute':
            self.panel._ml_due = None
        if self.panel._saved_ml is None:
            return
        if r.connected:
            if self.panel._ml_class == 'cw':
                r.send(f'ML{self.panel._saved_ml:03d};')
            else:                                  # not into SSB's or DATA's monitor
                self.panel._ml_due = self.panel._saved_ml
        self.panel._saved_ml = None

    # Morse table for the keying self-test (Test Key).
    _MORSE = {
        'A': '.-', 'B': '-...', 'C': '-.-.', 'D': '-..', 'E': '.', 'F': '..-.',
        'G': '--.', 'H': '....', 'I': '..', 'J': '.---', 'K': '-.-', 'L': '.-..',
        'M': '--', 'N': '-.', 'O': '---', 'P': '.--.', 'Q': '--.-', 'R': '.-.',
        'S': '...', 'T': '-', 'U': '..-', 'V': '...-', 'W': '.--', 'X': '-..-',
        'Y': '-.--', 'Z': '--..', '0': '-----', '1': '.----', '2': '..---',
        '3': '...--', '4': '....-', '5': '.....', '6': '-....', '7': '--...',
        '8': '---..', '9': '----.',
    }

    def _on_test_key(self):
        r = self.panel.radio
        if not r.connected:
            self.testkey_lbl.setText('Not connected.')
            return
        wpm = self.cur_wpm()
        r.send('MD3;')              # ensure CW mode so the keying transmits
        r.set_cw_wpm(wpm)
        self.testkey_lbl.setText(f'Keying PARIS @ {wpm} WPM…')
        threading.Thread(target=self._test_key_worker, args=('PARIS', wpm),
                         daemon=True).start()

    def _test_key_worker(self, text, wpm):
        # Send text as real-time channel-05 edges with proper element timing, on
        # a worker thread. One dit-unit = 1000/wpm ms (the RemoteRig box's own
        # convention, confirmed from the capture: 66 ms at 15 WPM).
        unit = 1.0 / max(5, min(99, int(wpm)))
        r = self.panel.radio
        try:
            for ch in text.upper():
                if ch == ' ':
                    time.sleep(unit * 7)       # word gap
                    continue
                code = self._MORSE.get(ch)
                if not code:
                    continue
                for el in code:
                    r.cw_key(True)
                    time.sleep(unit * (3 if el == '-' else 1))
                    r.cw_key(False)
                    time.sleep(unit)           # 1-unit gap between elements
                time.sleep(unit * 2)           # bring the inter-character gap to 3 units
        except Exception:
            pass
        try:
            self.panel.radio.cw_key(False)     # belt-and-suspenders: leave key up
        except Exception:
            pass

    def _on_grid_size(self):
        self.rows = self.rows_spin.value(); self.cols = self.cols_spin.value()
        self.s.setValue('cw_rows', self.rows); self.s.setValue('cw_cols', self.cols); self.s.sync()
        self._save_macros()
        self._rebuild_grid()
        self._rebuild_edit_grid()

    # ---------- helpers ----------
    def _refresh_buttons(self):
        rev = {v: k for k, v in self.fkeymap.items()}
        for i, b in enumerate(self.buttons):
            label, value = self.macros[i]
            fk = rev.get(i)
            text = label or f'({i + 1})'
            b.setText(f'{fk}·{text}' if fk else text)
            tip = value or '(empty — right-click to set)'
            b.setToolTip(f'[{fk}]  {tip}' if fk else tip)

    # ---------- function-key mapping (F1..F12 -> macro) ----------
    FKEYS = tuple(f'F{n}' for n in range(1, 13))

    def _load_fkeymap(self):
        raw = self.s.value('cw_fkeymap', '')
        if raw:
            try:
                d = json.loads(raw)
                return {k: int(v) for k, v in d.items() if k in self.FKEYS}
            except Exception:
                pass
        return {}

    def _save_fkeymap(self):
        self.s.setValue('cw_fkeymap', json.dumps(self.fkeymap)); self.s.sync()
        self._sync_current_profile()

    def _install_fkeys(self):
        self._fk_shortcuts = []
        for name in self.FKEYS:
            sc = QShortcut(QKeySequence(name), self)
            sc.setContext(Qt.ShortcutContext.ApplicationShortcut)   # fire from any k3panel window
            sc.activated.connect(lambda n=name: self._fire_fkey(n))
            self._fk_shortcuts.append(sc)

    def _fire_fkey(self, name):
        idx = self.fkeymap.get(name)
        if idx is not None and 0 <= idx < len(self.macros):
            self._send(self.macros[idx][1])

    def _on_fkey_assign(self, i, combo):
        key = combo.currentText()
        for k, v in list(self.fkeymap.items()):     # this macro loses any prior key
            if v == i:
                del self.fkeymap[k]
        if key in self.FKEYS:                        # a key maps to exactly one macro
            self.fkeymap[key] = i
        self._save_fkeymap()
        self._refresh_buttons()
        self._refresh_fkey_combos()

    def _refresh_fkey_combos(self):
        rev = {v: k for k, v in self.fkeymap.items()}
        for i, combo in enumerate(self.fkey_combos):
            want = rev.get(i, '—')
            if combo.currentText() != want:
                combo.blockSignals(True); combo.setCurrentText(want); combo.blockSignals(False)

    def mycall(self):
        return self.mycall_edit.text().strip().upper()

    # ---------- QSO logging (WSJT-X UDP + local ADIF) ----------
    def _log_setup(self):
        import os
        s = self.s
        dlg = QDialog(self); dlg.setWindowTitle('QSO logging setup')
        g = QGridLayout(dlg)
        udp_cb = QCheckBox('Send to logging program over UDP (WSJT-X protocol)')
        udp_cb.setChecked(s.value('log_udp_enable', 'true') in (True, 'true'))
        host = QLineEdit(s.value('log_udp_host', '127.0.0.1') or '127.0.0.1')
        port = QSpinBox(); port.setRange(1, 65535); port.setValue(int(s.value('log_udp_port', 2237)))
        ident = QLineEdit(s.value('log_udp_id', 'k3panel') or 'k3panel')
        side_cb = QCheckBox('Say USB or LSB there, not SSB')
        side_cb.setToolTip('For QLog and N1MM+. Switch it off for CQRLOG, which would log the mode as\n'
                           'USB instead of SSB. The ADIF file always has both.')
        side_cb.setChecked(s.value('log_sideband', 'true') in (True, 'true'))
        look_cb = QCheckBox('Have QLog look up a call when you leave the Call box')
        look_cb.setToolTip('It adds WRITELOG to the station id. QLog then shows the name, QTH and\n'
                           'earlier QSOs without waiting for a grid.')
        look_cb.setChecked(s.value('log_lookup', 'true') in (True, 'true'))
        n3_cb = QCheckBox('Send to N3FJP logger (ACLog / contest) over TCP')
        n3_cb.setChecked(s.value('log_n3fjp_enable', 'false') in (True, 'true'))
        n3_host = QLineEdit(s.value('log_n3fjp_host', '127.0.0.1') or '127.0.0.1')
        n3_port = QSpinBox(); n3_port.setRange(1, 65535)
        n3_port.setValue(int(s.value('log_n3fjp_port', 1100)))
        adif_cb = QCheckBox('Append each QSO to a local ADIF file')
        adif_cb.setChecked(s.value('log_adif_enable', 'true') in (True, 'true'))
        adif_path = QLineEdit(s.value('log_adif_path', os.path.expanduser('~/k3panel_log.adi')))
        g.addWidget(udp_cb, 0, 0, 1, 2)
        g.addWidget(QLabel('Host'), 1, 0); g.addWidget(host, 1, 1)
        g.addWidget(QLabel('Port'), 2, 0); g.addWidget(port, 2, 1)
        g.addWidget(QLabel('Station id'), 3, 0); g.addWidget(ident, 3, 1)
        g.addWidget(side_cb, 4, 0, 1, 2)
        g.addWidget(look_cb, 5, 0, 1, 2)
        g.addWidget(n3_cb, 6, 0, 1, 2)
        g.addWidget(QLabel('N3FJP host'), 7, 0); g.addWidget(n3_host, 7, 1)
        g.addWidget(QLabel('N3FJP port'), 8, 0); g.addWidget(n3_port, 8, 1)
        g.addWidget(adif_cb, 9, 0, 1, 2)
        g.addWidget(QLabel('ADIF file'), 10, 0); g.addWidget(adif_path, 10, 1)
        hint = QLabel('UDP (WSJT-X) feeds CQRLOG and N1MM+ direct (2237). N3FJP uses its '
                      'own TCP API (1100) — enable it in N3FJP under Settings → API.')
        hint.setStyleSheet('color: gray;'); hint.setWordWrap(True); hint.setMaximumWidth(360)
        g.addWidget(hint, 11, 0, 1, 2)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        g.addWidget(bb, 12, 0, 1, 2)
        host.setMinimumWidth(220); adif_path.setMinimumWidth(220)
        if dlg.exec():
            s.setValue('log_udp_enable', 'true' if udp_cb.isChecked() else 'false')
            s.setValue('log_udp_host', host.text().strip() or '127.0.0.1')
            s.setValue('log_udp_port', port.value())
            s.setValue('log_udp_id', ident.text().strip() or 'k3panel')
            s.setValue('log_lookup', 'true' if look_cb.isChecked() else 'false')
            s.setValue('log_sideband', 'true' if side_cb.isChecked() else 'false')
            s.setValue('log_n3fjp_enable', 'true' if n3_cb.isChecked() else 'false')
            s.setValue('log_n3fjp_host', n3_host.text().strip() or '127.0.0.1')
            s.setValue('log_n3fjp_port', n3_port.value())
            s.setValue('log_adif_enable', 'true' if adif_cb.isChecked() else 'false')
            s.setValue('log_adif_path', adif_path.text().strip() or
                       os.path.expanduser('~/k3panel_log.adi'))
            s.sync()
            self.panel._update_presence_timer()
            if hasattr(self.panel, '_persist_logging_to_active_profile'):
                self.panel._persist_logging_to_active_profile(self.macro_profile)

    def _log_qso(self):
        import os, datetime
        import wsjtxlog as W
        call = self.call_entry.text().strip().upper()
        if not call:
            self.sent_lbl.setText('Enter a call before logging.'); return
        rst_s = self.rst_entry.text().strip() or self._rst_default()
        rst_r = self.rst_r_entry.text().strip() or self._rst_default()
        name = self.name_entry.text().strip()
        qth = self.qth_entry.text().strip()
        cmt = self.cmt_entry.text().strip()
        mycall = self.mycall()
        mygrid = self.s.value('op_grid', '') or ''
        dt = datetime.datetime.now(datetime.timezone.utc)
        freq_hz = int(getattr(self.panel.vfoa, 'hz', 0) or 0)
        md = self.panel.radio.params.get('MD', '3') if self.panel.radio else '3'
        mode = W.mode_for_md(md)
        band = W.band_for_hz(freq_hz)
        nr_rcvd = self.nr_rcvd_entry.text().strip()
        # Serial exchange: include sent (STX, our counter) and received (SRX) only
        # when the other station's serial was entered -- i.e. an actual contest QSO.
        stx = self.nr_entry.text().strip() if nr_rcvd else ''
        rec = W.adif_record([
            ('call', call), ('qso_date', dt.strftime('%Y%m%d')),
            ('time_on', dt.strftime('%H%M%S')), ('time_off', dt.strftime('%H%M%S')),
            ('band', band), ('freq', f'{freq_hz/1e6:.6f}' if freq_hz else ''),
            ('mode', mode), ('submode', W.sideband_for_md(md)), ('rst_sent', rst_s), ('rst_rcvd', rst_r),
            ('stx', stx), ('srx', nr_rcvd),
            ('name', name), ('qth', qth), ('comment', cmt),
            ('station_callsign', mycall), ('operator', mycall),
            ('my_gridsquare', mygrid)])
        errs = []
        s = self.s
        if s.value('log_udp_enable', 'true') in (True, 'true'):
            try:
                ident = W.with_lookup_tag(s.value('log_udp_id', 'k3panel') or 'k3panel',
                                      s.value('log_lookup', 'true') in (True, 'true'))
                # One field for the mode here: QLog makes SSB and the submode of USB or LSB
                side = s.value('log_sideband', 'true') in (True, 'true') and W.sideband_for_md(md)
                m5 = W.qso_logged(dt, call, '', freq_hz, side or mode, rst_s, rst_r, '',
                                  cmt, name, dt, mycall, mycall, mygrid, ident=ident)
                m12 = W.logged_adif(W.adif_file_text(rec), ident=ident)
                W.send_udp(s.value('log_udp_host', '127.0.0.1') or '127.0.0.1',
                           int(s.value('log_udp_port', 2237)), m5, m12)
            except Exception as e:
                errs.append(f'UDP: {e}')
        if s.value('log_n3fjp_enable', 'false') in (True, 'true'):
            try:
                W.send_tcp(s.value('log_n3fjp_host', '127.0.0.1') or '127.0.0.1',
                           int(s.value('log_n3fjp_port', 1100)), W.n3fjp_add_adif(rec))
            except Exception as e:
                errs.append(f'N3FJP: {e}')
        if s.value('log_adif_enable', 'true') in (True, 'true'):
            try:
                path = s.value('log_adif_path', os.path.expanduser('~/k3panel_log.adi'))
                new = not os.path.exists(path)
                with open(path, 'a', encoding='utf-8') as f:
                    if new:
                        f.write('ADIF export from k3panel\n'
                                '<adif_ver:5>3.1.0 <programid:7>k3panel <eoh>\n')
                    f.write(rec)
            except Exception as e:
                errs.append(f'ADIF: {e}')
        if errs:
            self.sent_lbl.setText('Logged with errors — ' + '; '.join(errs))
        else:
            self.sent_lbl.setText(f'Logged {call}  {mode} {band}'.rstrip())
        for w in (self.call_entry, self.nr_rcvd_entry, self.name_entry,
                  self.qth_entry, self.cmt_entry):
            w.clear()
        self.rst_entry.setText(self._rst_default()); self.rst_r_entry.setText(self._rst_default())
        self.call_entry.setFocus()

    def set_serial(self, n):
        self.serial = max(1, min(9999, n))        # 4-digit counter (CNT)
        self.s.setValue('cw_serial', self.serial); self.s.sync()
        self.nr_entry.setText(str(self.serial))

    def _on_nr_edited(self):
        try:
            self.set_serial(int(self.nr_entry.text()))
        except ValueError:
            self.nr_entry.setText(str(self.serial))

    def _set_wpm_send(self):
        try:
            v = max(8, min(99, int(self.wpm.currentText())))
        except ValueError:
            return
        self.panel._cw_wpm = v
        self.panel.radio.send(f'KS{v:03d};')      # K3's own keyer (for KY text)
        self.panel.radio.set_cw_wpm(v)            # channel-05 keying fields
        if self.panel.keyer is not None:          # the Vail adapter's own keyer (CC1)
            self.panel.keyer.set_wpm(v)
        if self.panel._iambic is not None:        # the software iambic keyer (HaliKey)
            self.panel._iambic.set_wpm(v)
        self.s.setValue('cw_wpm', v); self.s.sync()

    def cur_wpm(self):
        try:
            return max(8, min(99, int(self.wpm.currentText())))
        except ValueError:
            return self.panel._cw_wpm

    def expand(self, value):
        def tag(m):
            name = m.group(1).upper()
            if name == 'MYCALL':
                return self.mycall()
            if name == 'CALL':
                return self.call_entry.text().strip().upper()
            if name == 'RST':
                # Send CW cut numbers: 9->N, 0->T, so 599 -> 5NN (the log keeps 599).
                return (self.rst_entry.text().strip() or self._rst_default()).translate(self._CUT)
            if name == 'CNTR':
                # Contest serial as CW cut numbers (0->T, 1->A, 9->N). Single digits
                # pad to 3 (1 -> TTA, 9 -> TTN); 10 and up are sent at natural width
                # (10 -> AT, 20 -> 2T, 100 -> ATT). The logged serial keeps the digits.
                n = self.serial
                s = f'{n:03d}' if n < 10 else str(n)
                return s.translate(self._SERIAL_CUT)
            if name in self.PROSIGNS:
                return self.PROSIGNS[name]
            # LOG / INCR / DECR / CLRLOG are action tags: they transmit nothing and are
            # applied by _send() AFTER the CW goes out, in a fixed order, so their
            # placement in the macro text doesn't change the result.
            return ''
        return re.sub(r'<([A-Za-z]+)>', tag, value)

    def _on_button(self, i):
        self._send(self.macros[i][1])

    def _send(self, value):
        # Detect action tags (none transmit anything). They are applied after the CW is
        # sent, in a deliberate order: LOG first (so it records the serial that was just
        # sent), THEN INCR/DECR (advance for the next QSO), THEN CLRLOG. Nothing here is
        # automatic -- the serial only changes if you place <INCR>/<DECR> in the macro,
        # so fixed-exchange contests (e.g. CQ WW) simply omit them.
        def count(tag):
            return len(re.findall(f'<{tag}>', value, re.I))
        do_log = count('LOG') > 0
        n_incr = count('INCR')
        n_decr = count('DECR')
        do_clr = count('CLRLOG') > 0
        text = self.expand(value).strip()
        if text:
            if not self.panel.radio.connected:
                self.sent_lbl.setText('Not connected.')
                return                             # don't act on a QSO we couldn't send
            if self._macro_keying() == 'ky':
                self.panel.radio.send_cw(text, wpm=self.cur_wpm())
            else:
                self.panel.radio.send_text_cw(text, wpm=self.cur_wpm())
            self.sent_lbl.setText('TX: ' + text)
        if do_log:
            self._log_qso()
        for _ in range(n_incr):
            self.set_serial(self.serial + 1)
        for _ in range(n_decr):
            self.set_serial(self.serial - 1)
        if do_clr:
            self.call_entry.clear(); self.rst_entry.setText(self._rst_default())

    def _send_typed(self):
        t = self.entry.text().strip()
        if t:
            self._send(t); self.entry.clear()

    def _macro_keying(self):
        combo = getattr(self, 'macro_keying', None)
        return combo.currentData() if combo is not None else 'direct'

    def _stop(self):
        if self.panel.radio.connected:
            if self._macro_keying() == 'ky':
                self.panel.radio.send('KY @;')    # '@' ends the KY message (K3/K4)
            else:
                self.panel.radio.stop_cw_text()   # abort channel-05 text keying
        self.sent_lbl.setText('Stopped.')

    # ---------- inline macro editor (Edit tab; no modal dialogs) ----------
    def _edit_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        hdr = QLabel('Edit macro buttons. Label is what shows on the button; '
                     'CW text is what is sent; Key maps a function key (F1–F12) to the '
                     'macro. Changes save as you leave a field.')
        hdr.setStyleSheet('color: gray;'); hdr.setWordWrap(True); lay.addWidget(hdr)
        self.edit_fields = []
        self.edit_host = QWidget(); self.edit_lay = QGridLayout(self.edit_host)
        self.edit_lay.setColumnStretch(2, 1)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(self.edit_host)
        lay.addWidget(scroll, 1)
        tags = QLabel('Tags: ' + ' '.join(f'<{t}>' for t in self.TAGS) +
                      '  ·  prosigns ' + ' '.join(f'<{t}>' for t in self.PROSIGNS))
        tags.setStyleSheet('color: gray;'); tags.setWordWrap(True); lay.addWidget(tags)
        self._rebuild_edit_grid()
        return w

    def _rebuild_edit_grid(self):
        if not hasattr(self, 'edit_lay'):
            return
        while self.edit_lay.count():
            it = self.edit_lay.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
        self.edit_fields = []
        self.fkey_combos = []
        rev = {v: k for k, v in self.fkeymap.items()}
        self.edit_lay.addWidget(QLabel('#'), 0, 0)
        self.edit_lay.addWidget(QLabel('Label'), 0, 1)
        self.edit_lay.addWidget(QLabel('CW text'), 0, 2)
        self.edit_lay.addWidget(QLabel('Key'), 0, 3)
        for i in range(len(self.macros)):
            label, value = self.macros[i]
            self.edit_lay.addWidget(QLabel(str(i + 1)), i + 1, 0)
            le_l = QLineEdit(label); le_l.setFixedWidth(120)
            le_v = QLineEdit(value)
            le_l.editingFinished.connect(lambda i=i: self._on_edit_field(i))
            le_v.editingFinished.connect(lambda i=i: self._on_edit_field(i))
            self.edit_lay.addWidget(le_l, i + 1, 1)
            self.edit_lay.addWidget(le_v, i + 1, 2)
            combo = QComboBox(); combo.setFixedWidth(56)
            combo.addItem('—'); combo.addItems(self.FKEYS)
            combo.setCurrentText(rev.get(i, '—'))
            combo.setToolTip('Fire this macro from a function key (F1–F12). '
                             'Each key maps to one macro.')
            combo.activated.connect(lambda _=0, i=i, c=combo: self._on_fkey_assign(i, c))
            self.edit_lay.addWidget(combo, i + 1, 3)
            self.edit_fields.append((le_l, le_v))
            self.fkey_combos.append(combo)

    def _on_edit_field(self, i):
        if i >= len(self.edit_fields) or i >= len(self.macros):
            return
        le_l, le_v = self.edit_fields[i]
        self.macros[i] = [le_l.text(), le_v.text()]
        self._save_macros(); self._refresh_buttons()

    def _focus_macro_edit(self, i):
        # Right-clicking a button jumps to the Edit tab and focuses its text.
        self.tabs.setCurrentIndex(1)
        if i < len(self.edit_fields):
            self.edit_fields[i][1].setFocus()
            self.edit_fields[i][1].selectAll()

    # ---------- sync from the radio ----------
    def set_wpm(self, v):
        self.wpm.blockSignals(True); self.wpm.setEditText(str(v)); self.wpm.blockSignals(False)

    def set_sidetone(self, v):
        self.ml.blockSignals(True); self.ml.setValue(v); self.ml.blockSignals(False)
        self.ml_lbl.setText(str(v))

    def set_apf(self, on):
        self.apf_btn.blockSignals(True); self.apf_btn.setChecked(on); self.apf_btn.blockSignals(False)


def resource_path(name):
    # Locate a bundled resource both in development and inside a PyInstaller
    # one-file/one-dir build (where data files live under sys._MEIPASS). In a dev
    # run from the repo, also look in assets/ so a root copy isn't required.
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, name)
    if not os.path.exists(p):
        alt = os.path.join(base, 'assets', name)
        if os.path.exists(alt):
            return alt
    return p


def main():
    # On Linux, isolate from desktop integration layers that crash Qt apps
    # built against a different library generation than the running system.
    # The AT-SPI accessibility bridge in particular segfaults on text entry
    # on some distros (seen on Linux Mint 22.3: an 'atk-bridge ... unknown
    # signature' warning immediately precedes the crash when a field gains
    # focus). NO_AT_BRIDGE / QT_ACCESSIBILITY=0 disable that bridge; the IM
    # settings avoid a second class of input-method crash. All use setdefault
    # so a user who needs these can still override them from the environment.
    if sys.platform.startswith('linux'):
        for _k, _v in (('NO_AT_BRIDGE', '1'),
                       ('QT_ACCESSIBILITY', '0'),
                       ('QT_IM_MODULE', 'none'),
                       ('GTK_IM_MODULE', 'none'),
                       ('XMODIFIERS', '@im=none')):
            os.environ.setdefault(_k, _v)
        # A frozen (PyInstaller) build bundles its own, older GLib. Loading
        # the host's system GIO/gvfs modules into it crashes with an undefined
        # 'g_task_set_static_name' (seen on Mint 22.3 the instant a GIO path is
        # touched). Point GIO at an empty dir in the frozen build so those
        # system modules are skipped. From source we use the system GLib, which
        # matches, so GIO is left alone.
        if getattr(sys, 'frozen', False):
            _gio = os.path.expanduser('~/.k3panel/gio-empty')
            try:
                os.makedirs(_gio, exist_ok=True)
                os.environ.setdefault('GIO_MODULE_DIR', _gio)
            except OSError:
                pass
    # Python's default thread switch interval is 5 ms: a background thread (the
    # software CW keyer) can be held off the GIL that long by the GUI, the audio
    # callbacks or the link loop, which is heard as keying latency and jitter.
    # Drop it to 1 ms so the keyer thread gets the CPU promptly (as W7DA does in
    # K4Companion). Cheap; it only makes threads yield a little more often.
    try:
        sys.setswitchinterval(0.0005)
    except (ValueError, AttributeError):
        pass
    app = QApplication(sys.argv)
    app.setApplicationName('k3panel')
    # Tighten group-box vertical overhead so the whole window fits shorter screens
    # (the Radio tab stacks five groups; the default title margins add up).
    app.setStyleSheet(
        'QGroupBox { margin-top: 7px; padding-top: 4px; }'
        'QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 7px; }')
    icon = QIcon(resource_path('k3panel.png'))
    if not icon.isNull():
        app.setWindowIcon(icon)
    win = K3Panel()
    if not icon.isNull():
        win.setWindowIcon(icon)
    geom = win.settings.value('win_geom')
    if geom is not None:
        win.restoreGeometry(geom)                   # saved size + position
    else:
        win.resize(470, 500)                        # relaxed default
        scr = app.primaryScreen().availableGeometry()
        win.move(scr.left(), scr.top())             # upper-left on first run
    win.show()
    if win.settings.value('cw_open', 'false') == 'true':
        win._open_cw_macros()                       # reopen if it was open at exit
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
