"""
shuttle.py -- Contour ShuttleXpress reader for k3panel.

A background thread opens the ShuttleXpress over hidapi and emits Qt signals for
the jog wheel, the shuttle ring, and the five buttons; the GUI thread decides
what they do. Optional: if hidapi or the device is absent, available() is False
and k3panel is unaffected. The thread keeps retrying so the device can be plugged
in after launch.

The ShuttleXpress is a Contour vendor HID (VID 0x0B33, PID 0x0020) -- NOT a
Consumer-Control "volume" device -- so the OS leaves it alone and hidapi reads it
directly on macOS, Windows and Linux alike (no evdev grab needed).

5-byte input report (from the LinuxCNC shuttlexpress driver and the AetherSDR
decode; VERIFY with shuttle_probe.py when the hardware arrives):
    [0] shuttle ring, signed -7..+7 (spring-return, 0 at rest)
    [1] jog wheel, 8-bit wrapping position -- diff consecutive samples for a delta
    [2] unused
    [3],[4] buttons: btns = (data[3] >> 4) | ((data[4] & 0x01) << 4)
            -> bits 0..4 = the five buttons, left to right.

Install the dependency with:  python3 -m pip install hidapi
"""
import threading
import time

try:
    import hid
    HAVE_HID = True
except Exception:
    HAVE_HID = False

from PyQt6.QtCore import QObject, pyqtSignal

VENDOR = 0x0B33
PRODUCT = 0x0020


class ShuttleXpress(QObject):
    jog = pyqtSignal(int)             # signed detents since last event (+CW / -CCW)
    shuttle = pyqtSignal(int)         # ring position -7..+7 (0 = at rest)
    button = pyqtSignal(int, bool)    # button index 0..4, True=down / False=up
    status = pyqtSignal(str)          # 'connected' | 'waiting' | 'unavailable'

    def __init__(self):
        super().__init__()
        self._run = False
        self._thr = None

    def available(self):
        return HAVE_HID

    def start(self):
        if self._run:
            return
        if not HAVE_HID:
            self.status.emit('unavailable')
            return
        self._run = True
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._thr.start()

    def stop(self):
        self._run = False
        t = self._thr
        if t is not None and t.is_alive():
            t.join(timeout=0.6)
        self._thr = None

    def _open(self):
        try:
            devs = hid.enumerate(VENDOR, PRODUCT)
        except Exception:
            return None
        if not devs:
            return None
        t = devs[0]
        try:
            dev = hid.device()
            if t.get('path'):
                dev.open_path(t['path'])
            else:
                dev.open(t['vendor_id'], t['product_id'])
            dev.set_nonblocking(False)
            return dev
        except Exception:
            return None

    def _loop(self):
        dev = None
        last_jog = None
        last_btns = 0
        last_shuttle = 0
        waiting = False
        while self._run:
            if dev is None:
                dev = self._open()
                if dev is None:
                    if not waiting:
                        self.status.emit('waiting'); waiting = True
                    time.sleep(1.5)
                    continue
                last_jog = None; last_btns = 0; last_shuttle = 0; waiting = False
                self.status.emit('connected')
            try:
                data = dev.read(8, timeout_ms=200)
            except Exception:
                try:
                    dev.close()
                except Exception:
                    pass
                dev = None
                continue
            if not data or len(data) < 5:
                continue
            # shuttle ring (signed, spring-returns to 0)
            sh = data[0] - 256 if data[0] > 127 else data[0]
            if sh != last_shuttle:
                last_shuttle = sh
                self.shuttle.emit(sh)
            # jog wheel: wrapping 8-bit position -> signed delta
            j = data[1]
            if last_jog is None:
                last_jog = j                       # ignore the first (absolute) sample
            elif j != last_jog:
                d = (j - last_jog + 128) % 256 - 128
                last_jog = j
                if d:
                    self.jog.emit(d)
            # buttons
            btns = (data[3] >> 4) | ((data[4] & 0x01) << 4)
            if btns != last_btns:
                for i in range(5):
                    cur = (btns >> i) & 1
                    prev = (last_btns >> i) & 1
                    if cur != prev:
                        self.button.emit(i, bool(cur))
                last_btns = btns
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass
