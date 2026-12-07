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
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rrclink import RrcLink, FRAME  # noqa: E402
try:
    from rrclink import AudioIO
except Exception:
    AudioIO = None

from PyQt6.QtCore import Qt, QObject, QTimer, QSettings, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QFont, QIcon                               # noqa: E402
from PyQt6.QtWidgets import (                                      # noqa: E402
    QApplication, QWidget, QLabel, QLineEdit, QPushButton, QSlider, QProgressBar,
    QGridLayout, QHBoxLayout, QVBoxLayout, QGroupBox, QComboBox, QTabWidget,
    QSpinBox, QMenu, QCheckBox, QDialog, QDialogButtonBox, QScrollArea)

# Single source of truth for the app version. The window title shows it, the
# Server tab shows it, and the build scripts read it from here (see build/).
__version__ = '0.5.0'


# ---- K3 command facts (Programmer's Reference F6/G5) -------------------------
MODES = [('LSB', 1), ('USB', 2), ('CW', 3), ('CW-R', 7),
         ('DATA', 6), ('DATA-R', 9), ('AM', 5), ('FM', 4)]
BANDS = [('160 m', 0), ('80 m', 1), ('60 m', 2), ('40 m', 3), ('30 m', 4),
         ('20 m', 5), ('17 m', 6), ('15 m', 7), ('12 m', 8), ('10 m', 9), ('6 m', 10)]
BW_PRESETS = [50, 100, 200, 300, 400, 500, 1000, 1800, 2400, 2700, 2800, 4000]  # Hz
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
        self._refresh()
        self.setFocus()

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
               'GT;', 'IS;', 'CW;', 'ML;', 'CP;', 'ES;', 'AP;', 'AN;', 'IF;')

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
        self.ptt = False
        # CAT arbiter: every query is tagged with who asked (the panel, or a
        # bridge client), so each reply is routed back only to that asker. The
        # panel always sees every reply (for its display + meters); bridge
        # clients see only the replies to their own queries -> clean lines.
        self._pending = []                       # list of (key, origin, monotonic_ts)
        self._send_lock = threading.Lock()
        self.on_client_reply = None              # callable(origin, reply_str)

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
        self.link.on_cat = self._on_cat
        self.link.on_state = self._on_state
        try:
            self.link.start()
        except Exception as e:
            self.sig_state.emit('error', str(e)); self.link = None; return False
        return True

    def _on_state(self, state, info=''):
        self.connected = (state == 'connected')
        if state == 'connected':
            self.send('K31;')                        # K3 extended mode (fuller CAT responses)
            self.send('AI2;')
            self._request_initial()
        self.sig_state.emit(state, info)

    def _on_cat(self, reply):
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
        # Key CW text through the K3 keyer, per the KY command spec:
        #   SET format 'KY*[text];' where * is one blank (normal) or 'W' (wait).
        # [text] is 0-24 characters. For text that fits in the 24-char buffer we
        # send a single 'KY text;' (one blank, no trailing space). For longer
        # text we split on word boundaries into <=24-char pieces and send each as
        # 'KYW<piece>;': the 'W' makes the K3 finish sending each piece before it
        # processes the next, so the buffer never overflows and no characters are
        # dropped from the start or end. All of this runs on a short daemon thread
        # so a macro press can never stall the GUI, even on a slow/remote link.
        if not self.link:
            return
        text = (text or '').upper().strip()
        if not text:
            return

        def worker():
            try:
                if wpm:
                    self.send(f'KS{max(8, min(99, int(wpm))):03d};')
                if len(text) <= 24:
                    self.send(f'KY {text};')
                    return
                rest = text
                while rest:
                    if len(rest) <= 24:
                        piece, rest = rest, ''
                    else:
                        cut = rest.rfind(' ', 0, 25)
                        if cut <= 0:
                            cut = 24
                        piece, rest = rest[:cut], rest[cut:].lstrip()
                    self.send(f'KYW{piece};')
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def close(self):
        if self.link:
            try:
                self.link.close()
            except Exception:
                pass
            self.link = None
        self.connected = False


