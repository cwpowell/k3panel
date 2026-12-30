#!/usr/bin/env python3
# k3panel - software control for an Elecraft K3 over RemoteRig
# Copyright (C) 2026 NK8O
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
rrclink.py - software replacement for the control-side RemoteRig RRC-1258 MkII
(program mode 14, "Elecraft K3 twin"), talking directly to the radio-side box.

Protocol (decoded from packet captures, 2026-11-29):
  45025/udp  SIP: INVITE -> 401 digest challenge -> INVITE w/ Proxy-Authorization
             -> 180/200 -> ACK. PTT = INFO "8VOn"/"8VOff" (application/radio).
             Keepalive "\\r\\n\\r\\n" every 30 s. BYE to hang up.
  45026/udp  RTP, PT 102 "L16MB/8000": 12-byte RTP header, 4-byte prefix
             00 00 a0 00, then 160 samples int16 little-endian (20 ms, 8 kHz mono).
             Control side sends 1 silent packet/s when idle, 50/s during PTT.
  45027/udp  1 channel byte + ASCII text ending in ';'
             00 K3 <-> K3/0 panel protocol   01 handshake   02 "Dummy;" keepalive
             03 radio->us K3 CAT replies     05 CW key events   06 us->radio K3 CAT

Use as a library (class RrcLink) or run directly for a terminal test client:
  python3 rrclink.py 203.0.113.10            # prompts for the SIP password
  RRC_PASSWORD=... python3 rrclink.py HOST --no-audio
  python3 rrclink.py --verify-digest           # check your password against the captures

Terminal commands once connected:
  FA;  MD;  BN05;  ...   any K3 CAT command, sent on channel 06 (replies are printed)
  !ptt                   toggle PTT (sends mic audio while on, unless --no-mic)
  !up N / !dn N          turn VFO A N steps   (!upb / !dnb for VFO B)
  !tap HEX / !hold HEX   K3 switch tap/hold by panel code, e.g. !tap 10 = XMIT
  !panel                 toggle printing of raw panel (channel 00) traffic
  !quit                  hang up and exit

