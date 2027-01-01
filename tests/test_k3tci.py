"""Tests for k3tci.py with a stand-in radio and a raw WebSocket client.
Run from the repo:  python3 -m unittest discover -s tests
No radio, sound card or Qt needed."""
import os, queue, socket, struct, sys, threading, time, unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from k3tci import TciBridge, Resampler  # noqa: E402


class Link:
    def __init__(self):
        self.ptt = False; self.tx_external = False
        self.mic_queue = queue.Queue(50); self.frames = []

    def push_mic(self, pcm):
        self.mic_queue.put_nowait(pcm)


class Radio:
    def __init__(self):
        self.params = {'FA': '00014074000', 'FB': '00014076000', 'MD': '2', 'FT': '0', 'PC': '050'}
        self.connected = True; self.link = Link(); self.sent = []
        self.run = True
        threading.Thread(target=self.clock, daemon=True).start()

    def clock(self):                         # the link's 20 ms transmit clock
        while self.run:
            time.sleep(0.02)
            lk = self.link
            if lk is not None and lk.ptt:
                try: lk.frames.append(lk.mic_queue.get_nowait())
                except queue.Empty: lk.frames.append(None)

    def send(self, cmd): self.sent.append(cmd)

    def set_ptt(self, on):
        if self.link: self.link.ptt = on


class Client:
    def __init__(self, port, origin=None):
        self.s = socket.create_connection(('127.0.0.1', port), 3)
        self.s.sendall(('GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                        'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n'
                        + (f'Origin: {origin}\r\n' if origin else '') + '\r\n').encode())
        self.buf = b''; self.texts = []; self.bins = []; self.answer = True; self.phase = 0
        self.lock = threading.Lock()
        while b'\r\n\r\n' not in self.buf: self.buf += self.s.recv(4096)
        self.head, _, self.buf = self.buf.partition(b'\r\n\r\n')
        if b' 101 ' in self.head: threading.Thread(target=self.read, daemon=True).start()

    def send(self, op, data):
        n = len(data); mask = b'\x01\x02\x03\x04'
        head = bytes((0x80 | op,)) + (bytes((0x80 | n,)) if n < 126 else bytes((0x80 | 126,)) + struct.pack('>H', n))
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        with self.lock: self.s.sendall(head + mask + body)

    def text(self, s): self.send(1, s.encode())

    def read(self):
        try:
            while True:
                while len(self.buf) >= 2:
                    n, at = self.buf[1] & 127, 2
                    if n == 126: n, at = struct.unpack('>H', self.buf[2:4])[0], 4
                    if len(self.buf) < at + n: break
                    op, body = self.buf[0] & 15, self.buf[at:at + n]; self.buf = self.buf[at + n:]
                    if op == 1: self.texts.append(body.decode())
                    if op == 2: self.on_bin(body)
                d = self.s.recv(65536)
                if not d: return
                self.buf += d
        except OSError:
            pass

    def on_bin(self, body):
        w = struct.unpack('<16I', body[:64])
        if w[6] == 3:                        # TX_CHRONO: a 1500 Hz tone, as asked
            if self.answer:
                n = w[5] // 2
                x = np.sin(2 * np.pi * 1500 * (np.arange(n) + self.phase) / w[1]); self.phase += n
                self.send(2, struct.pack('<16I', 0, w[1], 3, 0, 0, w[5], 2, 2, *[0] * 8)
                          + np.repeat(x, 2).astype('<f4').tobytes() + b'\x7f' * 64)   # trailing junk
        else:
            self.bins.append((w, np.frombuffer(body[64:], '<f4')))


def until(f, t=3):
    end = time.time() + t
    while time.time() < end:
        if f(): return True
        time.sleep(0.01)
    return False


