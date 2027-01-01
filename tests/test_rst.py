"""Tests that the signal report follows the mode: 59 for phone, 599 for CW and data.
Run from the repo:  python3 -m unittest discover -s tests
Needs PyQt6. No radio, sound card or display needed, and no settings are touched."""
import os, sys, types, unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
try:
    import PyQt6  # noqa: F401
except ImportError:
    raise unittest.SkipTest('PyQt6 is not installed')
import k3panel  # noqa: E402
import wsjtxlog  # noqa: E402


class Field:
    def __init__(self, t=''): self.t = t
    def text(self): return self.t
    def setText(self, t): self.t = t
    def clear(self): self.t = ''
    def setFocus(self): pass


def window(mode_class, rst='', rst_r='', md='2'):
    """A stand-in with the CW window's own methods, and nothing of Qt."""
    w = types.SimpleNamespace(
        panel=types.SimpleNamespace(_cur_mode_class=mode_class, vfoa=types.SimpleNamespace(hz=14250000),
                                    radio=types.SimpleNamespace(params={'MD': md}, connected=True)),
        rst_entry=Field(rst), rst_r_entry=Field(rst_r), call_entry=Field('W1AW'), nr_entry=Field('1'),
        nr_rcvd_entry=Field(), name_entry=Field(), qth_entry=Field(), cmt_entry=Field(), sent_lbl=Field(), serial=1,
        s=types.SimpleNamespace(value=lambda k, d='': 'false' if k.endswith('_enable') else d),
        mycall=lambda: 'NK8O', _CUT=k3panel.CWMacros._CUT, _SERIAL_CUT=k3panel.CWMacros._SERIAL_CUT,
        PROSIGNS=k3panel.CWMacros.PROSIGNS)
    for m in ('_rst_default', '_log_qso', 'expand', '_send'):
        setattr(w, m, types.MethodType(getattr(k3panel.CWMacros, m), w))
    return w


class Rst(unittest.TestCase):
    def log(self, w):
        with mock.patch.object(wsjtxlog, 'adif_record', wraps=wsjtxlog.adif_record) as rec:
            w._log_qso()
        return dict(rec.call_args[0][0])

    def test_phone_stays_59_after_logging(self):
        w = window('ssb', '57', '55')
        r = self.log(w)
        self.assertEqual((r['rst_sent'], r['rst_rcvd'], r['mode']), ('57', '55', 'SSB'))
        self.assertEqual((w.rst_entry.t, w.rst_r_entry.t), ('59', '59'))

    def test_blank_reports_take_the_modes_own(self):
        r = self.log(window('ssb')); self.assertEqual((r['rst_sent'], r['rst_rcvd']), ('59', '59'))
        r = self.log(window('cw', md='3')); self.assertEqual((r['rst_sent'], r['rst_rcvd']), ('599', '599'))

    def test_the_sideband_is_logged(self):
        for md, mode, sub in (('1', 'SSB', 'LSB'), ('2', 'SSB', 'USB'), ('3', 'CW', '')):
            r = self.log(window('ssb', md=md)); self.assertEqual((r['mode'], r['submode']), (mode, sub))
        for setting, want in (('true', 'LSB'), ('false', 'SSB')):
            w = window('ssb', md='1')
            w.s.value = lambda k, d='': {'log_udp_enable': 'true', 'log_sideband': setting}.get(
                k, 'false' if k.endswith('_enable') else d)
            with mock.patch.object(wsjtxlog, 'send_udp') as sent, \
                    mock.patch.object(wsjtxlog, 'qso_logged', wraps=wsjtxlog.qso_logged) as five:
                w._log_qso()
            self.assertEqual(five.call_args[0][4], want); self.assertTrue(sent.called)

    def test_the_tag_that_makes_qlog_look_a_call_up(self):
        self.assertEqual(wsjtxlog.with_lookup_tag('k3panel'), 'k3panel WRITELOG')
        self.assertEqual(wsjtxlog.with_lookup_tag('k3panel', False), 'k3panel')
        self.assertEqual(wsjtxlog.with_lookup_tag('K3 WRITELOG'), 'K3 WRITELOG')

    def test_a_typed_call_goes_to_the_logger(self):
        for call, tag, want in (('w1aw', 'true', 'k3panel WRITELOG'), ('', 'false', 'k3panel')):
            cw = types.SimpleNamespace(call_entry=Field(call), rst_entry=Field('59'))
            p = types.SimpleNamespace(
                cw_macros=cw, vfoa=types.SimpleNamespace(hz=14250000), radio=types.SimpleNamespace(params={'MD': '2'}),
                settings=types.SimpleNamespace(value=lambda k, d='': {'log_lookup': tag, 'cw_mycall': 'NK8O'}.get(k, d)))
            with mock.patch.object(wsjtxlog, 'send_udp') as sent:
                k3panel.K3Panel._send_presence(p)
            self.assertEqual(sent.call_args[0][2:], (wsjtxlog.heartbeat(want), wsjtxlog.status(
                want, 14250000, 'SSB', 'NK8O', '', call.upper(), '59' if call else '')))

    def test_clrlog_and_the_rst_tag(self):
        w = window('ssb', '57'); w._send('<CLRLOG>'); self.assertEqual(w.rst_entry.t, '59')
        self.assertEqual(window('cw').expand('<RST>'), '5NN')


class CallField(unittest.TestCase):
    def test_capitals_as_typed(self):
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QLineEdit
        self.app = QApplication.instance() or QApplication([])
        e = QLineEdit(); e.setValidator(k3panel.Capitals(e))
        QTest.keyClicks(e, 'nk8o/p'); e.setCursorPosition(1); QTest.keyClicks(e, 'x')
        self.assertEqual((e.text(), e.cursorPosition()), ('NXK8O/P', 2))


if __name__ == '__main__':
    unittest.main()