# ---- main window ------------------------------------------------------------
class K3Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'K3 Remote (RemoteRig) v{__version__}')
        self.settings = QSettings('K3Panel', 'K3Panel')
        self.radio = K3Radio()
        self.audio = None
        self.bridge = None                         # CAT bridge (WSJT-X/FreeDV/loggers)
        self.cw_macros = None                      # CW macros pop-out window
        try:
            self._cw_wpm = int(self.settings.value('cw_wpm', 26))   # keyer speed, persisted
        except (ValueError, TypeError):
            self._cw_wpm = 26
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
        self.meter_timer.start(250)

        self.vox_timer = QTimer(self)              # fast: mic level + VOX decision
        self.vox_timer.timeout.connect(self._vox_tick)
        self.vox_timer.start(50)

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
        self.bridge_tab = self._bridge_tab()
        self.server_tab = self._server_tab()
        self.tabs.addTab(self.radio_tab, 'Radio')
        self.tabs.addTab(self.receive_tab, 'Receive')
        self.tabs.addTab(self.transmit_tab, 'Transmit')
        self.tabs.addTab(self.audio_tab, 'Audio')
        self.tabs.addTab(self.bridge_tab, 'Bridge')
        self.tabs.addTab(self.server_tab, 'Server')
        root.addWidget(self.tabs)

        root.addLayout(self._bottom_strip())      # Power + Connect, under the tabs
        self.status = QLabel('Not connected.')
        root.addWidget(self.status)

    def _bottom_strip(self):
        bar = QHBoxLayout()
        self.led = QLabel(); self.led.setFixedSize(16, 16); self._set_led('grey')
        self.connect_btn = QPushButton('Connect'); self.connect_btn.clicked.connect(self.toggle_connect)
        self._connect_btns.append(self.connect_btn)
        bar.addWidget(self.led)
        bar.addWidget(QLabel('POWER'))
        bar.addStretch(1)
        bar.addWidget(self.connect_btn)
        return bar

    # ---------- Radio tab ----------
    def _radio_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w); lay.setContentsMargins(2, 2, 2, 2); lay.setSpacing(4)
        lay.addWidget(self._vfo_group())
        lay.addWidget(self._mode_band_group())
        lay.addWidget(self._meter_gain_group())
        lay.addWidget(self._tx_group())
        lay.addWidget(self._cw_group())
        lay.addStretch(1)
        return w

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
        self.mode_box = self._mode_box()
        self.mode_box.activated.connect(lambda: self._after_change(f'MD{self.mode_box.currentData()};'))
        self.band_box = QComboBox()
        for name, num in BANDS:
            self.band_box.addItem(name, num)
        self.band_box.activated.connect(lambda: self._after_change(f'BN{self.band_box.currentData():02d};'))
        self.bw_box = self._bw_box()
        self.bw_box.activated.connect(self._apply_bw)
        grid.addWidget(QLabel('A: Mode'), 0, 0); grid.addWidget(self.mode_box, 0, 1)
        grid.addWidget(QLabel('BW'), 0, 2); grid.addWidget(self.bw_box, 0, 3)
        grid.addWidget(QLabel('Band'), 0, 4); grid.addWidget(self.band_box, 0, 5)
        # VFO B mode / bandwidth (MD$ / BW$)
        self.mode_box_b = self._mode_box()
        self.mode_box_b.activated.connect(lambda: self.radio.send(f'MD${self.mode_box_b.currentData()};'))
        self.bw_box_b = self._bw_box()
        self.bw_box_b.activated.connect(self._apply_bw_b)
        grid.addWidget(QLabel('B: Mode'), 1, 0); grid.addWidget(self.mode_box_b, 1, 1)
        grid.addWidget(QLabel('BW'), 1, 2); grid.addWidget(self.bw_box_b, 1, 3)
        self.rit_btn = QPushButton('RIT'); self.rit_btn.setCheckable(True); self.rit_btn.setFixedWidth(46)
        self.rit_btn.clicked.connect(lambda on: self._rit_xit('RT', on))
        self.xit_btn = QPushButton('XIT'); self.xit_btn.setCheckable(True); self.xit_btn.setFixedWidth(46)
        self.xit_btn.clicked.connect(lambda on: self._rit_xit('XT', on))
        self.rit_off = QLabel('0 Hz'); self.rit_off.setFixedWidth(74)
        self.rit_off.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dn = QPushButton('−'); dn.setFixedWidth(28); dn.clicked.connect(lambda: self._rit_bump(-1))
        up = QPushButton('+'); up.setFixedWidth(28); up.clicked.connect(lambda: self._rit_bump(1))
        clr = QPushButton('Clr'); clr.setFixedWidth(40); clr.clicked.connect(self._rit_clear)
        self.split_btn = QPushButton('Split'); self.split_btn.setCheckable(True); self.split_btn.setFixedWidth(50)
        self.split_btn.clicked.connect(self._on_split)
        row = QHBoxLayout()
        for wdg in (self.rit_btn, self.xit_btn, dn, self.rit_off, up, clr, self.split_btn):
            row.addWidget(wdg)
        row.addStretch(1)
        grid.addLayout(row, 2, 0, 1, 6)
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
        self.pwr_meter = self._bar(12, 'PWR —')    # TX, from BG while TM0
        self.alc_meter = self._bar(7, 'ALC —')     # TX, from BG while TM1
        self.swr_meter = self._bar(40, 'SWR —')    # TX, from SW (1.0-5.0:1)
        grid.addWidget(self.s_meter, 0, 0); grid.addWidget(self.pwr_meter, 0, 1)
        grid.addWidget(self.alc_meter, 1, 0); grid.addWidget(self.swr_meter, 1, 1)
        self.af = QSlider(Qt.Orientation.Horizontal); self.af.setRange(0, 255)
        self.af.sliderReleased.connect(lambda: self.radio.send(f'AG{self.af.value():03d};'))
        self.rf = QSlider(Qt.Orientation.Horizontal); self.rf.setRange(0, 250)
        self.rf.sliderReleased.connect(lambda: self.radio.send(f'RG{self.rf.value():03d};'))
        grid.addWidget(QLabel('AF'), 2, 0); grid.addWidget(self.af, 2, 1)
        grid.addWidget(QLabel('RF'), 3, 0); grid.addWidget(self.rf, 3, 1)
        return g

    def _tx_group(self):
        g = QGroupBox('Transmit')
        grid = QGridLayout(g)
        self.send_mode_btn = QPushButton('PTT'); self.send_mode_btn.setCheckable(True)
        self.send_mode_btn.setToolTip('Toggle keying mode: PTT (manual) or VOX.')
        self.send_mode_btn.setStyleSheet('background-color: gold; font-weight: bold;')
        self.send_mode_btn.toggled.connect(self._on_send_mode)
        self.ptt_btn = QPushButton('PTT'); self.ptt_btn.setCheckable(True)
        self.ptt_btn.clicked.connect(self._on_ptt)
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
        for wdg in (self.send_mode_btn, self.ptt_btn, self.tune_btn, self.atutune_btn,
                    self.atu_btn, self.ant_btn):
            r0.addWidget(wdg)
        grid.addLayout(r0, 0, 0, 1, 4)
        grid.addWidget(self.pwr_lbl, 1, 0); grid.addWidget(self.pwr, 1, 1, 1, 3)
        return g

    def _cw_group(self):
        g = QGroupBox('CW')
        grid = QGridLayout(g)
        self.macros_btn = QPushButton('Open CW window…')
        self.macros_btn.setToolTip('CW macros, keyer speed, sidetone, QSK and APF.')
        self.macros_btn.clicked.connect(self._open_cw_macros)
        grid.addWidget(self.macros_btn, 0, 0)
        return g

    def _open_cw_macros(self):
        if self.cw_macros is None:
            self.cw_macros = CWMacros(self)
        self.cw_macros.show()
        self.cw_macros.raise_()
        self.cw_macros.activateWindow()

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
        self.ml.sliderReleased.connect(lambda: self.radio.send(f'ML{self.ml.value():03d};'))
        sg.addWidget(QLabel('Level (ML)'), 0, 0); sg.addWidget(self.ml, 0, 1); sg.addWidget(self.ml_lbl, 0, 2)
        lay.addWidget(st)
        lay.addStretch(1)
        return w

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
        self.cmp.sliderReleased.connect(lambda: self.radio.send(f'CP{self.cmp.value():03d};'))
        cgl.addWidget(QLabel('Compression (CP)'), 0, 0); cgl.addWidget(self.cmp, 0, 1); cgl.addWidget(self.cmp_lbl, 0, 2)
        self.mic = QSlider(Qt.Orientation.Horizontal); self.mic.setRange(0, 60)
        self.mic_lbl = QLabel('—')
        self.mic.valueChanged.connect(lambda v: self.mic_lbl.setText(str(v)))
        self.mic.sliderReleased.connect(lambda: self.radio.send(f'MG{self.mic.value():03d};'))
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
        dg.addWidget(QLabel('Output (speaker)'), 0, 0); dg.addWidget(self.out_combo, 0, 1)
        dg.addWidget(QLabel('Input (mic)'), 1, 0); dg.addWidget(self.in_combo, 1, 1)
        dg.addWidget(apply_btn, 2, 1)
        self.dev_lbl = QLabel('In use → (connect to start audio)')
        self.dev_lbl.setStyleSheet('color: gray;'); self.dev_lbl.setWordWrap(True)
        dg.addWidget(self.dev_lbl, 3, 0, 1, 2)
        if not ins and not outs:
            miss = QLabel('sounddevice not available — install it for audio device control.')
            miss.setStyleSheet('color: gray;'); dg.addWidget(miss, 4, 0, 1, 2)
        lay.addWidget(dev)

        vol = QGroupBox('Local playback (independent of the radio AF gain)')
        vg = QGridLayout(vol)
        self.vol = QSlider(Qt.Orientation.Horizontal); self.vol.setRange(0, 150); self.vol.setValue(100)
        self.vol_lbl = QLabel('100%')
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
        self.lat_combo = QComboBox()
        self.lat_combo.addItem('Default', None); self.lat_combo.addItem('Low', 'low'); self.lat_combo.addItem('High', 'high')
        bg.addWidget(QLabel('Jitter buffer'), 0, 0); bg.addWidget(self.jitter_spin, 0, 1)
        bg.addWidget(QLabel('Output latency'), 1, 0); bg.addWidget(self.lat_combo, 1, 1)
        lnote = QLabel('Jitter buffer applies live; latency applies on Apply / reconnect. '
                       'Lower = less delay but less tolerance for network jitter.')
        lnote.setStyleSheet('color: gray;'); lnote.setWordWrap(True)
        bg.addWidget(lnote, 2, 0, 1, 2)
        lay.addWidget(buf)

        key = QGroupBox('Default keying by mode (VOX when checked, else PTT)')
        kg = QGridLayout(key)
        self.vox_cw = QCheckBox('CW'); self.vox_cw.setChecked(True)
        self.vox_ssb = QCheckBox('SSB')
        self.vox_data = QCheckBox('Data')
        self.vox_amfm = QCheckBox('AM/FM')
        for i, cb in enumerate((self.vox_cw, self.vox_ssb, self.vox_data, self.vox_amfm)):
            kg.addWidget(cb, 0, i)
            cb.toggled.connect(lambda _=False: self._apply_keying_for_mode())
        knote = QLabel('On connect and whenever the mode changes, the PTT/VOX switch '
                       'on the Radio tab is set from this. You can still flip it manually.')
        knote.setStyleSheet('color: gray;'); knote.setWordWrap(True)
        kg.addWidget(knote, 1, 0, 1, 4)
        lay.addWidget(key)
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
        self.bridge_btn = QPushButton('Start bridge'); self.bridge_btn.setCheckable(True)
        self.bridge_btn.toggled.connect(self._toggle_bridge)
        g.addWidget(QLabel('Virtual serial ports'), 0, 0); g.addWidget(self.npty_spin, 0, 1)
        g.addWidget(self.tcp_btn, 1, 0); g.addWidget(self.tcp_port, 1, 1)
        g.addWidget(self.bridge_btn, 2, 0, 1, 2)
        lay.addWidget(cfg)

        pg = QGroupBox('Endpoints (point your program here)')
        pl = QVBoxLayout(pg)
        self.bridge_paths = QLabel('(bridge stopped)')
        self.bridge_paths.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bridge_paths.setStyleSheet('font-family: Menlo, monospace;')
        self.bridge_paths.setWordWrap(True)
        pl.addWidget(self.bridge_paths)
        lay.addWidget(pg)

        howto = QLabel(
            'In WSJT-X / FreeDV: Rig = "Elecraft K3/K3S", Serial Port = a path '
            'above, PTT = CAT. In your logger: same K3 serial port (use a second '
            'port so both run at once).\n\n'
            'Audio for digital modes: on the Audio tab pick your virtual sound '
            'devices — set Output to the cable WSJT-X listens on (RX), and Input '
            'to the cable WSJT-X transmits on (TX). You need two loopback devices '
            '(e.g. two BlackHole / Loopback cables). The radio keys automatically '
            'when the program sends CAT TX.\n\n'
            'The panel keeps its meters live while the bridge runs — the CAT '
            'arbiter gives each program only the replies to its own commands.')
        howto.setWordWrap(True); howto.setStyleSheet('color: gray;')
        lay.addWidget(howto)
        lay.addStretch(1)
        return w

    def _toggle_bridge(self, on):
        if on:
            try:
                from catbridge import CatBridge
            except Exception as e:
                self.status.setText(f'Bridge unavailable: {e}')
                self.bridge_btn.blockSignals(True); self.bridge_btn.setChecked(False)
                self.bridge_btn.blockSignals(False); return
            self.bridge = CatBridge(self.radio.send, self.radio.set_ptt,
                                    log=lambda m: self.status.setText(str(m)))
            port = self.tcp_port.value() if self.tcp_btn.isChecked() else None
            paths = self.bridge.start(n_ptys=self.npty_spin.value(), tcp_port=port)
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
        self.port_edit = QLineEdit('45025'); self.port_edit.setPlaceholderText('starting port')
        self.port_edit.setFixedWidth(90)
        self.pw_edit = QLineEdit(); self.pw_edit.setPlaceholderText('SIP password')
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_pw = QPushButton('Show'); self.show_pw.setCheckable(True); self.show_pw.setFixedWidth(54)
        self.show_pw.toggled.connect(lambda on: self.pw_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        grid.addWidget(QLabel('Radio IP'), 0, 0); grid.addWidget(self.ip_edit, 0, 1, 1, 2)
        grid.addWidget(QLabel('Start port'), 1, 0); grid.addWidget(self.port_edit, 1, 1)
        grid.addWidget(QLabel('(uses this port and the next two)'), 1, 2)
        grid.addWidget(QLabel('Password'), 2, 0); grid.addWidget(self.pw_edit, 2, 1); grid.addWidget(self.show_pw, 2, 2)
        lay.addWidget(box)

        row = QHBoxLayout()
        self.connect_btn2 = QPushButton('Connect'); self.connect_btn2.clicked.connect(self.toggle_connect)
        self._connect_btns.append(self.connect_btn2)
        self.off_btn = QPushButton('Radio Off (PS0)'); self.off_btn.clicked.connect(self._radio_off)
        self.off_btn.setToolTip('Power the K3 off. It powers back on when you reconnect.')
        row.addWidget(self.connect_btn2); row.addWidget(self.off_btn); row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        ver = QLabel(f'k3panel v{__version__}')
        ver.setStyleSheet('color: gray;')
        ver.setAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addWidget(ver)
        return w

    # ---------- settings persistence ----------
    def _restore_settings(self):
        s = self.settings
        # migrate an older "ip:port" address if present
        old = s.value('addr', '')
        ip, port = old, s.value('port', '45025')
        if old and ':' in old:
            ip, port = old.rsplit(':', 1)
        self.ip_edit.setText(s.value('ip', ip or ''))
        self.port_edit.setText(str(s.value('port', port) or '45025'))
        self.pw_edit.setText(s.value('pw', ''))
        # keying default per mode (CW -> VOX, SSB -> PTT, ...)
        self.vox_cw.setChecked(s.value('vox_cw', 'true') in (True, 'true'))
        self.vox_ssb.setChecked(s.value('vox_ssb', 'false') in (True, 'true'))
        self.vox_data.setChecked(s.value('vox_data', 'false') in (True, 'true'))
        self.vox_amfm.setChecked(s.value('vox_amfm', 'false') in (True, 'true'))
        # audio
        self.af.setValue(int(s.value('af', 180)))                 # restore last AF level
        self._restore_combo(self.out_combo, s.value('out_device', -1))
        self._restore_combo(self.in_combo, s.value('in_device', -1))
        self.vol.setValue(int(s.value('volume', 100)))
        self.mute_btn.setChecked(s.value('muted', 'false') in (True, 'true'))
        self.jitter_spin.setValue(int(s.value('jitter_ms', 60)))
        self._restore_combo(self.lat_combo, s.value('latency', None))
        # bridge
        self.npty_spin.setValue(int(s.value('bridge_ptys', 2)))
        self.tcp_btn.setChecked(s.value('bridge_tcp', 'false') in (True, 'true'))
        self.tcp_port.setValue(int(s.value('bridge_port', 7373)))
        self.vox_thresh.setValue(int(s.value('vox_thresh', 20)))
        self.vox_hang.setValue(int(s.value('vox_hang', 600)))
        self.swmic.setValue(int(s.value('sw_mic', 100)))
        self._set_atu_display()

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

    def _save_settings(self):
        s = self.settings
        s.setValue('ip', self.ip_edit.text())
        s.setValue('port', self.port_edit.text())
        s.setValue('pw', self.pw_edit.text())
        s.setValue('atu_inline', self._atu_inline)
        s.setValue('cw_wpm', self._cw_wpm)
        s.setValue('vox_cw', self.vox_cw.isChecked())
        s.setValue('vox_ssb', self.vox_ssb.isChecked())
        s.setValue('vox_data', self.vox_data.isChecked())
        s.setValue('vox_amfm', self.vox_amfm.isChecked())
        s.setValue('af', self.af.value())
        od = self.out_combo.currentData(); idv = self.in_combo.currentData()
        s.setValue('out_device', od if od is not None else -1)
        s.setValue('in_device', idv if idv is not None else -1)
        s.setValue('volume', self.vol.value())
        s.setValue('muted', self.mute_btn.isChecked())
        s.setValue('jitter_ms', self.jitter_spin.value())
        s.setValue('latency', self.lat_combo.currentData() or '')
        s.setValue('bridge_ptys', self.npty_spin.value())
        s.setValue('bridge_tcp', self.tcp_btn.isChecked())
        s.setValue('bridge_port', self.tcp_port.value())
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
        QTimer.singleShot(400, lambda: [self.radio.send(q) for q in ('FA;', 'FB;', 'MD;', 'BW;')])

    def _on_send_mode(self, vox):
        self.send_mode_btn.setText('VOX' if vox else 'PTT')
        self.send_mode_btn.setStyleSheet(
            'background-color: %s; font-weight: bold;' % ('limegreen' if vox else 'gold'))
        self.ptt_btn.setEnabled(not vox)
        if not vox and self._vox_keyed:            # leaving VOX while keyed: drop TX
            self._vox_keyed = False
            self.radio.set_ptt(False)
            self._update_vfo_highlight()

    def _apply_keying_for_mode(self):
        """Set the PTT/VOX switch from the per-mode defaults (Audio tab)."""
        md = self.radio.param('MD')
        if not md or not md[:1].isdigit():
            return
        code = int(md[:1])
        if code in (3, 7):          # CW, CW-R
            want = self.vox_cw.isChecked()
        elif code in (1, 2):        # LSB, USB
            want = self.vox_ssb.isChecked()
        elif code in (6, 9):        # DATA, DATA-R
            want = self.vox_data.isChecked()
        elif code in (4, 5):        # FM, AM
            want = self.vox_amfm.isChecked()
        else:
            return
        if self.send_mode_btn.isChecked() != want:
            self.send_mode_btn.setChecked(want)

    def _vox_tick(self):
        """Fast poll: update the mic meter, and in VOX mode key/unkey the radio
        from the computer mic level with a hang time."""
        link = self.radio.link
        lvl = getattr(link, 'mic_level', 0) if link else 0
        if hasattr(self, 'miclevel'):
            self.miclevel.setValue(lvl)
        if not (self.radio.connected and link and self.send_mode_btn.isChecked()):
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

    def _on_volume(self, v):
        self.vol_lbl.setText(f'{v}%')
        if self.audio:
            self.audio.play_gain = v / 100.0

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
        self.radio.send('PS0;')
        QTimer.singleShot(400, self._disconnect)

    def _disconnect(self):
        if self.radio.connected:
            self.toggle_connect()

    def _update_vfo_highlight(self):
        tx_vfo = 'B' if self.radio.param('FT') == '1' else 'A'
        txing = (self.radio.ptt or getattr(self.radio.link, 'tx_tune', False) or self._tq_tx)
        for name, wdg in (('A', self.vfoa), ('B', self.vfob)):
            if name == tx_vfo:
                color = '#0d47a1' if txing else '#64b5f6'   # dark blue TXing, light blue = TX VFO
                wdg.setStyleSheet(f'background-color: {color}; border-radius: 4px;')
            else:
                wdg.setStyleSheet('')

    def _a_to_b(self):                             # copy VFO A -> B
        hz = self.vfoa.hz
        self.radio.send(f'FB{hz:011d};'); self.vfob.set_hz(hz)

    def _b_to_a(self):                             # copy VFO B -> A
        hz = self.vfob.hz
        self.radio.send(f'FA{hz:011d};'); self.vfoa.set_hz(hz)

    def _swap_ab(self):                            # swap A <-> B
        a, b = self.vfoa.hz, self.vfob.hz
        self.radio.send(f'FA{b:011d};'); self.radio.send(f'FB{a:011d};')
        self.vfoa.set_hz(b); self.vfob.set_hz(a)

    def _rit_xit(self, base, on):
        self.radio.send(f'{base}{1 if on else 0};'); self.radio.send('RO;')

    def _fmt_off(self, hz):
        sign = '+' if hz > 0 else '-' if hz < 0 else ''
        return f'{sign}{abs(hz)} Hz'

    def _rit_bump(self, delta):                    # 1 Hz steps via absolute RO
        self._rit_off = max(-9999, min(9999, self._rit_off + delta))
        s = '-' if self._rit_off < 0 else '+'
        self.radio.send(f'RO{s}{abs(self._rit_off):04d};')
        self.rit_off.setText(self._fmt_off(self._rit_off))

    def _rit_clear(self):
        self._rit_off = 0
        self.radio.send('RC;')
        self.rit_off.setText('0 Hz')

    def _apply_bw(self):
        self.radio.send(f'BW{self.bw_box.currentData() // 10:04d};')
        self.radio.send('BW;')                     # read back the actual (quantized) value

    def _apply_bw_b(self):
        self.radio.send(f'BW${self.bw_box_b.currentData() // 10:04d};')
        self.radio.send('BW$;')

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
    def _make_audio(self):
        if AudioIO is None or self.radio.link is None:
            return
        indev = self.in_combo.currentData()
        outdev = self.out_combo.currentData()
        lat = self.lat_combo.currentData()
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
            self.audio.play_gain = self.vol.value() / 100.0
            self.audio.muted = self.mute_btn.isChecked()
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

    # ---------- actions ----------
    def toggle_connect(self):
        if self.radio.connected:
            if self.audio:
                self.audio.close(); self.audio = None
            self.radio.close()
            self._set_connect_text('Connect'); self._set_led('grey')
            self._show_audio_devices()
            self.status.setText('Disconnected.'); return
        host = self.ip_edit.text().strip()
        pw = self.pw_edit.text()
        try:
            base = int(self.port_edit.text().strip())
        except ValueError:
            base = 45025
        if not host or not pw:
            self.status.setText('Enter radio IP and SIP password (Server tab).')
            self.tabs.setCurrentWidget(self.server_tab); return
        self._save_settings()
        self.status.setText('Connecting…')
        self.radio.connect_radio(host, pw, (base, base + 1, base + 2))

    def on_state(self, state, info=''):
        if state == 'connected':
            self._set_connect_text('Disconnect'); self.status.setText('Connected.')
            if self.audio is None:
                self._make_audio()
            if self.radio.link:
                self.radio.link.mic_gain = self.swmic.value() / 100.0
            self.radio.send(f'AG{self.af.value():03d};')   # restore last AF level
            self.radio.send(f'KS{self._cw_wpm:03d};')      # restore last keyer speed
        elif state in ('closed', 'error'):
            self._set_connect_text('Connect'); self._set_led('grey')
            self.status.setText(f'{state}: {info}' if info else state.title())

    def on_param(self, base, val):
        if base == 'FA':
            self.vfoa.set_hz(int(val)) if val.isdigit() else None
        elif base == 'FB':
            self.vfob.set_hz(int(val)) if val.isdigit() else None
        elif base == 'MD':
            self._set_combo(self.mode_box, int(val) if val.isdigit() else None)
            self._apply_keying_for_mode()          # CW -> VOX, SSB -> PTT, etc.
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
        elif base == 'XT':
            self.xit_btn.setChecked(val == '1')
        elif base == 'RO' and len(val) >= 5 and val[1:].isdigit():
            self._rit_off = -int(val[1:]) if val[0] == '-' else int(val[1:])
            self.rit_off.setText(self._fmt_off(self._rit_off))
        elif base == 'FT':
            self.split_btn.setChecked(val == '1')
            self._update_vfo_highlight()
        elif base == 'TQ':
            self._tq_tx = (val == '1')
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
            self.cwpitch_lbl.setText(f'{int(val.strip()) * 10} Hz')
        elif base == 'ML' and val.isdigit():
            self.ml.blockSignals(True); self.ml.setValue(int(val)); self.ml.blockSignals(False)
            self.ml_lbl.setText(str(int(val)))
            if self.cw_macros is not None:
                self.cw_macros.set_sidetone(int(val))
        elif base == 'AP':
            if self.cw_macros is not None:
                self.cw_macros.set_apf(val == '1')
        elif base == 'AN' and val.strip() in ('1', '2'):
            self._ant = int(val.strip())
            self._set_ant_display()
            self.settings.setValue('ant', self._ant)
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
                self.alc_meter.setValue(min(7, bars)); self.alc_meter.setFormat(f'ALC {bars}/7')
            else:                                  # forward power -> estimated watts
                self._pwr_bars = bars
                # The K3 reports only a 0-12 bargraph, too coarse to tell 5 W from
                # 50 W. Scale it against the set power (PC): QRP (<=10 W) full-scale
                # 12 W, otherwise 120 W. watts ~= bars/12 * full-scale. This tracks
                # the set power when the radio actually reaches it (carrier/CW); in
                # DATA it follows drive, same as the real output.
                pc = self.pwr.value() if self.pwr.value() > 0 else 10
                fs = 12 if pc <= 10 else 120
                watts = int(round(bars / 12.0 * fs))
                if self.pwr_meter.maximum() != fs:
                    self.pwr_meter.setRange(0, fs)
                self.pwr_meter.setValue(min(fs, watts))
                self.pwr_meter.setFormat(f'PWR ~{watts} W')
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
        tx = self.radio.ptt or getattr(self.radio.link, 'tx_tune', False) or self._tq_tx
        if not tx:
            if self._was_tx:                         # just dropped to RX: clear TX meters
                self._was_tx = False
                self._pwr_bars = 0
                for m, f in ((self.pwr_meter, 'PWR —'), (self.alc_meter, 'ALC —'),
                             (self.swr_meter, 'SWR —')):
                    m.setValue(0); m.setFormat(f)
            self.radio.send('SM;')
            return
        if not self._was_tx:                         # entering TX: start on power
            self._was_tx = True
            self._pwr_bars = 0                        # don't trust SWR until power is up
            self._tx_start = time.monotonic()        # settle window for SWR
            self.radio.send('TM0;')                   # start on the power meter
            self._m_state = 'PWR'; self._m_settle = 3; self._m_dwell = 12
            return                                    # let TM0 settle before reading
        # Dwell on one meter for several ticks; ignore BG for `settle` ticks after
        # a TM switch so a slow remote reply can't be routed to the wrong meter.
        if self._m_settle > 0:
            self._m_settle -= 1
        self._m_dwell -= 1
        if self._m_settle == 0:                       # TM has settled: read it
            self.radio.send('BG;')
            if self._m_state == 'PWR':
                self.radio.send('SW;')                # SWR is under TM0 (SWR/RF)
        if self._m_dwell <= 0:                        # swap meters
            if self._m_state == 'PWR':
                self.radio.send('TM1;'); self._m_state = 'ALC'; self._m_settle = 3; self._m_dwell = 6
            else:
                self.radio.send('TM0;'); self._m_state = 'PWR'; self._m_settle = 3; self._m_dwell = 12

    def closeEvent(self, ev):
        self._save_settings()
        if self.bridge:
            self.bridge.stop()
        if self.audio:
            self.audio.close()
        if self.cw_macros is not None:
            self.cw_macros.close()
        self.radio.close()
        ev.accept()


# ---- CW control pop-out (modeled on K4-Companion's CW window) ----------------
class CWMacros(QWidget):
    """Separate CW control window: a CW tab with a variable grid of programmable
    macro buttons, plus a Settings tab. Macro text expands tags at send time:
      <MYCALL> <CALL> <RST> <CNTR> <INCR> <DECR> <CLRLOG>
      prosigns <KN> <AR> <BT> <AS> <SK> <VE>  (K3 KY chars ( + = % * !)
    Macros, grid size, station call, serial and keyer speed persist in QSettings.
    Sending uses the K3 keyer (KY)."""
    TAGS = ('MYCALL', 'CALL', 'RST', 'CNTR', 'INCR', 'DECR', 'CLRLOG',
            'KN', 'AR', 'BT', 'AS', 'SK', 'VE')
    PROSIGNS = {'KN': '(', 'AR': '+', 'BT': '=', 'AS': '%', 'SK': '*', 'VE': '!'}
    WPM_PRESETS = ['15', '18', '20', '22', '24', '26', '28', '30', '32', '35', '40']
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
        self.serial = self._int('cw_serial', 1)
        self.rows = max(1, min(8, self._int('cw_rows', 3)))
        self.cols = max(1, min(8, self._int('cw_cols', 4)))
        self.macros = self._load_macros()
        self.buttons = []
        self._build()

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

    # ---------- build ----------
    def _build(self):
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._main_tab(), 'CW')
        self.tabs.addTab(self._edit_tab(), 'Edit')
        self.tabs.addTab(self._settings_tab(), 'Settings')
        outer.addWidget(self.tabs)

    def _main_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel('My Call'))
        self.mycall_edit = QLineEdit(self.s.value('cw_mycall', '') or '')
        self.mycall_edit.setFixedWidth(84)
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
        lay.addLayout(top)

        qso = QHBoxLayout()
        qso.addWidget(QLabel('Call'))
        self.call_entry = QLineEdit(); self.call_entry.setFixedWidth(110); qso.addWidget(self.call_entry)
        qso.addWidget(QLabel('RST'))
        self.rst_entry = QLineEdit('599'); self.rst_entry.setFixedWidth(50); qso.addWidget(self.rst_entry)
        qso.addWidget(QLabel('Nr'))
        self.nr_entry = QLineEdit(str(self.serial)); self.nr_entry.setFixedWidth(64); qso.addWidget(self.nr_entry)
        self.nr_entry.editingFinished.connect(self._on_nr_edited)
        qso.addStretch(1)
        lay.addLayout(qso)

        self.grid_host = QWidget(); self.grid_lay = QGridLayout(self.grid_host)
        lay.addWidget(self.grid_host)
        self._rebuild_grid()

        self.entry = QLineEdit(); self.entry.setPlaceholderText('Type CW → Enter')
        self.entry.returnPressed.connect(self._send_typed)
        lay.addWidget(self.entry)
        self.sent_lbl = QLabel(''); self.sent_lbl.setStyleSheet('color: gray;')
        self.sent_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.sent_lbl)
        note = QLabel('Tags: <MYCALL> <CALL> <RST> <CNTR> <INCR> <DECR> <CLRLOG> · '
                      'prosigns <KN> <AR> <BT> <AS> <SK> <VE>. Edit buttons on the Edit tab '
                      '(or right-click a button).')
        note.setStyleSheet('color: gray;'); note.setWordWrap(True); lay.addWidget(note)
        lay.addStretch(1)
        return w

    def _rebuild_grid(self):
        for b in self.buttons:
            b.setParent(None)
        self.buttons = []
        n = self.rows * self.cols
        self.macros = self._fit(self.macros, n)
        for i in range(n):
            b = QPushButton(); b.setMinimumHeight(36)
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
        self.ml.sliderReleased.connect(lambda: self.panel.radio.send(f'ML{self.ml.value():03d};'))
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
        self.keydev = QComboBox(); self.keydev.addItem('None (macros / keyboard)')
        self.keydev.setEnabled(False)
        kgl.addWidget(self.keydev, 0, 0)
        knote = QLabel('MIDI / Vail / serial paddle input is planned for a later version.')
        knote.setStyleSheet('color: gray;'); knote.setWordWrap(True)
        kgl.addWidget(knote, 1, 0)
        lay.addWidget(kg)
        lay.addStretch(1)
        return w

    def _on_grid_size(self):
        self.rows = self.rows_spin.value(); self.cols = self.cols_spin.value()
        self.s.setValue('cw_rows', self.rows); self.s.setValue('cw_cols', self.cols); self.s.sync()
        self._save_macros()
        self._rebuild_grid()
        self._rebuild_edit_grid()

    # ---------- helpers ----------
    def _refresh_buttons(self):
        for i, b in enumerate(self.buttons):
            label, value = self.macros[i]
            b.setText(label or f'({i + 1})')
            b.setToolTip(value or '(empty — right-click to set)')

    def mycall(self):
        return self.mycall_edit.text().strip().upper()

    def set_serial(self, n):
        self.serial = max(1, min(99999, n))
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
        self.panel.radio.send(f'KS{v:03d};')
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
                return self.rst_entry.text().strip() or '599'
            if name == 'CNTR':
                return str(self.serial)
            if name in self.PROSIGNS:
                return self.PROSIGNS[name]
            if name in ('INCR', 'DECR'):
                self.set_serial(self.serial + (1 if name == 'INCR' else -1))
            elif name == 'CLRLOG':
                self.call_entry.clear(); self.rst_entry.setText('599')
            return ''
        return re.sub(r'<([A-Za-z]+)>', tag, value)

    def _on_button(self, i):
        self._send(self.macros[i][1])

    def _send(self, value):
        text = self.expand(value).strip()
        if not text:
            return
        if not self.panel.radio.connected:
            self.sent_lbl.setText('Not connected.')
            return
        self.panel.radio.send_cw(text, wpm=self.cur_wpm())
        self.sent_lbl.setText('TX: ' + text)

    def _send_typed(self):
        t = self.entry.text().strip()
        if t:
            self._send(t); self.entry.clear()

    def _stop(self):
        if self.panel.radio.connected:
            self.panel.radio.send('KY @;')        # '@' ends the CW message (K3/K4)
        self.sent_lbl.setText('Stopped.')

    # ---------- inline macro editor (Edit tab; no modal dialogs) ----------
    def _edit_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        hdr = QLabel('Edit macro buttons. Label is what shows on the button; '
                     'CW text is what is sent. Changes save as you leave a field.')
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
        self.edit_lay.addWidget(QLabel('#'), 0, 0)
        self.edit_lay.addWidget(QLabel('Label'), 0, 1)
        self.edit_lay.addWidget(QLabel('CW text'), 0, 2)
        for i in range(len(self.macros)):
            label, value = self.macros[i]
            self.edit_lay.addWidget(QLabel(str(i + 1)), i + 1, 0)
            le_l = QLineEdit(label); le_l.setFixedWidth(120)
            le_v = QLineEdit(value)
            le_l.editingFinished.connect(lambda i=i: self._on_edit_field(i))
            le_v.editingFinished.connect(lambda i=i: self._on_edit_field(i))
            self.edit_lay.addWidget(le_l, i + 1, 1)
            self.edit_lay.addWidget(le_v, i + 1, 2)
            self.edit_fields.append((le_l, le_v))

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
    # one-file/one-dir build (where data files live under sys._MEIPASS).
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('k3panel')
    icon = QIcon(resource_path('k3panel.png'))
    if not icon.isNull():
        app.setWindowIcon(icon)
    win = K3Panel()
    if not icon.isNull():
        win.setWindowIcon(icon)
    win.resize(470, 500)
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
