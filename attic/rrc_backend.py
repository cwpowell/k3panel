#!/usr/bin/env python3
"""
rrc_backend.py - K3-over-RemoteRig backend for the K4-Companion GUI.

This is Phase 1 of the GUI integration: a Server-compatible object that the
existing K4-Companion front end can talk to, but which carries everything over
the RemoteRig link (via rrclink.py) to a real K3 instead of over the K4's TCP
protocol.

K4-Companion is built around CAT-command subscriptions: UI widgets call
server.subscribe_response('FA;', cb) / server.send_cmds('FA00014250000;') and
the server stores the latest value per command and notifies subscribers when a
reply arrives. This module provides that same interface (the method surface the
app actually uses, mapped from the original Server class) on top of RrcLink.

Transport differences handled here, vs the K4 Server:
  - connect/close           -> RrcLink SIP call instead of TCP/TLS
  - send_str / send_cmds    -> K3 CAT on channel 06 (was K4 CAT packets)
  - incoming CAT            -> channel 03 replies feed the same dispatch
  - audio                   -> RTP L16 8 kHz (was Opus); hooks for the Audio class
  - keying                  -> channel-05 real-time events AND the K3 KY keyer
  - panadapter              -> none (Phase 1 leaves the spectrum display out)

CAT DIALECT: the K4 and K3 command sets overlap but differ. CMD_MAP below holds
the K4->K3 translations needed for the controls the UI drives; commands with no
K3 equivalent are dropped (and logged) so unsupported widgets simply go quiet
rather than erroring. This table grows as Phase 2 wires up more of the UI.

Phase 1 scope (this file): connection lifecycle, CAT send/subscribe/dispatch,
K3 parameter tracking, mode/VFO/freq, tx_cw/tx_mode, keying entry points, and
audio in/out hooks. It is unit-testable without the GUI (see the __main__ self
test). Wiring it into K4-Companion is a small set of edits described in
INTEGRATION below.
"""

import re
import threading
import time

try:
    from rrclink import RrcLink, RATE, FRAME
except ImportError:                      # allow import under a package layout too
    from .rrclink import RrcLink, RATE, FRAME


def cmd_base(cmd):
    """The command base: leading letters plus an optional '$' (sub-rx) suffix,
    e.g. 'FA00014250000' -> 'FA', 'MD$2' -> 'MD$', '!CWSSB1' -> '!CWSSB'."""
    m = re.match(r'(!?[A-Za-z]+\$?)', cmd)
    return m.group(1) if m else cmd


# ---- K4 -> K3 CAT translation -------------------------------------------------
# Only what the UI needs so far. value-transform is applied to the argument when
# the shapes differ; None means "no K3 equivalent -> drop". Grows in Phase 2.
CMD_MAP = {
    # base : (k3_base, value_transform or None)
    'FA': ('FA', None),            # VFO A frequency (both 11 digits, Hz)
    'FB': ('FB', None),            # VFO B frequency
    'MD': ('MD', None),            # mode (K3 1-9 ~= K4 1-9; close enough for now)
    'MD$': ('MD$', None),          # sub/second-VFO mode
    'IF': ('IF', None),            # transceiver info string
    'BN': ('BN', None),            # band number
    'FW': ('FW', None),            # filter bandwidth
    'RG': ('RG', None),            # RF gain
    'AG': ('AG', None),            # AF gain
    'PC': ('PC', None),            # power control (watts)
    'KS': ('KS', None),            # keyer speed
    'TM': ('TM', None),            # TX metering mode
    'RX': ('RX', None),            # receive
    'TX': ('TX', None),            # transmit
    'BG': ('BG', None),            # bar graph (TX meter / S-meter)
    'SM': ('SM', None),            # S-meter
    'AI': ('AI', None),            # auto-info
}

# K3 mode codes <-> names (MD command)
K3_MODES = {1: 'LSB', 2: 'USB', 3: 'CW', 4: 'FM', 5: 'AM', 6: 'DATA', 7: 'CW-R', 9: 'DATA-R'}


