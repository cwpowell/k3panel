"""Tests that the panel's own tuning reaches TCI programs, though the K3 doesn't report it.
Run from the repo:  python3 -m unittest discover -s tests
Needs PyQt6. No radio, sound card or display needed."""
import os, sys, unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
try:
    import PyQt6  # noqa: F401
except ImportError:
    raise unittest.SkipTest('PyQt6 is not installed')
import k3panel  # noqa: E402
from tcibridge import TciBridge  # noqa: E402


class Link:
    def __init__(self): self.sent = []
    def send_cat(self, c): self.sent.append(c)


class Frequency(unittest.TestCase):
    def setUp(self):
        self.radio = k3panel.K3Radio(); self.radio.link = Link(); self.radio.connected = True
        self.radio._on_cat('FA00007177000;'); self.radio._on_cat('FB00007100000;')
        self.tci = TciBridge(self.radio)

    def test_tuning_from_the_panel_is_told_to_programs(self):
        self.radio.send('FA00007200000;'); self.radio.send('FB00007210000;')
        states = dict(self.tci._states())
        self.assertEqual((states['vfo:0,0'], states['vfo:0,1']), (7200000, 7210000))

    def test_the_radio_has_the_last_word(self):
        self.radio.send('FA00099000000;'); self.radio._on_cat('FA00007177000;')
        self.assertEqual(dict(self.tci._states())['vfo:0,0'], 7177000)

    def test_a_question_changes_nothing(self):
        self.radio.send('FA;')
        self.assertEqual(self.radio.params['FA'], '00007177000')


if __name__ == '__main__':
    unittest.main()