Requires: python3, numpy, sounddevice (for audio). Licence: GPL-3.0-or-later.
"""

import argparse, getpass, hashlib, os, queue, random, select, socket, struct
import sys, threading, time

SIP_PORT, AUDIO_PORT, CMD_PORT = 45025, 45026, 45027
CH_PANEL, CH_HANDSHAKE, CH_KEEPALIVE, CH_CAT_IN, CH_CW, CH_CAT_OUT = 0, 1, 2, 3, 5, 6
RATE, FRAME = 8000, 160                       # 8 kHz, 20 ms frames
AUDIO_PREFIX = b'\x00\x00\xa0\x00'
SSRC = 0x12345678


# ---- G.711 A-law companding (for the PCMAMB codec) -------------------------
def _alaw_decode_table():
    tab = []
    for a in range(256):
        av = a ^ 0x55
        t = (av & 0x0f) << 4
        seg = (av & 0x70) >> 4
        if seg == 0:
            t += 8
        elif seg == 1:
            t += 0x108
        else:
            t = (t + 0x108) << (seg - 1)
        tab.append(t if (av & 0x80) else -t)
    return tab

_ALAW_DEC = _alaw_decode_table()                 # 256 -> int16
# encode by nearest decoded value (optimal quantization), via a sorted table
_ALAW_SORTED = sorted((v, c) for c, v in enumerate(_ALAW_DEC))
_ALAW_VALS = [v for v, _ in _ALAW_SORTED]
_ALAW_CODES = [c for _, c in _ALAW_SORTED]


def alaw_decode(payload):
    """A-law bytes -> int16 little-endian PCM bytes."""
    return struct.pack('<%dh' % len(payload), *(_ALAW_DEC[b] for b in payload))


def alaw_encode(pcm16le):
    """int16 little-endian PCM bytes -> A-law bytes."""
    import bisect
    out = bytearray()
    for (s,) in struct.iter_unpack('<h', pcm16le):
        i = bisect.bisect_left(_ALAW_VALS, s)
        if i <= 0:
            out.append(_ALAW_CODES[0])
        elif i >= len(_ALAW_VALS):
            out.append(_ALAW_CODES[-1])
        else:
            out.append(_ALAW_CODES[i] if abs(_ALAW_VALS[i] - s) < abs(_ALAW_VALS[i - 1] - s)
                       else _ALAW_CODES[i - 1])
    return bytes(out)


# Audio codecs the RemoteRig box can be set to. Each entry:
#   payload type, RTP prefix bytes, encode(pcm16le)->payload, decode(payload)->pcm16le
# The 4-byte RTP payload prefix is 00 00 <nsamples-u16-LE>: the 8 kHz formats
# send 160 samples/packet (00 00 a0 00) and the 12 kHz A-law format sends 96
# (00 00 60 00), confirmed from a live capture (pt=103, head "00 00 60 00 d5 55").
# 0xD5/0x55 are A-law +0/-0, so pt=103 is A-law companded at a 12 kHz clock.
# On RX we only need the prefix length (4) to strip it; on TX _send_rtp builds
# the prefix from the actual sample count. 'rate' is the codec's native sample
# rate; audio is resampled to/from the internal 8 kHz pipeline as needed.
CODECS = {
    'L16':      {'pt': 102, 'rate': 8000,  'enc': (lambda p: p), 'dec': (lambda p: p)},
    'ALAW':     {'pt': 100, 'rate': 8000,  'enc': alaw_encode,   'dec': alaw_decode},
    'ALAW12':   {'pt': 103, 'rate': 12000, 'enc': alaw_encode,   'dec': alaw_decode},
}
PREFIX_LEN = 4                                 # 00 00 + uint16-LE sample count


def _resample_i16le(pcm_bytes, src_rate, dst_rate):
    """Linear-resample a buffer of int16 LE PCM from src_rate to dst_rate.
    Returns int16 LE bytes. A no-op when the rates match."""
    if src_rate == dst_rate or not pcm_bytes:
        return pcm_bytes
    import numpy as np
    x = np.frombuffer(pcm_bytes, dtype='<i2')
    if len(x) < 2:
        return pcm_bytes
    n_out = max(1, int(round(len(x) * dst_rate / src_rate)))
    xs = np.linspace(0, len(x) - 1, n_out)
    return np.interp(xs, np.arange(len(x)), x).astype('<i2').tobytes()
REALM, USERNAME = 'microbit', '1258'
RRC_SALT = 'x5atd'          # fixed salt prepended to the SIP password before hashing


def digest_response(password, nonce, uri, method='INVITE', user=USERNAME, realm=REALM):
    # RemoteRig's digest is plain RFC 2617 (HTTP Digest, MD5):
    #     HA1      = MD5(user ":" realm ":" password)
    #     HA2      = MD5(method ":" uri)
    #     response = MD5(HA1 ":" nonce ":" HA2)
    # The ONLY twist is that the firmware uses the configured SIP password with a
    # fixed "x5atd" prefix glued on, so a client must salt the password the same
    # way. This matches the original author's box-side verifier
    # (sipMsgAuthorizeResponse), which is textbook RFC 2617 and is simply handed
    # pwd = "x5atd" + <configured password>. The salt was recovered from the
    # RRC-Micro client (Microbit.Main.ReInitSip) and verified against six captured
    # logins (real password + test passwords a / b / blank); the author's
    # reference code later confirmed the algorithm is otherwise standard.
    md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
    ha1 = md5(f'{user}:{realm}:{RRC_SALT}{password}')
    ha2 = md5(f'{method}:{uri}')
    return md5(f'{ha1}:{nonce}:{ha2}')


def local_ip_toward(host):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, SIP_PORT))
        return s.getsockname()[0]
    finally:
        s.close()


def parse_sip(data):
    text = data.decode('latin1')
    head, _, body = text.partition('\r\n\r\n')
    lines = head.split('\r\n')
    hdrs = {}
    for l in lines[1:]:
        k, _, v = l.partition(':')
        hdrs[k.strip().lower()] = v.strip()
    return lines[0], hdrs, body


class RrcLink:
    """One connection to a radio-side RRC-1258. Callbacks run on the network thread."""

    def __init__(self, host, password, mode=14, ua_id='001efd018ad2', bind_ip='0.0.0.0',
                 ports=(SIP_PORT, AUDIO_PORT, CMD_PORT), log=print):
        self.host, self.password, self.mode, self.ua_id = host, password, mode, ua_id
        # Resolve the host to a numeric IP once, here at connect time, so that
        # no later sendto() ever blocks on DNS. Over a hostname / Tailscale
        # name, per-send getaddrinfo can stall the GUI thread during a
        # multi-chunk CW macro burst (each KY chunk is its own sendto) -- the
        # classic 'macro button greys out and hangs, sends nothing' symptom.
        try:
            self.host = socket.gethostbyname(self.host)
        except OSError:
            pass  # unresolvable now; fall back to per-call resolution as before
        self.rport = ports                          # remote ports (same numbers locally)
        self.log = log
        self.local_ip = local_ip_toward(host)
        self.socks = []
        for idx, p in enumerate(ports):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # Give the audio (RTP) socket a big receive buffer so a burst of
            # packets -- after an ATU tune, or while a CAT client floods the
            # command channel -- has somewhere to sit instead of overflowing and
            # dropping audio. The command socket gets a moderate bump too.
            want = (1 << 20) if idx == 1 else (1 << 18)     # 1 MiB RTP, 256 KiB others
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, want)
            except OSError:
                pass
            s.bind((bind_ip, p))
            s.setblocking(False)                            # drain-all in _loop relies on this
            self.socks.append(s)
        self.sip_sock, self.rtp_sock, self.cmd_sock = self.socks

        self.call_id = f'{random.randint(10**7, 10**8 - 1)}@{self.local_ip}'
        self.from_tag = f'{random.getrandbits(32):08x}'
        self.to_tag = None
        self.cseq = random.randint(1, 50)
        self.state = 'idle'                         # idle, inviting, connected, closed
        self.pending = {}                           # cseq -> (data, deadline, tries, method)
        self.invite_branch = None
        self.ptt = False
        self.lock = threading.Lock()

        # callbacks
        self.on_cat = lambda cmd: None              # K3 CAT reply text, e.g. "FA00014025000;"
        self.on_panel = lambda msg: None            # raw channel-00 text from the K3
        self.on_rx_audio = lambda seq, pcm: None    # pcm: bytes, 160 x int16 LE
        self.on_rx_tap = None                       # (seq, pcm, rate): a second listener (TCI)
        self.tx_external = False                    # transmit audio comes from push_mic(), not the mic
        self.on_state = lambda state, info='': None
        self.on_tx_meter = lambda bars, kind: None  # kind: 'T' (transmit) or 'R' (receive)

        # Per-channel receive buffers. The K3's CAT reply stream (channel 03) is
        # chopped into UDP datagrams at arbitrary byte boundaries, so a single
        # ';'-terminated message can straddle two packets. During transmit the
        # BG/SW/TM replies come fast and are the ones that land on a boundary and
        # get mangled by per-packet splitting (the sparse RX SM/TQ survive). We
        # accumulate each channel's bytes and only emit complete, ';'-terminated
        # messages, carrying any partial tail into the next datagram.
        self._rx_cat = ''                           # channel-03 (K3 -> us) text

        # TX metering: poll the K3 bar-graph (BG;) while transmitting
        self.force_meter = False                    # keep polling even when PTT is off (e.g. TUNE)
        self._next_meter = 0.0
        self.tx_tune = False                        # TUNE test carrier active
        self._tune_deadline = 0.0                   # auto-stop time for TUNE
        self.mic_level = 0                          # 0-100 peak of captured mic audio
        self.mic_gain = 1.0                         # software gain applied to mic audio
        self.ptt_cat = True                         # also key the K3 via CAT TX;/RX; on PTT

        # RTP out
        self.tx_seq = random.randint(0, 0xffff)
        self.tx_ts = 0
        self.mic_queue = queue.Queue(maxsize=50)    # 320-byte frames from the mic
        self._tx_pushed = 0      # TX diag: mic frames captured from the sound card
        self._tx_mic = 0         # TX diag: real-audio frames sent this window
        self._tx_sil = 0         # TX diag: silence frames sent this window (starvation)
        self._tx_incb = 0        # TX diag: input callbacks seen this window
        self._tx_log_t = 0.0
        self.cw_seq = 0
        self.t0 = time.monotonic()
        # Keying edges are timestamped on the perf_counter clock, so a software
        # keyer can stamp each edge with its INTENDED time (the element grid)
        # rather than the time Python happened to send the packet. The box
        # reproduces the spacing from the stamps, so scheduler jitter on the send
        # side never reaches the air.
        self.t0_perf = time.perf_counter()
        self.cw_wpm = 20     # keyer speed used in the channel-05 keying fields
        self.cw_key_delay_ms = 100   # radio-end keying jitter-buffer depth (see cw_key)
        # Keep-alive for a HELD key (straight key / tuning): the box releases a
        # continuous key-down after ~2 s if it gets no further edges, so while the
        # key is held we re-assert the down-edge periodically (see _loop).
        self._cw_is_down = False
        self._cw_down_start = 0.0
        self._cw_last_tx = 0.0
        self._cw_hold_max = 30.0     # safety: stop refreshing a key held this long
        # Flush for a trailing key-UP: the box reproduces an edge's length from the
        # arrival of the NEXT edge, so a lone final up leaves the last key-down hanging
        # until the ~2 s stuck-key timeout (an "elongated last element" on ANY keyer).
        # After an up we send a couple of trailing ups to commit it; a down cancels them.
        self._cw_flush_n = 0
        self._cw_flush_at = 0.0
        self.codec = 'L16'   # audio codec to match the RRC box (see CODECS)
        self._rtp_logged = 0 # how many mismatched RTP formats we've warned about
        self._rx_confirmed = False   # logged the first good audio packet yet?
        self.running = False

    # ---------- SIP ----------
    def _ua(self):
        return f'RRC1258-{self.ua_id} Mode={self.mode}'

    def _uri(self):
        return f'sip:{self.host}'

    def _branch(self):
        return f'z9hG4bK-{random.getrandbits(32):08x}'

    def _request(self, method, cseq, branch, extra=(), ctype=None, body='', contact=True):
        to = f'<{self._uri()}>' + (f';tag={self.to_tag}' if self.to_tag else '')
        h = [f'{method} {self._uri()} SIP/2.0',
             f'Via: SIP/2.0/UDP {self.local_ip}:{self.rport[0]};branch={branch}',
             f'From: "{USERNAME}"<sip:{self.local_ip}>;tag={self.from_tag}',
             f'To: {to}',
             f'Call-ID: {self.call_id}',
             f'CSeq: {cseq} {method}']
        if contact:
            h.append(f'Contact: <sip:{self.local_ip}>')
        h += ['Max-Forwards: 60', f'User-Agent: {self._ua()}', *extra]
        if ctype:
            h.append(f'Content-Type: {ctype}')
        h.append(f'Content-Length: {len(body)}')
        return ('\r\n'.join(h) + '\r\n\r\n' + body).encode('latin1')

    def _sdp(self):
        ip = self.local_ip
        return (f'v=0\r\no=- 0 0 IN IP4 {ip}\r\ns=Microbit 1258\r\nc=IN IP4 {ip}\r\nt=0 0\r\n'
                f'm=audio {self.rport[1]} RTP/AVP 8\r\nm=data {self.rport[2]} UDP\r\n'
                'a=rtpmap:100 PCMAMB/8000\na=rtpmap:101 L12MB/8000\na=rtpmap:102 L16MB/8000\n'
                'a=rtpmap:103 PCMAMB/12000\n')

    def _sip_send(self, data):
        self.sip_sock.sendto(data, (self.host, self.rport[0]))

    def _send_tracked(self, method, data, cseq, interval=0.5, tries=6):
        self.pending[cseq] = [data, time.monotonic() + interval, tries, method, interval]
        self._sip_send(data)

    def _invite(self, auth=None):
        self.cseq += 1
        self.invite_branch = self._branch()
        extra = [f'Proxy-Authorization: {auth}'] if auth else []
        data = self._request('INVITE', self.cseq, self.invite_branch, extra,
                             'application/sdp', self._sdp())
        self._send_tracked('INVITE', data, self.cseq, interval=2.0, tries=4)

    def _ack(self, cseq):
        self._sip_send(self._request('ACK', cseq, self.invite_branch, contact=False))

    def _info(self, body):
        self.cseq += 1
        # a newer PTT state supersedes any unacknowledged older one
        for k in [k for k, v in self.pending.items() if v[3] == 'INFO']:
            del self.pending[k]
        data = self._request('INFO', self.cseq, self._branch(), ctype='application/radio', body=body)
        self._send_tracked('INFO', data, self.cseq)

    def _reply_ok(self, hdrs):
        r = ['SIP/2.0 200 OK'] + [f'{k}: {hdrs[k.lower()]}' for k in
                                   ('Via', 'From', 'To', 'Call-ID', 'CSeq') if k.lower() in hdrs]
        r += [f'User-Agent: {self._ua()}', 'Content-Length: 0']
        self._sip_send(('\r\n'.join(r) + '\r\n\r\n').encode('latin1'))

    def _handle_sip(self, data):
        if data.strip() == b'':
            return                                   # keepalive
        first, hdrs, body = parse_sip(data)
        if not first.startswith('SIP/2.0'):          # a request from the radio side
            method = first.split()[0]
            self._reply_ok(hdrs)
            if method == 'BYE':
                self.log('Radio side hung up')
                self._set_state('closed', 'remote BYE')
                self.running = False
            return
        code = int(first.split()[1])
        cseq_num, _, cseq_method = hdrs.get('cseq', '0 ?').partition(' ')
        cseq_num = int(cseq_num)
        if code >= 200:
            self.pending.pop(cseq_num, None)
        elif cseq_num in self.pending:               # provisional: stop retransmitting
            self.pending[cseq_num][1] = time.monotonic() + 10
        if cseq_method != 'INVITE':
            return
        if code == 401 or code == 407:
            if 'tag=' in hdrs.get('to', ''):
                self.to_tag = hdrs['to'].split('tag=')[1].split(';')[0]
            self._ack(cseq_num)
            self.to_tag = None
            ch = hdrs.get('www-authenticate') or hdrs.get('proxy-authenticate', '')
            nonce = ch.split('nonce="')[1].split('"')[0]
            if getattr(self, '_auth_tried', False):
                self._set_state('closed', 'password rejected')
                self.running = False
                return
            self._auth_tried = True
            resp = digest_response(self.password, nonce, self._uri())
            auth = (f'Digest algorithm=MD5, realm="{REALM}", nonce="{nonce}", username="{USERNAME}", '
                    f'uri="{self._uri()}", response="{resp}"')
            self._invite(auth)
        elif code == 180:
            self.log('Ringing')
        elif code == 200 and self.state == 'connected':
            self._ack(cseq_num)                      # our ACK was lost; the 200 OK repeats
        elif code == 200:
            to = hdrs.get('to', '')
            if 'tag=' in to:                         # tolerate a 200 OK with no to-tag
                self.to_tag = to.split('tag=')[1].split(';')[0]
            self._ack(cseq_num)
            self.cmd_send(CH_HANDSHAKE, b'\xff\xff\x04')
            self._info('8VOff')
            self._set_state('connected')
        elif code >= 300:
            self.log(f'Call refused: {first}')
            self._set_state('closed', first)
            self.running = False

    def _set_state(self, s, info=''):
        self.state = s
        self.on_state(s, info)

    # ---------- command channel ----------
    def cmd_send(self, channel, payload):
        if isinstance(payload, str):
            payload = payload.encode('latin1')
        self.cmd_sock.sendto(bytes([channel]) + payload, (self.host, self.rport[2]))

    def send_cat(self, cmds):
        """Send K3 CAT text, e.g. 'FA;' or 'FA00014025000;'."""
        for c in cmds.split(';'):
            if c.strip():
                self.cmd_send(CH_CAT_OUT, c.strip() + ';')

    def panel(self, text):
        self.cmd_send(CH_PANEL, text)

    def tap(self, code):  self.panel(f'JT{code:02X};')
    def hold(self, code): self.panel(f'JH{code:02X};')

    # K3 mode codes for the MD command
    MODES = {'LSB': 1, 'USB': 2, 'CW': 3, 'FM': 4, 'AM': 5, 'DATA': 6, 'CW-REV': 7, 'DATA-REV': 9}

    def set_mode(self, name):
        """Set operating mode by name (LSB, USB, CW, FM, AM, DATA, CW-REV, DATA-REV)."""
        code = self.MODES.get(name.upper())
        if code is None:
            raise ValueError(f'unknown mode {name!r}; one of {", ".join(self.MODES)}')
        self.send_cat(f'MD{code};')

    def set_freq(self, hz):
        """Set VFO A to an absolute frequency in Hz (K3 FA command, 11 digits)."""
        self.send_cat(f'FA{int(hz):011d};')

    def set_power(self, watts):
        """Set requested output power in whole watts (K3 PC command, PCnnn;)."""
        self.send_cat(f'PC{max(0, min(110, int(watts))):03d};')

    TX_METERS = {'SWR': 0, 'ALC': 1, 'PWR': 2}

    def set_tx_meter(self, mode):
        """Select what the TX bar-graph shows: PWR, ALC, or SWR (K3 TM command)."""
        code = self.TX_METERS.get(mode.upper())
        if code is None:
            raise ValueError(f'tx meter must be one of {", ".join(self.TX_METERS)}')
        self.send_cat(f'TM{code};')

    def set_cw_speed(self, wpm):
        """Set the K3 keyer speed in WPM (KS command, 008-099)."""
        self.send_cat(f'KS{max(8, min(99, int(wpm))):03d};')

    def send_cw_text(self, text, wpm=None):
        """Send text as CW through the K3's built-in keyer (KY command). The K3
        buffers ~24 characters; longer text is sent in chunks paced to the speed.
        Ensures CW mode first. The pacing runs in a background thread so the GUI
        is never blocked (a long message would otherwise freeze the caller)."""
        if wpm:
            self.set_cw_speed(wpm)
        self.set_mode('CW')
        text = text.upper()
        speed = wpm or 20

        def worker():
            for i in range(0, len(text), 20):
                chunk = text[i:i + 20]
                self.send_cat('KY ' + chunk + ';')  # first char after KY is a required space
                if i + 20 < len(text):              # pace to roughly the sending time
                    time.sleep(len(chunk) * 6.0 * 1.2 / speed)
        threading.Thread(target=worker, daemon=True).start()

    def set_ssb(self, hz=None):
        """Move to SSB: set VFO A (if hz given) and choose the usual sideband
        for the band -- LSB below 10 MHz, USB at/above 10 MHz."""
        if hz is not None:
            self.set_freq(hz)
        self.set_mode('LSB' if (hz or 0) < 10_000_000 else 'USB')

    def tune(self, max_seconds=20):
        """Toggle the K3 TUNE test carrier. START = hold XMIT (0x10); the K3 keys a
        reduced-power carrier. STOP uses a tap of XMIT plus a CAT RX; command, which
        is the reliable way to cancel TUNE (a second hold does NOT stop it). The
        carrier also auto-stops after max_seconds as a safety for remote operation."""
        if self.tx_tune:
            self.stop_tx()
        else:
            self.tx_tune = True
            self.force_meter = True
            self._tune_deadline = time.monotonic() + max_seconds
            self.hold(0x10)

    def stop_tx(self):
        """Force the radio back to receive: cancel TUNE (tap XMIT) and send CAT RX;.
        Clears PTT and the meter poll. Safe to call anytime."""
        if self.tx_tune:
            self.tap(0x10)                   # tapping XMIT cancels TUNE
            self.tx_tune = False
        self.send_cat('RX;')                 # belt-and-suspenders: leave transmit
        if self.ptt:
            self.set_ptt(False)
        self.force_meter = False
        self._tune_deadline = 0.0

    def knob(self, steps, knob=''):
        """Turn a K3 encoder. knob: '' VFO A, 'B' VFO B, 'S' shift, 'W' width,
        'K' keyer/mic, 'P' power/monitor/comp. Positive = clockwise."""
        letter = 'Z' if steps > 0 else 'Y'
        n = abs(steps)
        while n > 0:
            k = min(n, 9)
            self.panel(f'{letter}{knob}{"" if k == 1 else k};')
            n -= k

    def cw_key(self, down, at=None):
        """Send one CW keying edge on channel 05, in the EXACT 18-byte wire format a
        real RRC control box sends (decoded from captures of a hardware control RRC
        at Key-delay 15/30/100):

            [0x05][uint32 LE ms][key 1=down/0=up][key_delay ms][dit ms][seq u16 LE][8x 0x00]

        * ms      -- edge timestamp, stamped at ACTUAL send time (the box keys from
                     real arrival cadence; the dMs between edges tracks wall-clock).
        * key_delay-- THE radio-end keying jitter buffer, in ms, sent literally. This
                     is the byte that was wrong: the regression at 4ef6526 put `wpm`
                     here, so the buffer depth was tied to speed instead of being the
                     operator's Key-delay. A real control RRC sends the configured
                     Key-delay here (15/30/100 -> 0x0f/0x1e/0x64). Too small a value
                     garbles CW on any network jitter; this is now configurable
                     (cw_key_delay_ms) exactly like the hardware box's Key-delay.
        * dit     -- element length in ms (1200/wpm, PARIS), the speed hint.
        * seq     -- 16-bit incrementing counter; then 8 zero pad bytes.

        `at` is accepted for API compatibility (the LOCAL sidetone uses it for even
        monitor timing) but is NOT used for the wire timestamp.
        """
        self._tx_cw_edge(down)
        # Flush bookkeeping (see _cw_flush_n in __init__ and _loop): a real key-UP
        # arms a couple of trailing ups so the final element of a message can't hang;
        # a key-DOWN cancels any pending flush. The trailing ups are sent via
        # _tx_cw_edge() directly, so they don't re-arm this and can't recurse.
        if down:
            self._cw_flush_n = 0
        else:
            self._cw_flush_n = 2
            self._cw_flush_at = time.monotonic() + 0.08

    def _tx_cw_edge(self, down):
        """Send one raw channel-05 keying edge in the 18-byte RRC wire format, with no
        flush bookkeeping (so the flush can call it without re-arming itself)."""
        self.cw_seq = (self.cw_seq + 1) & 0xffff
        ms = int((time.perf_counter() - self.t0_perf) * 1000) & 0xffffffff
        wpm = max(5, min(99, int(self.cw_wpm)))
        dit = max(1, min(255, 1200 // wpm))
        kd = max(0, min(255, int(self.cw_key_delay_ms)))
        payload = struct.pack('<IBBBH', ms, 1 if down else 0, kd, dit, self.cw_seq) + b'\x00' * 8
        self.cmd_send(CH_CW, payload)
        mono = time.monotonic()
        if down and not self._cw_is_down:
            self._cw_down_start = mono            # start of a (possibly held) key-down
        self._cw_is_down = bool(down)
        self._cw_last_tx = mono

    def set_cw_key_delay(self, ms):
        """Set the radio-end keying jitter-buffer depth (ms) sent in every keying
        packet -- the software equivalent of the control RRC's 'Key delay'."""
        self.cw_key_delay_ms = max(0, min(255, int(ms)))

    def _handle_cmd(self, data):
        if not data:
            return
        ch, body = data[0], data[1:]
        if ch == CH_CAT_IN:
            # Accumulate, then split on ';' keeping the (possibly empty) tail.
            self._rx_cat += body.decode('latin1')
            parts = self._rx_cat.split(';')
            self._rx_cat = parts.pop()               # incomplete remainder, if any
            for c in parts:
                if not c:
                    continue
                # BGnnx; bar-graph reply -> route to the TX meter callback AND to
                # on_cat (the panel parses BG itself for its power/ALC meters).
                if c.startswith('BG') and len(c) >= 4 and c[2:4].isdigit():
                    try:
                        self.on_tx_meter(int(c[2:4]), c[4] if len(c) > 4 else '?')
                    except Exception:
                        pass
                self.on_cat(c + ';')
        elif ch == CH_PANEL:
            self.on_panel(body.decode('latin1'))

    # ---------- audio ----------
    def set_ptt(self, on):
        if on == self.ptt or self.state != 'connected':
            return
        self.ptt = on
        if on:
            self._info('8VOn')               # route mic audio at the radio box
            if self.ptt_cat:
                self.send_cat('TX;')         # key the K3 directly over CAT
        else:
            if self.ptt_cat:
                self.send_cat('RX;')         # unkey the K3
            self._info('8VOff')
            while not self.mic_queue.empty():
                self.mic_queue.get_nowait()

    def push_mic(self, pcm320):
        """Queue one 20 ms frame (160 int16 LE) of mic audio for transmission."""
        self._tx_pushed += 1
        try:
            self.mic_queue.put_nowait(pcm320)
        except queue.Full:
            pass

    def _send_rtp(self, pcm):
        # pcm is int16 LE at 8 kHz; resample to the codec's rate, encode, and frame
        # it. The 4-byte prefix is 00 00 + uint16-LE sample count (see CODECS note).
        c = CODECS.get(self.codec, CODECS['L16'])
        pcm = _resample_i16le(pcm, RATE, c['rate'])
        nsamp = len(pcm) // 2
        payload = c['enc'](pcm)
        prefix = b'\x00\x00' + struct.pack('<H', nsamp)
        hdr = struct.pack('>BBHII', 0x80, c['pt'], self.tx_seq & 0xffff,
                          self.tx_ts & 0xffffffff, SSRC)
        self.rtp_sock.sendto(hdr + prefix + payload, (self.host, self.rport[1]))
        self.tx_ts += nsamp

    def set_codec(self, name):
        if name in CODECS:
            self.codec = name

    def rx_rate(self):
        """Native sample rate of the selected codec (Hz)."""
        return CODECS.get(self.codec, CODECS['L16'])['rate']

    def flush_rx_audio(self):
        """Discard any RTP datagrams queued in the kernel buffer, so an audio
        resync restarts from live packets instead of a backed-up burst."""
        try:
            while True:
                self.rtp_sock.recvfrom(4096)
        except (BlockingIOError, InterruptedError, OSError):
            pass

    def _handle_rtp(self, data):
        if len(data) < 12:
            return
        pt = data[1] & 0x7f
        body = data[12:]
        c = CODECS.get(self.codec, CODECS['L16'])
        if pt != c['pt']:
            # The box is sending a payload type that doesn't match the selected
            # codec: warn once (throttled) with the raw format so the user can
            # correct the codec setting (or so an unknown format can be captured).
            if self._rtp_logged < 3:
                self._rtp_logged += 1
                self.log(f'Audio codec mismatch: box is sending pt={pt} '
                         f'(len={len(body)} head={body[:8].hex(" ")}), app set to '
                         f'{self.codec} (pt={c["pt"]}). Check the Audio codec setting.')
            return                                   # not the codec we're set to
        if not self._rx_confirmed:
            self._rx_confirmed = True
            nsamp = struct.unpack('<H', body[2:4])[0] if len(body) >= 4 else 0
            self.log(f'Audio RX: {self.codec} (pt={pt}, {c["rate"]} Hz, {nsamp} samples/pkt)')
        seq = struct.unpack('>H', data[2:4])[0]
        pcm = c['dec'](body[PREFIX_LEN:])            # strip prefix, decode to int16 LE
        # Deliver at the codec's native rate; the player resamples once, cleanly,
        # straight to the sound-card rate (upsampling, so no aliasing).
        self.on_rx_audio(seq, pcm)
        if self.on_rx_tap is not None:
            self.on_rx_tap(seq, pcm, c['rate'])

    # ---------- main loop ----------
    def start(self):
        self.running = True
        self._set_state('inviting')
        self._invite()
        self.thread = threading.Thread(target=self._loop, name='rrclink', daemon=True)
        self.thread.start()
        # RX audio runs on its OWN thread so CAT/SIP processing (meter polls etc.)
        # can never stall the monitor audio -- that coupling was heard as ticks/hash
        # whenever a meter reply landed. This thread does nothing but receive RTP and
        # feed the player, and it never takes self.lock (the control loop's lock).
        self.audio_thread = threading.Thread(target=self._audio_rx_loop,
                                             name='rrclink-audio', daemon=True)
        self.audio_thread.start()

    def _audio_rx_loop(self):
        sock = self.rtp_sock
        while self.running:
            try:
                r, _, _ = select.select([sock], [], [], 0.1)
                if not r:
                    continue
                while True:                              # drain the whole burst
                    try:
                        data, _ = sock.recvfrom(4096)
                    except (BlockingIOError, InterruptedError):
                        break
                    except OSError:
                        break
                    try:
                        self._handle_rtp(data)           # NB: no self.lock -- see start()
                    except Exception as e:
                        self.log(f'audio rx error (ignored): {e!r}')
            except Exception as e:
                self.log(f'audio rx loop error (ignored): {e!r}')
                time.sleep(0.05)

    def _loop(self):
        next_frame = time.monotonic()
        next_keepalive = time.monotonic() + 30
        next_ps = time.monotonic() + 10
        frames = 0
        silence = b'\x00' * (FRAME * 2)
        while self.running:
            # One bad/unexpected packet must NEVER kill this thread: if it did,
            # audio AND CAT would both stop dead and only a disconnect/reconnect
            # would bring them back. So the whole iteration is guarded -- any
            # exception is logged and the loop carries on.
            try:
                now = time.monotonic()
                # RTP (audio) is handled on its own thread (_audio_rx_loop); this
                # control loop watches only SIP + CMD, so CAT replies and SIP never
                # share a thread with the monitor audio.
                r, _, _ = select.select([self.sip_sock, self.cmd_sock], [], [],
                                        max(0, min(next_frame - now, 0.02)))
                for s in r:
                    # Drain EVERY datagram queued on this socket, not just one, so
                    # a burst (post-tune RTP, or a CAT client flooding the command
                    # channel) can't back up in the kernel buffer and get dropped.
                    # Sockets are non-blocking.
                    while True:
                        try:
                            data, addr = s.recvfrom(4096)
                        except (BlockingIOError, InterruptedError):
                            break
                        except OSError:
                            break
                        with self.lock:
                            try:
                                if s is self.sip_sock:   self._handle_sip(data)
                                elif s is self.rtp_sock: self._handle_rtp(data)
                                else:                    self._handle_cmd(data)
                            except Exception as e:
                                self.log(f'packet handler error (ignored): {e!r}')
                now = time.monotonic()
                with self.lock:
                    for k, v in list(self.pending.items()):      # SIP retransmissions
                        if now >= v[1]:
                            if v[2] <= 0:
                                del self.pending[k]
                                if v[3] == 'INVITE' and self.state != 'connected':
                                    self._set_state('closed', 'no answer from radio side')
                                    self.running = False
                            else:
                                self._sip_send(v[0]); v[2] -= 1; v[1] = now + v[4]
                    if self.state != 'connected':
                        next_frame = now + 0.02
                        continue
                    while now >= next_frame:                      # 20 ms audio clock
                        next_frame += 0.02
                        frames += 1
                        self.tx_seq += 1
                        if self.ptt:
                            try:
                                pcm = self.mic_queue.get_nowait()
                                self._tx_mic += 1
                            except queue.Empty:
                                pcm = silence
                                self._tx_sil += 1
                            self._send_rtp(pcm)
                        elif frames % 50 == 0:
                            self._send_rtp(silence)
                    # TX audio diagnostic: once/second while keyed, report whether
                    # we're capturing from the sound card and sending real audio or
                    # starving (silence). Lets us localize a power/ALC collapse.
                    if self.ptt and now >= self._tx_log_t:
                        if self._tx_log_t:
                            self.log(f'TX audio: incb={self._tx_incb}/s captured={self._tx_pushed}/s '
                                     f'sent_mic={self._tx_mic}/s silence={self._tx_sil}/s '
                                     f'qlen={self.mic_queue.qsize()}')
                        self._tx_log_t = now + 1.0
                        self._tx_incb = self._tx_pushed = self._tx_mic = self._tx_sil = 0
                    # Keep a HELD key down: re-assert the down-edge ~every 0.8 s so
                    # the box's ~2 s stuck-key timeout can't drop it mid-hold (needed
                    # for straight-key tuning). Normal keying sends edges far more
                    # often than this, so it only ever fires on a real hold; a safety
                    # cap stops refreshing after _cw_hold_max so a truly stuck key
                    # still releases.
                    if (self._cw_is_down
                            and (now - self._cw_down_start) < self._cw_hold_max
                            and (now - self._cw_last_tx) >= 0.8):
                        self.cw_key(True)
                    # Commit a trailing key-up: send the armed trailing ups once the key
                    # has been up briefly, so the last element releases now instead of
                    # hanging to the box's timeout. A new key-down clears _cw_flush_n.
                    elif (self._cw_flush_n > 0 and not self._cw_is_down
                            and now >= self._cw_flush_at):
                        self._tx_cw_edge(False)
                        self._cw_flush_n -= 1
                        self._cw_flush_at = now + 0.08
                    if now >= next_keepalive:
                        next_keepalive = now + 30
                        self._sip_send(b'\r\n\r\n')
                        self.cmd_send(CH_KEEPALIVE, 'Dummy;')
                    if now >= next_ps:
                        next_ps = now + 10
                        self.panel('PS1;')
                    if self.tx_tune and self._tune_deadline and now >= self._tune_deadline:
                        self.log('TUNE auto-stop (timeout)')
                        self.stop_tx()
                    if (self.ptt or self.force_meter) and now >= self._next_meter:
                        self._next_meter = now + 0.25        # poll TX bar-graph 4x/sec
                        self.cmd_send(CH_CAT_OUT, 'BG;')
            except Exception as e:
                try:
                    self.log(f'link loop error (continuing): {e!r}')
                except Exception:
                    pass
                time.sleep(0.01)

    def close(self):
        if self.state == 'connected':
            with self.lock:
                if self.tx_tune:
                    self.tap(0x10)           # cancel TUNE before leaving
                    self.tx_tune = False
                self.send_cat('RX;')         # ensure the radio is in receive
                self.set_ptt(False)
                self.cseq += 1
                self._send_tracked('BYE', self._request('BYE', self.cseq, self._branch(), contact=False),
                                   self.cseq)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and self.cseq in self.pending:
                time.sleep(0.05)
        self.running = False
        self._set_state('closed', 'hung up')
        time.sleep(0.1)
        for s in self.socks:
            s.close()


