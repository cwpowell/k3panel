"""Tests of what the knobs do: the volume is the local one, and the ShuttleXpress's ring.
Run from the repo:  python3 -m unittest discover -s tests
Needs PyQt6. No radio, knob, sound card or display needed, and no settings are touched."""
import os, sys, time, types, unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
try:
    import PyQt6  # noqa: F401
except ImportError:
    raise unittest.SkipTest('PyQt6 is not installed')
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QSlider  # noqa: E402
import k3panel  # noqa: E402
import shuttle  # noqa: E402

P = k3panel.K3Panel


def panel():
    """A stand-in with the panel's own knob and volume methods, and real sliders."""
    w = types.SimpleNamespace(sent=[], saved={}, _shuttle_func='vol', _shuttle_rate=0, _shuttle_ticks=0)
    w.radio = types.SimpleNamespace(connected=True, send=w.sent.append)
    w.settings = types.SimpleNamespace(setValue=w.saved.__setitem__)
    w.audio, w.status = types.SimpleNamespace(play_gain=None), QLabel()
    w.vol_lbl, w.vol_lbl_r, w._vol_to_gain, w._vol_db = QLabel(), QLabel(), P._vol_to_gain, P._vol_db
    for m in ('_on_volume', '_vol_adjust', '_knob_apply', '_shuttle_tick'):
        setattr(w, m, types.MethodType(getattr(P, m), w))
    w.vol, w.vol_r = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
    for s in (w.vol, w.vol_r):
        s.setRange(0, 10); s.setValue(5); s.valueChanged.connect(lambda v: w._on_volume(v))
    return w


class Knobs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_volume_is_the_local_one(self):
        w = panel(); w._knob_apply('vol', 2)
        self.assertEqual((w.vol.value(), w.vol_r.value(), w.saved), (7, 7, {'volume': 7}))
        self.assertEqual((w.vol_lbl.text(), w.vol_lbl_r.text(), w.status.text()), ('+4 dB', '+4 dB', 'Volume +4 dB'))
        self.assertAlmostEqual(w.audio.play_gain, 10 ** (4 / 20), 3)
        w._knob_apply('vol', 99); self.assertEqual(w.vol.value(), 10)
        w._knob_apply('vol', -99); self.assertEqual((w.vol.value(), w.audio.play_gain), (0, 0))
        self.assertEqual(w.sent, [])                       # nothing for the radio

    def test_the_ring_goes_step_by_step(self):
        for func, pos, clicks in (('vol', 1, [1, 1]), ('wpm', -7, [-1] * 14), ('bw', 4, [1] * 4), ('vfoa', -5, [-5] * 14)):
            w = panel(); got = []; w._knob_apply = lambda f, n: got.append(n)
            w._shuttle_func, w._shuttle_rate = func, pos
            for _ in range(14): w._shuttle_tick()
            self.assertEqual(got, clicks, func)

    def test_unplugged_with_the_ring_turned(self):
        class Dev:
            reports = [[7, 0, 0, 0, 0]]
            def read(self, *_a, **_k):
                if self.reports: return self.reports.pop()
                raise OSError('gone')
            def close(self): pass
        s = shuttle.ShuttleXpress(); got = []; s.shuttle.connect(got.append)
        devs = [Dev()]
        with mock.patch.object(shuttle, 'HAVE_HID', True), \
                mock.patch.object(s, '_open', lambda: devs.pop() if devs else None):
            s.start(); end = time.time() + 2
            while len(got) < 2 and time.time() < end: self.app.processEvents(); time.sleep(0.01)
            s.stop()
        self.assertEqual(got, [7, 0])


    def test_the_status_says_what_is_in_the_way(self):
        for found, platform, want in (([], 'darwin', 'waiting'), ([{'path': b'x'}], 'darwin', 'in use'),
                                      ([{'path': b'x'}], 'win32', 'in use'), ([{'path': b'x'}], 'linux', 'no access')):
            hid = types.SimpleNamespace(enumerate=lambda *_: found, device=mock.Mock(side_effect=OSError))
            s = shuttle.ShuttleXpress(); got = []; s.status.connect(got.append)
            with mock.patch.object(shuttle, 'hid', hid, create=True), mock.patch.object(shuttle, 'HAVE_HID', True), \
                    mock.patch.object(shuttle.sys, 'platform', platform):
                s.start(); end = time.time() + 2
                while not got and time.time() < end: self.app.processEvents(); time.sleep(0.01)
                s._run = False
            self.assertEqual(got, [want])

    def test_the_chosen_button_is_marked(self):
        w = types.SimpleNamespace(sx_name=[QLabel() for _ in range(5)], _sx_active=3)
        P._name_sx_buttons(w)
        self.assertEqual([x.text() for x in w.sx_name], ['Button 1', 'Button 2', 'Button 3', '▸ Button 4', 'Button 5'])


if __name__ == '__main__':
    unittest.main()