class RrcServer:
    """Server-compatible facade over an RrcLink. Methods mirror the subset of
    K4-Companion's Server class that the front end calls."""

    type = 'k3'                              # the app branches on server.type
    cat_only = False

    def __init__(self, settings=None, name='K3', log=print):
        self.settings = settings
        self.name = name
        self.log = log
        self.link = None
        self.address = ''
        self.port = 45025
        self.password = ''
        self.proxy_address = ''
        self.proxy_port = ''
        self.connected = False
        self.receiving = False               # True while applying radio-reported values
        self.tx_pending = False
        self.startup_cmds = ''
        self.exit_cmds = ''

        self._params = {}                    # base -> latest value string
        self._subs = {}                      # base -> [callbacks]
        self._connect_cbs = []
        self._initial_cbs = []
        self._txcw_cbs = []
        self._lock = threading.RLock()

        # audio / keying hooks the Audio and Keyer layers set
        self.on_rx_audio = lambda pcm: None  # bytes, 160 x int16 LE per 20 ms
        self.cw_selfsidetone = False         # True for Vail devices that make their own tone

    # ---------- connection lifecycle ----------
    def set_address(self, address_port):
        if ':' in address_port:
            self.address, p = address_port.rsplit(':', 1)
            self.port = int(p)
        else:
            self.address = address_port

    def set_name(self, name):     self.name = name
    def set_password(self, pw):   self.password = pw
    def set_new_password(self, pw): self.password = pw
    def set_proxy(self, addr_port):
        self.proxy_address = addr_port       # SOCKS not used by RRC; kept for API parity

    def password_from_settings(self):
        if self.settings is not None:
            self.password = self.settings.get(self.name, 'password', self.password)
        return self.password

    def connect(self):
        if self.connected:
            return True
        if not self.address:
            self.log('No radio address set.')
            return False
        self.password_from_settings()
        self.link = RrcLink(self.address, self.password, log=self.log)
        self.link.on_cat = self._on_cat                  # K3 replies (channel 03)
        self.link.on_rx_audio = lambda seq, pcm: self.on_rx_audio(pcm)
        self.link.on_state = self._on_state
        self.link.start()
        return True

    def _on_state(self, state, info=''):
        if state == 'connected':
            self.connected = True
            for cb in self._connect_cbs:
                cb()
            if self.startup_cmds:
                self.send_cmds(self.startup_cmds)
            self.request_initial_parameters()
        elif state == 'closed':
            self.connected = False

    def connect_on_start(self):
        if self.settings and self.settings.get(self.name, 'connect_on_start', False):
            self.connect()

    def close(self):
        if self.exit_cmds and self.connected:
            self.send_cmds(self.exit_cmds)
        if self.link:
            self.link.close()
        self.connected = False

    exit = close
    def listen(self):  pass                  # no inbound server socket in the RRC model
    def warn_if_not_connected(self):
        if not self.connected:
            self.log('Not connected to the radio.')
        return self.connected

    # ---------- CAT: send ----------
    SET_ONLY = ()                            # K3 set-only commands could be listed here

    def send_str(self, cmd, force_as_string=False):
        """Send one raw K3 CAT command (adds ';' if missing)."""
        if not cmd:
            return
        if not cmd.endswith(';'):
            cmd += ';'
        if self.link and self.connected:
            self.link.send_cat(cmd)

    def send_cmds(self, cmds):
        """Send one or more ';'-separated commands, translating K4->K3, and
        record set values locally so the UI gets immediate feedback."""
        for c in cmds.split(';'):
            if not c:
                continue
            base = cmd_base(c)
            arg = c[len(base):]
            mapped = CMD_MAP.get(base, (base, None))     # pass unknown through as-is for now
            if mapped is None:
                self.log(f'(no K3 equivalent for {base}; dropped)')
                continue
            k3_base, xform = mapped
            k3_arg = xform(arg) if xform else arg
            out = k3_base + k3_arg
            # record a set value immediately (the radio reply will confirm)
            if arg and arg not in ('?',):
                self._store(k3_base, k3_arg, notify=True)
            self.send_str(out)

    # K4-Companion uses these for macro expansion; keep simple pass-throughs.
    def expand_cmds(self, cmds):               return cmds
    def expand_server_cmds(self, cmds):        return cmds
    def expand_and_send_cmds(self, cmds):      self.send_cmds(self.expand_cmds(cmds))
    def server_cmds(self, cmds):               return cmds

    @staticmethod
    def split_cmd(cmd):
        base = cmd_base(cmd)
        return base, cmd[len(base):]

    # ---------- CAT: receive + dispatch ----------
    def _on_cat(self, reply):
        """A K3 CAT reply arrived on channel 03, e.g. 'FA00014250000;'."""
        reply = reply[:-1] if reply.endswith(';') else reply
        if not reply:
            return
        base = cmd_base(reply)
        value = reply[len(base):]
        self.receiving = True
        try:
            self._store(base, value, notify=True)
        finally:
            self.receiving = False

    def _store(self, base, value, notify):
        with self._lock:
            self._params[base] = value
            cbs = list(self._subs.get(base, ()))
        if notify:
            for cb in cbs:
                try:
                    cb(base + value)
                except Exception as e:
                    self.log(f'subscriber error for {base}: {e}')

    def k4_parameter(self, base):
        """Latest value for a command base (name kept for drop-in compatibility)."""
        return self._params.get(base, '')
    parameter = k4_parameter

    # ---------- CAT: subscriptions ----------
    def subscribe_response(self, cmd, callback, send=True):
        base = cmd_base(cmd)
        with self._lock:
            self._subs.setdefault(base, []).append(callback)
            have = base in self._params
        if have:                              # fire once with the current value
            callback(base + self._params[base])
        elif send:
            self.send_str(cmd)

    def subscribe_responses(self, cmds, callback, send=True):
        for c in cmds.split(';'):
            if c:
                self.subscribe_response(c + ';', callback, send=send)

    def unsubscribe_response(self, cmd, callback):
        base = cmd_base(cmd)
        with self._lock:
            if base in self._subs and callback in self._subs[base]:
                self._subs[base].remove(callback)

    def unsubscribe_responses(self, cmds, callback):
        for c in cmds.split(';'):
            if c:
                self.unsubscribe_response(c + ';', callback)

    def subscribe_connect(self, callback):
        self._connect_cbs.append(callback)

    def subscribe_received_initial_parameters(self, callback):
        self._initial_cbs.append(callback)

    INITIAL_QUERIES = ('FA;', 'FB;', 'MD;', 'MD$;', 'FW;', 'PC;', 'KS;', 'TM;', 'IF;')

    def request_initial_parameters(self):
        # The K3 is asleep for a few seconds after the link comes up and won't
        # answer CAT yet. Querying into that gap just queues duplicate requests
        # that all get answered at once when it wakes. Instead, wait for the K3
        # to announce itself -- it sends PS1;/ID017; spontaneously on wake -- and
        # only then query, retrying just the stragglers. Runs on a daemon thread.
        def poll():
            for _ in range(100):                         # wait up to ~10 s for wake
                if not self.connected:
                    return
                if self._params:                        # any spontaneous reply = awake
                    break
                time.sleep(0.1)
            for _ in range(5):                           # query once, retry stragglers
                if not self.connected:
                    return
                pending = [q for q in self.INITIAL_QUERIES if cmd_base(q) not in self._params]
                if not pending:
                    return
                for q in pending:
                    self.send_str(q)
                time.sleep(1.5)
        threading.Thread(target=poll, name='rrc-initial-params', daemon=True).start()
        for cb in self._initial_cbs:
            cb(self)

    # ---------- mode / tx state ----------
    def tx_mode(self):
        code = self._params.get('MD', '')
        if code.isdigit():
            return K3_MODES.get(int(code), '')
        return ''

    def tx_cw(self):
        return self.tx_mode() in ('CW', 'CW-R')

    def subscribe_tx_cw_changed(self, callback):
        self.subscribe_responses('MD;MD$;', callback)
        self._txcw_cbs.append(callback)

    def unsubscribe_tx_cw_changed(self, callback):
        self.unsubscribe_responses('MD;MD$;', callback)

    # ---------- audio ----------
    def send_audio_packet(self, audio_bytes, encode_mode=None, frame_size=FRAME):
        """Send one frame of mic audio (160 int16 LE) up the RTP stream."""
        if self.link:
            self.link.push_mic(audio_bytes)

    def set_ptt(self, on):
        if self.link:
            self.link.set_ptt(on)

    # ---------- keying ----------
    def key(self, down):
        """Real-time key edge from the paddle / MIDI / Vail / serial keyer ->
        RemoteRig channel-05 timed event. Local sidetone is handled by the Audio
        layer unless cw_selfsidetone is set (a Vail device making its own tone)."""
        if self.link:
            self.link.cw_key(down)

    def send_cw_text(self, text, wpm=None):
        """Type-ahead / macro CW via the K3's built-in keyer (KY)."""
        if self.link:
            self.link.send_cw_text(text, wpm=wpm)