# ---------------- spectral-subtraction noise reduction ----------------
class SpectralNR:
    """Streaming spectral-subtraction noise reduction for the 8 kHz RX audio.

    Overlap-add STFT with a sqrt-Hann window at 50% overlap (COLA-exact, so
    pass-through is transparent). process() takes an int16 block and returns an
    int16 block of the same length, with ~16 ms of added latency.

    Noise is estimated by calibration: start_calibration() while parked on a
    signal-free frequency, let a second or so of audio flow, then
    finish_calibration() to average the captured magnitude spectra into the
    noise estimate. Subtraction is magnitude-domain with an over-subtraction
    factor (strength) and a spectral floor to limit musical noise.
    """

    def __init__(self, np, rate=RATE, n=256):
        self.np = np
        self.n = n
        self.hop = n // 2
        w = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)   # periodic Hann
        self.win = np.sqrt(w).astype(np.float32)
        self.ibuf = np.zeros(0, dtype=np.float32)
        self.ola = np.zeros(n, dtype=np.float32)
        self.ready = np.zeros(0, dtype=np.float32)
        self.noise_mag = np.zeros(n // 2 + 1, dtype=np.float32)
        self.enabled = False
        self.alpha = 2.0            # over-subtraction factor (strength)
        self.beta = 0.08           # spectral floor, as a fraction of the input
        self.calibrated = False
        self._cal = False
        self._cal_sum = None
        self._cal_count = 0

    def set_enabled(self, on):
        self.enabled = bool(on)

    def set_strength(self, alpha):
        self.alpha = max(0.3, min(6.0, float(alpha)))

    def set_params(self, alpha, beta):
        # alpha = over-subtraction factor; beta = spectral floor (fraction of the
        # input kept in every bin, which limits how much signal can be removed).
        self.alpha = max(0.3, min(6.0, float(alpha)))
        self.beta = max(0.01, min(0.5, float(beta)))

    def active(self):
        return self.enabled or self._cal

    def start_calibration(self):
        self._cal_sum = self.np.zeros(self.n // 2 + 1, dtype=self.np.float64)
        self._cal_count = 0
        self._cal = True

    def finish_calibration(self):
        self._cal = False                            # stop accumulation first
        count = self._cal_count
        if count > 0 and self._cal_sum is not None:
            self.noise_mag = (self._cal_sum / count).astype(self.np.float32)
            self.calibrated = True
        self._cal_sum = None
        return count

    def process(self, x_int16):
        np = self.np
        if not self.active():
            return x_int16
        n, hop, win = self.n, self.hop, self.win
        self.ibuf = np.concatenate([self.ibuf, x_int16.astype(np.float32)])
        while len(self.ibuf) >= n:
            frame = self.ibuf[:n] * win
            X = np.fft.rfft(frame)
            mag = np.abs(X)
            cs = self._cal_sum                       # local ref: finish() may null it
            if self._cal and cs is not None:
                cs += mag                            # in-place, same object finish() reads
                self._cal_count += 1
            if self.enabled and self.calibrated:
                clean = np.maximum(mag - self.alpha * self.noise_mag, self.beta * mag)
                scale = np.ones_like(mag)
                nz = mag > 1e-6
                scale[nz] = clean[nz] / mag[nz]
                # Smooth the per-bin gain across frequency: isolated attenuated
                # bins are what's heard as "musical noise", and smoothing also
                # keeps voice formants more natural.
                scale = np.convolve(scale, np.array([0.25, 0.5, 0.25], dtype=np.float32),
                                    mode='same')
                Y = X * scale
            else:
                Y = X                        # transparent until calibrated/enabled
            y = np.fft.irfft(Y, n).astype(np.float32) * win
            self.ola += y
            self.ready = np.concatenate([self.ready, self.ola[:hop].copy()])
            self.ola[:n - hop] = self.ola[hop:]
            self.ola[n - hop:] = 0.0
            self.ibuf = self.ibuf[hop:]
        need = len(x_int16)
        if len(self.ready) < need:           # startup: fill the latency with zeros
            out = np.concatenate([np.zeros(need - len(self.ready), dtype=np.float32),
                                  self.ready])
            self.ready = np.zeros(0, dtype=np.float32)
        else:
            out = self.ready[:need]
            self.ready = self.ready[need:]
        return np.clip(out, -32768, 32767).astype(np.int16)


# ---------------- audio I/O for the test client ----------------
class AudioIO:
    """Speaker playback with a small jitter buffer, and mic capture, via sounddevice."""

    def __init__(self, link, mic=True, buffer_frames=5, in_device=None, out_device=None,
                 latency=None, log=print):
        import numpy as np
        import sounddevice as sd
        self.np, self.link, self.target = np, link, buffer_frames
        self.buf = {}
        self.next_seq = None
        self.primed = False                          # prime to target once, then flow
        self.lock = threading.Lock()
        self.in_device = in_device
        self.out_device = out_device
        # Local playback controls, independent of the radio's own AF gain (AG):
        # play_gain scales only what WE hear, muted silences only our speaker.
        self.play_gain = 1.0                         # 0.0 - ~2.0, software volume
        self.muted = False
        self.latency = latency                       # None, 'low', 'high', or seconds
        # Playback runs at the RX codec's NATIVE rate (e.g. 12 kHz for A-law 12k),
        # upsampled once to the sound-card rate -- no downsample, no aliasing, and
        # the full codec bandwidth is preserved. The mic/TX path stays at 8 kHz
        # (_send_rtp resamples it up to the codec rate on the way out).
        self.src_rate = getattr(link, 'rx_rate', lambda: RATE)()
        self.out_dev_rate = self.src_rate
        try:
            sd.check_output_settings(samplerate=self.src_rate, channels=1, dtype='int16', device=out_device)
        except Exception:
            self.out_dev_rate = 48000
        self.out_ratio = max(1, self.out_dev_rate // self.src_rate)
        # Open the mic input at the device's CURRENT nominal rate and RESAMPLE to
        # 8 kHz -- never request a rate the device isn't already at. Forcing a rate
        # change on a shared virtual device (BlackHole, which WSJT-X is already
        # driving) makes CoreAudio throw a parameter error (PaMacCore err=-50) and
        # can break the TX-audio capture, which shows up as a bad/absent signal
        # (no decodes) even though frames look like they're flowing. Resampling
        # (not integer decimation) also handles non-multiple rates like 44100.
        self.in_dev_rate = 48000
        try:
            dsr = int(round(sd.query_devices(
                in_device if in_device is not None else sd.default.device[0])['default_samplerate']))
            if dsr > 0:
                self.in_dev_rate = dsr
        except Exception:
            pass
        for c in (self.in_dev_rate, 48000, RATE):      # fall back only if the nominal won't open
            try:
                sd.check_input_settings(samplerate=c, channels=1, dtype='int16', device=in_device)
                self.in_dev_rate = c
                break
            except Exception:
                continue
        self.in_ratio = max(1, self.in_dev_rate // RATE)   # kept for reference/logging
        self.in_block = max(1, int(round(self.in_dev_rate * FRAME / RATE)))   # ~20 ms of input
        link.mic_level = 0                           # 0-100, peak of captured mic audio
        # record + report the devices actually in use (so the UI can show them)
        self.out_name = '?'
        self.in_name = '?'
        try:
            ii = sd.query_devices(in_device if in_device is not None else sd.default.device[0])
            oo = sd.query_devices(out_device if out_device is not None else sd.default.device[1])
            self.out_name = oo['name']
            self.in_name = ii['name']
            log(f'Audio out: {oo["name"]} @ {self.out_dev_rate} Hz')
            if mic:
                log(f'Audio in:  {ii["name"]} @ {self.in_dev_rate} Hz (mic/TX)')
        except Exception:
            pass
        self.pending = np.zeros(0, dtype=np.int16)
        self._last_sample = 0                        # continuity anchor for upsampling
        self.nr = SpectralNR(np, self.src_rate)      # spectral-subtraction NR (at RX rate)
        out_kw = {} if latency is None else {'latency': latency}
        self.out = sd.OutputStream(samplerate=self.out_dev_rate, channels=1, dtype='int16',
                                   blocksize=FRAME * self.out_ratio, device=out_device,
                                   callback=self._out_cb, **out_kw)
        self.out.start()
        self.inp = None
        if mic:
            self.mic_acc = np.zeros(0, dtype=np.int16)
            self._rs_buf = np.zeros(0, dtype=np.float32)  # continuous mic resampler state
            self._rs_pos = 0.0
            # Open the input with the device's FULL channel count, not a single
            # channel. Asking for 1 channel of a multi-channel device (e.g.
            # BlackHole 16ch, which WSJT-X feeds) is what CoreAudio rejects with
            # err=-50, leaving the capture near-silent (~2% mic). _in_cb then picks
            # whichever of the first channels actually carries audio.
            self.in_channels = 1
            try:
                mic_ch = int(sd.query_devices(
                    in_device if in_device is not None else sd.default.device[0])['max_input_channels'])
                self.in_channels = max(1, min(mic_ch, 16))
            except Exception:
                pass
            try:
                self.inp = sd.InputStream(samplerate=self.in_dev_rate, channels=self.in_channels,
                                          dtype='int16', blocksize=self.in_block,
                                          device=in_device, callback=self._in_cb)
                self.inp.start()
            except Exception as e:
                log(f'Mic input could NOT be opened: {e}')
                log('On macOS, grant microphone access to your terminal in '
                    'System Settings > Privacy & Security > Microphone, then restart the client.')
        link.on_rx_audio = self.rx

    def rx(self, seq, pcm):
        with self.lock:
            if self.next_seq is None:
                self.next_seq = seq
            if ((seq - self.next_seq) & 0xffff) < 0x8000:     # not already played
                self.buf[seq] = pcm

    def _pop(self):
        with self.lock:
            if self.next_seq is None:
                self.primed = False
                return None
            if not self.primed:
                # fill to the target depth once, then play continuously
                if len(self.buf) < self.target:
                    return None
                self.primed = True
            # catch-up: if we've fallen well behind (clock drift / a late burst),
            # drop one frame so latency can't grow without bound
            if len(self.buf) > self.target * 4:
                self.buf.pop(self.next_seq, None)
                self.next_seq = (self.next_seq + 1) & 0xffff
            pcm = self.buf.pop(self.next_seq, None)
            if pcm is None and not self.buf:
                self.next_seq = None                       # genuine underrun: re-prime
                self.primed = False
                return None
            # advance regardless: a missing frame with later frames waiting is a
            # single 20 ms concealment (silence), NOT a stall for the whole buffer
            self.next_seq = (self.next_seq + 1) & 0xffff
            return pcm

    def _out_cb(self, outdata, frames, t, status):
        np = self.np
        need = frames // self.out_ratio
        while len(self.pending) < need:
            pcm = self._pop()
            if pcm is None:
                break
            self.pending = np.concatenate([self.pending, np.frombuffer(pcm, dtype='<i2')])
        x = self.pending[:need]
        self.pending = self.pending[need:]
        if len(x) < need:
            x = np.concatenate([x, np.zeros(need - len(x), dtype=np.int16)])
        if self.nr.active():                          # spectral-subtraction NR (at RX rate)
            x = self.nr.process(x)
        if self.out_ratio > 1:
            # Upsample RX rate -> dev rate. Anchor the interpolation to the previous
            # block's last sample so there is no discontinuity at the block
            # boundary (that seam, repeated every block, is what crackles).
            src = np.concatenate([np.array([self._last_sample], dtype=np.int16), x])
            xs = (np.arange(frames) + 1) / self.out_ratio
            x = np.interp(xs, np.arange(len(src)), src).astype(np.int16)
            self._last_sample = int(src[-1])
        elif len(x):
            self._last_sample = int(x[-1])
        # local volume / mute: affects only our playback, not the radio's AF gain
        if self.muted:
            outdata[:, 0] = 0
            return
        if self.play_gain != 1.0:
            y = x.astype(np.float32) * self.play_gain
            # Soft limiter: transparent below the knee, then smoothly compresses
            # peaks instead of hard-clipping them. Boosting (gain > 1) or a loud
            # signal now rounds off gracefully -- like analog gear saturating --
            # rather than clipping, which was the audible distortion. Normal and
            # quiet audio passes through untouched.
            knee = 0.92 * 32767.0
            a = np.abs(y)
            over = a > knee
            if over.any():
                a[over] = knee + (32767.0 - knee) * np.tanh((a[over] - knee) / (32767.0 - knee))
                y = np.sign(y) * a
            x = np.clip(y, -32768, 32767).astype(np.int16)   # safety net; tanh already bounds it
        outdata[:, 0] = x

    def _resample_mic(self, x):
        """Continuous linear resampler, device rate -> 8 kHz, that carries phase
        across callbacks. Per-block resampling leaves a discontinuity at every
        block edge (~50/s) which is inaudible on voice but adds spurious sidebands
        that wreck FT8/data decodability. This keeps the stream seamless."""
        np = self.np
        ratio = self.in_dev_rate / float(RATE)               # input samples per output sample
        buf = np.concatenate([self._rs_buf, x.astype(np.float32)])
        n = len(buf)
        if n < 2:
            self._rs_buf = buf
            return np.zeros(0, dtype=np.int16)
        start = self._rs_pos
        count = int(np.floor((n - 1 - start) / ratio)) + 1
        if count <= 0:
            self._rs_buf = buf
            return np.zeros(0, dtype=np.int16)
        pos = start + ratio * np.arange(count)
        i = pos.astype(np.int64)
        f = pos - i
        y = (buf[i] * (1.0 - f) + buf[np.minimum(i + 1, n - 1)] * f)
        y = np.clip(y, -32768, 32767).astype(np.int16)
        next_pos = start + ratio * count
        keep = int(np.floor(next_pos))
        self._rs_buf = buf[keep:]                             # retain the unconsumed tail
        self._rs_pos = next_pos - keep
        return y

    def _in_cb(self, indata, frames, t, status):
        np = self.np
        # Pick the channel that actually carries audio. On a multi-channel device
        # (BlackHole 16ch) a stereo/mono source may land on channel 0, 1, or a pair;
        # choose the loudest of the first two so we don't read a silent channel.
        if indata.ndim > 1 and indata.shape[1] >= 2:
            c0, c1 = indata[:, 0], indata[:, 1]
            ch = c0 if np.abs(c0).max() >= np.abs(c1).max() else c1
        else:
            ch = indata[:, 0]
        # apply software mic gain (with hard clipping), then track the post-gain level
        g = getattr(self.link, 'mic_gain', 1.0)
        samples = np.clip(ch.astype(np.float32) * g, -32768, 32767).astype(np.int16)
        peak = int(np.abs(samples.astype(np.int32)).max()) if frames else 0
        self.link.mic_level = min(100, peak * 100 // 32768)
        if not self.link.ptt or self.link.tx_external:
            return
        self.link._tx_incb += 1                              # TX diag: callbacks while keyed
        x = samples
        if self.in_dev_rate != RATE:                         # resample device rate -> 8 kHz
            x = self._resample_mic(x)
        self.mic_acc = np.concatenate([self.mic_acc, x])
        while len(self.mic_acc) >= FRAME:
            self.link.push_mic(self.mic_acc[:FRAME].astype('<i2').tobytes())
            self.mic_acc = self.mic_acc[FRAME:]

    def close(self):
        for s in (self.out, self.inp):
            if s:
                s.stop(); s.close()


# ---------------- terminal test client ----------------
# Paste (nonce, response) pairs captured from a real login here to self-check
# the digest against a known-good exchange. Left empty in the public repo.
CAPTURED = []


def main():
    ap = argparse.ArgumentParser(description='RemoteRig RRC-1258 K3-twin software client')
    ap.add_argument('host', nargs='?', help='radio-side RRC address')
    ap.add_argument('--no-audio', action='store_true')
    ap.add_argument('--no-mic', action='store_true')
    ap.add_argument('--panel', action='store_true', help='print raw panel (channel 00) traffic')
    ap.add_argument('--verify-digest', action='store_true',
                    help='check a password against the logins captured on 2026-11-29')
    ap.add_argument('--list-audio', action='store_true', help='list audio devices and exit')
    ap.add_argument('--mic-device', help='input device index or name substring')
    ap.add_argument('--spk-device', help='output device index or name substring')
    ap.add_argument('--mic-gain', type=float, default=1.0, help='software mic gain multiplier (default 1.0)')
    a = ap.parse_args()

    if a.list_audio:
        import sounddevice as sd
        print(sd.query_devices())
        print('\ndefault (input, output) indices:', sd.default.device)
        return

    def dev_arg(v):
        if v is None:
            return None
        try:
            return int(v)
        except ValueError:
            return v                      # sounddevice matches on a name substring

    def parse_freq(tok):
        """Accept 14.250 (MHz), 14250 (kHz), or 14250000 (Hz) -> Hz."""
        if '.' in tok:
            return int(round(float(tok) * 1_000_000))
        v = int(tok)
        return v if v >= 30_000 else v * 1000     # big number = Hz, else kHz

    if a.verify_digest:
        pw = os.environ.get('RRC_PASSWORD') or getpass.getpass('SIP password: ')
        for nonce, resp in CAPTURED:
            ok = digest_response(pw, nonce, 'sip:203.0.113.10') == resp
            print(f'nonce {nonce[:8]}...: {"MATCH" if ok else "no match"}')
        return
    if not a.host:
        ap.error('host is required')

    pw = os.environ.get('RRC_PASSWORD') or getpass.getpass('SIP password: ')
    show_panel = [a.panel]
    connected = threading.Event()
    done = threading.Event()

    link = RrcLink(a.host, pw)
    link.mic_gain = a.mic_gain
    last_freq = [0]                          # track VFO A from FA replies (for !ssb)

    def on_cat(c):
        if c.startswith('FA') and len(c) >= 13 and c[2:13].isdigit():
            last_freq[0] = int(c[2:13])
        print(f'  K3> {c}', flush=True)
    link.on_cat = on_cat
    link.on_panel = lambda m: show_panel[0] and print(f'  panel> {m}', flush=True)

    def state(s, info=''):
        print(f'[{s}] {info}', flush=True)
        if s == 'connected': connected.set()
        if s == 'closed': done.set(); connected.set()
    link.on_state = state

    def tx_meter(bars, kind):
        full = 12                            # PWR scale tops out at 12 bars (ALC at 7)
        bar = '#' * min(bars, full) + '-' * max(0, full - bars)
        m = getattr(link, 'mic_level', 0)
        mbar = '#' * (m // 10) + '-' * (10 - m // 10)
        state = 'TX' if kind == 'T' else 'rx'   # 'rx' during PTT = radio not keyed
        print(f'\r  {state} [{bar}] {bars:2d}   mic [{mbar}] {m:3d}%   ', end='', flush=True)
    link.on_tx_meter = tx_meter

    audio = None
    link.start()
    connected.wait(15)
    if link.state != 'connected':
        print('Not connected.'); link.close(); return
    if not a.no_audio:
        try:
            audio = AudioIO(link, mic=not a.no_mic,
                            in_device=dev_arg(a.mic_device), out_device=dev_arg(a.spk_device))
        except Exception as e:
            print(f'Audio disabled: {e}')

    print('Connected. K3 commands (FA;), or:')
    print('  !freq 14.250   set VFO A (MHz, or kHz like 14250)')
    print('  !mode USB      LSB USB CW FM AM DATA CW-REV DATA-REV')
    print('  !power 50      set output power in watts (0-110)')
    print('  !txmeter PWR   set the TX meter to PWR, ALC, or SWR')
    print('  !cw TEXT  !wpm 20   send text as CW via the K3 keyer / set keyer speed')
    print('  !ssb 14.250    go to a freq and pick the usual sideband (LSB <10 MHz, USB above)')
    print('  !mic  !gain N   check mic level (no TX) / set software mic gain multiplier')
    print('  !ptt  !tune  !rx  !meter   transmit / test carrier / back to receive / TX meter (low power!)')
    print('  !up N !dn N !upb N !dnb N !tap HEX !hold HEX !panel !quit')
    try:
        for line in sys.stdin:
            if done.is_set():
                break
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            cmd = parts[0].lower()
            n = int(parts[1], 0) if len(parts) > 1 and cmd in ('!up', '!dn', '!upb', '!dnb') else 1
            with link.lock:
                if cmd == '!quit':
                    break
                elif cmd == '!ptt':
                    link.set_ptt(not link.ptt); print('PTT', 'ON' if link.ptt else 'off')
                elif cmd == '!tune':
                    link.tune(); print('TUNE', 'started (auto-stops in 20 s)' if link.tx_tune else 'stopped')
                elif cmd in ('!rx', '!stop'):
                    link.stop_tx(); print('\nreturned to receive')
                elif cmd == '!gain':
                    try:
                        link.mic_gain = float(parts[1]); print(f'mic gain = {link.mic_gain:g}x')
                    except (IndexError, ValueError):
                        print(f'usage: !gain N   (current {link.mic_gain:g}x)')
                elif cmd == '!mic':
                    print(f'Speak now - mic level at gain {link.mic_gain:g}x (not transmitting), 3 s...')
                    end = time.time() + 3
                    while time.time() < end:
                        m = getattr(link, 'mic_level', 0)
                        bar = '#' * (m // 5) + '-' * (20 - m // 5)
                        print(f'\r  mic [{bar}] {m:3d}%  ', end='', flush=True)
                        time.sleep(0.1)
                    print('\n(0% the whole time = no audio reaching the client)')
                elif cmd == '!meter':
                    link.force_meter = not link.force_meter
                    print('meter polling', 'on' if link.force_meter else 'off')
                elif cmd == '!wpm':
                    try:
                        link.set_cw_speed(int(parts[1])); print(f'keyer speed {int(parts[1])} WPM')
                    except (IndexError, ValueError):
                        print('usage: !wpm 20')
                elif cmd == '!cw':
                    text = line[len('!cw'):].strip()
                    if text:
                        link.send_cw_text(text); print(f'sending CW: {text.upper()}')
                    else:
                        print('usage: !cw CQ CQ DE ...')
                elif cmd == '!txmeter':
                    try:
                        link.set_tx_meter(parts[1]); print(f'TX meter -> {parts[1].upper()}')
                    except (IndexError, ValueError) as e:
                        print(e if isinstance(e, ValueError) else 'usage: !txmeter PWR|ALC|SWR')
                elif cmd == '!power':
                    try:
                        w = int(parts[1]); link.set_power(w); link.send_cat('PC;')
                        print(f'power set to {max(0, min(110, w))} W')
                    except (IndexError, ValueError):
                        print('usage: !power 50   (watts, 0-110)')
                elif cmd == '!mode':
                    try:
                        link.set_mode(parts[1]); print('mode', parts[1].upper())
                    except (IndexError, ValueError) as e:
                        print(e if isinstance(e, ValueError) else 'usage: !mode LSB|USB|CW|FM|AM|DATA')
                elif cmd == '!freq':
                    try:
                        hz = parse_freq(parts[1]); link.set_freq(hz)
                        last_freq[0] = hz; print(f'freq {hz/1e6:.6f} MHz')
                    except (IndexError, ValueError):
                        print('usage: !freq 14.250  (MHz) | 14250 (kHz)')
                elif cmd == '!ssb':
                    hz = parse_freq(parts[1]) if len(parts) > 1 else (last_freq[0] or None)
                    link.set_ssb(hz)
                    if hz: last_freq[0] = hz
                    print('SSB:', 'LSB' if (hz or 0) < 10_000_000 else 'USB',
                          f'at {hz/1e6:.6f} MHz' if hz else '(current freq)')
                elif cmd in ('!up', '!dn'):
                    link.knob(n if cmd == '!up' else -n)
                elif cmd in ('!upb', '!dnb'):
                    link.knob(n if cmd == '!upb' else -n, 'B')
                elif cmd in ('!tap', '!hold'):
                    (link.tap if cmd == '!tap' else link.hold)(int(parts[1], 16))
                elif cmd == '!panel':
                    show_panel[0] = not show_panel[0]
                elif line.startswith('!'):
                    print('unknown command')
                else:
                    link.send_cat(line)
    except KeyboardInterrupt:
        pass
    if audio:
        audio.close()
    link.close()


if __name__ == '__main__':
    main()
