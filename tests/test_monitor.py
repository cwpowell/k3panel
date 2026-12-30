"""Tests for how the panel sets the K3's monitor level (ML), with a stand-in K3.
Run from the repo:  python3 -m unittest discover -s tests
Needs PyQt6. No radio, sound card or display needed."""
import os, sys, tempfile, unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
try:
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest('PyQt6 is not installed')

# Never the operator's own settings.
_dir = tempfile.mkdtemp()
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
import k3panel  # noqa: E402
k3panel.QSettings = lambda *a: QSettings(os.path.join(_dir, 'test.ini'), QSettings.Format.IniFormat)
app = QApplication.instance() or QApplication([])
CLASS = {'3': 'cw', '7': 'cw', '1': 'voice', '2': 'voice', '6': 'data', '9': 'data'}


class K3:
    """Keeps ML for each kind of mode, as the K3 does, and answers what it's asked."""
    mic_level = 0; tx_external = False

    def __init__(self, panel, mode='3'):
        self.panel, self.mode = panel, mode
        self.ml = {'cw': 25, 'voice': 30, 'data': 40}
        self.answers = []
        panel.radio.link = self
        panel.radio.connected = True

    def send_cat(self, c):
        c = c.rstrip(';')
        if c == 'MD': self.answers.append('MD' + self.mode)
        elif c == 'ML': self.answers.append('ML%03d' % self.ml[CLASS[self.mode]])
        elif c.startswith('MD') and c[2:3].isdigit(): self.mode = c[2]
        elif c.startswith('ML'): self.ml[CLASS[self.mode]] = int(c[2:])

    def set_ptt(self, on): pass
    def __getattr__(self, name): return lambda *a, **k: None

    def run(self):
        while self.answers:
            self.panel.radio._on_cat(self.answers.pop(0)); app.processEvents()

    def at_the_radio(self, mode):            # the mode button on the K3's own front panel
        self.mode = mode; self.answers.append('MD' + mode); self.run()

    def from_the_panel(self, mode):
        self.panel._apply_a_mode(int(mode)); self.panel.radio.send('MD;'); self.run()


class Keyer:
    def __getattr__(self, name): return lambda *a, **k: None


class Monitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = [n for n in dir(k3panel) if isinstance(getattr(k3panel, n), type)
                and hasattr(getattr(k3panel, n), '_monitor_for_mode')][0]
        cls.panel = getattr(k3panel, name)()
        cls.panel._make_audio = lambda *a, **k: None

    def setUp(self):
        p = self.panel; p.keyer = None; p._saved_ml = None
        p._mode_a_want = None; p._settle_pending = False; p._cur_mode_class = None

    def connect(self, mode):
        k = K3(self.panel, mode); self.panel.on_state('connected'); k.run(); return k

    def test_zero_in_ssb_and_data_and_cw_left_alone(self):
        k = self.connect('6')
        self.assertEqual(k.ml, {'cw': 25, 'voice': 30, 'data': 0})
        k.from_the_panel('2'); self.assertEqual(k.ml['voice'], 0)
        k.from_the_panel('3'); self.assertEqual(k.ml, {'cw': 25, 'voice': 0, 'data': 0})
        self.assertEqual(self.panel.ml.value(), 25)
        k.at_the_radio('9'); k.at_the_radio('3')
        self.assertEqual(k.ml, {'cw': 25, 'voice': 0, 'data': 0})

    def test_can_be_turned_up(self):
        k = self.connect('6')
        self.panel.ml.setValue(20); self.panel.ml.sliderReleased.emit(); k.run()
        self.assertEqual(k.ml['data'], 20)
        k.at_the_radio('6'); k.at_the_radio('9')     # mode reports, and the other sideband
        self.assertEqual(k.ml['data'], 20)
        k.at_the_radio('2'); k.at_the_radio('6')     # away and back
        self.assertEqual(k.ml['data'], 0)

    def macros(self):
        if self.panel.cw_macros is None:
            for n in dir(k3panel):
                c = getattr(k3panel, n)
                if isinstance(c, type) and hasattr(c, '_mute_remote'): self.panel.cw_macros = c(self.panel)
        self.panel.cw_macros.mute_remote.blockSignals(True)
        self.panel.cw_macros.mute_remote.setChecked(False)
        self.panel.cw_macros.mute_remote.blockSignals(False)
        return self.panel.cw_macros

    def test_cw_level_never_goes_to_another_mode(self):
        m = self.macros(); self.panel.keyer = Keyer()
        k = self.connect('3')
        self.assertEqual(k.ml['cw'], 0)              # muted for the keyer
        k.at_the_radio('6')
        m._unmute_remote(); k.run()                  # the keyer is closed while in DATA
        self.assertEqual(k.ml['data'], 0)
        k.at_the_radio('3')
        self.assertEqual(k.ml['cw'], 25)

    def test_mute_asked_for_in_data(self):
        m = self.macros(); self.panel.keyer = Keyer()
        k = self.connect('6')
        self.assertEqual(k.ml['cw'], 25)
        k.at_the_radio('3'); self.assertEqual(k.ml['cw'], 0)
        m._unmute_remote(); k.run(); self.assertEqual(k.ml['cw'], 25)


if __name__ == '__main__':
    unittest.main()