# ---- INTEGRATION (edits to K4-Companion) -------------------------------------
# 1. Ship rrclink.py and rrc_backend.py alongside the app.
# 2. Add a radio "type" choice in the Server/connection settings: 'k4' or 'k3'.
# 3. Where the app creates its Server, create an RrcServer when type=='k3':
#        server = RrcServer(settings=Server.settings, name=name, log=vprint1)
#    RrcServer exposes the same methods the front end calls (see the surface
#    above), so widgets, the keyer, and macros bind to it unchanged.
# 4. Point Audio at server.on_rx_audio for playback and server.send_audio_packet
#    for the mic, at 8 kHz / 16-bit (RRC L16) instead of Opus. Sidetone stays as
#    the Audio class already does it; set server.cw_selfsidetone for a Vail unit
#    that generates its own tone so the app doesn't add a second one.
# 5. Route the Keyer's key-down/up to server.key(down) for real-time keying, and
#    the CW window's / macros' text to server.send_cw_text() for KY sending.
# 6. Disable K4-only features for a k3 server: panadapter windows, Opus settings,
#    the K4 menu system, and sub-receiver controls the K3 lacks. These are driven
#    by CAT commands with no CMD_MAP entry, so they already go quiet; hiding the
#    widgets is cosmetic polish for a later phase.


