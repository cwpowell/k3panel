#!/usr/bin/env python3
# k3panel - software control for an Elecraft K3 over RemoteRig
# Copyright (C) 2026 NK8O
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
k3tci.py - a TCI server, so WSJT-X, WSJT-Z, JTDX and other digital-mode
programs can use the K3 with no virtual serial port and no virtual audio cable.

TCI is Expert Electronics' Transceiver Control Interface: one WebSocket that
carries control as text ("vfo:0,0,14074000;") and audio as binary blocks. The
program connects to 127.0.0.1:<port>; frequency, mode, split and PTT become K3
CAT, received audio is copied from the RemoteRig stream, and the program's
transmit audio goes into the RemoteRig stream in place of the microphone.

A binary block is a header of 16 little-endian uint32 words (receiver, sample
rate, format, codec, crc, length, type, channels, 8 reserved) then samples.
"length" counts samples over both channels. For transmit audio the server asks,
with TX_CHRONO blocks, and the program answers with as much as was asked for, so
the pace is set here by the 20 ms RemoteRig frame clock.

Details of what the WSJT-X family expects follow K4 Companion's TCI server by
Dale Farnsworth (GPL-3.0-or-later).

Only programs on this computer can connect: whatever connects can key the radio.
No Qt here; everything runs on this module's own threads.
"""
import base64
import collections
import hashlib
import queue
import socket
import struct
import threading
import time

import numpy as np

FRAME = 160                                  # RemoteRig: 20 ms at 8 kHz
LINK_RATE = 8000
RX_AUDIO, TX_AUDIO, TX_CHRONO = 1, 2, 3
FLOAT32, INT16 = 3, 0
RATES = (8000, 12000, 24000, 48000)
WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

K3_TO_TCI = {'1': 'lsb', '2': 'usb', '3': 'cw', '4': 'nfm', '5': 'am',
             '6': 'digu', '7': 'cw', '9': 'digl'}
TCI_TO_K3 = {'lsb': 1, 'usb': 2, 'cw': 3, 'nfm': 4, 'fm': 4, 'am': 5,
             'sam': 5, 'digu': 6, 'digl': 9}


class Resampler:
    """Streaming rate change by a ratio of whole numbers, with one continuous
    low-pass filter: no seams between blocks, and no aliases or images to spoil
    weak-signal decoding."""

    def __init__(self, src, dst):
        g = np.gcd(src, dst)
        self.up, self.down = dst // g, src // g
        if self.up == self.down:
            return
        rate = src * self.up
        cutoff = 0.47 * min(src, dst)
        n = int(5.5 * rate / (0.06 * min(src, dst))) | 1
        t = np.arange(n) - (n - 1) / 2
        h = np.sinc(2 * cutoff / rate * t) * np.blackman(n)
        self.h = h * (self.up / h.sum())
        self.tail = np.zeros(n - 1)
        self.phase = 0                       # of the next output, in filtered samples

    def process(self, x):
        if self.up == self.down:
            return np.asarray(x, dtype=np.float32)
        z = np.zeros(len(x) * self.up)
        z[::self.up] = x
        z = np.concatenate([self.tail, z])
        self.tail = z[len(z) - (len(self.h) - 1):]
        y = np.convolve(z, self.h, 'valid')
        out = y[self.phase::self.down]
        self.phase = (self.phase - len(y)) % self.down
        return out.astype(np.float32)


class _Client:
    MAX_QUEUE = 400

    def __init__(self, sock):
        self.sock = sock
        self.rate = 48000
        self.audio = False
        self.rx_resampler = None
        self.sent = {}                       # last state told, by key
        self.out = queue.Queue(self.MAX_QUEUE)
        self.closed = False

    def frame(self, opcode, payload):
        n = len(payload)
        if n < 126:
            head = bytes((0x80 | opcode, n))
        elif n < 65536:
            head = bytes((0x80 | opcode, 126)) + struct.pack('>H', n)
        else:
            head = bytes((0x80 | opcode, 127)) + struct.pack('>Q', n)
        try:
            self.out.put_nowait(head + payload)
        except queue.Full:                   # program has stopped reading
            if opcode != 2:
                self.close()

    def text(self, s):
        self.frame(1, s.encode())

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class TciBridge:
    """radio needs: .params (CAT replies by mnemonic), .connected, .send(cat),
    .set_ptt(bool) and .link (an RrcLink, or None). Give received audio to
    rx_audio(seq, pcm, rate)."""

    LEAD_FRAMES = 6                          # transmit audio kept in hand: 120 ms
    ASK_TIMEOUT = 0.5                        # an unanswered request is lost by then
    STALL = 2.0                              # no transmit audio for this long: unkey
    MAX_TX = 1900.0                          # longer than FST4W-1800
    POWER_GAP = 0.15                         # between power changes sent to the K3
    MAX_POWER = 110                          # watts, the K3's own limit

    def __init__(self, radio, log=print):
        self.radio = radio
        self.log = log
        self.level = 0.5                     # transmit audio, 0-1 of the program's
        self.running = False
        self._srv = None
        self._clients = []
        self._lock = threading.RLock()
        self._hold = {}                      # key -> (value asked for, until)
        self._tx = None                      # the client transmitting
        self.meter = (0.0, 0.0)              # watts and SWR while transmitting, from the panel
        self._power = None                   # RF power asked for, not yet sent
        self._power_next = 0.0
        self._band_asks = []                 # when to ask the K3 what a band change brought
        self._band_mode = ''                 # the mode (MD code) to have after it, '' for the band's own
        self.rx_sent = 0.0                   # when receive audio last went out
        self._tx_audio = False               # ...with its own audio
        self._was_connected = None
        self._rx_next = None
        self._rx_wait = {}
        self._reset_tx()

    # ---------- lifecycle ----------
    def start(self, port):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):      # Windows
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(('127.0.0.1', int(port)))
        except OSError:
            srv.close()
            raise
        srv.listen(4)
        self._srv = srv
        self.running = True
        for target in (self._accept, self._engine):
            threading.Thread(target=target, name='tci', daemon=True).start()

    def stop(self):
        self.running = False
        self._end_tx('server stopped')
        if self._srv:
            self._srv.close()
            self._srv = None
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            c.close()

    def audio_state(self):
        """Receive audio, for the panel: '' (not asked for), 'none' or 'ok'."""
        if not any(c.audio for c in list(self._clients)):
            return ''
        return 'ok' if time.monotonic() - self.rx_sent < 2 else 'none'

    def client_count(self):
        with self._lock:
            return len(self._clients)

    # ---------- WebSocket ----------
    def _accept(self):
        while self.running:
            try:
                sock, _ = self._srv.accept()
            except (OSError, AttributeError):
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(sock,), name='tci-client',
                             daemon=True).start()

    def _handshake(self, sock):
        data = b''
        sock.settimeout(5)
        while b'\r\n\r\n' not in data:
            more = sock.recv(4096)
            if not more or len(data) > 16384:
                return None
            data += more
        head, _, rest = data.partition(b'\r\n\r\n')
        lines = head.decode('latin1').split('\r\n')
        hdrs = {}
        for line in lines[1:]:
            k, _, v = line.partition(':')
            hdrs[k.strip().lower()] = v.strip()
        key = hdrs.get('sec-websocket-key')
        # A web page open in a browser can reach 127.0.0.1 too, and browsers
        # always say where the page came from. Never let one key the radio.
        if (not lines[0].startswith('GET ') or not key
                or hdrs.get('origin', '').lower().startswith(('http://', 'https://'))):
            sock.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            return None
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                      f'Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n').encode())
        sock.settimeout(None)
        return rest

    def _serve(self, sock):
        c = _Client(sock)
        try:
            rest = self._handshake(sock)
            if rest is None:
                sock.close()
                return
            threading.Thread(target=self._writer, args=(c,), name='tci-write',
                             daemon=True).start()
            with self._lock:
                self._clients.append(c)
                self._greet(c)
            self._read(c, rest)
        except OSError:
            pass
        except Exception as e:
            self.log(f'TCI client error: {e!r}')
        finally:
            c.closed = True
            with self._lock:
                if c in self._clients:
                    self._clients.remove(c)
                mine = c is self._tx
            if mine:
                self._end_tx('the program disconnected')
            try:
                c.out.put_nowait(None)
            except queue.Full:
                pass
            sock.close()

    @staticmethod
    def _writer(c):
        while not c.closed:
            try:
                data = c.out.get(timeout=1)
            except queue.Empty:
                continue
            if data is None:
                return
            try:
                c.sock.sendall(data)
            except OSError:
                return

    def _read(self, c, data):
        message, kind = b'', None
        while self.running and not c.closed:
            while True:                      # every whole frame in hand
                if len(data) < 2:
                    break
                fin, op, n, at = data[0] & 0x80, data[0] & 15, data[1] & 127, 2
                masked = data[1] & 0x80
                if n == 126:
                    if len(data) < 4:
                        break
                    n, at = struct.unpack('>H', data[2:4])[0], 4
                elif n == 127:
                    if len(data) < 10:
                        break
                    n, at = struct.unpack('>Q', data[2:10])[0], 10
                if n > 1 << 22:
                    return
                need = at + (4 if masked else 0) + n
                if len(data) < need:
                    break
                body = data[need - n:need]
                if masked and n:
                    mask = np.frombuffer(data[at:at + 4], np.uint8)
                    body = (np.frombuffer(body, np.uint8) ^ np.resize(mask, n)).tobytes()
                data = data[need:]
                if op == 8:
                    c.frame(8, body[:2])
                    time.sleep(0.05)
                    return
                if op == 9:
                    c.frame(10, body)
                    continue
                if op == 10:
                    continue
                if op:
                    message, kind = b'', op
                message += body
                if fin:
                    if kind == 1:
                        self._on_text(c, message.decode('utf-8', 'replace'))
                    elif kind == 2:
                        self._on_binary(c, message)
                    message = b''
            more = c.sock.recv(65536)
            if not more:
                return
            data += more

    # ---------- state: K3 -> programs ----------
    def _hz(self, base):
        v = self.radio.params.get(base, '')
        return int(v) if v.isdigit() else 0

    def _states(self):
        p = self.radio.params
        a, b = self._hz('FA'), self._hz('FB')
        md = K3_TO_TCI.get(p.get('MD', '')[:1], 'usb')
        split = p.get('FT', '')[:1] == '1'
        tx = self._tx is not None or p.get('TQ', '')[:1] == '1'
        yes = lambda v: 'true' if v else 'false'
        pc = p.get('PC', '')[:3]
        watts, swr = self.meter if tx else (0.0, 0.0)
        return [('vfo:0,0', a), ('vfo:0,1', b), ('dds:0', a),
                ('modulation:0', md), ('split_enable:0', yes(split)),
                ('trx:0', yes(tx)),
                ('tx_power', f'{watts:.1f}'), ('tx_swr', f'{swr:.1f}'),
                ] + ([('drive', int(pc))] if pc.isdigit() else [])   # watts, not percent

    def _band(self):
        """The receive filter's lowest and highest audio frequency, or None."""
        bw = self.radio.params.get('BW', '').strip()
        center = self.radio.params.get('IS', '').strip()
        if not bw.isdigit() or not int(bw):
            return None
        center = int(center) if center.isdigit() and int(center) < 9000 else 1500
        low = center - int(bw) * 5           # BW is in tens of Hz
        return low, low + int(bw) * 10

    @staticmethod
    def _line(key, value):
        return f'{key}{"," if ":" in key else ":"}{value};'

    def _greet(self, c):
        # version 2.0 tells WSJT-Z K4 that "drive" sets the radio's RF power
        for s in ('protocol:k3panel,2.0;', 'device:K3;', 'receive_only:false;',
                  'trx_count:1;', 'channels_count:2;', 'vfo_limits:100000,54000000;',
                  'if_limits:-24000,24000;',
                  'modulations_list:am,lsb,usb,cw,nfm,digl,digu;',
                  f'audio_samplerate:{c.rate};', 'rx_enable:0,true;', 'tune:0,false;'):
            c.text(s)
        self._tell(c)
        c.text('start;' if self.radio.connected else 'stop;')
        c.text('ready;')

    def _tell(self, c):
        now = time.monotonic()
        for key, value in self._states():
            asked = self._hold.get(key)
            if asked:
                # The K3's report of a change comes a link's round trip after
                # it: until then, don't repeat the old value as news.
                if str(value) == asked[0] or now > asked[1]:
                    self._hold.pop(key, None)
                else:
                    continue
            if c.sent.get(key) != value:
                c.sent[key] = value
                c.text(self._line(key, value))

    def _answer(self, c, key, value, asked=False):
        """Confirm a program's setting to it at once; others hear when the K3 agrees."""
        if asked:
            self._hold[key] = (str(value), time.monotonic() + 2.0)
        c.sent[key] = value
        c.text(self._line(key, value))

    # ---------- commands: program -> K3 ----------
    def _on_text(self, c, text):
        for cmd in text.split(';'):
            name, _, rest = cmd.strip().partition(':')
            args = [a.strip() for a in rest.split(',')] if rest else []
            if not name:
                continue
            try:
                self._command(c, name.lower(), args)
            except (ValueError, IndexError, OverflowError):
                self.log(f'TCI: not understood: {cmd.strip()};')

    def _command(self, c, name, args):
        if name == 'trx':                    # keying takes its own lock order
            self._trx(c, args)
            return
        with self._lock:
            radio = self.radio
            yes = lambda v: 'true' if v else 'false'
            if name in ('vfo', 'dds'):
                if int(args[0]) != 0:
                    return
                channel = int(args[1]) if name == 'vfo' else 0
                base = 'FB' if channel == 1 else 'FA'
                key = f'vfo:0,{channel}' if name == 'vfo' else 'dds:0'
                if len(args) > (2 if name == 'vfo' else 1) and radio.connected:
                    hz = int(float(args[-1]))
                    if 100000 <= hz <= 54000000:
                        was = self._hz(base)
                        change = hz != was
                        if change:
                            radio.send(f'{base}{hz:011d};')
                            radio.send(f'{base};')
                            if base == 'FA' and hz // 1000000 != was // 1000000:
                                # The K3 changes band, which takes it up to half a second,
                                # and brings back the mode and filter last used there.
                                # Data and CW modes are kept, whatever the band remembers; voice
                                # goes to the band's own sideband unless the program asks for one.
                                now = time.monotonic()
                                self._band_asks = [now + 0.6, now + 1.2]
                                md = radio.params.get('MD', '')[:1]
                                self._band_mode = md if md in ('3', '6', '7', '9') else ''
                        self._answer(c, key, hz, asked=change)
                        return
                self._answer(c, key, self._hz(base))
            elif name == 'modulation':
                if int(args[0]) != 0:
                    return
                code = TCI_TO_K3.get(args[1].lower()) if len(args) > 1 else None
                now = radio.params.get('MD', '')[:1]
                if code and radio.connected:
                    settling = bool(self._band_asks)
                    if settling:             # the mode that is known is from before the band change
                        self._band_mode = str(code)
                    if str(code) != now or settling:
                        # DATA A is the K3's sound-card data sub-mode
                        radio.send(f'MD{code};' + ('DT0;' if code in (6, 9) else ''))
                        radio.send('MD;')
                    self._answer(c, 'modulation:0', args[1].lower(), asked=str(code) != now or settling)
                else:
                    self._answer(c, 'modulation:0', K3_TO_TCI.get(now, 'usb'))
            elif name == 'rx_filter_band':   # rx_filter_band:0; asks, ...:0,low,high; sets
                if int(args[0]) != 0:
                    return
                band = self._band()
                if len(args) > 2 and radio.connected and radio.params.get('MD', '')[:1] in tuple('1269'):
                    low, high = int(float(args[1])), int(float(args[2]))
                    if low + high < 0:       # lower sideband, as some programs give it
                        low, high = -high, -low
                    width, center = high - low, (low + high) // 2
                    if 50 <= width <= 4000 and 0 <= center <= 4000:
                        radio.send(f'BW{width // 10:04d};')
                        radio.send(f'IS {center:04d};')
                        band = low, high
                if radio.connected:          # what it is by the next question
                    radio.send('BW;')
                    radio.send('IS;')
                if band:
                    c.text(f'rx_filter_band:0,{band[0]},{band[1]};')
            elif name == 'split_enable':
                if len(args) < 2 or int(args[0]) != 0:
                    return
                want = args[1].lower() == 'true'
                is_split = radio.params.get('FT', '')[:1] == '1'
                if want != is_split and radio.connected:
                    if want:
                        md = radio.params.get('MD', '')[:1]
                        if md:               # TCI has one mode for both VFOs
                            radio.send(f'MD${md};')
                    radio.send('FT1;' if want else 'FR0;')
                    radio.send('FT;')
                self._answer(c, 'split_enable:0', yes(want), asked=want != is_split)
            elif name == 'drive':            # drive:W; or, ESDR3 style, drive:0,W;
                if args and radio.connected:
                    if len(args) > 1 and int(args[0]) != 0:
                        return
                    watts = max(0, min(self.MAX_POWER, int(float(args[-1]))))
                    self._power = watts      # the engine sends it, a slider moves fast
                    self._answer(c, 'drive', watts, asked=True)
            elif name == 'audio_samplerate':
                rate = int(args[0])
                if rate in RATES and rate != c.rate:
                    c.rate, c.rx_resampler = rate, None
                c.text(f'audio_samplerate:{c.rate};')
            elif name == 'audio_start':
                trx = int(args[0]) if args else 0
                if trx == 0:
                    c.audio = True
                    c.text('audio_start:0;')
            elif name == 'audio_stop':
                c.audio = False
                c.text('audio_stop:0;')
            elif name == 'rx_smeter':
                c.text(f'rx_smeter:0,0,{self._dbm()};')
            elif name == 'rx_enable':
                c.text(f'rx_enable:{args[0]},{yes(args[0] == "0")};')
            elif name == 'tune':
                c.text('tune:0,false;')      # programs tune with a tone and trx
            elif name in ('start', 'stop'):  # never turns the K3 on or off
                c.text('start;' if radio.connected else 'stop;')

    def _dbm(self):
        sm = self.radio.params.get('SM', '')
        n = int(sm) if sm.isdigit() else 0   # K3: S9 is 9 of 21, then 5 dB a bar
        return -73 + ((n - 9) * 6 if n <= 9 else (n - 9) * 5)

    # ---------- receive audio ----------
    def rx_audio(self, seq, pcm, rate):
        """From the link's audio thread. Puts packets in order, and fills what is
        lost with silence so that the program's time base stays right."""
        if not self.running or not any(c.audio for c in list(self._clients)):
            self._rx_next = None
            return
        if self._rx_next is None or ((seq - self._rx_next) & 0xffff) not in range(50):
            if self._rx_next is not None and ((self._rx_next - seq) & 0xffff) < 50:
                return                       # late: already filled
            self._rx_next, self._rx_wait = seq, {}
        self._rx_wait[seq] = pcm
        while self._rx_wait:
            pcm = self._rx_wait.pop(self._rx_next, None)
            if pcm is None:
                if len(self._rx_wait) < 3:
                    return                   # give it 60 ms to turn up
                pcm = bytes(len(next(iter(self._rx_wait.values()))))
            self._rx_next = (self._rx_next + 1) & 0xffff
            self._send_rx(pcm, rate)

    def _send_rx(self, pcm, rate):
        x = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768
        with self._lock:
            clients = [c for c in self._clients if c.audio]
        for c in clients:
            rs = c.rx_resampler
            if rs is None or rs[0] != rate:
                rs = c.rx_resampler = (rate, Resampler(rate, c.rate))
            y = np.repeat(np.clip(rs[1].process(x), -1, 1), 2).astype('<f4')
            c.frame(2, self._header(c.rate, len(y), RX_AUDIO) + y.tobytes())
            self.rx_sent = time.monotonic()

    @staticmethod
    def _header(rate, length, kind):
        return struct.pack('<16I', 0, rate, FLOAT32, 0, 0, length, kind, 2, *([0] * 8))

    # ---------- transmit ----------
    def _reset_tx(self):
        self._tx_buf = np.zeros(0, dtype=np.float32)
        self._tx_rs = None
        self._tx_asked = collections.deque()  # (link-rate samples, when)
        self._tx_heard = self._tx_began = 0.0

    def _trx(self, c, args):
        if int(args[0]) != 0:
            return
        if len(args) > 1 and args[1].lower() == 'true':
            self._begin_tx(c)
        elif len(args) > 1:
            with self._lock:
                mine = c is self._tx
            if mine:
                self._end_tx()
        with self._lock:
            key = 'trx:0'
            value = 'true' if c is self._tx else 'false'
            c.sent[key] = value
            c.text(self._line(key, value))

    def _begin_tx(self, c):
        # Programs set the mode and key at once. Let the K3 confirm the mode
        # first, for a moment, so that it isn't keyed half way through.
        until = time.monotonic() + 0.3
        while time.monotonic() < until:
            with self._lock:
                asked = self._hold.get('modulation:0')
            if not asked or K3_TO_TCI.get(self.radio.params.get('MD', '')[:1]) == asked[0]:
                break
            time.sleep(0.01)
        link = self.radio.link
        with self._lock:
            if self._tx is not None or link is None or not self.radio.connected:
                return
            if link.ptt:                     # the operator is already transmitting
                self.log('TCI: transmit refused, the radio is already keyed')
                return
            self._reset_tx()
            self._hold.pop('trx:0', None)
            self._tx, self._tx_audio = c, c.audio
            self._tx_rs = Resampler(c.rate, LINK_RATE)
            self._tx_heard = self._tx_began = time.monotonic()
            link.tx_external = self._tx_audio     # before PTT: the mic stays out
        self.radio.set_ptt(True)
        if not link.ptt:
            self._end_tx('the link would not key')

    def _end_tx(self, why=''):
        with self._lock:
            if self._tx is None:
                return
            self._tx = None
            # the K3's own report of receive is a round trip behind
            self._hold['trx:0'] = ('false', time.monotonic() + 2.0)
            link = self.radio.link
        self.radio.set_ptt(False)            # also empties the link's audio queue
        if link is not None:
            link.tx_external = False
        self._reset_tx()
        if why:
            self.log(f'TCI: transmit stopped, {why}')

    def _on_binary(self, c, m):
        if len(m) < 64:
            return
        w = struct.unpack('<16I', m[:64])
        fmt, length, kind = w[2], w[5], w[6]
        if kind != TX_AUDIO:
            return
        data = m[64:]
        if fmt == FLOAT32:                   # only `length` samples are audio
            x = np.frombuffer(data[:min(len(data) // 4, length) * 4], '<f4')
        elif fmt == INT16:
            x = np.frombuffer(data[:min(len(data) // 2, length) * 2], '<i2') / 32768
        else:
            return
        with self._lock:
            if c is not self._tx or not self._tx_audio:
                return
            if self._tx_asked:
                self._tx_asked.popleft()
            self._tx_heard = time.monotonic()
            left = np.nan_to_num(np.asarray(x[0::2], dtype=np.float32))
            y = self._tx_rs.process(left) * self.level
            self._tx_buf = np.concatenate([self._tx_buf, y])
            link = self.radio.link
            if link is None:
                return
            while len(self._tx_buf) >= FRAME:
                block, self._tx_buf = self._tx_buf[:FRAME], self._tx_buf[FRAME:]
                link.push_mic(np.clip(block * 32767, -32767, 32767)
                              .astype('<i2').tobytes())

    def _engine(self):
        """Every 10 ms: keep transmit audio in hand, watch for trouble, and tell
        the programs what has changed at the K3."""
        next_tell = 0.0
        while self.running:
            time.sleep(0.01)
            try:
                now = time.monotonic()
                stop = None
                with self._lock:
                    c, link = self._tx, self.radio.link
                    if c is not None:
                        if link is None or not link.ptt:
                            stop = 'the panel or the link ended it'
                        elif now - self._tx_began > self.MAX_TX:
                            stop = 'it was too long'
                        elif self._tx_audio and now - self._tx_heard > self.STALL:
                            stop = 'the program stopped sending audio'
                        elif self._tx_audio:
                            self._ask(c, link, now)
                if stop:
                    self._end_tx(stop)
                with self._lock:
                    if self._power is not None and now >= self._power_next:
                        watts, self._power = self._power, None
                        self._power_next = now + self.POWER_GAP
                        if self.radio.connected:
                            # PC; asks what the K3 made of it: a K3/10 stops at 12 W
                            self.radio.send(f'PC{watts:03d};')
                            self.radio.send('PC;')
                if self._band_asks and now >= self._band_asks[0]:
                    self._band_asks = self._band_asks[1:]
                    if self.radio.connected:
                        md, self._band_mode = self._band_mode, ''
                        if md and not (self.radio.link and self.radio.link.ptt):
                            # once more: the K3 may have taken the last one before it changed band
                            self.radio.send(f'MD{md};' + ('DT0;' if md in '69' else ''))
                        for q in ('BN;', 'MD;', 'BW;', 'IS;', 'FA;', 'FB;'):
                            self.radio.send(q)
                if now >= next_tell:
                    next_tell = now + 0.05
                    connected = bool(self.radio.connected)
                    with self._lock:
                        for cl in self._clients:
                            if self._was_connected not in (None, connected):
                                cl.text('start;' if connected else 'stop;')
                            self._tell(cl)
                        self._was_connected = connected
            except Exception as e:
                self.log(f'TCI error (continuing): {e!r}')

    def _ask(self, c, link, now):
        while self._tx_asked and now - self._tx_asked[0][1] > self.ASK_TIMEOUT:
            self._tx_asked.popleft()
        have = (link.mic_queue.qsize() * FRAME + len(self._tx_buf)
                + sum(n for n, _ in self._tx_asked))
        if self.LEAD_FRAMES * FRAME - have < FRAME:
            return
        self._tx_asked.append((FRAME, now))
        c.frame(2, self._header(c.rate, 2 * FRAME * c.rate // LINK_RATE, TX_CHRONO))