class Tci(unittest.TestCase):
    def setUp(self):
        self.radio = Radio(); self.log = []
        self.tci = TciBridge(self.radio, log=self.log.append)
        with socket.socket() as s: s.bind(('127.0.0.1', 0)); self.port = s.getsockname()[1]
        self.tci.start(self.port)
        self.c = Client(self.port)
        self.assertTrue(until(lambda: 'ready;' in self.c.texts))

    def tearDown(self):
        self.tci.stop(); self.radio.run = False; self.c.s.close()

    def test_greeting(self):
        for s in ('vfo:0,0,14074000;', 'vfo:0,1,14076000;', 'modulation:0,usb;', 'start;', 'trx:0,false;'):
            self.assertIn(s, self.c.texts)

    def test_web_pages_are_refused(self):
        page = Client(self.port, 'https://example.com')
        self.assertIn(b' 403 ', page.head); page.s.close()

    def test_frequency_set_without_flicker(self):
        self.c.texts.clear(); self.c.text('vfo:0,0,7074000;')
        self.assertTrue(until(lambda: 'FA00007074000;' in self.radio.sent))
        time.sleep(0.3)                      # the K3 has not answered yet
        self.assertEqual([t for t in self.c.texts if t.startswith('vfo:0,0')], ['vfo:0,0,7074000;'])
        self.radio.params['FA'] = '00007074000'; time.sleep(0.2)
        self.radio.params['FA'] = '00007075000'  # operator tunes
        self.assertTrue(until(lambda: 'vfo:0,0,7075000;' in self.c.texts))

    def test_ignored_frequency_is_put_right(self):
        self.c.texts.clear(); self.c.text('vfo:0,0,7074000;')
        self.assertTrue(until(lambda: 'vfo:0,0,14074000;' in self.c.texts, 4))

    def test_band_change_is_looked_into(self):
        self.radio.sent.clear(); self.c.text('vfo:0,0,7074000;')
        self.assertTrue(until(lambda: self.radio.sent.count('BN;') == 2, 3))
        self.assertEqual(self.radio.sent[0], 'FA00007074000;')
        self.assertTrue({'MD;', 'BW;', 'IS;'} <= set(self.radio.sent))
        self.radio.params['FA'] = '00007074000'
        self.radio.sent.clear(); self.c.text('vfo:0,0,7078000;'); time.sleep(1.5)
        self.assertNotIn('BN;', self.radio.sent)

    def modes(self): return [s for s in self.radio.sent if s.startswith('MD') and s[2].isdigit()]

    def test_data_mode_outlives_a_band_change(self):
        self.radio.params['MD'] = '6'        # in DATA, and the K3 goes to what the band had
        self.radio.sent.clear(); self.c.text('vfo:0,0,7078000;modulation:0,digu;')
        self.assertTrue(until(lambda: 'FA00007078000;' in self.radio.sent)); self.radio.params['FA'] = '00007078000'
        self.assertTrue(until(lambda: len(self.modes()) == 2))      # asked at once, and again when it has settled
        self.assertEqual(set(self.modes()), {'MD6;DT0;'})
        self.assertLess(self.radio.sent.index('FA00007078000;'), self.radio.sent.index('MD6;DT0;'))
        self.radio.sent.clear(); self.c.text('vfo:0,0,14078000;')   # the band alone: the mode stays too
        self.assertTrue(until(lambda: self.modes() == ['MD6;DT0;']))
        self.assertTrue(until(lambda: self.radio.sent.count('BN;') == 2))
        self.assertEqual(self.modes(), ['MD6;DT0;'])

    def test_voice_takes_the_sideband_of_the_band(self):
        self.radio.sent.clear(); self.c.text('vfo:0,0,7178000;')
        self.assertTrue(until(lambda: self.radio.sent.count('BN;') == 2)); self.assertEqual(self.modes(), [])

    def test_mode_and_split(self):
        self.c.text('modulation:0,digu;'); self.assertTrue(until(lambda: 'MD6;DT0;' in self.radio.sent))
        self.radio.params['MD'] = '6'
        self.c.text('split_enable:0,true;'); self.assertTrue(until(lambda: 'FT1;' in self.radio.sent))
        self.assertIn('MD$6;', self.radio.sent)
        self.radio.params['FT'] = '1'
        self.c.text('split_enable:0,false;'); self.assertTrue(until(lambda: 'FR0;' in self.radio.sent))

    def test_bandwidth(self):
        band = lambda: [t for t in self.c.texts if t.startswith('rx_filter_band')]
        self.c.text('rx_filter_band:0;rx_enable:0,true;')
        self.assertTrue(until(lambda: self.c.texts.count('rx_enable:0,true;') == 2))
        self.assertEqual(band(), [])         # not known yet: the K3 is asked
        self.assertIn('BW;', self.radio.sent); self.assertIn('IS;', self.radio.sent)
        self.radio.params.update(BW='0400', IS=' 2000')
        self.c.text('rx_filter_band:0;')
        self.assertTrue(until(lambda: band() == ['rx_filter_band:0,0,4000;']))
        self.c.text('rx_filter_band:0,100,2900;')
        self.assertTrue(until(lambda: 'BW0280;' in self.radio.sent and 'IS 1500;' in self.radio.sent))
        self.assertTrue(until(lambda: band()[-1] == 'rx_filter_band:0,100,2900;'))
        self.radio.sent.clear(); self.radio.params['MD'] = '3'     # CW has its own
        self.c.text('rx_filter_band:0,100,2900;')
        self.assertTrue(until(lambda: 'BW;' in self.radio.sent)); self.assertNotIn('BW0280;', self.radio.sent)

    def test_receive_order_and_loss(self):
        self.c.text('audio_start:0;'); self.assertTrue(until(lambda: 'audio_start:0;' in self.c.texts))
        pcm = lambda n: (3000 * np.sin(2 * np.pi * 1000 * (np.arange(160) + 160 * n) / 8000)).astype('<i2').tobytes()
        order = [n for n in range(65520, 65620) if n != 65560]        # wraps; one lost
        order[10], order[11] = order[11], order[10]                   # one pair swapped
        for n in order: self.tci.rx_audio(n & 0xffff, pcm(n), 8000)
        self.assertTrue(until(lambda: len(self.c.bins) == 100)); time.sleep(0.1)
        self.assertEqual(len(self.c.bins), 100)
        y = np.concatenate([b for _, b in self.c.bins])[0::2]
        self.assertEqual(len(y), 100 * 960)
        clean = y[2000:2000 + 28000]         # before the gap, across the swap
        spec = np.abs(np.fft.rfft(clean * np.blackman(len(clean)))) ** 2
        k = int(round(1000 * len(clean) / 48000)); tone = spec[k - 8:k + 9].sum()
        self.assertGreater(10 * np.log10(tone / (spec.sum() - tone)), 55)

    def key(self):
        self.c.text('audio_start:0;'); self.c.text('trx:0,true;')
        self.assertTrue(until(lambda: 'trx:0,true;' in self.c.texts))

    def test_transmit_audio(self):
        self.key(); self.assertTrue(self.radio.link.ptt); self.assertTrue(self.radio.link.tx_external)
        time.sleep(2); self.c.text('trx:0,false;')
        self.assertTrue(until(lambda: not self.radio.link.ptt)); self.assertFalse(self.radio.link.tx_external)
        f = self.radio.link.frames
        first = next(i for i, x in enumerate(f) if x)
        self.assertLess(first, 6); self.assertNotIn(None, f[first:-1])
        x = np.frombuffer(b''.join(f[first + 5:-1]), '<i2').astype(float)
        self.assertAlmostEqual(np.abs(x).max() / 32767, 0.5, delta=0.02)          # level 50%
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2; k = int(round(1500 * len(x) / 8000))
        self.assertGreater(10 * np.log10(spec[k - 4:k + 5].sum() / (spec.sum() - spec[k - 4:k + 5].sum())), 50)

    def test_mode_is_confirmed_before_keying(self):
        self.c.text('modulation:0,digu;trx:0,true;'); time.sleep(0.1)
        self.assertFalse(self.radio.link.ptt)
        self.radio.params['MD'] = '6'
        self.assertTrue(until(lambda: self.radio.link.ptt, 0.1))

    def test_power(self):
        self.assertIn('drive:50;', self.c.texts)      # the K3's setting, in watts
        self.c.text('drive:30;')
        self.assertTrue(until(lambda: 'PC030;' in self.radio.sent))
        self.assertIn('drive:30;', self.c.texts)
        self.radio.params['PC'] = '030'; time.sleep(0.2); self.c.texts.clear()
        self.radio.params['PC'] = '085'               # turned at the radio
        self.assertTrue(until(lambda: 'drive:85;' in self.c.texts, 1))

    def test_power_drag_and_limits(self):
        for w in range(1, 100): self.c.text(f'drive:{w};')
        self.c.text('drive:0,900;'); self.c.text('drive:1,5;'); self.c.text('drive:inf;'); self.c.text('drive:x;')
        self.assertTrue(until(lambda: 'PC110;' in self.radio.sent)); time.sleep(0.4)
        sets = [s for s in self.radio.sent if s.startswith('PC') and s != 'PC;']
        self.assertEqual(sets[-1], 'PC110;'); self.assertLess(len(sets), 5)

    def test_power_the_radio_refuses(self):
        self.c.text('drive:80;'); self.radio.params['PC'] = '012'; self.c.texts.clear()
        self.assertTrue(until(lambda: 'drive:12;' in self.c.texts, 3))

    def test_swr_only_while_transmitting(self):
        self.tci.meter = (50.0, 1.35); time.sleep(0.2)
        self.assertNotIn('tx_swr:1.4;', self.c.texts)
        self.key(); self.tci.meter = (50.0, 1.6)
        self.assertTrue(until(lambda: 'tx_swr:1.6;' in self.c.texts and 'tx_power:50.0;' in self.c.texts))
        self.c.texts.clear(); self.c.text('trx:0,false;')
        self.assertTrue(until(lambda: 'tx_swr:0.0;' in self.c.texts))

    def test_unkeys_if_program_dies(self):
        self.key(); self.c.s.shutdown(socket.SHUT_RDWR)
        self.assertTrue(until(lambda: not self.radio.link.ptt, 1))

    def test_unkeys_if_audio_stops(self):
        self.key(); time.sleep(0.5); self.c.answer = False
        self.assertTrue(until(lambda: not self.radio.link.ptt, 3))

    def test_panel_stop_is_reported(self):
        self.key(); self.c.texts.clear(); self.radio.set_ptt(False)
        self.assertTrue(until(lambda: 'trx:0,false;' in self.c.texts, 1))
        self.assertFalse(self.radio.link.tx_external)

    def test_no_transmit_over_the_operator(self):
        self.radio.link.ptt = True; self.c.texts.clear(); self.c.text('trx:0,true;')
        self.assertTrue(until(lambda: 'trx:0,false;' in self.c.texts)); self.assertTrue(self.radio.link.ptt)

    def test_radio_lost(self):
        self.key(); self.radio.connected = False; self.radio.link = None
        self.assertTrue(until(lambda: 'stop;' in self.c.texts and self.tci._tx is None))
        self.c.text('trx:0,true;'); time.sleep(0.2)
        self.assertIsNone(self.tci._tx)


if __name__ == '__main__':
    unittest.main()