if __name__ == '__main__':
    # Self-test the dispatch/subscription and mode logic with a fake link.
    class FakeLink:
        def __init__(s): s.sent = []
        def send_cat(s, c): s.sent.append(c)
        def push_mic(s, b): pass
        def cw_key(s, d): s.sent.append(f'KEY{"DN" if d else "UP"}')
        def send_cw_text(s, t, wpm=None): s.sent.append(f'KY {t}')

    srv = RrcServer(name='K3')
    srv.link = FakeLink(); srv.connected = True

    got = []
    srv.subscribe_response('FA;', lambda r: got.append(r))   # not known yet -> sends query
    assert srv.link.sent[-1] == 'FA;', srv.link.sent
    srv._on_cat('FA00014250000;')                            # reply arrives
    assert got[-1] == 'FA00014250000', got
    assert srv.k4_parameter('FA') == '00014250000'

    srv._on_cat('MD3;')                                      # CW
    assert srv.tx_mode() == 'CW' and srv.tx_cw() is True
    srv._on_cat('MD2;')                                      # USB
    assert srv.tx_mode() == 'USB' and srv.tx_cw() is False

    srv.send_cmds('FA00007185000;')
    assert 'FA00007185000;' in srv.link.sent

    srv.key(True); srv.key(False)
    assert srv.link.sent[-2:] == ['KEYDN', 'KEYUP']
    srv.send_cw_text('TEST')
    assert srv.link.sent[-1] == 'KY TEST'

    print('rrc_backend self-test: OK')
